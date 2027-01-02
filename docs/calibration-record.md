# Calibration Records and Specification Files

A station is calibrated against a reference meter. The drive outputs are measured first, by the
meter alone. The inputs are then fed by a drive output while the meter reads the same node, so each
input is compared with the meter and the drive's own error drops out.

Each calibration or verification leaves one record. A record is written once and never edited. A
later calibration is a new record, so a station's history is the set of its records. The
`hertzforge-calibration` crate reads and writes records, and `schema/calibration.schema.json`
defines them. The golden record `schema/golden/calibration_record.json` is a complete example.

## Where Records Live

Records live in `calibration/` in the control service's data folder, one `<record_id>.json` per
record.
- A record id is letters, digits, `-`, `_` and `.`. It does not start with a dot, and it is not a
  name Windows reserves.
- A file whose name is not its record's id is not used.
- A file that is not a valid record is not used either, and the reason is reported.
- Writing a record whose file already exists is refused.
- Each record is identified by the SHA-256 of its file's bytes.

## What a Record Holds

| Member | What it is |
|---|---|
| `kind` | `calibration`: as found, corrections where accepted, and as left; it sets the station's corrections and due date. `verification`: as found only; it changes nothing on the station |
| `date`, `written_at` | The day the points were measured, and the time the record was written |
| `station` | The backend and each device as the backend reported it: its name, model (`product`) and serial |
| `references` | Each reference instrument: its identity, model, serial, its own calibration date and due date, and certificate |
| `acknowledgment` | Who confirmed, before anything was driven, the statements the procedure asked for, word for word |
| `decision_rule` | The coverage factor and the test uncertainty ratio below which results are guard-banded |
| `points` | Each point: channel, quantity, range, coupling, frequency, nominal value, tolerance, and the measurement as found and, where corrected, as left |
| `corrections` | The gain and offset set on each channel, on one range and coupling |
| `interval_days`, `due_on` | The interval, and the day the station is next due (a calibration only) |
| `statements` | What the certificate prints about traceability and accreditation |

Each measurement keeps:
- what the reference read and what the station read or commanded;
- the error;
- every term of its uncertainty budget, as stated and with its distribution;
- the expanded uncertainty;
- the test uncertainty ratio;
- the result.

The budget is kept whole so a reader can redo it.

## Uncertainty and Results

- **Distributions.** A maker's ± accuracy figure that states no confidence level is read as the
  half-width of a rectangular distribution, so its standard uncertainty is a/√3. A figure stated at
  a coverage factor k is divided by k. A spread of repeated readings is the standard deviation of
  their mean.
- **Combining.** The terms combine root-sum-square and are expanded at the record's coverage factor
  (2, about 95 %).
- **Test uncertainty ratio (TUR).** The tolerance half-width over the expanded uncertainty U.
- **At or above the rule's threshold (4:1).** A point passes when its error is inside the tolerance
  and fails when it is outside.
- **Below the threshold.** The acceptance limits are pulled in by U:

  | Error | Result |
  |---|---|
  | More than U inside both limits | Pass |
  | More than U outside a limit | Fail |
  | Inside the tolerance, within U of a limit | Conditional pass |
  | Outside the tolerance, within U of a limit | Conditional fail |

- **No tolerance.** A point with no tolerance is reported as an indication and never as a pass.

A 6½-digit meter is a strong reference for a station at DC and a weak one for an absolute AC level:
- Against a 24-bit input's 1-year DC limit, its DC accuracy gives a TUR near 30.
- Against the same input's gain at 1 kHz, its AC accuracy gives less than 1.

Gain and offset are therefore set at DC. AC level, flatness, channel matching and frequency are
verified and reported under the decision rule.

## Corrections

A channel is modeled as `actual = gain × nominal + offset`, in volts:
- **For an output:** `nominal` is the voltage commanded and `actual` what the reference reads.
- **For an input:** `nominal` is the true voltage at the input and `actual` what the input reports.

The correction is the model's inverse for both. An output is commanded `(wanted − offset) / gain`,
and an input's reading is reported as `(read − offset) / gain`.

Corrections work on volts, before the conversion to engineering units, so they never depend on a
sensor's sensitivity.

A fit needs points at two or more levels. A fit whose gain is more than 2 % from 1, or whose offset
is more than 50 mV, is refused. A channel that far out is broken or miswired, and a correction would
hide the fault.

## Status

A record applies only to the devices it was made on.
- **Matching.** It matches when the station has the same devices, each found by model and serial
  number. A device with no serial is found by model and the backend's name for it, and the match is
  reported as by name.
- **Which record applies.** The newest matching calibration applies. Verifications never do.
- **In date.** A station is in date through its due date: a station due on the 24th is in date on
  the 24th and expired on the 25th.

| Status | When |
|---|---|
| Current | A matching calibration, in date, every point in tolerance |
| Due soon | As current, within the station's window of the due date (30 days unless set) |
| Expired | The matching calibration's due date has passed |
| Out of tolerance | The matching calibration left a point out of tolerance |
| Not calibrated | No calibration record |
| Does not match | Calibration records exist, none for the devices bound now |
| Simulated | The station is the simulator |

A record whose reference instrument has no calibration date entered, or was past its own due date
on the record's date, is reported as not traceable, with the reason.

## How a Station Uses Its Records

The control service reads the records in its data folder each time it builds a hardware station,
for the devices that station is bound to.

**The policy.** It is `calibration_policy.json` in the data folder. Every member is optional:

| Member | Default | What it does |
|---|---|---|
| `enforce` | `warn` | `off`: the status is recorded. `warn`: it is recorded and shown. `refuse`: a hardware station that is not current or due soon is refused with `calibration_refused`, before anything is driven |
| `due_soon_days` | 30 | How long before the due date the status reads "due soon" |
| `apply_corrections` | `true` | Whether the applying record's corrections are applied |

A policy file that cannot be read is not taken as the defaults. The station is refused and the file
named, so a station set to refuse never quietly stops refusing.

**Corrections.** While a record applies, the station's backend is wrapped in its corrections:
- An output commanded `v` is written as `(v − offset) / gain`.
- A commanded zero is written as zero, so a stopped or idle output is never driven by its
  correction.
- Each input's reading is corrected in volts through its row's sensitivity.
- A correction keeps the sample rate it was measured at (`rate_hz`). Where the device's gain is not
  the same at every rate, its specification file states the change (`gain_per_hz`), the correction
  keeps that too, and the run is corrected by the gain at its own rate.
- Overload marks come from what the converter saw, so a correction cannot hide an overload.
- A record that sets a correction beyond the bounds above is not applied, and the station is
  refused.
- The wrapper is the same for every backend; no backend carries calibration code.

**The run.** Every run on a hardware station records its `station.calibration` in `run.json`:
- the status;
- the `record_id` and the `sha256` of the record it ran under;
- the due date and the words the station showed;
- the policy's `enforce`;
- whether `corrections_applied`;
- the `corrections` set on the station's channels;
- any calibration file that could not be used.

A run on the simulator states none, and a run that states none is reported as not judged, never as
in calibration.

## Specification Files

A specification file states the published accuracy of one hardware model: a station's drive
outputs, its inputs, or a reference meter. The calibration code knows no model; it reads these
files.

```json
{"format": "hertzforge-spec/1", "model": "Example output", "role": "output",
 "source": "the maker's published 1-year accuracy table", "interval_days": 365,
 "lines": [{"function": "dc_voltage", "range_v": 10, "range_basis_v": 10.7,
            "pct_reading": 0.08, "pct_range": 0.09}]}
```

- **A line.** Each line gives one function (`dc_voltage`, `ac_voltage`, `frequency`, `dc_current`)
  on one range as ± percent of reading plus ± percent of range.
- **The range basis.** `range_basis_v` is the value the range percentage is taken of, when the maker
  states one other than the configured range.
- **AC and frequency lines** carry a band, `f_lo_hz` to `f_hi_hz` (the upper edge belongs to the next
  band). A line may also be limited to one `coupling`.
- **No overlaps.** Two lines that both answer one function, range, coupling and frequency make the
  file ambiguous, and it is refused.
- **Optional members.** `matching` states channel-to-channel gain and phase limits.
  `input_impedance_ohm` and `output_current_a` are for planning how many inputs one output can feed.

The files for devices a backend in this repository drives ship with the crate (`specs/`). Any other
model's file is the station's own, and a device with no file is calibrated against limits the
operator enters.

## The Procedure

The procedure (`hertzforge-calibration`, `procedure`) is a plan of steps and a session that walks
it. It drives the station and reads the meter only through two small interfaces, so it runs the same
on a station and on a simulated pair in tests.

| Mode | What it does | Record |
|---|---|---|
| `calibrate` | As found, corrections on acceptance, as left | A calibration record |
| `verify` | As found only | A verification record; the station's corrections are left alone |
| `quick_check` | The same walk at no more than 1.0 V peak, no acknowledgment, no AC, no corrections | None: its points are indications |

The steps, in order:

1. **Limits** for any device with no specification file, entered by the operator. The record says so.
2. **The acknowledgment** (`calibrate` and `verify`): a person confirms, word for word, "Calibration
   is about to start." and "The drive outputs are disconnected from the amplifier." Nothing is driven
   before it. A stop, an abort or a failed step zeroes the drive, goes back to the start of the
   channel or group it was on, and asks for it again.
3. **Each output**, with the meter alone on it and every other output at 0 V: DC at ±90 %, ±50 %,
   ±10 % and 0 of the range, and a 1 kHz sine at two levels on the meter's AC volts.
4. **Each group of inputs** on one node with a calibrated output and the meter. A group is as many
   inputs as the output's rated current feeds at the top level, from the inputs' impedance. DC is
   measured at ±80 %, ±40 % and 0 of the input range. An input that takes no DC is measured with a
   1 kHz sine instead, for gain only, and its lower TUR is stated. An input with more than one range
   (a DT9837A's ±10 V and ±1 V) is taken on each in turn, on the same connection; every level not
   meant for an input leaves it on its largest range.
5. **A review** after each output and each group (`calibrate` only). A gain and offset is proposed
   where an as-found error passes a quarter of its tolerance. The operator accepts or declines it,
   and every as-found point is measured again as left, an output's 1 kHz points with its DC ones, so
   a correction fitted to DC is shown to hold at 1 kHz too. A fit outside the correction bounds is
   refused, so a broken channel fails and is not corrected.

The meter's readings count once they stand together within its accuracy, so a point just after a
change from DC to AC waits for the meter to settle. A meter that does not settle fails the step.

The session commands and reads raw volts and applies corrections itself. The as-found is what the
station does with the corrections in force, and a new correction is fitted to the raw values.

Not yet in the procedure: AC flatness, channel-to-channel phase match, the AC coupling corner, the
noise floor and overload mark, and the IEPE excitation fixture.


## Running a Calibration

The control service runs the procedure on the selected station (schema/PROTOCOL.md, "Station
Calibration"): `calibrate.plan` shows the steps without opening anything, `calibrate.configure`
and `calibrate.start` set a run going, and the run waits on each step a person (or, for a
device's limits, an agent) answers. The acknowledgment, the word that a connection is made and the
acceptance of corrections are a person's alone: the seat refuses them to an agent, and so does the
method. While an agent holds the seat, a person gives them from any person's screen.

- **The station** is opened at the first level the procedure drives and closed whenever the run
  waits on a person, with every output ramped to 0 V first. It is built raw (the record in force
  is not applied, and a `refuse` policy does not refuse it); the procedure applies the
  corrections in force itself. Each change of level is a ramp, and the settling time is counted
  from when the level reaches the output, past the engine's lookahead and the station's buffer.
- **The meter** is an instrument of the station's list (`scpi_meter`, `simulated_meter` or
  `manual_meter`). Its entry's `reference` gives its own calibration dates and names its
  specification file, which the station keeps in `calibration/specs/` beside any device
  specifications of its own. A meter the operator reads waits on each value entered.
- **On a DT9837A** the run is at 46 875 Hz, a rate its clock gives whole, and its output and its
  inputs each have their own specification, from the maker's typical figures. A physical card
  is driven on macOS and Windows, where its emergency stop has been timed; on another system opening
  it is refused. Records made on its emulator go to `calibration/simulated/`. Accelerometer calibration is
  not available on it. A calibration measures the card itself: a test at a rate up to 25.6 kHz that
  drives runs the card at a whole multiple of its rate, up to 51.2 kHz, and filters its signals to the
  test's rate, and the corrections are taken at the rate the card runs at.
- **On the simulator** the run is on the simulated calibration bench: two outputs and four inputs
  with known errors, a node the connection steps wire, and a simulated meter on the node. Its
  records go to `calibration/simulated/`, so a simulated record never stands for the hardware's.
- **A stop** ramps the station to zero and ends the run with no record; **an abort** takes the
  station's emergency stop. An input that overloads ends the station the same way.


## The Certificate and the Report

In Calibrate, **Show Results** beside any record graphs each channel and range: the error as found and
as left against the limits, with the zones a run's control plot has (red over the upper limit, blue
under the lower, yellow where the measurement's uncertainty reaches a limit). **Print or Save as PDF**
prints the record with those graphs, every point, the corrections and the reference instruments;
**Save as Web Page** keeps the same page and **Save as CSV** the points at full precision. Where a
reference instrument was past its own due date the page says so and claims no traceability.

`hertzforge certificate <record.json> -o <file>` draws a record as a certificate
(`hertzforge.core.station_record`): a PDF printed in headless Chrome for a `.pdf` file, else the
HTML page. It shows what the record holds and nothing it does not: the station and its devices,
the reference instruments and their own calibration, the conditions, the acknowledgment, the
decision rule, each point as found and as left with its tolerance, uncertainty, TUR and result,
the corrections, and the record's statements. Each result is printed in words with its own shape
(✓ Pass, ◐ Pass in the guard band, ◑ Fail in the guard band, ✗ Fail, • Indication), never by
color alone. The record passes when every point's standing result (as left where it was measured
again, else as found) is a pass, a pass in the guard band, or an indication. A record of another
form, or one missing a member, is refused by name.
The same command draws a sensor calibration record, told apart by its format
(`docs/sensor-calibration.md`, "The Certificate and the Report").

In a report with the `calibration_in_date` feature on, the paragraph under the channel table
gains a line for each run record in the project that states its station's calibration
(`run.json` `station.calibration`): in calibration or not, the record it ran under, its due date
and whether corrections were applied. A run that states none, such as a simulator run, adds no
line and is never read as in calibration. A template's text can name it for a run as
`{{@basis:RunRecord.station_calibration}}`.
