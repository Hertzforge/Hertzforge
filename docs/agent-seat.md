# The Agent Seat Setting

An AI agent can work the control service as a client of its own, from a separate computer (the
agent box), only if the station's administrator turns the agent seat on. It is off in a fresh
install. This page is for that administrator: where the setting lives, how to change it, and how
the agent box reaches the station. The protocol side is in `schema/PROTOCOL.md`, "Agent Listener".

## Where the Setting Lives

| System | Folder |
|---|---|
| macOS | `/Library/Application Support/Hertzforge/` |
| Windows | `C:\ProgramData\Hertzforge\` |
| Linux | `/etc/hertzforge/` |

| File | What it holds |
|---|---|
| `seat.json` | on or off, the site's ceiling level (0 to 3), the agent listener's address and port, and the installed agent clients (name, certificate fingerprint, own ceiling); readable by every account (mode 0644) |
| `seat_admin_password` | the Argon2id hash of the Hertzforge admin password, readable by root alone (mode 0600); the service only sees that it is there |
| `seat_audit.log` | one line per change, never rewritten: the UTC time, the OS account and the change, separated by tabs; a wrong admin password is a line too |
| `seat_cert.pem`, `seat_key.pem` | the station's self-signed certificate for the agent listener and its key, made at the first `enable` |
| `seat_notify_results.json` | the service's answer to each `test-notify`; made by `test-notify`, owned by the account that ran `sudo` and readable by it alone (mode 0600), written in place by the service |
| `seat_notify_secrets.json` | each notification channel's secrets: a webhook's URL and its header's value, an email account's password; made by `add-notify`, owned by the account that ran `sudo` (as the station key is) and readable by it alone (mode 0600) |

No file is off. The control service reads the setting when it starts and every 2 seconds after,
and honors it only when all of these hold; otherwise the seat is off and the service says why:

- On macOS and Linux, `seat.json` and its folder are owned by root and cannot be written by their
  group or by others, and `seat.json` is a plain file, not a link.
- The admin command writes nothing into a folder that fails these rules, a first password
  included.
- `seat_admin_password`, if there, is owned by root, a plain file, and can be neither read nor
  written by its group or by others.
- The file is complete and has nothing this version does not read (a hash in `seat.json` is
  refused: it belongs in its own file).
- A setting that is on has an admin password file.

On Windows the folder and `seat.json` must be owned by Administrators or SYSTEM, and no entry of
their access lists may let anyone else (Users, Authenticated Users, Everyone, INTERACTIVE or any
single account) write, append, delete, or change the list or the owner; an access list that
cannot be read, or that has an entry of a kind the service does not read, is refused too.
`sds-control seat` gives the folder that owner and list when it makes it: Administrators and
SYSTEM in full, Users to read, nothing inherited from `C:\ProgramData` (which lets Users add files
to its folders). A folder already there that breaks the rule is refused before anything is asked
or changed, and never put right on its own: fix its list, or remove the folder and its files and
start again. `seat_admin_password` has a list of its own, Administrators
and SYSTEM alone: owned by one of them, and no entry may let anyone else read it either.
`sds-control seat` checks that list before every change and refuses to change anything while it
is wrong or cannot be read. The service checks it too when it can read it; when that very list
keeps the service out, the service relies on the admin command's check at each change. The station key there is readable by
Users; on Windows give it a list of its own if other people log in to the station.

No protocol method changes the setting or reads the password hash, and no method reads or writes
anything in the folder, whatever path it is given: the service knows the folder and its files by
what they are, not only by their names, so another path to them (a firmlink such as
`/System/Volumes/Data/Library/...` on macOS, a hard link, a junction, `/dev/fd/...`) is refused as
well; on Windows so is any share or device path (`\\localhost\C$\...`, `\\?\GLOBALROOT\...`).
A plain word with no `/`, `\`, `:` or `.` in it is not looked at; it would reach the folder only
through a link in the service's working folder, which only an administrator can make. Anyone with administrator rights on the station can change the setting,
so the agent box must have no login on the station.

## Changing It

Run `sds-control seat` on the station as an administrator: through `sudo` on macOS and Linux
(`sudo sds-control seat status`), from an administrator prompt on Windows. Every command but
`status` asks for the Hertzforge admin password at the terminal, with no echo. Its arguments are
checked first; on macOS and Linux a change run without `sudo` is refused at once, before any
prompt, and nothing is made or changed.

| Command | What it does |
|---|---|
| `status` | the setting, the installed clients and the station certificate's fingerprint; never the hash |
| `set-password` | the first time, sets the Hertzforge admin password (at least 12 characters, typed twice); after, asks the old one and sets a new one |
| `enable [--listen <address:port>]` | turns the seat on, listening at the address given (or the one set before; at first `127.0.0.1:8794`). The first `enable` makes the station certificate and prints its fingerprint |
| `disable` | turns the seat off: the agent listener closes and every agent connection is dropped at once; a seat an agent held goes back to the person who handed it off, if still connected |
| `set-ceiling <0-3>` | the highest seat level allowed at this site |
| `add-client <name> <sha256 \| cert.pem> [--ceiling <0-3>]` | installs an agent client by its certificate's SHA-256 fingerprint, or by its certificate file; its own ceiling defaults to 0 |
| `remove-client <name>` | removes a client; its connections are dropped at once, and a seat it held goes back to the person who handed it off, if still connected |
| `walk-away <on\|off>` | allows or refuses walk-away hand-offs at this site (off at first) |
| `add-notify <name> webhook [--header <name>] [--events <list>]` | adds a webhook channel: it asks for the URL (HTTPS; plain HTTP only to this computer) and, with `--header`, that header's value |
| `add-notify <name> email --host <host> --from <address> --to <address,...> [--port <n>] [--security starttls\|tls\|none] [--user <account>] [--events <list>]` | adds an email channel over SMTP: STARTTLS (the default, port 587) or TLS (port 465); `none` (port 25) only to this computer. With `--user` it asks for the account's password |
| `remove-notify <name>` | removes a channel and its secrets |
| `test-notify <name>` | asks the running service to send the channel a test message, waits for its answer (at most 90 s) and records whether it was delivered, and when; the seat must be on |

`--events` names what a channel is sent, from `alarm`, `run_end`, `hand_back` and `person`, all
four by default (`schema/PROTOCOL.md`, "Notifications", says when each is sent). A setting holds at
most 8 channels.

Nothing is changed before the admin password is set, and nothing is changed with a wrong one.
Each change writes the whole file anew (a temporary file renamed over it) and adds its line to the
audit file. The service takes up a change within 2 seconds, without a restart: a new address
rebinds the listener; a client that is removed, or installed again under another name or ceiling,
is dropped and reconnects under its new entry.

The station key is readable only by the account that ran `sudo`, which should be the account that
runs Hertzforge; if it is not, give that account the key (`chown`), or the agent listener does not
open and the service says why.

## Notifications and Walk-Away

A walk-away hand-off is a series handed to an agent with no person at the station. The service
refuses it, with the reason named, unless `walk-away on` is set, the setting has a notification
channel that takes both `alarm` and `person` messages, and such a channel's last `test-notify`
was delivered. It is refused too for an agent connected from the station itself (a loopback
address): an agent on the same computer is never for walk-away. Test a channel again after
changing anything at its far end; a failed test counts as none.

The test is sent by the running service, not by the admin command, so it proves that the service
can send (its account, its secrets file, its network). `test-notify` marks the test as requested
in `seat.json`, the service sends it within a few seconds and writes the outcome to
`seat_notify_results.json`, and the command records that outcome as the channel's last test. If
the service does not answer within 90 s (it is not running, or the seat is off), the test is
recorded as failed.

While a walk-away series runs, the service checks before each of its steps that walk-away is
still allowed, that a channel it relies on is still there, and that it is still delivering (not
the last 3 alarm and run-end messages to every such channel failed); otherwise the series stops
there. A series handed off without walk-away needs a person present: when no person's screen
has been connected for 30 s, it stops at its next step. A live run is never aborted for either;
it finishes or stops under its own rules.

The channel's name, kind, host, events and last test are in `seat.json`, readable by every
account; its URL, header value and password are in `seat_notify_secrets.json` only. The service
sends while the seat is on. Each channel has its own queue (64 messages) and sender, so one that
does not answer holds up no other; alarms go first, then requests for a person, then the rest.
A full queue drops its least urgent message, never an alarm while a less urgent one waits. Each
try has a 15 s timeout and a message is tried three times. The service's log names each try by
the channel's name, never a secret; a dropped message, and what is discarded when the seat turns
off, is said in the log, as an event to every screen, and as a note in the live run's log. Nothing
sent to a channel goes into the run records. A person sees the channels (never their secrets) on
the admin page, through `seat.clients`.

Notifications cannot be configured on Windows yet: the secrets file would need an access list
naming the account the control service runs as, and that account cannot be named cleanly there.
`add-notify` and `test-notify` say so and change nothing, so walk-away is refused on a Windows
station.

## A Test Series

Two things are called a series. The one above is a hand-off: an agent runs what it was handed with nobody
at the station. A **test series** is another: tests on one article that a person signs and the rules run
(`docs/series.md`). No agent runs one, whatever it was handed.

| Of a test series, an agent | Methods | It needs |
|---|---|---|
| Reads it, its record and its list, and judges a finished run | `series.status`, `series.read`, `series.record`, `series.list`, `run.judge` | Observe |
| Asks for a stop | `series.stop` | Observe, and no seat |
| Proposes one of a stop's releases, with its reason | `series.propose` | Observe, and no seat |
| Never builds, loads, signs, declines, starts, releases or puts one down, and never puts a proposal aside | `series.build`, `series.load`, `series.sign`, `series.decline`, `series.start`, `series.release`, `series.unload`, `series.put_aside` | No level gives these: each is refused `person_only` |

A proposal releases nothing until a person takes it. An agent cannot sign, and it cannot give the name that
closes a hold on an article model: that name is a person's, typed for that hold, and
`mimo_random.model.acknowledge` is a person's alone too. While a test series runs, whatever else an agent
sends that would move the station is refused `series_running`.

## The Agent Box

The agent box needs a certificate of its own and the station certificate's fingerprint:

1. On the agent box, make a key and a self-signed certificate for it, by any tool, and keep the
   key there. Give the administrator the certificate file (or its SHA-256 fingerprint). The
   listener takes an X.509 version 3 certificate. This makes one, on a Mac as it comes too:

   ```
   openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 \
       -subj "/CN=agent box" -addext "basicConstraints=critical,CA:FALSE" \
       -keyout agent_key.pem -out agent_cert.pem
   ```

   Keep `-addext`: without it the `openssl` of a Mac makes a version 1 certificate, which `add-client`
   refuses when it is given the file. A fingerprint does not show the version, and the agent is then
   turned away as it connects.
2. On the station, `sudo sds-control seat add-client "<name>" <its cert.pem> --ceiling <n>`.
3. Give the agent box the station's fingerprint from `sds-control seat status`. The agent box
   checks the station by that fingerprint, not by a name or an authority.
4. The agent box connects to `wss://<listen address>/` with TLS 1.3 and its certificate. The
   service answers with the same `hello` as on the people's listener.
5. The person at the station hands the seat to the agent.

Every agent needs a connection to the control service open to be handed the seat, one that only works
on the analysis service too: over MCP, the adapter started with `--service control`. Without it the
hand-off is refused `agent_not_connected`. To raise an agent's level, the person takes the seat back
first and then hands it off again at the new level. The agent's open project is kept.

An agent can write a channel table, and a person only verifies it. The agent sends the whole table in
its request (`seat.request`), by itself or with the runs that use it; the approval screen shows each
row that differs, old against new, with sensitivity, polarity, input, limits and aborts marked. Approve
applies that exact table, and nothing has to be loaded by hand. A table changed by anyone in the
meantime is refused, and the agent asks again. The run's log names who sent the table and who verified it.

An agent may change a setup within the protected settings. For anything else, the first setup of a test
module at a station included, it sends the setup in its request to run (`seat.request` with `config`):
once a person approves it, the agent configures exactly that setup, and nobody types it in again.

Every request to run shows what the setup's own check warns of, whoever made the setup. A run that goes
above its test spec says so there, and approving it is the confirmation: the agent may then start it. A
run past the shaker's ratings is different. An agent can never accept that; a person takes the seat back
and arms the run themselves.

An agent may also propose what only a person may do: importing a control law, choosing the station,
answering a review hold, going on with a stored model whose check changed, Model Finder's ceiling and
protections, and building or loading a test series. The approval screen shows the act with each of its
settings, and Approve carries it out as the person's own act, with nothing to enter again. Signing,
starting and releasing a series stay with the person.

In a calibration, the acknowledgment, each connection and the corrections are a person's word alone. While
an agent runs the calibration, a person gives them from the Calibrate screen without taking the seat back.

The listener speaks TLS 1.3 alone, with a client certificate required. A certificate is accepted
by its fingerprint alone; its names and dates are not read, so the control service goes on taking a
certificate that has expired until its client is removed. The analysis service does not (below). The key exchange is the classical
one (X25519 and the NIST curves), with no post-quantum exchange.

From Python, the client library and `hertzforge client` connect as an agent box with `cert`,
`key` and `server_cert` (`docs/client.md`, "The Agent Seat"). Their end-to-end test runs against
`seat_test_service`, an example of the `sds-control` package that reads its seat setting from a
folder the test names. It exists for that test alone: it is never installed or shipped, and no
package, installer or desktop build carries it.

## The Analysis Service

The analysis service reads the same setting file, by the same rules, and never writes it. While
the seat is on it listens for agents on the setting's `listen` host at the next port (`8795`
when `listen` is `127.0.0.1:8794`), with TLS 1.3, the station's certificate and the same
installed clients. The agent box connects there for analysis, such as a recipe's verdict on a
run folder (`schema/PROTOCOL.md`, "Recipes"). As on the control service, an agent that does
not hold the seat may only read: the analysis service asks the control service on this computer
who holds it, and an agent holding it works at the lowest of its own ceiling, the site's and the
level it was handed. Observe reads, Plan works on its own scratch project, Prepare may write
files. While the control service cannot be reached, an agent may read and plan but not write. A
few requests (printing or issuing a report, deleting a run, the system's file dialog) are a
person's alone. An agent names files only inside the data folder, to read or to write, and nothing
there that a person did or set at the station: the records of a person's saves, the copies of work
not saved, and the station's recipes, report templates, calibration records, sensor library, channel
table and laws, in any case of letters and with any dots or spaces after a name. A request that adds
an ending to a path is checked again on the path it writes. The control service refuses the same names, to read or to write (`station_folder`);
its laws and tables are reached by the requests made for them. Nor does an agent save over a
project file that a person has open or saved last here (`persons_file`): it saves under another name. What an agent changes and does not
save is offered to the person as that agent's changes, to restore or to discard. Turning the seat
off closes this listener too; removing a client closes its connections here as well.

What an agent accepts, discards or approves in a report, and each entry it makes in a run log beside the
author it types, is recorded there with its client's name and the level it worked at (`schema/PROTOCOL.md`, "Methods"). The name is the one the client was installed under,
found by its certificate; the agent cannot give another. It says which client acted, not which
model or person was behind it.

The station's own listener (loopback, `ws://127.0.0.1:8791/`) asks for no certificate and is trusted
as the person at the station. Any program on that computer can connect to it, so what arrives there is
written as done "at the station, not named", which is all that is known. An agent, on the station's own
computer too, must connect to the agent listener with its certificate to be recorded as an agent. The
MCP adapter connects no other way; a script written with the Python client can, and must not.

It verifies the client certificate with pyOpenSSL, since Python's own TLS cannot accept a
certificate by its fingerprint alone. Unlike the control service, it also reads the dates: a
certificate that has expired, or that is not valid yet by this computer's clock, is refused, and the
service's log says between which dates it holds. The Python client says so of its own certificate.
Make a new one and install it with `add-client`; give it a life that suits the site, since `openssl
req` makes one for 30 days unless told otherwise. The station certificate made by the first `enable`
is valid to the year 4096 and is not renewed.

An agent that is to write is asked for twice whether it holds the seat: when its request arrives, and
again when its work begins and as each file is about to take its place. A request that waited while a
person took the seat back writes nothing and is refused. On Windows the analysis service does not yet read the
folder's access list, so it does not honor the setting and never listens for agents there.

## In the Run Records

Every run's log names the setting in force when it started, and each change made while it runs:
on or off, the site's ceiling and how many clients are installed (never a fingerprint or the hash). A screen connected to the service is
told of each change it reads (`seat.setting`, and `session.changed` with the seat's on or off and
its ceiling). The audit file is the record of who changed what.
