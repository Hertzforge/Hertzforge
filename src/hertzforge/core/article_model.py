"""An article model as a project holds it: a test article's measured response
at rising levels, and the record of the checks made of it.

`docs/article-model.md` lays the format out, and `hertzforge.io.article_model`
reads it. This object keeps the parts as they were read (the header, the block
of arrays and the check ledger) and checks nothing when it is made, so a
project with a model that was altered still opens. What the model says is read
through `read`, which refuses a model whose hashes do not match; `refusal` is
that reason in words, None for a model that reads.

A model is written once and never edited. Checks add to its ledger, which the
model's hash does not cover.

A derivation tailors a specification to a model, and reads one through the
members below `checks`. Each goes through `read`, so nothing is tailored to a
model that is refused; `parent`, `is_refresh` and `last_check` alone answer for
one, since every model of a project is asked them. The highest level is read
unless another is asked for. A model never checked has no verdict, which is not
`CURRENT`.
"""

from __future__ import annotations

import copy
import json
import math
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from .brought_in import waits
from .data import SIM, Frf
from .wording import count_of

if TYPE_CHECKING:
    from ..io.article_model import ArticleModel as ReadModel
    from ..io.article_model import ArticleModelError

LEDGER_FORMAT = 'hertzforge-model-ledger/1'

#: the verdict that says a model still describes its article
CURRENT = 'current'
#: said in place of a verdict for a ledger that is not one, or is another model's
REFUSED = 'refused'

#: the figures a station limit can have, each above zero
STATION_FIGURES = ('voltage_peak_v', 'voltage_rms_v', 'force_random_rms_n',
                   'force_sine_peak_n', 'force_shock_peak_n', 'velocity_peak_m_per_s',
                   'stroke_peak_to_peak_m', 'moving_mass_kg')


def empty_ledger(model_hash: str) -> dict[str, Any]:
    """The ledger of a model that has not been checked."""
    return {'format': LEDGER_FORMAT, 'format_minor': 0, 'model': model_hash, 'entries': []}


#: what taking a part apart raises when it is missing or is something else
_MISSHAPEN = (KeyError, TypeError, IndexError, AttributeError, ValueError, OverflowError)


def _refused(reason: str) -> ArticleModelError:
    """The refusal of the format's own reader, which imports what holds a model here."""
    from ..io.article_model import ArticleModelError

    return ArticleModelError(reason)


def _misshapen(error: Exception, what: str) -> ArticleModelError:
    from ..io.refusals import form_words

    return _refused(form_words(error, what, 'something every model has'))


def _need(holds: Any, reason: str) -> None:
    if not holds:
        raise _refused(reason)


@contextmanager
def _its_words(what: str) -> Iterator[Any]:
    """The format's own reader (`io.article_model`), with what it trips over in `what` said to
    be misshapen."""
    from ..io import article_model as finder

    try:
        yield finder
    except finder.ArticleModelError:
        raise
    except _MISSHAPEN as error:
        raise _misshapen(error, what) from None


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
        raise _refused(f'{what} lacks something: {error}') from None
    except ValueError as error:
        raise _refused(f'{what} cannot be taken: {error}') from None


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
        if self.verdict == REFUSED:
            return 'held with a check ledger that is refused'
        return f'{self.verdict.replace("_", " ")} at check {self.seq}'


class ArticleModel:
    """An article model in a project.

    Parameters
    ----------
    header : mapping
        The model's header, as `model.json` holds it.
    block : bytes
        Its arrays, as `model.bin` holds them.
    ledger : mapping, optional
        The ledger of the checks made of it. A model with none has not been
        checked, and holds a ledger with no entries.
    """

    def __init__(self, header: Mapping[str, Any], block: bytes,
                 ledger: Mapping[str, Any] | None = None) -> None:
        self.header: dict[str, Any] = copy.deepcopy(dict(header))
        self.block: bytes = bytes(block)
        self.ledger: dict[str, Any] = (
            copy.deepcopy(dict(ledger)) if ledger else empty_ledger(self.model_hash))
        #: who brought it into the project, when a file says; kept as read
        self.imported_by: dict[str, Any] | None = None
        #: the surveys a person took of the article after the climb that made
        #: it, from its run's log, oldest first. The model does not change with
        #: them and its hash does not cover them
        self.later_surveys: list[dict[str, Any]] = []
        #: how it came by import (`core.brought_in`), not part of what it says; None for one
        #: never imported
        self.brought: dict[str, Any] | None = None
        self._read: ReadModel | None = None
        self._formed = False
        self._refusal: str | None = None

    @property
    def model_hash(self) -> str:
        """The content hash the header states, which names the model; empty
        when it states none."""
        return str(self.header.get('content_hash', ''))

    @property
    def source(self) -> str:
        """`SIM` or `HARDWARE`, as its provenance says; empty when it does not."""
        held = self.header.get('provenance')
        return str(held.get('source', '')) if isinstance(held, Mapping) else ''

    def read(self) -> ReadModel:
        """The model with every rule of its format checked, its hashes among
        them. Checked once: a model does not change.

        Returns
        -------
        hertzforge.io.article_model.ArticleModel
            The model as its reader gives it.

        Raises
        ------
        hertzforge.io.article_model.ArticleModelError
            When the format does not let a reader take it, saying what failed.
        """
        from ..io import article_model

        if self._refusal is not None:
            raise article_model.ArticleModelError(self._refusal)
        if self._read is None:
            try:
                self._read = article_model.from_parts(self.header, self.block)
            except article_model.ArticleModelError as error:
                self._refusal = str(error)
                raise
        return self._read

    @property
    def refusal(self) -> str | None:
        """Why the model is refused, in words; None for one that reads."""
        from ..io.article_model import ArticleModelError

        try:
            self.read()
        except ArticleModelError as error:
            return str(error)
        return None

    def checks(self) -> dict[str, Any]:
        """The check ledger, once it is found to be one of the format and this
        model's.

        Returns
        -------
        dict
            The ledger: `model`, and `entries`, oldest first.

        Raises
        ------
        hertzforge.io.article_model.ArticleModelError
            When it is not a ledger, or is another model's.
        """
        from ..io import article_model

        return article_model.ledger_of(self.ledger, self.model_hash)

    # ---- as a derivation reads it --------------------------------------------

    def _whole(self) -> ReadModel:
        """The model, read, with every part a derivation reads in it. The form is for a later
        minor version, of which the format's reader lets such a part be missing."""
        with _its_words('the header'):
            model = self.read()
        if not self._formed:
            _held_to(self.header, _header_form(), 'the header')
            self._formed = True
        return model

    @property
    def parent(self) -> str | None:
        """The hash of the model this one replaces, or is a refresh of; None
        for a first."""
        held = self.header.get('provenance')
        said = held.get('parent_model') if isinstance(held, Mapping) else None
        return said if isinstance(said, str) else None

    @property
    def is_refresh(self) -> bool:
        """Whether a check after a test left it beside the model that was
        measured, its parent. That model stays the one to use."""
        held = self.header.get('provenance')
        return isinstance(held, Mapping) and held.get('made_by') == 'refreshed'

    @property
    def channels(self) -> list[dict[str, Any]]:
        """Every row, in order."""
        return self._whole().channels

    @property
    def gauges(self) -> list[dict[str, Any]]:
        """The rows that are not drives."""
        return self._whole().gauges

    @property
    def drives(self) -> list[dict[str, Any]]:
        """The rows that are drives."""
        return self._whole().drives

    @property
    def station_limits(self) -> list[dict[str, Any]]:
        """What the station can give, an entry for each drive."""
        return self._whole().header.get('station_limits', [])

    @property
    def levels(self) -> list[dict[str, Any]]:
        """Every level it was measured at, in the order the header has them."""
        return self._whole().levels

    @property
    def random_levels(self) -> list[int]:
        """The levels with spectral matrices, which a response is read from."""
        return self._whole().random_levels

    @property
    def highest_level(self) -> int:
        """The random level that reached the highest response, the later one
        of two that reached the same."""
        return self._whole().highest_level()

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

    def array(self, pointer: Mapping[str, Any]) -> np.ndarray:
        """The array a pointer of the header names, read only."""
        return self._whole().array(pointer)

    @property
    def frequency(self) -> np.ndarray:
        """The lines measured, in Hz."""
        return self._whole().frequency

    @property
    def valid(self) -> np.ndarray:
        """Which of the lines the model is valid at."""
        return self._whole().usable

    @property
    def valid_band(self) -> tuple[float, float]:
        """The lowest and the highest line it is valid at, in Hz."""
        there = self.frequency[self.valid]
        return float(there[0]), float(there[-1])

    def autospectra(self, level: int, of: str = 'response') -> np.ndarray | None:
        """Each gauge's autospectrum, lines by gauges, in its unit squared
        per hertz, not a number at one only its cross spectra were kept of;
        `of` 'noise' for the noise floor, None when the level has none."""
        held = self._whole().matrices(level)
        return held.autospectra if of == 'response' else held.noise_autospectra

    def coherence(self, level: int | None = None) -> np.ndarray:
        """Each gauge's multiple coherence with the drives, lines by gauges,
        0 to 1, 0 where there is no response, and not a number at a gauge
        whose autospectrum was not kept."""
        return self._whole().multiple_coherence(self.level(level))

    def response(self, level: int | None = None) -> np.ndarray:
        """The frequency response at a level, lines by gauges by drives, in
        each gauge's unit per volt, as the format's reader forms it: not a
        number at a line with a direction nobody measured."""
        return self._whole().response(self.level(level)).frf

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

    def set_ledger(self, ledger: Mapping[str, Any] | None) -> None:
        """Keep this ledger beside the model. One that is another model's, or
        that does not begin with the entries kept now, is refused: a ledger
        is only added to."""
        held = copy.deepcopy(dict(ledger)) if ledger is not None else empty_ledger(self.model_hash)
        _check_ledger(held, 'the ledger')
        _need(held['model'] == self.model_hash,
              f'the ledger is of the model {held["model"]}, and this one is {self.model_hash}')
        before = self.ledger.get('entries', [])
        _need(held['entries'][:len(before)] == before,
              f'the ledger does not begin with the {count_of(len(before), "entry", "entries")} '
              f'already kept, and a '
              'ledger is only added to')
        self.ledger = held

    @property
    def last_check(self) -> Check:
        """The last check on the model's own setup; none while the checks wait
        for a person to confirm the import that brought them. A ledger that is
        refused, or another model's, says nothing of it either."""
        if waits(self):
            return Check(0, None)
        try:
            _check_ledger(self.ledger, 'the ledger')
        except ValueError:
            return Check(0, REFUSED)
        if self.ledger['model'] != self.model_hash:
            return Check(0, REFUSED)
        for entry in reversed(self.ledger['entries']):
            if entry['setup'] == 'same':
                return Check(int(entry['seq']), entry['verdict'])
        return Check(0, None)

    def describe(self) -> str:
        """A few words on what it holds, for the project tree."""
        if self.refusal is not None:
            return 'refused, not what was written'
        model = self.read()
        g, d, n = len(model.gauges), len(model.drives), len(model.levels)
        return (f'{model.header["identity"]["design"]["name"]}, {g} gauge{"s" * (g != 1)}, '
                f'{d} drive{"s" * (d != 1)}, {n} level{"s" * (n != 1)}')

    def __eq__(self, other: object) -> bool:
        """The same measurement with the same checks and later surveys."""
        return (isinstance(other, ArticleModel) and self.header == other.header
                and self.block == other.block and self.ledger == other.ledger
                and self.later_surveys == other.later_surveys)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'ArticleModel({self.describe()})'


def dof_of(row: Mapping[str, Any]) -> str:
    """A row's degree of freedom, as data names one."""
    return f'{row["node"]}{row["direction"]}'


def _check_ledger(ledger: dict[str, Any], what: str) -> None:
    """Hold a ledger to the format's own reader, and then to what a project can save, as
    a header is held."""
    with _its_words(what) as finder:
        finder._check_ledger(ledger, what)
    _held_to(ledger, _ledger_form(), what)


# ---- files ---------------------------------------------------------------------------------


def _parsed(data: bytes, what: str) -> dict[str, Any]:
    from ..io.article_model import ArticleModelError
    from ..io.strict_json import parsed

    held = parsed(data, what, ArticleModelError)
    _need(isinstance(held, dict), f'{what} is not a JSON object')
    return held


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
    from ..io.article_model import BINARY_FILE, HEADER_FILE, ArticleModelError
    from ..io.strict_json import bytes_of

    if '\0' in os.fspath(folder) or os.fspath(folder) != os.fspath(folder).encode(
            'utf-8', 'replace').decode('utf-8'):
        raise ArticleModelError(f'{os.fspath(folder)!a} cannot be the path of a folder')
    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    paths = [os.path.join(folder, name) for name in (HEADER_FILE, BINARY_FILE)]
    for path in paths:
        if not os.path.isfile(path):
            raise FileNotFoundError(f'{folder} is not an article model: it has no '
                                    f'{os.path.basename(path)}')
    header = _parsed(bytes_of(paths[0], ArticleModelError), HEADER_FILE)
    block = bytes_of(paths[1], ArticleModelError)
    held = None if ledger is None else read_ledger(ledger)
    try:
        made = ArticleModel(header, block)
        made._whole()
        made.set_ledger(held)
        return made
    except ArticleModelError as error:
        raise ArticleModelError(f'{os.path.basename(folder)}: {error}') from None


def read_ledger(path: str | os.PathLike) -> dict[str, Any]:
    """Read a check ledger."""
    from ..io.article_model import ArticleModelError
    from ..io.strict_json import bytes_of

    name = os.path.basename(os.fspath(path))
    held = _parsed(bytes_of(path, ArticleModelError), name)
    _check_ledger(held, name)
    return held


def write(model: ArticleModel, folder: str | os.PathLike) -> str:
    """Write a model to a folder, made when it is not there. A folder that
    holds one is refused: a model is written once. Its ledger is not the
    model's and is not written there. The folder is returned."""
    from ..io.article_model import BINARY_FILE, HEADER_FILE, ArticleModelError
    from ..io.atomic import asked_first, once_free

    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    if any(os.path.lexists(os.path.join(folder, name)) for name in (HEADER_FILE, BINARY_FILE)):
        raise ArticleModelError(f'{folder} already holds an article model, which is not written '
                                'over')
    os.makedirs(folder, exist_ok=True)
    asked_first()
    # the header last: a folder without one is not a model
    for name, data in ((BINARY_FILE, model.block),
                       (HEADER_FILE, json.dumps(model.header, ensure_ascii=False, indent=1,
                                                allow_nan=False).encode('utf-8') + b'\n')):
        part = os.path.join(folder, f'{name}.partial')
        with open(part, 'wb') as f:
            f.write(data)
        once_free(os.replace, part, os.path.join(folder, name))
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
    from ..io import article_model as finder

    block = bytearray(finder.MAGIC)
    placed: dict[int, dict[str, Any]] = {}

    def put(value: Any) -> Any:
        if isinstance(value, np.ndarray):
            if id(value) not in placed:
                kind = {'c': 'c16', 'f': 'f8', 'i': 'i4', 'u': 'u1', 'b': 'u1'}[value.dtype.kind]
                raw = np.ascontiguousarray(value).astype(finder._DTYPES[kind]).tobytes()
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
    made = {'format': finder.FORMAT, 'format_minor': 0, 'content_hash': '',
            'binary': {'file': finder.BINARY_FILE, 'bytes': len(block),
                       'sha256': finder._sha256(bytes(block))},
            'convention': finder.CONVENTION, **body}
    made['content_hash'] = header_hash(made)
    model = ArticleModel(made, bytes(block))
    model._whole()
    model.set_ledger(ledger)
    return model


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
    from ..io.article_model import packed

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
