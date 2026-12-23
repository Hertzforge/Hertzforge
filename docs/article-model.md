# The Article Model, Laid Out

An **article model** is a measurement of how a test article answers its drives, taken at one or
more rising response levels on the station and setup its tests will use. It holds the spectral
matrices of each level with the identity of what was measured, the limits in force and the
surveys that later checks are compared with, so a test can start from it and an analysis can
read it without measuring again.

A model is written once and never edited. It is named by a hash of its content. A model measured
again after a change is a new model that names its parent. The checks made of a model later are
kept in a ledger beside it, outside the hash.

`schema/article-model.schema.json` and `schema/model-ledger.schema.json` define the two JSON
forms. `schema/golden/article_model/` is a complete small model, the example at the end of this
page, and `schema/golden/model_ledger.json` is its ledger.

## The Folder

```
model/
  model.bin    the arrays, little-endian
  model.json   the header, written last
```

The folder is named `model` inside the run folder of the run that made it (`docs/run-folder.md`).
A copy elsewhere may have any name. A writer finishes `model.bin` first and then puts
`model.json` in place whole, so a folder with no `model.json` is not a model. A folder that
already holds one is never written again.

## Conventions

- **Spectral matrix:** `G = E[X X^H]` per line, the reference file's convention
  (`docs/reference-file.md`), so `R = H D` has `G_rr = H G_dd H^H`. Element `(i, j)` is
  `E[X_i conj(X_j)]`. The spectrum is `X(f) = sum x(t) e^(-j 2 pi f t)`, so a response that comes
  `d` seconds after its drive has the phase `-2 pi f d`. The analysis side stores the complex
  conjugate of every spectral matrix; form `H` first, since `H` is the same in both.
- **Densities:** one-sided. The sum of an autospectrum over its lines times `df_hz` is the mean
  square on those lines.
- **Values are as measured, at the level they were measured.** Nothing is scaled to another level,
  corrected for noise, or merged from two levels.
- **Units:** a gauge's are its row's `units`, a drive's are volts. An element of a spectral matrix
  is in the product of its two channels' units per hertz.
- **Channels:** a channel is named everywhere in the header by its row's `channel` number.
- **Hashes** are written `sha256:` and 64 lower-case hex digits.
- **Absence:** an optional member that does not apply or is not known is left out. It is never
  `null`, an empty string or a stand-in value. The one use of `null` is inside a list with one
  place per gauge, where it holds the place of a gauge that has no value.

### Sizes and Order

| Symbol | What it counts |
|---|---|
| `B` | Lines in the grid's band, `hi - lo`. Index `b` is grid line `lo + b`, at `(lo + b) * df_hz` |
| `G` | Gauges: the rows of `identity.setup.channels` whose role is not `drive`, in the order of the rows |
| `D` | Drives: the rows whose role is `drive`, in the order of the rows |
| `F`, `N` | Gauges in `storage.full_gauges` and `storage.diagonal_gauges`, in the order of those lists |
| `Q` | Controlled quantities: the rows of the response transformation when there is one, otherwise the gauges with the role `control`, in the order of the rows |

Every list of one value per gauge has `G` places in gauge order, and every list of one value per
drive has `D` places in drive order.

## `model.json`

A JSON object in UTF-8 with no byte order mark. No name appears twice in one object, and every
number is finite.

| Field | Type | Required | Content |
|---|---|---|---|
| `format` | string | yes | `hertzforge-article-model/1`. The number after the slash is the major version |
| `format_minor` | integer | yes | The minor version, `0` |
| `content_hash` | hash | yes | The model's name (The Content Hash, below) |
| `binary` | object | yes | `file` (`model.bin`), `bytes` (its length) and `sha256` (the hash of its bytes) |
| `convention` | string | yes | `G = E[X X^H] per line` |
| `identity` | object | yes | What was measured, and how it was set up |
| `provenance` | object | yes | Where the measurement came from |
| `grid` | object | yes | The lines |
| `storage` | object | yes | Which gauges have which matrix elements, and the level the timing is held to |
| `level_reference` | object | yes | What 0 dB is |
| `levels` | list | yes | The levels, in the order they were measured. At least one is random |
| `limits` | object | no | The limits in force. Absent when they were not recorded; two empty lists say there were none |
| `station_limits` | list | no | What the station and shakers can do |
| `surveys` | object | yes | What a later check compares with, and its gates |
| `validity` | object | yes | Where the model may be used |

### Identity

`identity.design` is `name` (required), `part_number` and `revision`, all strings.
`identity.unit` is `serial`, a string; `unit` is absent when the serial number is not known, and
such a model is never taken for a model of the same unit. `identity.setup` has four members.

**`channels`** (required) is one row per channel in use, with at least one drive and one control:

| Field | Type | Required | Content |
|---|---|---|---|
| `channel` | integer | yes | The channel table's index, from 1. Distinct |
| `label` | string | yes | The row's description, or its channel number as text when it has none |
| `node`, `direction` | integer, string | no | The degree of freedom, the direction as `X+`, `X-`, `RX+` and so on. Both or neither |
| `role` | string | yes | `control`, `limit`, `monitor` or `drive`. A control that also has a limit is a `control` |
| `quantity` | string | no | What the channel measures (`acceleration`, `force`) |
| `units` | string | yes | The channel table's spelling. `V` for a drive |
| `polarity` | string | no | `positive` or `negative` |
| `sensor` | object | no | `make`, `model`, `serial` |
| `sensitivity` | object | gauges | `mv_per_unit`, and `source`: `entered`, `sensor_library`, `teds` or `not_stated`. `record_sha256` is the calibration record it came from, when there is one |

A row of another setup matches a row here when node, direction and quantity are the same, never
by channel number or position. Two rows that both state all three may not state the same three.
`X+` and `X-` at one node do not match: a reader does not turn a sign. A row with no node and
direction matches nothing.

**`station`** (required) is `kind` (`sim`, `ni`), `devices` (a list of `id`, `model` and, when
known, `serial`; empty on the simulator) and `calibration_record_sha256`, absent when no
calibration was in force.

**`transformations`** (optional) holds `response`, `drive` or both. The arrays of a level are
always in physical channels; a transformation says what coordinates the test was controlled in.

| Transformation | Members |
|---|---|
| `response` | `rows` (the quantities' labels), `units` (one per row), `columns` (the channels it takes, all controls), `values` (`c16`, `[1 or B, rows, columns]`). `G_vv = T_r G_cc T_r^H` |
| `drive` | `rows` (the drive channels), `columns` (the virtual drives' labels), `values` (`c16`, `[1 or B, rows, columns]`). `G_dd = T_d G_uu T_d^H` |

A first dimension of 1 holds for every line.

**`declared`** (optional) is what a person stated and no code can check: `fixture` (`name`,
`part_number`, `serial`), `mounting` (`fasteners`, `torque`, `orientation`, `notes`, as text) and
`amplifier_gains` (a list of `channel` and `setting`, the setting as text).

### Provenance

| Field | Type | Required | Content |
|---|---|---|---|
| `source` | string | yes | `HARDWARE` or `SIM`, from the station |
| `made_by` | string | yes | `model_finder`, `stored_from_test` (what a test ended on) or `converted` |
| `measured` | time | yes | When the measurement began |
| `run` | object | unless converted | `run_uid`, `test` and, optionally, `folder` (the folder's name, not its path) of the run that measured it |
| `software` | object | yes | `version`, and `commit` and `dirty` when known, of the program that wrote the model |
| `parent_model` | hash | no | The `content_hash` of the model this one replaces |
| `converted_from` | object | when converted | `format` and `sha256` (the source's binary file) and, optionally, `setup_hash` |

A **time** is `unix` (seconds) and, optionally, `utc_offset_s`.

### Grid

| Field | Type | Required | Content |
|---|---|---|---|
| `df_hz` | number | yes | Line spacing, `sample_rate_hz / frame_length` |
| `lines` | integer | yes | Lines of the whole grid: line `k` is at `k * df_hz`, from 0 Hz |
| `band` | two integers | yes | The half-open line range `[lo, hi)` that is stored, `0 <= lo < hi <= lines` |
| `sample_rate_hz` | number | yes | The rate the measurement was made at |
| `frame_length` | integer | yes | Samples in a frame |

Lines outside the band are not stored.

### Storage

| Field | Type | Required | Content |
|---|---|---|---|
| `form` | string | yes | `full`: every gauge is in `full_gauges`. `partial`: at least one is not |
| `full_gauges` | channels | yes | The gauges whose auto and cross spectra with one another are stored, in the order of the rows |
| `diagonal_gauges` | channels | yes | The gauges with only an autospectrum, in the order of the rows. Empty when there are none |
| `timing_level` | integer | yes | The level every other level's delay is measured against (Delay, below) |

The lists hold for every level and have no gauge in common.

**Large channel counts.** With 24 gauges or fewer, a writer that measured every element stores
the `full` form. With more than 24 it stores the `partial` form, with the control and limit gauges
in `full_gauges`, however many there are, and the monitors in `diagonal_gauges`; with no monitors
the form is still `full`. Every gauge is always in the cross spectrum with the drives, so the
frequency response is never reduced. A gauge in neither list has no stored autospectrum. That
happens only when the source did not hold one.

### Level Reference

`level_reference` states what 0 dB is: `description` in words, `rms` (one number per controlled
quantity, in its unit, over the grid's band) and, optionally, `reference_sha256`, the content
hash of the reference file it was taken from.

### Levels

A level's position in the list, from 0, is its number everywhere in the model. Position is the
order of measurement and not of response. **A level is indexed by the response it reached, not
by the level asked for.**

| Field | Type | Required | Content |
|---|---|---|---|
| `reached` | object | yes | `statistic`, `gauges` (one value per gauge, `null` where the gauge has none) and, for random, `overall_db` |
| `asked_db` | number | no | The level asked for, in dB against `level_reference` |
| `signal` | object | yes | `kind`, and what it was shaped to |
| `law` | object | no | The control law that shaped the signal: `id`, `name`, `version`, and optionally `sha256` (a law file's) and `params`. Absent when no law did |
| `drive_rms_v` | list | yes | The rms of each drive as played, volts |
| `time_at_level_s` | number | yes | Seconds the article was driven at this level |
| `time_basis` | string | yes | `measured`, or `from_frames` when only the averaged record's length is known |
| `limit_mask` | array | no | `u1`, `[B, limits]`: 1 where a limit acted on a line. Random only |
| `resonances` | list | no | The resonance table |
| `random`, `sine_windows`, `pulse` | | by kind | The measurement: exactly one, the one the kind names |

| `signal.kind` | The signal | `reached.statistic`, and what `reached.gauges` holds | The measurement |
|---|---|---|---|
| `random_survey` | Uncorrelated random on every drive, unshaped | `band_rms`: the rms over the band | `random` |
| `random_shaped` | Random shaped to a response spectrum | `band_rms` | `random` |
| `sine_detail` | Slow sine through windows around resonances | `sine_amplitude`: the largest amplitude, zero to peak | `sine_windows` |
| `pulse` | Pulses | `pulse_peak`: the largest absolute value | `pulse` |

`reached.overall_db` is `10 log10` of the mean, over the controlled quantities, of
`(rms / level_reference.rms)^2`. Under a response transformation the quantity's rms comes from the
diagonal of `T_r G_cc T_r^H`.

A `random_shaped` signal has `shaped_to` (the spectrum's name in words) and `spectrum` (`f8`,
`[B, Q]`: each controlled quantity's autospectrum at the level asked for), and may have
`reference_sha256`.

**`random`** holds:

| Field | Type | Required | Content |
|---|---|---|---|
| `frames` | integer | yes | Frames averaged |
| `noise_frames` | integer | no | Frames averaged with the drives off |
| `overlap` | number | yes | The fraction each frame shares with the next, 0 up to but not including 1 |
| `window` | string | yes | `hann` (periodic) or `boxcar` |
| `delay` | object | yes | See Delay |
| `direction_floor` | number | with `directions` | The share of a line's strongest drive direction below which a direction counts as not measured |
| `matrices` | object | yes | The arrays, below |

**The resonance table.** Each entry is `mode` (an integer from 1; the same number is the same
resonance at every level), `f_hz`, `damping_ratio` (a fraction of critical) and `peak_response`,
one value per gauge or `null`. For random the peak is the gauge's largest autospectrum value
within `f_hz (1 +- damping_ratio)`, or the nearest line's when no line falls inside, in its unit
squared per hertz. For sine it is the largest amplitude in the window. An absent table says none
was made; an empty one says no resonance was found.

**`sine_windows`** is a list with one entry per window and driven drive. One drive plays at a
time. Each has `mode` (optional), `f_low_hz`, `f_high_hz`, `drive` (its channel),
`sweep_rate_hz_per_s` (0 for dwells), and three arrays over the window's `P` points, in rising
frequency: `frequency` (`f8`, `[P]`, Hz), `response` (`c16`, `[P, G]`) and `drive_voltage`
(`c16`, `[P]`). An amplitude `X` is that of `x(t) = Re(X e^(j 2 pi f t))`, so
`H = response / drive_voltage` in the driven drive's column.

**`pulse`** has `shape` (in words), `duration_s`, `count`, `polarity` (optional: `positive`,
`negative` or `alternating`), its own `sample_rate_hz`, `record_length` and `df_hz` (their
quotient), `peaks` (`f8`, `[count, G]`, largest absolute values), and `response_spectra` (`c16`,
`[count, P, G]`) and `drive_spectra` (`c16`, `[count, P, D]`). Line `p` is at `p * df_hz` from
0 Hz, and `P` is at most `record_length / 2 + 1`. A spectrum is the unwindowed transform times the
sample interval, in the channel's unit times seconds.

The timing level's `aligned_s` (Delay, below) is taken out of the responses of sine windows and
pulses too, so every part of a model has one timing.

### Limits

`limits.response` and `limits.drive` list what was in force. Each entry has `channel`,
`statistic` (`psd`, `band_rms` or `peak`, in the unit squared per hertz for `psd` and the unit
otherwise) and `value`. A response limit that varies with frequency has `spectrum` (`f8`, `[B]`,
statistic `psd`) in place of `value`, with `NaN` on a line with no limit. That is the only array
that may hold a value that is not finite.

The columns of a level's `limit_mask` are the entries of `limits.response` and then those of
`limits.drive`. A line where a response limit acted shows the limit and not the article alone. When there are
limits and a random level has no mask, which lines they acted on is not known.

### Station Limits

One entry per drive for which a limit is known: `channel`, `source` (`entered` or `read` from the
station or shaker record), `shaker` (its name, optional), and at least one of the following.

| Field | Unit |
|---|---|
| `voltage_peak_v`, `voltage_rms_v` | V |
| `force_random_rms_n`, `force_sine_peak_n`, `force_shock_peak_n` | N |
| `velocity_peak_m_per_s` | m/s |
| `stroke_peak_to_peak_m` | m |
| `moving_mass_kg` | kg, which is not a limit but what turns a force into an acceleration |

### Surveys

| Field | Type | Required | Content |
|---|---|---|---|
| `reference_level` | integer | yes | The random level a later check is compared with |
| `opening` | two surveys | no | The two surveys run back to back before anything louder |
| `repeat_reading` | reading | with `opening` | The second opening survey read against the first |
| `gates` | object | yes | `current_below`, `changed_above`, and `basis`: `repeat` when set from the repeat reading, `floor` when there was none |
| `closing` | survey | no | The survey after the last level |
| `closing_reading` | reading | with `closing` | The closing survey read against the reference level |

A survey is `started` (a time), `time_at_level_s`, and `level` when its matrices are kept as a
level. The first opening survey is always kept and is the reference level. A survey with no
`level` is time on the article that no entry of `levels` counts; one with a `level` is counted
there and not twice.

A **reading** says how far a response is from the stored one. The change at a line is relative to
the stored response, with one common delay removed, so it has no unit.

| Field | Content |
|---|---|
| `whole_band_median` | The median change over the lines judged |
| `worst_third_octave` | `value`, the largest of the third-octave bands' medians, and `center_hz`, that band's nominal center |
| `resonance_shifts` | One entry per resonance found in both: `mode`, `f_before_hz`, `f_after_hz`, `shift_percent` (of the frequency before), `shift_bandwidths` (the shift over `2 * damping_ratio * f_before_hz`) and, optionally, `peak_change_db` |
| `significant_line_fraction` | The fraction of lines, 0 to 1, whose change is more than noise explains |

The gates judge `worst_third_octave.value`: below `current_below` is current, above
`changed_above` is changed, and anything else is drifted.

### Validity

`validity.band` is the half-open range of grid lines the model may be read on, inside
`grid.band`. `validity.highest` is the highest response measured by a random level: `overall_db`,
and `gauges`, each gauge's own highest `band_rms`. Beyond either, the model is held and not
extended: a reader says the model does not cover it.

A reader that is not told which level to use takes the random level with the highest
`reached.overall_db`, the later one on a tie.

## `model.bin`

The file is the 8 bytes `HFMDL01` and a zero byte, then the arrays. The header points at each
array with one object:

| Field | Content |
|---|---|
| `dtype` | `f8` (float64), `c16` (two float64, real then imaginary), `i4` (int32) or `u1` (one byte), little-endian |
| `shape` | The dimensions, the last one varying fastest |
| `offset` | Bytes from the start of the file, a multiple of 8 |
| `length` | Bytes: the product of `shape` times 8, 16, 4 or 1. Padding is not counted |

Zero bytes fill the space from an array's end to the next multiple of 8, and the file ends there
after the last array. There are no other gaps. Two pointers may be the same (one noise
measurement serving every level); otherwise arrays do not overlap. A reader goes by the pointers
and not by the order of the arrays. All spectral values are double precision; no single-precision
form exists.

### The Matrices of a Random Level

Every array is line by line: the first index is `b`.

| Name | `dtype`, shape | Required | Content |
|---|---|---|---|
| `response` | `c16`, `[B, F (F + 1) / 2]` | yes | `G_rr` of the full gauges, packed |
| `response_diagonal` | `f8`, `[B, N]` | when `N > 0` | Autospectra of the diagonal gauges |
| `drive` | `c16`, `[B, D (D + 1) / 2]` | yes | `G_dd`, packed |
| `cross` | `c16`, `[B, G, D]` | yes | `G_rd = E[R D^H]`, every gauge by every drive |
| `noise` | `c16`, `[B, F (F + 1) / 2]` | no | `G_rr` with the drives off, packed |
| `noise_diagonal` | `f8`, `[B, N]` | with `noise` when `N > 0` | The diagonal gauges' autospectra with the drives off |
| `directions` | `c16`, `[B, D, D]` | no | The drive directions, one to a column |
| `direction_source` | `i4`, `[B, D]` | with `directions` | Where the response in each direction comes from |

**Packed** is the reference file's order: per line, the upper triangle row by row, `(0,0), (0,1),
..., (0,n-1), (1,1), ...`. A lower element is the conjugate of its mirror, and the imaginary part
of a diagonal element is zero.

### Measured and Carried Directions

A shaped burst does not drive every combination of the drives, and in a combination it did not
drive, its own matrices hold only noise. A level therefore records, line by line, which
directions it measured and which level's response stands in for the rest.

A **direction** is a unit vector over the drives, a column `v_j` of `directions`. The columns are
the orthonormal eigenvectors of that line's `G_dd`, the largest eigenvalue first. They are stored
because two programs need not find the same vectors where eigenvalues are close. The power in a
direction is `p_j = v_j^H G_dd v_j`. A direction is measured when `p_j` is at least
`direction_floor` times the line's largest and above zero. The writer decides that once; a reader
goes by `direction_source` and does not judge it again.

| `direction_source[b, j]` | Meaning |
|---|---|
| The level's own number | Measured at this level |
| A smaller number `s` | Not measured here. The response is the one **formed** at level `s`, which may itself carry a part from an earlier level |
| `-1` | Never measured. The response in this direction is not known |

A source is always an earlier random level. When both arrays are absent, the level measured every
direction it drove: the directions are those of `G_dd` with an eigenvalue above
`D * 2^-52` times the line's largest, and any other is as `-1`.

### Delay

Two levels can differ by a small common delay that is the station's and not the article's.
Merging them needs one timing.

| Field | Required | Content |
|---|---|---|
| `aligned_s` | yes | The delay taken out of the records before the matrices were formed. It is not in the matrices: the response as measured is `H e^(-j 2 pi f aligned_s)` |
| `fitted_s` | no | The common delay of this level against `storage.timing_level`, still in `cross`. Positive when this level is later |
| `strength` | with `fitted_s` | How well one delay explains the lines, 0 to 1 |
| `applied_s` | yes | The delay a reader takes out of `cross`. `fitted_s` of the strongest fit up to this level, or 0 when none was fitted |

The timing level is a random level. It has no `fitted_s`, and its `applied_s` is 0. The fit
compares `cross` with `P = H_t G_dd`, where `H_t` is the timing level's response: with
`c_b = sum_ij conj(P_ij) G_rd,ij` on line `b` and `w_b = |c_b| / (|P|_F |G_rd|_F)`, `fitted_s` is
the `d` that maximizes `|sum_b w_b (c_b / |c_b|) e^(j 2 pi f_b d)| / sum_b w_b`, and `strength` is
that maximum. A reader uses `applied_s` as stored and does not fit again.

## Forming the Frequency Response and Coherence

All formulas are per line, in this page's convention. `A = G_rd e^(+j 2 pi f applied_s)` is the
cross spectrum with the delay taken out, and `^+` is the pseudo-inverse that drops eigenvalues at
or below `D * 2^-52` times the largest.

**The response of a level** (`G` by `D`, each gauge's unit per volt) is the H1 estimate in the
directions the level measured and the carried response in the rest:

```
H_l = sum over j measured at l       (A_l v_j) v_j^H / p_j
    + sum over j carried from s_j    (H_{s_j} v_j) v_j^H
```

A direction with source `-1` adds nothing, and a reader that uses such a line says the response
there is incomplete. A level that measured every direction gives plain **H1**, `H = A G_dd^+`.
This `H_l` is what is meant by a level's response wherever a reader does not say otherwise.

**H2 and Hv** use this level's matrices alone, so they are formed only on a line where the level
measured every direction. A reader refuses them on any other.

- **H2**, `H = G_rr (A^H)^-1`. With one drive it is taken a gauge at a time,
  `H_i = G_rr,ii / conj(A_i)`. With several it needs as many gauges as drives, all of them full.
- **Hv**, a gauge at a time. With `a` the gauge's row of `A`, take the unit eigenvector `u` of the
  smallest eigenvalue of the matrix `[[G_dd, a^H], [a, G_rr,ii]]`. Then
  `H_ik = -conj(u_k / u_D)`, with `u_D` its last element. It needs the gauge's autospectrum, full
  or diagonal.

**Multiple coherence** of gauge `i` with all the drives is
`(G_rd G_dd^+ G_rd^H)_ii / G_rr,ii`, limited to 0 to 1, and 0 where the autospectrum is not
positive. With one drive it is the ordinary coherence. It describes what this level played and
says nothing of a carried direction. A gauge with no stored autospectrum has no coherence, which
is not a coherence of 0.

**Controlled quantities.** Under a response transformation, replace the control rows `H_c` by
`T_r H_c`, `G_rd,c` by `T_r G_rd,c` and `G_cc` by `T_r G_cc T_r^H`. Under a drive transformation
the response to the virtual drives is `H T_d`.

**The noise floor** of a gauge is its autospectrum in `noise` or `noise_diagonal`.

**Exposure.** A gauge's response spectrum at a level is its autospectrum in `response` or
`response_diagonal`, and it lasted `time_at_level_s`.

## The Content Hash

`content_hash` is the SHA-256 of the header's canonical form with the member `content_hash` left
out. Nothing else is left out: identity, provenance and measured content are all covered, and so
is every member a reader does not know. The block file is covered through `binary.sha256`, the
SHA-256 of all the bytes of `model.bin`, magic and padding included. The ledger is not part of the
model and is not covered.

The order is: write `model.bin`, hash its bytes, put the hash in `binary.sha256`, then hash the
header. A reader checks both, and refuses the model when either differs.

**The canonical form** is a byte string made from the parsed JSON, so spacing, member order and
the way a number is spelled do not matter:

| Value | Bytes |
|---|---|
| Object | `{`, the members, `}`. Members are sorted by name in order of Unicode code point (the order of their UTF-8 bytes) and joined by `,`. Each is the name as a string, `:`, the value |
| List | `[`, the values in order joined by `,`, `]` |
| String | `"`, the text in UTF-8, `"`. Only these are escaped: `\"`, `\\`, `\b`, `\t`, `\n`, `\f`, `\r`, and any other character below U+0020 as `\u00` and two lower-case hex digits. No Unicode normalization |
| Number | `#` and the 16 lower-case hex digits of its float64 bits, the sign first. Integers too: `5` and `5.0` are the same. Negative zero is written as zero |
| `true`, `false`, `null` | The word |

There is no space or line break anywhere. A decimal is read to the nearest float64, ties to even.
Python's `json` does that. Rust's `serde_json` does it only with its `float_roundtrip` feature;
without it the last bit can differ, and with it the hash. A number that is not finite as a
float64, or an integer beyond 2^53 in size, is refused.

The hash is taken over the JSON as read, not over a program's own record of it, or a member the
program does not know would be lost.

To test an implementation:

```
{"b": [1, 0.1, -0.0, 1e-7, null, true], "a": {"é": "line\n\"q\" \\ /"}}
```

has the canonical form

```
{"a":{"é":"line\n\"q\" \\ /"},"b":[#3ff0000000000000,#3fb999999999999a,#0000000000000000,#3e7ad7f29abcaf48,null,true]}
```

whose SHA-256 is `f7464feab0cf8051b8a0a6639a1964529353d6a8504369c96acc129e866ecc77`.

## Reading a Model

A reader refuses a model, naming what failed, when any of these does not hold:

- `format` has a major version it knows, and both hashes are right;
- at a minor version it knows, the header fits the schema: an unknown member there is a mistake
  and is refused by name;
- `binary.bytes` is the file's length, the magic is right, and every pointer fits the file and has
  the `dtype`, shape and length this page gives it;
- channels are distinct and every channel named is a row of the right role;
- every list has the length this page gives it, and every level named exists and is random;
- every value is finite, apart from the `NaN` of a limit's spectrum;
- every direction's source is its own level, an earlier random level or `-1`, and every measured
  direction has a power above zero;
- `validity.band` is inside `grid.band`.

### Versions

A **minor** version only adds: optional members and arrays, none of which changes the meaning of
what was there. A reader that meets a higher minor version reads the model, ignores the members
it does not know, says that it did, does not validate against its own schema, and still checks
the hash over all of it. Copying a model copies its files; a reader never writes back one it
knows only in part.

Anything else is a new **major** version: a member removed or made required, a changed meaning, a
new value in a closed list such as `signal.kind`. A reader refuses a major version it does not
know. The ledger follows the same rules under its own number.

### A Model Converted From a Saved Identification

A MIMO Random run saves its identification (`identification.bin` and `identification.json`,
format `hertzforge-mimo-identification/1`), and it converts to a model with one level. The saved
file holds no line spacing, band, units or channel names, so the converter also needs the setup
and channel table it was taken with, and refuses a setup whose hash is not the file's
`setup_hash`.

| Model | From |
|---|---|
| `provenance` | `made_by` is `converted`; `converted_from` names the format, the binary file's hash and `setup_hash`; `run` when the run is known |
| `identity.setup.channels` | The setup's controls, then its limit channels, then its drives, with each row's content from the table. This is the order of the saved matrices |
| `storage` | `full_gauges` is the controls and `diagonal_gauges` is empty. The form is `partial` when there are limit channels, since the file holds no autospectrum for them, and `full` otherwise. `timing_level` is 0 |
| `level_reference` | Each controlled quantity's rms over the band, from the setup's reference |
| `levels` | One, of kind `random_survey`, with no `asked_db`, `law`, `limit_mask` or `resonances` |
| `reached` | From the control matrix. A limit channel is `null` |
| `matrices` | `response` from `g_cc`, `drive` from `g_dd`, `cross` from `g_rd` and `noise` from `noise`, on the lines of the band. No `directions`. A `noise` of zeros on every line was not measured and is left out |
| `random` | `frames` from the file; `overlap` and `window` from the setup; `noise_frames` when known |
| `delay` | `aligned_s` is `lag_frames / sample_rate_hz` (the file's `lag_frames` are samples) and `applied_s` is 0. No `fitted_s` |
| `time_at_level_s` | `(1 + (frames - 1) (1 - overlap)) * frame_length / sample_rate_hz`, with `time_basis` `from_frames` |
| `surveys` | `reference_level` 0 and `gates` of 0.05 and 0.10 with `basis` `floor`. No opening or closing survey and no readings |
| `validity` | The band and the one level's figures |

The file's `frf`, `coherence` and `condition` are not copied: a reader forms them. A unit serial,
declared items, limits and station limits are there only if the setup states them. Everything
absent is left out, by the rule under Conventions.

## The Check Ledger

A project lists a model by its `content_hash` and keeps the model's ledger with that listing.
The ledger is not in the model's folder, so a check never touches the model. It is one JSON
object:

| Field | Type | Required | Content |
|---|---|---|---|
| `format` | string | yes | `hertzforge-model-ledger/1` |
| `format_minor` | integer | yes | `0` |
| `model` | hash | yes | The model's `content_hash` |
| `entries` | list | yes | One per check, oldest first. Empty before the first |

**The ledger is append-only.** A new entry goes at the end; an entry is never changed, removed or
reordered. `seq` counts from 1 with no gaps. A program that replaces a stored ledger first checks
that the stored entries are the first entries of the new one, and refuses otherwise.

Each entry:

| Field | Type | Required | Content |
|---|---|---|---|
| `seq` | integer | yes | The entry's place, from 1 |
| `time` | time | yes | When the check was read |
| `kind` | string | yes | `opening_repeat` (the second opening survey against the first), `before_test`, `after_test` or `closing` |
| `source` | string | yes | `HARDWARE` or `SIM` |
| `run` | object | yes | The `run_uid` and `test` of the run the check belonged to |
| `setup` | string | yes | The setup against the model's: `same` (same unit, declared untouched), `remounted` (same unit, touched since), `other_unit` or `partial` (a gauge moved, added or missing) |
| `drive_rms_v` | list | no | Each drive's rms as played, in the model's drive order |
| `overall_db` | number | no | The level reached, as `reached.overall_db` |
| `reading` | reading | when judged or compared | The four parts, as under Surveys |
| `gates` | object | yes | The gates in force |
| `verdict` | string | yes | Below |
| `sorting` | list | yes | What the change looks like. Empty when nothing changed |
| `action` | object | yes | What was done |

| `verdict` | Meaning |
|---|---|
| `current` | The reading is below the lower gate |
| `drifted` | Between the gates |
| `changed` | Above the upper gate, or a resonance appeared or went |
| `not_judged_setup` | A gauge is missing or lost its coherence |
| `not_judged_burst` | The check's signal was cut short |
| `compared_only` | The reading was taken and not judged, because the setup is not `same` |

The first three are given only when `setup` is `same`. A `partial` setup is compared on the rows
that match.

Each item of `sorting` has a `pattern` and, where they apply, `gauges` (`channel` in the model,
with `node` and `direction`), `modes`, `gain_change_db`, `delay_change_s` and `note`:

| `pattern` | Reads as |
|---|---|
| `resonance_moved` | The article or its fixture |
| `common_gain` | The input: every gauge changed by one gain and no frequency moved |
| `one_gauge` | That sensor, its cable or its mounting |
| `low_frequency_disagreement` | A sensor or the mounting: gauges disagree below the first resonance |
| `delay_changed` | Timing: the front end or its configuration |
| `gauge_missing`, `coherence_lost` | A setup fault |
| `unsorted` | A change that fits none of these |

`action` has a `kind` and, where they apply, `child_model` (the hash of the model stored as a
result), `person` and `note`:

| `action.kind` | What was done |
|---|---|
| `recorded` | Nothing beyond this entry |
| `model_used` | The test used the model |
| `ladder_run` | The test ran its own level ladder |
| `burst_refresh` | One louder burst was measured in place of the model |
| `burst_repeated` | The check was run again; the repeat has its own entry |
| `stopped_for_person` | The run stopped for a person |
| `accepted_by_person` | A person let the run go on: `person` and `note`, the reason, are required |

The entry is written once its action is known. The model's last verdict is that of the entry with
the highest `seq`.

## Worked Example

The header of `schema/golden/article_model/`, written by `schema/make_golden_article_model.py`:
two drives, three gauges and two levels of an invented structure on the simulator. Level 0 drives
both directions. Level 1 drives one, 40 dB over the other, so its `direction_source` is 1 for the
first direction and 0 for the second on every line. Both levels point at one `noise` array.

```json
{
  "format": "hertzforge-article-model/1",
  "format_minor": 0,
  "content_hash": "sha256:4f5c4836843b0c426953d66cc3be71dab4725f9f5c3273e8142d4af6bcaa032c",
  "binary": {
    "file": "model.bin",
    "bytes": 13256,
    "sha256": "sha256:94c7d00730b3bb1b3cd27c19092ba709daf2b4c46e585c923e3a4544433bed08"
  },
  "convention": "G = E[X X^H] per line",
  "identity": {
    "design": {"name": "Example Bracket", "part_number": "EB-100", "revision": "A"},
    "unit": {"serial": "001"},
    "setup": {
      "channels": [
        {
          "channel": 1,
          "label": "Base",
          "node": 101,
          "direction": "Z+",
          "role": "control",
          "quantity": "acceleration",
          "units": "g",
          "polarity": "positive",
          "sensor": {"serial": "A1"},
          "sensitivity": {"mv_per_unit": 100, "source": "entered"}
        },
        {
          "channel": 2,
          "label": "Arm",
          "node": 102,
          "direction": "X+",
          "role": "limit",
          "quantity": "acceleration",
          "units": "g",
          "polarity": "positive",
          "sensor": {"serial": "A2"},
          "sensitivity": {"mv_per_unit": 100, "source": "entered"}
        },
        {
          "channel": 3,
          "label": "Tip",
          "node": 103,
          "direction": "Y+",
          "role": "monitor",
          "quantity": "acceleration",
          "units": "g",
          "polarity": "positive",
          "sensor": {"serial": "A3"},
          "sensitivity": {"mv_per_unit": 100, "source": "entered"}
        },
        {
          "channel": 4,
          "label": "Shaker 1",
          "node": 201,
          "direction": "Z+",
          "role": "drive",
          "units": "V"
        },
        {
          "channel": 5,
          "label": "Shaker 2",
          "node": 202,
          "direction": "Z+",
          "role": "drive",
          "units": "V"
        }
      ],
      "station": {"kind": "sim", "devices": []},
      "declared": {
        "fixture": {"name": "Example Plate"},
        "mounting": {"fasteners": "Four M8", "torque": "20 N m", "orientation": "Upright"},
        "amplifier_gains": [{"channel": 4, "setting": "20 dB"}, {"channel": 5, "setting": "20 dB"}]
      }
    }
  },
  "provenance": {
    "source": "SIM",
    "made_by": "model_finder",
    "measured": {"unix": 1798000000, "utc_offset_s": 0},
    "run": {"run_uid": "golden-article-model", "test": "model_finder"},
    "software": {"version": "0.0.0"}
  },
  "grid": {
    "df_hz": 8.0,
    "lines": 65,
    "band": [3, 23],
    "sample_rate_hz": 1024.0,
    "frame_length": 128
  },
  "storage": {"form": "full", "full_gauges": [1, 2, 3], "diagonal_gauges": [], "timing_level": 0},
  "level_reference": {"description": "Highest response the series asks for", "rms": [2.0]},
  "levels": [
    {
      "reached": {
        "statistic": "band_rms",
        "gauges": [0.41091, 0.224183, 0.298748],
        "overall_db": -13.7457
      },
      "signal": {"kind": "random_survey"},
      "drive_rms_v": [0.141421, 0.141421],
      "time_at_level_s": 4.125,
      "time_basis": "measured",
      "resonances": [
        {
          "mode": 1,
          "f_hz": 96.0,
          "damping_ratio": 0.08,
          "peak_response": [0.006641, 0.00197729, 0.00356459]
        }
      ],
      "random": {
        "frames": 64,
        "noise_frames": 32,
        "overlap": 0.5,
        "window": "hann",
        "delay": {"aligned_s": 0.03125, "applied_s": 0},
        "matrices": {
          "response": {"dtype": "c16", "shape": [20, 6], "offset": 8, "length": 1920},
          "drive": {"dtype": "c16", "shape": [20, 3], "offset": 1928, "length": 960},
          "cross": {"dtype": "c16", "shape": [20, 3, 2], "offset": 2888, "length": 1920},
          "noise": {"dtype": "c16", "shape": [20, 6], "offset": 4808, "length": 1920}
        }
      },
      "limit_mask": {"dtype": "u1", "shape": [20, 3], "offset": 6728, "length": 60}
    },
    {
      "reached": {
        "statistic": "band_rms",
        "gauges": [1.03665, 0.548727, 0.626878],
        "overall_db": -5.70795
      },
      "asked_db": -6.0,
      "signal": {
        "kind": "random_shaped",
        "shaped_to": "Series envelope, 6 dB down",
        "spectrum": {"dtype": "f8", "shape": [20, 1], "offset": 11592, "length": 160}
      },
      "drive_rms_v": [0.394534, 0.295918],
      "time_at_level_s": 4.125,
      "time_basis": "measured",
      "resonances": [
        {
          "mode": 1,
          "f_hz": 94.0,
          "damping_ratio": 0.085,
          "peak_response": [0.0398553, 0.0112478, 0.0147193]
        }
      ],
      "random": {
        "frames": 64,
        "noise_frames": 32,
        "overlap": 0.5,
        "window": "hann",
        "delay": {
          "aligned_s": 0.03125,
          "fitted_s": 0.000244140625,
          "strength": 0.998,
          "applied_s": 0.000244140625
        },
        "matrices": {
          "response": {"dtype": "c16", "shape": [20, 6], "offset": 6792, "length": 1920},
          "drive": {"dtype": "c16", "shape": [20, 3], "offset": 8712, "length": 960},
          "cross": {"dtype": "c16", "shape": [20, 3, 2], "offset": 9672, "length": 1920},
          "noise": {"dtype": "c16", "shape": [20, 6], "offset": 4808, "length": 1920},
          "directions": {"dtype": "c16", "shape": [20, 2, 2], "offset": 11752, "length": 1280},
          "direction_source": {"dtype": "i4", "shape": [20, 2], "offset": 13032, "length": 160}
        },
        "direction_floor": 0.001
      },
      "law": {
        "id": "pinv_closed",
        "name": "pseudo-inverse, closed loop",
        "version": "1.1.0",
        "params": {}
      },
      "limit_mask": {"dtype": "u1", "shape": [20, 3], "offset": 13192, "length": 60}
    }
  ],
  "limits": {
    "response": [{"channel": 2, "statistic": "psd", "value": 0.012}],
    "drive": [
      {"channel": 4, "statistic": "band_rms", "value": 2},
      {"channel": 5, "statistic": "band_rms", "value": 2}
    ]
  },
  "station_limits": [
    {
      "channel": 4,
      "source": "entered",
      "voltage_peak_v": 10,
      "force_random_rms_n": 300,
      "velocity_peak_m_per_s": 1.5,
      "stroke_peak_to_peak_m": 0.025
    },
    {
      "channel": 5,
      "source": "entered",
      "voltage_peak_v": 10,
      "force_random_rms_n": 300,
      "velocity_peak_m_per_s": 1.5,
      "stroke_peak_to_peak_m": 0.025
    }
  ],
  "surveys": {
    "reference_level": 0,
    "opening": [
      {"started": {"unix": 1798000000}, "time_at_level_s": 4.125, "level": 0},
      {"started": {"unix": 1798000010}, "time_at_level_s": 4.125}
    ],
    "repeat_reading": {
      "whole_band_median": 0.012,
      "worst_third_octave": {"center_hz": 100, "value": 0.021},
      "resonance_shifts": [
        {
          "mode": 1,
          "f_before_hz": 96.0,
          "f_after_hz": 96.0,
          "shift_percent": 0.0,
          "shift_bandwidths": 0.0
        }
      ],
      "significant_line_fraction": 0.05
    },
    "gates": {"current_below": 0.063, "changed_above": 0.147, "basis": "repeat"},
    "closing": {"started": {"unix": 1798000040}, "time_at_level_s": 4.125},
    "closing_reading": {
      "whole_band_median": 0.014,
      "worst_third_octave": {"center_hz": 100, "value": 0.025},
      "resonance_shifts": [
        {
          "mode": 1,
          "f_before_hz": 96.0,
          "f_after_hz": 96.0,
          "shift_percent": 0.0,
          "shift_bandwidths": 0.0
        }
      ],
      "significant_line_fraction": 0.05
    }
  },
  "validity": {
    "band": [3, 23],
    "highest": {"overall_db": -5.70795, "gauges": [1.03665, 0.548727, 0.626878]}
  }
}
```
