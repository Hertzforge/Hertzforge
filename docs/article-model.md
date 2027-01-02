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
page, and `schema/golden/model_ledger.json` is its ledger. `schema/golden/article_model_partial/`
holds what the example does not: partial storage, directions that were never measured,
transformations, a limit that varies with frequency, and a sine and a pulse level. The delays and
strengths in both are stated and not fitted, and the readings are invented.
`schema/golden/article_model_climb/` is the example with a `climb`.

## The Folder

```
model/
  model.bin    the arrays, little-endian
  model.json   the header, written last
```

The folder is named `model` inside the run folder of the run that made it (`docs/run-folder.md`). A
copy elsewhere may have any name. A writer finishes `model.bin` first and then puts `model.json` in
place whole, so a folder with no `model.json` is not a model. A folder that already holds one is
never written again, and one that holds other files is refused. The one file added later is
`checked.json`, the folder's mark of its checks (The Check Ledger); it is outside the content hash. A
measurement that stops early leaves a model of the levels it finished, with no closing survey, or no
folder when it finished none.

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
- **Channel and mode numbers** are integers from 1 to 4294967295 (2^32 - 1), here and in the ledger.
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
number is finite. A member whose type is integer is written as one: `5`, not `5.0`.

| Field | Type | Required | Content |
|---|---|---|---|
| `format` | string | yes | `hertzforge-article-model/1`. The number after the slash is the major version |
| `format_minor` | integer | yes | The minor version, `0`, `1` or `2`. A writer states the lowest that has what the model holds: `2` when a reading in `surveys` has `bands_not_judged`, `1` when it has a `climb` or an `f_error_hz`, otherwise `0` |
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
| `climb` | object | no | How the levels were reached (minor version 1) |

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
| `quantity` | string | a gauge with a node | What the channel measures, as the channel table spells it (`acceleration`, `force`). On a drive it is left out |
| `units` | string | yes | The channel table's spelling. `V` for a drive |
| `polarity` | string | no | `positive` or `negative` |
| `sensor` | object | no | `make`, `model`, `serial` |
| `sensitivity` | object | gauges | `mv_per_unit`, and `source`: `entered`, `sensor_library`, `teds` or `not_stated`. `record_sha256` is the calibration record it came from, when there is one |

#### Matching Rows

A row's **place** is what it is matched by, never its channel number, label or position:

| Row | Its place |
|---|---|
| Drive | `node` and `direction` |
| Gauge (any other role) | `node`, `direction` and `quantity` |
| Any row with no `node` and `direction` | None. It matches nothing, not even a row like itself |

Two rows match when both are drives or both are gauges and their places are the same, each member
compared exactly as written. A drive never matches a gauge, so a gauge at the point a shaker drives
is no conflict. Two gauges' roles may differ. No two rows of a model have the same place, which means
two drives at one node and direction are refused. `X+` and `X-` at one node are two places: a reader
does not turn a sign. A row from elsewhere (a channel table, a specification) that is a gauge with a
node and no quantity has no complete place and matches nothing; a reader says so by its number.

#### Station, Transformations and Declared Items

**`station`** (required) is `kind` (the station's kind, spelled as in `run.json`), `devices` (a list
of `id`, `model` and, when known, `serial`; empty on the simulator), `calibration_record_sha256`,
absent when no calibration was in force, and `experimental`, `true` when the run manifest marks the
station so and absent otherwise.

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
| `source` | string | yes | `HARDWARE` or `SIM`, from the station. `SIM` for a computed model |
| `made_by` | string | yes | `model_finder`, `stored_from_test` (what a test ended on), `converted` or `computed` (from a structure's definition, not measured). `refreshed` is a check after a test, kept beside the model it was checked against ("Refreshes"); it needs `parent_model` |
| `measured` | time | yes | When the measurement began. For a computed model, when it was computed |
| `run` | object | unless converted or computed | `run_uid`, `test` and, optionally, `folder` (the folder's name, not its path) of the run that measured it |
| `software` | object | yes | `version`, and `commit` and `dirty` when known, of the program that wrote the model |
| `parent_model` | hash | no | The `content_hash` of the model this one replaces, or that it is a refresh of |
| `seed_model` | hash | no | The `content_hash` of another unit's model this measurement was started from |
| `converted_from` | object | when converted or computed | `format` and `sha256` (the source's binary file, or the file that defines the structure) and, optionally, `setup_hash` |

A **`computed`** model is worked out from the definition of a simulated structure
(`docs/plant-file.md`). Nothing was played or measured: its matrices, levels and times are what the
definition gives, and it is no evidence of a test article. Its `source` is always `SIM`, and a reader
refuses one that says `HARDWARE`.

A **time** is `unix` (seconds) and, optionally, `utc_offset_s`, the offset from UTC, in seconds, of the
computer that wrote it. The service writes the offset on every system. It is left out only when the
computer does not say it, and the time is then shown in UTC.

### Grid

| Field | Type | Required | Content |
|---|---|---|---|
| `df_hz` | number | yes | Line spacing, `sample_rate_hz / frame_length` |
| `lines` | integer | yes | Lines of the whole grid, `frame_length / 2 + 1`: line `k` is at `k * df_hz`, from 0 Hz |
| `band` | two integers | yes | The half-open line range `[lo, hi)` that is stored, `0 <= lo < hi <= lines` |
| `sample_rate_hz` | number | yes | The rate the measurement was made at |
| `frame_length` | integer | yes | Samples in a frame, an even number |

Lines outside the band are not stored.

### Storage

| Field | Type | Required | Content |
|---|---|---|---|
| `form` | string | yes | `full`: every gauge is in `full_gauges`. `partial`: at least one is not |
| `full_gauges` | channels | yes | The gauges whose auto and cross spectra with one another are stored, in the order of the rows |
| `diagonal_gauges` | channels | yes | The gauges with only an autospectrum, in the order of the rows. Empty when there are none |
| `timing_level` | integer | yes | The level every other level's delay is measured against (Delay, below) |

The lists hold for every level and have no gauge in common. Every control is in `full_gauges`, in
either form.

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
| `drive_rms_v` | list | yes | The rms of each drive, volts: for random, over the grid's band, from the diagonal of `G_dd`; for sine and pulses, over `time_at_level_s` |
| `time_at_level_s` | number | yes | Seconds the article was driven at this level, ramps and repeats included |
| `time_basis` | string | yes | `measured`, or `from_frames` when only the averaged record's length is known. The second is a lower bound, and a reader that counts exposure says so |
| `limit_mask` | array | no | `u1`, `[B, limits]`: 1 where a limit acted on a line. Random only, and only with `limits` |
| `resonances` | list | no | The resonance table. Random and sine only |
| `delay` | object | sine, pulse | See Delay. A random level's is in `random` |
| `random`, `sine_windows`, `pulse` | | by kind | The measurement: exactly one, the one the kind names |

| `signal.kind` | The signal | `reached.statistic`, and what `reached.gauges` holds | The measurement |
|---|---|---|---|
| `random_survey` | Uncorrelated random on every drive, unshaped | `band_rms`: the rms over the band | `random` |
| `random_shaped` | Random shaped to a response spectrum | `band_rms` | `random` |
| `sine_detail` | Slow sine through windows around resonances | `sine_amplitude`: the largest amplitude, zero to peak | `sine_windows` |
| `pulse` | Pulses | `pulse_peak`: the largest absolute value | `pulse` |

`reached.overall_db` is `10 log10` of the mean, over the controlled quantities, of
`(rms / level_reference.rms)^2`. Under a response transformation the quantity's rms comes from the
diagonal of `T_r G_cc T_r^H`. Each quantity counts alike, whatever its unit or reference. The level a
MIMO Random run shows is the total response power over the total reference power, so the two differ
when the controls have different references.

A writer checks a random level's `reached` and `drive_rms_v` against its matrices before it writes
the model, and refuses when one is off: an rms by more than 1 part in 10^5, `overall_db` by more
than 0.0001 dB. Figures rounded to six significant digits pass. A gauge with a stored autospectrum
has a value. A reader takes these figures as stored.

A `random_shaped` signal has `shaped_to` (the spectrum's name in words) and `spectrum` (`f8`,
`[B, Q]`: each controlled quantity's autospectrum at the level asked for), and may have
`reference_sha256`. No other kind has these three.

A random signal may state what it takes to play it again: `seed` (the generator's seed, a string of
decimal digits), `peak_factor` (the largest value over the rms, where peaks were clipped) and
`ramp_s` (the time to and from level). A check plays the reference level's drive spectrum
for the same time. With the seed and the same software it plays the same samples; without it, the
same statistics.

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
resonance at every level; a level lists only the ones found in its own measurement and inside the
band), `f_hz`, `damping_ratio` (a fraction of critical), `f_error_hz` (optional, minor
version 1: one standard error of `f_hz`) and `peak_response`, one value per gauge or `null`. Model Finder reads every
level the same way against the survey, and draws the error from the level's own frames: it reads
the resonance again with an eighth of them left out in turn. To that it adds what the window can do
to the reading, which grows as the resonance gets fewer lines wide: two drives of different shape
read one narrow resonance at two frequencies (`resolution_hz` and `read` in the Model Finder crate's
`level.rs` have the figure and where it comes from). Two levels tell a change of
frequency when it is at least 4 times the root sum square of their errors. One pole gives both the
frequency and the damping ratio, so `f_error_hz / f_hz` is also one standard error of
`damping_ratio`. With no error in the
table nothing says which changes are told. For random the peak is the gauge's largest autospectrum value
within `f_hz (1 +- damping_ratio)`, or the nearest line's when no line falls inside, in its unit
squared per hertz. For sine it is the largest amplitude in the window. An absent table says none
was made; an empty one says no resonance was found. A model stored from a test or converted from an
identification has none. A check of such a model shows a resonance that moved in the worst
third-octave band, and never as a named one that moved or is gone; one that moved far can read as a
resonance that appeared.

**`sine_windows`** is a list with one entry per window and driven drive. One drive plays at a
time. Each has `mode` (optional), `f_low_hz`, `f_high_hz`, `drive` (its channel),
`sweep_rate_hz_per_s` (0 for dwells), and three arrays over the window's `P` points, in rising
frequency: `frequency` (`f8`, `[P]`, Hz), `response` (`c16`, `[P, G]`) and `drive_voltage`
(`c16`, `[P]`). An amplitude `X` is that of `x(t) = Re(X e^(j 2 pi f t))`, so
`H = response e^(+j 2 pi f applied_s) / drive_voltage` in the driven drive's column.

**`pulse`** has `shape` (in words), `duration_s`, `count`, `polarity` (optional: `positive`,
`negative` or `alternating`), its own `sample_rate_hz`, `record_length` and `df_hz` (their
quotient), `peaks` (`f8`, `[count, G]`, largest absolute values), and `response_spectra` (`c16`,
`[count, P, G]`) and `drive_spectra` (`c16`, `[count, P, D]`). Line `p` is at `p * df_hz` from
0 Hz, and `P` is at most `record_length / 2 + 1`. A spectrum is the unwindowed transform times the
sample interval, in the channel's unit times seconds. The response spectra take the same factor
`e^(+j 2 pi f applied_s)` before they are used with the drive's.

### Limits

`limits.response` and `limits.drive` list what was in force. Each entry has `channel`,
`statistic` (`psd`, `band_rms` or `peak`, in the unit squared per hertz for `psd` and the unit
otherwise) and `value`. A response limit that varies with frequency has `spectrum` (`f8`, `[B]`,
statistic `psd`) in place of `value`, with `NaN` on a line with no limit. That is the only array
that may hold a value that is not finite.

The columns of a level's `limit_mask` are the entries of `limits.response` and then those of
`limits.drive`. A line where a response limit acted shows the limit and not the
article alone. When there are limits and a random level has no mask, which lines they acted on is not
known.

### Station Limits

One entry per drive for which a limit is known: `channel`, `source` (`entered` or `read` from the
station or shaker record), `shaker` (its name, optional), and at least one of the following figures.
A shaker's name alone is refused.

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
| `gates` | object | yes | `current_below`, `changed_above`, and `basis`: `repeat` when set from the repeat reading, `floor` when there was none. `repeat` exactly when there is `opening` |
| `closing` | survey | no | The survey after the last level |
| `closing_reading` | reading | with `closing` | The closing survey read against the reference level |

A survey is `started` (a time), `time_at_level_s`, and `level` when its matrices are kept as a
level. The first opening survey is always kept and is the reference level. A survey with no
`level` is time on the article that no entry of `levels` counts, at the reference level's response
spectrum; one with a `level` is counted there and not twice.

### The Reading

A **reading** says how far a response is from the stored one. How it is computed is defined by the
check that takes it, not by this format, and `method` names that definition, so that two readings are
compared only when their methods are the same. The measure on a line is the magnitude of the
difference between the measured and the stored response over the magnitude of the stored response,
after one common delay is removed. It has no unit. A reader shows a reading and does not work it out
again.

**`response_change/1`** is the check's method. With `H_s` the stored H1 response and `H_m` the
burst's, and `V` the directions the burst measured on that line (columns, as in Measured and Carried
Directions; every direction when none are given), the measure on the line at `f` is

```
r(f) = |(H_m e^(+j 2 pi f d) - H_s) V|_F / |H_s V|_F
```

The norms are Frobenius norms over the gauges compared and those directions, so the program that
asks for the check first scales gauges in different units. When the gauges have one unit nothing is
scaled. Otherwise each gauge's rows of both responses are divided by the size of its unit: the root
mean square of the elements of `H_s`, before `V`, over all the gauges with the same `units`, all
drives and all complete lines (1 when that is zero). A line with no measured direction, or no stored
response in one, is not judged. The delay `d` is the fit of the section Delay with `H_s V` for `P`
and `H_m V` for `G_rd`, after any scaling and over the gauges compared, and is positive when the
burst's response is the later. With no line to fit, nothing is taken out. When the fit's strength is
under 0.9 and leaving one gauge out brings it to 0.9 or more, the delay is the fit without that
gauge, the one of greatest strength: a gauge turned round can otherwise cancel the rest.

- **Third-octave bands** have centers `10^(k/10)` Hz and edges `10^((k - 1/2)/10)` and
  `10^((k + 1/2)/10)`. A band with fewer than five lines joins the next one up, and what is left at
  the top joins the band below it. The merged band has the nominal center of the band it joined.
- **Resonances** are fitted alike in both responses, on the lines around each:
  `H_e(f) = N_e(f) / (k - f^2 + j c f)`, with one `k` and `c` for every gauge and drive and a
  quadratic `N_e` for each pair. The frequency is `sqrt(k)` and the damping ratio
  `c / (2 sqrt(k))`. A resonance is looked for within 10 percent of its stored frequency and known
  by its shape over the gauges and drives. `f_before_hz` is the stored response's fit, not the
  table's value. `shift_bandwidths` uses the table's damping ratio. When directions are given, a
  resonance is fitted only where the burst measured every direction on all the lines around it;
  anywhere else it is in no list.
- **Appeared and gone** are given only when the one response shows the resonance clearly: the pole
  leaves a tenth or less of the squared variation a quadratic alone leaves. A resonance of the table
  that the stored response itself does not show that clearly, and that is not found now, is in no
  list. An appeared one has no pole there in the stored response and is not a stored resonance that
  moved. `f_hz` of a gone one is the table's.
- **A line is significant** when `|(H_m e^(+j 2 pi f d) - H_s) V|_F^2` is over the 99th percentile of
  what noise makes. A gauge's row of a response has the expected squared error
  `m (1 - g2) / ((n - D) g2)` times its own squared size, with `g2` its multiple coherence, `n` the
  averages, `D` the drives and `m` the directions measured. `N_i` is the sum of gauge `i`'s for the
  two responses, and the percentile is `sum N_i` times that of chi-square over its degrees of
  freedom, `2 m (sum N_i)^2 / sum N_i^2`. The formula takes the drives to be uncorrelated and equal
  in level.
- **Each gauge is read by itself too**, or a gauge that answers with little would be lost among those
  that answer with much. Its measure is `r(f)` with the norms over that gauge alone, on the lines
  where it has a stored response, in third-octave bands made of those lines, with the delay of the
  whole taken out. A band is a change when it reads at or over the lower gate and at least 1.5 times
  what noise makes (the median over the band of `sqrt(N_i) / |H_s V|` for that gauge). A band that
  reads at or over the lower gate and less than that times noise is not judged, and neither is a line
  where the gauge has no stored response. A gauge judged on fewer than half of all the lines given to
  the check, or with more than half of its bands not judged, is in `gauges_not_judged`.
- **A band that noise alone could make is set aside**, by the same rule for all gauges together as for
  each by itself: it reads at or over the lower gate and less than 1.5 times what noise makes. The
  gates judge the bands that are left, `worst_third_octave` is the worst of those, and
  `bands_not_judged` names the others. A change in a band set aside cannot be seen. So the check as a
  whole is `not_judged_burst`, unless it reads `changed` (a band that was judged is over the upper
  gate, or a resonance came or went; a smaller change in a band that was judged does not count), when
  a band set aside holds a resonance of the stored table (between its edges, or within the resonance's
  half-power bandwidth of them; a band that took in others has the edges of them all), for all gauges
  together or for a gauge that answers at it with at least a tenth of what the most answering gauge
  does; when more than one band in five is set aside for all gauges together; and when any is and the
  model has no resonance table, since then it cannot be said that the band holds none.

| Field | Type | Required | Content |
|---|---|---|---|
| `method` | string | yes | The definition used: its name, a slash and its version |
| `whole_band_median` | number | yes | The median of the measure over the lines judged |
| `worst_third_octave` | object | yes | `value`, the largest of the third-octave bands' medians, and `center_hz`, that band's nominal center |
| `resonance_shifts` | list | yes | One entry per resonance found in both: `mode`, `f_before_hz`, `f_after_hz`, `shift_percent` (of the frequency before), `shift_bandwidths` (the shift over `2 * damping_ratio * f_before_hz`) and, optionally, `peak_change_db`, `damping_before` and `damping_after` (the damping ratios fitted in the stored response and in the new one) and `moved` (whether the shift is more than the fit's own scatter, and a gauge changed beside it by more than its averages alone would read) |
| `resonances_appeared` | list | yes | Resonances found now and not in the stored table: `f_hz` and, optionally, `damping_ratio`. Empty when there are none |
| `resonances_gone` | list | yes | Resonances of the stored response not found now: `f_hz`, and `mode` when the stored table names it. Empty when there are none |
| `significant_line_fraction` | number | yes | The fraction of lines, 0 to 1, whose change is more than noise explains |
| `worst_gauge` | object | no | The gauge with the largest band when each is read by itself: `channel`, `value` and `center_hz`, over the bands that could be judged |
| `gauges_not_judged` | list | no | The channels of the gauges judged on fewer than half of the lines, or with more than half of their bands not judged. Left out when there are none |
| `bands_not_judged` | list | no | The bands set aside, lowest first: `center_hz`; `value`, what it read; `noise`, what noise alone reads there; `whole`, whether it was set aside for all gauges together; and, optionally, `gauges`, the channels it was set aside for by themselves (then `value` and `noise` are the most of theirs when `whole` is false), and `modes`, the resonances of the stored table in it. Left out when there are none. In a model it needs `format_minor` 2, in a ledger 1 |

The gates judge the larger of `worst_third_octave.value` and `worst_gauge.value`: below
`current_below` is current, above `changed_above` is changed, and anything else is drifted. With a
gauge in `gauges_not_judged`, what would be current is drifted. A resonance that appeared or went is
changed whatever the value is. `current_below` is not above `changed_above`. That larger value is the
one shown beside a verdict, with its gauge when it is a gauge's.

**Which gauge is blamed.** A change is one gauge's (`one_gauge`) only when it departs from what the
other gauges did: no other gauge reads over the lower gate, and its worst band is at least 2 times
that of any other gauge whose change is more than noise. A whole article that drifts slowly takes one
gauge over the gate before the rest, and that gauge is not the finding: the change is the article's,
sorted as one the gauges share, and it is drifted or changed by the gates above. When what they share
is one gain, it is a fault of the setup. With one gauge there is nothing to compare it with, and
nothing is blamed on it.

### Validity

`validity.band` is the half-open range of grid lines the model may be read on, inside
`grid.band`. `validity.highest` is the highest response measured by a random level: `overall_db`,
and `gauges`, each gauge's own highest `band_rms`. Beyond either, the model is held and not
extended: a reader says the model does not cover it.

A reader that is not told which level to use takes the random level with the highest
`reached.overall_db`, the later one on a tie. One that is told the response a test will reach takes
the random level whose `overall_db` is nearest to it: the lower of two that are as near, and the
later of two that reached the same.

### Climb

`climb` records how a measurement that raises its own level got there: what was asked, what acted,
and what the article was exposed to (`docs/model-finder.md`). It came with minor version 1. It
changes nothing about how the levels are read, so a reader may ignore it.

| Field | Type | Required | Content |
|---|---|---|---|
| `ceiling_share` | number | yes | The highest level planned, as a share of the reference's rms response |
| `ladder_db` | list | yes | The planned levels, dB against the ceiling |
| `exposure_budget_s` | number | no | The most equivalent seconds at the ceiling the run could spend |
| `protections` | object | yes | `growth_cap_db`, and each protection that was on: `measured_limit` (`false_cut`, `cut_db`, `hold_db`, and optionally `early_db`, `move_shift`, `move_db`, `quick_db`, `frame_db`), `widened_dips` (`shift`, `slack_db`) and `neighbor_bound` (`octaves`, `over_db`). One that is absent was off |
| `bursts` | list | yes | Every burst in the order played, the refused ones included |
| `exposure` | list | yes | Every part that drove the article: `part` (`opening_survey`, `burst`, `closing_survey`), `burst` (its index, for a burst only), `time_s`, and `ceiling_s`, the equivalent seconds at the ceiling, both as measured |
| `ended` | string | yes | `completed`, `budget`, `refused` or `stopped` |
| `closing_state` | string | no | How the closing survey read when the model was stored: `unchanged`; `not_back` (it differed from the opening survey and was coming nearer, or the exposure allowed ran out); `different` (it differed for as long as the closing surveys went on); `not_judged`. It says what was measured and not why. Its size is `surveys.closing_reading` against `surveys.gates`. A survey taken after the model was stored does not change it. Absent when there was no closing survey, or when the writer did not say |
| `simulated_structure` | string | no | On the simulator, the structure it was measured on: `resonator_bank` (the one the single-drive tests play), a built-in structure's name such as `modal-4x4`, or `structure_file` for any that was given as a file. A test that would play another one refuses the model (`model_other_structure`). Absent from a measurement on hardware |
| `typed_ceiling` | object | no | The ceiling a person typed for the article: `design`, `part_number` and `unit` when known, `setup_sha256` (the hash of the channel table and the configuration it was typed for), `typed` (each time it was typed, in order: `share` of `level_reference` in amplitude, `by`, `seat`, `reason`, `time`) and `highest_share`, the highest level played, absent when none was. Absent when nobody typed one. It certifies no level for another signal |
| `notes` | list of strings | no | What the operator was told, and at each hold who let the climb go on or ended it, and why |

A burst has:

| Field | Type | Required | Content |
|---|---|---|---|
| `asked_db` | number | yes | The level asked for, dB against the ceiling, so 0 is the ceiling |
| `kind` | string | yes | `ladder`, `half_step` or `retry` |
| `outcome` | string | yes | `completed`, `held` (kept at an entry level because the next was projected over a limit), `cut`, `refused` (never played), `overloaded` or `stopped` |
| `stage_db` | number | no | The entry level it ended at, dB under `asked_db`; 0 is the level asked for |
| `level` | integer | no | The random level it left. Absent when it left none |
| `worst` | object | no | The line nearest to its limit as measured: `channel`, `f_hz`, `over_db` and the `frames` it was averaged over |
| `over_limit` | object | no | What the burst put on its worst line over the full-level limit, as far as it stands clear of the scatter: `time_s`, and for each of the amplitude `exponents` the `equivalent_s`, that time as seconds at the limit, one for each exponent in their order. Absent when it was not worked out |
| `shaped` | array | no | `u1`, `[B, 4]`: 1 where the drive was lowered, a column each for the bound against neighboring lines, the widened dips, the growth cap and the response limits. Absent when nothing was |
| `verdict` | object | no | `step` (`as_predicted`, `smooth`, `abrupt`, or `not_judged` when the averages scattered too much to tell) and `error_db`, one value per control: the rms difference from the prediction, `null` when it is not finite |
| `reasons` | list of strings | no | Why it was refused or judged as it was |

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
..., (0,n-1), (1,1), ...`. Element `(i, j)` with `i <= j`, counted from 0, is at
`i n - i (i - 1) / 2 + (j - i)`. A lower element is the conjugate of its mirror. The imaginary part
of a diagonal element is exactly zero: the writer sets it, and a reader refuses any other.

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
| A smaller number `s` | Not measured here. The response is the one formed at level `s`, which knows the whole of this direction |
| `-1` | Not known: not measured here, and no earlier level knows the whole of it |

What a level **knows** on a line is every combination of its directions whose source is not `-1`:
`K_l = sum of v_j v_j^H` over those `j`. A level knows the whole of a unit vector `v` when
`|K_l v - v|` is at most `1e-6`. The writer takes as the source of a direction not measured the
**last earlier random level that knows the whole of it**, and `-1` when there is none. A direction
that an earlier level knows only in part is `-1`, so no carried direction ever holds an unknown part,
and following the sources always ends at levels that measured what they give.

**A line is complete at a level when none of its directions is `-1`.** On any other line the
level's response is not formed. A reader refuses the line or marks it as not covered; it does not put
zero, another level or a neighboring line in its place.

When both arrays are absent, the directions on a line are the eigenvectors of its `G_dd`. The level
measured each one whose eigenvalue is above `D * 2^-52` times the largest, and the rest are `-1`: a
line with a singular `G_dd` is not complete, and a later level may not carry from it what it does
not know. A writer stores both arrays for a level that has such a line, so a level without them
measured every direction on every line.

A direction's source can change from one line to the next, so a formed response can step in
frequency by the difference between two levels.

### Delay

Two levels can differ by a small common delay that is the station's and not the article's.
Merging them needs one timing. A random level has its `delay` in `random`; a sine or pulse level
has it as a member of the level.

| Field | Required | Content |
|---|---|---|
| `aligned_s` | yes | The delay taken out of the records before the arrays were formed. It is not in the arrays: the response as measured is `H e^(-j 2 pi f aligned_s)` |
| `fitted_s` | no | The common delay of this level against `storage.timing_level`, still in the arrays. Positive when this level is later |
| `strength` | with `fitted_s` | How well one delay explains the lines, 0 to 1 |
| `applied_s` | yes | The delay a reader takes out. For a random level, the `fitted_s` of the strongest fit among the random levels up to and including this one (the earlier on a tie), or 0 when none was fitted. For a sine or pulse level, its own `fitted_s`, or when it has none the `applied_s` of the last random level before it. With no random level before it, it is what the writer states, and nothing checks it |

The timing level is a random level. It has no `fitted_s`, and its `applied_s` is 0.

The fit compares `cross` with `P = H_t G_dd`, where `H_t` is the timing level's response. With
`c_b = sum_ij conj(P_ij) G_rd,ij` on line `b` and `w_b = |c_b| / (|P|_F |G_rd|_F)`, `fitted_s` is
the `d` that maximizes `|sum_b w_b (c_b / |c_b|) e^(j 2 pi f_b d)| / sum_b w_b`, and `strength` is
that maximum. The lines are multiples of the grid's `df_hz`, so the sum repeats every `1 / df_hz`:
`d` is sought within `1 / (4 df_hz)` of zero either way, for every kind of level. A line is left out
when the timing level is not complete there or when `c_b`, `|P|_F` or `|G_rd|_F` is zero; with no
line left there is no fit. The sums run over gauges in their stored units. For sine and pulses, `P`
and `G_rd` are `H_t` times the drive spectrum and the response itself. Each point of each window,
and each line of each pulse, is then a line `b` of its own, with `H_t` at the nearest grid line (the
lower of two as near), and points outside the band are left out. A reader uses `applied_s` as stored
and does not fit again.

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

It is formed on complete lines only (Measured and Carried Directions). A level that measured every
direction gives plain **H1**, `H = A G_dd^-1`. This `H_l` is what is meant by a level's response
everywhere.

**Only H1 is formed.** H2 with several drives is unique only when there are exactly as many gauges as
drives; otherwise the answer depends on which gauges are chosen. Hv changes with the unit a gauge is
written in, and neither has a meaning in a direction carried from another level. The matrices are
stored, so an analysis may form another estimate where it holds, but it names that estimate and does
not call it the level's response.

**Multiple coherence** of gauge `i` with all the drives is `(G_rd G_dd^+ G_rd^H)_ii / G_rr,ii`,
limited to 0 to 1, and 0 where the autospectrum is not positive. It describes what this level played
and says nothing of a carried direction. A gauge with no stored autospectrum has no coherence, which
is not a coherence of 0.

**Pairwise ordinary coherence** of gauge `i` with drive `j` alone is
`|G_rd,ij|^2 / (G_rr,ii G_dd,jj)`, limited to 0 to 1, and 0 where either autospectrum is not
positive. With one drive it is the multiple coherence. With several it takes no account of the other
drives: where drives are correlated each one's holds part of what another did, and they do not add
up to the multiple coherence. A program that shows it calls it pairwise.

**Controlled quantities.** Under a response transformation, replace the control rows `H_c` by
`T_r H_c`, `G_rd,c` by `T_r G_rd,c` and `G_cc` by `T_r G_cc T_r^H`. Under a drive transformation
the response to the virtual drives is `H T_d`. The physical drives may then never have been driven in
every direction, so `H T_d` is also formed on a line that is not complete, from the sum above over the
directions whose source is not `-1`, when the level knows the whole of every column of `T_d` (scaled
to unit length). This is the only use of such a line.

**The noise floor** of a gauge is its autospectrum in `noise` or `noise_diagonal`.

**Exposure.** A gauge's response spectrum at a level is its autospectrum in `response` or
`response_diagonal`, and it lasted `time_at_level_s`.

### Reading on Another Grid

A test whose line spacing is the model's reads the model's lines as they are. For any other spacing
there are two readings: the average below, where the test's is a whole multiple `m` of the model's to 1
part in 10^9, and the reading [between lines](#between-lines) for a finer grid or one that is not a
multiple.

On a coarser grid, each new line at `f'` takes the model's lines within `m df_hz / 2` of `f'`, with
weight 1, or 1/2 for a line exactly at that distance (there are two of these when `m` is even).
Near an end of `validity.band` it takes only as many lines as there are in the band on both sides
alike, and at the end line itself the model's own line there, so a test on the model's own band is
covered to both ends. It is covered only when its frequency is in `validity.band` and all the lines
it takes are complete at the level. With
`p_j` and `v_j` the line's directions and powers, `p_max` the largest power and `a` the level's
`direction_floor`:

```
W  = sum over j of  max(p_j, a p_max) v_j v_j^H
H' = (weighted sum of H_l W) (weighted sum of W)^-1
```

At a level that measured every direction `W` is `G_dd` and `H_l W` is `A`, so this is the average of
the stored matrices. Where a direction was carried, its own cross spectrum holds only noise, so the
formed response takes its place, with the floor's power for a weight. For the coherence and the
autospectra, average `A`, `G_dd` and `G_rr` as stored with the same weights and use the formulas
above. The delay is taken out before averaging. The result is close to what a shorter frame would
measure and not equal to it, since the window's leakage differs.

#### Between Lines

A module that starts from a model may have lines that fall between the model's. Such a line, a share
`s` of the way from the model's line `l` to line `l + 1`, takes for each gauge and drive

```
H' = ((1 - s) |H_l| + s |H_l+1|)  x  the phase of ((1 - s) H_l + s H_l+1)
```

from the formed response, with the delay already taken out. The magnitude goes evenly from one line to
the next, so no peak and no dip appears that the model's own lines do not have, and nothing reads
louder than the louder of the two. The coherence is the lower of the two lines', and each direction's
source is the earlier level of the two. The line is covered only when both are in `validity.band` and
complete.

**The model is refused by name (`model_resolution`) when its lines are too far apart**: when any
resonance on the lines the test would use has fewer than 3 of the model's lines across its half-power
bandwidth, since the true peak may then stand between two lines and be missed. The resonances asked
about are those of the level's table (bandwidth `2 zeta f`) and every peak of the stored response of
each gauge to each drive, because a model stored from a test has no table. A peak more than 40 dB under
the highest of its gauge and drive is not asked about. A noisy response has narrow peaks that are not
resonances, and is refused by them too: use the test's spacing, or a multiple, for such a model. With
exactly 3 lines, the straight step between two of them reads up to about half a dB under the true peak.

## The Content Hash

`content_hash` is the SHA-256 of the header's canonical form with the member `content_hash` left
out. Nothing else is left out: identity, provenance and measured content are all covered, and so
is every member a reader does not know. Provenance is covered so that a simulated model cannot be
relabeled and keep its name; it follows that one identification converted twice has two names. The
block file is covered through `binary.sha256`, the SHA-256 of all the bytes of `model.bin`, magic and
padding included. The ledger is not part of the model and is not covered.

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

There is no space or line break anywhere. A decimal is read to the nearest float64, ties to even. A
JSON library that reads one any other way changes the last bit, and with it the hash, so a program
makes sure of its own. A number whose float64 is not finite, or is 2^53 or more in size, is refused
however it is spelled: the largest whole number allowed is 9007199254740991.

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

`schema/golden/canonical_json.json` holds this vector and more: the largest number allowed, the
smallest subnormal, control characters, and names that sort differently by UTF-16 units. It also
lists texts that must be refused.

## Reading a Model

A reader decodes `model.json` as strict UTF-8 and refuses a model, naming what failed, when any of
these does not hold:

- there is no byte order mark, no name appears twice in one object, and no string holds half of a
  surrogate pair. Neither Python's `json` nor Rust's `serde_json` reports a repeated name by itself,
  so each reader checks for one;
- objects and lists are nested at most 128 deep, the outermost counted as 1. A reader refuses a
  deeper text in the same way as any other it does not take, whatever its JSON library would do. The
  ledger has the same limit;
- `format` has a major version it knows, and both hashes are right;
- the members it knows fit its schema, whatever the minor version (Versions). At a minor version it
  knows, an unknown member is a mistake and is refused by name. A pattern holds for the whole string, a trailing line break included;
- a member whose type is integer is written with no decimal point and no exponent. `5.0` there is
  refused, though it hashes as `5` does and a JSON Schema accepts it. A channel or mode number above
  4294967295 is refused at any minor version, and so is a list where this page has an object, even one
  that holds the object's values in their order;
- `df_hz` is `sample_rate_hz / frame_length` to 1 part in 10^9, `lines` is `frame_length / 2 + 1`,
  and both bands are in order, with `validity.band` inside `grid.band`;
- channel numbers are distinct, no two rows have one place (Matching Rows), and every channel named is
  a row of the right role, the gauges a survey's reading names among them;
- `full_gauges` and `diagonal_gauges` are in row order with nothing in common, every control is in
  `full_gauges`, and `form` is `full` exactly when every gauge is;
- every list has the length this page gives it, `mode` is distinct within a table, and every level
  named exists and is random;
- `binary.bytes` is the file's length, the magic is right, every pointer fits the file and has the
  `dtype`, shape and length this page gives it, and no two arrays overlap unless their pointers are
  the same;
- at a minor version it knows, the arrays fill the file: there is no gap between them or after the
  last one, and every byte of padding is zero. A later minor version may have arrays the reader does
  not know, so there it does not check this;
- every value is finite, apart from the `NaN` of a limit's spectrum; autospectra are not negative,
  the imaginary part of a packed matrix's diagonal is exactly zero, and a mask holds only 0 and 1;
- on every line the directions are orthonormal to `1e-6`, every source is the level itself, an
  earlier random level or `-1`, every measured direction has a power above zero, and the level a
  direction is carried from knows the whole of it;
- the timing level's `applied_s` is 0, the first opening survey is the reference level, and
  `current_below` is not above `changed_above`;
- `validity.highest` holds the largest `reached` values of the random levels;
- a `climb` is in a model of minor version 1 or later, every `level` in it is a random level, every
  `worst.channel` is a gauge, `error_db` has one value per control, `shaped` holds only 0 and 1, and
  every `burst` its exposure names is there;
- an `f_error_hz` is in a model of minor version 1 or later, and is 0 or more;
- a `closing_state` needs `surveys.closing`: `unchanged` when `closing_reading` is `current` on
  `surveys.gates`, `not_back` or `different` when it is not or a resonance in it `moved`, and `not_judged` with either;
- a `typed_ceiling` was typed at least once, `ceiling_share` is not above the first `share`, and
  `highest_share` is not above every one of them (a thousandth or two is allowed for rounding).

`schema/golden/article_model_bad.json` lists models that break one rule each, as edits to the golden
models, and says how to apply them. Every reader must refuse every one of its `cases`. Its
`writer_cases` are models whose figures are not their matrices' (Levels): a reader reads them, and a
writer must refuse to write them.

### Test Modules That Read One

A test module that is wired to the model reads it through `hertzforge_article_model::adapt`, on its
own lines. The modes are those of [mimo-random.md](mimo-random.md) and [random.md](random.md),
"Starting From a Stored Model". Every module below can also store what it identified as a model.
They share one set of rules for the check and its holds, and one register of holds, so a hold raised in
one kind of test is met in the others on the same channels.

| Module | Modes | What the Model Replaces | What It Does Not |
|---|---|---|---|
| MIMO Random | Compare, Step, Start at Level | The identification: the response matrix, its coherence and its measured directions | The reference, the limits, the control loop and its corrections |
| Random | Compare, Step, Start at Level | The identification: each control's and limit channel's response to the drive | The pre-run checks, the limits, the control loop and its corrections |
| Mixed Mode | Compare, Step, Start at Level | The random part's identification, on the floor's lines | How the tones and narrowbands come in and are controlled: each tone's first drive is read from the response in force, as before |
| TWR | Compare, Step | The identification behind the first drive | The plays, the corrections, the gate and the level schedule |

In Random, Mixed Mode and TWR a model replaces an identification on the simulator only. On a hardware
station those three compare with a model and store one.

### Versions

A **minor** version only adds: optional members and arrays, none of which changes the meaning of
what was there. A reader that meets a higher minor version reads the model, ignores the members
it does not know, says that it did, and still checks the hash over all of it. Nothing that was
there may have changed, so it holds the members it does know to its own schema, as it does at a
version it knows: a required one that is missing, a null, a value out of range or outside its closed
list, and a value of the wrong kind are all refused. The ledger's reader does the same. Copying a model copies its files; a reader never writes back one it
knows only in part.

Anything else is a new **major** version: a member removed or made required, a changed meaning, a
new value in a closed list such as `signal.kind`. A reader refuses a major version it does not
know. The ledger follows the same rules under its own number, which is still 0.

Minor version 1 added `climb` and a resonance's `f_error_hz`.

### A Model Converted From a Saved Identification

A MIMO Random run saves its identification (`identification.bin` and `identification.json`,
format `hertzforge-mimo-identification/1`), and it converts to a model with one level. The saved
file holds no line spacing, band, units or channel names, so the converter also needs the setup
and channel table it was taken with, and refuses a setup whose hash is not the file's
`setup_hash`.

| Model | From |
|---|---|
| `identity.design.name` | The run's `article`; asked for when it is blank |
| `identity.setup.channels` | The setup's controls, then its limit channels, then its drives, with each row's content from the table. This is the order of the saved matrices. `quantity` is the row's channel type. A gauge with a node and no channel type is refused by its number |
| `identity.setup.station` | The run manifest's `station` |
| `provenance` | `source`, `measured` (the manifest's `start`) and `run` from the run manifest; `made_by` is `converted`; `converted_from` names the format, the binary file's hash and `setup_hash`; `software` is the converter's. Without the run folder, `source`, `measured` and the station must be given, and `run` is left out |
| `grid` | The setup's rate, frame length and band |
| `storage` | `full_gauges` is the controls and `diagonal_gauges` is empty. The form is `partial` when there are limit channels, since the file holds no autospectrum for them, and `full` otherwise. `timing_level` is 0 |
| `level_reference` | Each controlled quantity's rms over the band, from the setup's reference |
| `levels` | One, of kind `random_survey`, with no `asked_db`, `law`, `limit_mask` or `resonances` |
| `reached` | From the control matrix, by this page's formulas; the file's `level_db` is a different figure (Levels) and is not copied. A limit channel is `null` |
| `drive_rms_v` | From the diagonal of `g_dd` over the band. The file's `drive_vrms` is the whole signal's and is not copied |
| `matrices` | `response` from `g_cc`, `drive` from `g_dd`, `cross` from `g_rd` and `noise` from `noise`, on the lines of the band, with the imaginary part of each diagonal set to zero. A `noise` of zeros on every line was not measured and is left out. `directions` and `direction_source` are stored when some line's `G_dd` has an eigenvalue not above `D * 2^-52` times the largest, with that as the `direction_floor` |
| `random` | `frames` from the file; `overlap` and `window` from the setup, where `rectangular` is `boxcar`; `noise_frames` when known |
| `delay` | `aligned_s` is `lag_frames / sample_rate_hz` (the file's `lag_frames` are samples) and `applied_s` is 0. No `fitted_s` |
| `time_at_level_s` | The time the drives played during the identification, the level search included, with `time_basis` `measured`, when the run's record gives it. Otherwise `(1 + (frames - 1) (1 - overlap)) * frame_length / sample_rate_hz` with `time_basis` `from_frames`: a lower bound, since it leaves out the level search and the gaps between the segments the record was played in |
| `surveys` | `reference_level` 0 and `gates` of 0.05 and 0.10 with `basis` `floor`. No opening or closing survey and no readings |
| `validity` | The band and the one level's figures |

The file's `frf`, `coherence` and `condition` are not copied: a reader forms them. A unit serial,
declared items, limits and station limits are there only if the setup states them. Everything
absent is left out, by the rule under Conventions.

## The Check Ledger

A project lists a model by its `content_hash` and keeps the model's ledger with that listing.
The ledger is not in the model's folder, so a check never touches the model's own files. The control
service keeps it beside the folder, as `<folder>.ledger.json`, the folder being the real one when it
is reached by a link. It is one JSON object:

| Field | Type | Required | Content |
|---|---|---|---|
| `format` | string | yes | `hertzforge-model-ledger/1` |
| `format_minor` | integer | yes | `0`, or `1` from the first entry whose reading has `bands_not_judged` |
| `model` | hash | yes | The model's `content_hash` |
| `entries` | list | yes | One per check, oldest first. Empty before the first |

**The ledger is append-only.** A new entry goes at the end; an entry is never changed, removed or
reordered. `seq` counts from 1 with no gaps. A program that replaces a stored ledger first checks
that the stored entries are the first entries of the new one, and refuses otherwise. A program that
adds an entry gives the `content_hash` of the model that was checked, and the entry is refused when
that is not the ledger's `model`. It is refused too while the folder holds another model, or a header
that cannot be read. Two control services that check one model write one after the other: the one that
writes holds a lock on the empty file `<folder>.ledger.lock`, which stays there and says nothing. No
file of the model is ever locked, since on Windows a locked file cannot be read.

**The folder's mark.** A ledger that is lost would take an open hold with it. So a program that adds
an entry to the ledger beside a model's folder then writes `checked.json` into the folder: `format`
`hertzforge-model-checked/1`, `model` the content hash, and `entries` how many the ledger now has. A
mark that is another model's or cannot be read says that the model was used and that how often is not
known; a program that adds an entry leaves it as it is. A folder with no mark and no ledger was never
checked. The ledger cannot be used when it cannot be read, when it is of another model, when the
folder is marked and it is not there, when it has fewer entries than the mark, or when the mark is
one of the two that say the history is not known. A copy of the folder takes the mark along, so the
ledger is copied with it, under the copy's name. From then on each has a ledger of its own, and they
still have their open holds in common, by the register below. A series checks its own copy, so the
model it was prepared from is not entered. That model's page says that another copy was checked, how
often, how the last check read and in which folder, for each copy in the data folder.

A run that would use a model whose ledger cannot be used holds for a person. The person's
acknowledgment starts a new ledger, whose entry says that the earlier history could not be read, and
why. The old file is kept beside it as `<folder>.ledger.unusable-1.json`, or the next free number.

**The register of holds.** A ledger is known to one folder only, and a hold is about the article on its
setup. So the control service also keeps every open hold itself, under its data root, in `model_holds/`:
one file for each measurement, named by a digest of the run that measured it (`provenance.run.run_uid`)
and the SHA-256 of `model.bin`. Models with one `content_hash` have a file in common, and so has the same
identification stored with other words about the article. The file has each hold with its ledger entry,
the folder and the run it was raised on and the station's channels that run used, and each
acknowledgment with the name the person typed and their seat, the reason, the folder and the run. A hold of a Model Finder run has
no measurement yet, so it has a file by its run, on that run's channels. The register also has the folders that a run
was armed with and has not gone on from, so that a hold only the ledger could take is found later.

**The rule.** A hold follows the article on its setup, and the measurement it was raised for. The setup
is the station's channels the test uses: its controls, limit channels and drives. What the channel table
calls them is no part of it, and tests that share a channel are on one setup. The service cannot see
which article is on them, so the next article on those channels meets the hold too, until a person
acknowledges it. While a hold is open:

- A run in Step or Start at Level holds for a person after its check, from any folder of the
  measurement (one stored a second time, a copy made before the first check or after it, a folder that
  links to the files) and from any other model on the setup, measured before the hold or since.
- A run with a saved identification set, however old, holds for a person before anything is driven at level.
- A Model Finder run holds for a person before it drives anything, and a hold that a Model Finder run raised and
  nobody released is met by the runs above in the same way. A survey taken again after a run is not held for it.
- A MIMO Random run that identifies from scratch is not held for it, since it measures the article as it is. Its
  status says that the hold is open and why. It closes nothing. When it compares that identification with
  a model (Compare) and finds the change at one gauge, or at a channel whose row states the other
  polarity, it holds for that: it was measured through the same gauge.
- A person's acknowledgment closes every hold of the measurement and of the setup. It is taken only when
  the register has it, and it goes into the ledger of the model in use too when that can be written. The
  hold stays when the folder it was raised on is deleted.

What a hold does not follow:

- An article taken to other channels. The service cannot tell that it is the same one, unless the run
  uses the same measurement.
- A loaded identification set while no hold is open on the channels in front. A set says nothing of the
  article it was measured on, so it is judged by the setup it is loaded on and by nothing else.
- Another data root. A service with one of its own, on another computer for instance or in Simulate
  mode, which has its own under `simulate/`, knows only what the ledger beside the folder says.
- Somebody with access to the disk who edits both the ledger and the register. They are plain files, and
  the service cannot see that. The record of the run that raised the hold stays in that run's folder.

**When a file cannot be used.** When the ledger cannot be written, the register alone has the hold. When
the register cannot be written, the ledger alone has it. The service tries again every two seconds and once
more when it is shut down, and the hold is entered in the register at the next load of any stored model on
that setup, also after a restart. While the register cannot be
written, the service starts nothing from any stored model, since it could not keep a hold: it writes a file there
and reads it back before each start. A hold that
neither file could take is kept for as long as the service runs, and until it is written the service
arms no test that drives a channel of it. A hold goes into the register first and then into the ledger. A run
does not wait for a register that another service is using: the hold is written once that service is done, or
after two seconds in any case, and a stop or an abort meanwhile is answered without it. A start from a stored
model or a person's word that comes at that moment is refused as `model_hold_not_recorded`, to be asked again. The end of a
run says when only the ledger has its hold. An entry waits two seconds at most for a ledger that another
service is using, and is then kept as if the ledger could not be written. A register
that cannot be read holds the run for a person, as a ledger that cannot be used does. It is kept under
another name when the new one is started.

Each entry:

| Field | Type | Required | Content |
|---|---|---|---|
| `seq` | integer | yes | The entry's place, from 1 |
| `time` | time | yes | When the check was read |
| `kind` | string | yes | `opening_repeat` (the second opening survey against the first), `before_test`, `after_test` or `closing` |
| `source` | string | yes | `HARDWARE` or `SIM` |
| `run` | object | yes | The `run_uid` and `test` of the run the check belonged to |
| `checked` | object | yes | What was checked: `unit_serial`, absent when not known, and `setup_sha256` (below). Both are of the unit and setup in the check and not copied from the model |
| `declared_by` | string | no | Who declared the setup untouched |
| `setup` | string | yes | The setup against the model's: `same` (same unit, declared untouched), `remounted` (same unit, touched since, or a setup that is not the model's), `other_unit` or `partial` (a gauge moved, added or missing) |
| `drive_rms_v` | list | no | Each drive's rms as played, in the model's drive order |
| `drive_peak_v` | list | no | The largest value of each drive as played, in the same order |
| `gauge_peaks` | list | no | The largest value each gauge read: `channel` in the model, `unit` and `peak`. A gauge the model does not hold is left out |
| `overall_db` | number | no | The level reached, as `reached.overall_db` |
| `time_at_level_s` | number | no | Seconds the check drove the article, at the reference level's response spectrum. An `opening_repeat` or `closing` entry repeats a time the model already counts |
| `reading` | reading | when judged or compared | The Reading, above |
| `gates` | object | yes | The gates in force |
| `verdict` | string | yes | Below |
| `sorting` | list | yes | What the change looks like. Empty when nothing changed |
| `extent` | object | no | How far the change reaches, below |
| `worst_band_noise` | number | no | What noise alone would make the worst third-octave band read, on the scale of `worst_third_octave.value` |
| `action` | object | yes | What was done |

A gauge that is a `limit` in one of the model and the test and a `monitor` in the other leaves the setup
`same`, while one that is a `control` in only one of them makes it `remounted`, and in both cases a person's
word that nothing was moved since the model was measured is still needed for `same`.

`setup_sha256` is the SHA-256 of the canonical form (The Content Hash) of an object with two members,
`channels` and `station`, stated for the setup that was checked exactly as `identity.setup` states
them. Two entries with one value were made on one setup; the model's own is found the same way.

`setup` is `same` only when `unit_serial` is the model's. A gauge that is a `limit` in one and a
`monitor` in the other does not make it another setup, since nobody touched it: a Model Finder run's limit
gauge is a monitor in most tests' channel tables. A gauge that is a `control` in only one of them does. The checks a run makes on its own model
(`opening_repeat`, `closing`) are `same` even when neither has a serial number.

| `verdict` | Meaning |
|---|---|
| `current` | The whole and every gauge by itself read below the lower gate, every gauge was judged, and no resonance moved |
| `drifted` | The worse of the whole and the worst gauge is between the gates, or it is below them and a gauge could not be judged, or it is below them and a resonance `moved` by at least 4 times the root sum square of the model's `f_error_hz` for it, counted twice, once for the model and once for the check. Without an `f_error_hz`, `moved` alone decides |
| `changed` | The worse of the two is above the upper gate, or a resonance appeared or went |
| `not_judged_setup` | A fault of the setup or the input and not of the article: a gauge is missing, saturated or lost its coherence, or a gain on the drives explains the whole change |
| `not_judged_burst` | The check's signal was cut short or was stopped before it was read, coherence is low on every gauge, or bands that noise alone could make were set aside where a change could hide in them (The reading, above) and the check does not read `changed` |
| `compared_only` | The reading was taken and not judged, because the setup is not `same` |

The first three are given only when `setup` is `same`, and `compared_only` only when it is not. A
`partial` setup is compared on the rows that match.

Each item of `sorting` has a `pattern` and, where they apply, `gauges` (`channel` in the model, with
`node` and `direction`), `modes`, `gain_change_db`, `delay_change_s` and `note`. A gain that came
with a reversal of sign has its size in `gain_change_db` and says so in `note`:

| `pattern` | Reads as |
|---|---|
| `resonance_moved` | The article or its fixture |
| `resonance_appeared`, `resonance_gone` | The article or its fixture. The verdict is `changed` |
| `damping_changed` | The article or its fixture: a resonance kept its frequency, and its damping and peak changed. `gain_change_db` is the peak's change |
| `common_gain` | The input: one gain on every gauge, or on one drive, and no frequency moved |
| `one_gauge` | That sensor, its cable or its mounting. The verdict is never `current` |
| `low_frequency_disagreement` | A sensor or the mounting: gauges disagree below the first resonance |
| `delay_changed` | Timing: the front end or its configuration. Only for a delay the two measurements can tell from none, below |
| `gauge_missing`, `gauge_saturated`, `coherence_lost` | A setup fault |
| `unsorted` | A change that fits none of these. `gauges` are the ones that changed, when the whole does not show it |
| `gauge_not_judged` | That gauge: it was judged on fewer than half of the lines, and the verdict is never `current` |
| `over_prediction` | That gauge or its setup: it read far over what the model predicts, so the check's signal was ended early. There is no reading, the verdict is `not_judged_setup`, `gain_change_db` is how far over it read and `note` has the figures |
| `limit_reached` | A response reached a limit or the abort line of the test during the burst, or a protection ended the run there. The burst was ended at once |

Two runs line a drive and its response up to a whole sample each, so an article nobody touched can
read one sample earlier or later than its model. `delay_changed` is therefore given only when the
fitted delay is more than one sample of the slower of the two measurements by four standard errors
of the fit, one delay explains the lines (a strength of 0.8 or more), and it turns the phase of the
highest line by 0.25 rad or more. The standard error is that of a straight line through the lines'
phases. A smaller delay is taken out of the comparison all the same and is still in `delay`; it is
not a finding.

Six findings are for a person to look at whatever `setup` and `verdict` are, `compared_only` among
them, and each can be read from the entry: the larger of `worst_third_octave.value` and
`worst_gauge.value` is above `changed_above`, a resonance appeared or went, `sorting` has a
`common_gain`, a `one_gauge`, an `over_prediction` or a `limit_reached`. A reading that would be
`changed` on the model's own setup always has one of the first two.

`extent` has a `kind`, the narrowest of these that holds all of the change:

| `extent.kind` | The change is |
|---|---|
| `nowhere` | Under the lower gate, or no more than noise, for every gauge, drive and band |
| `one_gauge` | At one gauge, `gauge`: `channel` with `node` and `direction` |
| `one_drive` | From one drive, `drive`: its channel |
| `one_band` | In one to three neighboring third-octave bands: `first_center_hz` and `last_center_hz`, their nominal centers |
| `everywhere` | Wider than any of these |

`action` has a `kind` and, where they apply, `child_model` (the hash of the model stored as a
result), `person` and `note`:

| `action.kind` | What was done |
|---|---|
| `recorded` | Nothing beyond this entry |
| `model_used` | The test used the model |
| `ladder_run` | The test ran its own level ladder |
| `burst_refresh` | The burst was kept beside the model as its refresh, `child_model` ("Refreshes") |
| `burst_repeated` | The check was run again; the repeat has its own entry |
| `stopped_for_person` | The run stopped for a person |
| `accepted_by_person` | A person let the run go on: `person` and `note`, the reason, are required |

A `stopped_for_person` entry says in `note` why the run stopped. The entry is written once its action
is known: `accepted_by_person` is written when the run takes up the model, not when the person
answers. A run that does not take it up writes none. So a person's answer after a check that was ended
early, or after a comparison, is in the service's register alone, which closes the hold.

**An open hold** is a `stopped_for_person` entry with one of those five findings, and no later
`accepted_by_person` entry. No other entry closes it, whatever it reads: near a gate one check reads
over it and the next under it. It counts on any unit, because a serial number is only what somebody
stated. The next test that would use the model holds for a person too.

**An open hold** is a `stopped_for_person` entry with one of those four findings or `over_prediction`, or of a
check after a test that could be compared, or with a `child_model` (the refresh it changed from), and no later
`accepted_by_person` entry. No other entry closes it, whatever it reads: near a gate one check reads
over it and the next under it. It counts on any unit, because a serial number is only what somebody
stated. The next test that would use the model holds for a person too.

**The model's last verdict** is that of the last entry whose `setup` is `same`. Any other entry is
about another unit or another mounting and says nothing of the model's own. With no such entry the
model has not been checked and has no verdict, which a reader does not take for `current`.

### Refreshes

A check after a test may read a small difference, called a drift. It does not say whether the difference
lasts or the article is still recovering from the test. The burst is then kept as a
**refresh**: a model of its own in the folder `<model>-after-<run_uid>`, with `made_by` `refreshed`
and the hash of the model that was measured in `parent_model`, never that of another refresh. The
`burst_refresh` entry in the ledger of the measured model names it. The measured model and its levels
are not written again, and there is one ledger, the measured model's.

A test loads the measured model. It starts from the newest refresh that covers the test and reads
each check twice, with the same gates:

1. **Against the measurement.** This is the entry's `reading` and `verdict`. When it is Changed, or
   would be on the model's own setup, or raises an alarm, or could not be judged, it is the reading
   the run goes by.
2. **Against the newest refresh.** Otherwise the run goes by this one: it says what is new. A drift
   from it makes the next refresh, and a change from it stops for a person. The entry's `note` gives
   both words.

So a walk of small steps, each of them a drift from the refresh before it, reads Changed when the
departure from the measurement passes `changed_above`, and waits for a person. A refresh loaded by
itself is refused: the measurement would be out of sight. What a person stores as a model from a
test's own identification is a new measurement and starts again.

`hertzforge_article_model::refresh` finds a model's refreshes from its ledger, and
`hold::Reading::by_both` is the rule above.

## Reading the Page

Import a model's `model.json` into a project and its ledger comes with it, when it is beside the
folder as `<folder>.ledger.json`. Pick the model in the project tree and its page opens.

![An article model's page: its identity, its response at two levels and its resonances](screenshots/article-model-light.png)

On a screen narrower than 1300 pixels the project pane and the actions start folded, to give the page
their room. Each is a strip with its name at the left: click it to open the pane, and the arrow at the
pane's top folds it again. What you folded or left open elsewhere stays as it was.

From the top:

- **The hash and the verdict.** The verdict is the ledger's last one on the model's own unit and
  setup, told by its word and its shape: a tick for Current, a triangle for Drifted, a cross for
  Changed. A check made of another unit reads Compared Only and never becomes the model's verdict.
  Copy Hash copies the whole content hash.
- **What This Model Is Of** gives the design, the unit, the setup, and how and when it was made.
  `SIM` beside the name means it was measured on the simulator. In a project a model is named for its
  article, such as "Bracket Model".
- **How the Climb Went** says whether every level was measured, and names each hold a person released:
  at which level, why the run held, who let it go on and the reason. After an abrupt step the model is
  not to be relied on near or above that level until you know what changed. Under it is how the closing
  survey read when the model was stored, and then each survey a person took with Survey Again since, with
  when and by whom. A level's line gives what it was asked for, from the run's ceiling and from the highest
  test, and what it reached. A resonance that moved and whose own peak was not found at that level is
  said to be so: the movement was read from the response around it. The model itself does not change with
  those: they come from the log of its run. After
  another survey, press Show the Model on the run's page to bring it here. When a stop broke off a burst or
  a survey, **Not Finished, Left Out** names it, who stopped it and how long it was driven: the model has no reading of it, and Time
  Driven counts it as left out.
- **Response at Every Level** names each level by the response it reached against the highest test. The
  run's own screen names it by what was asked, from its ceiling. The panel draws one gauge's response to one drive with every random level over
  the others. Each level has its own line style and its name in the legend, and its button takes it
  off or puts it back. Where the curves lie on each other the article is linear between those
  levels. Where a peak moves or widens with level it is not. Under the plots are the levels with
  lines on which a drive direction was carried from another level, and those with lines that have no
  response.
- **Resonances Against Level** plots how far each resonance's frequency has moved from the quietest
  level it was found at, or its damping as read at each level, and lists each step of frequency from
  one level to the next. Damping is read no finer than the frequency, so a difference of fewer percentage
  points than the Smallest Change Told is not told, and none is stated as a change. **Smallest
  Change Told** is what the two readings can tell apart. A smaller step is listed as none told: it can
  be the reading and not the article. A model whose maker gave no errors says Not stated there. A
  resonance that was not found at a level has no value there and is listed as not found, and a line under
  the table says which, where, and what that can mean. A model
  stored from a test may have no resonance table, and the page says so.
- **Checks** is the ledger, oldest first: when each check was made and of what, its verdict, what it
  found, and what was done about it.
- **Where It Was Used** lists the tests that ran from the model.
- **Time Driven** is what the measurement cost the article, level by level. A time worked out from
  the averaged record alone is a lower bound and is marked "at least".
- **Directions Measured** says which drive directions each level measured and which it carries.

A model whose hashes do not match is refused. The page gives the reason and nothing else, because
nothing the file says can be trusted. A model is never edited. To correct one, measure again.

**Report**, at the top of the page, makes a report of the model from the **Article model** template: the
identity, how the climb went, the response at every level, the resonances and the checks. It is saved or
printed like any other report. In any other report, Insert offers **Article Model** once the project holds one. It adds the identity, the
response at every level for the gauge and the drive picked in the block's pane, the resonances
against level and the checks.

## Worked Example

The header of `schema/golden/article_model/`, written by `schema/make_golden_article_model.py`:
two drives, three gauges and two levels of an invented structure on the simulator. Level 0 drives
both directions. Level 1 drives one, 40 dB over the other, so its `direction_source` is 1 for the
first direction and 0 for the second on every line. Both levels point at one `noise` array. The
gauge at the first shaker's point has the shaker's node and direction, and the two do not match.

```json
{
  "format": "hertzforge-article-model/1",
  "format_minor": 0,
  "content_hash": "sha256:23ce887b9b9d02b2bcd783163cefd2fb1e66f38cafc8e7cf6612ec437e76cb41",
  "binary": {
    "file": "model.bin",
    "bytes": 13256,
    "sha256": "sha256:57ee0c89f1a63934b5da73ff806ad3754e9a43e840c488910e3656560616f45c"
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
          "node": 201,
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
        "gauges": [1.03664, 0.548743, 0.62687],
        "overall_db": -5.70802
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
          "peak_response": [0.0398546, 0.0112482, 0.0147189]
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
      "method": "example/1",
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
      "resonances_appeared": [],
      "resonances_gone": [],
      "significant_line_fraction": 0.05
    },
    "gates": {"current_below": 0.063, "changed_above": 0.147, "basis": "repeat"},
    "closing": {"started": {"unix": 1798000040}, "time_at_level_s": 4.125},
    "closing_reading": {
      "method": "example/1",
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
      "resonances_appeared": [],
      "resonances_gone": [],
      "significant_line_fraction": 0.05
    }
  },
  "validity": {
    "band": [3, 23],
    "highest": {"overall_db": -5.70802, "gauges": [1.03664, 0.548743, 0.62687]}
  }
}
```
