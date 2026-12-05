//! `followed`: `matrix` whose model follows the plays.
//!
//! After each play the model on the identification grid is moved toward
//! what the play measured, then `matrix`'s step is taken through the new
//! model's regularized inverse (Tikhonov, the floor recomputed from the new
//! model as `matrix` sets it from the model it is given). Two estimates, each
//! where it is sound, both only from plays at the rung being played:
//!
//! - **One play**, on the grid lines inside the band where the play's drives
//!   are independent enough. Over Hann-windowed, half-overlapped segments of
//!   the grid's own length (`2 x (lines - 1)` frames) the drive and response
//!   spectral matrices `G_dd` and `G_yd` are averaged, and where the
//!   condition number of `G_dd` is at most `condition_limit` the play's
//!   response is `H_play = G_yd G_dd^-1`. Each control's row moves toward
//!   it, `H <- (1 - w c) H + w c H_play`, `c` that control's multiple
//!   coherence in the play, 0 under the trust floor: the setup's coherence
//!   floor (the one the trust mask was drawn at,
//!   [`FollowedLaw::with_trust_floor`]), or [`DEFAULT_TRUST_FLOOR`] where the
//!   setup states none. Not on a line
//!   where the play's drive is within the noise: the drive's power there
//!   (the trace of `G_dd`) must be more than `noise_multiple` times the
//!   drive noise in amplitude, the same test the two-play estimate makes.
//!   The research testbed has no such test (its references fill the band);
//!   without it a reference with an empty line moves the model there by
//!   the ratio of two noises.
//! - **Two plays at one rung**, on the grid lines the first refused for
//!   conditioning or for the drive's level, where the change of drive between the two plays is more
//!   than `noise_multiple` times the drive noise: with `dD` (drives by q)
//!   and `dY` (controls by q) the changes of the drive and response spectra
//!   over the q record lines nearest the grid line,
//!   `H <- H + w (dY - H dD) dD^H (dD dD^H + delta I)^-1`, a regularized
//!   least-squares form of the secant update.
//!
//! `w` is `update_ratio` (0 to 0.5). The drive noise per record line is the
//! response noise referred to full level, doubled for a difference of two
//! plays and referred to the drive through the model's largest singular
//! value at the grid line: `sigma_dn^2 = 2 N sigma^2 / (a s_max)^2`, `N` the
//! transform's length, `a` the rung's amplitude factor and `sigma` the
//! measurement noise, `noise_db` under the reference's rms (the setup does
//! not state the noise, so the law is told it). `delta = q sigma_dn^2`, and
//! the update is made where the drive change's norm over the q lines is
//! over `noise_multiple x sqrt(q) x sigma_dn`. The second estimate is not
//! used where the first was refused only for coherence (a low coherence is
//! noise or distortion, which a second play does not remove).
//!
//! The model carries across rungs (a new rung starts from the last model);
//! the two-play pair is cleared at a new rung. The trust mask stays the
//! identification's, so the update never changes which lines are
//! corrected.
//!
//! **Under a segmented call** the law cannot see the whole play before it
//! answers the first segment, so the model moves one play late: each
//! segment's spectra and drive changes are added up as the segments arrive,
//! every segment is corrected through the model in force, and the update
//! from the whole play is made after the last segment. The two-play
//! estimate is then formed from the sums `dD dD^H` and `dY dD^H` over the
//! lines of up to [`PAIR_SEGMENTS`] segments spread over the record (every
//! segment when there are no more than that). It is the same estimator,
//! not the same arithmetic as the whole-record call, and is not required to
//! match it.
//!
//! **What it holds:** `matrix`'s model (magnitude and phase on every grid
//! line), moved in place; the moved model as complex values on the band's
//! grid lines; the last play's drive and response spectra on the record
//! lines that fall in the band's grid lines (the two-play estimate needs
//! them), for up to [`PAIR_SEGMENTS`] segments under a segmented call; and
//! under a segmented call the play's sums per band grid line. No matrix is held per record line.
//! [`held_bytes`] states the total and [`check_hold`] refuses a setup over
//! [`HOLD_BUDGET_BYTES`].

use crate::clamp::GrowthLimits;
use crate::inverse::{singular_values, Regularization};
use crate::law::{record_len, Context, RecordLaw, Step};
use crate::matrix::{MatrixLaw, MatrixParams};
use crate::model::Model;
use crate::refusal::{in_range, Refusal};
use crate::spectrum::rfft;
use crate::C64;
use hertzforge_sdm::linalg::svd;
use hertzforge_sdm::MatrixStack;
use std::f64::consts::TAU;

/// The law's id.
pub const ID: &str = "followed";

/// The multiple coherence under which a control's row of the one-play
/// estimate is not used where the setup states no coherence floor (the
/// research testbed's, and the controller's default floor).
pub const DEFAULT_TRUST_FLOOR: f64 = 0.8;

/// The most a law of this kind may hold between calls, bytes: the model it
/// updates, the last play's spectra and a segmented play's sums
/// ([`held_bytes`]). A setup that would need more is refused by name, so a
/// law file stays inside its memory with one call's records beside it.
pub const HOLD_BUDGET_BYTES: usize = 144 << 20;

/// Under a segmented call, the most segments whose last-play spectra are
/// held for the two-play estimate: with more segments than this, the first
/// segment of each of this many equal runs of segments. What is held then
/// does not grow with the record.
pub const PAIR_SEGMENTS: usize = 8;

/// Whether segment `index` of `count` holds its spectra for the two-play
/// estimate.
pub fn pairs_segment(index: usize, count: usize) -> bool {
    count <= PAIR_SEGMENTS
        || index == 0
        || index * PAIR_SEGMENTS / count != (index - 1) * PAIR_SEGMENTS / count
}

const ZERO: C64 = C64::new(0.0, 0.0);

/// `followed`'s parameters.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct FollowedParams {
    /// `g`, 0.05 to 1.
    pub gain: f64,
    /// Tikhonov's floor, a fraction of the band's largest singular value of
    /// the model in force, 0.01 to 0.3.
    pub floor: f64,
    /// `w`, how far the model moves toward a play per play, 0 to 0.5. At 0
    /// the law is `matrix`.
    pub update_ratio: f64,
    /// The largest condition number of a play's drive spectral matrix on a
    /// grid line for the one-play estimate there, 10 to 10 000.
    pub condition_limit: f64,
    /// How many times the drive noise a change of drive must be for the
    /// two-play estimate, 1 to 100.
    pub noise_multiple: f64,
    /// The measurement noise on every control, dB under the reference's rms
    /// (over every control and frame), -120 to -20.
    pub noise_db: f64,
    /// The first drive's back-off, -12 to 0 dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
}

impl Default for FollowedParams {
    fn default() -> Self {
        FollowedParams {
            gain: 0.25,
            floor: 0.01,
            update_ratio: 0.25,
            condition_limit: 1000.0,
            noise_multiple: 10.0,
            noise_db: -60.0,
            start_scale_db: 0.0,
            limits: GrowthLimits::default(),
        }
    }
}

impl FollowedParams {
    /// The `matrix` step taken through the model in force.
    pub fn matrix(&self) -> MatrixParams {
        MatrixParams {
            gain: self.gain,
            regularization: Regularization::Tikhonov { floor: self.floor },
            start_scale_db: self.start_scale_db,
            limits: self.limits,
        }
    }

    /// Refuse a value outside its range.
    pub fn check(&self) -> Result<(), Refusal> {
        in_range("update_ratio", self.update_ratio, 0.0, 0.5)?;
        in_range("condition_limit", self.condition_limit, 10.0, 10_000.0)?;
        in_range("noise_multiple", self.noise_multiple, 1.0, 100.0)?;
        in_range("noise_db", self.noise_db, -120.0, -20.0)
    }
}

/// Where a call's records sit in the play: segment `index` of `count`
/// (one segment of one when the record is not split).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Span {
    /// The segment, from 0.
    pub index: usize,
    /// Segments in the record.
    pub count: usize,
}

impl Span {
    /// The whole record in one call.
    pub const WHOLE: Span = Span { index: 0, count: 1 };

    pub(crate) fn check(self) -> Result<(), Refusal> {
        if self.count == 0 || self.index >= self.count {
            return Err(Refusal::Segment(format!(
                "segment {} of {}",
                self.index, self.count
            )));
        }
        Ok(())
    }
}

/// What the law did to its model on one call.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ModelUpdate {
    /// Whether the model was moved on this call.
    pub moved: bool,
    /// Grid lines in the band the one-play estimate was formed on.
    pub one_play_lines: usize,
    /// Grid lines the two-play estimate moved.
    pub two_play_lines: usize,
}

/// One call's answer: the step and what happened to the model.
#[derive(Clone, Debug, PartialEq)]
pub struct FollowedStep {
    /// The drive and the step's counts.
    pub step: Step,
    /// The model's update on this call.
    pub update: ModelUpdate,
}

/// The band's grid lines: the first and how many.
fn band_grid(lines: usize, df_hz: f64, band_hz: (f64, f64)) -> (usize, usize) {
    let inside: Vec<usize> = (0..lines)
        .filter(|&k| {
            let f = k as f64 * df_hz;
            f >= band_hz.0 && f <= band_hz.1
        })
        .collect();
    match (inside.first(), inside.last()) {
        (Some(&a), Some(&b)) => (a, b - a + 1),
        _ => (0, 0),
    }
}

/// The grid line nearest each record line of a transform of `nr` frames.
fn grid_bin(k: usize, fs_hz: f64, nr: usize, df_hz: f64) -> usize {
    let f = k as f64 * fs_hz / nr as f64;
    (f / df_hz + 0.5).floor() as usize
}

/// The record lines of a transform of `nr` frames whose nearest grid line is
/// in `g0 .. g0 + gc`: the first and how many (contiguous).
fn kept_lines(nr: usize, fs_hz: f64, df_hz: f64, g0: usize, gc: usize) -> (usize, usize) {
    if gc == 0 {
        return (0, 0);
    }
    let mut first = None;
    let mut count = 0;
    for k in 0..=nr / 2 {
        let b = grid_bin(k, fs_hz, nr, df_hz);
        if b >= g0 && b < g0 + gc {
            first.get_or_insert(k);
            count += 1;
        }
    }
    (first.unwrap_or(0), count)
}

/// What the law holds between calls at a setup, bytes: the model in force's
/// magnitude and phase on every grid line (what `matrix` holds), the model
/// it moves on the band's grid lines (complex),
/// the last play's drive and response spectra on the band's record lines,
/// and under a segmented call those of up to [`PAIR_SEGMENTS`] segments with
/// the play's sums per band grid line.
#[allow(clippy::too_many_arguments)]
pub fn held_bytes(
    controls: usize,
    drives: usize,
    lines: usize,
    df_hz: f64,
    fs_hz: f64,
    band_hz: (f64, f64),
    call_len: usize,
    segments: usize,
) -> usize {
    let (n, m) = (controls, drives);
    let (g0, gc) = band_grid(lines, df_hz, band_hz);
    let model = lines * n * m * 16 + gc * n * m * 16;
    let (_, kept) = kept_lines(call_len, fs_hz, df_hz, g0, gc);
    let prev = (n + m) * kept * 16 * segments.min(PAIR_SEGMENTS);
    let sums = if segments > 1 {
        gc * (2 * (m * m + n * m) * 16 + n * 8 + 8)
    } else {
        0
    };
    model + prev + sums
}

/// Refuse a setup whose hold ([`held_bytes`]) is over [`HOLD_BUDGET_BYTES`],
/// with the reason.
#[allow(clippy::too_many_arguments)]
pub fn check_hold(
    controls: usize,
    drives: usize,
    lines: usize,
    df_hz: f64,
    fs_hz: f64,
    band_hz: (f64, f64),
    call_len: usize,
    segments: usize,
) -> Result<(), Refusal> {
    let held = held_bytes(
        controls, drives, lines, df_hz, fs_hz, band_hz, call_len, segments,
    );
    if held > HOLD_BUDGET_BYTES {
        return Err(Refusal::Segment(format!(
            "{ID} would hold {:.1} MiB between plays (the model it moves and the last play's \
             spectra over the band), over its {} MiB; shorten the record or narrow the band",
            held as f64 / (1u64 << 20) as f64,
            HOLD_BUDGET_BYTES >> 20
        )));
    }
    Ok(())
}

/// A complex `m x m` inverse by elimination with partial pivoting on
/// `|re| + |im|`, or `None` when a pivot is zero.
fn inverse(a: &[C64], m: usize) -> Option<Vec<C64>> {
    let mut lu = a.to_vec();
    let mut piv: Vec<usize> = (0..m).collect();
    for c in 0..m {
        let mut best = c;
        let mut big = -1.0f64;
        for r in c..m {
            let v = lu[r * m + c];
            let mag = v.re.abs() + v.im.abs();
            if mag > big {
                big = mag;
                best = r;
            }
        }
        if big <= 0.0 {
            return None;
        }
        if best != c {
            for j in 0..m {
                lu.swap(c * m + j, best * m + j);
            }
            piv.swap(c, best);
        }
        let d = lu[c * m + c];
        for r in c + 1..m {
            let f = lu[r * m + c] / d;
            lu[r * m + c] = f;
            for j in c + 1..m {
                let u = lu[c * m + j];
                lu[r * m + j] -= f * u;
            }
        }
    }
    // Solve L U X = P I column by column.
    let mut x = vec![ZERO; m * m];
    let mut col = vec![ZERO; m];
    for k in 0..m {
        for (r, v) in col.iter_mut().enumerate() {
            *v = if piv[r] == k {
                C64::new(1.0, 0.0)
            } else {
                ZERO
            };
        }
        for r in 0..m {
            let mut s = col[r];
            for j in 0..r {
                s -= lu[r * m + j] * col[j];
            }
            col[r] = s;
        }
        for r in (0..m).rev() {
            let mut s = col[r];
            for j in r + 1..m {
                s -= lu[r * m + j] * col[j];
            }
            col[r] = s / lu[r * m + r];
        }
        for r in 0..m {
            x[r * m + k] = col[r];
        }
    }
    Some(x)
}

/// A play's averaged spectral matrices on the band's grid lines.
#[derive(Clone, Debug)]
struct Welch {
    /// `gc x m x m`.
    gdd: Vec<C64>,
    /// `gc x n x m`.
    gyd: Vec<C64>,
    /// `gc x n`.
    gyy: Vec<f64>,
    /// Windows added, times the window's sum of squares: what the noise's
    /// variance per sample is multiplied by in `G_dd` and `G_yy`.
    noise_gain: f64,
}

impl Welch {
    fn zeros(gc: usize, n: usize, m: usize) -> Self {
        Welch {
            gdd: vec![ZERO; gc * m * m],
            gyd: vec![ZERO; gc * n * m],
            gyy: vec![0.0; gc * n],
            noise_gain: 0.0,
        }
    }

    /// Add the Hann-windowed, half-overlapped segments of `nfft` frames of
    /// one span (`m` drives and `n` responses of `len` frames).
    #[allow(clippy::too_many_arguments)]
    fn add(
        &mut self,
        drive: &[f64],
        response: &[f64],
        len: usize,
        n: usize,
        m: usize,
        nfft: usize,
        g0: usize,
        gc: usize,
    ) -> Result<(), Refusal> {
        if nfft < 4 || len < nfft {
            return Ok(());
        }
        let win: Vec<f64> = (0..nfft)
            .map(|i| 0.5 - 0.5 * (TAU * i as f64 / nfft as f64).cos())
            .collect();
        let hop = nfft / 2;
        let segs = (len - nfft) / hop + 1;
        self.noise_gain += segs as f64 * win.iter().map(|w| w * w).sum::<f64>();
        let mut x = vec![ZERO; m * gc];
        let mut yf = vec![ZERO; n * gc];
        let mut buf = vec![0.0; nfft];
        for s in 0..segs {
            let a = s * hop;
            for j in 0..m {
                for (i, b) in buf.iter_mut().enumerate() {
                    *b = drive[j * len + a + i] * win[i];
                }
                let sp = rfft(&buf)?;
                for g in 0..gc {
                    x[g * m + j] = sp[g0 + g];
                }
            }
            for c in 0..n {
                for (i, b) in buf.iter_mut().enumerate() {
                    *b = response[c * len + a + i] * win[i];
                }
                let sp = rfft(&buf)?;
                for g in 0..gc {
                    yf[g * n + c] = sp[g0 + g];
                }
            }
            for g in 0..gc {
                let xs = &x[g * m..(g + 1) * m];
                let ys = &yf[g * n..(g + 1) * n];
                for r in 0..m {
                    for c in 0..m {
                        self.gdd[(g * m + r) * m + c] += xs[r] * xs[c].conj();
                    }
                }
                for r in 0..n {
                    for c in 0..m {
                        self.gyd[(g * n + r) * m + c] += ys[r] * xs[c].conj();
                    }
                    self.gyy[g * n + r] += ys[r].norm_sqr();
                }
            }
        }
        Ok(())
    }
}

/// The two-play sums of a segmented play per band grid line.
#[derive(Clone, Debug)]
struct Pairs {
    /// `sum dD dD^H`, `gc x m x m`.
    p: Vec<C64>,
    /// `sum dY dD^H`, `gc x n x m`.
    q: Vec<C64>,
    /// Record lines summed per grid line.
    count: Vec<usize>,
    /// Whether any segment had a play before it at this rung.
    any: bool,
}

/// What a segmented play has added up so far.
#[derive(Clone, Debug)]
struct PlaySums {
    welch: Welch,
    pairs: Pairs,
    /// The segments' transform length.
    nr: usize,
}

/// `followed` built for one setup. Its model moves, so unlike the
/// fixed-model laws it is called with `&mut self` and told where each call
/// sits ([`Span`]) and the rung of the play it follows.
#[derive(Clone, Debug)]
pub struct FollowedLaw {
    ctx: Context,
    params: FollowedParams,
    df_hz: f64,
    n: usize,
    m: usize,
    /// The model it moves on the band's grid lines, `gc x n x m`. Outside
    /// the band the model is the identification's.
    hg: Vec<C64>,
    /// `matrix` through the model in force.
    law: MatrixLaw,
    /// The band's grid lines.
    g0: usize,
    gc: usize,
    nfft: usize,
    /// The reference's sum of squares and frames, for the noise.
    ref_sumsq: f64,
    ref_count: usize,
    rung: Option<f64>,
    /// Per segment, the last play's drive then response spectra on the
    /// band's record lines.
    prev: Vec<Option<Vec<C64>>>,
    sums: Option<PlaySums>,
    /// The coherence under which a control's row of the one-play estimate
    /// is not used.
    trust_floor: f64,
}

impl FollowedLaw {
    /// Build the law, refusing a parameter, a model or a context by name.
    pub fn new(model: &Model, ctx: &Context, params: FollowedParams) -> Result<Self, Refusal> {
        params.check()?;
        let law = MatrixLaw::new(model, ctx, params.matrix())?;
        let (l, n, m) = (model.lines, model.controls, model.drives);
        let (g0, gc) = band_grid(l, model.df_hz, ctx.band_hz);
        // The model moved from here is the grid's own, as the inverse sees
        // it: magnitude and unwrapped phase back to complex.
        let mut hg = vec![ZERO; gc * n * m];
        for g in 0..gc {
            law.model_grid()
                .response_on_grid(g0 + g, &mut hg[g * n * m..(g + 1) * n * m]);
        }
        Ok(FollowedLaw {
            ctx: ctx.clone(),
            params,
            df_hz: model.df_hz,
            n,
            m,
            hg,
            law,
            g0,
            gc,
            nfft: 2 * (l - 1),
            ref_sumsq: 0.0,
            ref_count: 0,
            rung: None,
            prev: vec![None],
            sums: None,
            trust_floor: DEFAULT_TRUST_FLOOR,
        })
    }

    /// The law with the one-play estimate's trust floor at `floor`, the
    /// setup's coherence floor (the one the trust mask was drawn at), in
    /// place of [`DEFAULT_TRUST_FLOOR`]. Refused unless it is a number from
    /// 0 up to under 1.
    pub fn with_trust_floor(mut self, floor: f64) -> Result<Self, Refusal> {
        if !(floor.is_finite() && (0.0..1.0).contains(&floor)) {
            return Err(Refusal::Model(format!(
                "the coherence floor {floor} is not a number from 0 up to under 1"
            )));
        }
        self.trust_floor = floor;
        Ok(self)
    }

    /// The coherence under which a control's row of the one-play estimate
    /// is not used.
    pub fn trust_floor(&self) -> f64 {
        self.trust_floor
    }

    /// The model it holds now on the band's grid lines: the first grid line
    /// and the values, `lines x controls x drives`. Outside the band it is
    /// the identification's.
    pub fn band_model(&self) -> (usize, &[C64]) {
        (self.g0, &self.hg)
    }

    /// Controls.
    pub fn controls(&self) -> usize {
        self.n
    }

    /// Drives.
    pub fn drives(&self) -> usize {
        self.m
    }

    /// The measurement noise's sigma per sample it uses: `noise_db` under
    /// the reference's rms over every control and frame it has seen.
    pub fn noise_sigma(&self) -> f64 {
        if self.ref_count == 0 {
            return 0.0;
        }
        10f64.powf(self.params.noise_db / 20.0) * (self.ref_sumsq / self.ref_count as f64).sqrt()
    }

    /// Add a span's reference to the noise's base. Segments overlap by
    /// half, so each segment adds its first half and the last its whole.
    fn see_reference(&mut self, reference: &[f64], len: usize, span: Span) {
        let to = if span.index + 1 == span.count {
            len
        } else {
            len / 2
        };
        for c in 0..self.n {
            for v in &reference[c * len..c * len + to] {
                self.ref_sumsq += v * v;
            }
        }
        self.ref_count += self.n * to;
    }

    /// The first drive, `matrix`'s through the identification.
    pub fn seed(&mut self, reference: &[f64], span: Span) -> Result<Step, Refusal> {
        span.check()?;
        let len = record_len("reference", reference, self.n)?;
        if span.index == 0 {
            self.ref_sumsq = 0.0;
            self.ref_count = 0;
        }
        let step = self.law.seed(reference)?;
        self.see_reference(reference, len, span);
        Ok(step)
    }

    /// The next drive from the play at `rung_db`: the model moved toward the
    /// play, then `matrix`'s step through it (under a segmented call, the
    /// step through the model in force, and the model moved after the last
    /// segment).
    pub fn iterate(
        &mut self,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
        rung_db: f64,
        span: Span,
    ) -> Result<FollowedStep, Refusal> {
        span.check()?;
        let nr = record_len("reference", reference, self.n)?;
        if record_len("response", response, self.n)? != nr {
            return Err(Refusal::RecordLength {
                what: "response",
                len: response.len(),
            });
        }
        if record_len("drive", drive, self.m)? != nr {
            return Err(Refusal::RecordLength {
                what: "drive",
                len: drive.len(),
            });
        }
        if !rung_db.is_finite() {
            return Err(Refusal::NonFinite { what: "rung" });
        }
        if self.ref_count == 0 {
            // No seed was seen: the noise's base is this call's reference.
            self.see_reference(reference, nr, Span::WHOLE);
        }
        if self.prev.len() != span.count {
            self.prev = vec![None; span.count];
        }
        if span.count == 1 {
            if self.rung != Some(rung_db) {
                self.rung = Some(rung_db);
                self.prev[0] = None;
            }
            let update = self.update_whole(drive, response, rung_db, nr)?;
            let step = self.law.iterate(reference, response, drive)?;
            return Ok(FollowedStep { step, update });
        }
        if span.index == 0 {
            if self.rung != Some(rung_db) {
                self.rung = Some(rung_db);
                self.prev.iter_mut().for_each(|p| *p = None);
            }
            self.sums = None;
        }
        let mut update = ModelUpdate::default();
        if self.params.update_ratio > 0.0 {
            self.add_segment(drive, response, nr, span.index)?;
        }
        let step = self.law.iterate(reference, response, drive)?;
        if span.index + 1 == span.count {
            if let Some(sums) = self.sums.take() {
                update = self.update_from_sums(sums, rung_db)?;
            }
        }
        Ok(FollowedStep { step, update })
    }

    /// Each channel's spectrum on the band's record lines, drives first.
    fn kept_spectra(
        &self,
        drive: &[f64],
        response: &[f64],
        nr: usize,
    ) -> Result<Vec<C64>, Refusal> {
        let (k0, kc) = kept_lines(nr, self.ctx.fs_hz, self.df_hz, self.g0, self.gc);
        let mut out = Vec::with_capacity((self.n + self.m) * kc);
        for j in 0..self.m {
            out.extend_from_slice(&rfft(&drive[j * nr..(j + 1) * nr])?[k0..k0 + kc]);
        }
        for c in 0..self.n {
            out.extend_from_slice(&rfft(&response[c * nr..(c + 1) * nr])?[k0..k0 + kc]);
        }
        Ok(out)
    }

    /// The one-play estimate on every band grid line, each control's row
    /// moved toward it where `G_dd` is well conditioned, line by line (no
    /// estimate is held for the whole band). Which lines it was formed on.
    fn one_play_update(&mut self, w: &Welch, rung_db: f64) -> Result<Vec<bool>, Refusal> {
        let (n, m, gc, wr) = (self.n, self.m, self.gc, self.params.update_ratio);
        let mut good = vec![false; gc];
        let mut h = vec![ZERO; n * m];
        let ones = vec![1.0; m];
        for g in 0..gc {
            let gdd = &w.gdd[g * m * m..(g + 1) * m * m];
            // Not where the play's drive is within the noise: there `G_dd`
            // and `G_yd` are the noise's, and their ratio can be anything.
            // The drive's power must stand `noise_multiple` times above the
            // drive noise in amplitude, as the two-play estimate's change
            // must. (The research testbed has no such test; its references
            // fill the band, where it never refuses.)
            let trace: f64 = (0..m).map(|j| gdd[j * m + j].re).sum();
            let hl = &self.hg[g * n * m..(g + 1) * n * m];
            let Some(per_sample) = self.drive_noise(hl, 1, rung_db)? else {
                continue;
            };
            let floor = w.noise_gain * per_sample / 2.0;
            if trace.max(0.0).sqrt() <= self.params.noise_multiple * floor.sqrt() {
                continue;
            }
            let sv = singular_values(gdd, m, m, &ones)?;
            let last = sv.last().copied().unwrap_or(0.0);
            let cond = if last > 0.0 {
                sv[0] / last
            } else {
                f64::INFINITY
            };
            // A NaN condition number is refused with the rest.
            if cond.is_nan() || cond > self.params.condition_limit {
                continue;
            }
            let Some(inv) = inverse(gdd, m) else {
                continue;
            };
            good[g] = true;
            let gyd = &w.gyd[g * n * m..(g + 1) * n * m];
            for c in 0..n {
                for k in 0..m {
                    let mut acc = ZERO;
                    for j in 0..m {
                        acc += gyd[c * m + j] * inv[j * m + k];
                    }
                    h[c * m + k] = acc;
                }
                let mut num = 0.0;
                for j in 0..m {
                    num += (h[c * m + j] * gyd[c * m + j].conj()).re;
                }
                let gyy = w.gyy[g * n + c];
                let v = if gyy > 0.0 { num / gyy } else { 0.0 };
                // The control's multiple coherence, 0 under the trust floor.
                let ch = v.clamp(0.0, 1.0);
                let cc = if ch >= self.trust_floor { ch } else { 0.0 };
                for j in 0..m {
                    let a = (g * n + c) * m + j;
                    self.hg[a] = self.hg[a] * (1.0 - wr * cc) + h[c * m + j] * (wr * cc);
                }
            }
        }
        Ok(good)
    }

    /// The drive noise's variance per record line at a grid line of model
    /// `h`, or `None` where the model has no response.
    fn drive_noise(&self, h: &[C64], nr: usize, rung_db: f64) -> Result<Option<f64>, Refusal> {
        let smax = singular_values(h, self.n, self.m, &vec![1.0; self.n])?
            .first()
            .copied()
            .unwrap_or(0.0);
        if smax <= 0.0 {
            return Ok(None);
        }
        let fac = 10f64.powf(rung_db / 20.0);
        let sig = self.noise_sigma();
        Ok(Some(2.0 * nr as f64 * sig.powi(2) / (fac * smax).powi(2)))
    }

    /// The whole-record update: both estimates from this play (and the last
    /// at this rung), then the model rebuilt.
    fn update_whole(
        &mut self,
        drive: &[f64],
        response: &[f64],
        rung_db: f64,
        nr: usize,
    ) -> Result<ModelUpdate, Refusal> {
        let w = self.params.update_ratio;
        let mut info = ModelUpdate::default();
        if w <= 0.0 {
            return Ok(info);
        }
        let (n, m) = (self.n, self.m);
        let mut welch = Welch::zeros(self.gc, n, m);
        welch.add(drive, response, nr, n, m, self.nfft, self.g0, self.gc)?;
        let good = self.one_play_update(&welch, rung_db)?;
        drop(welch);
        info.one_play_lines = good.iter().filter(|g| **g).count();
        let spec = self.kept_spectra(drive, response, nr)?;
        let (k0, kc) = kept_lines(nr, self.ctx.fs_hz, self.df_hz, self.g0, self.gc);
        if let Some(prev) = self.prev[0].take() {
            if good.iter().any(|g| !g) {
                for (g, ok) in good.iter().enumerate() {
                    if *ok {
                        continue;
                    }
                    let line = self.g0 + g;
                    let sel: Vec<usize> = (0..kc)
                        .filter(|&i| grid_bin(k0 + i, self.ctx.fs_hz, nr, self.df_hz) == line)
                        .collect();
                    let q = sel.len();
                    if q == 0 {
                        continue;
                    }
                    let hl: Vec<C64> = self.hg[g * n * m..(g + 1) * n * m].to_vec();
                    let Some(sdn2) = self.drive_noise(&hl, nr, rung_db)? else {
                        continue;
                    };
                    // dD (m x q) and dY (n x q).
                    let mut a = vec![ZERO; m * q];
                    let mut b = vec![ZERO; n * q];
                    for (t, &i) in sel.iter().enumerate() {
                        for j in 0..m {
                            a[j * q + t] = spec[j * kc + i] - prev[j * kc + i];
                        }
                        for c in 0..n {
                            b[c * q + t] = spec[(m + c) * kc + i] - prev[(m + c) * kc + i];
                        }
                    }
                    let norm = a.iter().map(|v| v.norm_sqr()).sum::<f64>().sqrt();
                    if norm <= self.params.noise_multiple * (q as f64 * sdn2).sqrt() {
                        continue;
                    }
                    let delta = q as f64 * sdn2;
                    let d = svd(&MatrixStack::from_vec(1, m, q, a.clone())
                        .map_err(|e| Refusal::Model(e.to_string()))?)
                    .map_err(|e| Refusal::Model(e.to_string()))?;
                    let k = d.k();
                    let (u, v) = (d.u.line(0), d.v.line(0));
                    // K = V diag(s / (s^2 + delta)) U^H, q x m.
                    let mut kk = vec![ZERO; q * m];
                    for r in 0..q {
                        for c in 0..m {
                            let mut acc = ZERO;
                            for l in 0..k {
                                let s = d.s[l];
                                acc += v[r * k + l] * (s / (s * s + delta)) * u[c * k + l].conj();
                            }
                            kk[r * m + c] = acc;
                        }
                    }
                    // E = dY - Hl dD (n x q), then Hl + w E K.
                    let mut e = b;
                    for c in 0..n {
                        for t in 0..q {
                            let mut acc = ZERO;
                            for j in 0..m {
                                acc += hl[c * m + j] * a[j * q + t];
                            }
                            e[c * q + t] -= acc;
                        }
                    }
                    for c in 0..n {
                        for j in 0..m {
                            let mut acc = ZERO;
                            for t in 0..q {
                                acc += e[c * q + t] * kk[t * m + j];
                            }
                            self.hg[(g * n + c) * m + j] = hl[c * m + j] + acc * w;
                        }
                    }
                    info.two_play_lines += 1;
                }
            }
        }
        self.prev[0] = Some(spec);
        self.rebuild()?;
        info.moved = true;
        Ok(info)
    }

    /// Add one segment of a segmented play: its spectral matrices, and its
    /// drive and response changes from the last play at this rung.
    fn add_segment(
        &mut self,
        drive: &[f64],
        response: &[f64],
        nr: usize,
        index: usize,
    ) -> Result<(), Refusal> {
        let (n, m, gc) = (self.n, self.m, self.gc);
        let mut sums = self.sums.take().unwrap_or_else(|| PlaySums {
            welch: Welch::zeros(gc, n, m),
            pairs: Pairs {
                p: vec![ZERO; gc * m * m],
                q: vec![ZERO; gc * n * m],
                count: vec![0; gc],
                any: false,
            },
            nr,
        });
        if sums.nr != nr {
            return Err(Refusal::Segment(format!(
                "a segment of {nr} frames in a play of segments of {}",
                sums.nr
            )));
        }
        sums.welch
            .add(drive, response, nr, n, m, self.nfft, self.g0, gc)?;
        if !pairs_segment(index, self.prev.len()) {
            self.sums = Some(sums);
            return Ok(());
        }
        let spec = self.kept_spectra(drive, response, nr)?;
        let (k0, kc) = kept_lines(nr, self.ctx.fs_hz, self.df_hz, self.g0, gc);
        if let Some(prev) = self.prev[index].take() {
            sums.pairs.any = true;
            let mut a = vec![ZERO; m];
            let mut b = vec![ZERO; n];
            for i in 0..kc {
                let g = grid_bin(k0 + i, self.ctx.fs_hz, nr, self.df_hz) - self.g0;
                for j in 0..m {
                    a[j] = spec[j * kc + i] - prev[j * kc + i];
                }
                for c in 0..n {
                    b[c] = spec[(m + c) * kc + i] - prev[(m + c) * kc + i];
                }
                let p = &mut sums.pairs.p[g * m * m..(g + 1) * m * m];
                for r in 0..m {
                    for c in 0..m {
                        p[r * m + c] += a[r] * a[c].conj();
                    }
                }
                let q = &mut sums.pairs.q[g * n * m..(g + 1) * n * m];
                for r in 0..n {
                    for c in 0..m {
                        q[r * m + c] += b[r] * a[c].conj();
                    }
                }
                sums.pairs.count[g] += 1;
            }
        }
        self.prev[index] = Some(spec);
        self.sums = Some(sums);
        Ok(())
    }

    /// The segmented play's update, after its last segment.
    fn update_from_sums(&mut self, sums: PlaySums, rung_db: f64) -> Result<ModelUpdate, Refusal> {
        let (n, m, w) = (self.n, self.m, self.params.update_ratio);
        let mut info = ModelUpdate::default();
        let good = self.one_play_update(&sums.welch, rung_db)?;
        info.one_play_lines = good.iter().filter(|g| **g).count();
        drop(sums.welch);
        let pairs = sums.pairs;
        if pairs.any {
            for (g, ok) in good.iter().enumerate() {
                let q = pairs.count[g];
                if *ok || q == 0 {
                    continue;
                }
                let hl: Vec<C64> = self.hg[g * n * m..(g + 1) * n * m].to_vec();
                let Some(sdn2) = self.drive_noise(&hl, sums.nr, rung_db)? else {
                    continue;
                };
                let p = &pairs.p[g * m * m..(g + 1) * m * m];
                let trace: f64 = (0..m).map(|j| p[j * m + j].re).sum();
                if trace.max(0.0).sqrt() <= self.params.noise_multiple * (q as f64 * sdn2).sqrt() {
                    continue;
                }
                let delta = q as f64 * sdn2;
                let mut pd = p.to_vec();
                for j in 0..m {
                    pd[j * m + j] += delta;
                }
                let Some(inv) = inverse(&pd, m) else {
                    continue;
                };
                // (Q - Hl P) (P + delta I)^-1.
                let qs = &pairs.q[g * n * m..(g + 1) * n * m];
                let mut e = vec![ZERO; n * m];
                for c in 0..n {
                    for k in 0..m {
                        let mut acc = qs[c * m + k];
                        for j in 0..m {
                            acc -= hl[c * m + j] * p[j * m + k];
                        }
                        e[c * m + k] = acc;
                    }
                }
                for c in 0..n {
                    for k in 0..m {
                        let mut acc = ZERO;
                        for j in 0..m {
                            acc += e[c * m + j] * inv[j * m + k];
                        }
                        self.hg[(g * n + c) * m + k] = hl[c * m + k] + acc * w;
                    }
                }
                info.two_play_lines += 1;
            }
        }
        self.rebuild()?;
        info.moved = true;
        Ok(info)
    }

    /// `matrix` again through the moved model: the band's grid lines put
    /// on its grid in place and its floor recomputed.
    fn rebuild(&mut self) -> Result<(), Refusal> {
        self.law.replace_model_lines(self.g0, &self.hg)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_followed_inverse_by_elimination_inverts() {
        let a = vec![
            C64::new(2.0, 1.0),
            C64::new(0.5, -0.2),
            C64::new(0.1, 0.0),
            C64::new(-0.3, 0.4),
            C64::new(1.5, 0.0),
            C64::new(0.2, 0.2),
            C64::new(0.0, 1.0),
            C64::new(0.3, -0.1),
            C64::new(0.01, 0.0),
        ];
        let x = inverse(&a, 3).unwrap();
        for r in 0..3 {
            for c in 0..3 {
                let mut s = ZERO;
                for j in 0..3 {
                    s += a[r * 3 + j] * x[j * 3 + c];
                }
                let want = if r == c { 1.0 } else { 0.0 };
                assert!((s - C64::new(want, 0.0)).norm() < 1e-13, "{r} {c} {s}");
            }
        }
        assert!(inverse(&[ZERO; 4], 2).is_none());
    }

    #[test]
    fn mimo_twr_followed_keeps_the_record_lines_nearest_the_band_grid_lines() {
        // A 16 Hz grid, a record line every 1 Hz: grid lines 2 to 4 (32 to
        // 64 Hz) take the record lines 24 to 71.
        let (g0, gc) = band_grid(33, 16.0, (20.0, 70.0));
        assert_eq!((g0, gc), (2, 3));
        assert_eq!(kept_lines(1024, 1024.0, 16.0, g0, gc), (24, 48));
    }
}
