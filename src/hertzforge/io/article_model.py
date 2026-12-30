"""The article model: a test article's measured response at rising levels.

An article model is a folder of two files, `model.bin` (the arrays) and
`model.json` (the header, written last), laid out in
`docs/article-model.md`. `read` checks both hashes and everything the
format asks of a reader before it gives a model back; `write` makes a new
folder and never writes over one. `ArticleModel` forms the frequency
response, the coherence and the rest from the stored matrices by the
page's formulas.

A level measures some drive directions and takes the rest from earlier
levels. `ArticleModel.response` puts the two together, so a caller gets one
whole response for a level, with a record on every line of which
directions the level measured and where the others came from. Where neither
has a direction, the response is not formed on the line.

The model's check ledger is a separate file, which `append_entry` only adds
to.

Spectral matrices here are `G = E[X X^H]`, as in the reference file; the
analysis side's own objects hold the conjugate. A frequency response is the
same in both.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import struct
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .atomic import asked_first, once_free

HEADER_FILE = 'model.json'
BINARY_FILE = 'model.bin'
MAGIC = b'HFMDL01\0'
FORMAT = 'hertzforge-article-model/1'
LEDGER_FORMAT = 'hertzforge-model-ledger/1'
#: A folder's mark that its model was checked, outside the content hash.
CHECKED_FILE = 'checked.json'
CHECKED_FORMAT = 'hertzforge-model-checked/1'
#: the minor version of each format this module knows in full
FORMAT_MINOR = 2
LEDGER_MINOR = 1
CONVENTION = 'G = E[X X^H] per line'
#: the most objects and lists that may be inside one another, the outermost counted
MAX_DEPTH = 128

#: copies of `schema/article-model.schema.json` and
#: `schema/model-ledger.schema.json`, installed with the package
_SCHEMAS = os.path.join(os.path.dirname(__file__), 'article_model_schemas')
_MODEL_SCHEMA = 'article-model.schema.json'
_LEDGER_SCHEMA = 'model-ledger.schema.json'

#: how far a stored direction may be from orthonormal, and a carried one from
#: what its source level knows
UNIT_TOLERANCE = 1e-6
#: how far a level's stated rms may be from its matrices', as a fraction, and
#: its overall response, dB, for the model to be written
RMS_TOLERANCE, DB_TOLERANCE = 1e-5, 1e-4

_DTYPES = {'f8': '<f8', 'c16': '<c16', 'i4': '<i4', 'u1': 'u1'}


class ArticleModelError(ValueError):
    """A model or a ledger that cannot be taken, with what failed."""


# --- JSON, its canonical form and its hash ---------------------------------------


def canonical(value: Any) -> bytes:
    """A parsed JSON value in the canonical form the content hash is taken over.

    Parameters
    ----------
    value : object
        The value as `json` parses it.

    Returns
    -------
    bytes
        The bytes. Two spellings of one value give the same ones.

    Raises
    ------
    ArticleModelError
        When the value has no canonical form, one nested more than `MAX_DEPTH`
        deep among them.
    """
    _check_depth(value, 'the JSON')
    return _canonical(value)


def _check_depth(value: Any, what: str) -> None:
    """Refuse a value nested deeper than the format takes, before anything here
    follows it down."""
    level, depth = [value], 0
    while level := [item for item in level if isinstance(item, (Mapping, list, tuple))]:
        depth += 1
        if depth > MAX_DEPTH:
            raise ArticleModelError(f'{what} is nested more than {MAX_DEPTH} deep')
        level = [inner for item in level
                 for inner in (item.values() if isinstance(item, Mapping) else item)]


def _canonical(value: Any) -> bytes:
    if value is None or isinstance(value, bool):
        return json.dumps(value).encode()
    if isinstance(value, (int, float)):
        return _canonical_number(value)
    if isinstance(value, str):
        try:
            return json.dumps(value, ensure_ascii=False).encode('utf-8')
        except UnicodeEncodeError:
            raise ArticleModelError('a string in the JSON holds half of a surrogate pair'
                                    ) from None
    if isinstance(value, (list, tuple)):
        return b'[' + b','.join(_canonical(item) for item in value) + b']'
    if isinstance(value, Mapping):
        return b'{' + b','.join(_canonical(key) + b':' + _canonical(value[key])
                                for key in sorted(value)) + b'}'
    raise ArticleModelError(f'a {type(value).__name__} is not a JSON value')


def _canonical_number(value: float) -> bytes:
    """A number as its float64 bits, so `5` and `5.0` are the same."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ArticleModelError('a number in the JSON is not finite')
    if abs(value) >= 2 ** 53:
        raise ArticleModelError(f'{value!r:.40} is 2^53 or more in size, which the format does '
                                'not take')
    # adding zero turns a negative zero into zero
    return b'#' + struct.pack('>d', float(value) + 0.0).hex().encode()


def content_hash(header: Mapping[str, Any]) -> str:
    """A header's content hash, over every member but `content_hash` itself.

    Parameters
    ----------
    header : mapping
        The header, with `binary.sha256` already in place.

    Returns
    -------
    str
        `sha256:` and 64 hex digits.
    """
    return _sha256(canonical({k: v for k, v in header.items() if k != 'content_hash'}))


def _sha256(data: bytes) -> str:
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def _parse(data: bytes, what: str) -> dict[str, Any]:
    """A file's one JSON object: no byte order mark, no name twice in an
    object, no `NaN` or `Infinity`, and nothing nested past `MAX_DEPTH`."""
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out = dict(items)
        if len(out) != len(items):
            names = [name for name, _ in items]
            twice = next(name for name in names if names.count(name) > 1)
            raise ArticleModelError(f'{what} has "{twice}" twice in one object')
        return out

    def constant(name: str) -> None:
        raise ArticleModelError(f'{what} holds {name}, which is not a JSON number')

    if data.startswith(b'\xef\xbb\xbf'):
        raise ArticleModelError(f'{what} starts with a byte order mark')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except ArticleModelError:
        raise
    except RecursionError:
        raise ArticleModelError(f'{what} is nested more than {MAX_DEPTH} deep') from None
    except ValueError as error:
        raise ArticleModelError(f'{what} is not JSON: {error}') from None
    if not isinstance(value, dict):
        raise ArticleModelError(f'{what} is not a JSON object')
    _check_depth(value, what)
    return value


# --- The schema -------------------------------------------------------------------


@functools.cache
def _schema(name: str) -> dict[str, Any]:
    with open(os.path.join(_SCHEMAS, name), encoding='utf-8') as f:
        return json.load(f)


@dataclass(frozen=True)
class _Fault:
    """Where a value does not fit the schema and how; `unknown` when it is a
    member the schema has no name for."""

    where: str
    reason: str
    unknown: bool = False

    def __str__(self) -> str:
        return f'{self.where or "the object"} {self.reason}'


def _is(value: Any, kind: str) -> bool:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == 'integer':
        # `5.0` is refused in the place of an integer, which JSON Schema lets by
        return number and isinstance(value, int)
    if kind == 'number':
        return number
    return isinstance(value, {'object': dict, 'array': list, 'string': str, 'boolean': bool,
                              'null': type(None)}[kind])


def _same(a: Any, b: Any) -> bool:
    return canonical(a) == canonical(b)


def _faults(value: Any, schema: Any, file: str, where: str = '') -> Iterator[_Fault]:
    """How `value` breaks `schema`, for the part of JSON Schema the two schemas
    use. The package does not depend on a JSON Schema library; a test holds
    this to one on the golden files and on broken copies of them."""
    if schema is False:
        yield _Fault(where, 'does not belong there')
        return
    if schema is True:
        return
    if '$ref' in schema:
        target, _, pointer = schema['$ref'].partition('#')
        target = target or file
        found: Any = _schema(target)
        for step in pointer.strip('/').split('/'):
            found = found[step]
        yield from _faults(value, found, target, where)
    kinds = schema.get('type')
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(_is(value, kind) for kind in kinds):
            decimal = ('integer' in kinds and isinstance(value, float) and value.is_integer())
            yield _Fault(where, 'is a whole number written with a decimal point or an exponent'
                         if decimal else f'is not {" or ".join(kinds)}')
            return
    if 'const' in schema and not _same(value, schema['const']):
        yield _Fault(where, f'is {json.dumps(value)[:80]}, not {json.dumps(schema["const"])}')
    if 'enum' in schema and not any(_same(value, item) for item in schema['enum']):
        yield _Fault(where, f'is {json.dumps(value)[:80]}, not one of '
                            f'{", ".join(json.dumps(item) for item in schema["enum"])}')
    if _is(value, 'number'):
        yield from _number_faults(value, schema, where)
    elif isinstance(value, str):
        # `$` in Python also matches before a last line break
        pattern = schema.get('pattern')
        if pattern is not None and not re.search(re.sub(r'\$$', r'\\Z', pattern), value):
            yield _Fault(where, f'is {json.dumps(value)[:80]}, which is not of its form')
        if len(value) > schema.get('maxLength', math.inf):
            yield _Fault(where, f'is longer than {schema["maxLength"]} characters')
    elif isinstance(value, list):
        yield from _list_faults(value, schema, file, where)
    elif isinstance(value, dict):
        yield from _object_faults(value, schema, file, where)
    for part in schema.get('allOf', ()):
        yield from _faults(value, part, file, where)
    if 'oneOf' in schema and sum(not _broken(value, part, file)
                                 for part in schema['oneOf']) != 1:
        yield _Fault(where, 'has none, or more than one, of the forms it may take')
    if 'not' in schema and not _broken(value, schema['not'], file):
        yield _Fault(where, 'has a value or a member it may not have')
    if 'if' in schema:
        branch = 'else' if _broken(value, schema['if'], file) else 'then'
        yield from _faults(value, schema.get(branch, True), file, where)


def _broken(value: Any, schema: Any, file: str) -> bool:
    return next(_faults(value, schema, file), None) is not None


def _number_faults(value: float, schema: Mapping[str, Any], where: str) -> Iterator[_Fault]:
    for key, bad, words in (('minimum', lambda v, k: v < k, 'at least'),
                            ('maximum', lambda v, k: v > k, 'at most'),
                            ('exclusiveMinimum', lambda v, k: v <= k, 'above'),
                            ('exclusiveMaximum', lambda v, k: v >= k, 'below'),
                            ('multipleOf', lambda v, k: v % k != 0, 'a multiple of')):
        if key in schema and bad(value, schema[key]):
            yield _Fault(where, f'is {value}, and it must be {words} {schema[key]}')


def _list_faults(value: list, schema: Mapping[str, Any], file: str,
                 where: str) -> Iterator[_Fault]:
    if len(value) < schema.get('minItems', 0):
        yield _Fault(where, f'has {len(value)} items, fewer than {schema["minItems"]}')
    if len(value) > schema.get('maxItems', math.inf):
        yield _Fault(where, f'has {len(value)} items, more than {schema["maxItems"]}')
    if schema.get('uniqueItems') and len({canonical(item) for item in value}) != len(value):
        yield _Fault(where, 'has the same item twice')
    first = schema.get('prefixItems', [])
    for i, item in enumerate(value):
        yield from _faults(item, first[i] if i < len(first) else schema.get('items', True), file,
                           f'{where}[{i}]')
    if 'contains' in schema and all(_broken(item, schema['contains'], file) for item in value):
        yield _Fault(where, 'lacks an item it must have')


def _object_faults(value: dict, schema: Mapping[str, Any], file: str,
                   where: str) -> Iterator[_Fault]:
    dot = f'{where}.' if where else ''
    for name in schema.get('required', ()):
        if name not in value:
            yield _Fault(where, f'has no "{name}"')
    for name, needs in schema.get('dependentRequired', {}).items():
        for other in needs if name in value else ():
            if other not in value:
                yield _Fault(where, f'has "{name}" and no "{other}"')
    known, other = schema.get('properties', {}), schema.get('additionalProperties', True)
    if sum(name in known or other is not False for name in value) < schema.get('minProperties', 0):
        yield _Fault(where, f'has fewer than {schema["minProperties"]} members')
    for name, item in value.items():
        if name in known:
            yield from _faults(item, known[name], file, dot + name)
        elif other is False:
            yield _Fault(dot + name, 'is not a member the format has', unknown=True)
        elif other is not True:
            yield from _faults(item, other, file, dot + name)


def _check_form(value: dict[str, Any], what: str, expected: str,
                schema: str) -> tuple[str, ...]:
    """Check the version and the form. The members a later minor version has
    that this module does not know are given back; the ones it does know are
    held to the schema at any minor version, since a minor version only adds."""
    form, minor = value.get('format'), value.get('format_minor')
    if form != expected:
        raise ArticleModelError(f'{what} is "{form}", and this reads "{expected}"')
    if not _is(minor, 'integer') or minor < 0:
        raise ArticleModelError(f'{what} has no "format_minor", a whole number')
    known = LEDGER_MINOR if expected == LEDGER_FORMAT else FORMAT_MINOR
    faults = list(_faults({**value, 'format_minor': min(minor, known)}, _schema(schema), schema))
    refused = faults if minor <= known else [fault for fault in faults if not fault.unknown]
    # an unknown member is named before anything it may have caused
    first = min(refused, key=lambda fault: not fault.unknown, default=None)
    if first is not None:
        raise ArticleModelError(f'{what}: {first}')
    return tuple(fault.where for fault in faults if fault.unknown)


# --- The model --------------------------------------------------------------------


@dataclass(frozen=True)
class RandomLevel:
    """A random level's matrices as stored, unpacked.

    Attributes:
        level: The level's number.
        cross: `G_rd`, lines by gauges by drives, its fitted delay still in it.
        drive: `G_dd`, lines by drives by drives.
        full: The places among the gauges of those with cross spectra.
        response: `G_rr` of the gauges in `full`, lines by those by those.
        autospectra: Lines by gauges; NaN for a gauge with none stored.
        noise: The full gauges' matrix with the drives off, or None.
        noise_autospectra: Lines by gauges with the drives off; NaN for a
            gauge with none stored. None when no noise was stored.
    """

    level: int
    cross: np.ndarray
    drive: np.ndarray
    full: np.ndarray
    response: np.ndarray
    autospectra: np.ndarray
    noise: np.ndarray | None
    noise_autospectra: np.ndarray | None


@dataclass(frozen=True)
class FormedResponse:
    """A level's frequency response, measured and carried directions together.

    Attributes:
        level: The level's number.
        frequency: The lines, Hz.
        frf: Lines by gauges by drives, each gauge's unit per volt. NaN on a
            line that is not `complete`, where the response is not formed.
        directions: Lines by drives by directions: the drive directions, one
            to a column, the strongest first.
        source: Lines by directions: the level each direction's response comes
            from, or -1 where it is not known.
    """

    level: int
    frequency: np.ndarray
    frf: np.ndarray
    directions: np.ndarray
    source: np.ndarray

    @property
    def measured(self) -> np.ndarray:
        """Lines by directions: whether this level measured the direction."""
        return self.source == self.level

    @property
    def complete(self) -> np.ndarray:
        """Per line: whether the response is known in every direction."""
        return np.all(self.source >= 0, axis=1)


@dataclass(frozen=True)
class GridResponse:
    """A level's response and coherence on a grid as coarse or coarser.

    Attributes:
        level: The level's number.
        frequency: The new grid's lines inside the model's band, Hz.
        frf: Lines by gauges by drives; NaN on a line not `covered`.
        coherence: Lines by gauges, the multiple coherence; NaN on a line not
            `covered` and for a gauge with no autospectrum.
        covered: Per line: whether every line of the model it takes is one the
            model may be read on and complete at the level.
    """

    level: int
    frequency: np.ndarray
    frf: np.ndarray
    coherence: np.ndarray
    covered: np.ndarray


@dataclass(frozen=True)
class LevelChoice:
    """The level a wanted response is read at.

    Attributes:
        level: The nearest random level's number.
        reached_db: What that level reached.
        outside: 'above' or 'below' when the wanted response is louder than the
            highest measured or quieter than the lowest, otherwise None. The
            model is held at the level and not extended.
    """

    level: int
    reached_db: float
    outside: str | None


@dataclass
class ArticleModel:
    """An article model as read: its header, and its arrays by their pointers.

    Attributes:
        folder: The folder it was read from.
        header: `model.json` as parsed.
        ignored: The members of a later minor version that this module does
            not know, by their place in the header. A caller says there were
            some; the model is never written back.
    """

    folder: str
    header: dict[str, Any]
    ignored: tuple[str, ...] = ()
    _binary: bytes = field(default=b'', repr=False)
    _places: list[tuple] = field(default_factory=list, repr=False)
    _parts: dict[int, np.ndarray] = field(default_factory=dict, repr=False)

    def array(self, pointer: Mapping[str, Any]) -> np.ndarray:
        """The array a pointer of the header names, read-only."""
        shape = [int(n) for n in pointer['shape']]
        return np.frombuffer(self._binary, _DTYPES[pointer['dtype']], math.prod(shape),
                             int(pointer['offset'])).reshape(shape)

    @property
    def content_hash(self) -> str:
        """The model's name."""
        return self.header['content_hash']

    @property
    def channels(self) -> list[dict[str, Any]]:
        """The channel rows of the setup it was measured with."""
        return self.header['identity']['setup']['channels']

    @property
    def gauges(self) -> list[dict[str, Any]]:
        """The rows that are not drives, in order."""
        return [row for row in self.channels if row['role'] != 'drive']

    @property
    def drives(self) -> list[dict[str, Any]]:
        """The drive rows, in order."""
        return [row for row in self.channels if row['role'] == 'drive']

    @property
    def levels(self) -> list[dict[str, Any]]:
        """The levels, in the order they were measured."""
        return self.header['levels']

    @property
    def random_levels(self) -> list[int]:
        """The numbers of the random levels."""
        return [i for i, level in enumerate(self.levels) if 'random' in level]

    @property
    def frequency(self) -> np.ndarray:
        """The lines of the grid's band, Hz."""
        lo, hi = (int(k) for k in self.header['grid']['band'])
        return np.arange(lo, hi) * float(self.header['grid']['df_hz'])

    @property
    def usable(self) -> np.ndarray:
        """Per line of the band: whether the model may be read on it
        (`validity.band`)."""
        lo, hi = (int(k) for k in self.header['grid']['band'])
        first, end = self.header['validity']['band']
        lines = np.arange(lo, hi)
        return (lines >= first) & (lines < end)

    # --- levels ---

    def overall_db(self, level: int) -> float:
        """The response a random level reached, dB against `level_reference`."""
        return float(self._random(level)['reached']['overall_db'])

    def highest_level(self) -> int:
        """The random level that reached the highest response, the later one on
        a tie: the level to read when none is asked for."""
        return max(self.random_levels, key=lambda i: (self.overall_db(i), i))

    def nearest_level(self, overall_db: float) -> LevelChoice:
        """The random level that reached the response nearest `overall_db`, and
        whether `overall_db` is outside what was measured. Halfway between two
        it is the lower one, and of levels that reached the same the later."""
        wanted = float(overall_db)
        if not math.isfinite(wanted):
            raise ValueError(f'{overall_db} is not a response level in dB')
        reached = {i: self.overall_db(i) for i in self.random_levels}
        level = self.random_levels[0]
        for i, db in reached.items():
            held = reached[level]
            # against the middle of the two, where two distances could round apart
            middle = held / 2.0 + db / 2.0
            if wanted > middle if db > held else db == held or wanted <= middle:
                level = i
        outside = None
        if wanted > float(self.header['validity']['highest']['overall_db']):
            outside = 'above'
        elif wanted < min(reached.values()):
            outside = 'below'
        return LevelChoice(level, reached[level], outside)

    def _random(self, level: int) -> dict[str, Any]:
        if (isinstance(level, bool) or not isinstance(level, (int, np.integer))
                or not 0 <= level < len(self.levels)):
            raise ValueError(f'the model has no level {level}; its levels are 0 to '
                             f'{len(self.levels) - 1}')
        found = self.levels[level]
        if 'random' not in found:
            raise ValueError(f'level {level} is a {found["signal"]["kind"]} level, which has no '
                             'spectral matrices')
        return found

    # --- matrices and what is formed from them ---

    def matrices(self, level: int) -> RandomLevel:
        """A random level's matrices as they were measured."""
        held = self._random(level)['random']['matrices']
        n_g, n_d = len(self.gauges), len(self.drives)
        place = {row['channel']: i for i, row in enumerate(self.gauges)}
        storage = self.header['storage']
        full = np.array([place[c] for c in storage['full_gauges']], dtype=int)
        diagonal = np.array([place[c] for c in storage['diagonal_gauges']], dtype=int)

        def both(matrix: str, spectra: str) -> tuple[np.ndarray, np.ndarray]:
            square = _unpacked(self.array(held[matrix]), len(full))
            autos = np.full((len(square), n_g), np.nan)
            autos[:, full] = np.einsum('lii->li', square).real
            if len(diagonal):
                autos[:, diagonal] = self.array(held[spectra])
            return square, autos

        response, autospectra = both('response', 'response_diagonal')
        noise, noise_autospectra = (both('noise', 'noise_diagonal') if 'noise' in held
                                    else (None, None))
        return RandomLevel(level=int(level), cross=self.array(held['cross']),
                           drive=_unpacked(self.array(held['drive']), n_d), full=full,
                           response=response, autospectra=autospectra, noise=noise,
                           noise_autospectra=noise_autospectra)

    def aligned_cross(self, level: int) -> np.ndarray:
        """`G_rd` with the level's `applied_s` taken out."""
        held = self._random(level)['random']
        delay = float(held['delay']['applied_s'])
        return (self.array(held['matrices']['cross'])
                * np.exp(2j * np.pi * self.frequency * delay)[:, None, None])

    def _directions(self, level: int) -> tuple[np.ndarray, np.ndarray]:
        """The level's drive directions and where each one's response is from."""
        held = self._random(level)['random']['matrices']
        if 'directions' in held:
            return self.array(held['directions']), self.array(held['direction_source'])
        # a level without the record measured what its drives did drive
        value, vector = np.linalg.eigh(_unpacked(self.array(held['drive']), len(self.drives)))
        source = np.where(_kept(value), level, -1).astype(np.int32)
        return vector[:, :, ::-1], source[:, ::-1]

    def _knows(self, level: int, vector: np.ndarray) -> np.ndarray:
        """Lines by columns: whether the level knows the whole of each unit
        vector over the drives in the columns of `vector`."""
        own, source = self._directions(level)
        within = np.einsum('ldj,lj,lej->lde', own, source >= 0, own.conj())
        return np.linalg.norm(within @ vector - vector, axis=1) <= UNIT_TOLERANCE

    def _known_part(self, level: int) -> np.ndarray:
        """The response over the directions the level knows. It is the level's
        response on a complete line only."""
        if level not in self._parts:
            cross, drive = self.aligned_cross(level), self.matrices(level).drive
            vector, source = self._directions(level)
            own = source == level
            # the response to each direction, a direction to a column
            to = np.einsum('lgd,ldj->lgj', cross, vector)
            to = np.where(own[:, None, :],
                          to / np.where(own, _powers(vector, drive), 1.0)[:, None, :], 0.0)
            for other in np.unique(source[(source >= 0) & ~own]):
                carried = np.einsum('lgd,ldj->lgj', self._known_part(int(other)), vector)
                to = np.where((source == other)[:, None, :], carried, to)
            self._parts[int(level)] = np.einsum('lgj,ldj->lgd', to, vector.conj())
        return self._parts[int(level)]

    def response(self, level: int | None = None) -> FormedResponse:
        """A level's frequency response: its own H1 estimate in the directions
        it measured, and in each of the rest the response of the earlier level
        its record names. On a line with a direction that is not known the
        response is not formed, and is NaN.

        Parameters
        ----------
        level : int, optional
            A random level's number. The highest level when left out.

        Returns
        -------
        FormedResponse
            The response, and per line which directions the level measured.
        """
        level = self.highest_level() if level is None else level
        self._random(level)
        vector, source = self._directions(level)
        complete = np.all(source >= 0, axis=1)
        return FormedResponse(
            level=int(level), frequency=self.frequency,
            frf=np.where(complete[:, None, None], self._known_part(level), np.nan),
            directions=vector, source=source)

    def controlled_response(self, level: int | None = None) -> np.ndarray:
        """`response` in the coordinates the test was controlled in: lines by
        controlled quantities by drives, or by virtual drives under a drive
        transformation. NaN on a line that is not complete, unless the level
        knows every virtual drive whole there."""
        level = self.highest_level() if level is None else level
        formed = self.response(level)
        frf = formed.frf
        transform = self.header['identity']['setup'].get('transformations', {})
        if 'drive' in transform:
            values = self.array(transform['drive']['values'])
            place = {row['channel']: i for i, row in enumerate(self.drives)}
            to = np.zeros((len(frf), len(self.drives), values.shape[2]), dtype=complex)
            to[:, [place[c] for c in transform['drive']['rows']]] = values
            size = np.linalg.norm(to, axis=1, keepdims=True)
            known = self._knows(level, to / np.where(size > 0.0, size, 1.0)).all(axis=1)
            frf = np.where((formed.complete | known)[:, None, None],
                           self._known_part(level) @ to, np.nan)
        if 'response' in transform:
            place = {row['channel']: i for i, row in enumerate(self.gauges)}
            rows = [place[c] for c in transform['response']['columns']]
            return self.array(transform['response']['values']) @ frf[:, rows]
        return frf[:, [i for i, row in enumerate(self.gauges) if row['role'] == 'control']]

    def multiple_coherence(self, level: int) -> np.ndarray:
        """Each gauge's coherence with all the drives, lines by gauges, 0 to 1.
        NaN for a gauge with no stored autospectrum, which has none."""
        held = self.matrices(level)
        return _coherence(held.cross, held.drive, held.autospectra)

    def ordinary_coherence(self, level: int) -> np.ndarray:
        """Each gauge's coherence with each drive alone, lines by gauges by
        drives, 0 to 1. NaN for a gauge with no stored autospectrum.

        This is the pairwise coherence: it takes no account of the other
        drives, so with correlated drives the values overlap and do not add up
        to the multiple coherence. With one drive it is the multiple one."""
        held = self.matrices(level)
        whole = held.autospectra[:, :, None] * np.einsum('ldd->ld', held.drive).real[:, None, :]
        return _share(np.abs(held.cross) ** 2, whole)

    def controlled_autospectra(self, level: int) -> np.ndarray:
        """The autospectrum of each controlled quantity, lines by quantities:
        the controls' own, or under a response transformation the diagonal of
        `T_r G_cc T_r^H`."""
        held = self.matrices(level)
        transform = self.header['identity']['setup'].get('transformations', {})
        if 'response' not in transform:
            return held.autospectra[:, [i for i, row in enumerate(self.gauges)
                                        if row['role'] == 'control']]
        full = list(self.header['storage']['full_gauges'])
        at = [full.index(c) for c in transform['response']['columns']]
        values = self.array(transform['response']['values'])
        controls = held.response[:, at][:, :, at]
        return ((values @ controls) * values.conj()).sum(axis=2).real

    def on_grid(self, level: int, df_hz: float) -> GridResponse:
        """A level's response and coherence on the lines of a grid whose
        spacing is a whole multiple of the model's. A coarser line is the
        average of the stored matrices about it, with the formed response in
        place of what a carried direction's own cross spectrum holds.

        Parameters
        ----------
        level : int
            A random level's number.
        df_hz : float
            The spacing wanted, Hz. One finer than the model's, or not a
            multiple of it, is refused: the model does not say what lies
            between its lines.

        Returns
        -------
        GridResponse
            The response and coherence, and which lines the model covers.
        """
        self._random(level)
        own = float(self.header['grid']['df_hz'])
        ratio = float(df_hz) / own
        step = round(ratio) if math.isfinite(ratio) else 0
        if step < 1 or abs(ratio - step) > 1e-9 * step:
            raise ValueError(f'a line spacing of {df_hz} Hz is not a whole multiple of the '
                             f'model\'s {own:g} Hz, and the model does not say what lies between '
                             'its lines')
        formed, held = self.response(level), self.matrices(level)
        may = self.usable & formed.complete
        lo, hi = (int(k) for k in self.header['grid']['band'])
        lines = np.arange(-(-lo // step), (hi - 1) // step + 1)
        if step == 1:
            coherence = _coherence(held.cross, held.drive, held.autospectra)
            return GridResponse(int(level), formed.frequency,
                                np.where(may[:, None, None], formed.frf, np.nan),
                                np.where(may[:, None], coherence, np.nan), may)

        # half a line each to two neighbors when a line is midway between them
        about = np.arange(-(step // 2), step // 2 + 1)
        weight = np.where(2 * np.abs(about) == step, 0.5, 1.0)
        taken = lines[:, None] * step + about - lo
        # at an end of the band, as many lines as there are on both sides
        first, end = (int(k) for k in self.header['validity']['band'])
        center = lines * step
        reach = np.minimum(center - first, end - 1 - center)
        used = np.abs(about) <= np.maximum(reach, 0)[:, None]
        weights = np.where(used, weight, 0.0)
        weights /= weights.sum(axis=1, keepdims=True)
        taken = np.where(used, taken, 0)
        covered = (reach >= 0) & np.all(~used | may[np.clip(taken, 0, hi - lo - 1)], axis=1)

        def average(values: np.ndarray) -> np.ndarray:
            return np.einsum('lk,lk...->l...', weights[covered], values[taken[covered]])

        power = _powers(formed.directions, held.drive)
        floor = float(self.levels[level]['random'].get('direction_floor', 0.0))
        power = np.maximum(power, floor * power.max(axis=1, keepdims=True))
        played = np.einsum('ldj,lj,lej->lde', formed.directions, power, formed.directions.conj())
        frf = np.full((len(lines), *formed.frf.shape[1:]), np.nan, dtype=complex)
        coherence = np.full(frf.shape[:2], np.nan)
        if covered.any():
            frf[covered] = average(formed.frf @ played) @ np.linalg.inv(average(played))
            coherence[covered] = _coherence(average(self.aligned_cross(level)),
                                            average(held.drive), average(held.autospectra))
        return GridResponse(int(level), lines * (step * own), frf, coherence, covered)


def _coherence(cross: np.ndarray, drive: np.ndarray, autos: np.ndarray) -> np.ndarray:
    """Multiple coherence, lines by gauges; NaN where there is no autospectrum."""
    value, vector = np.linalg.eigh(drive)
    kept = _kept(value)
    inverse = np.where(kept, 1.0 / np.where(kept, value, 1.0), 0.0)
    to = np.einsum('lgd,ldj->lgj', cross, vector)
    coherent = np.einsum('lgj,lj->lg', np.abs(to) ** 2, inverse)
    return _share(coherent, autos)


def _share(part: np.ndarray, whole: np.ndarray) -> np.ndarray:
    """A coherence: 0 where there is nothing to share, NaN where it is not known."""
    ratio = np.where(whole > 0.0, part / np.where(whole > 0.0, whole, 1.0), 0.0)
    return np.where(np.isnan(whole), np.nan, np.clip(ratio, 0.0, 1.0))


def band_rms(spectra: np.ndarray, df: float) -> np.ndarray:
    """The rms over the lines, first, of autospectra of one spacing."""
    return np.sqrt(df * np.asarray(spectra).sum(axis=0))


def overall_db(rms: np.ndarray, reference: np.ndarray) -> float:
    """What the controlled quantities' rms values come to together, dB."""
    mean = float(np.mean((np.asarray(rms) / np.asarray(reference)) ** 2))
    return 10.0 * math.log10(mean) if mean > 0.0 else -math.inf


def _kept(value: np.ndarray) -> np.ndarray:
    """Which eigenvalues of a line's `G_dd` count as driven."""
    largest = np.maximum(value.max(axis=1, keepdims=True), 0.0)
    return (value > value.shape[1] * 2.0 ** -52 * largest) & (value > 0.0)


def _powers(vector: np.ndarray, drive: np.ndarray) -> np.ndarray:
    """The drive power in each direction, lines by directions."""
    return np.einsum('lij,lik,lkj->lj', vector.conj(), drive, vector).real


def _unpacked(packed: np.ndarray, n: int) -> np.ndarray:
    """Whole Hermitian matrices from their upper triangles, row by row."""
    out = np.empty((len(packed), n, n), dtype=complex)
    row, column = np.triu_indices(n)
    out[:, column, row] = packed.conj()
    out[:, row, column] = packed
    return out


def packed(matrix: np.ndarray) -> np.ndarray:
    """Hermitian matrices, lines first, as their upper triangles row by row,
    with a real diagonal: how a model stores one."""
    matrix = np.asarray(matrix)
    row, column = np.triu_indices(matrix.shape[-1])
    out = matrix[:, row, column].astype(complex)
    out[:, row == column] = out[:, row == column].real
    return out


# --- Reading ----------------------------------------------------------------------


def read(folder: str | os.PathLike) -> ArticleModel:
    """Read and check an article model.

    Parameters
    ----------
    folder : path-like
        The folder that holds `model.json` and `model.bin`.

    Returns
    -------
    ArticleModel
        The model, its hashes verified.

    Raises
    ------
    ArticleModelError
        When the format does not let a reader take it, naming what failed.
    FileNotFoundError
        When the folder holds no model.
    """
    folder = os.path.abspath(os.fspath(folder))
    path = os.path.join(folder, HEADER_FILE)
    if not os.path.isfile(path):
        raise FileNotFoundError(f'{folder} is not an article model: it has no {HEADER_FILE}')
    with open(path, 'rb') as f:
        header = _parse(f.read(), HEADER_FILE)
    binary = os.path.join(folder, BINARY_FILE)
    if not os.path.isfile(binary):
        raise ArticleModelError(f'{folder} has a {HEADER_FILE} and no {BINARY_FILE}')
    with open(binary, 'rb') as f:
        data = f.read()
    return _checked(folder, header, data)


def from_parts(header: Mapping[str, Any], data: bytes, folder: str = '') -> ArticleModel:
    """A model from its two parts, checked as `read` checks a folder's.

    Parameters
    ----------
    header : mapping
        The header, as `model.json` holds it.
    data : bytes
        The arrays, as `model.bin` holds them.
    folder : str, optional
        Where they are from, which the model then says.

    Returns
    -------
    ArticleModel
        The model, its hashes verified.

    Raises
    ------
    ArticleModelError
        When the format does not let a reader take it, naming what failed.
    """
    return _checked(folder, dict(header), bytes(data))


def _checked(folder: str, header: dict[str, Any], data: bytes) -> ArticleModel:
    """The model, once every rule of "Reading a Model" holds."""
    if header.get('format') != FORMAT:
        raise ArticleModelError(f'{HEADER_FILE} is "{header.get("format")}", and this reads '
                                f'"{FORMAT}"')
    if header.get('content_hash') != content_hash(header):
        raise ArticleModelError(f'{HEADER_FILE} is not what was written: its content does not '
                                'have its content_hash')
    ignored = _check_form(header, HEADER_FILE, FORMAT, _MODEL_SCHEMA)
    model = ArticleModel(folder, header, ignored, data)
    try:
        said = header['binary']
        if said['bytes'] != len(data):
            raise ArticleModelError(f'{BINARY_FILE} is {len(data)} bytes, and {HEADER_FILE} says '
                                    f'{said["bytes"]}')
        if said['sha256'] != _sha256(data):
            raise ArticleModelError(f'{BINARY_FILE} is not what was written: its bytes do not '
                                    'have the hash in binary.sha256')
        if not data.startswith(MAGIC):
            raise ArticleModelError(f'{BINARY_FILE} does not start as a model\'s block file does')
        _check_setup(model)
        _check_levels(model)
        _check_climb(model)
        _check_places(model)
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        # only a later minor version gets here without having fit the schema
        raise ArticleModelError(f'{HEADER_FILE} lacks something every model has: {error!r}'
                                ) from None
    return model


def _need(holds: Any, reason: str) -> None:
    if not holds:
        raise ArticleModelError(reason)


def _array(model: ArticleModel, pointer: Mapping[str, Any], where: str, dtype: str,
           shape: Sequence[int | None], finite: bool = True) -> np.ndarray:
    """An array, once its pointer is right. A None in `shape` is any size."""
    size = [int(n) for n in pointer['shape']]
    _need(pointer['dtype'] == dtype, f'{where} is {pointer["dtype"]}, not {dtype}')
    _need(len(size) == len(shape)
          and all(n >= 0 and want in (None, n) for n, want in zip(size, shape)),
          f'{where} has the shape {size}, not '
          f'{["any" if n is None else n for n in shape]}')
    offset, length = pointer['offset'], pointer['length']
    _need(length == math.prod(size) * np.dtype(_DTYPES[dtype]).itemsize,
          f'{where} says {length} bytes, which its shape does not come to')
    _need(offset % 8 == 0 and len(MAGIC) <= offset
          and offset + length <= len(model._binary), f'{where} does not lie in {BINARY_FILE}')
    model._places.append((offset, offset + length, dtype, tuple(size), where))
    values = model.array(pointer)
    _need(not finite or np.isfinite(values).all(), f'{where} holds a value that is not finite')
    return values


def _check_places(model: ArticleModel) -> None:
    """No two arrays share bytes unless they are one array pointed at twice,
    and at a known minor version they fill the file, padded with zeros. A later
    one may have arrays that are not known here."""
    known = model.header['format_minor'] <= FORMAT_MINOR
    end, before = len(MAGIC), 'the magic'
    for start, stop, _, _, where in sorted({place[:4]: place for place in model._places}.values()):
        _need(start >= end, f'{before} and {where} overlap in {BINARY_FILE}')
        _need(not known or start == end,
              f'{BINARY_FILE} holds bytes from {end} to {start} that belong to no array')
        end, before = stop, where
        if known:
            end += -stop % 8
            _need(model._binary[stop:end] == bytes(end - stop),
                  f'{where} is not padded with zeros to 8 bytes in {BINARY_FILE}')
    _need(not known or end == len(model._binary),
          f'{BINARY_FILE} holds bytes from {end} on that belong to no array')


def _hermitian(values: np.ndarray, n: int, where: str) -> None:
    """A packed matrix's diagonal is real and not negative."""
    row, column = np.triu_indices(n)
    diagonal = values[:, row == column]
    _need((diagonal.imag == 0.0).all(), f'{where} has a diagonal that is not real')
    _need((diagonal.real >= 0.0).all(), f'{where} holds a negative autospectrum')


def _length(values: Sequence, count: int, where: str) -> None:
    _need(len(values) == count, f'{where} has {len(values)} places, not {count}')


def _roles(named: Sequence, among: Sequence, where: str, role: str) -> None:
    for channel in named:
        _need(channel in among, f'{where} names channel {channel}, which is not a {role}')


def _check_setup(model: ArticleModel) -> None:
    """The channels, the grid and every part outside the levels."""
    header, setup = model.header, model.header['identity']['setup']
    channels = [row['channel'] for row in model.channels]
    _need(len(set(channels)) == len(channels), 'two rows have the same channel number')
    placed: dict[tuple, int] = {}
    for row in model.channels:
        if (place := row_place(row)) is not None:
            _need(place not in placed, f'channels {placed.get(place)} and {row["channel"]} are '
                                       'at one node and direction and measure the same thing')
            placed[place] = row['channel']
    gauges = [row['channel'] for row in model.gauges]
    drives = [row['channel'] for row in model.drives]
    controls = [row['channel'] for row in model.channels if row['role'] == 'control']
    _need(drives and controls, 'the model needs at least one drive and one control')

    grid = header['grid']
    frame, rate = grid['frame_length'], grid['sample_rate_hz']
    _need(frame > 0 and frame % 2 == 0, f'grid.frame_length is {frame}, not an even number')
    _need(math.isclose(grid['df_hz'], rate / frame, rel_tol=1e-9, abs_tol=0.0),
          f'grid.df_hz is {grid["df_hz"]}, and the rate over the frame is {rate / frame}')
    _need(grid['lines'] == frame // 2 + 1, f'grid.lines is {grid["lines"]}, and the frame gives '
                                           f'{frame // 2 + 1}')
    lo, hi = grid['band']
    n_b, n_q = int(hi - lo), len(controls)
    _need(0 <= lo < hi <= grid['lines'], f'grid.band is {grid["band"]}, not a range of the '
                                         f'grid\'s {grid["lines"]} lines')
    transform = setup.get('transformations', {})
    if 'response' in transform:
        part, where = transform['response'], 'transformations.response'
        _roles(part['columns'], controls, f'{where}.columns', 'control')
        _distinct(part['columns'], f'{where}.columns')
        n_q = len(part['rows'])
        _length(part['units'], n_q, f'{where}.units')
        _transform(model, part, where, n_b)
    if 'drive' in transform:
        part, where = transform['drive'], 'transformations.drive'
        _roles(part['rows'], drives, f'{where}.rows', 'drive')
        _distinct(part['rows'], f'{where}.rows')
        _length(part['rows'], len(drives), f'{where}.rows')
        _transform(model, part, where, n_b)
    _roles([gain['channel'] for gain in setup.get('declared', {}).get('amplifier_gains', ())],
           channels, 'declared.amplifier_gains', 'row')

    storage = header['storage']
    for name in ('full_gauges', 'diagonal_gauges'):
        _roles(storage[name], gauges, f'storage.{name}', 'gauge')
        _need(storage[name] == [c for c in gauges if c in storage[name]],
              f'storage.{name} is not in the order of the rows')
    both = set(storage['full_gauges']) & set(storage['diagonal_gauges'])
    _roles(controls, storage['full_gauges'], 'the channel table', 'full gauge')
    _need(not both, f'channel {min(both, default=0)} is both a full and a diagonal gauge')
    _need((storage['form'] == 'full') == (storage['full_gauges'] == gauges),
          f'storage.form is "{storage["form"]}", which its gauges do not say')
    _length(header['level_reference']['rms'], n_q, 'level_reference.rms')

    limits = header.get('limits')
    if limits is not None:
        _roles([x['channel'] for x in limits['response']], gauges, 'limits.response', 'gauge')
        _roles([x['channel'] for x in limits['drive']], drives, 'limits.drive', 'drive')
        for i, limit in enumerate(limits['response']):
            if 'spectrum' in limit:
                where = f'limits.response[{i}].spectrum'
                values = _array(model, limit['spectrum'], where, 'f8', (n_b,), finite=False)
                _need(not np.isinf(values).any(), f'{where} holds an infinite limit')
    limited = [x['channel'] for x in header.get('station_limits', ())]
    _roles(limited, drives, 'station_limits', 'drive')
    _distinct(limited, 'station_limits')

    validity = header['validity']
    first, end = validity['band']
    _need(lo <= first < end <= hi, f'validity.band is {validity["band"]}, which is not inside '
                                   f'grid.band, {grid["band"]}')
    gates = header['surveys']['gates']
    _need(gates['current_below'] <= gates['changed_above'],
          'surveys.gates.current_below is above changed_above')
    for name in ('repeat_reading', 'closing_reading'):
        read = header['surveys'].get(name, {})
        worst = [read['worst_gauge']['channel']] if 'worst_gauge' in read else []
        _roles([*worst, *read.get('gauges_not_judged', ())], gauges, f'surveys.{name}', 'gauge')
        for band in read.get('bands_not_judged', ()):
            _roles(band.get('gauges', ()), gauges, f'surveys.{name}', 'gauge')


def _distinct(values: Sequence, where: str) -> None:
    _need(len(set(values)) == len(values), f'{where} names one channel twice')


def _transform(model: ArticleModel, part: Mapping[str, Any], where: str, n_b: int) -> None:
    values = _array(model, part['values'], f'{where}.values', 'c16',
                    (None, len(part['rows']), len(part['columns'])))
    _need(len(values) in (1, n_b), f'{where}.values holds {len(values)} lines, neither 1 nor '
                                   f'{n_b}')


def _check_levels(model: ArticleModel) -> None:
    header = model.header
    n_b, n_g, n_d = len(model.frequency), len(model.gauges), len(model.drives)
    n_q = len(header['level_reference']['rms'])
    limits = header.get('limits', {'response': (), 'drive': ()})
    n_limits = len(limits['response']) + len(limits['drive'])
    random = model.random_levels
    _need(random, 'the model has no random level')
    named = {'storage.timing_level': header['storage']['timing_level'],
             'surveys.reference_level': header['surveys']['reference_level']}
    surveys = [('surveys.closing', header['surveys'].get('closing', {}))]
    surveys += [(f'surveys.opening[{i}]', survey)
                for i, survey in enumerate(header['surveys'].get('opening', ()))]
    named.update({f'{where}.level': survey['level'] for where, survey in surveys
                  if 'level' in survey})
    for where, level in named.items():
        _need(level in random, f'{where} is {level}, which is not a random level')
    timing = model.levels[header['storage']['timing_level']]['random']['delay']
    _need(timing['applied_s'] == 0, 'the timing level has a delay against itself')
    opening = header['surveys'].get('opening')
    _need(not opening or opening[0].get('level') == header['surveys']['reference_level'],
          'the first opening survey is not the reference level')

    drives = [row['channel'] for row in model.drives]
    for i, level in enumerate(model.levels):
        at = f'levels[{i}]'
        _length(level['reached']['gauges'], n_g, f'{at}.reached.gauges')
        _length(level['drive_rms_v'], n_d, f'{at}.drive_rms_v')
        modes = [entry['mode'] for entry in level.get('resonances', ())]
        _need(len(set(modes)) == len(modes), f'{at}.resonances has one mode twice')
        for k, entry in enumerate(level.get('resonances', ())):
            _length(entry['peak_response'], n_g, f'{at}.resonances[{k}].peak_response')
        if 'spectrum' in level['signal']:
            _array(model, level['signal']['spectrum'], f'{at}.signal.spectrum', 'f8', (n_b, n_q))
        if 'limit_mask' in level:
            mask = _array(model, level['limit_mask'], f'{at}.limit_mask', 'u1', (n_b, n_limits))
            _need((mask <= 1).all(), f'{at}.limit_mask holds a value that is neither 0 nor 1')
        if 'random' in level:
            _check_random(model, i, f'{at}.random.matrices', n_b, n_g, n_d)
        for k, window in enumerate(level.get('sine_windows', ())):
            where = f'{at}.sine_windows[{k}]'
            _roles([window['drive']], drives, f'{where}.drive', 'drive')
            points = len(_array(model, window['frequency'], f'{where}.frequency', 'f8', (None,)))
            _array(model, window['response'], f'{where}.response', 'c16', (points, n_g))
            _array(model, window['drive_voltage'], f'{where}.drive_voltage', 'c16', (points,))
        if 'pulse' in level:
            pulse, where = level['pulse'], f'{at}.pulse'
            count = int(pulse['count'])
            _array(model, pulse['peaks'], f'{where}.peaks', 'f8', (count, n_g))
            points = _array(model, pulse['response_spectra'], f'{where}.response_spectra', 'c16',
                            (count, None, n_g)).shape[1]
            _array(model, pulse['drive_spectra'], f'{where}.drive_spectra', 'c16',
                   (count, points, n_d))
            _need(points <= int(pulse['record_length']) // 2 + 1,
                  f'{where} has {points} lines, more than its record gives')

    highest = header['validity']['highest']
    reached = [model.levels[i]['reached'] for i in random]
    _length(highest['gauges'], n_g, 'validity.highest.gauges')
    _need(highest == highest_reached(reached),
          'validity.highest is not the highest response the random levels reached')


def _check_climb(model: ArticleModel) -> None:
    """What the climb names is there."""
    climb = model.header.get('climb')
    if climb is None:
        return
    lo, hi = model.header['grid']['band']
    gauges = [row['channel'] for row in model.gauges]
    controls = sum(row['role'] == 'control' for row in model.channels)
    for i, burst in enumerate(climb['bursts']):
        where = f'climb.bursts[{i}]'
        _need('level' not in burst or burst['level'] in model.random_levels,
              f'{where}.level is not a random level')
        if 'worst' in burst:
            _roles([burst['worst']['channel']], gauges, f'{where}.worst', 'gauge')
        if 'over_limit' in burst:
            over = burst['over_limit']
            _length(over['equivalent_s'], len(over['exponents']),
                    f'{where}.over_limit.equivalent_s')
        if 'verdict' in burst:
            _length(burst['verdict']['error_db'], controls, f'{where}.verdict.error_db')
        if 'shaped' in burst:
            shaped = _array(model, burst['shaped'], f'{where}.shaped', 'u1', (int(hi - lo), 4))
            _need((shaped <= 1).all(), f'{where}.shaped holds a value that is neither 0 nor 1')
    for row in climb['exposure']:
        _need(row.get('burst', -1) < len(climb['bursts']),
              'climb.exposure names a burst that is not there')
    typed = climb.get('typed_ceiling')
    if typed is not None:
        shares = [entry['share'] for entry in typed['typed']]
        _need(climb['ceiling_share'] <= shares[0] * 1.001,
              'climb.ceiling_share is over the ceiling that was typed')
        _need(typed.get('highest_share', 0) <= max(shares) * 1.002,
              'climb.typed_ceiling.highest_share is over every ceiling that was typed')
    state = climb.get('closing_state')
    if state is not None:
        surveys = model.header['surveys']
        _need('closing_reading' in surveys, 'climb.closing_state: there is no closing survey')
        read, gates = surveys['closing_reading'], surveys['gates']
        _need(state not in ('unchanged', 'not_back', 'different')
              or (_judged(read, gates) == 'current' if state == 'unchanged' else
                  _judged(read, gates) != 'current' or _gives(read, gates, 'drifted')),
              f'climb.closing_state is "{state}", which surveys.closing_reading and the gates do '
              f'not give')


def _check_random(model: ArticleModel, level: int, where: str, n_b: int, n_g: int,
                  n_d: int) -> None:
    held = model.levels[level]['random']['matrices']
    n_f = len(model.header['storage']['full_gauges'])
    n_n = len(model.header['storage']['diagonal_gauges'])
    shapes = {'response': ('c16', (n_b, n_f * (n_f + 1) // 2)),
              'response_diagonal': ('f8', (n_b, n_n)),
              'drive': ('c16', (n_b, n_d * (n_d + 1) // 2)),
              'cross': ('c16', (n_b, n_g, n_d)),
              'noise': ('c16', (n_b, n_f * (n_f + 1) // 2)),
              'noise_diagonal': ('f8', (n_b, n_n)),
              'directions': ('c16', (n_b, n_d, n_d)),
              'direction_source': ('i4', (n_b, n_d))}
    arrays = {name: _array(model, held[name], f'{where}.{name}', dtype, shape)
              for name, (dtype, shape) in shapes.items() if name in held}
    for name, beside in (('response_diagonal', 'response'), ('noise_diagonal', 'noise')):
        _need((name in held) == (n_n > 0 and beside in held),
              f'{where} {"has" if name in held else "lacks"} {name}, which does not go with its '
              f'{n_n} diagonal gauges')
        _need(name not in arrays or (arrays[name] >= 0.0).all(),
              f'{where}.{name} holds a negative autospectrum')
    for name, n in (('response', n_f), ('drive', n_d), ('noise', n_f)):
        if name in arrays:
            _hermitian(arrays[name], n, f'{where}.{name}')
    drive = _unpacked(arrays['drive'], n_d)
    if 'directions' not in held:
        return
    vector, source = arrays['directions'], arrays['direction_source']
    away = np.einsum('ldi,ldj->lij', vector.conj(), vector) - np.eye(n_d)
    _need(np.abs(away).max(initial=0.0) <= UNIT_TOLERANCE,
          f'{where}.directions are not orthonormal on a line')
    earlier = [i for i in model.random_levels if i < level]
    _need(np.isin(source, [-1, level, *earlier]).all(),
          f'{where}.direction_source names a level that is not this one, an earlier random one '
          'or -1')
    _need((_powers(vector, drive)[source == level] > 0.0).all(),
          f'{where}: a direction said to be measured has no power')
    for other in earlier:
        _need(model._knows(other, vector)[source == other].all(),
              f'{where}: a direction is carried from level {other}, which does not know the '
              'whole of it')


def highest_reached(reached: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The `validity.highest` of a model whose random levels reached these: the
    highest response, and each gauge's own highest, None for a gauge no level
    has a value for."""
    return {'overall_db': max(one['overall_db'] for one in reached),
            'gauges': [max((x for x in values if x is not None), default=None)
                       for values in zip(*(one['gauges'] for one in reached), strict=True)]}


# --- What a writer is held to -----------------------------------------------------


def _check_written(model: ArticleModel) -> None:
    """What the format asks of a writer, and a reader takes its word for."""
    _check_delays(model)
    for level in model.random_levels:
        _check_figures(model, level)
        _check_directions(model, level)
    for i, level in enumerate(model.levels):
        for k, window in enumerate(level.get('sine_windows', ())):
            _need(window['f_low_hz'] <= window['f_high_hz']
                  and (np.diff(model.array(window['frequency'])) > 0.0).all(),
                  f'levels[{i}].sine_windows[{k}]: the frequencies do not rise')
        if 'pulse' in level:
            pulse = level['pulse']
            _need(math.isclose(pulse['df_hz'], pulse['sample_rate_hz'] / pulse['record_length'],
                               rel_tol=1e-9, abs_tol=0.0),
                  f'levels[{i}].pulse.df_hz is not the rate over the record')


def _check_figures(model: ArticleModel, level: int) -> None:
    """A random level's `reached` and `drive_rms_v` are its matrices' own: a
    reader finds the level by them and does not work them out again."""
    held, said = model.matrices(level), model.levels[level]
    df = float(model.header['grid']['df_hz'])

    def same(where: str, stated: float | None, found: float) -> None:
        _need(stated is not None and abs(stated - found) <= RMS_TOLERANCE * found,
              f'levels[{level}].{where} is {stated}, and the matrices give {found:.9g}')

    for k, found in enumerate(band_rms(held.autospectra, df).tolist()):
        if not math.isnan(found):  # with no autospectrum there is nothing to compare with
            same(f'reached.gauges[{k}]', said['reached']['gauges'][k], found)
    for k, found in enumerate(band_rms(np.einsum('ldd->ld', held.drive).real, df).tolist()):
        same(f'drive_rms_v[{k}]', said['drive_rms_v'][k], found)
    found = overall_db(band_rms(model.controlled_autospectra(level), df),
                       model.header['level_reference']['rms'])
    _need(abs(said['reached']['overall_db'] - found) <= DB_TOLERANCE,
          f'levels[{level}].reached.overall_db is {said["reached"]["overall_db"]}, and the '
          f'matrices give {found:.9g}')


def _check_delays(model: ArticleModel) -> None:
    """Each level's `applied_s` is the one the format's rule gives."""
    timing = model.header['storage']['timing_level']
    strongest, best, last = -math.inf, 0.0, None
    for i, level in enumerate(model.levels):
        delay = level.get('random', level)['delay']
        fitted = delay.get('fitted_s')
        _need(i != timing or fitted is None,
              'the timing level has a fitted_s; the others are fitted to it')
        if 'random' in level:
            if fitted is not None and delay['strength'] > strongest:
                strongest, best = delay['strength'], fitted
            wanted = last = 0.0 if i == timing else best
        else:
            wanted = last if fitted is None else fitted
        # a sine or pulse level with no fit and no random level before it has no rule
        _need(wanted is None or delay['applied_s'] == wanted,
              f'levels[{i}] has an applied_s of {delay["applied_s"]}, and the fits so far give '
              f'{wanted}')


def _check_directions(model: ArticleModel, level: int) -> None:
    """The stored directions are the drive matrix's eigenvectors, the strongest
    first, measured by the floor's rule, and each other one is carried from the
    last earlier level that knows the whole of it."""
    random, where = model.levels[level]['random'], f'levels[{level}].random.matrices'
    vector, source = model._directions(level)
    if 'directions' not in random['matrices']:
        _need((source >= 0).all(), f'{where} has a line on which not every drive direction was '
                                   'played, and no record of the directions it measured')
        return
    drive = model.matrices(level).drive
    power = _powers(vector, drive)
    most = power.max(axis=1, keepdims=True)
    mixed = np.abs(np.swapaxes(vector.conj(), 1, 2) @ drive @ vector)
    mixed[:, range(mixed.shape[1]), range(mixed.shape[1])] = 0.0
    _need((mixed <= UNIT_TOLERANCE * most[:, :, None]).all(),
          f'{where}.directions are not eigenvectors of the drive matrix')
    _need((np.diff(power, axis=1) <= UNIT_TOLERANCE * most).all(),
          f'{where}.directions are not in order of power, the largest first')
    measured, floor = source == level, random['direction_floor'] * most
    # within rounding of the floor either answer is the writer's to give
    _need(np.where(measured, power >= floor - 1e-9 * most, power <= floor + 1e-9 * most).all(),
          f'{where}.direction_source is not what direction_floor makes of the drive matrix')
    wanted = np.full(source.shape, -1)
    for other in (i for i in model.random_levels if i < level):
        wanted = np.where(model._knows(other, vector), other, wanted)
    _need((measured | (source == wanted)).all(),
          f'{where}.direction_source does not name the last earlier level that knows the whole '
          'of a direction')


# --- Rows and setups --------------------------------------------------------------


def row_place(row: Mapping[str, Any]) -> tuple | None:
    """What a channel row is matched by: a drive's node and direction, any other
    row's node, direction and quantity. None when it has not all of them, and
    then it matches nothing."""
    drive = row['role'] == 'drive'
    keys = ('node', 'direction') if drive else ('node', 'direction', 'quantity')
    if any(row.get(key) is None for key in keys):
        return None
    return ('drive' if drive else 'gauge', *(row[key] for key in keys))


@dataclass(frozen=True)
class RowMatch:
    """Which rows of two channel tables are the same.

    Attributes:
        pairs: The channel numbers of each match, the first table's first.
        unplaced: The second table's channels that have no complete place, which
            match nothing. A caller says which they are.
    """

    pairs: tuple[tuple[int, int], ...]
    unplaced: tuple[int, ...]


def match_rows(rows: Sequence[Mapping[str, Any]],
               others: Sequence[Mapping[str, Any]]) -> RowMatch:
    """Match a model's channel rows with those of another table, by place and
    never by channel number, label or position.

    Parameters
    ----------
    rows, others : sequence of mapping
        Rows with `channel`, `role` and, where known, `node`, `direction` and
        `quantity`, spelled as a model spells them.

    Returns
    -------
    RowMatch
        The matches in the order of `rows`.
    """
    found: dict[tuple, int] = {}
    unplaced = []
    for row in others:
        place = row_place(row)
        if place is None:
            unplaced.append(row['channel'])
        elif place in found:
            raise ValueError(f'channels {found[place]} and {row["channel"]} are at one node and '
                             'direction and measure the same thing')
        else:
            found[place] = row['channel']
    return RowMatch(tuple((row['channel'], found[row_place(row)]) for row in rows
                          if row_place(row) in found), tuple(unplaced))


def setup_sha256(setup: Mapping[str, Any]) -> str:
    """The hash a ledger entry knows a setup by, over the `channels` and the
    `station` of an `identity.setup`."""
    return _sha256(canonical({key: setup[key] for key in ('channels', 'station')}))


# --- Writing ----------------------------------------------------------------------


def write(folder: str | os.PathLike, header: Mapping[str, Any]) -> ArticleModel:
    """Write a new article model.

    Parameters
    ----------
    folder : path-like
        Where to. It is made when it is not there, and refused when it already
        holds a model.
    header : mapping
        The header as `docs/article-model.md` lays it out, with a numpy array
        wherever the header points at one, and without `format`,
        `format_minor`, `content_hash`, `binary` and `convention`, which are
        put in here. One array given in two places is stored once.

    Returns
    -------
    ArticleModel
        The model as written.
    """
    folder = os.path.abspath(os.fspath(folder))
    path = os.path.join(folder, HEADER_FILE)
    if os.path.lexists(path):
        raise ArticleModelError(f'{folder} already holds an article model, and a model is never '
                                'written over')
    data = bytearray(MAGIC)
    placed: dict[int, dict[str, Any]] = {}

    def put(value: Any) -> Any:
        if isinstance(value, np.ndarray):
            if id(value) not in placed:
                placed[id(value)] = _place_array(value, data)
            return dict(placed[id(value)])
        if isinstance(value, Mapping):
            return {str(key): put(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [put(item) for item in value]
        return value.item() if isinstance(value, np.generic) else value

    _check_depth(header, 'the header')
    body = put(header)
    binary = bytes(data)
    # the lowest that has what the header holds, so that older software validates it
    newer = 'climb' in body or any('f_error_hz' in found for level in body.get('levels') or ()
                                   for found in level.get('resonances') or ())
    read = body.get('surveys')
    aside = isinstance(read, dict) and any(
        'bands_not_judged' in (read.get(name) or ()) for name in ('repeat_reading', 'closing_reading'))
    made = {'format': FORMAT, 'format_minor': 2 if aside else int(newer), 'content_hash': '',
            'binary': {'file': BINARY_FILE, 'bytes': len(binary), 'sha256': _sha256(binary)},
            'convention': CONVENTION}
    given = sorted(set(made) & set(body))
    if given:
        raise ArticleModelError(f'"{given[0]}" is put in by the writer and is not given')
    made.update(body)
    made['content_hash'] = content_hash(made)
    # what a reader would refuse is not written, nor what would mislead one
    model = _checked(folder, made, binary)
    _check_written(model)
    asked_first(folder)
    os.makedirs(folder, exist_ok=True)
    _put_file(os.path.join(folder, BINARY_FILE), binary)
    _put_file(path, _json_bytes(made))
    return model


def _place_array(values: np.ndarray, data: bytearray) -> dict[str, Any]:
    """Add an array to the block file and give the pointer to it."""
    dtype = ('u1' if values.dtype in (np.uint8, np.bool_)
             else {'c': 'c16', 'f': 'f8', 'i': 'i4'}.get(values.dtype.kind))
    if dtype is None:
        raise ArticleModelError(f'an array of {values.dtype} has no form in a model')
    if dtype == 'i4' and values.size and np.abs(values).max() >= 2 ** 31:
        raise ArticleModelError('an integer array holds a value beyond 32 bits')
    raw = np.ascontiguousarray(values).astype(_DTYPES[dtype]).tobytes()
    pointer = {'dtype': dtype, 'shape': list(values.shape), 'offset': len(data),
               'length': len(raw)}
    data += raw + bytes(-len(raw) % 8)
    return pointer


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=1, allow_nan=False) + '\n').encode()


def _put_file(path: str, data: bytes) -> None:
    """Put a file in place whole, through a temporary name beside it."""
    partial = path + '.partial'
    try:
        with open(partial, 'wb') as f:
            f.write(data)
        once_free(os.replace, partial, path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


# --- The check ledger -------------------------------------------------------------


def read_ledger(path: str | os.PathLike) -> dict[str, Any]:
    """Read and check a model's check ledger.

    Parameters
    ----------
    path : path-like
        The ledger's file.

    Returns
    -------
    dict
        The ledger as parsed: `model`, the content hash it belongs to, and
        `entries`, oldest first.
    """
    path = os.fspath(path)
    with open(path, 'rb') as f:
        ledger = _parse(f.read(), os.path.basename(path))
    _check_ledger(ledger, os.path.basename(path))
    return ledger


def ledger_path(folder: str | os.PathLike) -> str:
    """Where a model's check ledger is kept: beside the model's folder, under
    its name."""
    return os.path.abspath(os.fspath(folder)) + '.ledger.json'


def ledger_of(ledger: Mapping[str, Any], model: str) -> dict[str, Any]:
    """A ledger already parsed, checked as `read_ledger` checks a file's and
    found to be of `model`, a content hash.

    Parameters
    ----------
    ledger : mapping
        The ledger.
    model : str
        The content hash of the model it should belong to.

    Returns
    -------
    dict
        The ledger.

    Raises
    ------
    ArticleModelError
        When it is not a check ledger, or is another model's.
    """
    held = dict(ledger)
    _check_ledger(held, 'the check ledger')
    _need(held['model'] == model,
          f'the check ledger is of {held["model"]}, and the model is {model}')
    return held


def _check_ledger(ledger: dict[str, Any], what: str) -> None:
    canonical(ledger)  # refuses a number with no float64
    _check_form(ledger, what, LEDGER_FORMAT, _LEDGER_SCHEMA)
    entries = ledger.get('entries')
    _need(isinstance(ledger.get('model'), str) and isinstance(entries, list)
          and all(isinstance(entry, dict) for entry in entries),
          f'{what} has no model or no list of entries')
    for place, entry in enumerate(entries, 1):
        _need(entry.get('seq') == place, f'{what}: entry {place} has the seq '
                                         f'{entry.get("seq")}; they count from 1 with no gaps')


def append_entry(path: str | os.PathLike, entry: Mapping[str, Any],
                 model: ArticleModel | str) -> dict[str, Any]:
    """Add a check to the end of a model's ledger.

    Parameters
    ----------
    path : path-like
        The ledger's file. It is made with the first entry.
    entry : mapping
        The entry, without `seq`, which is put in here.
    model : ArticleModel or str
        The model that was checked, or its content hash. A ledger of another
        model is refused, and so is an entry whose verdict is not the one its
        reading and gates give.

    Returns
    -------
    dict
        The ledger as it now is.
    """
    path = os.fspath(path)
    name = model.content_hash if isinstance(model, ArticleModel) else str(model)
    stored = (read_ledger(path) if os.path.exists(path) else
              {'format': LEDGER_FORMAT, 'format_minor': 0, 'model': name,
               'entries': []})
    _need('seq' not in entry, 'an entry\'s "seq" is put in when it is added, and is not given')
    added = {'seq': len(stored['entries']) + 1, **entry}
    ledger = {**stored, 'model': name, 'entries': [*stored['entries'], added]}
    if 'bands_not_judged' in (added.get('reading') or ()):
        # the lowest that has what the ledger holds
        ledger['format_minor'] = max(1, ledger['format_minor'])
    _check_ledger(ledger, 'the new ledger')
    if isinstance(model, ArticleModel):
        if 'drive_rms_v' in entry:
            _length(entry['drive_rms_v'], len(model.drives), 'the entry\'s drive_rms_v')
        _check_same_unit(entry, model)
    if ledger['format_minor'] <= LEDGER_MINOR:
        _check_judged(entry)
    replace_ledger(path, ledger)
    _mark_checked(path, name, added['seq'])
    return ledger


def _mark_checked(path: str, name: str, entries: int) -> None:
    """Mark the model's folder as checked when the ledger is the one beside it, so that a ledger
    that is lost is missed. A mark of more entries is kept: the ledger is then short of some. So
    is one that is damaged or another model's, which says that the history is not known."""
    folder = path.removesuffix('.ledger.json')
    if folder == path or not os.path.isfile(os.path.join(folder, HEADER_FILE)):
        return
    mark = os.path.join(folder, CHECKED_FILE)
    if os.path.lexists(mark):
        try:
            with open(mark, encoding='utf-8') as f:
                old = json.load(f)
            known = (old['format'] == CHECKED_FORMAT and old['model'] == name
                     and old['entries'] < entries)
        except (OSError, ValueError, TypeError, KeyError):
            known = False
        if not known:
            return
    _put_file(mark, _json_bytes({'format': CHECKED_FORMAT, 'model': name, 'entries': entries}))


def _check_same_unit(entry: Mapping[str, Any], model: ArticleModel) -> None:
    """An entry's setup is `same` only on the model's own unit. A run's checks
    of its own model are so without a serial number too."""
    if entry.get('setup') != 'same':
        return
    own = model.header['identity'].get('unit', {}).get('serial')
    checked = entry.get('checked', {}).get('unit_serial')
    alone = entry.get('kind') in ('opening_repeat', 'closing')
    _need(checked == own and (own is not None or alone),
          'the entry\'s setup is "same", and the unit checked is not known to be the model\'s')


def _worst_value(reading: Mapping[str, Any]) -> float:
    """The worst third octave of the whole or of one gauge, which counts as the whole does."""
    return max(reading['worst_third_octave']['value'],
               reading.get('worst_gauge', {'value': 0})['value'])


def _judged(reading: Mapping[str, Any], gates: Mapping[str, Any]) -> str:
    """The verdict the gates give a reading. A gauge that was not judged is never current."""
    value = _worst_value(reading)
    other_table = reading['resonances_appeared'] or reading['resonances_gone']
    return ('changed' if other_table or value > gates['changed_above'] else
            'current' if value < gates['current_below']
            and 'gauges_not_judged' not in reading else 'drifted')


def _gives(reading: Mapping[str, Any], gates: Mapping[str, Any], verdict: str) -> bool:
    """Whether a verdict is one the reading and the gates give. A resonance that moved makes a
    reading under the gates drifted when the shift is over what the model says it can tell, which
    the reading does not hold: so it may be either."""
    found = _judged(reading, gates)
    return verdict == found or (found == 'current' and verdict == 'drifted' and any(
        shift.get('moved') for shift in reading['resonance_shifts']))


def _check_judged(entry: Mapping[str, Any]) -> None:
    """The verdict is the one the reading and the gates give, and a setup is
    the same only with the unit known."""
    gates, verdict = entry['gates'], entry['verdict']
    _need(gates['current_below'] <= gates['changed_above'],
          'the entry\'s gates have current_below above changed_above')
    _need(entry['setup'] != 'same' or entry['kind'] in ('opening_repeat', 'closing')
          or 'unit_serial' in entry['checked'],
          'the entry\'s setup is "same", and the unit checked is not known')
    if verdict not in ('current', 'drifted', 'changed'):
        return
    reading = entry['reading']
    found = _judged(reading, gates)
    _need(_gives(reading, gates, verdict), f'the entry\'s verdict is "{verdict}", and its reading, '
                            f'{_worst_value(reading)} in the worst third octave of the whole or of one gauge, gives "{found}"')
    came_or_went = {'resonance_appeared', 'resonance_gone'}
    _need(verdict == 'changed' or not came_or_went & {x['pattern'] for x in entry['sorting']},
          'a resonance that appeared or went is "changed"')


def newer_ledger(ledger: Mapping[str, Any]) -> bool:
    """Whether a later version of the format wrote the ledger, so that it may
    hold members this one does not know."""
    return ledger['format_minor'] > LEDGER_MINOR


def last_own(ledger: Mapping[str, Any]) -> dict[str, Any] | None:
    """The last entry made on the model's own unit and setup, or None when the
    model has not been checked."""
    return next((entry for entry in reversed(ledger['entries'])
                 if entry.get('setup') == 'same'), None)


def last_verdict(ledger: Mapping[str, Any]) -> str | None:
    """The verdict of `last_own`, or None when there is none, which is not
    `current`."""
    last = last_own(ledger)
    return None if last is None else last['verdict']


def replace_ledger(path: str | os.PathLike, ledger: Mapping[str, Any]) -> None:
    """Put a ledger in place of the stored one, refused unless every stored
    entry is still there, unchanged, at the start of it.

    Parameters
    ----------
    path : path-like
        The ledger's file.
    ledger : mapping
        The whole new ledger.
    """
    path = os.fspath(path)
    new = dict(ledger)
    _check_ledger(new, 'the new ledger')
    stored = read_ledger(path) if os.path.exists(path) else new
    _need(max(stored['format_minor'], new['format_minor']) <= LEDGER_MINOR,
          'the ledger is of a later minor version, which this reads and does not write')
    _need(stored['model'] == new['model'],
          f'{path} is the ledger of {stored["model"]}, not of {new["model"]}')
    count = len(stored['entries'])
    _need(canonical(new['entries'][:count]) == canonical(stored['entries']),
          f'{path} is only added to, and the new ledger does not start with its {count} entries')
    asked_first(path)
    _put_file(path, _json_bytes(new))
