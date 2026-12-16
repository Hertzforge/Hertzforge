# Sensor Calibration Records and Sensor Specification Files

An accelerometer is calibrated by comparison: it is mounted with a reference accelerometer on one
shaker, both are read at once, and its sensitivity is the reference's times the ratio of the two
channels' voltages:

`S_dut = S_ref(f) × |V_dut| / |V_ref|`

Its phase relative to the motion is the ratio's phase plus the reference's own, where the reference
states one. This is the comparison method of ISO 16063-21.

Each comparison leaves one record. A record is written once and never edited. The
`hertzforge-calibration` crate reads and writes records, and `schema/sensor-calibration.schema.json`
defines them. The golden record `schema/golden/sensor_calibration_record.json` is a complete example.

## Units

Sensitivities are in mV/g, with g the standard acceleration of gravity, 9.80665 m/s². A sensitivity
stated in mV/(m/s²) is multiplied by 9.80665. Uncertainties and tolerances of a sensitivity are in
percent of it.

## The Reference

Any accelerometer can be the reference; the arithmetic is the same for all of them. Its class names
the result and changes nothing else:

| `reference_class` | What it is | The record's `kind` |
|---|---|---|
| `reference_standard` | A comparison standard with an accredited calibration across the band | `calibration` |
| `calibrated_gauge` | An ordinary accelerometer with a current calibration card | `check` |
| `working` | A gauge whose sensitivity was set by an earlier comparison; `source_record` names that record | `check` |

The kind is never set on its own. A record whose kind disagrees with its reference's class is
refused.

- **Sensitivity.** One value, at the frequency it was calibrated at, applies across the band. A table
  of frequency, sensitivity and, optionally, phase is read between its points by linear
  interpolation on a logarithmic frequency axis. A frequency outside the table is refused, never
  extrapolated.
- **Uncertainty.** One figure for the table, or one per point, in percent with its distribution: a
  tolerance with no confidence level is a rectangular half-width, and an expanded uncertainty is
  given with its k. Between two points the larger of their figures applies.
- **Dates.** A reference whose calibration date or due date was not entered, or that was past its
  due date on the record's date, is reported as not traceable, with the reason.

## What a Record Holds

| Member | What it is |
|---|---|
| `kind`, `procedure`, `date`, `written_at`, `operator`, `ambient_c` | What the record is, the procedure and software that made it, and when |
| `sensor` | Make, model, serial, `iepe` or `voltage`, the specification file it was judged against, and its TEDS content as read |
| `mounting` | `stacked_on_reference`, `stacked_on_block` or `side_by_side`; the torque; the stud or adapter; the stack's relative motion |
| `reference` | The reference, as above |
| `station_record`, `channel_swap` | What held the two channels' mismatch: the station calibration in force (its record id and SHA-256), the channel swap, or both. A record with neither is refused |
| `shaker` | The shaker and amplifier, as entered |
| `results` | The sensitivity at the reference frequency; each other frequency's sensitivity, phase, deviation in percent and dB, coherence and distortion; linearity |
| `acceptance` | The sensitivity in use before, the sensitivity accepted, who accepted it and when, and the date it is due again (`due_on`: the record's date plus the procedure's `interval_days`, 365 unless set; absent in records written before it) |
| `statements` | What the certificate prints about traceability and accreditation |

Each point keeps its error, the tolerance it was judged against, every term of its budget with its
distribution, the expanded uncertainty, the test uncertainty ratio and the result.

## The Channel Swap

The ratio also carries the two channels' gain and phase mismatch. The swap measures it once with the
test sensor on channel A and the reference on B, then again with the cables swapped. The mismatch
enters the two ratios inversely:
- the geometric mean of the two magnitudes, `√(|r1|·|r2|)`, and the mean of the two phases are free
  of it;
- half the difference of the two is the mismatch itself, which the record keeps.

A phase mismatch is taken to lie within ±90°.

## Uncertainty and Results

Each point's budget, in percent:

| Term | From | Distribution |
|---|---|---|
| Reference sensitivity | Its certificate or card | As stated |
| Reference frequency response | Away from the one frequency of a single-value reference: its specification file's response limit there, else a figure the operator entered. With neither, the point is refused | Rectangular |
| Ratio noise | The spread of repeated blocks | Standard deviation of the mean |
| Channel match | The station record's gain match; when the channels were swapped, the swap's residual instead | Rectangular |
| Repeatability | The sensitivities at each remount, where the sensor was remounted | Standard deviation |
| Transverse | The shaker's side motion times the larger of the two gauges' transverse sensitivities | Rectangular |
| Mounting relative motion | Entered for the stack. Zero only for a sensor on the reference's top face, with a statement | Rectangular |
| Resolution | Half the step of the ratio's last digit | Rectangular |

The terms combine root-sum-square and are expanded at k = 2. The decision rule is the station
records' (`docs/calibration-record.md`):
- the sensitivity at the reference frequency is judged against the model's tolerance on its nominal;
- each other frequency's deviation is judged against the model's response limit there.

A deviation carries its point's whole budget. The terms it shares with the reference-frequency point
are not taken out.

A gauge with only a card gives a larger uncertainty, not a refusal. For example, a card of ±2 % at
100 Hz judges a ±10 % sensor at 100 Hz outright, at a TUR just over 4. Away from 100 Hz the gauge's
own ±5 % flatness enters the budget, and the result there is conditional.

## Sensor Specification Files

A sensor specification file states one accelerometer model's published figures. The calibration
code knows no model; it reads these files.

```json
{"format": "hertzforge-sensor-spec/1", "model": "Example 100 mV/g IEPE",
 "source": "the maker's published specification sheet",
 "nominal_mv_per_g": 100, "sensitivity_tolerance_pct": 10,
 "f_lo_hz": 0.5, "f_hi_hz": 10000,
 "response": [{"f_lo_hz": 1, "f_hi_hz": 4000, "pct": 5},
              {"f_lo_hz": 0.5, "f_hi_hz": 10000, "db": 3}],
 "transverse_max_pct": 5, "range_g": 50}
```

- **Response limits** are written as makers publish them, nested: a tight limit over a narrow band
  and looser ones over wider bands. At a frequency the tightest band that holds it applies; a band
  holds both its edges.
- **A limit in dB** is the ratio it states, so ±3 dB is +41.3 % and −29.2 %.
- **Each band** lies inside the model's band and gives `pct` or `db`, not both.

Two example files for generic gauges, 100 mV/g and 10 mV/g, ship with the crate
(`specs/sensors/`). They are typical figures, not any maker's model. A sensor's own file is made
from its specification sheet.

## The Procedure

The procedure (`hertzforge-calibration`, `sensor::procedure`) is a plan of steps and a session that
walks it, beside the station calibration's (`docs/calibration-record.md`). It reads the station
through one small interface: hold a sine of a set amplitude on the reference's input, then give the
complex amplitude of each input at that frequency over a number of blocks. So it runs the same on a
station and on the simulator's calibration stack in tests.

| Mode | What it does | Review |
|---|---|---|
| `sensor_check` | One point, at 159.2 Hz or 100 Hz and 1 g by default. The sensitivity is compared with the channel table's, else with the model's nominal | None: a check writes no new sensitivity |
| `comparison` | The reference point, then the third-octave preferred frequencies across a band (10 Hz to 2 kHz by default) at one level | A person accepts the sensitivity or does not |
| `linearity` | The reference point, then the sensitivity at several levels at the reference frequency | The same |

The plan is made from the test sensor (its identity, its specification file if any, and its channel
table sensitivity), the reference, the mounting, the two inputs, the station calibration in force if
any, and the settings. It refuses to run when:
- no station calibration is in force and the channel swap is not used;
- a frequency lies outside what the reference states, or the reference has one value and nothing
  states its response there;
- the shaker's side motion, or a gauge's transverse sensitivity with no specification file, is not
  entered;
- a point would be averaged over fewer than two blocks.

The steps, in order:

1. **The acknowledgment**: a person confirms, word for word, "The reference and the test sensor are
   mounted and torqued.", "The shaker and its amplifier are ready." and "The drive level is limited
   for this shaker and both sensors." The agent seat cannot give it. Nothing is driven before it. A
   stop, an abort or a failed point zeroes the drive and asks for it again; the points already
   measured stand.
2. **The connection**: the reference on one input and the test sensor on the other.
3. **The points**, each at its level on the reference, averaged over the blocks set (4 by default).
4. **The channel swap**, where used: the operator exchanges the two cables at the chassis, and the
   swap points are measured again. A comparison swaps at the reference point and at the lowest and
   highest response points; the other modes at the reference point only.
5. **Remounts**, where asked: the operator remounts the test sensor and the reference point is
   measured again in each mount.
6. **The review** (comparison and linearity): a person accepts the sensitivity found or does not.
   The agent seat cannot.

At a swap point the two connections' ratios are combined, which cancels the mismatch. At any other
point the ratio is divided by the mismatch the swap observed, read linearly in frequency between swap
points and held at the nearest one beyond them. The swap's residual is the spread of the gain
mismatch across the swap points, as a standard uncertainty. With one swap point there is no spread to
take, so the operator enters the residual, and the plan refuses without it.

The sensitivity reported is the first mount's. The sensitivities found in each mount give every
point's repeatability term.

The session also gives the run's data the record does not hold (`run_data`): the timeline (the
acknowledgment, the connection, the swap, each remount, any interruption and the review, each with
the plan step it happened at), every point's level, drive and per-block tones, and the mismatch seen
at each swap point. The record holds the mismatch at the reference frequency only. The procedure
writes no files; the control service writes this data to the run's folder.

## In the Control Service

The control service runs the procedure on the station (`calibrate.sensor.*`, schema/PROTOCOL.md,
"Sensor Calibration"), beside the station calibration and under the same run exclusion and seat
rules. The acknowledgment and the review are a person's alone; a confirmation of a connection, the
swap or a remount is run level, as the station calibration's is, since it drives nothing and the
drive is at zero while it waits. Nothing is driven but on `calibrate.sensor.run`, and the station
is put at zero and closed when the measuring stops.

Each point holds its level on the reference input with a closed loop on the sine's amplitude: the
same level servo as Sine's, stepping straight to the drive the last reading calls for, at most 8
corrections. Each reading is the tone over whole cycles of the station's own sine, block by block,
of at least half a second each, after 2 s of settling. The drive is clamped to the smallest of the
plan's drive limit, the output's range and 10 V. A level the loop cannot reach under the clamp, a
reference input that shows no tone, or a level not held within the corrections is refused with
the station's emergency stop, and the procedure asks the acknowledgment again. The inputs are read
in volts: the station is run raw, as for its own calibration.

On the simulator the run uses the simulated calibration stack, and a confirmed swap exchanges the
stack's two channels. The record goes to `calibration/sensors/` in the data folder, on the
simulator to `calibration/sensors/simulated/`, written once. The run's data goes to its run folder
(docs/run-folder.md, "What a Sensor Calibration Run Saves").

## The Sensor Library

An accepted sensitivity is also written to the station's sensor library: one file per sensor,
`sensors/<serial>.json` in the data folder (the simulator's under `sensors/simulated/`), in the
form `schema/sensor-library.schema.json` gives (golden: `schema/golden/sensor_library_entry.json`).
An entry holds the sensor's make, model, serial and interface, the sensitivity in use in mV/g
with the record it came from (its id and SHA-256), the calibration and due dates, who accepted
it, and every value it replaced, the oldest first. Each acceptance is the next version: the
version is written first to its own file under `sensors/versions/<serial>/v<N>.json`, never
replacing one, then the entry is replaced whole through a temporary file. A record already taken
is refused, and so is a file that holds another serial. `calibrate.sensor.library` lists the
entries, and any file in the folder that is not one.

When the review asks for it (`apply_to_table`), every row of the loaded channel table whose
`serial_number` is the sensor's takes the accepted sensitivity in its unit (`g`, `m/s**2`,
`mm/s**2` or `in/s**2`, from standard gravity) and the due date as its `expiration`. The edit is
checked, kept and announced as a person's edit of the table is, and becomes the table's next
revision. It is refused, before anything is accepted, while a run is armed or running, when no row
is bound to the serial, and when a bound row's unit is not an acceleration. An agent cannot
accept, so it cannot apply.

## TEDS

When the sensor's make, model or serial is left blank, the service reads the test sensor's IEEE
1451.4 basic TEDS (manufacturer id, model number, version letter and number, serial number) where
the station can, and fills the blank entries from it; a TEDS that differs from what was entered is
noted in the run's log, and the record keeps what was entered. The NI station reads it through
DAQmx; the simulated stack carries one when it is given one. Nothing is written to a TEDS.

## The Certificate and the Report

`hertzforge certificate <record.json> -o <file>` draws a sensor record as it draws a station
record (`docs/calibration-record.md`), telling the two apart by their format; the code is
`hertzforge.core.sensor_record`. A check is titled Accelerometer Check Record and a calibration
Accelerometer Calibration Certificate. The first page is the summary: the kind in words with the
reference's class, the sensor and the reference, the sensitivity at the reference frequency with
its expanded uncertainty, its error from the nominal and TUR, the result there, the sensitivity
accepted (or that none was), the next due date, the record's identity and conditions, and the
record's statements. The next due date is the acceptance's `due_on`; a record without one (written
before it, or with no sensitivity accepted) is said to state none. Then: a figure of
each point's deviation in percent with its expanded uncertainty and the tolerance band, and of
the phase, against frequency on a logarithmic axis; the table of points (frequency, level,
sensitivity, deviation in percent and dB, phase, tolerance, U, TUR and result); linearity; the
reference with its sensitivity table; the sensor and its TEDS as read; the channel match (the
station record in force, the swap, or both); the mounting and the shaker; the budget at the
reference point; and the method. Each result is printed in words with its own shape (✓ Pass,
◐ Pass in the guard band, ◑ Fail in the guard band, ✗ Fail, • Indication), on the figure and in
the table, never by colour alone. The record passes when every point's result is a pass, a pass
in the guard band or an indication.

The reader refuses, by name, a record of another form, one missing a member, a kind that does not
follow the reference's class, a working gauge with no source record (or another gauge with one),
neither the station record nor the swap, a point without its sensitivity, deviation,
uncertainty or result, and a due date not written YYYY-MM-DD or not after the record's date.

In a report with the `calibration_in_date` feature on, the paragraph under the channel table
gains a line for each channel whose serial number has a sensor record: the record, its kind, its
date, whether it passed, the sensitivity accepted, and its due date with whether the sensor is
in date for the test's dates, judged as the expiration check judges the Expiration (in date
through the due date; expired so many days before the test; lapses during the test; not judged
when no test date is entered). A record without a due date says it states none. Records are
read from `calibration/sensors/` in the data folder, from `calibration/sensors/simulated/`
(labelled as on the simulator), and from the paths the project's run records cite (`run.json`
`sensor_record`). A serial's newest record not made on the simulator is named first. The line
stands beside the expiration check, which still judges each channel by its Expiration.
