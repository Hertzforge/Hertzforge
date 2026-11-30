//! `paired`: each drive corrected from one control through that pair's own
//! response. The MIMO TWR law a contributor starts from.
//!
//! What it does, in the terms of a test you would run by hand: pair every
//! shaker with one control accelerometer, and between plays correct each
//! shaker's drive from its own control's error alone, as if the other
//! shakers were not there. Per record line `f` in the band, with `i` the
//! control paired with drive `j`:
//!
//! ```text
//! first drive   D_j  = s R_i G_ij                    s = 10^(start_scale_db / 20)
//! next drive    D_j += g (R_i - Y_i) G_ij            g = gain
//!               G_ij = conj(H_ij) / (|H_ij|^2 + eps_j)
//!               eps_j = (floor x max over the band of |H_ij|)^2
//! ```
//!
//! `H_ij` is the identification's response at control `i` to drive `j`
//! (EU per volt), interpolated from the identification's grid to the line.
//! `G_ij` is its inverse with a floor, so a line where the pair barely
//! responds (an anti-resonance) is not driven hard. Where control `i` is not
//! trusted on a line (its coherence was under the floor) drive `j` is held.
//!
//! What it is not: it ignores cross-coupling. Where one shaker moves several
//! controls the pairs fight each other and it does not converge. That is its
//! stated limit, and the built-in `matrix` law is the answer for a coupled
//! structure. It accepts a square setup and a tall one (more controls than
//! shakers; the unpaired controls are watched, not controlled) and its
//! manifest refuses a wide one, where two shakers would share a control.
//!
//! Everything here is at full level: the controller scales the drive to each
//! rung of its ladder and hands the response back referred to full level.
//! The controller also checks every drive this law returns (its length, that
//! every sample is finite, each shaker's ceiling, how fast it grows) before
//! anything is played. The growth limits below are the law's own and come
//! from the SDK's line walk.
//!
//! The same mathematics is the controller's built-in `paired`; its tests
//! hold this file to the built-in law's drive within 1e-12.

use hertzforge_law_sdk::twr_mimo::lines::LineWalk;
use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::Params;

/// The law, built once per run after the identification.
pub struct Paired {
    /// The model on its grid, the rate, the band and the control weights.
    walk: LineWalk,
    /// For each drive, the control it is paired with.
    pairing: Vec<usize>,
    /// For each drive, its pair's floor `eps_j`.
    eps: Vec<f64>,
    gain: f64,
    start_scale: f64,
    limits: GrowthLimits,
}

impl Paired {
    /// `scale x x_i G_ij` for every drive `j` whose control `i` is trusted
    /// on this line (`w[i] > 0`). Returns whether any drive was set.
    fn line(&self, h: &[C64], w: &[f64], x: &[C64], scale: f64, out: &mut [C64]) -> bool {
        let m = self.walk.drives();
        let mut any = false;
        for (j, &i) in self.pairing.iter().enumerate() {
            if w[i] == 0.0 {
                continue;
            }
            let hij = h[i * m + j]; // row i (control), column j (drive)
            out[j] = x[i] * hij.conj() / (hij.norm_sqr() + self.eps[j]) * scale;
            any = true;
        }
        any
    }
}

impl TwrMimoLaw for Paired {
    fn describe() -> MimoTwrManifest {
        ManifestBuilder::new("paired", "0.1.0")
            .author("Hertzforge contributors")
            .summary(
                "Corrects each drive between plays from one paired control through that pair's \
                 own response, G = conj(H) / (|H|^2 + eps), with no cross terms. Square and tall \
                 setups; a setup with more drives than controls is refused. Its limit: on a \
                 structure whose drives couple strongly into each other's controls the pairs \
                 work against each other and it does not converge.",
            )
            // Square and tall only: on a wide setup two drives would share a control.
            .shapes(&[Shape::Square, Shape::Tall])
            // It keeps the identification's model for the whole run.
            .changes_model(false)
            // Each call works on the span it is given, so a long record may be
            // split into segments.
            .segmented(true)
            .number(
                "gain",
                "Gain",
                "",
                "The share of each play's correction applied to the next drive, 0.05 to 1. Lower \
                 is slower and more forgiving of an identification error.",
                0.05,
                1.0,
                0.01,
                0.5,
            )
            .number(
                "floor",
                "Pair floor",
                "",
                "eps of each pair as a fraction of that pair's largest response in the band, \
                 squared, 0.01 to 0.3.",
                0.01,
                0.3,
                0.01,
                0.05,
            )
            .choice(
                "pairing",
                "Pairing",
                "Which control each drive is paired with: `in_order` pairs drive j with control \
                 j; `spread` pairs drive j with control j x controls / drives, spreading the \
                 drives over the controls of a tall setup. The same on a square setup.",
                &["in_order", "spread"],
                "spread",
            )
            .number(
                "start_scale_db",
                "First drive scale",
                "dB",
                "The first drive's back-off from the model's inverse of the reference, dB.",
                -12.0,
                0.0,
                0.5,
                0.0,
            )
            .number(
                "max_db_per_play",
                "Line growth limit",
                "dB",
                "The most a line's drive may grow in one play, dB, across the drives together.",
                1.0,
                9.0,
                0.5,
                6.0,
            )
            .number(
                "max_peak_db_per_play",
                "Peak growth limit",
                "dB",
                "The most each drive's peak may grow in one play, dB.",
                1.0,
                12.0,
                0.5,
                6.0,
            )
            .number(
                "growth_floor_db",
                "Growth floor",
                "dB",
                "How far under the drive's largest line a line may always grow to, dB, so a \
                 line the mask has just admitted is not held at zero.",
                10.0,
                120.0,
                1.0,
                40.0,
            )
            .value(
                CORRECTED_LINES,
                "Lines corrected",
                "",
                "Record lines the law changed on this call.",
            )
            .value(
                CLAMPED_LINES,
                "Lines clamped",
                "",
                "Record lines whose growth hit the line growth limit on this call.",
            )
            .value(
                PEAK_SCALE,
                "Peak scale",
                "",
                "The smallest factor a drive's step was scaled by to meet the peak growth \
                 limit, 1 where none was.",
            )
            .value(
                DROPPED_LINES,
                "Lines dropped",
                "",
                "Record lines in the band the law left uncorrected on this call because the \
                 identification's matrix there gives no inverse; the drive in force is kept there.",
            )
            .build()
    }

    fn new(setup: Setup, params: Params) -> Result<Self, String> {
        let (n, m) = (setup.controls, setup.drives);
        // The manifest already refuses a wide setup; say so if one arrives.
        if m > n {
            return Err("paired does not accept more drives than controls".into());
        }
        // The walk checks the model, the rate, the band and the weights.
        let walk = LineWalk::new(&setup.model, &setup.context()).map_err(|r| r.to_string())?;
        let pairing: Vec<usize> = match params.choice("pairing")? {
            "spread" => (0..m).map(|j| j * n / m).collect(),
            _ => (0..m).collect(),
        };
        // Each pair's floor, from its largest response on the grid in the band.
        let floor = params.number("floor")?;
        let mut hmax = vec![0.0f64; m];
        let mut h = vec![C64::new(0.0, 0.0); n * m];
        for (k, _) in walk.band_grid_lines() {
            walk.grid().response_on_grid(k, &mut h);
            for (j, &i) in pairing.iter().enumerate() {
                hmax[j] = hmax[j].max(h[i * m + j].norm());
            }
        }
        if let Some(j) = hmax.iter().position(|v| *v <= 0.0) {
            return Err(format!(
                "drive {j} has no response at its paired control inside the band"
            ));
        }
        let eps = hmax.iter().map(|v| (floor * v) * (floor * v)).collect();
        Ok(Paired {
            walk,
            pairing,
            eps,
            gain: params.number("gain")?,
            start_scale: 10f64.powf(params.number("start_scale_db")? / 20.0),
            limits: GrowthLimits {
                max_db_per_play: params.number("max_db_per_play")?,
                max_peak_db_per_play: params.number("max_peak_db_per_play")?,
                floor_db: params.number("growth_floor_db")?,
            },
        })
    }

    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        // On each line: D = s R_i G_ij (the walk applies the scale s).
        let step = self
            .walk
            .seed(&inputs.reference, self.start_scale, |_, h, w, r, d| {
                Ok(self.line(h, w, r, 1.0, d))
            })
            .map_err(|r| r.to_string())?;
        Ok(Outputs::from_step_with_dropped(step))
    }

    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        // On each line: D += g (R_i - Y_i) G_ij, from the drive that played.
        let g = self.gain;
        let step = self
            .walk
            .iterate(
                &self.limits,
                &inputs.reference,
                &inputs.response,
                &inputs.drive_in_force,
                |_, h, w, e, d| Ok(self.line(h, w, e, g, d)),
            )
            .map_err(|r| r.to_string())?;
        Ok(Outputs::from_step_with_dropped(step))
    }
}
