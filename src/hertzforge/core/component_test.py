"""A component's test predicted on its fixture, beside the field at its own response points.

The FRFs are of the component on its test fixture, measured or a model's, and are the same object a lab
preview takes. Their drives are either the motions of the base, an acceleration per acceleration along
each axis a test shakes, or the shakers of a lab setup. A specification of the base's motion goes
through the first as it is, conj(H) S H^T; one of control channels goes through the second by the lab
preview, which works out the drives first (`core.field_to_lab.preview_lab_tests`).

The field at a point is a level mapped there: a ceiling or watched level of Response Limits, or a mapped
record. Each test's level is held against it a band at a time, by the power in the band. Where a
component is tested along one axis after another, the tests are read two ways: the largest of them, which
is what the response reaches, and the level that over the time in service would do the damage of all of
them, by the package's own damage arithmetic (`core.mission.damage_index`). Neither alone says it: the
largest leaves out that every mode is excited in every test, and the damage that service may be long.

`APART_DB` is this project's own. It decides when a difference is said, and nothing else."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .component_map import octaves
from .map_check import runs, spans_said
from .ranges import hertz
from .specify_findings import SpecifyFinding, first_few
from .wording import Needs, count_of

#: the operation that holds a comparison in a derivation
COMPARES = 'project.compare_component_test'
#: how far a test is over or under the field at a point before it is said. This project's own
APART_DB = 3.0
#: a base motion by its channel: the axis, and a node before it where there is one
_MOTION = re.compile(r'\d*(R?[XYZ])([+-])')
_MOVES = ('acceleration', 'angular_acceleration')


# ---- the test, predicted ------------------------------------------------------------------------


@dataclass(frozen=True)
class Predicted:
    """One test of a component as its FRFs predict it: `levels`, the autospectrum of each of `points`
    in SI on the lines `frequency`, for `seconds`; `how` in words, and `notes` on it. `asked` is the
    highest frequency the test has a level at, in Hz, which the FRFs may not reach."""

    name: str
    frequency: np.ndarray
    points: tuple[str, ...]
    levels: np.ndarray
    seconds: float
    how: str
    notes: tuple[str, ...] = ()
    asked: float = 0.0


def drives_of(frf: Any) -> tuple[list[str], np.ndarray, list[tuple[str, str]], bool]:
    """(response points, FRFs lines x points x drives in SI, the drives, whether they are the motions of
    a base) of the FRFs of a component on its fixture. Only the accelerations are read."""
    rows, into, matrix, filled = _matrix_of(frf)
    pick = [k for k, (_dof, quantity) in enumerate(rows) if quantity == 'acceleration']
    if not pick:
        raise ValueError('the FRFs have no acceleration response')
    if not filled[pick].all():
        raise ValueError('the FRFs do not hold every response from every drive')
    base = all(quantity in _MOVES for _dof, quantity in into)
    return [rows[k][0] for k in pick], matrix[:, pick], into, base


def _matrix_of(frf: Any) -> Any:
    """The FRFs as a matrix. The motions of a base are of two quantities, a translation's and a
    rotation's, which are one kind of drive here and which the drives of a shaker are not."""
    from .data import channel_quantities
    from .drive_prediction import _plant
    from .matrix_checks import frf_matrix

    kinds = {channel_quantities(str(frf.known_dim(k)))[1] for k in range(frf.num_records)}
    return (frf_matrix if kinds <= set(_MOVES) else _plant)(frf)


def column_of(channel: str, drives: Sequence[tuple[str, str]]) -> tuple[int, float] | None:
    """Which motion of the base a control channel is, and its sign: the drive of that name, or the only
    one along the same axis."""
    named = [k for k, (dof, _quantity) in enumerate(drives) if dof == channel]
    if named:
        return named[0], 1.0
    mine = _MOTION.fullmatch(channel)
    along = [(k, other) for k, (dof, _quantity) in enumerate(drives)
             if mine and (other := _MOTION.fullmatch(dof)) and other[1] == mine[1]]
    return (along[0][0], 1.0 if along[0][1][2] == mine[2] else -1.0) if mine and len(along) == 1 else None


def _one_motion(channels: Sequence[str], at: Sequence[tuple[int, float]], target: np.ndarray
                ) -> tuple[list[int], np.ndarray, dict[int, list[str]]]:
    """(the motions of the base that are controlled, their matrix, the controls of each that has several).
    Several controls on one motion are one base moving, at the average of their levels: added as if each
    were a motion of its own, two of them would double it. A cross term between two motions is the average
    of those between their controls, which no less than the levels are a motion that can exist."""
    motions = list(dict.fromkeys(k for k, _sign in at))
    each = np.array([[sign * (k == motion) for k, sign in at] for motion in motions])
    each /= np.abs(each).sum(axis=1, keepdims=True)
    out = each @ target @ each.T
    own = np.arange(len(motions))
    out[:, own, own] = np.einsum('mc,kcc->km', np.abs(each), target)
    named = {motion: [channel for channel, (k, _sign) in zip(channels, at, strict=True) if k == motion]
             for motion in motions}
    return motions, out, {motion: names for motion, names in named.items() if len(names) > 1}


def predict(frf: Any, frf_name: str, spec: Any, name: str, seconds: float,
            method: str = 'pseudo_inverse') -> Predicted:
    """The response at every point of the FRFs to the test a specification asks for."""
    from .field_to_lab import preview_lab_tests
    from .signals import _matrix

    points, held, drives, base = drives_of(frf)
    channels = list(dict.fromkeys(str(each) for each in spec.response_dof))
    f = np.asarray(frf.abscissa, dtype=float)
    target = _matrix(spec, channels, f, correlated=True)
    here = (f > 0) & (np.real(np.einsum('kii->ki', target)) > 0).all(axis=1) & np.isfinite(held).all(
        axis=(1, 2))
    if here.sum() < 2:
        raise ValueError(f'{frf_name} has fewer than two lines where {name} has a level and the FRFs a '
                         'number')
    f, target, held = f[here], target[here], held[here]
    pairs = {tuple(sorted(map(str, spec.record_pair(k)))) for k in range(spec.num_records)}
    many = len(channels)
    notes = [] if len(pairs) >= many * (many + 1) // 2 else [
        f'{name} has no cross term between some of its channels, which are taken as independent there']
    if base:
        at = [column_of(channel, drives) for channel in channels]
        lost = [channel for channel, each in zip(channels, at, strict=True) if each is None]
        if lost:
            raise Needs(f'{frf_name} has no drive for {first_few(lost, "channels")} of {name}: its drives '
                        f'are the base along {first_few([dof for dof, _q in drives])}. Give FRFs from the '
                        'motions this specification controls', 'frfs')
        motions, target, shared = _one_motion(channels, [each for each in at if each], target)
        h = held[:, :, motions]
        levels = np.real(np.einsum('kra,kab,krb->kr', h.conj(), target, h))
        notes += [f'{first_few(names, "channels")} of {name} are controls on one motion of the base, along '
                  f'{drives[k][0]}: it is moved once, at the average of their levels'
                  for k, names in shared.items()]
        how = 'the base moved as the specification says, through the FRFs'
    else:
        lost = [channel for channel in channels if channel not in points]
        if lost:
            raise Needs(f'{frf_name} has no response at the control {first_few(lost, "channels")} of '
                        f'{name}, so its drives cannot be worked out. Give FRFs that hold the controls, or '
                        'FRFs from the motion of the base', 'frfs')
        (seen,) = preview_lab_tests(f, held, target, [points.index(each) for each in channels], (method,),
                                    gauges=points, drives=[dof for dof, _q in drives])
        levels, how = np.real(np.einsum('kii->ki', seen.response)), 'the drives worked out as a lab preview does'
        notes += [each for each in seen.notes if 'open loop' not in each]
    own = np.asarray(spec.abscissa, dtype=float)
    held_at = own[(np.real(np.einsum('kii->ki', _matrix(spec, channels, own, correlated=False))) > 0).all(axis=1)]
    return Predicted(name, f, tuple(points), np.maximum(levels, 0.0), float(seconds), how, tuple(notes),
                     float(held_at.max(initial=0.0)))


def resonances(frf: Any, channel: str) -> list[float]:
    """The resonances of the component on its fixture along one motion of the base, in Hz; none for
    FRFs from shakers, whose peaks are the setup's as well."""
    from .component_reference import peaks

    _points, held, drives, base = drives_of(frf)
    at = column_of(channel, drives) if base else None
    return [] if at is None else peaks(np.asarray(frf.abscissa, dtype=float),
                                       np.nan_to_num(np.abs(held[:, :, at[0]])).T)


# ---- beside the field ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Beside:
    """One band of one point: what each test gives over the field there, `each` in dB by its name, the
    `largest` of them and which, the `damage` of all of them as dB of level over the time in service,
    and the line it is furthest `over` the field at, in Hz, and by how much."""

    point: str
    low: float
    high: float
    each: Mapping[str, float]
    largest: float
    which: str
    damage: float
    peak_db: float
    peak_hz: float

    @property
    def over(self) -> float:
        """The most the tests are over the field here, in dB: by the largest test or by the damage."""
        return max(self.largest, self.damage)

    @property
    def under(self) -> float:
        """The least the tests are over the field here, in dB, negative where they fall short of it."""
        return min(self.largest, self.damage)


def equal_level(tests: Sequence[tuple[np.ndarray, float]], frequency: np.ndarray, seconds: float,
                exponent: float) -> np.ndarray:
    """The density that over `seconds` does the damage of every test, each a density and its time. The
    amplification a damage index is read with is the same in all of them, and cancels."""
    from .mission import damage_index, index_density

    whole = np.sum([damage_index(level, frequency, lasts, b=exponent, q=10.0) for level, lasts in tests],
                   axis=0)
    return index_density(whole, frequency, seconds, b=exponent, q=10.0)


def every_line(tests: Sequence[Predicted]) -> np.ndarray:
    """The lines any of the tests has."""
    return np.unique(np.concatenate([test.frequency for test in tests]))


def beside(tests: Sequence[Predicted], field: Any, points: Sequence[str], service: float, exponent: float
           ) -> list[Beside]:
    """Every test held against the field at each of `points`, an octave at a time, each over the lines
    it and the field have a level on. A test does no damage on a line it does not have, and is not in
    `each` of a band it has none in."""
    from .signals import _level_at

    f = every_line(tests)
    out = []
    for point in points:
        level = _level_at(field, _record(field, point), f)
        here = f[level > 0]
        if here.size < 2:
            continue
        level = level[level > 0]
        got, has = {}, {}
        for test in tests:
            has[test.name] = own = np.isin(here, test.frequency)
            got[test.name] = np.zeros(here.size)
            got[test.name][own] = test.levels[np.isin(test.frequency, here), test.points.index(point)]
        summed = equal_level([(got[test.name], test.seconds) for test in tests], here, service, exponent)
        widths = np.gradient(here)
        most = np.max(list(got.values()), axis=0)
        ends = octaves(float(here[0]), float(here[-1]))
        for k, (low, high) in enumerate(ends):
            band = (here >= low) & ((here <= high) if k + 1 == len(ends) else (here < high))
            if not band.any():
                continue
            with np.errstate(divide='ignore'):
                each = {name: float(10.0 * np.log10((values * widths)[own].sum() / (level * widths)[own].sum()))
                        for name, values in {**got, '': summed}.items()
                        if (own := band & has.get(name, True)).any()}
                lines = 10.0 * np.log10(most[band] / level[band])
            damage = each.pop('')
            which = max(each, key=each.__getitem__)
            worst = int(np.argmax(lines))
            out.append(Beside(point, low, high, each, each[which], which, damage,
                              float(lines[worst]), float(here[band][worst])))
    return out


def above(tests: Sequence[Predicted], field: Any, points: Sequence[str]) -> list[dict[str, Any]]:
    """The field's own lines with a level above the last line any test is predicted at, which `beside`
    compares with nothing: their number `lines` and band, `low` to `high` in Hz, of the `points` that
    have the same, and what they are `past`, in words: the FRFs, where a test asks for more than they
    hold, or the test itself."""
    from .signals import _level_at

    top = max(float(test.frequency[-1]) for test in tests)
    short = any(test.asked > top * (1.0 + 1e-9) for test in tests)
    past = (f'the FRFs, which end at {hertz(top)}' if short else
            f'the top line of {"every" if len(tests) > 1 else "the"} test, {hertz(top)}')
    f = np.asarray(field.abscissa, dtype=float)
    out: dict[tuple[int, float, float], list[str]] = {}
    for point in points:
        here = f[(_level_at(field, _record(field, point), f) > 0) & (f > top * (1.0 + 1e-9))]
        if here.size:
            out.setdefault((here.size, float(here[0]), float(here[-1])), []).append(point)
    return [{'points': of, 'lines': lines, 'low': low, 'high': high, 'past': past}
            for (lines, low, high), of in out.items()]


def above_said(field: str, held: Mapping[str, Any]) -> str:
    """What `above` found of a field, or of a field at some points, in words."""
    many = held['lines'] > 1
    return (f'{field} has {count_of(held["lines"], "line")} above {held["past"]}, '
            f'{hertz(held["low"], held["high"] if many else None)}, and no test is compared with '
            f'{"them" if many else "it"}')


def _record(field: Any, point: str) -> int:
    from .data import autospectrum

    return next(k for k in range(field.num_records)
                if str(field.response_dof[k]) == point and autospectrum(field, k))


def levels_of(field: Any) -> list[str]:
    """The points an object holds an acceleration level at."""
    from .data import autospectrum

    return list(dict.fromkeys(str(field.response_dof[k]) for k in range(field.num_records)
                              if autospectrum(field, k)
                              and field.known_dim(k) == 'acceleration**2/frequency'))


def findings(rows: Sequence[Beside], tests: Sequence[Predicted], record: str, field: str, frfs: str,
             of: str, service: float, exponent: float, past: Sequence[Mapping[str, Any]] = ()
             ) -> list[SpecifyFinding]:
    """A look for each point where the tests are over or under the field by more than `APART_DB`. `of`
    says what the FRFs are, and `past` the lines of the field no test is compared with (`above`)."""
    names = [test.name for test in tests]
    many = (f'the {count_of(len(names), "test")}, one after another,' if len(names) > 1 else 'the test')
    out = []
    for point in dict.fromkeys(each.point for each in rows):
        mine = [each for each in rows if each.point == point]
        high = [each for each in mine if each.over > APART_DB]
        low = [each for each in mine if each.under < -APART_DB]
        if not (high or low):
            continue
        said, sizes = [], []
        for which, bands in (('over', high), ('under', low)):
            if not bands:
                continue
            worst = max(bands, key=lambda each, way=which: abs(getattr(each, way)))
            sizes.append(size := getattr(worst, which))
            by = ('by the largest of them' if len(names) > 1 else 'by its level') if size == worst.largest \
                else f'by {"their" if len(names) > 1 else "its"} damage, as a level'
            where = spans_said([{'low': each.low, 'high': each.high} for each in bands])
            said.append(f'{which} the level of {field} by up to {abs(size):.1f} dB in {where} ({by})')
        furthest = max(sizes, key=abs)
        words = f'At {point} {many} would be {" and ".join(said)}, as predicted from {of}'
        out.append(SpecifyFinding.of(
            'component_test_apart', record_name=record, channel_name=point,
            bands=tuple(runs([{'low': each.low, 'high': each.high} for each in mine
                              if each in high or each in low])),
            measured=furthest, unit='dB', measure='over the field level', limit=APART_DB,
            facts={'tests': names, 'field': field, 'frfs': frfs, 'service_seconds': service,
                   'test_seconds': [test.seconds for test in tests], 'exponent': exponent},
            effect='A test over the field can fail a component that would have lasted, and one under it can '
                   'pass one that would not.',
            details={'sheet': ' '.join(f'{each}.' for each in (
                words, *(above_said(field, each) for each in past if point in each['points'])))}))
    return out


# ---- what a derivation has been compared by -----------------------------------------------------


def compared(objects: Mapping[str, Any], record: Any) -> bool:
    """Whether the response to a test this derivation made was predicted beside the field, of the test as
    it is now, in any derivation of the project."""
    return next(iter(_comparisons(objects, record)), None) is not None


def comparisons(objects: Mapping[str, Any], record: Any) -> list[dict[str, Any]]:
    """What each such comparison found, the last of the same tests with the same field: its `tests` and
    `field`, what its FRFs are `from`, the `points` compared, and the least and the most of the largest
    test and of their damage as a level over the field, `largest_db` and `damage_db`, in any band, and
    the lines of the field `above` them all."""
    last = {(tuple(held['tests']), held['field']): held for step in _comparisons(objects, record)
            for entry in step.get('quality', ()) if (held := entry.get('component_test')) and held['bands']}

    def ends(held: Mapping[str, Any], key: str) -> list[float]:
        every = [each[key] for each in held['bands']]
        return [min(every), max(every)]

    return [{'tests': list(held['tests']), 'field': held['field'], 'from': held['from'],
             'points': list(dict.fromkeys(each['point'] for each in held['bands'])),
             'largest_db': ends(held, 'largest_db'), 'damage_db': ends(held, 'damage_db'),
             'above': list(held.get('above', ()))}
            for held in last.values()]


def _comparisons(objects: Mapping[str, Any], record: Any) -> Iterator[Mapping[str, Any]]:
    from .derivation import DerivationRecord
    from .environment import content_hash

    made = {record.aliases.get(entry['name'], entry['name'])
            for step in record.steps for entry in step['produced']}
    for held in objects.values():
        if not isinstance(held, DerivationRecord):
            continue
        for step in held.steps:
            if step['operation'] == COMPARES and any(
                    name in made and name in objects and content_hash(objects[name]) == entry['sha256']
                    for entry in step['reads'] if entry['param'] in ('specification', 'more')
                    for name in [held.aliases.get(entry['name'], entry['name'])]):
                yield step


__all__ = ['APART_DB', 'COMPARES', 'Beside', 'Predicted', 'above', 'above_said', 'beside', 'column_of',
           'compared', 'comparisons', 'drives_of', 'equal_level', 'every_line', 'findings', 'levels_of', 'predict',
           'resonances']
