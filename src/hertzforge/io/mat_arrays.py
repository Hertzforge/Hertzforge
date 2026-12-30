"""Time histories from any MATLAB file, by the variables the caller names.

    from hertzforge.io import mat_arrays

    mat_arrays.arrays('run.mat')          # what the file holds, with shapes
    found = hertzforge.import_file('run.mat', format='mat_arrays',
                                   data='accel', time='t', units='g')
    found = hertzforge.import_file('run.mat', format='mat_arrays',
                                   data=['ch1', 'ch2'], sample_rate='fs')

A `.mat` written by a person's own script says nowhere which variable is
the time and which are channels, and guessing from their names would read
the wrong one sooner or later. So `arrays` lists what is there and the
caller says: `data`, and `time`, `sample_rate` or `time_step`. It is
chosen by name (``format='mat_arrays'``); a `.mat` opened without a format
is read as the project layout (`io.matlab`) or as SignalCalc's export.

Files to version 7 are read by scipy, and version 7.3, which is HDF5, by
h5py. A field of a struct is named with a dot (``run.accel``), in both.

**Channels.** Each name in `data` is a vector, one channel, or a matrix
of several. A matrix's channels are its columns where its rows are as many
as the times, and its rows where its columns are; a square one, or one
with no time vector and fewer rows than columns, is refused until
`channels_in` says. A channel is called by its variable, with its column
counted from 1 where there are several, unless `names` renames it.

**Time.** A time vector is read as it stands (`channel_records.clock`): one
that is uneven is kept, its gaps in the history's `abscissa`, with a
note, and nothing is resampled. One stored in single precision is uneven
by that rounding alone and is read as the even step it was. A rate given
beside a time vector must agree with it.

**Units** are the caller's to state; a `.mat` has no place for them. A
channel without one is left undeclared and the import says so.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .apart import open_hdf5
from .channel_records import agreed_rate, clock, history_of, positive_rate, say, table_of
from .refusals import UncheckedFile, words

SUFFIX = '.mat'
#: MATLAB's numeric classes that hold real samples
_CLASSES = frozenset({'double', 'single', 'int8', 'uint8', 'int16', 'uint16',
                      'int32', 'uint32', 'int64', 'uint64'})


@dataclass(frozen=True)
class MatArray:
    """One real numeric array of a `.mat`: its name as `data`, `time` and the
    rest take it, its shape as MATLAB shows it, and its numeric type."""

    name: str
    shape: tuple[int, ...]
    dtype: str

    @property
    def is_scalar(self) -> bool:
        """Whether it holds one number, as a rate or a step does."""
        return int(np.prod(self.shape)) == 1


def sniff(path: str | os.PathLike) -> bool:
    """Whether `path` is a `.mat` holding at least one real numeric array."""
    if not str(path).lower().endswith(SUFFIX):
        return False
    try:
        return bool(arrays(path))
    except Exception:  # noqa: BLE001 - sniffers must not raise on foreign files
        return False


def _is_hdf5(path: str) -> bool:
    import h5py

    return bool(h5py.is_hdf5(path))


def _struct_fields(prefix: str, value: Any, out: dict[str, np.ndarray]) -> None:
    """The real numeric arrays under a version 5 struct, by dotted name. An
    array of several structs is passed over: its elements have no names."""
    if isinstance(value, np.ndarray) and value.dtype == object and value.size == 1:
        value = value.flat[0]
    names = getattr(value, '_fieldnames', None)
    if names is not None:
        for name in names:
            _struct_fields(f'{prefix}.{name}', getattr(value, name), out)
    elif isinstance(value, np.ndarray) and value.dtype.kind in 'iuf' and value.size:
        out[prefix] = value


def _v5(path: str, wanted: Sequence[str] | None = None) -> dict[str, np.ndarray]:
    """The arrays of a version 5 file, or only those the names in `wanted`
    fall in."""
    from .mat5 import loadmat

    tops = None if wanted is None else sorted({name.split('.')[0] for name in wanted})
    raw = loadmat(path, struct_as_record=False, variable_names=tops)
    out: dict[str, np.ndarray] = {}
    for name, value in raw.items():
        if not name.startswith('__'):
            _struct_fields(name, value, out)
    return out


def _v73(f: Any) -> dict[str, Any]:
    """The datasets of a version 7.3 file that are real numeric arrays, by
    dotted name. MATLAB's own bookkeeping ('#refs#') is not among them."""
    import h5py

    out = {}

    def visit(name: str, item: Any) -> None:
        if name.startswith('#') or not isinstance(item, h5py.Dataset):
            return
        kind = item.attrs.get('MATLAB_class', b'')
        kind = kind.decode() if isinstance(kind, bytes) else str(kind)
        if (item.dtype.kind in 'iuf' and item.size and 'MATLAB_empty' not in item.attrs
                and (not kind or kind in _CLASSES)):
            out[name.replace('/', '.')] = item

    f.visititems(visit)
    return out


def arrays(path: str | os.PathLike) -> list[MatArray]:
    """The real numeric arrays a `.mat` holds, for choosing among them.

    Text, logical, complex, sparse and cell variables are left out, since
    none holds a channel's samples. The samples themselves are read only
    for a version 5 file's structs, whose fields its directory does not list.

    Parameters
    ----------
    path : str or os.PathLike
        The `.mat`, of any version from 5 to 7.3.

    Returns
    -------
    list of MatArray
        In name order.

    Raises
    ------
    ValueError
        For a file that is not a readable `.mat`.
    """
    path = str(path)
    base = os.path.basename(path)
    try:
        if _is_hdf5(path):
            with open_hdf5(path) as f:
                # MATLAB's rows x columns is stored columns first
                found = {name: MatArray(name, tuple(int(n) for n in item.shape[::-1]),
                                        str(item.dtype))
                         for name, item in _v73(f).items()}
        else:
            from .mat5 import whosmat

            found, structs = {}, []
            for name, shape, kind in whosmat(path):
                if kind == 'struct':
                    structs.append(name)
                elif kind in _CLASSES and int(np.prod(shape)):
                    found[name] = MatArray(name, tuple(int(n) for n in shape), kind)
            if structs:
                found.update({name: MatArray(name, value.shape, str(value.dtype))
                              for name, value in _v5(path, structs).items()})
    except (OSError, UncheckedFile):
        raise
    except Exception as error:  # noqa: BLE001 - scipy's refusals vary by fault
        raise ValueError(f'{base} is not a readable MATLAB file ({words(error)})') from None
    return [found[name] for name in sorted(found)]


def _listed(found: Sequence[MatArray]) -> str:
    said = ', '.join(f'{a.name} ({" x ".join(map(str, a.shape))})' for a in found[:20])
    return (said + (', …' if len(found) > 20 else '')) or 'no real numeric array'


def _read(path: str, wanted: Sequence[str]) -> dict[str, np.ndarray]:
    """The arrays named, as MATLAB holds them."""
    if _is_hdf5(path):
        with open_hdf5(path) as f:
            held = _v73(f)
            return {name: held[name][()].T for name in wanted}
    held = _v5(path, wanted)
    return {name: held[name] for name in wanted}


def _columns(name: str, values: np.ndarray, samples: int | None,
             channels_in: str | None) -> np.ndarray:
    """An array as (channels, samples), refused where the file does not say
    which way round it is."""
    if values.ndim > 2:
        raise ValueError(f'{name} has {values.ndim} dimensions; channels are a vector '
                         'or a matrix')
    values = np.atleast_2d(values)
    if 1 in values.shape:
        out = values.reshape(1, -1)
    else:
        rows, columns = values.shape
        if channels_in is None and samples is not None and rows != columns:
            channels_in = ('columns' if rows == samples else
                           'rows' if columns == samples else None)
            if channels_in is None:
                raise ValueError(f'{name} is {rows} x {columns}, and neither is the '
                                 f'{samples} samples of the time')
        elif channels_in is None and rows > columns:
            channels_in = 'columns'
        if channels_in is None:
            raise ValueError(f'{name} is {rows} x {columns}, which does not say whether '
                             "its channels are its columns or its rows; give channels_in="
                             "'columns' or 'rows'")
        out = values.T if channels_in == 'columns' else values
    if samples is not None and out.shape[1] != samples:
        raise ValueError(f'{name} holds {out.shape[1]} samples and the time holds '
                         f'{samples}')
    return np.asarray(out, dtype=np.float64)


def load(path: str | os.PathLike, data: str | Sequence[str] | None = None,
         time: str | None = None, sample_rate: float | str | None = None,
         time_step: float | str | None = None, time_unit: str = 's',
         channels_in: str | None = None, names: Sequence[str] | None = None,
         units: Any = None, quantities: Any = None) -> dict[str, Any]:
    """The variables named, read as a time history and its channel table.

    Parameters
    ----------
    path : str or os.PathLike
        The `.mat`.
    data : str or sequence of str
        The variables holding the channels.
    time : str, optional
        The variable holding the time of every sample.
    sample_rate, time_step : float or str, optional
        Samples per second, or seconds per sample: a number, or the name of
        a variable holding one.
    time_unit : str, default 's'
        The unit of `time` and of `time_step`.
    channels_in : {'columns', 'rows'}, optional
        Which way a matrix holds its channels, where its shape does not say.
    names, units, quantities
        As for `delimited.read_delimited`.

    Returns
    -------
    dict
        'time_data', the `TimeHistory`, and 'channel_table', its
        `ChannelTable`.

    Raises
    ------
    ValueError
        For a variable that is not there (the message lists those that
        are), no time and no rate, two that disagree, arrays of different
        lengths, and anything `channel_records` refuses.
    """
    from ..units import dimension_of, si_factor

    path = str(path)
    base = os.path.basename(path)
    held = {a.name: a for a in arrays(path)}
    listing = _listed(list(held.values()))
    if not data:
        raise ValueError(f'{base}: say which variable holds the channels with data=; it '
                         f'holds {listing}')
    data = [data] if isinstance(data, str) else list(data)
    if channels_in not in (None, 'columns', 'rows'):
        raise ValueError(f"channels_in is 'columns' or 'rows', not {channels_in!r}")
    if dimension_of(time_unit) != 'time':
        raise ValueError(f'time_unit {time_unit!r} is not a unit of time')
    scale = si_factor(time_unit, 'time')
    wanted = [*data, *(v for v in (time, sample_rate, time_step) if isinstance(v, str))]
    for name in wanted:
        if name not in held:
            raise ValueError(f'{base} has no real numeric array {name!r}; it holds '
                             f'{listing}')
    values = _read(path, wanted)

    def number(given: float | str | None, what: str) -> float | None:
        if given is None:
            return None
        if isinstance(given, str):
            if not held[given].is_scalar:
                raise ValueError(f'{base}: {what} names {given}, which holds '
                                 f'{values[given].size} values; it is one number')
            return positive_rate(values[given].flat[0], f'{base}: {given}')
        return positive_rate(given, what)

    rate, step = number(sample_rate, 'sample_rate'), number(time_step, 'time_step')
    if step is not None:
        step *= scale
        if rate is not None:
            agreed_rate(step, rate, f'{base}: time_step')
        rate = 1.0 / step if rate is None else rate
    notes: list[str] = []
    try:
        if time is not None:
            raw = values[time]
            if raw.size != max(raw.shape):
                raise ValueError(f'{time} is {" x ".join(map(str, raw.shape))}; a time is '
                                 'one vector')
            seconds = raw.astype(np.float64).ravel() * scale
            # single precision holds a time to its own spacing, which grows
            # through the record
            reach = (np.spacing(np.abs(raw.ravel())).astype(np.float64) * scale / 2.0
                     if raw.dtype == np.float32 else 0.0)
            abscissa, notes = clock(seconds, f'the time {time}', stated_rate=rate,
                                    reach=reach)
        elif rate is None:
            raise ValueError('say when the samples were taken with time=, sample_rate= or '
                             f'time_step=; it holds {listing}')
        samples = len(abscissa) if time is not None else None
        blocks = [_columns(name, values[name], samples, channels_in) for name in data]
        lengths = {name: block.shape[1] for name, block in zip(data, blocks, strict=True)}
        if len(set(lengths.values())) > 1:
            said = ', '.join(f'{name} {n}' for name, n in lengths.items())
            raise ValueError(f'the channels hold different numbers of samples: {said}')
        if time is None:
            samples = blocks[0].shape[1]
            if samples < 2:
                raise ValueError(f'{data[0]} holds {samples} sample; a time history '
                                 'needs two')
            abscissa = np.arange(samples) / rate
        channels = [name if len(block) == 1 else f'{name} {k + 1}'
                    for name, block in zip(data, blocks, strict=True)
                    for k in range(len(block))]
        comments = [f'{channel} of {base}' for channel in channels]
        history, _labels, settled, more = history_of(
            abscissa, np.vstack(blocks), channels=channels, name=base, names=names,
            units=units, quantities=quantities, comments=comments)
    except ValueError as error:
        said = str(error)
        raise ValueError(said if said.startswith(base) else f'{base}: {said}') from None
    say(base, notes + more)
    return {'time_data': history,
            'channel_table': table_of(history.response_dof, settled.units,
                                      settled.quantity, comments)}
