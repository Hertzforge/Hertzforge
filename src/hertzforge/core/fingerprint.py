"""A compact numeric account of an object, and whether another object is the
same as it within a tolerance.

A content hash says whether two objects are the same to the last bit, which
two platforms, or two releases that save an object differently, seldom are.
`take` gives the hash with a fingerprint: for every value saving the object
would write, by its place in the file, an array's shape, dtype, smallest,
largest and summed values and its values at a fixed set of places, and a
scalar or a text as it is. `compare` reads one against an object, or
against the object it was taken from when that is still held, and says that
they are identical, the same within a tolerance, or where they differ.

A fingerprint is a sample. A change in a long array that misses every place
sampled, moves neither the smallest nor the largest value, and is within
the tolerance of the sum of magnitudes is not seen; a comparison says
whether it read every value (`by`).
"""

from __future__ import annotations

import contextlib
import hashlib
import math
from collections.abc import Iterator, Mapping
from typing import Any

import numpy as np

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

#: the verdicts of `compare`
IDENTICAL, WITHIN, DIFFERS = 'identical', 'within_tolerance', 'differs'


@contextlib.contextmanager
def _saved(obj: Any) -> Iterator[Any]:
    """`obj` as saving writes it, in memory."""
    import h5py

    from ..io import native

    with h5py.File(f'fingerprint-{id(obj)}', 'w', driver='core', backing_store=False) as f:
        native.save_into(obj, f)
        yield f


def _leaves(f: Any) -> Iterator[tuple[str, Any]]:
    """(place, value) of everything in the file, but the file's own version
    stamp, which says who wrote it and not what the object holds."""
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
            yield name, item[()]


def _texts(value: Any) -> str | list[str]:
    """A text, or an array of them, as `str`."""
    if isinstance(value, np.ndarray):
        return [_texts(each) for each in value.ravel().tolist()]        # type: ignore[misc]
    return value.decode('utf-8', 'replace') if isinstance(value, bytes) else str(value)


def _is_numbers(value: Any) -> bool:
    return np.asarray(value).dtype.kind in 'biufc'


def _places(seed: str, count: int) -> np.ndarray:
    """Which values of an array of `count` are held: the first, the last and
    a pseudo-random set `seed` fixes. From SHA-256 and not from a random
    generator, whose stream a later numpy may change."""
    drawn = {int.from_bytes(hashlib.sha256(f'{seed}|{k}'.encode()).digest()[:8], 'big') % count
             for k in range(SAMPLES - 2)}
    return np.array(sorted({0, count - 1, *drawn}))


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


def _numbers(value: Any, seed: str) -> dict[str, Any]:
    array = np.asarray(value)
    flat = array.ravel()
    out: dict[str, Any] = {'shape': list(array.shape), 'dtype': array.dtype.name}
    if flat.size <= SAMPLES:
        return {**out, 'values': [_written(each) for each in flat.tolist()]}
    held = flat[_places(seed, flat.size)]
    out['sampled'] = [_written(each) for each in held.tolist()]
    finite = flat[np.isfinite(flat)]
    out['not_finite'] = int(flat.size - finite.size)
    if finite.size:
        wide = finite.astype(complex if array.dtype.kind == 'c' else float)
        size = np.abs(wide)
        # a complex array has no order, so its magnitudes give the smallest and the largest
        of = size if array.dtype.kind == 'c' else wide
        out.update(min=float(of.min()), max=float(of.max()), sum=_written(wide.sum().item()),
                   sum_abs=float(size.sum()))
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
        fingerprint: `seed`, the name, and `fields`, by place. JSON holds
        it.
    """
    from ..io.native import _tree_digest

    with _saved(obj) as f:
        return _tree_digest(f), {
            'seed': str(name),
            'fields': {place: _summary(value, f'{name}|{place}') for place, value in _leaves(f)}}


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


def _all_values(place: str, recorded: Any, found: Any) -> tuple[float, str]:
    """(relative difference, what differs) of one place in two objects, every
    value read."""
    one, two = np.asarray(recorded), np.asarray(found)
    if one.shape != two.shape or one.dtype.name != two.dtype.name or not one.size:
        return _apart(place, _summary(recorded, place), _summary(found, place))
    kind = one.dtype.kind
    finite = [np.abs(each[np.isfinite(each)].astype(complex if kind == 'c' else float))
              for each in (one, two)]
    peak = max((float(each.max()) for each in finite if each.size), default=0.0)
    by_value = _relative(one, two, peak, one.dtype.name)
    at = np.unravel_index(int(np.argmax(by_value)), by_value.shape)
    where = f' at {[int(k) for k in at]}' if at else ''
    return float(by_value[at]), f'{place}{where}: it was {one[at]} and is {two[at]}'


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
        `DIFFERS`), `difference` (the largest relative difference; None
        when something has no number to differ by, or there was nothing to
        compare by), `tolerance` (the one that difference was held to),
        `where` (what differs, a line each, or where the largest difference
        within the tolerance is), `added` (places the object has now and the
        record does not, which a later release saves; not a difference) and
        `by` ('values', 'summary' or 'nothing').
    """
    tolerance = check_tolerance(tolerance)
    if held is None and not recorded:
        return {'verdict': DIFFERS, 'difference': None, 'tolerance': tolerance, 'added': [],
                'where': ['the hashes differ, and the record holds nothing else to compare by'],
                'by': 'nothing'}
    if held is not None:
        with _saved(held) as f:
            was = dict(_leaves(f))
    else:
        assert recorded is not None
        was = dict(recorded['fields'])
    over: list[str] = []
    readings: list[tuple[float, str, float]] = []
    with _saved(obj) as f:
        now = dict(_leaves(f))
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
    worst = max(readings, key=lambda reading: reading[0], default=(0.0, '', tolerance))
    if over:
        numbers = [reading for reading in readings if reading[0] > reading[2]]
        largest = max((each[0] for each in numbers), default=math.inf)
        # a place that is gone, or a text that changed, has no size
        return {'verdict': DIFFERS, 'difference': largest if math.isfinite(largest) else None,
                'tolerance': worst[2], 'where': over,
                'added': [place for place in now if place not in was],
                'by': 'summary' if held is None else 'values'}
    return {'verdict': WITHIN if worst[0] > 0 or held is None else IDENTICAL,
            'difference': worst[0], 'tolerance': worst[2],
            'where': [worst[1]] if worst[0] > 0 else [],
            'added': [place for place in now if place not in was],
            'by': 'summary' if held is None else 'values'}
