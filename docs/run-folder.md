# The Run Folder

A control run is kept on disk as a run folder: one folder per run, written by the
control service while the run goes, that needs no other file and no running
service to be read. The analysis side converts it into an ordinary project file
(`hertzforge convert-run FOLDER`, or open the folder or its `run.json`), so a
finished run reaches every analysis tool with its channel table, its setup, its
log and its measurements. Every control module writes one for every run: the
Random, MIMO Random, Sine, Mixed Mode, Classical Shock, SRS shock, MIMO Shock
and TWR modules, Explorer, Playback and the Recorder.

The exact form is the reader's, `hertzforge.io.run_folder`; the conversion is
`hertzforge.io.run_convert`, described in `docs/hforge-format.md` ("Run Folders
and Their Conversion"). This guide says what is in a folder and the rules it is
written by.

## Where It Goes

Under the service's data folder: the folder `HERTZFORGE_DATA_ROOT` names, or
`Hertzforge_Data` in the home folder. The desktop app shows the folder in the
Configure view and starts the control service with it; a folder chosen there
takes effect at the services' next start (`docs/desktop-app.md`, "Run
Folders"). A control service that runs simulations only (`--simulate`) keeps
its runs in the folder `simulate` inside the data folder. A Random run's folder is named
`<YYYYMMDD-HHMMSS>_random_<run id>`, a MIMO Random run's
`<YYYYMMDD-HHMMSS>_mimo_random_<run id>`, a Sine run's
`<YYYYMMDD-HHMMSS>_sine_<run id>`, a Mixed Mode run's
`<YYYYMMDD-HHMMSS>_mixed_<run id>`, a Classical Shock run's
`<YYYYMMDD-HHMMSS>_classical_shock_<run id>`, an SRS shock run's
`<YYYYMMDD-HHMMSS>_srs_<run id>`, a MIMO Shock run's
`<YYYYMMDD-HHMMSS>_mimo_shock_<run id>` and a TWR run's
`<YYYYMMDD-HHMMSS>_twr_<run id>`, the time it armed in UTC. A Recorder run's
folder, an Explorer run's and a Playback run's, is the plain name its setup
gives (`capture.run_name`). The run's state names the folder from arm on
(`random.state`, `mimo_random.status`, `sine.state`, `mixed.state`, `shock.state`,
`srs.state`, `mimo_shock.state`, `twr.state`, `explorer.state`,
`playback.state` and `recorder.state`, `record.folder`).

## Layout

```
<run name>/
  run.json            the manifest
  table.json          the channel table the run armed with
  setup.json          the configuration as accepted, and what it resolved to
  law/law.json        the control law in use
  log.jsonl           the run's log, one entry per line
  streams/<name>/     telemetry.f32 and stream.json
  results/<name>.json, <name>.bin, <name>.jsonl
  instruments/<name>.jsonl  a station instrument's samples, one per line
  model/              the article model a run made, when it made one (docs/article-model.md)
  end.json            written once, at the end
```

### `run.json`

The manifest: `schema` (`hertzforge-run/1`), `test`, `run_uid` (unique across
restarts and machines: the time it armed, or a Recorder run started, and eight
hexadecimal digits),
`run_id` (the service's own id, which repeats after a restart), `title`,
`operator`, `article`, `notes`, `specification` (`document`, `clause`, when
given), `source` (`SIM` or `HARDWARE`, from the station's class, never absent),
`sim` for a simulated run (the structure's `model`, its `parameters` and its
`seed`; for a structure given as a file, `docs/plant-file.md`, also `plant` with
the file's `name`, `kind` and `sha256`), `station` (`kind`, `class`, `devices` each with `id`, `model` and
`serial`, and on a LAN-XI station `firmware`, `clock`, for several LAN-XI modules `sync` (the `mode`, the `master`'s address, the `domain` and the `switch` they were told to keep time by), and on a hardware station `calibration`: its status, the record it ran under and
the corrections in force, `docs/calibration-record.md`; on an experimental station, a physical LAN-XI module,
`experimental: true` and `acknowledged_experimental`, the operator's acknowledgment when the station
was selected), `grid` (the rate asked for and the rate the station
programmed, the FFT length, averages, line spacing and lines), `build`
(`version`, `commit`, `dirty`), `armed` and `start` (`unix` seconds,
`utc_offset_s`, and `start.station_frame`, the station frame at that instant),
`streams` and `results` (what the folder holds, each `name` and `kind`, a
stream also its channels), `recording` (`streams` `on` or `off`, and `why` when
off), `channel_table` (the table the run used: its `revision` and `sha256`, the
same two `table.json` holds, so a run names its table without opening that
file; absent from folders written before it) and `complete`, false until the
run has ended and `end.json` is written. The converter carries `channel_table`
into the run record (`RunRecord.table_revision`, `RunRecord.table_sha256`).

A Recorder run's manifest has no `armed` (its `start` is when acquisition
began), adds `metadata` (the fields its setup names, each `key`, `label` and
`value`) and, on the simulator, `sim.source`, the signal its inputs carry in
words. Its `grid` is the rate asked and programmed, the station's block and
batch, the input group delay in frames, and the analysis rate, line spacing and
lines. Its `streams` lists each recording as it begins.

The station frame counts the input frames the station has delivered since it
started; every stream and log entry is placed by it.

### `table.json`

Every row of the channel table the run armed with, enabled or not, in the
protocol's own spelling for a channel row (`channels.get`), with the table's
`revision` and the SHA-256 of its rows (`sha256`), so two runs on one table can
be told to be so.

### `setup.json`

`config`, the configuration exactly as the service accepted it (for Random,
with `schedule.mode` the ladder mode in force at arm, when `random.mode` handed
it over before arm, so `config` and `resolved` agree); `resolved`,
what the service made of it (the profile as anchors in g²/Hz, each with the
alarm and abort bands that hold from it to the next; the level schedule; the
tolerances; every limit and every abort in force with its channel; the control
settings; the control channels; the rate asked for and programmed); `derived`,
the derived values with the grid the run used; and `feasibility`, its inputs
and its verdict.

### `law/law.json`

The control law in use: its `id` and `name`, `builtin`, its parameters and the
guards it runs under. A law that is a file has its bytes beside it.

### `log.jsonl`

One JSON object per line, in order, each appended as the entry is made: `seq`,
`at_unix`, `frame` (the station frame, or null before the station has
delivered one), `kind`, `text` (the words the operator saw) and, where it has
any, `data`: the level of a level change, an alarm's lines and worst excursion
(in a Random run also `event`: `alarm` where the alarm begins and
`alarm_cleared` where it ends; one with no end stood until the run ended),
a trip's facts, an overload's channel, an acknowledgement's words, the action
an operator took and who took it, what a `record` entry could not write. Every
state change, level change, alarm, trip, overload, override and operator action
is an entry.

In every module's log, the entry that ends the run has the `outcome` and `by`
in its `data`. `by` names who sent the end: for a stop or an abort, the client
that sent it as the session names it (the controller by the name it claimed
with, such as `Shell (controller)`, or, where the setup it applied names an
operator, `A. Person at Shell (controller)`; an observer by its address); for a
safe stop, the service (`the service (nobody held control)`,
`the service (shutting down)` or `the service (an instrument limit)`). An end nobody sent (the schedule completing, a
protection, the control law's own end or a fault) has `by` null.

These commands name the client that sent them the same way, in the entry's
`text` and in `data.by`: the proceed from the review hold (in every module
that holds for review), the acknowledgement an arm past a feasibility
exceedance carries, MIMO Shock's acknowledgement of targets it cannot reach,
a fired pulse (Classical Shock, SRS), a manual level
change (Random, Sine, MIMO Sine, MIMO TWR), a live adjustment (Sine), and MIMO
TWR's answer to a hold and its play. A level the schedule changed has `by`
`schedule`: the schedule's step, not a client's command.

When identification is done, every Random, Sine, Classical Shock, SRS, Mixed and
TWR run's log gets one entry of kind `feasibility` with the pre-run checks. A
Random or Sine run also logs the verdict taken at arm under the same kind, so its
log has two `feasibility` entries; only the pre-run checks' entry carries
`data.checks`. In the checks' entry, `text` is `pre-run checks: no warnings` or
counts the warnings and gives each one's message, and `data.checks` is the list
the run state carries in `feasibility.checks` (each with its `code`,
`severity`, `message` and `values`). The checks are the same whether or not the review hold is on, and a
run that ends before it proceeds still has them. In a Random run they are the
control lines the trust gate never corrects (lines whose identified gain is
under its gain floor, which run under the reference for the whole run; the lines
held only for low coherence, which the loop may still release, are counted
beside them) and the full-level drive the identification predicts against the
drive ceiling.

In a Recorder run's log, `frame` is the station frame when the run's thread
passed the entry to the record (it does so ten times a second), not when the
entry was made, and null for the entries made before the first batch; a mark's
entry (`mark` or `overload`) has the mark's own station frame and the mark as its
`data`.

An entry of kind `agent_note` is an agent client's own note (`run.note`,
schema/PROTOCOL.md, "Agent Notes"): its `data` has `time` (the station's clock,
Unix seconds), `action` and `actor` (the agent as the session names it), and
whatever else the agent kept with it. The controller never writes one, and a
report never counts one as an operator's action or the controller's event. An
agent may add one to a folder whose record is complete: it is appended after
the entries the run made, with the next `seq`, and the rest of the folder is
unchanged.

An agent adds a note only to a run it took part in (it held the seat at some
time during the run), at most 200 to a run, each at most 8192 bytes.

An entry of kind `sequence` is a sequence runner's (schema/PROTOCOL.md,
"Sequences"): a step, an outcome or a hook of the series the run is a step of,
`data` `{"action","sequence","step","by"}`. A report never counts one as an
operator's action. The analysis side reads it with the rest of the log.

A sequence's confirm step (schema/PROTOCOL.md, "Sequences") appends its verdict
to the log of the run folder it judged, after `end.json`: kind `sequence`,
`data` `{"action":"confirmation","sequence","step","by","confirmation",
"version","passed","verdict"}`, `verdict` the analysis service's sealed verdict
whole (null when none came).

A note that belongs to the run's end is the log's last entry before `end.json`
is written: when a run-scope hand-off ends with its run, the seat's
`run scope ended; the seat returns to ...` note; when a series-scope hand-off
ends with its series' last run, the seat's `series scope ended; the seat
returns to ...` note, in that last run's folder; and when the run is a step of
a sequence, the step's `sequence ...: step N of M (...) ended` entry (kind
`sequence`, `data.action` `sequence_step_end`). Each has `data.outcome`, the
run's.

### Sequence logs

A series (schema/PROTOCOL.md, "Sequences") keeps its own log beside the run
folders, in the data folder: `sequences/<UTC start>_<name>.jsonl`, the name's
characters other than ASCII letters and digits as `_` (a second series in the
same second gets `_2`). One JSON object a line, appended and written through
as each entry is made: `seq` (from 0), `at_unix`, `kind` (`sequence`), `digest`
(the sequence's), `text`, and `data` as in the run logs. A run step's end entry
has `data.folder`, the run's folder. It is the series' whole record, kept
whether or not a run follows: a series stopped before its first run, or
entries after its last, are here and nowhere else on disk. `sequence.status`
names it (`log`).

Rule 15: the analysis side does not convert this file into a project. It is
the index from a series to its runs: each run's own entries of the series are
in its folder's `log.jsonl` (kind `sequence`), which the analysis side reads
with the run record, and the file's `data.folder` entries lead to those
folders. A reader of the series as a whole reads the JSON lines as they are.

### Series records

A test series run by rules (`docs/series.md`) has a folder of its own beside the run folders, in
the data folder: `series/<UTC time>_<name>/`, named as a sequence's log is. It is made when the
series is loaded, by a create that fails when the folder is there, so no series takes another's.

- `series.json`: the series as it was given.
- `record.jsonl`: one JSON object a line, written through as each is made: `n` (from 1), `at_unix`,
  `kind`, `data`, `previous` (the `sha256` of the line before, empty on the first) and `sha256`, of
  the text of the line without that member. `kind` is `opened` (`data`: `format`
  `hertzforge-series-record/1`, `name`, `source`, the series' `digest` and the folder it was
  `prepared` in), `saved` (`data`: the new `decisions`, each as `series.record` gives it, and the
  `state` file with its `sha256`) or `resumed` (`data`: who, `by`).
- `state-<n>.json`: the runner's whole state, written before the line that names it. The one before
  is deleted after that line is written, so one stands.
- `in-use.lock`: locked by the control service that has the series loaded, and empty. The system lets go of
  it when that service ends, however it ends. Another service refuses to take the series up, `series_in_use`.
- `summary.json`: its `name`, `design`, `unit`, the `state` it was last written in, whether
  it was `put_down`, its `outcome` in words and `at_unix`, for the list of saved series. No rule reads it and the record does not cover it.

A state is saved before a step is carried out and after it answers. When it cannot be written the step
is not carried out and the series stops. A stop is not held up by any of this: it reaches the run first.

The service opens the record once, as it creates or takes up the series, and reads, checks and writes it
through that until the series is put down. On Windows it lets others read the record meanwhile and nothing
more, so a backup or a virus scanner that comes to it later cannot keep a line from being written. A program
that reads it there has to allow that it is being written; one that insists on having the file to itself is
turned away. One that holds the record first refuses the series, `record_unreadable`, with the system's own
reason; take it up again once that program has let go.

The state is a new file each time. When it or the record cannot be written, on a full disk for example,
nothing is waited for: a person's act is refused `record_not_written` with the reason, and the series and a
run it holds stay as they were. A step that was due is not carried out, and the series stops for a person.

Lines are only ever added at the end. Before one is, the file must still be the one the series wrote: with one
that was edited, shortened, removed or written to by another program meanwhile, nothing is written and nothing more is carried out. `series.load` with `resume` checks every line, each against the one before it, and the last state
against its hash; an edited one is refused `record_altered`. A record that was removed or replaced while
the series is loaded takes no more lines, also when a whole one is put in its place: load the series again. A last line cut short by the service's
end is dropped. The chain finds an edit, not a forger: it is not a signature, and somebody who works
out every hash again, or puts back a whole earlier copy of the folder, is not found out.

Rule 15: the analysis side makes the report of a series from this folder (`project.series_report`,
`hertzforge.report.series`, `docs/series.md`), after the same checks of every line and of the state,
and converts nothing else of it into a project. It is the index from a series to
its runs: the `run_completed` and `run_recipe` decisions hold each run's `folder` and `run_uid`, `run_ended` and
`run_held` its `folder`, and each
run's own `log.jsonl` has the decisions made while it was the module's run (kind `sequence`,
`data.action` `series`), which the analysis side reads with the run record.

### `streams/<name>/`

`telemetry.f32`: little-endian float32, frame-interleaved, in engineering
units (each channel in its table unit, the drive in volts), no header.
`stream.json`: `kind` (`inputs`, `drives` or `recording`), `fs_hz`, `channels`
in slot order (each with its table `index` and `unit`), `first_station_frame`,
`frames`, `gaps` (each `at_frame`, its place in the file, and
`dropped_frames`), `complete` and `fault`. A drive stream also says its
`output_latency_frames`, how many frames after being written a drive sample is
played and whether that is `declared` by the station or `measured`; a Random
run adds `pipeline_lag_frames`, the drive-to-response lag its system
identification measured. A gap is never padded: the samples after it follow on.
A golden folder whose streams were cut to their first frames says so with
`cut_from_frames`, the frames the run recorded (`frames` is what the file holds).

A stream of kind `recording` is one Recorder recording, `streams/rec_NNNN/`,
numbered in the order they began. Its `stream.json` adds the recording's own
facts: its `name` and `trigger` (`start`, `manual` or `level`),
`requested_fs_hz`, `group_delay_frames` (null when the station states none),
`rows` and `units` (the channels'
indexes and units again, in slot order), `trigger_station_frame` (time zero,
the file frame `pre_frames`), `pre_frames` and `pre_frames_asked` (the
pre-window held and asked), `marks` (each mark that fell inside it, as
`recorder.marks` gives them), `t0_convention`, `n_channels`, `config` (the
acquisition and analysis selection it was made at) and, once it is finalized,
`writer` (the capture writer's ring, chunks written and dropped, flushes, and
the free space at its start and the floor it kept). Its `frames` is 0 until it
is finalized; the file is the authority on its length. Beside it,
`capture.json` is the capture writer's own record of the same recording.

A pulse module's stream is a run of shots, and its `stream.json` lists them in
`shots`, in the order they were fired: each shot's `first_frame` (its place in
the file) and `frames` (what the file holds of it), `first_station_frame`,
`pre_frames` (the frames of the shot before its firing), `station_frame` (the
station frame it fired at, the first plus `pre_frames`), its `level_db`, and
`what` it was (`identification_level`, `identification` or `pulse`) with its `pulse` (from 0) and
`origin`. The marks travel in order with the samples, so a shot's place is the
file's own, a gap included.

### `results/`

A result is a set of named arrays: `<name>.json` describes it (`kind`,
`abscissa`, `channels` by table index, `convention` for a cross term, and each
array's `name`, `dtype`, `shape`, `unit` and byte `offset`), `<name>.bin` holds
the values (little-endian float64; complex as real and imaginary pairs). A
result that repeats appends a record's arrays to `<name>.bin` and a line to
`<name>.jsonl` each time. Cross terms are in the file's convention, conj(X)·Y,
converted once by the control service. Values are in the channels' own units;
the analysis side converts them to SI. A result kept in fixed-length records (a
Sine run's `channel_levels` and `control_trace`) fills its last record out with
NaN, and each record's line says how many it holds (`points`, `calls`).

### `instruments/<name>.jsonl`

The samples of the station's external instruments (schema/PROTOCOL.md,
"Instruments"), one file per instrument, written by the record's own writer
while the record is open: from the run's arm (a Recorder run's start) to its
end. Each line is `{"at_unix","readings"}` (each reading by name, a number) or
`{"at_unix","fault"}` (why the instrument gave none); `at_unix` is the station's
clock, the clock of the log's `at_unix`. An instrument is declared in
`run.json` `instruments` on its first sample (`name`, `file`, `driver`,
`title`, `readings` each `name` and `unit`, `period_s`), and `end.json`
`instruments` gives each file's `lines` and `fault`. A folder with no
instruments has neither. The last line of a folder whose run did not end may
be cut short; a reader skips it. The converter carries each into the run
record as `instruments/<name>` (kind `instrument_stream`): `at_unix` and each
reading as arrays, NaN where a sample gave none, its faults in the description.

### `teds.json`

Optional, and nothing writes it yet: the TEDS each input's sensor gave,
`{"format":"hertzforge-teds/1","channels":[{"index","sensitivity_mv_per_eu",
"units","serial_number","make","model"}]}`. The `setup.teds` recipe checks it
against `table.json`; without it that check is undetermined, and says so.

### `end.json`

`run_uid`, `end` exactly as the run's state reports it (`outcome`, `message`,
`at_s`, `level_db`, `trip`), `at_unix`, `station_frames`, each stream's
`frames`, `drops`, `gaps` and `fault`, and a closing summary. Written once;
`run.json` is rewritten with `complete: true` after it. A Recorder run's adds
`run_id`, `rows` (each recorded row's `index`, `mean`, `rms`, `peak`, `crest`
and `kurtosis` over the whole run) and each recording's `complete`; its
`station_frames` are the frames acquired. Every control module's also holds
`outcome`, the run's outcome summary (below).

### The Outcome

`end.json` `outcome` is one summary of how the run ended and what it met, the same
shape for every control module (Explorer's run keeps none). The run makes it on its
own thread from what the controller already holds at the end and hands it to the
record with the end; it reads no file. A summary that cannot be made is written as
`{"error": "the outcome summary could not be made"}` and never stops the run or the
end. It is deterministic: the same run gives the same summary.

| Member | What |
|---|---|
| `module` | The control module (`random`, `sine`, `mixed`, `classical_shock`, `srs`, `twr`, `mimo_random`, `mimo_sine`, `mimo_shock`, `mimo_twr`, `mimo_mixed`, `playback`, `modal_test`, `model_finder`, `recorder`) |
| `reason` | How it ended: `completed`, `stop` (a stop command), `abort` (an abort command), `protection` (a protection or a gate of the controller's own), `safe_stop` (the service stopped it; for Playback and Modal Test, a stop or an end the service sent as it shut down), `fault`, `not_started` (it ended before it drove), or `other` |
| `outcome`, `message` | The module's own outcome word and the end's words, as `end` has them |
| `protection` | The protection that ended it, for `protection`; else null |
| `by` | Who sent the end, for `stop`, `abort` and `safe_stop` only; else null |
| `duration_s` | The run's time from its start to its end, on the same clock as `full_level_s`: the run's test time, which on hardware is the wall time and in the unpaced simulator runs ahead of it. Random and MIMO Random: the station's frames over the loop's rate; Sine, Mixed, MIMO Sine and MIMO Mixed: the controller's test time; TWR and MIMO TWR: the frames clocked over the rate (null for TWR before the station's rate is known). A module with no time at full level keeps its own: Classical Shock, SRS and MIMO Shock the wall clock from the start; Playback and Modal Test the samples generated over the rate; the Recorder the station's frames over the rate |
| `full_level_s` | The time at full level (the schedule's 0 dB; for TWR and MIMO TWR the plays at full level); null when the run never reached it, for the pulse modules (a pulse has no time held) and for a module with no level. Never more than `duration_s`: one that would be is given as `duration_s`, and `detail` keeps what was measured (`full_level_s_measured`) |
| `all_within` | Whether every judged line, band, point, pulse or play was within its tolerance; null when nothing was judged |
| `judged_on` | In words, what was judged and where in the record it is |
| `judged` | One entry per control or limit channel (or part, or the global verdict), below |
| `spectra` | Where the spectra judged at full level are: `results` (the result names), `record` (the record's `index` in their `.jsonl`) or `loop_index`, and `why` (why they were kept: for Random and Mixed `full_level` as the run left full level, Random's `trip`, or `end` when the last loop or chunk at full level was judged and is the end record); null when no spectra were judged |
| `detail` | What only this module has (a pulse module's `pulses_fired`; Sine's `settling_points`, the level points at full level in the controller's settle window, not judged; TWR's `playback_plays` and MIMO TWR's `full_level_plays`; for both, `earlier_plays`, the plays at full level before the last, not judged: how many (`plays`), how many met the gate (`within`) and the latest 16, latest first (`listed`), MIMO TWR's with each control's verdict and rms error; Playback's `played` samples of the file's; a Modal Test's `totals`); null when none |

Each `judged` entry: `index` (the channel's table index, or null for a composite or
the global verdict), `label` when it has one (`control estimate`, `control
composite`, `floor`, a part's name, a MIMO control's name, `global`), `role`
(`control`, `limit`, or a Mixed part's `tone` or `band`), `basis` (`lines`, `bands`, `points`, `pulses` or `plays`),
`judged` and `within` (how many, and how many within), `fraction` (`within` over
`judged`), the tolerance (`tolerance_db`, the band about the reference in dB, null
for a side a limit's ceiling does not have; or `tolerance`, the gate or the words
of the controller's own verdict), `includes` when other parts were judged as
part of this one (MIMO Mixed's floor names the bands folded into it) and `worst`,
the five worst, worst first: for a line, band or point its `hz`, `error_db` and
`within` (and SRS's `limit_held` for a band the limit channels hold down, passed
reading low); for a pulse or a play its number and the controller's own figures
for it. A pulse module's pulse at full level that a limit held under full level is not
`within`, whatever its own verdict. Each pulse entry carries `held_under_db`: how far under its
level a limit held it, in dB, or null for a pulse that fired at its level.

What each module judges:

| Module | Judged on |
|---|---|
| Random | The control estimate and each limit channel, line by line, on the spectra kept at full level (`why` `full_level`); after a protection trip at full level, on the trip's (`trip`); else on the last loop at full level, the end record (`end`) |
| Sine | The control composite against the alarm band about its target, and each limit channel against its ceiling, at every level point at full level before the controlled stop's ramp or a protection's trip (`channel_levels`), leaving out the points in the controller's own settle window (after engage, a level change, a jump in the target, a jog or a go-to, and the resonance search's probe: the window its alarm and protections are not judged in), which count toward `full_level_s` and as `settling_points`; when every point was in the window nothing is judged and `judged_on` says so |
| Mixed | The floor's clean lines on the spectra kept at full level, else on the last chunk at full level, the end record (`end`); each tone and narrowband at every chunk at full level |
| Classical Shock, SRS | Every pulse fired at full level, by the controller's verdict; SRS also the bands of the last pulse at full level by the controller's pass rule (a band the limit channels hold down that reads below the target passes) |
| TWR | The last play at full level against the rms error gate: the result the test ended with; the correction plays before it are in `earlier_plays` |
| MIMO Random | Each control's autospectrum on the last loop at full level; when that loop's controls do not match the reference in force, nothing, and `judged_on` says why |
| MIMO Sine | Each control against its alarm band about the reference it was judged at, and each limit channel against its bound, at every update at full level outside a settle window and before the controlled stop (`control_trace`); the settle windows count toward `full_level_s` |
| MIMO Shock | Every pulse fired at full level, by the run's verdict mode: the global SRS error, or each control's |
| MIMO TWR | Each control in the last play at full level, by the core's verdict: the result the test ended with; the plays before it are in `earlier_plays` |
| MIMO Mixed | The floor on each control on the spectra kept at full level, against the floor's alarm lines about the floor plus every band folded into it, as the controller judges the floor (the entry's `includes` names the folded bands); each tone and each band not folded at full level; each limit channel |
| Playback, Modal Test | Nothing: there is no tolerance to judge (`judged_on` says so) |
| Recorder | Nothing; the reason, who sent the end and the duration only |

On the analysis side the summary is the run record's `outcome_summary`, and a report
gives it as the run's "Against its tolerances" line.

## The Rules

- **One folder per run, never reused.** The folder is claimed at arm by
  creating it with a call that fails when it exists; a name that is taken gets
  the next free `<name>-<n>`. A run never writes into another's folder.
- **Valid at every moment.** `run.json`, `table.json`, `setup.json` and the law
  are on disk before the first sample; small files are written whole to a
  temporary name and renamed into place; the log and the streams are appended
  and synced to the disk every five seconds. A run that stops any way, the
  service killed included, leaves a folder the reader takes whole, with
  `complete: false` and no `end.json` when it did not end cleanly.
- **All writing on one thread.** The record has its own writer thread, and
  every file operation happens there. The run hands it entries and results with
  a send that never waits. The streams are taken where the station's blocks
  pass, into buffers made before the run; when the writer has fallen behind and
  no buffer is free, the block is dropped, counted, and kept as a gap where it
  happened. Nothing on the control loop's thread touches a file, takes a lock a
  slow disk can hold, or waits.
- **The Recorder's recordings are the exception that proves it.** The run
  folder's own files are written by the record's writer thread as above; the
  recordings under `streams/` are written by the Recorder's own record thread,
  behind a queue of 2 s of frames, and the thread that reads the station hands
  each batch to it without waiting. Where a control run drops a block and goes
  on, the Recorder ends its run (`docs/recorder.md`, "What Ends a Run"): the
  recording is what it is for.
- **Self-describing.** Every array has a unit, every stream names its channels
  by table index, and SIM or HARDWARE is stated, never guessed.
- **It grows by optional members.** A reader ignores members it does not know,
  and refuses a schema number newer than its own.

## When the Disk Fails

- **At arm.** When the folder, `run.json`, `table.json`, `setup.json` or the
  law cannot be written (a missing or read-only data folder), the arm is
  refused `record_unwritable`, naming the path and the reason. Nothing has been
  driven.
- **Below the free-space floor at arm** (512 MB kept free), the run goes on
  without its streams: `run.json` says `recording.streams` `off` and why, the
  log has a `record` entry, and the state's `record.streams` is `off`.
- **While the run goes.** A stream that cannot be written, or the free space
  falling under the floor (512 MB plus what the streams already hold, which the
  converted file needs again), stops that stream: its `stream.json` names the
  fault, the log has a `record` entry, and the state's `record.problem` says it
  in words. A log line or a result that cannot be written is reported the same
  way. So is a folder that was deleted: the writer looks for `table.json`, which
  it writes once at the opening, before each result, before each rewrite of
  `run.json` and every five seconds. What is written after a deletion makes the
  folder again, so one that holds `run.json` or `end.json` and no `table.json` is
  what is left of a deleted run.
  The run goes on: recording never stops, stalls or aborts a control run.
  Model Finder is the exception, since its record is what it is run for: when
  its folder is gone or a result cannot be written, it ramps its drives down and
  ends `record_incomplete`. Its `end.json` then has `record_problem`, and
  `run.json` keeps `complete: false`.
- **The end.** When `end.json` cannot be written, the folder keeps
  `complete: false`, and the reader says the run did not end cleanly.
- **A Recorder run** refuses its start under its own free-space floor
  (`not_enough_space`, before anything is made) and refuses it
  `record_unwritable`, naming the path and the reason, when the folder, `run.json`, `table.json`,
  `setup.json` or `streams/` cannot be made. While it records, a recording
  that cannot be written, the free space falling under the floor, or a disk so
  far behind that a batch cannot be queued ends the run (`write_failed` or
  `write_behind`), the recording finalized with what reached the disk and its
  `fault` or its gap stated. A log line the record cannot write is a `record`
  entry and the state's `record.problem`, and the run goes on.

## Opening, Showing and Deleting a Run

- **Opening.** A run folder opens through its `run.json`: opened with the
  desktop app from the file manager, or dropped on the window, it is added to
  the open project and shown in Analysis.
- **Adding to a project.** `project.add_run` puts the run in a test of the project that is
  open. Its record, its table, its specifications and its results are read from the folder, and
  its time histories come in when they take 256 MiB or less converted, or when a file beside
  the run is just as this run was converted; longer ones are left in the folder, with nothing written, and the
  run lists them until they are asked for. The folder stays where it is and is not changed but
  for its project file. A run that did not end cleanly is added too, and says so.
- **The project file.** A run is converted to `<run name>.hforge` in its folder. That file is
  never written over: a person may have saved it since, and other projects may hold its
  histories by reference. When the run has written more since, or a run is added to a project
  and that file is not just as it was converted, what the run holds now is converted
  to `<run name> (2).hforge` beside it, and so on, and the reader says so. Only the files the
  run itself writes are looked at, its log apart. A conversion that would leave less than 256 MiB free on the disk is refused before it
  writes, and one that fails leaves no file. What is added is what the run recorded: a file a person saved is not read for it. Open or
  import that file to use what was saved in it. Opening or importing the
  run folder gives the file a person saved last there, when it is of the run as it ended and no older
  than what the run wrote, and else the newest conversion. A note names any other file that may
  hold saved work, each time. Of a run that did not end cleanly, a note also says when a conversion
  beside the saved file may have more of it.
- **Files kept beside each other.** Nothing removes an older conversion: each takes as much
  of the disk as the run's time histories do, until the run is deleted or a person deletes the
  file. Before deleting one, be sure that no project holds its histories by reference: that
  project would no longer find them. A file an earlier Hertzforge converted does not say that it
  is as it was converted, so it counts as one a person may have saved.
- **Showing.** Wherever the shell names a run (the Run card's recording line, a
  finished run's end line, a run record picked in the project), Show Folder
  opens the folder in the file manager (the desktop app) beside Copy Folder Path.
- **Deleting.** Delete Run removes the run folder and every project file the run was
  converted to together. What it would remove (`runs.delete` with `dry_run`) lists each file and
  whether it may hold saved work, for the confirmation to name. The analysis service
  deletes it (`runs.delete`, `hertzforge.io.data_folder`), the one place a run
  is deleted, and refuses, deleting nothing, a folder outside the data folder
  or the data folder itself, one reached through a link, one that is not a run
  folder (no `run.json` of the run folder schema), one with a link inside it, a
  run whose `run.json` does not say `complete: true` (still going, or did not
  end cleanly) unless the caller says it has established that the run is not
  live (`not_live`), and a run whose project file is open. The shell
  establishes it from the control service, asked just before the question and
  again just before the delete: a run that did not end cleanly is not deleted
  while its folder is the record of a run the control service reports as live,
  while a live run has not said which folder it records into, or while the
  control service cannot be asked. Its confirmation says that the run did not
  end cleanly and that its record may be partial, beside the two paths.

## What a Classical Shock Run Saves

From arm: `run.json`, `table.json`, `setup.json` (the configuration as
accepted; resolved, the nominal pulse with its shape, amplitude, duration,
polarity, rise and fall and compensation, the tolerance standard and its bands,
the level schedule and pulse counts, the spacing, the identification, the
control settings and the controller's own, the limits and monitors, the SRS
grid and the rates; the derived values; feasibility), `law/law.json` (the law's
identity, parameters and guards) and `log.jsonl` (every state, level, pulse
fired with its level and verdict, alarm, drive-limit action, trip, hold and
operator action, each with its facts in `data`), and these files, each checked
against the golden run folder (`schema/golden/runs/classical_shock/`) by
`tests/test_shock_run_folder_golden.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, a shot for each short play that looked for the identification's level (`what` `identification_level`), one for the identification and one for each pulse (`kind` `inputs`) |
| `streams/drives` | The drive as the device accepted it, in volts, shot for shot with the inputs (`kind` `drives`) |
| `results/pulse_reference` | The nominal pulse at full level and its time-domain tolerance band, time from the main pulse's start (`kind` `pulse_reference`, kept as arrays) |
| `results/srs_reference` | The nominal pulse's SRS at full level and its informational band (`kind` `srs_reference`) |
| `results/identification_frf` | The identification's complex transfer function, drive to control response, on the correction band, the H1 estimate (cross spectrum over drive autospectrum) whose inverse seeds the first pulse (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence, and the lines the control trusts (`kind` `coherence`) |
| `results/pulse_srs` | Each pulse's SRS, with the reference's at the level fired and its band (`kind` `srs`, one record per pulse measured) |
| `results/pulses` | Each pulse as judged: its level, scheduled level, limit scale, drive peak, peak, peak ratio, velocity change and its ratio, peak velocity, peak-to-peak displacement, error, the three verdicts and the overall one, and its SRS bands (`kind` `pulse_results`, kept as arrays, one record per pulse) |
| `end.json` | The end, as the run's state reports it |

Each pulse's results are written when the pulse is judged, the last pulse of
the run included; a record's line names the pulse, its level, its origin and
the station frame. A run that ends before its identification has no
identification and no pulses; one held by identification has its identification
and no pulses. A pulse whose drive was committed and then withheld in the wait
before it (held while nobody held control, or stopped there) still has its shot
in both streams: the drive committed for it, and an input shot with no frames
that says `played` false, so the two streams stay shot for shot; nothing names
what that shot was. With `record.streams` false there is no `streams/` folder. The
analysis side keeps the nominal pulse and its time-domain tolerance as the
setup's `resolved.pulse` and `resolved.tolerance` and as the arrays of
`pulse_reference` in the run record, since no analysis class holds a nominal
pulse; the verdicts and kinematics of `pulses` are arrays there too.

The golden folder is written by `cargo test -p sds-control --test
classical_shock_golden_run` from a short run on the simulator, with fixed seeds,
its wall times and build fields normalized; `scripts/make_golden_runs.sh`
rewrites it.

## What an SRS Run Saves

From arm: `run.json`, `table.json`, `setup.json` (the configuration as
accepted; resolved, the target as given and on the band centres, the bands and
their Q, the envelope's alarm and abort bands, the synthesis settings with the
offline synthesis's result, its pulse's kinematics and its fitted table, the
ring-out, the level schedule and pulse counts, the spacing, the identification,
the control settings and the controller's own, the limits, monitors and limit
channels, and the rates; the derived values; feasibility), `law/law.json` (the
law's identity, parameters and guards) and `log.jsonl` (every state, level,
pulse fired with its level and verdict, alarm, drive-limit action, notch, unused
law call, trip, hold and operator action, each with its facts in `data`), and
these files, each checked against the golden run folder
(`schema/golden/runs/srs/`) by `tests/test_srs_run_folder_golden.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, a shot for each short play that looked for the identification's level (`what` `identification_level`), one for the identification and one for each pulse (`kind` `inputs`) |
| `streams/drives` | The drive as the device accepted it, in volts, shot for shot with the inputs (`kind` `drives`) |
| `results/srs_reference` | The target SRS at full level on the run's bands, with the envelope's alarm band and abort band (`kind` `srs_reference`) |
| `results/synthesis` | The pulse the configuration was synthesized to, at full level and the configured rate, with its velocity, displacement and SRS on the bands (`kind` `srs_synthesis`, kept as arrays) |
| `results/identification_frf` | The identification's complex transfer function, drive to control response, on the band (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence (`kind` `coherence`) |
| `results/pulse_srs` | Each pulse's SRS, with the target at the level fired and the envelope's bands (`kind` `srs`, one record per pulse measured) |
| `results/drive_tables` | The drive table after each pulse: each component's frequency and drive amplitude, and the law's gains (`kind` `srs_drive_table`, kept as arrays, one record per pulse) |
| `results/pulses` | Each pulse as judged: its level, scheduled level, limit scale, drive peak, peak, peak velocity, peak-to-peak displacement, worst band error and its frequency, bands outside the alarm and abort bands, the limit channels' cut and its verdict (`kind` `pulse_results`, kept as arrays, one record per pulse) |
| `end.json` | The end, as the run's state reports it |

Each pulse's results are written when the pulse is judged, the last pulse of
the run included; a record's line names the pulse, its level and the station
frame, and the law call it played. Every SRS shot fires at its first frame. A
shot no pulse was judged on (a pulse withheld in the wait before it played, when
nobody held control, or one stopped part way) is named `unjudged`; a withheld
one holds the drive committed for it and no input frames, and says `played`
false. A run that ends before its identification has no identification and no
pulses; one held by identification has its identification and no pulses. With
`record.streams` false there is no `streams/` folder. The limit channels' own
identified gains are not saved. The analysis side keeps the synthesis, the drive
tables and the verdicts and kinematics of `pulses` as arrays in the run record,
since no analysis class holds them: the synthesized pulse is a design the drive
started from, not a waveform the test was controlled to.

The golden folder is written by `cargo test -p sds-control --test
srs_golden_run` from a short run on the simulator, with fixed seeds, its wall
times, its law calls' times and build fields normalized;
`scripts/make_golden_runs.sh` rewrites it.

## What a MIMO Shock Run Saves

From arm: `run.json` (with the simulator's structure by name in `sim.plant`),
`table.json`, `setup.json` (the configuration as accepted; resolved, the
control channels with their units and each control's reference peak and rms
at full level, the drives with their ceilings and aborts, the limit channels,
the target with its kind and tolerance (a waveform target's standard and its
share of each peak; an SRS target's bands, natural frequencies, tolerance and
each control's SRS at full level on them), the timing and the verdict, the
level schedule and pulse counts, the spacing, the identification with its
probe, its records and its holds, the law and its parameters in force, the
limits and guards, and the rates with the record's quiet frames; the derived
values), `law/law.json` (the law's identity, its parameters as given and in
force, and its guards) and `log.jsonl` (every state, the station, the
identification's hold, the seed, each pulse fired with its level and verdict,
override, trip and the end, each with its facts in `data`), and these files,
each checked against the golden run folder (`schema/golden/runs/mimo_shock/`)
by `tests/test_run_folder_golden_mimo_shock.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, a shot for each of the identification's two shots (`step` `probe` and `estimate`) and one for each pulse (`kind` `inputs`) |
| `streams/drives` | Every drive as the device accepted it, in volts, shot for shot with the inputs (`kind` `drives`) |
| `results/srs_reference` | Each control's target SRS at full level on the natural frequencies, with the band it passes in (`kind` `srs_reference`) |
| `results/synthesis` | The waveform the module synthesized for each control from its target SRS, at full level (`kind` `mimo_shock_synthesis`, kept as arrays) |
| `results/identification_frf` | The identification's transfer function matrix, each drive to each control, on the band (`kind` `frf`) |
| `results/identification_coherence` | Each control's multiple coherence with the drives (`kind` `coherence`) |
| `results/identification` | The rms and peak each drive played, and each control's band-mean coherence, its target's share on trusted lines and its peak response (`kind` `mimo_shock_identification`, kept as arrays) |
| `results/seed` | Before the first pulse, each control's reachable share and floor, whether its best reachable response passes, and the seed's predicted peak ratio (`kind` `mimo_shock_seed`, kept as arrays) |
| `results/pulse_srs` | Each pulse's SRS at each control, with each control's target at the level fired and its band (`kind` `srs`, one record per pulse) |
| `results/pulse_drives` | The drives each pulse played (`kind` `mimo_shock_drives`, kept as arrays, one record per pulse) |
| `results/pulses` | Each pulse as judged: its levels, joint verdict, worst over-test, global SRS error and arrival spread; per control its verdict, error, over-test, delay, peak and peak ratio, margins to both abort lines, its checks, energy, rms duration, kinematics and predicted peak ratio; per drive its peak and limit scale (`kind` `pulse_results`, kept as arrays, one record per pulse) |
| `results/law_calls` | Every call of the control law: the drives it returned and the delay it expects at each control; the record line says seed or iterate, the pulse it followed, the level, whether it was used and why not, its time and its values (`kind` `mimo_shock_law_calls`, kept as arrays, one record per call) |
| `end.json` | The end, as the run's state reports it, with the pulses fired and passed, the law's calls and misses and the shots |

A waveform target saves `results/target` in place of `srs_reference`,
`synthesis` and `pulse_srs`: each control's reference waveform at full level,
time from the record's start, with the standard and its share of the peak
(`kind` `transient_reference`). Each pulse's results are written when the pulse
is judged, the last pulse of the run included, and each law call as the module
makes it; nothing is held to the end of the run. Every record of a shot follows
the quiet frames the station plays before it (`pre_frames`), so a shot's firing
is its record's first sample. A shot no pulse was judged on (a pulse stopped part
way, or a drive committed and withheld before it played) is named `unjudged`; a
withheld one holds the drives committed for it and no input frames, and says
`played` false. A run that ends before its identification has no
identification and no pulses; one held by identification has its
identification and no pulses. With `record.streams` false there is no
`streams/` folder.

On the analysis side the streams become time histories, one record per shot;
each control's target SRS a `ShockSpecification` and each pulse's SRS an `Srs`,
a record per control and pulse; a waveform target a `TransientSpecification`
of every control; the transfer function matrix an `Frf` and the coherence a
`MultipleCoherence`; all in SI, opened in the Shock workspace. The synthesized
waveforms, the identification's facts, the seed, the drives each pulse played,
the law's calls and the verdicts and measures of `pulses` have no analysis
class and stay in the run record as named arrays.

The module's engine keeps its own record of every pulse and law call in memory
for its replay (`hertzforge_mimo_shock::records`); the control service no longer
writes it.

The golden folder is written by `cargo test -p sds-control --test
mimo_shock_golden_run` from a short SRS run on the simulator's linear 4 by 4
structure on records of 64 samples, with fixed seeds, its wall times, build fields
and each law call's measured duration normalized, and each shot of its streams
cut to its first 80 frames (`cut_from_frames`, on the stream and on each shot);
`scripts/make_golden_runs.sh` rewrites it.

## What a MIMO Sine Run Saves

From arm: `run.json` (with the simulator's structure by name in
`sim.structure`; after the identification, its facts in `identification`: the
level it was taken at by response, the drive-to-response lag, the frames the
station held ahead of the first drive frame at the start that lag was measured
on (`frames_ahead`; every start of the run must hold the same), the record
length, the records averaged, the line spacing, how long it played, each
drive's rms, each control's band-mean coherence, whether the gate passed, the
resonances it found and the sweep-rate warning for each, and, once the law is
built, the tracker delay factor and the transport delay the law was told),
`table.json`, `setup.json` (the configuration as accepted; resolved, the test,
the level schedule, whether the phases are specified, the controls with their
units, profiles and phase rows, the drives with their ceilings and aborts, the
limit channels with their bounds, the guards and the notch, the shaker ratings
the kinematic monitor judges, the identification's settings, the tracking
rule, the law and its parameters, the request switch and its bounds, the rates
and the simulator's structure; the derived values; the feasibility inputs and
verdict), `law/law.json` (the law's identity, its parameters as given and in
force, the shapes, test types and references it accepts, its declared values
and its guards) and `log.jsonl` (every state, the station, each start of the
station with the frames it held ahead of its first drive frame, the
identification's gate and each flagged resonance, the engage, every level change, hold and
resume, manual frequency (where the tone was sent, `to_hz` in `data`), notch in and out, refused notched reference, alarm in
and out, unusable law call, drive over its ceiling, each change of the law's
request and its outcome, the stop or trip and the end, each with its tick, its
station time, its frequency and its level in `data`), and these files, each
checked against the golden run folder (`schema/golden/runs/mimo_sine/`) by
`tests/test_run_folder_golden_mimo_sine.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, from arm, the identification included (`kind` `inputs`) |
| `streams/drives` | Every enabled drive as the device accepted it, in volts (`kind` `drives`) |
| `results/reference` | Each control's reference amplitude and phase at full level, peak, and its alarm and abort bands, on the run's band: every control's breakpoints and the points between them; the phase NaN where the run's phases are not specified (`kind` `mimo_sine_reference`) |
| `results/limit_ch<n>` | Each limit channel's bound and abort bound at full level on the run's band (`kind` `limit`), one result per limit channel |
| `results/identification_frf` | The identification: every control's and limit channel's response to every drive on its grid, a delay lagging (`kind` `frf`) |
| `results/identification_coherence` | Each control's and limit channel's multiple coherence with the drives (`kind` `coherence`) |
| `results/identification_trust` | Whether each line of the identification is trusted (`kind` `mimo_sine_trust`, kept as arrays) |
| `results/channel_levels` | Every control's, limit channel's and drive's tracked amplitude, peak, and phase against the tone, tick by tick, with the tone's frequency, the scheduled level, the sweep's direction and pass, whether a settle window was open, each control's reference (as judged, and its phase) and error, each limit channel's bound, the notch's scale (how far the whole drive vector was cut that tick) and depth (the share of the reference the controls were held to), whether a law's notched reference was taken, and the two readings (`kind` `sine_levels`, one record per 16 ticks) |
| `results/control_trace` | Every tick of the control law: whether it was called and whether as its engage, the hold it was told, the drive in force it was told, the drive it asked for and the drive played after every guard (each drive's real and imaginary parts), the miss and its reason, the call's time, its own fault judgement, its request and what came of it, the ceiling and first-drive scales, the caps that bound, the largest rotation asked for and the law's declared values (`kind` `mimo_sine_control`, kept as arrays, one record per 16 ticks) |
| `end.json` | The end, as the run's state reports it, with the records written and dropped and the run's report (per control its worst error and phase error and where, its time in alarm and its deepest notch; per limit channel its largest margin to its bound and where and the time the notch was in (the reference held down or the drive vector cut); per drive its largest amplitude and where and its ticks over its ceiling; the largest readings; the law's requests) |

Every tick is kept; a record is handed to the record's writer when its 16 ticks
are full, the last one, part full, at the end, and nothing is held to the end
of the run. A run that ends before it engages has its identification (when it
got that far) and no `channel_levels` or `control_trace`; one held by the
coherence gate has its identification and no levels. A run killed part way
leaves the records written so far and `run.json` with `complete` false, and
converts with what it has. With `record.streams` false there is no `streams/`
folder.

On the analysis side the streams become time histories; the references a
`SineSweepSpecification` of one tone with each control's own amplitude, phase
and bands (a sweep's tone one pass across the band in the direction the run
started, a dwell's its frequency held for its dwell; a stepped sine plays no
one tone, so its references stay in the run record); the levels of the last
one-way pass at the highest level a `SineLevelSet` of every control, limit
channel and drive (a sweep or a stepped sine; a dwell's levels are against
time and stay in the run record); the identification an `Frf` and its
coherence a `MultipleCoherence`; all in SI, opened in the Sine Sweep
workspace. The trust mask, every other point of the levels, the references as
judged, the errors, the notch, the readings and the law's calls have no
analysis class and stay in the run record as named arrays.

## What a MIMO Mixed Mode Run Saves

From arm: `run.json` (with the operator's words, `specification` when one is named,
and `recording`), `table.json`, `setup.json` (the setup as sent in `config`, which
holds an inline reference whole; `resolved.parts`, each part as the controller
plays it; `resolved.reference`, where the floor's reference came from, its size and
band; `resolved.controls`, `resolved.drives` with their ceilings, peaks and abort
levels, `resolved.limits`; `resolved.tolerances`, each part's alarm and abort bands
per control; `resolved.law` with both laws, `resolved.ceiling_rule` and
`resolved.fill_rule`; `resolved.identification`, `resolved.gates`,
`resolved.schedule`, `resolved.full_level_s`, `resolved.estimation` and
`resolved.acquisition`; `resolved.controller`, the controller's own settings; and
`derived`, the grid, the band, the reference's rms, its source and where each law
came from), `law/law.json` (the floor's law and the tones' law, each with its
identity, the world it comes from, whether it may drive hardware and its parameters
as given; the band and ceiling rules; and `calls`, the format of the law-call record,
`hertzforge.mimo_mixed.law_ticks.v1`, and the result that holds it; a law that is a
file has its bytes beside it) and `log.jsonl` (the controller's events, its state
changes, levels, each part coming in and going out, alarms, holds, the review's
prediction, the operator's overrides with their words, level, mode, part, stop and
abort, each as it is made), and these files, each checked
against the golden run folder (`schema/golden/runs/mimo_mixed/`) by
`tests/test_run_folder_golden_mimo_mixed.py`. Spectral results are on the floor's
band lines, matrices in the file's convention (`conj(X) Y`); levels are at the level
in force:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`), the identification included |
| `streams/drives` | Every drive as the device accepted it, in volts (`kind` `drives`), the identification's noise included |
| `results/reference` | The floor's reference spectral density matrix at full level, with each control's alarm and abort lines as spectral densities from the floor part's bands (`kind` `sdm_reference`) |
| `results/identification_frf` | The identification's transfer function matrix, each drive to each control and limit channel, the response taken the lag it measured later (`kind` `frf`) |
| `results/identification_coherence` | Each control's multiple coherence with the drives (`kind` `coherence`) |
| `results/identification_response` | The controls' spectral matrix while the drives played (`kind` `cpsd`) |
| `results/identification_drive` | The drives' spectral matrix (`kind` `cpsd`) |
| `results/identification` | The identification's facts: its level against the reference, the steps of its level search, its frames and lag, each control's band coherence and each drive's rms (`kind` `mimo_identification`) |
| `results/control_spectra` | Per record, per control: the composite autospectrum with the tones in, the residual the floor law controls (the tones taken out) and the reference (`kind` `mimo_mixed_spectra`) |
| `results/drive_spectra` | Per record, per drive: the floor law's drive autospectrum (`kind` `mimo_mixed_drive_spectra`) |
| `results/tone_levels` | Each tone through the run: its frequency, part level, whether the shared ceiling held it and the scale it applied; per control its tracked amplitude, phase, target and error, and alarm; per drive the amplitude and phase it played (`kind` `mimo_mixed_tones`) |
| `results/band_levels` | Each band through the run: its center, its ramp, whether it is folded into the floor's reference; per control its added level against the stated, and alarm (`kind` `mimo_mixed_bands`) |
| `results/drive_levels` | The run's level and each control's floor error; per drive the random part's rms, the largest magnitude played, the peak held over the last second, the tones' summed amplitude and the headroom to its peak ceiling (`kind` `mimo_mixed_drives`) |
| `results/control_trace` | Every call of the two laws in the order taken, the law-call record `law_ticks v1`: station time, the law (0 the floor's, once a loop; 1 a tone's, once a tick), the tone, the drive in force before the call and the drive taken from it, the call's time, a miss and its flags; 64 calls to a record (`kind` `mimo_mixed_control`) |
| `end.json` | The end, as the run's state reports it (the outcome and why, the drops), every override with the operator's words, with what the record counted (the test time, the level, trace and spectra records) and the station's frames |

A run that ends before identification has no identification, and none of the loop or
level results; one that ends before it engages has no law calls. The loops' spectra
are kept before each level change (`why` `level`), from the last loop at full level
when the controlled stop starts there (`full_level`) and at the end (`end`). With
`record.streams` false there is no `streams/` folder. A run killed in mid-test keeps
what it wrote: no `end.json`, and `run.json` not marked complete.

On the analysis side the floor's reference becomes a `Specification` with a record for
each autospectrum and each cross term above the diagonal, each control's alarm and
abort lines as the warning and abort limits of its autospectrum; the transfer function
matrix an `Frf`; the multiple coherence a `MultipleCoherence`; the identification's
spectral matrices a `Psd` with cross terms; all in SI, opened in the Random Vibration
workspace, until the test has an analysis of its own. The tones', bands' and drives' histories, the loops' spectra and every law
call stay in the run record as named arrays.

The golden folder is written by `cargo test -p sds-control --test
mimo_mixed_golden_run` from a short run on the simulator's linear 4 by 4 (a floor, a
tone and a band, the automatic schedule to completion), with fixed seeds, its wall
times, build fields and each law call's time normalized, and its streams cut to their
first 128 frames (`cut_from_frames`); `scripts/make_golden_runs.sh` rewrites it.

## What a TWR Run Saves

From arm: `run.json`, `table.json`, `setup.json` (the configuration as accepted;
resolved, the reference as stored with its name, SHA-256, rate, length, units
and preparation, the record it was prepared into at the rate the station runs
at with its section and pads, the identification, the inverse and the
correction, the control law and its guards, the level schedule with its gate,
its iterations and the playback's play count, the limits and the feasibility
ceilings, and the rates; the derived values; feasibility), `law/law.json` (the
law's identity, parameters and guards) and `log.jsonl` (every state, level,
play with its level, error and how it ended, alarm, trip, hold and operator
action, each with its facts in `data`), and these files, each checked against
the golden run folder (`schema/golden/runs/twr/`) by
`tests/test_twr_run_folder_golden.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, a shot for the identification and one for each play (`kind` `inputs`) |
| `streams/drives` | The drive as the device accepted it, in volts, shot for shot with the inputs, with the lag every play is aligned at (`kind` `drives`) |
| `results/reference` | The reference as imported, at its own rate (`kind` `waveform`, kept as arrays) |
| `results/target` | The target at full level: the prepared section between its pads on the record's samples, time from the section's start, with the alarm and abort bands' share of its peak (`kind` `transient_reference`) |
| `results/identification_frf` | The identification's complex transfer function, drive to control response, on the identification band, the H1 estimate (cross spectrum over drive autospectrum) whose inverse seeds the first play (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence, and the lines the correction trusts (`kind` `coherence`) |
| `results/plays` | Each play: its level, kind and iteration, its rms, peak and spectral error, whether it met the gate, its clipped samples and clamped bins, its drive and response peaks, its lag and drift, its start and length in station frames, and whether it tripped or was cancelled (`kind` `play_results`, kept as arrays, one record per play) |
| `results/law_calls` | Every call of the control law: the drive it returned at full level on the record's samples, the level and error it was handed, its caps, whether it was used and how long it took (`kind` `law_calls`, kept as arrays, one record per call) |
| `end.json` | The end, as the run's state reports it |

A play is one start and one stop of the station: its shot holds the record and
the rest pad after it, and its `pre_frames` are the pad before the section, so
the section starts at time zero. Each play's results are written when it is
judged, the last play of the run included; the play a protection ends the run
on, and one a stop or an abort cuts short, are recorded as far as the station
acquired them, their shot and their record saying `tripped` or `cancelled`.
The law is called at the seed, after an iteration play that misses its gate,
and after a playback play only when correction goes on during playback; a call
that gave no drive has NaN for it. A run held by its identification has its
identification shot and no plays. With `record.streams` false there is no
`streams/` folder. The analysis side keeps the target as a
`TransientSpecification`, which has no limits, so the alarm and abort shares
stay in its result's description; the reference as imported, each play's
measures and every law call stay in the run record as named arrays.

The golden folder is written by `cargo test -p sds-control --test
twr_golden_run` from a short run on the simulator, with fixed seeds, its wall
times, build fields and each law call's measured duration normalized, and each
shot of its streams cut to its first 128 frames (`cut_from_frames`, on the
stream and on each shot): every shot carries the station's rest pad of 1024
frames; `scripts/make_golden_runs.sh` rewrites it.

## What a MIMO TWR Run Saves

From arm: `run.json` (with the simulator's structure by name in
`sim.structure` and, in `sim.parameters`, what the structure states: its rate,
band, full level, measurement noise, responses, controls and drives, its level
rule's design (null for a linear one) and the station's transport delay; the
resonator bank's resonances and feedthrough are not there, as a structure does
not play them), `table.json`, `setup.json` (the configuration as accepted,
whole, in `config`: the channel uses with their weights, gates, ceilings and
limit bounds, the reference set by SHA-256 with its column assignment, the
conditioning, the identification with its level rule, the prediction, the
ladder with its rung rule and repeats, the law and its parameters, the
tolerances and the drive limits, the band; the derived grid, record and
section in `derived`; the reference set's facts in `reference`; the structure),
`law/law.json` (the law's identity and parameters, and its file as
`law/<sha256>.wasm` when the run uses one) and `log.jsonl` (every state, the
station, a law file's iterate as timed on the record at arm against its budget,
identification and its outcome, the prediction's hold and the answer
given, each play with its rung and verdict, each rung the operator steps to, alarms and trips
with channel, frame and value, the operator's actions and the end, each with
its facts in `data`), and these files, each checked against the golden run
folder (`schema/golden/runs/mimo_twr/`) by
`tests/test_run_folder_golden_mimo_twr.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, a shot for each of the identification's records (`what` `identification`, `step` `probe`, then `check 1`, `check 2` and on for each step up it took, then `estimate`) and one for each play (`play`, counted from 0; `kind` `play` or `repeat`; its rung as `level_db`; `lag_frames`, the output lag it was aligned with; `outcome` `judged` or `tripped`, and `cancelled` for a play stopped before it was judged) (`kind` `inputs`) |
| `streams/drives` | Every drive as the device accepted it, in volts, shot for shot with the inputs (`kind` `drives`) |
| `results/reference` | Each control's reference as conditioned, then each monitor's that has a column, at full level, on the record's samples from its start (`kind` `transient_reference`) |
| `results/identification_frf` | The identification's transfer function matrix, each drive to each control, on its grid (`kind` `frf`) |
| `results/identification_coherence` | Each control's multiple coherence with the drives, and whether each line is trusted (`kind` `coherence`) |
| `results/identification` | The model's condition number on each line, with the identification's grid, level, level rule and lag (`kind` `identification`, kept as arrays) |
| `results/prediction` | Before the first play, each control's unreachable share on the trusted lines against its gate and whether it holds the run, the share on untrusted lines (`untrusted_pct`) and the two together (`unreachable_total_pct`), each drive's predicted peak and rms at full level against its ceiling, and the hold's answers (`hold_answers`), written once the hold is answered (`kind` `mimo_twr_prediction`, kept as arrays) |
| `results/plays` | Each play as judged: its rung, kind and verdict; per control its rms, peak and spectral errors and whether it passed; its readings, law call, alarms and trip (an envelope trip with the play's worst excursion, `worst`), and the rms of its drive at full level (`full_level_drive_rms`) (`kind` `mimo_twr_plays`, kept as arrays, one record per play) |
| `results/law_calls` | Every call of the control law: seed or iterate, the play it followed, whether it was used and why not, its time, its values and its model report (`kind` `law_calls`, one record per call) |
| `results/drives` | The passing drive of each rung, with the rung and play (`kind` `mimo_twr_drives`, kept as arrays) |
| `results/last_drive` | The last drive in force at full level (`kind` `mimo_twr_drives`, kept as arrays) |
| `end.json` | The end, as the run's state reports it (an envelope trip with the play's worst excursion, `trip.worst`), its summary, and the engine's own record of the run (every play's report, the identification's facts, the prediction, the hold's answers, the law's calls and the trips). Two times: `end.at_s` is the time on the station (`station_frames` over the rate), and `summary.elapsed_s` the wall time from start to the end, which includes any hold or review and on the simulator is shorter |

Each play's results are written when the play is judged, and each law call as
the module makes it; the drives are written at the end. A run that ends before
its identification has no identification and no plays; one held by its
prediction has its identification and prediction and no plays until the hold
is answered; a run killed in mid-test has no `end.json` and no drives, and
converts with what it has. With `record.streams` false there is no `streams/`
folder.

On the analysis side the streams become time histories, one record per shot;
the reference a `TransientSpecification` of every control; the transfer
function matrix an `Frf` and the coherence a `MultipleCoherence`; all in SI,
opened in the Transient workspace. The identification's facts, the
prediction, the plays, the law's calls and the drives have no analysis class
and stay in the run record as named arrays.

## What a Random Run Saves

From arm: `run.json`, `table.json`, `setup.json`, `law/law.json` (the built-in
control law and its guards) and `log.jsonl`, and these files, each checked
against the golden run folder (`schema/golden/runs/random/`) by
`tests/test_run_folder_golden.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`) |
| `streams/drives` | Every enabled drive as the device accepted it, in volts (`kind` `drives`) |
| `results/reference` | The reference and its alarm and abort bands at 0 dB on the run's lines (`kind` `envelope`, kept as arrays) |
| `results/identification_frf` | The system identification's complex transfer function, drive to control response, the H1 estimate (cross spectrum over drive autospectrum), whose squared magnitude is the structure's gain the control law starts from (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence (`kind` `coherence`) |
| `results/control_psd` | Each control channel's spectrum as that loop measured it (`values`), the loop's own composite of them (`loop_composite`), and the control estimate (`composite`), the composite averaged over loops that the control law and the envelope act on (`kind` `psd`, one record per keeping) |
| `results/response_psd` | Every enabled input's spectrum (`kind` `psd`, one record per keeping) |
| `results/drive_psd` | The drive's spectrum (`kind` `psd`, one record per keeping) |
| `end.json` | The end, as the run's state reports it |

The spectra are kept from the last control loop before each level change
(`why` `level`), from the last loop at full level when a controlled stop starts
there, however short its ramp (`full_level`), from the last loop of the run
(`end`), and when a protection trips, from the loop it tripped on (`trip`; after
an envelope abort its composite is the estimate the envelope judged, which can be
a new level's own); each record's line says which (`why`), the level
the loop ran at, the loop and the station frame. The control estimate averages
the loops it has seen, as many as the run's control degrees of freedom need (at the
default 120 and 4 averages a loop, about 15), carried to each loop's drive: it is the
smoother of the two, and the loop's own `loop_composite` and channel spectra are
what the control reached on that loop. Read those, not `composite`, for a record kept
while the level moves: the estimate is stated at the level the ramp had reached by the end
of the loop, the spectra are what was measured on the way there, and in a controlled
stop's last loop (`end`) the two have been 11.8 dB apart. On the analysis side each record
is one record of its `Psd` per channel, labeled by its index (`record 1`), and a
report compares the full-level record with the specification: the figure draws it,
its caption names it and the bars judge it. A run with no full-level record (one
written before it was kept, or one that stopped before full level) is compared from
all its records, as any `Psd` of several records is. A run with a limit adds
`results/limit_ch<n>` for each limited channel, its ceiling on the lines it
covers (`kind` `limit`). With several control channels the identification is of
their composite, built by the run's composite rule and weights from each control's own
transfer function, written as `composite_frf` and `composite_coherence` and kept
as arrays. With `record.streams` false there is no `streams/` folder. A run that
ends before its system identification has no identification or spectra. An armed
run that `random.reset` or `random.clear` replaces is closed, not abandoned: its
`end.json` has the outcome `reset` or `cleared`, its log an entry naming who sent
it, and `run.json` is complete.

The golden folder is written by `cargo test -p sds-control --test
random_golden_run` from a short run on the simulator, with fixed seeds, its wall
times and build fields normalized; `scripts/make_golden_runs.sh` rewrites it.

## What a Sine Run Saves

From arm: `run.json`, `table.json`, `setup.json` (with `resolved.test`, the
sweep, dwell, step or resonance search as resolved, `resolved.profile`, the
breakpoints with the quantity each was given in and the acceleration the
controller makes of it there, `resolved.limits` with the notch in
`resolved.aborts`, and `resolved.controller`, the controller's own
configuration), `law/law.json` (the law's identity, its parameters and its
guards; a law file is named by its SHA-256, its bytes are not copied) and
`log.jsonl`, and these files, each checked against the golden run folder
(`schema/golden/runs/sine/`) by `tests/test_run_folder_golden_sine.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`), the identification's burst included |
| `streams/drives` | The drive as the device accepted it, in volts, and the reference output's when there is one (`kind` `drives`) |
| `results/reference` | The profile and its alarm and abort bands at 0 dB, peak, on the run's band: its breakpoints and points between them (`kind` `envelope`) |
| `results/identification_frf` | The identification's complex transfer function, drive to control response, on the band the gate judges, the response taken the lag it measured later: the H1 estimate (cross spectrum over drive autospectrum), whose magnitude is the structure's gain the feedforward starts from (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence (`kind` `coherence`) |
| `results/channel_levels` | Each input's tracked level, peak, and phase against the drive, with the tone's frequency, the scheduled level, the direction (+1 rising, -1 falling, 0 standing), the pass (the one-way sweep, counted from 0, which changes when the sweep turns or the level changes), and the control point's target, measured value and drive, as the run went (`kind` `sine_levels`, about twenty points a second, records of 64) |
| `results/control_trace` | Every call of the control law: time from engage, frequency, target, measured, the drive in force, the law's output, the drive the core took, the prediction, why the core held, a miss, a cap, the call's time and the law's declared values (`kind` `sine_control`, records of 64 calls) |
| `end.json` | The end, as the run's state reports it |

A run with a limit channel adds `results/limit_ch<n>`, its lines on the run's
band: the level the notch holds it to and its abort bound (`kind` `limit`). With
`record.streams` false there is no `streams/` folder. A run that ends before
identification has no identification; one that ends before it engages has no
levels and no trace.

On the analysis side a sweep or a dwell becomes a `SineSweepSpecification` of
one tone over the control channels (a sweep's tone is one pass across the band
in the direction the run started, at its rate and law), and a sweep's or a step
test's `channel_levels` a `SineLevelSet`: the last one-way sweep at the highest
level the run reached, where the tone moved. Every point of every pass, a
dwell's levels against time, the trace, the reference and the limit lines stay
in the run record as named arrays. A step test and a resonance search have no
specification: their profile stays in the setup.

The golden folder is written by `cargo test -p sds-control --test
sine_golden_run` from a short sweep on the simulator (two sweeps at full level, so
the outcome judges points past the controller's settle window after the step), with
fixed seeds, its wall
times, build fields and each law call's measured duration normalized, and its
streams cut to their first 1024 frames (`cut_from_frames`): the identification's
burst alone is 131 072 frames;
`scripts/make_golden_runs.sh` rewrites it.

## What a Mixed Mode Run Saves

From arm: `run.json`, `table.json`, `setup.json` (with `resolved.profile`, the
floor's breakpoints as anchors in g²/Hz with the alarm and abort bands that hold
from each; `resolved.parts`, every part with its window, its sweep, dwell or
follow, its level (a tone's amplitude or profile, a narrowband's density and
width) and its bands; the level schedule, the limits and aborts with the summed
drive's ceiling and abort, the control settings with both laws' guards, and
`resolved.controller`, the controller's own configuration), `law/law.json` (both
roles' laws, their parameters and their guards) and `log.jsonl`, and these files,
each checked against the golden run folder (`schema/golden/runs/mixed/`) by
`tests/test_run_folder_golden_mixed.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order, from the identification on (`kind` `inputs`) |
| `streams/drives` | The drive as the device accepted it, in volts (`kind` `drives`) |
| `results/reference` | The floor's reference and its alarm and abort bands at 0 dB on the run's lines (`kind` `envelope`) |
| `results/identification_frf` | The identification's complex transfer function, drive to each control response, on the floor's band, the response taken the lag it measured later (`kind` `frf`) |
| `results/identification_coherence` | Its ordinary coherence per control channel, the composite the gate judged and the lines the control trusts (`kind` `coherence`) |
| `results/control_psd` | Each control channel's spectrum with the tones in, the composite, and the reference at the level in force with its alarm and abort lines (`kind` `psd`, one record per keeping) |
| `results/residual_psd` | Each control channel's spectrum with each tracked tone taken out, the composite, and the lines left out of the floor's average (`kind` `psd`, one record per keeping) |
| `results/drive_psd` | The random part of the drive (`kind` `psd`, one record per keeping) |
| `results/tone_levels` | Each tone's frequency, target, tracked level, error, drive and tracked phase against its drive per control channel, and whether it plays, as the run went (`kind` `mixed_tone_levels`, records of 32 points) |
| `results/band_levels` | Each narrowband's center, width, reference, measured level, error, degrees of freedom, drive and whether it plays, as the run went (`kind` `mixed_band_levels`, records of 32 points) |
| `results/floor_levels` | The floor's rms over its clean lines against its reference's, its error, its drive and its alarm, as the run went (`kind` `mixed_floor_levels`, records of 32 points) |
| `results/control_trace` | Every call of both laws, in the order the controller took them: time from engage, the law, the tone, the drive in force and the drive taken, the call's time, a miss and its flags (`kind` `mixed_control`, records of 64 calls) |
| `end.json` | The end, as the run's state reports it |

The spectra are kept from the last chunk before each level change (`why`
`level`), from the last chunk at full level when the controlled stop starts there
(`full_level`), and from the last chunk of the run that had the floor's loop
(`end`); each record's line says which (`why`), the level in force and the station frame. The parts' levels are one
point a chunk (about a quarter second of station time) from engage. The laws'
calls are taken from the controller between chunks and written by the record's
writer; nothing writes them on the loop's thread. A run with a limit adds
`results/limit_ch<n>`, its ceiling on the lines it covers (`kind` `limit`). A
test with no tone has no `tone_levels`, one with no narrowband no `band_levels`.
With `record.streams` false there is no `streams/` folder. A run that ends before
its identification has no identification; one that ends before the loop engages
has no spectra, levels or trace.

On the analysis side the floor becomes a `Specification`, carrying each
narrowband as a `Narrowband` and the width the service leaves out around each
tone (`tone_exclusion`), and the tones of a constant amplitude, fixed or swept
one pass in the direction the run started, a `SineSweepSpecification` named
`Tones`; `MixedSpecification(floor, tones)` puts them together. A tone that
follows another or whose amplitude is a profile has no analysis class: it stays
in the setup, and the conversion says so. The spectra become `Psd`s, the
identification an `Frf` and a `Coherence`; the parts' levels, the trace, the
reference and the limit lines stay in the run record as named arrays.

The golden folder is written by `cargo test -p sds-control --test
mixed_golden_run` from a short run on the simulator on a coarse grid, with fixed
seeds, its wall times, build fields and each law call's measured duration
normalized, and its streams cut to their first 256 frames (`cut_from_frames`);

## What a MIMO Random Run Saves

From arm: `run.json` (with the operator's words, `specification` when one is named,
and `recording`), `table.json`, `setup.json` (the setup as sent in `config`, which
holds an inline reference whole; `resolved.reference`, where the reference came from
(inline, or a reference file by its path and SHA-256), its size, its labels, its
control space, its band as line indexes and in hertz and its line spacing;
`resolved.channels`, the control channels with their bands, the drives with their
ceilings, abort levels, peaks, shakers and moving masses, the limit channels, and
`virtual_limits` when there are any, each with its weights, source, ceiling, margin and
headroom over the reference;
`resolved.space` with any transformations; `resolved.law`, `resolved.estimation`,
`resolved.identification`, `resolved.control` (the loop and averaging settings, the
caps, the law's budget and misses, the ramps, the soft start), `resolved.schedule`;
`resolved.controller`, the controller's own settings; `resolved.setup_hash` and
`resolved.seed`; and `derived`, the grid, the band and the snapshot cadence),
`law/law.json` (the law's identity, the parameters as given, every parameter value
the run holds in the manifest's order, and its guards; a law that is a file has its
bytes beside it, named in `file`) and `log.jsonl` (the controller's events, its state
changes, levels, alarms, overrides, law misses and trips, and the operator's stops and
aborts, each as it is made), and these files, each checked against the golden run
folder (`schema/golden/runs/mimo_random/`) by
`tests/test_run_folder_golden_mimo_random.py`. Spectral results are on the band's
lines (outside it nothing is driven or controlled), matrices in the file's convention
(`conj(X) Y`), referred to full level:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`), the noise floor and the identification included |
| `streams/drives` | Every drive as the device accepted it, in volts (`kind` `drives`), the identification's noise included |
| `results/reference` | The reference spectral density matrix in the control space, with each controlled quantity's alarm and abort lines as spectral densities (`kind` `sdm_reference`) |
| `results/identification_frf` | The identification's transfer function matrix, each drive to each control and limit channel, the response taken the lag it measured later (`kind` `frf`) |
| `results/identification_coherence` | Each controlled quantity's multiple coherence with the drives (`kind` `coherence`) |
| `results/identification_response` | The control channels' spectral matrix while the drives played (`kind` `cpsd`) |
| `results/identification_noise` | The control channels' spectral matrix with the drives off, the noise floor (`kind` `cpsd`) |
| `results/identification_drive` | The drives' spectral matrix (`kind` `cpsd`) |
| `results/identification_cross` | Each control and limit channel's cross spectrum with each drive (`kind` `cpsd`) |
| `results/identification` | The transfer function's condition number per line and the rms each drive played, with the setup hash, the level, the frames, the steps, the lag and whether the set was loaded (`kind` `mimo_identification`) |
| `results/drive_spectra` | Each loop: every drive's spectral density in force; its record line is the loop's summary (level, state, errors, drive rms, what the guards did, timing, misses in a row) (`kind` `psd`) |
| `results/control_spectra` | Each loop that judged the response: every controlled quantity's spectral density and its error against the reference, dB (`kind` `psd`) |
| `results/control_sdm` | The controlled quantities' full spectral matrix at the first loop at full level, every 30 s of loops and at the last loop at full level (`kind` `cpsd`) |
| `results/drive_sdm` | The drives' full spectral matrix at the same loops (`kind` `cpsd`) |
| `results/law_calls` | Every call of the control law, in its own space: the response, transfer function and multiple coherence it was given, the drive in force, the cross spectrum when the law takes it, and the drive it returned (Hermitian matrices packed by their upper triangle); while the FRF is updated, also that loop's own spectra (`loop_response`, `loop_response_drive`, `loop_drive`; NaN on a call with none) with their frames in the record line (`loop_frames`); the record line says seed or iterate, the loop, the outcome, a miss's words and the law's declared values (`kind` `mimo_law_calls`) |
| `end.json` | The end, as the run's state reports it, with what the record counted (loops, law calls, the snapshots' loops) and the report: each controlled quantity's rms, its reference's and its error, each drive's rms and smallest cap, the gates and the overrides |

A run with virtual limits adds `results/virtual_limits` when it ends (`kind`
`virtual_limits`): each one's `weights` over the controls, and on the band's lines its
`ceiling`, the `loops_acted` (loops whose proposed drive was predicted over the ceiling and
scaled down), and its measured density on the last loop at full level (`psd_last`) and the
highest of any (`psd_highest`), NaN when no loop was at full level. The loop summaries in
`results/drive_spectra` name the virtual limits that acted, with the lines and the worst.

A run whose controls were taken out of control at the gate adds
`results/reference_after_exclusion`, the reference reduced to the controls kept. A run
that ends before identification has no identification; one that ends before it
engages has no loops and no law calls but its prediction's seed. With `record.streams`
false there is no `streams/` folder.

A run given a stored model (`docs/article-model.md`) says so in `setup.json`'s `model`, as it
was at arm, and in `end.json`'s `model`, as the run left it: the model's content hash and
folder, the level read, the mode asked for and the one in force, whether it was held, the
comparison of the two identities, and every check with its reading, gates, verdict, action
and exposure (seconds, and each gauge's rms). In a Random, Mixed Mode or TWR run the check after
the test is the last of these: it has the reading against the run's own check before the test
(`against_before`) and the new model it stored, if any (`renewed`), and a check taken from the test
before names its ledger entry (`relied_on`). Each of them is also an entry of kind `model`
in `log.jsonl` as it is made. When the model was held, `results/identification_frf` and
`results/identification_coherence` are the model's on this test's lines, the spectral
matrices are the check burst's, and `results/identification` carries the model's hash in
`held_model`. A Random, Mixed Mode or TWR run keeps no `results/identification`; its
`identification_frf` and `identification_coherence` carry `held_model` themselves, and
its spectral densities, where it has any, are the loop's own. In a TWR run each play of
a check burst is a shot of the streams with `what` `check_burst` and its `part`, from 0.
The conversion keeps both `model` members in the run record, with the rest of the two
files.

On the analysis side the reference becomes a `Specification` with a record for each
autospectrum and each cross term above the diagonal, the controlled channels' alarm and
abort lines as the warning and abort limits of their autospectra; the transfer function
matrix an `Frf`; the multiple coherence a `MultipleCoherence`; each spectral matrix and
cross spectrum, each loop's spectra and the snapshots a `Psd` with cross terms, a record
per loop; all in SI, opened in the Random Vibration workspace. The condition numbers,
the drives' rms, each loop's errors and the law's calls stay in the run record as named
arrays. Under virtual control the controlled quantities are degrees of freedom, not
channels of the table, so the reference, the coherence and the controlled spectra stay
as arrays, and the conversion says so.

The golden folder is written by `cargo test -p sds-control --test
mimo_random_golden_run` from a short run on the simulator's 4 by 4 structure, with fixed
seeds, its wall times, build fields and each loop's measured durations normalized, and
its streams cut to their first 128 frames (`cut_from_frames`);
`scripts/make_golden_runs.sh` rewrites it.

## What a Recorder Run Saves

From start: `run.json`, `table.json` (every row, enabled or not), `setup.json`
(`config` as accepted; `resolved`, the acquisition at the programmed rate, the
recorded rows with their ranges, the outputs (none), the trigger with its
hysteresis and its frames, the analysis and the capture with its floor;
`derived` at the programmed rate; and `overload`, the overload indicator's
fraction and definition) and `log.jsonl`, and these, each checked against the
golden run folder (`schema/golden/runs/recorder/`) by
`tests/test_run_folder_golden_recorder.py`:

| File | What |
|---|---|
| `streams/rec_NNNN` | One recording of every recorded row, in table order, at the programmed rate (`kind` `recording`): `telemetry.f32`, `stream.json` and `capture.json` |
| `end.json` | The end, as the run's state reports it, each row's statistics over the run, and each recording's frames, gaps and fault |

A Recorder run has no law and no results: its analysis is live only. Monitoring
saves no samples, so a run that made no recording has no `streams/` entries. A
recording's pre-window is its first `pre_frames` frames, before its trigger, and
converts to negative time.

The golden folder is written by `cargo test -p sds-control --test
recorder_golden_run` from a short level-triggered run on the simulator, its wall
times, build fields and what depends on when the stop arrived (the frames
acquired, the rows' statistics) normalized; `scripts/make_golden_runs.sh`
rewrites it. It holds no gap: a gap needs a disk that falls behind, which a test
cannot make the same every time, so gaps are tested on the Recorder's writer and
on the reader.

## What an Explorer Run Saves

From start, before the station is opened: `run.json` (with the run's
`metadata`; its `grid` is the rate asked, the block, the output lookahead, the
pipeline and the band until the station has programmed its rate, then the
station's own, `actual` true, and the streams' `fs_hz` with it), `table.json`,
`setup.json` (`config` as accepted; `resolved`, the acquisition, the band and
the start frequency, the drive row with its ceiling and the 0 V start, the
slews, the ramp's span, the display's FFT, the survey's channel, unit, window and
peak level, the acquired inputs, every abort in force and the folder's name;
and `derived` as configured) and `log.jsonl`, and these, each checked against
the golden run folder (`schema/golden/runs/explorer/`) by
`tests/test_run_folder_golden_explorer.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`) |
| `streams/drives` | The drive as the device accepted it, in volts (`kind` `drives`) |
| `results/survey` | The survey line at the end: the control row's amplitude at the tone, peak, at each frequency the tone visited, ascending, with its highest point (`kind` `survey`) |
| `results/spectra` | Each acquired channel's last display window at the end: its amplitude spectrum, peak, from one Hann window corrected so a tone reads its amplitude, magnitude only (`kind` `amplitude_spectrum`) |
| `end.json` | The end, as the run's state reports it, the state itself, and what the run measured: each acquired channel's rms, the measured frequency, the control row's derived motion and the survey's peak |

Every steering verb the run took is a log entry of kind `intent`, its `data`
the verb's facts: `t_s`, the generated `frame` it took effect at, the
`input_frame` it was taken at, and what was asked, adopted and clamped. With
`record.streams` false there is no `streams/` folder. A survey with no point
has no `results/survey`, and a run that ended before its first display window
no `results/spectra`. Explorer has no law.

Before Explorer wrote this folder it kept one of its own, with the same name:
`explorer.json` (the configuration, the station, the rates and the derived
values) is now `run.json` and `setup.json`; `intents.jsonl` is the log's
`intent` entries; `survey.json` is `results/survey`; and `end.json` is
`end.json`, which still holds the state.

On the analysis side the streams become time histories. The survey and the
spectra are magnitudes with no phase, which no analysis class holds, so they
stay in the run record as named arrays.

The golden folder is written by `cargo test -p sds-control --test
explorer_golden_run` from a short run on the simulator: the tone at 200 Hz
raised to 0.1 V pk once the first frames have passed, held until the survey has
its point, and stopped. Explorer is steered by hand, so what follows the wall
clock is normalized: the wall times, the build fields, the folder's path, the
station frames (of the log, of the intents, of the end), the run's health, what
it measured, and the values of the survey's levels and of the spectra (their
shapes, channels and units are kept). Its streams are cut to their first 256
frames, before the first steer (`cut_from_frames`);
`scripts/make_golden_runs.sh` rewrites it.

## What a Playback Run Saves

From start, before the station is opened: `run.json` (with the run's
`metadata`; its `grid` is the drive file's own rate, which the station must
program or the start is refused), `table.json`, `setup.json` and `log.jsonl`.
`setup.json` holds `config` as accepted; `resolved`: `control`, the words "open
loop, no control law" (the file is played as it is, scaled by the level, and
nothing is corrected from the response), the drive file (its folder, its
SHA-256, its rate, samples and channels, each with the drive row it plays on,
and its sidecar `drive.json` whole, with the source it was converted from and
the fixes made to it), the map, the level and its gain, the ceiling, the
pre-roll and post-roll, the stop (40 dB over 3 s, then zero), the inputs and
the drives, every abort in force (the ceiling, each row's abort limits from the
channel table, the input overload, the underrun and the reader's failure) and
the folder's name; `check`, the check report the run was configured with (each
channel's peak, start and end values, its velocity and displacement taken as an
acceleration with their end values and peaks, pass or fail with the reason);
and `derived`. Then these, each checked against the golden run folder
(`schema/golden/runs/playback/`) by `tests/test_run_folder_golden_playback.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`), from the station's first frame until past the drive's last recorded frame by the station's input delay |
| `streams/drives` | Every drive as the device accepted it, in volts, in table order (`kind` `drives`), frame for frame with the inputs: the pre-roll's zeros (the station's lead-in first), the file at the level from the pre-roll's last frame, then the post-roll, or the stop ramp and one station block of zeros after it. A completed run's drives are the pre-roll, the file and the post-roll exactly; the zeros played after them, while the inputs come back, are not recorded |
| `results/playback_check` | The check report (`kind` `drive_check`, the report whole in its description) and, per file channel, its peak, start, end, velocity and displacement end values and peaks, and the envelopes of the drive, the velocity and the displacement (each bucket's minimum and maximum), in V, V s and V s² |
| `results/playback_outcome` | How the run ended (`kind` `playback_outcome`): `ended` (`completed`, `stopped` or `aborted`), the `outcome` and its reason in words, whether the emergency stop was issued and a response abort's trip; arrays `played` (file samples), `played_s` and `generated` (frames from the station's first, the rolls included) |
| `end.json` | The end, as the run's state reports it, the samples played of the file's, and the state itself, with the loop's `health` (`engine_ticks`, `worst_tick_ms` against `budget_ms`, `health_faults`, `ring_overruns`) |

The log has an entry for the check (`check`, `data.event` `check_passed`),
the arm (`state`, `armed`), each phase as it begins with the generated frame
it began at (`pre_roll`, `playing`, `post_roll`, `post_roll_done`, `stop`,
`stopped`, `zeroed`), an operator's stop or abort and who asked
(`operator`), a trip (`trip`), an underrun (`underrun`), an abort (`abort`),
an overload (`overload`) and the outcome (`outcome`). A start refused (the
file changed since its check, a rate the station does not run, the station or
the record refusing) is a `state` entry, beside a `check` entry when the file or
its rate refused it, and ends the run `arm_refused`. With `record.streams` false there is no `streams/` folder.
Playback has no law.

The golden folder is written by `cargo test -p sds-control --test
playback_golden_run` from a short run on the simulator (one input, one drive,
2048 Hz): a half-second burst at -6 dB with an eighth of a second of pre-roll
and of post-roll, played to its end. What follows the wall clock is
normalized: the wall times, the build fields, the folders' paths, the station
frames and the read-ahead's fill. Its drive stream is whole, 1536 frames; its
input stream is cut to the same 1536 frames (`cut_from_frames`);
`scripts/make_golden_runs.sh` rewrites it.

## What a Modal Test Run Saves

From start, before the station is opened: `run.json` (`test` `modal_test`, with
the run's `metadata` and, when the configuration names one, its
`specification`; its `grid` adds `analysis_block`, the setup's block, and
`df_hz`, the line spacing), `table.json`, `setup.json` and `log.jsonl`.
`setup.json` holds `config` as accepted; `resolved`: `control` (impact mode:
the words "no drive: impact mode writes no drive sample"; shaker mode: "open
loop, no control law", each shaker playing its source at its level), the input
rows and the drive rows (none in impact mode), `windows` (the analysis window,
the force window's `pre_frames`, `width_frames` and `fall_frames`, and the
exponential window's `tau_s`, `inv_tau_per_s`, `end` and `added_damping`, each
null when off), `capture`, in shaker mode the `stop` (40 dB over 3 s, then
zero) and the `aborts` in force (with `latency`: `bound_s`, the station's
characterized time from an abort to the drive at zero, and `from`, where it comes
from; null on a station with none, the words then saying what bounds it in the
loop), and on the simulator the simulated `structure`
(its modes, scale, shapes, the hammer's force and the impulse responses'
length); `check`, the check report the run was configured with (the rate, the
block, the band and its lines, the estimator, the averages, the references, the
responses, every point's DOFs, and the mode's settings; in impact mode the
trigger's signed `level`, its `polarity` and the words of what it `watches`). Then these, each checked
against the golden run folders (`schema/golden/runs/modal_test/impact_roving/` and
`schema/golden/runs/modal_test/shaker_burst_random/`) by
`tests/test_run_folder_golden_modal_test.py`:

| File | What |
|---|---|
| `streams/inputs` | Every measured row as read from the station, in table order (`kind` `inputs`), from the station's first frame |
| `streams/drives` | Shaker mode only: every drive as the device accepted it, in volts (`kind` `drives`), frame for frame with the inputs. Impact mode opens no drive row and has no `drives` stream |
| `results/modal_frames` | Repeating, a line per hit or frame taken (`event` `taken`) and per change of its status (`event` `status`): the tile (`n`, `seq`, `status`, `reason`, `overload`, `double_hit`, `start_frame`, `decay` (on a hit or a burst frame `{"row","ratio","warning"}`, the decay check of `schema/PROTOCOL.md`, after the windows; otherwise null); in impact mode `peak`, `tip_warning`, `force_window_cut` and the hit's whole `report`, whose `double_hit` is null or `{"frame","peak","ratio"}` and whose frames count from the block's start; with a target `target_verdict` and `target_diff_pct`) and its `point`; array `span` (`f8` `[2]`, unit `frame`), the first station input frame and the length |
| `results/modal_frf` | Repeating, a record per measured point (`kind` `frf`, `layout` `["response","reference","line"]`, the abscissa in Hz from the band's first line, `windows` as in `setup.json`); array `frf`, `c16` `[responses, references, lines]`, unit response over reference (`g/lbf`). The line: `measurement` (from 1), `point` (from 0), `replaces` (the measurement it replaces, or null), `averages`, `estimator` (`H1`, `H2` or `Hv`; `matrix H1` with several references), the point's `rows` (each reference and response with its `index`, `node`, `direction` and `unit`) and `decay`, the largest decay check over the hits or frames averaged (null when none was checked) |
| `results/modal_coherence` | Repeating, the same lines (`layout` `["response","line"]`): array `coherence` with one reference, `multiple_coherence` with several, `f8` `[responses, lines]` |
| `results/modal_reference_spectra` | Repeating, the same lines (`layout` `["reference","line"]`): array `autospectra`, `f8` `[references, lines]`, unit the reference's squared per Hz (`lbf^2/Hz`); with several references also `condition_number`, `f8` `[lines]` |
| `results/modal_outcome` | Once at the end (`kind` `modal_outcome`): the `mode`, the `outcome` and its `reason` in words, whether the emergency stop was issued, the `totals` (`accepted`, `taken`, `points_measured`, `points_planned`) and the per-point `counts`; arrays `accepted`, `taken`, `points_measured` and `points_planned`, each `f8` `[1]` |
| `end.json` | The end, as the run's state reports it, the `totals`, each stream's frames, drops, gaps and fault, and the state itself |

Every record is written as it is made, off the run's thread: a test cut off
part way leaves every finished point's FRF, coherence and spectra, and every
hit taken, on the disk, with `run.json` `complete` false and no `end.json`. A
point measured again is a new record whose `replaces` names the earlier one; a
reader takes each point's last record.

The log has an entry for the configure and the start (`state`, `data.event`
`started`), each state the run enters (`state`, `data.event` `state`; impact mode enters
`arming` on every arm and re-arm, then `armed` once the pre-trigger is full), each
point selected (`selected`), each hit or frame and its status (`hit`), each
point measured (`result`, with its `measurement` and `replaces`), the first hit or
frame of a measurement over the decay check's threshold (`warning`, `data.event`
`response_not_decayed`, with the `point`, `seq`, `row` and `ratio`), a drive
start (`drive_start`), an operator's verb and who asked (`operator`), a point cleared
(`operator`, `clear_point`), a force
target set from a hit (`operator`, `target_from_hit`), an abort (`abort`) and
the outcome (`outcome`). With `record.streams` false there is no `streams/`
folder. The Modal Test has no law.

The golden folders are written by `cargo test -p sds-control --test
modal_test_golden_run` on the simulator, at 1024 Hz with a band to 200 Hz:
`impact_roving`, a roving hammer over three points, two hits a point, a
512-frame block, the force and exponential windows on; and
`shaker_burst_random`, two shakers playing burst random (seed 7, 40 percent of
the frame) at one point, a 1024-frame block, matrix H1 over four frames.
What follows the wall clock is normalized: the wall times, the run's unique
identity, the build fields, the folders' paths and the station frames when
the run ended. Each stream is cut to its first 1024 frames, 512 in the shaker
folder (`cut_from_frames`); `scripts/make_golden_runs.sh` rewrites them.

## What a Model Finder Run Saves

From the arm, before the station is opened: `run.json` (`test` `model_finder`),
`table.json`, `setup.json`, `law.json` when the configuration names a control
law, and `log.jsonl`. `setup.json` holds `config` as accepted; `check`, the
check the run was configured with, whose `plan` is the levels, the ceiling, the
expected time and the expected exposure; and `resolved`: `control` (open loop:
each burst is shaped from the model in hand and not corrected while it plays),
`law`, the `ceiling` and the `protections` in
force, each with who changed it, when and why, and the `stop`. Then these, each checked against the golden run
folder (`schema/golden/runs/model_finder/smooth/`) by
`tests/test_run_folder_golden_model_finder.py`:

| File | What |
|---|---|
| `streams/inputs` | Every enabled input as read from the station, in table order (`kind` `inputs`), from the station's first frame: the noise floor, the surveys, the bursts and the pauses between them |
| `streams/drives` | Every drive as the device accepted it, in volts (`kind` `drives`), frame for frame with the inputs. The station stops between the parts of a run. The drive it still holds then, which a real station plays out and the simulator lets go of, and a ramp the station makes on its own at a stop, have no input frame and are not in the file, so what follows a stop is still at its own frame of the inputs. This is tested on the simulator and on an emulated station, which holds more than a second of drive; Model Finder is not offered on a hardware station yet |
| `results/finder_limit` | The full-level limit every burst was held under (`kind` `limit`, `layout` `["watched gauge","line"]`, the abscissa in Hz from the band's first line; the watched gauges are the controls and then the limit gauges): array `limit`, `f8` `[watched gauges, lines]`, unit squared per Hz |
| `results/finder_bursts` | Repeating, a record per burst (`kind` `finder_burst`): the burst as the run's state gives it (`n`, `asked_db`, `kind`, `outcome`, `reached_db`, `level` (the level of the model it left, counted from 0, the survey; null when it left none), `measured_db` (the level measured over the controls, in dB of the highest test at full level, as a stored model states its levels; null with `level`), `stages_db`, `time_s`, `ceiling_s`, `controls`, `drives`, `headroom`, `worst_measured`, `highest`, `worst_expected`, `over_limit`, `lowered_lines`, `verdict`, as in `schema/PROTOCOL.md`), and its PSDs at the level it reached: arrays `asked` `[controls, lines]`, `predicted` and `measured` `[gauges, lines]` (`measured` is NaN for a burst that left no level) and `drives` `[drives, lines]`, unit squared per Hz |
| `results/finder_outcome` | Once at the end (`kind` `finder_outcome`): the last state's `ceiling`, `protections`, `progress`, `surveys`, `repeat`, `resonances`, `exposure`, `closing`, `released`, `model` (its folder, `content_hash` and levels, or null with `model_problem`) and `end`; arrays `driven_s`, `ceiling_s` and `bursts`, each `f8` `[1]` |
| `model` | The article model the run stored (`docs/article-model.md`), a folder: the response, coherence and noise at every level reached, the resonances and the limits. Its `made_by` is `model_finder` and it names this run. Absent when the run ended before both opening surveys were measured, or was aborted |
| `end.json` | The end, as the run's state reports it, the `model`, each stream's frames, drops, gaps and fault, and the state itself |

`time_s` of a survey or a burst, and `clock.driven_s`, say how long the output
played. On a station with an output buffer that is, to the frame, the drive the
station accepted and its own ramp to zero after it, so it is more than the
frames of the part in `streams/drives`: the drive the station still held at the
stop, and the ramp, came out after the last frame that was read. An abort, a
trip or a fault makes a station drop what it holds and has not played. How much
is not known, so there the time is what the station had accepted, which is the
most it can have played. A fault inside the service itself (a panic) is the
exception: both numbers then stop at the last whole step the run took, and what
the station accepted after it is not in them, so they can read low. In one such
case 52,970 frames were told and 56,912 had been given.

A burst's record is written when the burst ends, off the run's thread, so a run
cut off part way keeps every burst before that.

The log has an entry for each change a person made to the ceiling or a
protection (`operator`, with `data.by` and `data.reason`), the arm and the
start, each part and each burst with its verdict, each hold and its release
(`data.by` is the name the person typed, `data.seat` the seat it was given from),
a stop or an abort and who asked, the stored model and the outcome.

An entry of kind `survey_again` is a survey a person took again after the run
(`model_finder.survey_again`), appended after `end.json` with the next `seq`:
its `data` is the entry of `closing.again` in schema/PROTOCOL.md, with the time
since the run, the reading and the drive it took. Its samples are not kept, and
the rest of the folder, the closing reading and the model with it, is unchanged.

The analysis side opens the folder as a random vibration run: the inputs and
drives as time histories with their channel table, and the results as arrays in
the run record. It has no specification, since a Model Finder run controls to
none.

The golden folder is written by `cargo test -p sds-control --test
model_finder_golden_run` on the simulator. What follows the wall clock is
normalized and each stream is cut (`cut_from_frames`);
`scripts/make_golden_runs.sh` rewrites it.

## What a Sensor Calibration Run Saves

A sensor calibration (`calibrate.sensor.*`, docs/sensor-calibration.md) claims
its folder, `<UTC stamp>_calibrate_sensor_<run id>` under the records folder, at
its first `calibrate.sensor.run`, before the station is opened; a run whose
folder cannot be made does not drive. A run ended before it measured has no
folder. `run.json` has `test` `calibrate_sensor`, `source` (`SIM` on the
simulated calibration stack, with `sim` naming the stack's model and its
parameters; on NI devices from the devices selected), the station's devices,
inputs and drive output, `grid.fs_hz`, `recording.streams` `off` with why, and at
the end `sensor_record`: the record written (its id, path and SHA-256), or null.
`table.json` is the two inputs and the drive output in volts, as the station is
run raw. `setup.json` holds `config` as accepted and `resolved`: the plan and
the drive clamp.

| File | What |
|---|---|
| `results/points` | Every point as measured, before any correction: a line each (the role, frequency, level asked, connection, mount, the inputs, the drive, the ratio and the coherence) and its per-block tones, reference then test sensor, complex volts peak against the drive's phase (`kind` `sensor_points`) |
| `results/swap_points` | The gain and phase mismatch the channel swap observed at each swap point, with the residual (`kind` `sensor_swap_points`); empty without the swap |
| `end.json` | The end, with the outcome (`module` `calibrate_sensor`) and the record |

The log holds the run's own lines (the acknowledgment, each confirmation, each
step measured with its ratio, the loop's corrections, interrupts and the end)
and the procedure's timeline as entries of kind `sensor_event`, each with the
plan step it happened at in its `data`. There are no streams: the points' tones
are what the record is computed from.

The converter opens the folder as it opens any run: the channel table and the
run record, which keeps every point's line and per-block tones, the swap points
and the `sensor_record` the run cites. No analysis class holds a sensitivity, so
the points stay as named arrays; the record itself is read and drawn by
`hertzforge.core.sensor_record` (docs/sensor-calibration.md, "The Certificate and
the Report"). There is no golden folder for a sensor calibration run yet.

## Reports and the Run Log

A converted run's report reads its run record before anything else. The
runs block takes the run's level from the level the controller logged, the
chronology lists the run once with the holds, resumes and trips it logged
and its outcome in the record's words, and under the table its operator,
article, specification, level changes, alarms and counts; a report of a
recorded run has a Run section of the same facts. Mixed Mode, Explorer, the
Recorder and MIMO Shock have report templates of their own, and the MIMO
Random report reads the condition numbers, the drive prediction and the
drives' rms from the record. Data with no run record is reported as it was.

Random, Sine, Classical Shock and SRS runs have reports of their own. The
report of a run that is judged gives the controller's verdict, from the
outcome in `end.json`, at its head. A Random run's figure is the control
estimate (`composite`) of the record that outcome names, not one loop's
`values`. A classical shock is drawn against its `pulse_reference`. With no
run chosen and no group the Basis, a report is of the most recent run its
template reports, and lists the others. A project converted before
recordings were framed over their time at full level says so in its Random,
Mixed Mode or MIMO Random report. `hertzforge convert-run FOLDER`, from a
terminal, converts the run again to a new file beside those that are there. With `-o` it
writes the file named, and replaces one that is just as it was converted. It refuses a file that a person
may have saved, or that is anything else: give `-o` another name, or leave `-o` out,
or move that file away first.

The run's log is not written into a run log (`.hflog`): each entry is
offered to the log keeper as a proposed entry, and only an accepted one is
written (`hertzforge.core.run_log_events`).
