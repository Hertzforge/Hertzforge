---
name: hertzforge-approved-run
description: Run one approved test on a Hertzforge station as an agent client. Configure the setup, ask a person to approve it, wait for Setup is ready and the approval, start, decide at the review hold, and read how the run ended with run.outcome. Use when a person has handed you the seat at the run level and asked you to run a test.
license: MIT
compatibility: A Hertzforge station with its agent seat turned on, reached through the Hertzforge MCP adapter (hertzforge client mcp) or the hertzforge Python client on the agent listener.
---

# Request and Run an Approved Test

Read the `hertzforge-station-agent` skill first: its hard rules hold here. The steps below use
Random (`random.*`); every module's verbs are in [references/modules.md](references/modules.md).
On any refusal, find its reason in [references/refusals.md](references/refusals.md).

## Hard Rules

1. A start needs a person's approval of that run, on the setup the person saw. Never start
   without one, and never work around a refusal of a start.
2. Never change a limit or a protection in the setup you were given.
3. After the approval, configure nothing. Any other setup voids the approval.
4. Stop on any warning unless a person has told you to go on.
5. Never write the verdict yourself. Report what `run.outcome` says.

## 1. Check the Seat

1. Call `session.state`. You need `role` `controller`, `holder_kind` `agent` and `level` 3.
2. Level 2 lets you configure but not ask or start. Tell the person and stop there.
3. Call `random.state`. If a run is live (`state` is `armed`, `running`, `review` or
   `stopping`), do not configure. Tell the person.

4. Call `station.list` and read `selected`: the station this run will use and its `capabilities`
   ("Know the Station" in `hertzforge-station-agent`). If the setup asks for more than it has, do not
   configure. Tell the person what does not fit, and which station in the list would fit it.

## 2. Configure

1. Check the setup first: `random.configure` with `{"config":{...},"dry_run":true}`.
2. Read the answer's `errors` and `warnings`. Any error: stop and report it. Any warning: stop
   and tell the person; go on only if the person says so.
3. Configure it: `random.configure` with `{"config":{...}}`, the same setup.
4. A refusal `protected_setting` means the setup changes a limit, or is the first one for this
   test at the station. Never edit the setup to get past it. Go to step 3 and send the setup in
   the request; configure it after the approval.

## 3. Ask for the Run

1. Call `seat.request` with `{"kind":"run","module":"random","note":"<one line: what and
   why>"}`. It binds the setup configured now. Keep the request's `id`.
   - A setup the service refused as `protected_setting`: add `"config":{...}`, the whole setup, and
     say in `note` which limits change and why. The person sees each one, old and new.
   - Read `runs[0].checks` in the answer: its `warnings` and `errors` are what the person is shown.
     `errors` means the setup cannot be used: tell the person, and ask again with one that can.
   - A level or a scale above the test spec: say so in `note`. The person who approves it confirms it,
     and your start then goes ahead. Never send `above_spec_confirmed`.
   - A channel table to change: add `"table":{"revision":<from channels.get>,"channels":[...]}`, every
     row, and `"config"` too. Approval applies that table; the person loads nothing. For a table with
     no run, send `{"kind":"table","table":{...}}` (level 2).
2. Wait with `events_read`, topics `seat.approved`, `seat.declined`, `seat.approval_void`,
   `seat.why` and `session.changed`, `wait_s` 60, repeating from `next`.
3. A person sets "Setup is ready" (`seat.setup_ready`) before approving. That is their word
   that the fixture, cables and amplifier are ready. You never set it and never ask for it
   by a method.
4. `seat.why` with your `id`: answer the question plainly with `seat.answer`
   `{"id":"...","text":"..."}`.
5. `seat.declined`: do not start. Do not ask again unless the person asks you to.
6. `seat.approval_void`: the setup, the table, the station or the seat changed. Do not start.
   Tell the person. Begin again at step 1 only if the person asks.
7. `seat.approved` with your `id`: when the request carried a `config`, configure exactly that setup
   now (`random.configure`). Then go on to step 4.

## 4. Start

1. Call `random.start` with `{}`. It arms and starts, and it uses the approval.
2. Send it once. A refusal is an answer: read its row in
   [references/refusals.md](references/refusals.md).
3. `feasibility_exceeded`: the run asks for more than the shaker is rated for. Never send
   `override_ack`. Tell the person what exceeds what: only they can accept it, by taking the seat back
   and arming the run.
4. `start_pending`: the station is being made ready. Do not send it again. Read
   `random.state` after a few seconds.
5. `instrument_limit` or `instrument_limits_not_live`: an instrument limit stands. Do not
   start. Tell the person.

## 5. Follow the Run

1. Watch with `events_read`, topics `random.state`, `session.changed`, `seat.attention` and
   `instrument.limit`, or call `random.state`.
2. `alarm` true, an `instrument.limit` event, a `seat.attention` event, or anything you do not
   understand: stop the run with `random.stop` and tell the person.

## 6. Decide at the Review Hold

The run holds after system identification when the setup asks for it (`state` `review`,
`phase` `awaiting_review`). Nothing drives at test level until you proceed.

1. Read `random.state`: `feasibility.verdict` and `feasibility.checks`.
2. Proceed with `random.proceed` only when the verdict is `pass` and no check warns.
3. Otherwise do not proceed. Write a `run.note` saying what you saw. Then stop the run with
   `random.stop`, unless the person told you to leave it at the hold for them.
4. A refusal `stop_condition` here means the hand-off stops you at holds. Leave the run as it
   is and tell the person.
5. Never send changed terms at a hold (`hold_change`). Propose them with `seat.request`, kind `act`,
   when they are what the test needs.

## 7. Read the Outcome

1. When `random.state` shows `state` `finished`, call `run.outcome` with
   `{"module":"random"}`. Repeat until `complete` is true.
2. Report from `end`: its `outcome.reason` (`completed`, `stop`, `abort`, `protection`,
   `safe_stop`, `fault`, `not_started`), `outcome.all_within` and `outcome.judged_on`, and the
   run `folder`.
3. Say "within its tolerances" only when `reason` is `completed` and `all_within` is true.
   Otherwise give the reason and the message as they are.
4. Write a `run.note` with what you decided and why, once `complete` is true.
5. A `run` scope hand-off ends with the run. The seat goes back to the person.
