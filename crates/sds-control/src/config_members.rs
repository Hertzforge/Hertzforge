//! The members a test's configuration takes, for the modules that read theirs member by
//! member: a member nothing reads is refused by its path, and the near one named, rather
//! than left to look as if it were in force (`limits.peak_accel` for `peak_accel_g`).
//!
//! The lists are the protocol's (`schema/protocol.schema.json`, held to it by the tests
//! below). A test kind's members are taken whatever kind the configuration is of: a
//! screen may keep a sweep's end beside a dwell. A null is the default asked for and is
//! not judged. What a law or a shaker record holds is its own reader's to check.
//!
//! Some parts of a saved setup the screens send back as they found them. A member nothing
//! reads there is a warning, not a refusal: the person who opened the setup has no field
//! to take it out with.

use crate::protocol::MethodError;
use crate::table::Item;
use serde_json::Value;

/// What one object of a configuration takes, in an object or in each of a list of them.
pub struct Members {
    /// Members whose value is checked where it is read.
    plain: &'static [&'static str],
    /// Members that are objects, or lists of objects, with members of their own.
    objects: &'static [(&'static str, &'static Members)],
}

const SPECIFICATION: Members = Members {
    plain: &["document", "clause"],
    objects: &[],
};

const RECORD: Members = Members {
    plain: &["streams"],
    objects: &[],
};

const METADATA: Members = Members {
    plain: &["key", "label", "value"],
    objects: &[],
};

const MOVING_MASS: Members = Members {
    plain: &[
        "armature",
        "slip_table",
        "drive_adapter",
        "fixturing",
        "test_article",
    ],
    objects: &[],
};

const SCALE: Members = Members {
    plain: &["by", "value"],
    objects: &[],
};

const WEIGHTS: Members = Members {
    plain: &["channel", "weight"],
    objects: &[],
};

const LAW: Members = Members {
    plain: &["id", "params"],
    objects: &[],
};

const SPACING: Members = Members {
    plain: &["cooling_s", "settling_s", "compute_s"],
    objects: &[],
};

const MONITORS: Members = Members {
    plain: &["channel", "unit", "peak_ceiling", "kind"],
    objects: &[],
};

const SINE_PROFILE: Members = Members {
    plain: &["label", "alarm_db", "abort_db"],
    objects: &[(
        "rows",
        &Members {
            plain: &["freq_hz", "quantity", "value", "alarm_db", "abort_db"],
            objects: &[],
        },
    )],
};

const SWEEP_RATE: Members = Members {
    plain: &["law", "oct_per_min", "hz_per_s"],
    objects: &[],
};

const PULSE_FEASIBILITY: Members = Members {
    plain: &["shaker", "residual_velocity_ips", "residual_disp_in"],
    objects: &[("moving_mass_lb", &MOVING_MASS)],
};

const PULSE_SCHEDULE: Members = Members {
    plain: &[
        "alarms_off_db",
        "aborts_off_db",
        "mode",
        "levels_db",
        "pulses",
        "start_db",
        "advance",
        "max_pulses_per_level",
    ],
    objects: &[],
};

const RANDOM_LIMITS: Members = Members {
    plain: &["channel", "kind"],
    objects: &[(
        "rows",
        &Members {
            plain: &["freq_hz", "ceiling"],
            objects: &[],
        },
    )],
};

const RANDOM_FEASIBILITY: Members = Members {
    plain: &["shaker", "crest_factor"],
    objects: &[("moving_mass_lb", &MOVING_MASS)],
};

pub const RANDOM: Configuration = Configuration {
    members: Members {
        plain: &["title", "operator", "article", "notes"],
        objects: &[
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            (
                "profile",
                &Members {
                    plain: &["alarm_db", "abort_db"],
                    objects: &[
                        (
                            "breakpoints",
                            &Members {
                                plain: &[
                                    "freq_hz",
                                    "psd_g2_hz",
                                    "slope_db_oct",
                                    "alarm_db",
                                    "abort_db",
                                ],
                                objects: &[],
                            },
                        ),
                        ("scale", &SCALE),
                    ],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz", "n_pts", "n_avg"],
                    objects: &[],
                },
            ),
            (
                "schedule",
                &Members {
                    plain: &["alarms_off_db", "aborts_off_db", "mode", "full_level_s"],
                    objects: &[(
                        "levels",
                        &Members {
                            plain: &["db", "dwell_s"],
                            objects: &[],
                        },
                    )],
                },
            ),
            (
                "control",
                &Members {
                    plain: &[
                        "composite",
                        "control_dof",
                        "damping",
                        "max_lines_out",
                        "max_loops_out",
                        "max_sigma",
                        "drive_ceiling_vrms",
                        "drive_abort_vrms",
                        "coherence_floor",
                        "trust_coherence",
                        "trust_h_floor_frac",
                        "review_after_sysid",
                        "soft_start_db",
                        "soft_start_relax_db",
                        "level_ramp_s",
                        "shutdown_ramp_s",
                    ],
                    objects: &[
                        ("weights", &WEIGHTS),
                        (
                            "pretest",
                            &Members {
                                plain: &[
                                    "averages",
                                    "level_db",
                                    "max_vrms",
                                    "start_vrms",
                                    "shaped",
                                ],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            ("limits", &RANDOM_LIMITS),
            ("feasibility", &RANDOM_FEASIBILITY),
        ],
    },
    carried: &["feasibility.moving_mass_lb"],
};

pub const SINE: Configuration = Configuration {
    members: Members {
        plain: &["title", "operator", "article", "notes", "capture"],
        objects: &[
            (
                "profile",
                &Members {
                    plain: &["label", "alarm_db", "abort_db"],
                    objects: &[
                        (
                            "rows",
                            &Members {
                                plain: &["freq_hz", "quantity", "value", "alarm_db", "abort_db"],
                                objects: &[],
                            },
                        ),
                        ("scale", &SCALE),
                    ],
                },
            ),
            (
                "test",
                &Members {
                    plain: &[
                        "kind",
                        "band_hz",
                        "start_hz",
                        "direction",
                        "path",
                        "freq_hz",
                        "steps_per_octave",
                        "spacing",
                        "level_db",
                        "tracking_bw_hz",
                        "settle_k",
                        "dwell_mode",
                    ],
                    objects: &[
                        ("rate", &SWEEP_RATE),
                        (
                            "end",
                            &Members {
                                plain: &["seconds", "cycles", "sweeps", "duration_s"],
                                objects: &[],
                            },
                        ),
                        (
                            "dwell",
                            &Members {
                                plain: &["seconds", "cycles"],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz", "tick_ms"],
                    objects: &[],
                },
            ),
            (
                "schedule",
                &Members {
                    plain: &[
                        "alarms_off_db",
                        "aborts_off_db",
                        "mode",
                        "levels_db",
                        "start_db",
                    ],
                    objects: &[
                        (
                            "per_level",
                            &Members {
                                plain: &["sweeps", "seconds"],
                                objects: &[],
                            },
                        ),
                        (
                            "full_level",
                            &Members {
                                plain: &["sweeps", "seconds"],
                                objects: &[],
                            },
                        ),
                        (
                            "holds",
                            &Members {
                                plain: &["sweeps", "seconds"],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            (
                "identification",
                &Members {
                    plain: &[
                        "level_db",
                        "gate_coherence",
                        "trust_coherence",
                        "trust_h_floor_frac",
                        "review",
                    ],
                    objects: &[],
                },
            ),
            (
                "control",
                &Members {
                    plain: &[
                        "composite",
                        "law_budget",
                        "law_misses",
                        "max_step_db",
                        "max_rise_db_per_s",
                        "divergence_s",
                        "fault_debounce_ticks",
                    ],
                    objects: &[
                        ("weights", &WEIGHTS),
                        (
                            "tracking",
                            &Members {
                                plain: &["kind", "hz", "pct", "max_hz"],
                                objects: &[],
                            },
                        ),
                        ("law", &LAW),
                    ],
                },
            ),
            (
                "limits",
                &Members {
                    plain: &["drive_vpk_ceiling", "drive_vpk_abort", "kinematic_monitor"],
                    objects: &[
                        (
                            "channels",
                            &Members {
                                plain: &["channel", "shared_name"],
                                objects: &[("profile", &SINE_PROFILE)],
                            },
                        ),
                        (
                            "notch",
                            &Members {
                                plain: &["drive_floor", "smoothing_ticks", "release_ramp_db_per_s"],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            (
                "cola",
                &Members {
                    plain: &["enabled", "volts_pk", "waveform"],
                    objects: &[],
                },
            ),
            (
                "feasibility",
                &Members {
                    plain: &["shaker"],
                    objects: &[("moving_mass_lb", &MOVING_MASS)],
                },
            ),
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            ("metadata", &METADATA),
        ],
    },
    carried: &[
        "test",
        "schedule.holds",
        "schedule.per_level",
        "schedule.full_level",
        "identification",
        "limits.notch",
        "cola",
        "feasibility.moving_mass_lb",
    ],
};

pub const CLASSICAL_SHOCK: Configuration = Configuration {
    members: Members {
        plain: &["title", "operator", "article", "notes", "capture"],
        objects: &[
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            (
                "pulse",
                &Members {
                    plain: &[
                        "rise_frac",
                        "fall_frac",
                        "shape",
                        "amplitude_g",
                        "duration_ms",
                        "polarity",
                    ],
                    objects: &[
                        ("scale", &SCALE),
                        (
                            "compensation",
                            &Members {
                                plain: &["shape", "pre_frac", "post_frac", "symmetric"],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            (
                "standard",
                &Members {
                    plain: &["name", "tolerance_abort", "overshoot_abort"],
                    objects: &[],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz", "pvss"],
                    objects: &[(
                        "srs",
                        &Members {
                            plain: &["f_lo_hz", "f_hi_hz", "bands_per_octave", "band_tol_db"],
                            objects: &[],
                        },
                    )],
                },
            ),
            ("schedule", &PULSE_SCHEDULE),
            ("spacing", &SPACING),
            (
                "identification",
                &Members {
                    plain: &[
                        "level_db",
                        "drive_vrms",
                        "duration_s",
                        "nfft",
                        "band_hz",
                        "min_mean_coherence",
                        "review",
                    ],
                    objects: &[],
                },
            ),
            (
                "control",
                &Members {
                    plain: &[
                        "band_hz",
                        "coherence_floor",
                        "tikhonov_floor",
                        "ref_floor_db",
                        "min_band_energy",
                        "law_budget",
                        "law_misses",
                        "max_pulses",
                        "max_peak_rise_db",
                        "max_bin_rise_db",
                        "first_drive_ratio",
                        "divergence_pulses",
                    ],
                    objects: &[("law", &LAW)],
                },
            ),
            (
                "limits",
                &Members {
                    plain: &["drive_vpk_ceiling", "drive_vpk_abort", "peak_accel_g"],
                    objects: &[("monitors", &MONITORS)],
                },
            ),
            ("feasibility", &PULSE_FEASIBILITY),
            (
                "train",
                &Members {
                    plain: &["count", "spacing_s"],
                    objects: &[],
                },
            ),
            (
                "gunfire",
                &Members {
                    plain: &["rounds_per_min", "rounds"],
                    objects: &[],
                },
            ),
            ("metadata", &METADATA),
        ],
    },
    carried: &[
        "pulse.compensation",
        "acquisition.srs",
        "spacing",
        "identification",
        "control",
        "limits.monitors",
        "feasibility.moving_mass_lb",
        "train",
        "metadata",
    ],
};

pub const SRS: Configuration = Configuration {
    members: Members {
        plain: &["title", "operator", "article", "notes", "capture"],
        objects: &[
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            (
                "target",
                &Members {
                    plain: &["kind", "accel_g", "points"],
                    objects: &[("scale", &SCALE)],
                },
            ),
            (
                "bands",
                &Members {
                    plain: &["f_lo_hz", "f_hi_hz", "bands_per_octave", "q"],
                    objects: &[],
                },
            ),
            (
                "synthesis",
                &Members {
                    plain: &["engine", "max_iters", "tol_db", "max_gain_db_per_iter"],
                    objects: &[(
                        "components",
                        &Members {
                            plain: &["engine"],
                            objects: &[(
                                "rows",
                                &Members {
                                    plain: &[
                                        "freq_hz",
                                        "amplitude_g",
                                        "half_cycles",
                                        "delay_s",
                                        "zeta",
                                        "polarity",
                                    ],
                                    objects: &[],
                                },
                            )],
                        },
                    )],
                },
            ),
            (
                "envelope",
                &Members {
                    plain: &["alarm_db", "abort_db"],
                    objects: &[(
                        "per_band",
                        &Members {
                            plain: &["alarm_db", "abort_db"],
                            objects: &[],
                        },
                    )],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz", "ring_out_s", "pvss"],
                    objects: &[],
                },
            ),
            ("schedule", &PULSE_SCHEDULE),
            ("spacing", &SPACING),
            (
                "identification",
                &Members {
                    plain: &[
                        "excitation",
                        "level_db",
                        "max_vpk",
                        "nfft",
                        "h_floor_frac",
                        "min_mean_coherence",
                        "review",
                    ],
                    objects: &[],
                },
            ),
            (
                "control",
                &Members {
                    plain: &["law_budget", "law_misses", "max_pulses", "max_gain_rise_db"],
                    objects: &[("law", &LAW)],
                },
            ),
            (
                "limits",
                &Members {
                    plain: &[
                        "drive_vpk_ceiling",
                        "drive_vpk_abort",
                        "peak_accel_g",
                        "abort_factor",
                    ],
                    objects: &[
                        ("monitors", &MONITORS),
                        (
                            "kinematic",
                            &Members {
                                plain: &["accel_g", "velocity_ips", "disp_pp_in"],
                                objects: &[],
                            },
                        ),
                    ],
                },
            ),
            (
                "limit_channels",
                &Members {
                    plain: &["headroom_db"],
                    objects: &[(
                        "channels",
                        &Members {
                            plain: &["channel"],
                            objects: &[
                                (
                                    "bound",
                                    &Members {
                                        plain: &["kind", "accel_g", "bounds_g"],
                                        objects: &[],
                                    },
                                ),
                                (
                                    "frf",
                                    &Members {
                                        plain: &["freqs_hz", "mag"],
                                        objects: &[],
                                    },
                                ),
                            ],
                        },
                    )],
                },
            ),
            ("feasibility", &PULSE_FEASIBILITY),
            ("metadata", &METADATA),
        ],
    },
    carried: &[
        "synthesis.components.rows",
        "acquisition",
        "spacing",
        "identification",
        "control",
        "limits.monitors",
        "limits.kinematic",
        "feasibility.moving_mass_lb",
        "metadata",
    ],
};

pub const TWR: Configuration = Configuration {
    members: Members {
        plain: &["title", "operator", "article", "notes", "capture"],
        objects: &[
            (
                "reference",
                &Members {
                    plain: &["sha256", "path"],
                    objects: &[],
                },
            ),
            (
                "prep",
                &Members {
                    plain: &[
                        "auto_resample",
                        "detrend",
                        "highpass_hz",
                        "scale",
                        "taper_frac",
                    ],
                    objects: &[],
                },
            ),
            (
                "section",
                &Members {
                    plain: &["start", "len"],
                    objects: &[],
                },
            ),
            (
                "pads",
                &Members {
                    plain: &["pre", "post"],
                    objects: &[],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz"],
                    objects: &[],
                },
            ),
            (
                "identification",
                &Members {
                    plain: &[
                        "excitation",
                        "drive_vrms",
                        "duration_s",
                        "nfft",
                        "band_hz",
                        "min_mean_coherence",
                        "review",
                    ],
                    objects: &[],
                },
            ),
            (
                "inverse",
                &Members {
                    plain: &["tikhonov_floor", "coherence_floor"],
                    objects: &[],
                },
            ),
            (
                "correction",
                &Members {
                    plain: &["band_hz", "ref_floor_db", "min_band_energy"],
                    objects: &[],
                },
            ),
            (
                "control",
                &Members {
                    plain: &[
                        "law_budget",
                        "law_misses",
                        "max_peak_rise_db",
                        "max_bin_rise_db",
                        "first_drive_ratio",
                        "alignment_frames",
                    ],
                    objects: &[("law", &LAW)],
                },
            ),
            (
                "schedule",
                &Members {
                    plain: &[
                        "alarms_off_db",
                        "aborts_off_db",
                        "mode",
                        "levels_db",
                        "gate_pct",
                        "max_iterations",
                        "on_gate_fail",
                    ],
                    objects: &[],
                },
            ),
            (
                "run",
                &Members {
                    plain: &["schedule", "count", "duration_s"],
                    objects: &[],
                },
            ),
            (
                "adaptation",
                &Members {
                    plain: &["during_playback"],
                    objects: &[],
                },
            ),
            (
                "limits",
                &Members {
                    plain: &[
                        "drive_vpk_ceiling",
                        "drive_clip_vpk",
                        "drive_vrms_limit",
                        "response_rms_limit",
                        "envelope_alarm_frac",
                        "envelope_abort_frac",
                        "envelope_debounce_samples",
                        "divergence_plays",
                        "divergence_rise_frac",
                    ],
                    objects: &[],
                },
            ),
            (
                "feasibility",
                &Members {
                    plain: &[
                        "peak_accel",
                        "peak_velocity_ips",
                        "disp_pkpk_in",
                        "kinematics_hp_hz",
                    ],
                    objects: &[],
                },
            ),
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            ("metadata", &METADATA),
        ],
    },
    carried: &[
        "prep",
        "pads",
        "identification",
        "inverse",
        "correction",
        "control",
        "adaptation",
        "limits",
        "feasibility",
        "metadata",
    ],
};

pub const MIXED: Configuration = Configuration {
    members: Members {
        plain: &[
            "title",
            "exclusion_hz",
            "operator",
            "article",
            "notes",
            "capture",
        ],
        objects: &[
            (
                "parts",
                &Members {
                    plain: &[
                        "id",
                        "name",
                        "kind",
                        "enabled",
                        "amplitude_g",
                        "level_g2_hz",
                        "width_hz",
                        "width_share",
                        "alarm_db",
                        "abort_db",
                    ],
                    objects: &[
                        (
                            "window",
                            &Members {
                                plain: &["on_s", "off_s"],
                                objects: &[],
                            },
                        ),
                        (
                            "breakpoints",
                            &Members {
                                plain: &[
                                    "freq_hz",
                                    "psd_g2_hz",
                                    "slope_db_oct",
                                    "alarm_db",
                                    "abort_db",
                                ],
                                objects: &[],
                            },
                        ),
                        (
                            "schedule",
                            &Members {
                                plain: &[
                                    "kind",
                                    "freq_hz",
                                    "band_hz",
                                    "start_hz",
                                    "direction",
                                    "of",
                                    "ratio",
                                ],
                                objects: &[
                                    (
                                        "end",
                                        &Members {
                                            plain: &["seconds", "cycles", "sweeps", "duration_s"],
                                            objects: &[],
                                        },
                                    ),
                                    ("rate", &SWEEP_RATE),
                                ],
                            },
                        ),
                        ("profile", &SINE_PROFILE),
                    ],
                },
            ),
            (
                "acquisition",
                &Members {
                    plain: &["fs_hz", "n_pts", "n_avg", "tick_ms"],
                    objects: &[],
                },
            ),
            (
                "schedule",
                &Members {
                    plain: &["alarms_off_db", "aborts_off_db", "mode", "full_level_s"],
                    objects: &[(
                        "levels",
                        &Members {
                            plain: &["db", "dwell_s"],
                            objects: &[],
                        },
                    )],
                },
            ),
            (
                "control",
                &Members {
                    plain: &[
                        "composite",
                        "control_dof",
                        "damping",
                        "max_lines_out",
                        "max_loops_out",
                        "max_sigma",
                        "drive_ceiling_vrms",
                        "drive_abort_vrms",
                        "coherence_floor",
                        "trust_coherence",
                        "trust_h_floor_frac",
                        "review_after_sysid",
                        "soft_start_db",
                        "soft_start_relax_db",
                        "level_ramp_s",
                        "shutdown_ramp_s",
                        "part_ramp_s",
                        "floor_settle_s",
                    ],
                    objects: &[
                        ("weights", &WEIGHTS),
                        (
                            "pretest",
                            &Members {
                                plain: &[
                                    "averages",
                                    "level_db",
                                    "max_vrms",
                                    "start_vrms",
                                    "shaped",
                                ],
                                objects: &[],
                            },
                        ),
                        (
                            "tracking",
                            &Members {
                                plain: &["kind", "hz", "pct", "max_hz"],
                                objects: &[],
                            },
                        ),
                        (
                            "law",
                            &Members {
                                plain: &[],
                                objects: &[("floor", &LAW), ("tones", &LAW)],
                            },
                        ),
                        (
                            "law_guards",
                            &Members {
                                plain: &[],
                                objects: &[
                                    (
                                        "floor",
                                        &Members {
                                            plain: &["law_budget", "law_misses", "max_change_db"],
                                            objects: &[],
                                        },
                                    ),
                                    (
                                        "tones",
                                        &Members {
                                            plain: &[
                                                "law_budget",
                                                "law_misses",
                                                "max_step_db",
                                                "max_rise_db_per_s",
                                                "divergence_s",
                                                "fault_debounce_ticks",
                                            ],
                                            objects: &[],
                                        },
                                    ),
                                ],
                            },
                        ),
                    ],
                },
            ),
            (
                "limits",
                &Members {
                    plain: &["drive_vpk_ceiling", "drive_vpk_abort", "kinematic_monitor"],
                    objects: &[("channels", &RANDOM_LIMITS)],
                },
            ),
            ("feasibility", &RANDOM_FEASIBILITY),
            ("specification", &SPECIFICATION),
            ("record", &RECORD),
            ("metadata", &METADATA),
        ],
    },
    carried: &["control.law_guards", "feasibility.moving_mass_lb"],
};

/// A module's configuration.
pub struct Configuration {
    members: Members,
    /// The parts a screen sends back as the saved setup holds them, with all in them.
    carried: &'static [&'static str],
}

impl Configuration {
    /// Every member of `config` that nothing reads: `bad_params` for the first one a
    /// person can take out, and a warning for each of the others.
    pub fn check(&self, config: &Value) -> Result<Vec<Item>, MethodError> {
        let mut unread = Vec::new();
        self.members.unread(config, "", &mut unread);
        let carried = |path: &str| {
            let plain = path
                .split('[')
                .map(|p| p.split_once(']').map_or(p, |(_, rest)| rest));
            let plain = plain.collect::<String>();
            self.carried.iter().any(|c| {
                plain
                    .strip_prefix(c)
                    .is_some_and(|rest| rest.starts_with('.'))
            })
        };
        let (warned, refused): (Vec<_>, Vec<_>) =
            unread.into_iter().partition(|(at, _)| carried(at));
        if let Some((at, message)) = refused.into_iter().next() {
            return Err(MethodError::bad_params(&format!("config.{at}"), message));
        }
        Ok(warned
            .into_iter()
            .map(|(at, message)| {
                Item::field("member_unknown", at, format!("Not in force: {message}"))
            })
            .collect())
    }
}

impl Members {
    fn names(&self) -> Vec<&'static str> {
        let objects = self.objects.iter().map(|(k, _)| *k);
        self.plain.iter().copied().chain(objects).collect()
    }

    /// The members of `v`, the value at `path`, that are not taken: each one's path and
    /// what is said of it. A value of another type is left to the parse, which names it.
    fn unread(&self, v: &Value, path: &str, out: &mut Vec<(String, String)>) {
        match v {
            Value::Array(list) => {
                for (i, x) in list.iter().enumerate() {
                    self.unread(x, &format!("{path}[{i}]"), out);
                }
            }
            Value::Object(m) => {
                for (k, x) in m.iter().filter(|(_, x)| !x.is_null()) {
                    let at = if path.is_empty() {
                        k.clone()
                    } else {
                        format!("{path}.{k}")
                    };
                    if let Some((_, members)) = self.objects.iter().find(|(name, _)| name == k) {
                        members.unread(x, &at, out);
                    } else if !self.plain.contains(&k.as_str()) {
                        let of = if path.is_empty() {
                            "the configuration"
                        } else {
                            path
                        };
                        let end = meant(k, &self.names());
                        out.push((at, format!("\"{k}\" is not a member of {of}{end}")));
                    }
                }
            }
            _ => {}
        }
    }
}

/// The end of a refusal of the member `k`: the one of `taken` it is near, or all of them.
pub fn meant(k: &str, taken: &[&str]) -> String {
    match near(k, taken) {
        Some(name) => format!("; did you mean \"{name}\"?"),
        None => format!(
            "; it takes {}.",
            taken
                .iter()
                .map(|t| format!("\"{t}\""))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// The one of `taken` that `k` is a slip of: a few letters off, or the same words with an
/// ending more or less. `None` when none is, or when two are as near.
pub fn near<'a>(k: &str, taken: &[&'a str]) -> Option<&'a str> {
    let k = k.to_ascii_lowercase();
    let only = |names: Vec<&'a str>| (names.len() == 1).then(|| names[0]);
    let least = taken.iter().map(|t| edits(&k, t)).min()?;
    if least <= (k.len() / 4).max(1) {
        return only(
            taken
                .iter()
                .copied()
                .filter(|t| edits(&k, t) == least)
                .collect(),
        );
    }
    only(
        taken
            .iter()
            .copied()
            .filter(|t| t.len().min(k.len()) >= 4 && (t.starts_with(&k) || k.starts_with(t)))
            .collect(),
    )
}

/// The letters to add, drop, change or swap with the next to make `a` into `b`.
fn edits(a: &str, b: &str) -> usize {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let mut d = vec![vec![0; b.len() + 1]; a.len() + 1];
    for i in 0..=a.len() {
        for j in 0..=b.len() {
            d[i][j] = if i == 0 || j == 0 {
                i + j
            } else {
                let change = d[i - 1][j - 1] + usize::from(a[i - 1] != b[j - 1]);
                let least = change.min(d[i - 1][j] + 1).min(d[i][j - 1] + 1);
                let swapped = i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1];
                if swapped {
                    least.min(d[i - 2][j - 2] + 1)
                } else {
                    least
                }
            };
        }
    }
    d[a.len()][b.len()]
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

    fn paths(m: &Members, at: &str, out: &mut BTreeSet<String>) {
        out.extend(m.names().iter().map(|k| format!("{at}.{k}")));
        for (k, inner) in m.objects {
            paths(inner, &format!("{at}.{k}"), out);
        }
    }

    /// The members the schema gives at `s`, lists and alternatives seen through.
    fn described(s: &Value, defs: &Value, at: &str, out: &mut BTreeSet<String>) {
        if let Some(r) = s["$ref"].as_str() {
            described(&defs[r.rsplit('/').next().unwrap()], defs, at, out);
        }
        for k in ["oneOf", "anyOf", "allOf"] {
            for x in s[k].as_array().into_iter().flatten() {
                described(x, defs, at, out);
            }
        }
        for k in ["then", "else", "items"] {
            if s[k].is_object() {
                described(&s[k], defs, at, out);
            }
        }
        for (k, x) in s["properties"].as_object().into_iter().flatten() {
            let path = format!("{at}.{k}");
            described(x, defs, &path, out);
            out.insert(path);
        }
    }

    /// What is taken is what the protocol describes, for each configuration the schema
    /// closes: a member added to one and not to the other is found here, not by a person
    /// whose setup is refused.
    #[test]
    fn the_members_are_the_protocols() {
        let text = include_str!("../../../schema/protocol.schema.json");
        let schema: Value = serde_json::from_str(text).unwrap();
        for (def, c) in [
            ("randomConfig", &RANDOM),
            ("sineConfig", &SINE),
            ("shockConfig", &CLASSICAL_SHOCK),
            ("srsConfig", &SRS),
            ("twrConfig", &TWR),
        ] {
            let (mut ours, mut protocols) = (BTreeSet::new(), BTreeSet::new());
            paths(&c.members, "", &mut ours);
            described(&schema["$defs"][def], &schema["$defs"], "", &mut protocols);
            // Refused in words of its own where it is read.
            ours.remove(".capture");
            let missing: Vec<_> = protocols.difference(&ours).collect();
            assert!(missing.is_empty(), "{def}: not taken: {missing:?}");
            let more: Vec<_> = ours.difference(&protocols).collect();
            assert!(more.is_empty(), "{def}: not in the protocol: {more:?}");
        }
    }

    /// Every part a screen carries through is a part there is.
    #[test]
    fn the_carried_parts_are_parts_of_the_configuration() {
        for c in [&RANDOM, &SINE, &MIXED, &CLASSICAL_SHOCK, &SRS, &TWR] {
            let mut all = BTreeSet::new();
            paths(&c.members, "", &mut all);
            for part in c.carried {
                assert!(all.contains(&format!(".{part}")), "{part}");
            }
        }
    }

    #[test]
    fn the_near_member_is_named_only_when_there_is_one() {
        let taken = [
            "peak_accel_g",
            "drive_vpk_ceiling",
            "drive_vpk_abort",
            "on_s",
            "of",
        ];
        assert_eq!(near("peak_accel", &taken), Some("peak_accel_g"));
        assert_eq!(near("Drive_Vpk_Abort", &taken), Some("drive_vpk_abort"));
        assert_eq!(near("drive_vpk_abrot", &taken), Some("drive_vpk_abort"));
        assert_eq!(near("drive_vpk", &taken), None);
        assert_eq!(near("colour", &taken), None);
        assert_eq!(near("level_d", &["level_a", "level_b"]), None);
    }
}
