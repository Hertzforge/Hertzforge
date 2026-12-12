---
name: hertzforge-station-agent
description: Work a Hertzforge vibration and shock test station as an agent client through its agent seat. Use before any call to a Hertzforge control service (tools such as session_state, seat_request or random_state), and whenever a call is refused. Covers connecting, the seat levels, waiting for a person to hand you the seat, reading refusals and backing off, and stopping or aborting a run.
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
   stop and ask the person.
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

## Work at Your Level

1. Look up the level each method needs in [references/methods.md](references/methods.md),
   and what each level allows in [references/levels.md](references/levels.md).
2. Before each call that changes anything, check that your `level` is at least the level the
   method needs. If it is not, do not call it. Tell the person the level the task needs.
3. Your level can be lowered while you hold the seat. Read `level` in every
   `session.changed` and work to the new one.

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
