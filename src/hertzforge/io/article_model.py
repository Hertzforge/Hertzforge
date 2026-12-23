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
directions the level measured and where the others came from.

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

HEADER_FILE = 'model.json'
BINARY_FILE = 'model.bin'
MAGIC = b'HFMDL01\0'
FORMAT = 'hertzforge-article-model/1'
LEDGER_FORMAT = 'hertzforge-model-ledger/1'
#: the minor version of both formats this module knows in full
FORMAT_MINOR = 0
CONVENTION = 'G = E[X X^H] per line'

#: copies of `schema/article-model.schema.json` and
#: `schema/model-ledger.schema.json`, installed with the package
_SCHEMAS = os.path.join(os.path.dirname(__file__), 'article_model_schemas')
_MODEL_SCHEMA = 'article-model.schema.json'
_LEDGER_SCHEMA = 'model-ledger.schema.json'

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
    """
    if value is None or isinstance(value, bool):
        return json.dumps(value).encode()
    if isinstance(value, (int, float)):
        return _canonical_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).encode('utf-8')
    if isinstance(value, (list, tuple)):
        return b'[' + b','.join(canonical(item) for item in value) + b']'
    if isinstance(value, Mapping):
        return b'{' + b','.join(canonical(key) + b':' + canonical(value[key])
                                for key in sorted(value)) + b'}'
    raise ArticleModelError(f'a {type(value).__name__} is not a JSON value')


def _canonical_number(value: float) -> bytes:
    """A number as its float64 bits, so `5` and `5.0` are the same."""
    if isinstance(value, int) and abs(value) > 2 ** 53:
        raise ArticleModelError(f'{value} is not exact as a 64-bit float')
    number = float(value)
    if not math.isfinite(number):
        raise ArticleModelError('a number in the JSON is not finite')
    # adding zero turns a negative zero into zero
    return b'#' + struct.pack('>d', number + 0.0).hex().encode()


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
    object, and no `NaN` or `Infinity`."""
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
    except (ValueError, RecursionError) as error:
        raise ArticleModelError(f'{what} is not JSON: {error}') from None
    if not isinstance(value, dict):
        raise ArticleModelError(f'{what} is not a JSON object')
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
        return number and float(value).is_integer()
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
            yield _Fault(where, f'is not {" or ".join(kinds)}')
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
    if 'items' in schema:
        for i, item in enumerate(value):
            yield from _faults(item, schema['items'], file, f'{where}[{i}]')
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
    if len(value) < schema.get('minProperties', 0):
        yield _Fault(where, f'has fewer than {schema["minProperties"]} members')
    known, other = schema.get('properties', {}), schema.get('additionalProperties', True)
    for name, item in value.items():
        if name in known:
            yield from _faults(item, known[name], file, dot + name)
        elif other is False:
            yield _Fault(dot + name, 'is not a member the format has', unknown=True)
        elif other is not True:
            yield from _faults(item, other, file, dot + name)


def _check_form(value: dict[str, Any], what: str, expected: str,
                schema: str) -> tuple[str, ...]:
    """Check the version and, at the known minor version, the form. The members
    a later minor version has that this module does not know are given back."""
    form, minor = value.get('format'), value.get('format_minor')
    if form != expected:
        raise ArticleModelError(f'{what} is "{form}", and this reads "{expected}"')
    if not _is(minor, 'integer') or minor < 0:
        raise ArticleModelError(f'{what} has no "format_minor", a whole number')
    faults = list(_faults(value, _schema(schema), schema))
    if minor > FORMAT_MINOR:
        return tuple(fault.where for fault in faults if fault.unknown)
    # an unknown member is named before anything it may have caused
    first = min(faults, key=lambda fault: not fault.unknown, default=None)
    if first is not None:
        raise ArticleModelError(f'{what}: {first}')
    return ()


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
    """A level's frequency response, every direction in it.

    Attributes:
        level: The level's number.
        frequency: The lines, Hz.
        frf: Lines by gauges by drives, each gauge's unit per volt.
        directions: Lines by drives by directions: the drive directions, one
            to a column, the strongest first.
        source: Lines by directions: the level each direction's response comes
            from, or -1 where no level measured it.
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
    _formed: dict[int, FormedResponse] = field(default_factory=dict, repr=False)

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
        """The random level that reached the response nearest `overall_db`, the
        later one on a tie, and whether `overall_db` is outside what was
        measured."""
        wanted = float(overall_db)
        if not math.isfinite(wanted):
            raise ValueError(f'{overall_db} is not a response level in dB')
        reached = {i: self.overall_db(i) for i in self.random_levels}
        level = min(reached, key=lambda i: (abs(reached[i] - wanted), -i))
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
        value, vector = np.linalg.eigh(_unpacked(self.array(held['drive']), len(self.drives)))
        value, vector = value[:, ::-1], vector[:, :, ::-1]
        return vector, np.where(_kept(value), level, -1)

    def response(self, level: int | None = None) -> FormedResponse:
        """A level's frequency response: its own H1 estimate in the directions
        it measured, and the response of the earlier level its record names in
        each of the rest. A direction no level measured adds nothing, and the
        line is then not `complete`.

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
        if level not in self._formed:
            cross = self.aligned_cross(level)
            drive = self.matrices(level).drive
            vector, source = self._directions(level)
            power = _powers(vector, drive)
            own = source == level
            # the response to each direction, a direction to a column
            to = np.einsum('lgd,ldj->lgj', cross, vector)
            to = np.where(own[:, None, :], to / np.where(own, power, 1.0)[:, None, :], 0.0)
            for other in np.unique(source[(source >= 0) & ~own]):
                carried = np.einsum('lgd,ldj->lgj', self.response(int(other)).frf, vector)
                to = np.where((source == other)[:, None, :], carried, to)
            self._formed[int(level)] = FormedResponse(
                level=int(level), frequency=self.frequency,
                frf=np.einsum('lgj,ldj->lgd', to, vector.conj()),
                directions=vector, source=source)
        return self._formed[int(level)]

    def controlled_response(self, level: int | None = None) -> np.ndarray:
        """`response` in the coordinates the test was controlled in: lines by
        controlled quantities by drives, or by virtual drives under a drive
        transformation."""
        frf = self.response(level).frf
        transform = self.header['identity']['setup'].get('transformations', {})
        if 'response' in transform:
            place = {row['channel']: i for i, row in enumerate(self.gauges)}
            rows = [place[c] for c in transform['response']['columns']]
            frf = self.array(transform['response']['values']) @ frf[:, rows]
        else:
            frf = frf[:, [i for i, row in enumerate(self.gauges) if row['role'] == 'control']]
        if 'drive' in transform:
            place = {row['channel']: i for i, row in enumerate(self.drives)}
            columns = [place[c] for c in transform['drive']['rows']]
            frf = frf[:, :, columns] @ self.array(transform['drive']['values'])
        return frf

    def multiple_coherence(self, level: int) -> np.ndarray:
        """Each gauge's coherence with all the drives, lines by gauges, 0 to 1.
        NaN for a gauge with no stored autospectrum, which has none."""
        held = self.matrices(level)
        value, vector = np.linalg.eigh(held.drive)
        kept = _kept(value)
        inverse = np.where(kept, 1.0 / np.where(kept, value, 1.0), 0.0)
        to = np.einsum('lgd,ldj->lgj', held.cross, vector)
        coherent = np.einsum('lgj,lj->lg', np.abs(to) ** 2, inverse)
        autos = held.autospectra
        ratio = np.where(autos > 0.0, coherent / np.where(autos > 0.0, autos, 1.0), 0.0)
        return np.where(np.isnan(autos), np.nan, np.clip(ratio, 0.0, 1.0))

    def ordinary_coherence(self, level: int) -> np.ndarray:
        """Each gauge's coherence with the one drive, lines by gauges. With
        several drives the coherence is the multiple one."""
        if len(self.drives) != 1:
            raise ValueError(f'the model has {len(self.drives)} drives; ordinary coherence is '
                             'for one, and multiple coherence for several')
        return self.multiple_coherence(level)

    # --- the other two estimates, from one level's matrices alone ---

    def _whole_level(self, level: int, estimate: str) -> tuple[RandomLevel, np.ndarray]:
        """A level's matrices and aligned cross spectrum, refused when it did
        not measure every direction on every line."""
        _, source = self._directions(level)
        short = int(np.count_nonzero(np.any(source != level, axis=1)))
        if short:
            raise ValueError(f'{estimate} is formed from one level\'s own matrices, and level '
                             f'{level} did not measure every drive direction on {short} of '
                             f'{len(source)} lines')
        return self.matrices(level), self.aligned_cross(level)

    def h2(self, level: int) -> np.ndarray:
        """The H2 estimate, lines by gauges by drives. With several drives it
        needs as many gauges as drives, all with cross spectra. NaN where a
        gauge has no autospectrum or does not follow the drive at all."""
        held, cross = self._whole_level(level, 'H2')
        n_g, n_d = len(self.gauges), len(self.drives)
        if n_d == 1:
            with np.errstate(divide='ignore', invalid='ignore'):
                frf = held.autospectra[:, :, None] / cross.conj()
            return np.where(np.isfinite(frf), frf, np.nan)
        if n_g != n_d or len(held.full) != n_g:
            raise ValueError(f'H2 with {n_d} drives needs {n_d} gauges with their cross spectra '
                             f'stored, and the model has {n_g} gauges, {len(held.full)} of them '
                             'with cross spectra')
        try:
            return held.response @ np.linalg.inv(np.conj(np.swapaxes(cross, 1, 2)))
        except np.linalg.LinAlgError:
            raise ValueError(f'H2 does not exist: level {level}\'s cross spectrum is singular on '
                             'a line') from None

    def hv(self, level: int) -> np.ndarray:
        """The Hv estimate, lines by gauges by drives, a gauge at a time. NaN
        for a gauge with no autospectrum."""
        held, cross = self._whole_level(level, 'Hv')
        n_l, n_g, n_d = cross.shape
        out = np.full(cross.shape, np.nan, dtype=complex)
        for i in range(n_g):
            if np.isnan(held.autospectra[:, i]).any():
                continue
            matrix = np.empty((n_l, n_d + 1, n_d + 1), dtype=complex)
            matrix[:, :n_d, :n_d] = held.drive
            matrix[:, :n_d, n_d] = cross[:, i].conj()
            matrix[:, n_d, :n_d] = cross[:, i]
            matrix[:, n_d, n_d] = held.autospectra[:, i]
            u = np.linalg.eigh(matrix)[1][:, :, 0]
            with np.errstate(divide='ignore', invalid='ignore'):
                estimate = -np.conj(u[:, :n_d] / u[:, n_d:])
            out[:, i] = np.where(np.isfinite(estimate), estimate, np.nan)
        return out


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
    values = model.array(pointer)
    _need(not finite or np.isfinite(values).all(), f'{where} holds a value that is not finite')
    return values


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
    places = [(row['node'], row['direction'], row['quantity']) for row in model.channels
              if all(key in row for key in ('node', 'direction', 'quantity'))]
    _need(len(set(places)) == len(places),
          'two rows have the same node, direction and quantity')
    gauges = [row['channel'] for row in model.gauges]
    drives = [row['channel'] for row in model.drives]
    controls = [row['channel'] for row in model.channels if row['role'] == 'control']
    _need(drives and controls, 'the model needs at least one drive and one control')

    grid = header['grid']
    lo, hi = grid['band']
    n_b, n_q = int(hi - lo), len(controls)
    _need(0 <= lo < hi <= grid['lines'], f'grid.band is {grid["band"]}, not a range of the '
                                         f'grid\'s {grid["lines"]} lines')
    transform = setup.get('transformations', {})
    if 'response' in transform:
        part, where = transform['response'], 'transformations.response'
        _roles(part['columns'], controls, f'{where}.columns', 'control')
        n_q = len(part['rows'])
        _length(part['units'], n_q, f'{where}.units')
        _transform(model, part, where, n_b)
    if 'drive' in transform:
        part, where = transform['drive'], 'transformations.drive'
        _roles(part['rows'], drives, f'{where}.rows', 'drive')
        _transform(model, part, where, n_b)
    _roles([gain['channel'] for gain in setup.get('declared', {}).get('amplifier_gains', ())],
           drives, 'declared.amplifier_gains', 'drive')

    storage = header['storage']
    for name in ('full_gauges', 'diagonal_gauges'):
        _roles(storage[name], gauges, f'storage.{name}', 'gauge')
        _need(storage[name] == [c for c in gauges if c in storage[name]],
              f'storage.{name} is not in the order of the rows')
    both = set(storage['full_gauges']) & set(storage['diagonal_gauges'])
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
    _roles([x['channel'] for x in header.get('station_limits', ())], drives, 'station_limits',
           'drive')

    validity = header['validity']
    first, end = validity['band']
    _need(lo <= first < end <= hi, f'validity.band is {validity["band"]}, which is not inside '
                                   f'grid.band, {grid["band"]}')
    _length(validity['highest']['gauges'], len(gauges), 'validity.highest.gauges')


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

    drives = [row['channel'] for row in model.drives]
    for i, level in enumerate(model.levels):
        at = f'levels[{i}]'
        _length(level['reached']['gauges'], n_g, f'{at}.reached.gauges')
        _length(level['drive_rms_v'], n_d, f'{at}.drive_rms_v')
        for k, entry in enumerate(level.get('resonances', ())):
            _length(entry['peak_response'], n_g, f'{at}.resonances[{k}].peak_response')
        if 'spectrum' in level['signal']:
            _array(model, level['signal']['spectrum'], f'{at}.signal.spectrum', 'f8', (n_b, n_q))
        if 'limit_mask' in level:
            _array(model, level['limit_mask'], f'{at}.limit_mask', 'u1', (n_b, n_limits))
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
    for name, (dtype, shape) in shapes.items():
        if name in held:
            _array(model, held[name], f'{where}.{name}', dtype, shape)
    for name, beside in (('response_diagonal', 'response'), ('noise_diagonal', 'noise')):
        _need((name in held) == (n_n > 0 and beside in held),
              f'{where} {"has" if name in held else "lacks"} {name}, which does not go with its '
              f'{n_n} diagonal gauges')
    if 'direction_source' not in held:
        return
    vector, source = model._directions(level)
    earlier = [i for i in model.random_levels if i < level]
    _need(np.isin(source, [-1, level, *earlier]).all(),
          f'{where}.direction_source names a level that is not this one, an earlier random one '
          'or -1')
    power = _powers(vector, _unpacked(model.array(held['drive']), n_d))
    _need((power[source == level] > 0.0).all(),
          f'{where}: a direction said to be measured has no power')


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

    body = put(header)
    binary = bytes(data)
    made = {'format': FORMAT, 'format_minor': FORMAT_MINOR, 'content_hash': '',
            'binary': {'file': BINARY_FILE, 'bytes': len(binary), 'sha256': _sha256(binary)},
            'convention': CONVENTION}
    given = sorted(set(made) & set(body))
    if given:
        raise ArticleModelError(f'"{given[0]}" is put in by the writer and is not given')
    made.update(body)
    made['content_hash'] = content_hash(made)
    # what a reader would refuse is not written
    model = _checked(folder, made, binary)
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
        os.replace(partial, path)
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
        model is refused.

    Returns
    -------
    dict
        The ledger as it now is.
    """
    path = os.fspath(path)
    name = model.content_hash if isinstance(model, ArticleModel) else str(model)
    stored = (read_ledger(path) if os.path.exists(path) else
              {'format': LEDGER_FORMAT, 'format_minor': FORMAT_MINOR, 'model': name,
               'entries': []})
    _need('seq' not in entry, 'an entry\'s "seq" is put in when it is added, and is not given')
    if isinstance(model, ArticleModel) and 'drive_rms_v' in entry:
        _length(entry['drive_rms_v'], len(model.drives), 'the entry\'s drive_rms_v')
    ledger = {**stored, 'model': name,
              'entries': [*stored['entries'], {'seq': len(stored['entries']) + 1, **entry}]}
    replace_ledger(path, ledger)
    return ledger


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
    _need(max(stored['format_minor'], new['format_minor']) <= FORMAT_MINOR,
          'the ledger is of a later minor version, which this reads and does not write')
    _need(stored['model'] == new['model'],
          f'{path} is the ledger of {stored["model"]}, not of {new["model"]}')
    count = len(stored['entries'])
    _need(canonical(new['entries'][:count]) == canonical(stored['entries']),
          f'{path} is only added to, and the new ledger does not start with its {count} entries')
    _put_file(path, _json_bytes(new))
