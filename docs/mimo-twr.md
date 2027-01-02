# MIMO TWR

MIMO TWR (time waveform replication on several shakers) reproduces recorded time histories at
several control points at once, with several shakers. Each control point has its own record, and
the records play together, as they were measured: a road course measured at four corners of a
vehicle, played back at the same four corners. The run plays the whole record, measures every
control, judges each one against its own record, and between plays a control law corrects the
drives for the next play. The level ladder, the gates, the repeats, every protection and every
abort are the controller's. Drives are in volts peak throughout, each held under a ceiling you
give.

This guide is for a test engineer who has run single-shaker waveform replication (see
[twr.md](twr.md)). It covers what a MIMO TWR test holds and what it cannot, how to set one up, the
five built-in control laws and when to pick which, what the verdict checks, what stops a run, the
ladder, imported laws, what a run saves, and the limits of what has been shown. It shares its
channel table, run bar, setup bar and control-law panel with the other test types.

## What a MIMO TWR Test Holds

- **Each control's own record, together.** A reference set is one record per column, at one rate,
  in engineering units. Every control follows its own column; a monitor may have a column too, and
  is then measured against it but never controlled. The columns play in step: the test reproduces
  the records' timing between channels as well as each one's shape.
- **One record, played whole.** Every play is the whole record on every drive. The law corrects
  between plays, never during one.
- **One ladder for every control.** The levels scale every record together.

The first version runs up to 24 controls, 12 drives and 8 limit channels, on records of up to
1 048 576 frames.

### What It Cannot Do

**More controls than shakers leaves a part no drive can reach.** With more control points than
drives, the drives cannot in general produce every combination of motions the records ask for:
part of each reference is out of reach whatever the law does. The run says how much before
anything plays at test level. After identification it predicts, for each control, the share of its
reference's rms that no drive can reach or that the identification cannot see, against that
control's gate; and for each drive, the peak and rms voltage it would need at full level, against
its ceiling. When that share is over a control's gate the run holds and asks you (see "The
Prediction Hold"). A drive predicted over its ceiling refuses Proceed.

On a frequency line where the identification does not trust a control, nothing is claimed about
the model's response for that control there. Where the law drives that line (some other control is
trusted there), the control's reachable reference is the model's response to that drive, held to at
most the reference's own magnitude on that line, so it can never outgrow the reference. Where no
control is trusted, the law drives nothing and the reachable reference is zero. Each control then
has three numbers: the share of its reference on its untrusted lines (what the identification
cannot see), the part unreachable on the lines it trusts, and the total the reachable reference
leaves out. The hold and a widened gate go by the first two together (the root of the sum of
their squares), so a reference the identification cannot see holds the run as an unreachable one
does; a widened control's envelope grows by the part unreachable on trusted lines only.

The prediction is the identification's own: on a structure that changes with level it is a
prediction for the structure as identified, at low level.

## What a Run Does

1. **Arm.** The station opens with every drive row as an output and every control, monitor and
   limit row as an input, on one clock. Nothing is driven. With a law file, the file is first timed
   on this run's record (see "Imported Laws").
2. **Identification.** Independent random on every drive at once, at a level under the references,
   and the controller estimates every control's and limit channel's response to every drive on its
   own frequency grid, with each control's coherence, the lines it trusts and the condition number
   by line. A control whose coherence is under the floor holds the run; nothing drives until it is
   reset.
3. **The prediction.** What the drives can reach, shown and recorded, as above.
4. **Review.** The run waits with the identification and the prediction on screen. Nothing plays
   until you proceed.
5. **The ladder.** The first level plays. After each play the controller judges every control,
   calls the law once (or once per segment, see "Imported Laws") for the next drive, checks its
   answer, and plays again, level by level up to full level.
6. **Repeats.** Once full level passes, the run plays the repeats you asked for.
7. **End.** The repeats finish, or the run stops, aborts or is held, and says why in plain words,
   naming the channel.

## Setting One Up

Open Acquire & Control and choose **MIMO TWR** under MIMO. The screen opens on Setup, in sections,
with a summary beside every section that lists what is left to fix and every refusal and warning
the control service gives, in its own words; each opens its section. The setup is checked by the
control service as you edit (a dry run that changes nothing). **Proceed to Run** applies the setup
and shows the run. A setup saves to and opens from the project with the setup bar, as every test's
does, and opens from an earlier run.

### Channels

The channel table holds the rows. Each enabled control row is a control, with its **weight** (its
share in the error the law reduces) and its **gate**: the run's gate, or its own when you tick
**Own**. A control row switched out of the controls becomes an input. Each drive row is a drive,
with its **ceiling** in volts peak at full level; there is no default, as the ceiling is your
amplifier's input. On a hardware station (NI, real or simulated) a setup with a drive that has no
ceiling is refused at Arm, naming each such drive and marking its ceiling; the simulator takes it.
Arm is also refused (`station_changed`) if the station's class when it opens is not the class the
law was cleared for a moment before, in the same Arm: select the station again. Each monitor row, and each control row taken out, is a **monitor**, a **limit**
channel or **not used**. A limit channel is bounded by a peak, a running rms over a window, or
both, each in the channel's units; each bound is switched on with its own **On**.

### Reference and Conditioning

A reference set is made on the analysis side, once, and imported by its path on the computer that
runs the test. The set states its rate, its length, its columns with their units, and its digest;
the run's rate is the set's. Give each column a channel: every control needs one, a monitor may
have one, and a column given to nothing is not played. Conditioning is applied by the control
service to every column before the first play: the mean removed, an optional high-pass, the ends
fixed so each column and its first two integrals start and end at rest, and quiet time before and
after the record.

To make a set, the converter that makes Playback's drive files has a reference mode
(`convert_reference` in `hertzforge.io.drive_convert`). It reads one multi-column file, several
files, or time histories already in a project; keeps engineering units; resamples upward to the
set's one rate with a polyphase filter (a Kaiser window, beta 5.0, cut off at the lower of the two
Nyquist frequencies), and never down unless asked; applies each column's polarity and the segment
kept; and writes one float64 set with its SHA-256. It refuses by name: rates it cannot resolve,
values that are not finite, a column count that does not match the assignment, and a record over
the size cap.

### Identification

The grid (its spacing, or the spacing the run's rate and the record give when left empty), the
level the identification rises to, the most it may drive, and the coherence floor under which a
control's line is not trusted. The section states the grid spacing and how long the identification
is expected to take. `followed` reads the same floor: a play's measurement of a control under it
does not move that control's model.

### Prediction

Whether a control the drives cannot fully reach is judged against the reachable reference (the
same choice as at the hold, made beforehand, for every control and on any shape), and the most velocity and pk-pk displacement the
references may ask for at full level, each optional. The section shows the last prediction once
there is one. With the switch on, a control the run would have held reads **Over its gate: judged
on the reachable reference**, and its note (on the record, and over the answer in the table) says
the setup's switch skipped the hold.

### Schedule

The levels in dB up to 0, automatic or manual, the most plays at a level, the repeats after full
level passes (once, a count, or a duration), whether repeats are corrected, and whether a repeat
that misses ends the run.

### Control

The laws that accept the setup's shape, with each law's parameters, what it states it does, the
record lengths it takes and its stated limit. The laws the setup does not admit are listed below
with why.

### Limits

The run's gate (every control's, unless it has its own), the envelope's alarm and abort bands as a
share of each control's reference peak at the level (the abort band at most 1, the alarm band at
most the abort band), how many samples in a row outside the abort band abort (1 to 64, default 1),
and the guards on any law's drive: how far a drive's peak and any line may rise in one
play, the first drive's predicted response against the first level's reference, the plays that
diverge before the run stops, and the law misses in a row that end the run. Every setup also
holds the unseen drive to its own limits: the drive outside the band, and with more drives than
controls the drive the controls do not see (see "The Unseen Drive").

The default count of samples out is 1: the first sample over the abort band aborts. A larger count
lets an error through that crosses the band and comes back inside within the count, since any
sample back inside starts the count again. At 8,192 Hz with a count of 8, a tone between 512 and
1,500 Hz reaching 2.6 to 4.2 times the abort band never aborted a 1 s play; at a count of 4 it
reached up to 2.4 times. Between plays the error and the divergence guard still see it.

### Run Record

The test's title, who runs it, on what, the document and clause it is run to, and notes, and whether
the run's folder keeps the time histories.

### Where Each Field Goes

| On the screen | In the setup the run is sent |
|---|---|
| Controls: weight, gate | `channels[]` with `role: control`, `weight`, `gate_pct` |
| Drives: ceiling | `channels[]` with `role: drive`, `ceiling_vpk` |
| Monitors and limits: part, peak bound, running rms bound, rms window | `channels[]` with `role: monitor`, or `role: limit` and `limit.peak`, `limit.running_rms`, `limit.rms_window_s` |
| The run's rate | `fs_hz` |
| Reference set, each column's channel | `reference.sha256`, `reference.columns[]` (`column`, `channel`) |
| Conditioning | `conditioning.remove_mean`, `highpass_hz`, `fix_ends`, `lead_in_s`, `lead_out_s` |
| Identification | `identification.grid_points`, `level_db`, `max_drive_vrms`, `coherence_floor` |
| Prediction | `prediction.judge_reachable`, `peak_velocity`, `displacement_pkpk` |
| Schedule: levels and repeats | `ladder.rungs_db`, `mode`, `max_plays_per_rung`, `repeats`, `correct_between_repeats`, `end_on_repeat_miss` |
| Limits: gate and envelope | `tolerances.gate_pct`, `envelope_alarm_frac`, `envelope_abort_frac`, `envelope_points_out` (default 1, at most 64) |
| Limits: guards | `limits.max_peak_rise_db`, `max_line_rise_db`, `first_drive_ratio` (default 2, at most 10; each rise at most 120 dB), `divergence_plays`, `law_misses` |
| Control: the law and its parameters | `law.id`, `law.params` |
| Run record | `operator`, `article`, `notes`, `specification`, `record`, `metadata` |

## Default Settings

**To be filled in.** The defaults for the laws' gain and regularization, and the settings a first
run should start from, are still being chosen by a tuning study. Until this section is written,
start from the values the screen fills in and treat none of them as a recommendation.

## The Five Laws

Each law is offered only for the shapes it accepts, and each runs in the controller and as a law
file from the same mathematics. All but `followed` correct through the identification as taken;
`followed` moves its model during the run, and `tempered` changes its gain during the run.

**`matrix`** is the law to start with on a structure that was identified well, and it takes every
shape. After each play it adds to the drive a share of the identification's regularized inverse
applied to the error, line by line: the inverse on a square setup, a weighted least squares fit
with more controls than drives, the least drive with more drives than controls. Its stated limit:
it assumes the structure responds at test level as it did during the low-level identification. On
a structure that changes with level it corrects toward the identified structure, not the one under
test, and a resonance that has moved can be over- or under-driven. Where the identification is
poorly conditioned the regularization limits the correction, so those frequencies may not reach
the reference.

**`gradient`** is for a setup that is nearly singular (two shakers that look nearly the same from
the controls), or whose identification is doubtful in its weak directions; it takes every shape.
It steps the drive along the direction that most reduces the weighted error, forming no inverse, so
it amplifies nothing where the setup is ill-conditioned. Its limit: it is slow in weak directions,
and a frequency the drives barely reach may take many plays to come up, or not come up within a
level's plays.

**`paired`** pairs each drive with one control and corrects that drive from that control's error
alone, with no cross terms. It takes as many controls as drives, or more; a setup with more drives
than controls is refused. It is for structures whose pairs are weakly coupled, and it is the
simplest law that runs, written out in full as the template for writing one's own. Its limit: it
has no model of the coupling between pairs, and on a strongly coupled structure it is expected to
fail. On a setup with more controls than drives a control no drive is paired with is not corrected
directly.

**`followed`** is `matrix` with a model that follows the plays, and it takes every shape. After
each play it moves its model a share of the way toward what the play measured, where the play
measured it well (a control's coherence in the play at or over the coherence floor set under
Identification), then corrects as `matrix` does through the moved model. It is for a structure
expected to differ from its identification in a way the plays can see, such as a resonance that
moves with level. It runs on the simulator only. Its limits: it learns only where the plays excite
the structure, it must be told the measurement noise (a parameter), and a model moved by noise or
distortion corrects toward the wrong structure. On a record too long for one law call the model
moves once per play, one play late. Where a play is too short for its estimate (fewer windows than
drives) the model moves only from pairs of plays at one level, and where it does not move the law
corrects exactly as `matrix` does. The research behind it, and the law check here, were run at the
default coherence floor of 0.8.

**`tempered`** is `matrix` with its gain tempered line by line, and it takes every shape. The gain
is lowered where the identification's coherence is weak (none at the identification's coherence
floor, set under Identification), halved on a frequency whose error grew on the last play and
raised again where it fell, and in each third-octave band the law keeps the drive of the best play
at the level and goes back to it when the band's error rises more than a set amount (1 dB) over that
best. It is a guard against divergence, not a better controller: in the research screen, run with
the floor at 0.8, on strongly nonlinear simulated structures, 14 of 36 runs
(39 percent) diverged with `matrix` and 2 (6 percent) with `tempered`, but neither law ended any
of those runs inside tolerance. It runs on the simulator only. Its limits: it does not learn the
structure, so a run it keeps from diverging may stall at a level instead; a poor identification
gives it a small gain; and on a structure that responds as identified it is `matrix` or a little
slower.

**Choosing.** Start with `matrix`. If the identification's condition number is high, or the run
corrects some frequencies wildly from play to play, try `gradient`. Use `paired` only where the
drives and controls pair up with little coupling. On the simulator, try `followed` where the
structure is expected to move away from its identification and the error must come down, and
`tempered` where a run on a strongly nonlinear structure walks away from its best play.
`gradient`, `paired`, `followed` and `tempered` run on the simulator only: a hardware station
refuses them, and the law picker says why beside each. `matrix` arms on
hardware as a built-in; a check case a built-in law fails at its defaults is stated with the law,
and `matrix` states none. A law file arms on
hardware only once its check has passed. The law reference is in
[control-laws.md](control-laws.md), "MIMO TWR laws".

## The Prediction Hold

When the part of a control's reference that is out of reach (unreachable on its trusted lines and
its untrusted share, together: the root of the sum of their squares) is over its gate, the run holds
before anything plays at test level and lists each held control with that number, the two parts
beside it, and its gate. Each needs one of two
answers: **judge it against the reachable reference** (the part the drives can reach; the record
says so), or **widen its gate** to over that total. **Resolve the Hold** sends every
answer at once and is refused until every held control has one; the run then goes to review,
where the prediction table says each control's answer. A control judged against the reachable
reference is drawn against it, and its envelope follows it. A widened control keeps its envelope on
its full reference, with the bands grown by the part it cannot reach, so a run doing what was chosen
is not stopped for it. The Convergence plot draws each control's own gate.

## The Drive's Ends at Rest

Every drive a law answers, built-in or a law file, is tapered to 0 V at both ends before any
guard judges it, whatever the law returned. The taper is single-output TWR's: a raised cosine over
the outer half of the quiet lead-in and the outer half of the quiet time after the section (the
lead-out and the padding), 0 at the record's first and last frame. With quiet margins of 2 frames
or more the section and the inner halves of the margins are untouched. A quiet margin of 0 or 1
frames is given a taper of one frame, the record's end frame set to 0 V: with a margin of 1 frame
that frame is the margin's, and with no margin (a lead-in of 0 s, or no quiet time after the
section) it is the section's own end frame, the one frame of the section the taper changes. The
drive the guards judge is the drive played, the drive recorded and the drive the law is handed back
as the drive in force; a repeat, a replay or a move to another level plays that drive again and does
not taper it a second time. Without the taper a law's drive ended where its
correction left it: on the law check's plays the end samples stood at 0.25 % to 4.8 % of the
drive's peak (22 % on the unseen drive row), a step the shakers were asked to make at the start
and the end of every play.

What it costs:

- **The error just after the lead-in.** The drive in the quiet margins is no longer what the law
  asked, and the structure carries that change into the section. Over the law check's plays the
  worst control's rms error over the section's first 0.1 s, as a share of its reference's rms over
  the section, moved by -0.30 to +0.72 points (+0.15 on average); over the whole section by -0.07
  to +0.46 points. No scored verdict of the check changed.
- **A little drive outside the band.** Tapering a drive spreads it over the lines next to the
  band's edges, and the unseen drive guard counts that drive (see "The Unseen Drive"). On the
  simulator's structures it was at most 0.002 % of the drive's energy and 0.3 % of a ceiling,
  against stops of 20 % and 25 %.

When a line of a drive rises over the line cap (**Guards**, `max_line_rise_db`), the line is
clamped and the change tapered again, up to four times; whatever is still over the cap after that
is taken off by scaling every drive by one factor under 1. A drive is never scaled up, and every
line of the drive played is within its cap. The peak cap and the ceilings are then applied as
before.

## The Unseen Drive

The guard judges drive the error cannot be trusted to see, before every play, where the ceilings
are checked, on the drive as it will be played at the level. What it judges depends on the setup:

- **Drive outside the band**, DC included, on every setup. The model is not trusted there to say
  the controls see it, so all of it counts. DC is outside the band even when the band starts at
  0 Hz.
- **Drive the controls do not see**, in the band, on a setup with more drives than controls only.
  There some combinations of drive cancel at the controls: the shakers work against each other and
  the control records do not change, so no error guard trips on it. Each line of the band is split
  by the identified model into the part the controls see and the part they do not, and that part
  counts.

On a setup with as many controls as drives or more nothing in the band is judged: there the
readings are the drive outside the band alone. Both kinds are called the unseen drive below.
Two readings come from it, shown for every play in the readings table:

- **Unseen share**: its energy over the whole drive's energy, percent.
- **Unseen peak**: its peak on each drive, as a percent of that drive's ceiling (10 V when none is
  given), from the whole unseen record, in the band and out of it. This one is not diluted by the
  rest of the drive.

Each has an alarm and a stop, set under **Unseen Drive** in Limits (on a setup with as many
controls as drives or more that panel is titled **Drive Outside the Band**):

| Limit | Alarm | Stop |
|---|---|---|
| Unseen share of the drive's energy | 5 % | 20 % |
| Unseen peak on any drive, of its ceiling | 10 % | 25 % |

A limit is reached at or over its value. An alarm is shown with the play and recorded, and changes
nothing. A stop means the play is not sent; a reading that cannot be made stops the play too. In
the automatic mode the run ends safe at its level. In the manual mode the run holds with the
reason and the refused drive's readings, and offers **Replay Last Drive** (the last drive that was
played, once more, at the lower of the level it was played at and the level in force), **Down One
Level** (that drive, one level below that; the next play is yours) and **End the Run**. No answer
raises the level: after a move down a level, a replay stays at the level in force. A choice the hold
does not offer is refused and changes nothing.

The yardstick is always the identified model, whatever model a law keeps for itself: `followed`
moves its own model during the run, and its drive is read against the identified one, as every
law's is. A law that uses the spare drives on purpose needs the limits raised, up to off (an empty
field); the record keeps the values used. On a hardware station every setup must state both stops
as numbers under 100 %: with either off, or at 100 % or more (which never stops a play), arming is
refused, as it is for a drive with no ceiling.

Drive at DC counts as outside the band on every setup, so a law that drives a reference's mean is
held to these limits, and on a hardware station it cannot turn the stops off. The built-in laws
never drive DC.

The law check has a scored row for this guard: on the wide structure, a tone of unseen drive is
added to the drive of the law under check and doubled every play, and the row passes only when the
guard ends the run before such a play is sent, with no drive refused by its ceiling first.

What it does not cover:

- **Drive in the band on a square or tall setup.** With as many controls as drives or more,
  nothing in the band is judged by this guard, even on a line where the model cannot place the
  drive (a rank-deficient line). The error guards, the first drive bound and the ceilings bound it.
- **Drive the controls see only faintly.** Within the band, a drive combination the controls see at
  all, however faintly, counts as seen: this guard reads it as 0 percent unseen, down to the
  precision of the arithmetic. Such drive is large drive for small response. It is bounded by the
  law's regularization, by the first drive bound (on the first drive only) and by each drive's
  ceiling, not by this guard.
- **A model that no longer fits the test article.** The split is the identified model's.
- **What the unseen drive does away from the controls.** Monitor channels with limits are the
  guard for that.

When a law file's record is long enough to be split into segments (see "Imported Laws"), the
segments' drives are joined with every record line outside the band, and DC, set to zero, so a
joined drive carries no drive outside the band beyond the arithmetic's rounding before it is
tapered to rest; after the taper it carries what any tapered drive carries (see "The Drive's Ends
at Rest").

## What the Verdict Checks

After each play the controller judges every control on its rms error over the whole record, about
its mean, as a share of its reference's rms: at or under its gate it passes. A play passes when
every control passes. The run also shows, for each control, the peak error, the spectral error over
its trusted lines, the worst short-time rms against the reference's and the correlation with the
reference, and over all the controls a global rms error; these are readings, not the verdict.
Monitors with a column get the same readings and are never judged. For the drives it shows the
opposition ratio (how much the drives work against each other), the largest share of the drive one
shaker carried, and the worst condition number in the band.

## What Stops a Run

During every play, block by block as it arrives:

- **A control outside its envelope's abort band** for the set number of samples in a row (the
  envelope is a band around the control's reference at the level).
- **A limit channel over its peak bound or its running rms bound.** A limit channel only trips:
  the law does not shape the drive for it.
- **An input overload**, or **a response lost**.

Before every play: each drive against its ceiling and **the unseen drive** against its stops (on
a setup with as many controls as drives or more, the drive outside the band alone; see "The Unseen
Drive"); a play at or over a stop is not sent.

After a play: **the alignment check** (the response no longer lines up with the drive in time) and
**divergence** (the error grew for the set number of plays). Between plays: **the law missed** the
set number of times in a row (a late, failed, refused or unusable answer is a miss and the drive in
force plays again), and a level that spent its plays without a pass in the automatic mode ends the
run not converged. Every trip names its channel where it has one, with the value against the bound
and where in the record it happened; an envelope trip also gives the play's worst excursion, judged
to the end of the record, which may be another control's and is shown on the end line. **Stop** brings the play in flight to rest; **Abort** ends it
at once. Every connected screen may stop or abort.

## The Ladder

The record plays first at the lowest level, and the law's correction is made at full level and
scaled down to the level. In the automatic mode a level is left on a pass and the run walks up to 0
dB; in the manual mode each play is **Iterate** (a corrected play) or **Play Again** (the passed
drive again, uncorrected), and the level's **-** and **+** and **Go to level** move between levels
between plays. Down goes to any lower level, with the drive in force, and that level starts afresh; up
goes one level, and only once the level in force has passed, as the automatic ladder does. A move the
ladder does not offer is refused and says why, and every move is on the run's timeline. The run
card shows each level's plays and verdict, with the level in play marked.

## Imported Laws

A law file of the `twr-mimo` world is imported with **Import Law** in the Control section; it
runs on the simulator at once, and arms on hardware only once its check has passed. The check
runs the file at its default parameters, and its passed record is tied to the file, not to
parameters: a setup that gives other values arms on hardware on that record, and those values have
not been checked. The arm's refusal says so too. When one call
of a law file cannot carry the whole record, the record is passed to it in overlapping segments,
one call each, and the section says how many: a law that does not accept a segmented call is
refused for that record.

Before the station opens, Arm (or Start) times a law file on this run's own record, on any
station: it seeds a separate copy of the law and times one correction on the record's size,
controls, drives and segments, against the time budget every correction of the run has (a quarter
of the longer of the record and 4 s). A law file that is over its budget would miss every call
and stop the run after a few plays, so the arm is refused before anything opens, with the time
it took, the budget, and what to do: a shorter record, a smaller setup (fewer controls, drives or
limit channels), or a built-in law. Where the law's own deadline on each call (10 s) allows less
than the budget, the time is held to that. A correction over the budget is timed a second time and
the better of the two counts, so a busy moment on the computer does not refuse a law that keeps its
budget; a correction is stopped between segments once it is over. A law file that does not answer
its first drive or a correction (it faults, or is stopped at its deadline), or whose first drive
takes over its own budget (four times a correction's), is refused the same way, with the reason:
the run would miss that call too. The timing takes up to three of the law's calls, seconds on a
long record with many channels; the Arm button waits meanwhile, and the screen says the law file
is being timed. A law within its budget arms, and its time is on the run's timeline. Built-in laws
are not timed. The budget is the same as before; the run still holds every call to it.

## The Run Screen

The run bar holds the state, the elapsed time, the level, the step of the ladder and the plays. The run card
holds the verbs: Start, Proceed, Resolve the Hold, Iterate, Play Again and the level moves in the
manual mode, Stop and Abort. All that holds Start is listed before Start is pressed, each with what
to do about it: on the run card where there is more than one thing, and at the top of the setup's
summary. The level card holds the phase, the repeats, the identification's
verdict in a line, the ladder, and what stopped the run. The pages hold the controls against their
envelopes, each control's error by play, the drives against their ceilings, the limit channels
against their bounds, every play's readings in a table that sorts, the identified gains, the identification with the
prediction, and the law's reported values. The time plots show the last play as measured; the
service keeps the last eight plays' records (fewer when they are long), and the scope follows the
play in flight. **Control Error**, from **+ Plot**, draws how far each control was from its target on
the last play, in dB by third-octave band about a flat line: the four controls furthest out, or the
one picked. A play is judged over its record, so no bounds are drawn by frequency. Pass and miss differ by a mark and a word as well as by
color.

## What a Run Saves

Every run that arms leaves a run folder under the data folder, written by the control service
while the run goes. From the arm: the setup as accepted (the station, SIM or HARDWARE; on the
simulator the structure and its seed; the reference set's digest, its column assignment, rate,
segment, polarity and the conditioning applied; every control's gate; the envelope and limit
bounds; the drive ceilings and the velocity and displacement limits; the ladder and the repeats;
the law, its version, parameters and check; the identification's settings; the reachable-reference
switch), the channel table as it was used, and the law. Then:

| In the run folder | What it holds |
|---|---|
| `streams/` | Every input and every drive of every play |
| `results/reference` | Each control's and each monitor's reference record |
| `results/target` | The reference as conditioned and scaled |
| `results/identification_frf`, `results/identification_coherence`, `results/identification` | Every control's and limit channel's response to every drive, the coherences, the grid, the level, the condition number and the lines trusted |
| `results/prediction` | Each control's unreachable part on its trusted lines, its share on untrusted lines and the two together, and each drive's predicted peak and rms |
| `results/plays` | Every play: its level, each channel's readings, the global readings, the verdict and the rms of its drive at full level |
| `results/drives` | The passing drive of each level, and the last |
| `results/law_calls` | Each law call's diagnostics, and any model report |

The run's log holds the arm, the identification and any coherence hold, the prediction and its
hold with your answers, each play with its level, each law call, miss and fault, level changes and
your actions, overloads, alarms and trips naming a channel, the repeats, stop or abort, and how the
run ended and why. The run is labeled SIM or HARDWARE from the station it ran on. Once it has
ended it is added to the open project, and **Open in Analysis** shows it there, with each reference as a transient reference and the
identification as an FRF and a coherence; the time response comparison and the fatigue tools then
work on the finished run.

## Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, as in
[Random](random.md#alarms-and-aborts-by-level). Off covers every control's envelope during a play. A level
still has to pass.
The drive limits, each channel's own abort, overload and the aborts that find a lost control signal act
at every level.

## Honest Limits

- **The laws are young.** No MIMO TWR law has run on a shaker. Their stated limits come from
  synthetic setups and the laws' own test vectors, and the check every law file must pass before
  hardware has passed a law file only on the wire loopback.
- **The simulator's structures are models.** Coupling between shakers, a setup with more controls
  than drives, a nearly singular setup and a structure that softens with level are shown on the
  simulator's structures only; a real test article can do more, and less.
- **The hardware evidence is a wire loopback.** On an NI cDAQ with four outputs wired to four
  inputs, the bench rows (the record's alignment, the ladder, the ceilings, every guard, stop,
  abort, a dropped controller, the output's cover, a law file arming only once checked, and the
  run record's conversion) passed, and a four by four run from this screen identified, held for
  review, passed every level and opened in Analysis. Wires show the timing and the drive path, not a
  structure: nothing has yet been controlled through a shaker.
