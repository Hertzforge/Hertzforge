"""A compact numeric account of an object, and whether another object is the
same as it within a tolerance.

A content hash says whether two objects are the same to the last bit, which
two platforms, or two releases that save an object differently, seldom are.
`take` gives the hash with a fingerprint: for every value saving the object
would write, by its place in the file, a scalar or a text as it is, an array
of up to `SAMPLES` numbers whole, and of a longer one its shape, dtype,
smallest, largest and summed values, its values at a fixed set of places, and
what its every value goes into: a digest for whole numbers, and projections
for the rest. `compare` reads one against an object, or against the object
it was taken from when that is still held, and says that they are identical,
the same within a tolerance, not confirmed, or where they differ.

A projection is the sum of an array's values, each times a pseudo-random
weight that its position fixes, so a value changed or two exchanged move it.
There are `PROJECTIONS` of them, of the values, of their magnitudes and of
their magnitudes on a logarithmic scale, which a quiet value moves as much
as a loud one does, for each of up to `GROUPS` runs of an array's rows, so
one channel does not hide another. They are not every value: a change is
seen when it is larger than the tolerance times the root sum square of its
group, which for one value among a million is about a thousand times the
tolerance. That is why a comparison says what it read (`by`). A fingerprint
taken before projections were kept is a sample, which most rearrangements
do not move, so one that agrees by it is not confirmed.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import math
import sys
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

import numpy as np

from .remembered import Remembered, held_digest
from .stored_rows import StoredRows

#: how large a relative difference is still the same result. This project's
#: own: far above what rounding leaves in a derivation in double precision,
#: far below what an instrument or a tolerance band resolves
TOLERANCE = 1e-9

#: how many values of a longer array are held; one with no more is held
#: whole. This project's own
SAMPLES = 32

#: a text, or an array of them, longer than this many characters is held as
#: its SHA-256. This project's own
TEXT_LENGTH = 200

#: a difference no larger than this many times the rounding of an array's
#: largest value is read against that value and not against the small one it
#: is found at, where a sum that cancels leaves nothing but rounding. This
#: project's own
ROUNDINGS = 8

#: how the weights of the projections are drawn, kept in a fingerprint so that
#: another way is not read as this one: SplitMix64 of the position, four
#: 16-bit fields of it a weight each
WEIGHTS = 'splitmix64/1'

#: how many projections of an array there are: one weight to a 16-bit field
PROJECTIONS = 4

#: how many runs of rows an array of several has projections for. This
#: project's own
GROUPS = 32

#: how far under its group's largest value the logarithmic scale of a
#: projection reaches before it is linear: 2 to this power, about 1e-12. This
#: project's own
QUIET = -40

#: how many values are projected at a time
BLOCK = 2**16

#: the verdicts of `compare`. `UNCONFIRMED` is for one that nothing differs
#: in and that is not shown to be the same
IDENTICAL, WITHIN, UNCONFIRMED, DIFFERS = (
    'identical', 'within_tolerance', 'unconfirmed', 'differs')


#: the fingerprints read last. This project's own
_TAKEN = Remembered(512)


class _Saved(NamedTuple):
    """An object as saving writes it (`io.native.as_saved`)."""

    file: Any
    beside: Mapping[str, np.ndarray | StoredRows]


@contextlib.contextmanager
def _saved(obj: Any) -> Iterator[_Saved]:
    from ..io import native

    with native.as_saved(obj) as (f, beside):
        yield _Saved(f, beside)


def _leaves(saved: _Saved) -> Iterator[tuple[str, Any]]:
    """(place, value) of everything in the file, but the file's own version
    stamp, which says who wrote it and not what the object holds."""
    f = saved.file
    import h5py

    from ..io.native import STAMP

    names: list[str] = []
    f.visit(names.append)
    for name in ['', *sorted(names)]:
        item = f[name] if name else f
        for key in sorted(item.attrs):
            if name or key != STAMP:
                yield f'{name}@{key}', item.attrs[key]
        if isinstance(item, h5py.Dataset):
            yield name, saved.beside[name] if name in saved.beside else item[()]


def _texts(value: Any) -> str | list[str]:
    """A text, or an array of them, as `str`."""
    if isinstance(value, np.ndarray):
        return [_texts(each) for each in value.ravel().tolist()]        # type: ignore[misc]
    return value.decode('utf-8', 'replace') if isinstance(value, bytes) else str(value)


def _array(value: Any) -> Any:
    """A value as an array; a long record's samples stay as they are kept."""
    return value if isinstance(value, StoredRows) else np.asarray(value)


def _is_numbers(value: Any) -> bool:
    return _array(value).dtype.kind in 'biufc'


def _places(seed: str, count: int) -> np.ndarray:
    """Which values of an array of `count` are held: the first, the last and
    a pseudo-random set `seed` fixes. From SHA-256 and not from a random
    generator, whose stream a later numpy may change."""
    drawn = {int.from_bytes(hashlib.sha256(f'{seed}|{k}'.encode()).digest()[:8], 'big') % count
             for k in range(SAMPLES - 2)}
    return np.array(sorted({0, count - 1, *drawn}))


def _bounded_sum(value: Any) -> Any:
    if isinstance(value, complex):
        return complex(_bounded(value.real), _bounded(value.imag))
    return _bounded(value) if isinstance(value, float) else value


def _bounded(value: float, by: int = 0) -> float:
    """`value` times two to the power `by`, and the largest number there is for one over it: a sum
    of numbers that are each finite is told by a finite one."""
    try:
        value = math.ldexp(value, by)
    except OverflowError:
        value = math.copysign(math.inf, value)
    return 0.0 if math.isnan(value) else max(-sys.float_info.max, min(value, sys.float_info.max))


def _written(value: Any) -> Any:
    """A number as JSON holds it: a complex one as its two parts, and one
    that is not finite by name."""
    if isinstance(value, complex):
        return [_written(value.real), _written(value.imag)]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _read(values: Any, kind: str) -> np.ndarray:
    """What `_written` wrote of a list of numbers, as an array."""
    if kind == 'c':
        return np.array([complex(float(re), float(im)) for re, im in values], dtype=complex)
    return np.array([float(each) for each in values]) if kind == 'f' else np.array(values)


def _splitmix(seed: int, start: int, count: int) -> np.ndarray:
    """SplitMix64 of the counters `start` to `start + count`: whole-number
    arithmetic modulo 2**64, so every platform and numpy give the same."""
    at = np.arange(start + 1, start + count + 1, dtype=np.uint64)
    held = at * np.uint64(0x9E3779B97F4A7C15) + np.uint64(seed)
    held = (held ^ (held >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    held = (held ^ (held >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return held ^ (held >> np.uint64(31))


def _weights(seed: int, start: int, count: int) -> np.ndarray:
    """The weights of `count` places from `start`, a row to a projection:
    from 0.5 up to 1 in size, so none leaves its value out, of either sign."""
    drawn = _splitmix(seed, start, count).astype('<u8')
    fields = drawn.view('<u2').reshape(count, PROJECTIONS).T
    # the lowest 15 bits are the size and the top one the sign
    size = 0.5 + (fields & 0x7FFF) / 65536.0
    return np.negative(size, out=size, where=fields >= 0x8000)


def _pieces(array: np.ndarray) -> Iterator[np.ndarray]:
    """An array's values in order, flat, `BLOCK` of them at a time, those of
    kind float and complex in double precision."""
    from ..io.native import blocks

    wide = {'c': complex, 'f': float}.get(array.dtype.kind)
    for block in blocks(array, BLOCK * array.dtype.itemsize):
        flat = block.reshape(-1)
        yield flat if wide is None else flat.astype(wide)


def _groups(array: np.ndarray) -> list[np.ndarray]:
    """An array in up to `GROUPS` runs of its rows, a row being along its
    last axis."""
    if array.ndim < 2:
        return [array]
    if isinstance(array, StoredRows):
        edges = np.linspace(0, array.shape[0], min(array.shape[0], GROUPS) + 1).astype(int)
        return [array.taking(range(low, high)) for low, high in itertools.pairwise(edges)]
    rows = array.reshape(-1, array.shape[-1])
    edges = np.linspace(0, len(rows), min(len(rows), GROUPS) + 1).astype(int)
    return [rows[low:high] for low, high in itertools.pairwise(edges)]


def _peak(array: np.ndarray) -> float:
    """The largest magnitude of an array's finite values; 0 with none."""
    return max((float(np.abs(_finite(piece)).max(initial=0.0)) for piece in _pieces(array)),
               default=0.0)


def _finite(piece: np.ndarray) -> np.ndarray:
    """A piece's finite values; the piece itself when all are."""
    good = np.isfinite(piece)
    return piece if good.all() else piece[good]


def _projected(group: np.ndarray, seed: int) -> dict[str, Any]:
    """The projections of a group's finite values: `values`, `sizes` and
    `logs`, and the root sum square of the first (`rss`) and the last
    (`log_rss`), which a difference is read against."""
    peak = _peak(group)
    if not peak:
        zero = [0.0] * PROJECTIONS
        return {'values': zero, 'sizes': zero, 'logs': zero, 'rss': 0.0, 'log_rss': 0.0}
    # read as parts of a power of two near the peak, so no square overflows
    power = math.frexp(peak)[1]
    quiet = math.ldexp(peak, QUIET - power)
    sums: list[list[np.ndarray]] = [[], [], []]
    squares: list[list[float]] = [[], []]
    start = 0
    for piece in _pieces(group):
        weights = _weights(seed, start, piece.size)
        start += piece.size
        good = np.isfinite(piece)
        held = piece if good.all() else np.where(good, piece, 0.0)
        held = (np.ldexp(held.real, -power) + 1j * np.ldexp(held.imag, -power)
                if np.iscomplexobj(held) else np.ldexp(held, -power))
        size = np.abs(held)
        with np.errstate(under='ignore'):
            log = np.log1p(size / quiet)
            log = (np.divide(held, size, out=np.zeros_like(held), where=size > 0) * log
                   if np.iscomplexobj(held) else np.copysign(log, held))
            for into, each in zip(sums, (held, size, log), strict=True):
                into.append(np.einsum('kn,n->k', weights, each))
            for into, each in zip(squares, (size, np.abs(log)), strict=True):
                into.append(float(np.einsum('n,n->', each, each)))

    def total(parts: list[np.ndarray], by: int) -> list[Any]:
        # exact to the last bit whatever the number of pieces
        out = []
        for column in np.array(parts).T:
            if np.iscomplexobj(column):
                out.append([_bounded(math.fsum(column.real), by),
                            _bounded(math.fsum(column.imag), by)])
            else:
                out.append(_bounded(math.fsum(column), by))
        return out

    return {'values': total(sums[0], power), 'sizes': total(sums[1], power),
            'logs': total(sums[2], 0),
            'rss': _bounded(math.sqrt(math.fsum(squares[0])), power),
            'log_rss': math.sqrt(math.fsum(squares[1]))}


def _digest_of(pieces: Iterator[np.ndarray]) -> str:
    hasher = hashlib.sha256()
    for piece in pieces:
        hasher.update(piece.astype(piece.dtype.newbyteorder('<')).tobytes())
    return hasher.hexdigest()


def _which_not_finite(piece: np.ndarray) -> np.ndarray:
    """What each number is: 0 finite, 1 not a number, 2 and 3 the infinities;
    a complex one as its two parts."""
    if np.iscomplexobj(piece):
        return np.stack([_which_not_finite(piece.real), _which_not_finite(piece.imag)])
    return (np.isnan(piece) + 2 * np.isposinf(piece) + 3 * np.isneginf(piece)).astype(np.uint8)


def _numbers(value: Any, seed: str) -> dict[str, Any]:
    array = _array(value)
    out: dict[str, Any] = {'shape': list(array.shape), 'dtype': array.dtype.name}
    if array.size <= SAMPLES:
        return {**out, 'values': [_written(each) for each in (
            array.whole() if isinstance(array, StoredRows) else array).ravel().tolist()]}
    places = _places(seed, array.size)
    held = (array.at(places) if isinstance(array, StoredRows)
            else array[np.unravel_index(places, array.shape)])
    out['sampled'] = [_written(each) for each in held.tolist()]
    kind = array.dtype.kind
    finite, low, high = 0, math.inf, -math.inf
    sums: list[Any] = []
    sizes: list[float] = []
    for piece in _pieces(array):
        good = _finite(piece)
        finite += good.size
        if not good.size:
            continue
        wide = good if kind == 'c' else good.astype(float)
        size = np.abs(wide)
        # a complex array has no order, so its magnitudes give the smallest and the largest
        of = size if kind == 'c' else wide
        low, high = min(low, float(of.min())), max(high, float(of.max()))
        with np.errstate(over='ignore', invalid='ignore'):
            sums.append(wide.sum().item())
            sizes.append(float(size.sum()))
    out['not_finite'] = int(array.size - finite)
    if finite:
        out.update(min=low, max=high, sum=_written(_bounded_sum(sum(sums))),
                   sum_abs=_bounded(float(sum(sizes))))
    if kind in 'biu':                       # the same or not: no tolerance to hold them to
        out['values_sha256'] = _digest_of(_pieces(array))
        return out
    if out['not_finite']:
        out['not_finite_sha256'] = _digest_of(_which_not_finite(piece)
                                              for piece in _pieces(array))
    start = int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], 'big')
    out['projections'] = [
        {key: [_written(each) for each in found] if isinstance(found, list) else _written(found)
         for key, found in _projected(group, start).items()} for group in _groups(array)]
    return out


def _text(value: Any) -> dict[str, Any]:
    said = _texts(value)
    whole = said if isinstance(said, str) else '\0'.join(said)
    out: dict[str, Any] = {} if isinstance(said, str) else {'count': len(said)}
    if len(whole) > TEXT_LENGTH:
        return {**out, 'text_sha256': hashlib.sha256(whole.encode('utf-8')).hexdigest()}
    return {**out, 'text': said}


def _summary(value: Any, seed: str) -> dict[str, Any]:
    if _is_numbers(value):
        return _numbers(value, seed)
    dtype = getattr(value, 'dtype', None)
    if dtype is not None and dtype.kind == 'V':     # rows of named fields: held by digest
        return {'dtype': str(dtype), 'shape': list(np.shape(value)),
                'sha256': hashlib.sha256(np.asarray(value).tobytes()).hexdigest()}
    return _text(value)


def take(obj: Any, name: str = '') -> tuple[str, dict[str, Any]]:
    """An object's content hash and its fingerprint.

    Parameters
    ----------
    obj : object
        Any object a project holds.
    name : str, optional
        Its name, which fixes the places a long array is sampled at.

    Returns
    -------
    tuple of (str, dict)
        The SHA-256 `core.environment.content_hash` gives, and the
        fingerprint: `seed`, the name, which fixes the places and the
        weights too, `weights`, how those are drawn (`WEIGHTS`), and
        `fields`, by place. JSON holds it.
    """
    def read() -> tuple[str, dict[str, Any]]:
        from ..io.native import _tree_digest

        with _saved(obj) as saved:
            return _tree_digest(*saved), {
                'seed': str(name), 'weights': WEIGHTS,
                'fields': {place: _summary(value, f'{name}|{place}')
                           for place, value in _leaves(saved)}}

    from .environment import HASHES

    digest = held_digest(obj)
    sha256, fingerprint = _TAKEN.under(digest, read, str(name))
    # whoever asks for its content hash next need not have it saved again
    HASHES.under(digest, lambda: sha256)
    return sha256, fingerprint


def _relative(one: np.ndarray, two: np.ndarray, peak: float, dtype: str) -> np.ndarray:
    """The relative difference value by value. Two that are not finite are
    the same when they are the same thing, and infinitely apart otherwise."""
    kind = np.dtype(dtype).kind
    if kind in 'biu':
        return np.where(one == two, 0.0, math.inf)
    same = (one == two) | (np.isnan(one) & np.isnan(two))
    finite = np.isfinite(one) & np.isfinite(two)
    apart = np.abs(np.where(finite, one, 0) - np.where(finite, two, 0))
    size = np.maximum(np.abs(np.where(finite, one, 0)), np.abs(np.where(finite, two, 0)))
    rounding = ROUNDINGS * float(np.finfo(dtype).eps) * peak
    against = np.where(apart <= rounding, max(peak, 0.0), size)
    out = np.divide(apart, against, out=np.zeros(apart.shape), where=against > 0)
    return np.where(same, 0.0, np.where(finite, out, math.inf))


def _tolerance(dtype: str, tolerance: float) -> float:
    """The tolerance for a dtype: never finer than its own last bits, unless
    it is zero, which asks for the same values."""
    if tolerance == 0 or np.dtype(dtype).kind not in 'fc':
        return tolerance
    return max(tolerance, 4.0 * float(np.finfo(dtype).eps))


def _apart(place: str, recorded: Mapping[str, Any], found: Mapping[str, Any],
           ) -> tuple[float, str]:
    """(relative difference, what differs) of two summaries of one place."""
    keys = {'shape', 'dtype', 'count', 'text', 'text_sha256', 'sha256'}
    for key in ('dtype', 'shape', 'count'):
        if recorded.get(key) != found.get(key):
            return math.inf, f'{place}: its {key} was {recorded.get(key)} and is {found.get(key)}'
    if 'dtype' not in recorded or 'sha256' in recorded:
        same = all(recorded.get(key) == found.get(key) for key in keys)
        said = (f': was {recorded["text"]!r} and is {found["text"]!r}'
                if 'text' in recorded and 'text' in found else ' is not the text recorded'
                if 'dtype' not in recorded else ' does not hold the rows recorded')
        return (0.0, '') if same else (math.inf, place + said)
    dtype = recorded['dtype']
    kind = np.dtype(dtype).kind
    whole = 'values' in recorded
    key = 'values' if whole else 'sampled'
    one, two = _read(recorded[key], kind), _read(found[key], kind)
    if not whole and recorded['not_finite'] != found['not_finite']:
        return math.inf, (f'{place}: {recorded["not_finite"]} of its values were not finite '
                          f'and {found["not_finite"]} are not')
    if whole:
        held = np.concatenate([one, two]).astype(complex if kind == 'c' else float)
        held = np.abs(held[np.isfinite(held)])
        peak = float(held.max()) if held.size else 0.0
    else:
        peak = max((abs(each[end]) for each in (recorded, found) for end in ('min', 'max')
                    if end in each), default=0.0)
    readings = []
    if recorded.get('values_sha256', '') != found.get('values_sha256', '') \
            and 'values_sha256' in recorded:
        return math.inf, f'{place}: its values are not those recorded'
    if recorded.get('not_finite_sha256') and \
            recorded['not_finite_sha256'] != found.get('not_finite_sha256'):
        return math.inf, f'{place}: its values that are not finite are others or elsewhere'
    readings += _projections_apart(recorded, found, ('values', 'sizes'), 'rss')
    if one.size:
        by_value = _relative(one, two, peak, dtype)
        worst = int(np.argmax(by_value))
        readings.append((float(by_value[worst]), f'a value was {one[worst]} and is {two[worst]}'))
    if not whole and 'sum' in recorded:
        for end, word in (('min', 'smallest'), ('max', 'largest')):
            by = _relative(np.array([recorded[end]]), np.array([found[end]]), peak,
                           dtype)
            readings.append((float(by[0]),
                             f'its {word} value was {recorded[end]} and is {found[end]}'))
        number = 'c' if kind == 'c' else 'f'
        (was,), (now,) = _read([recorded['sum']], number), _read([found['sum']], number)
        # a sum can cancel to nothing, so it is read against the sum of the magnitudes, which
        # is read against itself
        size = max(recorded['sum_abs'], found['sum_abs'])
        for first, second in ((was, now), (recorded['sum_abs'], found['sum_abs'])):
            readings.append((float(abs(first - second) / size) if size else 0.0,
                             f'its sum was {first} and is {second}'))
    if not readings:
        return 0.0, ''
    worst_of = max(readings, key=lambda reading: reading[0])
    return worst_of[0], f'{place}: {worst_of[1]}'


def _projections_apart(recorded: Mapping[str, Any], found: Mapping[str, Any],
                       keys: tuple[str, ...], against: str) -> list[tuple[float, str]]:
    """(relative difference, what differs) of two arrays' projections, the
    largest of each group: against the root sum square of the group, or the
    projection itself where that is larger, so that values all changed by one
    factor differ by that factor at most."""
    out = []
    for k, (one, two) in enumerate(zip(recorded.get('projections') or (),
                                       found.get('projections') or (), strict=False)):
        size = max(float(one[against]), float(two[against]))
        for key in keys:
            was, now = (_read(each[key], 'c' if isinstance(each[key][0], list) else 'f')
                        for each in (one, two))
            with np.errstate(invalid='ignore', over='ignore'):
                scale = np.maximum(size, np.maximum(np.abs(was), np.abs(now)))
                apart = np.divide(np.abs(was - now), scale, out=np.zeros(len(was)),
                                  where=scale > 0)
            worst = float(np.where(np.isfinite(apart), apart, math.inf).max())
            out.append((worst, 'a sum over all its values, each by its place, differs'
                        + (f', in part {k + 1} of {len(recorded["projections"])}'
                           if len(recorded['projections']) > 1 else '')))
    return out


def _unconfirmed(place: str, recorded: Mapping[str, Any], found: Mapping[str, Any],
                 limit: float) -> str:
    """Why a place whose summaries agree is not shown to be the same; '' when
    it is: it is held whole or by digest, or its projections agree."""
    if 'sampled' not in recorded or 'values_sha256' in recorded:
        return ''
    if not recorded.get('projections') \
            or recorded['not_finite'] and 'not_finite_sha256' not in recorded:
        return (f'{place}: the sample of its values that was recorded agrees, which does not '
                'show that the rest do')
    apart = max((each[0] for each in _projections_apart(recorded, found, ('logs',), 'log_rss')),
                default=0.0)
    if apart > limit:
        return (f'{place}: its large values agree, and some of its small ones may not: a sum over '
                f'all of them on a logarithmic scale differs by {apart:.3g}, relative')
    return ''


def _all_values(place: str, recorded: Any, found: Any) -> tuple[float, str]:
    """(relative difference, what differs) of one place in two objects, every
    value read."""
    one, two = _array(recorded), _array(found)
    if one.shape != two.shape or one.dtype.name != two.dtype.name or not one.size:
        return _apart(place, _summary(recorded, place), _summary(found, place))
    peak = max(_peak(one), _peak(two)) if one.dtype.kind in 'fc' else 0.0
    largest, worst, start = -1.0, 0, 0
    for was, now in zip(_pieces(one), _pieces(two), strict=True):
        by_value = _relative(was, now, peak, one.dtype.name)
        at = int(np.argmax(by_value))
        if by_value[at] > largest:
            largest, worst = float(by_value[at]), start + at
        start += was.size
    index = np.unravel_index(worst, one.shape)
    where = f' at {[int(k) for k in index]}' if index else ''
    was, now = (each.at(np.array([worst]))[0] if isinstance(each, StoredRows) else each[index]
                for each in (one, two))
    return largest, f'{place}{where}: it was {was} and is {now}'


def check_tolerance(tolerance: float) -> float:
    """`tolerance` as a finite number of at least 0; ValueError otherwise."""
    value = float(tolerance)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'a tolerance is a finite number of at least 0, not {tolerance!r}')
    return value


def compare(recorded: Mapping[str, Any] | None, obj: Any, tolerance: float = TOLERANCE,
            held: Any = None) -> dict[str, Any]:
    """Whether an object is the one recorded, within a tolerance.

    Parameters
    ----------
    recorded : mapping or None
        The fingerprint `take` gave of the object recorded; None when there
        is none.
    obj : object
        The object found.
    tolerance : float, default 1e-9
        The largest relative difference that is still the same. A number is
        read against the larger of the two, and one that is only the
        rounding of its array's largest value against that (`ROUNDINGS`).
        An array in single precision is held to four of its own last bits
        when that is coarser. Whole numbers and texts are the same or they
        are not. The default is this project's own.
    held : object, optional
        The very object recorded, when it is still there: every value is
        then compared, and `recorded` is not read.

    Returns
    -------
    dict
        `verdict` (`IDENTICAL` when no value differs, `WITHIN`,
        `UNCONFIRMED` when nothing is found to differ and the record does
        not hold enough to say it is the same, `DIFFERS`), `difference` (the largest relative difference; None
        when something has no number to differ by, or there was nothing to
        compare by), `tolerance` (the one that difference was held to),
        `where` (what differs, a line each, or where the largest difference
        within the tolerance is, or why it is not confirmed), `added` (places the object has now and the
        record does not, which a later release saves; not a difference) and
        `by`: 'values' when every value was compared, 'summary' for what
        every value goes into (projections), 'sample' when that is not in
        the record, or 'nothing'.
    """
    tolerance = check_tolerance(tolerance)
    if held is None and not recorded:
        return {'verdict': DIFFERS, 'difference': None, 'tolerance': tolerance, 'added': [],
                'where': ['the hashes differ, and the record holds nothing else to compare by'],
                'by': 'nothing'}
    if held is not None:
        with _saved(held) as saved:
            was = dict(_leaves(saved))
    else:
        assert recorded is not None
        was = dict(recorded['fields'])
        if recorded.get('weights') != WEIGHTS:      # drawn in a way this release does not know
            was = {place: {key: each for key, each in value.items() if key != 'projections'}
                   for place, value in was.items()}
    over: list[str] = []
    readings: list[tuple[float, str, float]] = []
    doubts: list[str] = []
    with _saved(obj) as saved:
        now = dict(_leaves(saved))
    for place, value in was.items():
        if place not in now:
            over.append(f'{place} is not there now')
            continue
        if held is None:
            assert recorded is not None
            found = _summary(now[place], f'{recorded["seed"]}|{place}')
            apart, said = _apart(place, value, found)
            dtype = value.get('dtype', '') if 'sha256' not in value else ''
        elif _is_numbers(value) and _is_numbers(now[place]):
            apart, said = _all_values(place, value, now[place])
            dtype = np.asarray(value).dtype.name
        else:
            apart, said = _apart(place, _summary(value, place), _summary(now[place], place))
            dtype = ''
        limit = _tolerance(dtype, tolerance) if dtype else tolerance
        readings.append((apart, said, limit))
        if apart > limit:
            over.append(said)
        elif held is None and (doubt := _unconfirmed(place, value, found, limit)):
            doubts.append(doubt)
    worst = max(readings, key=lambda reading: reading[0], default=(0.0, '', tolerance))
    if over:
        numbers = [reading for reading in readings if reading[0] > reading[2]]
        largest = max((each[0] for each in numbers), default=math.inf)
        # a place that is gone, or a text that changed, has no size
        return {'verdict': DIFFERS, 'difference': largest if math.isfinite(largest) else None,
                'tolerance': worst[2], 'where': over,
                'added': [place for place in now if place not in was],
                'by': 'summary' if held is None else 'values'}
    if doubts:
        return {'verdict': UNCONFIRMED, 'difference': worst[0], 'tolerance': worst[2],
                'where': doubts, 'added': [place for place in now if place not in was],
                'by': 'sample' if any('projections' not in value for value in was.values()
                                      if 'sampled' in value and 'values_sha256' not in value)
                else 'summary'}
    return {'verdict': WITHIN if worst[0] > 0 or held is None else IDENTICAL,
            'difference': worst[0], 'tolerance': worst[2],
            'where': [worst[1]] if worst[0] > 0 else [],
            'added': [place for place in now if place not in was],
            'by': 'summary' if held is None else 'values'}
