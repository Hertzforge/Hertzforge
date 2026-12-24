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

| Tab | What It Holds |
|---|---|
| Channels | The channel table, each drive's ceilings and shaker, and the response limits |
| Article & Setup | The run's title, the design and unit on the table, the fixture and the mounting |
| Tests | The frame, and the tests the model is for, each with its reference |
| Levels | The ceiling, the ladder, the plan, the budget and the protections |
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
  on any line beyond the step, and the exposure budget.
- **What the Run Does** draws the planned level against time. The region over the ceiling is shaded.
- **What the Article Sees** has a row for each survey and each level: the response against the
  highest test, each control's rms, the time, and the seconds at the ceiling that carry the same
  power. The total is read against the budget.
- **Protections** has the three, each On or Off in words and by shape. They are on for every new
  setup. Turning one off, or on again, is a person's act on the applied setup, before it is armed. It
  asks why. The screen then shows who changed it, when and the reason.

Half steps, and levels tried again, are not in the plan, because nobody knows of them before the run.

## The Climb

Proceed to Run applies the setup and opens the run screen. Start arms the run and starts it. The run
measures the noise floor, plays the opening survey twice, climbs, and plays the survey once more.
Stop and Abort stay at the top of the screen wherever it is scrolled to. Any connected screen has
them, in control or not.

![The climb: the response at each level so far, the steps with their verdicts, and the burst playing](screenshots/model-finder-climb-dark.png)

- **Frequency Response by Level** draws one gauge's response to one drive at every level so far, each
  level in its own line style. Phase, coherence and the singular values are beside it.
- **Burst Against Its Prediction** draws a finished burst: measured solid, predicted dashed, the
  limit dotted, what was asked for dash-dot. Its tables give each control's rms and largest error,
  each drive's voltage, and what lowered the drive and on how many lines.
- **Steps** lists the surveys and the bursts in order, each burst with its verdict in words and by
  shape: As Predicted; Level Dependent and Smooth; Abrupt; or Not Judged. A burst that did not reach
  its level says what became of it. Choose a burst to draw it.
- **Response Against the Limits** shows how far each gauge's worst line stayed under its full-level
  limit in the last finished burst.
- **What the Article Has Seen** is the time driven, the seconds at the ceiling against the budget,
  and the highest response measured.
- **Resonances** compares each resonance now with the opening survey.

**The burst that is playing is shown as playing, and nothing more.** The service sends a burst's
numbers when it has ended, so there is no live spectrum and no running reading. The screen moves on
burst by burst.

## A Hold

After an abrupt step, or anything else the run may not decide alone, the drives go to zero and the
run waits.

![A hold after an abrupt step: what changed, and the two ways on](screenshots/model-finder-hold-light.png)

The card says what happened and what changed, and offers only what the service allows from there.
**Continue** goes on, and the card says to what. **End the Climb** goes to the closing survey and
stores what was measured. Each needs a reason, which is kept in the record with your name. An agent
cannot release a hold. Stop ends the run where it is.

## The End

![The end of a run: how it ended, the closing survey, and the stored model](screenshots/model-finder-end-light.png)

The card says how the run ended, whether the closing survey matches the opening one, and where the
model is stored, with its identity and whole content hash. **Open the Model** adds the model to the
project and opens its page (`docs/article-model.md`, "Reading the Page"). **Open in Analysis** opens
the run itself. When no model was stored the card gives the reason. An aborted run stores none.

## What the Screens Do Not Do

- Run on hardware.
- Show the burst that is playing, or how near its limits it is, before it ends.
- Show before the run which lines the drive will be lowered on, or the drive and response each level
  is expected to need. The plan gives levels, times and exposure.
- Save the setup as a named setup. The draft is kept on this computer until it is changed.
- Choose the burst law. A burst uses the pseudo-inverse on each line, unless a setup taken from the
  service names another, which is kept.
- Draw every gauge and drive at once. Pick one pair at a time.
