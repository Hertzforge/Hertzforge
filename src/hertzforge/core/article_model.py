"""A measured model of the test article, as a derivation reads one: the
input a specification is tailored to.

An `ArticleModel` holds what was measured of one article on one station:
who it is, its drives and gauges as channel rows, the spectral matrices at
each level it was driven to, the resonances found there, the band the result
is valid over, and the station's limits. Nothing here measures anything.

**File form** (`FORMAT`). A folder with `model.json`, the header, and
`model.bin`, one block of little-endian arrays the header points at. The
model is written once and is named by its `content_hash`, the SHA-256 of
the header's values, which include the block's own hash. In a project file
the same two parts are one object (`io.native`). This module reads the
parts of the format a derivation uses and refuses a model whose hashes,
sizes or rows do not agree; it does not check every rule a writer is held
to.

**Conventions.** A spectral matrix is `G = E[X X^H]` per line, one-sided, in
its channels' units squared per hertz, with `X(f)` the sum of
`x(t) exp(-2j pi f t)`. A response is `H = G_rd G_dd^-1`, a gauge's unit per
volt, once the delay a level states has been taken out of `G_rd`.

**Level** means the response reached and not the drive asked for, in dB
against the reference the model states. The level read unless another is
asked for is the highest.

**The check ledger** (`LEDGER_FORMAT`) says whether the model still
describes the article: an entry for each later check, with its verdict. A
check changes nothing that was measured, so the ledger is outside the
content hash, in the file and in a derivation's record alike. The last
verdict is that of the last check made on the model's own setup; a model
never checked has none, which is not `CURRENT`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import struct
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from .data import HARDWARE, SIM, Frf

FORMAT = 'hertzforge-article-model/1'
LEDGER_FORMAT = 'hertzforge-model-ledger/1'
HEADER_FILE, BLOCK_FILE = 'model.json', 'model.bin'
MAGIC = b'HFMDL01\0'
CONVENTION = 'G = E[X X^H] per line'

#: the verdict that says a model still describes its article, and all of them
CURRENT = 'current'
VERDICTS = (CURRENT, 'drifted', 'changed', 'not_judged_setup', 'not_judged_burst',
            'compared_only')
ROLES = ('control', 'limit', 'monitor', 'drive')

_DTYPES = {'f8': '<f8', 'c16': '<c16', 'i4': '<i4', 'u1': 'u1'}
#: what every header has
_NEEDED = ('binary', 'convention', 'identity', 'provenance', 'grid', 'storage',
           'level_reference', 'levels', 'surveys', 'validity')
#: the figures a station limit can have, each above zero
STATION_FIGURES = ('voltage_peak_v', 'voltage_rms_v', 'force_random_rms_n',
                   'force_sine_peak_n', 'force_shock_peak_n', 'velocity_peak_m_per_s',
                   'stroke_peak_to_peak_m', 'moving_mass_kg')


class ArticleModelError(ValueError):
    """An article model that cannot be taken, with what is wrong."""


def _need(holds: Any, reason: str) -> None:
    if not holds:
        raise ArticleModelError(reason)


# ---- the content hash ----------------------------------------------------------------------


def canonical(value: Any) -> bytes:
    """The bytes a header is hashed as: keys in order, no spaces, and every
    number as `#` and the hex of its float64, so `5` and `5.0` are one."""
    if value is None or isinstance(value, bool):
        return json.dumps(value).encode()
    if isinstance(value, (int, float)):
        _need(math.isfinite(value) and abs(value) < 2 ** 53,
              f'{value} is not a number the format holds')
        return b'#' + struct.pack('>d', float(value) + 0.0).hex().encode()
    if isinstance(value, str):
        try:
            return json.dumps(value, ensure_ascii=False).encode('utf-8')
        except UnicodeEncodeError:
            raise ArticleModelError('a text in the header is not Unicode') from None
    if isinstance(value, (list, tuple)):
        return b'[' + b','.join(map(canonical, value)) + b']'
    if isinstance(value, Mapping):
        return b'{' + b','.join(canonical(str(key)) + b':' + canonical(value[key])
                                for key in sorted(value)) + b'}'
    raise ArticleModelError(f'a header cannot hold a {type(value).__name__}')


def _sha256(data: bytes) -> str:
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def header_hash(header: Mapping[str, Any]) -> str:
    """The content hash of a header, `content_hash` itself left out."""
    return _sha256(canonical({k: v for k, v in header.items() if k != 'content_hash'}))


def _parsed(data: bytes, what: str) -> dict[str, Any]:
    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out = dict(pairs)
        _need(len(out) == len(pairs), f'{what} has a name twice in one object')
        return out

    def no(name: str) -> None:
        raise ArticleModelError(f'{what} holds {name}, which is not a number')

    try:
        held = json.loads(data.decode('utf-8'), object_pairs_hook=once, parse_constant=no)
    except ArticleModelError:
        raise
    except (ValueError, RecursionError) as error:
        raise ArticleModelError(f'{what} is not JSON: {error}') from None
    _need(isinstance(held, dict), f'{what} is not a JSON object')
    return held


# ---- the model -----------------------------------------------------------------------------


class Resonance(NamedTuple):
    """A resonance at one level: its frequency in Hz, its damping ratio, and
    its peak response at each gauge as the header gives it (None where it was
    not read)."""

    mode: int
    frequency: float
    damping: float
    peak: tuple[float | None, ...]


class Check(NamedTuple):
    """The last check on the model's own setup: its place in the ledger and
    its verdict; 0 and None when there was none."""

    seq: int
    verdict: str | None

    @property
    def current(self) -> bool:
        return self.verdict == CURRENT

    def describe(self) -> str:
        """The check in words."""
        if self.verdict is None:
            return 'never checked on its own setup'
        return f'{self.verdict.replace("_", " ")} at check {self.seq}'


class ArticleModel:
    """What was measured of a test article. The module text gives the
    conventions.

    Parameters
    ----------
    header : mapping
        The header, as `model.json` holds it.
    block : bytes
        The arrays, as `model.bin` holds them.
    ledger : mapping, optional
        The check ledger kept beside it.

    Raises
    ------
    ArticleModelError
        When the header, the block or the ledger is not one of this format,
        or they do not agree.
    """

    def __init__(self, header: Mapping[str, Any], block: bytes,
                 ledger: Mapping[str, Any] | None = None) -> None:
        self.header: dict[str, Any] = copy.deepcopy(dict(header))
        self.block: bytes = bytes(block)
        try:
            _check(self)
        except (KeyError, TypeError, IndexError, AttributeError) as error:
            raise ArticleModelError('the header lacks something every model has, or has it in '
                                    f'another form: {error!r}') from None
        self.ledger: dict[str, Any] = {}
        self.set_ledger(ledger)

    # ---- who it is ---------------------------------------------------------

    @property
    def model_hash(self) -> str:
        """The model's name: `sha256:` and 64 hex digits. The ledger is not
        in it."""
        return self.header['content_hash']

    @property
    def source(self) -> str:
        """`SIM` or `HARDWARE`, as its provenance says."""
        return self.header['provenance']['source']

    @property
    def parent(self) -> str | None:
        """The hash of the model this one refreshed; None for a first."""
        return self.header['provenance'].get('parent_model')

    @property
    def channels(self) -> list[dict[str, Any]]:
        """Every row, in order."""
        return self.header['identity']['setup']['channels']

    @property
    def gauges(self) -> list[dict[str, Any]]:
        """The rows that are not drives."""
        return [row for row in self.channels if row['role'] != 'drive']

    @property
    def drives(self) -> list[dict[str, Any]]:
        return [row for row in self.channels if row['role'] == 'drive']

    @property
    def transformations(self) -> dict[str, Any]:
        """The response and drive transformations it was controlled with;
        empty when it was controlled at its gauges."""
        return self.header['identity']['setup'].get('transformations', {})

    @property
    def station_limits(self) -> list[dict[str, Any]]:
        """What the station can give, an entry for each drive."""
        return self.header.get('station_limits', [])

    # ---- levels ------------------------------------------------------------

    @property
    def levels(self) -> list[dict[str, Any]]:
        return self.header['levels']

    @property
    def random_levels(self) -> list[int]:
        """The levels with spectral matrices, which a response is read from."""
        return [k for k, level in enumerate(self.levels) if 'random' in level]

    @property
    def highest_level(self) -> int:
        """The random level that reached the highest response, the later one
        of two that reached the same."""
        return max(self.random_levels,
                   key=lambda k: (self.levels[k]['reached']['overall_db'], k))

    def level(self, asked: int | None = None) -> int:
        """`asked` once it is a random level of the model; the highest when
        none is."""
        if asked is None:
            return self.highest_level
        if asked not in self.random_levels:
            raise ValueError(f'the model has no random level {asked}; it has '
                             f'{", ".join(map(str, self.random_levels))}')
        return int(asked)

    def resonances(self, level: int | None = None) -> list[Resonance]:
        """The resonances found at a level, by frequency."""
        rows = self.levels[self.level(level)].get('resonances', ())
        return sorted((Resonance(int(row['mode']), float(row['f_hz']),
                                 float(row['damping_ratio']), tuple(row['peak_response']))
                       for row in rows), key=lambda each: each.frequency)

    def exposure(self) -> list[tuple[int, float, float | None]]:
        """(level, seconds, dB reached) of what the measurement put on the
        article. It is reported, and counted against the article's life only
        when its owner says so."""
        return [(k, float(level['time_at_level_s']), level['reached'].get('overall_db'))
                for k, level in enumerate(self.levels)]

    # ---- lines and arrays --------------------------------------------------

    def array(self, pointer: Mapping[str, Any]) -> np.ndarray:
        """The array a pointer of the header names, read only."""
        kind = _DTYPES[pointer['dtype']]
        count = math.prod(pointer['shape'])
        return np.frombuffer(self.block, kind, count, pointer['offset']).reshape(
            pointer['shape'])

    @property
    def frequency(self) -> np.ndarray:
        """The lines measured, in Hz."""
        low, high = self.header['grid']['band']
        return np.arange(low, high) * float(self.header['grid']['df_hz'])

    @property
    def valid(self) -> np.ndarray:
        """Which of the lines the model is valid at."""
        low, high = self.header['validity']['band']
        lines = np.arange(*self.header['grid']['band'])
        return (lines >= low) & (lines < high)

    @property
    def valid_band(self) -> tuple[float, float]:
        """The lowest and the highest line it is valid at, in Hz."""
        there = self.frequency[self.valid]
        return float(there[0]), float(there[-1])

    def _random(self, level: int) -> dict[str, Any]:
        return self.levels[level]['random']

    def drive_matrix(self, level: int) -> np.ndarray:
        """`G_dd`, lines by drives by drives."""
        return unpacked(self.array(self._random(level)['matrices']['drive']), len(self.drives))

    def autospectra(self, level: int, of: str = 'response') -> np.ndarray | None:
        """Each gauge's autospectrum, lines by gauges, in its unit squared
        per hertz, not a number at one only its cross spectra were kept of;
        `of` 'noise' for the noise floor, None when the level has none."""
        held, storage = self._random(level)['matrices'], self.header['storage']
        if of not in held:
            return None
        place = {row['channel']: k for k, row in enumerate(self.gauges)}
        whole = unpacked(self.array(held[of]), len(storage['full_gauges']))
        out = np.full((len(whole), len(place)), np.nan)
        out[:, [place[c] for c in storage['full_gauges']]] = np.einsum('lii->li', whole).real
        if storage['diagonal_gauges']:
            out[:, [place[c] for c in storage['diagonal_gauges']]] = \
                self.array(held[f'{of}_diagonal'])
        return out

    def coherence(self, level: int | None = None) -> np.ndarray:
        """Each gauge's multiple coherence with the drives, lines by gauges,
        0 to 1, 0 where there is no response, and not a number at a gauge
        whose autospectrum was not kept."""
        level = self.level(level)
        cross = self.array(self._random(level)['matrices']['cross'])
        value, vector = np.linalg.eigh(self.drive_matrix(level))
        kept = _driven(value)
        along = np.abs(np.einsum('lgd,ldj->lgj', cross, vector)) ** 2
        explained = np.einsum('lgj,lj->lg', along, np.divide(1.0, value, where=kept,
                                                             out=np.zeros_like(value)))
        whole = self.autospectra(level)
        assert whole is not None
        return np.clip(np.divide(explained, whole, where=whole > 0.0,
                                 out=np.where(np.isnan(whole), np.nan, 0.0)), 0.0, 1.0)

    def _directions(self, level: int) -> tuple[np.ndarray, np.ndarray]:
        """The level's drive directions, a column each, and the level each
        one's response is from (-1 where none measured it)."""
        held = self._random(level)['matrices']
        if 'directions' in held:
            return self.array(held['directions']), self.array(held['direction_source'])
        value, vector = np.linalg.eigh(self.drive_matrix(level))
        return vector, np.where(_driven(value), level, -1)

    def response(self, level: int | None = None) -> np.ndarray:
        """The frequency response at a level, lines by gauges by drives, in
        each gauge's unit per volt: the level's own estimate in the drive
        directions it measured, and an earlier level's in those its record
        says it carried. Not a number at a line with a direction nobody
        measured, and nothing is put in its place."""
        level = self.level(level)
        _vector, source = self._directions(level)
        whole = (source >= 0).all(axis=1)
        return np.where(whole[:, None, None], self._known(level), np.nan)

    def _known(self, level: int) -> np.ndarray:
        """The response over the directions the level knows."""
        held = self._random(level)
        turn = np.exp(2j * np.pi * self.frequency * float(held['delay']['applied_s']))
        cross = self.array(held['matrices']['cross']) * turn[:, None, None]
        vector, source = self._directions(level)
        own = source == level
        power = np.einsum('lij,lik,lkj->lj', vector.conj(), self.drive_matrix(level),
                          vector).real
        along = np.einsum('lgd,ldj->lgj', cross, vector)
        along = np.where(own[:, None], along / np.where(own, power, 1.0)[:, None], 0.0)
        for other in np.unique(source[(source >= 0) & ~own]):
            carried = np.einsum('lgd,ldj->lgj', self._known(int(other)), vector)
            along = np.where((source == other)[:, None], carried, along)
        return np.einsum('lgj,ldj->lgd', along, vector.conj())

    def placed(self) -> list[int]:
        """The gauges, by place, with a node and a direction, which are the
        ones a specification can name."""
        return [k for k, row in enumerate(self.gauges) if 'node' in row]

    def frf(self, level: int | None = None) -> Frf:
        """The response at a level as an `Frf` in SI, every placed gauge
        against every drive, on the lines the model is valid at: what the
        drives are predicted through.

        Raises
        ------
        ValueError
            For a gauge's unit that is not one, or a drive without a node.
        """
        from ..units import dimension_of, si_factor

        level = self.level(level)
        there = self.valid
        response = self.response(level)[there]
        rows, columns = self.placed(), self.drives
        missing = [row['label'] for row in columns if 'node' not in row]
        if missing:
            raise ValueError(f'the drive {missing[0]} has no node and direction, so nothing can '
                             'be predicted from it')
        out, names, against, dimensions = [], [], [], []
        for k in rows:
            row = self.gauges[k]
            unit = row['units']
            dimension = dimension_of(unit)
            if dimension is None:
                raise ValueError(f'the gauge {row["label"]} is in {unit!r}, which is not a unit')
            scale = si_factor(unit)
            for j, drive in enumerate(columns):
                out.append(response[:, k, j] * scale)
                names.append(dof_of(row))
                against.append(dof_of(drive))
                dimensions.append(f'{dimension}/voltage')
        made = Frf(self.frequency[there], np.array(out), names, against, dimensions)
        made.source = self.source
        return made

    # ---- its ledger --------------------------------------------------------

    def set_ledger(self, ledger: Mapping[str, Any] | None) -> None:
        """Keep this ledger beside the model. One that is another model's, or
        that does not begin with the entries kept now, is refused: a ledger
        is only added to."""
        if ledger is None:
            held: dict[str, Any] = {'format': LEDGER_FORMAT, 'format_minor': 0,
                                    'model': self.model_hash, 'entries': []}
        else:
            held = copy.deepcopy(dict(ledger))
            _check_ledger(held)
            _need(held['model'] == self.model_hash,
                  f'the ledger is of the model {held["model"]}, and this one is '
                  f'{self.model_hash}')
        before = self.ledger.get('entries', [])
        _need(held['entries'][:len(before)] == before,
              f'the ledger does not begin with the {len(before)} entries already kept, and a '
              'ledger is only added to')
        self.ledger = held

    @property
    def last_check(self) -> Check:
        """The last check on the model's own setup."""
        for entry in reversed(self.ledger['entries']):
            if entry['setup'] == 'same':
                return Check(int(entry['seq']), entry['verdict'])
        return Check(0, None)

    # ---- in a project ------------------------------------------------------

    def describe(self) -> str:
        """A few words on it."""
        low, high = self.valid_band
        g, d, n = len(self.gauges), len(self.drives), len(self.levels)
        return (f'{self.header["identity"]["design"]["name"]}, {g} gauge{"s" * (g != 1)}, '
                f'{d} drive{"s" * (d != 1)}, {n} level{"s" * (n != 1)}, {low:.4g}-{high:.4g} Hz, '
                f'{self.last_check.describe()}')

    def __repr__(self) -> str:
        return f'ArticleModel({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ArticleModel):
            return NotImplemented
        return (self.model_hash, self.ledger) == (other.model_hash, other.ledger)

    __hash__ = None                                      # type: ignore[assignment]


def dof_of(row: Mapping[str, Any]) -> str:
    """A row's degree of freedom, as data names one."""
    return f'{row["node"]}{row["direction"]}'


def unpacked(packed: np.ndarray, n: int) -> np.ndarray:
    """Hermitian matrices from their upper triangles, stored row by row."""
    row, column = np.triu_indices(n)
    out = np.zeros((len(packed), n, n), dtype=complex)
    out[:, column, row] = packed.conj()
    out[:, row, column] = packed
    return out


def packed(matrices: np.ndarray) -> np.ndarray:
    """The upper triangles of Hermitian matrices, row by row, the diagonal
    real."""
    row, column = np.triu_indices(matrices.shape[-1])
    out = matrices[:, row, column].astype(complex)
    out[:, row == column] = out[:, row == column].real
    return out


def _driven(value: np.ndarray) -> np.ndarray:
    """Which eigenvalues of `G_dd` are more than rounding."""
    most = np.maximum(value.max(axis=1, keepdims=True), 0.0)
    return (value > 0.0) & (value > value.shape[1] * 2.0 ** -52 * most)


# ---- what a reader holds a model to --------------------------------------------------------


def _check(model: ArticleModel) -> None:
    header, block = model.header, model.block
    said = header.get('format')
    _need(said == FORMAT, f'this is not a {FORMAT} model' + (f'; it says {said!r}' if said else ''))
    for name in _NEEDED:
        _need(name in header, f'the header has no {name}')
    _need(header['convention'] == CONVENTION, f'the header is of the convention '
                                              f'{header["convention"]!r}, not {CONVENTION!r}')
    _need(header.get('content_hash') == header_hash(header),
          'the header is not what was written: it does not have its content hash')
    _need(header['binary']['bytes'] == len(block) and header['binary']['sha256'] == _sha256(block)
          and block.startswith(MAGIC), 'the arrays are not what was written with this header')
    _need(header['provenance']['source'] in (SIM, HARDWARE),
          'the model does not say whether it is simulated or measured')

    channels = [row['channel'] for row in model.channels]
    _need(len(set(channels)) == len(channels), 'two rows have one channel number')
    for row in model.channels:
        _need(row['role'] in ROLES, f'channel {row["channel"]} has the role {row["role"]!r}')
        _need(('node' in row) == ('direction' in row),
              f'channel {row["channel"]} has a node or a direction without the other')
    places = [(row['node'], row['direction'], row.get('quantity')) for row in model.gauges
              if 'node' in row]
    _need(len(set(places)) == len(places), 'two gauges measure one thing at one place')
    gauges, drives = ([row['channel'] for row in rows] for rows in (model.gauges, model.drives))
    controls = [row['channel'] for row in model.gauges if row['role'] == 'control']
    _need(drives and controls, 'a model has at least one drive and one control')

    grid = header['grid']
    low, high = grid['band']
    _need(0 <= low < high <= grid['lines'] and grid['df_hz'] > 0.0,
          f'the band {grid["band"]} is not among the {grid["lines"]} lines of the grid')
    first, end = header['validity']['band']
    _need(low <= first < end <= high, 'the valid band is not inside the band measured')
    storage = header['storage']
    both = [*storage['full_gauges'], *storage['diagonal_gauges']]
    _need(len(set(both)) == len(both) and set(both) <= set(gauges)
          and set(controls) <= set(storage['full_gauges']),
          'the gauges stored are not gauges of the channel rows, or a control is not among them')
    _need(model.random_levels, 'no level of the model has spectral matrices')
    for k in model.random_levels:
        _check_level(model, k, high - low)
    for row in model.station_limits:
        _need(row['channel'] in drives, f'a station limit is given for channel {row["channel"]}, '
                                        'which is not a drive')
        for name in STATION_FIGURES:
            _need(name not in row or _positive(row[name]),
                  f'the station limit {name} of channel {row["channel"]} is not above zero')
    for limit in header.get('limits', {}).get('response', ()):
        _need(limit['channel'] in gauges, f'a response limit is given for channel '
                                          f'{limit["channel"]}, which is not a gauge')
        if 'spectrum' in limit:
            _array(model, limit['spectrum'], 'a response limit', 'f8', (high - low,),
                   finite=False)
        else:
            _need(_positive(limit['value']), f'the response limit of channel {limit["channel"]} '
                                             'is not above zero')


def _positive(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def _array(model: ArticleModel, pointer: Mapping[str, Any], what: str, dtype: str,
           shape: tuple[int, ...], finite: bool = True) -> np.ndarray:
    _need(pointer['dtype'] == dtype and tuple(pointer['shape']) == shape,
          f'{what} is {pointer["dtype"]} {pointer["shape"]}, not {dtype} {list(shape)}')
    size = math.prod(shape) * np.dtype(_DTYPES[dtype]).itemsize
    start = pointer['offset']
    _need(pointer['length'] == size and start % 8 == 0 and len(MAGIC) <= start
          and start + size <= len(model.block), f'{what} is not where the header says')
    values = model.array(pointer)
    _need(not finite or np.isfinite(values).all(), f'{what} has a value that is not finite')
    return values


def _check_level(model: ArticleModel, k: int, lines: int) -> None:
    level = model.levels[k]
    gauges, drives = len(model.gauges), len(model.drives)
    full = len(model.header['storage']['full_gauges'])
    rest = len(model.header['storage']['diagonal_gauges'])
    held = level['random']['matrices']
    _need({'response', 'drive', 'cross'} <= set(held), f'level {k} lacks a spectral matrix')
    _need(math.isfinite(level['reached']['overall_db']), f'level {k} does not say what it reached')
    _need(math.isfinite(level['random']['delay']['applied_s']), f'level {k} has no delay')
    for name, n in (('response', full), ('drive', drives), ('noise', full)):
        if name in held:
            values = _array(model, held[name], f'the {name} matrix of level {k}', 'c16',
                            (lines, n * (n + 1) // 2))
            row, column = np.triu_indices(n)
            on = values[:, row == column]
            _need((on.imag == 0.0).all() and (on.real >= 0.0).all(),
                  f'the {name} matrix of level {k} has an autospectrum that is not one')
        if rest and name != 'drive' and name in held:
            _need((_array(model, held[f'{name}_diagonal'], f'the {name} autospectra of level {k}',
                          'f8', (lines, rest)) >= 0.0).all(),
                  f'level {k} has a negative autospectrum')
    _array(model, held['cross'], f'the cross spectra of level {k}', 'c16', (lines, gauges, drives))
    if 'directions' in held:
        _array(model, held['directions'], f'the directions of level {k}', 'c16',
               (lines, drives, drives))
        source = _array(model, held['direction_source'], f'the directions of level {k}', 'i4',
                        (lines, drives))
        _need(np.isin(source, [-1, *(j for j in model.random_levels if j <= k)]).all(),
              f'level {k} carries a direction from a level that is not an earlier one')
    modes = [row['mode'] for row in level.get('resonances', ())]
    _need(len(set(modes)) == len(modes), f'level {k} has one mode twice')
    for row in level.get('resonances', ()):
        _need(_positive(row['f_hz']) and _positive(row['damping_ratio'])
              and len(row['peak_response']) == gauges,
              f'mode {row["mode"]} of level {k} is not a resonance at every gauge')


def _check_ledger(ledger: Mapping[str, Any]) -> None:
    said = ledger.get('format')
    _need(said == LEDGER_FORMAT, f'this is not a {LEDGER_FORMAT} ledger'
                                 + (f'; it says {said!r}' if said else ''))
    entries = ledger.get('entries')
    _need(isinstance(entries, list) and isinstance(ledger.get('model'), str),
          'the ledger has no model or no entries')
    for k, entry in enumerate(entries, 1):
        _need(isinstance(entry, Mapping) and entry.get('seq') == k,
              f'entry {k} of the ledger is not numbered {k}')
        verdict, setup = entry.get('verdict'), entry.get('setup')
        _need(verdict in VERDICTS, f'entry {k} of the ledger has the verdict {verdict!r}')
        _need(setup in ('same', 'remounted', 'other_unit', 'partial'),
              f'entry {k} of the ledger has the setup {setup!r}')
        _need((verdict == 'compared_only') <= (setup != 'same')
              and (verdict in VERDICTS[:3]) <= (setup == 'same'),
              f'entry {k} of the ledger has the verdict {verdict!r} on the setup {setup!r}')


# ---- files ---------------------------------------------------------------------------------


def read(folder: str | os.PathLike, ledger: str | os.PathLike | None = None) -> ArticleModel:
    """Read a model from its folder, and its check ledger from a file of its
    own when one is named.

    Raises
    ------
    FileNotFoundError
        When the folder holds no model.
    ArticleModelError
        When what it holds is not one, saying what is wrong.
    """
    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    paths = [os.path.join(folder, name) for name in (HEADER_FILE, BLOCK_FILE)]
    for path in paths:
        if not os.path.isfile(path):
            raise FileNotFoundError(f'{folder} is not an article model: it has no '
                                    f'{os.path.basename(path)}')
    with open(paths[0], 'rb') as f:
        header = _parsed(f.read(), HEADER_FILE)
    with open(paths[1], 'rb') as f:
        block = f.read()
    return ArticleModel(header, block, None if ledger is None else read_ledger(ledger))


def read_ledger(path: str | os.PathLike) -> dict[str, Any]:
    """Read a check ledger."""
    with open(os.path.expanduser(os.fspath(path)), 'rb') as f:
        held = _parsed(f.read(), os.path.basename(os.fspath(path)))
    _check_ledger(held)
    return held


def write(model: ArticleModel, folder: str | os.PathLike) -> str:
    """Write a model to a folder, made when it is not there. A folder that
    holds one is refused: a model is written once. Its ledger is not the
    model's and is not written there. The folder is returned."""
    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    if any(os.path.lexists(os.path.join(folder, name)) for name in (HEADER_FILE, BLOCK_FILE)):
        raise ArticleModelError(f'{folder} already holds an article model, which is not written '
                                'over')
    os.makedirs(folder, exist_ok=True)
    # the header last: a folder without one is not a model
    for name, data in ((BLOCK_FILE, model.block),
                       (HEADER_FILE, json.dumps(model.header, ensure_ascii=False, indent=1,
                                                allow_nan=False).encode('utf-8') + b'\n')):
        part = os.path.join(folder, f'{name}.partial')
        with open(part, 'wb') as f:
            f.write(data)
        os.replace(part, os.path.join(folder, name))
    return folder


# ---- making one ----------------------------------------------------------------------------


def assemble(header: Mapping[str, Any], ledger: Mapping[str, Any] | None = None) -> ArticleModel:
    """A model from a header with an array in each place it points at one:
    the arrays are put in the block and the hashes worked out.

    Parameters
    ----------
    header : mapping
        Everything but `format`, `format_minor`, `content_hash`, `binary` and
        `convention`.
    ledger : mapping, optional
        As `ArticleModel` takes it.
    """
    block = bytearray(MAGIC)
    placed: dict[int, dict[str, Any]] = {}

    def put(value: Any) -> Any:
        if isinstance(value, np.ndarray):
            if id(value) not in placed:
                kind = {'c': 'c16', 'f': 'f8', 'i': 'i4', 'u': 'u1', 'b': 'u1'}[value.dtype.kind]
                raw = np.ascontiguousarray(value).astype(_DTYPES[kind]).tobytes()
                placed[id(value)] = {'dtype': kind, 'shape': list(value.shape),
                                     'offset': len(block), 'length': len(raw)}
                block.extend(raw + bytes(-len(raw) % 8))
            return dict(placed[id(value)])
        if isinstance(value, Mapping):
            return {str(key): put(each) for key, each in value.items()}
        if isinstance(value, (list, tuple)):
            return [put(each) for each in value]
        return value.item() if isinstance(value, np.generic) else value

    body = put(header)
    made = {'format': FORMAT, 'format_minor': 0, 'content_hash': '',
            'binary': {'file': BLOCK_FILE, 'bytes': len(block), 'sha256': _sha256(bytes(block))},
            'convention': CONVENTION, **body}
    made['content_hash'] = header_hash(made)
    return ArticleModel(made, bytes(block), ledger)


def simulated(frequency: Sequence[float] | np.ndarray, response: np.ndarray,
              gauges: Sequence[Mapping[str, Any]], drives: Sequence[Mapping[str, Any]], *,
              resonances: Sequence[tuple[float, float]] = (),
              levels: Sequence[float] = (0.1, 1.0), noise: float = 1e-10,
              reference: float = 1.0, name: str = 'Simulated Article',
              valid: tuple[float, float] | None = None,
              station: Mapping[str, float] | None = None,
              limits: Sequence[Mapping[str, Any]] = (),
              parent: str | None = None, checked: bool = True) -> ArticleModel:
    """An article model of a response that is known, as measuring it would
    give: for tests and rehearsals. It is marked simulated.

    `response` is what a simulator's model gives (`core.plant.ModalPlant.frf`),
    or a closed form. Each level drives every drive with independent flat
    random of the voltage density stated.

    Parameters
    ----------
    frequency : array_like
        The lines, evenly spaced, each a whole multiple of the spacing.
    response : numpy.ndarray
        Lines by gauges by drives, in each gauge's unit per volt.
    gauges, drives : sequence of mapping
        The channel rows, each with a `node` and a `direction`; a gauge also
        with its `role`, `quantity` and `units`. Channel numbers and labels
        are given when left out.
    resonances : sequence of (float, float), optional
        Each one's frequency in Hz and damping ratio.
    levels : sequence of float, default (0.1, 1)
        The drives' density at each level, V^2/Hz.
    noise : float, default 1e-10
        The gauges' noise density, in their units squared per hertz.
    reference : float, default 1
        The rms at each control that reads as 0 dB.
    name : str
        The article's name.
    valid : (float, float), optional
        The band it is valid over, in Hz; every line when omitted.
    station : mapping, optional
        The station's limits, the same for every drive (`STATION_FIGURES`).
    limits : sequence of mapping, optional
        The response limits in force, as the header lists them.
    parent : str, optional
        The hash of the model this one refreshes.
    checked : bool, default True
        Whether its ledger has a first check that found it current.
    """
    frequency = np.asarray(frequency, dtype=float)
    response = np.asarray(response, dtype=complex)
    df = float(np.median(np.diff(frequency)))
    at = np.rint(frequency / df).astype(int)
    _need(at[0] >= 1 and np.allclose(frequency, at * df, rtol=1e-9, atol=0.0)
          and (np.diff(at) == 1).all(), 'the lines are not whole multiples of one spacing')
    _need(response.shape == (len(at), len(gauges), len(drives)),
          f'a response of the shape {response.shape} is not lines by gauges by drives')
    rows = []
    for k, row in enumerate([*gauges, *drives], 1):
        own = ({'quantity': 'acceleration', 'units': 'g', 'role': 'monitor',
                'polarity': 'positive',
                'sensitivity': {'mv_per_unit': 100.0, 'source': 'not_stated'}}
               if k <= len(gauges) else {'role': 'drive', 'units': 'V'})
        rows.append({'channel': k, 'label': f'Channel {k}', **own, **row,
                     'node': int(row['node'])})
    controls = [k for k, row in enumerate(rows[:len(gauges)]) if row['role'] == 'control']
    last = int(at[-1]) + 1
    frame = 2 * last
    delay = {'aligned_s': 0.0, 'applied_s': 0.0}
    floor = packed(np.broadcast_to(noise * np.eye(len(gauges)),
                                   (len(at), len(gauges), len(gauges))))
    measured, reached = [], []
    for density in levels:
        drive = np.broadcast_to(float(density) * np.eye(len(drives)),
                                (len(at), len(drives), len(drives)))
        cross = response @ drive
        autos = cross @ response.conj().transpose(0, 2, 1) + noise * np.eye(len(gauges))
        rms = np.sqrt(df * np.einsum('lii->i', autos).real)
        reached.append({'statistic': 'band_rms', 'gauges': rms.tolist(),
                        'overall_db': 10.0 * math.log10(
                            float(np.mean((rms[controls] / reference) ** 2)))})
        found = []
        for mode, (f, damping) in enumerate(resonances, 1):
            line = int(np.argmin(np.abs(frequency - f)))
            found.append({'mode': mode, 'f_hz': float(f), 'damping_ratio': float(damping),
                          'peak_response': np.einsum('ii->i', autos[line]).real.tolist()})
        measured.append({
            'reached': reached[-1], 'signal': {'kind': 'random_survey'},
            'drive_rms_v': np.sqrt(df * np.einsum('lii->i', drive)).tolist(),
            'time_at_level_s': 100 / df, 'time_basis': 'from_frames',
            'resonances': found,
            'random': {'frames': 100, 'noise_frames': 100, 'overlap': 0.0, 'window': 'boxcar',
                       'delay': delay,
                       'matrices': {'response': packed(autos), 'drive': packed(drive),
                                    'cross': cross, 'noise': floor}}})
    band = [int(at[0]), last]
    inside = band
    if valid is not None:
        within = np.flatnonzero((frequency >= valid[0] - 1e-9 * df)
                                & (frequency <= valid[1] + 1e-9 * df))
        _need(within.size, 'no line is in the band it is said to be valid over')
        inside = [int(at[within[0]]), int(at[within[-1]]) + 1]
    numbers = [row['channel'] for row in rows]
    header = {
        'identity': {'design': {'name': name}, 'setup': {
            'channels': rows, 'station': {'kind': 'sim', 'devices': []}}},
        'provenance': {'source': SIM, 'made_by': 'stored_from_test', 'measured': {'unix': 0},
                       'run': {'run_uid': 'simulated', 'test': 'model_finder'},
                       'software': {'version': _version()},
                       **({} if parent is None else {'parent_model': parent})},
        'grid': {'df_hz': df, 'lines': frame // 2 + 1, 'band': band,
                 'sample_rate_hz': frame * df, 'frame_length': frame},
        'storage': {'form': 'full', 'full_gauges': numbers[:len(gauges)], 'diagonal_gauges': [],
                    'timing_level': 0},
        'level_reference': {'description': 'Stated for the simulation',
                            'rms': [float(reference)] * len(controls)},
        'levels': measured,
        'surveys': {'reference_level': 0, 'gates': {'current_below': 0.05, 'changed_above': 0.15,
                                                    'basis': 'floor'}},
        'validity': {'band': inside, 'highest': {
            'overall_db': max(each['overall_db'] for each in reached),
            'gauges': np.max([each['gauges'] for each in reached], axis=0).tolist()}}}
    if limits:
        header['limits'] = {'response': [dict(each) for each in limits], 'drive': []}
    if station:
        header['station_limits'] = [{'channel': c, 'source': 'entered', **station}
                                    for c in numbers[len(gauges):]]
    made = assemble(header)
    if checked:
        made.set_ledger(checked_now(made, CURRENT))
    return made


def _version() -> str:
    from .. import __version__

    return str(__version__)


def checked_now(model: ArticleModel, verdict: str, setup: str = 'same') -> dict[str, Any]:
    """The model's ledger with one more entry, as a simulated check would
    leave it: for tests and rehearsals. The entry has the verdict and not the
    reading behind it, which a ledger's own writer requires."""
    entry = {'seq': len(model.ledger['entries']) + 1, 'time': {'unix': 0},
             'kind': 'before_test', 'source': SIM,
             'run': {'run_uid': 'simulated', 'test': 'model_finder'},
             'checked': {'setup_sha256': _sha256(canonical(
                 {name: model.header['identity']['setup'][name]
                  for name in ('channels', 'station')}))},
             'setup': setup, 'gates': model.header['surveys']['gates'], 'verdict': verdict,
             'sorting': [], 'action': {'kind': 'recorded'}}
    return {**copy.deepcopy(model.ledger), 'entries': [*model.ledger['entries'], entry]}
