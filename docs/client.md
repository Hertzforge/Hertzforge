# The Command-Line Client and the Python Library

`hertzforge client` and the `hertzforge.client` package reach the control service and the
analysis service over the same `sds/1` protocol the interface uses (`schema/PROTOCOL.md`).
Anything the interface can ask a service, a script can ask too: every control method, and
every analysis operation by name.

| Service | Default address |
|---|---|
| control | `ws://127.0.0.1:8792/` |
| analysis | `ws://127.0.0.1:8791/` |

## The Library

```python
from hertzforge.client import SyncClient, ServiceError

with SyncClient('ws://127.0.0.1:8792/', service='control') as station:
    print(station.hello.version, station.hello.interface)   # interface: None when not sent
    station.claim('Fatigue script')                          # take control
    station.call('station.select', {'kind': 'sim'})
    try:
        station.call('random.start')
    except ServiceError as error:
        print(error.code, error.reason, error.message, error.detail)
```

`SyncClient` blocks; `Client` is the same thing for `asyncio`:

```python
import asyncio
from hertzforge.client import Client, run_module

async def main():
    async with Client() as station:                 # the control service on this computer
        await station.claim('Fatigue script')
        result = await run_module(station, 'random', setup, proceed=True)
        print(result['end']['outcome'], result['outcome']['all_within'])

asyncio.run(main())
```

What a connection does:

- **Greeting.** The server sends `hello` first. The client accepts only `protocol` `sds/1`
  exactly, and with `service=` only that service. `hello.interface` is the interface version
  when the service sends one.
- **Calls.** `call(method, params)` returns the response's `result`. Responses are matched to
  requests by id, so calls may run at once (`asyncio.gather`). Params holding numpy arrays go
  as a binary frame, and arrays in a response come back as read-only numpy arrays, through the
  analysis service's own frame codec. Each call waits 120 s by default (`timeout=`).
- **Errors.** An error response raises `ServiceError` with `code`, `reason` (the name to branch
  on), `message` (the words to show) and `detail`. A service that cannot be reached, does not
  greet as `sds/1`, or goes while a call waits raises `ConnectionProblem`.
- **Events.** `events('random.state', 'session.*')` is an iterator over the events whose topics
  match (shell patterns; none given matches all). `on(topic, function)` calls a function for
  each. Subscribe before the call that causes the events. A stream that is not read keeps the
  latest 1000 and counts what it dropped.
- **Heartbeat.** The services ping each connection. The WebSocket library answers those pings
  itself, so nothing is needed from a script.
- **Control.** `session_state()`, `claim(name)` and `release()`. A claim keeps the lease the
  service gives; after a dropped connection, `reconnect()` claims again with it, which resumes
  control within the service's timeout (30 s). Closing the connection gives control back.

### Running a Test

`run_module(client, module, setup, proceed=False)` (and `SyncClient.run`) configures a control
module with its setup, starts it, follows its state to the end, and answers with the end, the
pre-run checks, the run folder and the outcome summary. `module` is the name a run's record
gives its test: `random`, `sine`, `mixed`, `classical_shock`, `srs`, `twr`, `explorer`,
`recorder`, `playback`, `modal_test`, `mimo_random`, `mimo_sine`, `mimo_shock`, `mimo_twr` or
`mimo_mixed`. The connection must hold control.

A run set to hold for review stops after its identification with the pre-run checks in
`checks`. With `proceed=True` the run goes on; without it, `run_module` answers there with
`held` true, and the run waits for whoever holds control to proceed. Closing the connection
gives control back; if no client takes control within the service's timeout (`timeout_s` of
`session.state`, 30 s by default), the service ends the run with its controlled stop
(`safe_stop`).

The outcome summary is read from the run folder's `end.json` (`docs/run-folder.md`, "The
Outcome"), with `outcome_from` `end.json`, when the folder is on the computer the script runs on.
Otherwise the client asks the service, which reads it on the station (`run.outcome`), and
`outcome_from` is `run.outcome`. From a service without that method `outcome` is null and
`outcome_from` is `unreachable`, and `end` still says how the run ended.

### Analysis Operations

```python
with SyncClient('ws://127.0.0.1:8791/', service='analysis') as analysis:
    operations = analysis.catalog()          # every operation's descriptor
    analysis.call('project.open', {'path': '/data/plate.hforge'})
    result = analysis.run_op('project.time_statistics', {})
    analysis.call('project.save', {'path': '/data/plate-checked.hforge'})
```

Each connection to the analysis service has its own project, so a series of operations on one
project runs on one connection.

### TLS

For a listener that speaks TLS (`wss://`) and asks for a client certificate:

```python
station = SyncClient('wss://192.0.2.10:8794/', cert='agent.pem', key='agent.key',
                     server_cert='station.pem')
```

`server_cert` pins the listener's certificate: it is the only one trusted, and the client
checks after the handshake that the certificate presented is that one. Host names are not
checked against a pinned certificate. `tls_context(cert, key, server_cert)` builds the same
TLS 1.3 context to pass as `ssl=`.

### The Agent Seat

On a station with the agent seat on (`docs/agent-seat.md`), an agent client connects to the
agent listener over TLS with its installed certificate, and a person hands it the seat; it never
claims the seat itself. The methods are the protocol description's "Agent Seat" and
"Approvals", with the params it names:

| Method | Sent by | Sends |
|---|---|---|
| `seat_hand_off(to, level, scope, stop_on=None)` | the person holding the seat | `seat.hand_off` |
| `seat_take_back(name=None)` | any person, while an agent holds the seat; keeps the lease, as `claim` does | `seat.take_back` |
| `seat_request(module, config=None, note=None)`, `seat_request(runs=[...], note=None)` | the agent, at level 3: a run, or a series | `seat.request` |
| `seat_request(table={"revision", "channels"}, note=None)` | the agent, at level 2: a channel table for a person to verify, which applies it; `table` goes with a run or a series too | `seat.request` |
| `seat_approve(request_id)`, `seat_decline(request_id, reason=None)`, `seat_why(request_id, question)` | a person | `seat.approve`, `seat.decline`, `seat.why` |
| `seat_answer(request_id, text)` | the agent | `seat.answer` |
| `seat_setup_ready(ready=True)` | a person: Gate 2, "Setup is ready" | `seat.setup_ready` |
| `run_outcome(module)` | anyone: the module's last run, as the station reads its record | `run.outcome` |
| `run_judge(module=, folder=, parameters=)` | anyone: one finished run against its pass conditions (`docs/series.md`, "Judging a Run") | `run.judge` |
| `series_list()` | anyone: the test series prepared here, and those loaded before | `series.list` |
| `series_read(test=None)` | anyone: the test series run by rules, whole, or one test's curves | `series.read` |
| `series_propose(choice, reason)` | the agent: how it would release the stop; a person decides | `series.propose` |

An agent's start needs a person's approval of that run, on the setup the person saw: the agent
asks (`seat_request`), a person sets Gate 2 and approves, and the agent then runs, for example
with `run_module` or `hertzforge client run --no-claim`. Any other station answers
`unknown_method`. Approvals belong to one hand-off of one connection, so the request and the run
go on the same connection: `run_approved(client, module, setup)` does the whole of it (it waits
for the seat with `wait_for_seat`, asks and waits for the answer with `request_approval`, then
runs), raising `NotApproved` (`reason` `declined` or `void`) when the request is not approved.
`run_module`'s `proceed` may be a function of the client and the held state that decides at the
review hold.

The repository's end-to-end test of this path (`tests/test_client_agent_seat.py`) runs against
`seat_test_service`, an example of the `sds-control` package that serves a seat setting from a
folder the test names. It is for tests only: it is never installed or shipped, and no package,
installer or desktop build carries it. The test is skipped when the example is not built
(`cargo build -p sds-control --examples`).

## The Command Line

```
hertzforge client [--service control|analysis] [--url URL] [--cert PEM --key PEM --server-cert PEM]
                  [--timeout S] [--name NAME] [--text] [--arrays summary|full] COMMAND ...
```

| Command | What it does |
|---|---|
| `state` | The service's `hello`, and on the control service who holds control |
| `call METHOD [--params JSON\|@file] [--claim]` | One request; `--claim` takes control first on the same connection |
| `batch [FILE] [--claim] [--keep-going]` | One request per line (`{"method","params"}`), all on one connection, one answer per line |
| `watch [TOPIC...] [--count N] [--seconds S]` | Events as they come, one JSON object per line |
| `claim [--lease L] [--seconds S]` | Take control and hold it while the command runs, writing each `session.changed` |
| `release [--lease L]` | Give control back; with the lease of a holder that dropped, resume it and release it |
| `run MODULE --setup FILE [--proceed] [--no-claim] [--seat-wait S] [--run-timeout S]` | Configure, start, follow to the end and write the outcome |
| `run MODULE --setup FILE --request [--note TEXT] [--approval-wait S] ...` | An agent client's whole approved test on one connection: wait for the seat, ask a person to approve the run, wait for the approval, then run it |
| `ops` | The analysis service's operations |
| `op OP [--params JSON\|@file] [--preview]` | Run one analysis operation |
| `mcp [--only PATTERN] [--interface FILE] [--log FILE]` | Serve the control service's methods as MCP tools over stdio (below) |

Output is JSON for programs: one document per command, one line per answer for `batch` and per
event for `watch`. `--text` writes lines for people. Arrays are written as their dtype and shape
unless `--arrays full` asks for their values. Control belongs to a connection, and each command
is a connection of its own, so a command that changes the station claims control itself
(`--claim`, or `run`), and control is free again when it ends.

```
$ hertzforge client --text state
control service 0.1.46 at ws://127.0.0.1:8792/, sds/1
control: nobody

$ hertzforge client call station.select --params '{"kind": "sim"}' --claim
$ hertzforge client --text run random --setup random.json --proceed
r-0002: running (sysid)
r-0002: review (awaiting_review)
r-0002: running (engaged)
r-0002: running (full_level)
r-0002: stopping (ramping_down)
r-0002: finished (stopped)
pre-run check drive_headroom (info): The identification predicts a full-level drive of 6.31 V rms, 10.0 dB under the drive ceiling of 20.0 V rms.
random r-0002: completed: Test complete: 1 s held at full level.
against its tolerances: all within; the spectra kept at full level, loop 15, record 1 of control_psd

$ hertzforge client watch 'random.state' 'session.*' --count 10
$ hertzforge client --service analysis --text ops
```

`run` claims control unless `--no-claim`, which waits up to `--seat-wait` seconds for the seat
to be handed to its connection. Without `--proceed` it stops at the review hold, the run held,
and exits 5.

`run --request` is for an agent client: it waits for the seat as `--no-claim` does, asks a person
to approve a run of the module on the setup (`seat.request`, with `--note`), waits up to
`--approval-wait` seconds for the approval, and then runs it, all on its one connection. JSON
output adds the approved `request`. A request declined, or voided before the run starts (the
setup, the table or the station changed, or the hand-off ended, a take-back included, even
between the approval and the start), exits 7.

A `run` that ends with its run still live (held at review, exit 5; `--run-timeout` passed, exit
6; interrupted, 130) does not stop the run, but it closes its connection, and a clean close
gives control back. Unless a client takes control within the service's timeout (`timeout_s` of
`session.state`, 30 s by default), the service then ends the run with its controlled stop,
outcome `safe_stop`. The command says so, with the timeout the service gave, and in JSON adds
`left_running` (`orphan_timeout_s`, `message`) to a held run's result. To keep a run held for a
person, hold control from a connection that stays open (`claim`, or the library).

### Exit Status

| Status | Meaning |
|---|---|
| 0 | Done; for `run`, the run ended `completed` |
| 1 | The service answered with an error, written as `{"error": {"code","reason","message","detail","method"}}` (to standard error with `--text`) |
| 2 | The command line was wrong |
| 3 | The service could not be reached, did not greet as `sds/1`, or the connection was lost |
| 4 | `run`: the run ended other than `completed` |
| 5 | `run`: the run is held at the review hold |
| 6 | No answer in time, or the seat was not handed over in time, or (`run --request`) the request was not answered in time |
| 7 | `run --request`: the request was declined, or voided before the run started |
| 130 | Interrupted |

## The MCP Adapter

For an agent host that speaks the Model Context Protocol, `hertzforge client mcp` serves the
control service's methods as MCP tools over its standard input and output (the stdio transport;
there is no network transport). It is a thin layer on the library and needs the MCP SDK, an
optional extra: `pip install 'hertzforge[mcp]'`. It needs the SDK's 2.x server API and refuses
to start (exit 2) with an SDK older than 2.3.

```
hertzforge client --url wss://<station>:8794/ --cert agent_cert.pem --key agent_key.pem \
                  --server-cert station_cert.pem mcp
```

The address and certificates may come from the environment instead (`HERTZFORGE_URL`,
`HERTZFORGE_CLIENT_CERT`, `HERTZFORGE_CLIENT_KEY`, `HERTZFORGE_SERVER_CERT`); `python -m
hertzforge.mcp` takes the same options. The adapter acts for an agent, so it connects only to the
agent listener: without a `wss://` address and this client's certificate and key it refuses to
start (exit 2). It never falls back on the people's listener, where it would hold a person's seat.

- **Tools.** One per method of the protocol description (`schema/interface.json`), made when the
  adapter starts, so they follow the service with no list kept by hand. A tool's name is the
  method's with `_` for `.` (`random.state` is `random_state`); its input schema is the method's
  params definition from `schema/protocol.schema.json`, always an object at the top: a definition
  with alternative forms (`oneOf` at its top, such as `random.level`'s `delta_db` or `to_db`) has
  the forms' members merged and the forms named in the description, and the service still checks
  the call against the whole definition. Its description gives the method's class, the lowest
  seat level it needs and whether it is a person's alone. `--only PATTERN` (repeatable, such as
  `random.*`) lists fewer. The description is found at `--interface` or `HERTZFORGE_INTERFACE`,
  else in the checkout's `schema/`, else in the copy an installed package carries.
- **Calls.** A tool call sends its method with the arguments as params and answers the result as
  JSON; an error answer is the service's error, the call marked as an error. The adapter holds one
  connection while it runs, so a person can hand the seat to it and its approvals stay its own.
  Handed the seat, it learns the seat's lease (`session.claim` while holding it); when the
  connection drops it opens it again at once and resumes the seat with that lease, within the
  service's timeout, with no tool call needed.
- **Events.** One tool of the adapter's own, `events_read` (`since`, `topics`, `wait_s` up to
  60 s), answers the events the connection has received, numbered by the adapter, so an agent
  sees a person's approval or a run's end. Live data (`*.live`, `*.data`) is kept apart, the last
  100, so it never pushes out the last 1000 of the other events.
- **Transcript.** `--log FILE` appends every call, answer and event, one JSON object per line
  with the time. Leases and other secrets are written as `[redacted]`, live data only as counts by
  topic, and the file moves to `FILE.1` once it reaches 16 MB.

- **The analysis service.** With `--service analysis` (before `mcp`, or on `python -m
  hertzforge.mcp`) and the analysis service's agent address, one port up, the tools are that
  service's requests that an agent may send. `op_run` runs every operation. There is no seat to
  claim there: the service follows the one held on the control service. The open project lives on
  the connection, so one not saved is gone when the connection drops (`docs/specify-agents.md`).

Its standard output is the MCP channel; it says what goes wrong on its standard error.

### Skills

The adapter also serves an agent playbook, the skills in the repository's `skills/` folder, over
the MCP skills extension (`io.modelcontextprotocol/skills`), read-only. Each skill is a
`SKILL.md` in the Agent Skills format with the reference files it points to:

| Skill | For |
|---|---|
| `hertzforge-station-agent` | connecting, the seat levels, waiting for a hand-off, reading refusals and backing off, stop and abort |
| `hertzforge-approved-run` | configure, ask for approval, Setup is ready, the review hold, `run.outcome` |
| `hertzforge-series` | sequence files, person and confirm steps, instruments, the walk-away rules |
| `hertzforge-run-analysis` | judging a finished run with a recipe and reporting the verdict |
| `hertzforge-specify` | deriving a test specification from measured data, for a person to approve and issue |

The adapter declares the extension in its capabilities and answers `skills/list` and
`skills/get`: each skill's entry carries its frontmatter as written and every file's
`skill://<skill>/<path>` URI, size and SHA-256 digest. Each file is a resource, read with
`resources/read`; the files are read once when the adapter starts, so what it serves is what
the digests describe. The server's instructions point to `hertzforge-station-agent` first. No
skill carries `allowed-tools`, and nothing relies on it. The skills are found at
`HERTZFORGE_SKILLS`, else in the checkout's `skills/`, else in the copy an installed package
carries; with none, the adapter serves no skills and does not declare the extension.

A host without the extension can install the skills as plain Agent Skills by copying the
folders into its skills folder. The level table, the refusal reasons and the methods each
level opens are written from `schema/interface.json` by `tools/make_skills.py`, and a test
fails when they are stale.

## The Reference Client

`tools/reference_client/` is a scripted agent client with no model: it waits for the seat, asks
for a Random run and waits for a person's approval, proceeds at the review hold only when the
identification's coherence reaches a threshold (otherwise it stops the run there), and reads the
outcome. It connects only to the agent listener, and runs only a Random setup with the review hold
on. It ships as a separate
optional download, not in the station installer; its `README.md` says how to run it.
