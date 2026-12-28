# Running a Test Series by Rules

A test series is a list of tests on one article and one setup, with a policy that says what may be
changed to suit the article. A person signs it. The runner then has the article measured, has each
test tailored to the measurement, checks the article before and after every test, and runs the
tests. It uses no AI. Every choice it makes is a rule in the table below, and wherever no rule lets
it go on, it stops for a person.

Its answer to a change in the article is graded. A large change, or a resonance that has come or
gone, always stops for a person, and so does a gauge moved, added or missing. What a small one does
is a term of the series that a person signs ("The Terms a Person Signs").

## What Is Built

The rules are a library, `crates/sds-control/src/series/`. It decides and carries nothing out. The
control service carries the steps out, on the simulator, for MIMO Random tests, and serves the methods
and the event of `schema/PROTOCOL.md` ("Series Run by Rules"). A test of the service runs a signed
series of two tests from a stored model to its end, and one stopped by a structure changed between them.

A person builds a series on the board from saved setups ("Building a Series"), or another program writes
its folder.

Not built: Model Finder and the tailoring themselves, which are read from a prepared folder ("What Is
Prepared"); tests of any other module; and a signature that covers a range of setups rather than the
exact ones. A series marked `HARDWARE` is refused by name, and so is any series while a
hardware station is selected.

The library sits beside the sequence code (`sequence.rs`) and uses it. The signed tests are put in a
sequence file and read by the sequence reader. Setups are named by the digest approvals use, recipe
verdicts are judged by the function that judges a sequence's `confirm` step, and a check is an entry
of the model's ledger (`docs/article-model.md`).

## What a Series Holds

The runner takes one JSON object, `hertzforge-series-run/1`:

| Member | Content |
|---|---|
| `name` | The series' name |
| `series` | The test series, whole, in the form `hertzforge-test-series/1`; the Specify workspace now writes `hertzforge-test-series/2` |
| `policy` | The tailoring policy (`hertzforge-tailoring-policy/2`), whole |
| `source` | `SIM` |
| `design`, `unit` | The article's design and the unit's serial number |
| `model` | `{"find": {"setup", "ceiling_percent"}}` to measure the article, or `{"stored": {"content_hash"}}` to use a stored model |
| `on_drifted` | `step` or `person`: what a Drifted check that raises no alarm does. A series that does not say is read as `person` |
| `on_compared` | The same for a Compared Only check, on a second unit or a re-mounted setup |
| `run_by` | `runner`, or left out. A series marked `person` is refused |
| `identity` | What is on the station, as a run's own model load takes it (`schema/PROTOCOL.md`): `design`, `unit`, `fixture`, `mounting`. Left out: the design's name and the serial number alone |
| `tests` | One for each test of `series`, in its order: `name`, `module`, `setup` (untailored), `start_mode` (`compare`, `step` or `at_level`), `issued` (the reference at each control gauge, as issued) and `recipes` (those that judge the run, each `name`, `version`, `digest` and its `parameters`) |

A test whose series states pass conditions and that names no recipe is refused: nothing would judge
them. The conditions in the test series are words for a person; the recipe's parameters are the same
conditions for the rule ("Judging a Run"), and both are under the first signature. Only a MIMO Random setup may be changed by tailoring. A test of any other module runs on its
setup exactly as signed.

A MIMO Random setup must hold for review (`identification.review`, which is on unless a setup turns
it off): the hold is where the series' rules decide on the check before the test drives anything
more. A series with one that does not is refused, `no_review_hold`.

A policy with a band that does not go from a lower frequency to a higher one, or with a bound below 0, is
refused, `bad_policy`: such a band holds nothing, and a band for no notch would let every notch by.

Its schedule must step its levels by itself (`schedule.mode` `auto`, the default). One whose levels a
person steps is refused, `manual_levels`: in a series nobody would.

A setup whose pre-run checks warn is not started: the series stops at that test's check (`before_failed`)
and the reasons are the warnings. One to look for before signing is a limit gauge whose abort margin is
inside the scatter of its own averages, such as 3 dB with 16 frames a loop.

Each level it states has a time above 0 s, or it is refused, `no_level_time`: a run without a time at full
level goes on until somebody stops it.

The formats `hertzforge-test-series/2` and `hertzforge-tailoring-policy/3` will carry these terms
themselves. They are not read yet and are refused by name. The hashes of a specification, a
derivation and a revision are Specify's: they are compared as text and never worked out here.

## What Is Prepared

`series.load` names a folder in the service's data folder:

| File | Content |
|---|---|
| `series.json` | The object above |
| `model/` | The stored article model, with its ledger beside it (`docs/article-model.md`) |
| `revisions/1.json`, `2.json` and on | The tailored revision of each test, in the series' order |
| `plan.json` | For a series built on the board: the plan it was made from |
| `model_finder.json` | For a series that has the article measured: `{"closing": <verdict>}`, or `{"abrupt": <words>}`. Without a closing verdict there is no closing check |

The folder stands in for two parts that are not built. Nothing is measured and nothing is tailored: a
revision made for another model is refused, not made again. The real parts take its place behind one
interface, `SeriesParts` in `series_parts.rs`, and must give:

- **Model Finder**: from the setup and the ceiling in the series, a stored model folder with its ledger,
  and the verdict of its closing check; or the words of an abrupt step; or how it ended. It must keep to
  the ceiling itself, and answer the series' stop.
- **Tailoring**: from a test and a model's hash, the revision (`revision`, `issued_sha256`,
  `specification_sha256`, `derivation_sha256`, `model_hash`, `level`, `controls`, `control_law`,
  `changes`, `outside`) with the module's whole `setup`; and the same revision again, as it is then,
  each time it is read before a test.

## Building a Series

A person makes a series on the Series board, under **Build a Series**, with no agent and no file written
by hand. Building plays nothing and signs nothing: the series is made in a new folder of `prepared/` in
the service's data folder, loaded, and waits for its first signature like any other.

![A series being built](screenshots/series-builder-light.png)

1. **Name it**, and choose the **article model** it starts from. The board lists the models in the
   data folder. To make one, run a MIMO Random test on the article and choose Store as a Model while it
   holds a level or once it has ended, with a new folder inside the data folder, whose path the board gives. The serial number on the table is the model's own until another is typed. For another unit
   the checks can only compare, and the board says so.
2. **Add tests.** A test comes from a MIMO Random setup: one saved in the project, the setup of a run
   in the project, or the one on the MIMO Random screen. For an issued specification, fill that screen's
   setup from it with Seed From Project and add the setup; the specification's name and its checksum come with
   it. Up, Down, Copy and Remove put the list in order. A setup whose levels a person steps, or with no time
   at full level, is shown as one that cannot be used, and why.
3. **For each test**, give its specification's revision, how it starts, and what passes it: the share of the
   lines inside the alarm lines, optionally for what share of the time and for how long at full level, how far
   over its limit a limit gauge may read, and whether an alarm fails it.
4. **When something is found**: what a check that reads Drifted or can only compare does, and who gives
   the second signature.
5. **Limits**: how near each gauge's limit the predicted response may come and how near each drive's
   ceiling the predicted drive, and who answers for them.

Every term starts at its cautious value and every pass condition at its strictest. Nothing optional is
chosen for you, and what only a person can know starts empty. The line beside **Build and Load the Series**
says the next thing that is wanted. The control service reads each setup as you add it, and what would keep it
out of a series stands under the test: the line says that the series is ready only once every setup is
read and nothing stands against one.

A series does not take every setup that MIMO Random runs. It starts no test whose checks before the run
warn, so a setup that controls more gauges than there are drives, whose reference the drives cannot make at every
line, is run by itself. So is one that controls motions worked out from several gauges together, such as table coordinates.

A series built here is not tailored: its policy allows no change, each test is driven as its setup says,
and a prediction over a limit stops for a person.

**Save the Plan** writes the whole plan with its setups to a file, and **Load a Plan** reads one back. A
plan is not a signed series and holds no signature. One with a member the software does not know is refused
by name. The board keeps the plan while you work elsewhere, and after a reload.

## The Terms a Person Signs

These are the words a person is shown. The service sends them (`to_sign.terms`), so every screen shows
the same ones.

- **`on_drifted: step`.** "If the low-level check before or after a test reads Drifted (the response
  has moved by more than the lower gate and less than the upper gate, with no alarm), the series goes
  on without a person. The test that follows does not start at level: it starts from the stored model
  and climbs its own start-up schedule under its own control and aborts. The stored model is not
  changed. The reading, its worst band and its worst gauge are recorded."
- **`on_drifted: person`.** "A Drifted reading stops the series for a person, who may go on (in Step),
  repeat the check, leave the test out, or end the series."
- **`on_compared: step`.** "If the unit on the table is not the unit the model was measured on, or the
  setup was not declared untouched since, the check can only compare and gives no verdict. With no
  alarm, the series goes on without a person, and every test starts from the stored model and climbs
  its own start-up schedule. No test starts at level."
- **`on_compared: person`.** "A compare-only check stops the series for a person, who may go on (in
  Step), repeat the check, leave the test out, or end the series."

Whatever the terms say, the series stops for a person when a check reads Changed; when it raises an
alarm (the reading over the upper gate, one gain that explains the difference, one gauge that
differs from the rest, or a resonance that has come or gone); when an earlier hold on the setup is
still open; when a gauge has moved, been added or is missing; and when a check cannot be
judged twice running. After a test there is no test left to leave out, so that release is not offered.

A test's `start_mode`:

- **`compare`.** The model is checked and shown, and the test identifies the system itself in its usual
  way. The model takes no part in the control.
- **`step`.** The stored model is the test's starting identification. The test climbs its own start-up
  schedule. Allowed after a check that reads Current or Drifted, or a compare-only check with no alarm.
- **`at_level`.** The test skips its start-up schedule and engages at 6 dB under full level with the
  stored model, compares the response with the model there, and falls back to its own schedule if more
  than 3 percent of any control's lines are more than 3 dB out. Allowed only after a check that reads
  Current, on the unit the model was measured on, with the setup declared untouched by a person. The
  runner lowers `at_level` to `step` by rule when any of those does not hold, and never raises a mode
  above the one signed.

Who gives the second signature is a term of the policy (`two_people`), so that a laboratory sets it once:

- **`two_people: required`.** "The two signatures are given by two people. A second signature under the
  name of the first is refused. Names are compared as they are typed, without regard to capitals or
  spaces around them; a typed name is a person's statement and no proof of who typed it."
- **`two_people: not_required`.** "One person may give both signatures. When the names are the same, the
  record, the board and the report say that both signatures are by the same person."

A term that is left out reads as the more cautious value: `person` for both findings, `step` for a
test's start, `required` for two people. What a person reads before signing says which were left out.

A test's recording:

- **`record_inputs: on`.** "The test records its inputs, because whether a limit gauge stayed inside its
  limit is read from them. Where the prepared setup, or its tailored revision, has the recording off,
  the series turns it on, and the setup signed here has it on. Recording changes nothing that is
  played."

This last term is there for a MIMO Random test judged by `run.pass_conditions` that has a limit gauge,
or whose policy lets tailoring add one. It is worked out, not written in the file.

**That the setup is untouched** is a person's word, given with a signature or a release and with its
reason. It stands until the next signature or release, which gives it again or drops it, because
whoever was at the article may have touched it. Without it a check can only compare.

## What a Signature Shows

What a person reads before signing (`to_sign.sheet`) is made by the service from the same values it
holds the series to. No sentence of it is written beside a value, so a value cannot change without its
words. For each test:

| Row | What it says |
|---|---|
| Specification | Its name and revision. At the second signature, the tailored revision and each change |
| Plays | The kind of test, the band and the number of drives |
| Full Level | At each control, g rms (or the channel's own unit) and about where the peaks lie |
| Levels, in Order | Each level in dB and in g rms, with its time |
| Exposes the Article To | The whole time at levels in one run, the ramps and the two low-level checks |
| Alarm Lines, Abort Lines | At each control, in dB, and how much may be outside for how long |
| Limit Gauges, Drives | Each limit and each drive's ceiling |
| Starts | How much of the model its start takes |
| Passes If | One sentence for each condition its run is judged by |

Around the tests stand the article, what the model step does, the policy with who may allow each change,
the limits on predicted response and drive, what always stops the series, the gates a check is judged
by, what an agent may do, and the terms the file does not state. **An author's own text** (titles, notes,
an event, a pass condition written in words) is apart from all that and labeled as notes: no rule reads it.

A series with a test the service cannot show this way cannot be signed: `not_shown`. If what was shown
has changed by the time it is signed, for example because the channel table was edited, the signature is
refused `not_what_is_signed` and the sheet is made again. The sheet is kept with the signature.

**The channel table is signed too** (`table`). While a series runs, every channel that is on can end it at
its own abort lines, whether or not a test uses it. So the sheet has a line for each channel that is on or
that a test uses: its gauge, the acceleration, velocity and displacement it ends a run at or that it has no
abort line, its sensitivity, range, polarity and input. All of it is under both digests. The alarm and abort
lines about each test's reference and its limits are with the test. The columns no run reads are not under
them, for example a sensor's bias voltage or its make, model and calibration date, and an edit of one of
those leaves the signatures as they are. The checks before a run still read them: a bias voltage that cannot
be right stops the series before its next step.

**A change of the channel table after a signature** takes both signatures back, whether the series waits,
is stopped or holds a run. Nothing more is driven: the entry `table_changed` says what was changed, channel
by channel with both values, and a person reads the series and signs it again, first the series and then the
tests still to run. Putting the table back does not bring a signature back (`void`). The service compares the
table each time it is edited, before every step, right before a run starts, before its check is played and
before the test goes on from it.

**A signature can be declined** (`series.decline`), with a name and, if the person likes, a reason. The first one
declined ends the series and nothing is driven. The second one stops it: for the whole, or for one test,
which may then be tailored again or left out. **A series can be put down** (`series.unload`) whenever it is
not under way: it is no longer loaded, and is saved as it is.

**Members nobody here knows.** A series or a policy with a member this software does not know is refused,
`unknown_member`, with every one named: what is signed must be understood by what enforces it. One that
states an envelope is refused `envelope_not_held`, because the runner does not hold its tests to one yet.

**What is already known to stop it.** Before either signature the service judges everything it can
without a measurement, by the rules it applies when a test's turn comes: every error and warning of each
test's setup on the channel table as it is (a limit margin too near for its frames, for example), and
whether a stored model is the one named and can start each test; whether each test's issued reference is
the one its setup plays at the gauges the table has now; whether a hold stands on a test's channels or on
its model that no person has answered (`open_hold`); and whether somebody can judge each run. For that it
reads the pass conditions, and asks the analysis service whether it has each recipe, by its digest and
parameters, as a sequence does. No article has a test that nobody could count. What it finds is shown with the test and
the reason (`to_sign.would_stop`), and the signature is refused `would_stop` until it is put right: in the
setup, and the series built and loaded again, or in the channel table, which is judged again as it is
edited; while there is something, the service looks again every 5 seconds, so a hold answered or an analysis
service that is back clears it. A hold is answered on the MIMO Random screen: load the model there in the
mode Step, start, and acknowledge the check with your name; a run in Compare plays no check and leaves the hold open. The builder refuses the same setups. Where the policy lets tailoring choose which gauges control,
a gauge the model does not know is judged at the second signature, when the choice is made.

What only a measurement can tell is said on the sheet (`later`): whether the article still answers as its
model, whether every gauge and drive works, and the drive a test needs.

## The States of a Series

| State | Meaning |
|---|---|
| `unsigned` | The first signature is missing or no longer covers the series |
| `ready` | Signed, not started |
| `running` | A step is under way or due |
| `waiting_for_signature` | Every test is tailored and the exact setups wait for the second signature |
| `stopped` | Waiting for a person to release it |
| `completed` | Every test ran to its own end at its level and was judged passed |
| `ended` | It is over in any other way: a person ended it or did not sign it, or the last step is done and a test did not complete. An ended series does not go on |

A step is `pending`, `running`, `done`, `stopped` or `left_out`.

### What a Series Comes To

Each test is counted once, by how its last run ended: completed and passed, ran to its end and did not
pass, ran to its end and was not judged, started higher than it was allowed, stopped by a person, stopped
by an agent, ended by its protection, ended early, its end not known, did not leave its check, left out by a person, or not run.
Only the first is a completed test. A person who releases a stop with Go On takes on what was found; it
does not make the test completed.

The status (`outcome`, `tests`), the record's last entry (`series_completed` or `series_ended`) and the
report say it in the same words, for example "Ended: 0 of 2 tests completed. 1 stopped by a person, 1 did
not leave its check." What ended a run decides, never who asked for something beside it: a run that a
protection ended is never called stopped by a person, and the stop's reasons say the trip first and who had
also asked for a stop after it. The same holds for a reading: a check that was read is judged and recorded,
whatever stopped its run in the same moment. When a protection ended the run of a check, the words add that. When the last check did not read Current, they add it: "The article reads Drifted."

## The Steps

| Step | Who acts | What is carried out |
|---|---|---|
| `model` | A run | Model Finder, or the reading of the stored model |
| `tailor`, one for each test | A rule | Specify tailors the specification to the model. The control service then predicts the setup |
| `sign` | A person | The second signature |
| `check_before` | A run | The revision is read again and compared with the signed one. Then the low-level check |
| `run` | A run | The test, started from the model, and the recipes that judge it |
| `check_after` | Code | The same check again |

The steps `check_before`, `run` and `check_after` follow one another for each test. In the control
service the checks are phases of the test's own run; the runner sees each as a step so that each has
its own decision.

## The Two Signatures

**The first**, before the article is measured, covers the whole object above: the series, the
policy, every untailored setup and reference, the most each test may do at its start, what a
Drifted or Compared Only check does, and the channel table.

**The second**, before the first test, covers for each test the revision, the hashes of its
specification and derivation, the model and the level read, the controls, the start mode, and the
exact setup. It also covers the digest of the sequence those setups make, and the channel table.

A signature names a digest. The person signs the digest that was shown, and another one is refused.
It also names the person: their own name, typed at signing, is kept with the seat the station knew them
by and the time. A signature without a name is refused `no_name`, and so is one whose name has no letter
or holds characters that do not show. The service checks that a person holds
the seat; the name itself is that person's word, as it is on paper.
Only a person signs; an agent and the runner itself are refused `person_only`. Whether a signature
stands is worked out from what the runner holds each time it is needed and is never stored as an
answer. A test tailored again after the second signature is not covered by it, and the series waits
for that signature again.

## The Rules

This table is the whole of what the runner does by itself, and it is also the limit of what an agent
running a series may do. "A person may" lists the releases offered at a stop.

| Rule | Step | When | What the runner does | A person may |
|---|---|---|---|---|
| `model_current` | model | Model Finder finished and its closing check is Current, or the stored model is the signed one of this unit | Uses the model. How the closing check of a stored model read is recorded, and said when it was not Current, here and on the sheet a person reads before they sign; it stops nothing, since each test has its own check before it | |
| `model_other_unit` | model | The same, but the model is of another unit of the design, or a unit is not stated | Uses the model. No test starts at level | |
| `model_closing` | model | Model Finder finished and its closing check is not Current, or there is none | Stops | `end`, `again`, `go_on` |
| `model_abrupt` | model | A step of the climb was abrupt | Stops | `end`, `again` |
| `model_not_the_one` | model | The model is of another design, is not the one signed, or its source is not the series' | Stops | `end`, `again` |
| `model_ended` | model | Model Finder ended before its end | Stops | `end`, `again` |
| `tailored_inside` | tailor | Every change is of a class allowed without a person and inside its bounds, and the prediction is inside the policy's shares | Keeps the revision for the second signature | |
| `tailored_for_person` | tailor | A change is of a class that takes a person, or is outside its bounds, or the prediction is over a share but not over a limit | Stops | `end`, `leave_out`, `again`, `go_on` |
| `tailored_refused` | tailor | The revision does what no acceptance allows (below) | Stops | `end`, `leave_out`, `again` |
| `not_tailored` | tailor | Specify gave no revision | Stops | `end`, `leave_out`, `again` |
| `revision_as_signed` | check_before | The revision read now is the signed one | Goes on to the check | |
| `revision_changed` | check_before | It is not, or it cannot be read | Stops | `end`, `leave_out`, `tailor_again`, `again` |
| `before_current` | check_before | Current | Runs the test in its signed start mode, or in Step where a rule above or after the last test says so | |
| `before_drifted_step` | check_before | Drifted, and the series says `step` | Runs the test in Step | |
| `before_drifted` | check_before | Drifted, and the series says `person` | Stops | `end`, `leave_out`, `again`, `go_on` |
| `before_compared_step` | check_before | Compared Only on another unit or a re-mounted setup, and the series says `step` | Runs the test in Step | |
| `before_compared` | check_before | Compared Only, and the series says `person`, or a gauge moved, was added or is missing | Stops | `end`, `leave_out`, `again`, `go_on` |
| `before_alarm` | check_before | Under any verdict above: the reading is over the upper gate, one gain explains the change, the change is at one gauge, or a resonance has come or gone; or the run holds for a person for another reason, such as a hold raised on this setup since the signature | Stops | `end`, `leave_out`, `again`, `go_on` |
| `before_changed` | check_before | Changed | Stops | `end`, `leave_out`, `again`, `go_on` |
| `before_setup_fault` | check_before | Not Judged (Setup) | Stops | `end`, `leave_out`, `again` |
| `before_burst_again` | check_before | Not Judged (Burst), the first time | Has the check repeated, once | |
| `before_burst` | check_before | Not Judged (Burst), again | Stops | `end`, `leave_out`, `again` |
| `before_not_this` | check_before | The entry is of another model, unit, source or kind of check, or is not newer than the last one | Stops | `end`, `leave_out`, `again` |
| `before_failed` | check_before | The check could not be carried out, it was ended before it was read, somebody stopped it, or the service restarted during it. Nothing of the test has been driven but the check | Stops | `end`, `leave_out`, `again` |
| `run_completed` | run | The run completed and every recipe passed | Goes on to the check after | |
| `run_recipe` | run | The run completed and a pass condition was not met | Stops | `end`, `again`, `go_on` |
| `run_not_judged` | run | The run completed, no pass condition is known to have failed, and one could not be judged: its record does not settle it, no judgment exists yet for the module, or a recipe gave no verdict | Stops | `end`, `again`, `go_on` |
| `run_not_started` | run | The checks before the run warned, or the start was refused | Stops | `end`, `leave_out`, `again` |
| `run_held` | run | The checks at a review hold warned. The run is left at its hold | Stops | `end`, `again`, `go_on` |
| `run_ended` | run | The run ended other than completed, or its end is not known | Stops | `end`, `again`, `go_on` |
| `run_above` | run | The run started in a higher mode than it was given | Stops | `end`, `go_on` |
| `after_current` | check_after | Current | Goes on to the next test | |
| `after_drifted_step` | check_after | Drifted, and the series says `step` | Records it. The next test runs in Step | |
| `after_drifted` | check_after | Drifted, and the series says `person` | Stops | `end`, `again`, `go_on` |
| `after_compared_step` | check_after | Compared Only on another unit or a re-mounted setup, and the series says `step` | Records it. The next test runs in Step | |
| `after_compared` | check_after | Compared Only, and the series says `person`, or a gauge moved, was added or is missing | Stops | `end`, `again`, `go_on` |
| `after_alarm` | check_after | As `before_alarm` | Stops | `end`, `again`, `go_on` |
| `after_changed` | check_after | Changed, and the check before this test already read most of the change, or gave no reading | Stops | `end`, `again`, `go_on` |
| `after_changed_during` | check_after | Changed, and its reading is over that of the check before this test by more than the lower gate | Stops | `end`, `again`, `go_on` |
| `after_setup_fault` | check_after | Not Judged (Setup) | Stops | `end`, `again` |
| `after_burst_again` | check_after | Not Judged (Burst), the first time | Has the check repeated, once | |
| `after_burst` | check_after | Not Judged (Burst), again | Stops | `end`, `again`, `go_on` |
| `after_not_this` | check_after | As `before_not_this` | Stops | `end`, `again` |
| `step_failed` | any but check_before and run | The step could not be carried out, or the service restarted during it | Stops | `end`, `again` |
| `person_stopped` | any | Somebody asked for a stop, and the step under way ended with nothing else to stop for, or the service restarted between two steps | Stops | `end`, `resume` |
| `seat_lost` | any | Nobody was in control when a step was due | Stops. Nothing is driven | `end`, `resume` |
| `revision_declined` | tailor | A person did not sign this test's revision | Stops | `end`, `leave_out`, `tailor_again`, `go_on` |
| `signing_declined` | sign | A person did not sign the tailored revisions | Stops | `end`, `again` |

Notches that lie over one another, or beside one another with no line of the reference between them, are
one notch to this rule: as deep as they are together and as wide as all of them.

What no acceptance allows, `tailored_refused`:

- a class the policy does not allow;
- a reference above the issued one at any line, by more than class 4 of the policy allows there;
- a reference lowered at a line where the revision declares no change, or by more than it declares;
- a cross term changed where the revision declares no change of them, or to a coherence or a phase
  outside the one it declares;
- a changed control law, a changed specification, or a setup changed anywhere but in its reference,
  its controls (some of the signed ones, unchanged) and its limits (the signed ones, unchanged, and
  added ones only for a gauge the policy names as a limit channel);
- alarm or abort lines at another distance from the reference than the untailored setup has them, which
  a reference file could bring;
- another model than the series';
- a predicted response or drive over its limit, or a prediction that leaves out a gauge or is not
  of this setup.

The reference compared is the one the control service reads out of the setup it was asked to
predict, not the one Specify says it wrote. The issued one is the one under the first signature.

## Judging a Run

The recipe `run.pass_conditions`, version 1, judges one finished run by a rule of the control service.
Every number is read from the run's own record. A condition the record cannot settle is Not Judged,
never passed.

| Condition | Parameter | Passes when | Not judged when |
|---|---|---|---|
| Run completed | always | The run ended `completed` | |
| Time at full level | `full_level_s`, or the run's own schedule | The time at full level is at least that | Neither states a time |
| Control inside tolerance, each control | `lines_percent`, 100 when it is left out | At least that percent of the lines are inside the alarm lines | No line of it was judged |
| Control inside tolerance over time | `time_percent` | For at least that percent of the time at full level, every control has `lines_percent` of its lines inside | The record does not hold the spectra or the inputs |
| Limit gauge inside its limit, each gauge | `limit_over_db`, 0 when it is left out, at most 6 | No line is over the limit by more | The inputs of a MIMO run were not recorded whole; the reason names the gauge, its channel and what was missing. Or the gauge has no reading |
| No alarm at full level | `alarms` `none` | No alarm began at full level, and none stood when it was reached | The log cannot be read, or it is of a Random run from before an alarm's end was written and an alarm began before full level |

`time_percent` left out is not judged for, and alarms left out or `recorded` are counted and shown and
do not fail a run. The verdict names both under `not_asked`. One failed condition fails the run. With
none failed and one not judged, the run is Not Judged.

| Verdict | In a series |
|---|---|
| Pass | `run_completed`: goes on |
| Fail | `run_recipe`: stops for a person |
| Not Judged | `run_not_judged`: stops for a person |

**Random and MIMO Random have this judgment.** No judgment exists yet for Shock, SRS, Sine, Mixed, TWR,
Modal Test, Playback, or the other MIMO modules: a run of one is Not Judged, the reason names the module,
and a series stops for a person to read the run. Only MIMO Random tests are carried out in a series.

A MIMO limit gauge is judged on the spectral density of its recorded input over the time at full level,
and a Random run's on what the module itself kept.

`run.judge` gives the same verdict for any finished run, in a series or out of one, to anybody who may
read. A verdict carries a digest of itself, so a later edit shows. It is no signature.

## Where It Stops and What a Person Is Shown

Every stop shows the rule, the step, the reasons in words, what the step answered, and the releases
offered. The second signature shows, for each test, the revision, each change made, what of it is
outside the policy and who accepted that, the start mode and the setup's digest.

| Release | What follows |
|---|---|
| `again` | The step is carried out again from its beginning. For a run that means the check before it too |
| `go_on` | The person takes the finding on themselves. After a check before a test, the test runs in Step. After a check after a test, the next test does. A tailored revision is kept as accepted by that person |
| `tailor_again` | The test is tailored again, judged again, and the series waits for the second signature again |
| `leave_out` | The test is not run and its steps are marked left out |
| `resume` | The series goes on. A test that had been checked and not started is checked again first |
| `end` | The series ends |

Only a person releases a stop. Every release but `resume` needs a reason and the person's name, kept as
a signature's is; `resume` needs the name when it carries the word that nothing was touched. A release that is not offered at that stop is refused. The releases of a stop are
always listed from the most cautious to the least: `end`, `leave_out`, `tailor_again`, `again`, `resume`,
`go_on`.

**Stopping.** Anybody may ask for a stop, an agent included, at any time. With nothing under way the
series stops at once. Otherwise no further step begins, and the service gives a test under way its
controlled stop. A stop asked for while a release is still being carried out wins over the release. A stop
reaches the run before it is written down, and never waits for a file. When it comes together with a trip or
a check's reading, the trip and the reading are what the series records.

**A check that takes too long.** A check has 400 s from its start to its reading, ten times what its burst
plays, and 30 s at a hold that is not its own. Then its run is ended and the series stops.

**The seat.** Each step is carried out as a call of the person who last signed, started or released the
series, through the module's own methods. Before each step the service looks who is in control:

- **The same person.** The step is carried out.
- **Their page was reloaded.** It asks to take control back and says what that does. Once it has, the
  series goes on for its new connection, without a stop.
- **Their connection dropped.** The step waits for as long as the seat is kept, 30 s.
- **Nobody, or somebody else.** The step is not carried out: the series stops with `seat_lost` and says
  which of the two it is. Whoever takes control releases it.

A test under way while nobody is in control gets the module's own controlled stop after those 30 s.

**A held run.** A test rests at its review hold while the rules decide on its check, and it stays there
at a stop whose `go_on` takes it further. Any other release stops it first. Going on at a check the
module itself holds for a person gives the module that person's reason (`mimo_random.model.acknowledge`),
which its ledger records with that person's typed name, the seat beside it. The register of holds has both
too, and an agent can give neither.

**A release** is refused before anything is done, or it is carried out in this order. The service checks the
name, the seat, the choice and whether somebody asked for a stop. Where the held run is to be ended or
acknowledged first, the entry `release_given` is written before that is done; then the seat and the stop are
looked at again. When something fails after that, the series stays stopped, and the reply and the entry
`release_not_done` say what was done and what was not, for example that the held run was ended and its hold is
still open. `released` is written only for a release that was carried out.

Stopping a held run does not answer its hold. Where a check left one open (docs/mimo-random.md,
"A hold nobody answered"), no series on that setup or that model is signed until a person has answered it.
One raised after the signature stops the series at the next check before a test, even one that reads
Current, by `before_alarm`; a person who goes on with a reason and a name answers it.

**After a restart.** The runner's state is written out and read back whole. A step that was under
way is not taken as done: its outcome is not known, so the series stops there. Between two steps it
stops as well, and a test that had been checked and not started is checked again. On Windows a backup or a
virus scanner may hold the record's files: taking the series up is then refused, with the file and
the system's reason, and the series stays as it was. Try again once the other program has let go. Once the
series is loaded they cannot hold its record. When a run's check
left a hold that the restart kept from the series, the stop names it.

The channel table is one of the things signed, and a service that has just started has the table it was
last given. When that is another one than was signed, the series' signatures are void: put the table back
before the series is taken up again, or sign what is shown.

**One service has a series.** A second control service on the same data folder refuses to take up a series
that another live one has loaded, `series_in_use`. A service that has died holds nothing.

## What an Agent May Do

| An agent may, at any level | Method |
|---|---|
| Read which series there are, where the loaded one is, its record, and what is waiting for a person | `series.list`, `series.status`, `series.record` |
| Read the series whole, every stop with how it was released, and a test's reference as issued and as tailored | `series.read` |
| Judge a finished run by its pass conditions | `run.judge` |
| Ask for a stop | `series.stop` |
| Propose one of a stop's releases, with its reason | `series.propose` |

Where a rule of the table goes on by itself, nothing is asked of an agent. A **proposal** releases
nothing: it is an entry of the record (`proposed`), it stands beside the stop, and the person takes it or
puts it aside (`put_aside`). A release that takes one names it, and must be the release proposed. The
person still gives a reason and a name of their own. A proposal for a release the stop does not offer is
refused `not_offered`, the same one again `already_proposed`, and a stop takes at most 20.

Where these are said for an agent: `docs/agent-seat.md`, "A Test Series".

An agent may never build, load, sign, decline, start, release or put down a series, or put a proposal aside. Each is refused
`person_only`, whatever level it was handed.

## The Series Board

The shell's screen for a series is Test Series, under Specialized in Acquire & Control. It decides
nothing: it shows what the control service says and sends what a person does.

![The Series board during the check before the first test](screenshots/series-running-light.png)

**With no series loaded** it lists those prepared in the service's data folder, each with its article,
tests and date, and those loaded before with where each stood. Under them is Build a Series ("Building a Series"). One the service was stopped in the middle
of is named first, with Open It. A folder that is not listed can be typed. The words a series uses are
explained beside the list.

**The bar** gives the series' state, the time since it started, the tests completed, the stops so far and
the step under way. Below them it says how that step is going: "At -6 dB, full level in 8 s, then 20 s to
run; about 4 min left in the series", or how long a low-level check takes, with an alarm in words. Once a
stop is asked for it says what is stopping, and gives no time left. The
times are the setups' own and leave out what a person takes. When the connection is lost it says so,
with what was last known. **Stop the Series** is beside it with what a stop does, for anybody at the screen,
whether or not they hold the station. While a test plays, **Abort the Run** (Cmd or Ctrl and period)
ends that test at once, and the series then stops for a person. **Watch the Run** opens the test's own
MIMO Random screen. A line across the top of that screen says that the test belongs to a series and leads
back here, and going on past a check is not offered there. From any workspace the top bar names the
series and its test, with Stop the Series, and leads back to the board. The search box finds the board
under Open Test Series.

**The steps** are in order at the left, those before the tests and then each test's own. Each says its
state in a word and with a shape of its own (Waiting, Running, Done, Stopped for a Person, Left Out,
Waiting for a Signature), what it came to, and who or what acts in it: the station, the rules, a person,
or what is worked out from a measurement. Of a series that has ended, the step it ended at says Stopped, and those
after it Not Run.

**The two signatures** are two forms, each offered only when the service asks for it.

| Signature | What it says |
|---|---|
| First: the series and its policy | That these tests, at these levels, are the ones the article is to have, and may be tailored inside this policy. The person who answers for the test gives it |
| Second: the tailored tests | That these exact tests may be driven, as tailored to the article as measured. The policy's `two_people` says whether the first signer may give it too, and the form says so |

Each form shows the service's own sentences ("What a Signature Shows"), test by test: what is driven in
g rms, what it exposes the article to, its alarm and abort lines, what passes it, and then the policy with
its limits, the terms, the gates, what always stops the series and what an agent may do. An author's own
text is in a dashed frame, labeled as not part of what is signed. Save Everything as a File keeps the raw
data. A form that the service cannot fill cannot be signed, and says why.

The digest sent is the one on the screen, so a series that changed meanwhile is refused
(`not_what_is_signed`). A person types their full name for each act: the field never fills itself in, so
nobody signs or releases in another's name. When the second name is the first one again, the form says
that both signatures will be by the same person, or waits for somebody else where the policy wants two. What
leaving "nobody has touched the setup" unstated leads to, under the terms being signed, stands beside it.
**Do Not Sign** records a person's no, for the whole or for one test. **Put the Series Down** is the way
out of a series that was loaded by mistake. The form says that an agent cannot sign: the service refuses
it (`person_only`). What a person has typed is kept while they look at another workspace.

The second form draws, for each test, the reference as issued and as tailored on one plot, the issued one
dashed and the tailored one solid, one control gauge at a time, and says in words where they differ the
most. The tailored curve is the one the control service read out of the setup, which is the one the rules
judged. The record has the same plot under the entry that kept the revision.

![The second signature](screenshots/series-second-signature-light.png)

**A stop** brings forward the rule that made it, its reasons, what the step found, and the releases that rule offers,
the most cautious first and each with what it will do. None is chosen until the person chooses one, and
the button waits for that, for the reason and for the name (`resume` needs neither). A stop made by a
restart of the control service says so.

What a check found is given as a share of the response. The first number is the one the verdict was made
on: the larger of two readings, all gauges together and the one gauge that reads the most, each in its
worst third-octave band. It says which of the two it was, with the gauge and the band, and the other stands
under it, labeled as the other. The record, the model's ledger and the report give the same number. Then
come its gates, every gauge by itself, and what the check gave the article. A test that ended early has the
level it ended at, its time at full level, its folder, and what running it again adds.

An agent's proposal stands under the reasons in a dashed frame with a mark of its own and the words "An
Agent Proposes". Choose This Release picks the same release below, for the person to give their reason
and name and release; Put Aside records their no.

![A stop at a check that read Changed](screenshots/series-stopped-dark.png)

**The model in use** is named by its article, the start of its hash (the whole of it is in the record and
the report) and its last check in this series.
**The record** lists every decision, the newest first, by its rule's title, with who acted, what was done and
the reason a person gave; what the step answered opens under the entry.

**The report.** When a series is over, Make the Report has the analysis service make its report into the
open project and shows it in Report ("The Report of a Series").

**The buttons.** The status names the acts the service takes as the series stands (`takes`), and the board
offers those and no others. A button that waits says why.

**On a hardware station** the board says Simulator Only with the service's reason, and does not offer
to start.

Not shown: a choice between rules and an agent, since only the rules run a series; the range a tailored
setup may lie in, since the second signature covers exact setups. After a stop at the tailoring, what the
revision changes is shown with the second signature, not at the stop.

`tools/e2e-sim/series_sim.mjs` runs the board against the control service on the simulator: a series of
two tests to its end, one stopped by a structure changed between its tests and released, and one
stopped, run again and resumed after a restart of the service. Its last parts, an agent's proposals and
the notice on a hardware station, run on a service for tests only (`series_test_service`), whose hardware
station is a made-up list of modules. One part is a person alone: they measure the article, store the
model, save a setup, build a series of three tests, save and load its plan, sign and run it. `--only 6` runs
that part by itself. Another has a check that cannot judge, first because the noise is over the response
and then because a gauge has gone quiet, and a gauge missing from the channel table; and the last has the
station fault in the middle of a test. What the board shows with a real station selected has not been seen.

## The Report of a Series

`project.series_report` (analysis service) makes a report from the series' own folder. It judges nothing
itself. It holds:

- who signed, at which seat and when, and whether both signatures are by the same person;
- what was signed, in the words that were shown: the channel table, the policy with its limits, the terms, the gates, what
  always stops a series, and for each test its levels, times, alarm and abort lines and pass conditions;
- each test's reference as issued and as tailored, with the largest change at each control gauge, and as a
  figure when the gauges read in g. The two spectra are put into the project beside the report;
- each step, each check with the number its verdict was made on, whose it is, the other reading and the gates
  it was judged by, each run with the level and
  time it reached when it ended early, and each pass condition with what was asked and measured;
- each stop with what was proposed, its release, reason and name, and every decision.

Rules are named as the board names them. Times are local, with their distance from UTC. A run's folder is
given by its name. The report has no marking until somebody gives it one.

It first checks every line of the record against its hash and the one before it, the state against the
hash the record names, and `series.json` against the state. A folder that was edited gets no report.

It is not one of the report templates: a template is built from the objects of a project, and a series is
a folder of the control service. The report it makes is an ordinary one, and can be edited, given to a
template of the lab's and exported as any other.

## What Is Never Raised

The start mode given to a test is the lowest of the signed one and whatever the checks, the model's
unit and a person's word that the setup is untouched allow. No release raises it. A drift never changes the signed setup or the model: the
model a test ends on is recorded and offered to nobody by itself. To use it, a person tailors again
and signs again.

## What It Records

One entry for each decision, in order and never changed: its number, the time, the step, the test,
the rule, who acted (`the rules`, or a person or an agent by name), what the step answered, what was
done, and the reason a person gave. Signatures, starts, stops, releases and the end are entries too.
Their names, beside the rules above, are `signed_series`, `signed_setups`, `started`,
`stop_asked`, `release_given`, `released`, `release_not_done`, `table_changed`, `declared_untouched`, `declined`, `put_down`, `proposed`, `put_aside`, `series_completed`
and `series_ended`. An entry
of a person who signed, released or put a proposal aside has their name and their seat.

What each step answered is kept in the entry whole, so a reader needs nothing else to see why the
series did what it did. The service writes them to the series' folder in the data folder, each before
the next step begins, with the state it resumes from (`docs/run-folder.md`, "Series records"), and
notes those made while a run is the module's in that run's own log. The analysis side reads the folder for
the report of the series and for nothing else.

## What the Service Checks

The library reads no file and knows no person. The control service makes sure:

- that a caller named as a person is one, and holds the seat;
- that `issued` is the reference in the untailored setup, at every gauge and line it controls
  (`issued_not_the_reference`);
- that the run it takes on is the one that was checked, on the setup in the step, by its digest;
- that the channel table and the station are the ones signed, before a run starts and before anything of it
  is driven;
- that the run would start no higher than the rules allow, before it goes on from its hold;
- that the module read the level of the model the test was tailored to.

The library itself refuses a policy that is not the one the test series names (`other_policy`) and a
setup that does not play the levels and times it states (`other_levels`).

The prediction a tailored setup is held to is worked out on the model's own level: the drives that make
the reference, and what each control and limit gauge would read. A response's share is of its abort line
or its limit and a drive's is of its ceiling, both as amplitudes. Lines the model does not know are taken
to ask for as much drive as the rest, and a setup with more than 10 percent of them is not predicted.
