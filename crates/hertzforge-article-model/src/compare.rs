//! Two identities side by side: what matches and what differs, item by item.
//!
//! The answer is data for a caller to show and to judge. Whether a difference
//! matters depends on what the model is wanted for, so nothing here sums it up.

use crate::header::{ChannelRow, Identity};
use crate::{ArticleModel, MatrixStack, ModelError};

/// An identity, with the values of its transformations beside it: in the header
/// they are pointers into one model's block file and mean nothing elsewhere.
#[derive(Clone, Debug, PartialEq)]
pub struct IdentityRecord {
    pub identity: Identity,
    /// The response transformation's values, when there is one.
    pub response_values: Option<MatrixStack>,
    /// The drive transformation's values, when there is one.
    pub drive_values: Option<MatrixStack>,
}

/// How one item stands in the two records.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// Both state it and it is the same.
    Same,
    /// Both state it and it is not the same.
    Differs,
    /// Only the model states it.
    OnlyInModel,
    /// Only the other record states it.
    OnlyInOther,
    /// Neither states it, so nothing is known. This is not a match.
    NotStated,
}

/// One item compared.
#[derive(Clone, Debug, PartialEq)]
pub struct Item {
    /// The member's name, such as `serial` or `sensitivity.mv_per_unit`.
    pub name: String,
    pub outcome: Outcome,
    /// What the model states, as text to show.
    pub model: Option<String>,
    /// What the other record states.
    pub other: Option<String>,
}

/// A row of the model and the row of the other record at the same degree of
/// freedom.
#[derive(Clone, Debug, PartialEq)]
pub struct RowMatch {
    pub model: RowName,
    pub other: RowName,
    /// Role, units, polarity, sensor and sensitivity. The channel numbers and
    /// labels are in the names and are no part of a match.
    pub items: Vec<Item>,
}

/// Enough of a row to say which one is meant.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RowName {
    pub channel: u32,
    pub label: String,
    pub node: Option<u64>,
    pub direction: Option<String>,
    pub quantity: Option<String>,
    /// Whether the row states a whole place. One that does not (a gauge with a node
    /// and no quantity) matches nothing, and a caller says so by its number.
    pub has_place: bool,
}

/// Two identities, part by part.
#[derive(Clone, Debug, PartialEq)]
pub struct IdentityComparison {
    pub design: Vec<Item>,
    /// The serial number. When either record has none, the units are not known to
    /// be the same.
    pub unit: Item,
    /// The rows found in both, in the model's order.
    pub rows: Vec<RowMatch>,
    /// Rows of the model with no counterpart: a gauge moved, or missing.
    pub only_in_model: Vec<RowName>,
    /// Rows of the other record with no counterpart: a gauge moved, or added.
    pub only_in_other: Vec<RowName>,
    pub station: Vec<Item>,
    pub transformations: Vec<Item>,
    /// What a person stated and no code can check.
    pub declared: Vec<Item>,
}

impl IdentityComparison {
    /// Every item that is not the same in both, across all parts, each under its
    /// part's name. Items neither record states are not among them.
    pub fn differences(&self) -> Vec<(&'static str, &Item)> {
        let rows = self.rows.iter().flat_map(|r| &r.items);
        let parts = [
            ("design", self.design.iter().collect::<Vec<_>>()),
            ("unit", vec![&self.unit]),
            ("channels", rows.collect()),
            ("station", self.station.iter().collect()),
            ("transformations", self.transformations.iter().collect()),
            ("declared", self.declared.iter().collect()),
        ];
        let differs = |i: &&Item| !matches!(i.outcome, Outcome::Same | Outcome::NotStated);
        parts
            .into_iter()
            .flat_map(|(part, items)| items.into_iter().map(move |i| (part, i)))
            .filter(|(_, i)| differs(i))
            .collect()
    }
}

impl ArticleModel {
    /// The model's identity, ready to be compared.
    pub fn identity_record(&self) -> Result<IdentityRecord, ModelError> {
        let h = self.header();
        let response = h.response_transformation().map(|t| self.matrix(&t.values));
        let drive = h.drive_transformation().map(|t| self.matrix(&t.values));
        Ok(IdentityRecord {
            identity: h.identity.clone(),
            response_values: response.transpose()?,
            drive_values: drive.transpose()?,
        })
    }
}

fn item(name: &str, model: Option<String>, other: Option<String>) -> Item {
    let outcome = match (&model, &other) {
        (Some(a), Some(b)) if a == b => Outcome::Same,
        (Some(_), Some(_)) => Outcome::Differs,
        (Some(_), None) => Outcome::OnlyInModel,
        (None, Some(_)) => Outcome::OnlyInOther,
        (None, None) => Outcome::NotStated,
    };
    Item {
        name: name.into(),
        outcome,
        model,
        other,
    }
}

/// An item from the same member of two parts that may each be absent.
fn member<T, S: ToString>(
    name: &str,
    model: Option<&T>,
    other: Option<&T>,
    of: impl Fn(&T) -> Option<S>,
) -> Item {
    let shown = |part: Option<&T>| part.and_then(&of).map(|s| s.to_string());
    item(name, shown(model), shown(other))
}

/// Compare a model's identity with another record: a test's own setup, or another
/// model's.
pub fn compare(model: &IdentityRecord, other: &IdentityRecord) -> IdentityComparison {
    let (a, b) = (&model.identity, &other.identity);
    let (da, db) = (Some(&a.design), Some(&b.design));
    let pairs = matched_rows(&a.setup.channels, &b.setup.channels);
    let (rows_a, rows_b) = (&a.setup.channels, &b.setup.channels);
    let left = |rows: &[ChannelRow], used: Vec<usize>| -> Vec<RowName> {
        let rest = rows.iter().enumerate().filter(|(i, _)| !used.contains(i));
        rest.map(|(_, r)| name(r)).collect()
    };
    let channel_pairs: Vec<(u32, u32)> = pairs
        .iter()
        .map(|&(i, j)| (rows_a[i].channel, rows_b[j].channel))
        .collect();
    IdentityComparison {
        design: vec![
            member("name", da, db, |d| Some(d.name.clone())),
            member("part_number", da, db, |d| d.part_number.clone()),
            member("revision", da, db, |d| d.revision.clone()),
        ],
        unit: member("serial", a.unit.as_ref(), b.unit.as_ref(), |u| {
            Some(u.serial.clone())
        }),
        rows: pairs
            .iter()
            .map(|&(i, j)| RowMatch {
                model: name(&rows_a[i]),
                other: name(&rows_b[j]),
                items: row_items(&rows_a[i], &rows_b[j]),
            })
            .collect(),
        only_in_model: left(rows_a, pairs.iter().map(|p| p.0).collect()),
        only_in_other: left(rows_b, pairs.iter().map(|p| p.1).collect()),
        station: station(a, b),
        transformations: transformations(model, other, &channel_pairs),
        declared: declared(a, b, &channel_pairs),
    }
}

fn name(r: &ChannelRow) -> RowName {
    RowName {
        channel: r.channel,
        label: r.label.clone(),
        node: r.node,
        direction: r.direction.clone(),
        quantity: r.quantity.clone(),
        has_place: r.place().is_some(),
    }
}

/// Whether two rows are the same place on the article, never by channel number,
/// label or position.
fn same_place(a: &ChannelRow, b: &ChannelRow) -> bool {
    a.place().is_some() && a.place() == b.place()
}

/// The rows that match, as places in the two lists. A row that could match more
/// than one is matched with none: which is meant cannot be told.
fn matched_rows(a: &[ChannelRow], b: &[ChannelRow]) -> Vec<(usize, usize)> {
    let only = |row: &ChannelRow, among: &[ChannelRow]| {
        let mut found = (0..among.len()).filter(|&i| same_place(row, &among[i]));
        found.next().filter(|_| found.next().is_none())
    };
    (0..a.len())
        .filter_map(|i| only(&a[i], b).map(|j| (i, j)))
        .filter(|&(i, j)| only(&b[j], a) == Some(i))
        .collect()
}

fn row_items(a: &ChannelRow, b: &ChannelRow) -> Vec<Item> {
    let (ra, rb) = (Some(a), Some(b));
    let (sa, sb) = (a.sensor.as_ref(), b.sensor.as_ref());
    let (ka, kb) = (a.sensitivity.as_ref(), b.sensitivity.as_ref());
    vec![
        member("role", ra, rb, |r| Some(word(&r.role))),
        member("units", ra, rb, |r| Some(r.units.clone())),
        member("polarity", ra, rb, |r| r.polarity.as_ref().map(word)),
        member("sensor.make", sa, sb, |s| s.make.clone()),
        member("sensor.model", sa, sb, |s| s.model.clone()),
        member("sensor.serial", sa, sb, |s| s.serial.clone()),
        member("sensitivity.mv_per_unit", ka, kb, |s| Some(s.mv_per_unit)),
        member("sensitivity.source", ka, kb, |s| Some(word(&s.source))),
        member("sensitivity.record_sha256", ka, kb, |s| {
            s.record_sha256.clone()
        }),
    ]
}

/// The word the format writes for a value of a closed list.
fn word<T: serde::Serialize>(value: &T) -> String {
    match serde_json::to_value(value) {
        Ok(serde_json::Value::String(s)) => s,
        _ => String::new(),
    }
}

fn station(a: &Identity, b: &Identity) -> Vec<Item> {
    let (a, b) = (&a.setup.station, &b.setup.station);
    let mut items = vec![member("kind", Some(a), Some(b), |s| Some(s.kind.clone()))];
    let ids = a.devices.iter().chain(&b.devices).map(|d| d.id.as_str());
    let mut seen = std::collections::HashSet::new();
    for id in ids.filter(|id| seen.insert(*id)) {
        let (da, db) = (
            a.devices.iter().find(|d| d.id == id),
            b.devices.iter().find(|d| d.id == id),
        );
        items.push(member(&format!("device {id}: model"), da, db, |d| {
            Some(d.model.clone())
        }));
        items.push(member(&format!("device {id}: serial"), da, db, |d| {
            d.serial.clone()
        }));
    }
    items.push(member("calibration_record_sha256", Some(a), Some(b), |s| {
        s.calibration_record_sha256.clone()
    }));
    // Absent says that the station is not experimental.
    items.push(member("experimental", Some(a), Some(b), |s| {
        Some(s.experimental == Some(true))
    }));
    items
}

/// The other record's channel for a channel of the model.
fn counterpart(pairs: &[(u32, u32)], channel: u32) -> Option<u32> {
    pairs.iter().find(|p| p.0 == channel).map(|p| p.1)
}

/// Transformations are compared through the matched rows: the same matrix on a
/// re-cabled front end names other channel numbers.
fn transformations(a: &IdentityRecord, b: &IdentityRecord, pairs: &[(u32, u32)]) -> Vec<Item> {
    let (ta, tb) = (
        a.identity.setup.transformations.as_ref(),
        b.identity.setup.transformations.as_ref(),
    );
    let (ra, rb) = (
        ta.and_then(|t| t.response.as_ref()),
        tb.and_then(|t| t.response.as_ref()),
    );
    let (da, db) = (
        ta.and_then(|t| t.drive.as_ref()),
        tb.and_then(|t| t.drive.as_ref()),
    );
    let list = |s: &[String]| Some(s.join(", "));
    let mut items = vec![
        member("response.rows", ra, rb, |t| list(&t.rows)),
        member("response.units", ra, rb, |t| list(&t.units)),
        member("drive.columns", da, db, |t| list(&t.columns)),
    ];
    let response = ra.zip(rb).map(|(x, y)| {
        let order = channel_order(&x.columns, &y.columns, pairs);
        same_values(&a.response_values, &b.response_values, order, false)
    });
    let drive = da.zip(db).map(|(x, y)| {
        let order = channel_order(&x.rows, &y.rows, pairs);
        same_values(&a.drive_values, &b.drive_values, order, true)
    });
    for (name, same, in_a, in_b) in [
        ("response.values", response, ra.is_some(), rb.is_some()),
        ("drive.values", drive, da.is_some(), db.is_some()),
    ] {
        items.push(Item {
            name: name.into(),
            outcome: match (same, in_a, in_b) {
                (Some(true), ..) => Outcome::Same,
                (Some(false), ..) => Outcome::Differs,
                (None, true, _) => Outcome::OnlyInModel,
                (None, _, true) => Outcome::OnlyInOther,
                (None, false, false) => Outcome::NotStated,
            },
            model: in_a.then(|| "a matrix".into()),
            other: in_b.then(|| "a matrix".into()),
        });
    }
    items
}

/// For each channel of the model's list, the place of its match in the other's;
/// `None` when the lists are not the same channels.
fn channel_order(a: &[u32], b: &[u32], pairs: &[(u32, u32)]) -> Option<Vec<usize>> {
    if a.len() != b.len() {
        return None;
    }
    let place = |&c: &u32| {
        let c = counterpart(pairs, c)?;
        b.iter().position(|&x| x == c)
    };
    a.iter().map(place).collect()
}

/// Whether two matrices hold the same values, exactly, with the other's channels
/// taken in `order`. One line stands for every line.
fn same_values(
    a: &Option<MatrixStack>,
    b: &Option<MatrixStack>,
    order: Option<Vec<usize>>,
    channels_are_rows: bool,
) -> bool {
    let (Some(a), Some(b), Some(order)) = (a, b, order) else {
        return false;
    };
    let ((la, ra, ca), (lb, rb, cb)) = (a.dims(), b.dims());
    if (ra, ca) != (rb, cb) || (la != lb && la != 1 && lb != 1) {
        return false;
    }
    (0..la.max(lb)).all(|line| {
        (0..ra * ca).all(|k| {
            let (r, c) = (k / ca, k % ca);
            let (r2, c2) = if channels_are_rows {
                (order[r], c)
            } else {
                (r, order[c])
            };
            a.get(line.min(la - 1), r, c) == b.get(line.min(lb - 1), r2, c2)
        })
    })
}

fn declared(a: &Identity, b: &Identity, pairs: &[(u32, u32)]) -> Vec<Item> {
    let (a, b) = (a.setup.declared.as_ref(), b.setup.declared.as_ref());
    let (fa, fb) = (
        a.and_then(|d| d.fixture.as_ref()),
        b.and_then(|d| d.fixture.as_ref()),
    );
    let (ma, mb) = (
        a.and_then(|d| d.mounting.as_ref()),
        b.and_then(|d| d.mounting.as_ref()),
    );
    let mut items = vec![
        member("fixture.name", fa, fb, |f| Some(f.name.clone())),
        member("fixture.part_number", fa, fb, |f| f.part_number.clone()),
        member("fixture.serial", fa, fb, |f| f.serial.clone()),
        member("mounting.fasteners", ma, mb, |m| m.fasteners.clone()),
        member("mounting.torque", ma, mb, |m| m.torque.clone()),
        member("mounting.orientation", ma, mb, |m| m.orientation.clone()),
        member("mounting.notes", ma, mb, |m| m.notes.clone()),
    ];
    let gains = |d: Option<&crate::header::Declared>| {
        d.and_then(|d| d.amplifier_gains.clone())
            .unwrap_or_default()
    };
    let (ga, mut gb) = (gains(a), gains(b));
    for g in ga {
        let theirs = counterpart(pairs, g.channel)
            .and_then(|c| gb.iter().position(|x| x.channel == c))
            .map(|i| gb.remove(i).setting);
        items.push(item(
            &format!("amplifier_gains, model channel {}", g.channel),
            Some(g.setting),
            theirs,
        ));
    }
    for g in gb {
        items.push(item(
            &format!("amplifier_gains, other channel {}", g.channel),
            None,
            Some(g.setting),
        ));
    }
    items
}
