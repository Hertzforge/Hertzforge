# MIMO Random

MIMO Random drives several shakers at once so that several responses on the test article match a
reference together: each control's power spectral density (PSD) and, for every pair of controls,
the coherence and phase between them. One run controls up to 24 drives and 72 control channels,
in any shape: as many controls as drives, more controls than drives, or fewer.

This guide is written for the test engineer running the test. It follows the order of a run:
channels, reference, control settings, schedule, backend, the prediction, the run views, and what
is kept afterwards. The single-output Random test and MIMO Random share their header, schedule
editor and level ladder, so an engineer who has run one will find the other
familiar.

## What the Test Does

The reference is a spectral density matrix (SDM): on every frequency line, a square matrix whose
diagonal holds each control's PSD and whose off-diagonal terms hold the cross spectrum of each
pair. Coherence and phase are read from those cross terms. The controller's job is to find, line
by line, the drive SDM (the PSD of every drive and the cross spectra between drives) that makes
the measured response SDM equal the reference.

A run goes through these steps in order:

1. **Noise floor.** The drives are off. The controller measures the control channels so it knows
   what is noise.
2. **Identification.** Uncorrelated random on every drive at once, at a level below the
   reference. The controller estimates the frequency response function (FRF) matrix from every
   drive to every control, each control's multiple coherence with the drives, and the condition
   number of the FRF on every line.
3. **Gates.** The multiple coherence and the condition number are checked against their limits.
   A failed gate holds the run.
4. **Prediction.** The control law is run once against the identification, and the page shows
   what it would ask of each drive and leave on each control, and whether each limit will be active,
   where and by how much. Nothing drives at test level until the operator engages.
5. **Control.** The level schedule runs: the ladder of levels, each held for its dwell, then full
   level for its time. Every loop the controller estimates the response, hands the law what it
   needs, checks the drive the law returns, applies its own caps and limits, and plays the next
   drive.
6. **Stop.** A ramped stop, an abort, a protection trip, a law fault, or a safe stop when the
   controlling screen is lost.

The law works entirely at full level. The controller refers each measurement to its full-level
equivalent before the law sees it and scales the law's drive to the scheduled level afterwards, so
every law behaves the same way on the ladder and no law can raise the level.

## Opening the Test

In Acquire & Control, choose **MIMO Random** from the test types. The screen has three steps,
**Setup**, **Predict** and **Run**, in the header at the top. The header also has the run's state,
its elapsed time, the level, the time at level and who is in control, and it stays in view on every
step. Once a run is live, Stop and Abort are in view on every step too: in the header on Setup and
Predict, and on the **Run** card on Run (in the header when that card is folded away).
The setup has seven sections as tabs: **Channels**, **Reference**, **Identification**,
**Schedule**, **Control**, **Limits** and **Run Record**. The summary beside every section lists
what each section holds and what is still missing before a run, and each item opens its section.
**Show Explanations** adds a paragraph to each section on what it is for.

**Apply Setup** sends the setup to the control service, which checks it and holds it for the run.
**Proceed to Run** applies the setup (with any channel table edits first) and moves on. The setup
is checked as it is edited, so every problem shows at once in the section it belongs to; a setup
with errors is never accepted, and the one before it stays in place.

## Channels and Roles

The Channels section edits the same channel table rows the rest of Acquire & Control uses. Each
row gets a role:

| Role | What it is | What it needs |
|---|---|---|
| Drive | An analog output to one shaker amplifier | A ceiling in V rms, the peak clip level in V, an optional abort level, and optionally the shaker record and that shaker's own moving mass |
| Control | A response the reference is written on | Unit, sensitivity, and its alarm and abort bands in dB below and above the reference (by default 3 dB and 6 dB each way) |
| Limit | A monitored response the controller holds under its own ceiling | The PSD ceiling at full level, and the margin above it that aborts (by default 3 dB) |
| Monitor | A response that is recorded and shown only | Unit and sensitivity |

Inputs and drives are on two tabs, **Inputs** and **Outputs**, here as in the channel table of
every test type: each shows its number of rows, the columns that apply, and, in words, any errors
or warnings on its rows, so one on the tab not shown is seen. It is one table: every channel keeps
its number, and a row given the other direction moves to the other tab.

A limit channel is a monitor row with a limit entered. A limit can also be put on a combination of
the controls: see [Virtual limits](#virtual-limits). Control names must be distinct, since the
reference and its tables are kept by name. The test article mass, entered at the foot of the
table, is split equally across the shakers for the feasibility check.

The wiring of each channel (the device, the physical channel, IEPE) lives under Channels, as in
single-output Random, with **Feasibility per Drive** below it.

### Physical and Virtual Control

The **Control Space** panel chooses what the reference is written on:

- **Physical.** The reference has one row and column per control channel. This is the usual
  choice.
- **Virtual.** The reference is written on named degrees of freedom (DOFs) derived from the
  controls, for example the six rigid-body motions of a table. The law then sees only the virtual
  space.

Two transformations connect the spaces:

- **The response transformation** maps the measured controls to the virtual DOFs. It has one row
  per DOF and one column per control channel. It must have full row rank, so there can be no more
  DOFs than controls.
- **The drive transformation** is optional. It maps virtual drives to the physical outputs, for
  shakers that are ganged or driven as a differential pair. It has one row per output and one
  column per virtual drive, and must have full column rank. The controller expands the law's drive
  through it before applying the caps, the ceilings and synthesis.

Both are entered as a labeled grid. A block copied from a spreadsheet pastes straight in, a CSV
file with labels can be imported, and **Start From Identity** fills the grid with ones on the
diagonal to edit from. The control service reports each transformation's rank and condition
number (largest singular value over smallest) beside the grid. A rank too low is an error; a
condition number above 100 is a warning, because a badly conditioned transformation magnifies
measurement noise into the controlled DOFs.

The rigid-body builder under Reference fills the response transformation from geometry, and
switches the test to virtual control on the six rigid-body DOFs.

## The Reference

The Reference section has four tabs, one per way of entering the reference. Whichever way it is
made, the reference is one object: the SDM on every line of the test's frequency grid, each
control's alarm and abort lines, the band, and a record of how it was made. Every route ends in
the same validation:

- every value finite and every dimension consistent,
- labels present and distinct,
- an imported full matrix Hermitian (each term below the diagonal the conjugate of its mirror),
- every line positive semi-definite (explained below),
- a positive PSD on every control inside the band and zero outside it,
- tolerance lines in order (each lower line under its upper one, abort lines outside alarm lines,
  and the reference inside its own alarm lines),
- transformations of full rank.

Each refusal names what failed and what to do about it.

The **Reference Preview** beside every tab shows what the controller computed: every PSD on one
plot, the smallest eigenvalue on each line against the refusal threshold, and the coherence and
phase of the pair chosen under **Pair shown**. Its provenance panel says how the reference was
made, from what file, and with what assumptions.

### Positive Semi-Definite: What It Means and the Repair

A set of PSDs, coherences and phases can be entered that no set of real signals could ever have.
With two controls any coherence from 0 to 1 is possible. With three or more, the pairs must also
agree with one another: if control 1 is fully coherent with control 2 and control 2 with control
3, then control 1 is fully coherent with control 3, and the phases must add up. A matrix that
breaks this has a negative eigenvalue on that line. It is called not positive semi-definite, and
no drive can produce it.

The controller checks every line. When some line fails, the **Lines No Signal Can Have** panel
lists how many lines fail, the worst frequency, and the smallest eigenvalue as a fraction of the
line's largest. It also describes the repair it offers: every negative eigenvalue is set to zero
and the line is scaled back so each PSD is exactly what was entered. The PSDs therefore stay as
given and the coherences give way. The panel lists, for each pair, the coherence entered and the
coherence after the repair, at the frequency where the change is largest, so it is plain what the
reference becomes.

**Accept the Repair** takes the repaired reference, and the acceptance is recorded in its
provenance. The other choice is to change the coherence or phase of the pairs listed. Very small
negative eigenvalues from rounding (smaller than a millionth of the line's largest) are left
alone; a reference with an eigenvalue more negative than a thousandth of its line's largest is
refused at setup unless the repair has been accepted.

### Import

**Import a Reference** reads a file by its full path on the computer that runs the test (the
control service reads it there, which may not be the computer showing the screen). It reads:

| File | Layout |
|---|---|
| A reference folder | The folder this program writes: `reference.bin` and `reference.json`, holding the matrix, its tolerances, any transformation and its provenance, checked against its content hash. Laid out in `docs/reference-file.md` |
| A specification `.npz` file | `cpsd` (lines by channels by channels, complex), `f` (the frequency of each line in hertz), and optionally `warning_upper`, `warning_lower`, `abort_upper` and `abort_lower` (lines by channels; `NaN` where there is no line) |
| A CSV table | A header of `frequency_hz` and one column per control, one row per frequency, PSDs in the control unit squared per hertz. An optional second CSV, given under **Pair table**, holds `frequency_hz, row, column, coherence, phase_deg` |

Rules every import follows:

- **No interpolation.** Each frequency in the file must fall on a line of the test's grid; a file
  with a frequency off the grid is refused, naming the first such frequency. Grid lines the file
  does not hold are zero, so a file may cover only part of the band.
- **A coarser file is refused.** A file at twice the test's line spacing would leave every other
  line in the band at zero. The message says to set the test's frame to the file's spacing.
- **Convention.** This program writes a cross spectrum as `G_ij = E[X_i X_j*]`, so a positive phase
  in `G_ij` means channel `j` lags channel `i`. Rattlesnake and SDynPy write the same form, and so
  does the analysis package's writer of this layout, so the `.npz` import reads every cross term as
  it is. Much analysis software writes the complex conjugate; a file made that way is conjugated on
  request, and the provenance records which was done. The CSV layout is this program's own and is
  read as written.

Other formats go through the analysis package's converter, which writes a reference folder to
import:

- A specification `.mat` file (MATLAB v5 or v7.3, the same variables with the axes transposed:
  `cpsd` channels by channels by lines, each limit channels by lines):
  `hertzforge.io.reference_convert.from_mat(path, folder, df_hz=..., lines=...)`.
- A `.hforge` file holding a random specification:
  `hertzforge.io.reference_convert.from_hforge(path, folder, df_hz=..., lines=...)`.

`df_hz` and `lines` are the test's line spacing and number of grid lines. The converter applies the
same matching rules, conjugates every cross term from the form the analysis package stores (the
complex conjugate of this program's) to this program's, records that in the provenance, and refuses
early what the controller would refuse.
Its `repair=True` applies the same repair described above and records it.

### Breakpoints

The breakpoint editor is the single-output profile editor, one table per control (or per DOF under
virtual control). Pick the control with the arrows or the drop-down above the table; **Copy This
Table to All** copies the table shown to every control. Breakpoints are entered at full level.
Under physical control the bands shown are that control's own, the same as under Channels.

Below the tables, the **Coherence and Phase** table sets each pair: squared coherence from 0 to 1,
and the phase of the first control against the second in degrees. Each is a constant or a set of
points joined by straight lines in frequency. Pairs not listed take the default chosen for the
reference: independent (coherence 0) or fully coherent (coherence 1, phase 0). The cross term on
each line is the square root of the two PSDs times the coherence's square root, at the phase given.

Entering autospectra, coherence and phase, rather than a raw matrix, is what lets the controller
judge realizability and offer the repair instead of asking the engineer to judge it by hand.

### Rigid Body

For a six-DOF test on a rigid table or fixture. The **Sensor Geometry** table takes each control
sensor's position (X, Y, Z) and sensing direction, the reference point the six DOFs are written
at, and the length unit. The controller forms the kinematic matrix that maps the rigid-body motion
at the reference point to each sensor's reading, and its pseudo-inverse becomes the response
transformation onto X, Y, Z, RX, RY and RZ. At least six sensors are needed, and the geometry must
resolve all six DOFs (an all-Z layout resolves only three); otherwise the tab says which rank the
geometry reached.

With the fit made, the tab shows its condition number and the units: translations in the sensors'
unit, rotations in that unit per length unit. The **Checked by Others** column shows how much of
each sensor's reading the other sensors can check, from 0 to 1. A sensor near 0 is the only one
in its direction: if it sits on a part that does not move rigidly, the fit cannot show it, and the
column marks it **Unchecked**. Adding a sensor in that direction is the remedy.

The reference is then entered in DOF space with the breakpoint tables (six PSDs, and the pairs'
coherence and phase), and the test controls the six DOFs.

### From Field Data

A reference can come from measured records, from the field or from flight. The route runs through
the Analysis module: open the records there, compute the full cross-spectral density matrix of the
control sensors (in the same order as the controls here, on the test's line spacing), export it as a
random specification `.npz`, and import that file under Import. **Open the Analysis Module** and **Go
to Import** on the tab lead to the two ends of the route. The import's conjugation matches what the
Analysis module writes, and the validation and repair apply as for any import, so a matrix estimated
from too few averages, or combined from several records in a way that broke its definiteness, is
caught before the test.

A reference that came with an opened setup or a seed is held for that setup's controls, by their node and
direction (by name where a row states neither), in order. If the channel table's controls become others, or
change their order, the reference is not sent. The tab then lists each control it was given for beside the
one it would go to. Open the setup or take the seed again, or press **Keep It for These Controls**. An
imported reference is imported again after such a change. The **Reference Preview** of a held
reference is drawn when the setup is checked, on the run's own lines, for the first two controls.

## Identification

Identify at the Start of the Run, or Start From a Stored Model (see "Starting From a Stored Model"
below).

The identification level (of the control response, relative to the reference; uncorrelated random
on every drive steps up until the response is there, never above the drives' ceilings), the
identification frames (at least twice the number of drives, ten times is better), and the
noise-floor frames, measured with the drives off before identification.

**Hold for the prediction after identification** is on by default: nothing drives at test level
until the prediction has been read and the run engaged. With it off, the run engages by itself
when the gates pass.

### Gates

Checked once identification is done:

- **Coherence floor.** Each control's multiple coherence over the band must reach it (default 0.5).
  A control the drives cannot explain, such as a broken sensor or a response dominated by noise,
  fails here.
- **Condition limit.** The FRF's condition number on every line must stay under it (default
  1,000). Above it, the inverse the laws rely on is not trusted: two drives look alike to the
  controls on that line, and a small error asks for a large drive.

A failed gate holds the run until it is overridden in the operator's own words or the setup is
changed.

## Schedule

The single-output schedule editor, unchanged. Each level is in dB relative to the reference, in
rising order, and the last is full level. With **Automatic**, the run steps up through the levels,
holds each for its dwell, holds full level for its time, and ends complete. **Add Level** adds a
rung; the level ramp under Control sets how fast the level moves between rungs.

## Control Settings

### The Control Law

The **Control Law** panel lists the laws that can run this test, each with its name, version, and
whether it is built in. Ten are built in, all but Band average and Broyden congruence written
from the published literature:

| Law | What it does | When to choose it |
|---|---|---|
| Pseudo-inverse, closed loop (the default) | Starts from the regularized pseudo-inverse drive, then every loop corrects a lower-triangular factor of the reference from the measured error, autospectra first. Every drive it asks for is realizable by construction. Each drive's PSD moves at most a set amount per loop, and the drive is not raised where the response does not follow it | Most tests |
| Pseudo-inverse, open loop | The regularized pseudo-inverse drive, computed again every loop from the system estimate alone: least squares with more controls than drives, minimum norm with fewer | To see what the system does with the drive the FRF implies; with the FRF updated, it follows the system |
| Shape-constrained (SVD) | Holds the drive on each line to the directions the system responds to most (its leading right singular vectors), and runs the default law's correction inside that constraint | When the unconstrained drive is too high: much lower drive for some loss of fidelity in the cross terms between modes |
| Buzz-test matched | Keeps the reference's autospectra and takes each pair's coherence and phase from the identification response, the structure's own response to uncorrelated drive; pairs below a coherence floor are left independent. Then runs the default law on that reference | When the reference's cross terms are unknown or should be what the structure does naturally |
| Minimum drive | Keeps the reference's autospectra as far as a trade-off against drive power allows, and takes its cross terms from the drive that needs the least power to produce them (the Pareto-optimal target of Coletti, Davis and Schultz; Smallwood's minimum input trace at the exact-control end). The trade-off is picked at the knee of drive against residual, among those that keep every control's autospectrum within a largest shortfall of its specification on average over the band (3 dB by default) and inside the alarm lines, or set. Then runs the default law on that target | When the cross terms are free to choose and drive is the cost: the target that needs the least shaker power for the autospectra, at a trade-off you can see |
| Band average | Solves, for each fractional-octave band, one drive cross-spectral matrix, flat across the band, so that each control's band-averaged response matches the reference's band average; how correlated the drives are comes out of the solve, so they can be fully correlated, uncorrelated or partly correlated, then corrects each band's gain from the measured response. Averaging the FRF over a band before inverting it keeps identification noise out of the drive. It also controls each pair's band-averaged coherence and phase, where the reference has cross terms, and searches only the drives that can be played, with a price on drive energy; with Cross terms set to Off it controls the autospectra alone. The cross-term solve suits about a dozen drives; with two dozen it can outlast the loop, and Cross terms should be set to Off or Cross-term solve to Fit | When a per-line inverse asks for too much drive or follows the noise in the FRF: lower drive and a smoother drive spectrum, for a line-by-line error that stays a decibel or two inside a band with resonances in it. It can also follow a system that changes with level, with the FRF updated during the run |
| Independent drives | Drives the shakers uncorrelated, and solves each drive's PSD on each line from the reference's autospectra through the squared magnitudes of the FRF; a drive whose solved PSD is negative is set to zero. Every loop it adds the solve of the measured autospectrum error, times the convergence factor, to the PSDs played, each PSD moving at most +100 or -67 percent a loop (+3.0 / -4.8 dB; the paper says "voltage", and read as amplitude the limit would be +300 / -89 percent of the PSD, looser than the core's own cap: set the two limits to choose). The negative-level count is, per line, the drive PSDs solved below zero before the negative rule and the limit: at the start it shows where uncorrelated drives cannot meet the autospectra; later it also counts a step that overshoots, and a counted PSD may still be played above zero where the fall limit holds it. A PSD set to zero on one line comes back from 60 dB below the drive's mean, doubling once a loop (about 19 loops for 60 dB); a negative-level floor above zero shortens this. A drive at zero on every line has no rise limit, and the core's change cap governs it | When only the autospectra are specified and the shakers should be independent, as for an acoustic-like environment. It does not match coherence or phase. Where no uncorrelated drives produce the autospectra, it settles off the reference. The convergence factor is 1 by default, the published whole step, which passes measurement noise to the drive on any structure: on a feasible, well-conditioned 3 x 3 structure with 1 percent noise and the published solve, the drive changed 1.70 dB a loop on average and up to 3.01 dB, while the worst control moved 0.11 dB; at 0.5, 0.74 dB on average and up to 1.25 dB. Lower it when the drive should be steadier. On an infeasible 3 x 3 structure with 1 percent noise, over loops 10 to 30, the defaults (Level solve nonnegative, Solve weighting none) moved the worst control 0.27 dB and the drive 0.45 dB a loop on average, against 0.30 dB and 0.48 dB for the published method. With Solve weighting set to target as well, where some PSDs are held at zero, noise moves the loop more: 0.63 dB and 2.65 dB, as the number of PSDs held at zero changed on 4 of those 21 loops; a convergence factor of 0.5 brought that to 0.41 dB and 1.43 dB. Uncorrelated drives can over-test where the field's own coherence is high (Schultz). By default it carries N. Hunter's non-negative least squares where the plain solve gives a negative PSD, instead of setting that PSD to zero; set Level solve to set_to_zero for the published method. His solve weighted by each control's target, so every control's error counts in proportion to its own level (the regularization then scaled to each drive's own column), can be set with Solve weighting, and is off by default here: Played directly, the weighted solve settles low where the targets cannot all be met, because an overshoot of a control costs more than the same undershoot; in N. Hunter's own law the weighted solve gives only the trial drives, whose level is set afterward. On the benchmark's tuning structures it ran 3 to 7 dB low on every case, and the non-negative solve without it had the level right. This default is Hertzforge's, to be confirmed with the author. |
| Nearly independent drives | Keeps the reference's autospectra and takes each pair's coherence and phase from the response the independent drives would produce through the FRF; then runs the default law on that reference | When the cross terms are unknown and should be those of uncorrelated drive through this structure, with the autospectra met more closely than independent drives meet them. With more controls than drives the reference is in general out of reach: the loop settles at the part the drives can produce, a few decibels off on some controls. The weighting changes the trial PSDs and so the reference's coherence, so with more controls than drives the loop can settle further from the specified autospectra than the published method does, or closer: on the crate's 6 x 4 test structure 0.04 dB closer, on two other 6 x 4 structures 0.52 dB further and 0.57 dB closer. By default the trial PSDs are solved with both of N. Hunter's refinements above, the weighting included (here the trial PSDs only shape the reference, whose level is the specified one), and on a line where uncorrelated drives meet the autospectra exactly (relative residual 1e-10 or less) the loop starts from those uncorrelated drives where it can hold them. With more shakers than controls it cannot (nor where the FRF's inverse drops a direction): there it starts from its own drive, the least drive with the same response, and the Exact lines not held count says on how many lines. It also scales the first drive on every other line by N. Hunter's level set, so the total predicted power equals the total specified (with as many controls as drives or fewer the factor is 1). Set Level solve to set_to_zero, Solve weighting to none, Exactness tolerance to 0 and Level set off for the published method. Setting Loop to open gives his law as his note runs it: the same drive on every call while the FRF is held, formed again when the FRF changes, with the uncorrelated drives on every exact line. The open form does not correct from the response, so its error is whatever the FRF model's error is; the core's level, limits, ceilings and aborts act on it as on any law |
| Broyden congruence | N. Hunter's law, from his unpublished note, used with his permission. Starts from the pseudo-inverse drive, then never forms a drive again: every loop it raises or lowers each drive and, with phase steering on, turns its phase, so the coherence between the drives stays what the first drive gave, except on a line where the law builds on the drive as played (it then carries that drive's coherence) or where the coherence cap acts. How far to move each drive comes from how each control's response follows each drive's level: first what the FRF says, then corrected every loop from what the last step actually did (a Broyden update), weighted by how far each measurement can be trusted and pulled a little back toward the FRF each loop. Each step is smaller at resonances, held so that no prediction of it exceeds the largest step (3 dB by default), and the drive is scaled down at once if a control would be driven far above its target. Broyden gain 0 turns the learning off | When only the autospectra are specified and the FRF may be wrong in level, as on a structure whose response changes with level: the learning corrects the sensitivity the FRF gave. It does not match coherence or phase. The author's own note calls it a prototype: on a nonlinear structure it settled 3.2 to 3.6 dB above the best a matched drive could do, and phase steering's benefit mostly disappears with realistic 30-average estimates (about 0.15 dB better where the response is noisy, 0.1 to 0.6 dB worse where the FRF is wrong) and needs the hardware to reproduce the phase between drives. On the simulator, on a resonant structure with a 5 percent complex FRF error, after 30 loops: with a reference the structure can reach exactly, learning made no difference (6 x 4: 0.079 dB rms either way); with a random reference whose autospectra the first drive's coherence cannot all meet, learning on ended at 2.38 dB rms against 4.23 dB off (6 x 4) and 1.37 against 2.25 dB (12 x 6). A line the controller holds back is stepped from the drive as played, so its command does not wind up. A limit of the method as built: the law moves each drive by a factor, so a drive pushed very far down on a line has almost no share in any response, gets almost no step, and does not come back on its own; in review, with a control reading 40 dB high on four lines for 60 loops, 140 loops after the reading returned the worst control there was still 3.09 dB off at the defaults (0.09 dB without the fault); with phase steering off it was 5.15 dB off (0.21 dB without the fault), one drive was 67 dB down on one of those lines, and a fault of 10 loops recovered |
| Tikhonov at the L-curve corner | Tikhonov regularization with its amount picked on each line, at the corner of the L-curve (Hansen): the point where a smaller amount stops reducing the error and only adds drive. The drive is designed from the identification's FRF and held; with the FRF updated during the run, it is designed again from each updated FRF. With Cross terms set to buzz it takes the buzz-test reference in place of the reference's own cross terms | When you would rather not choose the amount of regularization. It does not correct from the measured error, so its error is whatever the FRF's error is. The curve does not see the error in the FRF: on a structure whose singular values spread over several decades the corner can fall where too little is regularized |

The details card under the list describes the chosen law, its author, its file hash and whether
it is cleared for hardware. Its parameters appear below as a form built from the law's own
declaration, each with its range: for the default law, the regularization (truncated, Tikhonov or
none) and its amount, the convergence factor (0.1 to 1; lower is slower and steadier), the largest
rise and fall per loop, the rank tolerance, and the error weighting.

**Import Law** adds a law file by its path. An imported law runs on the simulator at once; on
hardware it needs a passed law check (see "The Law Check Before Hardware" below). Single-output and
MIMO laws are listed apart, and a single-output law is refused here.

### FRF During the Run

- **Hold** (the default): the law uses the FRF from identification for the whole run.
- **Update**: the control law measures the FRF again during the run, for a structure whose
  response changes with level. Each loop hands the law the response and drive spectra that loop
  measured, and the law averages them itself. All of the built-in laws use the same averaging, and
  these settings appear when Update is chosen:
  - **Updates to replace the System ID FRF** (30 loops by default). The FRF moves from
    identification's to the measured one in equal steps, and after this many loops the measured one
    has replaced it. From then on it is a running average over about this many loops. Fewer loops
    follow the structure sooner; more average out more noise.
  - **Minimum drive (0: off)** (1 % by default). Every shaker keeps at least this much of the mean drive
    power on each line. A shaker whose drive falls to nothing on a line cannot have its FRF measured
    there.
  - **Maximum shaker correlation (1: off)** (0.99 by default). At most this much of a shaker's power may be
    predictable from the other shakers, so that their responses can be told apart.

  The two limits change the drive a little, and the line's drive is then scaled down if the change
  would raise a predicted response. A drive direction the drive does not excite on a line keeps the
  FRF it had. A law that corrects its drive from the measured error starts from the updated FRF each
  loop and then applies its correction. The closed-loop pseudo-inverse and the laws that share its
  loop correct by the difference between the response measured and the response the updated FRF
  predicts for the drive that was on, so they do not raise the drive against the two limits. The
  controller itself keeps identification's FRF for its
  own limits and predictions, and that is the FRF the Drives and FRF page shows during the run.

  An imported law can be run with Update only if it measures the FRF from the loops' spectra; the
  setup refuses it otherwise. The setup warns when the updates and the frames per loop together
  average fewer than five frames per shaker. On a structure that does not change with level, Hold
  gives the more accurate drive.

### Estimation

The frame: the sample rate (the station may run at a nearby rate; the run reports the rate it
uses) and the frame length, which together set the line spacing. Then the window (Hann or
rectangular), the overlap (half a frame is usual with Hann), the frames averaged in one control
loop, and the averaging memory, the number of loops the estimate remembers (1 uses only the latest
loop). More frames per loop make each loop's estimate steadier and each loop longer.

### Caps and Budgets

The controller holds every law to these, whichever law it is:

| Setting | Default | Meaning |
|---|---|---|
| Rise cap, fall cap | 3.5 and 6 dB per loop | The most any drive's PSD may rise or fall on a line from one loop to the next |
| Law time budget | 0.25 of a loop | How long the law may take on one call |
| Misses before a stop | 3 | Unusable law calls in a row (late, failed, or with a drive the controller refuses) that end the run in a controlled stop |
| Level ramp, shutdown ramp | 3 s each | How fast the level moves between rungs, and down at a stop |

The law's first solve, the one behind the Prediction page, is not held to the law time budget. It
has 120 s, once, with the outputs stopped; a first solve that takes longer is not used and the run
goes no further. This budget is not a setting on this page yet.

A cap on one drive is applied so that the drive matrix stays realizable and every pair's coherence
is unchanged. Limit channels act the same way on the drives the law computes: where a limit
channel's predicted PSD would pass its ceiling on a line, the whole drive on that line is scaled
down. During system identification there is no prediction yet, and only the measured abort acts.

## Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, as in
[Random](random.md#alarms-and-aborts-by-level). Off covers every control's envelope.
The drive limits, each channel's own abort, overload and the aborts that find a lost control signal act
at every level.

## Limits

What ends a run besides each control's own bands and each limit channel's ceiling, which are on the
channel's row under Channels.

### Envelope Abort

The envelope abort stops the run when too much of one control's response is outside its abort
lines in one loop. Lines judges each line's response against that line's own alarm and abort lines.
Bands judges each fractional-octave band's mean response against the mean of its lines' alarm and
abort lines, on the bands the band average law controls unless a width is given (1 to 48 bands to
the octave; a sixth for a law without bands). A law that holds band averages leaves the lines
inside a band free to scatter about the average, so its own lines can fall outside a line's abort
lines while every band is on its reference.

How much is too much is a percent of the lines (or bands) judged on the control, those with an
abort line on either side, 10 % by default, or a fixed count. A percent is rounded up and is at
least 1, so 10 % is 12 of 120 lines, 3 of 25 bands and 1 of 3. The trip's message gives both
numbers, as in "103Z+ was outside its abort lines on 13 of 120 lines", the control by its label. Fewer than the count
are reported in the alarm. The drive's cap divergence check keeps its own count of 10 lines
whatever is set here.

### Divergence Abort

**Diverging loops to abort** is how many loops in a row the controller judges the error to be
growing before it aborts, 5 by default.

### Virtual Limits

A virtual limit holds a linear combination of the control channels under a ceiling: for example a
table's yaw, which the reference leaves out and which should still stay under a level. It is one
weight per control, a name and a ceiling, and it acts as a limit channel does:

- **Predicted, on every drive the law computes.** Before such a drive is played, the combination's
  response to it is predicted from the identified FRF. On a line where the prediction is over the
  ceiling the whole drive on that line is scaled down until it is not. Every drive comes down
  together there, so the controlled motions come down with it.
- **Measured, whenever the drives play.** When the measured level goes past the ceiling by the
  abort margin (3 dB by default), the run aborts. During system identification the drive is not
  the law's and nothing is predicted yet, so this abort is the only thing that acts on the limit.

A limit on one control with a weight of 1 is the same as a limit channel on that response.

- The ceiling is one PSD at full level, or a list of frequency and PSD points that covers the
  controlled band, straight between them on logarithmic axes.
- The combination is worked out from the controls only. A control that a virtual limit reads cannot
  be excluded at the gate.
- A reference written in table coordinates can carry limited motions beside it, in the file
  `table_coordinates.json` in its folder. The setup asks for them by that file's checksum. The
  file's sensors must be the control channels, in the same order and by name: each sensor has the
  name of its channel, or the channel's node and direction (`12X+`). The controller works out each
  motion's weights from the sensors' positions and directions, and checks them against the setup's
  own transformation and the weights the file states. A file that does not match is refused before
  arming, and the message names the channels.
- Limited motions are held only when the setup asks. When a reference carries them and the setup
  does not, its check warns and names them ("carried by the reference, not held in this run").
- **Limits on Combinations of Controls**, under Limits, has the editor: a name, a unit, a weight
  for each control, one ceiling or a spectrum, and the abort margin. When the reference's folder
  carries limited motions, the choice to hold them is there too, off unless switched on, with a
  warning naming them while it is off.
- **Limits in Force** lists every limit channel and virtual limit as the service resolved it: what
  it is on, its ceiling, its margin, and whether it came from the setup or from the reference's file
  (with the start of that file's SHA-256). It is shown before arming and beside the run, and it is
  read from the service, so a limit another client set is listed too.
- The setup's check states each virtual limit's **headroom**: how far its ceiling is over the level
  the reference itself gives the combination at full level, the least and the greatest over the
  band, in dB. The editor shows it beside the limit. It warns in two cases and changes nothing:
  - The reference is over the ceiling on some line. The limit will then hold the drive down there
    from the start, and the controlled levels with it. The warning says by how much and on how many
    lines.
  - The ceiling is more than 30 dB over that level on every line. The limit cannot act unless the
    response rises that much, which more often means a slip in the weights, the ceiling or a unit
    than a real limit. The 30 dB is this project's own number: room left on purpose is some 10 or
    20 dB, a controlled response 30 dB over its reference is far past the default 6 dB abort band,
    and degrees taken for radians are 35 dB.
- The reference does not always say that level. Under virtual control it covers the controlled
  motions only, so for a motion it leaves out, such as a limited yaw, the headroom is not known and
  neither warning is given.
- Weights so large or so small that no level can be worked out from them are refused.
- A limit is held on what the controls measure. Motion the controls do not see is not limited.
- The measured abort judges one loop's own estimate, which scatters. A level held exactly at its
  ceiling reads past the margin now and then by that scatter alone, and stops a run that is within
  its limit: with 8 frames per loop and a 3 dB margin, one line does in about 1 loop in 80, and
  some line of 20 in 1 loop in 5. The setup's check works this out for limit channels and virtual
  limits and warns when the chance over 100 loops, with 20 lines at the ceiling, is above 1 %.
  Those three numbers are this project's own; no standard sets them. The warning states the frames
  per loop or the margin that would bring the chance to 1 % or under, and changes neither.

A limit, of either kind, that has to hold the drive down on 10 or more lines for many loops can end
the run. The default law keeps asking for the drive the limit takes away, and the cap divergence
abort then stops it. Lower the reference, or leave the motion more room, when the prediction shows
a limit acting over a wide part of the band.

## Feasibility per Drive

**Feasibility per Drive** sits under Channels, below the channel wiring. The station, the
simulator or the hardware, is set for every test type in the Configure view, opened from
**Configure** at the upper right of Acquire & Control. Before identification the drive the test
needs is not known, so each drive reads **After identification**; the Predict page gives the
numbers. A drive with no shaker record is not checked for feasibility.

A run on the simulator is labeled SIM in every record. The hardware this test drives is the NI
station: a DT9837A and a LAN-XI module refuse a run that drives.

## Running the Test

**Start** is on the Run card of the Run step. The **Level** card reads the phase in words: the noise
floor, identification, holding for review, engaged, full level.

### Noise Floor and Identification

Both run without the operator. The noise floor is measured with the drives off; identification
steps the uncorrelated drive up to its level and measures for the frames set. Stop and Abort work
throughout.

When identification has its frames, the outputs ramp to zero and stop. They stay stopped through
the gates, an override and the prediction, however long those take, and start again when the loop
engages.

Some stations hold the drive for longer than one loop's record before they play it. On those,
identification plays on until each level it tries is being heard, and measures the delay. The loop
then waits the same way: the law acts once for each of its drives that has been heard, a new level is
judged once it is heard, and a controlled stop goes on until the end of its ramp has been played. The
delay is measured in records, so more points or more frames in a loop make it wait for fewer of them.

### The Gates and the Override

When identification is done, the Predict step comes forward. **Identification Gates** shows the
smallest multiple coherence against its floor and the largest condition number against its limit,
and whether they passed.

If a gate failed, the run holds and the Override button is offered. An override asks for the
operator's own words, which are kept with the run and printed in its report. The other choice is
to stop, change the setup (a sensor, a drive, the band, the limits) and start again.

### The Prediction Page

Before anything drives at test level, the law is run once against the identification. This first
solve is where a law does its heavy work, and it can take seconds: on a plate with 48 controls and
12 drives at 8193 lines the built-in laws took from 0.2 s (the default) to 12 s (minimum drive).
The outputs are stopped while it runs. The page then shows:

- **Drive per Output.** Each drive's predicted rms against its ceiling, as a bar with the ceiling
  as a tick. A drive over its ceiling would be capped during the run, leaving its controls short of
  the reference.
- **Error per Control.** Each control's predicted rms error over the band against its bands, with a
  verdict in words. The error says how far the lines are from the reference on either side, so it has
  no sign: its mark stands on both sides, and the narrower side of each band judges it. The darker band is
  the alarm band, the lighter the abort band.
- **The Law.** The law and its parameters, which can be changed here. **Predict Again** reruns the
  prediction with the law and parameters shown, feeding the predicted response back as if measured,
  so a closed-loop law shows where it would settle. The law shown here is the one that engages.

With more controls than drives, the drives cannot reach every reference exactly; the page says so,
and the predicted error per control shows where the reference will be met only in the
least-squares sense.

**Engage** starts the schedule. The page says at its top that the run waits for you, with a button that
goes to Engage, and names in both places the drives over their ceilings and the controls predicted outside abort. While the prediction asks a drive for more than its ceiling,
Engage is blocked: lower the reference, raise the ceiling if the shaker allows it, or change the
law (the shape-constrained law usually needs much less drive).

### During the Run

The Run step shows the run pages, and beside them the **Controls** dock with four cards: **Run**
(Start, Stop, Abort, where the run is recorded, and what a hold waits for), **Level**, **Drives** and
**Limits** (the limits in force). The arrow before a card's title folds
it, its menu moves or hides it, and the dock can be at the right or the bottom, or folded to a strip. The **Level** card reads the level the controller is at, the loop count, how many controls have an rms error
beyond their alarm and abort bands, the largest rms error and where it is, the time at this level
and the time left, and the gates measured at identification. The **Drives** card lists each drive's
rms against its ceiling, and its cap factor this loop (1 when the controller did not hold it down;
a warning mark when it did).

The run pages are the tabs along the bottom. **+** adds a page of the kind chosen, and the page menu
at the end of the tabs renames, moves or removes a page, sets how often the pages refresh (up to 10
a second) and opens a page in a new window for another monitor. A page
asks the control service only for what it draws, so a 72-control test costs no more to watch than
a small one.

### The Error Heatmap

The overview, and the page the run view opens on. Controls (or DOFs) run down the side, frequency
across; each cell is the measured PSD's error against the reference in dB on that line.

How to read it:

- **Lightness carries the size.** A cell near the plot's background is on the reference. The
  further the error, the further the cell's lightness moves from the background: blue below the
  reference, orange above.
- **The bands are breaks, not shades.** Each row's alarm and abort bands are steps in the scale, so
  a cell beyond alarm is visibly a different step, and a cell beyond abort is also **hatched**.
  Meaning never rests on hue alone: the sign of an error is in the number under the cursor as well
  as the color.
- **The right-hand column** is each control's rms error over the band. Beside it, a filled square
  and a count mark lines beyond abort, and an open triangle and a count mark lines beyond alarm. Every
  line of the band is counted, however many columns the window has room to draw.
- **The cursor** reads the control, the frequency, the error in dB and the band it falls in, in
  words. The legend shows the bands of the row under the cursor.
- **Order.** **Setup Order** or **Largest Error First**. The toolbar counts the controls with any
  line beyond alarm or abort.
- **Click a row** to open that control in the matrix grid.

A second mode shows the coherence error: for each control and line, the rms over its partners of
the measured squared coherence minus the reference's (0 to 1). It shows whether the cross terms are
converging as well as the autospectra.

A converging test reads as rows fading toward the background, loop by loop.

### The Matrix Grid

A grid of small plots for a window of up to eight controls:

- **The diagonal** is each control's PSD: the measurement a bold line over a thin gray reference,
  both drawn flat across each line's width, with the zones past its alarm and abort limits shaded
  behind them and each line past abort marked.
- **Above the diagonal**, coherence from 0 to 1 against the reference's. **Below**, phase from -180
  to 180 degrees against the reference's. **Cross Spectrum** switches the off-diagonal cells to
  cross-spectrum magnitude.
- **One cursor frequency** runs across every cell, with the readout above the grid (the pair, the
  frequency, the measured value and the reference). The `[` and `]` keys step it.
- **The window.** The arrows beside **Controls 1 to 8 of 72** scroll through the controls (Page Up
  and Page Down from the keyboard). **Pin** keeps a chosen control first in the window while the
  rest scroll (P from the keyboard).
- **Click a cell** to open it full size with the single-output plot's tools.

### Control Error

How far the controls are from their references in dB, on one pair of axes: the reference flat at 0,
with the alarm and abort lines about it. **Control** picks one control; left alone, the page draws
the four controls furthest out.

Where a limit holds the drives down, every control is under its reference on purpose. There the
limited channel takes the controls' place: its curve, **Active limit**, is its own spectrum over its
limit, and the stretch is shaded and named, as in **Ch 12 Limit Active**. A limited motion is named by
its label. The matrix grid still shows each control under its reference.

### The Error Spread

Two plots of how close all the controls are to the reference, judged as the envelope abort judges
them, on lines or on bands.

- **Error Spread.** The lowest, median and highest control error in dB at each frequency, with the
  alarm and abort lines of the tightest control. A line or band where a control is past its own
  abort lines is marked.
- **Outside Tolerance.** Loop by loop over the run, the share of all controls' judged lines (or
  bands) outside the alarm lines and outside the abort lines, and the share outside its abort lines
  of the control with the largest. The shaded zone starts at the share where that control's
  envelope abort trips. Lines outside alarm do not stop the run.

### Drives and FRF

What the controller is doing and what it is working with:

- **Drive.** The PSD of the chosen drive, and every drive's rms against its ceiling.
- **Frequency Response.** Identification's FRF from a chosen drive to a chosen control, magnitude
  and phase.
- **Singular Values.** The FRF's singular values per line. A singular value far below the others
  marks a direction the shakers can barely push.
- **Condition Number.** The FRF's condition number per line with the gate's limit.
- **Drive Coherence.** The coherence between two chosen drives.
- **Drive Caps This Loop.** Each drive's cap factor.
- **Law Diagnostic.** Any diagnostic the law declares, chosen by name.

### Geometry

The control sensors and the drives in three dimensions, from the sensor positions and directions
entered for the test. Each sensor is colored by its control's current error on the heatmap's scale,
and the table beside it lists every control's error and band in words. Drives are arrows at their
positions and directions, longer for more drive rms. Under virtual control on the six rigid-body
DOFs, the sensors move with the rigid-body motion the DOF rms values describe. **Amplitude**,
**Surface** or **Wireframe**, and **Ghost** (the undeformed shape) set how it is drawn.

### Stopping and Aborting

**Stop** (ramped) brings the level down over the shutdown ramp and ends the run. **Abort**
(immediate) takes the drive to zero at once; its keyboard shortcut is shown when the pointer is on
it. Both are in view on every step of the screen, and any screen connected to the control service can
stop or abort a run, including one that is only watching. If the screen in control is lost during
a run, the controller makes the same ramped stop by itself, and the run ends as a safe stop.

The controller also ends a run on its own:

| Protection | What trips it |
|---|---|
| Envelope | Too many of a control's lines (or bands) outside its abort lines in one loop (Envelope Abort, above); with fewer, or with lines outside its alarm lines, the run alarms |
| Limit | A limit channel's or a virtual limit's measured PSD beyond its ceiling by the abort margin, or one that is not a number |
| Divergence | The controller's own judgment that the error is growing, over the set number of loops |
| Drive voltage | A drive's rms beyond its abort level |
| Kinematic and input overload | As in single-output Random |
| Law fault | Too many unusable law calls in a row: the run ends in a controlled stop |

No sample is sent to an output over its drive's peak level. Each loop's drive is clipped there when
it is synthesized, and again on its way out, after the level ramp has scaled it, because a level that
climbs during a loop raises a drive that was synthesized at the lower one. The second clip acts on the
loop's own drive, on the drive that keeps the output fed between two loops, and on the drive ahead of
a start from rest. The run's log says how many samples it held. The clip is not a trip: the run goes
on. While the level climbs, the rms that is held against the abort level is the one the climb reaches
by the end of the loop and of the drive fed after it.

The error the divergence judgment reads depends on the law. For a law that controls every line it
is each control's error line by line. The built-in band-average law sets one level per band and
leaves the lines inside a band to the structure, so its line error does not fall as it converges:
it is judged on each control's error in its own bands, the response summed over a band's lines
against the reference summed over the same lines. The floor and the number of loops are the same,
the envelope is judged on lines or on bands, as its own setting says, and a divergence stop says
which error it counted. The band-average law imported as a law file is judged line by line, as every
law file is.

Coherence and phase errors are shown and recorded; they do not trip the run. The report says how
the run ended and why.

## Records

Every run, on the simulator or on hardware, writes its run folder under the local data root
(`Hertzforge_Data` in the home folder unless the data root is set elsewhere) from arm, as every
recorded module does (`docs/run-folder.md`). The folder is named for the time the run armed and its
run id (`20261113-140000_mimo_random_m-0003`); a folder is never written over. The arm is refused
(`record_unwritable`) when the record cannot be written. It holds:

- the manifest, the channel table as armed and the setup as accepted and resolved: the reference
  and where it came from (inline, or a reference file with its checksum), the control and drive
  channels, the band, the loop and averaging settings, the limits and guards, the level schedule,
  the setup hash and the seed,
- the law: its identity, every parameter value, its guards, and for an imported law the law file
  itself,
- the log, each entry written as it is made, so the events survive a run that does not end
  cleanly,
- every enabled input as read and every drive as the device accepted it, the noise floor and the
  identification included,
- the reference as the run used it, in the control space, with each control's alarm and abort
  lines,
- the identification: the transfer function matrix, the multiple coherences, the condition
  numbers, the noise, response and drive spectral matrices and the response-to-drive cross
  spectrum, with the setup hash they were measured on,
- each loop's drive spectra and summary (errors, drive rms, what the guards did, timing), and each
  judged loop's control spectra and error against the reference,
- each virtual limit's weights and ceiling, the loops it acted on for each line, and its last and
  highest measured spectrum at full level; each loop's summary names the limits that acted,
- the full control and drive spectral matrices at the first and last loop at full level and every
  30 seconds,
- every call made to the law, with the inputs that change from call to call and the drive it
  returned,
- how the run ended, with its report: the gates and any override, each control's final error, each
  drive's rms and smallest cap.

Nothing is written on the thread that makes the drive: each loop's numbers are copied and handed to
the record's own writer, so a slow disk never delays a loop. The screen shows the folder and any
problem writing it. Once the run has ended it is added to the open project, where Analysis shows it
with its channel table, its specification and its results (`docs/run-folder.md`, "What a
MIMO Random Run Saves"). A run that did not finish converts what it wrote, and says it is
incomplete.

### Identification Reuse

A re-run on an unchanged setup can skip the noise floor and identification. The control service
saves a run's identification set to a folder (`mimo_random.identification.save`) and loads a saved
set before the next start (`mimo_random.identification.load`); the start then goes straight to the
gates and the prediction. A set is loaded only onto the setup it was measured on: the channels,
their sensitivities, the transformations and the frequency grid are compared by hash, and a set
from a different setup is refused with a message to identify again or restore the setup. These are
messages of the control service's protocol (`schema/PROTOCOL.md`).

A saved set does not measure the article as it is now. So when a check of a stored model left a hold
open on this setup, the run holds once the set is loaded, until a person acknowledges it with a reason.
See "What a hold follows" below. With no hold open nothing changes.

### Starting From a Stored Model

A stored model is an identification kept with the test article it was measured on: the design and
the unit's serial number, the gauges and their places, the station, and how it was mounted. It can
stand in for the identification of a later test of the same article. Nothing else about the test
changes: the limits, the aborts, the gates and the prediction are those of the setup.

**Storing one.** After a run has identified, store its identification into a new folder and say
what it was measured on: the design, the serial number, the fixture, the mounting and the amplifier
gains. The channel table supplies the rest, so each gauge needs its node, direction and channel
type there, and each drive its node and direction. A stored model is never changed afterward.
Beside its folder is a ledger that lists every check made against it. The folder is named by its full
path; a path that is not full is refused.

**Previewing one.** A preview reads a model's folder and changes nothing. It checks the files
against the model's content hash, says what the model is, and says for each mode whether a load
would be taken now, and if not, why. It allows nothing by itself: the load judges the setup again.

**Loading one.** A model is loaded before the start, by its folder and the content hash the preview
showed, in one of three modes. A folder that has changed since the preview is refused.

| Mode | What the test does |
|---|---|
| Compare | Identifies as it always does, then says how that identification differs from the model. Nothing of the model is used. It holds for a person when one gauge disagrees with the rest. |
| Step | Uses the model in place of the identification. The schedule is the setup's own. |
| Start at Level | Uses the model, and leaves out the lower levels. The run engages 6 dB below full level and compares the response with what the model predicts, goes to full level, and compares once more before the time at full level starts to count. When more than 3 percent of any control's lines are more than 3 dB from the prediction, the run goes back to the setup's own schedule. |

Start at Level is only for the same unit on a setup nobody has touched since the model was
measured, and somebody has to say so, with a reason. On another unit, or a setup that was taken
apart and put back, the model is used in Step.

The model is held. The run never updates it, even when the setup asks for an updated transfer
function, and the control loop corrects the drive as it does on any held one. If the test asks for
more response or a wider band than the model was measured at, the load says where. A model whose
lines are too coarse for the test, or that does not cover the test's band, is refused. On a
hardware station, a model measured on the simulator and a model computed from a structure's
definition are refused in Step and Start at Level, each by name: neither is a measurement of the
article. A measured model is refused there too for now, see "What is not built" below. The load also
shows the last verdict the model had on its own unit and setup.

**On the screen.** The choice is on the Identification tab of Setup: Identify at the
Start of the Run, or Start From a Stored Model. Enter the folder, or pick a model this computer
stored or loaded before, and choose Preview Model. It shows how and when the model was made, its
levels and its last verdict, and compares it with the setup the control service holds. When the
response jumped at a level of the climb that made it, or the closing survey did not read unchanged, the
card says so in the words of the model's own page. A level is named by its number in the model, from 0,
the same everywhere. Say what is
on the station now, compare again, and load. Loading applies the setup first when it has changed.
Start at Level can be chosen once a preview or a load has found the same unit on an untouched
setup. The card is the one Random, Mixed Mode and TWR have ([random.md](random.md), "On the Screen").
The check, its reading and the dialog that takes a person's name and reason are on the Predict page,
and the Run view shows the model the run holds. Every hold that nobody has answered on the setup is
listed before Start, also for a run that uses no model, and the dialog names each one a reason closes.
After a run that identified, Store as a Model on the Run view opens the form on the Predict page.

**The check.** Before it uses the model, the run measures the noise floor and holds. Ask for the check:
every drive plays independent low-level random noise for 40 s at the identification level, 20 dB below
full level when the setup does not say otherwise, and the response to each drive is compared with the
model. The burst is planned to be no louder than the identification, the drives the model was measured
with, the limits on the drives, or the test itself: the model says how large each response will be, and
its peak is held to the test's own at full level. An article that has changed can answer louder, up to
where the burst is ended. Before it is played the load and the card say its rms and
peak, in volts for each drive and in dB against the test for each gauge, what set its level, and how
long it takes on this station. A station that holds more than a loop of drive takes longer, since each
step is waited for: 108 s on one with a long delay, against 54 s. A response far above the model's prediction ends the burst early: more than 10 dB over the
prediction and the gauge's own noise floor together, at any control or limit channel. The floor is the
rms over the band each gauge read with the drives off, measured when the run was armed. So a gauge that
reads only noise does not end the burst, and one the model predicts under its floor still ends it when
it responds far more than it should. The burst rises to its level in three steps, and each is heard
before the next is played, also on a station that holds more than a loop of drive. A burst that reaches a limit channel's
ceiling or an abort line of the test is cut there, before it could end the run, and holds for a person.
The time the check drove the article, and the rms and the peak of every drive and gauge, are in the
run's record and the ledger.

The check compares with the model's survey, its level 0, and not with the louder level the run starts
from: a louder level is measured with a drive shaped to the article, which reads a narrow resonance
otherwise than a flat one does. When the two levels differ the card names both.

The reading is a relative difference: 0.05 means the response differs from the model by five percent
of its size. The figure that decides is the worst third-octave band, over all the gauges together or
at the worst gauge by itself, whichever is larger. It is compared with two gates, which come from
the model's own repeated survey when it has one, and are 0.05 and 0.10 when it does not. A model
stored from a test has none.

| Verdict | Meaning | What the run does |
|---|---|---|
| Current | The response is the model's | Goes on in the mode asked for |
| Any verdict, with bands named | The bands named could not be judged, since noise alone could make what they read. The verdict is of the others, and a change in a band named cannot be seen | As the verdict says. A drift with bands named makes no refresh of the model. |
| Drifted | Between the gates, or a gauge could be judged on fewer than half of the lines | Goes on in Step, unless the change is at one gauge or is one gain on the drives. Look at what the check says changed. |
| Changed | Over the upper gate, or a resonance appeared or is gone | Holds. A person goes on with a reason, in Step, or stops the run. |
| Not Judged (Setup) | A gauge is missing, clipped or lost its coherence, one gain explains the whole change, or a response read so far over the prediction that the burst was ended | Holds. Correct the setup and check again. After a burst that was ended early, a person looks at the setup and gives a reason first. |
| Not Judged (Burst) | The burst was too short or too quiet to tell, fewer than half of the band's lines could be compared, or noise alone could make what a band read and that band holds a resonance (or more than one band in five is so, or the model names no resonances). Of what the other bands read, only Changed stands then | Plays it once more, then holds. Compare plays no burst: its run screen says Not Judged. |
| Compared Only | The unit or the setup is not the model's own | Shows the reading and goes on in Step, or holds as below |

**When it holds.** On any unit and any setup, Compared Only included, the run holds for a person when
the reading is over the upper gate, when a resonance came or went, when one gain on the drives explains
the change, when one gauge changed by more than noise, or when a response far over the prediction ended
the burst early. That last one is Not Judged, since there is no reading, and it holds like the others:
with a person's reason the check can be played again, or, once no burst is left, the run identifies in
its own way. So a reading that would be Changed on the model's own setup always holds. The verdict stays
Compared Only, and beside it the check says what it would have read. The status, the event and the
ledger say why the run held. A person goes on with a reason, in Step, or stops the run; an agent cannot.
No other check is taken while the run waits for a person, so a second reading never takes the place of
the first. A run plays three check bursts at most, repeats included, and shows how many are left. The
ledger says a person accepted a change only once the run has taken up the model.

**What holds in Compare.** In Compare the run uses nothing of the model, so it is not held for an
earlier hold or for a changed article, which it measures as it is. It holds for one finding of its own:
the change is at one gauge, or at a channel whose row in the channel table states the other polarity
than the model's. Polarity is not applied to the samples, so the comparison turns such a channel and
names it. That gauge measured the run's own identification too. A person goes on with a reason, or stops
the run.

**A hold nobody answered.** A run stopped at such a hold leaves it open in the model's ledger, and the
next run that would use a model on this setup holds for a person after its check, whatever the check
reads and whatever serial number is stated. Near a gate one burst reads over it and the next under it,
so trying again is no answer. The preview and the load say that a hold is open before the run starts,
and name the unit and the run it was raised on, and the folder that run had the model from. Only a
person's acknowledgment closes it. The run says that it is an earlier hold that awaits a person, and
what it was for. That stays so when the cause has been put right since, a gain on the drives for one:
the check then reads Current, and a person still answers the hold. A check that was not judged and found
nothing to look at, such as a lost gauge, leaves no hold open, because the next run plays its own burst
and finds it again.

**A stop does not take a hold away.** Once a burst has a result, or a protection has tripped in it,
the hold is in the register and the ledger before the run ends, also when a stop or an abort was asked
for at the same moment. The end of the run says so, and names the trip. A burst that was stopped or
aborted before it was read is written down as Not Judged (Burst) with the seconds it drove. Nothing is
known from it, and it leaves no hold.

**What a hold follows.** A hold follows the article on its setup. The setup is the station's channels
the test uses, its controls, limit channels and drives, and not what the channel table calls them. The
service cannot see which article is on them. So a hold is met by the next article on the same channels
too, until a person acknowledges it. The service keeps the hold in the ledger beside the model and in a
register of its own, in `model_holds` under its data root. While a hold is open:

| The next run on the setup | What it does |
|---|---|
| Starts from a stored model, whichever folder or measurement it is, older or newer | Holds for a person after its check |
| Loads a saved identification set, however old | Holds for a person before anything is driven at level |
| Identifies from scratch, or uses Compare | Goes on past that hold, since it measures the article as it is, and says that a hold is open and why |

A person's acknowledgment closes every hold open on the setup and on the measurement, in every folder,
and names each. It needs the person's own name, typed, beside the reason. The words of a hold name the
folder and the run that raised it. Random, Mixed Mode and TWR read and write the same register: a hold
raised in one of them on a channel this setup uses is met here, and one raised here is met there. A run that identifies closes nothing. After a check
that was ended early, or a comparison, the run does not take up the model, so the person's answer is
kept in the register and not in the ledger. That closes the hold all the same.

A hold is not met in these cases: the article is taken to other channels and another measurement or a
saved set is used; the service has a different data root, on another computer or in Simulate mode for
instance, and so another register; or somebody with access to the disk edits both the ledger and the
register, which are plain files. A saved set says nothing of the article it was measured on, so it is
held only by a hold on the channels it is loaded on. The record of the run that raised a hold remains in
that run's folder.

**A ledger that cannot be used.** A model that was never checked has no ledger and is not held for
it. The model's folder has a mark, `checked.json`, that it was checked. So the next run that would use
the model holds for a person after its check when the ledger is damaged, is another model's, has lost
entries, was deleted, or was not copied along with the folder. It holds as well when the mark itself is
damaged or another model's, and when the service's register cannot be read. The run says what is wrong.
Stop it and put the right file back, or go on with a reason: that starts a new ledger, whose entry says
that the earlier history could not be read, and the old file is kept beside it under another name. To
copy a model, copy the folder and the ledger beside it, `<folder>.ledger.json`, and give both the new
name. A link to a folder uses the ledger of the folder itself.

**A folder that cannot be written.** When the ledger cannot be written, the disk being full or the
folder read-only, the service's register keeps the hold, also when the service is started again. A
person's acknowledgment is taken when the register has it, and the run says which files it was recorded
in. A damaged ledger in a read-only folder stays as it is, so the next run holds for it again. While the
register cannot be written, every load of a stored model in Step or Start at Level is refused, and so
is an acknowledgment, whether or not a hold is open; the service tries again each time, and every two
seconds while a hold waits. A hold that
could be written nowhere is kept for as long as the service runs and tried
once more when it is shut down, and the run says so when it holds and
when it ends. Until the hold is written, no test of any kind is armed on a channel it was raised on.
Make the register's folder writable and start again: the start writes the hold first. Do that before
you restart the service: a hold it still cannot write as it ends is lost with it. One that only the ledger took is entered
in the register at the next load of a stored model on the setup, also after a restart. Compare is still
offered.

**When no check could be judged.** Once the three bursts are spent without a verdict, a person may
stop the run, or give a reason and let it identify in its own way. The model is then only compared
with that identification, as in Compare. An agent cannot do this, and nothing in the ledger says that
anybody accepted the model.

Beside the verdict the check sorts what it saw, such as one gain on every gauge or one gauge that
disagrees with the rest, and says how far the change reaches. A model stored from a test carries no
resonance table. A check of one therefore shows a resonance that moved as a difference in the bands
around it, and never as a named resonance that moved. One that is gone is still named, by its
frequency and with no number. One that moved far can read as a resonance that is gone from the old
frequency and one that appeared at the new.

**What is not judged.** The check compares responses at a low level. It does not say that a test
article is undamaged, or fit for anything, and it cannot see what only shows at a higher level. On
another unit or a re-mounted setup the difference includes the unit and the mounting, so it is given
no verdict. The check can be asked for after the run as well, on the simulator only. A small drift is
then kept beside the model as its refresh, which the next run starts from, and every later check is
read against the measurement and the refresh both. A change is recorded as a hold, and the next run on
the setup that would use a model waits for a person ([random.md](random.md), "The Check After the
Run").

**What a start costs.** A stored model does not make this test start sooner in general. On the simulator,
a test of four drives and four controls with levels of -12, -9, -6 and -3 dB below full level took
103.5 s to full level from its own identification, 108 s in Step and 76.5 s in Start at Level, not
counting what the run waited for a person. Start at Level is shorter there because it leaves out the
lower levels. The burst took 54 s against 58 s for the identification, planned at 0.281 g rms with a
peak of 1.61 g at the control nearest to the test, 19.3 dB under it. On an electrical loopback bench,
with a build that let the run play from a model, the burst took 44.8 s against an identification of
about 7 s: full level came after 23.6 to 23.9 s from scratch, 63.0 to 63.1 s in Step and 59.8 s in Start
at Level. The worst control error was the same to 0.003 dB. So the start from the model took
36 to 39 s longer there. What it gave was a verdict on the setup before the test. The other modules' figures are in
[random.md](random.md), "What a Start From a Model Costs".

**What is not built.** On another unit or a re-mounted setup, the levels of the run's schedule are not
compared step by step with the levels stored in the model. The check burst is the only comparison,
and the run's own gates and aborts apply above it.

Starting from a model is offered on the simulator only, until a bench pass has been made. On a
hardware station nothing made from a stored model is played. A model can be stored, previewed and
loaded in Compare there. Step and Start at Level are refused for every model, and so is a check after
the run, whose burst is scaled by the model: at the load, and again when the run is armed. The check
there is Compare's: the test's own identification is compared with the model, and nothing more.

### Replay

The run service's own records (`hertzforge_mimo_random::records`, kept for a run made with the
service directly, as its own tests make them, and for saving and loading an identification set) can
be replayed through their law: every recorded law call is fed again, in order, to the law as
recorded (a built-in by its name and parameter values, or the law file kept with it), and each
drive it returns is compared with the recorded one. A replay that reproduces the
run shows the law did what the record says; a replay with changed parameters shows what the change
would have done to the same inputs. Replay is a function of the run service
(`hertzforge_mimo_random::replay`).

## The Law Check Before Hardware

The built-in laws are cleared for hardware. A law imported from a file runs on the simulator at
once, but arms on hardware only when a law check has passed for that exact file. The check runs the
law against a fixed set of simulated test articles and keeps a record beside the law file, named
by the file's hash, so changing one byte of the file sends the law back to the simulator. The law
details card shows each law's check state. Hertzforge checks that a law's output is a well-formed
drive and keeps the drive inside the controller's limits; it does not check that an imported law
controls well, which is what the check and the simulator are for. `docs/control-laws.md` describes
the law files and the check.

## What the Simulator Is For

The simulator plays a cross-coupled modal structure: real resonances, with every drive reaching every
control, sized to the channel table (4 controls by 4 drives, 12 by 6, 24 by 24, or 72 by 24; a
table of another size is refused, naming the sizes it has). A structure from a file
([plant-file.md](plant-file.md)) takes the place of these, and is played on the rows of the channel
table that it holds. Use it to:

- rehearse a setup, its reference and its schedule before hardware time,
- learn how a law and its parameters behave, with no risk to an article,
- run an imported law before its law check, and see its faults handled,
- check that a large reference, its transformations and the run views behave at full scale.

A simulated run is labeled SIM in its record and is never a hardware result.
