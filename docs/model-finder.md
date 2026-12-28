# Model Finder

Model Finder measures how a test article answers its drives, once, on the station and setup its
tests will use, at rising response levels up to a ceiling under the tests' own level. The result
is an **article model** (`docs/article-model.md`): the frequency response at each level reached,
the resonances and where they went, the limits in force, and a record of what the article was
exposed to.

**Model Finder runs on the simulator only.** This page describes the measurement engine, the crate
`crates/hertzforge-model-finder`. The control service starts it on the simulator and refuses it on
any other station (`docs/model-finder-service.md`). Its screens are described in
`docs/model-finder-screens.md`. See What Is Not Proven.

**Model Finder reports what it played; it does not certify any level as safe for another signal.** Two
things are not bounded by any protection, in size or in time:

- **A jump between two states at one drive level can not be foreseen.** It is cut when it is seen. The largest
  jumps scored, of 20 and 28 dB, were ended with 6 s at 10 dB or more over.
- **A moderate excess, 5 to 8 dB on one lightly damped line with several drives, is not cut at once.** In the
  scored experiment one burst stayed 6 dB or more over for about 10 s before the running spectrum cut it.

The ceiling a person types for the article bounds what the climb plays, and bounds neither of these. It holds
the level asked for and predicted from the model in hand: a gauge can still read over it. See The Over-Test
Experiment. Two limits of the typed ceiling itself:

- **It bounds the predicted response, not volts.** The drive that gives that response comes from the model, so
  a model that reads the article too low asks for more voltage under the same ceiling. What bounds the voltage is each
  drive's own ceiling, in the channel setup.
- **Lowering it during a burst is not at once.** The engine reads the ceiling once a step, and a step plays one
  frame length. Up to one frame length can still play at the old level, and then the drives take 0.4 seconds to
  fall: with the filled-in setup up to 1.4 s in all on one drive and 1.7 s on several. **Abort** stops the
  drives at once.

In what ships, Model Finder, and every start from a stored model, refuse a hardware station. Four things
must all be true before that changes, and the third is not yet:

1. This guide states two limits as limits: a jump between two states at one drive level can not be foreseen
   by any protection, and a moderate excess of 5 to 8 dB with several drives can last about 10 seconds
   before it is cut. A typed ceiling bounds what the climb itself plays. (The limits are stated above, and
   the typed ceiling is built. An earlier form of this condition asked for an over-test experiment that kept to every line. It
   was scored and did not: one burst stayed 6 dB or more over for 10 s against a line of 8. No further
   experiment is planned. See The Over-Test Experiment.)
2. The climb itself has passed on a bench, in an electrical loopback. (Done on 2026-12-25, on a data acquisition
   chassis with its outputs wired to its inputs, no shaker and no article. What it showed, and what a wire can not
   show, is under What Is Not Proven.)
3. A first run on a shaker has passed with the project's owner present, on an article of the owner's
   choosing, at a ceiling the owner sets.
4. On hardware the climb never plays above a ceiling that a person typed for that article, and this guide
   says that Model Finder reports what it played and does not certify a level for another signal. (Built and
   tested behind the refusal: `docs/model-finder-service.md`, The Ceiling for the Article.)

Meeting them is not itself leave to open the gate.

## What the Measurement Does

One engine serves one shaker or several; the channel table says how many drives there are. A run
goes through these parts in order:

1. **Noise floor.** The drives are off.
2. **Opening survey, twice.** Independent random on every drive at once, flat over the band, about
   20 dB under the ceiling. The engine finds the level itself, starting low, in steps of at most 10 dB
   and at most 40 dB in all. After every step each control and limit gauge is compared with its limit on every line, and
   the drive goes no higher than keeps the worst line 6 dB under it, less the scatter of so short a reading. The search stops, and
   names the gauge, when a gauge passes its limit, when a control does not rise out of its noise, when a
   control reads 30 dB under the others, or when a gauge near its limit keeps the survey more than 12 dB under
   its level. A limit within 6 dB of a gauge's own noise stops the run before any drive, since it could not be
   watched. The survey itself is turned down when a line comes within 6 dB of a limit. The second survey against the first
   shows how well this setup repeats, and that sets the gates every later check is judged on. The run
   waits for a person when the two differ by more than the gate and by more than half as much again as
   their averaging alone explains, or when one gauge alone changed. The
   first survey also gives the list of resonances.
3. **The climb.** A ladder of short random bursts, each shaped to the test series and played open
   loop for a fixed length. Before each one the engine predicts it from the model in hand and
   checks the prediction. After each one it writes the level into the model and compares what was
   measured with what was predicted.
4. **Closing survey.** The survey again, judged against the opening one on the gates set before
   the climb. It shows whether the article is different at the end of the run. An article that softens with level can
   take a while to come back, so a survey that does not match is taken again until one does, for up to
   300 seconds of drive in all (three surveys at least) and within the run's exposure budget. It enters at two
   lower levels first, as a burst does, since the climb may have changed the article. When none
   matches, the result depends on what the article did in that time. One that moved toward what it was,
   or whose wait the exposure budget cut short, is said to be not back within the time allowed. One
   that never came nearer is said to be different at the end of the run, with the size of the
   difference. Neither says why. A person has to look at both, and a survey taken again later shows
   whether the article recovered.

The drives are at zero whenever the engine works out a burst or waits for a person.

## The Setup

| Item | Default | What it is |
|---|---|---|
| Controls, limit gauges, monitors | | Gauges of the channel table. A limit gauge has a response limit; a monitor is only recorded |
| Series | | The references of the tests to come. Bursts are shaped to the one with the highest overall response |
| Ceiling | 75 percent | The highest level of the climb |
| Ladder | -18, -12, -9, -6, -3, 0 dB | The levels, under the ceiling |
| Burst length | 32 frames | Frames averaged at the level, at half overlap |
| Burst law | the series' law | What turns the model into a drive. The pseudo-inverse on each line can be chosen instead |
| Growth cap | 3 dB | On any line the drive may grow by the step between levels and this much more |
| Gauge drop | 10 dB | How far a control or a limit gauge may read under its prediction after a burst before the climb holds, 3 to 20 dB. It checks the gauge, not the article |
| Drive ceilings, shaker ratings | | Checked on every prediction |
| Exposure budget | three times the plan | The most seconds at the ceiling the run may spend |
| Most bursts | 24 | Half steps and retries among them. No half step is under 0.75 dB |

**What the ceiling is a share of.** The ceiling is a share of the highest response the series asks
for, in **amplitude**: the rms response, not the power, and not the drive voltage. At 75 percent the
last burst asks for three quarters of the full-level rms at every control on every line, which is
2.5 dB under full level and 56 percent of its power.

## The Plan Table

The plan is worked out from the setup before anything is driven. It has a row for each survey and
each level, with:

- the response asked for, in dB and percent of the highest reference, and each control's rms;
- the time the drives are on;
- the **equivalent full-level seconds**: the time weighted by power, so ten seconds at half the
  amplitude count as 2.5 seconds. This is a count of energy. It is not a fatigue damage figure.

Half steps and repeated levels are added during the run and are not in the plan. The plan counts one closing
survey, with its entry levels. When that one does not match, the survey is repeated for up to 300 seconds of low-level drive, so the
plan also gives the longest time with that wait in it. The wait stays inside the exposure budget, and the
record lists every survey with its time and its exposure. The table comes
with warnings: every monitor gauge that has no limit, a protection that is off, any setting that makes a protection
weaker than its default, by name, a plan that is over the exposure budget, and a drive with no shaker record. A
setting that would leave a protection without effect is refused.

Two things are not watched, and the plan cannot help with either. A monitor gauge without a limit is only
recorded, whatever it reads. Response outside the test band is not compared with anything.

## Before Each Burst

The control law turns the model in hand and the burst's level into a drive. The drive is then
lowered, never raised, a whole line at a time so the balance between the drives stays:

1. to the bound against its neighboring lines;
2. for the widened dips;
3. to the growth cap (the first burst has no burst before it and so no cap);
4. until the predicted response is under the full-level limit at every control and limit gauge.

The burst is **refused**, and never played, when after that a drive is over its ceiling, a gauge is
predicted over its limit, or a shaker is predicted past its force, velocity or stroke rating. A
refusal ends the climb; the closing survey still runs. The run records which lines each step
lowered and which gauge's limit did it, so the model does not present a notch as the article's own
behavior.

The full-level limit at a control is the highest reference of the series on that line, or the
control's own limit where that is lower. At a limit gauge it is the gauge's own limit.

## The Protections

The drive is the inverse of the model in hand, and the prediction uses the same model. When a
resonance has moved since the model was measured, the dip in the drive sits beside the resonance
and the prediction cannot see it. Three protections stand against that. Only the first is independent of the
model: it looks at what the gauges read. The dips are placed where the model has its resonances, wide enough
for the model to be somewhat wrong, and the bound acts on a drive worked out from the model. Each can be
switched off, for study.

**None of them can stop an excess from starting.** An article that changes sharply at a level it has never been
to shows that only by its response. What the protections bound is how large the step into a new level is and
how long an excess lasts before the drives go to zero.

### The Limit on the Measured Response

While a burst plays, every line of every control and limit gauge is compared with the full-level
limit, at the end of every frame length. A burst is cut when a reading passes the limit by more than the
scatter of so many frames explains, or when the steadier reading below passes it by 2 dB. An excess smaller than
that can last for the whole burst.

**How fast it acts.** The engine plays one frame length of drive at a time and looks after each.
A cut on these readings comes at the end of the frame length in which the excess is seen, so the article can be over
the limit for about one frame length before the drives go to zero. A large excess is cut sooner:

**Inside a frame length (`frame_db`, 5 dB).** The engine also looks eight
times in each frame length, at the latest frame of each gauge. A line about 10 dB over its limit brings the
drives down there and then. So does a line 5 dB over, when it is as far over with the scatter of the drive
taken out: the drive of that very frame is known, and so is what the article made of it at the level before.

**On few frames (`quick_db`, 3 dB).** The response to the expected drive, below, needs eight frames or more. The same reading
over the fewest frames that measure every drive (twice their number and two more) cuts at 3 dB over.

**What these two cost.** Both are on in every run. They read few frames, so they also stop some climbs that would have
been fine. On 42 simulated ordinary structures, used for development, 40 climbs reached the ceiling without them, 38 with the cut
on few frames and 35 with both. The others end at a lower level, and the model says which.

**How the drives come off.** At the end of a burst and at a cut the drives fall by 20 dB in a tenth of a second and are
gone in 0.4 seconds. They do not stop in one step. A step leaves all that a lightly damped article held away from its
resonance ringing at the resonance: on one simulated structure whose burst stood 1 dB under its limits, the
stop alone brought a line to 9 dB over. A trip, an overload and an abort still stop the drives at once.

**The same in seconds.** The looks are tied to the frame, so closer lines make every one of them later:

| | One drive, as filled in | Several drives, as filled in | One drive, 0.5 Hz lines set by hand |
|---|---|---|---|
| Lines | 1 Hz apart | 0.78 Hz apart | 0.5 Hz apart |
| The look at the end of each frame length | Every 1.0 s | Every 1.28 s | Every 2.0 s |
| The looks inside a frame length | Every 0.125 s | Every 0.16 s | Every 0.25 s |
| The fall of the drives after a cut | 0.4 s | 0.4 s | 0.4 s |

These are the times between looks. An excess that needs several frames to tell from scatter is cut only after
those frames, so its time grows with the frame too. The frame in seconds is one over the line spacing in Hz: half the
spacing doubles the first two rows, and the time of every survey and burst. A Mixed Mode test of an article with a
resonance narrower than 3 Hz needs the last column: `docs/model-finder-screens.md`, Setup.

**The first frames.** A spectrum averaged over few frames scatters: one frame of a random signal
that sits exactly at its limit reads more than 10 dB over it on some of its lines. So there are two
readings.

- *The running spectrum* works from the first frame, and cuts only on more excess than scatter
  explains. It is read over the whole of the level so far and over its latest one, two, four and so on frame lengths, each
  with a margin of its own, so that a sudden gross excess is not averaged away by the quiet frames before it. The margin
  starts near 12 dB for one frame, and falls to about 6 dB at eight frames and 3 dB at 32. It is counted from 2.5 dB under the limit, where the ceiling puts the burst's own
  target. Counted from the limit itself, a burst of eight frames could not be cut before it read 6 dB
  over.
- *The response to the expected drive* takes the scatter of the drive out, since the drive is known
  exactly. It needs eight frames, or twice the number of drives and four more. It cuts at 2 dB over.

**The entry.** Because the first frames can only see a gross excess, a burst does not start at its
level. It is played first at 12 dB, then 6, 3 and 1.5 dB under it, long enough at each for the second
reading. A response that stiffens or jumps between two levels is then met in a step of 1.5 dB near the top. The burst **stays
where it is** and measures its full length there when that reading, moved up to the next level, would be more than 1 dB over
the limit, or would be more than 3 dB over it with the resonances moved on by another 2 percent. A few frames of several
drives leave scatter in that second reading, so what scatter may add is taken off before it is compared.

**The surveys.** The level of a survey is found on the article as it was before the climb. After the climb a
resonance may stand where the limit is low. A closing survey therefore enters at 12 dB, then 6 dB under its level, and
stays at the lower one when the next would pass a limit; the run notes it, and the survey's record has the level.
The comparison with the opening survey does not depend on the level. A closing survey that is cut has its
ring-down heard to the end and then holds the run. The first opening survey enters the same way when the search
for its level ended within 6 dB of a limit, and is turned down when it would come too near.

**What a cut burst leaves.** A burst that is cut with at least 16 frames at its present level leaves
that level in the model. One with fewer leaves nothing in the model: too few frames would replace a
good estimate with a poor one. Either way its time, its exposure and its worst line are recorded.
**After a cut the climb comes down.** No later burst asks for as much as the level the cut came at: the
new top is 1.5 dB under it, and the next burst stands half way between the last level reached and that
top. The run may then end short of its ceiling, and the model says at which level. Going back to the
level of the cut only repeats the excess. No line of a later drive is as strong as it was in the burst that was cut,
less the same 1.5 dB. The drives rest at zero until the article has rung down. After three tries the engine
waits for a person.

**A cut far over a limit ends the climb.** When the reading that cut the burst is 6 dB or more past its threshold, the
model does not describe the article as it is. No retry is played. The run waits for a person, and only the closing
survey can follow.

### Widened Dips

The drive on each line is lowered until the response stays within 3 dB of the burst's own target
even if the resonances move by 4 percent either way. That is twice what a step called smooth may move
them, so a resonance that has moved as far as the verdict allows still sits well inside a dip. The burst then under-drives the resonance, which is acceptable: a burst is a measurement and
not a test.

### The Bound Against Neighboring Lines

No line of a drive may stand more than 10 dB over the median of the lines a third of an octave
around it, so an anti-resonance in the model cannot call for a spike.

### The Station's Delay and Short Frames

The response comes some samples after its drive: what the station holds in its buffers, and the article's own answer. The
drives are moved by that delay before they are paired with the responses. It is found in the first survey, on the last 8192
samples however short the frame, and can be up to 4096 samples more than the drive the station holds itself. A station that holds drive
itself starts its outputs a few milliseconds apart from its inputs, by another amount at each start; there the delay is found again at the start of every
survey and burst. Until the record is that long the survey does not start to
average, which takes 8 seconds at 1024 Hz. After every change of level the engine waits one frame length, or twice the delay
when that is longer.

A frame may therefore be shorter than the delay. It should still be long enough to put several lines across the narrowest
resonance, and with a short frame there is less time between looks and more scatter in each. When the gauges do not
follow the drives at all in the first survey (a median coherence under 0.5), the run stops before the climb and says so.

## After Each Burst

The level is written into the model at the response it **reached**, not the response it asked for.
A burst shaped to a reference may drive some combinations of the shakers hardly at all. Only the
directions it drove are replaced; the rest are carried from the level before, and the model records
which is which.

Each step gets a verdict:

| Verdict | When | What follows |
|---|---|---|
| As predicted | At every control the rms difference from the prediction over the band is within 1.5 dB, and no resonance moved by more than half its bound | The next level |
| Level dependent and smooth | Over that, and the difference is at the resonances: each moved by at most 2 percent and 3 dB, the way it moved last time | The next level, or a half step first when a change is over half its bound |
| Abrupt | Anything else: a larger move, a resonance that turned back, appeared or went, a change of more than 2 dB away from the resonances, a drop in coherence | The run waits for a person |
| Not judged | The scatter of the averages would need a band over 2.5 times its width | The run waits for a person |

A step that is level dependent and smooth says why it was not as predicted: the gauge whose error passed its band, and each
resonance that moved or changed its peak, beside the bound for one step.

A burst is a short average, so each of these is read with the scatter of the frames in hand:

- The 1.5 dB and the 3 dB are widened by one and a half times the scatter that the coherence and the
  number of frames give, for the burst and for the model it is compared with, up to 2.5 times the band. Over that the
  step is not judged, so that scatter can never make a real change read "as predicted".
- The change away from the resonances is the change of the response's size in third-octave bands, not on
  single lines. A small resonance that the list does not hold moves inside its band and leaves the band's
  size alone. A gauge that reads 3 dB low, or a joint that let go, does not.
- A resonance counts as moved only where the measured response differs from the prediction near it; as
  turned back only from a quarter of its bound; as appeared or gone only when the response there changed
  by more than a peak may.
- A resonance that the averages are too few to fit, most often a low one inside its own dip, is still judged. The size of the
  response around it says how far a resonance of its known damping would have to move to explain what the prediction missed.
  Where that is over the bound, and explains it far better than any shift within, the step is abrupt. Under two lines
  wide at half power, or where the window alone could make such a shift, it is not: the step names the resonance, says that
  whether it moved can not be judged at this frame, and gives the frame that can tell.
- The window itself moves what is read of a narrow resonance. Two drives of different shape read one resonance at two
  frequencies, up to about `8/3` of a line over its width in lines apart. That is part of the error stated for each
  resonance, so no smaller change of its frequency or damping is told between levels.

**A change during the burst.** A burst's average mixes what came before a change with what came after,
and a change near the end hardly shows in it. So the parts of the burst are also held against each other. At
the end of every frame length the time at the level is divided in two, with two frames or more on each side.
The response is worked out from the longer part, and the power that it does not explain in the shorter part
is compared, at every gauge in third-octave bands, with what it does not explain in its own part. The step is
**abrupt** when the shorter part leaves more than its scatter allows, with a chance of one in a thousand for
the whole burst, and a tenth of the response's power on top. That tenth is of the smaller of what is there and what
the longer part leads one to expect, so a response that fell counts as much as one that rose. The frames that cut a burst
are compared too, since they are the ones that show a change. The reason names the gauge, the band and about
how many frames had passed. No resonance is named beside it: the average holds two sets of them, and one fitted to
that would be neither. A burst that ran fewer than 16 frames is not judged.

The first burst has bounds twice as wide on the resonances and no direction to agree with. It is compared with a
survey 20 dB under the ceiling whose drive had another shape. A burst that stands no higher than the
one before it is not judged on direction either.

### Going On

At an abrupt step a person may accept the new model and go on, giving a reason that is kept with the
result, or end the climb. The closing survey runs in both cases.

After every burst each control and limit gauge is held against what the levels before predict of it, and against what the opening
survey predicts, so that a gauge that falls a little at every level is found as well. One that is further under than the gauge drop, and that far
under the other gauges too, holds the climb by name and no higher level is played. A burst in which a control fell leaves no level, and its
exposure is counted without that gauge. `docs/model-finder-service.md` has what this does not see.

Before accepting a step where one gauge changed alone, check the gauge. A gauge that reads low by less than the gauge drop and is accepted is low in the model
too, and the next bursts drive harder to make up for it. The growth cap and the other gauges' limits are then what is left to hold them.

## Exposure

The exposure is counted as measured, from the controls' rms while the drives were on, the surveys and
the cut bursts included. When a budget is set, no burst starts that would take the run past it with the
closing survey still to come. A half step counts like any other burst. Without a budget of its own the run may
come to three times its plan. The count of bursts is limited too.

**The time driven** (`time_s` of a survey or a burst, and `clock.driven_s`) is what the station was given to play and its
ramp to zero. After a fault inside the service itself (a panic) both stop at the last whole step and can read low
(`docs/run-folder.md`).

**The dose over the limit** is told for every burst that was ever over: how long the worst line was over its
full-level limit, and that time as seconds at the limit, each second weighted by the amplitude to the power 4 and to the
power 8. Two exponents are given because the right one depends on the material and the joint, and the higher one counts a short
large excess for much more. Neither figure is a life estimate. The time is counted in whole frame lengths. The article's ring-down after the drives stop is not in it.

## The Result

The model holds the first survey and every level a burst left, and the record of the climb: every
burst with its outcome, its worst line, its verdict and the lines each protection lowered; the
protections in force; the exposure; and what the operator was told. See the section Climb in
`docs/article-model.md`. The same setup and seed on the simulator give the same model.

## Following a Climb While It Runs

A host reads the engine between two steps, and reading changes nothing in the run:

| Call | What it gives |
|---|---|
| `playing()` | The burst in progress: its level and kind, the entry level it is at, frames done and planned, what held it, and what was predicted for it |
| `upcoming()` | The bursts still to come, with half steps and retries. |
| `running_spectrum()` | The averages so far at the present level, and the line nearest to its limit |
| `next_burst()` | Between two bursts: the next one's predicted response, its drives, their share of the ceilings, the share of each shaker rating, and its notches with what made each |
| `outlook()` | Between two bursts: the same for every burst still to come, each worked out as if those before it go as predicted |
| `closing()` | After the run: every closing survey with its check, how long after the climb the last began, the gauges that were not counted since they fell out from under the others, and whether the article was not back within the time allowed |
| `may_survey_again()`, `survey_again(backend, unix)`, `surveys_again()` | After a run whose closing survey did not match: one more survey of the article, at the opening survey's level, and what each of them read. The closing reading and the model stay as they were |
| `second_survey()`, `closing_survey()` | What those surveys measured. The first survey is the first level |
| `end_climb_because(reason)` | Ends the climb at a hold and keeps the reason in the model's notes |
| `stopped_at()` | After an abort: how many samples of its frame the station had returned |
| `broken_off()` | After a stop or an abort in a survey: which survey, and its seconds of drive. It gave no reading. A burst that was broken off is in `bursts()` as stopped, with its length and no level |

**A stop at once, and how to test it.** The engine plays a whole frame length in one call. An abort that has to act inside a
frame must act on the station, from the host: the station's own stop, and an error to the engine's next read.
`stopped_at()` then has fewer samples than a frame. An abort asked of the engine itself comes between two frames, and
`stopped_at()` has as many. A simulator plays a frame faster than an abort from another thread can land in it, so
a test has to place the abort by samples and not by time: a station that sets the host's abort signal after a given number of
samples have been read. The test asserts that the stop came inside the frame, within one block of the signal,
and that nothing is driven after it. The crate's own test does this with a station of its own
(`an_abort_inside_a_frame_stops_the_drives_there`).

**A controlled stop inside a frame.** The host asks for it on `drive_ramp()`, from any thread. The drives come down in the
frame that is playing, and that frame is counted in the time and the exposure and measures nothing, also when it would have been the last
of its level or survey.

## What Is Not Proven

Every figure here is from simulation, but for those of the electrical loopback under What Is Not Proven. Where a figure is from structures used for development it says so; the
others were scored on seeds chosen, and against lines fixed, before the run.

- **The worst single line of a burst is not bounded in general, and cannot be.** An independent review found this, and it
  withdraws the earlier statement here. What is shown: on 42 simulated structures of one generator, scored on fresh seeds
  with the engine as it was on 2026-12-23 before the review, no burst of 284 passed 6 dB over the full-level limit. The
  worst was 3.1 dB over, against 19.7 without the protections. The resonances of those structures shift by 7 percent at most,
  their damping is 0.4 percent or more, and a lasting change comes early in the climb or not at all.
- **Outside that set it fails.** With a resonance that rises more steeply with level, with a quarter of the damping, or with a
  sharp change near the top of the climb, bursts were found at 12.8, 25.3 and 25.7 dB over. The engine has since been changed
  to cut sooner, to enter in finer steps, to come down line by line after a cut, and to end the climb after a cut
  far over a limit. On 47 such structures used for development the worst burst still replays at 38 dB over, at a mode that is not
  there until the article is driven that hard.
- **Time is not bounded in general either.** On 48 such structures scored on fresh seeds and two machines, the experiment failed. In six
  kinds of eight no burst stood 6 dB or more over a limit for longer than 4 seconds, two frame lengths, with peaks to 32 dB. In the two
  kinds whose resonances are steep and lightly damped, bursts replay at 10 dB or more over for 12 seconds on one machine and 36 on the
  other. This is not leave to run on hardware.
- **The generated set again, on fresh seeds,** on both machines: 42 structures, 273 bursts, the worst 1.3 dB over.
- **The over-test experiment on the later engine did not pass.** See The Over-Test Experiment, below.
- **One drive can have two responses.** A resonance that shifts steeply with level can settle at either of two amplitudes under
  the same drive spectrum. On one such structure a burst read 0.4 dB under its limit for its whole length, and the same drive read 17.9 dB over
  with another random signal. Nothing at the levels below announced it. A level that read well for a whole burst is then no promise for the next
  time the same drive is played, and the model does not say so.
- **The survey was not checked against limits while it searched for its level** until the review found it: with a control gauge
  reading far low, a healthy limit gauge went to hundreds of times its normal value. It is checked now, at every step.
- **The protections cost model quality** on built-up structures with several shakers, and since the review they cost more.
  Before it, the first full-level loop from the resulting model had a median of 9 percent of its lines outside 3 dB on the
  14 built-up structures scored, against 3 without the protections, and 51 percent on the worst. On development
  seeds it is now a median of 20 percent and 61 on the worst, and 13 of 14 climbs reached the ceiling. For a time only 3 of 14 did: the hold for
  resonances that may move out of their dips took the scatter of a few frames for such a move.
  What remains comes mostly from the dips: with less drive at a resonance the article moves less there, so a
  resonance that shifts with level is measured where it stands at a lower level. More frames do not mend it.
- **How one burst ends is not a fixed property of the article.** A burst near its limits may be completed on one run and held or
  cut on the next, because a random signal and the noise of the gauges are never the same twice. The engine no longer lets
  the last bit of its arithmetic decide it, so a simulated run repeats, on one processor or another, except on structures whose
  resonances are steep and lightly damped: on 9 of 12 of those a change in the last bit of one sample grew to 8 to 61 percent of the response. A real station will not repeat like that.
  Read the levels and the verdicts of a run, not the end of a single burst, and expect a second run to take other steps to the same model.
- **Everything here is from simulated structures.** Their resonances move smoothly with level and
  their gauges are clean. Nothing has been run on a real article or a shaker.
- **The climb has run on hardware only into a wire.** On 2026-12-25 it was run twice on a data acquisition chassis in electrical
  loopback, outputs wired to inputs, with no shaker and no article, by a build made for the bench only that is in no release. Both
  climbs completed, with six levels, each as predicted. The level played was within 0.134 dB of the level asked for, and the stored
  response within 0.035 dB of the stored model. A stop was quiet 1.16 s after it was asked for, an abort in 0.29 s, and
  an overload cut the drives and named its channel. A wire shows nothing about an article that changes with level: none of the
  figures above for such structures is any better known for it.
- **The range in the channel table is not a limit on the drive.** A data acquisition chassis opens each output at the
  widest range the output has, whatever the row says, and refuses by name, when the station arms, a row whose range in volts (Range x
  Sensitivity) is more than that. A sample past the output's own range is held at it, and the count is in the service log. Nothing
  cuts the drive at the row. Of the test modules that drive, only Explorer, Playback and
  Modal Test refuse a drive ceiling over the number in the row's Range; Model Finder and every other one do not. What limits the drive here is each drive's own ceiling in the
  configuration, the ceiling a person types for the article, and the protections above.
- **The time a run says it drove for is exact only for a part that ended by itself or by a stop.** After an abort, a trip or a fault
  it is the most the station can have played: what it had accepted, of which it then dropped the rest.
- **A closing survey that sets a gauge aside says nothing of the article at that gauge.** A resonance that only that gauge sees and that moved out of the band reads the same as a gauge that came off.
- **The closing survey reports a difference and its size. It can not tell an article that comes back slowly from one that was changed for good.** It waits 300 seconds of
  drive at most. An article that has not begun to come nearer by then reads as different at the end of the run, whatever it does later; a survey taken again later shows it. One that was changed for
  good and also came back part of the way reads as not back within the time allowed, so a person has to look at that result too.
  With short surveys there are many of them in that time, and a small lasting change near the gate can then pass one of them by its scatter.
  The check of this on one machine failed one of its two lines: on simulated structures that no earlier rule had been tried on, 12 of 112 with no lasting change (10.7 percent, against 2 at most)
  still differed after 300 seconds. It missed none of 23 lasting changes of 1 percent or more. Over all the sets, of which two had been read under an earlier rule, the figures are 12 of 382 and 0 of 95.
  All 12 are among the 32 with a memory of 300 or 1,000 seconds. Most lasting changes of half a percent are not seen.
- **The limit is on an averaged spectrum.** It does not limit the peak of the time history, and it
  does not see an excess shorter than a frame length. The channel table's kinematic limits, the drive
  rms abort and the overload check act separately.
- **A sudden change during a burst** is seen at first only when it is gross: inside a frame length from about 5 dB over a
  limit, at its end with less. Until then the article takes what the drive gives it.
- **No cut ends a ring-down.** With the drives off a resonance falls by 54.6 dB a second times its frequency and its damping
  ratio. At 40 Hz and 0.1 percent of damping that is 2.2 dB a second. What the article holds when the drives come off, it
  loses at that rate and no faster.
- **Model Finder reports what it played. It does not certify a level for another signal.** See the article with two responses, above.
- **The dose is not bounded on an article that jumps between two states.** The cuts limit how long an excess lasts; how well is
  under The Over-Test Experiment. They can not bound the dose
  (seconds at the limit, each weighted by the fourth power of the amplitude over it) on an article that jumps to another state at
  the same drive. It goes far over within one frame length, and what it then holds rings down at its own rate. On one such simulated
  structure the dose of one burst was 87,387 and 846,008 seconds, with two of four other random signals, against a line of 150. Do not run
  Model Finder on an article that is known to jump between two states, unless it may take that.
- **The cut inside a frame length shortens an excess and does not prevent it.** On 48 simulated structures of the difficult kinds, used for development,
  no burst stood 10 dB over a limit for more than 6 seconds, ring-down counted, against 8 before the watch and the fall of the drives. With four
  other random signals a structure with two responses still went to 28 dB over within one burst. Fewer of those climbs reach the
  ceiling: 6 of 48 in place of 11.
- **The verdicts passed their test, on the second try.** The first failed one count of seven: of eight structures that changed for good
  *during* a burst, two were called "as predicted" for that burst, and abrupt only at the next, higher one. The parts of a burst are held
  against each other since then. Scored on 76 new simulated structures, on two machines that agreed in every verdict: none of 392 changes over the
  bound made before a burst was missed, none of 666 made during a burst, and one of 224 made between the opening surveys. 4.9 percent of the steps
  without an abrupt change were called abrupt, 11.1 percent on built-up structures: expect a hold now and then that nothing caused.
- **A small permanent change at the first burst is mostly not seen.** The frequency bound there is 4 percent.
  Of 56 resonance drops of 3 percent at the first burst, 14 were called abrupt, and none of 56 of 1 percent. Before the fourth burst 16 of 56 drops of
  1 percent were called.
- **Which law should shape the bursts** was compared on 42 simulated structures, and the series' own law stays. A pseudo-inverse
  that drops nearly nothing leaves the same model. One that drops the weak directions uses 4.5 dB less drive on built-up
  structures and leaves 42 percent of the lines outside 3 dB in place of 14. A minimum-drive law was not compared.
- **Shaker ratings** are checked against the acceleration predicted at the control each drive moves most,
  which stands in for the shaker's own motion.
- **Equivalent full-level seconds** count power. They are not a damage figure.
- Sine detail at the resonances and low-level pulses are planned stages and are not built.

### The Over-Test Experiment

Scored on 2026-12-24 on two machines, with pass lines fixed before. Every figure is from simulation, on structures made by a
generator: 42 ordinary ones, and 48 difficult ones, many with two states, of which 47 were climbed. Twelve of the difficult ones,
with steep and lightly damped resonances, were also run with four other random signals, which were tried on no other structure. The two machines agreed: every
one of 1,458 bursts had the same outcome and verdict on both.

| What the Climb Exposed the Structures To | A Burst at 10 dB or More Over | A Burst at 6 dB or More Over | Dose of a Burst | Result |
|---|---|---|---|---|
| **Line** | 6 s | 8 s | 150 s | |
| Ordinary structures | 0 s | 2 s | 88 s | Passed every line |
| Difficult structures | 6 s | 6 s | **189 s** | Failed, on the dose. The time at 10 dB is on its line, with no margin |
| Twelve of them, four other signals | 2 s | **10 s** | **301 s** | Failed with each of the four. With one, the time at 6 dB is over its line |

The dose is judged only on bursts that read less than 6 dB over when they are played again. The largest dose of the other bursts was 881,558 s.
With one of the four other signals a survey also went over the dose line, at 157 s.

What it means for a user:

- **On an ordinary structure of that set** the climb kept to every line, and a level it reached kept to every line
  with another random signal.
- **On an article with two states the cuts do not bound the dose,** and the time over a limit is not shown to be bounded either. One
  burst stood 6 dB or more over its limit for 10 s before it was cut.
- **On such an article a level that Model Finder reached is not shown to be safe for another signal.** One level was
  completed at 0.43 dB under its limit and judged as predicted. Played again with another signal it read 15.6 dB over.

No further experiment is planned. What was found is stated as limits at the top of this page, and Model Finder stays
on the simulator until all four conditions there are met.

The engine that was scored is commit `dd1e2cd5f`. The engine has changed since, for faults that a review found, so
these figures are those of the scored engine only. How many real articles are like the difficult structures is not known.
