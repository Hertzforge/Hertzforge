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
   `channels.limits`. Every other enabled input is measured and stored with the model.
2. **Configure** (`model_finder.configure`). The configuration names the controls and drives, the
   frame, and the series of tests the model is for. With `dry_run` it is judged and not kept. The
   answer has the check and the plan.
3. **Change what is a person's**, if wanted: the ceiling (`model_finder.set_ceiling`), the
   protections (`model_finder.set_protection`) and the last burst with narrow dips
   (`model_finder.set_narrow_dips`). Each needs a reason.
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
`plan.ceiling_s` are the totals. The noise floor, the added half steps and a level tried again are
not planned. The drive each level will take is not in the plan: it is known only once the survey is
measured, one burst at a time, from `next`.

**The article.** `identity` has the design, with its part number when one was given, and the unit. It
is in every state, so it is there at the end when no model was stored.

**The clock.** `clock.elapsed_s` is the time since the start, holds included. The state goes out a few
times a second at most and not at all during a hold, so count on from `clock.started_unix` between
states. `clock.driven_s` is the time the drives were on and `clock.left_s` the drive still to come,
with the half steps the run has added.

**The burst that is playing.** `playing` has its level, which of its entry levels it is at, the frames
averaged and to come, the reading nearest to a cut, and its prediction. `level_db` is the level at
this moment, for a half step as for any other. `upcoming` lists the bursts after it.

**The next burst.** `next` is its prediction: every gauge, every drive as a share of its ceiling, and
every shaker rating. It is there only between two bursts, since the burst that is playing will change
the model. The same figures are in `playing.predicted` once it plays.

**Live spectra.** `model_finder.live` has the running average of one gauge, with what was asked, what
was predicted and the limit, during the surveys and the bursts. It answers `nothing` when nothing
plays. `model_finder.frf` has the second opening survey and the closing one under `surveys`.

**The last burst with narrow dips.** `narrow_dips` says whether it is on, with its settings and who
turned it on. It is off unless a person turns it on.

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
configured it is three times the plan.

**The model.** `model` has the folder and the content hash once the run has stored it.

**The end.** `end.message` says how the run ended. `end.reason` names a survey the measurement could
not use. After an abort `end.stopped_at` says how far into its frame the station was.

## Holds

A held run has its drives at zero. It does nothing until a person releases it, for as long as that
takes.

| `hold.what` | Why | `continue` | `end_climb` |
|---|---|---|---|
| `not_repeatable` | The two opening surveys differ by more than the gate | Accepts them and climbs | Goes to the closing survey |
| `abrupt` | The last step changed more than a smooth level dependence explains | Goes to the next level | Goes to the closing survey |
| `not_judged` | The averages of the last step scatter too much to judge it | Goes to the next level | Goes to the closing survey |
| `far_over` | A burst read far over a response limit | Goes to the closing survey: no higher level is played | The same |
| `not_reached` | A level was tried as often as allowed | Goes to the closing survey | The same |
| `overloaded` | An input overloaded | Plays the part again | Goes to the closing survey |
| `survey_over_limit` | A survey passed a limit | Plays the part again | Goes to the closing survey |

`hold.actions` says which of the two the run takes now. `end_climb` is not offered until both opening
surveys are measured, since there is nothing yet for a closing survey to be compared with. The reason
a person gives is kept with their name, in the log and the record, and in the stored model.

## Stopping

- **Stop** ramps the drives down 40 dB, over one second or one frame, whichever is shorter. The run
  then ends. No closing survey is played. A model is stored when both opening surveys are measured.
- **Abort** takes the drives to zero at once with the station's emergency stop. No model is stored.

Any connected screen may do either, at any time, whoever holds control. A stop takes effect at the
end of the drive already handed to the station, one frame at most, and between bursts once the engine
has finished working out the next one. An abort does not wait for that work.

The service's own safe stop, when the controlling client is lost, is a stop. So is closing the
service; if the run has not ended ten seconds later it is aborted.

## Who May Do What

| Verb | An Agent |
|---|---|
| `status`, `config`, `log`, `frf`, `burst`, `live` | May read |
| `validate`, and `configure` with `dry_run` | May plan |
| `configure`, `reset`, `clear` | May, at the level that prepares tests |
| `arm`, `start` | May, at the level that runs tests and with the run approved |
| `stop`, `abort` | May at every level, while it holds the seat |
| `release`, `set_ceiling`, `set_protection`, `set_narrow_dips` | Refused `person_only`, at every level |

An agent's `configure` is also refused `protected_setting` when it would change what a person has
configured in a drive's ceiling, abort or peak, a response limit, the climb's ceiling, the growth cap
or the exposure budget, or when it would go over a ceiling a person had set by hand. That holds after an agent's `clear` too,
until a person configures or clears.
`docs/agent-seat.md` explains the levels.

## Refusals

| `reason` | When |
|---|---|
| `simulator_only` | `arm`, `start` or `release` with hardware selected |
| `person_only`, `protected_setting` | An agent asked for what is a person's |
| `config_invalid` | The configuration has errors, or the channel table changed since it was accepted. `detail` has each |
| `ceiling_needs_person` | A configuration asks for a ceiling over 75 percent. It is an error of the check |
| `not_configured`, `wrong_state` | The verb does not fit the run's state |
| `run_active` | Another test is live, or this one is |
| `arm_refused` | The station or the law could not be opened |
| `record_unwritable` | The run's record could not be started, so nothing is armed |
| `ending` | A stop or an abort is already under way |
| `nothing_measured`, `no_such_channel`, `no_such_burst` | A spectrum that does not exist was asked for |

A run that has started can also end by name, before its climb. Its `end.outcome` is then `failed`, the
drives are at zero, no model is stored, and `end.message` says what to check:

| `end.reason` | When |
|---|---|
| `poor_coherence` | The gauges do not follow the drives in the first survey: its median coherence is under one half |
| `limit_in_noise` | A gauge's noise is too near its limit for the limit to be watched |
| `control_gauge` | A control gauge does not answer the drives, or reads far too low |
| `survey_too_low` | The survey did not reach its level |

## Where It Runs

Model Finder runs only with the simulator selected. With any other station, real or a driver's
simulated devices, `arm`, `start` and `release` are refused `simulator_only`. No configuration,
protection, flag or option changes that. Configuring and validating still work, and the check says
under `runs_here` that this station may not run it.

The reason is that the experiment which shows how far a worst line can go over its limit has not yet
been repeated independently. The gate is one function, `model_finder::simulator_only` in
`crates/sds-control/src/model_finder/mod.rs`, called by every one of those verbs and again on the
station once it is opened.

## The Run Record

A run writes a run folder like every other test, and `docs/run-folder.md`, "What a Model Finder Run
Saves", lists its files. In short:

- the channel table, the station and its devices, the configuration as accepted, and the plan;
- the ceiling, the protections and the last burst with narrow dips in force, with who changed them,
  when and why;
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

A frame may be shorter than the station's delay: the delay is found on a stretch of samples of its
own, however short the frame. There is no separate refusal for a short frame. When the delay is too
long to be found the first survey does not follow the drives, and the run ends `poor_coherence`.

## What Is Not Built

- Hardware. See Where It Runs.
- Sine surveys that look at one resonance in detail.
- Bursts of short pulses.
- Filling in another test's setup from a finished run. A stored model is loaded by its own test type,
  as `docs/article-model.md` describes.
- The drive each level will take, in the plan. It is predicted one burst at a time, after the survey.
- Running it from the Python client's `run_module`; its verbs can be called one by one.
