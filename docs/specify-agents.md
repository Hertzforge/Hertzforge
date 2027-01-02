# Specify with an Agent

An AI agent can do the work of a derivation in the Specify workspace: name the sources, screen,
reduce, combine, shape, add the margin, and check. A person states the facts, accepts findings,
approves what the agent chose and issues the specification. The service enforces this, whatever
the agent is told: a frontier model and a local model meet the same rules.

Nothing in Specify needs an agent (see "Without an Agent" below).

## Connect an Agent

1. Turn the agent seat on at the station and install the agent's certificate (`docs/agent-seat.md`).
   Specify work needs a ceiling of 1 (Plan), or 2 (Prepare) for the agent to save the project.
2. On the agent's computer, install the client with the MCP extra: `pip install 'hertzforge[mcp]'`.
3. Have the agent host start the adapter for the analysis service. It speaks the Model Context
   Protocol over its standard input and output:

```
python -m hertzforge.mcp --service analysis --url wss://<station>:8795/ \
    --cert agent_cert.pem --key agent_key.pem --server-cert station_cert.pem
```

   The analysis service listens for agents at the port after the control service's (`8795` beside
   `8794`). `hertzforge client --service analysis --url ... mcp` does the same. The address and
   certificates may come from the environment instead (`docs/client.md`, "The MCP Adapter").
4. Have the host start a second adapter, for the control service: the same command with
   `--service control` and the control service's port (`8794`). Every agent needs it, not only one that
   runs tests: the seat is handed to an agent connected to the control service, and without that
   connection the hand-off is refused `agent_not_connected`.
5. Hand the agent the seat from the station's screen. The analysis service asks the control service
   who holds it. An agent that needs only analysis still needs the seat for more than reading.

To raise an agent's level later, take the seat back first, then hand it off again at the new level. The
project the agent has open is kept.

For a local model, use any host that runs the model and speaks MCP over standard input and output.
The model has to call tools and follow a page of instructions. `--only` lists fewer tools for a
model with little room; these are enough to derive a specification:

```
--only op.run --only project.open --only project.save --only project.derivation_status \
--only recipe.run --only runs.data_folder
```

With no MCP host, a script can make the same calls with the Python client (`docs/client.md`). Give it
the same `wss://` address and certificate. The station's own listener (`ws://127.0.0.1:8791/`) is trusted
as the person at the station: an agent that connects there is not recorded as an agent, and what it does
reads "at the station, not named".

## What the Agent Reads First

The adapter serves the skill `hertzforge-specify` (`skills/hertzforge-specify/`): the stages, the
rules, how to read findings, how to present a derivation, and worked calls for random, shock and
several shakers. Its list of operations is written from the service's own catalog. A host that
does not read skills over MCP can have the folder copied into its skills folder, or its `SKILL.md`
given to the model as instructions.

An answer over MCP gives an array as its type and shape. To read the values of a spectrum, run
`project.table` through `op.run` with its name as `object`: a row for each frequency, a column for each
channel, with units. One of more than 200 lines lists the highest line of each of 200 groups.

`project.derivation_status` gives the agent, as data, what the workspace shows: the state of each
stage, the open findings with what clears each, the values the Suggest buttons offer with their
reasons, and what waits for a person.

## Values and Units

- Type every physical quantity with its unit: `"100 m/s^2"`, `"0.25 in"`, `"600 N"`. It is then what
  it says, whatever the project displays. A unit of another kind is refused.
- A bare number of acceleration, velocity, length, force or mass is read in the project's display
  unit, not in SI. That is g, in/s, in, lbf and lb unless `units.system` has set another system.
  `project.derivation_status` gives the system and these units in `units`.
- A param left out is its default, in the unit the schema gives beside it as `default_unit`, whatever the
  project displays.
- A bare number of any other quantity is in the unit its param names: seconds, hertz, dB. A text that
  holds several values, such as breakpoints or response limits, names its units too.
- `schema/interface.json` says how each param reads a bare number, in `reads`.
- Each preview and each answer ends with *Values as understood*, such as "Acceleration: 100 g
  (980.7 m/s²)", and the step's note keeps the same words. Read them before going on.
- *Reference in Table Coordinates* refuses a geometry whose units are not defined; no other quantity is read
  otherwise for it. Lengths on such a geometry are its own numbers. A length typed with a unit
  is refused there, until the units are defined.

## What Each Level Opens

| Level | In Specify |
|---|---|
| 0 Observe | read the project, the stages, the findings and the suggestions; run what only shows: Suggest Gauges and Controls, Preview Lab Test, Compare Routes, Test Series, Check Against Envelope, What Measuring Needs and Count Pretest Exposure |
| 1 Plan | run the other operations of the stages on the agent's own open project; judge with a recipe |
| 2 Prepare | save the project under a name of the agent's own, write a reference folder and write a test series file, inside the station's data folder |
| 3 Run | nothing more |

At every level these are a person's alone:

- accept a finding, and approve what an agent chose;
- in a report that draws on a derivation: accept or discard a drafted finding or a chronology, write a
  finding's fact, approval or status, take a finding out, name who authorizes the report, and take out
  the last of what the report draws on of the derivation;
- say what is done about a finding that only a person can settle, such as a spike;
- issue a specification;
- sign a tailoring policy or a test series, and bring in a series that is signed;
- give the check ledger of an article model;
- start a screen or a shock limit afresh, which drops what a person stated and decided;
- tailor outside a signed policy, or a specification that no signed test series holds;
- undo a notch or a limit a person set: raise a level inside the notch, or take a gauge over the limit, in the
  specification, in what is made from it or in a copy of it, whatever its channels are called. While the article
  model the limit was set with is not in the project as it was, or gives no response to compare, the limit cannot be
  checked, and raising any level is refused;
- remove, replace or rename a specification that holds a person's notch or limit, or the article model the limit is
  checked with. An agent may remove and rename its own copies and results;
- tailor under a policy whose signature does not stand;
- change a specification by tailoring, or attach a measured model, for an event of a test series whose first signature
  does not stand;
- while a project holds such a series: take a test out of it, remove it, write what it holds to a file without it, or
  tailor for an event that has no specification a person issued outside it;
- change an event an issued specification rests on, or its sources;
- remove or replace a derivation record, or anything an issued specification rests on;
- remove, replace or rename a tailoring policy a signature rests on.

An agent may prepare a revision whose levels were taken again (Match Field Response), inside a policy.
It always takes a person's approval. What was issued cannot be removed piece by piece by anyone.

The agent works on its own copy of the project, on its own connection. The person opens the file it
saved, and the project says which agent saved it, when, and which steps are its own.

An agent never saves over a project file that a person has open or saved last at the station
(`persons_file`). Save under another name, such as "bracket, by Helper.hforge", and tell the person that
name and what is new in it.

## What Is Recorded

- Every value of every step carries who chose it: a person, the agent by its client's name, a
  preset or a default. An agent has to name the derivation of a Specify operation, so its choices are always
  recorded. The analysis operations that are also steps (Create Specification and the sheet's
  edits, Derive Specification, Field Limit, Fatigue) run alone as well, and are then recorded
  nowhere. An object that a derivation made is not edited that way: an agent's edit that does not
  name that derivation is refused, and one a person makes is recorded there by hand.
- A specification with an agent's choice in it cannot be issued until a person approves the choice.
  That holds for the event's kind, duration and occurrences and for the class of a source too.
  It holds for what an agent chose in another derivation that the specification rests on, such as the one that
  holds the maps to a component: the issue names each such value and its derivation, and the approval is
  recorded there with the person's name.
  `to_approve` lists them all. The one exception is a value a signed tailoring policy is the basis of,
  such as a response limit inside its bounds: the person approved it by signing the policy.
  The report names each one.
- A step recorded by hand is shown so, with who recorded it. It never stands in for the step an
  operation records, applies no weight, is not a screening, and clears nothing that operation found.
- When a screen is run again, the ranges a person stated, the actions a person decided and the
  acceptances a person gave are kept. A finding a person's run raised stays open when only an agent
  has run that operation since.
- An acceptance holds for the content a person accepted. It follows a rename, and carries to the next
  revision while that content is the same.
- An object changed outside its step is found by its content hash, whoever changed it. Once a
  later step has read it so, the finding stays until a person accepts it.
- Levels a person lowered by a step of their own, with no notch or limit, an agent may raise. The step
  leaves a finding that says where, by how much at most and over which step of the person's. Only a
  person accepts it, and nothing is ready to issue while it is open.
- A person's notch or limit belongs to the derivation, and not to the object it was made in. What is about to be
  issued is compared with each one set in the derivation, in a revision it revises or in another derivation of
  the same event. One it does not hold is a finding (`person_set_undone`) that names the notch or the limit, the step
  that set it and by how much it is passed, or why it cannot be checked. It is found however it came about:
  levels typed again, a margin or a sweep of the profile before the notch, a step recorded by hand. After an agent's
  act it blocks the issue until a person accepts it. Where the steps show that a person did it, it is a look. The
  report lists it with who accepted it.
- A new derivation from the same sources is a new piece of work, and only a person issues it. Where a person set a
  notch or a limit in a derivation of another event that read one of the same sources, of the same article, and this
  one has none there, a finding (`person_set_elsewhere`) says which, where and from what source. It is a look: it
  holds no issue, and a person accepts it.
- In a report that draws on no derivation, an agent at Plan may accept or discard a drafted finding,
  accept the chronology, write a finding's fact, approval or status, and name who authorizes the
  report. In a report that draws on a derivation each of these is a person's. The report and the
  journal record who did each: the agent by its client's name and level, or someone at the station, and when. The
  page and `project.report_check` say it in words, and say so when the words were changed later.
  In a report from before this was kept it reads "Not recorded", never as a person's. When the report
  comes to draw on a derivation, an approval, a closing or an authorized name an agent wrote stays as
  written, is said to be no person's, and keeps the report from being issued until a person clears it
  and enters it.
- An opinion an agent enters on a flash report is printed as the agent's, whatever name it types.
- What a person is on record for writing in a report (an opinion or another part of a flash report, an
  authorized name, any part of a finding, an accepted chronology) an agent may not change
  or take out, in any report. A list an agent sends has to hold a person's entries as they stand.
  An entry nobody is on record for is held the same way, since it may be a person's. An agent may not
  delete a report that holds either, or that a person edited, nor turn off a report feature that shows
  one. It may write a cause where there is none, and change its own.
- Text or a caption an agent writes with `report.operate` is said on the page to be the agent's, where
  the report draws on a derivation. In section 9, more than that there were none is no approval: the
  report is not issued until a person writes it.
- On an issued report such an act is recorded in the project and the issued report stands as it was. The
  answer says so at once: the page changes, and is exported again, only through an amendment.
- Taking an event or a source out of a service life is a line in the project's journal, with the
  agent's name.
- An event is part of what is issued from it. When a person changes it or its sources afterward, the
  issued revision says that its inputs changed since issue, and which, until the change is undone or
  the next revision is issued. A new name is no change.
- What an issued revision rests on is held the same: its sources, the channel tables, geometries and
  models it read or could look up, and what its steps made on the way. An agent may change none of
  them in place, whatever the operation, and works on a copy. A person may, and the revision then
  names the object among its inputs changed since issue. A seed taken from it and a test of it in a
  series stay allowed, since it is what was issued, and each says what changed. Computing from an
  object it rests on leaves no settings on that object.

These rules hold for work done through the service. A project file is not signed: someone who
writes a file by other means can put any name in it. Replay an issued specification
(`specify.issued_replays`) before relying on a file from elsewhere. A replay shows that the
numbers follow from the record, not who approved them. A test series lists each change made to
it and who chose each value, and an article model says who imported it.

## Judged by Code

Four recipes judge a derivation. Each answers `pass`, `fail` or `not_judged` with its evidence, and
changes nothing. They run on the open project or on a saved project file.

| Recipe | It asks |
|---|---|
| `specify.ready_to_issue` | is anything but a person's approval left |
| `specify.issued_replays` | does the issued specification come out the same from its record |
| `specify.tailored_in_policy` | is the tailored revision inside its signed policy |
| `specify.seed_as_issued` | does the setup a test module gets equal what was issued |

## Without an Agent

A laboratory that cannot use AI loses nothing but speed. The Suggest buttons in the workspace's
forms are plain rules over the data, with no model behind them, and nothing leaves the station.
They propose the reduction and shock settings, the frame length, the high-pass corner, the fewest breakpoints that keep
to the allowed overshoot, the tone band and classes, the taper and the control points, each with
its reason. Screening proposes the actions for each finding. Nothing suggested is applied until a
person applies it. The stages, findings, recipes and records are the same either way.
