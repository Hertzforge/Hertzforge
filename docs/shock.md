# Classical Shock

Classical shock fires one pulse at a time, of a standard shape such as a half-sine, at a set peak
and duration, and closes the loop between pulses: after each pulse is measured and judged, the
control law proposes the next drive and the controller checks it before it plays. The drive is in
volts throughout, held under a drive ceiling and an abort that the operator gives.

This guide is written for the test engineer running the test. It follows the order of a run: the
channels, the pulse, the standard, the schedule, identification, control and limits,
trains and the run's record, then the run itself. Classical shock shares its run bar,
channel table and control-law panel with Random and MIMO Random, so an engineer who has run one
will find the others familiar.

## What the Test Does

A run goes through these steps in order:

1. **Arm.** The station opens, adopts its sample rate and passes its gate. Nothing is driven. When
   a shaker is given, the pulse is checked against its ratings first; a pulse over them blocks the
   run until the operator arms past it in their own words.
2. **Identification.** Band-limited random at a level set against the pulse, its peak held under the
   drive ceiling. The controller estimates how the system answers (its frequency response and
   coherence) on the pulse's own grid, and marks the lines it trusts. A mean coherence under the
   floor, or trusted lines that cover too little of the reference, holds the run before any pulse.
3. **Review.** With the review hold on, the run waits with the identified system on screen. Nothing
   fires until the operator proceeds. The pre-run check is listed there too: how much of the
   pulse's energy lies on lines the identification trusts, and where the rest lies. The controller
   does not drive the other lines at all, so the pulse is missing that energy for the whole run. A warning does not hold the run on its own; it is in the log and the record
   either way.
4. **Seed.** The control law builds the first drive from the identified system. The controller
   predicts the full-level drive and its response; a drive predicted over the drive abort ends the
   run before anything fires.
5. **Pulses.** For each pulse: check the drive (its volts, its predicted peak and kinematics, at
   rest at both ends); bring the station up with the pulse loaded; wait out the time between
   pulses; start it; measure and judge it against the standard; let the law propose the next
   drive; check the law's drive; move the ladder.
6. **End.** The schedule completes, or the run stops, aborts, fails to converge, or the law gives
   no usable drive.

The law works at full level. Every drive it proposes is checked by the controller before it plays,
whichever law it is.

## Opening the Test

In Acquire & Control, choose **Classical Shock** from the test types. The screen has two steps,
**Setup** and **Run**. The run bar (the run's state, elapsed time,
level, the pulses fired and passed, who holds control, and Stop and Abort once a run is live)
stays in view on both. The setup's sections are tabs; the summary beside every section says what
the setup holds, what the control service worked out from it, and what is still missing, each a
click from its section.

**Proceed to Run** applies the setup (with any channel table edits first) and shows the run.
**Start** arms if needed, then runs identification. The setup is checked as it is edited: every
problem shows in the section it belongs to, and a setup with errors is never accepted.

## Channels

The station, the simulator or the hardware, is set for every test type in the Configure view,
opened from **Configure** at the upper right of Acquire & Control. The run controls on the
channel table's first enabled **control** row and drives its first enabled **drive** row; the
section names both. Any enabled input can be monitored (Limits) after each pulse. Only the control
row is predicted before one, so a monitor checked before each pulse is refused on any other row.

## The Pulse

- **Shape:** half-sine, haversine, terminal-peak or initial-peak sawtooth, trapezoid (with its rise
  and fall as shares of the duration) or rectangle.
- **Peak** in g and **duration** in ms, at full level.
- **Direction:** positive or negative. The standards ask for both directions; negative turns the
  reference over and the pulse is judged on the same terms.
- **Compensation.** A shaker cannot end a pulse still moving. Shoulders before and after the main
  pulse take the velocity and the displacement back to zero. Their shape is rectangular, rounded
  rectangular or half-sine, and their length a multiple of the duration, the same both sides or
  set apart. The usual choice is rectangular shoulders four times the duration.

Beside the pulse, the control service draws it at full level: the reference with its tolerance
band, its velocity and displacement, the velocity change, the peak-to-peak displacement, and how
far the shoulders reach into the standard's quiet window. Shoulders that leave the quiet window are
a warning, not an error: the test may run, and longer, lower shoulders bring it inside.

**Where the velocity tolerance goes.** The standard measures the velocity change from 0.4 durations
before the pulse to 0.1 after it, and that stretch takes in half a duration of shoulder, which pulls
the other way. With rectangular shoulders four times the duration, a perfect pulse so reads 6.25%
short, which leaves under 4 of the 10% of MIL-STD-810; longer shoulders take less.

**A terminal-peak sawtooth may not pass.** Its drop is instant, and the correction stops at the top
of the control band, so the samples at the drop stay off however many pulses are played: on the
simulator a 6 ms one stalled at an error of 7.5% and failed the amplitude check just after the drop.
Where the specification allows another shape, a haversine or a half-sine can be matched.

**Scale the Test Spec** runs the pulse higher or lower: by a multiplier on its peak g (2x is +6 dB),
or by dB. The peak stays as it was entered, so the original is kept in the setup; the run is of the
scaled pulse, its tolerance band moves with it, and the setup, the run screen and the report say what
was applied. The levels are from the scaled pulse. The drive limits, the acceleration ceiling and the
monitors do not scale. A scale over the original is marked and confirmed as a level above 0 dB is;
one under it is only stated.

## The Standard

- **Judged by** MIL-STD-810, Method 516 (amplitude within 15% of the peak around the reference,
  velocity change within 10%) or IEC 60068-2-27 (20% and 15%).
- **A failed pulse** aborts at full level only (below it, the run raises an alarm and the law
  corrects the next pulse), or at every level. A pulse that comes in low never aborts by itself;
  the limit on tries at one level ends a run that does not converge.
- **Overshoot abort:** a measured peak over the commanded peak by more than this share aborts at
  any level. Usual: twice the standard's amplitude tolerance.
- **Measurement:** the sample rate asked of the station (the run reports the rate it used), and each
  pulse's shock response spectrum (SRS), its band, bands per octave and an informational band about
  the reference's SRS. The SRS is shown on its own page; the run is judged on the pulse.

## Identification

The level, the length, the block length of the estimate, the band, the mean coherence it must reach,
and the review hold.

The level is the largest peak the control channel should reach while the system is identified, in dB
against the pulse's peak: at -20 dB a 20 g pulse is identified at 2 g peak. The run finds the drive
for it, from far below and up in one-second steps, so nothing about the system has to be known
first. The drive ceiling stands over every step: an article the ceiling cannot bring to the level
stops the run there, with the level it reached. A setup saved when the identification had a drive
in volts opens at the usual level, -20 dB.

The **System ID** page, a tab of its own under the plots, shows the identification as it plays: the
response from drive to control and its coherence over the time history and the spectrogram, two by
two, with the review under them. The window turns to the page as identification starts and as the run
holds for review, and back to the page it was on as the run waits for its first pulse. A tab picked
in between stays until the next of those moments.

With the review hold on, the run waits after identification; **Proceed** in the run bar goes on. The
pre-run checks there say the volts the largest pulse of the schedule needs, against the drive ceiling and the drive abort: over the abort, the run would stop
before its first pulse. The pulse a new setup opens with is 2 g for 11 ms, which the simulator plays
at about 4.2 V; 20 g for 11 ms needs 42 V of it, and no drive is over 10 V.

**What the review says.** When the identification is done the run reads every input, not only the
control, and predicts the test at the highest level the schedule reaches: the drive in V peak
against its ceiling and abort, and each channel's peak, its signal to noise, and a mark with a word
and a symbol. The controls and the channels with a limit are listed first, problems on top, then
every channel. Each channel with a limit says whether the limit will be active: "Limit will be
active: it holds the drive down, by up to 3.1 dB", or "Limit will not be active: 6.0 dB under it at
the nearest". A channel that did not answer the drive is marked dead: check its gauge and cable. The
prediction takes the article to respond in proportion to the drive, and changes nothing in the run.
The run log keeps it.

The block sets the line spacing, the sample rate over the block length, and the default is 8192
points: 6.25 Hz at 51.2 kHz. The shoulders that compensate a pulse last several times as long as
the pulse, so much of its energy is in the lowest lines, and lines too far apart read the system's
gain there low. At 2048 points (25 Hz lines) an 11 ms half-sine on the simulator stayed about 20%
short in velocity change and did not converge; at 8192 every pulse passed, the velocity change 8%
short against a 10% tolerance.

The block does not follow the sample rate. The default 4 s holds 25 blocks of 8192 points at
51.2 kHz, 12.5 at 25.6 kHz and 6.25 at 12.8 kHz, and fewer blocks make a noisier estimate: at a
lower rate choose a shorter block or a longer identification. The blocks overlap by half, so 25
blocks are 49 averages; under 10 averages the setup warns, with the length that would give 10. At the
defaults that is a rate of 11 kHz and under. An identification shorter than two blocks is refused,
which at the defaults is any rate under 4096 Hz.

The block also bounds the record (see the margins under The Schedule), and the record bounds how close together
pulses can be. At the defaults and 51.2 kHz the record is 16384 samples, 0.32 s, for a 3, 11 or
20 ms pulse; at 2048 points it was 0.08 s for 3 ms and 0.16 s for 11 ms. The next pulse cannot
start until the last one's record has played. A shorter spacing is accepted, and the pulses then
go out as fast as the record allows. The setup warns of it at the train's spacing, the burst's
rate or the time between pulses, with the record's length and the least spacing the pulses will be
played at, and the run log says the same of a train. On hardware that spacing also holds the four
blocks of zeros played behind each record (0.08 s at 51.2 kHz). On the simulator a train of 3 ms pulses set 0.2 s apart went out 0.34
to 0.35 s apart at 8192 points and 0.20 to 0.21 s apart at 2048. For a train or a gunfire burst
faster than about three pulses a second, choose a shorter block, and read each pulse's start time
in the run folder.

**A long pulse needs a lower band and longer blocks, together.** Its slow content sits under the
default 5 Hz edge, and nothing under the edge is corrected. On the simulator a 2 g, 20 ms half-sine
did not converge from 5 Hz at 8192 points (velocity change 16% short) or at 16384 (21% short:
closer lines only leave more of them out). From 2 Hz at 32768 points, in both the identification
and the control band, it passed every level, 7% short. The setup works this out before the run: a
pulse its band cannot hold is warned of, with the settings that would.

**Not from a stored model.** A Classical Shock test identifies at every start. A stored model
([article-model.md](article-model.md)) is offered in Random, Mixed Mode, TWR and MIMO Random, and not
here.

## The Schedule

- **Automatic** fires the schedule by itself, level by level. **Manual** waits for **Fire**; the
  operator steps the level, goes to a level of the table, and fires trains and bursts. The mode is
  fixed for the run.
- **Levels:** from the first level to full level, the last, each with its pulses. A new setup starts
  with -12, -9, -6, -3 and 0 dB, or the list set as **Default Levels** in Configure. 0 dB is the test
  spec. A level may go above it, up to +12: it is striped and named "Above Test Spec", and the
  schedule says what it comes to and asks whether a minus sign is missing. Arm then asks once for a
  confirmation, which the run's log keeps, and the report says that the run was set to go above its
  test spec and when it did. The drive ceiling and every abort work as at any other level.
- **Time between pulses:** a control law call gets its share of it, which must come to at least 10 ms;
  less is refused, since every call would miss.
- **When a level is done:** on passing pulses (the usual choice: the law keeps correcting until a
  level's pulses pass, and too many tries at one level end the run as not converged), or after its
  pulses, passed or not.
- **Time between pulses:** at least the largest of the cooling, settling and computing times,
  from the moment the station starts one pulse to the moment it starts the next. It also sets the
  control law's time budget, a share of it.

Each pulse's record holds the compensated pulse with a quiet margin on either side: the standard's
quiet surround or half a period of the control band's low edge, whichever is longer (50 ms at a
10 Hz edge). Below the shaker's suspension the drive needs slow content to make the compensation,
and it runs into the margins; the controller brings the drive to rest over the outer half of each
margin, and a margin shorter than that slow content cut it off in a few milliseconds and rang the
shaker ahead of the pulse.

The margins never make the record longer than twice the identification's block size, and never
go under the quiet surround. A longer record has lines between DC and the identification's first
line that no identification line vouches for; the law holds them, and whatever slow content of the
pulse falls on them stays uncorrected. On a 51.2 kHz station identified in 2048-sample blocks, a
6 ms haversine's velocity change stayed 10% short for that reason. The default block of 8192
points gives a 5 Hz band edge its full margin at 51.2 kHz for pulses up to about 13 ms with the
default shoulders. For a longer pulse or a higher rate the margin is shorter; a longer block
(`identification.nfft`) lengthens it.

Each pulse goes out with four blocks of silence behind it (one output buffer plus one block on the
NI chassis); the measured record does not include them. Without that silence, the second pulse of
a run on the NI chassis stopped on an output underflow before its record was through. The cause
inside the driver is not known; the silence is what was shown on the bench to let every pulse of a
train play in full.

## Trains and Gunfire

On the manual ladder, a **train** fires a count of pulses at the present level, at least the time
between pulses apart (its first pulse too, from the pulse before it), and a **gunfire burst** fires
rounds at a rate. Pulses set closer together than one record go out later than asked (see
Identification). Each fires the drive in force,
with no law call inside it, and every pulse is judged.

## Control

The **control law** panel lists the laws of the classical world from the control service: the
built-in law first, then imported law files. It shows the chosen law's author, file hash, check
record and whether it may drive hardware, and its parameters, drawn from the law's own manifest.
**Import Law** reads a law file by its full path on the computer that runs the test. An imported law
runs on the simulator at once; it drives hardware only once its check has passed. The law and its
parameters are fixed for the run.

**What the correction trusts:** its band, the coherence floor (a line is corrected only where
identification measured it well), the inverse floor, the reference floor, and the share of the
reference's energy the trusted lines must cover.

**Guards** the controller holds every law to: the time budget of a call and the misses in a row that
stop the run (a miss fires the drive in force again), the run's pulse cap, the caps on the drive's
peak and on any line's rise from one pulse to the next at full level, the first drive's bound, and
the pulses in a row with a growing error that end the run.

## Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, as in
[Random](random.md#alarms-and-aborts-by-level). Off covers the pulse's tolerance and overshoot
aborts. A pulse outside its tolerance still does not pass.
The drive limits, each channel's own abort, overload and the aborts that find a lost control signal act
at every level.

## Limits

- **Drive ceiling** and **drive abort**, in volts peak at the amplifier's input. There is no default
  for either; give the values for your amplifier. A drive over the ceiling is scaled down to it,
  and the run says so. A drive predicted over the abort is never played: the run aborts first.
- **Peak acceleration ceiling:** a predicted response peak over it scales the pulse down before it
  fires.
- **Monitored channels:** a peak ceiling on any enabled input, measured after each pulse, or on the
  control row, predicted before each pulse. A predicted peak over the ceiling scales that pulse down
  to it; a measured one scales the next. Only the control row is predicted, so a monitor checked
  before each pulse is refused on any other row.
- **A pulse a limit holds under its level** (the drive ceiling, the peak acceleration ceiling or a
  monitor) is judged at the level it fired, but it never counts as a pass of its level: the
  schedule moves on only on pulses that fired at their level.
- **Shaker and moving mass:** the shaker record, the moving masses and the residual velocity and
  displacement the pulse may leave. Checked at arm; the shaker's ratings are also the run's
  kinematic aborts. Without them, feasibility is not evaluated and the run says so.

## The Run Record

Every run is recorded in a run folder from the moment it arms, as a Random run is
(`docs/run-folder.md`, "What a Classical Shock Run Saves"). The **Run Record** section takes the
test's title, the operator, the test article, the specification document and clause, and notes, and whether the
folder keeps the time histories: every enabled input and the drive, a shot for identification and
one for each pulse. Fields kept with the run (a run number, a serial number) are listed there too. With them off, the setup, the table, the log and every pulse's results are
still kept. A run whose folder cannot be written does not arm, and says which folder and why.
Once armed, the Run card names the folder; when recording has a problem the card says so and the
run goes on. A finished run is added to the open project, and its end line offers **Open in Analysis**,
which shows its data in Analysis (each pulse's time history and SRS, the reference SRS and its
band, the identification), and **Copy Folder Path**. The run has no capture of its own:
the run folder is the one record.

## The Run

The run bar carries the verbs that apply now: **Apply Setup**, **Arm**, **Start**, **Proceed** at the
review hold, **New Run** once a run has ended, and **Stop** and **Abort**, which any connected screen
may use. **Stop** lets the pulse in flight finish and fires nothing more; **Abort** takes the drive
down at once. On the manual ladder the bar adds **Fire**, a 1 dB step down and up, **Go to level**,
**Train** and **Burst**. A verb that cannot run says why when it is focused or hovered: "The next
pulse may fire in 0.6 s", "A pulse is playing", "At the last level of the table".

The level card beside the pages says what the run is doing in plain words ("Pulse 3 of 7 at
-6.0 dB", "Next pulse in 0.6 s", "Holding for review"), how the last pulse went ("Pulse 2 was 25%
low; correcting", "Pulse 4 passed, 1.9% error"), its commanded and measured peak, error, velocity
change and drive, its three verdicts (envelope, velocity change, substitution), and the predicted
full-level drive against the ceiling and the abort. When the run ends, the card says how, and for
a protection what tripped and on which pulse; a trip found on the prediction says that nothing was
driven for it.

The pages, each drawn from the control service's views:

- **Pulse:** the reference at the level fired with its tolerance band, the measured pulse and the
  drive played.
- **SRS:** the measured pulse's SRS against the reference's, with the informational band.
- **Kinematics:** velocity and displacement, measured and reference.
- **Pulses:** every pulse fired: where it came from, its level, drive, peak, error, velocity change,
  verdicts, result, SRS bands and the law call that made its drive. Pick pulses here (up to six) to
  lay them over the Pulse and SRS pages.
- **Law:** the control law's reported values on its last call, and the run in numbers.
- **System ID:** the identification as it plays, and its review (Identification, above).

Pages can be added, renamed and removed, and a page opens in a window of its own for another
monitor; every window keeps Stop and Abort, and Cmd or Ctrl and period aborts from any of them.

When nobody holds control, firing pauses at once. A screen that takes control within the timeout
resumes the run; otherwise it ends with a safe stop.

## How a Run Ends

| Outcome | Meaning |
|---|---|
| Completed | The schedule finished. If a limit held a full-level pulse under full level, the end says so and the record does not count the test as run at full level throughout. If any full-level pulse failed the tolerance (a schedule set to advance after its pulses finishes whatever they measured), the end says how many passed, and when none did, that the test was not met |
| Stopped on command | Stop: the pulse in flight finished, nothing more fired |
| Aborted on command | Abort |
| Stopped: nobody held control | No screen held control for the timeout, or the service shut down |
| Aborted by a protection | Tolerance, overshoot, kinematics, drive, peak acceleration, a monitor, or a growing error |
| Aborted: an input overload | A sample of any input reached 98 % of its channel's range, while identifying or on a pulse. What it read is not the response, so nothing more fires on it; the end names the channel, its reading and its range. Raise the range or lower the level |
| Stopped: the pulse did not converge | Too many pulses at one level without a pass, or the run's pulse cap. When the control channel's noise before the pulse alone leaves that level's tolerance band, the end says so and what to change |
| Stopped at identification | The coherence, or the trusted lines' share of the reference, was too low. The identified system stays on screen, and the end names the lines it could not trust and what to change |
| Stopped: no usable drive from the control law | The law missed too many calls in a row, or its first drive was refused |
