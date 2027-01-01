# Deriving a Test Specification

The Specify workspace takes measured or tabulated data about an environment and works it into a test
specification, one stage at a time, and keeps a record of every step so the result can be shown,
questioned and run again. It writes specifications for random, random with tones, swept sine,
shock and replication, for one control point or several shakers.

Specify stands in the list of workspaces at the left with the others. **To take it out of the list**,
click the version number at the bottom left of the window, below the list of workspaces, and untick
**Show the Specify workspace** in the menu that opens; the choice is kept on this computer, and ticking
it puts the workspace back.

Everything on this page was checked on simulated or synthetic data. No specification it made has been
run on hardware. [Limits](#limits-and-what-has-not-been-verified) lists what else has not been
checked.

## What It Is For, and What It Is Not

It answers "where does this level come from?". For each number in a specification the record holds
the data it was read from, the operation that made it, its settings, who chose each setting, what was
wrong with the data and what was done about that.

It does not decide for the owner of the environment. It does not know whether three records are
enough, whether a peak is real, how much margin a program wants or whether a structure fails by
fatigue. Where a choice needs that knowledge it stops and asks, and what a person answers is kept
under their name. Standards are named as references for a number or a method. The workspace does not
say that a test meets one.

Two words are used with care on this page. A default is **published** where a document gives the
number, and the document is named. It is **this project's own** where no source was found: a starting
value to be judged, not a rule.

![Simulated: the Specify workspace at Sources, with the service life and its event on the left, the seven stages
and the form in the middle, and the selected record on the right](screenshots/specify-workspace.png)

## The Flow

A **service life** (an environment) holds the events an article sees. Each event has a kind, a length,
a number of occurrences and its sources. A **derivation** belongs to one event, and is the list of
steps from its sources to its specification. The seven stages are the order the steps are usually
worked in. They are not enforced: a stage can be left out or gone back to.

**A step done again** takes the place of the step it does again: the same operation at the same stage on
the same input. Its product keeps the name the first had, and what was made from the old product is stale
until it is done again too, unless the new one holds the same. A form never opens on what it made itself: Add
Margin opens on the profile without the margin and Shape Profile on the limit, with the values the step in the
derivation was run with, and run on that again they ask to replace their step. **Start over** gives the defaults. It can be done again from other sources, such as
the screened copies of the records it read. What follows it then rests on what took the old one's place. The record keeps the step that was replaced, under *What is no longer in it*. An
agent does its own steps again and leaves a person's standing. What an issued revision or another derivation
rests on is never written over: the new product is then an object of its own. Screen Data always reads the
event's sources, a screened copy named to it standing for its source, and keeps what a person stated or
decided about the data.

**Several stale steps** are one finding with one action, **Bring Up to Date**, which runs each of them again in
order, once, with its own recorded values, and takes a changed source as it is now. A source taken out of the
event is left out of every step that read it, with what was stated for it, and the answer names it and the steps.
A source added to the event after a step that reads its sources ran makes that step and what follows stale too, a finding
names it, and nothing is issued until it is read or taken out of the event. A source the event had when the
step ran, and that was not ticked, holds nothing: the plan of the environment says how many of them the revision read.
Where that cannot be done by a rule, nothing is run and the finding says what to do: remove a step that read only
that source, or was recorded by hand on it; where the event has no source left, add one. Its preview says
how many steps that is, and which. If one step cannot be run, nothing is
changed. Where a product they read was deleted, the finding says which steps to do again first. A step that is
still stale after it is named, with why. **Remove Step** takes a step and what it made out of the derivation. A step that used what it made is
then open, and the finding says which input is gone. **Undo Last Step** takes the last one back and restores
what it replaced. Pressed after Remove Step it puts the step back, with what it had made, until the project is
closed or another step is recorded. After Bring Up to Date it takes back everything that ran, as one act, until the project is
closed. So does one press of anything else that made several changes, as a record screened again with what was
decided of it. What it would take back is said before it is pressed: *Bring Up to Date (5 steps)*, *Remove Step, Shape Profile*, or the action and
the record. All three are a person's, and the record keeps who did it.

Every operation that takes *Step of* records itself there. **Add Step** is offered at each stage after
Sources, for work done by an operation that does not record itself, such as Integrate. A step added
this way is marked as recorded by hand. It stands in for no operation's own step: it screens nothing,
applies no weight and clears no finding. An operation that records itself is refused here. The workspace
cannot run such a step again, since it did not run it the first time: a finding of one offers **Accept**
alone, and not *Do Step Again*. To redo the work, do it again by hand and add it as a new step.

An object a derivation made can also be edited without naming that derivation, on the sheet or from
the tree. The edit is then written into the derivation as a step recorded by hand, and the finding
that the object was changed since its step stays open until the step is done again. An agent is
refused such an edit: it names the derivation, or works on a copy. An object no derivation made is
edited as anywhere else.

What each step reads is held, by content, to what the derivation last made. When a step reads an
object that was changed outside, or another object under its name, the finding *changed outside the
derivation* names the object, the step that made it and the step that read it. No later step clears
it and no step done again does: a person accepts that finding by its name, or the revision is not
issued.

A specification is **stale** once a step it rests on is done again, with other values or over other
sources: more of them, fewer, or others. A stale specification does not leave the project. It is not
issued, and it is refused, with the step to do again, by every way out:

- a test it would start, and a test series it would be added to
- the derivation report and the one-page sheet, and exporting, printing or issuing one written before
- **Export**, dragging it out to a folder, and the folder for a multiple-shaker reference
- a drive file made from it, and the simulated test article of a simulated test
- `Project.export`, `export_report`, `export_report_pdf`, and the `hertzforge` commands that draw or record it

A copy is as stale as what it was copied from, whatever is edited in it afterward, and so is what an operation
outside the derivation made from it, such as a signal generated from it or a waveform integrated. The project file
keeps what each was made from. Where a derivation is removed, what it made and was never issued is marked as made by
a derivation that is no longer in the project, and is held as a stale one is. An issued specification stays valid.
From the library, `allow_stale=True` (`--allow-stale` for `hertzforge figure`) writes a stale one all the same. Every
page, and the file's own data, then says *NOT CURRENT: made from steps that have since changed*. A format with no
place to say it is refused. An object saved by itself from the library, `hertzforge.save(project[name], path)`,
leaves its project behind and carries no such mark. A stale one can still be
looked at and worked with: every operation that takes it says in its answer that it is stale, and why. A person who wants the stale one
accepts the finding by its name. The project itself can always be saved: the derivation goes with it.

Findings are how the workspace says something needs attention. Each has its size, the limit it was
held against, what it would do to the specification, a default action and what else is allowed. A
finding **blocks issue**, **needs a look** or is a **note**. A blocking one is cleared by doing what
it asks, or by a named person accepting it (**Accept a Finding**). Some have no answer but doing
something, and nobody can accept them: a step that rests on what the derivation has since replaced
(it is **stale**) or on a record as it was before it was screened again, an object changed with no
step that says so, a model that was replaced by a later one, an environment or an event that is
gone, a record that is not what was issued, and a value an agent chose, which is approved instead.
Open Findings says for each whether it can be accepted, and why where it cannot. What a step found
that was replaced or done again since is **superseded**: it stays in the record and is listed with the
step that replaced it, and it neither counts as open nor blocks. What Screen Data finds of a record's own
data (spikes, a level that is not steady, clipping, lost samples) is a caution: it needs a look, it
does not block, and the specification sheet says it under *Assumptions and Known Differences*, accepted or
not. **Open Findings**
lists all of them, stage by stage. Several findings of one kind are one line, with how many there are
and at which channels; it opens to each. **Accept All** takes them with one name and one reason, and
each is recorded.

**Run All Stages** takes an open derivation on by these rules alone, with no model behind them. It
runs each stage left on the measured sources, with the values that stage's own Suggest gives, and
records every step with those values marked as defaults and the reason for each. It stops at a
finding that blocks issue, unless a stage still to run is what clears it (an uncertainty the event states
is applied at Combine), at a choice no rule makes (a tone the rules do not class, one limit or a matrix
for several channels, a shock's tolerance, the sweep a record holds, a margin, a sweep rate), and before anything is accepted or issued. It
says where it stopped, names each finding in the way with what clears it, and says what a person must
supply. Run it again after that, and it goes on from there. What a person answered in an earlier step of
the same derivation, or of the issued one it revises, is taken again as that person's; it never makes up
an answer. Tone classes are taken only where the
rules decide every tone, and the step says that they did. Where one is undecided it stops at Reduce and
names the tones. Its preview lists what it would run, and checks the records as Screen will, so it
names the findings of that stage that will stop it. What a later stage finds is known only when it is
reached. In a component's environment it reads the records as their map took them there. It stops for the
choice between a test along each axis and a matrix for several shakers, and along one axis it goes on to
the margin. The findings of the map and of the axis are looks and stay open. A record of time that nobody
screened stops it, as it does for the system: screen it in the system's derivation before it is mapped.
Ceilings on a component's response are never taken for the level of the test.

### Sources

Set up what is known: the service life, its events and the objects each event rests on.

| Operation | What it does |
|---|---|
| Create Environment | An empty service life |
| Add Event, Edit Event, Remove Event | An event's kind, seconds each time, occurrences and location. One a specification was issued from stays |
| Add Source, Remove Source | Names an object of the project as field data, lab data, a model or a table, with a weight and an uncertainty in dB, and the unit, an article or a vehicle, it was measured on where you know it. States its origin, measured or simulated, and the unit of its values, where the object does not. Several objects of one kind can be ticked at the foot of the form and added at once: each is a source of its own, with the one class, origin, weight and unit given. Where one is refused, none is added, and the answer names each refused with why |
| Set Origin | States whether a source that does not say was measured or simulated, after it was added, with who stated it. **State Origin** or **Edit Origin** under the source opens it with the source filled in. No step is to be done again for it |
| Declare Component | Says what a specification is for, a component or a whole subsystem: the points it is mounted at, the point its motions are referred to, the points its own response is read at, and its mass where that is known. A point is a node of a geometry or typed coordinates. A reference point left blank is the center of the interface points, and a mass left blank is not known; the component says both |
| Say What Stood in the Component's Place | For one source of an event: the component itself, another unit of the same design, a mass simulator, or nothing, with who stated it. A source nobody stated it of is shown as not stated, and nothing is filled in. Said again of the same source, it takes the place of what was said |
| Declare Region | Names a set of channels, such as the gauges on the mounting face. Reference in Table Coordinates and Map Field to Control Points take a region, read its channels alone, and name the ones the source does not have |
| Make Map to Component | Says how a component's motions are reached from the gauges of a region, a route for each band. It shows first what each route can do for these gauges. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |
| Compare Routes | Takes one matrix to the component by every route that can run, and shows by band how far apart their levels are. It makes nothing. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |
| Check Map Against the Lab Test | Applies a map to a lab test's own matrix and compares what it gives with what the lab measured at the component. The map holds the check, and a map that misses can still be used. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |
| Derive for a Component | Makes a component's own environment from the system's and a map, with every record that can be mapped taken there, or brings the one there is up to date. It shows first what can be mapped. See [A Component's Own Environment](#a-components-own-environment) |
| Changed Source | For a source whose object changed since it was added: names it as it is now, or keeps the recorded one, with the name of the person who chose |
| Same Channels | Says which channels of a source are the project's under another spelling, such as *VIB Z* for *Vib_Z*. Likely ones are proposed, and nothing is taken as the same until a person confirms it |
| Import Files | Several files at once, or a folder of them, each object named for its file. The project keeps its own name. A file brought in before is said, by its checksum, and so is one that holds the same samples as an object of the project |
| Start Derivation | Starts the record for an event, or its next revision, keeping as many first steps as said |
| Create Specification | A specification typed in, or a flat starter from 20 to 2000 Hz with alarm at 3 dB and abort at 6 dB either way. It is at a channel table's control channels, or the rows picked. In a project with no channel table, type the channels in Rows, such as 1Z+: a table of them is made, in acceleration, and the answer says so |

The limits drawn around a level go by the word of its kind of test: random has *alarm* and *abort* limits,
and shock has a *tolerance*.

**Recorded.** The content hash of every source, and whether it is simulated, measured or does not say.

A run made in Hertzforge says itself which it is. An object read from most files does not (text, WAV, TDMS,
universal files, a table typed in), and neither does a generated signal or a set of solved modes, so Origin in
Add Source states it, measured or simulated, with who stated it. An object that says is not overruled. Every
printed page of the reports then says one of three things:

| Sources | At the head and foot of the page |
|---|---|
| Any is simulated | SIMULATED |
| None is simulated and any does not say | ORIGIN NOT STATED, and that simulated data is not ruled out |
| Every one is measured | Nothing |

A geometry holds no data and has no say. Open Findings lists the sources that do not say: they need a look
and do not block. Set Origin states the origin of one that is listed. A source stated as
simulated counts as one that says so itself: Check Feasibility, the reports, an *Issue to* operation and the test
series all say that what was made from it rests on simulated data.

**Findings.** A source or an event changed after a step read it is found by Open Findings, and is
cleared by doing that step again. A source that changed has two answers under **Changed Source**, each a press
with the name of who chose: **Use the changed file** names it in the event as it is now, with its class, weight and
adder as they were, and the steps that used the other are done again; **Keep the recorded one**
accepts the change, and the steps rest on what was recorded. These are about
what the event lists, and block:

| Finding | What clears it |
|---|---|
| Not in the project | A source that was deleted. Import it again under its name, or remove it from the event |
| Unit not stated | State the source's unit under Units, then remove it and add it again |
| Not a source of the event | A step read an object the event does not list. List it as a source, or a person accepts it |
| Weight or uncertainty not applied | No step applied what the event states for a source. Do the step again with an operation that applies it, state it otherwise in the event, or a person accepts it. The table under [Combine](#combine) says which operations apply what |

Taking out a source, an event or an object that an issue rests on is limited. See
[Revisions](#revisions).

**Defaults.** Weight 1 and uncertainty 0 dB. Kind, duration and class have none. The starter's band
and tolerances are this project's own.

Sources come from the project, so import them first (`docs/importing-data.md`). An import asks nothing about
origin: where the file does not state it, the answer says so, and Add Source is where you state it. It asks one
thing: where the file has changed since what the project holds came from it, whether what it holds now takes that
place, or comes in beside. The list of stages says at Sources when the file of a source has changed on the disk,
and a source whose object was removed is marked *Not in the project*.

### Screen

Look for what is wrong with a record before anything is averaged. The record is never changed: each
gets a copy with a mask, its findings and any repair.

| Operation | What it does |
|---|---|
| Screen Data | Checks lost, flat and clipped samples, offsets, spikes, level and noise. Screening again takes the place of the step before, with the records it was screened together with, and keeps the ranges a person stated and the actions a person decided. The app asks first. The record's plot is shaded where something was found. Findings that differ only in their channel are one row with their count |
| Show Findings | What a screened record holds and what was chosen |
| Apply Action | Does one thing about the findings numbered: mask, repair, high-pass, or leave a channel or record out. To use a record as it is, a person accepts the finding by name, which says who |
| Propose Shocks in Several | Propose Shocks on several records by one rule, as one step, marking in each every event nothing is said against. A record with none to mark is said with why, and holds up no other |
| Detect Shocks | Marks the shocks in a time history, in place |
| Mark Shock | Marks one shock by hand, by its start and stop on the record's clock, or moves one that is marked. The form opens on the first shock as it stands, so that applying it untouched moves nothing, and a shock moved off all it covered is said. On the copy a proposal made, the copy stays the record that is used, and the step says what was marked before and after. *Bring Up to Date* does not run this step again: it keeps the marks as you made them, on the record as it is now, and runs the steps after it. It stops, with nothing changed, where a mark is past the end of the record |
| Unmark Shock | Takes one shock off a record, by its number. A record left with none is not read by Screen Shocks, Reduce Shocks or Shock Limit until it is marked again |
| Propose Shocks | Finds the transients of a long record by a rule, and proposes each with its start, end, peak and why. Marks the ones a person lists, or every one nothing is said against, on a copy |
| Suggest Shock Settings | The grid, band, high-pass corner and records to leave out, each with why. Nothing is applied |
| Screen Shocks | Checks every marked shock for lost samples, clipping, zero shift, velocity, polarity and noise |
| Condition Shocks | Fills short gaps away from the peak, or high-passes, on a copy |

**Doing it again.** A record has one set of marks in a derivation: marking it again, alone or with others,
replaces the marks it had, the step says whose, and what was made from them is stale. Screen Data, Propose Shocks, Screen Shocks and Shock Limit keep what a person stated the last time,
and say so. *Start afresh* drops it, and only a person may choose that. A screen run by an agent does
not clear what a screen run by a person found.

**Proposing shocks.** The rule reads the running rms of each channel against a background read from the whole
record: of the values under their median, the closest-lying ones that make a quarter of the record. Shocks in
less than half of the record do not raise it, however often they repeat. It proposes and marks nothing by itself. An event that touches lost, flat or clipped samples,
or the record's own end, says so, and so does one longer than a shock; the rule does not mark those. A
rise that was too short is listed as passed over, and so is each one under the threshold that was over the
level an event ends at, or the largest where none was. An agent may
mark by the rule and may not list events; where a person has marked events of the record in the derivation,
an agent's run marks those. Where the level changes for good, the louder part is one long
event, and shocks that ride on it are not told apart: cut the record to that part first. Windows already
marked on the record are kept, ahead of the ones added, and an event inside one is not marked again.

The threshold and the background can be stated: the threshold in dB over the background or as an rms level,
the background as an rms level. One stated is used as it is, and the step records who stated it. The step
gives each channel's background, its scatter, the threshold and the share of the record over it. Where most
of the record is over the threshold, or the level holds steady nowhere, as when shocks follow each other with
nothing between, the background is said not to be relied on: state it, or a threshold. A shock whose running
rms rises less than the threshold is not proposed. Two shocks between which the level does not fall are one
event, and nothing says that there were two.

**What counts as screening.** A record is screened by Screen Data or Screen Shocks. Reduce Shocks and
Shock Limit run the same shock checks as they read a record, so they count too, and their step says so.

**Recorded.** The checks made, the checks that could not be made and why, each finding, each action
and who took it, and the share of the record left valid.

**Suggestions.** Suggest Shock Settings, and the high-pass corner in Apply Action.

| Default | Value | Basis |
|---|---|---|
| Spike | Beyond 4 standard deviations, raised with the record's length and with how many channels and records are screened together, so that clean Gaussian records have at most a 1 % chance of a flag anywhere among them | 4 is published (IES-RP 012.1); the rise is this project's own |
| Clipping | A peak at 95 % of the range; random data clipped inside 1.5 standard deviations is rejected | Published (IES-RP 012.1) |
| Clipping with no range stated | A pile of samples in a thin layer at the extreme | This project's own |
| Noise floor | 10 dB for a density, 6 dB for a shock spectrum | Published (IES-RP 012.1) |
| Steady level | Reverse arrangements, at 5 % for 20 to 40 segments and 2 % above; where several channels and records are tested, at the level that has steady data fail any of them 5 % of the time | The test and its levels are published (IES-RP 012.1); the allowance for several is this project's own |
| Averages | 32 frames, overlapped ones counted each | Published (MIL-STD-810H Method 514.8, Annex F) |
| Scatter and the coherence threshold | The independent frames the average is worth: about 0.95 of the frames for a Hann window at half overlap | This project's own: worked out from the window's correlation with itself at the overlap |
| Time step | A gap where a step is over 1.5 intervals | This project's own |
| Flat run | 8 equal samples | This project's own |
| Kurtosis | Above 5 in a frame | This project's own |
| Level unlike its neighbors | 30 dB | This project's own |
| Phase between channels | 5 degrees at the highest frequency | This project's own |
| A skew not determined | Phases over 20 degrees from one delay's, or an error over 5 degrees at the highest frequency read, or a signal that is over 0.6 alike to itself far along the record, or 0.97 alike a cycle later and as much after two | This project's own |
| Longest gap a line is drawn across; a longer one stays masked, since a line there would be made-up data | 4 samples | This project's own |
| Share of a channel filled before it is said | 1 % | This project's own |
| A band a line changed | 1 dB against the same channel with those frames left out, and twice the scatter between the two | This project's own |
| A spectrum that reads low for the loud frames left out | 1 dB over the whole band | This project's own |
| Shock proposed | Where the running rms over 10 ms rises 12 dB over the background, or 4 times the background's scatter if more, up to 30 dB, until it is back under half of that | This project's own. Its notes on the documents record no rule |
| Background | The closest-lying quarter of the running rms, of its values under their median | This project's own, chosen on synthetic records |
| Offset and drift taken out before the level is read | The median of every half second, a straight line between | This project's own |
| Offset taken out of a shock's peak | The mean of the peak's channel over the 0.1 s ahead of the shock, or its median over the record where there is under 10 ms | This project's own, chosen on synthetic records |
| Background not to be relied on | Rises in half of the record or more, or a scatter of 7.5 dB or more | This project's own |
| Least separation, least duration | 0.05 s, 0.002 s | This project's own |
| Kept ahead of a shock, after it | 0.02 s, 0.05 s | This project's own |
| Said to be long for a shock | From 1 s, or over half the record | This project's own |
| Shock Q | 10 | Published (MIL-STD-810H Method 516.8) |
| Positive and negative spectra apart | 6 dB | This project's own |
| Share missing in a shock, at most | 5 % | This project's own |

What Screen Data finds of the data is a look, from Lost samples to Drift between channels not determined
below. The issue goes ahead with *Issue with these open* ticked, and the sheet names the record, the channel and
what was seen. A record that was not screened, a check that could not be made and times that cannot be read still
block, and so does what a screen finds of a shock where the table says so.

| Finding | What clears it |
|---|---|
| Background not to be relied on | State the background or a threshold in Propose Shocks. It does not block |
| Lost samples, Missing values, Flat run, Clipping | Masked by default, so nothing more is needed. A gap of up to 4 samples can be filled. A longer one stays masked by design |
| No values, Dead channel | The channel is left out |
| Offset, Trend | The mean, or a low-order polynomial, is taken out, or the channel is high-passed |
| Spikes, High kurtosis | A person masks them or accepts them as real. High kurtosis is a note where the record is replicated |
| Level not steady | Split the event into two, take the maximax, or accept it by name |
| Level unlike its neighbors, Peak near the range, Samples beyond the range | A person accepts it, or leaves the channel out |
| Near the noise floor | The band under the floor is marked not valid |
| Few averages | Overlapped or shorter frames, or the channel that costs the most left out. Where single samples lost here and there are the cause, the finding says how many frames a straight line across them gives back |
| Gaps filled with a straight line | A look: screen the record afresh and leave the gaps masked, or a person accepts it. It says what the line did to this record |
| Losses follow the level | A look, given once, at Reduce: the loud part was lost, so the spectrum reads low. Leave the record out, or a person accepts it by name. It stays on the sheet |
| Skew between channels | Says which channel is late. Aligned by a shared signal, or the cross terms dropped |
| Drift between channels | The skew changes along the record. Aligning takes out the skew alone, so the cross terms are dropped, or a person accepts it |
| Skew between channels not determined | A look, on the step that made cross terms with it: neither channel is shifted. Name two recordings of one signal, or a shared event; or drop the cross terms; or a person accepts it |
| Drift between channels not determined | A look, on the step that aligned the channel: the skew alone was taken out. Drop the cross terms, or a person accepts it |
| Times that cannot be read | The record is left out, or its interval stated |
| Record not screened, Check not made | Screen it, or accept that it was not |
| Cannot be screened | It is a spectrum with no time history behind it. A look: read where it came from |
| Samples missing inside the event | The channel is left out for that event |
| Zero shift | The channel is left out for that event, and a zero shift is not corrected. It blocks the issue until a person leaves the channel out, or accepts it by name. Accepted, the record is used from the next step on, unless something else rejects it; the same holds for a flat top, a record that ends while ringing and a velocity that does not come back |
| Flat top at the peak, Velocity that does not come back, Positive and negative spectra apart, No quiet stretch to read noise from | A person leaves the channel out, states what the event did, or accepts it |
| Event touches samples that are not data, Event longer than a shock, Proposed event not marked | A look: a person lists the events to mark |
| Event takes up most of its record | A note. A record cut to its shock, as a triggered one is, is marked by the rule all the same |
| Event too short for the lowest frequency asked | A look: a line under one over the event's length has less than one period in it. Ask from higher up, or keep more of the record |
| Limit does not cover the band asked for | A look: a table or the noise of a record ends inside the band, and the finding names it. Leave it out, or give it levels there |
| Limit under the least a standard accepts | A look, where no floor was asked for: SMC-S-016 accepts no less than 4.9 dB over the log mean. Choose it under Floor where it applies |
| Pseudo-velocity over the severity line | A note |
| Timing between channels not specified | A note |
| Pulse longer than a several-shaker shock test holds | Raise the lowest frequency, or lower the highest so that the test runs at a lower sample rate; or a person accepts it. The longest record of MIMO Shock does not hold the pulse, and the finding says from which frequency up it would |
| Waveform does not start and end at rest | Put both ends at rest, with a taper long enough for it, or a person accepts it |
| Level changed by the conditioning | A look: the filters, the taper or the sample rate changed the peak or the rms by 5 % or more, and the finding gives both. Widen the filters, take another part of the record, or issue it as it is |
| Part of the waveform outside what TWR corrects | A look, given when TWR is seeded: the waveform has energy TWR cannot correct at its rate, and the finding says what error that leaves against the draft's gate. Make the reference again with the high-pass and the low-pass the finding names |
| Record ends while still ringing | The channel is left out for that event, or a person keeps it. A longer record settles it |

![Simulated: the Screen stage after Screen Data, with two findings and the actions each allows](screenshots/specify-stage-screen.png)

**Long records.** A record opened from a file is read a piece at a time, so Screen Data and Reduce Data do not
need room for all of it. Sixteen channels at 51.2 kHz, simulated, took 1.8 GB to screen and 1.4 GB to reduce for
30 minutes, in 7.8 and 2.3 minutes. One shock of 12 channels and 8 million samples took 1.3 GB to
reduce with Reduce Data, and 3.5 GB with Reduce Shocks, which keeps the velocity of every event. A record made in the session, or read by a format that cannot give a part of a
file, is held whole, and the step says so. A step that would take more than the memory it may is refused before it
starts: take fewer channels, a shorter span or a lower sample rate.

### Reduce

Turn what the mask leaves into spectra.

| Operation | What it does |
|---|---|
| Suggest Settings | How to average each record and which to leave out, with the reason. Nothing is changed |
| Reduce Data | Power spectral densities (PSDs), a cross-spectral matrix, the maximax of a changing level, or shock response spectra |
| Reduce Shocks | The maximax shock response spectrum of every valid shock, on one grid, with its effective durations |
| Track Sine Sweep | The peak acceleration of a measured sine sweep against its frequency, through a tracking filter |
| Find Tones | Lines that stand over the broadband floor, with what tells a sine from a narrow band of random. A tone whose tests disagree is named, and a followed one is drawn against time. The class of each is picked in a row of its own: sine, narrowband, not a tone or separate sines |
| Map Field to Control Points | A matrix at the field gauges taken to the lab's control points through mode shapes, before anything is combined. See [Several Shakers](#several-shakers) |
| Correct Mass Loading | A record taken with nothing in the component's place, as a model says its mount would move with the component on it. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |
| Map to Component | A matrix, or a time history, at the gauges of a region taken to a component by a map made before, before anything is combined. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |
| Map Tones to Component | The tones lifted at the gauges, each amplitude and phase taken to a component by a map, with the spread of the map about each and the largest amplitude in any direction. See [From System Gauges to a Component](#from-system-gauges-to-a-component) |

**For several shakers.** The modules run frames of a power of two points. Suggest Settings lists the frame
lengths near the one it suggests, with their lines and whether the modules run them, and Reduce Data says the same of
a cross-spectral matrix it made. A density made without cross terms cannot be read by a test of several
shakers.

**Recorded.** The frames averaged, how many independent frames they are worth, the frames there would have
been with nothing masked, the share of the record used, how loud the frames left out were, the repairs and the
bands not valid.

**Suggestions.** The frame length in Reduce Data, the band and classes in Find Tones, and the control points in
Map Field to Control Points.

| Default | Value | Basis |
|---|---|---|
| Overlap | 50 % | This project's own default; MIL-STD-810H Method 514.8, Annex F describes half overlap where the frames are few |
| Frame | 1 s where the record names none | This project's own |
| Frames to a maximax stretch | 8, in stretches of 1 s | This project's own |
| Matrix kept as well as densities | Up to 16 channels | This project's own |
| Record left out | Under 50 % valid | This project's own |
| Shock grid | Must be given: 1/12 or 1/6 octave | Both are published: 1/12 in MIL-STD-810H Method 516.8, 1/6 in SMC-S-016 |
| Highest shock frequency | A tenth of the sample rate | Published (NASA-STD-7003A) |
| Tone | 6 dB over the floor; the same tone within 2.5 % | This project's own |
| Share of a record masked before it is said | 50 % | This project's own |
| Most a tone's phase spreads and is still written | 20° | This project's own |
| Control points Suggest chooses for a mapping | 4 | This project's own |

**Findings.** Few averages, and any Screen finding still open in the record that was read. *Masked samples
left out*, *Sweep read past where it runs*, *Response under the noise at an end of the sweep* and *More than one sweep in the record* say what Track Sine Sweep
did not read, and ask for a look. *Most of it is masked* says that more than half was masked of
a record whose spectrum, tones or kurtosis was read from the rest, of the window of a shock, or of the time
a sweep takes. A record quiet between bursts is not a steady one: make
each burst an event of its own, or state the time spent in the bursts. **Tones
without a class** blocks until each tone is called a sine, a narrow band or not a tone. The findings
on a mapping are under [Several Shakers](#several-shakers).

### Combine

Take one limit from several records.

| Operation | What it does |
|---|---|
| Combine Sources | The limit over the records of one or more sources, as a spectrum of its own, over the band given or the one they share |
| Field Limit | The limit and an envelope over it, to look at before a specification is derived. Applied in a derivation, it adds the limit itself, so that Shape Profile opens on it. That limit is for one control: of a source that holds several, Field Limit is run once for each, with its records under Records, and each limit is named for its control. A profile shaped over a record as measured says that no statistic is in it. From and To state the band, here and in Derive Specification: past it a record may hold only the roll-off of its filter |
| Derive Specification | Limit, straight-line envelope and margin in one step, over the band stated under From and To, also where the records are in octave bands |
| Shock Limit | The limit over every event and channel, held to a published floor if asked |
| Sine Limit | One amplitude against frequency over tables, tracked levels and one-tone specifications |
| Lift Tones | Takes the classed tones off each spectrum, leaving the floor to combine |
| Life Damage and Response | The fatigue damage and extreme response of each event and of the whole life |
| Derive Reference Matrix | A reference for several shakers by a published outline |
| Rebuild Matrix at a Limit (This Project's Own Proposal) | A statistical limit of the levels with the averaged coherence and phase put back |
| Derive Single-Axis Specifications | From a component's environment, one environment for each of X, Y and Z with a spectrum of every record along that axis, ready for Combine Sources. It shows first what testing one axis at a time leaves out. See [One Axis at a Time](#one-axis-at-a-time) |
| Response Limits | A ceiling at a point whose response a test must not pass, or a level it is only watched against, from the records at that point. No test module reads them. See [A Component's Own Environment](#a-components-own-environment) |
| Reference from Levels | A matrix where only levels are known, with no cross terms, those of independent drives, those of the least drive power that gives the levels, those of the buzz test, or one coherence and phase entered |

A limit is over records of one quantity at one point and direction. **Combine Sources** reads the
records typed in Records from every source, unless a line of their own says otherwise for the others, and
says which it read. It refuses records of different channels, which would make the difference from place
to place the scatter of the limit. Tick **Pool different channels** to take one limit over them all the
same: the preview, the step and its note then say how many records of each channel are in it.

A limit counts one record once, by its content and not by its name. A copy, or a history beside its copy with
shocks marked on it, is left out, the count says how many are left, and the step keeps the finding *Copy of a
record left out*. Two parts of one record that are not copies, such as its spectra and its cross spectra or one
record held twice in an object, are refused, unless **Count parts of one record as repeats** says that they are
measurements repeated within it.

One record has no scatter. Where nobody chose a statistic, the limit over one record is that record's own
levels, and the note says so. A tolerance limit you choose over one record is refused until a standard
deviation is stated.

**Recorded.** The statistic, the count of records, the scatter and whether it was measured or
assumed, the factor, the weights and the uncertainties.

| Default | Value | Basis |
|---|---|---|
| Limit | P95/50: over 95 % of the population with 50 % confidence | Published for the maximum expected flight level (NASA-STD-7001C (2026), 4.5.2) and for the maximum predicted environment (SMC-S-016 (2014), 3.51 for the statistic, 3.26 to 3.29 for acoustics, random vibration, shock and sine) |
| Other named limits | P99/90 for qualification | Published (SMC-S-016 (2014), B.1.1) |
| | P99/50 | A program convention, with no published source |
| Scatter with few records | 3 dB | Published: NASA-STD-7001C (2026), 4.5.2 assumes it under three records, and SMC-S-016 (2014), B.1.1 for up to about 14 flights. Over that B.1.1 asks for a tolerance interval, and a deviation stated for more than 14 records is noted (*More records than an assumed scatter stands for*). 3.51 allows another deviation where it can be justified |
| Mean plus decibels | 3 dB | This project's own |
| Weights and uncertainty adders | As the event states for the source | How they enter the limit is this project's own |
| Shock floor | 4.9 dB over the log mean, when asked for | Published (SMC-S-016 (2014), 3.28): the least the maximum predicted shock may stand over the log mean. A statistical limit, not a workmanship spectrum. None of the three standards has a minimum workmanship spectrum for shock |
| Coherence kept above noise | At 95 % confidence | The distribution is published (Carter, 1972; Nuttall, 1980); the level is this project's own |

**Weights and uncertainty adders.** An adder of *x* dB raises a density by 10^(*x*/10) and an amplitude by
10^(*x*/20). A weight says how much a source counts beside the others, so equal weights change nothing, and
neither does the weight of a source read alone. What the operation applied is recorded for each source.

| Operation | Weights | Adder |
|---|---|---|
| Combine Sources, Derive Specification, Shock Limit, Derive Reference Matrix, Reference in Table Coordinates at the annex's levels | Applied. A limit that is the largest record cannot weigh, so unequal weights wait for a person | Applied |
| Test of Equal Damage, Rebuild Matrix at a Limit, Reference in Table Coordinates at a statistical limit | Unequal weights wait for a person | Applied |
| Add Tones to Floor | Unequal weights wait for a person | Applied to the tones. One on the floor waits for a person |
| Compress Test Time, Field Limit, Reference from Levels | One source is read, so there is nothing to weigh | Applied |
| Replication Reference, Replicate Shock | Nothing to weigh | Waits for a person: a record is played as it was |

*Waits for a person* means that the operation is refused until a person accepts, by name, that it is
not applied.

| Finding | What clears it |
|---|---|
| Written at a DOF the records are not of | The name typed under Written at DOF is of another direction or point than the records. Look at it: do the step again with the DOF of the records, or keep it and accept the finding |
| Fewer records than the limit needs | Add records, or state a standard deviation. It blocks where the statistic's claim is not supported by the count |
| Lines under the lowest frequency stated | A look: the limit was asked for under the lowest frequency of interest stated at Screen, where few records speak and what they hold may be the recorder's own noise. Take the limit from the frequency stated |
| Source short of the band, Source with a band missing inside it | A look: Sine Limit reads no source outside its own band. Give a source that covers the band, or a narrower band. A band missing outside the limit's own is no finding: the step keeps it and says so |
| Different channels taken as one limit | A look: take a limit for each channel, unless they are places on one mounting that is to have one level |
| Points of one record counted as records | A note: one shock limit is over several points of the same records, which are not independent, so its factor is that of more records than there are. The sheet gives how many records there are and the factor for those alone. Add records, or take a limit for each channel |
| Floor and tones do not add up | A person looks at the band read and the classes |
| Rest level not found in the record | State the level it rests at (Level a time history rests at), in the unit displayed or with a unit of its own, or give a record with quiet before or after the pulse |
| Record ends while the response is still ringing | Nothing to clear: the damage counted is a lower bound. A longer record counts it all |
| Event held out of the Gaussian test | Specify the event by itself, by replication, or fold it in with a reason and a name |
| Cross terms repaired, Pair set to zero | Kept as they are. Read how far the coherence moved. The pairs set to zero are one finding, which names the first few and how many there are |
| Reference levels no several-shaker test holds | A look: lines more than 60 dB under the highest level of their own control are likely the noise of the record. Derive it again over no more than the band the record was excited in, or keep it |
| Held to the 3 dB cap | Holds, for the annex's average. One finding names the controls it holds. **Above the 3 dB cap, accepted** says that a person went past it |
| Sum not held above the highest measured | A note, on the sheet: how far each control of a damage-weighted sum stands above its highest measured level, and the over-test to expect of a sum of several events. Nothing to clear. Enter a hold to keep it lower |
| Sum held above the highest measured | A look, on the sheet: the hold entered, who entered it, what it took off each control and what that can cost. It is a note where no control reached the hold. Leave the hold blank for a sum that is not held |
| Average low in damage | Nothing blocks. Combine the records by their damage-weighted sum, add margin, or derive the loud records on their own. It needs a look above 0.5 dB over the band, this project's own |
| Records disagree on coherence | Nothing blocks. The records of one event are more than 0.3 apart in the coherence of a pair of controls, the largest less the smallest, this project's own size. The finding names the pairs, the lines and how many records. The reference has the coherence of their average. Records of few averages differ by scatter alone, so read it beside their averages; add records, or keep it (Hertzforge Journal 2026-027) |
| Tone at one level at every control | Nothing blocks. A tone was larger at one control than at another, and is written at one level at all of them, so the others see more than the event gave them. The finding says how much more. A person asked for it in Lift Tones, or the tones were lifted at one control and laid on a floor of several, or it is a narrow band, which has one level over the floor it lies on. For sines, lift them at every control with each its own level |
| Class of a tone assumed from its tests | Nothing blocks. The width, kurtosis and spread of the tone say one class in every record it is in, and nobody chose it. The finding gives the numbers, and says where they are weak evidence. Give the class in Find Tones, or in Lift Tones if the tone was lifted already, to take it otherwise |
| Phase of a tone between controls assumed | Nothing blocks. The tone is written in phase at every control, because no record gives its phase between them or the records disagree by more than 20°, this project's own limit. The stress depends on it. Add records that hold every control at once, or keep it |
| Fewer units than records | Nothing blocks. Records of one unit are not independent, so they can count for less than their number. Add records of other units. Looked for in a reference matrix, where every record's source names its unit |
| Sum high in damage | Nothing blocks. The damage-weighted sum stands more than 3 dB over the level that does the events' damage at that control, this project's own size: it equals the annex's cap on raising a level. Keep it, or lower the level by hand |
| Low-level run unusable at some lines | Nothing blocks. Those pairs have no cross terms there. Repeat the run where a control did not respond |
| Levels independent drives cannot give | The nearest independent drives' cross terms are kept there, or none, by name, and the notes say how far each control is missed. It is a note while those drives miss no level by over 3 dB, and above that it blocks until a person accepts it |
| Levels no drives can give, by the minimum drive | It blocks. No cross terms there, unless a person accepts those of the nearest drives, by name |
| End bands left out | Nothing to clear. A band of an octave-banded spectrum that its data only partly covers reads low, so it is not used. The finding says which, and how much of each was covered |
| End bands not checked | Nothing blocks. The spectrum came in bands, and what they were made from is not in the project. Compare its first and last band with the spectrum they came from, or give a band that leaves them out |

### Shape

Draw the profile a controller can follow over the limit.

| Operation | What it does |
|---|---|
| Shape Profile | A profile in at most the breakpoints allowed, over the band given, and where it stands over the limit. It is never under a limit given line by line; it meets a limit given in bands by the reading chosen, each band's mean square or its steps. |
| Apply Workmanship Floor | Raises a profile to a least level where it is under it, and lowers it nowhere. The dB added in each band and the part of the mean square that is the floor's are listed |
| Shape Shock | One slope, a knee and a plateau, or straight lines through a number of points, nowhere under the limit |
| Shape Sine Profile | Constant displacement, velocity and acceleration, nowhere under the limit, with the crossovers worked out |
| Add Tones to Floor | Lays the lifted tones back on the shaped floor |
| Reference in Table Coordinates | The motions of a reference point, each specified, limited or free |
| Edit Specification, Set Breakpoint, Add Breakpoint, Remove Breakpoint, Set Band Edge | Changes by hand, in place |
| Areas and Running RMS | Each segment's slope, area and share of the whole |

**Recorded.** The breakpoints, how far and where the profile stands over its limit, the area that adds, and
how the limit's own area was read. Each curve's area is taken on its own reading: the profile's along the
straight lines between its breakpoints, a banded limit's constant across each band, and that of a limit at
lines along straight log-log lines between them. *Conserve*, in Derive Specification, keeps the limit's rms on the same reading. Allowing more breakpoints, or more points in Shape
Shock's straight lines, never gives a profile that stands higher over the limit. The specification sheet prints the area added and the reading, and the damage added with the
exponent and Q it was read at.

**What holding a limit of bands means.** The level of a band is an average over the band. It does not say how the
level sits inside it. So there are two ways to say that a profile is not less than such a limit, and *Over a limit of
bands, the profile holds* in Derive Specification, Field Limit and Shape Profile asks for one:

- **Each band's mean square.** In every band, the profile's mean square over the band is at least the band's level. The
  area is then never less than the limit's, in any band or in all. The profile may pass under a corner of the limit's
  steps inside a band, where the rest of the band makes up for it, and never by more than 3 dB under the quieter of
  the two bands there, this project's own size. The profile is the best the fitting rule found. It is not proven to
  have the fewest breakpoints, or to stand the least over the limit.
- **Cover the steps.** The profile is at or above each band's level from edge to edge, and at the higher of two bands on
  the edge they share. No part of a band is under its level, whatever the level does inside it. The climb to a louder
  band is then inside the quieter one beside it. That usually takes more area, steeper lines and as many
  breakpoints or more: on seven limits made for a test it held 0.3 to 1.8 dB more area.

The form opens on the first. That is the program's default and not a judgment of your test. The table of
breakpoints is worked out for the one chosen, and the step, the sheet, the report and the findings say which it was. The
overshoot is read the same way for both: the most the profile stands over the limit's steps. A limit at lines
is held at every line, and the choice does not change it.

The step says the 3 dB and that the fit is not proven the best. It also says two things where they happen:

- **Breakpoints not moved.** After a fit, each breakpoint is moved a line or an edge at a time while that gives a better
  profile. Where the breakpoints times the lines and edges are over 4,000, or the lines and edges over 400, that is
  left out because it would take too long. Both are this project's own sizes.
- **A band split halfway.** In Shape Profile, a band stated can end inside a band of the limit, so that the end and the
  band's center are two points of one band. The band is split halfway between them on the log scale, and both parts
  are at its level.

**The number of breakpoints is yours to choose.** The form opens with none, and a preview without one lists what
each count adds over this limit: the most it stands over the limit and the area it adds. State a fatigue exponent and
a Q and it lists the fatigue damage each adds as well. Both open blank, as no fatigue exponent has a default here. Left
blank, they are the two that the last step of the derivation to record both recorded, and the reading says which step.
No count is marked as enough, and none of the readings is put before the others. The damage is that of the same
resonators under the profile and under the limit, by the narrow-band method. It is given as the change of level that
would do the same damage, averaged over natural frequency. It is read for an acceleration density only.
The list is of the shape the form has chosen, so what a count costs there is what the profile kept will cost. It ends
at the count that keeps the overshoot you asked for, since more are not used.
With a count chosen, Shape Profile shows the profile's breakpoints and its overall rms, and lists each different
profile once.
Derive Specification, Field Limit and the straight lines of Shape Shock open with no count either. A preview of Derive
Specification or Field Limit without one gives the same list, and neither is applied from its form without one. A script
that gives none runs on 12, and what it makes says that this was the program's default and no judgment. With flat segments and ramps, a second table sets the slopes you gave beside straight
lines of any slope with the same count allowed, so what the slopes cost here is a number. A row can use fewer
breakpoints than it allows, where one more found nothing better. Two profiles that tie go to the one with fewer.

**Suggestions.** The fewest breakpoints that keep the overshoot you asked for. That is an answer about overshoot, not
a count that is enough: look at the area and the damage in the table before you take it. On a ragged limit of bands it
can take several seconds. It reports its progress, and it can be cancelled.

**What a study of this fitting rule found.** All of it is simulated, on two families of models, one of them a single
structure drawn many times, with an assumed scatter between units. It is older than both ways of holding a limit of
bands above and used neither: its profiles were held to the limit at the centers of the bands only. It has not been
repeated since. It holds for this project's own fitting rule, on limits banded to 1/6 octave, and nothing in it was
measured on a real record. It read damage with Dirlik's rainflow fit, and the table here is by the narrow-band method,
so its numbers are not the table's. Your own table is about your limit; these are reasons to look at it.

- Eight breakpoints added a median of about 4 dB of damage in both families, and the curve flattened at about twelve.
  In one family that was over the study's 3 dB mark by a hair, and undecided where units scattered most (ES-E2-C1).
- Whether overshoot or added level says more about added damage was not decided, so the table shows each it can (ES-E2-C2).
- Slopes of 0, 3 and 6 dB per octave cost 1.9 and 3.0 dB more damage than free slopes at the same count. Against free
  slopes with one breakpoint fewer the difference was about zero: they cost about one breakpoint (ES-E2-C3).
- A profile let down to keep the rms was more than 1 dB under the limit's damage over 41 and 28 % of natural
  frequencies (ES-E2-C4).
- Profiles found by a random search on damage came out about 1.3 dB lower in level, undecided against a mark of 1 dB, and
  added more damage than these, so no such fit is offered (ES-E2-C5).
- Clipping peaks by 3 dB deepened the greatest shortfall in damage by 0.6 dB in one family and 1.1 dB in the other, so
  the families differ about a mark of 1 dB. It stays an edit you make by hand (ES-E2-C6).
- Two profiles with the same overshoot to fourteen digits differed by 3.6 dB in added damage, and two computers kept
  different ones. A tie now goes to the fewer breakpoints on every computer (ES-E2-C7).

| Default | Value | Basis |
|---|---|---|
| Breakpoints, at most | None: yours to choose | A preview without it lists what each count adds |
| Added damage read at | None: yours to state, or those a step of the derivation recorded | No fatigue exponent has a default |
| Overshoot wanted | 3 dB | This project's own |
| Over a limit of bands, the profile holds | Each band's mean square | This project's own. Cover the steps is the other |
| Slopes | 0, 3 and 6 dB per octave either way | This project's own |
| Listed as over the limit | From 1.5 dB | This project's own |
| Steepest slope wanted | 12 dB per octave either way | This project's own: twice the steepest slope a profile is usually written with, and about 4 dB between lines 5 Hz apart at 20 Hz. NASA-HDBK-7005 (6.1.1) gives those usual slopes, 0, 3 and 6. This project's reading of the documents noted no steepest one. Where steeper ramps are typed in Slopes, theirs, unless one is stated |
| Shock slope | The closest of 6, 9 and 12 dB per octave | This project's own |
| Shock shape over its limit, on average | 3 dB | This project's own, the size random uses |
| Shock shape over its limit, at any line | The upper tolerance its specification carries there, stored as the abort limits, or as the alarm limits where it has no abort limits | 6 dB where it carries none. This project's own size, equal to the upper tolerance MIL-STD-810H Method 516.8, 4.2.2.2 allows at up to a tenth of the points |
| Shock tolerance | Must be chosen | The four offered are published: MIL-STD-810H, NASA-STD-7003A, SMC-S-016, GSFC-STD-7000B |
| Workmanship floor | None unless one is picked | Published: NASA-STD-7001C, and GSFC-STD-7000B, Table 2.4-4, each for a component and for a heavy item by its own mass steps, and SMC-S-016 (2014), Figure 6.3.5-1, for a unit of 50 lb or less. An own floor needs its unit and a reason |
| Step at a floor's end inside the profile | Over 1/24 octave outside it | This project's own: two levels cannot stand at one frequency |
| Floor left out beside a tone | 2 Hz | This project's own |

**Findings.** *Profile higher over its limit than wanted*: the finding says which of three things is in
the way, and Suggest gives the same reason. Where it is the number of breakpoints, it names the number
to allow. Where it is the slopes, allow steeper ones or use straight lines. Where the limit falls away
at the ends of its band, state the band in From and To. If a tone stands there, take it out first.
For a shock it gives the most and the average the shape stands over its limit: try another slope, or
take the limit over a narrower band. *Level from the floor* (a note): the level in the bands named is
the workmanship floor's, not the data's. *Floor goes on past the profile*: the profile's band is not
widened, so the floor is not met there. *Slope steeper than wanted*: a segment follows one narrow peak,
or was typed by mistake; the controller would play it as it is. It says so where the level moves by less
than 3 dB between two breakpoints close together, and where the segment is the end of a floor inside the
profile. *Profile below its limit*: an edit took a band of the specification
under the statistical limit it was derived from, by Shape Profile or by Derive Specification. It names
the band and the decibels, and it blocks issue until a person accepts it, as a margin below zero does.
An edit that stays over the limit is noted with the decibels. *Profile under its limit to keep the rms*:
*Conserve* moved the covering lines down, and the finding says over what share of the band, in octaves, the profile is
then under the limit and by how much. It does not hold the issue; read it before you do. *Profile ends inside its limit*: the
limit goes on past the profile's ends, and nothing is specified there; give the band in From and To,
or accept it. Only *Profile below its limit* blocks. The
findings on table coordinates are under
[Several Shakers](#several-shakers).

![Simulated: the Shape stage with the form of Shape Profile and its band, and its preview: how far the
profile stands over the limit, and three spectra, the limit over them and a profile of eight breakpoints](screenshots/specify-stage-shape.png)

### Margin and Duration

Say what the test adds to the environment, and how long it runs.

| Operation | What it does |
|---|---|
| Add Expansion Allowance | Decibels for the error of the map a component's records came through, with a basis, as a level of its own before the margin. It shows what was measured of that error first. See [An Allowance for the Map's Error](#an-allowance-for-the-maps-error) |
| Add Margin | Decibels for the test's purpose, with a reason |
| Scale Specification | Raises or lowers levels |
| Set Test Duration | How long the test runs: the event's time in service, the time a document asks for each axis, with its clause, or your own. The levels do not change |
| Set Number of Shocks | How many shocks the test gives, for each axis and direction or in all |
| Add Shock Margin | A margin on a shock specification |
| Add Sine Margin | A margin on a sine profile |
| Notch Sine Profile | Lowers a sine profile by hand, or to hold a response limit through a frequency response |
| Set Sweep | The sweep rate, direction, number of sweeps and tolerances of a sine profile, as a specification |
| Margin on Tones | A margin on the sines and narrow bands |
| Suggest a Track | Whether an envelope, the exponent rule, equal damage or replication fits, and why |
| Test of Equal Damage | The spectrum that does the life's fatigue damage in the time given |
| Compress Test Time | One steady spectrum raised to run in less time |
| Margin on a Damage Test | One margin on a damage or compressed test |
| Fatigue | Damage and extreme response of one record, against a candidate test |

**Recorded.** The margin, its reason and its source; the exponent, Q and what they rest on; the time
in service and on test; the highest response against service; each acceptance.

| Default | Value | Basis |
|---|---|---|
| NASA-STD-7001C acceptance, protoflight, qualification | 0, 3 and 3 dB | Published |
| SMC-S-016 acceptance, protoqualification, qualification | 0, 3 and 6 dB | Published |
| GSFC-STD-7000B acceptance, protoflight, prototype qualification | 0, 3 and 3 dB | Published (Table 2.2-2) |
| Order of a margin and a workmanship floor, NASA-STD-7001C protoflight | Margin added, then raised to the floor | Published (NASA-STD-7001C (2026), Table 1) |
| The same, NASA-STD-7001C qualification | Raised to the floor, then margin added | Published (NASA-STD-7001C (2026), Table 1) |
| The same, SMC-S-016 protoqualification and qualification | Raised to the floor, then margin added | Published (SMC-S-016 (2014), 6.3.5.3 with Table 6.3-3 for random vibration, 6.3.6.1 for acoustics) |
| The same, GSFC-STD-7000B protoflight and prototype qualification | Margin added, then raised to the floor | Published (GSFC-STD-7000B (2021), Table 2.2-2, note 2, and Appendix A) |
| The same, any other margin, or a floor of another document | Must be stated | No default, on purpose |
| Margin on tones | 3 dB | This project's own |
| Caps on compression | 4 on the density, 2 on the rms | Published (MIL-STD-810H Method 514.8, Annex A) |
| Exponent, Q, response allowed over service, in every operation that writes a test | Must be given | No default, on purpose. The step records who chose each |
| Exponent and Q in Fatigue, which reads one record and writes no test | 7.5 and 10, to be changed for the material and the mounting | 7.5 is described as the exponent historically used for random vibration in MIL-STD-810H Method 514.8. Q = 10 is this project's own choice for a first reading |
| Kurtosis taken as Gaussian | Up to 4 | This project's own |
| Natural frequencies | 12 to an octave | This project's own |
| Shortfall allowed | 0.25 dB in level | This project's own |
| Test time suggested | 60 s | This project's own |

NASA-HDBK-7005 (2001), Table 8.8, prints acceptance 3 dB under the maximum expected level. It summarizes
the 1996 edition of NASA-STD-7001. The 2011 revision of that standard moved acceptance to the maximum
expected flight level, and the values above are the current edition's.

**Margin and workmanship floor.** The order matters. Margin added, then raised to the workmanship floor:
the bands the floor raised stand at the floor itself. Raised to the workmanship floor, then margin added:
they stand at the floor plus the margin. A document's margin has its own order with its own floor, and with
an own floor, which the step then says. The help of each margin in the form has its clause and its order.
Beside a margin of SMC-S-016 an own floor is asked about, with no default. The standard's own minimum
spectrum goes first (6.3.5.3), and picked from the list it does not ask. An own floor can be that spectrum,
that spectrum reduced for a unit over 50 lb, or something else, and the standard (B.2.1) does not state
whether the reduction comes before or after the margin. Everywhere else a person states the order, and the
step records that they did. Where a stated order is not the one the margin's document has, the finding
*Margin and floor in the other order* names the clause.

Apply Workmanship Floor gives either order on a profile that already carries its margin. Add Margin goes on
all of a profile already raised, which is floor first; where the margin comes first it refuses and names the
profile to add it to. Margin on a Damage Test goes on all of a raised spectrum too, and records that order;
where the margin's document has the margin first, the same finding says to apply the margin before the
floor. The step and the sheet's Margin row say the order used. A margin of 0 dB needs none.

**What a margin covers.** A margin on the controls is a margin over the lab reference. It is not a margin
over the field where the test article's mounting in the lab differs from its mounting in service: what
the difference takes away at a point can be more than the margin adds.

| Finding | What clears it |
|---|---|
| Sine profile notched | A note: where, how deep and why. An agent's waits for a person |
| Response not judged over all of the profile | A look: the frequency response has no lines over the band named, and the profile is not notched there. Give one that covers it |
| Number of sweeps not stated, Sine tolerance not stated | A look: set it in Set Sweep |
| What the sweep lets a resonance reach | A note: the highest Q that still comes within 95 % of its steady response at each end of the band |
| Sweep too fast for the stated Q | A look: sweep slower in Set Sweep, or a person accepts it |
| Frequency tolerance the test does not hold | A look: widen the tolerance, sweep slower, or shorten the control tick in the Sine module |
| Response under the noise at an end of the sweep | A look: the sweep runs there, and the levels read have noise in them; use a narrower filter, or a record of a louder sweep |
| Little of the record follows the sweep | A look: check the ends, the rate, the way and the start in Track Sine Sweep |
| Level over the caps, Extreme response over service | More test time, or a person accepts the excess with a reason |
| Margin below zero | It blocks, and every operation that adds a margin refuses until a person accepts it for this margin on these values |
| Levels a person lowered, raised by an agent | It blocks until a person accepts it. It says where, by how much at most, and over which step of the person's |
| Levels not compared with those before | The step stands, but its levels could not be put beside those it read, as where every tone has another name. It blocks until a person accepts it where an agent did the step and a person had lowered levels there; it is a look where a person did the step |
| Margins from more than one preset | A person accepts it, or the step is done again |
| Margin and floor in the other order | Apply the two in the order the margin's document has, which the finding names |
| Less damage than asked for | Carry the spectrum past its band, read closer natural frequencies, or keep it |
| Level below service | Less test time, or keep it |

### Check and Issue

See whether a station can play it, issue it, and hand it to a test. This stage has the most
operations, because the hand-over differs by kind.

| Purpose | Operations |
|---|---|
| What is left to do | Open Findings, What It Issues, Accept a Finding, Withdraw Acceptance, Confirm Import |
| What the sheet is signed with | Add Assumption or Known Difference, Take Back Assumption or Known Difference: a line of your own on the sheet's list, marked as added, with who added it. An agent's is marked as the agent's. It settles nothing and holds nothing. Assumptions and Known Differences lists what the sheet will say as it stands now, and the shell shows it under the findings at Check and issue, with a button to add a line and one to take each back |
| Going back | Bring Up to Date, Remove Step, Undo Last Step |
| Whether it can be played | Check Feasibility, Predict Drive, Predict Notch |
| What a component's test does to it | Compare Component Test with Field. See [The Component on Its Own Fixture](#the-component-on-its-own-fixture) |
| The tolerance | Set Tolerance: the alarm and the abort, either way about the level. On a floor with its tones they are set on each tone too, about its amplitude, and the result names both. Nobody chose the ±3 dB and ±6 dB a profile is written with: they are said to be the default until this step or another states them. It is set at any band: where the end levels were held flat past the limit, the result and the sheet say that the tolerance there is about a level with no data behind it |
| Issue and replay | Issue Revision, Replay Derivation |
| What a revision changed | Compare Revisions: any two issued revisions on one axis, with the controls only one of them has, the number of shocks or sweeps where it changed, and the difference in decibels by band. **Compare** beside an issued revision opens it, and the answer of Issue Revision has it for the revision before. Sine tones are drawn without the table by band, and waveforms are drawn over time without one |
| Hand over one control | Issue to Random, Issue to Mixed Mode, Issue to Sine, Issue to SRS, Issue to Classical Shock, Issue to TWR |
| Hand over several shakers | Issue to MIMO Random, Issue to MIMO Sine, Issue to MIMO Shock, Issue to MIMO Mixed Mode, Issue to MIMO TWR, Write Reference Folder |
| Hand over a drive | Issue to Playback |
| Shock and replication | Synthesize Shock Pulse, Replicate Shock, Replication Reference |
| Field gauges to lab controls | Suggest Gauges and Controls, Preview Lab Test |
| Tailoring | Import Article Model, Update Model Checks, Sign Tailoring Policy, Tailor to Article, Attach Article Model, Choose Control Set, Fill Cross Terms, Match Field Response, Notch at Resonances, Check Station, Predict Gauges |
| Test series | Make Test Series, Add Test to Series, Edit Test of Series, Set Series Terms, Remove Test of Series, Test Series, Sign Test Series, Build Series Envelope, Check Against Envelope, What Measuring Needs, Count Pretest Exposure, Write Test Series, Read Test Series |

**No check made.** A specification to be issued that Check Feasibility held against no station's limits is a
finding that blocks issue: make the check, which is a step of the derivation, or a person accepts by name that none
was made. The stage says *Not checked* until then, and shows the name, the revision, the overall level and the
duration that will be issued before you press Issue.

**Recorded.** The predictions made and what they rest on, and on issue the revision, who issued it,
when, and the hash of the whole record.

**Defaults.** Peaks are read over the test's own time, or over 60 s where nothing states one; the tolerance of the lab preview is
3 dB. Both are this project's own. Station limits are typed in, and a
limit left at 0 is not judged. A force limit is stated as a peak or as an rms for random, in the
field beside it, and what is asked is compared as the same kind. The answer shows the rms, the peak
and the factor between them, and says which was compared.

**Suggestions.** The taper in Replication Reference.

| Finding | What clears it |
|---|---|
| Peak acceleration over the limit, Peak velocity over the limit, Peak displacement over the limit | Another part of the record, a high-pass, a lower level with a reason, or another station |
| Force over the rating, Drive over the limit, Drives that do not reach the target | Another station. They need a look and do not block |
| Limit channel over its profile, No pulse meets it | A look: the controller would notch, or no pulse was found within the station's limits |
| Cannot check | Give what is missing, or accept that it was not checked |
| A derivation this one read products of is itself blocked | Settle what is open in the derivation it names. It cannot be accepted here |
| Reference not at its measured level | Another segment or station, or a person keeps the scale |

An *Issue to* operation shows what an issued specification fills in a test's setup, with its revision
and hash. It sets up nothing. The test's own screen takes it as a seed and shows every change before
its draft takes it, and it is that screen's checks that guard a run. A seed fills the test's title and,
for an issued specification, the run record's Specification document, both with its name and revision, and the time,
the shocks or the sweeps at full level where the derivation states them. A count of shocks or sweeps is one for
each level, so those seeds fill the levels too: -12, -6 and 0 dB, one at each level before full. What the
specification does not state stays as the draft has it, and the seed lists each such value by name.

**The channel table.** A seed for several shakers also answers the station's channel table as the specification
needs it: a row for each control, matched to a row of the station by node and direction or by name, with its
sensitivity kept. A control nothing matched gets a new row at 100 mV/g with no input chosen, and the answer lists
it with why. A control that matches no one row, or more than one, stops the seed: it names the control and why,
and nothing is filled by its place in a list.

**Before a seed is taken.** The panel on the test's screen says, in this order:

1. What the specification is: its name, its revision, and whether it is issued as it stands.
2. For several shakers, a table with a row for each control: its number in the specification, its DOF, the
   station's channel and that channel's name, and what is put there.
3. What the seed changes, what it leaves at the draft's value, and what no seed ever sets, each by name with the
   draft's value. No seed sets a drive's voltage ceiling or abort, the rule MIMO Mixed Mode holds a ceiling by, a
   pretest voltage or a gate. An imported or typed specification gets the same lists as a derived one.

**Applying the table.** Where the station's table is not the one the seed needs, the panel lists every value that
changes, old against new, and **Apply This Channel Table** sends it. The control service holds it as a restored
table: no run arms on it until you review and apply it in Channels, as with a table taken from the project. It is
not remembered as the station's own. A control the seed adds has no abort limits, and Arm and Start wait until you
type them in the channel table and apply it, before or after you take the seed. The wait holds after a reload and
for the setup opened from its file. The draft does not change until you take the seed. **Cancel**, or leaving the
screen, puts the former table back, to be reviewed and applied again, and leaves the draft as it was. A table you
changed after the seed's was applied is left as you made it.

**A specification that is not issued.** Any specification may seed a test, on the simulator and on hardware. One
that is not issued, that a later revision supersedes, or that was changed since its issue is marked: the first line
of the panel, the setup bar, the saved setup and the run's record say which it is, with its name and revision. The
run's record has it as the first line of its notes, and deleting it from the Notes field takes it out of none of
these.

A seed leaves nothing of the seed before it. A title and a specification document an earlier seed wrote are replaced:
by the name and revision of an issued specification, or by the name and "not issued". A title you typed stays when
the specification is not issued. A client that applies the service's answer itself is given both for every seed, and
keeps what an operator typed if it means to.

**The lines.** MIMO Random and MIMO Mixed Mode run frames of a power of two points at 256 Hz to 204.8 kHz, so
their lines are the sample rate over the frame apart. A matrix on other lines is offered lines the module runs.
Taking them reads the matrix at the new lines, each a mix of the two lines about it, and the origin records the
rate, the frame and the largest change that made. The Issue to forms take them as the module's sample rate and
frame, and 0 in both keeps the specification's own lines.

**What it rests on.** A specification may rest on what another derivation made, as a reference over several events
does. What blocks that derivation blocks this one, as one finding that names it, and what needs a look there is
listed here with its name. The issue keeps the whole chain back to the field records: each derivation, its event
and time, its steps, the records it read and what was open.

**What each test takes.** A test refuses any other kind and says why. Random,
Random, Sine, Mixed Mode and SRS play one control: a specification whose channels differ, in level or in
limits, is read at the channel you name, and refused with none named. One that asks for the same at every channel is
filled for all, and a note says so. Mixed Mode reads its tones at the same channel as its floor. Classical Shock and TWR
read a record, by its number or by its channel. A test of several controls is filled by the channels' names, whatever
order the specification has them in.

A limit with one side alone, or one a specification has at some of its channels where the test takes it at every
control, is not filled: the finding *Limit the test does not hold* names it. A tone that starts late in its
specification starts then in MIMO Mixed Mode. Mixed Mode starts every tone at once, and a note says so.

| Test | Issued specification it takes |
|---|---|
| Random | A random spectrum with no cross terms, at one control. Its tones are left out, and a note says so |
| Sine | One tone, at one control |
| Mixed Mode | A random spectrum with its narrowbands and its tones, at one control |
| Classical Shock | A waveform that is a classical pulse |
| SRS | A shock response spectrum, at one control |
| TWR | A waveform, one record |
| MIMO Random | A random spectrum with its cross terms |
| MIMO Sine | One tone, at two controls or more |
| MIMO Shock | A shock response spectrum, at two controls or more |
| MIMO Mixed Mode | A random spectrum with its cross terms, its narrowbands and its tones |
| MIMO TWR | A waveform at each of two controls or more |
| Playback | A waveform in volts |
| Recorder, Explorer, Modal Test | None: they control to no specification |

**What goes with it.** Every seed carries the specification's name, revision and SHA-256, and its marks:
simulated data, a model's prediction, an inherited table. An abort band that is carried is typed by the
operator before the draft takes it.

| Kind | Test | Carried | Not carried, or left open |
|---|---|---|---|
| Random spectrum | Random | Breakpoints, tolerance and abort bands, and for one axis of a component how the control channels combine | Tones |
| Random spectrum | Mixed Mode | Floor, narrowbands, tones, bands | |
| Random spectrum with cross terms | MIMO Random | The matrix, tolerance and abort bands of each control | Tones. Narrowbands are refused: use MIMO Mixed Mode |
| Random spectrum with cross terms | MIMO Mixed Mode | The matrix, narrowbands, tones, bands | Phase between the controls' tones and coherence of the narrowbands, where the specification states none: written as 0 degrees and 0, each as a finding. A phase measured in the records is carried, and a note says which |
| Tone | Sine | Levels, sweep, tolerance and abort bands | |
| Tone | MIMO Sine | Levels at each control, sweep, tolerance and abort bands | Phase between the controls, where none is stated: written as 0 degrees at each, as a finding. A phase measured in the records is carried, and a note says so |
| Shock response spectrum | SRS | Target, grid, Q, tolerance and abort bands | |
| Shock response spectrum | MIMO Shock | Target of each control, grid, Q, tolerance band | Timing and polarity between the controls: timing is free and every polarity positive, as a finding. The abort band, as a finding: MIMO Shock aborts on a margin over the peak of the waveform, which is another number |
| Waveform | Classical Shock | Shape, peak and duration | |
| Waveform | TWR, MIMO TWR | Every sample, converted exactly to the controls' unit, with the unit it was kept in noted. TWR is also given its rate, and the band it identifies and corrects in, from where the waveform's own energy is. TWR's own drift high-pass (5 Hz, for the shaker's stroke) stays on unless Specify high-passed the waveform, and TWR says at the setup, at its review and in the run's report what it does to the peak and the rms; clear it to play the waveform without it | A waveform has no tolerance or abort band |
| Waveform in volts | Playback | Every sample, in volts as they are | The output each drive goes to, the level and the ceiling are the operator's. The drive file is written when the draft takes the seed |

Besides what is said of the timing, the findings a seed carries are *Phase between channels not specified* and *Coherence between channels not
specified* (notes: they say what the seed wrote in its place), and *Limit the test does not hold* (look at it: set
the test's own limit). A seed for any test may carry *Alarm no narrower than the abort* (look at it: the
specification states one band for the two, so nothing would warn before the abort. The seed makes no alarm up:
type a narrower one in the setup).

What the seeds for several shakers and for a drive refuse:

- **MIMO Sine.** One control (use Sine). Several tones at once. A phase that turns past 180 degrees between two
  points, or that changes along a linear sweep, which the test cannot follow as stated.
- **MIMO Shock.** One control (use SRS). A spectrum that is not maximax. A tolerance that differs between controls
  or along the band, since the test has one.
- **MIMO Mixed Mode.** A spectrum with no cross terms (use Mixed Mode). Tones at other channels than the floor's. A
  narrowband that sweeps back and forth without end. A tone whose level or phase between controls varies along
  it, or whose sweep has several segments.
- **MIMO TWR.** One control (use TWR). A channel named twice. A waveform that does not start and end at rest. Samples
  that are not evenly spaced. Another quantity than the controls'.
- **Playback.** An acceleration. Playback plays volts and controls to nothing, so no drive is found for it. Use TWR or
  MIMO TWR.

A seed for several shakers puts each control's values on the channel at that control's DOF, whatever order the
specification and the channel table have them in: its target, its bands, and its row and column of the matrix. The
screen refuses it when the draft has other controls, or another number of them, than the channel table.

## By Kind

### Random

Screen, reduce, combine, shape, add a margin, issue. Two choices matter most.

**The limit.** An envelope of the records is what was seen. A tolerance limit is what the next record
is expected to stay under, if levels in decibels are normally distributed from record to record. It is a
statistic of the records, not the alarm and abort limits drawn around a specification for the test. Its
factor falls as records are added, so more records can lower a specification. With one or two records
the scatter is assumed and the report says so.

**The shape.** Flat segments and ramps suit a smooth limit. Over sharp resonances they stand far above
it, and the finding says how far. Averaging into octave bands first, straight lines, or both follow it
more closely. A band average is lower than the peak inside it, so that is a choice to state.

Octave Bands bands several spectra in one step: name the others under *And these, banded alike*, one to a line.
Each is banded at the same spacing, over the same records, and is an object of its own.

**The ends of a banded spectrum.** Octave Bands keeps whole bands, so the last band of a spectrum that stops at
2,000 Hz can reach past it and read low: by 15.6 dB in 1/6 octaves for a flat spectrum. No level is taken from
such a band. A step leaves out each end band that would read over 0.1 dB low for being partly covered, this
project's own size, and says which. A banded limit therefore stops short of the data's own ends, and Shape
Profile refuses a band past them. An end asked between the center of the limit's first or last band and that
band's edge is not past them: the level of the band stands out to there. Otherwise either ask for a band inside, or tick *Hold the end levels flat*: the level of
the first and the last line then stands out to the band asked. It is recorded as your choice, and the finding
*End levels held past the data* says from which line and how far. No data is behind the level there.

### Random with Tones

A tone is read as the peak of a sine and not as a density, whose height depends on the line spacing.
Find Tones shows three signs of a sine side by side: how wide the line is, the kurtosis of its band
(about 1.5 for a sine, 3 for a narrow band of random) and how its level spreads. No accepted threshold
parts the two. Where all three agree in every record the tone is in, it takes that class as an assumption: the
finding *Class of a tone assumed from its tests* says it is the software's suggestion and what it rests on, and
nothing waits. Give the tone another class at any time; what was made from it is then out of date until it is
done again. Where the signs disagree, a person gives the class. Two cautions, which rest on simulated trials,
are said with a class: a sine in a record of 10 s or less is weak evidence, since a band of random 0.1 Hz wide
can pass for one there, and a longer record would firm it up; and under 2.5 times the floor's rms in the 4 Hz
around the tone, the class is not reliable. The second is left out where the spectrum does not give that ratio:
its lines are coarser than about 1 Hz, the band runs past what was read, or another tone is in it. Lift Tones then takes them off, the floor is combined and
shaped as any random spectrum, and Add Tones to Floor lays them back.

What to expect, on synthetic records:

- The floor under a lifted tone is an estimate: within about 1 dB in the mean, up to about 2 dB on a
  single line, 2.8 dB at a 20 Hz high-pass corner, and about 5 dB at the lowest lines above a gentle
  high-pass.
- Two sines nearer than about 6 divided by the record's length in seconds cannot be told apart.
- A structure's resonance narrower than the floor's window can be taken for a narrow band.
- A tone followed as it moves reads slightly high.

Issue to Mixed Mode hands over the tones the floor was issued with, found by their hash.

**A tone at several controls.** Name the controls in Written at DOF of Lift Tones, separated by commas (in a script,
`dof='1Z+, 2Z+'`). The tone
has its own level at each: the level over the records at that control, taken as Level over the records says. A
control whose records do not have the tone gets the most that tone can be there, which is all the record holds
at its frequency, and a note says so. To write one level at every control, the level over all the records, choose
it under Level at each control: the step then has the finding *Tone at one level at every control*. A narrow band has
one level at every control, with the same finding. The tone's phase between the controls is read in each record that has the tone at all of them, since
the channels of one record share a clock. Where the records agree within 20°, as the circular standard deviation
of the angles, their mean is written with the tone, and the step says which records it is from. The limit is this
project's own. One record's phase is written too, and is said to be of one. Where no record gives a phase, or the
records disagree, the tone is written in phase and *Phase of a tone between controls assumed* says so. The stress
depends on the phase between controls (Hertzforge Journal 2026-031), so look at that finding before the level is relied on. The tone is never
refused for want of a phase. In phase depends on the axis directions chosen: turn one sensor about and the same
words mean the opposite motion. A tone that sweeps has one phase over its whole range, and one whose phase
changes as it moves has none to write.

Mixed Mode plays at most 12 sines and 12 narrow bands. More than that is noted and not blocked.

### Shock

Mark the shocks on the history first, by hand or with Propose Shocks. Screen Shocks integrates each to velocity: a record with a zero
shift, or a velocity that does not come back when it should, is not a valid shock record, and its
spectrum is wrong at low frequency however plausible it looks. It is left out and never corrected.

Every spectrum is maximax, on one grid, at one Q. Shape Shock covers the limit with one slope, a knee
and a plateau.

A shock spectrum does not name one pulse. Synthesize Shock Pulse gives one that meets it, and compares
its effective duration with the data's. A pulse made without holding the duration can be far shorter
than the event. Holding it spreads the wavelets in time and raises the peak velocity: in one synthetic
case the duration went from 1.13 to 16.3 ms and the velocity from 1.81 to 2.54 m/s. It is a pulse
of wavelets to look at, no classical shape, and Issue Revision does not take it: the shock specification
is what is issued, and the SRS module makes its own pulse. Replicate Shock plays a measured event as it
was instead, and what it makes is issued for Classical Shock. Nothing is scaled. The velocity change the event had is typed in the unit
displayed, or with a unit of its own. A clipped event takes a person's acceptance,
once.

Spectra at several control channels leave the timing and the polarity between the channels
unspecified, and the finding *Timing between channels not specified* says so. The pulses made here are
centered on one instant with one polarity. Replicate the event where its timing matters (Hertzforge Journal 2026-030).

A pyroshock is never filled. It may be high-passed, no higher than the lesser of 20 Hz and 0.1 % of the
highest frequency of its spectrum.

### Swept Sine

A swept sine starts from amplitudes against frequency: tables from a report or a standard, a model's
levels, or the time histories of a measured sweep. Import each (**Importing Data** gives the headings), add
an event of the kind **Swept sine**, and add them as its sources.

A measured sweep goes through Screen Data first, which reads it as a swept sine and leaves out the checks
that need a steady level. **Track Sine Sweep** then reads its peak acceleration against frequency. A record
does not say what sweep it holds: state its ends, its rate and its way. Where it begins is found, or typed.
The step keeps how much of the record's power is in the sweep, and less than half is a finding, since a
filter reads something whatever the record holds.

Samples Screen Data masked are not read: the levels whose filter reached them by more than 2 % are left
blank, and a finding gives the band. A record with missing samples that was never screened is refused. Levels
stated past the end of the sweep in the record are kept, and a finding says where the sweep stopped. Where the
sweep runs on and the response is under the noise, the finding says that instead. The ends stated are the ends
of the level: a filter reads its first line a cycle or more into the sweep, so the level of the first and of
the last line read is held to the end beside it, and the step says so. A second
sweep at the stated ends and rate is a finding too: the louder is read unless you type where yours begins, so
track each by its start.

**One control for each axis.** A swept sine specification is for one control. A record of several channels
is refused at Reduce until one is named, and Shape, Margin, Notch and Set Sweep refuse a profile of
several. Derive the specification of each control as an event of its own.

1. **Sine Limit** reads them as acceleration, peak, on common lines over the band they share, and takes
   the largest or a statistical limit in decibels of amplitude. It reads each source only over its own band,
   and the limit is never over the largest of them, or over the statistic. Where a source does not reach
   an end of the band asked for, the limit stops there and a finding says how much is covered. A table that does not say whether its
   numbers are peak, RMS or peak to peak stops here until you say which.
2. **Shape Sine Profile** holds displacement constant at the low end, velocity in the middle and
   acceleration at the top, each as low as the limit allows. Or type the segments, one a line:

   ```
   5 Hz to: 0.2 in peak to peak
   2 g
   ```

   A boundary left out is the crossover, worked out where the two levels meet: 13.99 Hz here. One typed
   more than 1 % from it is refused, since a sweep cannot jump. Segments under the limit are refused
   with where and by how much.
3. **Add Sine Margin** raises every level. Do it before notching: a margin added after a notch raises the
   response the notch held, and the step says so.
4. **Notch Sine Profile** lowers the profile wherever the response it gives through a frequency response
   you name is over the limit you state, or by hand: center, width of the floor, depth and slope of the
   sides. It asks for a reason and keeps it, with who made the notch. An agent's notch waits for a person
   to accept it. A line equal to the limit stays, no line is raised, and where the frequency response has no
   lines the profile stays as it was and a finding gives the band. A response limit is held as far as the frequency response is right at the test's level.
   It is no protection: set the limit channel in the test too.
5. **Set Sweep** makes the specification: the rate with its unit (`2 oct/min` or `1 Hz/s`), the
   direction, the number of sweeps and the tolerances on amplitude and on frequency. The time on test
   follows: 60 log2(f2 / f1) / rate seconds a sweep in octaves per minute. A number of sweeps or a tolerance
   nobody stated is a finding that needs a look.

**Is the sweep too fast?** A fast sweep passes a resonance before it has built up. Set Sweep says, at the
lowest and the highest frequency, the highest Q that still comes within 95 % of its steady response. State the
highest Q of the test article, and it passes or is the finding *Sweep too fast for the stated Q*. The measure
is Q² times the sweep rate over the square of the frequency (Davis, Durham and Brown, 2010); how far a
resonance comes at a value of it is worked out here. In octaves per minute the lowest frequency is the worst.

**The tolerance on frequency** is stated in percent, in hertz, or as the wider of the two. The Sine module sets
its frequency once each control tick, 10 ms unless it is changed, so it can be off by the step the sweep takes
in one. A tolerance narrower than that is a finding before issue. The module has no such limit to set, so the
seed lists the tolerance as not filled, with the longest tick that holds it.

**Answers given before.** Each of these steps takes again what a person stated the last time it was made in the
derivation, or in the issued revision it takes the place of, and says the step it came from. A margin or a notch
comes with its reason, or not at all, and is never put on twice.

The Sine seed fills the profile, the band, the rate, the direction, the tolerances and the sweeps at full
level. The Sine test turns back at each end, so a specification that sweeps one way each time is
listed as not filled. A stretch of constant displacement or velocity is filled as one row of that
quantity, the way the Sine test writes it. A stretch that follows a slope, a notch's side for one, stays in g.

| Default | Value | Basis |
|---|---|---|
| Lines of the limit | 24 an octave, every point of the sources, and where one becomes the largest | This project's own |
| Weight of masked samples in a tracked level, at most | 2 % of the filter's | This project's own |
| Written crossover against the one worked out | 1 % | This project's own |
| Slope of the sides of a notch by hand | 24 dB per octave | This project's own |
| Share of the steady response a resonance is to reach | 95 % | This project's own |
| Width of the tracking filter | 50 % of the frequency | This project's own |
| Least share of a record's power in the sweep | 50 % | This project's own |

### Replication

Some events should not be turned into a spectrum: one that is not Gaussian, or whose order in time
matters. Replication Reference takes one unbroken part of a record as the waveform to follow, with the
offset, filters, taper and sample rate asked for. What you do not ask for is left as measured: the level, the
length and the order in time. A filter, a taper or a lower sample rate can take from the peak, and a high-frequency
peak loses most. The result gives each channel's peak and rms about the mean, as measured and in the reference, and
where either changed by 5 % or more a finding says so (*Level changed by the conditioning*). It does not block the
issue, and the sheet carries both numbers. A gap
makes a part unusable, whether samples are missing or Screen Data masked them. It is refused, with where the
gaps are and the longest part clear of them, until you state a part that has none. A scale takes a reason, and a level under the one measured needs
a person's acceptance (*Reference not at its measured level*).

An event that is replicated is not reduced, combined, shaped or given a margin, and those stages say *Not
needed*. Begin at Screen, which is needed as for any record; the step that makes the reference, Replication
Reference, is at Check and issue.

The taper is made before the high-pass, because a high-pass over an untapered end makes a drift that
double integration turns into travel. The suggested taper, ten periods of the high-pass corner or 5 %
of the length, is this project's own.

### Mission and Damage

A mission of many events has to become a test someone can run. There is a ladder, and the first rung
that serves is the one to stand on.

1. **An envelope with a margin.** Enough where the test can run as long as service, or where the
   loudest event is what matters. It needs no fatigue exponent.
2. **The exponent rule** (Compress Test Time). One steady Gaussian event that is too long to run is
   raised in level to run in less time.
3. **Equal damage** (Test of Equal Damage). Warranted where several events of different level and
   length are to be one test, and fatigue is what the test is for. Each event counts by its level and
   its time. An envelope would hold the loudest level for the length of all of them.
4. **Replication**, where an event is not Gaussian.

Suggest a Track applies these rules to an event and says why. The rules are this project's own.

**What shorter time costs.** Fatigue damage grows with a power of the level, so a shorter test is a
louder one. The rate depends on an exponent and a Q that are seldom known for the article, and the
workspace fills in neither. A louder test also reaches a higher peak response than service did, and can
break a structure in a way service would not. That is the price, and it is reported as *Extreme response
over service* against the amount you allow.

The level is given twice where a margin came first: over the level with its margin, which is what the caps are
held to, and over the event's own level.

For scale: going from 46 hours to 1 at an exponent of 4 on the rms raises the level by 8.31 dB. That is
over the published caps, so it needs a person's acceptance.

Equal damage means equal on the model used, a single resonator at each natural frequency. It is a way
to compare a test with service and does not predict life. The test falls about 3 dB in level short at the ends
of its band unless it is carried past them, which the findings say.

### Several Shakers

A reference for several shakers is a matrix: levels, and the coherence and phase of every pair. All of
it has to describe a motion that can exist (positive semi-definite at every line).

**The default.** MIL-STD-810H Method 527.2, Annex E, prints two worked methods for this. Derive Reference
Matrix follows the outline of the first for the records of one event: average the records' matrices, compress
in time, add the margin and hold the level to 3 dB above the highest measured. The second, which averages the
records' Cholesky factors, is not offered. The annex shows an exponent of 7 and a coherence floor of 0.2;
neither is filled in. Where the matrices are of more than one event, no way of combining them is chosen for
you: Records combined by is asked. A pair whose coherence cannot be told from noise has its cross term set to
zero. Zeroing some pairs can leave a matrix no motion could give, so every cross term at that line is then
reduced by one factor. Read the coherence change that is reported: it can be large.

**How large a matrix.** Memory and time grow with the lines and with the square of the number of controls.
Measured with Derive Reference Matrix on two records of 64 controls, the program held at most 1.4 GB at 800
lines, 2.6 GB at 1,600 and 4.8 GB at 3,200, and took 5, 8 and 16 s. Two records of 32 controls at 1,600 lines
took 0.8 GB and 1.5 s. 64 controls at 6,400 lines did not finish within 7.5 GB; the smaller sizes put it near
9.3 GB. A step that would take over 8 GB, or over three quarters of a smaller computer's memory, is refused
before it reads anything, and says what to take less of. Both limits are this project's own.

**The average and damage.** The records' power is averaged by time and then compressed. That equals a
record-by-record Miner sum only when the records have the same level: two records of equal time 6 dB
apart read 1.24 dB low at an exponent of 7.5. How low each channel reads is in the step and the report.
Nothing is added for it. Test of Equal Damage, for one control, sums damage over events, so it and this average
treat one life differently. The sum below is the choice that counts damage event by event.

That reading is of each control taken alone. The average also lowers coherence, which the structure feels and
no single control shows. In this project's simulated study (two families of 24 simulated structures, missions
of 2 to 20 events, simulated only, not yet published) the average read 2.7 to 4.9 dB low in stress where four or
more events differed in level by 3 or 6 dB, and 1 to 4 dB low for 4 to 20 events of equal level, where the
controls show nothing.

**Events of different level.** Where events differ in level, run them in turn where the controller and the
schedule allow. In one run, that needs a controller that can change its reference during the run, and whether
it is accepted is for the program to settle. Otherwise take their damage-weighted sum as the single
specification, with its excess stated. Damage axis by axis is not offered as a default. This is this project's
reading of simulated results, not a tested procedure. The study is Hertzforge Journal 2026-028.

**Damage-Weighted Sum of the Records.** The other choice under Records combined by. The records of each event
are averaged by weight first, as samples of one condition, so the answer does not depend on how many were
taken. Where that average reads low against the event's own records, Average low in damage names the event.
Each event's whole matrix is then multiplied by (its exposure / the test time) to the power 2/b, b being the
fatigue exponent on the rms, and the results are added. An event's exposure is its share of the time in
service. **Events** names the event of each matrix with its time; left blank, the environment's are used. The
weights typed serve instead where every event has one matrix. Times typed also weigh the annex's average, and
weights that contradict them are refused. With neither typed, the times the environment holds weigh it; weights
typed stand in their place, and a note says so. Which event a matrix is of is told by what it was made from,
whichever event's derivation it is listed in, and where that does not say it you are asked. The result says how
many events were counted, and the time and share of each. **Combine these events** takes events by name and finds
each one's own current matrices, whichever derivation made them. An event with
no time is refused. Suggest offers the sum where the average is found low in damage.

- It is not the procedure of Annex E.
- Where it is not held, no coherence rule has changed it and the fatigue exponent is 2 or more, it never gives less
  narrowband damage at any one linear response than running each event with its own matrix in the same setup.
  It does not make up for a mounting that differs from the field's. Each event is taken by its average, and an
  exponent under 2 is refused.
- This holds when the exponent used is the material's own. In a test shorter than service, a larger exponent than
  the material's gives less damage than the events it replaces. With 7.5 used for a material whose exponent is 4,
  one event reads 2.3 dB low where the test is a tenth of the service time, and 4.7 dB low where it is a
  hundredth.
- In the simulated study named above it did not under-test where the base motion was met. A laboratory's drive
  estimate can still leave parts of the structure short under any rule.
- It is not held above the highest measured level: too low a test can end in a failure in the field, so it is left
  to over-test. The sheet and the report say how far each control stands above its highest measured level, and what
  over-test to expect.
- **Hold at this many dB above the highest measured level** holds it, over the band and at each line. Blank is not
  held. 3 dB is the annex's own figure for its average, and is not filled in; 0 holds the sum to the highest
  measured level itself. The sheet and the report say the figure and who entered it.
- Held it can be under the damage-equivalent level, and the result
  gives what was asked for and what is delivered at each control. A pair set to zero or a repair can do the same.
  A hold takes away what the sum is chosen for. In simulation, held at 3 dB, 5 to 17 percent of missions had
  a part of the structure over 1 dB short, and a mean error near zero can hide it. No other figure was simulated.
- A derivation recorded before the hold was a figure was held at 3 dB, or let past that as accepted. It replays and
  is brought up to date so.
- Its excess grows with the number of events of similar level: for N equal events it is N^(1 - 2/b) in density.
  In simulation the excess in stress was about 1 to 1.5 dB at two events of equal level, 2 to 3 dB at four, 4 to
  5.5 dB at ten and 5 to 7.5 dB at twenty.
  The result states the excess at each control for the records at hand, the sheet and the report the largest, and above 3 dB over the band it needs a
  look, this project's own size. An example, worked by hand: two events of equal time 6 dB apart, at an
  exponent of 7.5, come out 2.21 dB over the average, where Miner's rule asks for 1.24 dB.
- The excess stated is a difference in level at the controls and not the excess in stress in the structure. In
  simulation it tended to read higher than that excess, over 1 dB high in 16 to 42 percent of missions.
- The coherence rules act on it as they act on the average. No event's density is raised more than 4 times.

Whichever is chosen, the step and the report give the dB between the two for each channel, over the band and at
the worst line, and how far each is over the damage-equivalent level as delivered, its margin included. That level is exact
for one control taken alone. No single matrix gives it for every combination of controls, which is why the sum
is a bound. The time factor on a whole matrix is as described in Aimé et al. (2024). A published
alternative, which this package does not implement, is as described in Proner and Mucchi (2026): sum the
events' multi-input damage spectra, take phase and coherence as the events' averages weighted by damage
potential, and adjust the PSDs until the test matches. It aims at equal damage; the sum here is
simpler and errs high.

**Averaged coherence.** The averaged matrix is the correct average of the records' powers and cross
terms. Where the records' phases differ it shows less coherence than a typical record, and a reference
made from it, by either method here, inherits that. The step and the report give the mean
resultant length of each pair's phase over the records: one where the phases are the same, near zero
where they cancel. It is read only where every record's coherence is above noise.

**When only levels exist.** Reference from Levels fills the cross terms in one of six ways. Suggest
says which and why, and never changes one you chose. No fill is chosen for you. The order here and in its answer is no ranking: which does best
depends on the case.

Where a low-level run is available, take the buzz test: the laboratory's own low-level coherence and phase.
Where none is, minimum drive is the fallback. Never complete the matrix with zero by default. This is this
project's reading of simulated results, not a tested procedure. How well either does depends on the drive
estimate, so the FRFs or the run used are recorded and printed beside the cross terms. The study is
Hertzforge Journal 2026-026.

Published work uses the names "independent drives" and "buzz test" in more than one way, some of it for one
method, so go by the descriptions here and not by the names. A survey of how specifications are derived from data
is in the Hertzforge Journal, 2026-025.

- **None**: levels only. With zero cross terms, a truncated inverse for the drive estimate and as many drives as
  controls, a cap on the condition number near 100 in place of 1,000 lowered stress error by 7 to 8 dB in
  simulation, and the levels met changed by under 1 dB. With twice as many controls as drives the gain was
  under 1 dB. This is not general advice to truncate at 100. In Predict Drive the tolerance is one over that
  cap: 0.01 is 100.
- **Independent drives**: reads the FRFs you name, measured or modeled. At each line it finds the uncorrelated
  drives that come nearest the specified levels, and takes the coherence and phase of the response to those
  drives. The standard's method.
  Where they cannot give the levels, the nearest drives' cross terms are kept and the levels stand
  exactly as given. Up to 3 dB off at the worst line that is a note. Above it a person has to accept them,
  since those drives could no longer give such cross terms. The 3 dB is this project's own size.
  The notes say how far each control is missed there, at its worst line and in rms over those lines. Choose no
  cross terms there to have none.
- **Minimum drive**: the response to the least total drive power that gives the levels, correlated drives
  allowed. This project's own form. With three channels or fewer it can be driven by one motion, so
  every pair is fully coherent. Its coherence and phase hold for those FRFs alone.
  Whether the levels can be given does not depend on the units of a drive. The coherence and phase do, since the
  drives' powers are added in their own units, so give drives of different kinds in comparable units.
- **Buzz test**: takes the coherence and phase of the laboratory's own low-level run, whatever the specified
  levels are, and the levels from the specification, as described in Schultz and
  Nelson (2022). Give the matrix measured in that run, or the FRFs, which stand for it with uncorrelated drives. They are taken as equal unless you give a density for
  each. The levels are met exactly. It is offered for its simplicity and its published use. With a laboratory
  mounting like the field's it did better than no cross terms in simulation on two model families, at every
  regularized or truncated drive estimate tried, by an amount that depended on the drive estimate. The gain
  shrinks as the mounting departs from the field's. In the same simulations minimum drive did better with a
  truncated inverse, an exploratory result.
  A measured run is an input in a role of its own, recorded as "laboratory low-level run, used for cross
  terms only" and shown in the report with its hash. Where it does not say whether it was measured or
  simulated, state its origin beside it, as Add Source does. It is not a source of the event and no count or
  statistic includes it. Simulated data or a model's prediction in it marks the reference.
- **Measured**: the coherence and phase of a matrix you name, such as one record's or the matrix derived from
  all of an event's records, under the levels given. It is for levels that were shaped, or that tones were lifted off, after a
  field measurement that had cross terms. A field record is not taken as a low-level run: name it here.
- **Constant coherence and phase**: one coherence and one phase you enter, for every pair at every line. Three
  channels or more may have no motion with them. The nearest matrix that has one is then taken, with the same
  levels, and the result says which coherence and phase that has.

**Tones and a floor at several controls, with the cross terms measured.** Lift Tones takes the tones off
each control's level and leaves a floor of levels alone. To keep the records' cross terms: lift the tones; derive a
reference matrix from the records' spectral matrices, on the same lines, for its coherence and phase; run Reference from Levels on
the floor with the cross terms Measured, naming that matrix; and lay the tones on what it makes with Add
Tones to Floor. Issue to MIMO Mixed Mode hands all of it over. At a tone's own lines the measured coherence is the tone's and
not the floor's, so look at those lines before issue.

Lines are not interpolated, so the run or the FRFs have to be on the lines of the levels. Where a control
does not respond in the low-level run its pairs have no cross terms, and the notes name the bands. It needs a
look when that is over 5 % of the lines, this project's own share.

**Raising a level.** Every level change is applied to the whole matrix, so ordinary coherence and phase
stay as they were, as the annex's Step 10 and its example describe. Step 8 read word for word would leave the
cross terms alone, which for 3 dB asked delivers 1.46 dB at the median stress point on one simulated model and
2.76 dB on another (simulated, linear, a regularized drive estimate, more controls than drives).

**Shorter time, several shakers.** With the average, compression is the annex's form: each channel is raised by
itself, and coherence and phase are kept. The damage-weighted sum raises each event's whole matrix by its own
time instead, before they are added. Damage-equivalent synthesis with compression for a multi-axis base input
has been published by Aimé, Banvillet, Khalij, Pagnacco, Chatelet and Dufour (2024) and by Proner and
Mucchi (2025). The workspace implements neither synthesis; the sum takes only its time factor from the first.

**This project's own proposal.** Rebuild Matrix at a Limit takes a statistical limit of the levels and
puts the averaged coherence and phase back (Hertzforge Journal 2026-027). It is not standard practice, and its title says so. It
claims nothing about how coherence and phase vary between records. The coverage it states, 95/50 or another,
holds at each control and each linear combination of them, one at a time. It is not a statement about whole
flights. The rebuild is exact when records differ by an overall level, and can fall short where the pattern
between controls changes from flight to flight. The count is of records, and records of one unit are not
independent. Where every source names the unit it was measured on, an article or a vehicle, the step counts the
units too, and fewer units than records needs a look. Where one does not, the step says that units are not known.

**Table coordinates.** Reference in Table Coordinates fits the motion of a rigid part to its sensors and
writes the reference in X, Y, Z and the three rotations. Each motion is one of:

- **Specified**: in the reference, and controlled.
- **Limited**: not in the reference. It has a ceiling, which goes to a side file beside the reference
  folder. MIMO Random reads that file, and holds the motion under its ceiling where the setup asks for it, under
  **Limits on Combinations of Controls**. It is off until switched on there.
- **Free**: neither. It is reported and not held.

The level of each specified motion, a rotation or a translation, is from the data, one you enter, or zero. A level
entered keeps the coherence and phase of the data, and no margin, time or cap is applied to it. The
step records which of the three it was, and who chose.

A motion entered as zero is not controlled. No controller can hold a level of zero, which has no decibels. The
reference folder leaves the motion out of the reference and of its response transformation, and its side file marks the
motion free and names it as entered at zero. Nothing holds it down in the test, so it moves as the fixture and the
shakers make it. The result, What Will Be Issued, the sheet and the written folder all say so. To control it near
nothing, enter a small level. To hold it under a level, mark it limited and give it a ceiling.

With no reference point typed, the motions are those of the centroid of the control points, and the preview gives its coordinates.

A specification in all six motions does not give back everything one in three translations loses. It adds the
rotations and holds only rigid motion. Of the component stress lost by replacing the field's boundary with three
rigid translations, about 4.4 to 5.3 dB was motion that is not rigid, which no table specification carries, and
about 1.5 dB was the rotations (simulated, on one box model). On one frame, also simulated, the rotations
explained nearly all of the loss. Which of the two a structure is like has to be found for that structure. Where it
is the motion that is not rigid, control at the interface points or on the component.

The preview opens with the **rigid misfit at the gauges**: the most any gauge departs from the rigid motion fitted to
them all, as a share of the gauges' mean PSD. It is given in times the limit, with the bands over it. Over
the limit, a table specification cannot represent the points, so specify at the control points or limit the band.
**Rigid share asked for** sets the limit: 0.9 allows a misfit of 10 %.

A misfit within the limit says that the gauges fit a rigid motion, and no more. A small misfit at the gauges does not
show the motion is right where there is no gauge. In simulation, gauges close together have passed on a part that bent
beyond them. The answer, the finding, the sheet and the report all say so. No band is suggested in which a rigid map
can be used.

| Finding | What clears it |
|---|---|
| Part not rigid | A look: the reference is made all the same, and the sheet says that the gauges are taken as one rigid part, by how much they are not and where that is worst. Limit the band, leave a gauge out, specify at the gauges, or issue it as it is. The share asked for is 0.9, this project's own |
| Rigid fit nothing checks, Gauge nothing checks | Add gauges, or accept it. Six sensors fit six motions exactly, so nothing is left to check them with |
| Motions poorly resolved, Motions not resolved | Leave them free or add gauges. The condition number allowed is 25, this project's own. A reference point far from the gauges is found too, where it raises their noise in a translation over 16 times, also this project's own: take a nearer point, or spread the gauges |
| Limited motion held only if asked, Limited motions the controller will refuse | Leave the motion free, add gauges, or accept that the ceiling is held only where the setup asks for it |
| Transformation only the random module reads | Run it in MIMO Random, or specify at the gauges |

**From field gauges to lab controls.** The points gauged in the field are often not the points the lab
can control. Map Field to Control Points carries the matrix through mode shapes, band by band, with the
modes each band needs. The result is a model's prediction and is marked so.

Name the event's other matrices under the first and all are mapped alike in one step, or none is. The
result begins with how far up each one is used and why it stops there. Suggest chooses control points
from the nodes you name, or from every node with shapes in three directions; more than 4,000 have to be
named. Where a geometry in the project places the chosen nodes, the result gives each one's coordinates,
the element group it is on and the nearest named coordinate system, and draws them.

**Map first, then derive.** Map Field to Control Points is offered at Reduce for this reason. Map each
measured matrix, then give the mapped ones to Derive Reference Matrix. Simulated, on the demonstration
model with 8 gauges and 4 controls, against the reference derived from the true motion at the controls:

| Band | Map, then Derive: Worst Channel / Mean [dB] | Derive, then Map: Worst Channel / Mean [dB] | Left-Out Check of the Derived Reference [dB] |
|---|---|---|---|
| 100 to 230 Hz | 0.13 / 0.11 | 1.91 / 0.48 | 10.33, fails |
| 230 to 400 Hz | 0.40 / 0.17 | 2.43 / 0.54 | 6.88, fails |
| 400 to 540 Hz | 0.59 / 0.21 | 2.14 / 0.78 | 9.99, fails |
| 540 to 800 Hz | 3.73 / 1.33 | 3.70 / 1.21 | 5.56, fails |

In the top band the measured matrices fail the check too, so neither order is to be used there. The cause
is the pairs set to zero: after that the matrix is no longer a motion the mode shapes can make. Changing
levels alone did not fail the check up to 540 Hz.

**Mode shapes from a test.** A shape set fitted to a test has no rigid-body modes. A structure that was free or
softly held in the field moves as a rigid body as well, so a mapping through such a set alone can fail in every band.
Generate Rigid Body Modes from the geometry, mass-normalized where the test's set has units; use Project onto Basis
DOFs to put them at the set's DOFs; and Merge into One with the set. How the rigid shapes are scaled does not change the
mapping.

Every time, each gauge point is left out in turn and predicted from the others. The model is used up to
the first band where any gauge fails.

| Finding | What clears it |
|---|---|
| Model fails its check, Model not checked | The model stops there. Add gauges, or give a zone level for the lines above |
| Gauge errors grow at a target | Nothing blocks. An error at the gauges is large at that target, and the check cannot see it. Add gauges, or use fewer modes |
| Gauge errors not judged at a target | Nothing blocks. The control is not the kind of motion the gauges are, a rotation among translations, so how much a gauge's error grows there is not judged. An error there can be large and unseen |
| Model checked in part | Stops there too, unless a person accepts the band by name |
| Reference derived before its mapping | A look: map the measured matrices and derive again |
| Rests on a mapping | A note, said once for a derivation with its mapped records counted. It names the routes, and calls the result a model's prediction only where a route is by a model's shapes or a model's FRFs |
| Averages inherited through a mapping | A note. The mapped matrix takes the least count among the field's records. It stands for the field's scatter and not for the mapping's error |

**What the leave-one-out check can and cannot tell.** It was measured on this project's simulated box and
component, with exact shapes and no noise, over 59 triaxial candidate points, 901 lines from 100 to
1,900 Hz and six bands of 14 modes each. Points were left out whole.

| Layout | Left-out error | True error | Rank correlation across six bands |
|---|---|---|---|
| Eight points, by Effective Independence (EI) | 0.09 to 3.73 dB | 0.03 to 3.30 dB | 0.94 |
| Eight points, random, median | 0.12 to 5.30 dB | 0.06 to 3.04 dB | 0.94 (0.49 to 1.00), pooled 0.69 |
| Six points, by Effective Independence (EI) | | | 0.26 |
| Six points, random, median | | | 0.83 |

The study of field gauges that are not the controls is Hertzforge Journal 2026-029. The check is strict by design, and a band can fail on one gauge that barely moves there. The result names
the worst gauge in every band and how far it missed.

It cannot see modes the gauges barely tell apart, or one the gauges barely see, though they may show at the
targets. So the step and the report always give the gain: how many times larger an error at the gauges is at
each target. It does not depend on how the modes are scaled. It needs a look when the gain times **Error of a
gauge** is over the error allowed: over 8.2 at 3 dB and 2.4 at 1 dB, for the default of 5 percent. That default
is this project's own. It takes the gauges' errors as unrelated and the target as moving about as much as the
gauges. The condition number is given too, but it changes with the scaling of the modes and settles nothing.

Three cautions belong with that table:

1. The check does not rank layouts within a band (rank correlation -0.34 to 0.35).
2. It is not a bound: true error exceeded left-out error in 23 percent of 120 random layout-bands.
3. False passes at 3 dB with eight random points: rms rule 5 of 60 by point, 16 of 82 by channel;
   every-gauge rule 0 of 35.

So it says from which band up one layout stops being trustworthy. It does not say which of two layouts
is better, or how large the error at a control point is. The every-gauge rule is the default, and it can
stop early: with the eight EI points it stops at 540 Hz, where the true rms error up to 800 Hz is
2.02 dB.

**What Check Feasibility does not check.** It holds peaks of acceleration, velocity, travel and force to the
limits typed. The drive in volts takes an FRF measured on the test article; without one the verdict says the
drive was not checked, and the test's own identification says the volts at its review. For a shock spectrum it
says too that it did not check whether an SRS test's pulses can reach the spectrum, which the SRS setup says
when it takes the seed.

**The station's limits.** Check Feasibility and Preview Lab Test take a peak drive limit for every shaker,
and **Limits by shaker**, one shaker to a line by its drive, each number with its unit:

```
24X+: drive 50 N, stroke 25 mm, velocity 1.5 m/s, force 500 N, moving mass 20 kg
48Z+: drive 80 N, table 101Z+
```

A shaker without a line of its own takes the common limits. Check Feasibility reads a shaker's motion at the
acceleration of its own drive, or at the channel that "table" names. Where the FRF holds neither, the drive
limit is still checked, and the limits that could not be are named with the reason. Drives over their limit
are said first. With Duration at 0, the peaks are read over the time on test the reference was derived for,
or how long its event lasts, or 60 s where neither is known (this project's own choice); the result says which.

**Before the lab.** Preview Lab Test solves for the drives four ways and predicts every gauge,
controlled or not. It says first which methods ask more than a shaker's drive limit, and, with or without a
limit, which ask over 10 times the drive of the least (this project's own number). Compare the methods at the gauges that are not controlled, and compare their drives:
a method that matches every control can do it with drives no shaker has. The Tikhonov weight of 0.001 is
this project's own.

![Simulated: Derive Reference Matrix at Combine, previewed, with what it gives and the levels of three channels](screenshots/specify-several-shakers.png)

### From System Gauges to a Component

The gauges of a system are seldom on the interface of the component a test is written for. A map to a
component says how its motions are reached from the gauges that were measured. It is made once, in Sources,
and applied to every measured matrix, in Reduce, before a reference is derived.

1. Declare Component and Declare Region say what the test is for and which gauges are read.
2. Make Map to Component shows the routes there are for these gauges: whether each can run, what it
   reaches, the band it holds over and what is known of its error, and the split of the span it suggests,
   with the reason for each part. With no band typed it shows only that.
3. Type `suggested` to use the whole split, or a route for each band, one to a line, and make the map.
   `rigid` alone is every line.
4. Map to Component takes each measured matrix, or time history, through the map. Derive for a Component does it for every
   record of an environment at once: see [A Component's Own Environment](#a-components-own-environment).

Three things a component's test often needs are not of the map, and are where they are for any specification. A
workmanship or minimum level is Apply Workmanship Floor, in [Shape](#shape), and its order with the margin is in
[Margin and Duration](#margin-and-duration). Variability from record to record is in the statistic of
[Combine](#combine), with a stated deviation where the records are too few to give one. Several places on the interface
as one zone is a way to take an axis, in [One Axis at a Time](#one-axis-at-a-time).

| Route | Typed As | What It Is |
|---|---|---|
| Direct | `20-60: direct` | The target is one of the gauges. Its own rows, with nothing to check |
| Rigid body | `20-60: rigid` | The gauges and the interface are taken to move as one rigid body. All six motions take three gauge locations not in a line; fewer resolve fewer, and the map says which |
| Modal | `60-500: modal` | The gauges are fitted with the structure's mode shapes, and the fit is read at the component. The shapes are a model's or a test's, and the modes of a band follow the rule chosen |
| Measured map | `60-2000: measured` | The FRFs of a system-level lab test, from its drives to the gauges and to the component, give the motion at the component that goes with the motion at the gauges, a matrix at each line |
| Measured map, from responses | `60-2000: measured` | The same, where no drive signal was kept: name the lab test's matrix in place of FRFs, and the map is estimated from what it measured at both |
| Model's FRFs | `60-2000: predicted` | The same calculation on a model's FRFs, those of an article model among them. It is a model's prediction, and is marked so |
| Lab's gauges | `60-2000: lab` | What a lab test measured at the component, taken as it is, at the level of each field record |
| Nearest gauge | `500-2000: nearest` | Each target takes the nearest gauge that senses its direction, as it is. The map names the gauge and how far away it is |
| Zone's level | `500-2000: zone` | Each target takes the highest level of the region's gauges in its direction, with no coherence between targets. A rotation takes its level from the rigid body fitted to the gauges |
| Stated | `60-2000: stated 0.01 g^2/Hz` | A level a person chose, or a factor on a gauge's density, `stated 2 x 12Z+` (2 is 3 dB). It has no cross terms, and needs its basis in words |

A stated level is of translations; add one for the rotations with *and*, such as
`stated 0.01 g^2/Hz and 0.5 (rad/s^2)^2/Hz`. An agent may make a map, and may not state a level in it.

The map gives the interface's motions about the component's reference point, or the component's points that
are nodes of a geometry. A target that some band does not reach is left out of the whole map, and the map
says why, so that a matrix is whole at every line.

**The split suggested** is the rigid body as far up as it is suggested, then mode shapes an octave at a time,
and above them the nearest gauge as it is, or the zone's level where no gauge can stand for a target. Mode shapes
stop at the last mode, where a fit does not resolve, where they lose a target, and, with a matrix of the event
to check them with, where leaving a gauge out does not pass. FRFs, where they are named, go on from there by the share of the
field they carry. No part of the span is left empty. An edge between two routes has three figures and is never past
what supports the band under it, and the last band ends where the field records named, or the matrix checked with, do. `suggested` on a
line of its own, beside bands typed, fills only what they leave. A band typed is never changed, and the map
records which bands were suggested and why. A map split by a check records that check, so it is no longer an
independent one.

**The nearest gauge and the zone's level** say nothing of how the structure carries the motion from the gauges
to the component, so their error is not known. The mark says *reached by the nearest gauge* or *reached by the
zone's level*, and Map to Component adds a note. Neither needs a basis, and an agent may use them.

**How far up the rigid body holds** follows the first elastic mode of the structure. It is suggested up to
0.50 of that mode where it is from a test's shapes or typed by a person, and 0.31 where it comes from a model
nobody has checked, or from shapes that do not say whose they are. Both are from studies in simulation of two families of structures, and are this project's own. There, four spread
triaxial gauges gave the interface within 3 dB on average up to 0.50. Nothing is refused past the band suggested: the
map and the answer say how far past it is. Where the mode is not known, the map says the band is not judged.

**A modal band** is the matrix Map Field to Control Points uses for the same shapes, gauges, band and modes.
It needs both ends of its band, since the modes are chosen by them. The map holds the modes fitted, how many
gauges they were fitted to, the condition of the fit, and how much an error at the gauges is raised at each
target. Fewer modes than gauges are needed, by at least one point's gauges, so that a point can be left out
and still be predicted. A band short of that is made all the same, and the map says what it is stretched by.
Where the gauges give no one answer, the band takes a Tikhonov weight or fewer modes.

Name a matrix of the event to check it with: each point of gauges is left out in turn, and the map holds how
each band came out. Without one, the map says it was not checked that way. A band that fails is made and
marked, and not refused. A band that passes was checked at the gauges, which does not bound the error at a
point that carries none; Check Map Against the Lab Test does that where the lab test has gauges there.

The interface's motions come from the interface points the shapes have, with a rigid body fitted to those
points. Two such points, or points in a line, give fewer motions, and the map says which.

**Shapes from a test** have to have values at the component's points: gauge those points in the test, or carry
the shapes to them through a model with Expand to Model DOFs, which needs the length unit declared on both
geometries. A set with no rigid-body modes gives a poor result on a structure that was free or softly held.
Generate Rigid Body Modes, Project onto Basis DOFs and Merge into One add them. The mark says whose shapes
were used, by what the set says of itself; where it does not say, choose it on the form.

**A band by FRFs** takes the FRFs from one set of forces to the gauges and to the component. At each line the
motion at the component is the FRFs to it times an inverse of the FRFs to the gauges, so whatever forces made
the field, at those locations, the levels and the cross terms come out right. Motion made by a force somewhere else does
not. It takes at least as many gauges as forces, FRFs from every force to each point, and gauges that tell
the forces apart. A band short of that is made where a number can be given, and says what it is stretched by.

- *Whose FRFs.* The mark says *carried through a measured map* or *carried through a model's FRFs*, by what the
  FRFs say of themselves and not by what was typed. FRFs estimated from the time histories of a run are that
  run's, and the mark adds *(from simulated data)* where the run was simulated. Where nothing says whose they are, the
  band is as it was typed.
- *From responses alone.* With no FRFs named, the map is what goes with the gauges' motion in the lab test's own matrix.
  Noise on the reference gauges makes it low: by 3.5 dB for one gauge with noise of half its level, and by 0.27 dB in the median for 24 of them on a simulated bar. It
  holds only for the forces that run applied. FRFs from the drives have neither fault, so name them where they are there.
- *A direction the gauges hardly see* is dropped, or held down by a Tikhonov weight. Left to the package, a
  direction under 0.01 of the line's largest is dropped where the same number go at every line. Where that number changes from line to
  line, each is held down by a weight of 0.0001 of the line's largest squared, since dropping would make the map jump. Both numbers
  are this project's own. The map holds which was done and why, with the condition and the rank by band.
- *Lines.* The map holds a matrix at each line of the FRFs. A record on other lines is read between them, the real
  and the imaginary parts each along a straight line, and never past them: a band next to it goes on from there, unless
  it is a stated one, and otherwise those lines are left out and named.

**The share of the field a map by FRFs carries** is how much of a field matrix's motion at the gauges its forces
can make there, by power, an octave at a time. Name field matrices under **Field matrices to hold a band by FRFs
against** to see it before the map is made; Map to Component and Derive for a Component give it for every record. It is
judged only where there are more gauges than independent forces, and the answer says where it is not.

| Share | What Is Said | What Is Suggested |
|---|---|---|
| 0.9 or more | Most of the motion is carried | The map |
| 0.6 to 0.9 | The map is incomplete | The map and the nearest gauge are both shown, and neither is preferred. `suggested` takes the nearest gauge or the zone's level |
| Under 0.6 | The map is incomplete, and such a map was mostly wrong in simulation | The nearest gauge, or the zone's level. The map can still be typed |

Both limits are this project's own, from its simulated study. There, under a share of 0.6 the map was more
than 3 dB wrong at the interface in about nine bands in ten. At 0.9 or more it beat a gauge used directly by 3 dB or
more over the whole band, though not in every band. **A high share does not show that the map is right:** a force the
map does not know makes motion inside its directions too. On a simulated bar a map from six drives carried 0.97 of a field
forced somewhere else, and was 27 dB off at a line.

**The lab's gauges taken directly** use the matrix a lab test measured at the component as the component's environment.
For each field record it is multiplied by one number at each line: the power of the record over that of the lab test, each
summed over the gauges both have. One number for the whole matrix keeps it a motion that can exist, and keeps the part of the component's motion that the
reference gauges do not explain, which an FRF map drops. The mark says *lab gauges standing in*. What it rests on goes with it:

- It is one unit and one test. Its coherence and phase are the lab test's for every record, and nothing checks it at the component.
- Every record shares the one lab matrix, so the scatter at the component is only that of the level at the shared
  gauges, and a limit taken over the records understates it. The lab test is not a field record, and no count includes it.
- How far each record is from the lab test at the shared gauges is shown an octave at a time: in level, and then in level,
  coherence and phase with that level taken out. They are said to match within 3 dB, 0.2 in coherence and 30 degrees, where the two
  were within 6 dB to begin with. These limits are this project's own and decide only what is said. Past one of them, or with one gauge to
  compare, it is a known difference for the sheet.

It is listed among the routes and never suggested.

Lines in no band of the map are left out, and the answer says which. What a rigid body, mode shapes, FRFs, the lab's gauges or a stated level
reached is a prediction and not a measurement: its mark names the route of each band, and it goes with every
reference made from it. A small misfit at the gauges does not show that the interface is right.

**Comparing routes.** Where nothing was measured at the component, Compare Routes takes one matrix through every
route that can run: a gauge that is there, the rigid body, the nearest gauge as it is, each set of mode
shapes named, FRFs or a lab test's responses, and the lab's gauges. It gives the difference in level between each two by band, as an rms over the lines at each target
both reach, and names the largest. Two routes that rest on different things, such as a rigid body and a model's
shapes, and agree within the difference allowed are evidence for both. Two that read the same gauges are not, nor are two that
come from a lab test, such as a measured map and a test's shapes: the lab tests named are taken to be one, with one unit and one
mounting. A model's FRFs and the shapes they were computed from are one thing too. Two
that disagree get a look that names them and the band: at least one is off there, and the comparison does not say
which. The difference allowed is 3 dB by default, this project's own. It makes no map and changes nothing.

**Checking a map against a lab test.** Where a lab test gauged both the reference points and the component, Check
Map Against the Lab Test applies the map to that test's own matrix and compares. It opens with a verdict in
words, and gives the error in level, coherence and phase for each band, an octave at a time, and for each
check point, with the worst named. Check points are channels of the lab's matrix that are targets of the map
and are not read by it. For a map of the interface's motions they are the motions of the rigid body fitted to
the interface points measured. The error allowed is 3 dB by default, this project's own.

What the check rests on is said beside it:

| The Map | What a Good Check Shows |
|---|---|
| Rigid, or a model's shapes | The check points are points the map never saw |
| A test's shapes, fitted to one run and checked on another | Evidence. Name the first under **Run the map was fitted on**; a map made from a run says so itself |
| Measured, or the lab's gauges, made from one run and checked on another | Noise, conditioning and linearity. With the same force locations in both it does not show that the map holds for forces the lab test never applied |
| Any of these, or a leave-one-out check, from the run it is checked with | Little: it is a check on the map's own data. Fitting on part of a run and checking on the rest needs its time history, and is not built |
| A matrix that was used to choose the map's routes | Not independent: it is marked *chosen on this check* |

Where the project holds two runs with the gauges and the component, Make Map to Component suggests making a measured map
from the one whose motion has the more independent directions, as drives that are not correlated give, and checking it on the
other: a map learns only the directions its run excites. A map checked on its own run is told of any other run there is.

Name the field records of the event to see the lab test's level against each at the reference gauges. A lab
test more than 6 dB from the field (this project's own number) is said to be another condition.

For a rigid band the check gives how well the gauges fit a rigid body, and that says nothing of the interface.
Where the map or the form names mode shapes, it also gives how far the interface leaves the gauges' rigid
motion by those shapes. Check Rigid Motion reads a time history, so it is run on the record itself.

The map holds each check, so its hash changes, and a step done with it before says so. What a map rests on goes into the
step of Map to Component, and nothing in this table blocks:

**A time history** goes through the same map, for a shock, a sine or a replication, which need the waveform.
Name histories in place of matrices, all of one kind in a step:

- *Which bands.* A direct, rigid, modal, measured or predicted band is a ratio of motions, and a waveform goes
  through it. The nearest gauge, a zone's level, the lab's gauges and a stated level give a level and no
  waveform, so the mapped history stops at the first of them above the bands it goes through. It is issued
  up to there, and *Mapped history stops below the band asked* says where, for the sheet too. The band asked is
  what the record is good to, the sample rate over 2.56. Bands under the first that gives a waveform are left
  out in the same way, and *Mapped history starts above a band that is a level* names them. It stops at a gap in
  the map too, and says where the map gives a waveform again.
- *How.* A map that is one constant matrix over every line, such as `rigid` alone, is applied to each sample
  and is exact. Any other is applied line by line to each unbroken run. The run's ends are tapered over up to
  0.05 of it, shortened to stay clear of a marked event and of the largest sample. Bands that meet are blended
  over a twelfth of an octave, and the motion falls to nothing over a twelfth of an octave inside each end of
  the mapped band. These numbers are this project's own.
- *Phase.* A map is a ratio of two responses and no filter that has to be causal. It is applied with its own
  phase and no delay added, so a mapped sample can rest on samples after it.
- *Gaps.* No motion is mapped across a gap or a masked stretch, on any gauge the map reads. It stays a gap.
- *What goes with it.* Its unit, its marked shocks, how it was reached, and the lines it holds.

The answer holds a check of the arithmetic: the spectrum of the mapped history beside the record's own matrix through
the same map, by octave, in dB. It does not say that the map is right.

A mapped history is read by the operations any history is: Shock Limit, Track Sine Sweep, and Replication
Reference, whose result is the reference of one shaker, or of several with a control in each column. A spectrum they
make can have lines outside the band that was mapped, as a shock response at 10 Hz of a history mapped from
150 Hz. *Lines outside the mapped band* names them on the step, and the level there is not that of the event.
Two looks are of shocks. *Map made at another level than the shock* is raised for a shock through a band whose map
is of a model or of a run, since joints slip and close at a shock's level. A direct or rigid band raises none.
*Pyroshock taken through a map* is raised where Screen Data was told that the record is a pyroshock, or where a
Shock step reads it with **Pyroshock** set.

**Tones** go through the map by Map Tones to Component. Lift Tones at the gauges first, with every gauge of the
region named so that each has its own level and phase, and name the sine specification it makes:

- *At its frequency.* The amplitude and the phase at each gauge go through the map there. A tone that drifts is
  taken along its range, at points no further apart than the width.
- *Over a width.* A map by FRFs is noisy at a single line, so it is averaged over 2% of the frequency about the
  tone, half on each side, and never past its lines. The width is on the form and is this project's own. The table shows how far
  each line in that width is from the value used. A wide spread says that the map changes under the tone, or is
  noise. A route that is one matrix has no spread.
- *Off the axes.* A tone moves a point along an ellipse. The table gives its largest amplitude in any direction,
  and that direction, beside the amplitudes along X, Y and Z. Equal tones in phase on three axes are 4.8 dB
  over each of them. *Tone strongest off the test axes* is a look over 1 dB, this project's own.
- *What it rests on.* A phase that was assumed at the gauges, or one level written at all of them, is said, since
  the result rests on both. Rotations are in the table, and the specification holds accelerations alone.

Add Tones to Floor lays the result on a floor derived at the component, and Sine Limit reads one tone. A sweep that is
one long record is better mapped as a time history, and tracked at the component.

| Finding | What It Says | What Clears It |
|---|---|---|
| Mapped history stops below the band asked | A look: the highest line mapped, and which route is above it | Another route in that band, or use it as it is |
| Mapped history starts above a band that is a level | A look: the lowest line mapped, and which routes are under it | Another route in that band, or use it as it is |
| Lines outside the mapped band | A note: the lines of a spectrum of a mapped history that are outside the band it holds | Nothing |
| Map made at another level than the shock | A look: which bands went through a map of a run or a model | Another route in that band, or use it as it is |
| Pyroshock taken through a map | A look: near its source a pyroshock is a stress wave, far above the first modes | More gauges, at the component, or use it as it is |
| Tone strongest off the test axes | A look: the tone, its direction and how far over the largest axis it is | Nothing. Use it as it is, or test on several axes at once |
| Tone not taken to the component | A look: the tone, or the part of its range, where the route gives a level alone, or where the map has no band. It says which | Another route in that band, or a band there |
| Map misses the lab test | A look: the bands, the worst point and how far off | Another route in that band, more gauges, or use it as it is |
| Map checked on its own data, Map chosen on its check | A look: the check is not independent | Check it with another run |
| Two routes disagree | A look, in Compare Routes only: the two routes and their bands | Another route in that band, or use it as it is |
| Rigid body used past the band suggested | A look, with how far up it is used | Another route in that band |
| Rigid body used with no elastic mode known | A note: no first elastic mode was given, and no lab test checked the band at the component, so how far up a rigid body holds was not judged | The first elastic mode in Make Map to Component, or a check with a lab test |
| Rigid body reaches past what was studied | A note: the interface is over 0.23 times the gauges' spread away | More gauges |
| Band with no route | A look: no route of the map was given a band between two others. The level there is drawn between the bands beside it and is not measured, and the map's table has a row for it | A route for that band |
| Band cut to what the data holds | A note: a band was asked past what its data holds, such as FRFs that end below it. The map gives nothing in the rest of it, and the note says both bands | Data over the whole band, or another route in the rest |
| Rests on the level of gauges elsewhere | A note: a band rests on the nearest gauge or the zone's level. Where several points take one gauge it names them, as the coherence of 1 between them is from the map | Another route in that band |
| Rests on a map through FRFs | A note: whose FRFs, from how many forces, and what they hold for | A check with another run |
| Map through FRFs is stretched | A look: fewer gauges than forces, or gauges that do not tell the forces apart | More gauges, or another route |
| Lab gauges stand in for the field | A look: one unit, one test, and nothing checks it at the component | Another route in that band, or use it as it is |
| Scatter is of the level alone | A note: a limit over the records understates the scatter | Nothing |
| Field record and lab test at the shared gauges | A look: how far the two are apart, and whether that is a known difference | Another route in that band, or use it as it is |
| Map estimated from responses alone | A look: noise on the gauges makes it low, and it holds for the forces of that run | FRFs from the drives, or another run to check it with |
| Field motion the map does not carry | A look: the share of a record that is under 0.9, by band | Another route in that band, or use it as it is |
| Share of the field the map carries | A note: a share of 0.9 or more, and what it does not show | Nothing |
| Share of the field is not judged | A note: no more gauges than forces | More gauges |
| Modal band did not pass a check | A look: not checked by leaving a gauge out, or not passed | More gauges, or another route |
| Expansion error not allowed for | A look: the measured error of the map is over what its check allows and no allowance was added, or the allowance is smaller. It says both numbers | An allowance with its basis, another route in that band, or use it as it is |
| Component differs between the map and the data | A look: what stood in the component's place for the lab test, the shapes or the FRFs of the map, and in a field record. Where either is not stated it says so, and never that they are the same | State it for each data set, another route in that band, or use it as it is |
| Component loads its mount | A look: a record was taken with nothing in the component's place, or with a mass simulator that is not known to be within 10 % of its mass (this project's own size) | State it for each data set, or use it as it is |
| Map made at another level than the data | A look: the lab test that checked the map was more than 6 dB from the field record at the gauges they share, this project's own size | A check with another run, or use it as it is |
| Outside the band the lab test covered | A look: the bands where the map is used past its lab test, or more than a tenth past the first and last mode of a test's shapes (this project's own size) | Another route in that band, or use it as it is |
| Map not checked at the component | A look: no lab test checked the map at a point of the component in the band it is used in | A check with a lab test, or use it as it is |
| Coherence set by the map, not the data | A look, on a reference made from mapped matrices: it has more controls than the map has independent motions in a band. A rigid band gives six at most, a modal band its modes, a band by FRFs its forces, the nearest gauge as many as there are gauges taken | Fewer controls, the levels with no cross terms, or use it as it is |

What was in the component's place is stated for each source of an event, with the mass of a simulator where
it is known. Two that are stated and differ are a known difference, which the finding's sentence for the
specification sheet begins with. None of these stops the work.

**The load of the component.** A mount with nothing on it moves more at the component's resonances than it
does with the component there. Correct Mass Loading, in Reduce, divides a record's spectrum line by line by
|1 + W1/W2|², where W1 is the component's apparent weight at its mount and W2 the structure's
(NASA-HDBK-7005, equation 6.20). Give each as FRFs with one drive point along the axis, a force per
acceleration or an acceleration per force, from a model of each. Two equal masses lower the spectrum to a
quarter, 6.0 dB. Where the two are out of phase it can raise the level.

It is only of a record stated as taken with nothing in place, and only of its own spectrum along one axis,
before any limit. A limit, an envelope over points and a maximax spectrum are refused, since they have filled
the notches this is about. Data taken with a mass simulator is not corrected: its own load would have to be
taken out first. There the finding above states the difference, and the work goes on. A line the two do not
cover stays as measured, and the step counts them. The result is a new object beside the record, marked a
model's prediction, and the note *Corrected for a load by a model* carries the sentence for the sheet, with the band corrected and the lines that were left as measured.

### A Component's Own Environment

Derive for a Component, in Sources, takes the environment of a system and a map to a component, and makes
the component's own environment in the same project. **Map first, then derive:** each record is mapped, and
the statistics are taken at the component. A limit taken at the gauges first and then carried through a map
is another number, since an envelope has no phase between its gauges.

Without Make It it shows a table of what it would do and changes nothing. With it:

- The component's environment says what it rests on, and holds the component and the map by content.
- Its events have the names, kinds, durations and counts of the system's, each linked to its original.
- Each field record is mapped as its event's kind needs it: its matrix for random; its time history for a shock,
  a sine or a replication, or its matrix where it has no history; and both for random with tones, whose floor
  is a density and whose tones are read against time.
- Each record that has these with the map's gauges is mapped, by one step of Map to Component in a
  derivation of its event, and is a source of that event. It carries the weight, the adder and the unit the
  system's event gives the record, and says which route reached it.
- What cannot be mapped is listed with what to do, and the rest go ahead:

| Listed | What to Do |
|---|---|
| A time history of a random event, with no matrix yet | Compute its cross spectra at Reduce, in a derivation of the system's event |
| A matrix without a gauge the map reads | Compute it with every gauge of the region, or make a map from the gauges it has |
| A lab test, a model's result or a table | Nothing: only field records are mapped. A lab test checks a map |

An event with nothing to map is made with no source. Only an environment with no record that can be mapped is
refused. A mapped source is held in the class of a model's prediction, since no gauge measured it there, unless
every band is direct. It is tagged MAPPED, not MODEL, with its routes beside it, and the sheet counts it as a
mapped record: a band of it can come through a measured map, or from a gauge as it is, with no model at all.

**When something behind it changes.** A record measured again, a new record, another map, or a changed
event, region or component shows as one finding in the component's derivation, *What the records are
mapped from is not as it was*. It is a look, it can be accepted, and what was mapped before can still be
used: a specification issued so says on its sheet what had changed. FRFs or a lab matrix behind the map whose own
recording changed, and that were not computed again, are named there too, and are computed again first. The
finding's link opens Derive for a Component, which brings everything up to date:

- New events and records are added, and what rests on something changed is mapped again in its place.
- The later steps of the component's derivations are run again with the values they had.
- What a person did there stays, and is said: an event or a weight changed there, a source taken out, a
  product changed by hand, and what an issued revision was made from.

An agent may run it. It does not bring later steps up to date for an agent, since that is a person's.
**What the specification is written at.** The operations that combine and derive are the ones any
environment has:

| Written At | How |
|---|---|
| The interface's motions | Reference in Table Coordinates, each motion specified, limited or free. A map that gives the interface's motions is taken as it is, rotations with them, about the map's own reference point: leave the geometry and the reference point blank. Three motions or one can be given, and the others are free. A map that gives interface points goes through the rigid fit, which says how much of their motion is rigid |
| One axis at a time | Derive Single-Axis Specifications, then the Random stages on each axis. See [One Axis at a Time](#one-axis-at-a-time) |
| Points on the component, as controls | Derive Reference Matrix, or Rebuild Matrix at a Limit, on the records at the response points |
| Points whose response is held or watched | Response Limits. A ceiling and a watched level are the same limit of the records, held differently |

Derive Reference Matrix reads translations alone. Given an interface's motions it says so, and that
Reference in Table Coordinates takes the rotations.

Response Limits makes an object of its own, with an autospectrum for each point, and its step is part of the
derivation that is issued. It says whose data the levels are of, and counts one record once, as every limit
does. The specification's sheet has a row for them, with the rms at each point. No test module holds a ceiling yet, so it is reported after the run: name the object as the profile of a
limit channel in the report's test requirement.

What is open on a record in the system's derivation shows in the component's as it does in any derivation
that reads another's product. Two things do not come up with it. That a step there is out of date is told of
what was mapped from it. An uncertainty or a weight no step applied goes with the source, and is asked for
where it is spent.

### One Axis at a Time

Derive Single-Axis Specifications, in Combine, takes a component's environment and makes a test along X, Y
or Z of the interface from its mapped records. Each axis gets **an environment of its own**, named for it
(*Box in Life along X*), that rests on the component's. Its events have the durations and counts of the
component's events, and each record is one spectrum there. The Random stages then work on it as on any field
spectrum: Combine Sources, Shape Profile, Add Margin, Set Test Duration and the response check. The answer
names the axes that go together. Without Make Them it shows everything below and changes nothing. For each
record it runs Take One Axis, a step in Reduce that takes one axis from one matrix, time history or set of
tones and can be run by hand. A shock, a replication and the tones of an event go the same way, as motions
and not as spectra: see *Time histories and tones* below.

**The way an axis is taken.** The interface moves in six ways, and a single-axis test has one line. There is
no single right way to go from one to the other, so it is a choice:

| Way | Keeps | Gives Up | Control That Matches | In the Simulated Study |
|---|---|---|---|---|
| Translation of the reference point | The motion of the interface as a whole | What the rotations do at the points | One point, at the reference point | Under-tested by about 6.0 dB on the box family and 3.6 dB on the frame family |
| Envelope over the interface points (the default) | The highest point at every frequency | That no one point has every peak | Maximum of the interface points | Came nearest on the box family, and over-tested by about 6.5 dB on the frame family |
| Average over the interface points | The mean power of the points | The points that move more than it | Average of the interface points | Came nearer than the envelope on the frame family, as the reference point did |
| Statistical limit over the interface points as one zone | The scatter from point to point | Which point was which | Average of the interface points | Not tried |
| Matched to the component's response | The response the component had in service | The motion of the interface itself | The interface, with the response watched | Over-tested by about 11 dB on the frame family, and was not tried on the box family |

The study is simulated: random only, on two families of 24 simulated structures. It does not single out a
way. The envelope is a default and not a finding, and is recorded as one unless somebody chooses. The last
way is not available here: it needs the component on its test fixture, measured or modeled, from the motion
of the base along each axis to the component's response points, and the field of every record at those
points. [The Component on Its Own Fixture](#the-component-on-its-own-fixture) shows how near a test taken
another way comes to that response.

The zone gives every interface point's spectrum of a record at once, and Combine Sources takes the limit over
points and records together with the statistics it has. The points of one record are not independent of each
other, so the count of records says more than the data does.

**What an axis rests on.** The translation along it, and the two rotations whose arms reach the interface
points in that direction. The preview lists them for each record with whether the record holds them. From a
record of the six motions, the motion of the points is computed as that of one rigid body, and that is said.
From a record of interface points, the reference point comes from the rigid fit. An axis that cannot be given
is listed with why, and the others go ahead.

**What one axis at a time leaves out.** These are descriptions by octave band. None of them is a test, and
none has a pass:

| Line | What It Says |
|---|---|
| Rotations | The share of the interface points' power that the three rotations carry: what they do alone, over that and what the translations do alone |
| Axes run apart | The largest coherence between two of the translations, and how far the motion along its strongest direction, one direction for the whole band, is above the largest single-axis level. For equal and fully coherent motion in phase in three axes that is 10 log10(3) = 4.8 dB. Two axes a quarter turn apart go round, and no direction is over either |
| Not rigid | The share of the interface's motion no rigid motion holds. Not known where the record is six motions, where the points have no more channels than rigid motions, and in a band a rigid-body map reached |
| Response | What the three tests, one after another, would do to the component beside the mapped field. Not computed here: it takes the component on its fixture, and is done at Check. See [The Component on Its Own Fixture](#the-component-on-its-own-fixture) |

Each is a note in the step, with a sentence for the specification sheet. In a derivation's findings they read
*Rotations left out of a single axis*, *Axes run one at a time*, *Motion no fixture gives* and *Response to
the tests not computed*, beside *Axis taken one way*, which says how the axis was taken and by whom. None
can fail, and none says that little is lost. With them goes what is known before
any data is looked at: in simulation, on the same two families, running the axes one at a time lost about
1.6 dB of the component's stress in both, and dropping the rotations lost about 1.0 dB on the box family and
1.7 dB on the frame family.

**Motion along the other axes.** The step holds each other axis as limited at its mapped level, or free, as
you choose. The rotations are free. The mapped level is shown beside the published bound for a single-axis
random test: under 50 percent of the density along the tested axis below 500 Hz, and under 100 percent above
(MIL-STD-810H, Method 514.8, Table 514.8-II). It is a reference, not a rule.

**Time histories and tones.** An envelope and an average are of spectra. Neither is the motion of any point, so
neither can be played, and a time history or tones are taken another way, chosen on its own:

| Way | Keeps | Gives Up | Used For |
|---|---|---|---|
| Every interface point, each a record of its own (the default) | Every point's motion | Which point was which, once a limit is taken over them | Shock Limit, which takes its limit over the response spectra of the points and the records together, and a limit of tones over the points |
| Translation of the reference point | The motion of the interface as a whole | What the rotations do at the points | One waveform to play, or one tone |
| One interface point, by its name | The motion that point had, what the rotations add included | The points that move more than it | One waveform to play, or one tone |

Each is the motion itself, sample by sample, with its unit, its marks, its shock windows and the band it was
mapped over. What Screen Data masked stays masked. A point typed as a place has no node, so it is given a
free number, and the step says which. An axis has the kind and the count of the component's event, and the Shock,
Sine and Replication stages work on it as on any field record. Replication Reference plays one of the points:
name it, or its record.

Tones that Map Tones to Component made can be taken by hand with Take One Axis, or named a source of the
component's environment and taken with the rest. A map that gives the interface's motions gives tones for the
three translations alone, so take those by the reference point.

What a test along one axis leaves out of them is the note *Motion of the axes together left out*, with its
sentence for the sheet. For a shock it is the timing between the axes, and for a replication that the three
histories happened together. Both say how far the three axes together reach over the largest of them alone.
Both then say what such tests lost in simulation, on two families of 24 simulated structures on a rigid fixture,
as the peak stress in the component:

| What Is Run, One Axis at a Time | Read Low by, Simulated | What That Holds |
|---|---|---|
| Each axis's own history at one reference point, replayed | About 6 to 7 dB: 7.1 dB on the box family, 6.4 dB on the frame family | The replay also leaves out the rotations and the motion of the mounts against each other. Running the axes in turn is only part of the loss, roughly a fifth to a half of it, which was explored and not tested |
| One pulse made to match each axis's shock response spectrum | About 6 to 9 dB: 8.6 dB on the box family, 6.2 dB on the frame family | All that such tests lose together. It was reported, and was not one of the study's hypotheses |

For tones it is the phase between the axes, with the table of the strongest direction of each tone and the
look *Tone strongest off the test axes* where it applies. The other lines above, and the motion along the other
axes, are read from a matrix and are not computed from a time history or tones.

**Run again** after the component's environment changed, it takes the changed records again in their places,
adds new ones and runs the later steps again. It leaves what a person did, as Derive for a Component does,
and says so. The way stays as it was where nobody asks for another. What is behind an axis shows as *What the
records are mapped from is not as it was*. Bring the component's environment up to date first, then its axes.

An agent may run it, and the way is then recorded as the agent's choice. It leaves a way that a person chose.

Seeding a Random test sets how its control channels combine to match the way: the highest channel for the
envelope, the weighted average for the average and for the zone. The channels are still yours to name, the
interface points, each of one weight. For the reference point the seed says to control on that channel alone.
Where the records of one specification were taken in ways that differ in this, the seed sets nothing and says so.
A specification that is of no axis says nothing of it, and the draft keeps what it has, from an earlier seed too:
look at it when you seed a draft again.

### An Allowance for the Map's Error

The level of a component's specification rises for three different reasons, and Specify keeps them as three
separate steps: the factor of the statistic for the scatter between records, an allowance for the error of
the map, and the margin for the purpose of the test. The error of a map is a bias of one structure and not
scatter, so more records do not make it smaller, and the statistic does not hold it.

Add Expansion Allowance, in Margin and Duration, opens on what is known of that error, by octave band:

| Column | What It Is |
|---|---|
| Lab Check, Median and Worst | How far the map was from a lab test at its check points, from the checks the map holds |
| Map Over Lab There, Mean | Which way it was off, at the check point named beside it: over zero the map read high there on average, and under zero low |
| Gauge Left Out, Worst | How far a modal band was from a gauge left out of the fit |
| Share of the Field Carried | The least share of a record's gauge motion that the map's motions hold |
| Gain on Gauge Error | How much an error at the gauges is raised at the component |

For a specification along one axis the lab check's columns are of the check points in that direction, where the check
has any. None of them is the error at the component in service, which nothing measured. What two routes disagree by is
read in Compare Routes, which holds nothing, so it is not in the table.

**The amount is yours.** The form has none in it, none is suggested, and none is added by itself. Type one
number for every band, or a band to a line (*20-100: 3*), and its basis in words. Without Keep the form shows
the table and adds nothing. An agent may add one, and the amount and its basis are recorded as the agent's.

| Level | What Is Raised |
|---|---|
| A matrix | Every term of a line by one factor, so its coherence and phase are as they were |
| One spectrum | The line, with its limits. By band, two breakpoints at each step, drawn over 1 percent of the frequency, inside the band raised less (this project's own) |
| A time history | The amplitude, so a shock response spectrum of it rises by the same decibels. By band, line by line with no delay |
| Tones, and the sines of a floor | Each amplitude, by what its frequency is given. The phases are as they were. A tone that sweeps through the end of a band has the two breakpoints of a step added there, and keeps its sweep |

A shock specification or a sine profile made from raised histories or tones already has it, so it is not
offered again there: add the allowance to the mapped history, before the later steps.

The answer shows the ladder of levels: environment limit, shaped profile, after expansion allowance, after
margin. The allowance is before the margin on purpose. On a level that already has a margin it is added all
the same, and said. With no allowance and an error over what the check allows, the finding *Expansion error not
allowed for* says so once, and it keeps saying so where the allowance is smaller than the error. Its line on the sheet
has a sentence for each band, with that band's own error and its own allowance. It says whether the map read high or low
there, and that the levels may be low by the difference only where it read low. Where the error at another point or
direction was larger, that is a figure of its own after it.

### The Component on Its Own Fixture

A specification at the interface does not say what the component itself will see: that depends on the
component and on the fixture. Compare Component Test with Field, in Check and Issue, predicts it before the
test is run. It changes nothing, and it stops nothing.

It takes three things:

| What | Where It Comes From |
|---|---|
| The specification, or the three of one derivation | One in the first field, the others one to a line |
| FRFs of the component on its test fixture, measured or a model's | From the motion of the base along the axes tested, an acceleration per acceleration, or from the shakers, with the controls among the responses |
| The field level at the component's response points | Response Limits, or the mapped records at those points |

From the motion of a base, the specification goes through the FRFs as it is, with its coherence and phase.
Several controls along one axis are one base moving, at the average of their levels, and the answer says so.
From shakers, the drives are worked out first as Preview Lab Test does, by the pseudo-inverse. The FRFs are
named for this comparison and are not made a part of the component, so to use other ones is to run it again.

The table gives each response point by octave band, in decibels over the field: each test, the largest of
them, and their damage. **Damage** is the level that over the time in service does the damage of all the
tests, with the exponent you give (there is no default), by the same rule as Test of Equal Damage.
Each test is compared over its own lines, and a band it has none in says *Not tested*. Lines of the field above
the top line of every test, or above the FRFs, are compared with nothing: the result and the sheet say how many
there are and in what band. The largest and the damage are both shown because the tests run one after another: no response adds up from one
axis to the next, but the wear does. Three tests that each match the field, each as long as the service, are 0 dB by the largest and
20/b log10(3) dB by the damage, which is 1.4 dB for an exponent of 7. The time in service is the event's own
duration and count unless another is typed.

| Finding | What It Says | What Clears It |
|---|---|---|
| Component test misses or exceeds the field at a response point | A look: at this point the tests are more than 3 dB over or under the field in the bands named, by the largest or by the damage. The size is this project's own | Another level or way to take the axis, or use it as it is |
| Shape fills a notch the component makes | A look: at a resonance of the component the shaped profile is more than 6 dB over the limit it was drawn over, this project's own size. The component holds its mount still there, so the field has a notch and the profile has none | A ceiling on the response at a point of the component, or use it as it is |

The resonances are read from FRFs that are from the motion of a base: each peak of a response at twice the
base or more. Without such FRFs, type them in Shape Profile, under *Resonances of the component on its mount*,
and the same finding shows there. Either way it is the profile that is held against its limit, before any
allowance or margin, at the frequency itself.

Once a test is compared, *Response to the tests not computed* is no longer open on its axis. It is open
again when the specification changes.

It is a prediction. It is open loop and linear, FRFs measured at a low level hold for that level, and a
model's FRFs give a model's answer, which the result says.

## Data Quality and Gaps

**What is masked.** Lost and missing samples, flat runs and clipped samples. A frame that touches one is
left out of the average, for every channel at once where cross terms are wanted. The handbook analyzes
channels over the same segments so that they can be compared (IES-RP 012.1, 4.6.4). One mask across every
control of a matrix is this project's extension of that idea. Spikes are never masked
by the screen, since a real one belongs to the environment.

**What is never closed up.** Time. The parts on either side of a gap are not joined, because a join is a
step that was never there and it spreads over the whole spectrum. A filled value in a file, such as zeros
or a held sample, is treated as lost.

**What later steps do with it.** No step reads a masked sample, or a channel or a record that was left out.
Outside Specify, Kurtosis and Time Statistics leave out what was masked. The other analyses there need every
sample, draw the record, or look for what an instrument did to it: they read it as it was measured. Each says in
its answer how much was masked and which it did.
Each step says what it did with the gap:

| Step | What it does with a gap |
|---|---|
| Reduce Data | Leaves out the frames it touches |
| Find Tones, Lift Tones | Read the longest unbroken part |
| Track Sine Sweep | Leaves the levels it reaches blank |
| Propose Shocks, Screen Shocks, Reduce Shocks, Shock Limit | Do not read an event with a gap inside |
| Condition Shocks | Fills a gap that is named and short, and leaves the others as gaps |
| Replication Reference, Replicate Shock | Refuse a part or an event with a gap inside |
| Fatigue, and an event of a life given as a time history | Refuse the channel: rainflow counting needs an unbroken record. Use its spectrum |
| Kurtosis of an event | Read without the masked samples, from the screened copy where there is one |

**What is published.** The effect of lost samples on a spectrum and on coherence has been studied for samples
filled with zeros and for samples left out: Nagayama, Spencer, Agha and Mechitov (2006), Sujbert and Orosz
(2015), and Damaschke, Kühn and Nobach (2024). No published limit on the length of a gap or on the share
missing was found, so the limits here are this project's own.

**What each remedy does to a spectrum:**

| Remedy | Effect |
|---|---|
| Mask | Fewer averages, so more random error. No bias where the gaps have nothing to do with the level. Where loud stretches are the ones lost, the spectrum reads low, and the step says by how much the lost frames were louder |
| Repair: Straight Line | Takes out what the missing samples held at high frequency, and adds slow motion the record did not have. For single samples lost here and there |
| Remove Mean, Detrend | Changes the lowest lines only |
| High-Pass | Lowers everything near and under the corner. On a shock it changes velocity and travel |
| Maximax | The highest short-time spectrum at each line, above the average by design, more so with short stretches |
| Align | Corrects phase, and leaves levels alone. Aligning by the responses themselves can remove a real delay |
| Limit Band | Leaves lines out. A specification has nothing to say there |
| Leave Out Channel, Leave Out Record | Fewer records, so a larger statistical factor |

**What a straight line adds.** The line stays away from zero for as long as the gap lasts, so each gap becomes
a slow pulse. Bands well below the record's strongest can then read high, and so can damage and shock spectra at low
frequency. A held value does the same, and is not offered. Neither is filling with zeros. In simulation, filling
0.1 % of a record in gaps of 1 ms raised its damage spectrum by about 3 dB. That is not a general figure: it depends
on how quiet the record is at low frequency, on the length of the gaps and on their share.

So leaving the gaps out is the default for every spectrum. The line is for single samples lost here and there, which
can leave no frame whole. Where a line, a replaced spike's included, is longer than 4 samples, or more than 1 % of a
channel is filled, the step has the finding *Gaps filled with a straight line*. It gives the number of gaps, their
share, the longest, and what they did to this record: the channel's PSD against the one with those frames
left out, by third octave up to the highest frequency of interest. Where under 32 whole frames are left, and in a
shock, it says that too few remain to measure it. Once gaps are filled, every check is made again on the filled
record, and a finding that no longer holds there goes.

**When a skew can be told.** A skew is read from the phase between two channels, line by line. Between two recordings
of one signal that phase follows the skew. Between two gauges on a structure it also steps by a half turn wherever a
mode moves them against each other, so the phase is read to within a half turn. The error given allows for bands of
frequency, and stretches of the record, that disagree. Where the phases stand over 20 degrees from one delay's, or the
error is over 5 degrees at the highest frequency read (both this project's own), the skew is *not determined*. So it is where the signal repeats itself, as a steady tone or
a block played again does: the delay is then known only to a whole number of periods, and any one is as good. Align
then moves nothing, and says why. A steady delay the structure itself puts between two gauges cannot be told from a
skew, so name two recordings of one signal where there are any.

**What a drift between two clocks costs.** Screen Data reads a skew from the channels named under Channels with one
signal, by their names or numbers, and with it how fast the skew changes. A pair with no signal in common is one
finding that asks for another pair. The change is tried on the samples before it is used: where reading
the late channel by it brings the two no closer than the skew alone does, the drift is *not determined*, and nothing
is made of it. Align takes out the skew alone. No operation corrects a drift.

A drift that adds L seconds over a steady record multiplies the coherence at a frequency f by (sin(πfL)/(πfL))². In
simulation, over 32 s, a drift of 1 microsecond a second left alone lost under 0.001 of coherence, and one of 5 about
0.01. Those are for one length of record.

**What the default checks do on clean data.** Measured on synthetic records with nothing wrong:

- A flat rule of 4 standard deviations flags clean records, which is why the limit rises with length.
- The steady-level test allows for how many channels and records are tested, so that steady data shows one in about
  one derivation of twenty and not in most. It also missed a quiet start of 4 s on a 40 s
  record. It is weak alone; look at the level history.
- Kurtosis above 5 flagged 7 of 200 clean, lightly damped channels at 1 s frames.
- Mild clipping spread through a random record can leave no whole frame.
- With no range stated, a clipped tone sampled a whole number of times in a cycle is not detected. State
  the range.

![Simulated: two open findings, each with its size, the limit it was held against, its effect, what clears it and
the actions allowed](screenshots/specify-finding.png)

## The Record

### Who Chose

Each setting is recorded as a default, or as the choice of a person or of an agent. A choice made at the
station carries the name of the person who said they are at it, and with no name given reads "a person at
the station, not named" in the status and in the report. A suggestion a person
takes is that person's choice. The sources a form opens with ticked are a default while they are left as they
are. An agent works under the same operations as a person. It cannot accept a finding, issue a revision or sign a policy or a test series, and what it chose is approved by the person who issues. Where a specification rests on another derivation, as an axis
does on the one that holds the maps, Issue names what an agent chose there with the name of that derivation, and
Approve what an agent chose approves it there too, in that person's name. The
rest of what only a person may do is in `docs/specify-agents.md`.

### Acceptances

Accept a Finding records a finding or a condition, the person's name and their own words. The report
prints it.

An acceptance is of what was found: the kind, the record and channel, the size to four figures, the limit and
where. New wording does not change it, and a finding of another size is not accepted by it. It belongs to the
content it was given for, by hash. It follows a rename of the object. It does
not pass to another object that takes the name, and it no longer holds once the content changes. The next
revision keeps it while the content is the same, and names the revision it was given in. Withdraw Acceptance
takes one back before the issue; the finding is open again once nobody accepts it, and the record keeps both acts.
One person's acceptance of a finding counts once, however often it is given. Where several people accepted one, the
withdrawal says whose it takes back. A name that prints as nothing signs, accepts, approves and issues nothing.

![Simulated: a finding being accepted, with the name of the person and a box for the reason](screenshots/specify-accept.png)

### Revisions

Issue Revision freezes the record as revision A, then B, and lists its specification under the service
life. An issued record is not edited: Start Derivation makes the next revision and says how many first
steps to keep.

The object issued is named for the specification and its revision, *Shelf Life Ascent Revision B*, in place of
the names of the steps that made it. A first revision issued with **Name** left blank keeps its own. Each view
reads the revision from the record of the issue, not from the name. A revision issued with nothing changed is
the same object as the one before it: both are listed, and it is named for the two, *Revisions A and B*.

The form says what is missing before you press Apply. An event that has a specification in force asks which one
this revises, or a name of its own. Findings to look at that are still open are listed, and an issue with them
open is a choice you tick. A specification with no time on test, no number of shocks or no minimum workmanship
is told among them.

**To change something after an issue**, start the next revision first. While the record on screen is an
issued one, its findings show no button, so *Do Step Again* is not there. At Sources, open Start Derivation,
choose the issued record under *Next revision of*, say how many first steps to keep, and press Apply. The
findings of the new revision then offer *Do Step Again*, which opens that step's form with the values it was
run with.

The record's SHA-256 is kept with it and shows a later change. It is a hash and not a
signature. Whoever can write the file can change a record and hash it again, so it does not prove who
issued it.

What was issued stays. A specification that was issued, the tones issued with it and the environment that
lists it cannot be removed one by one, by anyone; only the whole issue can be taken out together. An agent may
remove no derivation record, and nothing an issued specification rests on.

### Replay

Replay Derivation runs every step again on copies and compares. For each step it says one of:

| Result | Meaning |
|---|---|
| Identical | The same to the last bit |
| Same within tolerance | Not to the bit, and the largest relative difference is within the tolerance, 1e-9 unless given. Another platform or release usually gives this. The value is this project's own |
| Cannot confirm | Nothing was found to differ, and the record holds too little of what was made to say it is the same |
| Differs | A difference over the tolerance, with where |
| Sources changed since issue | The revision was issued, and what it read, or a channel table linked to that, has changed since. A new name is no change. The result reads *The sources changed since issue* and names them. This says nothing against the revision: it was made from what they were |
| Nothing to compare, Failed, Not run, Changed in place since | The step gave nothing recorded, raised an error, lacked an input, or read an object a later step changed |

**The limit of the check.** The record does not keep every value of a long array. It keeps a sample and
sums that every value goes into. One changed value among a million is seen only when it is more than
about a thousand times the tolerance, unless the project still holds the object that was made.

**A record from before a rule changed.** A step recorded before partly covered end bands were left out used
them. Its replay names those bands under *Rule changed* and says a step taken now leaves them out, whether
or not the result differs.

A replay
shows that the same steps give the same numbers. It does not show that the steps were the right ones.

### The Report and the One-Page Sheet

A specification nobody has issued has a sheet too. It is headed *Not Issued* and says that no person has approved
it for a test. It has the overall level, the tolerance, the statistic, the margin and the time on test as the steps
recorded them, its plot between its limits, and a table of its breakpoints with their limits and the slope from each
to the next. One that was changed after its derivation made it says that how it was made is not recorded for these
levels. The sheet is worked out each time it is drawn, so it is always of the levels the project holds. Both of its
pages give a number to three significant figures, and a spectral density in powers of ten, *1.97E-04*.

**Test requirements.** A level alone does not say how to run a test. The page of test requirements has a line for
the article and its mounting, the control points and method, the settings, the run sequence, what the shaker must
provide and what the article has to do to pass. A report of one specification that is not issued has the page from
the start. **Test Requirements** in the Report workspace, or `Project.report_test_requirements`, enters its lines,
and adds the page to a report of an issued one. Each line says whether a person entered it or it was calculated. One
nobody entered prints as NOT SPECIFIED, and the page counts them at its head. The force, the acceleration, the
velocity and the displacement come from the specification: of a random test at 3 sigma, this project's own choice, and
of any other its peaks. The force needs the moving mass, which is everything the shaker accelerates. A time on test
is entered only where the derivation sets none.

**From a script.** `Project.generate_report` makes either, `'specify_sheet'` for the sheet and `'specify'` for the
report, and gives its name in the project. The text is in its blocks, and `Project.export_report` writes the page:

```python
sheet = project.generate_report('specify_sheet', specification='Bench Z Axis Random Revision A')
print('\n'.join(each['text'] for each in project[sheet].blocks if each['kind'] == 'text'))
project.export_report(sheet, 'sheet.html')
```

A script that calls the package, or the service at the station's own address, is taken as the person at the station. To
act as an agent it connects to the agent listener with an agent's certificate
([Connect an Agent](specify-agents.md#connect-an-agent)). It is then refused what is a person's alone, with the reason
`person_only`: accepting a finding, approving what an agent chose, issuing, and the rest of
[the list](specify-agents.md#what-each-level-opens).

The Specification template in the Report workspace writes both from the record, so they say what was done.
The report opens with every specification issued and where it stands, then a contents list. In a PDF the
list has page numbers and links to each part. For each event it draws the way from the data to the line: the
sources, the limit taken over them and the profile shaped on it, on one plot. A shock's sources are the
spectra of its events, read again from the time histories, and a sine's are its levels against frequency. Each line
has its own pattern: what was measured is dotted, an inherited table dash-dot, the limit dashed and the issued
line solid. Of more than six records it draws the least and the most. The derivation
follows: the sources, what each step did, the data quality, the findings and acceptances, the
plots the sheet has no room for, the settings, the references, what it does not cover and
how to run it again. The one-page sheet is last, on a page of its own. Where the sheet has no room for every point of the specification, the report lists them all, up
to 20,000 points over all of its channels. Of more it says how many there are, and they are written to a CSV file
beside the report when it is saved as a web page or issued. Printing from the print dialog writes no table file, and the report says so. The file's name is the report's with the start of the
file's own SHA-256, so the points of an earlier report under that name are never written over. The file has a row for
each point of each control, with its limits, and the unit in the headings. The report names the file and prints its
SHA-256, and draws its plots with fewer lines, every high and low kept. Keep the two together. The revisions of a specification come in the order they were issued, A before B, and each says whether it is in force or which revision replaced it; one that was replaced is given in short. A finding is
said once, with a count of the channels it is of. A report is named for what it holds, as in "Derivation of
Flight Limit Profile, Revision B".

For a specification that rests on a map to a component, *From the System to the Component* comes after the
sources and before the steps. It has:

- the routes, with what each could give for these gauges, and the map band by band with what it rests on;
- the check against a lab test by band, and a plot for each check point: the lab test solid with circles, the
  map dashed with squares;
- the share of each field record's motion that a map by FRFs carries, where one was used;
- the allowance for the map's error, with its basis and who added it, or that none was added;
- each field record with its SHA-256, and what was made of it on the way to the component and its axis.

The routes are worked out again when the report is made. Where the map, or what it was made from, has changed since
the issue, the section says so and does not show the one there now.

A figure is found by the name and the content the record holds, so an object that has changed since is
refused and none is drawn in its place.

The sheet is one printed page, of the revision asked for, and more only where several controls have plots the first
page has no room for: how the specification was made, its plot and its
table, with the unit on every number or column.
Where something is known to differ between the test and what it stands for, the sheet has a Known differences
entry with one sentence of each, and *What This Does Not Cover* in the derivation report has the whole of it. Nothing
waits for these. They are: what Attach Article Model said of the model the specification was tailored to (its closing check, an
abrupt step of its climb, and by how much the specification as issued is over the highest response measured), and,
for a replication with one control whose source was measured at more than one location, that one reference point
run one axis at a time reads a component's stress low. In a simulated study it did so on average by about 7 dB on
a box and about 6 dB on frames for the peak stress of a shock, and by about 6 dB and about 4 dB for the stress of
random vibration; single cases varied widely. An event of the kind Replication does not say which of the two its record is, so
its entry covers both. The exposure of the pretest is counted against a test series and is in no
derivation, so it is not on the sheet. Where a wide plot and the table do not both fit, the plot is a small
one with the table in columns under it. Limits that are the same number of decibels off the level at every point are
then left to the Tolerance entry. A table still too long is begun on the sheet, which says how many of its
points it has and that the table continues in the derivation report, or is in the file beside it. On the plot the level is solid, the alarm limits
are dashed and the abort limits dotted. These are the lines the test is held between while it runs. The *normal tolerance
limit* in the text of the same sheet is another thing: the statistical limit over the records, which the
level was made from. With several control channels each has a small plot, under one legend. Where the
first page has no room for every plot, the first channels are on it and the others on a second page, or as many more
as they take, so every control is on the sheet. The first page says so, and says where a table it has no room for is. The sheet ends with lines to sign: who prepared it, who approved it
and the date of each. Levels there have four significant figures, zeros at the end included, and times are in the zone
of the computer that wrote it, which is named. A matrix's cross terms are one line on the sheet: how many pairs
have one that is not zero at every line, how coherent they are and what filled them. The derivation report has every channel. It has every
pair for up to 12 pairs, and beyond that it draws the six most coherent and maps the coherence of them all.
No text on it is cut: a long one runs over more lines, and one with no room ends at a whole statement and
points to the derivation report.

What a specification rests on may need more than the one page. The sheet then has a page after it, behind any
further pages of plots, the lines to sign move under that, and the signature covers all of it. Nothing on it has to be cleared before the issue. It
has up to three parts, kept as they stood at the issue:

- *From System Data*, for a specification that rests on a map: the system's environment, the field records and how
  many are simulated, the gauges, the route in each band, what the map was made from, the lab test it was checked
  against and by how much it missed, what stood in the component's place, the allowance for the map's error and
  the bands nothing checked. What the project does not hold is said to be not stated.
- *Left Out by Testing One Axis at a Time*, for a single-axis specification: its axis and how it was taken, the
  control that goes with that, the cross-axis motion as limited or free, the rotations and the axes run apart, and
  the response compared with the three tests, where it was. For random vibration, a shock and a replication it has
  the figures simulated for this, as a known difference.
- *Assumptions and Known Differences*: the sentence of each look or note, open or accepted, that has one for
  the sheet, in this derivation or in one it rests on. The records the lines hold for are named once, over them, and
  a line of other records names its own. Where only a figure differs between records, the line gives its range, and
  where the bands differ too, the figures of each. A finding of a record that somebody kept or settled with Apply
  Action is here too, with who and why. An accepted one says who accepted it, when and why. Lines a person or an agent added come last, marked as added.

Where nobody chose a tolerance or a setting, the entry says it is this project's own default, which nobody
chose. A specification without limits of its own is drawn between the usual limits of its kind, and the entry says so.
A limit that changes with frequency has a row in the table at each side of the change, and the rule is said in words.

A sine's displacement is given peak to peak, and its velocity and acceleration as peaks. Tones have a table of their own,
with the frequency, the amplitude and the phase at each control. A matrix has its level at each control. A shock says
when each control's transient starts against the others and which way it points, or that nothing states it. A reference
in table coordinates says its reference point and which motions are free or limited.

The sheet of a revision after the first says how the overall level and the time on test changed against the
revision before it. Acceptances are counted for the revision they were given on. One whose finding was found again after the data changed reads *No longer holds: the data changed* and is not counted. A report of a revision that has since been superseded, or whose inputs have changed, says so in its marking, on the screen, on every printed page and in a saved page, also where the report was made before. If the project's records have changed
since the issue, the report says which.

The Statistic, Margin and Duration entries say what the steps recorded. The floor and the tones of a mixed
test each have their own. A test shorter than the service says the level that added. A method that has no statistic is
named instead of one. A margin from a published table says that the table's minimum workmanship floor was not
applied.

For a matrix made at a statistical limit the sheet says what the coverage holds for: each control and each
linear combination of them, one at a time, and not whole flights. Where the limit was taken channel by channel
and the cross terms were filled afterward, it holds at each control alone, and the sheet says that instead.
A source is printed with the unit it was measured on where that is known. A low-level run is counted apart from
the sources, under its role.

A deflection shape drawn from cross spectra shows a channel that leads as leading. The record of a response
against a reference holds the reverse, how far the reference leads the response, so its phase as plotted has
the opposite sign.

If any source was simulated, both say so, and where none is and one does not say, both say that simulated data
is not ruled out. Every printed page has SIMULATED or ORIGIN NOT STATED at its head and foot, as under
[Sources](#sources), with the report's marking. Its foot also has the revision and whether simulated data, an
inherited table or a model's prediction is in the specification.

![Simulated: the one-page sheet of revision A of a random specification: how it was made, its plot with dashed
alarm limits and dotted abort limits, and its table of five breakpoints](screenshots/specify-report-sheet.png)

### If the Service or the Page Ends

After every step that changes the project, a recovery copy of it is written: beside the project's file,
or in the data folder for a project never saved. When work was left unsaved, the next start offers to
restore it, with its time, or to discard it. Saving the project removes the copy.

A page closed, or left with Back, does the same: a new page offers the copy at once, and the same tab
opened again takes its project back.

### Several Environments in One Project

A project holds as many service lives as an article has, and each issues as many specifications as it
needs, each with its own revisions. What It Issues lists, event by event, what has been issued and what is
still needed.

![Simulated: a revision that was issued, with the record of its steps, who chose the values of each, and what the
service life has issued](screenshots/specify-issue.png)

## Tailoring and the Test Series

*This part follows a note still being agreed with the side that measures the article, and may change.*

Tailoring fits a random specification to a measured model of the test article. It is done as steps of the
derivation, or of its next revision where it was issued, and the steps that derived the specification stay
as they were. It has no setting for the margin, the duration, the statistic or the control law. What the
article would see is a prediction through its model.

| Operation | What it does | Who may run it |
|---|---|---|
| Import Article Model | Reads a measured model from its folder, with the ledger of its checks | Anyone. A ledger is given by a person |
| Update Model Checks | Takes a longer ledger, and lists the derivations that rest on another check | A person |
| Sign Tailoring Policy | States what a tailoring may change, class by class, signed by name | A person |
| Tailor to Article | Starts the next revision and does Attach Article Model, Notch at Resonances, Check Station and Predict Gauges as its steps | Anyone, inside the rules below |
| Attach Article Model | Records the model by its hash, the level read and its last check. It also says what to know before relying on the model, and nothing waits for it: a closing check that was not Current or was not made, an abrupt step of the climb at or below the level read, and by how much the specification is over the highest response measured, above which the model is held as it was | Same |
| Choose Control Set | Records which of the specification's gauges the test is controlled at, of those the policy names. No level changes, and the control law stays as the test names it | Same |
| Fill Cross Terms | Puts a specification that gives only levels on the model's lines, and fills the cross terms with the article's own as measured, those of the buzz test, those of the least drive that gives the levels, or none. The buzz test takes its low-level data from the model: the frequency responses the station identified on the mounted article, with uncorrelated drives of one size. With no level given it reads the lowest level of the model, since it is a low-level run, and the other fills read the highest. The step names the level. No level changes. Which to take: *When only levels exist*, under [Several Shakers](#several-shakers). It draws the levels and the coherence and phase of the pairs. Only what the derivation made before it was tailored is filled, and only where it left every cross term open: for a matrix that has them, start another derivation, make its levels with Reference from Levels and no cross terms, and attach the model to that | Same |
| Match Field Response | Runs the derivation again with its field data taken to the control through the model, so that the gauges the policy names have their field response. For one control. The margin, duration and statistics are kept | Only by a policy. An agent may prepare it, and a person always approves it |
| Notch at Resonances | Lowers a copy at the article's resonances, just enough to hold each limited gauge at its limit. A gauge over its limit away from a resonance is one finding, with every band it is over in and the most it is over by | Same as Attach Article Model |
| Check Station | Records the drives the specification takes, against the station limits the model holds. Its force rating is an rms for random and is compared with the rms; Check Feasibility does the same when its force limit is stated as an rms | Same |
| Predict Gauges | Records the response at every gauge, marked as a prediction | Same |

Only Match Field Response can raise a level. The others lower it or leave it alone.

**The policy.** It has four classes of change: *Feasibility and Drive*, *Notches and Response Limits*,
*Multi-Shaker Reference* and *Reshaping the Levels*. Each is not allowed, allowed with a person, or allowed
without one inside its bounds. The form starts with each not allowed, and a bound typed for a class that is not
allowed is refused. What the limits rest on is asked for and signed with them. The preview shows the whole policy as
it will be signed. Reshaping always takes a person. The bounds are how deep, how wide and how many
notches, the bands of coherence and phase, and how far a level may move. None is filled in, since none has a
published source.

- An agent tailors only a specification that a test series a person signed holds, in whatever project it is, and only
  under the policy that series was signed with. Another policy, though a person signed it, says nothing of this series. It cannot undo a notch or a limit a person set, in the specification or in a copy.
- A policy whose signature does not stand, such as one signed under an earlier format, holds nothing. An agent's
  tailoring under it is refused, at every level. A person's is allowed: nothing is judged by the policy, and each step
  says that it was tailored with no standing policy.
- A person may still take the gauges and limit channels such a policy names. They are then the person's own choice. The
  step records them as chosen by the person, and says that they were copied from the policy, with its name and hash.
- The first signature on a series is given before the article is measured. Where a series has a test of the event and
  that signature does not stand, an agent does not tailor the specification and does not attach a measured model to
  it. It may do its other work on the event, attach a model that is a prediction, and run Check Station and Predict
  Gauges ([the two lists](series-files.md#what-an-agent-may-do-before-the-series-is-signed)). Each of those results
  says that the series is not signed, so nothing in it is agreed. The refusal names the series and the test, and says
  whether the signature was never given, was given under an earlier format, or no longer covers what is there. A person
  signs the series, or tailors the specification. A person's own changes say that they were tailored with no standing
  series.
- The second signature on a series cannot be given until its policy is signed and its first signature stands.
- A person may go outside the bounds. That is a finding, and blocks until it is accepted.
- A refresh of an article model, which a check after a test leaves beside it, is not a model to tailor to: the step is
  refused, and names the model that was measured. A refresh supersedes nothing.
- A class the policy does not allow is refused to anyone while that policy is named and its signature stands.

| Finding | What clears it |
|---|---|
| Article model not current | Check the model with Update Model Checks, then do the step again; or a person accepts it. It blocks |
| Lines the article model does not hold | Do the step again with a model that holds them, or a person accepts it. It blocks |
| Tailored outside the policy | Do the step again inside the policy, or a person accepts it. It blocks |
| Over a station limit | Another station, or a lower level. A look |
| Response over its limit | A look. No notch is made away from a resonance |
| A person's notch, or a person's limit, is not in or not held by the specification | Issue what holds it, or make the specification again from that. It blocks after an agent's act, until a person accepts it; it is a look where a person did it |

### Imports

A file can hold what a person did: a signature on a series or a policy, an acceptance, an approval, an issued
revision, the checks of an article model, what a person accepted or entered in a report. In a file these are names and hashes. That a signature covers the
content beside it is checked wherever the signature is used. Who gave it cannot be checked: nothing in the file
proves it.

- **A person imports it.** It holds, on that person's word. The import and the series say that who signed it is a
  name in the file.
- **An agent imports it,** one file or several, or reads a series from its file. It is marked "brought in by import, not confirmed at this station", and holds nothing:
  the series counts as not signed, the policy as not standing, the finding as open, and a revision issued in it is
  not used for a sheet, a setup or a file. A report is not printed, exported or issued. **Confirm Import** is a person's act. It records who confirmed it, when,
  and the hash of the content, and what the file says a person did holds from then on. A person can also sign or
  accept again at the station.

- **An agent opens a project file.** What a person did in it holds only when the file is, byte for byte, one that a
  person saved at this station. The station keeps the SHA-256 of each such save in the folder `station` of the data
  folder, which no agent may name. Any other file, one changed since or one an agent saved, is held as an agent's import is until a person
  confirms it. A recipe judges a file an agent names by the same rule as when the agent opens it.

A rename, a copy or a save keeps the mark. What a file says was confirmed at another station does not count when an
agent imports it.

**What a tailoring says of itself.** Each result of a tailoring step says whether it was inside the policy. An
issued revision that was tailored keeps, for its sheet and report, the article and its check, the policy and who
signed it, the series, and what went outside the policy with who accepted that.

**A model to try it with.** The folder of `examples/specify_barc/article_model/model.json` holds a small
simulated article model, and `examples/specify_barc/article_checks.json` its checks. Its control is the channel the worked example's specification
is for, and a second gauge has a resonance at 440 Hz. Bring it in with Import Article Model, giving the folder and the file of checks. The
script `examples/specify_barc/make_article_model.py` makes both. Nothing in it was measured.

**The test series.** A series lists the tests to run for a service life. It runs nothing.

A change that would leave a signature not standing is refused first, with the signature, who gave it and why it
would no longer stand. A person can go on; the result then begins with the signatures that no longer stand. An agent
cannot. This holds for every request that changes a project, such as a new revision issued or an object removed.

| Operation | What it does | Who may run it |
|---|---|---|
| Make Test Series | One test for each issued specification, in the order of the events. What nobody has said is left blank and listed. The terms start as stop for a person, stop for a person and run by a person, as the Test Series board's do | Anyone |
| Set Series Terms | Who runs the series, and what a runner does after a check of the article that reads Drifted or Compared Only: go on in steps, or stop for a person | Anyone; only a person once it is signed |
| Add Test to Series, Edit Test of Series, Remove Test of Series | In Edit, a blank field stays as it is, and one named under Clear is left with nothing. The axis, the levels in order, the control law and what passes; the module that runs it, how it is started, and the recipes that judge it. The module is filled in where only one can run the specification, and is chosen by name where several can. The setup is the part of that module's setup the untailored specification fills. Who chose each value is kept | Anyone |
| Test Series | Shows the tests, what is still blank, and what changed since each was added | Anyone |
| Sign Test Series | Signs twice: before the article is measured, on the tests, the terms and the policy; and again on the exact tailored setups. Each signature holds the hash of what it covers, so a later change is not covered, and the series says what changed. For the second, the tailored setups and what was accepted outside the policy come first. What to know before relying on each test's article model, as Attach Article Model says it, is shown too. Its preview says who chose each term and each field of a test: a person, an agent by name, or a default. One signed under an earlier format is signed again. It is refused while a recipe is not one there is, or has another digest. It is also refused while a test's article model is not current, even where that finding was accepted | A person |
| Build Series Envelope | Records the highest level any revision may have at each gauge: the highest over the revisions its tests run, raised by the most the policy lets a level rise. Spectral densities only; the others are listed as left out. A series need not have one | Anyone |
| Check Against Envelope | Says whether what each test runs, or one specification named, is inside the envelope, and where it is not. A predicted response is refused. Records nothing | Anyone |
| What Measuring Needs | Shows the highest response asked for at each gauge, its role, the response limits, the policy, and how exposure is counted. Records nothing | Anyone |
| Count Pretest Exposure | Reports the share of a random test's damage that measuring put on the article, by the exponent and Q of the specification, or by ones given together. It counts the levels and the surveys of the model, and names each part of the measurement that left no response spectrum and is not counted. The share is given as "at least" where a part is left out, or where a time is known only as a lower bound. Where the test names no level yet it is taken at 0 dB for the time on test its specification was derived for, or for as long as the event lasts where the specification states none, and the result says which. Records nothing and shortens no test | Anyone |
| Write Test Series | Writes the series, its policy's name, envelope and signatures, and each setup whole, as a JSON file ([its fields](series-files.md)). The Test Series board does not load it yet and reads a form of its own ([Test Series](series.md)), so the file is a record and a plan: to run the tests, build the series on the board from the setups saved for them. The step says so when it writes | Anyone; an agent at level 2 |
| Read Test Series | Reads a series from its file | Anyone; what an agent brings waits for a person ([Imports](#imports)) |

## A Worked Example

`examples/specify_barc/derive_specification.py` does everything below through the operations the workspace
runs, and the tables here are its output. **All of it is simulated.** The structure is the demonstration box
and component in `hertzforge.demo`. The "field" is that model shaken by random forces at its four bottom
corners, from fixed seeds. Run it with `--project example.hforge` to open the result in the app.

There are eight triaxial gauges and two events, three flights of each. The second flight of the louder event
has a tenth of a second of lost samples, put there on purpose.

<!-- example: events -->
| Event | Level Over Cruise [dB] | Each Time [s] | Times | Total [s] |
| --- | --- | --- | --- | --- |
| Cruise | 0 | 3600 | 10 | 36000 |
| Descent | 5 | 120 | 10 | 1200 |
<!-- end of example -->

### One Control Point

**Screen.** The lost samples are found and masked in every channel. The records were made steady, and the
steady-level test finds them so.

<!-- example: screen -->
| Record | Channels with Lost Samples | Left for a Person | How Many |
| --- | --- | --- | --- |
| Cruise 1 Screened | 0 | None | 0 |
| Cruise 2 Screened | 0 | None | 0 |
| Cruise 3 Screened | 0 | None | 0 |
| Descent 1 Screened | 0 | None | 0 |
| Descent 2 Screened | 24 | None | 0 |
| Descent 3 Screened | 0 | None | 0 |
<!-- end of example -->

**Reduce.** One channel is taken as the control. The mask costs two frames of the second flight and nothing is
filled. A negative last column means the frames left out were quieter than the rest.

<!-- example: reduce -->
| Record | Channel | Frames Averaged | Frames Had Nothing Been Masked | Independent Frames They Are Worth | Share Used [%] | Left-Out Frames Louder By [dB] |
| --- | --- | --- | --- | --- | --- | --- |
| Descent 1 Screened | 113Z+ | 95 | 95 | 90 | 100 | None left out |
| Descent 2 Screened | 113Z+ | 93 | 95 | 88.2 | 98.96 | -0.499 |
| Descent 3 Screened | 113Z+ | 95 | 95 | 90 | 100 | None left out |
<!-- end of example -->

**Combine, Shape and Margin.** The spectra are averaged into 1/6 octave bands (Octave Bands, at
Reduce), combined and shaped with straight lines. The records reach past the band the test is asked over, so
Shape Profile is given the band, 20 to 2000 Hz. The last band the records fill whole is centered at 1884 Hz, so
the level there is held flat to 2000 Hz by choice. The profile covers its limit within the overshoot wanted. Four
findings are left, and none blocks: the end bands left out and the level held past the data, which are there to be
read, and *Missing values* in the second descent and *Slope steeper than wanted*, which are there to be looked at. A protoflight margin is added and the
revision is issued and run again.

**The steep segments.** Four segments are steeper than 12 dB per octave: the sides of the peaks at 211 and
596 Hz. The steepest falls at 49.2 dB per octave between the breakpoints at 211.3 and 237.1 Hz. The profile holds each
band's mean square, the choice the form opens on. With *Cover the steps* it takes 11 breakpoints here, and its
steepest segment is 75.8 dB per octave: it holds each band out to its edge and comes down inside the quieter band.
A controller and a test article follow a slope like that poorly, so it is worth a look, but a look does not
block the issue. The choice is to accept it with a reason, or to shape again: here an overshoot
of 8 dB brings the steepest down to 35.2 dB per octave (41.1 with *Cover the steps*), and more breakpoints follow
the limit closer and are as steep or steeper. The example accepts it,
because the limit itself moves that fast and a gentler profile would test further over it. The record holds
who accepted it and why.

<!-- example: one -->
| Quantity | Value |
| --- | --- |
| Limit | normal tolerance limit P95/50, k = 1.938 over 3 records |
| Scatter of the records, median | 1.04 dB |
| Breakpoints | 8 of 12 allowed |
| Profile over its limit, at most | 2.65 dB |
| Area the profile adds | 0.40 dB |
| Margin | 3 dB |
| The specification, 20 to 2000 Hz | 1.94 g rms |
| Steepest segment | -49.2 dB per octave, from 211.3 to 237.1 Hz |
| Findings accepted by a person, with a reason | 1 |
| Findings open at the issue | 4 |
| Run again | Every step gave what was recorded, to the bit |
<!-- end of example -->

![Simulated: the highest of three flights, the P95/50 limit over them and the shaped profile, in density
against frequency](screenshots/specify-example-profile.png)

The specification:

<!-- example: profile -->
| Frequency [Hz] | Level [g²/Hz] |
| --- | --- |
| 20.0 | 0.00133 |
| 167.9 | 0.00107 |
| 211.3 | 0.00730 |
| 237.1 | 0.00111 |
| 501.2 | 0.00107 |
| 595.7 | 0.01559 |
| 749.9 | 0.00135 |
| 2000.0 | 0.00134 |
<!-- end of example -->

**The same life as one short test.** Suggest a Track points to equal damage, since two events of different
level and length are to be one test. With an exponent of 7 and a Q of 10, which are example values, a test of
one minute does the damage of the whole life. It is over the published cap and over the response allowed. Both
findings block, and here nobody accepts them: more time is the better answer.

<!-- example: damage -->
| Quantity | Value |
| --- | --- |
| Test | 60 s for 10 h 20 min of service |
| Highest test level over service level, on the PSD, cap 4 | 6.107 at 538.2 Hz |
| Test RMS over the loudest event's RMS, cap 2 | 1.691 |
| Extreme response over service | +4.41 dB at 452.5 Hz, 3 dB allowed |
| Findings that need a person | 2 |
<!-- end of example -->

![Simulated: the spectra of both events and of the one-minute test of equal damage, in density against
frequency](screenshots/specify-example-damage.png)

### Several Shakers on the Same Structure

The controls are four other points, where the field had no gauge. Each flight's matrix is mapped to them through
the mode shapes. The model is known here, so the true motion at the controls is known too, which in a real test
it would not be.

<!-- example: check -->
| Band | Status | Flight 1, Worst Gauge Left Out | Flight 2, Worst Gauge Left Out | Flight 3, Worst Gauge Left Out | True Error at the Controls, Worst [dB] |
| --- | --- | --- | --- | --- | --- |
| 100 to 230 Hz | Pass | 0.21 dB at 113X+ | 0.18 dB at 113X+ | 0.17 dB at 113X+ | 0.23 |
| 230 to 400 Hz | Pass | 1.44 dB at 4463Y+ | 1.07 dB at 4463Y+ | 0.93 dB at 4463Y+ | 0.41 |
| 400 to 540 Hz | Pass | 2.56 dB at 113X+ | 2.28 dB at 113X+ | 2.12 dB at 113X+ | 0.62 |
| 540 to 800 Hz | Fail | 5.16 dB at 4020Y+ | 5.50 dB at 4020Y+ | 5.61 dB at 4020Y+ | Not used here |
<!-- end of example -->

The last column is the largest error of any control channel in any flight. The top band fails, so the reference
stops below it. In the upper two bands that pass, the left-out error is the larger. In the lowest band it is
not: that is the second caution above, in one small case.

![Simulated: one control channel as the record was made and as mapped from the field gauges, in density against
frequency](screenshots/specify-example-control-point.png)

The reference is then derived from the mapped matrices by the published outline:

<!-- example: reference -->
| Quantity | Value |
| --- | --- |
| Model used to | 540 Hz |
| Control channels | 12 |
| Pairs with lines set to zero | 65 |
| Repair | 213 lines from 100 to 538 Hz were not positive definite after the cross terms step and had every cross term reduced by one factor; the largest coherence change is 0.225. |
<!-- end of example -->

Last, the lab is previewed for the first flight, with twelve drives at four points that are not where the field's
forces were:

<!-- example: preview -->
| Method | Largest Drive [N rms] | Uncontrolled Lines Within 3 dB | Worst Uncontrolled Gauge, Rms Error [dB] |
| --- | --- | --- | --- |
| Pseudo-inverse | 3778 | 96 % | 9.84 at 113Y+ |
| Scaled to the levels | 3778 | 96 % | 9.84 at 113Y+ |
| Tikhonov | 1.4 | 100 % | 1.57 at 113Y+ |
| Iterative Tikhonov | 0.74 | 92 % | 3.92 at 113Z+ |
<!-- end of example -->

Every method meets the controls. The pseudo-inverse does it with a drive thousands of times larger than the
regularized methods need, and still misses a gauge nobody controlled. This is why the preview shows both.

### A Component, from Records of the System It Is On

Two more examples go from records at a system's gauges to the test of a
component on it, by the steps of [From System Gauges to a Component](#from-system-gauges-to-a-component).
**All of it is simulated.** The system is the same box, and the component is the beam and brackets on it. There
are three flights with six triaxial gauges on the box and none at the component, and a lab test of another unit
with gauges at both, run twice. The flights also push on the box's side walls, and the lab does not. Each
takes some 13 seconds, prints what it came to, and with `--write some/folder` saves the specification sheet, the
derivation report and the project (about 190 MB) there.

| Example | What It Shows |
| --- | --- |
| `examples/specify_component/derive_one_axis.py` | A map by three routes: a rigid body to 60 Hz, the model's mode shapes to 400 Hz, and the lab test's FRFs above. Its check with the lab's second run, which finds one band past the 3 dB allowed. The test along Z, its profile, an allowance for the map with its basis, the margin and the issue |
| `examples/specify_component/derive_six_motions.py` | The same flights mapped to the component's feet and to a point on its beam. The six motions of the interface with their coherence, as a table's reference up to 120 Hz; a ceiling for the point on the beam; and the response the test would give there, beside the field's |

Neither waits for a clean answer. The first adds less than the worst error the check found, in one band at one
point, and the sheet says so. The second ends below the first elastic mode of the structure, near 194 Hz, since a
table moves the feet as one and cannot make their motion above it, and its sheet says that the rest takes tests of its own: one
axis at a time, or several shakers controlled at the feet. A ceiling at a point on the component goes with any of
them. What else the numbers rest on is on the sheet's page *Assumptions and Known Differences*.

What is said when the band is pushed past the first mode is worth knowing. Asked for 20 to 1000 Hz, the same
operation still gives a reference, with a look named *Part not rigid* for each flight (simulated):

> The reference in table coordinates treats the points of Flight 1 Screened CPSDs at Bench as one rigid part from 20 to
> 1000 Hz. They do not all move as one: the rigid misfit at the gauges is over its limit at 436 of 491 lines, and at
> worst is 417 percent of their mean autospectrum against 10 percent, at 264 Hz on 4355X+.

The gauges fit a rigid motion up to 126 Hz in every flight, which is the band to limit the reference to. Run
over the whole band, that test would leave the beam about 13 dB under the field from 160 to 320 Hz along X and Y.

In a made-up job the motion at the component is known, so each example also prints how far the mapped flights are
from it: within 0.6 dB in every band of the map. A real job has no such figure.

## Limits and What Has Not Been Verified

**Everything was checked on simulated and synthetic data.** Nothing here has been run on hardware, and no field
record of a real environment has been taken from import to a test. The figures of merit on this page come from the cases
named beside them and may not hold for other structures or other noise.

What you may meet:

- **Records.** Splitting an unsteady record and stating a new interval are not done for you: the refusal says what to do.
  Skew is checked within one record only. Shocks have to be marked before they are screened; Propose Shocks finds them, and
  Run All Stages does not run it. What each importer
  has not been checked against is in `docs/importing-data.md`.
- **Forms.** Screen Data, Screen Shocks and Reduce Data have no preview.
- **Random.** The mass range of a published
  workmanship floor is not checked against the article, and the reduction with mass between the light and the heavy
  floor is not offered. A floor is applied before cross terms are written. The controller's own check has no limit on slope; Shape Profile and the edits list a
  steep one as something to look at.
- **Weights and uncertainties.** Not every operation can apply them. The table under [Combine](#combine) says which do.
  One that no step applied holds the issue.
- **Tones.** A narrow band has one level at every control; a sine has its own at each. The phase
  between controls is the records' where they agree, and one phase for the whole of a sweep.
- **Swept sine.** One control for each axis: several are refused at Reduce, and each control's specification is
  derived as its own event. Where several notches were made, one on another, Run All Stages stops for a person to make them again.
- **Mission.** A life is a plain list of events, with no nested sequences or alternatives. Whether a record is
  steady is not checked again here.
- **Compression with several shakers.** Each channel is compressed by itself, in the standard's form, or each event's
  whole matrix by its time in the damage-weighted sum. The published multi-axis methods, by Aimé and co-authors and by
  Proner and Mucchi, are not implemented.
- **Margins with several shakers.** A margin is over the lab reference, and not over the field where the mounting
  differs. A mounting that differs between service and the lab is not corrected.
- **Several shakers.** Seeds were checked by reading them back and by runs on the simulator. No range is given for how coherence and phase vary between records. Force is not checked with
  several controls.
- **Table coordinates.** They run only in MIMO Random, and only the reference folder carries the transformation.
  Limited motions are held only where the setup asks for it. The folders this workspace wrote were read back by the Python reader and not by
  the controller's own.
- **Mapping.** The check was measured on one simulated structure, with exact shapes and no noise. A model built from a
  test has errors that were not tried. The averages a mapped matrix inherits say nothing of the model's error. Mode
  shapes carry no simulated label of their own. A match in acceleration does not promise one in strain or stress.
- **Tailoring.** For random only. Narrowbands, tones, sine and shock are refused. Match Field Response takes one drive
  and one control, and a specification between breakpoints. Cross terms that are partly written are not
  completed. The impedance of the mounting is not corrected for. A model's limits on rms are reported and not notched.
- **Hardware.** No hardware has run any of it: not a specification, a hand-over, a reference in table coordinates, a
  tailored revision or a test series.
- **Damaged files.** A file that is cut short, or whose structure is broken, is refused with what is wrong. One in
  which a number changed to another number that could be right is read as it stands: a project file carries no
  signature over its contents, so nothing in it tells. A specification issued before the change shows it, since its
  record holds the SHA-256 of what it issued and of what it read. For a file nobody issued from, keep its SHA-256
  somewhere else and compare it.
- **Formats that hold less.** A project saved as `.mat` or in the Engineering Sciences Common Data Format leaves out
  the data index, the DOF mappings between shape sets, and objects held in another file that is not at hand. The save
  says which of them the project has and asks first. A `.hforge` file holds all of it.
- **Agents and files.** A project file is not signed. What only a person may do is enforced by the service, and not
  against someone who writes the file by other means.
- **Replay.** Not every kind has been replayed on another platform. See the limit of the check above.

## References

These are the sources the operations cite for a number or a method. They are named as references. Following
one here is not a claim that a test meets it.

**Standards and handbooks**

- MIL-STD-810H (2019), *Environmental Engineering Considerations and Laboratory Tests*. Methods 514.8 (Vibration),
  516.8 (Shock), 517.3 (Pyroshock) and 525.2 (Time Waveform Replication).
- MIL-STD-810H with Change 1 (2022). Method 527.2 (Multi-Exciter Testing).
- NASA-STD-7001 (1996), its Revision A (2011), and NASA-STD-7001C (2026). Levels, margins and durations for random
  vibration. The current edition is the one used.
- NASA-HDBK-7005 (2001), *Dynamic Environmental Criteria*.
- NASA-STD-7003A (2011), *Pyroshock Test Criteria*.
- SMC-S-016 (2014), *Test Requirements for Launch, Upper-Stage and Space Vehicles*.
- GSFC-STD-7000B (2021), *General Environmental Verification Standard*.
- Himelblau, H., Wise, J. H., Piersol, A. G., & Grundvig, M. R. (1994). *Handbook for Dynamic Data Acquisition and
  Analysis*, IES-RP 012.1.

**Books and papers**

- Aimé, Banvillet, Khalij, Pagnacco, Chatelet, & Dufour (2024). "Multiaxial test-tailored
  vibration specifications: process overview." *Proceedings of ISMA 2024*, 747-758.
- Angeli, A. *Mission Synthesis of Sine-on-Random Excitations*, MSc thesis.
- Bendat, J. S., & Piersol, A. G. (2010). *Random Data: Analysis and Measurement Procedures*, 4th ed. Wiley.
- Carter (1972). "Estimation of the Magnitude-Squared Coherence Function (Spectrum)." NUSC TR 4343.
- Damaschke, Kühn, & Nobach (2024). "Bias-free estimation of the covariance function and the power spectral
  density from data with missing samples including extended data gaps." *EURASIP Journal on Advances in Signal
  Processing*, 2024:17.
- Davis, R. B., Durham, R. C., & Brown, A. M. (2010). "The Response of a Mechanical Oscillator Due to Swept and
  Dithered Excitation." NASA Marshall Space Flight Center, NASA Technical Reports Server 20100021009.
- Mayes, Ankers, & Daborn (2020). "Predicting System Response at Unmeasured Locations."
- Nagayama, Spencer, Agha, & Mechitov (2006). "Model-based Data Aggregation for Structural Monitoring Employing Smart
  Sensors." *3rd International Conference on Networked Sensing Systems*.
- Nelson, G. (2017). "A Systematic Evaluation of Test Specification Derivation Methods for Multi-Axis Vibration
  Testing."
- Nuttall (1980). "Approximations to the Cumulative Distribution Function of the Magnitude-Squared Coherence
  Estimate." NUSC TR 6327.
- Proner & Mucchi (2025). "A multi-axial Fatigue Damage Spectrum for the evaluation of the fatigue damage potential of
  multi-axis random vibration environments." *Mechanical Systems and Signal Processing*, 226:112362.
- Proner & Mucchi (2026). "On the fatigue damage spectrum method: Effectiveness of mission synthesis methods for
  multi axis random vibration." *Next Research*, 9, 101773.
- Ross, Jacobs, Tipton, Nelson, Cross, Hunter, & Harvie. "6-DOF Shaker Test Input Derivation from Field Test."
  *IMAC XXXV*.
- Schultz, R., & Nelson, G. (2022). "Techniques for Modifying MIMO Random Vibration Specifications." *IMAC XL*,
  SAND2021-12857C.
- Segalman, D. J., Fulcher, C. W. G., Reese, G. M., & Field, R. V. (2000). "An Efficient Method for Calculating R.M.S.
  von Mises Stress in a Random Vibration Environment." *Journal of Sound and Vibration*.
- Sujbert & Orosz (2015). "FFT-based Spectrum Analysis in the Case of Data Loss." *IEEE International Instrumentation
  and Measurement Technology Conference*, 800-805.

**Studies behind this project's readings**

They describe the package as it was before release. This page says what it does now, and cites each for the study
only.

- Hertzforge Journal 2026-025 (2026). "Survey: deriving a test specification from data." doi:10.5281/zenodo.25618630, <https://hertzforge.com/journal/2026-025/>.
- Hertzforge Journal 2026-026 (2026). "Cross terms for a levels-only reference." doi:10.5281/zenodo.25618632, <https://hertzforge.com/journal/2026-026/>.
- Hertzforge Journal 2026-027 (2026). "Limits and envelopes on a reference matrix." doi:10.5281/zenodo.25618634, <https://hertzforge.com/journal/2026-027/>.
- Hertzforge Journal 2026-028 (2026). "Margin and damage." doi:10.5281/zenodo.25618636, <https://hertzforge.com/journal/2026-028/>.
- Hertzforge Journal 2026-029 (2026). "Field gauges that are not the controls." doi:10.5281/zenodo.25618638, <https://hertzforge.com/journal/2026-029/>.
- Hertzforge Journal 2026-030 (2026). "Shock for several shakers." doi:10.5281/zenodo.25618640, <https://hertzforge.com/journal/2026-030/>.
- Hertzforge Journal 2026-031 (2026). "Sine for several shakers." doi:10.5281/zenodo.25618644, <https://hertzforge.com/journal/2026-031/>.
