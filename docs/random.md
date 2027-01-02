# Random

A Random test drives one shaker with random noise shaped so that the control channels read a
reference spectrum. The controller measures how the test article answers, climbs a schedule of
levels, and corrects the drive once a control loop. The reference, the alarm and abort bands, the
levels, the drive ceiling and every abort are the test's own.

This guide covers system identification and its review, what the drive ceiling bounds, and starting a
Random test from a stored model. The configuration, the run and its
messages are in `schema/PROTOCOL.md` ("Random Test Configuration", "Running a Random Test" and
"Random Stored Models").

## System Identification and Its Review

The run plays noise under full level and measures how each control and response channel answers the
drive. The **System ID** page, a tab of its own under the plots, shows it as it plays: the response
from drive to control and its coherence, the drive, the time history and the spectrogram. The window
turns to the page as identification starts and as the run holds for review, and to the page it was on
before as the test starts. A tab picked in between stays until the next of those moments. A run that
faults or is stopped in identification leaves the page up. A page in a window of its own never turns.
A layout saved without the page gets it after its own pages.

When identification is done, the page's **Identification Review** says what it predicts of the test at
full level. The line on top counts every channel by its result. Under it is the drive the test should
need beside its ceiling, then two tables: **Controls and Limits**, with problems first, and **All
Channels**, in channel order.

| Result | What It Means |
|---|---|
| Dead | The channel read nothing, or noise with no trace of the drive |
| Abort | The run is predicted to abort on this channel |
| Alarm | A control is predicted outside its alarm band, or a channel may reach its abort limit or its input range |
| Check | More than a tenth of a control's lines, or the whole channel, cannot be predicted, or its noise is larger than its response |
| Limiting | The channel's limit is predicted to hold the drive down |
| OK | A control with nothing wrong |

A response channel with nothing wrong has no result. The worst result applies, and Notes gives every
reason. Signal to noise is the response the drive explains over the rest of the channel's signal, over
the band, at the identification's level.

The prediction takes the test article to respond in proportion to the drive and the noise to stay as it
was. An article that softens or rattles at level answers otherwise, so read it as a check of the
gauges and the setup rather than as the test's result. Lines with little coherence are counted and not
judged. Where the review has a dash, the number cannot be said. The review is kept in the run's log.

It changes nothing in the run. The coherence gate, the pre-run checks and every abort act as they do
without it, and Proceed is the operator's.

## Levels

A new setup's schedule has the levels -12, -9, -6, -3 and 0 dB, the last held for the full level
time. **Default Levels** in Configure sets another list for new setups on that computer, in every
test type; steps of 1 or 1.5 dB are as good as 3. A setup already made, saved or opened
keeps its own levels, and **Use Default Levels** under its schedule replaces them.

A level may go above 0 dB, up to +12. It is striped and named "Above Test Spec" in the schedule and
on the run screen, and the schedule says what it comes to in g RMS and asks whether a minus sign is
missing. Arm then asks once for a confirmation, which the run's log keeps, and the report says that
the run was set to go above its test spec and when it did. The drive ceiling, the envelope and every
abort work as at any other level.

### Alarms and Aborts by Level

Each level in the schedule has a switch for its alarms and one for its aborts, both on in a new
setup. Turn them off where the control is still settling, at -12 and -9 dB for example, and leave
them on for the levels above.

Off covers the bands around the control's target only. The drive ceiling, the drive abort, each
channel's own abort, the limit channels, overload, and the aborts that find a lost control signal act
at every level. The control error is still measured, drawn and recorded.

On the way up, the switches of the level ahead apply: climbing from -9 dB with aborts off to -6 dB
with aborts on, they are on as the climb begins. During the run, the run card says when the level it
is at has its alarms or aborts off, and the report lists those levels. Aborts off at full level are
allowed, with a warning.

## Scaling the Test Spec

**Scale the Test Spec**, under the profile, runs the whole profile higher or lower: by a multiplier
on the g RMS (2x is +6 dB) or on the PSD (2x is +3 dB), or by dB. The panel shows the g RMS and each
breakpoint before and after. The breakpoints stay as they were entered, so the original is kept in
the setup; the run controls to the scaled profile, its alarm and abort bands move with it, and the
run screen and the report say what was applied. The levels are from the scaled profile.

Response and force limits are part of the test spec, so they scale with the profile. The drive limits
and the channels' aborts do not: a test run at 2x may reach one that the original did not. The
identification's review shows it before the run.

A scale over the original is marked and confirmed as a level above 0 dB is. One under it is only
stated.

## What a Level Change Does

The drive walks to the new level over the level ramp, and the loop goes on correcting from there.
What it had taken off the drive at the old level, up to 6 dB, stays off: an article louder than its
identification said is not driven over each new level again. What it had added starts over from the
identification, so an article quieter than identified comes up under the level by that much and is
brought up within a few loops.

A response is read against the level it answers. A USB card plays the drive about a second after it
is written, so the first loop after a ramp hears mostly the ramp. On the simulator, holding 1.1 s of
drive, a 12 dB step over a 3 s ramp is on average within 0.2 dB of the level from the second loop after the
ramp.

The loop holds the mean drive, not the mean response, while it corrects the shape of the spectrum. On
an article whose resonances have moved 2 % since the identification that shifts the overall level by
less than 0.25 dB for a few loops.

**A limit follows the test level.** Its ceiling is entered at full level, as the profile is, and moves
with the level: at -6 dB the channel is held 6 dB under it, above 0 dB over it by the same. So the drive
is held down on the same lines and by the same amount at every level, and a limit that will act at full
level already acts on the way up. The drive ceiling, the drive abort and every channel's abort stay where
they are at every level.

**A limit is held on what the channel reads.** The cut starts from the response the identification
measured and, once the run has averaged enough, is worked from the limited channel's own reading. So
it follows a resonance that moves as the level rises. If the channel stops answering the drive (it
reads under a quarter of the power the identification gives it), the limit goes back to the identified
response, the drive is not let out, and the log says so.

**A limit only lowers the level.** Where a response limit holds the drive down on some lines, the
control's g RMS falls by what those lines lose. The loop steers the other lines to their own target and
does not raise them to make up the overall level, and the low side of the envelope is lowered on the
lines that are held. Lines with too little coherence to steer are left out of the level the same way. On
the simulator, with three quarters of the band held 11 dB down, the other lines stay within 0.1 dB of
their target. `ratio` steers line by line and has no overall level to make up; a law file does as it is
written.

## What the Drive Ceiling Bounds

If a control signal is lost with the drive on (the amplifier cuts out, a cable or a gauge lets go),
Random cuts the drive about half a second later and the run ends as an abort that names the channel.
It judges each control channel as its samples arrive, against what the channel read on the loop
before: 20 dB under that is lost. A spectrum only a few Hz wide is judged over longer. This is always
on.

The drive ceiling and the drive abort are levels in V rms. A new setup has no ceiling: enter the one your
amplifier and shaker call for. The station knows only what its own output can play, and the check warns
when the ceiling's peaks, about three times its rms, would go past that. Before a loop's drive is played, its rms is
taken at the highest level the ramp reaches in that loop, scaled down to the ceiling if it is over, and
refused, ending the run, if it reaches the abort. A level change takes effect between two loops, and
nothing is played between them, so a change without a ramp is covered too.

**No limit in volts holds a single sample.** Random drive has peaks of several times its rms. The sigma
clip, when it is set, holds them at that many times the drive's own rms, before the level ramp, and so
moves with the level. Set the ceiling with room for the peaks: an output's own range is the only bound
on them in volts.

## The Control Error Plot

**Control Error**, in **+ Plot** beside **Control and Reference**, draws how far the control is from
its target on each line, in dB. The target is flat at 0 dB, with the alarm and abort lines about it,
so a profile with steep slopes reads as easily as a flat one.

Where a response limit holds the drive down, the control is under its reference on purpose. There the
limited channel takes the control's place on the plot: the line drawn is that channel's own distance
from its limit, dash-dot-dot, and the stretch is shaded and labeled **Ch 3 Limit Active**. The Control and
Reference plot still shows the control under its reference on those lines.

## Starting From a Stored Model

A Random test identifies at every start: it plays noise under full level and measures the response
of each control and limit channel to the drive. A stored model ([article-model.md](article-model.md))
keeps such a measurement with the test article it was made on: the design and the unit's serial
number, the gauges and their places, the station, and how it was mounted. It can stand in for the
identification of a later test of the same article. Nothing else about the test changes: the
limits, the aborts, the coherence gate and the drive ceiling are the test's own.

It is offered on the simulator, on the screen and through the control service's `random.model`
messages. On a hardware station a Random test can store a model and compare with one; it identifies
for itself, and nothing made from a model is played there.

### On the Screen

**Identification Source**, on the Control tab, says where the run's identification comes
from. **Identify at the Start of the Run** is the usual choice. With **Start From a Stored Model**, give the
model's folder and press **Preview Model**: the card then shows what the model is and how it was
made, its history, every hold that nobody has answered, and how it stands against the setup. When it
cannot stand in for the identification, the reason comes first, in a sentence. **Apply Setup and
Compare** does both when the control service does not hold the setup yet. Above the choice of mode
stand the check burst's level, length and exposure, and the seconds of drive for each way to start.
Compare is chosen until a person chooses another. **Load Model** loads it, after the setup and the channel table when the
service does not hold them yet. Start waits until what is entered is what was loaded.

While the run holds for the check, the **Stored Model** page takes the place of the plots, with
**Run the Check** and **Use the Last Check**, which is off with its reason when the last check cannot
stand for this one. The page says what follows a quiet reading: the drive starts by itself, or the
run stops for a review when the setup asks for one. While the burst plays it shows the part, the
seconds left and what each gauge reads. The verdict is a word and a shape beside the reading, the
gates it was judged by and the resonances that moved; with a refresh, it says which of the two
readings the run goes by. When the run holds for a person, **Stop the Run** comes first. Going on
opens a dialog that says what happens the moment it is confirmed, names every hold it closes, and
asks for a name and a reason; nothing in it is chosen beforehand. The plots come back as the run goes
on.

A hold that nobody has answered is said beside Start on any run on the same channels, also one that
identifies by itself: that run is not held. When Compare finds the article changed, or one gauge
apart from the rest, a line across the run's page says so until the next run. A ledger that is
missing, damaged or another model's holds a run with the model until a person answers, because what
it said of earlier checks cannot be known. The Run card keeps a line on the model, with **Show the
Check**, and offers **Store as a Model** once a run that identified has ended. Mixed Mode has the
same card in its Schedule section and TWR in its Identification section.

### Storing One

After a run has identified, `random.model.store` writes its identification into a new folder, with
what it was measured on: the design, the serial number, the fixture, the mounting and the amplifier
gains. The channel table supplies the rest, so each gauge needs its node, direction and channel type
there, and the drive its node and direction. It can be stored while the run goes on and after it has
ended. A stored model is never changed afterward, and a ledger beside its folder lists every check
made against it.

What is stored is the identification, at the identification's level, and not the response at full
level. It has no table of resonances and no repeated survey. A run that holds a stored model
measured nothing new and stores nothing.

### Loading One

A model is loaded before the run is armed, by its folder and its content hash, in one of three
modes. `random.model.preview` reads a folder, says what the model is and what a load in each mode
would answer now, and changes nothing.

| Mode | What the Test Does |
|---|---|
| Compare | Identifies as it always does, then says how that identification differs from the model. Nothing of the model is used, and a changed article does not hold the run. One gauge that disagrees by itself does, before the run drives: the identification was measured through it. A person goes on with a name and a reason, as past any other hold; an agent's Proceed does not. |
| Step | Uses the model in place of the identification. The schedule is the test's own. |
| Start at Level | Uses the model, and leaves out the lower levels. The run engages 6 dB below full level, compares the response with what the model predicts for the drive that was played, goes to full level, and compares once more before the time at full level starts to count. When more than 3 percent of any control's lines are more than 3 dB from the prediction, the test's own schedule comes back, and the level is not raised to reach it. |

A load that names no mode gets Step, or Compare where the check burst drives the article for longer
than the test's own identification does. That is for a client that sends a load by itself: the card
always names the mode, and begins at Compare. The load and the preview give both times. Step is then a
person's choice, and what it buys is a verdict on the article before the test rather than time.

Start at Level is only for the same unit on a setup nobody has touched since the model was measured,
and a person has to say so, with a reason. It needs an automatic schedule whose full level is above
the level it begins at. A person who takes the level over by hand gets the test's own schedule.

The model is read on this test's own lines. Where this test's spacing is a whole multiple of the
model's, the model's lines are averaged; otherwise the response between two of its lines is worked
out from those two. A model with a resonance too narrow for its own lines is refused for a test that
would need the response between them, and so is a model that does not cover the test's band. As the
run arms, the model is compared once more with the station and the channels as they are then.

The model is held: the run does not change it, and the control loop corrects the drive as on any
other run. A line the model had little coherence on is held at its starting drive until the run
measures it coherent, as after an identification.

### The Check

Before it uses the model the run holds, with nothing driven. `random.model.check` plays the check
burst: the identification's own noise. It is planned to be no louder than the identification, the
drive the model was measured with, the limit on the drive, or the test: the stored model says how
large the response will be, and its peak is held to the test's own at full level, on every control and
limit channel. The cap is on the peak and rests on the model: an article that has changed can answer
louder, up to where the burst is ended. The load says its level before it is played, in rms and peak and in dB against the test, and
how long it takes. The burst rises to that in three steps, 20 dB below, 10 dB below and there, and
then records for 40 s. A response more than 10 dB over the model's prediction at a step ends the
burst before the next. Every protection of an identification applies, and Stop and Abort end the
run.

**A stop does not take a hold away.** Once a burst has a result, or a protection has tripped in it,
the hold it raises is written down before the run ends, also when a stop or an abort was asked for at
the same moment, and the end of the run says that a hold is left. A burst that was stopped or aborted
before it was read has no result. The record and the model's ledger then have it as Not Judged (Burst)
with the seconds it drove. It leaves no hold, and the next load on the model shows it as the last
check. A stop that comes in the last moments of a burst can have this outcome too.

The reading and its verdicts are those of MIMO Random
([mimo-random.md](mimo-random.md), "Starting From a Stored Model").

| Verdict | What the Run Does |
|---|---|
| Current | Goes on in the mode asked for |
| Drifted | Goes on in Step |
| Changed | Holds. A person goes on with a reason, in Step, or stops the run. |
| Not Judged (Setup) | Holds. Correct the setup and check again. A burst that was ended early waits for a person first. |
| Not Judged (Burst) | Plays the burst once more, then holds. A burst that had to stay under a quiet test is not repeated: a person lets the test identify in its own way, or stops the run. |
| Compared Only | The unit or the setup is not the model's own: goes on in Step, or holds as below |

On any setup, Compared Only included, the run holds for a person when the reading is over the upper
gate, when one gain explains the change, when one gauge changed by more than noise, when a resonance
came or went, or when it would read Changed on the model's own setup. No other check is taken while
the run waits for a person, and an acknowledgment is refused while a burst plays.

One gauge is named only when its change stands apart: at least twice that of every other gauge that
changed. When the gauges moved together, the article is what changed, and it reads Drifted or
Changed ([article-model.md](article-model.md), "The Reading").

The check reads the controls, the limit channels and every monitor the model holds, in Mixed Mode
too. A gauge the model does not hold is not read, and the card and the record say which.

Whoever acknowledges a hold, lets the run identify instead, or declares the setup untouched types
their own name for it. The record keeps the name, the seat and the time. The seat's name alone is
refused.

The holds are kept in one register for every kind of test, in `model_holds` under the service's data
root. A hold raised in MIMO Random on a channel this test uses is met here, and one raised here is met
there, in Mixed Mode and in TWR. What a hold follows, and when one is not met, is in
[mimo-random.md](mimo-random.md), "Starting From a Stored Model".

A response limit of the test, or its abort line, ends a burst too. The burst is judged against them
at the end of each segment, since they are read on a spectrum, and the run holds for a person. A
segment is as long as one of the identification's and of the test's, so with segments of 8 s the
burst is cut at a whole number of them. A channel's own abort limit is another matter. It acts as in
the identification and the test: a response that stays over it is cut on the samples, 0.02 s into a
burst on the simulator, and a peak that only passed is found at the end of its segment. It ends the
run, and the next run on the model holds. Mixed Mode cuts the burst while it plays.

So that an unchanged article is not cut, the burst is planned about 1.5 dB under what the model says
would reach a response limit or the abort line.

A hold carries over. Until a person has acknowledged it, the next run of any test that uses the
model holds too, whatever its own check reads and whatever serial number is stated. One
acknowledgment answers every hold that is open, and names each of them.

A run plays three check bursts at most. When they are spent and none could be judged, a person can
let the test identify in its own way, and the model is then only compared with. A burst that was ended
because a gauge read far over the prediction needs a person first: the answer allows another check,
and the last burst's answer lets the test identify. An agent can load a
model and check it, and its run goes on when the reading lets it; it cannot vouch for the setup or go
on past a hold for a person.

### The Check After the Run

When it is asked for at the load (`check_after`), the check burst is played once more when the test
has completed, before the station is given back. It is off until somebody asks, in every mode: a
series turns it on for its tests. It is read against the model and against
the run's own check before the test, and both readings go into the run's record and the ledger. A
test that was stopped, or that tripped, has none. A stop during this burst ends the burst; the test
stays complete.

| What It Finds | What Is Done |
|---|---|
| As the model | It is recorded |
| A small drift from the model | The burst is kept beside the model as its refresh, and the ledger names it. The model is never changed. Go on loading the model: the next test starts from its newest refresh |
| A change from the model, or since the check before the test | It is recorded as a hold, and the next run that uses the model waits for a person |

This check reports a difference and its size. It cannot tell a change that lasts from one the article
is still recovering from in the minutes after a test. When that matters, check again later, before the
next test.

A refresh holds the test's own band at the check's level and nothing else. A test that asks for
other lines or channels starts from an older refresh that has them, or from the model.

Every check is read against the model as it was measured and against the newest refresh. The refresh
says what is new since the last test. The measurement says how far the article has gone in all: when
that passes the gate for a change the reading is Changed and waits for a person, however small each
step was. A refresh cannot be loaded by itself, since the measurement would then be out of sight. To
start again from the article as it is now, run the test's own identification and store that as a
model.

### One Check Between Two Tests

In a series the check after one test is also the check before the next. `random.model.check` with
`recent` takes it in place of a burst when the model, the unit, the setup, the lines and the channels
are the same, nobody has a hold to answer, it is no more than five minutes old, and nothing has
driven the station since. Otherwise it is refused, and a burst is asked for. The run's record and the
ledger name the entry it relied on. The five minutes are a limit on what can happen unseen: the
program cannot tell that somebody touched the article.

### What a Start From a Model Costs

A stored model does not make a test start sooner in general. The check burst records for 40 s and
takes about a minute with its steps, whatever the test, and many identifications are shorter. What a
model gives is knowing before the test whether the article still answers as it did. Whether the
article is driven less depends on the module and the test, as measured here:

| Module, Simulator | Own Identification | Check Burst | Burst Against the Test at Full Level, rms and Peak | To the Start of the Test, Own | Step | Start at Level |
|---|---|---|---|---|---|---|
| Random | 112 s | 64 s | -19.7 dB, -19.7 dB | 200 s | 152 s | 104 s |
| Mixed Mode | 26 s | 57 s | -19.6 dB, -19.6 dB | 99 s | 130 s | 102 s |
| TWR | 4 s | 53 s | +3.5 dB, 0.0 dB | 4.25 s | 53.75 s | Not offered |
| MIMO Random | 58 s | 54 s | -19.3 dB, -19.3 dB | 103.5 s | 108 s | 76.5 s |

The start of the test is full level, and in TWR the first play. Each row is one test on a simulated
structure, and the times leave out what the run waited for a person. On hardware the one measurement
is MIMO Random on an electrical loopback bench, with a build that let it play from a model: the burst
took 44.8 s against an identification of about 7 s, and full level came 36 to 39 s later than from the
test's own identification.

In a series the check after one test can stand for the one before the next. The burst is then played
at the end of a test and not at the start of the next. That moves the time and does not remove it.

**Random's own figures.** On the simulator, a structure with resonances that soften as it responds,
one shaker and two controls was run from scratch and on a model stored from an earlier run of the
same structure. The test had 671 lines from 160 to 1500 Hz, an identification of ten control loops, a
control loop of 8 s, and levels of -12, -9, -6 and -3 dB held for 8 s each before full level.

| Start | To Full Level, With the Burst | Without It | Overall Control Error at Full Level | Error Over the Lines, rms |
|---|---|---|---|---|
| From scratch | 200 s | 200 s | -0.03 dB | 0.41 dB |
| Step | 152 s | 88 s | 0.02 dB | 0.38 dB |
| Start at Level | 104 s | 40 s | -0.02 dB | 0.40 dB |

This identification is long, so here the start from the model is the shorter one. A shorter
identification turns that round, as in Mixed Mode. The burst is planned at 0.143 g rms with a peak of
0.824 g at the control nearest to the test, against 1.39 g rms and 7.96 g for the test at full level,
for 64 s. The identification it stands in for plays at about that level, 20 dB below full level, for
112 s. Start at Level also leaves out the time at the lower levels. The errors are read from the last
live frame at full level, and differences this small are the estimate's own scatter. These are
simulator figures; no hardware has run them.

### What Is Not Built

What a run measured at its higher levels is not stored. The check compares responses at the check
burst's level: it does not say that a test article is undamaged.
