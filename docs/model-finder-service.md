# Model Finder in the Control Service

The control service runs Model Finder as a test type of its own. This guide says what a client does,
in what order, what each state means, what is refused, and what a run leaves behind. The
measurement itself, its plan, its checks and its protections, is in `docs/model-finder.md`, and the
screens are in `docs/model-finder-screens.md`. Every
field of every message is in `schema/PROTOCOL.md`, "Model Finder".

**It runs only on the simulator.** See Where It Runs.

## The Order of a Run

1. **Channels.** Set the channel table: at least one enabled `control` row and one enabled `drive`
   row. A gauge with a response limit is an enabled `monitor` row that the configuration names under
   `channels.limits`. Every other enabled input is measured and stored with the model. A gauge with a
   limit has to answer the drives: see The Limit Gauges.
2. **Configure** (`model_finder.configure`). The configuration names the controls and drives, the
   frame, and the series of tests the model is for. With `dry_run` it is judged and not kept. The
   answer has the check and the plan.
3. **Change what is a person's**, if wanted: the ceiling (`model_finder.set_ceiling`) and the
   protections (`model_finder.set_protection`). Each needs a reason.
4. **Arm** (`model_finder.arm`). The station and the run's record are opened. Nothing is driven.
5. **Start** (`model_finder.start`). The noise floor, the opening survey twice, the climb and the
   closing survey run with no further word, unless the run holds.
6. **Release** (`model_finder.release`) after a hold, by a person.
7. The run ends, stores its model and closes its record.

The bursts are shaped to the test of the series with the highest response. All tests of the series
are on one frame and cover one band.

## The States

| State | What It Means | What Can Be Done |
|---|---|---|
| `configured` | The plan is made; nothing is open | Arm, configure again, the person's changes |
| `starting` | The station and the record are being opened | Stop, abort |
| `armed` | Ready, drives at zero | Start, stop, abort |
| `running` | A part of the measurement is under way | Stop, abort |
| `held` | Drives at zero, waiting for a person | Release, stop, abort |
| `stopping` | A stop or an abort is under way | Abort |
| `finished` | Ended; the record is closed or closing | Configure, reset, clear |

`part` says which part of the measurement a running or held run is in.

## What the Screen Shows

**The plan.** `plan.rows` is the table of levels in the order they are played, each with its
response against the highest test, its time and its exposure. `plan.time_s`, `plan.full_level_s` and
`plan.ceiling_s` are the totals, with one closing survey. `plan.longest_s` is the time with the
longest wait for the article after the climb, all of it at the survey's low level and inside the
exposure budget: show both before the run is started. The noise floor, the added half steps and a
level tried again are not planned.

From the second opening survey on, each level still to come has its prediction in `predicted`: the
response of every gauge, each drive's rms and share of its ceiling, the shaker ratings, the notches
with what made each, and why the level would be refused. Before that there is no model to predict
from. Each level is worked out as if those before it go as predicted, and again after every burst. A
level that was played keeps the prediction it had.

**The article.** `identity` has the design, with its part number when one was given, and the unit. It
is in every state, so it is there at the end when no model was stored.

**The clock.** `clock.elapsed_s` is the time since the start, holds included. The state goes out a few
times a second at most and not at all during a hold, so count on from `clock.started_unix` between
states. `clock.driven_s` is the time the drives were on and `clock.left_s` the drive still to come,
with the half steps the run has added. Once a closing survey has not matched, `left_s` is the most its
repeats may still take.

**The burst that is playing.** `playing` has its level, which of its entry levels it is at, the frames
averaged and to come, the reading nearest to a cut, and its prediction. `level_db` is the level at
this moment, for a half step as for any other. `upcoming` lists the bursts after it.

**The next burst.** `next` is its prediction: every gauge, every drive as a share of its ceiling, and
every shaker rating. It is there only between two bursts, since the burst that is playing will change
the model. The same figures are in `playing.predicted` once it plays.

**Live spectra.** `model_finder.live` has the running average of one gauge, with what was asked, what
was predicted and the limit, during the surveys and the bursts. It answers `nothing` when nothing
plays. `model_finder.frf` has the second opening survey and the closing one under `surveys`.
`model_finder.frf_matrix` has the magnitude of every gauge and drive pair at once, for small plots side
by side. Each of its points is the largest of the lines it stands for, so a peak is never lost. Ask for
fewer levels to get more points.

**The protections.** `protections` always has all three, on or off, with the settings in force and
who last changed each.

**Each burst.** `bursts` has one entry per burst: what was asked, what was predicted, what was
measured, how near the limits it came, where the drive was lowered and why, and the verdict in
words. The verdicts are As Predicted, Level Dependent and Smooth, Abrupt, and Not Judged.
`verdict.reasons` are the measurement's own words. `over_limit` estimates how long the response stood
over its limit and what that comes to at the limit.

**A burst that did not reach its level** says so in `outcome`: it stayed at a lower level, was cut,
was refused before it was played, or an input overloaded. `outcome.message` gives the reason and
`outcome.worst` the gauge, the frequency and the excess.

**The exposure.** `exposure.ceiling_s` is the time spent so far as seconds at the ceiling, by power
as measured. `budget_s` is the budget in force and `left_s` what remains of it. Without one
configured it is three times the plan. While a control gives readings that are not numbers, the drive
is counted at the ceiling.

**The model.** `model` has the folder and the content hash once the run has stored it.

**The end.** `end.message` says how the run ended. `end.reason` names what
ended it. After an abort `end.stopped_at` says how far into its frame the station was.

**What was broken off.** A stop takes the drives down in the frame length that is playing, and an abort ends it. That frame is counted
in the time and the exposure and nothing is measured on it: it would read the article low. So a burst or a survey that did not run to its
planned end is never a level's or a survey's finished reading. It is left out of the model, and the record says so:

- **A burst** is in `bursts` with `outcome.what` `stopped`. Its `outcome.message` says who stopped or aborted it, or that a protection or a fault
  did, and after how many seconds. `time_s` is its true length and `highest` the reading nearest to its limit, up to the last block of samples the run was given.
  `reached_db` is the entry level it was at, and `verdict` is null.
- **A burst that had passed its limit** by then is `cut` instead and leaves its hold, whoever ended the run. A reading is past its limit when it is over by more
  than its scatter: about 10 dB for one frame length alone, less for more of them, and less when the drive shows that the article changed.
- **A burst cut on a limit by itself**, with no stop, can leave a level of what it measured before the cut. It is `cut` in the record, with its length, and
  not completed.
- **A survey** gives no reading. `end.message` names it and its length, and its time and exposure are counted.

**The closing survey.** An article that softens with level can take a while to come back after the
top level. A closing survey that does not match the opening one is therefore taken again until one
does, for up to 300 seconds of drive in all (three surveys at least) and within the exposure budget.
A run whose article does not match can thus take five minutes longer. The first one enters at 12 dB and
6 dB under the survey's level, and that time counts in the 300 seconds.
When the next level up would pass a response limit it stays where it is: `closing.stage_db` is then -12 or -6 in
place of 0, and the message says so. One that is cut holds the run (`survey_over_limit`) once the article has rung
down. The repeats are at the survey's low level, they count toward the exposure budget, and each of them is in the stored model's
exposure table. `closing.message` says what they came to. `closing.surveys` says how many were taken
and `closing.after_s` how many seconds after the climb the last one began.

| `closing.verdict` | Label | Meaning |
|---|---|---|
| `current` | Unchanged by This Run | The last survey matches the opening one. When it took several, the message says how long the article needed |
| `coming_back` | Not Back Within the Time Allowed | None matched. The article moved toward what it was, or the exposure budget ended the wait early. Let it rest and survey it again |
| `different` | Different at the End of the Run | None matched in all the time allowed, and the article did not come nearer in it. A low-level survey later will show whether it recovers |
| `came_back` | Came Back After N min | A survey taken again after the run matches the opening one |
| `not_judged_setup`, `not_judged_burst` | Not Judged | An input or a drive changed, or the averages scatter as much as the difference read |

For an article that differs, `closing.size` is `drifted` or `changed`: how large the difference is
against the two gates. No verdict names a cause. An article that recovers slowly and one that is changed for good can read
alike for as long as the closing surveys run.

**A gauge that is set aside.** A gauge that fell out, came loose or lost its cable reads low, and that says
nothing of the article. A closing survey does not count a gauge that reads more than
`levels.gauge_drop_db` (10 dB unless set) under what the opening survey predicts for the same drive, and
that much under the others as well, or that reads only its noise floor while the others do not. When
every gauge falls together none is set aside. `closing.set_aside` names each one with how far it fell, and
the message says so.

- When the other gauges differ from the opening survey, the verdict is theirs.
- When they match, the run is Not Judged, since nothing is known of the article at the gauge set aside. The
  survey is not repeated for the gauge's sake.
- A gauge set aside stays out for the rest of that run's closing surveys. A survey taken again starts with every gauge.

A resonance seen by one gauge alone can move out of the band and look the same. Check the gauge first,
then survey again.

**Surveying again.** `model_finder.survey_again` takes one more low-level survey of a finished run's
article and compares it with the opening one. It is for a run whose closing survey did not match, while
`closing.may_survey_again` is true, and a person has to ask for it. Leave the article mounted as it was,
give it time, and ask as often as needed. The drives come on as soon as it is asked for. It can be
stopped or aborted like a run.

- One that matches moves the reading to Came Back After N min, counted from the end of the run. The
  reading the run ended with stays in `closing.original`.
- One that does not match is kept as Still Different After N min and changes nothing else.
- Each is in `closing.again`, with its drive in the exposure, and is appended to the log in the run's
  folder. The model says in `climb.closing_state` how the closing surveys read when it was stored, and
  that is not changed later.
- The channel table must be as it was for the run. Configuring, resetting or clearing the run, or closing the
  service, ends the chance to survey it again.
- The simulator starts afresh for each survey, so a simulated article is always found rested.

## Holds

A held run has its drives at zero. It does nothing until a person releases it, for as long as that
takes.

| `hold.what` | Why | `continue` | `end_climb` |
|---|---|---|---|
| `not_repeatable` | The two opening surveys differ by more than the gate | Accepts them and climbs | Goes to the closing survey |
| `abrupt` | The last step changed more than a smooth level dependence explains | Goes to the next level | Goes to the closing survey |
| `not_judged` | The averages of the last step scatter too much to judge it | Goes to the next level | Goes to the closing survey |
| `far_over` | A burst read far over a response limit | Goes to the closing survey: no higher level is played | The same |
| `limit_gauge` | A limit gauge read far under its prediction | Goes to the closing survey: no higher level is played | The same |
| `control_gauge` | A control gauge with no limit of its own read far under its prediction | Goes to the closing survey: no higher level is played | The same |
| `not_reached` | A level was tried as often as allowed | Goes to the closing survey | The same |
| `overloaded` | An input overloaded, or gave a reading that is not a number | Plays the part again | Goes to the closing survey |
| `survey_over_limit` | A survey passed a limit | Plays the part again | Goes to the closing survey |
| `earlier_hold` | A run before this one was held on one of these channels, or the service's register of holds cannot be read, and no person has acknowledged it | Acknowledges it and starts the run, from the noise floor | Not offered: nothing has been driven |

`hold.actions` says which of the two the run takes now. `end_climb` is not offered until both opening
surveys are measured, since there is nothing yet for a closing survey to be compared with. It is not
offered in the closing survey either, since the climb is over by then: `continue` takes that survey again,
and `model_finder.stop` ends the run with the levels it has, without a closing survey. The reason
a person gives is kept with their name, in the log and the record, and in the stored model.

**The register of holds.** A hold follows the station's channels, not the run. The control service keeps it
under its data root, in `model_holds/`, in one register with the holds of the runs that start from a stored model
(`docs/article-model.md`, "The register of holds"). So:

- Every hold of a Model Finder run is entered there on the run's controls, limit channels and drives, as soon as the
  engine has decided on it. A stop, an abort, a lost connection, a failed record or the end of the service after that
  does not undo it, also while the article rings down and the state is still `running`. `end.message` and the log then say what the hold was for.
- A burst that was cut on a limit is no hold when the climb can go on lower by itself. When the run ends before a later burst was played to
  its end, or its closing survey was measured, the cut is entered as a hold.
- A hold is on the channel, not on the row's number. On the simulator that is the row's place among the enabled inputs
  or drives, which decides what it is played on. Numbering the rows anew does not lead round it.
  `model_finder.release` acknowledges it, with the reason. A run that is stopped or aborted at a hold leaves it open, and
  `end.message` says so.
- The next Model Finder run that uses one of those channels holds as `earlier_hold` after its start and before any
  drive. So does a MIMO Random run in Step or Start at Level from a stored model, after its check.
- The other way too: a hold that a check of a stored model raised holds the next Model Finder run on its channels.
- Before anything is driven the service proves that the register can be written: it writes a file there and reads it back. It does so at `arm`,
  again at `start`, at `release` and at `survey_again`. While it cannot, they are refused `model_hold_not_recorded`, and nothing is driven. The next
  `start` of a run that is still armed tries again.
- A register that fails later, in a run, cannot undo a hold. The run is held all the same, and `end.message` says that the hold was not
  written. The service keeps it in memory, tries to write it every two seconds for as long as it runs, and once more when it is shut down.
  The log of the shutdown names a hold that could not be written then.
- **What remains.** A service that is killed, or a computer that loses its power, while a hold waits in memory loses that hold. The next
  run does not know of it. After a crash, before the next run, look at the last run's folder under the records: a `run.json` that is not `complete`, or a log
  with `held`, `A hold was raised` or `the hold is not in the service's register of holds yet`, means that a person has to look at the article and its gauges first.
  Check too that the disk of the data root has room and can be written.
- A survey taken again is not held for an open hold. It plays a survey only, and it is how a person looks. One that is cut on a
  limit, or overloads an input, leaves a hold of its own.

## The Gauges the Climb Relies On

A gauge with a response limit protects the article only while it works. A control gauge shapes every level and
counts the exposure, so when it reads low the next level drives the article harder to make up for it. The service checks both:

- **In the opening surveys.** A limit gauge that reads only its noise floor ends the run before any
  burst is played: `failed`, reason `limit_gauge`. Check the gauge, its cable and its input and run
  again, or take it out of the limits. Only a person may take it out, and the next run's log says who did.
- **After every burst.** The power over the band of each control and limit gauge is compared with two predictions for the drive as it was
  played: the one from the levels before it, which shows a fall in one step, and the one from the opening survey, which shows
  every fall since then together. The margin is `levels.gauge_drop_db` for both (10 dB unless set, 3 to 20; `limit_gauge_drop_db` is its older name).
  A gauge past it, or in its noise floor, holds the run and no higher level is played. The run then ends `climb_ended`,
  reason `limit_gauge` or `control_gauge`. The margin is in the plan and in the record.
- **Against the other gauges.** A gauge is only named when it also reads that much under the middle one of the others, monitors
  among them. When all of them fall, it is the article. A gauge with no other beside it is named when its middle line is that far under
  as well as its power, since a fault takes every line down and a resonance that moves takes a few. A limit gauge is held for a fall in one step whatever the others did.
- **What is done without it.** A burst in which a control gauge fell gives no level to the model. Its exposure is counted again from the controls that
  are left. When none is left, it is counted from what the gauge read, raised by as much as it fell. A gauge in its noise floor is counted from what the opening survey
  predicts of the drive, and so are later surveys. The log and the model's notes say so. The closing survey sets the gauge aside when it still reads low.
- **A burst that is stopped** is looked at as well, once it has measured its first entry level, so that the next run does not take the gauge for sound.

What is not watched:

- **A fall within the margin.** With 10 dB, a control gauge may read up to 10 dB low without a hold. The article is then driven up to 10 dB
  harder than the levels say and the exposure is counted up to ten times too low. A limit gauge may let the article go as
  much over its limit. In one simulated climb of seven levels a control gauge fell 9 dB once: no hold was raised, every level was played, and 10.35 s of
  exposure were counted against 11.58 s in the same climb with a sound gauge. The margin can be set from 3 to 20 dB. A lower one
  narrows this; it can hold for a resonance that moves far.
- **A fall inside a burst** is seen when that burst ends, not before. The limits are watched all through it by the gauges that work.
- **A fall in part of the band.** With one gauge alone, a fall over less than half the lines is not named.
- **Gauges that fall together.** A shared cable or supply that fails reads like an article that answers less. The step's verdict may still hold it.
- **A gauge that reads high.** It makes the climb gentler, or cuts it at its limit.
- **A monitor gauge** that falls holds nothing. The closing survey names it.
- **A gauge that was wrong from the start.** The opening surveys find one that is silent, or a control 30 dB under the others.

This is a check on the gauge, not on the article. A resonance that moves out of the band can also make
one gauge read low, so look at both before the next run.

## Stopping

- **Stop** ramps the drives down 40 dB, over one second or one frame, whichever is shorter. The run
  then ends. No closing survey is played. A model is stored when both opening surveys are measured.
- **Abort** takes the drives to zero at once with the station's emergency stop. No model is stored.

Any connected screen may do either, at any time, whoever holds control. The ramp of a stop begins at
the next block of drive the engine makes, 256 samples at most, inside a frame as well as between two.
Between bursts nothing is driven, and the run ends once the engine has worked out the next one. An
abort does not wait for that work. A station that holds drive of its own plays that out first; on
hardware that time has not been measured.

The service's own safe stop, when the controlling client is lost, is a stop. So is closing the
service; if the run has not ended ten seconds later it is aborted.

### As a Step of a Series

`model_finder::caller` runs a configured Model Finder as one step of something larger, inside the
service. `find_model` arms it, starts it, waits for its end and gives the model, or says that it was
held, stopped or failed. `CallerStop` is made before the step and may be used from any thread, before
the run is armed, during it and after it. It acts as a person's stop does, from the next block. A run
that comes to a hold is ended there, since the caller cannot look at the article; the levels measured
are stored.

## Who May Do What

| Verb | An Agent |
|---|---|
| `status`, `config`, `log`, `frf`, `burst`, `live` | May read |
| `validate`, and `configure` with `dry_run` | May plan |
| `configure`, `reset`, `clear` | May, at the level that prepares tests |
| `arm`, `start` | May, at the level that runs tests and with the run approved |
| `stop`, `abort` | May at every level, while it holds the seat |
| `release`, `set_ceiling`, `set_protection`, `survey_again` | Refused `person_only`, at every level |

An agent's `configure` is also refused `protected_setting` when it would change what a person has
configured in a drive's ceiling, abort or peak, a response limit, the climb's ceiling, the growth cap,
the drop a gauge may show or the exposure budget, or when it would go over a ceiling a person had set by hand. That holds after an agent's `clear` too,
until a person configures or clears.
`docs/agent-seat.md` explains the levels.

## Refusals

| `reason` | When |
|---|---|
| `simulator_only` | `arm`, `start`, `release` or `survey_again` with hardware selected |
| `person_only`, `protected_setting` | An agent asked for what is a person's |
| `config_invalid` | The configuration has errors, or the channel table changed since it was accepted. `detail` has each |
| `ceiling_needs_person` | A configuration asks for a ceiling over 75 percent. It is an error of the check |
| `plant_unknown` | The simulator has no structure for the table's gauges and drives. It is an error of the check, on `config.channels` |
| `not_configured`, `wrong_state` | The verb does not fit the run's state |
| `run_active` | Another test is live, or this one is |
| `arm_refused` | The station or the law could not be opened |
| `record_unwritable` | The run's record could not be started, so nothing is armed |
| `ending` | A stop or an abort is already under way |
| `nothing_to_survey` | A survey again of a run with no closing survey, or whose article matches the opening one |
| `nothing_measured`, `no_such_channel`, `no_such_burst` | A spectrum that does not exist was asked for |

A run that has started can also end by name, before its climb. Its `end.outcome` is then `failed`, the
drives are at zero, no model is stored, and `end.message` says what to check:

| `end.reason` | When |
|---|---|
| `poor_coherence` | The gauges do not follow the drives in the first survey: its median coherence is under one half |
| `limit_in_noise` | A gauge's noise is too near its limit for the limit to be watched |
| `limit_gauge` | A gauge with a response limit reads only its noise floor in an opening survey |
| `control_gauge` | A control gauge does not answer the drives, or reads far too low |
| `survey_too_low` | The survey did not reach its level |
| `law_failed`, `not_worked_out`, `station_failed` | The control law, the arithmetic or the station failed |

A climb that ends early has a name as well: `exposure_budget` or `most_bursts` for `budget`,
`drive_ceiling`, `response_limit` or `shaker_rating` for `refused_level`, `ended_at_hold`, `far_over`,
`limit_gauge` or `control_gauge` for `climb_ended`, and `not_reached` for a `completed` run that went on without its top level.

A run whose folder is deleted, or can no longer be written, ends `failed` with the reason
`record_incomplete` at any point. Its drives are ramped down and no model is stored. `end.message` and
`record.problem` say what failed, and `exposure` still has everything that was driven: note it by hand,
since the folder may not have it.

## Where It Runs

Model Finder runs only with the simulator selected. With any other station, real or a driver's
simulated devices, `arm`, `start`, `release` and `survey_again` are refused `simulator_only`. No configuration,
protection, flag or option changes that. Configuring and validating still work, and the check says
under `runs_here` that this station may not run it.

The reason is that the over-test experiment failed on two machines: on simulated structures with steep, lightly damped
resonances a burst stood 10 dB or more over a limit for 12 and for 36 seconds. `docs/model-finder.md`
states what must be true before the gate can change, and what is not proven. The gate is one function, `model_finder::simulator_only` in
`crates/sds-control/src/model_finder/mod.rs`, called by every one of those verbs and again on the
station once it is opened.

**The fault hook** is for tests of the safety behavior and for nothing else. In a debug build, and with the simulator
as the station, the variable `HERTZFORGE_SIM_FAULT_FILE` names a file, `{"input": 1, "gain": 0.1}`, and while the file is there that one
input reads that many times what the simulator gives. A test can so bring about a dead gauge, a cut or a hold. It changes what is read and
never writes a drive; the engine acts on the false reading as it would on a real one, under the same ceilings and protections. A release build does not
contain it (compiling it into one is an error), and in a debug build any station but the simulator is given back untouched.

## The Run Record

A run writes a run folder like every other test, and `docs/run-folder.md`, "What a Model Finder Run
Saves", lists its files. In short:

- the channel table, the station and its devices, the configuration as accepted, and the plan;
- the ceiling and the protections in force, with who changed them, when and why;
- every input as measured and every drive as played, for the whole run;
- a record of every burst: its level, prediction, measurement, verdict and limits;
- the timeline: each part, burst, hold, release and stop, with who asked;
- the exposure, how the run ended, and the model's folder and hash;
- the model itself, in `model` inside the run folder (`docs/article-model.md`).

The model says how it was made (`model_finder`) and names the run. The analysis side opens the folder
as a random vibration run with its channel table and setup, and it converts to an `.hforge` file as
any other run does. The converted file has the model's identity and hash, not the model's own files:
keep the run folder for those.

## The Frame

A frame is a power of two from 64 to 1,048,576 points. Any other length is refused.

A frame may be shorter than the station's delay: the delay is found on a stretch of samples of its
own, however short the frame. There is no separate refusal for a short frame. When the delay is too
long to be found the first survey does not follow the drives, and the run ends `poor_coherence`.

## Changes to the Messages

What a client written for the first version of these messages has to change. Each is described above or in
`schema/PROTOCOL.md`.

| Where | Was | Is |
|---|---|---|
| Verb | | `model_finder.survey_again`, parameters `{}`, a person's, from `finished` while `closing.may_survey_again` is true. The button is Survey Again |
| Refusal | | `nothing_to_survey`, for that verb |
| `part`, and `part` of an entry in `surveys` | | `survey_again`: the state goes `starting`, `running`, `finished` again |
| `closing.verdict` | `drifted`, `changed` | `different`, with `closing.size` `drifted` or `changed` |
| `closing.verdict` | | `came_back`, after a survey taken again |
| `closing.label` | Still Coming Back | Not Back Within the Time Allowed (`coming_back`) |
| `closing.label` | Drifted, Changed by This Run | Different at the End of the Run |
| `closing`, new members | | `size`, `set_aside`, `original`, `again`, `may_survey_again` |
| `closing.again` entries | | Verdict `not_measured` besides the others. Labels Came Back After N min, Still Different After N min, Not Measured, Not Judged |
| `closing.surveys` | Up to 6 | Up to 300 seconds of drive, three surveys at least |
| `surveys[].stage_db`, `closing.stage_db`, `closing.original.stage_db`, `closing.again[].stage_db`, always there | | The level the survey was taken at under the opening one's, dB: 0, -6 or -12. Under 0 the message says so |
| `hold.what` `survey_over_limit` | At the cut | After the ring-down, up to a dozen frame lengths later. The state is `running` until then |
| The plan's closing survey row, `clock.left_s` | | With the entry levels of the closing survey |
| `protections.measured_limit.settings`, new members, always there | | `quick_db` (3) and `frame_db` (5), dB: the cut on few frames and the cut inside a frame length. Neither can be set through the protocol |
| A burst's `outcome` `cut`, its `highest` and `time_s` | At the end of a frame length | A burst can be cut inside a frame length: `highest.frames` can then be 1. The exposure still counts the frame length whole |
| `hold.what` | | `earlier_hold`: the next run on channels where a run was held and nobody acknowledged it. Before any drive; only `continue`, which acknowledges it |
| Refusal | | `model_hold_not_recorded`, for `arm`, `start`, `release` and `survey_again`, while the register of holds cannot be written |
| A burst's `outcome.message`, `stopped` | It was stopped before its level was measured | Says who or what ended it and after how many seconds. `highest` is there too |
| `end.message` | | Names a survey that was not finished, with its length |
| `end.message` | | Says that the hold stays open, when the run ended at one that nobody released |
| `hold.what` | | `limit_gauge`: `continue` goes to the closing survey, as after `far_over` |
| `end.reason` | | `limit_gauge`, with `failed` or `climb_ended`; `record_incomplete`, with `failed`, or with the outcome of a stop, an abort or a trip that came first |
| `released`, always there | Only in the record | A list, empty before the first: `hold`, `asked_db`, `action`, `reason`, `by`, `at_unix` |
| `model.reached_db`, always there | | The highest response measured. `model.highest_db` is the highest level asked for: show the reached one as reached |
| `end.message` | The climb ended LEVEL, the highest level reached | The climb ended with the level LEVEL, the highest that was measured |
| `resonances[].by_level` | An entry at every level | Only the levels it was found at, inside the measured band |
| `record.problem` | | Also says that the folder is gone, or that a survey taken again is not in the log |
| `plan`, new members | | `longest_s`, `limit_gauge_drop_db`, `gauge_drop_db` |
| `hold.what`, `end.reason` with `climb_ended` | | `control_gauge`: `continue` goes to the closing survey, as after `limit_gauge` |
| Setting | | `levels.gauge_drop_db`, 10 dB unless set, 3 to 20. `levels.limit_gauge_drop_db` is its older name |
| `estimation.n_pts` | From 64 | 64 to 1,048,576. Every number but the seed is under 2^53 |
| Error of the check | At the arm | `plant_unknown`, field `config.channels`: the simulator has no structure for the table. It now has one for 1 by 1 and 2 by 1 |
| `clock.left_s` | One closing survey | The most its repeats may still take, once one did not match |
| A tripped drive's message | Three decimals | Four |
| The log | | An entry of kind `survey_again` in the run's folder. An `operator` entry with action `limit_removed` when a person takes a limit gauge out after it was dead |
| The stored model | | `climb.closing_state` (`unchanged`, `not_back`, `different`, `not_judged`); a hold's note ends with who released it; a level lists only the resonances found in it; `climb.protections.measured_limit` may have `quick_db` and `frame_db`; a closing survey held under its level has a note |

## What Is Not Built

- Hardware. See Where It Runs.
- Sine surveys that look at one resonance in detail.
- Bursts of short pulses.
- Filling in another test's setup from a finished run. A stored model is loaded by its own test type,
  as `docs/article-model.md` describes.
- The drive each level will take, before the opening surveys: there is no model to predict it from.
- Running it from the Python client's `run_module`; its verbs can be called one by one.
