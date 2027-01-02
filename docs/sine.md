# Sine

A Sine test drives one tone and closes the loop on its amplitude every control tick: the tone sweeps
across a band at a rate, holds one frequency, or steps across a band, while the control law decides
how much drive the tone needs for the control point to read the profile at the present frequency
and level. The frequency, the sweep and its direction, the tone's phase, the level schedule and every
abort are the controller's, never the law's. The drive is in volts peak throughout, held under a
drive ceiling and an abort that the operator gives.

This guide is written for the test engineer running the test. It follows the order of a run: the
channels, the profile, the test, the schedule and identification, control, limits and
the run's record, then the run itself. Sine shares its run bar, channel table and control-law
panel with the other test types, and its level and ladder controls with Random.

## What the Test Does

A run goes through these steps in order:

1. **Arm.** The station opens, adopts its sample rate, converts the control tick to whole samples at
   that rate and passes its gate. Nothing is driven. When a shaker is given, the profile is checked
   against its ratings first; a profile over them blocks the run until the operator arms past it in
   their own words.
2. **Identification.** A noise burst at a level set against the test, 20 dB under it as a rule. The
   controller finds the drive for that level first, in short noise steps from far under any drive
   the test would use, each started and ended at rest with the output stopped between them. Then
   the burst plays at that drive, and the controller measures how each control channel answers
   across the band, how well (the coherence), and the delay between the drive and the response. No
   step and no burst passes the drive ceiling; when the ceiling is too low for the level, the run
   ends there and says so. A band coherence under the one asked for holds the run before anything is
   driven at test level.
3. **Review.** With the review hold on, the run waits with the identified gain, its coherence and the
   Identification Review (below) on screen. Nothing drives until the operator proceeds. The pre-run checks are listed there too: each
   place the test moves the target by more than 1 dB in one step (a break in the profile's table),
   with where the identified gain predicts the response lands after the controller scales the drive
   for the jump, and the full-level drive the identification predicts against the drive ceiling. A
   warning does not hold the run on its own; it is in the log and the record either way.
4. **Engage.** The control law is built from the identification, and the tone starts at the first
   level of the schedule. Its first drive is at most the identification's prediction there plus
   6 dB, and never over the drive ceiling. Where the identification is not trusted at the start
   frequency, the first drive comes from the nearest frequency it is trusted at, within a sixth of
   an octave, or is a small fixed figure; the log says which. The abort bands are then not judged
   until the level has had time to settle, the delay between drive and response included. The
   drive ceiling, the drive abort and the watchdog on the raw input are on from the first sample.
5. **Each tick.** The controller reads every input at the tone's frequency, combines the control
   channels, holds the limit channels under their bounds, and asks the law for one amplitude. It then
   limits how far that amplitude may move in a tick and in a second, keeps it under the notch and the
   drive ceiling, and judges the control point against the profile's alarm and abort bands at the
   present frequency.
6. **End.** The level schedule is done (its sweeps, a dwell's seconds or the last step) and the
   drive ramps down; or the run is stopped, aborted, held at identification, or the
   law gives no usable drive.

The controller holds every law to the same checks, whichever law it is.

## Opening the Test

In Acquire & Control, choose **Sine** from the test types. The screen has two steps, **Setup** and
**Run**. The run bar (the run's state, elapsed time, level, the
frequency, the sweep under way, who holds control, and Stop and Abort once a run is live) stays in
view on both. The setup's sections are tabs; the summary beside every section says what the setup
holds, what the control service worked out from it, and what is still missing, each a click from
its section.

**Proceed to Run** applies the setup (with any channel table edits first) and shows the run.
**Start** arms if needed, then runs identification. The setup is checked as it is edited: every
problem shows in the section it belongs to, and a setup with errors is never accepted.

## Channels

The station, the simulator or the hardware, is set for every test type in the Configure view,
opened from **Configure** at the upper right of Acquire & Control. The run controls on the
channel table's enabled **control** rows (combined as set under Control) and drives on its first
enabled **drive** row. Other enabled inputs can be watched on the Responses page or held under a
bound as limit channels.

## The Profile

- **Title:** the run's name. **Profile name** is optional.
- **Rows:** each a frequency and a value in its own unit: acceleration in g peak, velocity in in/s
  peak, or displacement in in peak to peak. A row holds from its frequency to the next row's.
  Neighbors of one unit are joined on log-log axes; where the unit changes, the left row's value
  holds up to the next row, and a jump of more than 0.5 dB there is a warning. The rows must cover
  the test's band.
- **Bands:** how far below and above the profile the control point may read, in dB: past the alarm
  band the run warns, past the abort band it stops. The usual bands alarm at 1.5 dB and abort at
  3 dB either side. A row with bands of its own uses them from that row to the next.
- **Paste or read rows:** rows pasted as text, or read from a file by its full path on the computer
  that runs the test. A header row names the frequency column and the unit columns (for example
  `freq_hz, disp_pp_in, accel_g`), with one value given in each row; tabs, commas, semicolons or
  spaces separate them, and `#` starts a comment. The control service reads the rows and says what
  it found; a row it cannot read is named, and the table keeps what it had. The rows replace the
  table; the bands stay.

- **Scale the Test Spec:** runs the whole profile higher or lower, by a multiplier on the peak g (2x
  is +6 dB) or by dB. The rows stay as they were entered, so the original is kept in the setup; the
  panel shows the peak and each row before and after. The run controls to the scaled profile, its
  alarm and abort bands move with it, the limit channels' bounds are scaled with it, and the run screen
  and the report say what was applied. The drive limits and the channels' aborts do not scale. A scale over the original is
  marked and confirmed as a level above 0 dB is (below).

Beside the table the control service draws the profile at full level as acceleration, velocity and
displacement, says where it changes unit, and gives its peaks over the band: a computation, never a
measurement. With a shaker given under Limits, it also says whether the profile is within the
shaker's ratings.

## The Test

- **Sweep:** the frequency moves across the band, at octaves a minute or hertz a second. **Start at**
  is the edge the first sweep runs from unless given. How many sweeps, and which way, are the level
  schedule's.
- **Dwell:** the tone holds one frequency, for the seconds the level schedule gives each level.
- **Step:** the tone holds each step across the band in turn, so many steps an octave, evenly in
  octaves or in hertz, each for as long as it needs, or for some seconds or cycles.
- **Rate:** the samples a second asked of the station; the usual rate is 16384 Hz. The band ends
  under 0.45 times the rate.

The control service gives the test's length in test time and the identification burst's length. Where
the sweep is too fast for the tracking filter of the setup, the filter sets itself wider to suit it,
and the setup says to what. The identification then measures the delay from the drive to the
response, and the filter may set itself wider still; the run screen and the run's log say what was
used. The setup keeps the filter as you entered it, and the next run starts from that. Only a sweep
too fast for the widest filter there is (half the tone's frequency) is warned of, or refused when
the readout would fall far behind the tone: slow the sweep.

## The Schedule and Identification

The level schedule alone sets how long the test runs.

- **Automatic** moves the level by itself: each level lasts for its own sweeps, or its seconds in a
  dwell, and the run ends with the last one. **Manual** holds the level until the operator steps it,
  and the run goes on until the operator stops it. The ladder can be handed over between the two
  during a run; the levels' sweeps or seconds count from there.
- **Path,** for a sweep. One sweep is one way across the band. **Up and Down** turns back at each
  edge: 2 sweeps are up then down, 4 are up, down, up, down; **First sweep** says which way the first
  one goes, and each level goes on the way the sweep was heading. **Every Sweep Up** and **Every Sweep
  Down** run each sweep the same way: at its end the drive ramps to zero, the tone goes back to the
  start with nothing driven, and the drive ramps up again. The way back is not counted as a sweep or
  as test time, and no alarm or abort band is judged on it. Each level's row says the ways it goes.
- **Total sweeps** and **Test time** are worked out by the control service and only shown.
- A step test ends with its last step. Each level but the last is held for some seconds, and a test
  that would end before full level has held is refused.
- A setup saved while a test had an end of its own still opens and runs the same. An end counted as
  the levels are becomes the last level's sweeps or seconds. Any other (a test time, whichever came
  first, cycles) is kept and said on the page, until **Let the Level Schedule End It** is chosen.
- **Levels:** relative to the profile, in dB, rising; the last is full level. **Engage at** is a
  level of the schedule.
  A new setup has the Default Levels set in Configure, -12, -9, -6, -3 and 0 dB until you
  change them; **Use Default Levels** puts them in the setup that is open.
- **Above 0 dB:** a level may go to +12 dB. It is striped and named "Above Test Spec" in the schedule
  and on the run screen, and the schedule says what it comes to in g peak and asks whether a minus
  sign is missing. Arm or Start then asks once for a confirmation, which the run's log keeps, and the
  report says that the run was set to go above its test spec and when it did. The drive ceiling and
  every abort work as at any other level.
- **Level against the test:** how strong the identification is, in dB under the test. The control
  response's g rms in the band is held to the profile's own less this: the rms of the profile's
  sine, averaged evenly over the octaves of the band, or the target at the tone for a dwell. The
  usual level is -20 dB. Setup says the g rms it comes to and the burst's length, and says so when
  the burst is longer than the test. A response this small can sit in the noise of the sensor: the
  coherence shows it, and the level is not raised by itself. A setup saved while this figure was
  the burst's peak under the drive ceiling keeps its number and takes the new meaning.
- **How long it takes:** the burst plays 600 cycles of the band's low edge, 30 s from 20 Hz, and
  the steps before it a few seconds each. The gain is averaged over a third of the width of a
  resonance of Q 50, so the peak of one that sharp reads about 0.3 dB low, and of a duller one
  less. Near the band's low edge that is four averages, and noise adds a few tenths of a dB.
- **Coherence it must reach:** over the band. Under it the run is held and never drives at test
  level.
- **Hold for review:** the run waits after identification with the identified gain and its
  coherence on the System ID page; **Proceed** in the run bar goes on.

**Not from a stored model.** A Sine test identifies at every start. A stored model
([article-model.md](article-model.md)) is offered in Random, Mixed Mode, TWR and MIMO Random, and not
here.

## Control

The **control law** panel lists the laws of the Sine world from the control service: the built-in
law first, then imported law files. It shows the chosen law's author, file hash, check record and
whether it may drive hardware, and its parameters, drawn from the law's own manifest. A parameter
the law declares **live** can be changed while the run runs, from the run's parameter card; every
other parameter, and the law itself, is fixed once the run starts. **Import Law** reads a law file
by its full path on the computer that runs the test. An imported law runs on the simulator at once;
it drives hardware only once its check has passed.

The built-in law is an amplitude servo on the error in dB, blended with the drive the
identification predicts at the present frequency. Its prediction weight is live.

Its compression sets how fast it corrects an error: slow (the default), fast or custom. Use slow on
a hardware station. Fast rings at the low end of a band, because it corrects sooner than the station
can measure: with the outputs wired to the inputs, a 6 dB rise in level overshot by 4.3 to 4.5 dB at
20 Hz and by 1.1 to 1.6 dB at 100 Hz. Slow did not overshoot at either.

- **Control point:** the control channels combine by a weighted average (each control row's
  weight), the lowest or the highest.
- **Tracking filter:** each input is read at the tone's frequency through a narrow filter that
  follows the tone: a share of the frequency, capped, or a fixed bandwidth. Narrow is steady and
  slow to follow a fast sweep; wide follows fast and lets more noise in. For a sweep too fast for
  it the filter sets itself wider, never narrower.
- **Control tick:** how often the law decides, from 2 ms for a built-in law and 8 ms for a law
  file. The usual tick is 10 ms. In a test without limit channels a change of the drive is spread
  over the tick that plays it, so it does not ring the article; what the ceiling, a stop or a
  reading over its alarm band takes off is off at once. With limit channels every change is made at
  once.
- **Where the identification is trusted:** the law is told the prediction only where the coherence
  reaches a figure and the gain is not too far under its peak.
- **Guards** the controller holds every law to: the largest change a tick and the largest rise a
  second, how long those limits may hold the law back before the run stops, the time a call may take
  and the unusable calls in a row that stop the run, and how many ticks the control point may read
  far under its target before the run stops for a lost control point. A law gives one amplitude a
  tick, a number at or above zero; anything else, or a late answer, is unusable, and the drive in
  force holds.

## Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, as in
[Random](random.md#alarms-and-aborts-by-level). Off covers the control's amplitude against its alarm and abort bands.
The drive limits, each channel's own abort, overload and the aborts that find a lost control signal act
at every level.

## Limits

- **Drive ceiling** and **drive abort**, in volts peak at the amplifier's input. There is no default
  for either; give the values for your amplifier. The drive is held at or under the ceiling, whatever
  the law asks. A drive at or over the abort aborts the run.
- **Input range:** every input is checked against its range on each block. One that reaches 98 % of
  it is marked on the level card and in the log to the end of the run, and the run goes on: what a
  clipped input reads is not the response, so set a higher range before the next run.
- **Controlled stop:** the drive ramps down at the controller's own rate, 120 dB a second of station
  time; the section shows how long that takes from the drive ceiling. The ramp is not set here.
- **Kinematic monitor:** with a shaker given, the run stops when the response passes the shaker's
  velocity or displacement rating.
- **Limit channels:** an input whose response must stay under a bound whatever the control point
  asks for, such as a fixture's resonance. Each has a bound in the profile's form, a value at each
  frequency; a bound can be named for several channels to share. The bound is at full level and moves
  with the test level, as the profile does. Where a limit channel would pass
  its bound the drive is held down there (the notch) and the control point may read under its
  profile; the level card names the channel that holds it. A limit channel outside its own abort
  band stops the run. The notch's settings (the
  drive under which a channel's gain is not estimated, its smoothing, and how fast the drive comes
  back once it releases) are under **Show**.
- **Reference output:** a constant-amplitude copy of the tone, locked to it, on a second output: a
  sine, a square or a steady level. It needs a station with two outputs and a second drive row; the
  simulator has one, so it plays none. It ramps down with the drive at a stop.
- **Shaker and moving mass:** the shaker record and the moving masses the profile is checked
  against at arm. Without them, feasibility is not evaluated, the kinematic monitor is off, and the
  run says so.

## Run Record

Every run is recorded. From arm, the control service writes the run into a run folder of its own
under the program's local data folder: the channel table, the setup as accepted and as resolved,
the law, the log, the inputs and the drive as time histories, and the results the test is judged
by: each input's tracked level and phase against frequency (against time in a dwell), the control
point's target, measured amplitude and drive at every control call, the identification, and the
profile's and the limit channels' lines. `docs/run-folder.md` says what is in the folder and how
the analysis side opens it.

This page takes who ran the test, on what article, the document and clause it is run to, notes,
and whether the record keeps the time histories (they are most of a folder's size). Fields kept
with the run's report (a run number, a serial number) are listed here too. A run whose record
cannot be written in the data folder does not arm, and the screen says why.

## The Run

The run bar carries the verbs that apply now: **Apply Setup**, **Arm**, **Start**, **Proceed** at the
review hold, **New Run** once a run has ended, and **Stop** and **Abort**, which any connected screen
may use. **Stop** ramps the drive down; **Abort** takes it down at once. Beside them:

- **Hold** freezes the test's progress: the sweep, the dwell and the level clocks stop, and the tone
  stays at its frequency and level, still under control. **Resume** starts them again.
- On a sweep, **Reverse** turns the sweep, **Jog** moves the frequency by 1, 10 or 100 Hz (stopping
  at the band's edge), and **Go to** moves it to a frequency inside the band. The tone moves without
  a break in its phase.
- The **Ladder** switches between automatic and manual. In manual the level steps down and up by the
  step chosen, or goes to a level of the schedule; the drive follows within the controller's limits.

A verb that cannot run says why when it is focused or hovered: "Once the tone is driving at the
schedule", "Take control to turn the sweep", "Switch the ladder to manual to step the level".

The level card beside the pages says what the run is doing in plain words ("Sweeping up at 4 oct/min
at -6.0 dB", "Holding at 251.3 Hz", "Limiting on channel 3", "Ramping to -6.0 dB at 100.0 Hz",
"Holding for review"), shows the tone's frequency large with the sweep's direction, which sweep is
under way ("Sweep 2 of 4 at this level, up"), the level the drive is at against the level commanded, the target
against the measured amplitude with the difference in dB, how far through the schedule the run is,
and the drive. It also shows the law's unusable calls and the ticks a limit held it back, and the
identification (the coherence against the one asked for, the share of the band it trusts, the
delay it measured). When the run ends, the card says how, how long the drive took to ramp down, and
for a protection what tripped, at which frequency and level.

The **parameter card** lists the run's law's parameters: a live one can be changed once the tone is
driving at the schedule (the law is built when the run goes on from identification), and applies from
the next tick; the others show the value they were set to, fixed for the run.

The pages, each drawn from the control service's views, against frequency in a sweep or a step test
and against time (the last minute) in a dwell:

- **Control:** the control amplitude against the profile at the present level, with the alarm and
  abort bands, and the drive as played.
- **Limits:** each limit channel against its bound.
- **Responses:** every input's amplitude at the tone's frequency, and its phase against the drive.
- **Law:** the control law's values on its last call, and the run in numbers.

The **System ID** page, a tab of its own after them, shows the identification as it plays: the
identified gain with its trust floor and the coherence with the frequencies the identification
trusts, over the inputs' time history and spectrogram. The screen turns to it when identification
starts, stays there through the hold for review, and turns back to the page shown before when the
tone engages.

Under the plots, the **Identification Review** says what the identification predicts of the test at
the last level of the schedule. The first table has the control and the limited channels, problems
first; the second has every channel in order. Each row has a mark (a word beside its symbol), the
channel's signal to noise ratio, its predicted rms and its largest predicted amplitude, and says
what was found: a channel that did not answer, a control predicted outside its alarm or abort band,
a peak near the channel's own abort limits or its input range. **Every limited channel says whether
its limit will be active**: from which frequency to which, and by how much at most it holds the
drive down, or how far under the limit the channel stays and at what frequency it comes nearest. The
drive is given in volts peak beside the drive limit. Each number takes the article to respond in
proportion to the drive, so an article that softens or stiffens with level will differ from it.
Where a row has a dash, the number cannot be said. The review is kept in the run's log.

**Control Error**, in **+ Plot** beside **Control**, draws how far the control is from its profile in
dB: the target is flat at 0 dB, with the alarm and abort lines about it. Where a limit channel holds
the drive down, the control is under its profile on purpose. There the plot draws the limit channel's
own distance from its limit in the control's place, dash-dot-dot, and the stretch is shaded and
labeled **Ch 3 Limit Active**. The Control plot still shows the control under its profile there.

**Phase**, **Distortion**, **Time History** and **Spectrogram** pages can be added (the last two are
described in `docs/explorer.md`, "Reading the Survey Line"). Pages can be added, renamed and
removed, and a page opens in a window of its own for another monitor; every window keeps Stop and
Abort, and Cmd or Ctrl and period aborts from any of them.

When nobody holds control, the run goes on; if no screen takes control within the timeout, it ends
with the controlled stop.

From arm, the Run card says where the run is being recorded: the run folder's name and its full
path, and when the time histories are off, that they are not kept. When the record cannot write
something (a stream stopped, a file not written), a notice says so and the run goes on. Once the run
has ended it is added to the open project, **Open in Analysis** shows its data there, and
**Copy Folder Path** puts the folder's path on the clipboard.

## How a Run Ends

| Outcome | Meaning |
|---|---|
| Completed | The level schedule, or the test's last step, was done; the drive ramped down |
| Stopped on command | Stop: the drive ramped down |
| Aborted on command | Abort |
| Stopped: nobody held control | No screen held control for the timeout, or the service shut down; the drive ramped down |
| Aborted by a protection | The control point outside its abort band, the shaker's kinematics, a limit channel outside its abort band, the drive abort, a lost control point, an input's own watchdog, or a frequency the station cannot play; or the change limits holding the law back too long, which ramps the drive down as Stop does |
| Held at the coherence check | The identification's coherence was too low |
| Stopped: no usable drive from the control law | The law missed too many calls in a row, or could not be built; the drive in force was held through the misses, then ramped down |
| Stopped on a fault | The loop or the station failed |
