"""Drive files for Playback: any supported file in, one native drive file out.

Playback plays a drive the operator made, open loop, on as many drives as
the station has, and records every input and every drive. The control
service reads one form of drive only, the native drive folder laid out in
`docs/drive-file.md`; every other form is read here, on the analysis side,
by the readers the package already has, and written to that folder. The
control service checks the folder again before it arms.

- `inspect` says what a file holds: each signal that could be a drive,
  with its name, length, the rate the file states (if any), the unit the
  file states (if any) and where it is in the file.
- `convert` takes the signals chosen, in drive order, and writes a new
  drive folder; `fix_ends` writes a corrected copy of a drive folder
  whose ends are not at rest; `read` reads a drive folder back, checked.

Forms read (`SUFFIXES`): delimited text (CSV, TSV, TXT; a time column is
optional), MATLAB `.mat` version 5 and 7.3, NumPy `.npy` and `.npz`
(never unpickled), HDF5 `.h5` and `.hdf5` (every 1-D or 2-D numeric
dataset), `.hforge` time histories, universal file dataset 58 time
records, Excel `.xlsx` and WAV; and the time histories of an open project,
passed as a mapping of name to object.

**Signals.** A 1-D array is one signal. A 2-D array offers its columns,
samples down the rows, except a single row, which is one signal. A
MATLAB 7.3 file's arrays are read in MATLAB's own orientation. A scalar
named for a rate (`fs`, `sample_rate`, `rate_hz`, ...) or a step (`dt`,
...), or a 1-D array named for time, states the file's rate.

**Refusals**, each by name: a selection the file does not hold or that
repeats; signals of unequal length; signals whose rates differ, or a rate
the file states that disagrees with the rate given (by more than
`RATE_TOLERANCE` of it; the given rate is then written); no rate at all;
a time column whose step is not even; a unit that is not a voltage (V and
mV, or any voltage unit, are converted to volts; a signal with no unit is
taken as volts and the notes say so); a value that is not a finite number,
or one too large for the drive output's 32-bit floating point; a NumPy
array of Python objects, which is never unpickled; an output folder that
already exists.

**Rates.** A rate taken from a file is kept to ten significant digits,
so a time column's float rounding does not reach the drive file; a rate
given is written as given. Nothing is resampled.

**Fix ends.** The control service refuses a drive whose ends are not at
rest: treated as an acceleration and integrated with a plain trapezoid,
the record must start and end with zero acceleration, velocity and
displacement. `fix_ends` writes a new folder (the original is untouched)
with a half-cosine taper at each end, then subtracts
`c(t) = a sin(pi t / T) + b sin(2 pi t / T)`, zero at both ends, with `a`
and `b` solved so the corrected record ends with zero velocity and zero
displacement. The taper, `a`, `b` and the change in rms of each channel
are recorded in the new sidecar's `fixes`.

**The reference mode.** `convert_reference` writes the reference set a
MIMO TWR test replicates, from the same sources: one multi-column file,
several files, or a project's time histories. It keeps each column in the
unit its source states (no volts), finds each column of the assignment by
its key, its name or its order, applies its polarity, resamples every
column upward to the set's one rate with a stated polyphase filter (down
only when asked), keeps a segment if one is given, removes the mean, can
high-pass, and puts the ends at rest as `fix_ends` does a drive. It writes
one folder, `reference_set.bin` (float64) and `reference_set.json` with the
units, polarity, segment, conditioning and the SHA-256 the control service
stores the set under; `read_reference` reads it back, checked. Refused by
name: rates it cannot resolve, a non-finite value, a column count that does
not match the assignment, a record over `REFERENCE_MAX_FRAMES`. The drive
mode above is unchanged by it.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import itertools
import json
import os
import re
import shutil
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .apart import open_hdf5
from .atomic import asked_first, once_free
from .refusals import read_json, reading, words

#: the file names inside a drive folder
BINARY_FILE = 'drive.bin'
SIDECAR_FILE = 'drive.json'
#: the format the sidecar names, and its version
FORMAT = 'hertzforge-drive'
FORMAT_VERSION = 1
#: the eight bytes `drive.bin` starts with
MAGIC = b'HFDRV01\x00'
#: the bytes of one sample: a little-endian float64, so the values the
#: control service checks are the values written here
SAMPLE_BYTES = 8
#: a sample's type in `drive.bin`
SAMPLE_DTYPE = '<f8'
#: the unit every drive channel is written in
UNIT = 'V'
#: the folder under the data folder that drive folders are made in
DRIVES_FOLDER = 'drives'
#: samples per channel converted and written at a time
CHUNK_SAMPLES = 1 << 16
#: a stated rate and a given rate agree within this fraction of the given
RATE_TOLERANCE = 1e-4
#: a time column's steps are even within this fraction of their mean
TIME_STEP_TOLERANCE = 1e-6
#: the default taper of `fix_ends`: this fraction of the record, within
#: the two bounds in seconds
TAPER_FRACTION = 0.01
TAPER_MIN_S = 0.01
TAPER_MAX_S = 1.0

#: each form by suffix, as `inspect` and the sidecar's `source.format` name it
SUFFIXES = {'.csv': 'delimited', '.tsv': 'delimited', '.txt': 'delimited',
            '.tab': 'delimited', '.asc': 'delimited', '.prn': 'delimited',
            '.mat': 'mat', '.npy': 'npy', '.npz': 'npz', '.h5': 'hdf5',
            '.hdf5': 'hdf5', '.hforge': 'hforge', '.unv': 'unv', '.uff': 'unv',
            '.xlsx': 'xlsx', '.wav': 'wav'}

#: names that state a rate in samples per second, or a step in seconds,
#: compared lower-cased with spaces and dashes as underscores
RATE_NAMES = frozenset({'fs', 'sample_rate', 'samplerate', 'sampling_rate',
                        'sampling_frequency', 'rate', 'rate_hz', 'sr', 'fs_hz'})
STEP_NAMES = frozenset({'dt', 'time_step', 'timestep', 'sample_interval', 'delta_t'})
#: names that make a 1-D array a time vector
TIME_NAMES = frozenset({'t', 'time', 'times', 'time_s', 'seconds'})


class DriveFileError(ValueError):
    """A drive that is not written or not read, and why, in words a person
    can act on."""


@dataclass
class Signal:
    """One signal a file offers as a drive.

    `key` is what a selection names; `where` says where it is in words;
    `rate_hz` and `unit` are what the file states, or None; `problem` is
    why it cannot be a drive (its unit), or None.
    """

    key: str
    name: str
    samples: int
    rate_hz: float | None
    unit: str | None
    where: str
    problem: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """The signal as the analysis service sends it."""
        return {'key': self.key, 'name': self.name, 'samples': self.samples,
                'rate_hz': self.rate_hz, 'unit': self.unit, 'where': self.where,
                'problem': self.problem}


@dataclass
class Inspection:
    """What `inspect` found: the source, its signals and notes."""

    path: str | None
    format: str
    signals: list[Signal]
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """The inspection as the analysis service sends it."""
        rates = {s.rate_hz for s in self.signals if s.rate_hz is not None}
        return {'source': {'path': self.path, 'format': self.format},
                'signals': [s.as_dict() for s in self.signals],
                'rate_hz': rates.pop() if len(rates) == 1 else None,
                'notes': list(self.notes)}


@dataclass
class DriveFile:
    """A drive folder as read: `values` is `(samples, channels)` float64,
    volts, and `sidecar` is `drive.json` whole."""

    folder: str
    values: np.ndarray
    rate_hz: float
    names: list[str]
    sidecar: dict[str, Any]


@dataclass
class Conversion:
    """What `convert` wrote: the folder, its sidecar and the notes; with
    `fix_ends`, the corrected folder's summary as `fixed`."""

    folder: str
    sidecar: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    fixed: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """The conversion as the analysis service sends it."""
        out: dict[str, Any] = {'folder': self.folder, 'drive': self.sidecar,
                               'notes': list(self.notes)}
        if self.fixed is not None:
            out['fixed'] = self.fixed
        return out


# ---- the source, open --------------------------------------------------------

@dataclass
class _Held:
    """A signal with the means to read it: `fetch(start, stop)` gives its
    samples in the file's numbers, `scale` takes them to volts. `si` is
    the factor from the stated unit to SI already inside `fetch` times
    `scale` (1 where nothing was converted), so the reference mode can
    give the values back in the unit the file states."""

    signal: Signal
    fetch: Callable[[int, int], np.ndarray]
    scale: float = 1.0
    si: float = 1.0


@dataclass
class _Source:
    path: str | None
    format: str
    held: list[_Held] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    project_file: str | None = None

    def add(self, signal: Signal, fetch: Callable[[int, int], np.ndarray],
            scale: float = 1.0, si: float = 1.0) -> None:
        self.held.append(_Held(signal, fetch, scale, si))


def _tool() -> str:
    from .. import __version__
    return f'hertzforge {__version__}'


def _utc_now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def _snap(rate: float) -> float:
    """A rate read from a file, kept to ten significant digits."""
    return float(f'{float(rate):.10g}')


def _plain(name: str) -> str:
    return re.sub(r'[\s\-]+', '_', name.strip().lower())


def _decide(stated: str | None) -> tuple[float | None, str | None]:
    """A unit the file states as (scale to volts, None), or (None, why it
    is not a drive's unit). No unit is volts."""
    from ..units import dimension_of, si_factor

    if stated is None or not str(stated).strip():
        return 1.0, None
    stated = str(stated).strip()
    dim = dimension_of(stated)
    if dim == 'voltage':
        return float(si_factor(stated, 'voltage')), None
    what = f', which is a {dim} unit' if dim else ', which is not a unit this reads'
    return None, f'is in {stated!r}{what}; a drive is in volts (V or mV)'


def _matrix(source: _Source, data: Any, key: str, where: str, name: str, *,
            rate: float | None, units: Sequence[str | None] | str | None = None,
            transposed: bool = False, scale: float = 1.0) -> None:
    """Add a 1-D or 2-D numeric array's signals: a 1-D array, or a single
    row, is one; otherwise each column is one, samples down the rows.
    `data` may be an array, a memory map or an HDF5 dataset; with
    `transposed` its axes are reversed (a MATLAB 7.3 array)."""
    shape = tuple(int(n) for n in data.shape)
    if transposed:
        shape = shape[::-1]
    if len(shape) == 1 or (len(shape) == 2 and shape[0] == 1):
        n = shape[-1]

        def one(a: int, b: int) -> np.ndarray:
            if len(data.shape) == 1:
                return np.asarray(data[a:b], dtype=np.float64)
            return np.asarray(data[a:b, 0] if transposed else data[0, a:b], dtype=np.float64)

        unit = units if isinstance(units, str) or units is None else (units[0] if units
                                                                         else None)
        _add(source, Signal(key, name, n, rate, unit, where), one, scale)
        return
    n, columns = shape
    if isinstance(units, str) or units is None:
        units = [units] * columns
    for c in range(columns):
        def column(a: int, b: int, c: int = c) -> np.ndarray:
            part = data[c, a:b] if transposed else data[a:b, c]
            return np.asarray(part, dtype=np.float64)

        label = name if columns == 1 else f'{name} {c + 1}'
        unit = units[c] if c < len(units) else None
        _add(source, Signal(f'{key}:column:{c + 1}', label, n, rate, unit,
                            f'{where}, column {c + 1}'), column, scale)


def _add(source: _Source, signal: Signal, fetch: Callable[[int, int], np.ndarray],
         scale: float = 1.0) -> None:
    factor, problem = _decide(signal.unit)
    signal.problem = problem
    source.add(signal, fetch, scale * (factor if factor is not None else 1.0),
               factor if factor is not None else 1.0)


def _numeric(data: Any) -> bool:
    dtype = getattr(data, 'dtype', None)
    return dtype is not None and dtype.kind in 'iuf' and len(data.shape) in (1, 2)


def _even_rate(time: np.ndarray, name: str) -> float:
    """The rate of a time vector, refused unless its steps are even."""
    time = np.asarray(time, dtype=np.float64).ravel()
    if time.size < 2:
        raise DriveFileError(f'{name}: a time column needs at least two samples')
    steps = np.diff(time)
    mean = float(steps.mean())
    if not np.all(np.isfinite(steps)) or mean <= 0 or float(
            np.max(np.abs(steps - mean))) > TIME_STEP_TOLERANCE * mean:
        k = int(np.argmax(np.abs(steps - mean))) if np.all(np.isfinite(steps)) else 0
        raise DriveFileError(
            f'{name}: the time column does not step evenly (step {k + 1} is '
            f'{steps[k]:.9g} s against a mean of {mean:.9g} s); a drive is played at one '
            'rate and is never resampled')
    return _snap(1.0 / mean)


def _variables(source: _Source, entries: Sequence[tuple[str, Any, bool, Any]],
               kind: str, attrs: Mapping[str, Any] | None = None) -> None:
    """Signals from named arrays (a .mat, .npz or HDF5 file): `entries` are
    (name, data, transposed, units). Scalars named for a rate or a step,
    and 1-D arrays named for time, state the rate; every other 1-D or 2-D
    numeric array offers its signals."""
    stated: list[tuple[float, str]] = []
    for label, value in (attrs or {}).items():
        _rate_scalar(stated, label, value, f'the attribute {label!r}')
    signals = []
    for name, data, transposed, units in entries:
        base = name.rsplit('/', 1)[-1]
        dtype_kind = data.dtype.kind
        if dtype_kind == 'c':
            source.notes.append(f'{name} is complex and was left out: a drive is real')
            continue
        if dtype_kind not in 'iuf':
            continue
        size = int(np.prod(data.shape)) if data.shape else 1
        if len(data.shape) > 2 and size > 1:
            source.notes.append(f'{name} has {len(data.shape)} dimensions and was left out: '
                                'a drive is a 1-D array or the columns of a 2-D one')
            continue
        if size == 1:
            _rate_scalar(stated, base, np.asarray(data[()]).ravel()[0]
                         if data.shape else data[()], name)
            continue
        if _plain(base) in TIME_NAMES and (len(data.shape) == 1 or min(data.shape) == 1):
            stated.append((_even_rate(np.asarray(data[()]), name), f'the time vector {name!r}'))
            continue
        signals.append((name, data, transposed, units))
    rates = {r for r, _w in stated}
    if len(rates) > 1:
        said = ' and '.join(f'{r:g} from {w}' for r, w in stated)
        raise DriveFileError(f'the file states two rates, {said}; one of them is wrong, and '
                             'this cannot tell which')
    rate = rates.pop() if rates else None
    for name, data, transposed, units in signals:
        _matrix(source, data, f'{kind}:{name}', f'{kind} {name!r}', name.rsplit('/', 1)[-1],
                rate=rate, units=units, transposed=transposed)


def _rate_scalar(stated: list[tuple[float, str]], name: str, value: Any, where: str) -> None:
    key = _plain(str(name))
    try:
        number = float(np.asarray(value).ravel()[0])
    except (TypeError, ValueError, IndexError):
        return
    if key in RATE_NAMES and np.isfinite(number) and number > 0:
        stated.append((_snap(number), where))
    elif key in STEP_NAMES and np.isfinite(number) and number > 0:
        stated.append((_snap(1.0 / number), where))


def _h5_units(dataset: Any) -> Any:
    for name in ('unit', 'units'):
        if name in dataset.attrs:
            value = dataset.attrs[name]
            if isinstance(value, bytes):
                return value.decode('utf-8', 'replace')
            if isinstance(value, str):
                return value
            values = np.asarray(value).ravel()
            return [v.decode('utf-8', 'replace') if isinstance(v, bytes) else str(v)
                    for v in values]
    return None


def _open_h5(source: _Source, path: str, stack: contextlib.ExitStack, *,
             matlab: bool) -> None:
    import h5py

    f = stack.enter_context(open_hdf5(path))
    entries = []

    def visit(name: str, item: Any) -> None:
        if name.startswith('#') or not isinstance(item, h5py.Dataset):
            return
        if item.dtype.kind not in 'iufc' or len(item.shape) > 2:
            return
        if matlab and 'MATLAB_class' in item.attrs and item.attrs['MATLAB_class'] in (
                b'char', b'logical', b'cell'):
            return
        entries.append(('/' + name if not matlab else name, item, matlab,
                        None if matlab else _h5_units(item)))

    f.visititems(visit)
    attrs = {k: v for k, v in f.attrs.items()} if not matlab else None
    _variables(source, entries, 'variable' if matlab else 'dataset', attrs)


def _open_mat(source: _Source, path: str, stack: contextlib.ExitStack) -> None:
    import h5py

    if h5py.is_hdf5(path):
        source.format = 'mat73'
        _open_h5(source, path, stack, matlab=True)
        return
    from . import matlab
    from .mat5 import loadmat

    source.format = 'mat5'
    raw = {k: v for k, v in loadmat(path).items() if not k.startswith('__')}
    if matlab.STAMP in raw:
        held = matlab.load(path)
        _objects(source, held if isinstance(held, Mapping) else
                 {os.path.splitext(os.path.basename(path))[0]: held})
        return
    entries = [(name, np.asarray(value), False, None) for name, value in raw.items()
               if isinstance(value, np.ndarray) and value.dtype.kind in 'iufc']
    _variables(source, entries, 'variable')


def _open_npy(source: _Source, path: str) -> None:
    from . import plain_numpy

    try:
        dtype = plain_numpy.npy_dtype(path)
    except ValueError:
        raise DriveFileError(f'{path} is not a NumPy file') from None
    if dtype.hasobject:
        raise DriveFileError(f'{path} holds Python objects, not plain numbers. Reading them '
                             'could run code from the file, so it was not read.')
    data = np.load(path, mmap_mode='r', allow_pickle=False)
    if not _numeric(data):
        raise DriveFileError(f'{path} holds a {data.ndim}-D {data.dtype} array; a drive is a '
                             '1-D or 2-D array of real numbers')
    stem = os.path.splitext(os.path.basename(path))[0]
    _matrix(source, data, 'array', 'the array', stem, rate=None)


def _open_npz(source: _Source, path: str, stack: contextlib.ExitStack) -> None:
    from . import plain_numpy

    npz = stack.enter_context(plain_numpy.PlainNpz(path))
    try:
        entries = [(name, np.asarray(npz[name]), False, None) for name in npz.files]
    except ValueError as error:
        raise DriveFileError(f'{path}: {words(error)}') from None
    _variables(source, entries, 'array')


def _objects(source: _Source, objects: Mapping[str, Any]) -> None:
    """The records of the time histories among `objects`, by name."""
    from ..core.data import TimeHistory

    for name, obj in objects.items():
        if not isinstance(obj, TimeHistory):
            source.notes.append(f'{name!r} is a {type(obj).__name__}, not a time history, '
                                'and was left out')
            continue
        _history(source, obj, f'object:{name}', f'the object {name!r}', str(name))


def _history(source: _Source, history: Any, key: str, where: str, name: str,
             stated: Sequence[str | None] | None = None,
             labels: Sequence[str] | None = None,
             columns: Sequence[int] | None = None) -> None:
    """A signal per record of a `TimeHistory`, its values as the history
    holds them (SI where its unit is declared, the file's numbers where
    not). `stated` overrides the unit each record's file wrote."""
    from ..units import UNKNOWN

    try:
        rate = _snap(history.sample_rate)
    except ValueError as error:
        raise DriveFileError(f'{name}: {error}; a drive is played at one rate and is never '
                             'resampled') from None
    ordinate = history.ordinate
    count = ordinate.shape[0]
    for k in range(count):
        dim = history.ordinate_dim[k]
        unit = history.ordinate_unit[k]
        hint = history.dimension_hint[k] if history.dimension_hint else None
        said = stated[k] if stated is not None else unit
        scale, problem, si = 1.0, None, 1.0
        if dim != UNKNOWN:
            # declared: the values are SI, a voltage in volts
            if dim != 'voltage':
                problem = (f'is in {said or unit!r}, which is a {dim} unit; a drive is in '
                           'volts (V or mV)')
            si = _si_of(said or unit, dim)
        elif said:
            factor, problem = _decide(said)
            scale = factor if factor is not None else 1.0
            si = scale
        elif hint not in (None, '', 'voltage'):
            problem = f'is a {hint}, the file says; a drive is in volts (V or mV)'
        label = (labels[k] if labels is not None else
                 name if count == 1 else f'{name} {history.record_label(k)}')
        if columns is not None:
            sig_key, sig_where = f'column:{columns[k] + 1}', f'column {columns[k] + 1}'
        else:
            sig_key, sig_where = f'{key}:record:{k + 1}', f'{where}, record {k + 1}'
        signal = Signal(sig_key, label, int(ordinate.shape[1]), rate, said, sig_where, problem)

        def fetch(a: int, b: int, k: int = k) -> np.ndarray:
            return np.asarray(ordinate[k, a:b], dtype=np.float64)

        source.add(signal, fetch, scale, si)


def _si_of(unit: str | None, dim: str) -> float:
    """The factor from `unit` to SI, 1 where the unit is not stated or
    cannot be read as `dim`."""
    from ..units import si_factor

    if not unit:
        return 1.0
    try:
        return float(si_factor(unit, dim))
    except Exception:  # noqa: BLE001 - an unreadable unit converts nothing
        return 1.0


def _open_delimited(source: _Source, path: str) -> None:
    from . import delimited

    layout = delimited.text_layout(path)
    has_rate = layout.time_column is not None or layout.sample_rate is not None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        if has_rate:
            history = delimited.read_delimited(path)
        else:
            history = delimited.read_delimited(path, time_column=False, sample_rate=1.0)
    source.notes.extend(str(w.message) for w in caught)
    columns = [k for k in range(len(layout.columns)) if k != layout.time_column]
    names = [layout.columns[k] for k in columns]
    _history(source, history, '', '', os.path.basename(path),
             stated=[layout.units[k] for k in columns], labels=names, columns=columns)
    if not has_rate:
        for held in source.held:
            held.signal.rate_hz = None


def _open_unv(source: _Source, path: str) -> None:
    from . import unv

    held = unv.load(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    _objects(source, held if isinstance(held, Mapping) else {stem: held})


def _open_hforge(source: _Source, path: str) -> None:
    from . import native

    held = native.load(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    _objects(source, held if isinstance(held, Mapping) else {stem: held})


def _cell_number(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return float('nan')
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _open_xlsx(source: _Source, path: str) -> None:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    from .delimited import TIME_NAMES as TEXT_TIME_NAMES
    from .delimited import _name_and_unit

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            rows = [r for r in rows if any(v is not None and str(v).strip() for v in r)]
            if len(rows) < 2:
                continue
            header = None
            if any(isinstance(v, str) and _cell_number(v) is None for v in rows[0]):
                header, rows = rows[0], rows[1:]
            width = max(len(r) for r in rows)
            values = np.full((len(rows), width), np.nan)
            for i, row in enumerate(rows):
                for c, v in enumerate(row):
                    number = _cell_number(v)
                    if number is None:
                        raise DriveFileError(
                            f'{os.path.basename(path)}, sheet {sheet.title!r}, cell '
                            f'{get_column_letter(c + 1)}{i + 1 + (header is not None)}: '
                            f'{v!r} is not a number')
                    values[i, c] = number
            names, units = [], []
            for c in range(width):
                text = str(header[c]).strip() if header and c < len(header) and \
                    header[c] is not None else ''
                name, unit = _name_and_unit(text) if text else (
                    f'column {get_column_letter(c + 1)}', None)
                names.append(name)
                units.append(unit)
            times = [c for c in range(width) if names[c].lower() in TEXT_TIME_NAMES]
            rate = None
            if times:
                rate = _even_rate(values[:, times[0]], f'sheet {sheet.title!r}, '
                                  f'column {get_column_letter(times[0] + 1)}')
            for c in range(width):
                if c in times[:1]:
                    continue
                letter = get_column_letter(c + 1)
                data = values[:, c].copy()
                _add(source, Signal(f'sheet:{sheet.title}:column:{letter}', names[c],
                                    len(data), rate, units[c],
                                    f'sheet {sheet.title!r}, column {letter}'),
                     lambda a, b, data=data: data[a:b])
    finally:
        book.close()


def _open_wav(source: _Source, path: str) -> None:
    from scipy.io import wavfile

    try:
        rate, data = wavfile.read(path, mmap=True)
        stored = data.dtype.itemsize * 8
    except ValueError:
        # a 24-bit sample is three bytes, which no array type maps: scipy
        # reads the file whole instead, each sample in the top of 32 bits.
        # A file it cannot read either way is refused here in its words
        rate, data = wavfile.read(path)
        stored = 24 if data.dtype == np.int32 else data.dtype.itemsize * 8
    scale = 1.0
    if data.dtype.kind in 'iu':
        # full scale is the array type's, whatever width the file stores
        bits = data.dtype.itemsize * 8
        scale = 1.0 / float(2 ** (bits - 1))
        source.notes.append(f'{os.path.basename(path)} holds {stored}-bit integer samples, '
                            f'scaled to [-1, 1): full scale is 1 V')
    if data.dtype.kind == 'u':
        offset = float(2 ** (data.dtype.itemsize * 8 - 1))
        raw = data

        class _Centred:
            shape = raw.shape

            def __getitem__(self, index: Any) -> np.ndarray:
                return np.asarray(raw[index], dtype=np.float64) - offset

        data = _Centred()
    stem = os.path.splitext(os.path.basename(path))[0]
    before = len(source.held)
    _matrix(source, data, 'channel', 'channel', stem, rate=_snap(rate), scale=scale)
    # a WAV's channels are its columns, named and placed as channels
    for k, held in enumerate(source.held[before:]):
        held.signal.key = f'channel:{k + 1}'
        held.signal.where = f'channel {k + 1}'
        held.signal.name = stem if len(source.held) - before == 1 else f'{stem} {k + 1}'


@contextlib.contextmanager
def _opened(source: str | os.PathLike | Mapping[str, Any],
            project_file: str | None = None) -> Iterator[_Source]:
    """A source open for reading, its files closed after."""
    with contextlib.ExitStack() as stack:
        if isinstance(source, Mapping):
            opened = _Source(project_file, 'project', project_file=project_file)
            _objects(opened, source)
            yield opened
            return
        path = os.path.abspath(os.path.expanduser(os.fspath(source)))
        if not os.path.isfile(path):
            raise FileNotFoundError(f'no file at {path}')
        suffix = os.path.splitext(path)[1].lower()
        form = SUFFIXES.get(suffix)
        if form is None:
            raise DriveFileError(
                f'{os.path.basename(path)}: a drive is read from '
                f'{", ".join(sorted(SUFFIXES))}; {suffix or "no suffix"} is not one')
        opened = _Source(path, form)
        with reading(path, 'a drive', DriveFileError):
            if form == 'delimited':
                _open_delimited(opened, path)
            elif form == 'mat':
                _open_mat(opened, path, stack)
            elif form == 'npy':
                _open_npy(opened, path)
            elif form == 'npz':
                _open_npz(opened, path, stack)
            elif form == 'hdf5':
                _open_h5(opened, path, stack, matlab=False)
            elif form == 'hforge':
                _open_hforge(opened, path)
            elif form == 'unv':
                _open_unv(opened, path)
            elif form == 'xlsx':
                _open_xlsx(opened, path)
            else:
                _open_wav(opened, path)
        for held in opened.held:
            held.fetch = _in_words(held.fetch, path)
        _unique_names(opened)
        yield opened


def _in_words(fetch: Callable[[int, int], np.ndarray], path: str,
              ) -> Callable[[int, int], np.ndarray]:
    """`fetch`, whose samples are read after the file was opened, with a
    failure refused as one in opening it is."""
    def fetched(start: int, stop: int) -> np.ndarray:
        with reading(path, 'a drive', DriveFileError):
            return fetch(start, stop)
    return fetched


def _unique_names(source: _Source) -> None:
    seen: dict[str, int] = {}
    for held in source.held:
        seen[held.signal.name] = seen.get(held.signal.name, 0) + 1
    for held in source.held:
        if seen[held.signal.name] > 1:
            held.signal.name = f'{held.signal.name} ({held.signal.where})'


# ---- inspect -----------------------------------------------------------------

def inspect(source: str | os.PathLike | Mapping[str, Any],
            project_file: str | None = None) -> Inspection:
    """What a file, or a set of a project's objects, holds as drives.

    Parameters
    ----------
    source : str, os.PathLike or mapping
        The file's path on this computer, or a mapping of name to object
        (the time histories of an open project).
    project_file : str, optional
        The project's file, for objects, as their provenance.

    Returns
    -------
    Inspection
        Each signal (`Signal`) and the notes the readers made.

    Raises
    ------
    FileNotFoundError
        When there is no such file.
    ValueError
        When the file cannot be read as a drive, saying why.
    """
    with _opened(source, project_file) as opened:
        return Inspection(opened.path, opened.format,
                          [held.signal for held in opened.held], list(opened.notes))


# ---- the folder ----------------------------------------------------------------

def _claim(out: str | os.PathLike | None, parent: str, stem: str) -> str:
    """Make the new folder: `out` exactly, refused when it exists; or a
    free name in `parent` from `stem` (`stem`, `stem-2`, ...). Made with a
    call that fails if it exists, so no folder is ever written over."""
    if out is not None:
        path = os.path.abspath(os.path.expanduser(os.fspath(out)))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.mkdir(path)
        except FileExistsError:
            raise DriveFileError(f'{path} already exists; a drive folder is never written '
                                 'over, so name a new one') from None
        return path
    os.makedirs(parent, exist_ok=True)
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', stem).strip('._-')[:60] or 'drive'
    k = 1
    while True:
        path = os.path.join(parent, stem if k == 1 else f'{stem}-{k}')
        try:
            os.mkdir(path)
        except FileExistsError:
            k += 1
            continue
        return path


def default_folder() -> str:
    """Where new drive folders are made: `drives` in the data folder
    (`hertzforge.io.data_folder.data_root`), which is local to the
    computer that runs the test.

    Returns
    -------
    str
        The folder's absolute path. It need not exist yet.
    """
    from .data_folder import data_root

    return os.path.join(data_root(), DRIVES_FOLDER)


def _write_folder(folder: str, chunks: Iterator[np.ndarray], samples: int,
                  channels: Sequence[Mapping[str, Any]], rate_hz: float,
                  source: Mapping[str, Any], fixes: Sequence[Mapping[str, Any]],
                  created_utc: str | None, tool: str | None) -> dict[str, Any]:
    """Write `drive.bin` from `chunks` (each `(n, channels)`, volts) then
    `drive.json`, each to a temporary name renamed into place."""
    digest = hashlib.sha256()
    written = 0
    binary = os.path.join(folder, BINARY_FILE)
    with open(binary + '.partial', 'wb') as f:
        f.write(MAGIC)
        digest.update(MAGIC)
        for chunk in chunks:
            data = np.ascontiguousarray(chunk, dtype=SAMPLE_DTYPE)
            if data.ndim != 2 or data.shape[1] != len(channels):
                raise DriveFileError('a block of the drive is not samples by channels')
            raw = data.tobytes()
            f.write(raw)
            digest.update(raw)
            written += data.shape[0]
    if written != samples:
        raise DriveFileError(f'{written} samples were written of {samples}')
    asked_first(folder)
    once_free(os.replace, binary + '.partial', binary)
    sidecar = {
        'format': FORMAT,
        'version': FORMAT_VERSION,
        'rate_hz': float(rate_hz),
        'samples': int(samples),
        'channels': [{'name': str(c['name']), 'unit': UNIT, 'source': c['source']}
                     for c in channels],
        'sha256': digest.hexdigest(),
        'source': dict(source),
        'fixes': [dict(fix) for fix in fixes],
        'tool': tool if tool is not None else _tool(),
        'created_utc': created_utc if created_utc is not None else _utc_now(),
    }
    side = os.path.join(folder, SIDECAR_FILE)
    with open(side + '.partial', 'w', encoding='utf-8') as f:
        f.write(json.dumps(sidecar, indent=2, ensure_ascii=False) + '\n')
    once_free(os.replace, side + '.partial', side)
    return sidecar


def write(values: np.ndarray, rate_hz: float, names: Sequence[str], *,
          source: Mapping[str, Any], out: str | os.PathLike | None = None,
          fixes: Sequence[Mapping[str, Any]] = (), channel_sources: Sequence[Any] | None = None,
          created_utc: str | None = None, tool: str | None = None) -> str:
    """Write a drive folder from values in hand.

    Parameters
    ----------
    values : numpy.ndarray
        `(samples, channels)`, volts, every value finite.
    rate_hz : float
        Samples per second.
    names : sequence of str
        Each channel's name.
    source : mapping
        The sidecar's `source`: `path`, `sha256`, `format`, `selections`.
    out : str or os.PathLike, optional
        The folder to make; refused when it exists. A free name under
        `default_folder` when omitted.
    fixes : sequence of mapping, optional
        The sidecar's `fixes`.
    channel_sources : sequence, optional
        Each channel's `source`; its name when omitted.
    created_utc, tool : str, optional
        The sidecar's fields, the time now and this build when omitted
        (fixed for a golden folder).

    Returns
    -------
    str
        The folder written.
    """
    values = np.asarray(values, dtype=np.float64)
    if values.ndim == 1:
        values = values[:, None]
    if values.ndim != 2 or values.shape[1] != len(names) or values.shape[0] < 2:
        raise DriveFileError('a drive is samples by channels, at least two samples, with a '
                             'name for each channel')
    _check_finite(values, names, 0, rate_hz)
    folder = _claim(out, default_folder(), str(names[0]) if names else 'drive')
    channels = [{'name': n, 'source': s} for n, s in
                zip(names, channel_sources if channel_sources is not None else names,
                    strict=True)]
    try:
        _write_folder(folder, iter([values]), values.shape[0], channels, rate_hz, source,
                      fixes, created_utc, tool)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def _check_finite(block: np.ndarray, names: Sequence[str], start: int, rate: float) -> None:
    bad = ~np.isfinite(block) | (np.abs(np.nan_to_num(block)) > np.finfo(np.float32).max)
    if bad.any():
        sample, channel = (int(v[0]) for v in np.nonzero(bad))
        value = block[sample, channel]
        what = ('is not a finite number' if not np.isfinite(value) else
                'is too large for the drive output (32-bit floating point)')
        at = start + sample
        raise DriveFileError(f'{names[channel]}: sample {at + 1} (at {at / rate:.9g} s) is '
                             f'{float(value)!r}, which {what}')


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _selection(item: Any) -> tuple[str, str | None]:
    if isinstance(item, str):
        return item, None
    if isinstance(item, Mapping) and isinstance(item.get('signal'), str):
        name = item.get('name')
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise DriveFileError(f'the selection of {item["signal"]!r} gives a name that is '
                                 'not text')
        return item['signal'], name.strip() if name else None
    raise DriveFileError('each selection is a signal key, or {"signal": key, "name": text}')


# ---- convert -------------------------------------------------------------------

def convert(source: str | os.PathLike | Mapping[str, Any], selections: Sequence[Any], *,
            rate_hz: float | None = None, out: str | os.PathLike | None = None,
            fix_ends: bool = False, taper_s: float | None = None,
            project_file: str | None = None, created_utc: str | None = None) -> Conversion:
    """Write the chosen signals, in drive order, as a new drive folder.

    Parameters
    ----------
    source : str, os.PathLike or mapping
        The file's path on this computer, or a mapping of name to object
        (the time histories of an open project).
    selections : sequence
        The drives in order: each a signal's `key` from `inspect`, or
        ``{"signal": key, "name": text}`` to name the channel.
    rate_hz : float, optional
        The rate; it must agree with any rate the file states. Needed
        when the file states none.
    out : str or os.PathLike, optional
        The folder to make; refused when it exists. A free name under
        `default_folder` when omitted.
    fix_ends : bool, optional
        Also write a corrected copy (`fix_ends`), returned as `fixed`.
    taper_s : float, optional
        The taper of that copy, in seconds.
    project_file : str, optional
        The project's file, for objects, as their provenance.
    created_utc : str, optional
        The sidecar's time, now when omitted.

    Returns
    -------
    Conversion
        The folder written, its sidecar and the notes.

    Raises
    ------
    FileNotFoundError
        When there is no such file.
    ValueError
        For every refusal the module docstring lists, by name. Nothing is
        left on disk then.
    """
    if not selections:
        raise DriveFileError('choose at least one signal as a drive')
    with _opened(source, project_file) as opened:
        by_key = {held.signal.key: held for held in opened.held}
        chosen: list[tuple[_Held, str]] = []
        seen: set[str] = set()
        for item in selections:
            key, name = _selection(item)
            if key not in by_key:
                raise DriveFileError(f'{key!r} is not a signal of this source; it holds '
                                     f'{len(by_key)}, as inspect lists them')
            if key in seen:
                raise DriveFileError(f'{key!r} is chosen twice; each signal drives once')
            seen.add(key)
            chosen.append((by_key[key], name or by_key[key].signal.name))
        names = [name for _h, name in chosen]
        doubled = sorted({n for n in names if names.count(n) > 1})
        if doubled:
            raise DriveFileError(f'two drives are named {doubled[0]!r}; name each one')
        notes = list(opened.notes)
        for held, name in chosen:
            if held.signal.problem:
                raise DriveFileError(f'{name} {held.signal.problem}')
            if held.signal.unit is None:
                notes.append(f'{name}: the file states no unit; taken as volts')
        lengths = {held.signal.samples for held, _n in chosen}
        if len(lengths) > 1:
            said = ', '.join(f'{n} has {h.signal.samples}' for h, n in chosen)
            raise DriveFileError(f'the drives differ in length ({said} samples); every drive '
                                 'plays the same number of samples')
        samples = lengths.pop()
        if samples < 2:
            raise DriveFileError(f'{names[0]} has {samples} sample; a drive needs at least two')
        rate = _rate(chosen, rate_hz, notes)
        stem = (os.path.splitext(os.path.basename(opened.path))[0]
                if opened.path and opened.format != 'project' else names[0])
        selected = [{'signal': h.signal.key, 'name': n} for h, n in chosen]
        folder = _claim(out, default_folder(), stem)
        try:
            digest = hashlib.sha256() if opened.format == 'project' else None

            def chunks() -> Iterator[np.ndarray]:
                for start in range(0, samples, CHUNK_SAMPLES):
                    stop = min(samples, start + CHUNK_SAMPLES)
                    block = np.empty((stop - start, len(chosen)))
                    for c, (held, _n) in enumerate(chosen):
                        part = held.fetch(start, stop)
                        if digest is not None:
                            digest.update(np.ascontiguousarray(part, dtype='<f8').tobytes())
                        block[:, c] = part * held.scale
                    _check_finite(block, names, start, rate)
                    yield block

            # a project's objects hash as the values chosen, in drive order,
            # a block at a time; a file hashes whole
            sha = None if digest is not None else _file_sha256(opened.path)
            sidecar_source: dict[str, Any] = {'path': opened.path, 'sha256': sha,
                                              'format': opened.format, 'selections': selected}
            sidecar = _write_folder(folder, chunks(), samples,
                                    [{'name': n, 'source': h.signal.key} for h, n in chosen],
                                    rate, sidecar_source, (), created_utc, None)
            if digest is not None:
                sidecar['source']['sha256'] = digest.hexdigest()
                _rewrite_sidecar(folder, sidecar)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    conversion = Conversion(folder, sidecar, notes)
    if fix_ends:
        conversion.fixed = _fix_ends(folder, taper_s=taper_s, created_utc=created_utc)
    return conversion


def _rewrite_sidecar(folder: str, sidecar: Mapping[str, Any]) -> None:
    side = os.path.join(folder, SIDECAR_FILE)
    with open(side + '.partial', 'w', encoding='utf-8') as f:
        f.write(json.dumps(sidecar, indent=2, ensure_ascii=False) + '\n')
    once_free(os.replace, side + '.partial', side)


def _rate(chosen: Sequence[tuple[_Held, str]], rate_hz: float | None,
          notes: list[str]) -> float:
    stated = [(h.signal.rate_hz, n) for h, n in chosen if h.signal.rate_hz is not None]
    for (a, na), (b, nb) in itertools.pairwise(stated):
        if abs(a - b) > RATE_TOLERANCE * max(a, b):
            raise DriveFileError(f'{na} is at {a:g} samples per second and {nb} at {b:g}; '
                                 'every drive plays at one rate, and nothing is resampled')
    if rate_hz is not None:
        try:
            given = float(rate_hz)
        except (TypeError, ValueError):
            raise DriveFileError(f'the rate {rate_hz!r} is not a number') from None
        if not np.isfinite(given) or given <= 0:
            raise DriveFileError(f'the rate {given:g} is not a positive number of samples '
                                 'per second')
        if stated and abs(stated[0][0] - given) > RATE_TOLERANCE * given:
            raise DriveFileError(f'the file states {stated[0][0]:g} samples per second for '
                                 f'{stated[0][1]} and {given:g} was given; one of them is '
                                 'wrong, and nothing is resampled')
        if stated and stated[0][0] != given:
            notes.append(f'the file states {stated[0][0]:.10g} samples per second; '
                         f'{given:.10g}, as given, is written')
        return given
    if not stated:
        raise DriveFileError('the file states no rate; give the rate it was made at')
    return float(stated[0][0])


# ---- read ------------------------------------------------------------------------

def _sidecar(folder: str) -> dict[str, Any]:
    side = os.path.join(folder, SIDECAR_FILE)
    if not os.path.isfile(side):
        raise DriveFileError(f'{folder}: no {SIDECAR_FILE}; it is not a drive folder, or its '
                             'writing did not finish')
    sidecar = read_json(side, side, DriveFileError)
    if sidecar.get('format') != FORMAT or sidecar.get('version') != FORMAT_VERSION:
        raise DriveFileError(f'{folder}: not a version {FORMAT_VERSION} {FORMAT} folder')
    return sidecar


def read(folder: str | os.PathLike) -> DriveFile:
    """Read a drive folder, checked as the control service checks it: the
    magic, the size, the SHA-256 its sidecar records, and every value
    finite.

    Parameters
    ----------
    folder : str or os.PathLike
        The drive folder.

    Returns
    -------
    DriveFile
        Its values, `(samples, channels)` float64 volts, and its sidecar.

    Raises
    ------
    ValueError
        When a check fails, saying which.
    """
    folder = os.path.abspath(os.fspath(folder))
    with reading(folder, 'a drive folder', DriveFileError):
        return _read(folder)


def _read(folder: str) -> DriveFile:
    sidecar = _sidecar(folder)
    names = [str(c['name']) for c in sidecar['channels']]
    samples, width = int(sidecar['samples']), len(names)
    binary = os.path.join(folder, BINARY_FILE)
    size = os.path.getsize(binary)
    if size != len(MAGIC) + SAMPLE_BYTES * width * samples:
        raise DriveFileError(f'{binary} is {size} bytes; {samples} samples of {width} '
                             f'channels are {len(MAGIC) + SAMPLE_BYTES * width * samples}')
    with open(binary, 'rb') as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise DriveFileError(f'{binary} does not start as a drive file')
    if _file_sha256(binary) != sidecar['sha256']:
        raise DriveFileError(f'{binary} does not match the SHA-256 its sidecar records; '
                             'it changed after it was written')
    values = np.fromfile(binary, dtype=SAMPLE_DTYPE, offset=len(MAGIC)).reshape(samples, width)
    if not np.all(np.isfinite(values)):
        sample, channel = (int(v[0]) for v in np.nonzero(~np.isfinite(values)))
        raise DriveFileError(f'{names[channel]}: sample {sample + 1} is not a finite number')
    return DriveFile(folder, values, float(sidecar['rate_hz']), names, sidecar)


# ---- fix ends --------------------------------------------------------------------

def _integrals(x: np.ndarray, dt: float) -> tuple[np.ndarray, np.ndarray]:
    """Velocity and displacement of `x` taken as an acceleration: a plain
    trapezoid from rest, no high-pass."""
    v = np.concatenate(([0.0], np.cumsum((x[1:] + x[:-1]) * (0.5 * dt))))
    d = np.concatenate(([0.0], np.cumsum((v[1:] + v[:-1]) * (0.5 * dt))))
    return v, d


def _ends(x: np.ndarray, dt: float) -> dict[str, float]:
    v, d = _integrals(x, dt)
    return {'start': float(x[0]), 'end': float(x[-1]), 'peak': float(np.max(np.abs(x))),
            'velocity_end': float(v[-1]), 'velocity_peak': float(np.max(np.abs(v))),
            'displacement_end': float(d[-1]),
            'displacement_peak': float(np.max(np.abs(d)))}


#: the control service's check of a drive's ends: the first and last sample, and the end of its
#: velocity and of its displacement, each within this fraction of its own largest magnitude
DRIVE_AT_REST = {'': 0.005, 'velocity_': 0.01, 'displacement_': 0.01}


def drive_at_rest(x: np.ndarray, rate_hz: float) -> bool:
    """Whether the control service takes a drive's ends as at rest: its
    samples, and the velocity and displacement it has taken as an
    acceleration (`DRIVE_AT_REST`)."""
    said = _ends(np.asarray(x, dtype=np.float64), 1.0 / rate_hz)
    return all(abs(said[end]) <= share * said[f'{kind}peak']
               for kind, share in DRIVE_AT_REST.items()
               for end in ((f'{kind}end',) if kind else ('start', 'end')))


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x))))


def taper_samples(samples: int, rate_hz: float, taper_s: float | None = None) -> int:
    """The samples of `fix_ends`' taper at each end: `taper_s`, or by
    default `TAPER_FRACTION` of the record within `TAPER_MIN_S` and
    `TAPER_MAX_S`; at most half the record.

    Parameters
    ----------
    samples : int
        The record's length.
    rate_hz : float
        Its rate.
    taper_s : float, optional
        The taper in seconds.

    Returns
    -------
    int
        The taper's length in samples.
    """
    if taper_s is None:
        duration = (samples - 1) / rate_hz
        taper_s = min(TAPER_MAX_S, max(TAPER_MIN_S, TAPER_FRACTION * duration))
    if not np.isfinite(taper_s) or taper_s < 0:
        raise DriveFileError(f'the taper {taper_s!r} is not a length of time')
    return int(min(round(taper_s * rate_hz), (samples - 1) // 2))


def _fix(x: np.ndarray, dt: float, taper: int, shapes: np.ndarray,
         matrix: np.ndarray) -> tuple[np.ndarray, float, float]:
    """One channel tapered and corrected, as stored (float64), with `a`
    and `b`."""
    y = x.copy()
    if taper > 0:
        w = 0.5 * (1.0 - np.cos(np.pi * np.arange(taper + 1) / taper))
        y[:taper + 1] *= w
        y[-taper - 1:] *= w[::-1]
    a = b = 0.0
    out = y
    # solved on the tapered record, then once more on the corrected record
    # exactly as it is stored, so what is written ends at rest
    for _pass in range(2):
        v, d = _integrals(out, dt)
        da, db = np.linalg.solve(matrix, [v[-1], d[-1]])
        a, b = a + float(da), b + float(db)
        out = y - a * shapes[0] - b * shapes[1]
    return out, a, b


def fix_ends(folder: str | os.PathLike, *, taper_s: float | None = None,
             out: str | os.PathLike | None = None,
             created_utc: str | None = None) -> dict[str, Any]:
    """Write a copy of a drive folder whose ends are at rest.

    Each channel is tapered at both ends with a half-cosine, then
    `c(t) = a sin(pi t / T) + b sin(2 pi t / T)` (T the record's length,
    so `c` is zero at both ends) is subtracted, `a` and `b` solved so the
    record, integrated as an acceleration with a plain trapezoid, ends
    with zero velocity and zero displacement. A channel that is zero
    throughout is left as it is. The original folder is not changed.

    Parameters
    ----------
    folder : str or os.PathLike
        The drive folder to correct.
    taper_s : float, optional
        The taper at each end, seconds; `taper_samples` by default.
    out : str or os.PathLike, optional
        The folder to make; refused when it exists. Beside `folder`,
        named `<name>-fixed`, when omitted.
    created_utc : str, optional
        The new sidecar's time, now when omitted.

    Returns
    -------
    dict
        `folder`, `drive` (the new sidecar), `from` (the original folder
        and its SHA-256), `taper_s`, `taper_samples`, and per channel its
        `name`, `a`, `b`, `rms_before`, `rms_after`, and `before` and
        `after`, each `start`, `end`, `peak`, `velocity_end`,
        `velocity_peak`, `displacement_end` and `displacement_peak` (volts,
        volt seconds and volt seconds squared).
    """
    original = read(folder)
    samples, rate = original.values.shape[0], original.rate_hz
    if samples < 4:
        raise DriveFileError(f'{original.folder}: {samples} samples are too few to fix')
    dt = 1.0 / rate
    taper = taper_samples(samples, rate, taper_s)
    t = np.arange(samples) / (samples - 1)
    shapes = np.vstack((np.sin(np.pi * t), np.sin(2 * np.pi * t)))
    shapes[:, 0] = shapes[:, -1] = 0.0
    m1 = _integrals(shapes[0], dt)
    m2 = _integrals(shapes[1], dt)
    matrix = np.array([[m1[0][-1], m2[0][-1]], [m1[1][-1], m2[1][-1]]])
    fixed = np.empty_like(original.values)
    channels = []
    for c, name in enumerate(original.names):
        x = original.values[:, c].astype(np.float64)
        if not np.any(x):
            fixed[:, c] = original.values[:, c]
            a = b = 0.0
        else:
            fixed[:, c], a, b = _fix(x, dt, taper, shapes, matrix)
        after = fixed[:, c].astype(np.float64)
        before_rms, after_rms = _rms(x), _rms(after)
        channels.append({'name': name, 'a': a, 'b': b, 'rms_before': before_rms,
                         'rms_after': after_rms, 'before': _ends(x, dt),
                         'after': _ends(after, dt)})
    side = original.sidecar
    record = {
        'kind': 'fix_ends',
        'from': {'folder': original.folder, 'sha256': side['sha256']},
        'taper_s': taper / rate,
        'taper_samples': taper,
        'correction': 'c(t) = a sin(pi t / T) + b sin(2 pi t / T), T = (samples - 1) / rate_hz',
        'channels': [{'name': ch['name'], 'a': ch['a'], 'b': ch['b'],
                      'rms_before': ch['rms_before'], 'rms_after': ch['rms_after']}
                     for ch in channels],
    }
    stem = os.path.basename(original.folder) + '-fixed'
    target = _claim(out, os.path.dirname(original.folder), stem)
    try:
        sidecar = _write_folder(target, iter([fixed]), samples, side['channels'], rate,
                                side['source'], [*side.get('fixes', []), record],
                                created_utc, None)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {'folder': target, 'drive': sidecar, 'from': record['from'],
            'taper_s': record['taper_s'], 'taper_samples': taper, 'channels': channels}


#: `fix_ends` by a name `convert`'s own `fix_ends` argument does not hide
_fix_ends = fix_ends


# ---- the reference mode ------------------------------------------------------------
#
# A MIMO TWR test replicates a reference set: one record per control channel, and
# optionally one per monitor channel, at one rate, in engineering units. The control
# service reads one form of set only, the folder below; this mode writes it from the
# same sources the drive mode reads.

#: the file names inside a reference set folder
REFERENCE_BINARY_FILE = 'reference_set.bin'
REFERENCE_SIDECAR_FILE = 'reference_set.json'
#: the format a reference set's sidecar names, and its version
REFERENCE_FORMAT = 'hertzforge-twr-reference'
REFERENCE_FORMAT_VERSION = 1
#: the eight bytes `reference_set.bin` starts with
REFERENCE_MAGIC = b'HFTWR01\x00'
#: the folder under the data folder that reference sets are made in
REFERENCES_FOLDER = 'mimo_twr_references'
#: the most frames a set may hold, the control service's own cap
REFERENCE_MAX_FRAMES = 1 << 20
#: the fewest frames a set may hold
REFERENCE_MIN_FRAMES = 2
#: a resampling ratio is resolved as a fraction with a denominator at most this
RESAMPLE_MAX_DENOMINATOR = 1000
#: and must give the set's rate within this fraction of it
RESAMPLE_REL_TOL = 1e-9
#: the window of the polyphase filter, as scipy names it
RESAMPLE_WINDOW = ('kaiser', 5.0)
#: the high-pass's order, before it is run forward and back
HIGHPASS_ORDER = 2
#: the control service's ends check: the first and last sample within this
#: fraction of the column's largest magnitude
ENDS_AT_REST = 1e-3


@dataclass
class ReferenceSet:
    """A reference set folder as read: `values` is `(frames, columns)`
    float64 in each column's unit, and `sidecar` is `reference_set.json`
    whole."""

    folder: str
    values: np.ndarray
    rate_hz: float
    names: list[str]
    units: list[str]
    sidecar: dict[str, Any]


@dataclass
class ReferenceConversion:
    """What `convert_reference` wrote: the folder, its sidecar and the notes."""

    folder: str
    sidecar: dict[str, Any]
    notes: list[str] = field(default_factory=list)

    @property
    def sha256(self) -> str:
        """The set's SHA-256, by which the control service stores it."""
        return str(self.sidecar['sha256'])

    def as_dict(self) -> dict[str, Any]:
        """The conversion as the analysis service sends it."""
        return {'folder': self.folder, 'reference': self.sidecar, 'notes': list(self.notes)}


def default_reference_folder() -> str:
    """Where new reference sets are made: `mimo_twr_references` in the data
    folder (`hertzforge.io.data_folder.data_root`), local to the computer
    that runs the test.

    Returns
    -------
    str
        The folder's absolute path. It need not exist yet.
    """
    from .data_folder import data_root

    return os.path.join(data_root(), REFERENCES_FOLDER)


@dataclass
class _Column:
    """One column of the set as asked: its name, and where it comes from
    once it is found."""

    name: str
    signal: str | None
    source: int | None
    polarity: int
    unit: str | None
    held: _Held | None = None
    origin: int = 0


def _column(item: Any, k: int) -> _Column:
    if isinstance(item, str):
        item = {'name': item}
    if not isinstance(item, Mapping):
        raise DriveFileError(f'column {k + 1} is not a name or a mapping with a name')
    name = item.get('name')
    signal = item.get('signal')
    # a column chosen by its key may take the signal's own name
    if not (name is None and isinstance(signal, str)) and (
            not isinstance(name, str) or not name.strip()):
        raise DriveFileError(f'column {k + 1} has no name; each column of a set is named')
    if signal is not None and not isinstance(signal, str):
        raise DriveFileError(f'column {k + 1}: its signal is not a key as inspect gives it')
    source = item.get('source')
    if source is not None and (isinstance(source, bool) or not isinstance(source, int)):
        raise DriveFileError(f'column {k + 1}: its source is not a source number')
    polarity = item.get('polarity', 1)
    if polarity not in (1, -1) or isinstance(polarity, bool):
        raise DriveFileError(f'column {k + 1}: polarity is 1 or -1, not {polarity!r}')
    unit = item.get('unit')
    if unit is not None and (not isinstance(unit, str) or not unit.strip()):
        raise DriveFileError(f'column {k + 1}: its unit is not text')
    return _Column(name.strip() if name else '', signal, source, int(polarity),
                   unit.strip() if unit else None)


def _assign(opened: Sequence[_Source], columns: list[_Column]) -> None:
    """Find each column's signal: by its key, then by its name, then by
    order. The signals taken by order must be exactly as many as the
    columns left."""
    taken: set[tuple[int, str]] = set()

    def take(col: _Column, i: int, held: _Held) -> None:
        col.held, col.origin = held, i
        taken.add((i, held.signal.key))
        if not col.name:
            col.name = held.signal.name

    for col in columns:
        if col.signal is None:
            continue
        where = [col.source] if col.source is not None else range(len(opened))
        found = [(i, h) for i in where if 0 <= i < len(opened)
                 for h in opened[i].held if h.signal.key == col.signal]
        if not found:
            raise DriveFileError(f'{col.signal!r} is not a signal of the sources given')
        if (found[0][0], col.signal) in taken:
            raise DriveFileError(f'{col.signal!r} is assigned twice; each signal is one column')
        take(col, *found[0])
    for col in columns:
        if col.held is not None:
            continue
        where = [col.source] if col.source is not None else range(len(opened))
        found = [(i, h) for i in where if 0 <= i < len(opened) for h in opened[i].held
                 if (i, h.signal.key) not in taken and _plain(h.signal.name) == _plain(col.name)]
        if found:
            take(col, *found[0])
    rest = [col for col in columns if col.held is None]
    if not rest:
        return
    free = [(i, h) for i, src in enumerate(opened) for h in src.held
            if (i, h.signal.key) not in taken]
    if len(free) != len(rest):
        raise DriveFileError(
            f'the sources offer {len(free)} {"column" if len(free) == 1 else "columns"} not '
            f'assigned by key or name, and the assignment has {len(rest)} left to fill by '
            'order; the column count does not match the assignment')
    for col, (i, held) in zip(rest, free, strict=True):
        take(col, i, held)


def resample_ratio(rate: float, target: float, name: str) -> tuple[int, int]:
    """The polyphase ratio `up / down` taking `rate` to `target`, or a
    `DriveFileError` calling the record `name` when no small fraction
    gives it."""
    from fractions import Fraction

    frac = Fraction(target / rate).limit_denominator(RESAMPLE_MAX_DENOMINATOR)
    if frac <= 0 or abs(frac.numerator / frac.denominator * rate - target) > (
            RESAMPLE_REL_TOL * target):
        raise DriveFileError(
            f'{name} is at {rate:.10g} samples per second and the set at {target:.10g}; the '
            f'ratio is not a fraction with a denominator up to {RESAMPLE_MAX_DENOMINATOR}, so '
            'the rates cannot be resolved: give each source its exact rate, or the set a '
            'rate that is a simple multiple of each')
    return frac.numerator, frac.denominator


def _resample(x: np.ndarray, up: int, down: int) -> np.ndarray:
    from scipy.signal import resample_poly

    # the same span of time: the last frame at or before the last sample's time
    keep = (x.shape[0] - 1) * up // down + 1
    y = resample_poly(x, up, down, window=RESAMPLE_WINDOW)
    return np.asarray(y[:keep], dtype=np.float64)


def describe_resampling(up: int, down: int) -> str:
    """The filter a record resampled by `up / down` over `RESAMPLE_WINDOW`
    goes through, in words, for the record of what was done."""
    taps = 2 * 10 * max(up, down) + 1
    return (f'polyphase, up {up} down {down}: a linear-phase FIR low-pass of {taps} taps, '
            'Kaiser window (beta 5.0), cut off at the lower of the two Nyquist frequencies, '
            'applied with its delay removed')


def _highpass(x: np.ndarray, rate: float, hz: float) -> np.ndarray:
    from scipy.signal import butter, sosfiltfilt

    sos = butter(HIGHPASS_ORDER, hz, btype='highpass', fs=rate, output='sos')
    return np.asarray(sosfiltfilt(sos, x), dtype=np.float64)


def put_at_rest(x: np.ndarray, dt: float, taper: int = 0) -> tuple[np.ndarray, float, float]:
    """An acceleration corrected so that, integrated twice from rest by the
    trapezoid rule, it ends at no velocity and no displacement.

    c(t) = a sin(pi t / T) + b sin(2 pi t / T) is subtracted, T the
    record's length; it is zero at both ends, so they are left as they are.

    Parameters
    ----------
    x : ndarray
        One channel.
    dt : float
        The time between its samples, in seconds.
    taper : int, default 0
        Samples to taper at each end first (`taper_samples`).

    Returns
    -------
    (ndarray, float, float)
        The corrected channel, and `a` and `b`.
    """
    samples = x.shape[0]
    t = np.arange(samples) / (samples - 1)
    shapes = np.vstack((np.sin(np.pi * t), np.sin(2 * np.pi * t)))
    shapes[:, 0] = shapes[:, -1] = 0.0
    m1 = _integrals(shapes[0], dt)
    m2 = _integrals(shapes[1], dt)
    matrix = np.array([[m1[0][-1], m2[0][-1]], [m1[1][-1], m2[1][-1]]])
    return _fix(x, dt, taper, shapes, matrix)


def ends_at_rest(x: np.ndarray) -> bool:
    """Whether a column of a set starts and ends within `ENDS_AT_REST` of its peak."""
    peak = float(np.max(np.abs(x)))
    return peak == 0.0 or (abs(float(x[0])) <= ENDS_AT_REST * peak
                           and abs(float(x[-1])) <= ENDS_AT_REST * peak)


def _positive(value: Any, what: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise DriveFileError(f'{what} {value!r} is not a number') from None
    if not np.isfinite(v) or v <= 0:
        raise DriveFileError(f'{what} {v:g} is not a positive number')
    return v


def convert_reference(sources: Any, columns: Sequence[Any], *,
                      rates: Any = None, rate_hz: float | None = None,
                      downsample: bool = False, segment: Mapping[str, Any] | None = None,
                      remove_mean: bool = True, highpass_hz: float | None = None,
                      fix_ends: bool = True, taper_s: float | None = None,
                      out: str | os.PathLike | None = None,
                      project_file: str | None = None,
                      created_utc: str | None = None) -> ReferenceConversion:
    """Write a MIMO TWR reference set: one record per column at the set's
    one rate, in the units the sources state.

    Parameters
    ----------
    sources : str, os.PathLike, mapping, or a sequence of them
        One multi-column file, several files, or a mapping of name to
        object (the time histories of an open project); a sequence takes
        several, numbered from 0 in the order given.
    columns : sequence
        The set's columns in order, one per record the assignment uses.
        Each is a name, or a mapping with `name` and optionally `signal`
        (a key as `inspect` gives it), `source` (its number), `polarity`
        (1 or -1) and `unit` (stated where the source states none). A
        column is found by its key, else by its name, else by order among
        the signals left.
    rates : float or sequence of float, optional
        Each source's rate, where it states none (one for all, or one per
        source). It must agree with any rate a source states.
    rate_hz : float, optional
        The set's rate. By default the highest of the sources' rates.
    downsample : bool, optional
        Allow a source above the set's rate to be resampled down. Off, it
        is refused: a set is resampled upward only unless asked.
    segment : mapping, optional
        `start_s` and `end_s`, the part of the record kept, at the set's
        rate.
    remove_mean : bool, optional
        Take each column's mean out (default on).
    highpass_hz : float, optional
        A high-pass of each column: a second-order Butterworth run forward
        and back, so its phase is zero.
    fix_ends : bool, optional
        Put each column's ends at rest (default on): taken as an
        acceleration, the column, its velocity and its displacement start
        and end at zero, as `fix_ends` does a drive. Off, a column whose
        first or last sample is over a thousandth of its peak is refused,
        as the control service refuses it.
    taper_s : float, optional
        The taper of the ends fix, seconds; `taper_samples` by default.
    out : str or os.PathLike, optional
        The folder to make; refused when it exists. A free name under
        `default_reference_folder` when omitted.
    project_file : str, optional
        The project's file, for objects, as their provenance.
    created_utc : str, optional
        The sidecar's time, now when omitted.

    Returns
    -------
    ReferenceConversion
        The folder written, its sidecar (with the set's SHA-256) and the
        notes.

    Raises
    ------
    FileNotFoundError
        When a file is missing.
    ValueError
        By name: rates that cannot be resolved, a source above the set's
        rate without `downsample`, a value that is not finite, a column
        count that does not match the assignment, a record over
        `REFERENCE_MAX_FRAMES`, ends not at rest with `fix_ends` off, a
        folder that exists. Nothing is left on disk then.
    """
    many = (isinstance(sources, Sequence) and not isinstance(sources, (str, bytes))
            and not isinstance(sources, Mapping))
    listed = list(sources) if many else [sources]
    if not listed:
        raise DriveFileError('give at least one source')
    if not columns:
        raise DriveFileError('the assignment has no column; a set holds at least one')
    asked = [_column(item, k) for k, item in enumerate(columns)]
    if rates is None or isinstance(rates, (int, float)):
        per_source = [rates] * len(listed)
    else:
        per_source = list(rates)
        if len(per_source) != len(listed):
            raise DriveFileError(f'{len(per_source)} rates were given for {len(listed)} sources')
    notes: list[str] = []
    with contextlib.ExitStack() as stack:
        opened = [stack.enter_context(_opened(src, project_file))
                  for src in listed]
        for src in opened:
            notes.extend(src.notes)
        _assign(opened, asked)
        names = [c.name for c in asked]
        doubled = sorted({n for n in names if names.count(n) > 1})
        if doubled:
            raise DriveFileError(f'two columns are named {doubled[0]!r}; name each one')
        # each column's own rate: the source's stated rate, checked against one given
        own: list[float] = []
        for col in asked:
            held = col.held
            assert held is not None
            given = per_source[col.origin]
            stated = held.signal.rate_hz
            if given is not None:
                g = _positive(given, f'the rate of source {col.origin}')
                if stated is not None and abs(stated - g) > RATE_TOLERANCE * g:
                    raise DriveFileError(f'{col.name}: the file states {stated:g} samples per '
                                         f'second and {g:g} was given; one of them is wrong')
                own.append(g)
            elif stated is not None:
                own.append(float(stated))
            else:
                raise DriveFileError(f'{col.name}: its source states no rate; give the rate '
                                     'it was made at')
        target = _positive(rate_hz, 'the set rate') if rate_hz is not None else max(own)
        values: list[np.ndarray] = []
        resampled: list[dict[str, Any] | None] = []
        for col, rate in zip(asked, own, strict=True):
            held = col.held
            assert held is not None
            x = held.fetch(0, held.signal.samples) * (held.scale / (held.si or 1.0))
            x = np.asarray(x, dtype=np.float64)
            bad = ~np.isfinite(x)
            if bad.any():
                at = int(np.nonzero(bad)[0][0])
                raise DriveFileError(f'{col.name}: sample {at + 1} (at {at / rate:.9g} s) is '
                                     f'{float(x[at])!r}, which is not a finite number')
            if abs(rate - target) <= RESAMPLE_REL_TOL * target:
                resampled.append(None)
            else:
                if rate > target and not downsample:
                    raise DriveFileError(
                        f'{col.name} is at {rate:.10g} samples per second, above the set\'s '
                        f'{target:.10g}; a set is resampled upward only, unless resampling '
                        'down is asked for')
                up, down = resample_ratio(rate, target, col.name)
                x = _resample(x, up, down)
                resampled.append({'from_rate_hz': rate, 'up': up, 'down': down,
                                  'filter': describe_resampling(up, down)})
                notes.append(f'{col.name}: resampled from {rate:.10g} to {target:.10g} samples '
                             'per second')
            values.append(x * col.polarity)
        lengths = [v.shape[0] for v in values]
        frames = min(lengths)
        if max(lengths) - frames > 1:
            said = ', '.join(f'{c.name} has {n}' for c, n in zip(asked, lengths, strict=True))
            raise DriveFileError(f'the columns differ in length at the set\'s rate ({said} '
                                 'frames); every column of a set has the same length')
        if max(lengths) != frames:
            notes.append(f'the columns are cut to {frames} frames, the shortest, after '
                         'resampling')
        data = np.stack([v[:frames] for v in values], axis=1)
        seg: dict[str, Any] | None = None
        if segment is not None:
            start_s = float(segment.get('start_s', 0.0) or 0.0)
            end_s = segment.get('end_s')
            a = round(start_s * target)
            b = frames if end_s is None else round(float(end_s) * target)
            if not 0 <= a < b <= frames:
                raise DriveFileError(f'the segment {start_s:g} to {end_s} s is not inside the '
                                     f'record of {frames / target:.9g} s')
            data = data[a:b]
            seg = {'start_frame': a, 'frames': b - a, 'start_s': a / target,
                   'end_s': (b - 1) / target}
        frames = data.shape[0]
        if frames > REFERENCE_MAX_FRAMES:
            raise DriveFileError(f'the set is {frames} frames at {target:.10g} samples per '
                                 f'second, over the cap of {REFERENCE_MAX_FRAMES}; keep a '
                                 'segment, or a lower rate')
        if frames < REFERENCE_MIN_FRAMES:
            raise DriveFileError(f'the set is {frames} frame; a set holds at least '
                                 f'{REFERENCE_MIN_FRAMES}')
        # conditioning: the mean, the high-pass, the ends
        dt = 1.0 / target
        cond: dict[str, Any] = {'remove_mean': bool(remove_mean), 'highpass_hz': None,
                                'highpass': None, 'fix_ends': bool(fix_ends), 'taper_s': None,
                                'channels': []}
        if highpass_hz is not None:
            hz = _positive(highpass_hz, 'the high-pass')
            if hz >= target / 2:
                raise DriveFileError(f'the high-pass at {hz:g} Hz is not under the set\'s '
                                     f'Nyquist frequency, {target / 2:g} Hz')
            cond['highpass_hz'] = hz
            cond['highpass'] = (f'Butterworth order {HIGHPASS_ORDER}, run forward and back '
                                '(zero phase, twice the order in magnitude)')
        taper = taper_samples(frames, target, taper_s) if fix_ends else 0
        if fix_ends:
            cond['taper_s'] = taper / target
        for c, col in enumerate(asked):
            x = data[:, c].copy()
            before = _rms(x)
            mean = float(np.mean(x))
            if remove_mean:
                x -= mean
            if cond['highpass_hz'] is not None:
                x = _highpass(x, target, cond['highpass_hz'])
            a = b = 0.0
            if fix_ends and np.any(x):
                x, a, b = put_at_rest(x, dt, taper)
            if not fix_ends and not ends_at_rest(x):
                raise DriveFileError(
                    f'{col.name}: its first or last value is over {ENDS_AT_REST:g} of its peak, '
                    'so its ends are not at rest; fix the ends, or keep a segment that '
                    'starts and ends at rest')
            data[:, c] = x
            cond['channels'].append({'name': col.name, 'mean': mean, 'a': a, 'b': b,
                                     'rms_before': before, 'rms_after': _rms(x)})
        units = []
        for col in asked:
            held = col.held
            assert held is not None
            unit = held.signal.unit or col.unit
            if unit is None:
                raise DriveFileError(f'{col.name}: its source states no unit and none was '
                                     'given; a reference is in engineering units')
            units.append(str(unit).strip())
        stem = next((os.path.splitext(os.path.basename(s.path))[0] for s in opened
                     if s.path and s.format != 'project'), names[0])
        folder = _claim(out, default_reference_folder(), stem)
        try:
            src_records = []
            for src in opened:
                if src.format == 'project':
                    digest = hashlib.sha256()
                    for col in asked:
                        if opened[col.origin] is src and col.held is not None:
                            part = col.held.fetch(0, col.held.signal.samples)
                            digest.update(np.ascontiguousarray(part, dtype='<f8').tobytes())
                    sha = digest.hexdigest()
                else:
                    sha = _file_sha256(src.path) if src.path else None
                src_records.append({'path': src.path, 'sha256': sha, 'format': src.format})
            channels = [{'name': col.name, 'unit': unit, 'polarity': col.polarity,
                         'source': {'source': col.origin, 'signal': col.held.signal.key,
                                    'rate_hz': own[k]},
                         'resampled': resampled[k]}
                        for k, (col, unit) in enumerate(zip(asked, units, strict=True))
                        if col.held is not None]
            sidecar = _write_reference(folder, data, target, channels, seg, cond, src_records,
                                       notes, created_utc)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return ReferenceConversion(folder, sidecar, notes)


def _write_reference(folder: str, data: np.ndarray, rate: float,
                     channels: Sequence[Mapping[str, Any]], segment: Mapping[str, Any] | None,
                     conditioning: Mapping[str, Any], sources: Sequence[Mapping[str, Any]],
                     notes: Sequence[str], created_utc: str | None) -> dict[str, Any]:
    """Write `reference_set.bin` then `reference_set.json`, each to a
    temporary name renamed into place."""
    digest = hashlib.sha256()
    binary = os.path.join(folder, REFERENCE_BINARY_FILE)
    raw = np.ascontiguousarray(data, dtype=SAMPLE_DTYPE).tobytes()
    with open(binary + '.partial', 'wb') as f:
        f.write(REFERENCE_MAGIC)
        f.write(raw)
    digest.update(REFERENCE_MAGIC)
    digest.update(raw)
    asked_first(folder)
    once_free(os.replace, binary + '.partial', binary)
    sidecar = {
        'format': REFERENCE_FORMAT,
        'version': REFERENCE_FORMAT_VERSION,
        'rate_hz': float(rate),
        'frames': int(data.shape[0]),
        'columns': [dict(c) for c in channels],
        'segment': dict(segment) if segment is not None else None,
        'conditioning': dict(conditioning),
        'sha256': digest.hexdigest(),
        'sources': [dict(s) for s in sources],
        'notes': list(notes),
        'tool': _tool(),
        'created_utc': created_utc if created_utc is not None else _utc_now(),
    }
    side = os.path.join(folder, REFERENCE_SIDECAR_FILE)
    with open(side + '.partial', 'w', encoding='utf-8') as f:
        f.write(json.dumps(sidecar, indent=2, ensure_ascii=False) + '\n')
    once_free(os.replace, side + '.partial', side)
    return sidecar


def read_reference(folder: str | os.PathLike) -> ReferenceSet:
    """Read a reference set folder, checked as the control service checks
    it: the format, the magic, the size, the SHA-256, every value finite,
    and every column's ends at rest.

    Parameters
    ----------
    folder : str or os.PathLike
        The reference set folder.

    Returns
    -------
    ReferenceSet
        Its values, `(frames, columns)` float64 in each column's unit, and
        its sidecar.

    Raises
    ------
    ValueError
        When a check fails, saying which.
    """
    folder = os.path.abspath(os.fspath(folder))
    with reading(folder, 'a reference set', DriveFileError):
        return _read_reference(folder)


def _read_reference(folder: str) -> ReferenceSet:
    side = os.path.join(folder, REFERENCE_SIDECAR_FILE)
    if not os.path.isfile(side):
        raise DriveFileError(f'{folder}: no {REFERENCE_SIDECAR_FILE}; it is not a reference '
                             'set, or its writing did not finish')
    sidecar = read_json(side, side, DriveFileError)
    if (sidecar.get('format') != REFERENCE_FORMAT
            or sidecar.get('version') != REFERENCE_FORMAT_VERSION):
        raise DriveFileError(f'{folder}: not a version {REFERENCE_FORMAT_VERSION} '
                             f'{REFERENCE_FORMAT} folder')
    names = [str(c['name']) for c in sidecar['columns']]
    units = [str(c['unit']) for c in sidecar['columns']]
    frames, width = int(sidecar['frames']), len(names)
    binary = os.path.join(folder, REFERENCE_BINARY_FILE)
    size = os.path.getsize(binary)
    want = len(REFERENCE_MAGIC) + SAMPLE_BYTES * width * frames
    if size != want:
        raise DriveFileError(f'{binary} is {size} bytes; {frames} frames of {width} columns '
                             f'are {want}')
    with open(binary, 'rb') as f:
        if f.read(len(REFERENCE_MAGIC)) != REFERENCE_MAGIC:
            raise DriveFileError(f'{binary} does not start as a reference set')
    if _file_sha256(binary) != sidecar['sha256']:
        raise DriveFileError(f'{binary} does not match the SHA-256 its sidecar records; it '
                             'changed after it was written')
    values = np.fromfile(binary, dtype=SAMPLE_DTYPE,
                         offset=len(REFERENCE_MAGIC)).reshape(frames, width)
    if not np.all(np.isfinite(values)):
        frame, column = (int(v[0]) for v in np.nonzero(~np.isfinite(values)))
        raise DriveFileError(f'{names[column]}: frame {frame + 1} is not a finite number')
    for c, name in enumerate(names):
        if not ends_at_rest(values[:, c]):
            raise DriveFileError(f'{name}: its ends are not at rest')
    return ReferenceSet(folder, values, float(sidecar['rate_hz']), names, units, sidecar)
