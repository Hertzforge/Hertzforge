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
the same two parts are one object (`io.native`). One reader judges the
format, Model Finder's (`io.article_model`), and every model here goes
through it, from a folder, a project or an array: what it refuses is refused
here in its words. What is added is that a project can save the header and
open it again.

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
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, NamedTuple

import numpy as np

from .brought_in import waits
from .data import SIM, Frf
from .ranges import hertz
from .wording import count_of

FORMAT = 'hertzforge-article-model/1'
LEDGER_FORMAT = 'hertzforge-model-ledger/1'
HEADER_FILE, BLOCK_FILE = 'model.json', 'model.bin'
MAGIC = b'HFMDL01\0'
CONVENTION = 'G = E[X X^H] per line'

#: the verdict that says a model still describes its article
CURRENT = 'current'

_DTYPES = {'f8': '<f8', 'c16': '<c16', 'i4': '<i4', 'u1': 'u1'}
#: the figures a station limit can have, each above zero
STATION_FIGURES = ('voltage_peak_v', 'voltage_rms_v', 'force_random_rms_n',
                   'force_sine_peak_n', 'force_shock_peak_n', 'velocity_peak_m_per_s',
                   'stroke_peak_to_peak_m', 'moving_mass_kg')


class ArticleModelError(ValueError):
    """An article model that cannot be taken, with what is wrong."""


#: what taking a part apart raises when it is missing or is something else
_MISSHAPEN = (KeyError, TypeError, IndexError, AttributeError, ValueError, OverflowError)


def _misshapen(error: Exception, what: str) -> ArticleModelError:
    from ..io.refusals import form_words

    return ArticleModelError(form_words(error, what, 'something every model has'))


def _need(holds: Any, reason: str) -> None:
    if not holds:
        raise ArticleModelError(reason)


# ---- through the format's own reader -------------------------------------------------------


@contextmanager
def _its_words(what: str) -> Iterator[Any]:
    """The format's own reader (`io.article_model`), with what it refuses refused here in its
    words, and what it trips over in `what` said to be misshapen."""
    from ..io import article_model as finder

    try:
        yield finder
    except finder.ArticleModelError as error:
        raise ArticleModelError(str(error)) from None
    except _MISSHAPEN as error:
        raise _misshapen(error, what) from None


def _sha256(data: bytes) -> str:
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def header_hash(header: Mapping[str, Any]) -> str:
    """The content hash of a header, `content_hash` itself left out."""
    with _its_words('the header') as finder:
        return finder.content_hash(header)


def _held_to(value: Any, form: Mapping[str, Any], what: str) -> None:
    """Refuse a header or a ledger with a part of another form, or one no project
    could save and open again."""
    from ..io.strict_json import Missing, holdable, of_form

    try:
        holdable(value)
        of_form(value, form)
    except Missing as error:
        raise ArticleModelError(f'{what} lacks something: {error}') from None
    except ValueError as error:
        raise ArticleModelError(f'{what} cannot be taken: {error}') from None


def _header_form() -> dict[str, Any]:
    """The form of the parts of a header a derivation reads."""
    from ..io.strict_json import ABOVE_ZERO, ANY, COUNT, FROM_ZERO, NUMBER, TEXT, Maybe

    band = [COUNT]
    pointer = {'dtype': TEXT, 'shape': [COUNT], 'offset': COUNT, 'length': COUNT}
    row = {'channel': COUNT, 'label?': TEXT, 'role': TEXT, 'node?': (TEXT, COUNT),
           'direction?': TEXT, 'units?': TEXT, 'quantity?': Maybe(TEXT)}
    level = {'reached': {'overall_db?': Maybe(NUMBER)}, 'time_at_level_s': FROM_ZERO,
             'random?': {'delay': {'applied_s': NUMBER}, 'matrices': {'*': pointer}},
             'resonances?': [{'mode': COUNT, 'f_hz': NUMBER, 'damping_ratio': NUMBER,
                              'peak_response': [Maybe(NUMBER)]}]}
    limit = {'channel': COUNT, 'value?': Maybe(NUMBER), 'spectrum?': pointer}
    return {'content_hash': TEXT, 'binary': {'bytes': COUNT, 'sha256': TEXT},
            'convention': TEXT,
            'identity': {'design': {'name': TEXT},
                         'setup': {'channels': [row], 'transformations?': {'*': ANY}}},
            'provenance': {'source': TEXT, 'parent_model?': Maybe(TEXT)},
            'grid': {'df_hz': ABOVE_ZERO, 'lines': COUNT, 'band': band},
            'storage': {'full_gauges': [COUNT], 'diagonal_gauges': [COUNT]},
            'level_reference': {'description': TEXT}, 'levels': [level], 'surveys': {'*': ANY},
            'validity': {'band': band}, 'station_limits?': [{'channel': COUNT}],
            'limits?': {'response?': [limit]}}


def _ledger_form() -> dict[str, Any]:
    from ..io.strict_json import COUNT, TEXT

    return {'format': TEXT, 'format_minor?': COUNT, 'model': TEXT,
            'entries': [{'seq': COUNT, 'verdict': TEXT, 'setup': TEXT}]}


def _parsed(data: bytes, what: str) -> dict[str, Any]:
    from ..io.strict_json import parsed

    held = parsed(data, what, ArticleModelError)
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
        """Whether the last check found the model as it was measured."""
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
        _check(self.header, self.block)
        self.ledger: dict[str, Any] = {}
        self.set_ledger(ledger)
        #: who chose to bring it into the project (`core.canonical.choice`), not part of what
        #: the model is; None where nothing says
        self.imported_by: dict[str, Any] | None = None
        #: how it came by import (`core.brought_in`), not part of what it says; None for one never imported
        self.brought: dict[str, Any] | None = None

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
        """The hash of the model this one replaces, or is a refresh of; None
        for a first."""
        return self.header['provenance'].get('parent_model')

    @property
    def is_refresh(self) -> bool:
        """Whether a check after a test left it beside the model that was
        measured, its parent. That model stays the one to use."""
        return self.header['provenance'].get('made_by') == 'refreshed'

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
        """The rows that are drives."""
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
        """Every level it was measured at, in the order the header has them."""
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

    @property
    def lowest_level(self) -> int:
        """The random level that reached the lowest response, the earlier one
        of two that reached the same."""
        return min(self.random_levels,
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
            _check_ledger(held, 'the ledger')
            _need(held['model'] == self.model_hash,
                  f'the ledger is of the model {held["model"]}, and this one is '
                  f'{self.model_hash}')
        before = self.ledger.get('entries', [])
        _need(held['entries'][:len(before)] == before,
              f'the ledger does not begin with the {count_of(len(before), "entry", "entries")} '
              f'already kept, and a '
              'ledger is only added to')
        self.ledger = held

    @property
    def last_check(self) -> Check:
        """The last check on the model's own setup; none while the checks wait
        for a person to confirm the import that brought them."""
        if waits(self):
            return Check(0, None)
        for entry in reversed(self.ledger['entries']):
            if entry['setup'] == 'same':
                return Check(int(entry['seq']), entry['verdict'])
        return Check(0, None)

    # ---- in a project ------------------------------------------------------

    def describe(self) -> str:
        """A few words on it."""
        low, high = self.valid_band
        g, d, n = len(self.gauges), len(self.drives), len(self.levels)
        return (f'{self.header["identity"]["design"]["name"]}, {count_of(g, "gauge")}, '
                f'{count_of(d, "drive")}, {count_of(n, "level")}, {hertz(low, high)}, '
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


def _check(header: dict[str, Any], block: bytes) -> None:
    """Hold a header and its block to Model Finder's reader, and then to what a
    project can save. The form is for a later minor version, of which that
    reader lets a missing member by that a derivation reads."""
    with _its_words('the header') as finder:
        finder._checked('', header, block)
    _held_to(header, _header_form(), 'the header')


def _check_ledger(ledger: dict[str, Any], what: str) -> None:
    """Hold a ledger to the format's own reader, and then to what a project can save, as
    `_check` does a header."""
    with _its_words(what) as finder:
        finder._check_ledger(ledger, what)
    _held_to(ledger, _ledger_form(), what)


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
    from ..io.strict_json import bytes_of

    if '\0' in os.fspath(folder) or os.fspath(folder) != os.fspath(folder).encode(
            'utf-8', 'replace').decode('utf-8'):
        raise ArticleModelError(f'{os.fspath(folder)!a} cannot be the path of a folder')
    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    paths = [os.path.join(folder, name) for name in (HEADER_FILE, BLOCK_FILE)]
    for path in paths:
        if not os.path.isfile(path):
            raise FileNotFoundError(f'{folder} is not an article model: it has no '
                                    f'{os.path.basename(path)}')
    header = _parsed(bytes_of(paths[0], ArticleModelError), HEADER_FILE)
    block = bytes_of(paths[1], ArticleModelError)
    held = None if ledger is None else read_ledger(ledger)
    try:
        return ArticleModel(header, block, held)
    except ArticleModelError as error:
        raise ArticleModelError(f'{os.path.basename(folder)}: {error}') from None


def read_ledger(path: str | os.PathLike) -> dict[str, Any]:
    """Read a check ledger."""
    from ..io.strict_json import bytes_of

    name = os.path.basename(os.fspath(path))
    held = _parsed(bytes_of(path, ArticleModelError), name)
    _check_ledger(held, name)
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
    from ..io.atomic import asked_first

    asked_first()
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
    leave it: for tests and rehearsals. Its reading is made up to give the
    verdict by the model's own gates, and its method says so."""
    from ..io.article_model import setup_sha256

    identity, gates = model.header['identity'], model.header['surveys']['gates']
    serial = identity.get('unit', {}).get('serial') if setup != 'other_unit' else None
    value = {'drifted': gates['current_below'], 'changed': 2.0 * gates['changed_above']}.get(
        verdict, 0.0)
    entry = {'seq': len(model.ledger['entries']) + 1, 'time': {'unix': 0},
             # with no serial number, only a run's own check is known to be of the same unit
             'kind': 'opening_repeat' if serial is None and setup == 'same' else 'before_test',
             'source': SIM, 'run': {'run_uid': 'simulated', 'test': 'model_finder'},
             'checked': {**({} if serial is None else {'unit_serial': serial}),
                         'setup_sha256': setup_sha256(identity['setup'])},
             'setup': setup, 'gates': gates, 'verdict': verdict, 'sorting': [],
             'action': {'kind': 'recorded'}}
    if not verdict.startswith('not_judged'):
        entry['reading'] = {
            'method': 'made_up/1', 'whole_band_median': value,
            'worst_third_octave': {'center_hz': float(model.frequency[0]), 'value': value},
            'resonance_shifts': [], 'resonances_appeared': [], 'resonances_gone': [],
            'significant_line_fraction': 1.0}
    return {**copy.deepcopy(model.ledger), 'entries': [*model.ledger['entries'], entry]}


def refreshed_as(objects: Mapping[str, Any], model_hash: str) -> list[str]:
    """The names of the models that came after one: each names it as its
    parent, or names a model that does. A refresh takes no model's place, so
    it is looked through and not named. Only the models given are looked
    through, so a chain with one missing is followed as far as the gap."""
    models = [(name, held) for name, held in objects.items() if isinstance(held, ArticleModel)]
    known, out = {model_hash}, []
    while True:
        found = [(name, held) for name, held in models
                 if held.parent in known and held.model_hash not in known]
        if not found:
            return out
        out += [name for name, held in found if not held.is_refresh]
        known |= {held.model_hash for _name, held in found}


def refresh_words(objects: Mapping[str, Any], name: str) -> str:
    """Why nothing is tailored to the model called `name`, when it is a
    refresh; '' for any other."""
    model = objects.get(name)
    if not isinstance(model, ArticleModel) or not model.is_refresh:
        return ''
    measured = next((each for each, held in objects.items() if isinstance(held, ArticleModel)
                     and held.model_hash == model.parent), None)
    return (f'{name} is a refresh of {measured or f"the model {model.parent}"}, made by a check '
            'after a test, and nothing is tailored to a refresh. '
            + (f'Choose {measured}, the model that was measured' if measured else
               'Import that model, the one that was measured, and choose it'))
