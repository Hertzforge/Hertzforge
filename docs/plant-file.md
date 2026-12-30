# The Structure File, Laid Out

The simulator plays standard structures of its own: a resonator bank for the single-drive tests, and
named or sized structures for the multiple-drive ones. The Model Finder plays the same ones. None of
them changes with level. A study of a real test article needs that article instead: its modes, or its measured frequency response functions (FRFs), at the test's
own drives and gauges. A **structure file** carries one such structure to the control service. This page
is its layout.

A structure file is given with the station: `station.select` with
`{"kind": "sim", "simulator": {"plant": {"path", "sha256"}}}`, where `path` is the file's full
path on the computer that runs the test and `sha256` is the SHA-256 of its bytes. The service
reads the file then, refuses one whose bytes are not the ones named, and holds the structure until
the simulator is selected again.

Random, MIMO Random and Model Finder play a structure from a file. Every other test type refuses to arm while the
simulator holds one, with the structure's name.

## The File

One JSON object, UTF-8. A key the reader does not know is refused by name, so a misspelled key is
not read as a default.

Every structure has these keys:

| Key | Value |
|---|---|
| `kind` | `"modal"` or `"frf"` |
| `name` | The structure's name, as a run's record states it. The file's name without its extension when left out |
| `outputs` | The structure's outputs, one row each (below). At least one |
| `drives` | The structure's drives, one row each. At least one |
| `transport_delay_samples` | A delay common to every path, in whole samples. 0 when left out |
| `noise_rms` | The standard deviation of the white noise added to every output, in the outputs' units. 0.0001 when left out |
| `noise_seed` | The noise's seed, a whole number. The standard structures' seed when left out |

### Rows

A row is `{"dof", "quantity", "unit"}`:

- `dof` is the degree of freedom, a node number and a direction written together as the analysis
  side spells them (`101X+`).
- `quantity` is what an output reads (`acceleration`, `force`). It may be left out, and a drive
  needs none.
- `unit` is the unit the row's values are in: `g` for an output in g, `V` for a drive.

Two outputs may sit at one degree of freedom when they read different quantities. A drive is its
place alone, so two drives at one degree of freedom are refused.

The simulator reads a structure's outputs in the units the rows name, as they are. It does not apply
a channel table's sensitivities.

### A Modal Structure

```
{"kind": "modal", "name": "Bracket",
 "outputs": [{"dof": "1X+", "quantity": "acceleration", "unit": "g"},
             {"dof": "2Z+", "quantity": "acceleration", "unit": "g"}],
 "drives": [{"dof": "5Z+", "unit": "V"}],
 "modes": [{"f_hz": 120.0, "q": 50.0, "drive_shape": [1.0],
            "output_shape": [0.5, -0.25], "response": "acceleration"}],
 "feedthrough": 0.0, "residual": [0.01, 0.02],
 "discretization": {"kind": "fitted", "band_hz": 2000.0},
 "noise_rms": 0.002}
```

| Key | Value |
|---|---|
| `modes` | At least one mode: `f_hz` (natural frequency), `q` (quality factor, `1 / (2 zeta)`), `drive_shape` (one value a drive, per volt), `output_shape` (one value an output, in the output's unit), and `response` |
| `response` | `"acceleration"`: `s^2 / (s^2 + s w / Q + w^2)`, flat at one above the mode. `"bandpass"` (when left out): a peak of `Q` at the mode that falls on both sides |
| `feedthrough` | Added to every element of the FRF matrix. 0.001 when left out |
| `residual` | A matrix that does not change with frequency, added to the FRF: outputs by drives, row by row. None when left out |
| `discretization` | How a mode is made a filter at the sample rate. `{"kind": "biquad"}` (when left out) is the cheapest and bends the frequency axis toward half the sample rate. `{"kind": "fitted", "band_hz", "taps", "delay"}` keeps the mode's exact poles and fits `taps` coefficients (9 when left out) behind `delay` samples (4) on the lines from 0 to `band_hz`; every path is delayed `delay` samples. A fitted structure may hold a mode at or above half the sample rate: it has no poles at that rate and is played from its fitted coefficients alone, as what it adds across the band. The fit is close with the band within about 0.4 of the sample rate. The plain filter refuses such a mode |
| `softening` | Modes whose natural frequency falls as they respond, when given. It needs the fitted discretization |

The FRF from drive `j` to output `i` is the sum over the modes of
`output_shape[i] * drive_shape[j] * R(f)`, plus `residual[i][j]` and `feedthrough`, all delayed by
the transport delay.

`softening` is `{"modes", "reference_rms", "fraction", "smoothing", "read_samples", "log"}`:
`modes` lists the softening modes by their place in `modes`, from 0, and `reference_rms` gives one
modal displacement rms for each. After every `read_samples` samples (4096 when left out) a
softening mode's natural frequency becomes `f0 (1 - fraction r^2 / (1 + r^2))`, where `r` is its
running rms modal displacement over its reference, smoothed from read to read with the weight
`smoothing` on the newest read (0.2 when left out). `log` names a CSV file each read's time and
frequencies are appended to; a relative path is taken beside the structure file.

### An FRF Structure

```
{"kind": "frf", "name": "Measured",
 "outputs": [...], "drives": [...],
 "frf": {"df_hz": 1.0, "re": [...], "im": [...], "block_frames": 256},
 "noise_rms": 0.01}
```

`frf.re` and `frf.im` hold the FRF matrix in the outputs' units per volt: line `k` is at
`k * df_hz` from 0 Hz, and each line is outputs by drives, row by row. There are at least two
lines. The structure plays the matrix by convolution in blocks of `block_frames` samples (a power of
two, 256 when left out), which is also the latency it adds. Above the matrix's last line the
response is zero.

## The Structure on a Channel Table

A test plays the structure on the rows of its channel table. Each enabled row is found on the structure
by its node and direction: a row with the Drive role among the structure's drives, and every other
row among its outputs. The structure is played in the table's order, so a table may hold the structure's
rows in any order, and may leave rows out. An output left out is not read. A drive left out is
not driven.

A row is refused, by its number (the first three such rows are said, and the rest counted),
when:

- it has no node or no direction;
- the structure has no output (or drive) at its place;
- the structure has two outputs at its place and the row's type does not say which it reads;
- its type is not the quantity of the structure's output there;
- its unit is not the structure row's unit;
- it is a second Drive row at one place.

MIMO Random says so when its setup is checked, Random when it is configured, and both again when
the run arms; Model Finder when the run arms. A structure that cannot be played at the run's sample rate (a mode at or above half the
rate, for one) is refused the same way, with the reason.

## The Record

A run on a structure from a file is a simulated run: its source is `SIM`. Its `run.json` names the
structure under `sim`: `model` is `plant_file`, `plant` holds the file's `name`, `kind` and `sha256`,
and `parameters` holds the sample rate, the noise, the transport delay, the inputs and outputs
played, and the number of modes and softening modes (or the FRF's lines and line spacing).

## A Structure from a Project

A project writes a structure file from its own objects: a shape set or a set of FRFs, and the
test's channel table. A shape set makes a modal structure:

```python
plant = project.simulation_plant('Modes', 'Channel Table', force_per_volt=100.0,
                                 force_unit='lbf', maximum_frequency=4400.0,
                                 sample_rate=16384.0, band_hz=4400.0)
checksum = plant.write('plant.json')
```

The table's enabled Drive rows are the structure's drives, in volts, and every other enabled row but
a reference is an output, in the row's own unit: an acceleration at its node and direction, or the
force of the drive at its node and direction. A reference is the drive read back, which the
simulator answers itself. A table with no enabled Drive row is driven at its enabled force
references instead, a unit of each drive being a unit of that force. The rows are written as the control service is sent them, so
the table the structure was made from is a table the structure can be played on. A displacement or
velocity row is refused: a mode of the file has one response for every output, and the project
writes the acceleration's.

`force_per_volt` is the force a volt of drive puts on the structure, one value for every drive or
one for each in table order. A volt is one unit of force when it is left out, since nothing in a project states it. The shape
set is real and mass-normalized, with a mass unit. A mode at or above `maximum_frequency` is left
out, and a mode below `rigid_frequency` (1 Hz when left out) is moved up to it, since a
rigid-body mode at 0 Hz has no filter the simulator can run; a mode moved up that has no damping
is given 0.707 of critical, which adds no peak there. A mode above the rigid frequency with no
damping is refused. `band_hz` asks for the fitted filter over that band; without it the file
names the plain filter. Given a sample rate, a mode at or above half of it is kept when a band is
fitted, since it still adds to the response below it, and refused otherwise.

`plant.frf(frequencies)` is the structure's FRF matrix, each output's unit per volt. With the
run's sample rate, `plant.frf(frequencies, sample_rate)` is the response the simulator plays at
that rate: the plain filter's own response, or the fitted structure's response behind its delay, up
to the top of its band. `plant.summary()` says how many modes were moved up, left out, and kept
at or above half the sample rate.

A set of FRFs makes an FRF structure file the same way:

```python
plant = project.simulation_plant('FRFs', 'Channel Table', force_per_volt=100.0,
                                 force_unit='lbf', sample_rate=16384.0)
```

Each output row reads the FRF of its own quantity at its node and direction for the reference at
every drive's node and direction, in the row's unit; a row along the other direction of a
record's axis has its sign turned. The FRFs have declared units. FRFs per unit force are scaled
by `force_per_volt`, and FRFs per volt of drive are played as they are, with no `force_per_volt`.
A force row at a drive, when the FRFs are per unit force and hold no record for it, reads the
force the drive makes. `records` picks the records to read from. The file's line `k` is at
`k * df_hz`, so the FRFs' lines are evenly spaced and start a whole number of spacings from
0 Hz; the lines below their first are written as zero. `block_frames` is the file's.

`plant.frf(frequencies)` is the matrix read line to line. With the run's sample rate it is the
response the simulator plays: at the FRFs' own lines it is the matrix, behind the delay, when
the lines' period is a power of two samples and no more than the 8192 samples the simulator
plays. A longer period is cut to 8192 samples with a tapered tail, which plays a narrow peak
wider and lower than the FRFs hold it; `plant.played_samples(sample_rate)` gives both lengths.

### Softening Modes

```python
plant = project.simulation_plant('Modes', 'Channel Table', specification='Specification',
                                 sample_rate=16384.0, band_hz=4400.0, softening=0.16)
```

`softening` writes the file's `softening` block: the modes fall in frequency as they respond, by
the fraction given at most. Without it the structure is linear. It needs the fitted band and a
specification, since each mode's `reference_rms` is how far the mode moves at the
specification's full level. That is worked out on the linear structure, from the drives the
specification asks for with the directions the structure hardly responds in left out: those under a
tenth of a line's strongest, which a control law holds back too. At full level a mode is then down
about half of `softening`, more or less as the law in use drives it, and 20 dB below full level it
is within a hundredth of `softening` of its own frequency.

Rigid-body modes never soften: no mode at or below `rigid_frequency` does. The rigid-body modes of
a structure on soft supports are above that frequency and look like any other mode here, so give
`softening_above` a frequency over them. A mode at or above half the sample rate is played without
its resonance and does not soften. Nor does one the drives do not reach.
`plant.summary()` says how many modes soften and from what frequency to what frequency.
`plant.frf` is the response before any mode has moved.

In Simulate, **Softening Modes** under the flags does the same. It is off until it is turned on,
and asks for the largest drop in percent and the frequency the modes that soften are above. A
test's screen then says Softening structure beside Simulator. Turning it on or off keeps the setup on
the test's screen, so the same setup can be run on both structures.

In the analysis service, the operations `project.simulation_plant` (from a shape set) and
`project.simulation_plant_frf` (from FRFs) preview the structure, and the request
`project.plant_file` writes its file and answers the path and the checksum to select the station
with (`schema/PROTOCOL.md`, "A plant for the simulator").
