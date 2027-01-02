# The Model Finder Screens

Model Finder is in Acquire & Control, under Specialized. It measures how an article answers its
drives at rising levels and stores the result as an article model (`docs/article-model.md`). This
page goes through its screens. `docs/model-finder.md` describes the measurement and
`docs/model-finder-service.md` what the control service does.

**It runs only on the simulator.** With any other station selected the screen says Simulator Only
and gives the service's reason. A setup can still be made and checked there. Arm and Start are not
offered, and the service refuses them.

**Model Finder reports what it played; it does not certify any level as safe for another signal.** Two
things are limits of it. A jump between two states at one drive level can not be foreseen by any
protection, and a moderate excess of 5 to 8 dB with several drives can last about 10 seconds before it is
cut. A ceiling that a person types bounds what the climb itself plays, and neither of those
(`docs/model-finder.md`).

Without a structure from a project the simulator plays the one that a test on the same channel table
plays, so a test can start from the model at once. With one drive that is the structure of Random, Mixed
Mode and TWR, for 1 to 8 gauges. With several it is the structure of MIMO Random, for 4 by 4, 12 by 6,
24 by 24 or 72 by 24, gauges by drives. For any other table the setup says which sizes there are.

These structures answer the same at every level, and the page says that no change with level can be
told. The Station panel gives the resonances of the one-drive structure as near 200 and 550 Hz. Run with
the first setup, the page lists both at every level, near 205 and 551 Hz, and the smallest change of
frequency it can tell on them is under one percent. To see an article change with level on the
simulator, give it a structure file with `softening` from a project (`docs/plant-file.md`). A model
remembers what it was measured on, and a test that would run on another simulated structure refuses it
by name. Random and MIMO Random play a structure file; Mixed Mode and TWR do not.

While a run is live its state and Abort are in the top bar of every workspace and every tab. Cmd or
Ctrl and period aborts it from any of them.

## Setup

Setup has five tabs, with a summary beside each. The control service checks the setup as you edit.
The summary shows the plan it returns, every refusal and note in its words, and what is left to fix.
When nothing is missing it says how many warnings are left to read and on which tabs, each a click away.
A number that cannot be right is marked on its own field as it is typed.

The first setup is filled in so that only the article is left to name. Its test and its drive ceilings
are marked **Example, Not Yet Set** until you edit them or choose **These Are My Values**. Enter your
own before you run: they set how hard the article is shaken.

**Save Setup**, **Open Setup** and **Open Setup From Run**, over the summary, keep and reopen the
setup in the open project (`docs/run-data.md`). A saved setup holds each test's reference as the
service built it, not the breakpoints it was typed as. Opened, its tests show a reference already
made. What a person set on an applied setup is not part of it: the ceiling over 75 percent, and a
protection turned off.

| Tab | What It Holds |
|---|---|
| Channels | The channel table, each drive's ceilings and shaker, and the response limits |
| Article & Setup | The design and unit on the table, the fixture and the mounting |
| Tests | The frame, and the tests the model is for, each with its reference |
| Levels | The ceiling, the ladder, the plan, the budget and the protections |
| Run Record | The run's title, the operator, the article, notes, and whether time histories are kept |

**Channels.** Every enabled control row is a control gauge. An enabled monitor row is measured, and
is watched against a limit once you give it one.

**Tests.** A reference is a table of breakpoints, one for every control or one each, or a reference
already made: read from a file, or copied from the MIMO Random setup. From breakpoints the controls
are independent of each other. A sample rate measures up to its 1/2.56. When a test goes higher the
screen says what is left out and the rate that keeps it. The band and the lines the first setup has
are chosen for the tests that start from the model, each with the values its own screen fills in: 10 to
2050 Hz, with lines 1 Hz apart on a station of one drive, for Random, Mixed Mode and TWR, and
0.78 Hz apart on one of several, for MIMO Random. The service shapes the bursts to the test with the
highest response and the list says which that is.

**A limit for Mixed Mode: a resonance narrower than 3 Hz.** Mixed Mode's own lines are half a hertz apart,
between those of the filled-in frame. It refuses the model (`model_resolution`) where a resonance
is narrower than 3 Hz at half power, and says which. That is not rare: the width is twice the damping times the
frequency, so at 2 percent damping every resonance under 75 Hz is narrower, and at 1 percent every one under
150 Hz. When you expect one in the test's band, and the model is for Mixed Mode, set the lines by hand before the run: leave the sample rate at 8192 Hz and the test at 10 to 2050 Hz, and give
**Frame** 16,384 samples. The lines are then 0.5 Hz apart and Mixed Mode reads them as they are. Random and TWR
take that model too. What it costs, with the levels as they are filled in:

| | 8192 samples | 16,384 samples |
|---|---|---|
| Lines | 1 Hz apart | 0.5 Hz apart |
| Frame | 1 s | 2 s |
| Each opening survey | 22 s | 44 s |
| Each burst | 43 s | 86 s |
| The whole plan, driven | 5 min 36 s | 11 min 12 s |
| The same if the article is slow to come back | 10 min | 14 min 52 s |
| The protections look at the limits | Every 1 s | Every 2 s |
| Between those, they look for a large excess | Every 0.125 s | Every 0.25 s |

The drives still fall in 0.4 s after a cut. So an excess can last about twice as long before the drives come down, and the article is shaken for twice as
long at each level. If the model is already measured, give Mixed Mode a frame of 8192 samples instead: its lines
are then the model's own, 1 Hz apart, and its control is that much coarser.

A very sharp structure can stop the opening survey, with either frame: at the survey's level one line of a
control already stands over its full-level limit. The survey mostly finds that and turns itself down, but
one high reading in its first steps ends the run. The card then says **Failed: One Line Read Over Its Limit
in the Opening Survey**, and which gauge read how far "over its full-level limit", at what frequency and at
what survey level. When a sharp resonance stands there and the gauge is sound, starting again unchanged
plays the same signal and is likely to stop again. Go back to 8192 samples, which plays another, and give
Mixed Mode 8192 samples too. Lowering the amplifier's gain is no cure: the survey raises the drive to the
same response.

### The Levels Tab

![The Levels tab: the ceiling and the ladder, the plan against time, and what the article sees](screenshots/model-finder-levels-light.png)

- **Ceiling** is a percent of the highest test, by amplitude. A setup may ask for 75 percent at
  most. **Set Above 75%** raises it on the applied setup. It is a person's act and asks why.
- **Ceiling for This Article** is there only on a station that is not armed without one, which no station
  that may run Model Finder is today. A person types the highest level the climb may play, their name and
  why. The ceiling and the reason start empty in every run, and Arm and Start say what is missing until it is
  set. A screen that
  does not hold control can read it and not change it.
- **Climb** has the levels in dB from the ceiling, the length of a burst, how far the drive may grow
  on any line beyond the step, and the exposure budget. **Gauge Drop**, 3 to 20 dB and usually
  10, is how far a control or a limit gauge may read under its prediction before the run holds: a limit gauge that came
  off protects nothing, and a control gauge that came off makes the next level too high. A setup saved with the older
  name, Limit Gauge Drop, opens with its value. Without a budget of its own a run may spend
  three times the plan's exposure, and the screen says that number. A climb whose highest level is no
  higher than the surveys is warned of.
- **What the Run Does** draws the planned level against time. The region over the ceiling is shaded.
- **What the Article Sees** has a row for each survey and each level: the response against the
  highest test, the time, and the time at the ceiling that carries the same power. The total is read
  against the budget. A second table has a row for each control gauge, by its channel and name, with its
  rms in the surveys and at each level. Under it is the longest the run may drive when the
  article is slow to come back.
- **Protections** has the three, each On or Off in words and by shape. They are on for every new
  setup. Turning one off, or on again, is a person's act on the applied setup, before it is armed. It
  asks why. The screen then shows who changed it, when and the reason.

Half steps, and levels tried again, are not in the plan, because nobody knows of them before the run. Neither is the drive each level will take: that is worked
out from the opening surveys, and the run shows it from then on.

## The Climb

Proceed to Run applies the setup and opens the run screen. Beside the verbs it says what Start is about
to do: how high the run goes, how long it drives, which protections are off, and what ends it. Start arms the run and starts it. The run
measures the noise floor, plays the opening survey twice, climbs, and plays the survey again until the article is back.
Stop and Abort stay at the top of the screen wherever it is scrolled to. Any connected screen has
them, in control or not.

![The climb: the running response of the burst playing against its limit, its prediction, and the steps with the bursts to come](screenshots/model-finder-climb-dark.png)

- **The run clock** has the time since the start, holds included, the time driven, and the drive
  still to come with the half steps the run has added.
- **Playing Now** has the burst that is playing: the stage it is at on its way to its level, the
  frame, and the running response of one gauge against its limit, its prediction and what was asked
  for. Under it are how near a limit the run is now, the reading that came nearest to a cut while
  this burst played, and what the model predicts of each drive and gauge at the burst's full level. A reading
  over few frames scatters more and is allowed for, so the one nearest to a cut need not be the
  highest. Between two bursts it has the prediction of the next one, and during a survey the running
  response alone. It follows the states the service sends, a few a second at most.
- **Frequency Response by Level** draws one gauge's response to one drive at every level so far, each
  level in its own line style. Phase, coherence and the singular values are beside it. **Surveys**
  draws the opening survey, its repeat and the closing one over each other instead, and says by how
  much the opening pair differ. **All Pairs** draws the magnitude of every gauge from every drive at
  once, small and side by side: a row to a gauge, a column to a drive. It opens with the survey and the
  highest level, and **Every Level** adds the rest. The plots of one gauge share a scale. Where a point
  stands for several lines it is the largest of them, so no peak is lost. Choose a plot to open that
  pair full size.
- **Burst Against Its Prediction** draws a finished burst: measured solid, predicted dashed, the
  limit dotted, what was asked for dash-dot. Its tables give each control's rms and largest error,
  each drive's voltage, the reading that came nearest to a cut and how long a limit was passed,
  and what lowered the drive and on how many lines.
- **Steps** lists the surveys and the bursts in order, each burst with its verdict in words and by
  shape: As Predicted; Level Dependent and Smooth; Abrupt; or Not Judged. A burst that did not reach
  its level says what became of it. Under the name of a burst are its one level in the model, by the number
  the model's page and every test's screen give it, and the values of that level: what was asked, from the
  ceiling and from the highest test, and what the controls measured. Level 0 is the survey. The bursts to come
  are under them, with half steps and levels
  tried again as the run adds them. Choose a finished burst to draw it.
- **Predicted by Level** is there once both opening surveys are measured. For each level it has every
  drive against its ceiling and every shaker rating that can be checked, and it says when a level
  would be refused and why. The level the drives play now reads Playing Now. **Where the Drive Is Lowered**
  draws each notch of 1 dB or more, up to
  twelve a level, hanging as deep as the drive is lowered there. Each cause has a hatch of its own as
  well as a color: a response limit, a widened dip, neighboring lines, or the growth cap. The table
  under it lists the notches of one level; choose another by its name. The run works it out again
  after every burst, and a level that was played keeps the prediction it had.
- **Notes from the Run** has what the run noted by itself. One is a resonance narrower than two lines:
  its peak reads too low, the climb may be held or cut under its ceiling, whether it moves with level may
  not be judged, and the note names the frame that measures it.
- **Response Against the Limits** shows how far each gauge's worst line stayed under its full-level
  limit in the last finished burst. It is averaged over the whole burst, so it differs from the reading nearest
  to a cut, which is over the frames so far.
- **What the Article Has Seen** is the time driven, the seconds at the ceiling against the budget
  and where the budget comes from, and the highest response measured.
- **Resonances** compares each resonance now with the opening survey. Damping is given as read in each,
  and is read no finer than the frequency: a difference of fewer percentage points than the Smallest
  Change Told is not told at this frame. A resonance only a few lines wide reads more damped than it is.

- **Protections** has the three protections and the ceiling. When a person typed the ceiling for the
  article, **Lower the Ceiling** is there while the run is live, also at a hold. It asks for the new
  ceiling, your name and a reason, and it only goes down: a higher one needs a new run. A burst over the
  new ceiling comes down at the next frame, and no later one passes it. Up to one frame length can still play
  at the old level, and the fall takes 0.4 s. **Abort** is at once. A ceiling under the level of the
  surveys stops the run. The last one is shown with who lowered it and why.

## A Hold

After an abrupt step, or anything else the run may not decide alone, the drives go to zero and the
run waits.

![A hold after an abrupt step: what changed, and the two ways on](screenshots/model-finder-hold-light.png)

The card says what happened and what changed, and offers only what the service allows from there.
**Continue** goes on, and the card says to what. **End the Climb** goes to the closing survey and
stores what was measured. Each needs your name and a reason. The name you gave when the station asked who you
are is filled in. Type another when somebody else is at the seat. An abrupt step is told by the resonance, its
frequency, how far it moved and the gauge that showed it most. Where the level has no peak of that resonance
the card says so: the movement is then read from the response around it. Both are kept in the record and in the service's register
of holds, with the name of the seat. An agent
cannot release a hold. Stop ends the run where it is. The clock goes on through a hold.

| The Hold | What Continue Does |
|---|---|
| The last step was abrupt | Goes on with the climb |
| The last step could not be judged: its averages scatter too much | Goes to the next level without a verdict |
| A burst read far over a limit | Goes to the closing survey. No higher level is played |
| A level was not reached | Goes to the closing survey |
| The opening surveys differ | Accepts them and climbs |
| An input overloaded, or a survey went over a limit | Plays the part again |
| The closing survey went over a limit | Takes the closing survey again, from its lowest level up |
| An earlier hold on these channels was not acknowledged | Acknowledges it and starts the run. Nothing has been driven |
| A limit gauge reads far under its prediction | Goes to the closing survey. No higher level is played |
| A control gauge reads far under its prediction | Goes to the closing survey. No higher level is played |

When a gauge fell, the card names it by its channel and says how far. Suspect the gauge, its cable or its mounting, not
the article: with the drives at zero, check that it is firmly attached, that its cable is whole and seated at both ends,
and that its input and sensitivity are right. A control gauge matters as much as a limit gauge, since every level is shaped to what it
reads. The level at which it fell is not in the model.

In the closing survey there is no climb left to end, so the card offers only Continue. Stop then ends the run
and stores the levels measured, and nothing says whether the article changed. A run that is stopped at any hold leaves
that hold open on its channels: the next run there, by Model Finder or from a stored model, holds until a person acknowledges it.
The end card says **A Hold Stays Open**, and why. It says so too of a burst that was cut on a response limit when the run ended
before a later one was played to its end: nobody was waited for there, and the next run holds all the same.
A closing survey that stayed under its level, because the next step up would have passed a limit, says by how much in the
Steps list and in its message.

## The End

![The end of a run: how it ended, the closing survey, and the stored model](screenshots/model-finder-end-light.png)

The card says how the run ended, and names what the way to its end leaves open. A run let past an
abrupt step ends as **Completed, After 1 Hold Was Released**, with the level, who released it, why, and
what that means for using the model. A run that reached fewer levels than it planned ends as **Completed, 1 of 3 Levels Reached**. A response limit
that was passed is named, and whether the burst was cut. **Completed** alone means that the closing survey matched the opening one.
Any other reading is in the title (**Completed, Not Back Within the Time Allowed**; **Completed, Different at the End**;
**Completed, Closing Survey Not Judged**), with what to do before the model is used. A run stopped in its closing survey
says that the survey was started and stopped, or that nothing was playing yet when the stop came. One line
says how far the resonances changed with level, and the smallest change this measurement can tell. A
smaller difference between two readings is not stated as a change. The table of resonances has both
for each. The highest level is the one reached, with the one asked
for beside it when they differ. The card also says whether the closing survey matches the opening one, and where the
model is stored, with its identity and whole content hash. **Open the Model** adds the model to the
project, once, and opens its page (`docs/article-model.md`, "Reading the Page"). **Open in Analysis** shows
the run itself, which is added to the project as it ends. To start a Random, Mixed Mode, TWR or MIMO Random test from the model, copy the folder shown here into that
test's **Start From a Stored Model**, and state the same design and serial number there: without the serial number
its check is compared and never judged (`docs/random.md`, "Starting From a Stored Model"). When no model was stored the card gives the reason and still names the article. An
aborted run stores none, and the card says how far into its frame the drives stopped.

A stop, an abort, a protection or a fault breaks off whatever is playing. The card then says **Not Finished, Left Out**: which burst or
survey it was, who or what ended it, how long it was driven, and for a burst the reading nearest to a cut. It counts in the time and the
exposure and gives no reading, because the drives came down in it. In Steps that burst has the tag **Left Out**, and a survey says "Not
finished, left out" and not "Not measured". The page and the report of a model stored after a stop say the same.

**Report** on the model's page makes a report of the model, to print or save. So does **The recorded
run's test** in Report, when the project holds a Model Finder run.

Under how the run ended the card says what to do next. A run that ends short of its plan is named:

| How It Ended | What to Do |
|---|---|
| One level was not reached | Read on its burst what kept it down. Climb again only if you need the level |
| The exposure budget is spent | Raise the budget or shorten the bursts, and start a new run |
| As many bursts as a run may play | Ask for fewer levels |
| The next level needs more drive than its ceiling | Check the ceiling and the gain, or lower the climb |
| The next level would pass a response limit | Check the limit. If it is right, the climb may go no higher |
| The next level is over the shaker's rating | Check the shaker record, lower the climb, or use a larger shaker |
| A person ended the climb at a hold | Look at the step the run held at |
| A burst read far over a limit | Look at the article and the gauge before anything else is played |
| The gauges did not follow the drives | Check the wiring and the sensitivities, or lower the noise |
| A limit is too near the noise | Lower that gauge's noise, or raise its limit (a control's comes from the tests) if the article allows it |
| A control gauge does not answer | Check that gauge, its cable and its sensitivity |
| One line read over its limit in the opening survey | If the gauge is sound, a sharp resonance there is the likely cause. The same setup plays the same signal again: go back to 8192 samples, or choose another frame. If the survey stood far over the level it looks for, lower the amplifier's gain |
| A limit gauge does not answer in an opening survey | Check that gauge, its cable and its input. No level was played. A person may turn its limit off, and the run records who |
| A limit gauge fell far under its prediction in the climb | Check that gauge and its mounting. The model holds the levels measured |
| A control gauge fell far under its prediction in the climb | Suspect that gauge, its cable or its mounting, not the article. The model holds the levels measured before it fell |
| The run's folder is not complete: it was deleted, or could not be written | Note what the article has seen from the screen. No model is stored. Check the disk, and start again |
| The survey did not reach its level | Check the amplifier gains, the wiring and the sensitivities |
| A drive could not be worked out | Check that every drive moves the control gauges |
| A result could not be worked out | Check for a dead or overloaded gauge, and start again |
| The station did not answer | Check its connection and that nothing else uses it |

### The Closing Survey

An article that softens with level can take a while to recover. A closing survey that does not match
the opening one is taken again until one matches, for up to 300 seconds of drive (three surveys at least) and within
the exposure budget. The card says how many were taken and how long after the climb the last one began.

![A run that ended with the article not back within the time allowed](screenshots/model-finder-coming-back-dark.png)

| Verdict | What It Means |
|---|---|
| Unchanged by This Run | The last survey matches the opening one |
| Not Back Within the Time Allowed | It does not match yet. It was still getting nearer, or the budget ended the wait. This is not an alarm. Let the article rest and check the model again |
| Different at the End of the Run | It does not match, and the closing surveys did not see it coming back. The mark is a triangle for a small difference and a cross for a large one |
| Not Judged | A gauge was set aside, an input or a drive changed, or the averages scatter as much as the difference |

Each has a shape of its own. A verdict says what was measured and never why. An article that recovers
slowly can still read Different: a low-level survey later shows whether it recovers.

A gauge that fell quiet while the others did not is set aside: the card names it, says how far it fell,
and compares the others. Check the gauge before you trust the reading.

### Survey Again

While the last reading is not Unchanged, a finished run offers **Survey Again**. It plays one low-level
survey and compares it with the opening one. The card says beforehand its level, its time and what the
article will have seen. Type your name, which is kept with the survey. The drives come on as soon as you press it. Stop and Abort work as in the
run. Only a person in control may press it.

![A run that read different at its end, and three surveys taken again: stopped, still different, and back](screenshots/model-finder-survey-again-light.png)

Each survey is added under the reading the run ended with, which stays: **Came Back After N min**,
**Still Different After N min**, or **Not Measured** when it was stopped. The stored model does not
change. Its page and its report show the same readings once you press Show the Model again.

### When a Hold Cannot Be Recorded

The control service keeps every open hold in a register, in the folder `model_holds` of its data folder (under `simulate` there, with the simulator). While it cannot
write there, Arm, Start, a hold's release and Survey Again are refused as **The Register of Holds Cannot Be Written**, since a hold that is not kept would not be met.
So is a start from a stored model in Random, Mixed Mode, TWR or MIMO Random, in Step or at a level. Nothing is played by a request that is refused, and an armed run stays armed: press Start again once the folder can be written.
A run that raised a hold then ends with **A Hold Stays Open and Could Not Be Recorded**. Check that the disk is there and has
room, and that the folder may be written. Leave the control service running until then: it tries to write the hold every
two seconds, and loses it when it is closed before.

## What the Screens Do Not Do

- Run on hardware.
- Show in Setup the drive each level will need. The plan gives levels, times and exposure. The
  prediction comes with the opening surveys.
- Set the level of the opening survey. Some of the service's messages say to raise it.
- Choose the burst law. A burst uses the pseudo-inverse on each line, unless a setup taken from the
  service names another, which is kept.
- Draw the phase or the coherence of every pair at once. All Pairs has the magnitude alone.

These parts of a climb are not yet offered, by the service or by the screens: sine detail at the
resonances, bursts of short pulses, a run without its closing survey, and shaping of a burst's
envelope.
