//! The smallest law file of the `twr-mimo` world: it describes itself, accepts
//! every shape and returns silence on every drive. The law host's tests use it
//! to show that a MIMO TWR law file is recognized by its world.

wit_bindgen::generate!({
    path: "../../../../wit/control-law",
    world: "twr-mimo",
});

use exports::hertzforge::control_law::twr_mimo_law::{self, GuestLaw};
use hertzforge::control_law::mimo_twr_types::{
    MimoTwrInputs, MimoTwrOutputs, MimoTwrSetup, TwrShape,
};
use hertzforge::control_law::types::{Manifest, Param};

struct Minimal;

struct Silence {
    drives: usize,
    record_len: usize,
    segment_len: Option<usize>,
}

impl Silence {
    fn outputs(&self) -> MimoTwrOutputs {
        let len = self.segment_len.unwrap_or(self.record_len);
        MimoTwrOutputs {
            drive: vec![0.0; self.drives * len],
            fault: false,
            values: Vec::new(),
            model_report: None,
        }
    }
}

impl twr_mimo_law::Guest for Minimal {
    type Law = Silence;
}

impl Guest for Minimal {
    fn describe() -> MimoTwrManifest {
        MimoTwrManifest {
            law: Manifest {
                name: "silence".into(),
                version: "0.1.0".into(),
                author: String::new(),
                summary: "Returns silence on every drive.".into(),
                params: Vec::new(),
                diagnostics: Vec::new(),
            },
            shapes: vec![
                TwrShape::Square,
                TwrShape::MoreControlsThanDrives,
                TwrShape::FewerControlsThanDrives,
            ],
            changes_model: false,
            max_record_len: 1 << 20,
            segmented: true,
        }
    }
}

impl GuestLaw for Silence {
    fn new(setup: MimoTwrSetup, _params: Vec<Param>) -> Result<Silence, String> {
        Ok(Silence {
            drives: setup.drives as usize,
            record_len: setup.record_len as usize,
            segment_len: setup.segmenting.map(|s| s.segment_len as usize),
        })
    }

    fn seed(&self, _inputs: MimoTwrInputs) -> Result<MimoTwrOutputs, String> {
        Ok(self.outputs())
    }

    fn iterate(&self, _inputs: MimoTwrInputs) -> Result<MimoTwrOutputs, String> {
        Ok(self.outputs())
    }
}

export!(Minimal);
