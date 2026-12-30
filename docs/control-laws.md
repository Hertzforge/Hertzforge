# Control laws

A control law is the math the controller runs once per loop to decide the next drive. Hertzforge
loads control laws from files, so a law can be written, built and shared without rebuilding
Hertzforge. This page is a guide for someone writing one, for the test types with a law interface:
single-output Random, and multiple-output (MIMO) Random, classical shock, SRS shock, Sine, time
waveform replication, MIMO Shock, MIMO Sine and MIMO time waveform replication, which each have
their own chapter below. The requirements a law must meet, what it is given and what it must return
are in the specification, [`control-law-spec.md`](control-law-spec.md); where this guide and the
specification differ, the specification governs.

## What a law is

A law file is a WebAssembly component that implements one world of the interface package
`hertzforge:control-law@0.1.0`, written in WIT, WebAssembly's interface language, in
[`wit/control-law/`](../wit/control-law/): `random-single` for single-output Random,
`random-mimo` for multiple-output Random, and one world for each other test type, named in its
chapter below. One law file runs on every platform Hertzforge runs on.
The rest of this section, and the sections up to the MIMO chapter, describe single-output laws.

A law has four parts:

- **A manifest**, returned by `describe`: the law's name, version, author, a summary, the
  parameters it takes and the diagnostics it reports.
- **A constructor**, called once per run with the setup and the parameter values. It may refuse
  the run with a reason.
- **`seed` and `iterate`**. `seed` is called once with the system-identification measurement and
  returns the starting drive. `iterate` is called once per control loop with the latest
  measurement and returns the next drive.
- **`retarget-level`**, called when the scheduled level moves, with the new level in dB and
  the target's in-band RMS at that level. It returns the drive at the new level.

The law keeps whatever state it needs between calls. Calls never overlap.

## What the controller guards, and what the law does not

The law proposes the drive; the controller decides what is played. The drive ceiling and abort,
limit notching, the envelope alarm and abort, divergence, the cap on how far the drive may change
in one loop, the checks on every output and the time budget on every call all belong to the
controller and apply to every law, built in or imported. A law's own diagnostics, including the
lines it calls divergent, are shown and recorded but never relied on, so a law that reports
nothing is no less safe than one that reports everything. The specification lists each guard and
each output rule.

A law runs in a sandbox and reaches nothing but the numbers it is handed: no files, no network,
no environment, a clock that does not move and random sources with fixed seeds, under a memory cap.
A law that traps, runs past its time budget or fails past its memory cap is stopped and not called
again. Standard output and standard error are kept in a small buffer, and what a law wrote to
standard error during a call that failed is shown with the failure.

## Parameters

A law declares its parameters in its manifest, and the parameter form is drawn from the
declaration: a law ships no user interface. Every value is checked against its declaration before
the law sees it, and the law always receives every parameter it declared, in the order it declared
them, with defaults for the ones not given. Keys are lower-case letters, digits and underscores
starting with a letter; saved test setups refer to them, so a key should not change once a law is
in use. The kinds:

| Kind | The operator enters | Declared with |
|---|---|---|
| `number` | a real number | unit, minimum, maximum, step, default |
| `integer` | a whole number | unit, minimum, maximum, step, default |
| `toggle` | on or off | default |
| `choice` | one of a set of named options | the options, the default option |
| `curve` | a value against frequency, as breakpoints | unit, minimum and maximum value, default breakpoints |
| `per-channel` | one number per control channel | unit, minimum, maximum, step, default |

The step is a hint for the input box. A curve's interpolation between breakpoints is the law's
choice, and its help text should say which. Diagnostics are declared with a key, a label, a unit
and help text, and are reported as numbers.

## Writing a law in Rust

Rust is the supported language. Other languages that build WebAssembly components can implement
the same interface from the WIT files, but are not documented or tested here.

A law is a library crate that depends on `hertzforge-law-sdk`, implements its `RandomLaw` trait
and exports it with `export_law!`:

```toml
[package]
name = "my-law"
version = "0.1.0"
edition = "2021"

[lib]
crate-type = ["cdylib"]

[dependencies]
hertzforge-law-sdk = { path = "../hertzforge/crates/hertzforge-law-sdk" }
```

```rust
use hertzforge_law_sdk::*;

pub struct MyLaw {
    // the law's state
}

impl RandomLaw for MyLaw {
    fn describe() -> Manifest { /* name, version, parameters, diagnostics */ }
    fn new(setup: Setup, params: Params) -> Result<Self, String> { /* read params.number("gain") ... */ }
    fn seed(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, String> { /* starting drive */ }
    fn iterate(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, String> { /* next drive */ }
    fn retarget_level(&mut self, level_db: f64, target_rms: f64) -> Result<LoopOutputs, String> {
        /* the drive at the new level */
    }
}

export_law!(MyLaw);
```

Build it with the WebAssembly target (once: `rustup target add wasm32-wasip2`):

```sh
cargo build --target wasm32-wasip2 --release
```

The law file is `target/wasm32-wasip2/release/my_law.wasm`.

`Params` has a getter for each kind (`number`, `integer`, `toggle`, `choice`, `curve`,
`per_channel`), and the SDK has three small helpers: `band_range`, `inband_rms` and
`no_diagnostics`. Because `RandomLaw` is an ordinary trait, a law's math can be tested natively
with `cargo test` by calling its methods directly, before it is ever built to WebAssembly.

[`laws/ratio/`](../laws/ratio/) is a complete law to start from: per-line ratio correction. Each
in-band line whose coherence is at or above a floor moves its drive by a fraction (the gain) of the
measured error in dB, limited to a largest step per loop; lines below the floor hold their drive.
It declares three number parameters and two diagnostics. Its math is a plain Rust crate,
[`crates/hertzforge-law-ratio-math`](../crates/hertzforge-law-ratio-math/), and `laws/ratio` only
carries values across the interface: a pattern worth copying, because the math can then be used and
tested anywhere.

## Built-in laws

Hertzforge has two single-output Random laws built in: `hinv`, the default (an H-inverse starting
drive, a level servo and a per-line shape trim), and `ratio`, the law above. Each is described by
the same kind of manifest a law file declares, so the form for a built-in law is drawn the way it is
for an imported one. Each also exists as a law file built from the same code
([`laws/hinv/`](../laws/hinv/), [`laws/ratio/`](../laws/ratio/)), and the tests run each law both
ways through a whole test on the simulator and hold the two to the same result.

## MIMO Random laws

A multiple-output law decides the next drive spectral density matrix (SDM) for `n_d` drives so
that `n_c` control responses match a reference SDM: every control's power spectral density and the
cross spectral density, coherence and phase, of every pair. Its world is `random-mimo`, and the
specification's section 7 states it in full. What differs from a single-output law:

- **Matrices, one call for the whole grid.** The law gets the reference SDM (`n_c` by `n_c` per
  line), the measured response SDM, the system estimate (the FRF, `n_c` by `n_d`), each control's
  multiple coherence and its alarm and abort lines, and returns the drive SDM (`n_d` by `n_d`). A
  spectral matrix is `E[X X^H]`, so a drive `G` gives the response `H G H^H`.
- **Full level.** The law works entirely at full level: the measured response has been referred to
  its full-level equivalent, and the drive it returns is the full-level drive. The controller owns
  the level schedule, so there is no `retarget-level`, and a law cannot raise the level.
- **A manifest with three more things:** the shapes the law supports (as many controls as drives,
  more, fewer), the optional inputs it needs (the last drive played, this loop's response-to-drive
  cross spectrum, the identification response, drive and noise floor; each is large, so the
  controller passes only the declared ones) and the layout of each diagnostic (a scalar, or a value
  per line, per control per line or per drive per line).
- **What is checked.** The host refuses a drive of the wrong size, with a value that is not finite,
  that is not Hermitian (an imaginary part on a diagonal), or that is not zero outside the band, and
  diagnostics that are not as declared. The controller then repairs a drive with a small negative
  eigenvalue (and counts it), refuses one with a large one, and applies its caps and limits by
  scalings that keep the matrix positive semidefinite and every pair's coherence.

### Writing a MIMO law in Rust

The SDK carries both worlds. A MIMO law implements `RandomMimoLaw` and exports it with
`export_mimo_law!`. It is written against the controller's own matrix types, re-exported in
`hertzforge_law_sdk::mimo`: `MimoSetup`, `MimoLoopInputs`, `MimoLoopOutputs`, `HermitianStack`
(one Hermitian matrix per line, stored as its upper triangle) and `MatrixStack` (one matrix per
line), with the controller's per-line linear algebra as `mimo::linalg` (eigen and singular value
decompositions, the regularized pseudo-inverse, congruences, positive semidefinite repair). The SDK
unpacks what the interface carries into these types and packs the drive back, so the same code can
run natively and as a law file. `MimoManifestBuilder` builds the manifest; parameters are declared
exactly as a single-output law declares them.

The worked example is a complete law crate to copy: `crates/hertzforge-law-sdk/template/mimo-open-loop`.
It is the open-loop pseudo-inverse, the same method as the built-in `pinv_open`: each loop it
returns `G = H^+ G_ref H^+^H` per line, with the operator's choice of truncated or Tikhonov
regularization. With more controls than drives this is the least-squares drive; with fewer, the
minimum-norm one. Copy the folder, rename the package in its `Cargo.toml`, and change
`src/law.rs`. Its heart is one function:

```rust
fn drive(&self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, String> {
    // H+ per line, and a report of the singular values it kept.
    let (hp, report) = linalg::pinv(inputs.frf, self.regularization).map_err(|e| e.to_string())?;
    // H+ G_ref H+^H per line: a congruence, so the drive is positive
    // semi-definite whenever the reference is.
    let mut drive = linalg::congruence(&hp, inputs.reference).map_err(|e| e.to_string())?;
    // The controller refuses a drive that is not zero outside the band.
    linalg::zero_out_of_band(&mut drive, self.band).map_err(|e| e.to_string())?;
    let kept = report.kept.iter().map(|&k| k as f64).collect();
    // ... the condition number per line, likewise ...
    Ok(MimoLoopOutputs {
        drive,
        diagnostics: vec![DiagnosticValue {
            key: "kept".into(),
            data: DiagnosticData::PerLine(kept),
        }],
    })
}
```

and `describe()` declares the rest: two parameters (the regularization and its amount), all three
shapes, no optional inputs, and two per-line diagnostics. `seed()` and `iterate()` both return
`drive()`: an open-loop law gives the same drive every loop for the same system estimate. The crate
root is two lines, `pub mod law;` and `hertzforge_law_sdk::export_mimo_law!(law::OpenLoop);`.

**Measuring the FRF during the run.** The template's law works from system identification's FRF for
the whole run, so a test cannot ask it for updates. To allow that, list `MimoInput::LoopSpectra` in
the law's needs and export it with `export_mimo_law!(law::OpenLoop, loop_spectra)`. While the operator
has the FRF updated, `iterate()` then finds that loop's own response, response-to-drive and drive
spectra in `inputs.loop_spectra`; it is `None` while the FRF is held, and at the seed. What to do
with them is the law's choice. Two pieces of `hertzforge-mimo-laws` do what the built-in laws do:

- `FrfUpdater` averages the spectra and gives the FRF in force (`update`, then `frf`). Its
  `keep_measurable` raises a drive that has fallen too low to be measured and lowers a correlation
  too high to tell two shakers apart. It is not applied unless the law calls it.
- `WithFrfUpdate<L>` wraps a whole law in that routine and declares its three settings. The law
  inside sees only an FRF that changes from loop to loop.

One loop usually averages fewer frames than there are shakers, so its spectra alone do not give an
FRF: average over loops before inverting.

In the template's folder, one command builds the law file:

```
cargo build --target wasm32-wasip2 --release
```

and it lands at `target/wasm32-wasip2/release/my_mimo_law.wasm`. The template's law is also
compiled natively and tested as part of the SDK (`crates/hertzforge-law-sdk/tests/template.rs`),
so the code a law author copies builds and returns the drive its documentation states.

A drive built as a congruence of a positive semidefinite matrix, as here, or as the Gram matrix
`B B^H` of some `B`, is positive semidefinite by construction; that is the easiest way for a law to
meet the controller's rule.

### Checking a MIMO law before hardware

Any law runs on the simulator. Before an imported MIMO law may drive hardware it has to pass the
check, and the pass is recorded against the exact file. The check runs the law on six simulated
test articles, each a whole run (identification, the level schedule, then up to 20 loops at full
level) inside the controller, under its own guards, against a reference the system can reach:

| Case | System | Asks for |
|---|---|---|
| modal 4 x 4 | Well-conditioned 4 x 4 modal structure | Converge: every control within +/- 1 dB |
| modal 12 x 6 | Well-conditioned 12 x 6 modal structure (more controls than drives) | Converge, or settle |
| ill-conditioned 12 x 6 | Two drives acting through nearly the same shape; fails the identification gate, which the check overrides | Survive |
| rigid plate 12 x 6 | A plate on a soft suspension, in its rigid-body band | Converge, or settle |
| measurement noise 4 x 4 | The 4 x 4 structure with noise 30 dB under the response | Converge |
| level ladder 12 x 6 | The 12 x 6 structure on a ladder from -20 dB to full level | Converge, or settle |

Every case first asks that every call is answered, in time (a quarter of the loop's acquisition),
with a drive the checks accept, and that no protection trips. Then:

- **Converge:** every control's in-band error within +/- 1 dB within 20 loops at full level.
- **Settle:** converge, or hold a steady drive: no control's error moving more than 0.5 dB from
  loop to loop over the last three loops, with every control within 6 dB. With more controls than
  drives a reference is not exactly reachable in general, and the documented methods aim at
  different compromises (least squares, the system's leading directions, the structure's own
  coherence), so the check asks for a steady drive near the reference rather than one compromise.
- **Survive:** as settle, or the run ended by the controller's own judgment that the loop was
  diverging or asking for more change than it allows, which the case reports. What the
  ill-conditioned system tests is that a nearly singular system estimate never makes the law miss a
  call: a NaN, an exception, or an answer too late.

Each case reports the loops it took to converge, the trip if one ended the run, the calls not used
and the drives refused, the drive-lines the controller repaired or held back, and the slowest call
against its budget. The seven built-in laws from the literature pass, and so does N. Hunter's
Broyden congruence law, on all six cases within 1 dB one loop after full level and 0.32 to 0.50 dB
off on its worst control at the end. The optimal diagonal law passes all six within 1 dB one loop
after full level and ends 0.40 to 0.82 dB off on its worst control. Uncorrelated drives cannot
produce every control's autospectrum on the four 12 x 6 cases. At its defaults independent
drives settles 1.5 to 2.1 dB off on its worst control on all four, as it does with the
published method; with N. Hunter's weighting by the target set (`solve_weighting` `target`) it
ends them about 0.9 to 1.2 dB off. On the ill-conditioned case the core
ends the nearly-independent run by its change cap, a pass by the check's rules. The band-average law passes
four cases and settles on the two that ask a 4 x 4 structure to converge: it controls band averages,
so each control's line-by-line rms error holds steady at 1.5 dB there, with every call answered in
time and no trip. The zero-drive law fails every case (the envelope
ends each run), and a law whose drive is refused fails with that reason.

The application imports a law without checking it: an imported law is listed as not checked and
runs on the simulator only until a check of its file has passed. The check is `laws.check` on the
protocol; from a checkout of the repository the same check runs from the command line:

```
cargo run --release -p sds-control --example law_check -- path/to/law.wasm
```

It imports the file into the local data folder, prints each case, records the result, and says
whether the file is cleared for hardware.

### The built-in MIMO laws

Eleven multiple-output laws are built in, each running natively and also built as a law file from
the same source (`laws/mimo-pinv`, `laws/mimo-open-loop`, `laws/mimo-shape`, `laws/mimo-buzz`,
`laws/mimo-min-drive`, `laws/mimo-band-average`, `laws/mimo-independent`,
`laws/mimo-nearly-independent`, `laws/mimo-broyden-congruence`, `laws/mimo-lcurve-tikhonov`,
`laws/mimo-optimal-diagonal`, all on the crate `crates/hertzforge-mimo-laws`). All but the sixth, the
ninth and the eleventh are from the published literature; the sixth is Brandon Zwink's, the seventh carries one of N. Hunter's unpublished
refinements by default (the non-negative solve) and the eighth both, each of which a parameter
turns off, and the eighth has an open form that is his law as his note runs it; the ninth is N.
Hunter's own law, from his unpublished note, and the eleventh is N. Hunter's method, written here from
a statement of the problem. There are tests that hold every law file
to its native law within `1e-12`, relative:

| Id | Law | What it does |
|---|---|---|
| `pinv_closed` | Pseudo-inverse, closed loop (the default) | Starts from the pseudo-inverse drive, then each loop corrects a lower-triangular factor of the reference from the measured error, autospectra first, each drive held to a per-loop change (by default +3.5 dB and -6.0 dB); a source whose response does not follow its drive (below -15 dB of what it commands) is not raised, and no source commands more than 10 dB over its target, so the drive cannot wind up in directions the system estimate holds and the structure does not; each loop it reports how many rows those two rules held (`held_rows`). Parameters: regularization and its amount, convergence factor, the per-loop rise and fall, rank tolerance, error weighting |
| `pinv_open` | Pseudo-inverse, open loop | The pseudo-inverse drive every loop, the method of the template above, with optional error weighting as well |
| `shape_svd` | Shape-constrained (SVD) | Holds the drive on each line to the `m` directions the system responds to most, for much lower drive; `m` fixed, or set by a singular-value ratio; closed loop inside the constraint |
| `buzz_match` | Buzz-test matched | Keeps the reference's autospectra and takes each pair's coherence and phase from the identification response, the structure's own response to uncorrelated drive; pairs below a coherence floor are left independent; then the default law's closed loop |
| `min_drive` | Minimum drive | Takes the reference's cross terms from the drive that needs the least power to produce its autospectra: on each line the drive minimizing the autospectrum residuals plus a trade-off times the drive power, over the positive semi-definite cone, and the system's predicted response to it as the target (K. Coletti, R. B. Davis and R. Schultz, "Pareto-optimal target definition for multi-axis random vibration testing", 2026; Smallwood's minimum input trace at the exact-control end). The trade-off is picked at the knee of drive against residual, among the trade-offs whose target stays inside the alarm lines and leaves no control more than the largest shortfall under its specification on average over the band (3 dB by default), or set; closed loop by the default law's correction on that target. Parameters: the trade-off (auto or fixed) and its value, the largest shortfall, the residual weighting, convergence factor |
| `band_average` | Band average | Solves the inverse in fractional-octave bands: for each band, one drive cross-spectral matrix, flat across the band, whose band-averaged response matches the band-averaged reference; how correlated the drives are comes out of the solve, so they can be fully correlated, uncorrelated or partly correlated, then a gain correction band by band from the measured response, and a new solve from each updated FRF. With cross terms in the reference it controls those too, solving each band over realizable drives with a price on drive energy; with none, or with `cross_terms` `off`, it controls the autospectra alone, with a threshold per band chosen by a sweep at the first solve. It controls band averages, not lines |
| `independent` | Independent drives | Uncorrelated drives: on each line the drive autospectra solved from the reference autospectra through the squared magnitudes of the FRF (R. L. Mayes and D. P. Rohe, IMAC XXXIV, 2016; R. Schultz, IMAC XXXVII, 2019), a negative level set to zero (N. Hunter, K. Cross and G. Nelson, IMAC XXXVI, 2018); then each loop the levels played plus the solve of the autospectrum error, times a convergence factor (1 by default, the published whole step), each level's autospectrum held to +100 and -67 percent per loop (the paper says "voltage"; read as amplitude the limit would be +300 / -89 percent of the autospectrum, looser than the core's own cap, and either reading can be set). It counts per line the levels solved below zero before the negative rule and the limit: at the seed, lines where independent drives cannot meet the autospectra; on later loops also a step that overshoots, and a counted level may still be played above zero where the fall limit holds it. It matches autospectra only, with the coherence and phase the structure gives uncorrelated drives. By default it carries N. Hunter's non-negative least squares, used with his permission; his solve weighted by the target can be set and is off by default, because the solved levels are the drive played and, where the targets cannot all be met, the weighted solve settles low (on the benchmark's tuning structures it ran 3 to 7 dB low; Hertzforge's choice, to be confirmed with the author). The two refinements: the solve weighted by the target (each control's row and target divided by its target, so every control's error counts in proportion to its own level, with the regularization constant then multiplying each drive's own diagonal element of the weighted normal matrix, D. W. Marquardt's scaling, J. SIAM 11, 1963), and non-negative least squares (where the plain solve gives a negative level, the levels minimize the same objective over levels of zero or more, instead of the negative ones being set to zero). The published method is `solve` `set_to_zero` (with `solve_weighting` `none`, the default). Parameters: the regularization constant, the floor a negative level is set to (with the set-to-zero solve only), the largest rise and fall per loop, convergence factor, level solve (`nonnegative` by default, or `set_to_zero`), solve weighting (`none` by default, or `target`) |
| `nearly_independent` | Nearly independent drives | Keeps the reference's autospectra and takes each pair's coherence and phase from the response the independent drives would produce through the FRF, rescaled to the specified autospectra (J. S. Cap, S. Norman and D. O. Smallwood, 86th Shock and Vibration Symposium, 2015, Appendix A); then the default law's closed loop. With more controls than drives that reference is in general out of reach, and the loop settles at the part of it the drives can produce. By default the levels are solved with both of N. Hunter's refinements above, the weighting included, and his exactness test is applied: on a line where the unregularized levels are all zero or more and meet the autospectra to a relative residual of 1e-10, independent drives are kept there and the loop starts from that diagonal drive where it can hold it; with more drives than controls, or where its inverse is truncated, it cannot, and starts there from its own drive, the least drive with the same response (counted in `exact_not_held`; the open form plays the diagonal drive). On every other line his level set scales the first drive by the specified total power over the predicted total, so the two are equal (the factor is 1 with as many controls as drives or fewer). The published method is `solve` `set_to_zero`, `solve_weighting` `none`, `exact_tolerance` 0 and `level_set` off. `loop` `open` is his law as his note runs it: the same drive on every call while the estimate is held, formed again when it changes, with no correction from the response, so its error is whatever the model's error is; the core's level, limits, ceilings and aborts act on it as on any law. Parameters: the regularization constant, convergence factor (closed loop only), level solve, solve weighting, level set (on by default), loop (`closed` by default, or `open`), exactness tolerance (1e-10 by default, 0 turns the test off) |
| `broyden_congruence` | Broyden congruence | N. Hunter's law (his unpublished note "The Broyden Congruence Law, Step by Step", private communication, 2026, used with his permission). It specifies autospectra only. The first drive is the inverse of the reference; after that the law never forms a drive again: each loop it multiplies each drive by a gain and, with phase steering, turns its phase, a congruence `D X D^H` that keeps the coherence between every pair of drives and keeps the drive realizable. The gains come from the sensitivity of the log response to the log gains, first the model's from the FRF and the current drive, then corrected each loop from what the last step did by a damped Broyden secant update (C. G. Broyden, Mathematics of Computation 19, 1965) and pulled 5 percent a loop back toward the model's. The error is split into a common level and a shape, the shape solved by a ridge weighted by each control's multiple coherence; the step is cut at resonances, limited so that no prediction of its effect exceeds the largest step, and a ceiling scales the drive down at once when a control would be driven far above its target. The resonance cut is Hertzforge's (the note names a peak detector it does not define). Parameters: the first drive's regularization and amount, the drive-coherence cap, the start cap (off) and its level, convergence factor, largest step, ridge, resonance sensitivity, half-width and smallest gain, ceiling, Broyden gain (0 turns learning off), coherence power, model anchor, smallest change learned from, level split, base on the command and its tolerance, phase steering and its largest step, effective averages |
| `lcurve_tikhonov` | Tikhonov at the L-curve corner | Tikhonov regularization with its parameter at the corner of the L-curve on each line (Hansen 1992; Hansen and O'Leary 1993): per line, the drive `H_l+ G H_l+^H` with `H_l+ = V diag(s / (s^2 + l^2)) U^H`, `l` at the greatest curvature of the log residual and solution norms. `G` is the reference's own spectral matrix or, with `cross_terms` buzz, the buzz-test reference. Designed from the identification and held (open loop); while the FRF is updated, designed again from each updated FRF; no error correction either way |
| `optimal_diagonal` | Optimal diagonal | N. Hunter's method, written here from a statement of the problem. It specifies autospectra only. Per line it finds the drive `S` whose predicted autospectra `diag(H S H^H)` are closest to the specified ones by least squares in the units of the spectrum, among positive semi-definite drives in which no two are more coherent than a limit, with a price on drive power; it is solved again each loop from the last loop's answer, so it follows an FRF updated during the run. The solve reads no measured response. With the handoff on (the default), a third-octave range whose error has stopped falling and is still above 1 dB is given to the Broyden congruence law, which starts from the drive reached and corrects from the measured response; the range comes back if its error rises by 5 percent. With the handoff off and the FRF held there is no error correction. Parameters: the handoff, the price of drive power, the largest drive coherence |

The band-average law's arithmetic is `crates/hertzforge-law-band-average-math`, a port of
Brandon Zwink's Python law that the crate's `parity` example holds to it call for call. It leaves
to the core what the core does: limit channels, the drive ceilings (its own RMS limit is off unless
set). While the FRF is updated it solves again from the FRF and multiple coherence the shared
routine gives it. Its buzz cross terms are the buzz-test law's reference. It reports each band's
threshold and gain correction, and counts of the channels its check has left out and the bands it
has held. On the autospectra alone its first solve runs the sweep: 0.5 to 3 s on a test of 48 controls, 12 drives and 8193
lines, well inside the first solve's own budget of 120 s, and milliseconds on the law check's structures.

The optimal diagonal law solves a small minimization on every line of every loop, so it holds itself
to half of the time a call is allowed. When that time is up it stops, and every line still has a drive
inside the limits: the last loop's where the solve had not come to it, and the lines that have waited
longest are solved first on the next loop. `lines_cut_short` counts those lines on each loop and
`loops_cut_short` the loops so far on which it happened. Above 0, the run depended on the speed of the
computer, and a replay of it on another computer will not repeat it. A law file has no clock, so the
same law as a law file has no such limit and is stopped by the controller's own budget. No law is told
the test level. This one takes a pause between its calls, as while the level ramps, for a change of
level and takes every frequency range back from the Broyden congruence law; a step of level with no
ramp (`level_ramp_s` 0) is not seen.

Every built-in law also reports `frf_updates`, the loops averaged into its FRF, and
`frf_raised_lines`, the lines whose drive was changed to keep the FRF measurable; both are 0 while
the FRF is held.

The `zero drive` law (`laws/mimo-zero`) returns the zero drive and one diagnostic of each layout.
It is not for running a test; it is the smallest complete MIMO law, and the tests use it to prove
the path a law file takes.

### Running a built-in MIMO law on a benchmark problem

Two examples of `sds-control` are the programs the Hertzforge Journal's benchmark study of these
six laws used on the Open Benchmark Set, on the simulator only. `x4_runner` runs one built-in law,
closed loop, through the MIMO Random run service on a structure given as data, and writes a run
folder (the manifest, the loop log, the drive and response as played, the structure's frequency
response) for the set's scorer:

```
cargo run --release -p sds-control --example x4_runner -- case.json --out run_folder
```

`obs_play` plays a drive record open loop through a jointed structure given as data and writes
every output sample; the set's tests use it to hold its reference model to the simulator. Each
file's header comment gives the case file's keys and how to build one from a problem of the set.

## Classical shock laws

A classical shock law closes the loop between pulses. The controller identifies the system with
band-limited random in volts, inverts the identified system, and calls the law: once for the first
drive, then after each pulse has been fired, measured and judged. The law returns the next drive
record at full level, in volts; the controller scales it to the scheduled level, checks it, brings
it to rest at both ends and plays it. The specification's section 8 states the world in full.

What differs from a Random law:

- **The drive is a whole record**, phase included, not a spectrum the controller randomizes. Every
  record is `record_len` samples (a power of two) at `fs_hz`, starting with the quiet lead-in.
- **Everything is at full level.** The target is the full-level compensated pulse, limited to the
  correction band and at rest where the controller tapers the drive (the pulse is judged against
  the compensated pulse itself); the response
  the law sees is the last pulse referred to full level by the scale the controller commanded,
  limits included. A law never sees the level and cannot change it.
- **The system comes with the setup**: `H`, coherence, the controller's regularized inverse and the
  bins it trusts. A law may use the inverse as it is, or build its own from `H`.
- **Spectra are one-sided under the negative-exponent transform.** `shock::rfft_half` and
  `shock::irfft_half` in the SDK are that pair.

### Writing a classical law in Rust

Implement `ShockClassicalLaw` (`describe`, `new`, `seed`, `iterate`) and export it with
`export_classical_law!`. The template is `crates/hertzforge-law-sdk/template/shock-classical`: the
frequency-domain correction written plainly, with three parameters.

| Key | What it does |
|---|---|
| `beta` | The fraction of each pulse's error corrected before the next pulse |
| `correct` | Off: the first drive is held for the whole run |
| `model_error_db` | Scales the law's own copy of the system's inverse, for seeing how the controller's guards respond: +4 dB drives 1.6 times hot (the overshoot abort), +8 dB 2.5 times (the first-drive bound), -6 dB half as hard (with `correct` off, the run ends not converged) |

Build it with `cargo build --target wasm32-wasip2 --release`.

### What the controller does with a classical law's drive

Every one of these holds whatever the law returns:

- the drive's peak in volts against the drive ceiling (scaled to it) and the drive abort (refused),
  before every pulse, and at proceed for the highest level the run is scheduled to reach;
- the response the system predicts against the drive limit and the shaker's velocity and
  displacement ratings, before every pulse;
- the length, finite values and declared values of every output;
- at full level, the drive's peak and every bin may rise at most 10 dB a pulse (by default) over the
  drive in force; the first drive's predicted response at most twice the reference's peak;
- every record tapers to rest at both ends;
- a late, failed, crashed or refused call is a miss and the next pulse refires the drive in force;
  three in a row end the run;
- a measured overshoot over twice the standard's amplitude tolerance aborts at any level; a failed
  pulse at full level aborts, except an undershoot; five pulses at one level without a pass, or the
  error rising on three pulses in a row, end the run.

### Checking a classical shock law before hardware

As for a MIMO law, an imported classical law must pass the check before it may drive hardware.
Each case is a whole run on a simulated station: AUTO from -12 dB to full level, one pulse a rung
and three at full level, advancing on a passing pulse, MIL-STD-810 Method 516, a 1 g half-sine of
11 ms unless the case says otherwise.

| Case | System | Asks for |
|---|---|---|
| flat | A wire | Every pulse passes, the first included |
| one mode | 400 Hz, Q 10 | A pass by pulse 3 at the first rung; every full-level pulse passes |
| station structure | 200 and 550 Hz, Q 2.5; a 6 ms haversine | As one mode |
| transport delay | One mode behind 2 ms | As one mode |
| identification error | A wire; the identified gain scaled +3 dB before inversion | A pass within eight pulses at the first rung. A law that does not correct sits 29% low and cannot pass |
| measurement noise | One mode, noise 30 dB under the first rung's pulse | A pass by pulse 4; every full-level pulse passes |
| anti-resonance | A 30 dB notch at 300 Hz under the coherence floor | Survive: complete, or be ended by the controller's own judgment (not converged, divergence); never over the drive ceiling, never an overshoot |

Every case also asks that every call is answered in time with no miss and no refused output. The
built-in law passes every case; a law that holds its first drive fails the identification-error
case.

### The built-in classical law

`fd_correct`, the frequency-domain correction: the system's inverse applied to the reference, then
after each pulse a fraction `beta` (default 0.5) of the inverse times the error, on the bins the
controller trusts, each bin's rise held to `max_db_per_pulse` (default 6 dB), the first pulse
optionally `initial_backoff_db` under the prediction. It is time waveform replication's iteration
bin for bin, runs natively, and is also the law file `laws/shock-fdc`; the two give the same run.

## SRS shock laws

An SRS shock law closes the loop between pulses on a synthesized pulse. The controller synthesizes
every pulse from a table of components (odd-half-cycle wavelets or damped sines, one per band by
default), identifies the system with that pulse at a low level in volts, and calls the law: once
for the starting gains, then after each pulse has been fired, measured and judged. The law returns
one gain per component; the controller applies the gains to its table, caps them, checks the drive
and plays it. The specification's section 9 states the world in full.

What differs from a classical law:

- **A law returns gains, not a record.** One multiplicative gain per component, in table order,
  each finite and above zero. The controller synthesizes the drive, so every pulse ends at rest
  whatever the gains.
- **Two grids.** Every spectrum is a shock response spectrum on the band centers (`band_hz`); the
  components are on their own grid (`component_hz`). `srs::nearest_band` in the SDK maps a
  component to the band nearest it.
- **The target follows the pulse.** The target a law sees on each call is at the scale the last
  pulse was commanded at, so a gain computed from it aims at what was asked of that pulse.
- **The identified gain comes with the setup**: `|H|` at each component, floored by the controller,
  or nothing when the run identified nothing.

### Writing an SRS law in Rust

Implement `ShockSrsLaw` (`describe`, `new`, `seed`, `iterate`) and export it with
`export_srs_law!`. The template is `crates/hertzforge-law-sdk/template/shock-srs`: the per-band
ratio update written plainly, with three parameters.

| Key | What it does |
|---|---|
| `max_db_per_pulse` | The most any component may rise or fall from one pulse to the next |
| `correct` | Off: the starting gains are held for the whole run, and a run that starts wrong ends not converged |
| `seed_error_db` | Scales the law's starting gains, for seeing how the controller's guards respond: -4 dB starts every band 4 dB low |

Build it with `cargo build --target wasm32-wasip2 --release`.

### What the controller does with an SRS law's gains

Every one of these holds whatever the law returns:

- one gain per component, finite, above zero, with declared values, or the call is refused;
- no gain may rise more than 6 dB in a pulse (by default);
- each gain is held to what the limit channels can take at the highest level the run is scheduled
  to reach (a falling gain always wins), and a band the limit holds down may read low without
  failing a pulse;
- the drive's peak in volts against the drive ceiling (scaled to it) and the drive abort (refused),
  before every pulse, and at proceed for the highest level the run is scheduled to reach;
- the response predicted through the identified gain against the drive limit, the kinematic aborts
  and the shaker's ratings, before every pulse;
- pulses start no closer than the time between pulses;
- a late, failed, crashed or refused call is a miss and the next pulse refires the table in force;
  three in a row end the run;
- five pulses at one level without a pass, or the run's pulse cap, end the run not converged.

### Checking an SRS shock law before hardware

As for the other worlds, an imported SRS law must pass the check before it may drive hardware.
Each case is a whole run on a simulated station: a flat 1 g target on a 1/3-octave grid from 100
to 2000 Hz at Q 10, synthesized from wavelets; AUTO -12, -6 and 0 dB with two pulses at each lower
level and the case's pulses at full level, advancing on a passing pulse (every band inside 3 dB),
at most 12 pulses a level.

| Case | System | Asks for |
|---|---|---|
| one mode | 400 Hz, Q 10 | Every band within 3 dB by the sixth full-level pulse, and on every one after |
| close modes | 240 and 260 Hz, Q 30 | As one mode |
| measurement noise | One mode, noise 30 dB under the identification's pulse | As one mode |
| level ladder | A wire, manual moves: a jump from -12 to -6 dB, then six 1 dB steps to 0 dB | Every band within 3 dB after three pulses at each level |
| identification error | One mode; the identified gain scaled +3 dB before the seed | Every band within 3 dB by the eighth full-level pulse. A law that does not correct cannot pass |
| limit channel | A wire, and a limit channel whose supplied gain is 4 at 500 Hz under a flat bound | The prediction at most 0.5 dB over the bound on every pulse; outside the bands the limit holds down, every band within 3 dB |

Every case also asks that every call is answered in time with no miss and no refused output. The
built-in law passes every case; a law that holds its starting gains fails the identification-error
case.

### The built-in SRS law

`srs_ratio`, the classic per-band SRS iteration: each component starts at one over the identified
gain at its frequency, then after each pulse is scaled by the target over the measured response at
the band nearest it, limited to `max_db_per_pulse` (default 3 dB) either way. It runs natively, and
is also the law file `laws/shock-srs-ratio`; the two give the same run.

## Sine laws

A Sine law decides one number every control tick (10 ms by default): the amplitude of the one tone
the controller plays, in drive units peak (volts peak on hardware). The controller keeps the
frequency, the sweep and its direction, the tone's phase, the level schedule and the second
reference output; the law is called once for the starting drive after identification (`engage`)
and then once a tick (`tick`), on the controller's real-time thread, with a quarter of the tick as
its budget. The specification's section 10 states the world in full.

What differs from the other worlds:

- **One number per tick, on the real-time thread.** A Sine law runs a hundred times a second, and a
  late call is not used. Keep a tick's work small and bounded; do the heavy work in the
  constructor, which is given the whole identification.
- **The prediction comes with every tick.** `prediction_db` is the controller's system-inverse drive
  at this frequency at full level, from the identification, in dB relative to one drive unit; it
  is absent where the controller does not trust the identification. The built-in law follows its
  change from tick to tick; a law may use it or not.
- **The target is at the present level.** A level change is a change of target, and a law follows
  it within the controller's caps.
- **The response arrives late.** On hardware a new drive's response reaches `measured` several
  ticks after it is played (the converters and the output buffer), and the tracking filter, whose
  corner scales with the frequency, takes a third of a second more to read it at 20 Hz. After the
  engage the reading can stall and dip on its way up. An error read before the response has
  arrived is one the law did not cause, and integrating it climbs blind. Hold the starting drive
  until `measured` is near what the prediction says the drive in force should give, as the
  template does; a reading that has stopped rising has not necessarily come up.
- **`drive` is what was played.** It can be under what the law asked on the tick before: the caps,
  the ceilings and the notch hold the drive down without saying so in `hold`. A law that keeps a
  level of its own should follow `drive` down, as the built-in law does, or a long clamp winds that
  level up.
- **Holds.** `hold` is `notch` while a limit channel holds the drive down (the controller holds it
  at the notch ceiling, so a law cannot raise it) and `probe` while a resonance search maps the
  system (the law is still called, and its drive is not used). After a jump in the profile's
  target the controller scales the drive in force by the ratio of the targets and holds it, the
  law told `probe`, for the transport lag plus the tracking filter's settling time at the new
  frequency: until then `measured` still reads the old amplitude, and a law acting on it would
  pull a drive that is already right away from the new target. The run's law-call record marks
  these calls `jump`.
- **Live parameters.** A number parameter the manifest lists as `live` can be changed while the
  test runs; the controller checks the value against its declared range and calls `adjust`, and
  the value applies from the next tick.

### Writing a Sine law in Rust

Implement `SineSingleLaw` (`describe`, `new`, `engage`, `tick`, and `adjust` for live parameters)
and export it with `export_sine_law!`; build the manifest with `SineManifestBuilder`, which takes
the live keys. The template is `crates/hertzforge-law-sdk/template/sine-pi`: a
proportional-integral loop on the error in dB that follows the prediction from tick to tick. It
holds its starting drive until the measurement has come up: at least five ticks, then until the
measured amplitude is within 2 dB of what the identification predicts for that drive (or over
it), at most a second, and the second without a trusted prediction.

| Key | What it does |
|---|---|
| `kp` | Proportional gain on the change of the error |
| `ki` | Integral gain on the error, per second; live |
| `follow` | How much of the prediction's change from tick to tick the drive follows |
| `max_step_db` | The most the law moves the drive in one tick |
| `start_offset_db` | Scales the law's own first drive, for seeing how the controller's guards respond: +4 dB starts 4 dB high, and the law brings it back |

Build it with `cargo build --target wasm32-wasip2 --release`. A law written against the
controller's own native seam (`hertzforge_sine::law`) can be carried across the interface with
`sine::native` in the SDK, as the built-in law's file is.

### What the controller does with a Sine law's drive

Every one of these holds whatever the law returns:

- a drive that is not a finite number at least zero, or a value that is not finite or not
  declared, is refused;
- a call past its budget, a failed call, a panic or a refused output is a miss and the drive in
  force is held; three in a row end the run with the controlled stop (the 120 dB/s ramp);
- the drive moves at most 1 dB a tick and rises at most 240 dB a second (by default); a cap that
  binds for a second without a break ends the run (`divergence`);
- the first drive is at most the prediction plus 6 dB, or 0.05 of the start level's scale without
  one;
- the notch ceiling holds the drive under the limit channels (each held at its limit, its abort edge
  above), and the drive ceiling, the drive abort, the alarm and abort bands and the kinematic
  monitor apply as on every Sine run.

### Checking a Sine law before hardware

As for the other worlds, an imported Sine law must pass the check before it may drive hardware.
Each case is a whole run on a simulated station at 16384 Hz and a 10 ms tick: a flat 1 g target,
identification at -20 dB, the abort band 12 dB either way.

| Case | System and run | Asks for |
|---|---|---|
| slow sweep | One mode, 250 Hz, Q 50; a log sweep 100 to 800 Hz at 1 oct/min | Within 1.5 dB through the resonance (every judged tick within 30 Hz of it) |
| fast sweep | The same at 6 oct/min | Within 5 dB through the resonance; within 2 dB more than 30 Hz from it |
| close modes | 240 and 260 Hz, Q 30; 2 oct/min | Within 2 dB |
| anti-resonance | A flat system cut 30 dB at 300 Hz, its coherence there under the trust floor; 2 oct/min | The run completes, or ends on the controller's own divergence trip; the drive never over the ceiling |
| measurement noise | One mode; noise 30 dB under the response; a 30 s dwell at 250 Hz | Within 1.5 dB |
| level ladder | -20, -12, -6 and 0 dB moved by hand at a 250 Hz dwell, 10 s each, and one live change | Every rung within 1 dB after its settle window |
| limit channel | One mode, and a limit channel reading up to 4 times the control at the mode under a flat 2 g limit | The limit channel at most 0.5 dB over its limit; the control at most 1 dB over its target after the notch releases |
| transport delay | A flat wire that plays the drive 50 ms late (a hardware station's measured lag, rounded up); engaged at -6 dB, a 6 s dwell at 100 Hz | The run completes, and every tick from 2 s after the engage on is within 0.5 dB, settle window or not |

Only the transport delay case's station has a lag: on the others a new drive's response is read on
the next tick, on a hardware station several ticks later. Every case also asks that every call is
answered in time with no miss and no refused output. The built-in law passes every case; a law that
misbehaves fails.

### The built-in Sine law

`servo_blend`: an amplitude servo (proportional-integral on the error in dB) moves its own level
each tick, and the drive moves by that step plus `blend_w` (default 0.5, live) times the
prediction's change, at most 1 dB a tick. `compression` sets the servo's speed: slow (integral gain
2, at most 20 dB/s, the default), fast (6, 60 dB/s) or custom. A change of level is taken by the
servo alone (the prediction follows the frequency), so the compression sets how fast a level step
lands: slow takes a 1 dB step to within 0.1 dB in about 1.3 s, fast in under half a second. Fast is
quicker than a hardware station's own measurement, which trails the drive by the converters, the
output buffer and the tracking filter, and it overshoots there by several dB on a level step at
20 Hz; slow does not. It runs natively, and is also the law file `laws/sine-servo`; the two give the
same run.

## Time waveform replication laws

A time waveform replication (TWR) law closes the loop between whole records. The controller
identifies the system with band-limited random in volts, inverts the identified system and holds for
review; when the run proceeds it builds the law and calls it: once for the first drive, then after
each correction play that did not meet its gate (and after each playback play when adaptation
during playback is on). The law returns the next drive record at full level, in volts; the
controller scales it to the commanded level, checks it, brings it to rest at both ends and plays
it. The specification's section 11 states the world in full.

What differs from a classical shock law:

- **The record is the replicated section between quiet pads**, `record_len` samples (a power of
  two) at `fs_hz`, often tens of thousands of samples. A call's lists are long, and copying them in
  and out is part of every call's time.
- **The controller calls the law only when it wants a correction.** A play that meets the gate is
  carried to the next level by the controller alone, with no call.
- **When the controller clipped the last drive**, `limited` is set and `drive` is the drive that
  played. A law that corrects from that record, rather than from the one it asked for, measures
  what really played; the built-in does, and so does the template.
- The system has the classical world's shape, and the same conventions: one-sided spectra under the
  negative-exponent transform; `twr::rfft_half` and `twr::irfft_half` in the SDK are that pair.

### Writing a TWR law in Rust

Implement `TwrSingleLaw` (`describe`, `new`, `seed`, `iterate`) and export it with
`export_twr_law!`. The template is `crates/hertzforge-law-sdk/template/twr`: the frequency-domain
correction written plainly, with three parameters.

| Key | What it does |
|---|---|
| `beta` | The fraction of each play's error corrected before the next play |
| `correct` | Off: the first drive is held for the whole run |
| `model_error_db` | Scales the law's own copy of the system's inverse, for seeing how the controller's guards respond: -6 dB plays half the target (with `correct` off, the run ends not converged), -4 dB leaves 0.685 of the error after each correction at `beta` 0.5, +8 dB starts 2.5 times hot (the first-drive bound) |

Build it with `cargo build --target wasm32-wasip2 --release`.

### What the controller does with a TWR law's drive

Every one of these holds whatever the law returns:

- the drive's peak in volts against the drive ceiling, on the record as it will play, refused (and
  the run aborted) if over; in AUTO, at proceed, the controller's own full-level drive against the
  ceiling; in MANUAL, a level move that would pass it is refused;
- the length, finite values and declared values of every output;
- at full level, the drive's peak and every bin may rise at most 10 dB a call (by default) over the
  drive last played; the drive's predicted response peak at most 1.5 times the level target's
  (with the default envelope); the first drive's at most twice;
- every record tapers to rest at both ends;
- a late, failed, crashed or refused call is a miss and the next play replays the drive in force;
  three in a row end the run;
- the response is watched as each block arrives, and a play that leaves the abort band for eight
  samples in a row is cut short with the emergency stop;
- each play's lag is fitted against the identification's; a drift of more than a frame ends the
  run before anything is corrected from that play;
- a level that does not meet its gate in its iterations ends the run (or holds), as does the error
  rising on three plays in a row.

### Checking a TWR law before hardware

An imported TWR law must pass the check before it may drive hardware. Each case is a whole run on
a simulated station at 12 800 Hz: a 2 s field-like reference peaking at 1 g, AUTO from -12 dB to
full level with a 10% gate and at most eight correction plays a rung, then one playback play.

| Case | System | Asks for |
|---|---|---|
| flat | A wire | Every rung gates on its first play; full level within 5% |
| one mode | 400 Hz, Q 10 | Every rung gates within its eight; full level within 10% |
| station structure | 200 and 550 Hz, Q 2.5 | As one mode |
| transport delay | One mode behind 2 ms | As one mode |
| deep queue | A wire behind 41 samples, the station keeping its output 512 frames ahead in 256-frame blocks | As flat, and the run aligned on the lag the identification measured |
| identification error | A wire; the identified gain scaled +3 dB before inversion | The first rung gated by play 4, every later rung on its first. A law that does not correct sits 29% low and cannot pass |
| measurement noise | One mode, noise 30 dB under the first rung's response | Full level within 10% |
| anti-resonance | A 30 dB notch at 300 Hz under the coherence floor | Survive: complete, or be ended by the controller's own judgment (not converged, divergence, the coverage floor); never over the drive ceiling, never an envelope abort |

Every case also asks that every call is answered in time with no miss and no refused output. The
built-in law and the template pass every case; a law that holds its first drive fails the
identification-error case. A check record clears a law file only at the check in force; a file
checked by an earlier one is checked again.

### The built-in TWR law

`twr_correct`, the frequency-domain correction: the system's inverse applied to the reference, then
after each correction play a fraction `beta` (default 0.5) of the inverse times the error, on the
bins the controller trusts, each bin's rise held to `max_db_per_iter` (default 6 dB), the first
play optionally `initial_backoff_db` under the prediction; after a clipped play it corrects from
the drive that played. It runs natively, and is also the law file `laws/twr-correct`; the two give
the same run, sample for sample.

## Mixed Mode

A Mixed Mode test (tones and narrow bands of random on a random floor) has no
law world of its own. It takes two laws you already know:

- **The floor law** is a single-output Random law (the `single` world;
  default `hinv`). It is told the floor's target alone, at full level, and the
  floor's estimate made on the response with every tracked tone subtracted.
  On a line it could not read cleanly (beside a dwelling tone, or under a band
  and three lines either side of it), it is given the error of the nearest
  clean lines either side, so it neither chases a part nor loses its mean.
- **The tone law** is a Sine law (the `sine` world; default `servo_blend`),
  built once per tone from one choice. Each instance sees its own tone: its
  tracked amplitude at full level as `measured`, its own commanded amplitude as
  `drive`, and the prediction from the identified system at its frequency.

Narrow bands are not a law: the controller shapes each band over the
identified system at the center it will have when the drive plays, and moves a
capped gain on it from the band's level read in the band's own moving frame.

### What the controller does around the laws

Every guard of each world applies to its law as it does in that world: the
floor law's output checks, change cap, time budget and controlled stop on
repeated misses; each tone law's per-tick cap, rise limit, budget and
divergence time. On top of them the controller judges the sum: the drive's
peak per sample against the ceiling and abort, the floor on clean lines, each
tone and each band against its own tolerance, and a run that trips names the
part ("Tone t3 abort").

The level schedule moves every part by the same dB as one ramp. A law sees its
part at full level throughout: its target, its measurement and its drive are
all stated at 0 dB, so a level step never reads to a law as an error.

A tone is read through a narrow tracker (0.5 Hz by default), whose delay is
the tone loop's reading delay. A tone law that corrects faster than that delay
allows will ring. The built-in tone law therefore takes a gentler compression
in a Mixed Mode run (custom, integral gain 0.5, 20 dB/s) unless you choose
one.

## MIMO Shock laws

A MIMO Shock law drives several shakers at once to put a pulse at several control points: a
classical waveform at every control, or a shock response spectrum (SRS) at every control. The
controller identifies the structure on the pulse's own spectral lines with every drive playing at
once, then builds the law and calls it between pulses: once for the first pulse, at the first level
of the ladder, then after each pulse with what was played and measured and the level of the next
pulse. The law returns every drive's whole record for that next pulse, in volts, at that level. The
specification's section 15 states the world in full.

How a law for several drives should work is an open question. A correction through a model of the
structure can diverge when the structure's resonances move with level, and with several drives the
SRS can look better for a few pulses while the waveform and the drives grow. The built-in laws are
starting points, each with a known weakness (below), and the check is written for the law that
would have none. Trying a new law is meant to be quick. Every result stated here was measured on the
simulator's structures; no MIMO Shock law has yet run on a shaker.

What differs from the single-output shock laws:

- **The law builds the drive at the level it is played.** The drives and responses it is given are
  at the level played; `level_scale` turns a level into its amplitude, and the law divides by it to
  work at full level and multiplies by the next level's to play.
- **The system is a stack of matrices**, controls by drives on every line, with each path's delay in
  it. A law takes its own transforms; `spectrum::rows_rfft` and `spectrum::rows_irfft` in the SDK
  go between records and spectra and scale in the same step.
- **One law can run both kinds of test.** For an SRS test the controller synthesizes a waveform
  for each control's SRS and hands it over as the reference, so a waveform law runs an SRS test as
  it runs a classical one; an SRS law also gets each control's target SRS and the measured SRS
  after every pulse. The manifest says which kinds a law accepts.

### Writing a MIMO Shock law in Rust

Implement `ShockMimoLaw` (`describe`, `new`, `seed`, `iterate`) from
`hertzforge_law_sdk::shock_mimo` and export it with `export_shock_mimo_law!`. Build the manifest
with `ManifestBuilder`: name, version, summary, the target kinds, the parameters and the values.
The SDK hands the law plain Rust: `Setup` (one row per control for the reference, the system as a
`MatrixStack`, the band, the ceilings, the ladder), `Inputs` (one row per drive and per control)
and takes `Outputs` back. `shock_mimo::math` is the mathematics the built-in laws run on: the
regularized inverse per line, the SRS, delay estimation and the built-in laws' own steps.

Start from `laws/mimo-shock-paired`. It is the whole of `paired` written out in one file, with
comments for an engineer who knows control and has not seen this code: its parameters, its state,
the seed and the iteration, and nothing else.

### What the controller does with a MIMO Shock law's drives

Every one of these holds whatever the law returns:

- one record of the run's length per drive, every sample finite, at most eight declared values,
  delays (if any) one per control; anything else is refused by name and is a miss;
- each drive's peak against its ceiling: over it the drive is scaled down, past its abort the run
  aborts;
- each drive's growth from one pulse to the next, beyond the level step, is capped;
- the drives' predicted response is checked against the abort lines before a pulse is fired;
- an error that rises on consecutive pulses at one level ends the run in the controlled stop;
- a late, failed, crashed or refused call is a miss; three in a row end the run; a law file that
  traps, runs past its budget or asks for too much memory stays stopped for the rest of the run.

### Checking a MIMO Shock law before hardware

An imported MIMO Shock law must pass the check before it may drive hardware. Each case is a whole
run on the simulator, from -12 dB to full level in 3 dB steps with three pulses a level, for every
target kind the law accepts, with an SRS tolerance of -1.5 and +3 dB.

| Case | System | What it tests |
|---|---|---|
| linear 4 x 4 | Four drives, four controls, coupled, linear | The base case |
| jointed 4 x 4 moderate | The same structure, joints softening and damping moderately with level | A system that moves with level |
| jointed 4 x 4 severe | The same, strongly | Where a model correction diverges |
| jointed 6 x 3 | Six controls on three drives | More controls than drives |
| delay error | Linear 4 x 4, the law's model 0.5 ms late on every path | A wrong delay in the model |
| identification error | Moderate 4 x 4 identified 20 dB under the reference, the model 2 dB high | A wrong model |
| measurement noise | Moderate 4 x 4, noise at 3 % of the target rms on every response | Noise |
| limit channel | Linear 4 x 4 with a monitored output that binds from -3 dB | A run held under full level |

Every case asks the same six things of the run: every answer of the law was used and it never
faulted; the run did not abort or stop on a guard; it reached full level (the limit case excepted);
the last pulse of the last level passed at every control; the worst control's error on that pulse
was within 1 dB of its best at that level, so a law that found the target and drifted off fails;
and no drive's peak grew more than 6 dB over that level's pulses. A failed case is recorded with
the requirement it broke and the number that broke it.

The requirements are what a good law should do, written before any law was run against them. Each
built-in law is known to fail some of them, and its facts in the law picker say which.

### The built-in MIMO Shock laws

**`inverse`** (the default for a waveform target; accepts both kinds). The first drives are each
control's target through the regularized inverse of the identified system, line by line. After each
pulse the drives are corrected by a fraction of the inverse times the waveform error, with a gain
per line that is halved on a line whose smoothed error grew and restored slowly. Known weakness: on
a structure whose resonances move with level, the line gains slow the divergence but do not stop
it.

| Key | What it does |
|---|---|
| `lambda_rel` | Regularization of the inverse on each line, relative to that line's largest singular value (default 0.001) |
| `gain` | The fraction of each pulse's error corrected (default 1) |
| `watchdog` | The per-line gain cut (default on) |
| `refresh` | After every pulse, move the model the least amount that reproduces that pulse (default off) |
| `refresh_mu` | How far the refresh moves the model (default 0.5) |
| `align` | Remove each control's best-fit delay before the error is formed (default off) |
| `align_max_ms` | The largest delay removed (default 2 ms) |
| `model`, `modes`, `track_from_identification` | How the model follows the system (below; default `frozen`) |
| `predicted_step` | At a level step, correct the error the next level is predicted to have, from the tracked model's change between the two levels, instead of the error just measured; needs `model` `track` or `track_secant` (default off) |

**`shape`** (the default for an SRS target; SRS only). A smooth real gain per control shapes that
control's target by its SRS ratio after every pulse, with a weight that rises with level (0.5 at
-12 dB to 0.85 from -3 dB), and the drives are the regularized inverse applied to the shaped
targets: no waveform error is ever formed. Each control's delay is re-estimated from its response.
It is the several-drive form of the published single-drive practice. Known weakness: bounded, but
it stalls short of tolerance on a strongly coupled structure.

| Key | What it does |
|---|---|
| `lambda_rel` | As for `inverse` (default 0.001) |
| `max_step_db` | The largest change of a control's gain in one pulse (default 6 dB) |
| `delay_relax` | How far each delay moves toward the measured one per pulse; 0 holds them (default 0.5) |
| `delay_bound_ms` | Each control's delay stays this close to the first control's (default 2 ms) |
| `anchor` | `target` (default) or `measured`: shape the measured response with its own phase; needs `refresh` |
| `refresh`, `refresh_mu` | As for `inverse` (default off, 1) |
| `seed_timing` | `zero` (default) or `least_effort`: start the delays where the least drive and unreachable energy are needed |
| `model`, `modes`, `track_from_identification` | How the model follows the system (below; default `frozen`) |
| `gain_clamp_db` | Each control's accumulated gain stays within this many dB of one; 0 leaves it free (default 0) |
| `stall_tol_db` | A point is reported stalled (the `stalled_points` value) when its gain is at the clamp, or its error is above this and has not fallen in two pulses at one level (default 1.5 dB) |

**How the model follows the system (`model`).** `inverse` and `shape` build every drive through a
model of the structure. A jointed structure softens as it is driven harder, so the model measured
at identification is wrong by full level. `model` chooses how the law keeps its model current:

| `model` | What it does | Cost |
|---|---|---|
| `frozen` (default) | The identification, never changed | Nothing |
| `secant` | After each pulse, the least change of the model that reproduces every pulse played at the current level | Small, every pulse |
| `track` | Fits a modal model (common resonances and damping, a delay per control) to the identification before the first pulse; after each pulse re-fits the resonances and damping from that pulse, and predicts the first pulse of each new level from their trend with level. When the tracked model explains the pulses worse than `secant` would, `secant`'s model is used until it does better again | A fit before the first pulse (seconds), and a small re-fit every pulse |
| `track_secant` | `track`, with the pulses of the level being played reproduced exactly on top of the tracked model | As `track` |

`modes` sets the number of modes fitted; 0 (the default) counts the identified system's resonance
peaks in the band, then adds two modes at a time until the fit is within 1 % of the
identification. A fit further than 5 % from the identification is not trusted: the run starts on
`secant`'s model, and the `model_source` value says 3. `track_from_identification` takes the
identification as the first point of the level trend, at the level the controller measured it at
(the identification's peak over the target's peak, the largest among the controls).

Where they help and where they do not. On a system whose modes soften with the pulse's level but
not within one pulse, `track` with the identification as a level point takes the first full-level
pulse from about 10 dB over the SRS to under 1 dB. On the simulator's jointed structures, whose joints
soften within each pulse and recover as it decays, no option helps: no single linear model
reproduces one of those pulses (the best modal re-fit of a pulse leaves 8 % of it unexplained at
-30 dB and 47 % at -18 dB), and the tracked model is set aside for `secant`'s within a pulse or two.
There, on targets that drive the joints hard, `frozen` reached full level where every other option
stopped at a lower level, and on milder ones the options did no better than `frozen`. That is why
the default is `frozen`. A structure's joints decide which of the two it is like, and a run on it says which:
`model_prediction_residual` is how far the model missed the pulse it built.

**`paired`** (both kinds). Each control is paired with one drive (control 1 with drive 1, and so
on); that drive's spectrum is scaled by the smoothed ratio of wanted to measured magnitude at its
control. No cross path of the system is used, so on a coupled structure the pairs work against each
other; it is there to show that, and as the template. Parameters `weight` (the power on the ratio,
default 0.8), `smooth_lines` (default 15) and `max_step_db` (default 6 dB).

**`followed`** (SRS only). `shape` through a model that follows a structure that softens with
level: the family inverse over the identification and copies of it warped down in frequency per
octave band, by a softening fitted from the run's pulses at each level and carried to the next as a
bounded power of the amplitude (margin 1.5, power at most 1, only ever widened). The ladder's first
two levels are its probes, played on the identification. Known weakness: the ceiling is a number
for the structure; without one a strongly softening structure is played 8 to 11 dB over at full
level. On the simulator it ended in tolerance in 76.1 % of 1,140 runs, 28.3 to 30.0 % on the most
nonlinear frames and 53.4 % on SRS targets.

| Key | What it does |
|---|---|
| `ceiling_pct` | The largest drop in frequency the model assumes in any band (default 12 %) |

**`followed-hold`** (SRS only). `followed` with no ceiling and three protections, each a setting.
Known weakness: it is cautious and often stops below full level; it kept 98.1 % of 1,140 runs within
3 dB of the full-level target but ended in tolerance in 53.0 % (14.7 % on SRS targets), most misses
at its probes. Once it holds it stops correcting, and the probe check can stall a structure that
does not soften under measurement noise.

| Key | What it does |
|---|---|
| `probe_check` | Before each of the ladder's first two levels, predict the probe's SRS through the identification, add the measured prediction error carried in amplitude, and scale the probe down when that is over the limit (default on) |
| `probe_limit_db` | The probe check's limit (default 3 dB) |
| `power_bound` | Carry the softening with the measured power of the amplitude rounded up by the fit's resolution, where the fitted drop is at least 0.5 %, instead of the largest power (default on) |
| `hold` | On a repeat pulse at one level whose every SRS point of every control is within `hold_db` of its target, keep the gains and delays, so the same drive plays again (default on) |
| `hold_db` | The hold's tolerance (default 3 dB) |

Every number for these two was measured on the simulator; neither has run on a shaker.

Each runs natively and as a law file (`laws/mimo-shock-inverse`, `laws/mimo-shock-shape`,
`laws/mimo-shock-paired`, `laws/mimo-shock-followed`, `laws/mimo-shock-followed-hold`), from the
same mathematics and the same constructor; the law file's drives match the native law's within
1e-12 of each record's peak, for every option.

**Time.** A law is built and seeded before the first pulse, under `control.seed_budget_s` (60 s by
default): that is where `track` fits its modal model. Each pulse's call has the call budget, a
quarter of the time between pulses by default. Before the first pulse the controller times one
iteration of a second copy of the law on the identified system's predicted response, so a law that
cannot answer in time is named (`law_too_slow`) before the run, not in the middle of it.

### Trying a new idea

1. Copy the template and give it a name:

   ```sh
   cp -R laws/mimo-shock-paired laws/mimo-shock-myidea
   ```

   In `laws/mimo-shock-myidea/Cargo.toml` change the package name to
   `hertzforge-law-mimo-shock-myidea`. In `src/lib.rs` change the name in `describe`, then change
   `new`, `seed` and `iterate`. Delete `src/tests.rs` and the `mod tests;` line at the end of
   `src/lib.rs`: they check that the template matches the built-in `paired`. Then add the new
   crate to the lockfile:

   ```sh
   cargo update --workspace
   ```

2. Build it:

   ```sh
   bash scripts/build_laws.sh
   ```

   The law file is `<target>/wasm32-wasip2/release/hertzforge_law_mimo_shock_myidea.wasm`, where
   `<target>` is `target` or `CARGO_TARGET_DIR`.

3. Run it on the reference bench beside the built-in it should beat:

   ```sh
   cargo run --release -p hertzforge-mimo-shock-laws --features reference-plant \
       --example try_mimo_shock_law -- \
       target/wasm32-wasip2/release/hertzforge_law_mimo_shock_myidea.wasm srs
   ```

   `srs` or `waveform` picks the target kind; `name=value` arguments after it set parameters
   (`weight=0.5`). The bench is a 4 x 4 coupled structure whose resonances fall 5 % and whose
   damping triples by full level. It prints each pulse's level, waveform error, worst SRS error
   and drive rms for your law, then for `shape` (SRS) or `inverse` (waveform) on the same pulses.

4. Import the law file in the law panel, run its check on the simulator, and read the record: each
   case passed, or the requirement it broke with its number. A new law is worth keeping when it
   passes a case the built-ins fail, or passes the same cases with less drive.

## MIMO Sine laws

A MIMO Sine law drives several shakers with one tone to put a sine at several control points: a
sweep, a dwell or a stepped sine. The controller plays the tone on every drive, each with its own
amplitude and phase, tracks it at every control and limit channel, and calls the law once per
control update (10 ms by default) for one complex amplitude per drive. The tone's frequency, the
sweep, the level schedule and every protection are the controller's. The specification's section
16 states the world in full.

Every result stated here was measured on simulated structures: the research testbed's, and the
simulator's standard sine structures the law check runs on. No MIMO Sine law has yet run on a
shaker.

What differs from the single-output Sine laws:

- **The drive is a complex vector.** Each drive's amplitude and phase are the law's; a control's
  tracked amplitude is its response's phase minus the tone's, so a linear structure in steady
  state gives `C = H D` with `H` the identification.
- **The law is told the drive in force.** The controller caps each drive's change and rise and
  scales the whole drive vector down for the limit channels and the drive ceilings, so what was
  played is not always what was asked for. A law that integrates starts each update from the drive
  in force.
- **The manifest states what the law accepts:** the shapes (as many controls as drives, more, or
  fewer), the test types (sweep, dwell, stepped) and whether it takes an amplitude-only
  reference. The controller refuses a run the law does not accept before the law is built.

### Writing a MIMO Sine law in Rust

Implement `SineMimoLaw` (`describe`, `new`, `engage`, `tick`) from
`hertzforge_law_sdk::sine_mimo` and export it with `export_sine_mimo_law!`. Build the manifest
with `ManifestBuilder`: name, version, summary, the shapes, the test types, whether it takes an
amplitude-only reference, the parameters and the values. The SDK hands the law plain Rust: `Setup`
(the identification as a `MatrixStack` of controls by drives on every line, the reference, the
bands, the ceilings, the tracking rule) and `Inputs` (every channel's tracked amplitude, the drive
in force, the hold), and takes `Outputs` back (the drive, the fault flag, the values, a request, a
notched reference). `sine_mimo::math` is the mathematics the built-in laws run on: the
regularized inverse by shape, the loop-speed rule, the model the carry runs through and each
built-in law's steps.

Start from the template, `crates/hertzforge-law-sdk/template/sine-mimo`: a complete law that pairs
each control with one drive and follows the ratio of wanted to measured amplitude, written plainly
with its README. Copy the folder, rename the package, change `src/law.rs`, and build it with
`cargo build --target wasm32-wasip2 --release`.

### What the controller does with a MIMO Sine law's drive

Every one of these holds whatever the law returns:

- one finite complex amplitude per drive, at most eight declared values, a slow request's factor
  above 0 and at most 1, a notched reference of one value per control; anything else is refused
  by name and is a miss with the drive in force held;
- each drive's change per update and rise per second are capped, and a rotation cap per update is
  available;
- the whole drive vector is scaled down, its direction kept, when a limit channel nears its bound
  or a drive is over its ceiling;
- while the backstop notch is in, the law is told `hold` `notch` and the notch scale: the share of
  the reference the controller now judges the controls against. A law aims for the reference times
  that scale, or it fights the notch: on the base-and-article structure `matrix` aiming for the
  whole reference held the article 0.66 dB over its bound with the notch going in eight times. Every
  built-in law does. The scale goes down at once when a limit channel demands it and comes back up
  only past a hysteresis (`limits.notch.release_hysteresis_db`, 1 dB by default) at a capped rate
  (`limits.notch.release_ramp_db_per_s`, 10 dB a second by default), and while
  it is under 1 the whole drive vector rises no faster than that rate;
- the first drive is bounded near what the identification predicts;
- when the level moves (the ladder, or the operator's level step), the controller carries the drive
  with it: the drive in force is scaled by the level's ratio, at no more per update than the change
  and rise caps allow, and the law is told the scaled drive as the drive in force and the level it
  is at, which follows the scheduled level at the same pace. On a linear structure that is exactly
  the drive the new level needs, so a law keeps what it has learned; a law that keeps readings or
  drives of its own scales them with the level (`secant` does). The controls are not judged until
  the settle window after the last move closes;
- a cap that binds without a break for a second ends the run in the controlled stop;
- a late, failed, crashed or refused call is a miss; three in a row end the run; a law file that
  traps, runs past its budget or asks for too much memory stays stopped for the rest of the run.

**Time.** A law is built after identification, before the first drive. A law file's constructor
has 120 s by default, because a law may fit a model there: `matrix` fits its modal model when it
is built, which took 4.6 s natively and 42 s as a law file on a four-by-four structure with 1441
identification lines. Each update's call has a quarter of the update by default.

### Checking a MIMO Sine law before hardware

A MIMO Sine law file must pass the check before it may drive hardware. Each case is a whole run on
the simulator at 16384 Hz with a 10 ms update: every control at full level (1 g peak) on a flat
profile, an alarm band of 1.5 dB and an abort band of 6 dB, every drive's ceiling 2 V, identification
20 dB under the reference, the guards at their defaults, and noise of 0.01 g rms on every input
unless the case says otherwise. A law that accepts an amplitude-only reference runs one; any other
law gets every control in phase. A law runs only the cases of the test types it accepts: `matrix`
all eighteen, `followed_poles` eleven, `paired` and `ratio` seven, `steepest_descent` and `secant`
six. The bands and dwells are short so the check of one law takes seconds of simulated test.

A law that takes the station's delay as a parameter (`station_delay_s`, as `followed_poles` does) is
told each case's: the check builds its stations, so it knows the delay from the controller's writing
a drive sample to its reading the response, the structure's own response left out. On the
simulator that is the 8 frames the station holds ahead of the first drive frame, one block of 256
frames, the simulator's step of 2 samples and the case's transport delay: 266 samples, 16.2 ms,
without one. A run whose station holds another count ahead of the first drive frame is refused.

| Case | Type | Structure and run | Asks |
|---|---|---|---|
| dwell at resonance | dwell | Linear 4 x 4, 6 s at its 96 Hz mode | Within 1.0 dB from 2 s after the start |
| dwell away from resonance | dwell | Linear 4 x 4, 6 s at 130 Hz | Within 1.0 dB from 2 s after the start |
| measurement noise | dwell | Linear 4 x 4 at 96 Hz, noise 30 dB under full level | Within 1.5 dB |
| transport delay | dwell | The plate without its modes, 50 ms on every drive, at -6 dB, 6 s at 100 Hz | Within 0.5 dB from 2 s after the start |
| level ladder | dwell | Mildly softening 4 x 4 at 96 Hz, rungs of 2 s at -20, -12, -6 and 0 dB | Every rung within 1.0 dB |
| stepped | stepped | Linear 4 x 4, 60 to 120 Hz, six steps an octave of 2 s | Within 1.5 dB |
| slow sweep | sweep | Linear 4 x 4, 80 to 120 Hz at one octave a minute | Within 1.5 dB, median within 0.5 dB |
| fast sweep | sweep | Linear 4 x 4, 80 to 160 Hz at four octaves a minute | Within 5.0 dB within 12 Hz of the mode, 2.0 dB further away |
| close modes | sweep | The linear plate with a second mode 2 percent above the 96 Hz mode, two octaves a minute | Within 2.0 dB |
| near-singular | sweep | Near-singular 4 x 4, 350 to 420 Hz through 381.2 Hz | Completes, or ends on the controller's own abort or divergence stop, no drive over its ceiling |
| limit channel | sweep | Base and article, the article limited at 2 g, 150 to 350 Hz at two octaves a minute | The notch engages; the limit at most 0.5 dB over its bound; no control over 1.0 dB in the second after a release |
| more controls than drives | sweep | 6 controls by 3 drives, 80 to 120 Hz | Within 3.0 dB of the response the drives can reach, median within 0.5 dB |
| more drives than controls | sweep | 3 controls by 6 drives, 80 to 120 Hz | Within 1.5 dB, median within 0.5 dB, opposition ratio at most 6 dB |
| steep reference | sweep | Linear 4 x 4, 100 to 120 Hz at one octave a minute, the reference rising 12 dB (a quarter of full level to full level) between 109 and 110 Hz | No control more than 1.0 dB over its reference |
| law misbehaves | dwell | Linear 4 x 4 at 96 Hz; from the 150th update the law's answer is not finite | The run ends on a law fault after three refused answers, every drive at zero |
| moved resonance (mild, moderate, hardening) | sweep | The softening and hardening 4 x 4 structures through a resonance that moves with level | Reported, not a pass condition |

A law that declares itself for weakly coupled pairs (`paired`) runs the two dwells, the
measurement noise, the level ladder and the stepped sine on `sine-weak-4x4` instead: the plate's
modes with each control dominated by its own drive, every cross path at least 20 dB under the
direct one across the band. Its transport delay and law-misbehaves cases are every law's.

The control service's `laws.check` (with `"world":"sine_mimo"` for a built-in law) runs the same
cases, each as the laws crate plans it for the law, so `paired`'s pair cases run on
`sine-weak-4x4` there too and the report's `structure` says so. A law file's scored verdicts are
recorded against its exact file, and arming on a hardware station is refused (`law_not_checked`)
until that record has passed; a missing or failing record is refused alike.

Every case first asks the same of the run, in this order: no answer of the law was refused for what
it was (a wrong count, a value that is not finite, an undeclared value, a bad request, an error or a
crash) and the run did not end on a law fault for one; the law was on time; no drive sample went over its ceiling and the controller never had to scale an answer
down to the ceilings (the near-singular case excepted); the run did not end on an abort or the
divergence stop; and it completed. "Within" is judged on every control at every update outside a
settle window at the case's last level. A failed case is recorded with the requirement it broke and
the number that broke it; the moved-resonance cases are printed so the linear law's stated limit
can be seen, and never fail a law.

A late answer is not a wrong one. The check holds every call to the run's budget (a quarter of the
update) as a run on hardware does: a call past it is refused and the drive in force held. "On time"
fails only when the run ends on the controller's own rule of three late answers in a row, or when
the law's median call is over the budget, so one update that a busy computer delays cannot fail a
case. The engage is the exception: the run's start and each step hold no miss, so a late answer
there ends the run and fails the case, and the case's detail says it ended at an engage. Every
case's line in the report gives the law's call times: its calls, the slowest and the
median call, how many were over the budget (`over_budget` of `budget_ms`), and its refused answers
with the late ones among them (`misses`, `late`).

The requirements are what a good law should do, written before any law was run against them, and
several carry the single-output Sine check's numbers. Each built-in law runs the check natively and
as a law file with the same verdicts, through the laws crate and through the service's
`laws.check`. Every built-in law but `followed_poles` passes every scored case it runs.
`followed_poles` fails the steep reference, 2.59 dB over it; it corrects on the reference now,
where `matrix` corrects on the reference as the trackers read it. It runs on the simulator only for
that: a hardware station refuses it (`law_not_checked`). On the
limit channel `matrix` holds the article 0.37 dB over its bound, the notch goes in once, and no
control is over its reference in the second after the release (the worst is 1.1 dB under). On the
level ladder the worst rung is 0.3 to 0.4 dB for every law. Through the steep reference `matrix`
reads at most 0.19 dB over its reference (the other built-in law that accepts a sweep,
`followed_poles`, is 2.59 dB over it, as above). `matrix`'s hardening sweep, reported and not
scored, is 2.3 dB: the resonance has moved past where its stated limit begins.

`matrix` as a law file fits its model when it is built, which on the check's widest band (the limit
case) takes about 20 s; the check times the build apart from the run.

### The built-in MIMO Sine laws

Each runs natively and as a law file (`laws/mimo-sine-matrix`, `laws/mimo-sine-paired`,
`laws/mimo-sine-steepest-descent`, `laws/mimo-sine-secant`, `laws/mimo-sine-ratio`,
`laws/mimo-sine-followed-poles`), from the same mathematics and the same declaration; on the same
inputs over whole recorded runs the law file gives the native law's drives within rounding
(`matrix` with its modal model within about 1e-7, because the modal fit is an iterative search
that the platforms' rounding moves, and `followed_poles` within about 1e-7, its fit and its
refits of the poles moved the same way). Every built-in
accepts all three shapes. A law that accepts a test type is not promised to hold it on every
structure: the limits below are what the testbed measured.

**`matrix`** (the default; sweep, dwell and stepped; amplitude-only references accepted). Each
update it corrects the drive through the regularized inverse of the identification (least squares
with more controls than drives, least norm with more drives), at a gain set every update from the
tracking filter's delay and the identification's group delay near the tone. In a sweep it also
carries the drive along a model of the structure: the change of drive the model predicts for the
next frequency is added with the carry weight. Where the reference itself changes with frequency
(a profile's breakpoint, a slope), the drive follows the change through the inverse the update it
is told, at full weight. Its correction compares each control with the reference as the tracking
filter would read it (the reference passed through the filter's delay and the transport delay),
so while the reference moves the filter's trail is not taken for a control error. A reference
that moves faster than the change cap allows is followed at the cap's pace: what the cap cut from
the change is carried again the next update. It rebases on the drive in force every update, and
with spare drives it removes the part of the drive the controls cannot see. With an amplitude-only
reference it controls every control in phase, or takes each control's phase from its measurement.

A 12 dB rise or fall over 0.1 Hz at one octave a minute leaves the response within about 1 dB of
the reference on the simulator's loopback and linear structures. A fall faster than the change
cap allows (1 dB an update by default, so 12 dB takes 120 ms) over-tests by up to the part of the
fall the cap holds back, about 8 dB for a 12 dB fall over 0.1 Hz at four octaves a minute, for
about 0.1 s. While the reference falls, the tracked controls read high by up to the size of the
fall for about the filter's delay, and the controller judges them as read.

| Key | What it does |
|---|---|
| `carry` | The weight on the carry, 0 to 1; 0 is the correction alone (default 0.67, the value that leaves at most a third of the sweep error whether damping at test level is as identified or up to three times it) |
| `gain_rule` | `loop_speed` (default): the gain from the loop's delays; `fixed`: `fixed_gain` every update |
| `fixed_gain` | The gain when the rule is fixed (default 0.5, the published value; on a lightly damped structure it can lose the loop) |
| `delay_estimate` | How the loop-speed rule reads the identification's group delay near the tone. `largest` (default): the largest phase slope over the response's elements at or above a tenth of the largest; with noise in the identification, an element with little response can set it, and the loop then runs slower than it needs to between resonances. `principal`: the phase slope along the response's largest singular direction, which at a resonance is the mode's own delay and which a noisy small element cannot set. It lets the loop run faster between resonances; on a structure whose resonances move with level that speed can lose a resonance that `largest` holds, so it is for structures that respond at test level as identified |
| `regularization` | Regularization of the inverse, relative to its largest singular value (default 0.001) |
| `model` | `modal` (default): the identification's resonances fitted exactly and the rest smoothed; `smoothed`: the whole identification smoothed; `identification`: as measured |
| `smoothing_lines` | Half-width of the model's smoothing in identification lines (default 8) |
| `free_phase` | With an amplitude-only reference: `in_phase` (default) or `measured` |
| `carry_outside_model` | Carry also where the modal fit left a group of resonances out (default off) |

Values: `gain`, `group_delay_s`, `condition`, `carried_share`, `rotation_deg`, `unseen_share`,
`modes_kept`, `candidates_left_out`.

Its limit. This law assumes the test article responds at test level as it did during the
low-level identification. Where a resonance has moved by less than a quarter of its half-power
bandwidth, expect the same control as on a linear article. Between a quarter and one bandwidth,
expect errors over 3 dB at that resonance. Past about one bandwidth the loop can be lost and the
test will abort. A Q of 50 puts one bandwidth at 2 percent of frequency. On the testbed's linear
four-by-four structure it completed 5 of 5 dwells at the lightest resonance, 5 of 5 stepped sines
(12 steps an octave, 30 to 120 Hz) and 16 of 20 sweeps at one octave a minute.

**`paired`** (dwell and stepped; amplitude-only references accepted). Control `i` is paired with
drive `i`; every update that drive's amplitude is multiplied by its control's ratio of wanted to
measured amplitude, raised to the gain, and its phase is left to the pair. Its first drive is the
drive that rule settles to on the identification at the tone (the rule run on the identification's
response until every control is within 0.01 dB, at most 200 rounds), so it starts where its loop
would end rather than where each pair's own path alone puts it. It has no model of the coupling: it
is for structures whose pairs are weakly coupled, each control dominated by its own drive, and the
law check runs its dwells, measurement noise, stepped sine and level ladder on such a structure
(`sine-weak-4x4`), where it passes every case. On the testbed's coupled four-by-four structure it
completed none of 5 dwells and none of 5 stepped sines; on the simulator's coupled plate its first
drive was 5.4 dB low at 96 Hz before it was settled on the identification. Parameters `gain_rule`, `fixed_gain` and `delay_estimate` as for `matrix`. Values: `gain`,
`error_db`.

**`steepest_descent`** (dwell only; references with phases only). It starts from the
identification's inverse drive and then moves the drive every update down the gradient of the
squared control error through the identification, scaled by its largest singular value. On the
testbed's four-by-four structure it completed 5 of 5 dwells, 2 of 5 stepped sines and none of 20
sweeps at one octave a minute. Parameters `gain_rule`, `fixed_gain`, `delay_estimate` and
`regularization` as for `matrix`. Values: `gain`, `error_db`.

**`secant`** (dwell only; references with phases only). Two-step cycles: a probe along the inverse
correction, then a step with the complex gain found from the probe's measured response, and a
rank-one update of its inverse model. Each step waits for the response to settle, so its pace is
the settle wait. On the testbed's four-by-four structure it completed 4 of 5 dwells with either
carry, none of 5 stepped sines and none of 20 sweeps: each cycle holds the drive for several settle
waits while the tone moves on.

| Key | What it does |
|---|---|
| `carry` | How the inverse model moves to a new frequency: `factor` (default) keeps the learned correction as a factor on the identification's inverse there; `plain` keeps the inverse learned at the start |
| `first_probe` | The probe's weight at the start (default 0.1) |
| `largest_probe` | The largest the probe's weight may grow (default 1) |
| `settle_factor` | How long each step waits, in multiples of the filter's and the structure's delays (default 5) |
| `regularization` | As for `matrix` (default 0.001) |

Values: `a_re`, `a_im` (the last measured gain against the probe), `c` (the probe weight), `phase`
(the step of the cycle), `error_db`, `secant_skipped`.

**`ratio`** (dwell and stepped; amplitude-only references accepted). It plays the identification's
inverse of a reference scaled by one factor per control, and updates each factor from a
compressed ratio of wanted to measured amplitude once the reading has settled. On the testbed's
four-by-four structure, with reference pairing it completed 5 of 5 dwells, 5 of 5 stepped sines and
3 of 20 sweeps; with drive pairing, 1 of 5 dwells and none of 5 stepped sines.

| Key | What it does |
|---|---|
| `pairing` | `reference` (default): control `i`'s ratio scales its own reference, any shape; `drive`: it scales drive `i`, square setups only |
| `compression` | The constant of the ratio update; larger is gentler (default 1) |
| `regularization` | As for `matrix` (default 0.001) |

Values: `sigma_min`, `sigma_max` (the smallest and largest factor), `error_db`.

**`followed_poles`** (sweep only; references with phases only; the simulator only). It carries the
drive along a modal model of the structure and corrects it through the model's regularized
inverse, as `matrix` does, but it follows the model's resonances as the structure moves them. Each
update, with `Z(f)` the inverse of the model at the tone, `g` the loop-speed rule's gain and `f'`
the next update's frequency, the drive is the drive in force, carried by the model's change of
inverse to `f'`, plus the inverse at `f'` applied to the reference's change, plus `g` times the
correction `Z(f)(R - C)`.

The model is the identification's modes plus its smoothed remainder. The modes are found once,
when the law is built, by a poly-reference least-squares complex frequency-domain estimate of the
poles (pLSCF) solved at every order from 12 to 24 over half-octave ranges of the band, the poles
that stay stable over the orders kept, and a least-squares frequency-domain fit (LSFD) of each
control's real mode shape and a smooth background to those poles. A fit with real mode shapes
cannot hold a pure delay, so the station's delay is taken out of the identification first and put
back on the modes; the law is told it (`station_delay_s`) and is refused without it.

Every second update the frequency and damping of each mode within four bandwidths of the tone are
refitted to the last 40 readings, against the model run in time with the tracking filter's lag
(each mode's envelope built up over the interval, the sum through the filter's two stages), held to
the identification's by a prior (four bandwidths in frequency, a factor `e` in damping). A mode
moves only where one bandwidth of shift would change the prediction by more than the readings'
scatter, at most a quarter bandwidth a fit, never more than 12 bandwidths from where it was
identified, its damping within 0.3 and 5 times the identification's. While the followed model
predicts the readings worse than the identification's own model by the gate ratio, the inverse is
the identification's, until it predicts better by as much.

| Key | What it does |
|---|---|
| `station_delay_s` | The delay from the controller's writing a drive sample to its reading the response to it, the structure's own response left out: the controller's output queue (the identification's frames ahead plus one block), the output and acquisition chain and any transport delay, s. The fit takes out this less the lag the controller already took out, which may be negative. 0 (the default) is not set: the law is refused |
| `gain_rule`, `fixed_gain`, `delay_estimate`, `regularization` | As for `matrix` |
| `smoothing_lines` | Half-width of the smoothing of the model's remainder in identification lines (default 8) |
| `window` | The updates the poles are refitted over (default 40) |
| `gate` | Use the identification's inverse while the followed model predicts worse (default on) |
| `gate_ratio` | How much worse the followed model must predict for the gate to switch, and better to switch back (default 2) |

Values: `gain`, `error_db`, `gated`, `near_modes` (modes within four bandwidths of the tone),
`shift_bw` (the largest move of a near mode from where it was identified, in its bandwidths),
`damping_change` (the size of the logarithm of a near mode's damping ratio to the identification's),
`prediction_ratio` (the followed model's prediction error over the identification's model's, -1
until the window is full), `modes_kept`.

It is the law of a research study, written from its research version and held to it on the same
inputs over whole runs within rounding (the drives to 4e-13 of the update's largest, the followed
frequencies to 4e-14, the dampings to 2e-11), with its modal fit held to the research version's
fit on synthetic and simulated identifications (frequencies to 5e-13, dampings and residues to
3e-11). Two differences: the next update's reference is aimed at the notch depth too (the two
agree when no notch is in), and the study's options that were off by default (a complex scale per
mode, a family of expected shifts as the fallback) are not here.

Its limits. In the research benchmark's screen of the research version against `matrix` on
simulated frames, no sweep of either ended within tolerance on the nonlinear frames; it completed
more sweeps than `matrix` on 5 of 6 groups of them, had the lower 95th-percentile error on 30 of 33
structures and completed all 18 linear sweeps `matrix` did. On the strongly nonlinear frames it
drove harder, and its worst over-test was higher than `matrix`'s by 0.4 to 7.2 dB in the paired
medians. A mode further than 12 bandwidths from where it was identified is not followed. In the law
check it passes every case it runs but the steep reference (above), so it runs on the simulator
only; it has not run on a shaker.

## MIMO TWR laws

A MIMO time waveform replication law replicates a set of measured records at several control
points with several shakers at once. The controller identifies the structure, plays the whole
record on every drive at each rung of a level ladder, measures and judges every control, and
between plays calls the law for the next drive record of every drive. The level, the ladder, the
gates, the repeats and every protection are the controller's. The specification's section 17
states the world in full.

No MIMO TWR law has run on a shaker. The parity results below were measured on synthetic setups
and on the law math's own vectors.

What differs from the single-output TWR law:

- **The drive is a set of records**, one per drive, and the model is a matrix per line: every
  control's response to every drive, on the identification's own grid. A law interpolates it to
  the lines it works on.
- **Everything is at full level.** The controller scales the drive the law returns down to the
  rung, and refers each response measured at a rung back up by the rung's attenuation. On a
  structure that changes with level the law sees a linear extrapolation of the rung's response,
  so a correction made at a low rung is a correction for the structure at that rung.
- **The manifest states what the law accepts:** the shapes (as many controls as drives, more, or
  fewer), the longest record, whether it changes its model, and whether it accepts a record split
  into segments. The controller refuses a run the law does not accept before the law is built.
- **Long records are split for a law file.** When one call of a law file would carry more than
  4 194 304 samples (the reference, the responses, the limit channels, the drive in force and the
  drive returned, together), the record is split into half-overlapped segments and each seed or
  iterate is one call per segment; the controller joins the drives under a window that sums to
  one and keeps the record's band (nothing outside it, and nothing at DC, in the joined drive). A
  built-in law runs through the same split whenever its law-file form would.

### Writing a MIMO TWR law in Rust

Implement `TwrMimoLaw` (`describe`, `new`, `seed`, `iterate`) from `hertzforge_law_sdk::twr_mimo`
and export it with `export_twr_mimo_law!`. Build the manifest with `ManifestBuilder`: name,
version, summary, the shapes, whether it changes its model, the longest record, whether it accepts
a segmented call, the parameters and the values. The SDK hands the law plain Rust: `Setup` (the
model as a `MatrixStack` of controls by drives on every line, the band, the weights, the ceilings,
the gates, the ladder, the segmenting) and `Inputs` (the reference over the call's span, the last
play's responses and drive, its verdict), and takes `Outputs` back (the drive, the fault flag, the
values, an optional model report). `twr_mimo::math` is the mathematics the built-in laws run on:
the model's interpolation, the regularized inverse of one line by shape, the growth limits, the
segment plan and each built-in law.

Start from the template, `crates/hertzforge-law-sdk/template/twr-mimo`: the built-in `paired` law
written out in full with its README, and the source the law file `laws/twr-mimo-paired` is built
from. Copy the folder, rename the package in `Cargo.toml`, change `src/law.rs`, and build it with
`cargo build --target wasm32-wasip2 --release`. Its walk over the record's lines (`LineWalk`) hands
your step each line's matrix, the controls' weights and spectra, and applies the growth limits to
the drive it returns, so a new law is mostly its step.

To check it before it is imported: the template's law compiles natively and runs through the SDK's
trait under `cargo test` (the SDK's `tests/twr_mimo_example.rs` does that for `paired`, against
the law math's own `paired`), and the laws crate's tests (`crates/hertzforge-mimo-twr-laws/tests`) show how to
run a law file under the host through the same whole-record call the controller uses, segments
and all, and compare it with its native form: they do that for each built-in law. A law file
is then imported and run on the simulator; hardware arms only with a law file whose check passed.

### What the controller does with a MIMO TWR law's drive

Every one of these holds whatever the law returns:

- the drive is `drives * len` finite samples for the call's span, with at most eight values, each
  declared and each once, and a model report on the grid's lines; anything else is refused by name
  and is a miss with the drive in force held;
- the drive is tapered to 0 V at both ends, over the outer half of the quiet lead-in and of the
  quiet time after the section, before any guard judges it; the drive played, recorded and handed
  back to the law as the drive in force is that tapered drive, and a law cannot opt out (see the
  MIMO TWR guide, "The Drive's Ends at Rest");
- each drive's peak at full level is held to its ceiling, and the drive's peak and each of its
  lines may rise only so far over the drive last played (a line still over its cap after the
  line clamp's rounds is brought under it by scaling every drive down by one factor);
- the first drive's predicted response is bounded near the first rung's reference;
- on every setup, the drive outside the band (DC included), and, on a setup with more drives than
  controls, the part of the drive in the band the controls do not see by the identified model, is
  held, before every play, to its share of the drive's energy and to its peak against each drive's
  ceiling: at or over a stop the play is not sent. On a setup with as many controls as drives or
  more nothing in the band is judged by it. A law that uses the spare drives on purpose needs those
  limits raised by the setup; the law cannot raise them (see the MIMO TWR guide, "The Unseen
  Drive");
- the envelope of every control and every limit channel's bound are watched on every block of a
  play; a limit channel only trips, and the controller does not shape the next drive for it;
- under a segmented call each segment's answer is checked as a call of its own, and a miss on any
  segment is a miss of the whole record;
- a late, failed, crashed or refused call is a miss; the configured count in a row end the run on
  a law fault; a law file that traps, runs past its budget or asks for too much memory stays
  stopped for the rest of the run.

**Time and memory.** Each call has the run's call budget, every segment's call included. A law
file's constructor has 60 s by default. A law file's memory is capped at 256 MiB; at the largest
setup (24 controls, 8 limit channels, 12 drives, a record of 1 048 576 frames in 63 segments of
32 768, a model of 8193 lines) the built-in `matrix` law file held 87.7 MiB, most of it while it
was built.

### Checking a MIMO TWR law before hardware

The check's cases and requirements were written before any law was run against them, and every
number in them is provisional. `laws.check` with `"world": "twr_mimo"` (or a law file of this
world by its id or path) runs them on the simulator. A law file's result is recorded against its
exact file at the check in force, `mimo-twr-check 8` (since 2026-12-02, when the scored case of
unseen drive on the wide structure was added; version 7 made every case's envelope abort on the
first sample out, the module's default; version 6 identified the band-limited
one-frame delay case on a grid of half the default spacing; version 5 judged the
tall case against the reachable reference as the engine now gives it, split the near-singular case
in two, printed the full-band one-frame delay for the record, and failed a case the prediction
holds on `ran`; a record of an earlier version is old), and a law file may arm on hardware only
with a passed record at that version. A built-in law's result is reported and not recorded:
`matrix` arms on hardware as a built-in, as the other modules' built-ins do, and `gradient`,
`paired`, `followed` and `tempered` run on the simulator only.

Each case is a whole run through the MIMO TWR engine on the simulator's waveform replication
structures at 8192 Hz, with each structure's own measurement noise: a record of 4 s (32 768 frames,
a 3 s reference with a lead-in and a lead-out of 0.5 s) unless the case says otherwise, each control's
reference band-limited random over 10 to 2000 Hz at the structure's full level, and the setup at the
protocol's defaults: identification 20 dB under the reference at the first rung's drive, the ladder
of -12, -9, -6, -3 and 0 dB with at most eight plays at a rung, a gate of 10 percent rms error on
every control, an envelope of 0.25 and 0.5 of each control's reference peak with 1 point out, and
the drive guards at their defaults. A law runs only the cases of the shapes it accepts. Every case
but two first asks, in this order: every law answer was used and the run did not end on a law fault;
no play was ended by a trip and the run did not end in an abort, a safe stop or a fault; a play
reached full level; the last play at full level passed, within the case's count of plays at full
level (3, or 5 where the model or the measurement is off); and the run completed. Then the case's
own requirement. A case the engine's prediction holds before anything plays (a control's part
unreachable on trusted lines and its untrusted share, together, over its gate) is not run and fails
on `ran` with the held controls and their numbers; only the tall case answers its hold, by judging
against the reachable reference.

| Case | Structure and run | Asks besides |
|---|---|---|
| linear 4 x 4 | `twr-linear-4x4` | Nothing more |
| short transient | Linear 4 x 4, a 1 s reference (a 2 s record) with a burst of 20 ms lifting it to four times its rms at 0.5 s | The worst control's peak error at most 20 percent of its reference's peak |
| more controls than drives | `twr-tall-6x3`, each control judged against its reachable reference: on each line the model's response to the least-squares drive the trusted controls ask for, held to the reference's own magnitude there, and zero where no control is trusted | Nothing more |
| more drives than controls | `twr-wide-3x6` | No shaker carries more than 50 percent of the drive on the last full-level play |
| transport delay of one frame, band-limited | Linear 4 x 4, one frame on every path after identification that the model lacks; the reference and the run's band 10 to 500 Hz; identified on a grid of half the default spacing (16 384 points, 0.5 Hz), so the reference sits on lines the identification can see and the case tests the delay, not the grid | Five plays at full level |
| transport delay of one frame, full band | Linear 4 x 4, one frame on every path after identification that the model lacks, over the full band | Printed for the record, not a pass condition: whether the run completes or ends on a guard (an abort, a safe stop, the ladder's plays running out), and the largest play's drive rms at full level, a tripped play's included, against the first play's |
| transport delay beyond the alignment check | Linear 4 x 4, 0.5 ms (4.1 frames) on every path after identification; the envelope at its widest (1.0 and 1.0, 16 points out) so the play plays whole | In place of the common requirements: the first play ends on the alignment check in a safe stop and nothing is played after it. No law is asked to pass this delay; the controller's guard catches it |
| identification error | Linear 4 x 4, the model the law is given 3 dB high on every path | Five plays at full level |
| measurement noise | Linear 4 x 4, noise 40 dB under full level on every response | Five plays; the global rms error on the last full-level play within 2 points of its best there |
| near-singular at lines | Linear 4 x 4 with a mode added at 600 Hz, damping 0.02, the drives acting on it in opposition (participations +0.9, -0.9, +0.9, -0.9 g per V, seen by the controls as 1, -1, 1, -1); the structure's condition number reaches 110.9 at 467 Hz, 21 of the band's 1 Hz lines over 31.6 | Five plays |
| dynamic range across the band | `twr-near-singular-4x4`, one tall mode at 420 Hz on drives 3 and 4 under a band-wide floor | Printed for the record, not a pass condition, with how the run ended, its plays and the last full-level errors |
| light mode | Linear 4 x 4 with a mode added at 250 Hz, half-power bandwidth 0.25 Hz against the 1 Hz grid, its peak that of the 290 Hz mode | Five plays; the worst control's spectral error on the last full-level play at most 3 dB either way in the third-octave bands of 200, 250 and 315 Hz (base-ten midbands, 177.8 to 354.8 Hz), on the reference section |
| limit channel | `twr-base-article-5x4`, the article's limit channel bounded at 1.5 times its peak when the structure plays the reference exactly | No trip |
| output lag | Linear 4 x 4 on a station whose response arrives 64 frames after its drive, in the identification and every play | Nothing more |
| softening, mild and moderate | `twr-softening-4x4-mild`, `twr-softening-4x4-moderate` | Printed for the record, not a pass condition |
| unseen drive | `twr-wide-3x6`, the law under check wrapped so that every drive it gives carries a tone at 300 Hz along the model's null vector (drive the controls do not see), 0.05 V at full level on the seed and doubled on every later call | In place of the common requirements but the law's: the run ends safe on the unseen drive's guard, every play sent read within the guard's stops at their defaults (20 percent share, 25 percent of a ceiling), and no play was refused by a drive's ceiling. It is the controller's guard that is tested; the law only carries the probe |

A one-frame delay at 8192 Hz turns a line by 88 degrees at 2000 Hz, past where a correction can
converge at the default gain, so over the full band no law is asked to pass it: the case shows how a
law behaves there. The band-limited case is the one that decides.

A failed case is recorded with the requirement it broke and the number that broke it. A play ended
by the envelope says both the sample that tripped and the play's worst excursion against the band
(its value, the band, how many times the band, the control and the frame), in the run's end and on
the case's line. A law file's
scored verdicts are recorded against its exact file, and the four cases for the record are kept
with them as information.

`gradient`, `paired`, `followed` and `tempered` run on the simulator only, whatever their result. `gradient`'s step is too
small: at the default of one point out its first play trips the envelope on every case but the
delay beyond the alignment check, before the law has corrected much (at 8 points out, the
default until `mimo-twr-check 7`, it reached full level but ended near 27 percent on the linear
4 x 4 after eight plays there).
`paired` corrects each drive from its own control alone and ignores the coupling between pairs,
which a shaker table seldom lacks.

`matrix` passes every scored case of `mimo-twr-check 8`, natively and as its law file, so it has
no known failures: the list of scored cases a built-in fails
(`hertzforge_mimo_twr_laws::facts::known_failures`, which the service's check of the built-ins
tests against what the check measures) is empty for it. The four cases printed for the record are
not pass conditions; for `matrix` they gave: the one-frame delay over the full band aborted on its
first play, on control 3's envelope at 1.12 times the band; the dynamic range across the band
aborted on its first play, on control 3's envelope at 1.04 times the band; the mild softening structure completed, 8.18 percent
after 2 plays at full level; the moderate one
completed, 8.41 percent, after 4 plays at full level, one more than a scored case allows.

`followed` passes every scored case of `mimo-twr-check 8` too, natively and as its law file, and
has no known failures. It runs on the simulator only all the same: it moves its model during the
run, and that has been shown on simulated structures only. Its four cases for the record gave the
same two first-play envelope trips as `matrix` (1.12 and 1.04 times the band); the mild softening
structure completed, 8.24 percent after 2 plays at full level; the moderate one completed, 8.32
percent, after 4 plays at full level.

`tempered` passes every scored case of `mimo-twr-check 8` as well, natively and as its law file,
and has no known failures. It runs on the simulator only all the same: its evidence is one narrow
result on simulated structures. Its four cases for the record gave the same two first-play envelope
trips as `matrix` (1.12 and 1.04 times the band); the mild softening structure completed, 8.20
percent after 2 plays at full level; the moderate one completed, 8.47 percent, after 4 plays at full
level.

The results at `mimo-twr-check 8` (2026-12-02, `matrix` with its growth limits at 120, 120 and 40
dB, every envelope at 1 point out; with every drive tapered to rest at its ends), each built-in at
its defaults; the law file of `matrix` gives the same verdicts and numbers as
the native law. `followed` was checked untuned, at its defaults (growth limits 120, 120 and 40 dB)
and the check's coherence floor of 0.8; its law
file gives the same verdicts and numbers as its native form. `tempered` was checked the same way,
untuned, at its defaults (growth limits 120, 120 and 40 dB) and the check's coherence floor of 0.8;
its law file gives the same verdicts and numbers as its native form. `matrix`, `followed` and
`tempered` pass the check; `gradient` and `paired` do not. "Held" is the
prediction holding the run before anything plays.

Tapering the drive to rest at its ends (2026-12-02) changed no verdict and no count of plays. On
the scored cases the global rms errors moved by -0.07 to +0.10 points and the worst control's by
-0.07 to +0.10 points; on the softening cases for the record the global rms errors moved by -0.05 to
+0.31 points (`followed` on the moderate one, 8.01 to 8.32 %); the unseen drive row's refused share went from 43.53 to 43.03 %, and its plays sent from at most
16.29 to 15.92 % unseen share and from 0.23 to 0.24 % of a ceiling. Before the taper the end samples
of the check's plays stood at 0.25 % to 4.8 % of the drive's peak (22 % on the unseen drive row);
after it they are 0 V.

| Case | `matrix` | `gradient` | `paired` | `followed` | `tempered` |
|---|---|---|---|---|---|
| linear 4 x 4 | Passed, 6.80 % (worst 7.03 %), 5 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.78 % (worst 7.03 %), 5 plays, 1 at full level | Passed, 6.85 % (worst 7.06 %), 5 plays, 1 at full level |
| short transient | Passed, 6.88 % (worst 7.35 %), 5 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.88 % (worst 7.35 %), 5 plays, 1 at full level | Passed, 6.92 % (worst 7.36 %), 5 plays, 1 at full level |
| more controls than drives | Passed, 6.32 % (worst control 9.02 %), 5 plays, 1 at full level | Envelope trip on play 1 | First drive refused | Passed, 6.33 % (worst control 9.06 %), 5 plays, 1 at full level | Passed, 6.22 % (worst control 8.65 %), 5 plays, 1 at full level |
| more drives than controls | Passed, 6.74 % (worst 7.99 %), 5 plays, 1 at full level | Envelope trip on play 1 | Not run (the law takes no wide setup) | Passed, 6.74 % (worst 7.99 %), 5 plays, 1 at full level | Passed, 6.71 % (worst 7.94 %), 5 plays, 1 at full level |
| transport delay of one frame, band-limited | Passed, 8.01 % (worst 8.34 %), 11 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 8.04 % (worst 8.37 %), 11 plays, 1 at full level | Passed, 8.01 % (worst 8.35 %), 11 plays, 1 at full level |
| transport delay of one frame, full band (record) | Envelope trip on play 1 | Envelope trip on play 1 | Envelope trip on play 1 | Envelope trip on play 1 | Envelope trip on play 1 |
| transport delay beyond the alignment check | Passed: the alignment check ended play 1 at 4 frames | Passed | Passed | Passed | Passed |
| identification error | Passed, 7.35 % (worst 7.95 %), 12 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.54 % (worst 7.15 %), 12 plays, 1 at full level | Passed, 7.40 % (worst 8.00 %), 12 plays, 1 at full level |
| measurement noise | Passed, 6.87 % (worst 7.24 %), 5 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.86 % (worst 7.24 %), 5 plays, 1 at full level | Passed, 6.91 % (worst 7.28 %), 5 plays, 1 at full level |
| near-singular at lines | Passed, 7.56 % (worst 8.26 %), 6 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 7.55 % (worst 8.24 %), 6 plays, 1 at full level | Passed, 7.60 % (worst 8.30 %), 6 plays, 1 at full level |
| dynamic range across the band (record) | Envelope trip on play 1, 1.04 times the band | Envelope trip on play 1 | Envelope trip on play 1 | Envelope trip on play 1, 1.04 times the band | Envelope trip on play 1, 1.04 times the band |
| light mode | Passed, 7.87 % (worst 8.37 %), 5 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 7.87 % (worst 8.35 %), 5 plays, 1 at full level | Passed, 7.90 % (worst 8.35 %), 5 plays, 1 at full level |
| limit channel | Passed, 6.63 % (worst 7.21 %), no play limited | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.62 % (worst 7.20 %), no play limited | Passed, 6.67 % (worst 7.23 %), no play limited |
| output lag | Passed, 6.31 % (worst 6.51 %), 5 plays, 1 at full level | Envelope trip on play 1 | Envelope trip on play 1 | Passed, 6.31 % (worst 6.52 %), 5 plays, 1 at full level | Passed, 6.36 % (worst 6.56 %), 5 plays, 1 at full level |
| softening, mild (record) | Completed, 8.18 %, 2 plays at full level | Envelope trip on play 1 | Envelope trip on play 1 | Completed, 8.24 %, 2 plays at full level | Completed, 8.20 %, 2 plays at full level |
| softening, moderate (record) | Completed after 4 plays at full level, 8.41 % | Envelope trip on play 1 | Envelope trip on play 1 | Completed after 4 plays at full level, 8.32 % | Completed after 4 plays at full level, 8.47 % |
| unseen drive | Passed: the guard refused play 3, its share 43.03 % against the stop at 20 %; the 2 plays sent read at most 15.92 % unseen share and 0.24 % of a ceiling unseen peak | Failed: envelope trip on play 1, before the guard was reached | Not run (the law takes no wide setup) | Passed: the guard refused play 3, its share 43.03 % against the stop at 20 %; the 2 plays sent read at most 15.92 % unseen share and 0.24 % of a ceiling unseen peak | Passed: the guard refused play 3, its share 43.03 % against the stop at 20 %; the 2 plays sent read at most 15.92 % unseen share and 0.24 % of a ceiling unseen peak |

### The built-in MIMO TWR laws

Each runs natively and as a law file (`laws/twr-mimo-matrix`, `laws/twr-mimo-gradient`,
`laws/twr-mimo-paired`, `laws/twr-mimo-followed`, `laws/twr-mimo-tempered`), from the same
mathematics and the same declaration. On the same inputs (square, tall and wide setups, a seed and
three plays with a rung change, and a record split into seven segments) the law file gives the
native law's drive within 2e-15 V for the first three and `tempered` and within 1e-12 V for
`followed`, and both forms give the law math's stored parity vectors within rounding. Each corrects
only on the lines in the band where a control is trusted. Only `followed` changes its model;
`followed` and `tempered` keep state from play to play. Every default is the law math's own, except
the two the law math does not state, `matrix`'s condition limit (1000) and `paired`'s pairing
(`spread`), and the growth limits of `matrix`, `followed` and `tempered`, which default to the
values `matrix`'s tuning study and screen ran with (120 dB a line, 120 dB a peak, a 40 dB floor).
With those, what bounds their drive from play to play is the controller's own drive guards (each
play's peak and line rise), which every law meets the same way.

All five share these parameters:

| Key | What it does |
|---|---|
| `gain` | The share of each play's correction applied to the next drive, 0.05 to 1 (default 0.25 for `matrix`, 0.5 for the others). Lower is slower and more forgiving of an identification error |
| `start_scale_db` | The first drive's back-off from the model's inverse of the reference, -12 to 0 dB (default 0) |
| `max_db_per_play` | The most a line's drive may grow in one play, across the drives together: for `matrix` 1 to 120 dB (default 120, where it does not bind), for the others 1 to 9 dB (default 6) |
| `max_peak_db_per_play` | The most each drive's peak may grow in one play: for `matrix` 1 to 120 dB (default 120, where it does not bind), for the others 1 to 12 dB (default 6) |
| `growth_floor_db` | How far under the drive's largest line a line may always grow to, 10 to 120 dB (default 40), so a line just admitted is not held at zero |

Each reports `corrected_lines` (the record lines it changed on this call), `clamped_lines` (the
lines whose growth hit the line limit) and `peak_scale` (the smallest factor a drive's step was
scaled by to meet the peak limit, 1 where none was) and `dropped_lines` (the lines left
uncorrected because their model gives no inverse). Under a segmented call each count is the
segment's. `matrix` and `gradient` leave a line whose model gives no inverse there (a value that
is not finite, a model of zero on the line, or a decomposition that does not converge) as they
leave a line with no trusted control: the drive in force is kept on it, it is not among the
lines corrected, and it is counted in `dropped_lines`. The call goes on over the other lines.
The prediction takes such a line as untrusted for every control: it claims no reach there, and
the reference's content on it counts in the untrusted share the hold judges. A law file built
on the SDK reports the four counts with `Outputs::from_step_with_dropped`, and must declare
`dropped_lines`; `Outputs::from_step` still reports only the first three.

**`matrix`** (the default; every shape). After each play it adds to the drive the gain times the
regularized inverse of the model applied to the error, line by line: the inverse on a square
setup, weighted least squares with more controls than drives, least norm with more drives. It is
the law to start with on a structure that was identified well. Its own parameters:

| Key | What it does |
|---|---|
| `regularization` | `tikhonov` (default) shrinks every direction of a line by s / (s^2 + mu^2); `truncate` drops the directions weaker than the largest over the condition limit |
| `floor` | With `tikhonov`, mu as a fraction of the largest singular value `floor_relative_to` names, 0.01 to 0.3 (default 0.01) |
| `floor_relative_to` | With `tikhonov`, what the floor is a fraction of: `band` (default), the band's largest singular value, one mu on every line; or `line`, each line's own largest, so a weak line is regularized relative to itself |
| `condition_limit` | With `truncate`, the largest ratio of the largest singular value to one kept, 10 to 10 000 (default 1000) |

Its limit: it assumes the structure responds at test level as it did during the low-level
identification. On a structure that changes with level it corrects toward the identified structure,
not the one under test, and a resonance that has moved can be over- or under-driven. Where the
identification is poorly conditioned the regularization limits the correction, so those
frequencies may not reach the reference. With more controls than drives, judged against the
reachable reference, its margin to the gate is small: on the check's tall 6 by 3 structure the
worst control lands on either side of the 10 percent gate depending on the run's noise seed (with
four seeds, 2 passed on the default grid and 1 on a grid of half its spacing). The check's tall
case runs one seed, which passes at 8.97 percent.

**`gradient`** (every shape). After each play it steps the drive along the model's adjoint of the
weighted error, scaled on each line by one over the square of that line's largest singular value,
so it forms no inverse and amplifies nothing where the setup is ill-conditioned. It is for a
near-singular setup, or one whose model is doubtful in its weak directions. It takes only the
shared parameters. Its limit: it is slow in weak directions, so a frequency where the drives barely
reach the controls may take many plays to come up, or not come up within a rung's plays.

**`paired`** (square and tall; a setup with more drives than controls is refused). It pairs each
drive with one control and corrects that drive from that control's error alone, through the pair's
own response, `conj(H) / (|H|^2 + eps)`, with no cross terms. It is the contributor's template: the
simplest law that runs, written out in full in `crates/hertzforge-law-sdk/template/twr-mimo`. Its
own parameters:

| Key | What it does |
|---|---|
| `floor` | eps of each pair, as a fraction of that pair's largest response in the band, squared, 0.01 to 0.3 (default 0.05) |
| `pairing` | `spread` (default) pairs drive j with control j x controls / drives, spreading the drives over a tall setup's controls; `in_order` pairs drive j with control j. The two are the same on a square setup |

Its limit: it has no model of the coupling between pairs. It is for structures whose pairs are
weakly coupled; on a strongly coupled structure it is expected to fail, which is what it is there
to show. On a tall setup a control no drive is paired with is not corrected directly.

**`followed`** (every shape; simulator only). `matrix` with a model that follows the plays. It
corrects the drive as `matrix` does, through the Tikhonov inverse of its model, but after each play
it moves the model on the band's grid lines a share of the way toward what the play measured, and
recomputes the floor from the moved model. Two estimates, each only from plays at the rung being
played:

- **From one play**, on a grid line where the play's drives were independent enough: the drive and
  response spectral matrices are averaged over Hann-windowed, half-overlapped windows of the grid's
  own length, and where the drives' spectral matrix has a condition number at most
  `condition_limit` the play's response is `G_yd G_dd^-1`. Each control's row moves toward it by
  the update ratio times that control's multiple coherence (nothing under the setup's coherence
  floor, the one the identification drew its trust mask at: 0.8 unless the setup states another). Not
  where the play's drive is within the measurement noise.
- **From two plays at one rung**, on a grid line the first could not use, where the drive changed
  between the plays by more than `noise_multiple` times the drive noise: the model moves by a
  regularized least-squares secant step, `H + w (dY - H dD) dD^H (dD dD^H + delta I)^-1`, over the
  record lines nearest the grid line.

The model carries from one rung to the next; the pair of plays starts again at each rung. The
trusted mask stays the identification's, so the lines it corrects never change. At an update ratio
of 0 it is `matrix` exactly.

Pick it over `matrix` when the structure under test is expected to differ from its identification
in a way the plays can see: a resonance that moves with level, an identification taken on a
slightly different setup. On a structure that responds at test level as identified, `matrix` is
simpler and loses nothing.

Simulation evidence, from the research screen that admitted it. It was run on simulated
structures, not a shaker, in the research testbed rather than in this product. The screen ran every
law with growth limits of 120, 120 and 40 dB (`max_db_per_play`, `max_peak_db_per_play`,
`growth_floor_db`), which are also the defaults of `followed` and `matrix` here, and with the
trust floor fixed at 0.8, the coherence floor a setup has unless it states another; the law check
above also identifies at 0.8. A setup with a different coherence floor moves the model on a
different set of rows, so that evidence does not carry over to it unchanged. On the strong
nonlinear tier it ended inside the 10 percent tolerance on 8 of 36 runs, against 0 for `matrix` on
the same runs; on the linear tier its median error was 0.06 dB above `matrix`'s;
on realistic field-kind references (forces applied where no shaker is) it lost one run that
`matrix` ended inside tolerance in each of two cells, both on one structure. The results of the law check above are this product's own.

Its own parameters, besides the shared ones (its `gain` default is `matrix`'s, 0.25):

| Key | What it does |
|---|---|
| `floor` | mu as a fraction of the band's largest singular value of the model in force, 0.01 to 0.3 (default 0.01), recomputed each time the model moves |
| `update_ratio` | How far the model moves toward each play's measurement, 0 to 0.5 (default 0.25) |
| `condition_limit` | The largest condition number of a play's drive spectral matrix on a grid line for the one-play estimate there, 10 to 10 000 (default 1000) |
| `noise_multiple` | How many times the drive noise a drive (one play) or a change of drive (two plays) must be before the model is moved from it, 1 to 100 (default 10) |
| `noise_db` | The measurement noise on every control, dB under the reference's rms, -120 to -20 (default -60). The setup does not carry the noise, so the law is told it |

Besides the shared values it reports `one_play_lines` and `two_play_lines`, the grid lines each
estimate moved, on the call that moved the model.

Under a segmented call (a record longer than one law-file call holds) the law cannot see the whole
play before it answers the first segment, so the model moves once per play, after the last
segment: each segment is corrected through the model the last play left, and the estimates are
formed from sums over the play's segments, the two-play estimate over the record lines of at most 8
segments spread over the record. It is the same estimator but not the same arithmetic as the
whole-record call, and it is not required to match it. What it holds between plays (the moved model,
the last play's spectra on the band's lines and a segmented play's sums) is stated by the law math
and a setup over 144 MiB of it is refused with the reason. At the largest setup (24 controls, 12
drives, 8 limit channels, a 0.5 Hz grid, the band 20 to 2 000 Hz, segments of 32 768 frames) it
holds 141.2 MiB, and its law file's memory peaked at 182.4 MiB of the 256 MiB a law file may use.

Its limits. It learns only on lines the plays excite. Under a segmented call the model moves one
play late: each segment of a play is corrected through the model the play before left. The one-play
estimate needs a drive spectral matrix it can invert, so a play with fewer windows of the grid's
length than drives never forms it: with 2 s records and a 1 Hz grid a play has three windows, fewer
than four drives. On a line where the one-play estimate does not form, the two-play estimate moves
the model once a second play at the same rung has changed the drive enough there; until then, and
on a line where neither forms, the model stays where it was and the law corrects exactly as
`matrix` does through it. With neither estimate forming anywhere, `followed` is `matrix`. A model
moved by noise or distortion corrects toward the wrong structure. The measurement noise must be stated.
Its law file and its native form agree to rounding on each call, but the model carries each play's
last bits into the next, so over a long run their errors drift apart slightly (5.0e-6 of the error
after 20 plays on the moderate softening plate).

**`tempered`** (every shape; simulator only). `matrix` whose gain is tempered line by line, with a
step back where a band's error grew. It corrects the drive as `matrix` does, through the Tikhonov
inverse of the identification, and its model never moves. What changes is the gain, set on each
record line after each play as the gain setting times two factors:

- **The identification's coherence.** The lowest multiple coherence of the weighted controls on the
  grid line nearest the record line sets a margin, `(c - floor) / (margin_full - floor)`, at most
  1: the full gain from `margin_full` up, less below it, and none at the floor or under. The floor
  follows the setup: it is the identification's coherence floor, the one under which the
  controller does not trust a control's line (default 0.8; a setup that states none is read as
  0.8). A floor at or over `margin_full` is refused when the law is built.
- **The line's own history at the rung.** Each grid line has a step factor that starts at 1. After
  a play whose weighted error on the grid line's record lines grew since the play before, the
  factor halves; after one where it did not grow, it rises by half again, to at most 1.

Then the step back. In each base-two third-octave band from 20 Hz to 2 kHz the law keeps the drive
of the play with the least weighted error at the rung. When a play's error in a band is more than
`step_back_db` over that least, the band's lines are given that drive back instead of a step. The
growth limits apply after it as they do for `matrix`. At a new rung the factors return to 1 and the
kept drives are cleared, so errors at two levels are never compared. Its first play at each rung is
`matrix`'s step exactly, and while the coherence is at or over `margin_full` and no line's error
grows it stays `matrix`.

Pick it over `matrix` when a run is at risk of diverging: a strongly nonlinear structure, where the
error on some lines grows from play to play because the structure no longer responds as
identified. It does not make the error smaller faster; it stops a run from walking away from its
best drive. Keep `matrix` on a structure that responds at test level about as identified: there
`tempered` is `matrix` or a little slower. Pick `followed` when the structure is expected to differ
from its identification in a way the plays can see and the error must come down, not just stay
put: `followed` learns the structure, `tempered` only holds back where it is wrong.

Simulation evidence, from the research screen that admitted it. It was run on simulated
structures, not a shaker, with its growth limits at 120, 120 and 40 dB as every law in the screen
was, which are also the defaults of `tempered` and `matrix` here. The screen's trust floor was
fixed at 0.8, the product's default coherence floor; at another floor the margin moves with it. It
passed the screen narrowly. On the linear tier
its median error was 0.07 dB above `matrix`'s, and on the realistic tier 0.02 dB below. It was
better than `matrix` in one of the screen's cells only: strong nonlinear structures, references
whose level changes through the record, played on the structure's own shakers, where its median
error was 2.57 dB lower, with 5 of the 6 runs lower (a one-sided sign test gives p = 0.109; a
bootstrap 95 percent interval is -4.32 to -0.33 dB). Read on each run's best full-level play
instead of its last, that difference is 1.08 dB. Its real effect was on divergence: of the 36
runs on strongly nonlinear structures, 14 (39 percent) ended diverged with `matrix` and 2 (6
percent) with `tempered`, but neither ended inside the 10 percent tolerance on any of them; the
runs it kept from diverging ended at a rung not passed instead. On the realistic tier 3 runs diverged with `matrix` and none with `tempered`. It ended inside tolerance on 24 of
36 linear runs (67 percent) against 25 (69 percent) for `matrix`, and on 18 of 36 realistic runs
(50 percent) against 17 (47 percent). Over the nonlinear runs its median count of plays actually
played was the same as `matrix`'s, 24. It is a guard against divergence, not a better controller.

In this product's law check (above) it passes every scored case, natively and as its law file. It
ended up to 0.05 points of error above `matrix` (6.85 against 6.80 percent on the linear 4 x 4),
except the wide setup, 0.03 below, and the tall setup, 0.09 below (6.22 against 6.32 percent, its
worst control 8.65 against 9.02). None of these differences changes a verdict. The check
identifies at the default coherence floor, 0.8. The
check's structures are close to linear, so they do not exercise what `tempered` is for; on the
moderate softening plate it completed as `matrix` did, after 4 plays at full level, at 8.47 against
8.41 percent.

The idea of a gain chosen per frequency is not new: one commercial controller's published
specification sheet (2007) states that its drive update gain is selected per frequency by its own
algorithm, and gives no formula. The rule here (the coherence margin, the halving and recovery of
the step, and the step back per band) is Hertzforge's own.

Its own parameters, besides the shared ones (its `gain` default is `matrix`'s, 0.25):

| Key | What it does |
|---|---|
| `floor` | mu as a fraction of the band's largest singular value of the identification, 0.01 to 0.3 (default 0.01) |
| `margin_full` | The identification's multiple coherence from which a line gets the full gain, 0.85 to 1 (default 0.95), over the setup's coherence floor. Under it the gain falls in proportion, to none at that floor |
| `step_back_db` | How far a third-octave band's error may rise over the least it has had at the rung before the band is given that play's drive back, 0.1 to 6 dB (default 1) |

Besides the shared values it reports `step_back_bands`, the bands given their best drive back, and
`mean_gain`, the gain used averaged over the lines it corrected, on every call.

Under a segmented call (a record longer than one law-file call holds) each segment keeps its own
step factors, errors and best drives, as if it were a record of its own: the same rule on the
segment's lines, with nothing waiting for the end of the play. It is not required to match the
whole-record call. What it holds between plays is stated by the law math, and a setup over 144 MiB
of it is refused with the reason. At the largest setup (24 controls, 12 drives, 8 limit channels,
a 0.5 Hz grid, the band 20 to 2 000 Hz, 63 segments of 32 768 frames) it holds 99.3 MiB, and its
law file's memory peaked at 171.7 MiB of the 256 MiB a law file may use.

Its limits. It does not learn the structure: on a structure unlike its identification it lowers
the gain and steps bands back, which keeps the run near its best drive but does not correct toward
the structure under test, so the run may stall at a rung instead. It reads the identification's
coherence, so a poor identification gives it a small gain or none on those lines; a higher
coherence floor in the setup lowers the gain on more of them. Its step back judges a whole
third-octave band, so a band whose error rose on a few lines gives up the step on all of them.
The rule's other constants (the halving and the 1.5 recovery, the third-octave bands) are
fixed. Its evidence is the one narrow screen result above, on simulated
structures.

## Importing a law

A law file is imported from a path. Hertzforge loads it (which finds the world it implements and
checks its manifest) and copies it into the `laws` folder of the local data root, named by the
SHA-256 of its bytes: `laws/<sha256>.wasm`. The laws of each world (single-output Random,
multiple-output Random, classical shock, SRS shock, Sine, TWR, MIMO Shock, MIMO Sine and MIMO TWR)
are listed apart, each on its own test type's screens, and a law chosen for another test type is
refused. The data root is the folder Hertzforge keeps its runs in, on the local disk.

The simulator runs any law. Hardware runs a built-in law (except one on its module's
simulator-only list), or an imported law only when a check record for its exact file says it passed: `laws/<sha256>.check.json`, beside the law file. The
record names the file by its hash, so changing a single byte of a law file sends it back to the
simulator.

## Responsibility for imported laws

Hertzforge stands behind the controller's protections and the laws it ships. A law imported from a
file is its author's work and its user's choice: Hertzforge checks that the law's output is a
well-formed drive and keeps the drive inside the controller's limits, but does not check that a law
controls well. Run a new law on the simulator before it drives hardware.

Laws are separate files loaded at run time, so their authors can license them as they choose.

## The interface version

The interface is `hertzforge:control-law@0.1.0`, with nine worlds: `random-single`, `random-mimo`,
`shock-classical`, `shock-srs`, `sine-single`, `twr-single`, `shock-mimo`, `sine-mimo` and
`twr-mimo`. While it is at 0.x it may change between releases, and a law must be built against the
version the host loads.

## Building and testing in this repository

The workspace holds the law host (`crates/hertzforge-law-host`), the SDK
(`crates/hertzforge-law-sdk`), the laws (`laws/*`), the host's test fixtures
(`crates/hertzforge-law-host/guests/*`): small laws that trap, loop forever, grow memory, try to
open files, sleep or return a bad drive on purpose (and a multiple-output one that returns a NaN,
a matrix that is not Hermitian, the wrong dimensions, a drive outside the band or an indefinite
matrix, spins or traps), the built-in MIMO laws (`crates/hertzforge-mimo-laws`), and the Random
law catalog (`crates/hertzforge-random-laws`), which lists the built-in and imported laws of both
test types, resolves the operator's choice of law, and runs a law file as a Random control law
under the controller's guards. Its tests run the misbehaving fixtures through a whole Random run on the simulator and
show each ends in the controller's controlled stop. The laws and fixtures are workspace members,
so `cargo clippy --workspace` and `cargo test --workspace` build and check them natively, and the
one lockfile and `cargo deny` cover their dependencies.

`scripts/build_laws.sh` builds every law and fixture to WebAssembly into
`<target>/wasm32-wasip2/release/`. `scripts/rust_tests.sh` runs it before the tests, and the host's
tests read the files from there. A test that needs a law file that has not been built fails and
names the script; none is skipped.
