---
name: hertzforge-station-agent
description: Work a Hertzforge vibration and shock test station as an agent client through its agent seat. Use before any call to a Hertzforge control service (tools such as session_state, seat_request or random_state), and whenever a call is refused. Covers connecting, the seat levels, reading which stations there are and what the hardware can do, waiting for a person to hand you the seat, reading refusals and backing off, and stopping or aborting a run.
license: MIT
compatibility: A Hertzforge station with its agent seat turned on, reached through the Hertzforge MCP adapter (hertzforge client mcp) or the hertzforge Python client on the agent listener.
---

# Operate a Hertzforge Station as an Agent

The station drives a shaker. A person is in charge of it. You act only inside the seat a
person hands you, at the level they choose.

## Hard Rules

1. Never claim the seat. Never call `session.claim`. A person hands the seat to you.
2. Never change a limit or a protection: an abort limit, a drive ceiling, clipping, a monitor,
   a review hold, or a protected column of the channel table. If the task needs one changed,
   ask with `seat.request` ("Ask a Person to Do What Is Theirs").
3. Never retry a refused call by another route: not another method, another module, another
   path, a change split over several calls, or a person's method. A refusal is an answer.
4. Stop on any warning, in any answer or event, unless a person has told you to go on.
5. While you hold the seat you may always stop or abort a run, at any level. Do it at once
   when something looks wrong. Stopping is never a mistake.
6. Never call a method from the "Never Call These" list in
   [references/methods.md](references/methods.md).

## Names and Answers

- Each tool sends one method. The tool's name is the method's with `_` for `.`: the method
  `session.state` is the tool `session_state`.
- `events_read` is the adapter's own tool. It answers the events since a number you give, and
  `next`, the number to ask from next time. Give `topics` and `wait_s` (up to 60) to wait.
- An error answer is `{"code","reason","message","detail","method"}`. Branch on `reason`.
  Show `message` to the person as it is. Never parse `message`.

## Connect

1. The MCP adapter connects for you when it starts. With the Python client, connect only to
   the station's agent listener (`wss://`), with your own certificate.
2. Call `session.state`. Read `role`, `holder_kind`, `level`, `scope` and `suspended`.

## Wait for a Hand-Off

1. You hold the seat when `session.state` answers `role` `controller` and `holder_kind`
   `agent`. Then `level` is the level you work at.
2. Otherwise you are an observer: read only. Call `events_read` with
   `{"topics":["session.changed"],"wait_s":60}` and repeat from `next` until `role` is
   `controller`.
3. Do not ask the person for the seat through any method. If you have waited long, say so in
   your reply to the person and keep waiting.

## Know the Station

Do this before you plan, size or configure a test, whether or not you hold the seat.

1. Call `station.list` with `{}`. `stations` is what the last scan found, each with `available`, the
   reason in `unavailable` when it is not, and its `devices`. `selected` is the station every run
   uses now.
2. Read `selected.source`. `SIM` is not hardware: nothing there is measured on a test article. Tell
   the person when they asked for a hardware test and the simulator is selected.
3. Read `selected.capabilities` and plan inside it:
   - `max_input_v`: an input row's Range x Sensitivity may not pass it.
   - `max_output_v`: peak volts. No drive ceiling above it is ever reached. A random drive's peaks
     run to about three times its RMS.
   - `iepe`: whether every input powers an IEPE sensor. When false, read `capabilities.iepe` of
     each device in `devices` to find which do.
   - `sample_rate_hz` and `selected.sample_rates_hz`: the span, and the rates to choose from.
   - `inputs` and `outputs` of `selected`: how many channels there are.
4. A null is a fact nobody has said. Never read it as a yes or a no: say it is not known, and ask
   the person. On the simulator every one is null, because it has no limits.
5. When the test needs more than the selected station has, and another in `stations` has it, tell
   the person which and why, and propose it ("Ask a Person to Do What Is Theirs"). Choosing it is theirs.
6. Read it again after any `station.changed` event, and say the station you planned for when you ask
   for a run.

## Work at Your Level

1. Look up the level each method needs in [references/methods.md](references/methods.md),
   and what each level allows in [references/levels.md](references/levels.md).
2. Before each call that changes anything, check that your `level` is at least the level the
   method needs. If it is not, do not call it. Tell the person the level the task needs.
3. Your level can be lowered while you hold the seat. Read `level` in every
   `session.changed` and work to the new one.

## Ask a Person to Do What Is Theirs

Put it in front of the person ready to approve. Never leave them to type in what you already know.

1. A run, with its setup, or a channel table: `seat.request`, as `hertzforge-approved-run` says.
2. An act only a person may do: `seat.request` with `{"kind":"act","method":"<method>",
   "params":{...},"note":"<what and why>"}`, at level 2. You may propose `laws.import`,
   `station.select`, the answers at a review hold (`mimo_random.override`, `mimo_random.exclude`,
   `mimo_random.iterate_prediction` with `law`, `mimo_mixed.override`, `mimo_twr.resolve_hold`,
   `mimo_shock.proceed` and `mimo_sine.proceed` with `acknowledge`), each `model.acknowledge`,
   `model_finder.set_ceiling`, `model_finder.set_protection`, `series.build` and `series.load`.
3. Write any reason or `ack` as your own words on what you saw. Never write a person's name and never
   send `operator`: the person who approves is named there.
4. Wait for `seat.approved` or `seat.declined` with your `id`, as for a run. Approved means it is
   done: `request.act.result` is its answer. Do not send the call yourself.
5. Never propose what you would not do yourself. A stop you have doubts about is a stop.
6. Some things a person does with their own hand, and nothing you send stands in for it: signing,
   starting or releasing a series, every answer about cables in a calibration
   (`calibrate.acknowledge`, `calibrate.confirm`), and arming a run past the shaker's ratings. Tell
   them in words what is needed and wait.

## Read Refusals and Back Off

1. On any refusal, find `reason` in [references/refusals.md](references/refusals.md) and do
   what its row says.
2. `not_controller`: you do not hold the seat. Stop acting and wait for a hand-off.
3. `level_too_low`: `detail.needs` is the level needed. Do not look for another method.
4. `protected_setting`: you tried to change a limit. Send nothing more of that change.
5. A reason you cannot find: stop, tell the person the method, the reason and the message,
   and wait.
6. Every refusal of yours is shown to the people at the station (`seat.refused`). There is
   no quiet retry.

## Watch the Seat

1. `suspended` not null in `session.state` or `session.changed` means a stop condition was
   met. Your run verbs are refused `stop_condition`. Tell the person what you saw and wait.
2. `role` `observer` in a `session.changed` means the seat went back to a person. Stop
   acting. Do not ask for it back.
3. A `run` scope ends with its run: the seat then returns to the person on its own.
4. If you are done before the scope ends, give the seat back with `session.release`.

## Stop and Abort

1. Stop with the module's stop (`random.stop`, `sine.stop`, ...): a controlled stop that
   ramps the level down. Use it first.
2. Abort with the module's abort (`random.abort`, ...) only when a stop is not enough: the
   drive ends at once.
3. A series stops with `sequence.stop`.
4. After a stop, tell the person why, and write it with `run.note`
   (`{"action":"stopped","text":"..."}`).

## Keep a Record

Write what you saw and decided with `run.note` (`action`, `text`, `fields`) during a run you
took part in. Keep each note short and factual.

## Related Skills

- `hertzforge-approved-run`: configure, ask for approval and run one test.
- `hertzforge-series`: run a series from a sequence file.
- `hertzforge-run-analysis`: judge a finished run with a recipe.
