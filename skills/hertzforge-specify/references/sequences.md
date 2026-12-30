# Worked Call Sequences

Five derivations, each from measured data already in a project to the point where a person takes
over. Each line is one call: the MCP tool and its arguments. With the Python client, `op_run`
is the method `op.run` and the arguments are its params. Every name here is an example: read
the names of what an operation made from the `project` in its answer.

The project file is in the station's data folder, written `<data>` below. `runs_data_folder`
gives its path. The ratings in `project.check_feasibility` are the station's: ask the person for them. With no
check made, one finding stays that only a person can accept. The last calls are the same in each: judge, read where it stands, save. Then
stop, and tell the person.

## Random

Two sets of measured spectra, `Flight 1` and `Flight 2`, of one place on the structure.

```jsonl
{"tool":"project_open","arguments":{"path":"<data>/random.hforge"}}
{"tool":"op_run","arguments":{"op":"project.new_environment","params":{"name":"Life"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_event","params":{"environment":"Life","event":"Cruise","kind":"random","duration_s":60}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Flight 1","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Flight 2","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.start_derivation","params":{"environment":"Life","event":"Cruise","name":"Record"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Record"}}
{"tool":"op_run","arguments":{"op":"project.combine_sources","params":{"source":"Flight 1","more":"Flight 2","derivation":"Record"},"preview":true}}
{"tool":"op_run","arguments":{"op":"project.combine_sources","params":{"source":"Flight 1","more":"Flight 2","derivation":"Record","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.shape_profile","params":{"limit":"Cruise Limit","derivation":"Record"},"preview":true}}
{"tool":"op_run","arguments":{"op":"project.shape_profile","params":{"limit":"Cruise Limit","max_breakpoints":12,"derivation":"Record","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.add_margin","params":{"specification":"Cruise Limit Profile","preset":"smc_qualification","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.check_feasibility","params":{"specification":"Cruise Limit Profile with Margin","acceleration":"980 m/s²","velocity":"1.8 m/s","stroke":"25 mm","derivation":"Record"}}}
{"tool":"recipe_run","arguments":{"id":"specify.ready_to_issue","version":1,"parameters":{"derivation":"Record"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Record"}}
{"tool":"project_save","arguments":{"path":"<data>/random derived.hforge"}}
```

## Shock

Two records of one drop, `Drop A` and `Drop B`, with the shocks marked in them. The specification
is written at one point and direction, `1Z+`, since the records cover more than one.

```jsonl
{"tool":"project_open","arguments":{"path":"<data>/shock.hforge"}}
{"tool":"op_run","arguments":{"op":"project.new_environment","params":{"name":"Life"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_event","params":{"environment":"Life","event":"Release","kind":"shock","duration_s":0.02}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Release","source":"Drop A","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Release","source":"Drop B","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.start_derivation","params":{"environment":"Life","event":"Release","name":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.suggest_shock_settings","params":{"source":"Drop A","more":"Drop B"}}}
{"tool":"op_run","arguments":{"op":"project.screen_shocks","params":{"source":"Drop A","more":"Drop B","per_octave":"12","low":25,"high":2000,"derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.limit_shocks","params":{"source":"Drop A","more":"Drop B","per_octave":"12","low":25,"high":2000,"statistic":"envelope","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.shape_shock","params":{"limit":"Release shock limit","tolerance":"MIL-STD-810H","dof":"1Z+","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.margin_shock","params":{"specification":"Release shock specification","margin_db":3,"why":"The margin the person gave","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.check_feasibility","params":{"specification":"Release shock specification +3 dB","acceleration":"980 m/s²","velocity":"1.8 m/s","stroke":"25 mm","derivation":"Record"}}}
{"tool":"recipe_run","arguments":{"id":"specify.ready_to_issue","version":1,"parameters":{"derivation":"Record"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Record"}}
{"tool":"project_save","arguments":{"path":"<data>/shock derived.hforge"}}
```

## Swept Sine

A table from a report, `Report`, and a model's prediction, `Model`, each an amplitude against
frequency at `1Z+`. The rate, the number of sweeps and the tolerances are the person's to give. A measured
sweep is a time history: run `project.screen_data` and `project.track_sweep` on it first. One control for
each axis: derive each other control as an event of its own.

```jsonl
{"tool":"project_open","arguments":{"path":"<data>/sine.hforge"}}
{"tool":"op_run","arguments":{"op":"project.new_environment","params":{"name":"Life"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_event","params":{"environment":"Life","event":"Rotor","kind":"sine","duration_s":60}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Rotor","source":"Report","source_class":"table"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Rotor","source":"Model","source_class":"model"}}}
{"tool":"op_run","arguments":{"op":"project.start_derivation","params":{"environment":"Life","event":"Rotor","name":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.limit_sines","params":{"source":"Report","more":"Model","statistic":"envelope","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.shape_sine","params":{"limit":"Rotor Sine Limit","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.margin_sine","params":{"source":"Rotor Sine Profile","margin_db":3,"why":"The margin the person gave","derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.sweep_sine","params":{"source":"Rotor Sine Profile +3 dB","rate":"2 oct/min","direction":"both","sweeps":4,"alarm_db":1.5,"abort_db":3,"derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.check_feasibility","params":{"specification":"Rotor +3 dB Sine Specification","acceleration":"980 m/s²","velocity":"1.8 m/s","stroke":"25 mm","derivation":"Record"}}}
{"tool":"recipe_run","arguments":{"id":"specify.ready_to_issue","version":1,"parameters":{"derivation":"Record"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Record"}}
{"tool":"project_save","arguments":{"path":"<data>/sine derived.hforge"}}
```

## Component, One Axis

Two measured matrices of the gauges on the system, `Flight 1` and `Flight 2`, with their cross spectra, and
its geometry, `Fixture`, which has the four nodes the component is mounted at. The gauges are at three of them.
The first elastic mode, the breakpoints, the allowance for the map with its basis, and the margin are the
person's to give. With a lab test that gauged both places, run `project.check_component_map` before the map is
used. The axis is taken in the derivation that `project.derive_for_component` starts, so a person approves what
you chose in one place. `project.derive_single_axis` gives each axis a derivation of its own instead. Where a person
ran `project.derive_for_component`, they can issue an axis without issuing the derivation that holds the maps. Where
you ran it, every axis is held until a person approves what you chose there. They do that by issuing that derivation,
which takes a specification made in it. So take the axis there, as below, or ask the person to run
`project.derive_for_component`.

```jsonl
{"tool":"project_open","arguments":{"path":"<data>/component.hforge"}}
{"tool":"op_run","arguments":{"op":"project.new_environment","params":{"name":"Life"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_event","params":{"environment":"Life","event":"Cruise","kind":"random","duration_s":60}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Flight 1","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Flight 2","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.declare_component","params":{"name":"Box","geometry":"Fixture","interface_points":"1\n2\n3\n4"}}}
{"tool":"op_run","arguments":{"op":"project.declare_region","params":{"name":"Bay","channels":"1X+\n1Y+\n1Z+\n2X+\n2Y+\n2Z+\n3X+\n3Y+\n3Z+"}}}
{"tool":"op_run","arguments":{"op":"project.make_component_map","params":{"component":"Box","region":"Bay","geometry":"Fixture","give":"interface_points","first_mode":900,"records":"Flight 1\nFlight 2"},"preview":true}}
{"tool":"op_run","arguments":{"op":"project.make_component_map","params":{"component":"Box","region":"Bay","geometry":"Fixture","give":"interface_points","first_mode":900,"records":"Flight 1\nFlight 2","bands":"suggested","name":"Bay to Box","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.derive_for_component","params":{"environment":"Life","map":"Bay to Box","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.take_axis","params":{"source":"Flight 1 at Box","component":"Box","axis":"Z","derivation":"Cruise at Box Derivation"}}}
{"tool":"op_run","arguments":{"op":"project.take_axis","params":{"source":"Flight 2 at Box","component":"Box","axis":"Z","derivation":"Cruise at Box Derivation"}}}
{"tool":"op_run","arguments":{"op":"project.combine_sources","params":{"source":"Flight 1 at Box along Z","more":"Flight 2 at Box along Z","derivation":"Cruise at Box Derivation","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.shape_profile","params":{"limit":"Cruise Limit","derivation":"Cruise at Box Derivation"},"preview":true}}
{"tool":"op_run","arguments":{"op":"project.shape_profile","params":{"limit":"Cruise Limit","max_breakpoints":12,"derivation":"Cruise at Box Derivation","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.add_expansion_allowance","params":{"specification":"Cruise Limit Profile","allowance":"1","basis":"The basis the person gave","derivation":"Cruise at Box Derivation","keep":true}}}
{"tool":"op_run","arguments":{"op":"project.add_margin","params":{"specification":"Cruise Limit Profile with Expansion Allowance","margin_db":3,"reason":"The margin the person gave","derivation":"Cruise at Box Derivation"}}}
{"tool":"op_run","arguments":{"op":"project.check_feasibility","params":{"specification":"Cruise Limit Profile with Expansion Allowance with Margin","acceleration":"980 m/s²","velocity":"1.8 m/s","stroke":"25 mm","derivation":"Cruise at Box Derivation"}}}
{"tool":"recipe_run","arguments":{"id":"specify.ready_to_issue","version":1,"parameters":{"derivation":"Cruise at Box Derivation"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Cruise at Box Derivation"}}
{"tool":"project_save","arguments":{"path":"<data>/component derived.hforge"}}
```

## Several Shakers

Two measured matrices of three channels, `Run 1` and `Run 2`, with their cross spectra.

```jsonl
{"tool":"project_open","arguments":{"path":"<data>/shakers.hforge"}}
{"tool":"op_run","arguments":{"op":"project.new_environment","params":{"name":"Life"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_event","params":{"environment":"Life","event":"Cruise","kind":"random","duration_s":60}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Run 1","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.add_environment_source","params":{"environment":"Life","event":"Cruise","source":"Run 2","source_class":"field"}}}
{"tool":"op_run","arguments":{"op":"project.start_derivation","params":{"environment":"Life","event":"Cruise","name":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.derive_reference_matrix","params":{"source":"Run 1","more":"Run 2","exponent":7,"service_seconds":60,"test_seconds":60,"margin_db":3,"derivation":"Record"}}}
{"tool":"op_run","arguments":{"op":"project.check_feasibility","params":{"specification":"Cruise Reference Matrix","acceleration":"980 m/s²","velocity":"1.8 m/s","stroke":"25 mm","derivation":"Record"}}}
{"tool":"recipe_run","arguments":{"id":"specify.ready_to_issue","version":1,"parameters":{"derivation":"Record"}}}
{"tool":"project_derivation_status","arguments":{"derivation":"Record"}}
{"tool":"project_save","arguments":{"path":"<data>/shakers derived.hforge"}}
```
