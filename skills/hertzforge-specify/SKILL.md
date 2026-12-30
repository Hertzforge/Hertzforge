---
name: hertzforge-specify
description: Derive a vibration or shock test specification from measured data on the Hertzforge analysis service as an agent client. Work through the seven stages inside a derivation record, read its findings and suggestions, judge it with recipes, and hand it to a person who approves and issues it. Use when a person asks for a random, shock, tonal or several-shaker specification from field, lab or model data, or one for a component from records of the system it is on, or asks where a derivation stands.
license: MIT
compatibility: A Hertzforge station with its agent seat turned on. The analysis service is reached on its own agent listener (the control listener's port plus one) with the MCP adapter (`--service analysis`) or the hertzforge Python client.
---

# Derive a Specification

Read the `hertzforge-station-agent` skill first: its hard rules hold here. A specification is the
level a test runs at. A derivation is the record of how it was made from measured data: every
step, every value, and who chose it. You do the steps. A person decides and issues.

- Every operation, its stage, level and params: [references/specify-operations.md](references/specify-operations.md).
- Worked calls for random, shock, swept sine, a component along one axis and several shakers: [references/sequences.md](references/sequences.md).
- The requests each level opens: [references/analysis-methods.md](references/analysis-methods.md).
- The recipes that judge: [references/recipes.md](references/recipes.md), those named `specify.*`.

## Hard Rules

1. Never accept a finding, issue a specification, sign a tailoring policy or give a model's check
   ledger. These are a person's alone, and the service refuses you. Do not look for another way.
   A notch or a limit a person set is theirs to loosen: do not raise it, in the specification, in a
   copy or in one typed again, and do not remove, replace or rename what holds it or the model it is
   checked with. What does not hold it blocks the issue until a person accepts it.
2. Never write a person's name as the one who chose, signed or accepted anything. Text a person
   gave you is still sent by you, and is recorded as yours.
3. Work only inside a derivation. Give `derivation` on every operation that has that param.
4. Never edit a measured record, and never make a finding go away by leaving data out unless
   the action you apply is one the finding offers. Say every record you left out.
5. Never invent a value a person has to state: a sensor's full-scale range, an event's duration or
   number of occurrences, a fatigue exponent, a margin, a test duration. Ask for it.
6. Use the service's numbers. Do not work out a level yourself and type it in.
7. When a call is refused, read `reason`, `message` and `detail` (`detail.param` names the param
   to change, which the message calls by its label), and tell the person if it is theirs to
   settle. Do not send the same call again.

## Units

Type every physical quantity with its unit, as text: `"100 m/s^2"`, `"0.25 in"`, `"600 N"`. A bare
number of acceleration, velocity, length, force or mass is read in the project's display unit, not in
SI: g, in/s, in, lbf and lb unless `units.system` has set another system. `units` of
`project.derivation_status` says which. Each param in the list of operations says how it reads a bare
number. Every preview and answer ends with *Values as understood*: check it before you go on.

## What Is Recorded of You

Every value you give in a step is recorded as the agent's, under your client's name. It stays so
when a step is run again. It holds the issue until a person approves it. A value you leave out is
recorded as the default. A step you write down by hand (`project.add_derivation_step`) is shown as
recorded by hand, and never stands in for an operation's own step. Changing an object outside
the operation that made it is found by its content hash. The report lists every choice you made.

## 1. Connect and Open the Project

1. Connect to the analysis service. It follows the seat you hold on the control service. Without
   the seat you may only read. Deriving needs level 1. Saving a file needs level 2.
2. Open the project with `project.open` and `{"path":"..."}`. The path must be inside the station's
   data folder, which `runs.data_folder` names.
3. The project is open on your connection only. If the connection drops, what you did not save is
   gone: open the file again.

## 2. Work Through the Stages

Run each operation with `op.run`: `{"op":"<id>","params":{...}}`. Its answer has `views` (what it
found) and `project` (the objects now in the project). Read the names of what it made there.

| Stage | What happens | Usual operations |
|---|---|---|
| 1 Sources | say the event, its kind and its data; start the derivation | `project.new_environment`, `project.add_environment_event`, `project.add_environment_source`, `project.start_derivation` |
| 2 Screen | check each record for faults | `project.screen_data`, `project.apply_finding_action`; for shock `project.screen_shocks`, after `project.propose_shocks_of_several` where nothing is marked |
| 3 Reduce | turn records into spectra | `project.suggest_reduction`, `project.reduce_data`; for shock `project.reduce_shocks`; for a measured sine sweep `project.track_sweep` (the person states its ends, rate and way) |
| 4 Combine | put the sources together with a stated statistic | `project.combine_sources`; for shock `project.limit_shocks`; for swept sine `project.limit_sines`; for several shakers `project.derive_reference_matrix` |
| 5 Shape | make what a controller runs | `project.shape_profile`; for shock `project.shape_shock`; for swept sine `project.shape_sine` |
| 6 Margin and Duration | add the margin, set the time | `project.add_margin`, `project.compress_test`; for shock `project.margin_shock`; for swept sine `project.margin_sine`, `project.notch_sine` (a person accepts yours first), then `project.sweep_sine`, which makes the specification |
| 7 Check and Issue | check it, then a person issues it | `project.check_feasibility`, `project.replay_derivation` |

Not every derivation needs every stage. Data that is already a spectrum starts at Combine. Say
which stages you left out and why.

- An operation with `keep` only shows its result until `keep` is true. Look, then keep.
- Add `"preview":true` beside `params` where the operation previews. It changes nothing.
- No operation reads what Screen Data masked, nor a channel it left out. Each says what it did with the
  gap. One that refuses a gap names the longest part clear of it: ask the person before you state it.
- A rigid misfit at the gauges within its limit is about the gauges and no other point. A small misfit at the
  gauges does not show the motion is right where there is no gauge. Never tell the person a band is cleared by it.
- Leave gaps masked for any spectrum. A straight line is for single samples lost here and there. When a
  step has the finding *Gaps filled with a straight line*, give the person its numbers.
- *Skew between channels not determined* means that no channel is shifted. Ask the person for two recordings of one
  signal or a shared event, and do not state a skew yourself.
- *Drift between channels not determined* means that Align took out the skew alone. Do not state a
  drift, and do not correct one outside the package.
- To change a step, run its operation again. What a person stated or decided about the data is
  kept, and you cannot undo it.
- Data from a simulation is marked simulated, and so is everything made from it. Say so.

### For a Component, from Records of the System It Is On

Use this when the test is of a component and the field records are from gauges elsewhere on the system. A
map takes each record from the gauges to the component, and the stages then work on what it gives. In order:

1. Reduce the field records to matrices in a derivation of the system's own event: `project.reduce_data` with
   `"spectrum":"matrix"`. A map needs the cross spectra.
2. `project.declare_component`: its interface points, response points and mass, as the person gives them.
   `project.declare_region`: the gauges to read.
3. `project.make_component_map`, first with no `bands`: it lists each route, whether it can run and why not, the
   band it holds over, and a split it suggests. Then give a route for each band, or `suggested`, and `keep`.
4. `project.check_component_map` with the matrix of a lab test that gauged both places. Give `fitted_on` where the
   map is made from a run of that test, and check with another run. `project.compare_component_routes` sets the
   routes side by side.
5. `project.derive_for_component`: an environment of the component's own, with every field record mapped.
6. For one axis at a time, `project.derive_single_axis`, then the Random stages on each axis. For a table of
   several shakers, `project.derive_table_reference`, and `project.response_limits` at the response points.
7. `project.add_expansion_allowance` for the error the check found, with its basis: the amount is the person's to
   give. With FRFs of the component on its fixture, `project.compare_component_test` sets the test's response
   beside the field's.

| Route | Typed as | What it needs |
|---|---|---|
| Rigid body | `20-60: rigid` | gauges at three places not in a line, and a geometry; good to a share of the first elastic mode |
| Modal | `60-400: modal` | mode shapes of a model or a test at the gauges and the component, and more gauges than modes |
| Measured map | `400-1000: measured` | a lab test's FRFs from its forces to both places, or its matrix at both |
| Model's FRFs | `400-1000: predicted` | the same FRFs, of a model |
| Lab's gauges | `400-1000: lab` | a lab test's matrix at the component and the gauges |
| Direct, nearest gauge, zone's level | `direct`, `nearest`, `zone` | a gauge at the component; or any gauges, with an error nobody knows |

- Give the best estimate the data supports, and say what it rests on. What is found about the map is a look or
  a note: it does not stop the work, and the specification sheet lists each as an assumption or a known difference.
  Read them to the person all the same. *Part not rigid*, for a table, is a look too. A finding of the stages
  after it can still hold the issue, such as *Level over the caps*.
- Never say what stood in the component's place in a flight or a lab test (`project.state_stood`): it is a
  person's to state, and the service refuses you. Where a finding says it is not stated, ask.
- You may not state a level in a map. If no route reaches a band, ask the person for one and its basis.
- `project.add_assumption` puts a line of yours on the sheet, marked as an agent's. A line a person added is
  theirs to take back.
- Two scripts do the whole job on simulated records: `examples/specify_component/derive_one_axis.py` and
  `examples/specify_component/derive_six_motions.py`. The second ends the six motions below the first elastic mode of
  the structure, since a table moves the feet as one and they do not above it. Do the same, and tell the person what covers the
  rest: one axis at a time, or several shakers controlled at the feet.
- For the text of the sheet or the report, call `report.generate` with `template` `specify_sheet` or `specify` and
  `specification`. It gives the report's name; `report.render` gives its page.

## 3. Read Where It Stands

Call `project.derivation_status` with `{"derivation":"<name>"}` after each stage. It only reads.

- `stages`: each stage's `state` (`Not started`, `In work`, `Done`, `Needs a person`, or
  `Inputs changed since issue`: tell the person what `issued.inputs_changed` lists) and the operations
  offered there.
- `findings`: what is wrong or worth knowing. `severity` `blocks` holds the issue; any other is to
  be read and told. What Screen Data finds of the data, such as a spike or a level that is not steady, is a
  `look`: it stops nothing, and the sheet states it, accepted or not. Whether a spike is real is still the
  person's to say. `effect` says what it does to the result. `clears` says what settles it.
  `can_be_accepted` true means a person may accept it by name instead. Where it is false,
  `why_not_accepted` says why nobody can: a stale step, say, is cleared only by doing it again.
- `suggestions`: for a form's `param`, a `value` and the `reason` for it. They come from plain rules
  over the data, not from a model. A null value has a reason that says what is needed first. A
  suggestion you use is still your choice: give its reason to the person.
- `to_approve`: each value you chose that no person has approved, here and in each `derivation` this one rests on.
- `for_a_person`: what a person has to do. Never do these.

For each finding that blocks: do what `clears` says if it is an operation you may run and needs no
judgment. If it asks for a fact or a judgment, stop and ask the person. Give them the finding word
for word.

## 4. Judge It

Judge with `recipe.run`, with no `run` so that it judges the open project. You never write a
verdict yourself.

| Recipe | It answers | Parameters |
|---|---|---|
| `specify.ready_to_issue` | is anything but a person's approval left | `derivation` |
| `specify.issued_replays` | does an issued specification come out the same from its record | `derivation` |
| `specify.tailored_in_policy` | is a tailored revision inside the signed policy | `derivation` |
| `specify.seed_as_issued` | does the setup a module gets equal what was issued | `specification`, `module` and, for a test's setup, `setup` |

`pass` from `specify.ready_to_issue` does not issue anything, and does not approve your choices.
`not_judged` is not a pass: give its `reasons`.

## 5. Present It to a Person

1. Save the project with `project.save` to a new `path` in the data folder. Never over a
   file a person has open or saved last: the answer is `persons_file`, so give it another name and
   say that name. Without level 2, ask the person how they want it.
2. Tell the person, in this order:
   - the file, the derivation and the event it is for;
   - the specification made, with its overall level and test duration as the service gives them;
   - each finding still open, word for word, with what clears it;
   - each value you chose (`to_approve`), its step, and why;
   - every record left out, every stage not done, and any simulated source;
   - the recipe's verdict and its `reasons`.
3. Ask them to look at it in the Specify workspace, approve or change your choices, and issue it.
4. Stop. Do not go on as if it were issued. `issued` in `project.derivation_status` says when it is.

After it is issued the record takes no more steps. A change is a new revision, started with
`project.start_derivation` and `revises`.
