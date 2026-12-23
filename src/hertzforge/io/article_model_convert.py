"""Article models made from something else than a measurement of one.

`from_identification` turns the identification a MIMO Random run saved into a
model with one level, by "A Model Converted From a Saved Identification" in
`docs/article-model.md`. The saved file holds matrices and nothing of what they
were measured on, so the run folder of the run that measured it is needed too:
the setup, the channel table, the station and the time are taken from there.

`from_plant_file` computes a model from the definition of a simulated structure
(`docs/plant-file.md`). Nothing is measured: it is what tests and worked
examples use where a measured model would be.

Both write the folder with `hertzforge.io.article_model.write`.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from hertzforge import __version__

from . import run_folder
from .article_model import (
    ArticleModel,
    _length,
    _need,
    _parse,
    _unpacked,
    highest_reached,
    packed,
    write,
)

IDENTIFICATION_FORMAT = 'hertzforge-mimo-identification/1'
#: how a model made from a plant file says what it came from
PLANT_FORMAT = 'hertzforge-plant-file'
#: the gates a model with no repeat survey is given
FLOOR_GATES = {'current_below': 0.05, 'changed_above': 0.10, 'basis': 'floor'}
#: with more gauges than this only the controls and limits keep cross spectra
FULL_GAUGES = 24

_DIRECTION = re.compile(r'R?[XYZ][+-]\Z')
_DOF = re.compile(r'(\d+)(R?[XYZ][+-])\Z')
_DTYPES = {'f64': '<f8', 'c64': '<c16'}


# --- A saved identification -------------------------------------------------------


@dataclass(frozen=True)
class SavedIdentification:
    """The identification a MIMO Random run saved, every line of its grid.

    Attributes:
        sidecar: `identification.json` as parsed.
        sha256: The hash of `identification.bin`.
        arrays: The arrays by name, a packed one as it is packed.
    """

    sidecar: dict[str, Any]
    sha256: str
    arrays: dict[str, np.ndarray]


def read_identification(folder: str | os.PathLike) -> SavedIdentification:
    """Read `identification.bin` and `identification.json` from a folder.

    Parameters
    ----------
    folder : path-like
        The folder the identification was saved in, or either file.

    Returns
    -------
    SavedIdentification
        What the files hold.
    """
    folder = os.path.abspath(os.fspath(folder))
    if os.path.isfile(folder):
        folder = os.path.dirname(folder)
    data = {}
    for name in ('identification.json', 'identification.bin'):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            raise FileNotFoundError(f'{folder} holds no saved identification: it has no {name}')
        with open(path, 'rb') as f:
            data[name] = f.read()
    sidecar = _parse(data['identification.json'], 'identification.json')
    raw = data['identification.bin']
    _need(sidecar.get('format') == IDENTIFICATION_FORMAT,
          f'identification.json is "{sidecar.get("format")}", and this reads '
          f'"{IDENTIFICATION_FORMAT}"')
    arrays = {}
    try:
        for entry in sidecar['arrays']:
            shape, name = [int(n) for n in entry['shape']], entry['name']
            if entry['packed']:
                shape = [shape[0], shape[1] * (shape[1] + 1) // 2]
            dtype = np.dtype(_DTYPES[entry['kind']])
            start, length = int(entry['offset_bytes']), int(entry['len_bytes'])
            _need(length == math.prod(shape) * dtype.itemsize and 0 <= start
                  and start + length <= len(raw),
                  f'identification.bin does not hold "{name}" where the sidecar says')
            arrays[name] = np.frombuffer(raw, dtype, math.prod(shape), start).reshape(shape)
        for name in ('g_cc', 'g_rd', 'g_dd', 'noise'):
            _need(name in arrays, f'the saved identification has no "{name}"')
        for name in ('setup_hash', 'drive_vrms', 'level_db', 'frames', 'lag_frames'):
            _need(name in sidecar, f'the saved identification has no "{name}"')
    except (KeyError, TypeError) as error:
        raise ValueError(f'identification.json is not a saved identification\'s: {error!r}'
                         ) from None
    return SavedIdentification(sidecar, hashlib.sha256(raw).hexdigest(), arrays)


def from_identification(identification: str | os.PathLike, run: str | os.PathLike,
                        out: str | os.PathLike, *, name: str | None = None,
                        serial: str | None = None,
                        quantity_units: Sequence[str] | None = None) -> ArticleModel:
    """Convert a saved MIMO Random identification to a model with one level.

    Parameters
    ----------
    identification : path-like
        The folder the identification was saved in.
    run : path-like
        The run folder of the run that measured it. A run on another setup is
        refused by the setup hash, and so is a run that only loaded the
        identification, since when and on what it was measured is then not in
        its record.
    out : path-like
        The model's folder, which may not hold a model.
    name : str, optional
        The test article's design name. The run's article when left out.
    serial : str, optional
        The article's serial number. Without one the model is never taken for
        a model of the same unit.
    quantity_units : sequence of str, optional
        The unit of each controlled quantity of a run controlled in virtual
        coordinates, which its setup does not state. Needed there and
        refused elsewhere.

    Returns
    -------
    ArticleModel
        The model as written.
    """
    saved = read_identification(identification)
    folder = run_folder.read(run)
    _need(folder.test == 'mimo_random', f'{folder.name} is a {folder.test} run, not a MIMO '
                                        'Random one')
    try:
        header = _converted(saved, folder, name, serial, quantity_units)
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError(f'{folder.name}\'s record lacks something the conversion needs: '
                         f'{error!r}') from None
    return write(out, header)


def _converted(saved: SavedIdentification, folder: run_folder.RunFolder, name: str | None,
               serial: str | None, quantity_units: Sequence[str] | None) -> dict[str, Any]:
    setup, manifest = folder.setup['resolved'], folder.manifest
    said = saved.sidecar
    if setup['setup_hash'] != said['setup_hash']:
        raise ValueError(f'the identification was measured on another setup (hash '
                         f'{said["setup_hash"]}) than {folder.name}\'s ({setup["setup_hash"]})')
    _measured_by(saved, folder)
    channels, estimation = setup['channels'], setup['estimation']
    rate, frame = float(estimation['fs_hz']), int(estimation['n_pts'])
    overlap, frames = float(estimation['overlap']), int(said['frames'])
    lo, hi = (int(k) for k in setup['reference']['band'])
    held = {key: saved.arrays[key][lo:hi] for key in ('g_cc', 'g_rd', 'g_dd', 'noise')}
    lines = frame // 2 + 1
    n_c, n_l, n_d = (len(channels[k]) for k in ('controls', 'limits', 'drives'))
    shapes = {'g_cc': (lines, n_c * (n_c + 1) // 2), 'noise': (lines, n_c * (n_c + 1) // 2),
              'g_dd': (lines, n_d * (n_d + 1) // 2), 'g_rd': (lines, n_c + n_l, n_d)}
    for key, shape in shapes.items():
        _need(saved.arrays[key].shape == shape, f'the saved "{key}" is '
              f'{saved.arrays[key].shape}, and the setup makes it {shape}')

    rows = {row['index']: row for row in folder.rows}
    order = [(entry['channel'], role) for part, role in
             (('controls', 'control'), ('limits', 'limit'), ('drives', 'drive'))
             for entry in channels[part]]
    transform = _transformations(setup, quantity_units)
    df = rate / frame
    control = _unpacked(held['g_cc'], n_c)
    controlled = control
    if 'response' in transform:
        t = transform['response']['values'][0]
        controlled = t @ control @ t.conj().T
    level_reference = _level_reference(folder, setup, df)
    reached = _band_rms(np.einsum('lii->li', controlled).real, df)
    gauges = [*_band_rms(np.einsum('lii->li', control).real, df).tolist(), *[None] * n_l]
    overall_db = _overall_db(reached, np.array(level_reference['rms']))

    drive = _unpacked(held['g_dd'], n_d)
    matrices = {'response': _real_diagonal(held['g_cc'], n_c),
                'drive': _real_diagonal(held['g_dd'], n_d), 'cross': held['g_rd']}
    if np.any(saved.arrays['noise']):
        matrices['noise'] = _real_diagonal(held['noise'], n_c)
    floor, played = _directions(drive)
    matrices.update(played)
    level_reached = {'statistic': 'band_rms', 'gauges': gauges, 'overall_db': overall_db}
    windows = {'hann': 'hann', 'rectangular': 'boxcar'}
    identity: dict[str, Any] = {'design': {'name': _design(name, manifest)}}
    if serial is not None:
        identity['unit'] = {'serial': serial}
    identity['setup'] = {'channels': [_table_row(rows[index], role) for index, role in order],
                         'station': _station(manifest['station'])}
    if transform:
        identity['setup']['transformations'] = transform
    return {
        'identity': identity,
        'provenance': {
            'source': folder.source, 'made_by': 'converted', 'measured': _began(folder),
            'run': {'run_uid': manifest['run_uid'], 'test': folder.test, 'folder': folder.name},
            'software': _software(),
            'converted_from': {'format': IDENTIFICATION_FORMAT, 'sha256': f'sha256:{saved.sha256}',
                               'setup_hash': said['setup_hash']}},
        'grid': {'df_hz': df, 'lines': lines, 'band': [lo, hi], 'sample_rate_hz': rate,
                 'frame_length': frame},
        'storage': _storage([index for index, role in order if role != 'drive'],
                            [index for index, role in order if role == 'control'], []),
        'level_reference': level_reference,
        'levels': [{
            'reached': level_reached,
            'signal': {'kind': 'random_survey'},
            'drive_rms_v': _band_rms(np.einsum('lii->li', drive).real, df).tolist(),
            **_time_at_level(frames, overlap, frame, rate, folder.log),
            'random': {'frames': frames, 'overlap': overlap,
                       'window': windows[estimation['window']],
                       'delay': {'aligned_s': int(said['lag_frames']) / rate, 'applied_s': 0},
                       **floor, 'matrices': matrices}}],
        'limits': _limits(channels),
        'surveys': {'reference_level': 0, 'gates': dict(FLOOR_GATES)},
        'validity': {'band': [lo, hi], 'highest': highest_reached([level_reached])},
    }


def _time_at_level(frames: int, overlap: float, frame: int, rate: float,
                   log: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """The time the article was driven: from the run's log, every time it was in
    the identification with the level search in it, or else the length of the
    averaged record, which is a lower bound."""
    record = (1 + (frames - 1) * (1 - overlap)) * frame / rate
    entered, driven = None, 0
    for entry in log:
        data = entry.get('data') or {}
        if data.get('from') == 'sys_id' and entered is not None:
            driven += entry['frame'] - entered
            entered = None
        if data.get('to') == 'sys_id':
            entered = entry.get('frame')
    # a log that stops short of the averaged record did not count the time
    if driven / rate >= record:
        return {'time_at_level_s': driven / rate, 'time_basis': 'measured'}
    return {'time_at_level_s': record, 'time_basis': 'from_frames'}


def _real_diagonal(upper: np.ndarray, n: int) -> np.ndarray:
    """A packed matrix with the rounding on its diagonal's imaginary part gone."""
    row, column = np.triu_indices(n)
    out = np.array(upper)
    out[:, row == column] = out[:, row == column].real
    return out


def _directions(drive: np.ndarray) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """The floor and the record of the directions measured, when the drives did
    not play every direction on some line; nothing when they did."""
    value, vector = np.linalg.eigh(drive)
    value, vector = value[:, ::-1], vector[:, :, ::-1]
    floor = value.shape[1] * 2.0 ** -52
    measured = (value > floor * value[:, :1]) & (value > 0.0)
    if measured.all():
        return {}, {}
    return {'direction_floor': floor}, {
        'directions': vector, 'direction_source': np.where(measured, 0, -1).astype(np.int32)}


def _measured_by(saved: SavedIdentification, folder: run_folder.RunFolder) -> None:
    """Refuse a run that did not measure this very identification: the source,
    the station and the time would be another run's."""
    result = folder.results.get('identification')
    _need(result is not None, f'{folder.name} recorded no identification')
    said, was = saved.sidecar, result.description
    _need(was.get('loaded') is False, f'{folder.name} loaded its identification and did not '
          'measure it; give the run that measured it')
    same = all(was.get(key) == said[key] for key in ('frames', 'lag_frames', 'level_db'))
    same &= np.array_equal(result.arrays['drive_vrms'], said['drive_vrms'])
    _need(same, f'{folder.name} measured another identification on this setup: its frames, lag, '
                'level or drive rms are not the saved one\'s')


def _began(folder: run_folder.RunFolder) -> dict[str, Any]:
    """The run's start, by its manifest."""
    start = folder.manifest['start']
    when = {'unix': start['unix']}
    if isinstance(start.get('utc_offset_s'), int):
        when['utc_offset_s'] = start['utc_offset_s']
    return when


def _software() -> dict[str, Any]:
    """The program writing the model: this one, not the one that ran the test."""
    return {'version': __version__}


def _design(name: str | None, manifest: Mapping[str, Any]) -> str:
    given = manifest.get('article') if name is None else name
    _need(isinstance(given, str) and given.strip(),
          'the test article has no name: the run does not state one, so give it')
    return given.strip()


def _text(value: Any) -> str | None:
    return str(value).strip() or None if value is not None else None


def _table_row(row: Mapping[str, Any], role: str) -> dict[str, Any]:
    """A channel table's row as a model's, what the table does not state left
    out."""
    out: dict[str, Any] = {'channel': row['index'],
                           'label': _text(row.get('description')) or str(row['index'])}
    node, direction = row.get('node'), _text(row.get('direction'))
    if node not in (None, '') and direction and _DIRECTION.match(direction):
        out.update(node=int(node), direction=direction)
    out['role'] = role
    if role == 'drive':
        out['units'] = 'V'
        return out
    if _text(row.get('channel_type')):
        out['quantity'] = _text(row['channel_type'])
    _need('node' not in out or 'quantity' in out, f'channel {row["index"]} has a node and no '
          'channel type, so nothing could be matched with it; give its type in the channel table')
    out['units'] = row['units']
    if row.get('polarity') in ('positive', 'negative'):
        out['polarity'] = row['polarity']
    sensor = {key: _text(row.get(column)) for key, column in
              (('make', 'make'), ('model', 'model'), ('serial', 'serial_number'))}
    if any(sensor.values()):
        out['sensor'] = {key: value for key, value in sensor.items() if value}
    # the table does not say where a sensitivity came from
    out['sensitivity'] = {'mv_per_unit': row['sensitivity_mv_per_eu'], 'source': 'not_stated'}
    return out


def _station(station: Mapping[str, Any]) -> dict[str, Any]:
    devices = []
    for device in station.get('devices') or ():
        listed = {'id': device['id'], 'model': _text(device.get('model')) or device['id'],
                  'serial': _text(device.get('serial'))}
        devices.append({key: value for key, value in listed.items() if value})
    out = {'kind': station['kind'], 'devices': devices}
    record = (station.get('calibration') or {}).get('sha256')
    if record:
        out['calibration_record_sha256'] = f'sha256:{str(record).removeprefix("sha256:")}'
    if station.get('experimental'):
        out['experimental'] = True
    return out


def _transformations(setup: Mapping[str, Any],
                     units: Sequence[str] | None) -> dict[str, Any]:
    space = setup['space']
    if space['kind'] == 'physical':
        _need(units is None, 'the run was controlled at its channels, whose units its table has; '
                             'units are given for virtual coordinates only')
        return {}

    def values(matrix: Mapping[str, Any]) -> np.ndarray:
        return np.array(matrix['values'], dtype=complex).reshape(1, matrix['rows'],
                                                                 matrix['cols'])

    _need(units is not None, 'the run was controlled in virtual coordinates, and its setup does '
                             f'not state their units; give one each for {", ".join(space["dofs"])}')
    _length(units, len(space['dofs']), 'the units of the controlled quantities')
    out: dict[str, Any] = {'response': {
        'rows': list(space['dofs']), 'units': list(units),
        'columns': [c['channel'] for c in setup['channels']['controls']],
        'values': values(space['response_transform'])}}
    if space.get('drive_transform'):
        matrix = values(space['drive_transform'])
        out['drive'] = {'rows': [d['channel'] for d in setup['channels']['drives']],
                        'columns': [f'Virtual Drive {k + 1}' for k in range(matrix.shape[2])],
                        'values': matrix}
    return out


def _level_reference(folder: run_folder.RunFolder, setup: Mapping[str, Any],
                     df: float) -> dict[str, Any]:
    result = folder.results.get('reference')
    _need(result is not None, f'{folder.name} did not record its reference')
    # quantities by quantities by lines, and an autospectrum has no sign of phase
    spectra = np.einsum('iil->li', result.arrays['values']).real
    out = {'description': f'The run\'s reference: {setup["reference"]["source"]}',
           'rms': _band_rms(spectra, df).tolist()}
    given = setup['reference']['given']
    if given.get('kind') == 'file' and given.get('sha256'):
        out['reference_sha256'] = f'sha256:{given["sha256"].removeprefix("sha256:")}'
    return out


def _limits(channels: Mapping[str, Any]) -> dict[str, Any]:
    """The limits the setup states: a limit channel's spectral density, and a
    drive's rms and peak."""
    response = [{'channel': x['channel'], 'statistic': 'psd', 'value': x['ceiling']}
                for x in channels['limits']]
    drive = [{'channel': x['channel'], 'statistic': statistic, 'value': x[key]}
             for x in channels['drives']
             for statistic, key in (('band_rms', 'ceiling_vrms'), ('peak', 'peak_v'))
             if x.get(key)]
    return {'response': response, 'drive': drive}


def _storage(gauges: list[int], full: list[int], diagonal: list[int]) -> dict[str, Any]:
    return {'form': 'full' if full == gauges else 'partial', 'full_gauges': full,
            'diagonal_gauges': diagonal, 'timing_level': 0}


def _band_rms(spectra: np.ndarray, df: float) -> np.ndarray:
    """Each column's rms over the band, from its autospectrum by lines."""
    return np.sqrt(np.maximum(spectra, 0.0).sum(axis=0) * df)


def _overall_db(rms: np.ndarray, reference: np.ndarray) -> float:
    square = float(np.mean((rms / reference) ** 2))
    _need(square > 0.0, 'the controlled quantities read nothing, which is no level')
    return 10.0 * math.log10(square)


# --- A simulated structure --------------------------------------------------------


@dataclass(frozen=True)
class _Mode:
    f_hz: float
    q: float
    drive_shape: np.ndarray
    output_shape: np.ndarray
    acceleration: bool


@dataclass(frozen=True)
class _Softening:
    modes: np.ndarray
    reference_rms: np.ndarray
    fraction: float


@dataclass(frozen=True)
class SimulatedStructure:
    """A plant file as read: the structure it defines.

    Attributes:
        name: Its name.
        sha256: The hash of the file.
        outputs, drives: Its rows, each `dof`, `unit` and, when stated,
            `quantity`.
        delay_samples: The transport delay every path has.
        noise_rms: The noise on every output, in the output's unit.
        modes: A modal structure's modes; empty for one given by its FRFs.
        constant: What is added to a modal structure's FRF on every line,
            outputs by drives.
        softening: How its modes soften, or None.
        frf_df_hz, frf: The FRF matrix and its line spacing, when it is given
            by one.
    """

    name: str
    sha256: str
    outputs: list[dict[str, str]]
    drives: list[dict[str, str]]
    delay_samples: int
    noise_rms: float
    modes: tuple[_Mode, ...] = ()
    constant: np.ndarray | None = None
    softening: _Softening | None = None
    frf_df_hz: float = 0.0
    frf: np.ndarray | None = None

    def response(self, frequency: np.ndarray, f_hz: np.ndarray) -> np.ndarray:
        """The structure's own FRF, lines by outputs by drives, with its modes
        at `f_hz`: no transport delay and no filter's error."""
        if self.frf is not None:
            at = np.arange(len(self.frf)) * self.frf_df_hz
            flat = self.frf.reshape(len(self.frf), -1)
            columns = [np.interp(frequency, at, flat[:, k].real, right=0.0)
                       + 1j * np.interp(frequency, at, flat[:, k].imag, right=0.0)
                       for k in range(flat.shape[1])]
            return np.stack(columns, axis=1).reshape(len(frequency), *self.frf.shape[1:])
        s = 2j * np.pi * frequency
        out = np.repeat(self.constant[None].astype(complex), len(frequency), axis=0)
        for mode, f_n in zip(self.modes, f_hz):
            w = 2.0 * np.pi * f_n
            top = s * s if mode.acceleration else s * w
            shape = top / (s * s + s * w / mode.q + w * w)
            out += shape[:, None, None] * np.outer(mode.output_shape, mode.drive_shape)
        return out


def read_plant_file(path: str | os.PathLike) -> SimulatedStructure:
    """Read a plant file (`docs/plant-file.md`).

    Parameters
    ----------
    path : path-like
        The file.

    Returns
    -------
    SimulatedStructure
        The structure it defines. A key the format does not have is refused
        by name.
    """
    with open(path, 'rb') as f:
        data = f.read()
    said = _parse(data, os.path.basename(os.fspath(path)))
    try:
        return _structure(said, hashlib.sha256(data).hexdigest(),
                          os.path.splitext(os.path.basename(os.fspath(path)))[0])
    except (KeyError, TypeError) as error:
        raise ValueError(f'{path} is not a plant file: {error!r}') from None


def _keys(value: Any, known: Sequence[str], what: str) -> dict[str, Any]:
    """An object's members that are not null, once every one is known."""
    _need(isinstance(value, dict), f'{what} is not an object')
    for key in value:
        _need(key in known, f'{what} has no "{key}"')
    return {key: item for key, item in value.items() if item is not None}


def _finite(value: Any, what: str) -> np.ndarray:
    try:
        out = np.asarray(value, dtype=float)
    except (TypeError, ValueError):
        raise ValueError(f'{what} is not numbers') from None
    _need(np.isfinite(out).all(), f'{what} is not finite')
    return out


def _structure(said: dict[str, Any], sha256: str, stem: str) -> SimulatedStructure:
    kind = said.get('kind')
    own = {'modal': ('modes', 'feedthrough', 'residual', 'discretization', 'softening'),
           'frf': ('frf',)}
    _need(kind in own, f'a structure of kind "{kind}" is not one a plant file has')
    said = _keys(said, ('kind', 'name', 'outputs', 'drives', 'transport_delay_samples',
                        'noise_rms', 'noise_seed', *own[kind]), 'the plant file')
    rows = {}
    for part in ('outputs', 'drives'):
        rows[part] = [_keys(row, ('dof', 'quantity', 'unit'), f'a row of "{part}"')
                      for row in said.get(part) or ()]
        _need(rows[part] and all(_text(row.get('dof')) and _text(row.get('unit'))
                                 for row in rows[part]),
              f'the plant file needs "{part}", each with a "dof" and a "unit"')
    size = (len(rows['outputs']), len(rows['drives']))
    delay, noise = said.get('transport_delay_samples', 0), said.get('noise_rms', 1e-4)
    _need(float(delay).is_integer() and delay >= 0,
          '"transport_delay_samples" is not a whole number of samples')
    _need(_finite(noise, '"noise_rms"') >= 0, '"noise_rms" is below zero')
    common = {'name': _text(said.get('name')) or stem, 'sha256': sha256, **rows,
              'delay_samples': int(delay), 'noise_rms': float(noise)}
    if kind == 'frf':
        held = _keys(said['frf'], ('df_hz', 're', 'im', 'block_frames'), 'the FRF')
        values = _finite(held['re'], '"re"') + 1j * _finite(held['im'], '"im"')
        df = float(_finite(held['df_hz'], '"df_hz"'))
        _need(df > 0 and values.ndim == 1 and values.size % (size[0] * size[1]) == 0
              and values.size >= 2 * size[0] * size[1],
              'the FRF is not at least two lines of outputs by drives')
        return SimulatedStructure(**common, frf_df_hz=df, frf=values.reshape(-1, *size))

    modes = []
    for k, listed in enumerate(said.get('modes') or ()):
        what = f'mode {k}'
        mode = _keys(listed, ('f_hz', 'q', 'drive_shape', 'output_shape', 'response'), what)
        answer = mode.get('response', 'bandpass')
        _need(answer in ('bandpass', 'acceleration'), f'{what}: response "{answer}" is not known')
        drive, output = (_finite(mode[key], what) for key in ('drive_shape', 'output_shape'))
        _need(drive.shape == size[1:] and output.shape == size[:1],
              f'{what} has {drive.size} drive and {output.size} output shape values, not '
              f'{size[1]} and {size[0]}')
        f_hz, q = (float(_finite(mode[key], what)) for key in ('f_hz', 'q'))
        _need(f_hz > 0 and q > 0, f'{what} needs a frequency and a Q above zero')
        modes.append(_Mode(f_hz, q, drive, output, answer == 'acceleration'))
    _need(modes, 'a modal plant file needs "modes", at least one')
    residual = _finite(said.get('residual') or np.zeros(size[0] * size[1]), '"residual"')
    _need(residual.size == size[0] * size[1], f'"residual" has {residual.size} values, not '
                                              f'{size[0] * size[1]}')
    constant = residual.reshape(size) + float(_finite(said.get('feedthrough', 0.001),
                                                      '"feedthrough"'))
    return SimulatedStructure(**common, modes=tuple(modes), constant=constant,
                              softening=_softening(said, len(modes)))


def _softening(said: Mapping[str, Any], count: int) -> _Softening | None:
    filters = _keys(said.get('discretization', {'kind': 'biquad'}),
                    ('kind', 'band_hz', 'taps', 'delay'), 'the discretization')
    _need(filters.get('kind') in ('biquad', 'fitted'),
          f'discretization "{filters.get("kind")}" is not known')
    if said.get('softening') is None:
        return None
    _need(filters['kind'] == 'fitted', 'softening needs the fitted discretization')
    held = _keys(said['softening'], ('modes', 'reference_rms', 'fraction', 'smoothing',
                                     'read_samples', 'log'), 'the softening')
    modes = _finite(held['modes'], 'the softening\'s "modes"')
    reference = _finite(held['reference_rms'], 'the softening\'s "reference_rms"')
    fraction = float(_finite(held['fraction'], 'the softening\'s "fraction"'))
    _need(modes.ndim == 1 and np.all((modes >= 0) & (modes < count) & (modes % 1 == 0)),
          f'the softening\'s "modes" are mode numbers, 0 to {count - 1}')
    _need(reference.shape == modes.shape and (reference > 0).all(),
          'the softening needs a positive "reference_rms" for each of its modes')
    _need(0 <= fraction < 1, 'the softening\'s "fraction" is not at least 0 and below 1')
    return _Softening(modes.astype(int), reference, fraction) if modes.size else None


def from_plant_file(path: str | os.PathLike, out: str | os.PathLike, *, sample_rate: float,
                    frame_length: int, band_hz: Sequence[float],
                    levels: Sequence[float] = (0.0,),
                    reference_rms: float | Sequence[float] = 1.0,
                    controls: Sequence[int] | None = None, frames: int = 64,
                    measured_unix: float | None = None) -> ArticleModel:
    """Compute an article model from a simulated structure's definition.

    The model is computed and not measured: each level's matrices are those the
    structure the plant file defines gives to a flat, uncorrelated random drive
    of the same power on every drive, with its transport delay taken out and
    its noise on the outputs. There is no estimation error and no error of the
    simulator's filters in them, and no time was put on anything. The model is
    marked `SIM` and `converted`, and `converted_from` names the plant file.

    A structure whose modes soften gives one level for each response level
    asked for. At each, a softening mode's natural frequency is
    `f0 (1 - fraction r^2 / (1 + r^2))`, with `r` its rms modal displacement
    at that level over its reference, as the simulator settles to. A linear
    structure answers alike at every level and gives one.

    Parameters
    ----------
    path : path-like
        The plant file.
    out : path-like
        The model's folder, which may not hold a model.
    sample_rate, frame_length : float, int
        The grid: lines `sample_rate / frame_length` Hz apart.
    band_hz : pair of float
        The band stored and driven, both ends included.
    levels : sequence of float
        The response levels in dB against `reference_rms`, rising.
    reference_rms : float or sequence of float
        What 0 dB is: each control's rms over the band in its unit, one for
        all of them or one each. Controls in different units need one each.
    controls : sequence of int, optional
        The outputs that are controls, from 1 in the file's order; the others
        are monitors. Every output when left out.
    frames : int
        The frames the model says were averaged, half overlapped.
    measured_unix : float, optional
        The time the model says it began. Now when left out.

    Returns
    -------
    ArticleModel
        The model as written.
    """
    structure = read_plant_file(path)
    rate, frame = float(sample_rate), int(frame_length)
    _need(math.isfinite(rate) and rate > 0 and frame >= 4 and frame == frame_length
          and frame % 2 == 0,
          'the sample rate is above zero and the frame an even number of samples, 4 or more')
    _need(int(frames) == frames and frames >= 1, 'the frames averaged are a whole number, 1 or '
                                                 'more')
    df, lines = rate / frame, frame // 2 + 1
    low, high = (float(f) for f in band_hz)
    lo = math.ceil(low / df - 1e-9)
    hi = math.floor(high / df + 1e-9) + 1
    _need(0 < lo < hi <= lines, f'the band {low:g} to {high:g} Hz holds no lines above 0 Hz and '
                                f'up to {rate / 2:g} Hz')
    n_o, n_d = len(structure.outputs), len(structure.drives)
    chosen = list(range(1, n_o + 1)) if controls is None else [int(c) for c in controls]
    _need(chosen and len(set(chosen)) == len(chosen) and all(1 <= c <= n_o for c in chosen),
          f'the controls are outputs, 1 to {n_o}, each once')
    place = np.array(sorted(chosen)) - 1
    units = {structure.outputs[k]['unit'] for k in place}
    _need(np.ndim(reference_rms) == 1 or len(units) == 1,
          f'the controls are in {", ".join(sorted(units))}: give a reference rms for each')
    reference = _finite(reference_rms, 'the reference rms')
    if reference.ndim == 0:
        reference = np.full(len(place), float(reference))
    _need(reference.shape == place.shape and (reference > 0).all(),
          f'the reference rms is one above zero, or {len(place)} of them')
    asked = [float(x) for x in levels]
    _need(asked and all(map(math.isfinite, asked))
          and all(a < b for a, b in itertools.pairwise(asked)),
          'the levels are in dB, at least one, each above the one before')
    _need(structure.softening is not None or len(asked) == 1,
          'the structure is linear and answers alike at every level: give one level')

    frequency = np.arange(lo, hi) * df
    monitors = [k for k in range(n_o) if k not in place]
    full = list(range(n_o)) if n_o <= FULL_GAUGES else place.tolist()
    diagonal = [k for k in monitors if k not in full]
    noise = np.full(n_o, structure.noise_rms ** 2 / (rate / 2.0))
    noises = {}
    if structure.noise_rms > 0.0:
        noises['noise'] = packed(np.repeat(np.diag(noise[full])[None], len(frequency), axis=0))
        if diagonal:
            noises['noise_diagonal'] = np.tile(noise[diagonal], (len(frequency), 1))

    made = []
    for level in asked:
        f_hz, power = _settled(structure, frequency, df, place, reference, noise, level, rate)
        frf = structure.response(frequency, f_hz)
        response = power * frf @ np.conj(np.swapaxes(frf, 1, 2))
        response[:, range(n_o), range(n_o)] += noise
        autos = np.einsum('lii->li', response).real
        rms = _band_rms(autos, df)
        matrices = {'response': packed(response[np.ix_(range(len(frequency)), full, full)]),
                    'drive': packed(np.repeat(power * np.eye(n_d)[None], len(frequency), axis=0)),
                    'cross': power * frf, **noises}
        if diagonal:
            matrices['response_diagonal'] = autos[:, diagonal]
        entry = {
            'reached': {'statistic': 'band_rms', 'gauges': rms.tolist(),
                        'overall_db': _overall_db(rms[place], reference)},
            'asked_db': level, 'signal': {'kind': 'random_survey'},
            'drive_rms_v': [math.sqrt(power * df * len(frequency))] * n_d,
            **_time_at_level(int(frames), 0.5, frame, rate),
            'random': {'frames': int(frames), 'overlap': 0.5, 'window': 'hann',
                       'delay': {'aligned_s': structure.delay_samples / rate, 'applied_s': 0},
                       'matrices': matrices}}
        if structure.modes:
            entry['resonances'] = _resonances(structure, f_hz, frequency, autos)
        made.append(entry)

    channels = [_plant_row(row, k + 1, 'control' if k in place else 'monitor')
                for k, row in enumerate(structure.outputs)]
    channels += [_plant_row(row, n_o + k + 1, 'drive') for k, row in enumerate(structure.drives)]
    when = time.time() if measured_unix is None else float(measured_unix)
    return write(out, {
        'identity': {'design': {'name': structure.name},
                     'setup': {'channels': channels, 'station': {'kind': 'sim', 'devices': []}}},
        'provenance': {
            'source': 'SIM', 'made_by': 'converted', 'measured': {'unix': when},
            'software': _software(),
            'converted_from': {'format': PLANT_FORMAT, 'sha256': f'sha256:{structure.sha256}'}},
        'grid': {'df_hz': df, 'lines': lines, 'band': [lo, hi], 'sample_rate_hz': rate,
                 'frame_length': frame},
        'storage': _storage(list(range(1, n_o + 1)), [k + 1 for k in full],
                            [k + 1 for k in diagonal]),
        'level_reference': {'description': 'The rms the levels were asked for against',
                            'rms': reference.tolist()},
        'levels': made,
        'surveys': {'reference_level': 0, 'gates': dict(FLOOR_GATES)},
        'validity': {'band': [lo, hi], 'highest': highest_reached([entry['reached'] for entry in made])}})


def _settled(structure: SimulatedStructure, frequency: np.ndarray, df: float,
             place: np.ndarray, reference: np.ndarray, noise: np.ndarray, level: float,
             rate: float) -> tuple[np.ndarray, float]:
    """The modes' frequencies and the drive power at which the controls reach
    a level. Each sets the other, so they are found together."""
    f0 = np.array([mode.f_hz for mode in structure.modes])
    soft = structure.softening
    # a mode at or above half the rate is played with no resonance to move
    moving = (np.array([], dtype=int) if soft is None
              else np.flatnonzero(f0[soft.modes] < rate / 2.0))
    s = 2j * np.pi * frequency[:, None]
    floor = float(np.mean(noise[place] * df * len(frequency) / reference ** 2))
    _need(10.0 ** (level / 10.0) > floor, f'{level:g} dB is under the structure\'s own noise')
    f_hz = f0.copy()
    for _ in range(500):
        frf = structure.response(frequency, f_hz)[:, place]
        gain = float(np.mean((np.abs(frf) ** 2).sum(axis=(0, 2)) * df / reference ** 2))
        _need(gain > 0.0, 'the drives do not move the controls in the band')
        power = (10.0 ** (level / 10.0) - floor) / gain
        if not len(moving):
            return f_hz, power
        modes = soft.modes[moving]
        w = 2.0 * np.pi * f_hz[modes]
        q = np.array([structure.modes[k].q for k in modes])
        reach = np.array([(structure.modes[k].drive_shape ** 2).sum() for k in modes])
        moved = (np.abs(1.0 / (s * s + s * w / q + w * w)) ** 2).sum(axis=0)
        r2 = power * df * reach * moved / soft.reference_rms[moving] ** 2
        new = f0[modes] * (1.0 - soft.fraction * r2 / (1.0 + r2))
        step = new - f_hz[modes]
        if np.all(np.abs(step) <= 1e-12 * f0[modes]):
            return f_hz, power
        f_hz[modes] += 0.5 * step
    raise ValueError(f'the softening modes do not settle at {level:g} dB')


def _resonances(structure: SimulatedStructure, f_hz: np.ndarray, frequency: np.ndarray,
                autos: np.ndarray) -> list[dict[str, Any]]:
    """The modes in the band at their frequencies at this level, numbered by
    their place in the plant file so that a number is one mode at every level."""
    out = []
    for k, mode in enumerate(structure.modes):
        damping = 0.5 / mode.q
        if damping >= 1.0 or not frequency[0] <= f_hz[k] <= frequency[-1]:
            continue
        near = np.abs(frequency - f_hz[k]) <= damping * f_hz[k]
        if not near.any():
            near[np.argmin(np.abs(frequency - f_hz[k]))] = True
        out.append({'mode': k + 1, 'f_hz': float(f_hz[k]), 'damping_ratio': damping,
                    'peak_response': autos[near].max(axis=0).tolist()})
    return out


def _plant_row(row: Mapping[str, str], channel: int, role: str) -> dict[str, Any]:
    out: dict[str, Any] = {'channel': channel, 'label': row['dof'].strip()}
    dof, quantity = _DOF.match(row['dof'].strip()), _text(row.get('quantity'))
    # an output whose quantity is not stated has no place, only its label
    if dof and (role == 'drive' or quantity):
        out.update(node=int(dof[1]), direction=dof[2])
    out['role'] = role
    if role != 'drive' and quantity:
        out['quantity'] = quantity
    out['units'] = row['unit'].strip()
    if role != 'drive':
        # a plant file gives values in the unit itself, with no sensor; the
        # format has no way to leave a gauge's sensitivity out
        out['sensitivity'] = {'mv_per_unit': 1, 'source': 'not_stated'}
    return out
