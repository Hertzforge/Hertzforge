# Importing Recordings, Spectrum Tables and Model Results

`hertzforge.import_file(path)` and `Project.import_file(path)` read every format in this page. The
reader is found from the file itself; `format=` names one. `hertzforge.io.importers()` lists every
reader the package has, including geometry, mode shapes, controller files and project files, which
have their own pages.

A reader keeps the file's channel names, units and times. It resamples nothing. What it could not
settle it says in a note, and what would change the numbers it refuses, naming the file and what is
wrong.

A damaged file is refused too, wherever the damage shows. Two kinds do not show, because the file is
still a valid one: a universal file (`.unv`) cut exactly between two datasets reads as a file that
ends there, so check that everything you exported came in. A byte changed so that it spells another
valid value is read as that value, so compare checksums where a copy is in doubt.

An HDF5, netCDF, STEP or IGES file is opened first in a process of its own, since a damaged one can
stop the program that reads it. If that check does not finish, the file is not read and the refusal
says so. A busy computer or a slow drive can cause it, so import the file again: it is checked afresh.

## Recordings

| Format | `format` | What you give | Notes |
|---|---|---|---|
| Delimited text (`.csv`, `.tsv`, `.txt`) | `delimited` | nothing, or `sample_rate` with no time column | An uneven time column is refused. With `uneven='missing'` rows that are not there are missing samples and the record keeps its true length, which is how the app reads a file; `uneven='keep'` keeps the times as given, gaps included. With no time column the rows are taken as evenly sampled, and a note says that missing rows cannot be seen |
| MATLAB, any variables (`.mat`) | `mat_arrays`, always named | `data`, and `time`, `sample_rate` or `time_step` | Versions 5 to 7.3. `hertzforge.io.mat_arrays.arrays(path)` lists the arrays and their shapes |
| WAV (`.wav`) | `wav` | `scale`, the value of full scale on each channel, and `units` | Integer and float samples. With no `scale` the values are fractions of full scale and have no unit. The app asks what full scale reads and takes a number with its unit, such as `50 g`; a number alone is refused |
| RPC III (`.rsp`, `.drv`, `.tim`) | `rpc3` | nothing | Time histories of 16-bit integers; the variants read and refused are listed below |
| NI TDMS (`.tdms`) | `tdms` | nothing, or `time` or `sample_rate` where channels carry no timing | Needs `pip install 'hertzforge[tdms]'`. Channels on different clocks come in as separate histories |

`names`, `units` and `quantities` name the channels and state their units, one for every channel or
one for each. A name such as `101Z+` places the channel at a point and direction.

```python
import hertzforge
from hertzforge.io import mat_arrays

for array in mat_arrays.arrays('run.mat'):
    print(array.name, array.shape)
found = hertzforge.import_file('run.mat', format='mat_arrays', data='accel', time='t', units='g')
history = found['time_data']
```

An RPC III file is read with `FORMAT` `BINARY_IEEE_LITTLE_END`, `BINARY` (the same bytes) or
`BINARY_IEEE_BIG_END`, and `DATA_TYPE` `SHORT_INTEGER`, which is also what a file with no `DATA_TYPE`
holds. The big-endian form is read from the format's description; no file from another writer has
been tried. Refused by name: any other `FORMAT`; `FLOATING_POINT` samples, since the description does
not say whether their `SCALE` applies and gives no layout for older machines' floating point; half
frames; a last group that is not filled out; and file types other than `TIME_HISTORY`.

A history with uneven times holds them in `history.abscissa`. The analyses that need an even step
refuse it.

## Spectrum Tables

A level with no measurement behind it is a table of breakpoints, in a text file or pasted.

| Table | `format` | Becomes | From text |
|---|---|---|---|
| ASD: frequency, level, slope in dB per octave | `asd_table` | `Specification` | `hertzforge.io.spectrum_tables.asd_from_text` |
| SRS: frequency, level, Q | `srs_table` | `ShockSpecification` | `hertzforge.io.spectrum_tables.srs_from_text` |
| Sine: frequency, then acceleration, velocity or displacement in one column or more | `sine_table` | `SineLevel` | |

```
Frequency (Hz), ASD (g²/Hz), Slope (dB/oct)
20, 0.01,
80, , 3
350, 0.04,
```

Units are never assumed. They come from the headings, from a comment line or from
`frequency_unit` and `level_unit`, and a table with none is refused. So is an SRS that states no Q.
A density's unit is a unit squared per hertz: `g²/Hz` or `(m/s²)²/Hz`. Each object's comment begins
`inherited table`.

A text file headed this way is recognized as a table when it has no time column and states no sample
rate. With either, or with an argument only delimited text takes (`sample_rate=`, `columns=`), it is
read as channels against time. `format='asd_table'` or `format='delimited'` settles it.

A sine table is an amplitude and not a density: `Frequency (Hz), Acceleration (g peak)`. The unit comes
from the heading. Peak, RMS or peak to peak comes from the heading, from a line `# Amplitude: rms`, or from
`amplitude='rms'`, and the level is held as peak. A table that says none of them is held as it was written,
and its comment says that it is not stated. What each column was taken to be is said on import. A shock
response spectrum has `SRS` in its heading; one headed only `Acceleration (g)` is read as a sine's.

## Model Results

| Format | `format` | Becomes |
|---|---|---|
| Nastran punch (`.pch`), transient or random grid responses | `punch_results` | `TimeHistory` or `Psd` |
| Exodus (`.exo`, `.e`) | `exodus` | Geometry, mode shapes and results |

A punch file has no units: state them with `units='in/s**2'`. What it holds is marked simulated, its
comments begin `model prediction`, and everything derived from it stays simulated. Where a punch's
header does not say its results by frequency are densities, `result='psd'` does.

A punch is read under `$REAL OUTPUT` with these headers:

| Header | Read as |
|---|---|
| `$DISPLACEMENTS`, `$VELOCITY`, `$ACCELERATION` under `$TIME = t`, or under `$POINT ID = n` with nothing after it | `TimeHistory` |
| `$DISPLACEMENTS - PSD`, `$VELOCITY - PSDF`, `$ACCELERATION - PSDF` under `$FREQUENCY = f` or `$POINT ID = n IDENTIFIED BY FREQUENCY` | `Psd`, one for each `$RANDOM ID` |
| `$DISPLACEMENTS`, `$VELOCITY`, `$ACCELERATION` by frequency | `Psd` with `result='psd'`, refused without it |

Any other header of a displacement, velocity or acceleration is refused with the line quoted: an rms,
an autocorrelation, `(MODAL)` results, a density worded another way, `IDENTIFIED BY TIME`, and a
`$POINT ID = n` with nothing after it under a density or a `$RANDOM ID`. These headers come from one
vendor's documentation, and another solver's may differ.

Not read:

- **Abaqus `.odb`**: only the vendor's own Python interpreter opens it.
- **Nastran `.op2`**: punch the results instead.
- **Nastran punch curves (`XYPUNCH`)** and complex frequency responses.

Write either model's results to Exodus or a universal file to bring them in.
