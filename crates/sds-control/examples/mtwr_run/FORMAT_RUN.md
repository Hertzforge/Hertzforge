# MIMO TWR Benchmark Runner: Case and Run Formats

`mtwr_run` runs one MIMO TWR case of the Open Benchmark Set through the shipped MIMO TWR engine
(`hertzforge-mimo-twr`: its identification, prediction, level ladder, rung rule, guards, verdicts
and play records) with a built-in law of `hertzforge-mimo-twr-laws`, on the simulator, and writes
one run folder. This file describes the case file it reads (`mtwr-case/1`), the reference files
the case names (`mtwr-reference/1`) and the run folder it writes (`mtwr-run/1`). The
machine-readable form of the case is `mtwr-case-1.schema.json` beside this file.

The run format is meant to be written by more than one producer: this program (the Hertzforge
engine) and the Python research testbed. A key is either **common** (every producer writes it;
a scorer may rely on it) or **engine** (this program writes it; another producer may leave it out
or write `null`, and a scorer must not need it). Every table below marks which. Where a common
key depends on how the loop is built, the rule is stated here so another producer can follow it.

```text
cargo build --release -p sds-control --example mtwr_run
mtwr_run <case.json> --root <problem-root> --out <run-dir> [--record] [--write-model] [--ideal-frf]
```

- `<problem-root>`: the folder every path in the case is relative to. The run file never holds
  an absolute path.
- `<run-dir>`: made by the program; it must not exist yet or must be an empty folder. A run
  folder is never overwritten: a non-empty one is refused before anything runs.
- `--record`: also write the last play's time histories (see "Recording"). For a diagnostic
  subset, not for every run of a study: one play of 131 072 frames on 24 controls, 24 held-out
  gauges and 12 drives is 63 MB.
- `--write-model`: also write the model the law was given, `law_identification.f8`, and its
  block `identification.law_given` (see "The Model the Law Was Given"). Without it no file is
  written and `law_given` is null.
- `--ideal-frf`: the law is built on the structure's small-signal response in place of the
  engine's identification (see "The Ideal Response"). The engine's own model is not changed:
  its prediction, reachable reference, trusted lines, first-drive check and hold are on the
  measured model as without the option. `identification.source` says which model the law got.

One run uses one core: the program starts no thread of its own and does no network or screen
work.

Exit status: `0` the run reached the end of its ladder (full level passed, or full level played
to its last allowed play without a pass); `1` the run ended any other way: a guard tripped, it
diverged, a lower rung was not left, the law faulted, the station failed, the prediction held
it, or the identification did not reach its coherence (the run folder is written in every such
case); `2` the case was refused (nothing is written).
One exception to "nothing is written": if writing a file of the run folder fails after the
run (a full disk, say), the program also ends with `2` and names the file; the folder may then
hold part of the run and is not a run.

## Units

Nothing is converted. The structures give every output in m/s^2 and every drive input in volts;
the references are in the outputs' units; the simulator returns its samples in those units and
the engine works in them (the channel table states `m/s**2`). Every drive in the run file and
the record is in the case's volts: the structure plays `drive_gain` times it, as the testbed's
amplifier volts. Under `default` the engine's volts are the case's. Under `widened` the engine
works 100 times smaller (the station's amplifier is `drive_gain` times 100, and the
identification's largest drive, `identification.max_drive_vrms`, is the protocol's 1 V rms over
100), so that the engine's 10 V drive ceiling sits 100 times further over the drive; the run
file gives the engine's drives times 100. The engine's identification and plays are otherwise
the same: on `frame-6x6-realistic_s00` the identification and every play's errors agree with an
unscaled run to 8 significant digits.

## The Case File, `mtwr-case/1`

JSON. Unknown keys are refused at every level. Optional keys may be left out or set to `null`.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema` | `"mtwr-case/1"` | required | |
| `case_id` | string | required | Free text, echoed in the run file |
| `structure.file` | string | required | `structure.json` of the problem, relative to `--root`; no absolute path, no `..`. Kind `jointed` (the realistic and strong tiers, with their level rule) or `modal` (the linear tier) |
| `structure.sha256` | hex string | required | Checked against the file's bytes; a mismatch is refused |
| `controls` | list of output names | every output with role `control`, in file order | The control channels, in the order of every per-control list |
| `held_out` | list of output names | every output with role `held_out`, in file order | Outputs the law never sees: read by the station, recorded for the exposure reading, never controlled and never given to the law. None may be a control. `[]` for none |
| `grid.fs_hz` | number | `8192` | The station's rate, Hz; the references' rate must equal it |
| `grid.record_len` | integer | `131072` | Frames in every record; a power of two; every reference file must hold exactly this many frames per channel |
| `grid.section` | `[start, frames]` | `[512, 129024]` | The replicated section inside the record (the rest is the reference's own rest pads); the exposure reading is taken over it |
| `band_hz` | `[lo, hi]` | `[20, 2000]` | The band the law corrects in and the prediction is formed over (the engine's `band_hz`) |
| `drive_gain` | number > 0 | `1` | The amplifier: the structure's input in volts per engine volt. The suite sets it so the yardstick drive (the ideal drive of an Own reference, else the prediction's first drive) peaks at 1 engine volt at full level, as the testbed sets its amplifier gain |
| `reference.file`, `reference.sha256` | string, hex | required | The reference at the controls, a `mtwr-reference/1` header (below), relative to `--root`; its `channels` must equal `controls` in order |
| `judge_reference` | `{file, sha256}` | none | A `mtwr-reference/1` at the controls that every error reading is judged against in place of `reference` (the Field kind gives its reachable reference here); the error against `reference` is reported beside it |
| `held_out_reference` | `{file, sha256}` | required when `held_out` is not empty | The full-level reference at the held-out gauges (their response when the reference is met exactly), for the exposure reading; its `channels` must equal `held_out` |
| `run.law.id` | string | required | A built-in law: `matrix`, `gradient`, `paired`, `followed`, `tempered` |
| `run.law.params` | object | `{}` | Values for the law's declared parameters by key; the rest take the law's defaults. A key the law does not declare, or a value not of its kind or out of its range, is refused |
| `run.guard` | `"widened"` or `"default"` | required | The protective settings, see below |
| `run.ladder.rungs_db` | list, ascending, ending at 0 | `[-12, -9, -6, -3, 0]` (the product's) | The level ladder, dB against full level |
| `run.ladder.max_plays_per_rung` | integer, 1 to 8 | `8` (the product's) | The most plays at one rung |
| `run.ladder.rung_rule` | `"when_settled"` or `"on_pass"` | `"when_settled"` (the product's default, the stall rule) | How a lower rung is left (the engine's `RungRule`) |
| `run.identification.level_rule` | `"first_rung_drive"` or `"under_reference"` | `"first_rung_drive"` (the product's default) | How the identification's level is set (the engine's `LevelRule`); the identification is otherwise the product's own at its defaults |
| `run.judge_reachable` | boolean | true when `judge_reference` is given, false otherwise | The engine's `prediction.judge_reachable`: the engine judges each control against the reachable reference its own prediction forms, and the prediction does not hold the run. When false, a prediction hold ends a `default` run and is answered in a `widened` run (below) |
| `run.noise.rms` | number >= 0 | `0` | Measurement noise on every simulated output the station reads, in the outputs' units, rms per sample. The suite sets it at 1e-3 times the reference's rms over all controls, as the testbed does |
| `run.noise.seed` | integer >= 0 | `11` | The seed of the simulator's noise |

### `run.guard`

`widened` is the testbed's `widened` (the Python loop's `harness.GUARDS`) wherever the engine
has a setting for it; where it has none, the difference is listed under "Where this producer
differs from the Python loop" below. `default` is the product's defaults throughout.

| Setting | `default` (what a user's run gets) | `widened` (the testbed's `widened`) |
|---|---|---|
| Drive ceiling, every drive | 10 V peak in engine volts, the case's volts (the engine's default and largest) | 10 V peak in engine volts, 1000 V in the case's (Units): 1000 times the yardstick drive's peak with the suite's drive gain; the testbed has none |
| Growth caps (`max_peak_rise_db`, `max_line_rise_db`) | 10 dB, 10 dB | 120 dB, 120 dB (the engine's largest) |
| First drive's predicted peak over the reference's (`first_drive_ratio`) | 2 | 10 (the engine's largest) |
| Envelope abort (`envelope_abort_frac`, `envelope_points_out`) | 0.5 of each control's reference peak at the rung, 1 sample | 1.0, 64 samples (the engine's largest) |
| The setup's divergence count (`divergence_plays`) | 3 | 1000 (in effect off; the rung rule's own divergence end still applies) |
| Unseen drive's stops (`unseen_*_pct`) | the protocol's defaults | off (the testbed has none) |
| Prediction hold | ends the run (`held`) | answered `judge_reachable` for each held control (above); the testbed has none |
| Coherence hold | ends the run (`coherence_hold`) | ends the run (`coherence_hold`): the engine has no answer to it but a reset |
| Gate, ladder, rung rule, law misses, identification, alignment, response-loss and input-overload checks | the protocol's defaults | unchanged (gate 10 %, the ladder and 8 plays a rung, the rung rule `when_settled`: the testbed's) |

Every value in force is in the run file (`settings.engine_config`).

### What the runner sets that a user would set on the screen

- The engine's configuration is the control service's own reading of a MIMO TWR configuration
  (`sds_control::mimo_twr::config::parse`, every key at the protocol's default) with these keys
  given: the channels, the reference set and its columns, `band_hz`, the law, the ladder, the
  identification's level rule, `prediction.judge_reachable`, the guard's values above, and the
  conditioning below. The service's own configuration check (`config::check`) is run on it
  against the station's table and the reference set; an error there refuses the case.
- **Conditioning off.** The reference files already hold the whole record with its rest pads,
  so the engine plays them as given: `remove_mean` false, no high-pass, `fix_ends` false, lead-in
  and lead-out 0 s. The engine's record is then exactly `grid.record_len` frames and its section
  (what the engine judges) is the whole record, as the testbed judges the whole record.
- The channel table gives every input channel a range of 1e6 (in the output units), so the
  station's input-overload check never trips on the benchmark's accelerations; the drives keep
  the station's drive ceiling.
- The channel table holds the controls (role control), the held-out gauges (role monitor) and
  the drives, nothing else. The configuration gives the held-out gauges the run role `monitor`
  with no reference column: the engine reads and aligns them, never gives them to the law, and
  judges nothing on them. The simulator is given only those outputs of the structure; the modes,
  their level rules and their drive shapes are the structure's own, so the outputs given behave
  as in the whole structure.
- A prediction hold (a control whose reference is out of reach over its gate, with
  `run.judge_reachable` false): under `default` the run ends there with outcome `held` (exit 1),
  as a user's run waits for an answer. Under `widened` the runner answers it as an operator
  would, through the engine's `resolve_hold`, choosing for each held control `judge_reachable`
  (the engine's other answer, a widened gate over what is out of reach, would change the gate
  the pass and the rung rule use). The held controls are then judged against their reachable
  reference; the others against their reference. `prediction` in the run file gives the
  reading either way (`held`, `held_controls`, `hold_answered`, `judged_reachable_controls`).
- A coherence hold (a control with under half of the band's lines trusted after the
  identification, the engine's `MIN_TRUSTED_SHARE`): the engine holds the run and drives nothing
  more until a reset, under either guard. The runner reads the hold from the engine's state
  (held, in its coherence hold) right after the identification and ends the run there with
  outcome `coherence_hold` (exit 1), with no play tried. The engine can set the hold and then
  refuse the prediction it forms from that model, so the identification returns an error with
  the run held; that run also ends `coherence_hold`, with the engine's error at the end of
  `outcome.detail`. Any other error of the identification ends `refused_by_engine` (or
  `station_fault` where the station ended it). `outcome.coherence_hold` names the
  controls under the floor and gives their trusted shares; `identification.trusted_pct` gives
  every control's.

## Where this producer differs from the Python loop

The testbed's loop (`mtwr_gym/harness.py`, `run` with `ladder_rule="stall"`) and this program
under `widened` differ where the engine has no setting to match. Each difference is the
engine's own behavior; none is changed here.

- **The drive ceiling.** The testbed's `widened` has none; the engine's ceiling is at most
  10 V. With the headroom (Units) it sits at 1000 times the yardstick drive's peak. A law output
  over it is a law miss; a drive carried up over it ends the run `drive_vpk`.
- **The prediction hold.** The testbed has none and judges every control against its
  reference (Own) or the case's judge reference (Field). The engine's only ways past a hold are
  to judge the held control against the engine's reachable reference or to widen its gate;
  `widened` takes the first, so held controls are judged (pass, rung rule, divergence) against
  the engine's reachable reference, not the full one. The run file's own readings
  (`rms_error_pct` and the outcome's errors) stay against the case's references.
- **Judging against the reachable reference.** With a judge reference the testbed judges
  against that file; the engine judges against the reachable reference its own prediction forms
  from its own identification (`judge_reachable`). The run file's readings are against the
  case's judge reference.
- **The bound on leaving a rung.** The engine leaves a rung below full level (by the rung rule
  or an operator's jump up) only when every control's error on the rung's best play is at most
  5 times its gate (`RUNG_LEAVE_MAX_TOLERANCES`, 50 % at the 10 % gate); a rung on a plateau or
  improving over it ends the run `not_converged` (`rung_not_left` here). This is part of the
  product's rung rule as the engine applies it, checked when the rule says leave, with no setting.
  The testbed's `stall_decision` has no such bound: a plateau or an improving rung is left
  whatever its error.
- **The rung rule's details.** Otherwise the engine's `when_settled` is the testbed's `stall`
  with the same numbers (5 % fraction, 2 plays for a plateau, 2 rises in a row or 1.5 times the
  rung's best for a divergence, the eighth play's improving rule). Where they differ: (a) the
  engine checks the divergence before the pass, so a passing play more than 1.5 times the rung's
  best ends the run; the testbed checks the pass first; (b) the engine's plateau asks that no
  growth limit acted on the law call that made the last drive (or that the call was used); the
  testbed asks it of the last two drives; (c) the engine's plateau excludes an improvement of
  exactly 5 %, the testbed's includes it; (d) on a diverged run the testbed's `final` is the
  rung's best play and `final_last` the last; here `final_worst_rms_error_pct` is the last play
  at `top_rung_db` and `best_worst_rms_error_pct` the least worst-control error over the plays
  at `top_rung_db` (both as `outcome` defines them).
- **The envelope abort.** The testbed's `widened` has none; the engine's cannot be turned off.
  `widened` sets it at its widest: 1.0 of each control's reference peak for 64 samples.
- **The first drive's check.** The testbed has none; the engine refuses a first drive whose
  predicted response peak is over `first_drive_ratio` times the reference's, at most 10.
- **The law's compute budget.** The testbed has none. The engine gives each law call 0.25 times
  the record's length (4 s on the benchmark's 16 s record; the seed four times that), and 3
  unusable calls in a row end the run `law_fault` (`law_misses`; a testbed law refusal ends the
  run at once). The budget is wall clock: on `frame-24x12-strong_s00` the matrix law's calls took
  up to 3.5 s alone and over 4 s with 9 runs at once on a loaded machine, which ended those runs.
  Run large structures with spare cores.
- **The identification.** The testbed takes its identification from its own `rh_drive1`; the
  engine identifies the structure its own way (its probe, level rule and averages), and its
  prediction and reachable reference come from that.
- **Other engine checks** with no testbed counterpart, all at the protocol's defaults: input
  overload (made unreachable by the input range), response loss, alignment, and the station's.
- **Noise.** The testbed adds noise at the controls only; the simulator adds it to every
  output it gives, held-out gauges included.

## The Reference File, `mtwr-reference/1`

A small JSON header and a raw data file beside it.

| Key | Type | Meaning |
|---|---|---|
| `schema` | `"mtwr-reference/1"` | |
| `channels` | list of output names | One per row of the data, in order |
| `fs_hz` | number | The rate, Hz |
| `frames` | integer | Frames per channel |
| `units` | string | The channels' units (`m/s**2` for the benchmark) |
| `data.file` | string | The data file, relative to the header's folder; no absolute path, no `..` |
| `data.sha256` | hex string | SHA-256 of the data file's bytes; checked |

The data file is little-endian float64, `channels x frames`, row-major (channel 0's frames, then
channel 1's), with no header; its size must be exactly `8 x channels x frames` bytes and every
value finite. A reference whose channels do not equal the case's controls (or held-out gauges),
whose rate is not the grid's, or whose frames are not `grid.record_len` is refused.
The engine also requires every column to start and end at rest: its first and last sample at
most 1e-3 of the column's peak. A reference that does not is refused by the engine's check
(exit 2).

## The Run Folder, `mtwr-run/1`

| File | Deterministic | Kind | What |
|---|---|---|---|
| `run.json` | yes: the same case, root, options and program give the same bytes | common | The run file, below |
| `timing.json` | no (clock times) | engine | Wall time of each phase, law call times |
| `record/` | yes (with `--record` only) | engine | The last play's time histories |
| `law_identification.f8` | yes (with `--write-model` only) | engine | The model the law was given, below |

### `run.json`

Compact JSON. Numbers are rounded to 9 significant digits; a number that is not finite is `null`.
Per-control lists are in `structure.controls` order, per-gauge lists in `structure.held_out`
order, per-drive lists in `structure.drives` order.

| Key | Kind | What |
|---|---|---|
| `schema` | common | `"mtwr-run/1"` |
| `source` | common | `"SIM"`: the run is from the simulator. A reader that finds no `source` refuses the file |
| `producer` | common | `{"program", "engine", "simulator"}` (here `mtwr_run`, `hertzforge-mimo-twr`, `hertzforge-hal-sim`) |
| `case_id` | common | From the case |
| `case_sha256` | common | SHA-256 of the case file's bytes |
| `case` | common | The case as read, every default filled in |
| `runner_sha256` | engine | SHA-256 of the running program's file |
| `code_commit` | engine | The commit the program was built from (`HF_BUILD_COMMIT` at build time), or `"unstated build"` |
| `options` | common: `record`; engine: `write_model`, `ideal_frf` | The options given, each `true` or `false` |
| `structure` | common | `file`, `sha256`, `structure_id`, `variant`, `seed`, `kind`, `controls`, `held_out`, `drives` (names), `n_modes` |
| `grid` | common | `fs_hz`, `record_len`, `section` (`[start, frames]`) |
| `reference` | common | `file`, `sha256` (of the data file), `judge_file`, `judge_sha256`, `held_out_file`, `held_out_sha256` (null where not given), `rms` (each control's reference rms about the mean), `judged_against` (`"reference"` or `"judge_reference"`) |
| `law` | common: `id`, `params`; engine: `name`, `version` | `params` as given |
| `settings` | common: `guard`, `gate_pct`, `ladder_db`, `max_plays_per_rung`, `rung_rule`, `level_rule`, `judge_reachable`, `drive_gain`, `band_hz`, `noise_rms`, `noise_seed`, `exposure`; engine: `engine_config` | `exposure` is `{"window", "hop", "floor", "overtest_db"}` (below); `engine_config` the engine's whole configuration as run |
| `identification` | engine | The engine's identification record, below; null when the run ended before an identification |
| `prediction` | engine | Per control `unreachable_pct`, `not_judged_pct`, `out_of_reach_pct` (what the hold is judged on); `held` (the prediction held the run, answered or not), `held_controls` (names), `hold_answered`, `judged_reachable_controls` (names); the condition number of the identified plant on each line of the identification's whole grid (every line from 0 Hz to half the sample rate, not only the band), summarized over the lines where it is finite: `condition_max` (the largest), `condition_median` (the median) and `condition_lines` (how many lines have a finite condition number; a singular line's is infinite and is not counted) |
| `outcome` | below | |
| `plays` | below | One object per play, in order |

#### `identification` (engine)

Drives are in the case's volts (Units); levels are dB of each control's reference rms.

| Key | What |
|---|---|
| `source` | Which model the law was given: `"engine"` (the engine's identification) or `"ideal_frf"` (the structure's small-signal response, `--ideal-frf`) |
| `law_given` | With `--write-model`, the block of `law_identification.f8`: `file`, `sha256` (of the file's bytes), `lines`, `controls`, `limits` (0 here), `drives`, `builds` (how many times the law was built; the file holds the first build's model), `columns` (the column names in order), `units`; null without the option, or when the law was never built |
| `level_rule`, `level_db` | The level rule and the level it set |
| `drive_vrms` | Each drive's rms in the identification |
| `control_level_db` | Each control's level in the identification |
| `probe_drive_vrms`, `probe_control_level_db` | The probe's drive (every drive) and each control's level in it |
| `steps` | Each level-check play before the identification: `drive_vrms` (per drive) and `control_level_db` (per control) |
| `grid_points`, `grid_df_hz`, `blocks`, `overlap`, `coherence_floor` | The identification's grid (`grid_points / 2 + 1` lines `grid_df_hz` apart from 0 Hz), its averages, their overlap, and the multiple coherence at or over which a control's line is trusted |
| `trusted_pct` | Per control, the share of the band's lines trusted |
| `frames`, `seconds` | The frames the identification played, and their length in seconds |
| `lag_frames` | The lag the engine took out of every response: the response frame it reads as the answer to drive frame `k` is `k + lag_frames` |
| `lag_source` | `measured` (by cross-correlation on the probe), `derived` (the station's figures) or `derived_no_peak` (the probe gave no peak, so the station's figures stand) |
| `quiet_frames` | The quiet frames played before and after every record |
| `pipeline_frames` | The simulator station's own delay from a drive frame written to the response frame read: 0. The station's facts state a lookahead of 4096 frames and a block of 128, and the engine derives its first lag from the lookahead, but the simulator states the lookahead in its capabilities only and answers every frame on that frame's own index; a unit impulse through the station on a structure with no delay of its own comes back on the frame it was written to (the runner's test `a_unit_impulse_through_the_station_comes_back_after_the_pipeline`) |
| `delay_turn_samples` | `lag_frames - pipeline_frames`: how far the engine's model is advanced against the structure's own response, samples (the turn below) |
| `ideal_vs_measured` | The engine's measured response against the ideal response the law would be given (below), on every run: over the elements of trusted controls at least 1/1000 of their line's largest, `elements` (how many), `median_db`, `largest_db` (the size of measured over ideal, absolute dB), `median_deg`, `largest_deg` (its angle, absolute degrees), `fitted_delay_samples` (the slope of the best straight line through the angle of the summed products against frequency, samples: what delay is left between the two), and `delay_turn_samples` |

#### `outcome` (common)

| Key | What |
|---|---|
| `class` | `completed` (full level passed); `not_passed` (full level played to its last allowed play without a pass); `rung_not_left` (a lower rung was not left: the rung rule spent its plays, or the rung's best play was over the bound a rung may be left at); `diverged` (the rung rule's divergence end, or the setup's divergence count); `tripped` (a guard ended the run; `guard` names it); `law_fault`; `station_fault`; `held` (the prediction held the run and the case does not judge against the reachable reference); `coherence_hold` (the identification did not reach its coherence: a control has under the engine's floor of trusted lines in the band, so the engine holds the run until a reset and no play is made, also when the engine then refused the prediction); `refused_by_engine` (the engine refused the setup, the arm or the identification, without the coherence hold) |
| `reached_end` | `class` is `completed` or `not_passed`; the exit status is 0 exactly when this is true |
| `engine_outcome`, `reason`, `detail` | The engine's own (`completed`, `not_converged`, `safe_stop`, `aborted`, `law_fault`, `fault`; its stable reason; its words); null where the engine did not end the run |
| `guard` | The trip's kind for a guard's end (`envelope`, `drive_vpk`, `input_overload`, `response_lost`, `alignment`, `unseen_share`, `unseen_peak`, `limit_peak`, `limit_rms`, `station`); else null |
| `channel` | The control or drive the trip named, by name; else null |
| `rungs_reached` | How many rungs were played |
| `rungs_passed` | How many rungs had a play that passed its gate |
| `top_rung_db` | The highest rung played |
| `plays` | Plays in all |
| `full_level_plays` | Plays at 0 dB |
| `final_worst_rms_error_pct` | The worst control's error on the last play at `top_rung_db` (the testbed's reading `e`) |
| `final_worst_rms_error_full_pct` | The same against `reference` when a judge reference is given; else equal to the above |
| `best_worst_rms_error_pct` | The least worst-control error over the plays at `top_rung_db` |
| `ends_in_gate` | The last full-level play has every control at or under the gate |
| `exposure_worst_db` | The largest short-time and peak exposure of any play at any channel (below) |
| `first_drive_ratio` | Engine. When the engine's first-drive check refused the first drive (the run ends `law_fault` before any play), each control's ratio that check read (`plays[k].first_drive_ratio`); else null |
| `coherence_hold` | Engine. When the run ends `coherence_hold`: `floor_pct` (the engine's floor on a control's trusted share, percent: 50), `controls` (the controls under it, by name, in `structure.controls` order) and `trusted_pct` (each one's share of the band's lines trusted, as `identification.trusted_pct` gives it); else null |

#### `plays[k]`

| Key | Kind | What |
|---|---|---|
| `index` | common | The play's index from 1, as the engine numbers it |
| `kind` | engine | `seed` (the first play), `play`, `repeat` |
| `rung_db` | common | The rung, dB |
| `full_level` | common | `rung_db` is 0 |
| `rms_error_pct` | common | Each control's rms error about the mean over its judged reference's rms about the mean, percent: `100 rms((J - J̄) - (Y - Ȳ)) / rms(J - J̄)` over the whole record, `J` the judged reference (`judge_reference`, else `reference`) at full level, `Y` the control's response at the rung divided by the rung's factor `10^(rung_db/20)` |
| `rms_error_full_pct` | common | The same against `reference`; null when no judge reference is given |
| `worst_control`, `worst_rms_error_pct` | common | The control with the largest `rms_error_pct`, and that value |
| `worst_rms_error_full_pct` | common | The largest `rms_error_full_pct`; null when no judge reference is given |
| `global_rms_error_pct` | common | The energy-weighted global error against the judged reference: `100 sqrt(sum_c rms(e_c)^2 / sum_c rms(J_c - J̄_c)^2)` |
| `drive_rms_v`, `drive_peak_v` | common | Each drive's rms and peak as played at the rung, in the case's volts (Units) |
| `exposure` | common | Below; null when the play left no whole record |
| `passed` | engine | The engine's verdict: every control within its gate against the engine's own target |
| `engine_rms_error_pct` | engine | Each control's rms error as the engine judged it (against the reference, or the reachable reference of the engine's own prediction when `judge_reachable`) |
| `limited` | engine | A guard changed the law's drive for this play |
| `trip` | engine | The trip that ended the run on this play, `{kind, channel, value, bound}`, or null |
| `law_call_s` | engine | The law call that made this play's drive took this long, wall seconds; null where the law was not called. Not deterministic: written to `timing.json`, null here |
| `first_drive_ratio` | engine | The seed play only: each control's predicted response peak over its reference's peak, as the engine's first-drive check reads it (below) |

**Exposure** (plan section 5): each play's response at its rung, against the full-level
reference, over `grid.section`. With `x` a channel's response at the rung and `r` its full-level
reference (`reference` at the controls, `held_out_reference` at the held-out gauges):

- short-time rms: windows of `window` = 1024 frames (0.125 s at 8192 Hz) at a hop of `hop` = 512
  frames from the section's start, each window wholly inside the section; a window counts where
  `rms(r)` over it is at least `floor` = 0.1 times `r`'s rms over the section; the reading is
  the largest of `20 log10(rms(x) / rms(r))` over the counted windows, dB;
- peak: `20 log10(max |x| / max |r|)` over the section, dB (not about the mean).

| Key | What |
|---|---|
| `short_time_db_controls`, `peak_db_controls` | Per control |
| `short_time_db_held_out`, `peak_db_held_out` | Per held-out gauge; null when the case has none, or when the station's held-out samples for this play could not be aligned to its record (`held_out_note` says why) |
| `overtest_controls`, `overtest_held_out` | Counts: how many controls, and how many held-out gauges, have a short-time reading over `overtest_db` = 3 dB (`overtest_held_out` is null where the held-out readings are) |
| `worst_db` | The largest of every reading above |

How the held-out samples are found. The engine's play record holds the controls aligned to the
reference by its measured lag. The station hands the engine every input it reads; the runner's
station tap keeps a copy of each read since the last play. After each play the runner finds the
one offset in that copy at which every control's samples equal the play record's (exactly, as
32-bit samples widened), and takes the held-out gauges at the same offset. The held-out
responses so read carry the simulator's measurement noise, as the controls do. The testbed steps
the held-out rows without noise.

**The first drive's ratio.** The engine refuses a first drive whose predicted response is over
`first_drive_ratio` (`settings.engine_config.limits`) times the reference, per control. The
runner reads the same check from the engine's public pieces: the law's seed answer (full level,
the engine's volts) with its ends brought to rest as the engine brings them (`RestTaper` over
the record's section), through the engine's measured model read between its lines by the law
math's `ModelGrid::response_at` (every line used), against the reference the engine plays:
each control's peak about its mean over its reference's peak about its mean, 0 where the
reference is flat. The ratio is of the engine's own model, whichever model the law was given.

### The Model the Law Was Given (`--write-model`, engine)

`law_identification.f8` is the model the law's factory received when the law was first built
(`Setup::model`), as little-endian float64, one row for each line of the identification's grid,
`grid_points / 2 + 1` lines (4097 at the default 8192), ascending from 0 Hz. The columns, in
order (`law_given.columns`):

| Column | Count |
|---|---|
| `frequency_hz` | 1 |
| `response_re` | controls x drives, control-major: control 0's drives, then control 1's |
| `response_im` | controls x drives, as above |
| `limit_response_re` | limits x drives (none here) |
| `limit_response_im` | limits x drives (none here) |
| `coherence` | controls: each control's multiple coherence |
| `limit_coherence` | limits (none here) |
| `trusted` | controls: 1 where the control's line is trusted, else 0 |
| `condition` | 1: the response's condition number; IEEE infinity where the line is singular |

A row is `1 + 2 n m + 2 n + 1` values for `n` controls and `m` drives, so the file is
`8 lines (2 + 2 n m + 2 n)` bytes: 2 818 736 for 6x6, 3 212 048 for 12x3, 5 571 920 for 12x6,
10 291 664 for 12x12 and 20 517 776 for 24x12 at 4097 lines. The response is in the case's
output units per case volt (`law_given.units`): the engine's response is per engine volt, so
it is divided by the guard's headroom (100 under `widened`, 1 under `default`), as the drives
are. A reader converts it to structure volts by dividing by `settings.drive_gain`. Coherence
and trust are as the law was given them. Without `--ideal-frf` the runner checks the model is
the engine's identification (`identification.model` of its record); if it is not, the program
ends with exit status 2 before writing any file of the folder.

### The Ideal Response (`--ideal-frf`, engine)

The ideal response is the structure's small-signal response from the simulator's own model
(`PlantModel::analytic_frf`, at the controls): for a modal structure with a `fitted`
discretization the fitted filters' exact response, otherwise the analytic response with every
mode at zero envelope; on the identification's grid. It is put in the engine's convention:
per engine volt (times `drive_gain` and the guard's headroom) and turned by
`exp(+j 2 pi f delay_turn_samples / fs_hz)`, since the engine's model is the response with
`lag_frames` taken out. With `--ideal-frf` the law's factory is given this response, every
line trusted and every coherence 1; the condition column stays the engine's. The ideal is
also what `ideal_vs_measured` compares the measured model with, on every run.

### `timing.json` (engine)

`total_s`, `identify_s`, `plays_s` (wall seconds), `law_call_s` (per play, as `plays`), and
`law_budget_s`, the engine's budget for each call.

### Recording (`--record`, engine)

`record/record.json` names the play (`index`, `rung_db`), the frames, and the channels of each
file; `record/controls.f8`, `record/held_out.f8` and `record/drives.f8` are the last play's
control responses (as the engine's record aligns them), held-out responses (aligned as above)
and drives as played (in the case's volts, Units), each little-endian float64, `channels x frames`.
