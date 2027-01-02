# SRS Shock

SRS shock fires a pulse built to meet a target shock response spectrum (SRS), one pulse at a time,
and closes the loop between pulses: after each pulse is measured and its SRS judged band by band,
the control law proposes a gain for each component of the pulse, and the controller caps the gains,
builds the next drive from them and checks it before it plays. The drive is in volts throughout,
held under a drive ceiling and an abort that the operator gives.

This guide is written for the test engineer running the test. It follows the order of a run: the
channels, the target, the synthesis, the envelope, the schedule, identification,
control, limits and limit channels, then the run itself. SRS shock shares its run bar,
channel table, control-law panel and manual ladder with classical shock, so an engineer who
has run one will find the other familiar.

## What the Test Does

A run goes through these steps in order:

1. **Synthesis.** Before any station, the control service fits a table of components (odd
   half-cycle wavelets, or damped sines) to the target on the band grid. This is a computation,
   never a measurement: it says what pulse the test starts from.
2. **Arm.** The station opens, adopts its sample rate and passes its gate. Nothing is driven. When
   a shaker is given, the synthesized pulse is checked against its ratings first; a pulse over them
   blocks the run until the operator arms past it in their own words.
3. **Identification.** A quiet burst at a level under the test. Short plays from far below find the
   drive that brings the control's response to it, never past the drive ceiling. The controller then estimates
   how the control channel answers at each component (and every limit channel whose gain was not
   supplied). A mean coherence under the hold stops the run before any pulse.
4. **Review.** With the review hold on, the run waits with the identified gain on screen. Nothing
   fires until the operator proceeds. The pre-run check is listed there too: the SRS bands whose center lies
   outside the identification's lines or where its coherence is under the value the
   identification's mean coherence must reach for the run to go on, so that the first pulse's
   drive there starts from a gain nobody measured. A warning does not hold the run on its
   own; it is in the log and the record either way.
5. **Seed.** The control law gives the first gains from the identified gain. With limit channels,
   the controller then plans a notch at full level, or at the schedule's highest level above it, where a limit channel's prediction would pass
   its bound. A full-level drive predicted over the drive abort ends the run before anything fires.
6. **Pulses.** For each pulse: build the drive from the table at the level and check it (its
   volts, its predicted peak and kinematics); bring the station up with the pulse loaded; wait out
   the time between pulses; start it; measure its SRS and judge every band against the envelope at
   the level fired; let the law propose new gains; cap them; move the ladder.
7. **End.** The schedule completes, or the run stops, aborts, fails to converge, or the law gives
   no usable gains.

The controller holds every law to the same checks, whichever law it is.

## Opening the Test

In Acquire & Control, choose **SRS** from the test types. The screen has two steps, **Setup** and
**Run**. The run bar (the run's state, elapsed time, level, the pulses
fired and passed, who holds control, and Stop and Abort once a run is live) stays in view on both.
The setup's sections are tabs; the summary beside every section says what the setup holds, what
the control service worked out from it, and what is still missing, each a click from its section.

**Proceed to Run** applies the setup (with any channel table edits first) and shows the run.
**Start** arms if needed, then runs identification. The setup is checked as it is edited: every
problem shows in the section it belongs to, and a setup with errors is never accepted.

## Channels

The station, the simulator or the hardware, is set for every test type in the Configure view,
opened from **Configure** at the upper right of Acquire & Control. The run controls on the
channel table's first enabled **control** row and drives its first enabled **drive** row; the
section names both. Other enabled inputs can be monitored (Limits) or held under a bound (Limit
Channels).

## The Target

- **Title:** the run's name.
- **Target:** breakpoints (frequency in Hz and SRS in g, frequency rising, joined by straight lines
  on log-log axes), or one level for every band. **Read Target** reads a breakpoint table from a
  file on the computer that runs the test: two columns, frequency and SRS, separated by tabs,
  commas or spaces, with a header row and comment lines allowed. The control service reads the file
  and says what it found; a row it cannot read is named, and the setup keeps its target.
- **Band grid:** from the first band's center to the first center at or above the top, below half
  the sample rate, in whole, 1/3, 1/6 or 1/12 octaves, and the quality factor every SRS of the test
  is computed at (usually 10). Because the last band sits at or just above the top, the target's
  breakpoints run to that band or past it. The lowest band sets the pulse's length (a wavelet
  lasts several of its cycles), so a grid starting far under a hertz is refused at once, as a record
  longer than the controller timeout.

**Scale the Test Spec** runs the whole target higher or lower: by a multiplier on its peak g (2x is
+6 dB), or by dB. The target stays as it was entered, so the original is kept in the setup; the run is
of the scaled target, its alarm and abort bands move with it, a component table you supply is scaled
with it, and so are the limit channels' bounds; the setup, the run screen and the report say what was
applied. The levels are from the scaled target. The drive limits and the monitors do not scale. A scale over
the original is marked and confirmed as a level above 0 dB is; one under it is only stated.

Beside the target, the control service draws it on its grid with the alarm and abort bands, and the
offline synthesis against it.

## The Synthesis

- **Engine:** wavelets (odd half-cycle wavelets, at rest at both ends by construction) or damped
  sines (with the terms that bring the pulse to rest).
- **Components:** one per band (the service places one at each band's center), or a table: typed
  here, or read from a file by **Read Table** (the engine's columns named in a header row). A row
  at or over half the sample rate, or of 0 g, is refused: the fit only scales components, so a 0 g
  one never comes up.
- **Offline fit:** at most so many passes, done when every band is within a tolerance, each pass
  moving a component at most so far. This does not set the run's control law; the law refines from
  where the fit ends. A fit that does not reach the tolerance is a warning that says how many bands
  are out and the worst of them: the test may run, and may stop without converging. A spectrum with
  a step in it (two levels at nearly one frequency) is the usual cause, since no pulse has such a
  spectrum.
- **Components, when no table is given:** one wavelet a band, of 5 half cycles at a third of an
  octave and more on a finer grid (9 at a sixth, 13 at a twelfth), so that a wavelet is no wider
  than its band.
- **Recording each pulse:** the sample rate asked of the station (the run reports the rate it
  used), the ring-out measured after each pulse's drive ends, and whether each pulse's
  pseudo-velocity SRS is computed too.

Beside it, the control service draws the synthesized pulse at full level with its velocity and
displacement, and says what the fit reached: its components and passes, the worst band, the pulse's
length, peak, peak velocity, peak-to-peak displacement and what it leaves at its end.

The fit here is held to the SRS alone and not to a duration. The Python package's own synthesis
(`hertzforge.core.shock_synthesis.synthesize`, a separate computation that no test drives from) can
hold both, for a pulse made from measured shocks:

- **`duration`:** the effective duration TE to hold, in seconds: the time the pulse spends from its
  first to its last passing of a third of its peak. The wavelets are spread in time, highest
  frequency first, the same time for every octave. Off by default: every wavelet is then centered on
  one instant, and the pulse is much shorter than a shock that rings.
- **`duration_range`:** the TE allowed, as shares of it: 0.8 to 1.2.

A pulse spread this way has a lower peak acceleration for the same SRS and can have a higher peak
velocity, so read all of its demands against the shaker. When no spread meets the SRS and the
duration together, the closest pulse is returned and says which it misses and by how much; check
`met` before using it.

## The Envelope

Every band of a pulse's SRS is judged against the target at the level fired. **Alarm** and
**Abort** each give how far under and how far over the target a band may be, in dB: a band outside
the alarm band alarms and the pulse does not pass; a band outside the abort band aborts the run.
The usual envelope alarms at 3 dB each side and aborts at 9 dB under or 6 dB over. **A pair for each
band** gives every band of the grid its own alarm and abort, starting from the pairs above; it is
offered once the control service has given the grid. If the grid changes, **Fit to the Grid** keeps
the bands the table has and fills the rest.

## Identification

- **Burst:** the synthesized pulse (its energy goes where the test drives) or a short broadband
  pulse, played at least 8 times and each read whole with the ring after it.
- **Level under full:** how far under the full-level synthesis the burst brings the control's
  response, peak against peak, in dB. The drive for it is found before the identification: the
  burst is played a few times over, first at a hundredth of its cap, and stepped up on the response
  each step reads until it is within 1 dB of the level. Each step is in the log with its volts and
  its reading, and is a shot of its own in the record. An article the drive ceiling cannot bring to
  the level stops the run at identification, with the figures.
- **Burst peak at most:** your own cap in volts peak, under the drive ceiling. Usual: the drive
  ceiling. Where the level needs more than your cap, the burst is played at the cap and the log
  says so.
- **Block length** of the estimate, and the **gain floor**: the identified gain is floored at this
  share of its peak before the law divides by it, so a band the system barely answers is not driven
  hard. A line the burst left without drive, with a coherence under 0.5, says nothing of the
  article: the seed and its floor take the gain there from the nearest coherent lines. The lines are the sample rate over the block apart, and the lowest band needs lines closer
  than itself: 1024 points at 51.2 kHz is a line every 50 Hz, enough from 100 Hz up. Setup from a
  specification sets a block that reaches its lowest band, up to 8192 points.
- **Coherence it must reach:** the mean over the band. Under it the run holds before any pulse.
- **Hold for review:** the run waits after identification; **Proceed** in the run bar goes on. The pre-run checks say
  the volts the largest pulse of the schedule needs, against the drive ceiling and the drive abort:
  over the abort, the run would stop before its first pulse.

The **System ID** page, a tab of its own under the plots, shows the identification as it plays: the
gain from drive to control and its coherence over the time history and the spectrogram, two by two,
with the review under them. The window turns to the page as identification starts and as the run
holds for review, and back to the page it was on as the run waits for its first pulse. A tab picked
in between stays until the next of those moments.

**What the review says.** When the identification is done the run reads every input, not only the
control, and predicts the test at the highest level the schedule reaches: the drive in V peak
against its ceiling and abort, and each channel's peak, its signal to noise, and a mark with a word
and a symbol. The controls and the channels with a limit are listed first, problems on top, then
every channel. Each channel with a limit says whether the limit will be active: "Limit will be
active from 200 to 400 Hz: it holds the drive down on 4 bands, by up to 3.1 dB", or "Limit will not
be active: 6.0 dB under it at the nearest, 317 Hz". A channel that did not answer the burst is
marked dead: check its gauge and cable. The prediction takes the article to respond in proportion
to the drive, and changes nothing in the run. The run log keeps it.

**Not from a stored model.** An SRS test identifies at every start. A stored model
([article-model.md](article-model.md)) is offered in Random, Mixed Mode, TWR and MIMO Random, and not
here.

## The Schedule

- **Automatic** fires the schedule by itself, level by level. **Manual** waits for **Fire**; the
  operator steps the level 1 dB at a time or goes to a level of the table. The mode is fixed for the
  run. There are no trains or bursts in SRS shock.
- **Levels:** from the first level to full level, the last, each with its pulses. A new setup starts
  with -12, -9, -6, -3 and 0 dB, or the list set as **Default Levels** in Configure. 0 dB is the test
  spec. A level may go above it, up to +12: it is striped and named "Above Test Spec", and the
  schedule says what it comes to and asks whether a minus sign is missing. Arm then asks once for a
  confirmation, which the run's log keeps, and the report says that the run was set to go above its
  test spec and when it did. The drive ceiling and every abort work as at any other level.
- **When a level is done:** on passing pulses (the usual choice: a pulse passes when every band is
  inside the alarm band, but for a band a limit channel holds down reading low; the law keeps
  correcting until a level's pulses pass, and too many tries at one level end the run as not
  converged), or after its pulses, passed or not.
- **Time between pulses:** at least the largest of the cooling, settling and computing times,
  from the moment the station starts one pulse to the moment it starts the next. It also sets the
  control law's time budget, a share of it.

## Control

The **control law** panel lists the laws of the SRS world from the control service: the built-in law
first, then imported law files. It shows the chosen law's author, file hash, check record and
whether it may drive hardware, and its parameters, drawn from the law's own manifest. **Import
Law** reads a law file by its full path on the computer that runs the test. An imported law runs on
the simulator at once; it drives hardware only once its check has passed. The law and its
parameters are fixed for the run.

**Guards** the controller holds every law to: the time budget of a call and the misses in a row that
stop the run (after a miss the gains in force are kept for the next pulse), the run's pulse cap, and
the most any component's gain may rise from one pulse to the next. A law gives one gain for each
component, a number above zero; anything else is a miss.

## Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, as in
[Random](random.md#alarms-and-aborts-by-level). Off covers the SRS against its alarm and abort bands. A pulse
outside its tolerance still does not pass.
The drive limits, each channel's own abort, overload and the aborts that find a lost control signal act
at every level.

## Limits

- **Drive ceiling** and **drive abort**, in volts peak at the amplifier's input. There is no default
  for either; give the values for your amplifier. A drive over the ceiling is scaled down to it, and
  the run says so. A drive predicted over the abort is never played: the run aborts first.
- **Peak acceleration ceiling:** a predicted response peak over it scales the pulse down before it
  fires. **Abort at, times a ceiling:** a predicted peak, or a monitored peak, at this many times its
  ceiling aborts instead of scaling.
- **Kinematic ceilings:** peak acceleration, peak velocity and peak-to-peak displacement. A pulse
  predicted past one never fires; a measured pulse past one aborts the run.
- **Monitored channels:** any enabled input, the control row included, with a peak ceiling,
  checked after each pulse or predicted before it.
- **Shaker and moving mass:** the shaker record, the moving masses and the residual velocity and
  displacement the synthesis may leave. Checked at arm. Without them, feasibility is not evaluated
  and the run says so.

## Limit Channels

A limit channel is an input whose response must stay under a bound whatever the control channel
asks for: a fixture's resonance, a sensitive part of the article.

- **Headroom:** how far under its bound each prediction must stay.
- For each channel, its **bound** on its SRS (one level, or one per band of the grid, a band left
  without a bound when it has none), and the **gain from the drive** to it: supplied as a table of
  frequency and g per volt, or measured by identification.

At the seed the controller plans a notch: where a limit channel's prediction at that level (full level, or the schedule's highest above it) would
pass its bound, the drive is notched there, and the control SRS sits under the target in those
bands by what the notch takes. Before each pulse it caps every component by what the predictions
leave; a falling gain always wins. A band the notch cut, or one within half an octave of it, that
reads under the target is held there on purpose: it still alarms, but it does not stop a pulse
passing. A band over the target, or outside the abort band, still does. Once planned, the notch shows here and on the run: how many bands
it notched and the worst prediction before and after.

## The Run Record

Fields kept with the run (a run number, an operator) are listed here. Every run is recorded in a
run folder from the moment it arms, as a Random run is (`docs/run-folder.md`, "What an SRS Run
Saves"). The **Run Record** panel takes the operator, the test article, the specification document
and clause, and notes, and whether the folder keeps the time histories: every enabled input and the
drive, a shot for identification and one for each pulse. With them off, the setup, the table, the
log, the target with its envelope, the synthesis, the identification and every pulse's results are
still kept. A run whose folder cannot be written does not arm, and says which folder and why. Once
armed, the run card names the folder; when recording has a problem the card says so and the run
goes on. A finished run is added to the open project, and its end line offers **Open in Analysis**,
which shows its data in Analysis (each pulse's time history and SRS, the target and its alarm and
abort bands, the identification), and **Copy Folder Path**. The run has no capture of its own:
the run folder is the one record.

## The Run

The run bar carries the verbs that apply now: **Apply Setup**, **Arm**, **Start**, **Proceed** at the
review hold, **New Run** once a run has ended, and **Stop** and **Abort**, which any connected screen
may use. **Stop** lets the pulse in flight finish and fires nothing more; **Abort** takes the drive
down at once. On the manual ladder the bar adds **Fire**, a 1 dB step down and up, and **Go to
level**. A verb that cannot run says why when it is focused or hovered: "The next pulse may fire in
0.6 s", "A pulse is playing", "At the last level of the table".

The level card beside the pages says what the run is doing in plain words ("Pulse 3 of 7 at
-6.0 dB", "Next pulse in 0.6 s", "Holding for review"), how the last pulse went ("Pulse 2 passed:
every band within the alarm band", "Pulse 1: 4 bands outside the alarm band; correcting"), its
worst band ("Worst band 630 Hz, 1.2 dB low"), the level and drive it played, the bands outside the
alarm and the abort band, its peak and displacement, and what the limit channels held back. It
also shows the identification (the burst's peak against its cap, the coherence against the hold),
the predicted full-level drive against the ceiling and the abort, and the notch. When the run ends,
the card says how, and for a protection what tripped and on which pulse; a trip found on the
prediction says that nothing was driven for it.

The pages, each drawn from the control service's views:

- **SRS:** the measured pulse's SRS against the target at the level fired, with the alarm and abort
  bands. **Control Error**, in **+ Plot** beside **SRS**, draws the same in dB from the target: flat
  at 0, with the alarm and abort lines about it. On the bands a limit channel's notch cut, the
  channel's predicted SRS against the limit it is held to (its bound less the headroom) is drawn in
  the control's place, dash-dot-dot, and the stretch is shaded and labeled **Ch 3 Limit Active**. The SRS plot
  still shows the control under its target there.
- **Pulse:** the measured pulse and the drive played.
- **Kinematics:** velocity and displacement of the measured pulse.
- **System ID:** the identification as it plays, and its review (Identification, above).
- **Limit Channels:** each limit channel's predicted SRS for the last drive against its bound and
  the bound less the headroom, and its gain, measured or supplied.
- **Components:** each component's drive amplitude in the table in force, and the gains the law
  last returned.
- **Pulses:** every pulse fired: its level, drive, worst band and its error, the bands outside the
  alarm and abort bands, the result, its peak, what the limit channels held back, and the law call
  that gave its gains. Pick pulses here (up to six) to lay them over the SRS and Pulse pages.
- **Law:** the control law's reported values on its last call, and the run in numbers.

Pages can be added, renamed and removed, and a page opens in a window of its own for another
monitor; every window keeps Stop and Abort, and Cmd or Ctrl and period aborts from any of them.

When nobody holds control, firing pauses at once. A screen that takes control within the timeout
resumes the run; otherwise it ends with a safe stop.

## How a Run Ends

| Outcome | Meaning |
|---|---|
| Completed | The schedule finished. If a limit held a full-level pulse under full level, the end says so and the record does not count the test as run at full level throughout |
| Stopped on command | Stop: the pulse in flight finished, nothing more fired |
| Aborted on command | Abort |
| Stopped: nobody held control | No screen held control for the timeout, or the service shut down |
| Aborted by a protection | A band outside the abort envelope, kinematics, drive, peak acceleration, or a monitor |
| Aborted: an input overload | A sample of any input reached 98 % of its channel's range, while identifying or on a pulse. What it read is not the response, so nothing more fires on it; the end names the channel, its reading and its range. Raise the range or lower the level |
| Stopped: the spectrum did not converge | Too many pulses at one level without a pass, or the run's pulse cap |
| Stopped at identification | The coherence was too low, or the drive ceiling could not bring the response to the identification's level |
| Stopped: no usable gains from the control law | The law missed too many calls in a row, or its first gains were not usable |
