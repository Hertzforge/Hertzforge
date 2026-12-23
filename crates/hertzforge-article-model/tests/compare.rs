//! Two identities side by side.

mod common;

use common::golden;
use hertzforge_article_model::compare::{Item, Outcome};
use hertzforge_article_model::{compare, IdentityComparison, IdentityRecord};

fn against(edit: impl FnOnce(&mut IdentityRecord)) -> IdentityComparison {
    let model = golden().identity_record().unwrap();
    let mut other = model.clone();
    edit(&mut other);
    compare(&model, &other)
}

fn differing(c: &IdentityComparison) -> Vec<(&'static str, &str)> {
    let all = c.differences();
    all.into_iter()
        .map(|(part, i)| (part, i.name.as_str()))
        .collect()
}

fn find<'a>(items: &'a [Item], name: &str) -> &'a Item {
    items.iter().find(|i| i.name == name).unwrap()
}

#[test]
fn a_record_matches_itself() {
    let c = against(|_| {});
    assert_eq!(differing(&c), []);
    assert_eq!(c.rows.len(), 5);
    assert!(c.only_in_model.is_empty() && c.only_in_other.is_empty());
    // What neither states is not called a match.
    let calibration = find(&c.station, "calibration_record_sha256");
    assert_eq!(calibration.outcome, Outcome::NotStated);
}

#[test]
fn a_recabled_front_end_matches_row_by_row() {
    let c = against(|r| {
        r.identity.setup.channels.reverse();
        for row in &mut r.identity.setup.channels {
            row.channel += 10;
            row.label = format!("again {}", row.label);
        }
        let declared = r.identity.setup.declared.as_mut().unwrap();
        for g in declared.amplifier_gains.iter_mut().flatten() {
            g.channel += 10;
        }
    });
    assert_eq!(differing(&c), []);
    let pairs: Vec<_> = c
        .rows
        .iter()
        .map(|r| (r.model.channel, r.other.channel))
        .collect();
    assert_eq!(pairs, [(1, 11), (2, 12), (3, 13), (4, 14), (5, 15)]);
}

#[test]
fn each_difference_is_named_with_both_values() {
    let c = against(|r| {
        r.identity.design.revision = Some("B".into());
        let rows = &mut r.identity.setup.channels;
        rows[0].sensor.as_mut().unwrap().serial = Some("A9".into());
        rows[1].sensitivity.as_mut().unwrap().mv_per_unit = 101.5;
        let declared = r.identity.setup.declared.as_mut().unwrap();
        declared.mounting.as_mut().unwrap().torque = None;
        declared.amplifier_gains.as_mut().unwrap()[1].setting = "0 dB".into();
    });
    assert_eq!(
        differing(&c),
        [
            ("design", "revision"),
            ("channels", "sensor.serial"),
            ("channels", "sensitivity.mv_per_unit"),
            ("declared", "mounting.torque"),
            ("declared", "amplifier_gains, model channel 5"),
        ]
    );
    let k = find(&c.rows[1].items, "sensitivity.mv_per_unit");
    assert_eq!(
        (k.model.as_deref(), k.other.as_deref()),
        (Some("100"), Some("101.5"))
    );
    assert_eq!(
        find(&c.declared, "mounting.torque").outcome,
        Outcome::OnlyInModel
    );
}

#[test]
fn a_unit_with_no_serial_is_never_the_same_unit() {
    let c = against(|r| r.identity.unit = None);
    assert_eq!(c.unit.outcome, Outcome::OnlyInModel);
    let mut model = golden().identity_record().unwrap();
    model.identity.unit = None;
    assert_eq!(
        compare(&model, &model.clone()).unit.outcome,
        Outcome::NotStated
    );
}

#[test]
fn a_moved_turned_or_unplaced_gauge_does_not_match() {
    let c = against(|r| {
        let rows = &mut r.identity.setup.channels;
        rows[0].direction = Some("Z-".into());
        rows[1].node = Some(999);
        (rows[2].node, rows[2].direction) = (None, None);
    });
    assert_eq!(c.rows.len(), 2);
    let channels = |rows: &[hertzforge_article_model::compare::RowName]| {
        rows.iter().map(|r| r.channel).collect::<Vec<_>>()
    };
    assert_eq!(channels(&c.only_in_model), [1, 2, 3]);
    assert_eq!(channels(&c.only_in_other), [1, 2, 3]);
}
