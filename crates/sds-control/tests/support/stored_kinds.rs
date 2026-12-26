//! The test each single-shaker module's stored-model cases run, on the one structure and
//! channel table base of [`super::stored_model`].

pub mod random {
    use super::super::stored_model::{self, Kind, BAND, FS, NPTS};
    use serde_json::{json, Value};

    /// Five levels to full level, 8 s at each under it, and no other time that is not the
    /// controller's own.
    pub fn config() -> Value {
        json!({
            "title": "Bracket Random", "article": "Bracket",
            "profile": {"breakpoints": [{"freq_hz": BAND.0, "psd_g2_hz": 1e-3},
                                        {"freq_hz": BAND.1, "psd_g2_hz": 1e-3}],
                        "alarm_db": [3, 3], "abort_db": [9, 9]},
            "acquisition": {"fs_hz": FS, "n_pts": NPTS, "n_avg": 16},
            "schedule": {"mode": "auto", "full_level_s": 24,
                         "levels": [{"db": -12, "dwell_s": 8}, {"db": -9, "dwell_s": 8},
                                    {"db": -6, "dwell_s": 8}, {"db": -3, "dwell_s": 8}, {"db": 0}]},
            "control": {"review_after_sysid": false, "level_ramp_s": 1, "shutdown_ramp_s": 1,
                        "max_lines_out": 60, "pretest": {"averages": 10, "level_db": -20}},
            "limits": [], "feasibility": null
        })
    }

    /// The same, from below the band that was measured.
    pub fn wider() -> Value {
        let mut c = config();
        c["profile"]["breakpoints"][0]["freq_hz"] = json!(100);
        c
    }

    pub static RANDOM: Kind = Kind {
        module: "random",
        config,
        wider,
        rows: stored_model::rows,
        reference: None,
        at_a_level: "engaged",
        first_level_db: -12.0,
        under_way: &["sysid", "engaged", "full_level", "awaiting_review"],
        state: "randomState",
        starts_at_level: true,
    };
}

pub mod mixed {
    use super::super::stored_model::{rows, Kind, BAND, FS, NPTS};
    use serde_json::{json, Value};

    pub const TONE_HZ: f64 = 500.0;
    pub const TONE_G: f64 = 1.0;

    /// Random's own test with one tone on it: five levels to full level, 8 s at each under
    /// it, and no other time that is not the controller's own.
    pub fn config() -> Value {
        let window = json!({"on_s": 0, "off_s": null});
        json!({
            "title": "Bracket Mixed Mode", "article": "Bracket",
            "parts": [
                {"id": "floor", "name": "Floor", "kind": "floor", "enabled": true, "window": window,
                 "breakpoints": [{"freq_hz": BAND.0, "psd_g2_hz": 1e-3},
                                 {"freq_hz": BAND.1, "psd_g2_hz": 1e-3}],
                 "alarm_db": [3, 3], "abort_db": [9, 9]},
                {"id": "t1", "name": "Tone", "kind": "tone", "enabled": true, "window": window,
                 "schedule": {"kind": "fixed", "freq_hz": TONE_HZ, "end": null},
                 "amplitude_g": TONE_G, "alarm_db": [3, 3], "abort_db": [9, 9]}
            ],
            "acquisition": {"fs_hz": FS, "n_pts": NPTS, "n_avg": 16},
            "schedule": {"mode": "auto", "full_level_s": 24,
                         "levels": [{"db": -12, "dwell_s": 8}, {"db": -9, "dwell_s": 8},
                                    {"db": -6, "dwell_s": 8}, {"db": -3, "dwell_s": 8}, {"db": 0}]},
            "control": {"review_after_sysid": false, "level_ramp_s": 1, "shutdown_ramp_s": 1,
                        "max_lines_out": 60, "pretest": {"averages": 10, "level_db": -20}},
            "limits": {"drive_vpk_ceiling": 8, "drive_vpk_abort": 10}, "feasibility": null,
            "exclusion_hz": 16
        })
    }

    /// The same, from below the band that was measured.
    pub fn wider() -> Value {
        let mut c = config();
        c["parts"][0]["breakpoints"][0]["freq_hz"] = json!(100);
        c
    }

    pub static MIXED: Kind = Kind {
        module: "mixed",
        config,
        wider,
        rows,
        reference: None,
        at_a_level: "engaged",
        first_level_db: -12.0,
        under_way: &[
            "sysid",
            "floor_only",
            "engaged",
            "full_level",
            "awaiting_review",
        ],
        state: "mixedState",
        starts_at_level: true,
    };
}

pub mod twr {
    use super::super::plant_row;
    use super::super::stored_model::{Kind, BAND, FS, NPTS};
    use serde_json::{json, Value};

    /// One second of two decaying tones inside the band, 1 g at the most.
    pub fn reference() -> Value {
        let mut text = String::new();
        for i in 0..FS as usize {
            let t = i as f64 / FS;
            let tone = |f: f64, tau: f64, a: f64| {
                a * (-t / tau).exp() * (2.0 * std::f64::consts::PI * f * t).sin()
            };
            let v = tone(330.0, 0.08, 0.6) + tone(700.0, 0.05, 0.4);
            text.push_str(&format!("{v}\n"));
        }
        json!({"text": text, "fs_hz": FS, "name": "field"})
    }

    /// One control, a gauge the run does not control on, and the one shaker.
    pub fn rows() -> Value {
        let mut rows = vec![
            plant_row(1, "control", 1, "X+"),
            plant_row(2, "monitor", 2, "X+"),
        ];
        for r in &mut rows {
            r["channel_type"] = json!("acceleration");
        }
        rows.push(plant_row(3, "drive", 5, "Z+"));
        Value::from(rows)
    }

    pub fn at(mode: &str) -> Value {
        json!({
            "title": "Bracket replication", "article": "Bracket",
            "pads": {"pre": 512, "post": 1024},
            "identification": {"drive_vrms": 0.1, "duration_s": 4, "nfft": NPTS,
                               "band_hz": [BAND.0, BAND.1], "review": false},
            "schedule": {"mode": mode, "levels_db": [-12, -6, 0], "gate_pct": 10},
            "run": {"schedule": "loop", "count": 2},
            "limits": {"drive_vpk_ceiling": 10}
        })
    }

    /// The manual ladder: a run that is ready to play waits there.
    pub fn config() -> Value {
        at("manual")
    }

    pub fn auto() -> Value {
        at("auto")
    }

    pub fn wider() -> Value {
        let mut c = config();
        c["identification"]["band_hz"][0] = json!(100);
        c
    }

    pub static TWR: Kind = Kind {
        module: "twr",
        config,
        wider,
        rows,
        reference: Some(reference),
        at_a_level: "waiting",
        first_level_db: -12.0,
        under_way: &[
            "sysid",
            "waiting",
            "iterating",
            "playing",
            "holding",
            "awaiting_review",
        ],
        state: "twrState",
        starts_at_level: false,
    };
}
