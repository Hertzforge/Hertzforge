# Random

A Random test drives one shaker with random noise shaped so that the control channels read a
reference spectrum. The controller measures how the test article answers, climbs a schedule of
levels, and corrects the drive once a control loop. The reference, the alarm and abort bands, the
levels, the drive ceiling and every abort are the test's own.

This guide covers starting a Random test from a stored model. The configuration, the run and its
messages are in `schema/PROTOCOL.md` ("Random Test Configuration", "Running a Random Test" and
"Random Stored Models").

## Starting From a Stored Model

A Random test identifies at every start: it plays noise under full level and measures the response
of each control and limit channel to the drive. A stored model ([article-model.md](article-model.md))
keeps such a measurement with the test article it was made on: the design and the unit's serial
number, the gauges and their places, the station, and how it was mounted. It can stand in for the
identification of a later test of the same article. Nothing else about the test changes: the
limits, the aborts, the coherence gate and the drive ceiling are the test's own.

It is offered through the control service's `random.model` messages, on the simulator. The screen
does not offer it yet. On a hardware station a Random test can store a model and compare with one,
and it identifies for itself.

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
| Compare | Identifies as it always does, then says how that identification differs from the model. Nothing of the model is used, and the run holds for nothing. |
| Step | Uses the model in place of the identification. The schedule is the test's own. |
| Start at Level | Uses the model, and shortens the start. The run engages 6 dB below full level, compares the response with what the model predicts for the drive that was played, goes to full level, and compares once more before the time at full level starts to count. When more than 3 percent of any control's lines are more than 3 dB from the prediction, the test's own schedule comes back, and the level is not raised to reach it. |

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
burst: the identification's own noise, at the identification's level or the drive the model was
measured with, whichever is lower. The burst rises to that in three steps, 20 dB below, 10 dB below
and there, and then records for 40 s. A response more than 10 dB over the model's prediction at a
step ends the burst before the next. Every protection of an identification
applies, and Stop and Abort end the run.

The reading and its verdicts are those of MIMO Random
([mimo-random.md](mimo-random.md), "Starting From a Stored Model").

| Verdict | What the Run Does |
|---|---|
| Current | Goes on in the mode asked for |
| Drifted | Goes on in Step |
| Changed | Holds. A person goes on with a reason, in Step, or stops the run. |
| Not Judged (Setup) | Holds. Correct the setup and check again. |
| Not Judged (Burst) | Plays the burst once more, then holds |
| Compared Only | The unit or the setup is not the model's own: goes on in Step, or holds as below |

On any setup, Compared Only included, the run holds for a person when the reading is over the upper
gate, when one gain explains the change, or when one gauge changed by more than noise. No other
check is taken while the run waits for a person, and an acknowledgment is refused while a burst
plays. A run plays three check bursts at most. An agent can load a model and check it, and
its run goes on when the reading lets it; it cannot vouch for the setup or go on past a hold for a
person.

### What It Saves

On the simulator, a structure with resonances that soften as it responds, one shaker and two controls
was run from scratch and on a model stored from an earlier run of the same structure. The test had
671 lines from 160 to 1500 Hz, an identification of ten control loops, a control loop of 8 s, and
levels of -12, -9, -6 and -3 dB held for 8 s each before full level. The times are the station's own,
to the nearest control loop. They include the check burst and leave out the time a run waited for a
person.

| Start | Start to Full Level | Overall Control Error at Full Level | Error Over the Lines, rms |
|---|---|---|---|
| From scratch | 200 s | -0.02 dB | 0.40 dB |
| Step | 152 s | 0.02 dB | 0.38 dB |
| Start at Level | 104 s | -0.02 dB | 0.40 dB |

The errors are read from the last live frame at full level, and differences this small are the
estimate's own scatter. The time saved is a matter of the test: a shorter identification or schedule
leaves less to save, and the check burst takes its 40 s whatever they are. These are simulator
figures; no hardware has run it.

### What Is Not Built

The check cannot be asked for after a Random run, because the run gives its station back when it
ends; a check before and after every module is a later piece. What a run measured at its higher levels is not stored. The check compares responses at a low
level: it does not say that a test article is undamaged.
