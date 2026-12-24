# The Model Finder Screens

Model Finder is in Acquire & Control, under Specialized. It measures how an article answers its
drives at rising levels and stores the result as an article model (`docs/article-model.md`). This
page goes through its screens. `docs/model-finder.md` describes the measurement and
`docs/model-finder-service.md` what the control service does.

**It runs only on the simulator.** With any other station selected the screen says Simulator Only
and gives the service's reason. A setup can still be made and checked there. Arm and Start are not
offered, and the service refuses them.

## Setup

Setup has five tabs, with a summary beside each. The control service checks the setup as you edit.
The summary shows the plan it returns, every refusal and note in its words, and what is left to fix.

**Save Setup**, **Open Setup** and **Open Setup From Run**, over the summary, keep and reopen the
setup in the open project (`docs/run-data.md`). A saved setup holds each test's reference as the
service built it, not the breakpoints it was typed as. Opened, its tests show a reference already
made. What a person set on an applied setup is not part of it: the ceiling over 75 percent, a
protection turned off, and the last burst with narrow dips.

| Tab | What It Holds |
|---|---|
| Channels | The channel table, each drive's ceilings and shaker, and the response limits |
| Article & Setup | The run's title, the design and unit on the table, the fixture and the mounting |
| Tests | The frame, and the tests the model is for, each with its reference |
| Levels | The ceiling, the ladder, the plan, the budget, the protections and the last burst |
| Run Record | The operator, the article, notes, and whether time histories are kept |

**Channels.** Every enabled control row is a control gauge. An enabled monitor row is measured, and
is watched against a limit once you give it one.

**Tests.** A reference is a table of breakpoints, one for every control or one each, or a reference
already made: read from a file, or copied from the MIMO Random setup. From breakpoints the controls
are independent of each other. The service shapes the bursts to the test with the highest response
and the list says which that is.

### The Levels Tab

![The Levels tab: the ceiling and the ladder, the plan against time, and what the article sees](screenshots/model-finder-levels-light.png)

- **Ceiling** is a percent of the highest test, by amplitude. A setup may ask for 75 percent at
  most. **Set Above 75%** raises it on the applied setup. It is a person's act and asks why.
- **Climb** has the levels in dB from the ceiling, the length of a burst, how far the drive may grow
  on any line beyond the step, and the exposure budget. Without a budget of its own a run may spend
  three times the plan's exposure, and the screen says that number.
- **What the Run Does** draws the planned level against time. The region over the ceiling is shaded.
- **What the Article Sees** has a row for each survey and each level: the response against the
  highest test, each control's rms, the time, and the seconds at the ceiling that carry the same
  power. The total is read against the budget.
- **Protections** has the three, each On or Off in words and by shape. They are on for every new
  setup. Turning one off, or on again, is a person's act on the applied setup, before it is armed. It
  asks why. The screen then shows who changed it, when and the reason.
- **One More Burst** has the last burst with narrow dips. It plays the top level once more with
  narrower dips in the drive, to measure each resonance nearer the amplitude the test asks of it. It
  is a person's switch and is off for every new setup. Its cost is beside it: one more burst at the
  ceiling, and a drive that may rise by 12 dB on a line over the burst before. It needs all three
  protections on. It has not been proven (`docs/model-finder.md`, "The Last Burst With Narrow Dips").

Half steps, and levels tried again, are not in the plan, because nobody knows of them before the run.

## The Climb

Proceed to Run applies the setup and opens the run screen. Start arms the run and starts it. The run
measures the noise floor, plays the opening survey twice, climbs, and plays the survey once more.
Stop and Abort stay at the top of the screen wherever it is scrolled to. Any connected screen has
them, in control or not.

![The climb: the running response of the burst playing against its limit, its prediction, and the steps with the bursts to come](screenshots/model-finder-climb-dark.png)

- **The run clock** has the time since the start, holds included, the time driven, and the drive
  still to come with the half steps the run has added.
- **Playing Now** has the burst that is playing: the stage it is at on its way to its level, the
  frame, and the running response of one gauge against its limit, its prediction and what was asked
  for. Under it are how near a limit the run is now, the reading that came nearest to a cut in this
  burst, and what the model predicts of each drive and gauge at the burst's full level. A reading
  over few frames scatters more and is allowed for, so the one nearest to a cut need not be the
  highest. Between two bursts it has the prediction of the next one, and during a survey the running
  response alone. It follows the states the service sends, a few a second at most.
- **Frequency Response by Level** draws one gauge's response to one drive at every level so far, each
  level in its own line style. Phase, coherence and the singular values are beside it. **Surveys**
  draws the opening survey, its repeat and the closing one over each other instead, and says by how
  much the opening pair differ.
- **Burst Against Its Prediction** draws a finished burst: measured solid, predicted dashed, the
  limit dotted, what was asked for dash-dot. Its tables give each control's rms and largest error,
  each drive's voltage, the reading that came nearest to a cut and how long a limit was passed,
  and what lowered the drive and on how many lines.
- **Steps** lists the surveys and the bursts in order, each burst with its verdict in words and by
  shape: As Predicted; Level Dependent and Smooth; Abrupt; or Not Judged. A burst that did not reach
  its level says what became of it. The bursts to come are under them, with half steps and levels
  tried again as the run adds them. Choose a finished burst to draw it.
- **Response Against the Limits** shows how far each gauge's worst line stayed under its full-level
  limit in the last finished burst.
- **What the Article Has Seen** is the time driven, the seconds at the ceiling against the budget
  and where the budget comes from, and the highest response measured.
- **Resonances** compares each resonance now with the opening survey.

## A Hold

After an abrupt step, or anything else the run may not decide alone, the drives go to zero and the
run waits.

![A hold after an abrupt step: what changed, and the two ways on](screenshots/model-finder-hold-light.png)

The card says what happened and what changed, and offers only what the service allows from there.
**Continue** goes on, and the card says to what. **End the Climb** goes to the closing survey and
stores what was measured. Each needs a reason, which is kept in the record with your name. An agent
cannot release a hold. Stop ends the run where it is. The clock goes on through a hold.

| The Hold | What Continue Does |
|---|---|
| The last step was abrupt | Goes on with the climb |
| The last step could not be judged: its averages scatter too much | Goes to the next level without a verdict |
| A burst read far over a limit | Goes to the closing survey. No higher level is played |
| A level was not reached | Goes to the closing survey |
| The opening surveys differ | Accepts them and climbs |
| An input overloaded, or a survey went over a limit | Plays the part again |

## The End

![The end of a run: how it ended, the closing survey, and the stored model](screenshots/model-finder-end-light.png)

The card says how the run ended, whether the closing survey matches the opening one, and where the
model is stored, with its identity and whole content hash. **Open the Model** adds the model to the
project and opens its page (`docs/article-model.md`, "Reading the Page"). **Open in Analysis** opens
the run itself. When no model was stored the card gives the reason and still names the article. An
aborted run stores none, and the card says how far into its frame the drives stopped.

Under how the run ended the card says what to do next. A first survey that cannot be used ends the
run before its climb, by name:

| How It Ended | What to Do |
|---|---|
| The gauges did not follow the drives | Check the wiring and the sensitivities, or lower the noise |
| A limit is too near the noise | Lower that gauge's noise, or raise its limit (a control's comes from the tests) if the article allows it |
| A control gauge does not answer | Check that gauge, its cable and its sensitivity |
| The survey did not reach its level | Check the amplifier gains, the wiring and the sensitivities |

**The closing survey of an article that changes with level.** An article whose resonances move with
level and come back can still read Drifted or Changed at the end, though every step read as
predicted and nothing about it changed for good. Look at the resonances by level before you take
Changed to mean damage.

## What the Screens Do Not Do

- Run on hardware.
- Show before the run which lines the drive will be lowered on, or the drive and response each level
  is expected to need. The plan gives levels, times and exposure. A burst's prediction comes with the
  burst.
- Set the level of the opening survey. Some of the service's messages say to raise it.
- Choose the burst law. A burst uses the pseudo-inverse on each line, unless a setup taken from the
  service names another, which is kept.
- Draw every gauge and drive at once. Pick one pair at a time. The service answers for one pair a
  request.

These parts of a climb are not yet offered, by the service or by the screens: sine detail at the
resonances, bursts of short pulses, a run without its closing survey, and shaping of a burst's
envelope.
