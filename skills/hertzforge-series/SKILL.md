---
name: hertzforge-series
description: Run a series of tests on a Hertzforge station from a sequence file as an agent client. Load and validate the sequence, ask a person to approve the whole series, start it, follow its person steps, confirm steps and instrument steps, and stop it when anything goes wrong. Covers the walk-away rules, and reading, judging and proposing in a test series the station runs by rules. Use when a person hands you the seat for a series.
license: MIT
compatibility: A Hertzforge station with its agent seat turned on, reached through the Hertzforge MCP adapter (hertzforge client mcp) or the hertzforge Python client on the agent listener.
---

# Run a Series

Read the `hertzforge-station-agent` skill first: its hard rules hold here, and so does "Know the
Station", for every test in the series. The sequence file's
steps are in [references/sequence-file.md](references/sequence-file.md). On any refusal, find
its reason in [references/refusals.md](references/refusals.md).

## Hard Rules

1. The series runs only the sequence a person approved. Never edit it after the approval.
   Loading any other sequence voids the approval.
2. Never start a run of the series yourself. The series starts its runs. Your own start is
   refused `sequence_bound`.
3. Never change a limit, an instrument bound or a confirm step's limits.
4. A series stops itself on a warning, a failed step, a run that ends other than completed,
   or a lost seat. Never start it again on your own. Tell the person.
5. Never act on an instrument outside the series unless the person asks you to.

## 1. Check the Seat

1. Call `session.state`. You need `holder_kind` `agent`, `level` 3 and `scope` `series` (or
   `until_taken_back`).
2. `walk_away` true means no person is at the station. Then every problem is reported by the
   station's notifications, and you never wait on a person in the room.

## 2. Load and Check the Sequence

1. Check it first, changing nothing: `sequence.validate` with `{"path":"..."}` (a file inside
   the data folder ending `.hfseq.json`) or `{"sequence":{...}}`.
2. `valid` false: stop. Report each problem (`step`, `reason`, `message`) to the person.
3. Load it: `sequence.load` with the same source. Keep its `digest`.
4. Read the instruments it uses with `instrument.list`. Any entry in `problems`, or a limit
   that cannot be read: stop and tell the person.

## 3. Ask for the Series

1. Call `seat.request` with `{"kind":"series","sequence":true,"note":"<one line>"}`. It binds
   the loaded sequence's digest.
2. Wait as for one run: `events_read` with topics `seat.approved`, `seat.declined`,
   `seat.approval_void`, `seat.why` and `session.changed`. Answer a `seat.why` with
   `seat.answer`.
3. Declined or void: do not start. Tell the person.

## 4. Start and Follow

1. Call `sequence.start` with `{}` once.
2. Follow it with `events_read`, topics `sequence.changed`, `seat.setup_ready`,
   `instrument.limit`, `seat.attention` and `session.changed`, or call `sequence.status`.
3. `state` `waiting_for_person`: a person step asks a person to do something. Wait. Only a
   person's "Setup is ready" ends the wait. Never try to end it yourself.
4. A run step configures, starts, proceeds from its review hold and waits for its end, all on
   its own. Do not send the module's verbs while the series runs.
5. A confirm step runs a recipe on the run before it. Its verdict is the analysis service's.
   A `fail` or `not_judged` fails the step and stops the series.

## 5. When It Stops

1. `state` `completed`: report each step's `outcome` and the series' `log` file.
2. `state` `stopped`: report `stop_reason` as it is. Leave the station as it is.
3. A run left at its review hold by the series is the person's to decide. Do not proceed it.
4. To stop the series yourself, call `sequence.stop`. To stop a live run too, call the
   module's stop (`random.stop`, ...).

## A Series Run by Rules

A test series (`series.*`) is another thing from a sequence: a person signs it twice, and the
station's own rules carry it out. You need no approval in it, and you start nothing in it.

1. Read it at any level: `series.status` (where it is), `series.record` (every decision, with its
   rule), `series.read` (the series whole, with every stop and how it was released) and
   `series.read` with `{"test":"..."}` (that test's reference as issued and as tailored).
2. `run.judge` judges one finished run against pass conditions, in a series or out of one. It
   reads the record and changes nothing. `not_judged` is not a pass.
3. When `state` is `stopped` and you know why, you may propose one of `stop.choices`:
   `series.propose` with `{"choice":"...","reason":"<what you saw and why it bears on this>"}`.
   It releases nothing. A person takes it or puts it aside. Then wait.
4. `series.stop` stops it, at any level. It can be resumed, by a person.
5. Never send `series.build`, `series.load`, `series.sign`, `series.decline`, `series.start`,
   `series.release`, `series.unload` or `series.put_aside`. They are a person's, and each is refused `person_only`.

## Walk-Away Rules

- Without walk-away, a person must be connected. After 30 s with none, the series stops at its
  next step, and a start is refused `person_absent`.
- With walk-away, the station's notification channel must keep delivering. When it does not,
  the series stops at its next step, and a start is refused `walk_away_lapsed`.
- A live run is never aborted for these. It finishes or stops under its own rules.
- After either stop, wait for a person. Never start the series again on your own.

## Instruments

- `instrument.list` and `instrument.read` only read: use them any time.
- `instrument.action` sends a command. Leave it to the series unless the person asks.
- An `instrument.limit` event means a reading crossed its limit, and the station is stopping
  every live run. Tell the person. Start nothing until it clears.
