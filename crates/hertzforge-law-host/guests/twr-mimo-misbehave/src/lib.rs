//! A MIMO TWR law that misbehaves on purpose, for the host's and the laws
//! crate's tests. In `ok` mode the seed is a tenth of each drive's ceiling on
//! every sample and every iterate returns the drive in force, with one
//! declared value. The `mode` parameter picks what goes wrong; unless the
//! mode names the constructor or the seed, it goes wrong on `iterate`:
//!
//! - `ok`: nothing.
//! - `new_error`: the constructor refuses the run.
//! - `seed_trap`: the seed panics.
//! - `trap`: panics (a trap, with a message on stderr).
//! - `spin`: loops forever.
//! - `grow`: allocates until memory runs out.
//! - `wrong_drive_count`: one drive record too few.
//! - `wrong_length`: one sample short.
//! - `nan`: a NaN drive sample.
//! - `infinite_value`: an infinite value.
//! - `too_many_values`: nine values.
//! - `undeclared`: a value the manifest does not declare.
//! - `repeated`: the declared value twice.
//! - `model_line_off_grid`: a model report naming a line past the grid.
//! - `model_line_twice`: a model report naming one line twice.
//! - `model_negative_change`: a model report with a change under 0.
//! - `over_ceiling`: the last drive at twice its ceiling, at the middle of
//!   its record (where the controller's rest taper leaves it whole).
//! - `loud_ends`: the drive in force with each drive's first and last sample
//!   set to that drive's peak, so the record starts and ends with a step.
//! - `segment_state`: keeps every segment's drive and returns all it has
//!   kept, so the second segment of a split record answers with two
//!   segments' worth (state kept wrongly between segments).
//! - `law_error`: returns an error.

use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::{export_twr_mimo_law, Params};
use std::hint::black_box;

const MODES: &[&str] = &[
    "ok",
    "new_error",
    "seed_trap",
    "trap",
    "spin",
    "grow",
    "wrong_drive_count",
    "wrong_length",
    "nan",
    "infinite_value",
    "too_many_values",
    "undeclared",
    "repeated",
    "model_line_off_grid",
    "model_line_twice",
    "model_negative_change",
    "over_ceiling",
    "loud_ends",
    "segment_state",
    "law_error",
];

/// The fixture's state.
pub struct Misbehave {
    mode: String,
    controls: usize,
    drives: usize,
    lines: usize,
    ceiling: Vec<f64>,
    calls: u32,
    kept: Vec<Vec<f64>>,
}

fn spin() -> ! {
    let mut x = 0u64;
    loop {
        x = black_box(x.wrapping_add(1));
    }
}

impl Misbehave {
    fn len(&self, inputs: &Inputs) -> usize {
        inputs.len_for(self.controls)
    }

    fn steady(&self, len: usize) -> Vec<f64> {
        self.ceiling
            .iter()
            .flat_map(|c| std::iter::repeat_n(0.1 * c, len))
            .collect()
    }
}

impl TwrMimoLaw for Misbehave {
    fn describe() -> MimoTwrManifest {
        ManifestBuilder::new("misbehaving MIMO TWR fixture", "0.0.0")
            .summary("A test fixture that misbehaves in the way its mode names.")
            .shapes(&ALL_SHAPES)
            .segmented(true)
            .choice("mode", "Mode", "What goes wrong.", MODES, "ok")
            .value("calls", "Calls", "", "Calls so far.")
            .build()
    }

    fn new(setup: Setup, params: Params) -> Result<Self, String> {
        let mode = params.choice("mode")?.to_string();
        if mode == "new_error" {
            return Err("the fixture refused the run on purpose".into());
        }
        Ok(Misbehave {
            mode,
            controls: setup.controls,
            drives: setup.drives,
            lines: setup.lines(),
            ceiling: setup.drive_ceiling_v,
            calls: 0,
            kept: Vec::new(),
        })
    }

    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        if self.mode == "seed_trap" {
            panic!("the fixture panicked in the seed on purpose");
        }
        self.calls += 1;
        Ok(
            Outputs::drive(self.steady(self.len(inputs)))
                .with_value("calls", f64::from(self.calls)),
        )
    }

    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.calls += 1;
        let len = self.len(inputs);
        let mut o = Outputs::drive(inputs.drive_in_force.clone())
            .with_value("calls", f64::from(self.calls));
        let change = |line, relative_change| ModelChange {
            line,
            relative_change,
        };
        match self.mode.as_str() {
            "trap" => panic!("the fixture panicked on purpose"),
            "spin" => spin(),
            "grow" => {
                let mut hoard: Vec<Vec<u8>> = Vec::new();
                loop {
                    hoard.push(vec![1u8; 16 << 20]);
                    black_box(&hoard);
                }
            }
            "wrong_drive_count" => o.drive.truncate((self.drives - 1) * len),
            "wrong_length" => {
                o.drive.pop();
            }
            "nan" => o.drive[0] = f64::NAN,
            "infinite_value" => o.values[0].1 = f64::INFINITY,
            "too_many_values" => o.values = vec![("calls".into(), 1.0); 9],
            "undeclared" => o.values.push(("not_declared".into(), 1.0)),
            "repeated" => o.values.push(("calls".into(), 2.0)),
            "model_line_off_grid" => o.model_report = Some(vec![change(self.lines, 0.1)]),
            "model_line_twice" => o.model_report = Some(vec![change(1, 0.1), change(1, 0.2)]),
            "model_negative_change" => o.model_report = Some(vec![change(1, -0.1)]),
            "over_ceiling" => {
                let mid = (self.drives - 1) * len + len / 2;
                o.drive[mid] = 2.0 * self.ceiling[self.drives - 1];
            }
            "loud_ends" => {
                for rec in o.drive.chunks_mut(len) {
                    let pk = rec.iter().fold(0.0f64, |m, v| m.max(v.abs()));
                    let last = rec.len() - 1;
                    (rec[0], rec[last]) = (pk, -pk);
                }
            }
            "segment_state" => {
                self.kept.push(inputs.drive_in_force.clone());
                o.drive = self.kept.concat();
            }
            "law_error" => return Err("the fixture refused on purpose".into()),
            _ => {}
        }
        Ok(o)
    }
}

export_twr_mimo_law!(Misbehave);
