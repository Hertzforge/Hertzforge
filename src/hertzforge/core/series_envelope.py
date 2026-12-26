"""The highest reference any revision of a test series may have, and what the
measuring of an article needs to know of the series.

**The envelope** (`build`) is optional in a series. At each control it is the
highest level over the issued revisions the tests run, raised by the most the
series' policy lets a level rise in each band (`TailoringPolicy.raised_db`):
no other class raises a level. At a limit gauge it is the highest limit a
revision carries for a test module to enforce, which no class raises. It is
on the series' own frequencies, every point any of them is written at, with
the hash of each revision and of the policy it was built from. Between two of
them it is read along a power law, which is never under the highest of curves
that are power laws there.

It holds spectral densities. A test of another kind of specification is listed
as left out, with why."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .compliance import log_interpolate, record_at
from .data import Psd, autospectrum
from .derivation import DerivationRecord
from .ranges import hertz
from .tailoring_classes import carried, controls_of
from .tailoring_policy import ROUNDING, TailoringPolicy
from .wording import count_of, kind_said

#: how far to either side of a step a point is put, as a ratio
_BESIDE = 1e-6


def _record_of(test: Mapping[str, Any], objects: Mapping[str, Any]) -> DerivationRecord | None:
    held = objects.get(test['derivation']['name'])
    return held if isinstance(held, DerivationRecord) else None


def _why_not(held: Any) -> str:
    """Why a specification has no place in an envelope; '' for one that has."""
    if not isinstance(held, Psd):
        return ('its specification is gone' if held is None else
                f'{kind_said(held)} is not a spectral density')
    if getattr(held, 'narrowbands', ()):
        return 'it has narrowbands laid over it'
    return ''


def _points(spec: Psd) -> np.ndarray:
    """Every frequency a specification turns or steps at."""
    f = np.asarray(spec.abscissa, dtype=float)
    if getattr(spec, 'interpolation', 'bin') != 'log_log':
        left, right = spec.bin_bounds()
        f = np.concatenate([f, *(edge * (1 + side) for edge in (left, right)
                                 for side in (-_BESIDE, _BESIDE))])
    return np.unique(f[f > 0.0])


def _level(spec: Psd, dof: str, lines: np.ndarray) -> np.ndarray:
    """A specification's level at a control, not a number where it has none."""
    row = next(k for k in range(spec.num_records)
               if autospectrum(spec, k) and str(spec.response_dof[k]) == dof)
    with np.errstate(divide='ignore', invalid='ignore'):
        out = np.real(record_at(spec, row, lines))
    return np.where(np.isfinite(out) & (out > 0.0), out, np.nan)


def _limit(channel: Mapping[str, Any], lines: np.ndarray) -> np.ndarray:
    """A limit a revision carries, in its unit, not a number off its band."""
    held = np.array(channel['limit'], dtype=float)
    out = np.interp(lines, held[:, 0], held[:, 1])
    return np.where((lines >= held[0, 0]) & (lines <= held[-1, 0]), out, np.nan)


def _highest(before: np.ndarray | None, values: np.ndarray) -> np.ndarray:
    return values if before is None else np.fmax(before, values)


def references(series: Any, objects: Mapping[str, Any], policy: TailoringPolicy | None = None
               ) -> dict[str, Any]:
    """`frequency`, `gauges` (each `dof`, `role`, `unit` and `density`, null
    where none is asked for), `revisions` and `left_out` of a series: the
    highest its tests ask for, raised by what the policy allows when one is
    given."""
    specs, out = [], []
    for test in series.tests:
        held = objects.get(test['specification']['object'])
        why = _why_not(held)
        if why:
            out.append({'test': test['name'], 'why': why})
        else:
            specs.append((test, held, carried(record, 'limit_channels') or [] if (
                record := _record_of(test, objects)) is not None else []))
    if not specs:
        return {'frequency': [], 'gauges': [], 'revisions': [], 'left_out': out}
    turns = [_points(spec) for _test, spec, _limits in specs]
    turns += [np.array(channel['limit'])[:, 0] for _t, _s, channels in specs
              for channel in channels if channel['limit']]
    if policy is not None:
        for band in policy.classes['reshape']['bands']:
            for edge in (band['low'], band['high']):
                if edge > 0.0:
                    turns.append(edge * np.array([1 - _BESIDE, 1.0, 1 + _BESIDE]))
    lines = np.unique(np.concatenate(turns))
    up = np.ones(len(lines)) if policy is None else 10.0 ** (policy.raised_db(lines) / 10.0)
    asked: dict[tuple[str, str, str], np.ndarray] = {}
    controls = {dof for test, *_ in specs for dof in test['controls']}
    for test, spec, channels in specs:
        for dof in controls_of(spec):
            row = [str(d) for d in spec.response_dof].index(dof)
            key = (dof, 'control' if dof in controls else 'monitor', _unit(spec, row))
            asked[key] = _highest(asked.get(key), _level(spec, dof, lines) * up)
        for channel in channels:
            if channel['limit']:
                key = (channel['dof'], 'limit', channel['unit'])
                asked[key] = _highest(asked.get(key), _limit(channel, lines))
    return {'frequency': lines.tolist(), 'left_out': out,
            'gauges': [{'dof': dof, 'role': role, 'unit': unit,
                        'density': [None if np.isnan(v) else float(v) for v in values]}
                       for (dof, role, unit), values in asked.items()],
            'revisions': [{'test': test['name'], 'specification': test['specification']['sha256'],
                           'derivation': test['derivation']['sha256']} for test, *_ in specs]}


def _unit(spec: Psd, row: int) -> str:
    """The SI unit a level is in, by its dimension."""
    return f'{spec.known_dim(row)}, SI'


def build(series: Any, objects: Mapping[str, Any], policy: TailoringPolicy) -> dict[str, Any]:
    """The envelope of a series under a policy, as the series keeps it.

    Raises
    ------
    ValueError
        For a series none of whose tests has a spectral density.
    """
    held = references(series, objects, policy)
    if not held['gauges']:
        raise ValueError('no test of the series has a spectral density, so there is no envelope '
                         'of one')
    return {'policy': policy.sha256, **held}


def outside(envelope: Mapping[str, Any], spec: Any, channels: Sequence[Mapping[str, Any]] = ()
            ) -> list[str]:
    """What of a revision is over the envelope, in words; empty when all of it
    is inside. `channels` are the limit channels it carries. A control or a
    frequency the envelope does not have is outside it; a limit at a gauge it
    does not have only holds a test down, and is not."""
    why = _why_not(spec)
    if why:
        return [f'it cannot be held against the envelope: {why}']
    f = np.array(envelope['frequency'], dtype=float)
    held = {(each['dof'], each['role'] == 'limit'): each for each in envelope['gauges']}
    lines = np.union1d(f, _points(spec))
    out = []

    def judge(what: str, values: np.ndarray, gauge: Mapping[str, Any]) -> None:
        most = np.array([np.nan if v is None else v for v in gauge['density']], dtype=float)
        there = np.isfinite(values)
        with np.errstate(divide='ignore', invalid='ignore'):
            top = log_interpolate(lines, f, most)
            over = there & ~(values <= top * (1.0 + 10 * ROUNDING))
        if over.any():
            far = np.where(over & np.isfinite(top), values / top, 0.0)
            at = int(np.argmax(far)) if far.max() > 0.0 else int(np.argmax(over))
            by = (f'by {10 * np.log10(values[at] / top[at]):.2f} dB' if np.isfinite(top[at])
                  else 'where the envelope has none')
            out.append(f'{what} is over the envelope at {hertz(lines[at])} {by}')

    own = np.asarray(spec.abscissa, dtype=float)
    own = own[own > 0.0]
    for dof in controls_of(spec):
        gauge = held.get((dof, False))
        there = np.flatnonzero(np.isfinite(_level(spec, dof, own)))
        lost = np.setdiff1d(np.arange(there[0], there[-1]), there) if len(there) else []
        if not len(there):
            out.append(f'the level at {dof} is nowhere a number above zero, so nothing is held '
                       'against the envelope')
        elif len(lost):
            out.append(f'the level at {dof} is not a number above zero at {len(lost)} of its '
                       f'points, the first at {hertz(own[lost[0]])}, and is not judged there')
        if gauge is None:
            out.append(f'the envelope has no level at {dof}')
        elif len(there):
            judge(f'the level at {dof}', _level(spec, dof, lines), gauge)
    for channel in channels:
        gauge = held.get((channel['dof'], True))
        if gauge is not None and channel['limit']:
            judge(f'the limit at {channel["dof"]}', _limit(channel, lines), gauge)
    return out


# ---- what the measuring side reads ---------------------------------------------------------


def damage_method(record: DerivationRecord | None) -> dict[str, Any] | None:
    """How a derivation counted damage last: `b` on the rms, `q` and the
    `basis` it gave. None for one that counted none, and nothing is assumed
    for it."""
    for step in reversed(record.steps if record is not None else []):
        given = step['params']
        if step['operation'] in ('project.life_damage', 'project.damage_test'):
            return {'method': 'fatigue damage index', 'b': float(given['b']),
                    'q': float(given['q']), 'basis': str(given.get('basis') or '')}
        if step['operation'] == 'project.compress_test':
            b = float(given['exponent']) * (2.0 if given['convention'] == 'asd_exponent' else 1.0)
            return {'method': 'fatigue damage index', 'b': b, 'q': float(given['q']),
                    'basis': str(given.get('basis') or '')}
    return None


def needs(series: Any, objects: Mapping[str, Any]) -> dict[str, Any]:
    """What a measurement of the article needs of a series, as plain data:
    `series` (its hash), `policy` (what it says, or None), `highest` (`references`,
    nothing added), `roles` (each gauge's node and direction, and whether a
    test controls, limits or watches it), `limits` (the limit channels the
    revisions carry, and those the policy names, by test) and `exposure`
    (`damage_method` by test, None where the specification counted none)."""
    policy = series.policy_in(objects)
    highest = references(series, objects)
    roles: dict[str, str] = {}
    rank = ('monitor', 'limit', 'control')
    limits, exposure = [], []
    named = [] if policy is None else [
        band['limit_channel'] for band in policy.classes['notches']['bands']
        if band['limit_channel']]

    def role(dof: str, what: str) -> None:
        roles[dof] = max(roles.get(dof, 'monitor'), what, key=rank.index)

    for dof in named:
        role(dof, 'limit')
    for gauge in highest['gauges']:
        role(gauge['dof'], gauge['role'])
    for test in series.tests:
        record = _record_of(test, objects)
        for dof in test['controls']:
            role(dof, 'control')
        for channel in (carried(record, 'limit_channels') or []) if record is not None else []:
            role(channel['dof'], 'limit')
            limits.append({'test': test['name'], **channel})
        exposure.append({'test': test['name'], 'counted_with': damage_method(record)})
    return {'series': series.sha256, 'policy': None if policy is None else policy.as_dict(),
            'highest': highest, 'roles': [{**_placed(dof), 'role': what}
                                          for dof, what in sorted(roles.items())],
            'limits': limits, 'exposure': exposure}


def _placed(dof: str) -> dict[str, Any]:
    digits = len(dof) - len(dof.lstrip('0123456789'))
    return {'dof': dof, 'node': int(dof[:digits]) if digits else None, 'direction': dof[digits:]}


def pretest_share(model: Any, spec: Psd, levels: Sequence[Mapping[str, float]], b: float, q: float
                  ) -> tuple[list[dict[str, Any]], list[str]]:
    """What measuring the model put on the article against what the test will,
    in damage (`core.mission.damage_index`), at each control of the
    specification: `dof`, the largest `share` over the lines, the `frequency`
    it is at, `at_least`, and `levels`: for each level, and for the opening and
    the closing surveys no level holds, `what` it was, its `level` (a survey's
    is the one at whose response it ran), `seconds`, largest `share` and
    `at_least`. The lines are the model's, inside the specification's band. The
    time is as `core.article_model_reading.exposure` counts it. `at_least` is
    True where a time is a lower bound or part of the measurement has no
    response spectrum to count, which the notes say. It is reported; no
    duration is changed.

    `levels` are the test's, each `db` and `duration_s`."""
    from ..units import si_factor
    from .article_model import dof_of
    from .article_model_reading import exposure, time_words
    from .mission import damage_index

    lines, there = model.frequency, model.valid
    f = lines[there]
    places = {dof_of(model.gauges[k]): k for k in model.placed()}
    random, out, notes = set(model.random_levels), [], []
    driven = exposure(model.read())
    counted: dict[tuple[str, int], tuple[float, bool]] = {}
    without = []
    for row in driven['rows']:
        if row['level'] not in random:
            without.append(row)
            continue
        before, bound = counted.get((row['what'], row['level']), (0.0, False))
        counted[row['what'], row['level']] = (before + float(row['time_at_level_s']),
                                              bound or row['lower_bound'])
    left = [str(row['level']) for row in without if row['what'] == 'level']
    if left:
        notes.append(f'level {", ".join(left)} has no response spectrum and is not counted')
    bursts = [row for row in without if row['what'] == 'burst']
    if bursts:
        asked = ', '.join(f'{row["asked_db"]:+.1f} dB' for row in bursts)
        took = time_words(sum(row['time_at_level_s'] for row in bursts))
        notes.append(f'{count_of(len(bursts), "burst")} of the climb that no level holds (asked '
                     f'for {asked}; {took} on the article) left no response spectrum, and '
                     f'{"is" if len(bursts) == 1 else "are"} not counted')
    bounds = [str(k) for (what, k), (_s, bound) in counted.items() if bound]
    if bounds:
        notes.append(f'the time at level {", ".join(bounds)} is worked out from the averaged record '
                     'alone, a lower bound')
    at_least = bool(without or bounds)
    if at_least:
        notes.append('for these reasons the share is at least what is given, and may be more')
    for dof in controls_of(spec):
        if dof not in places:
            notes.append(f'{dof} is not a gauge of the model and is not counted')
            continue
        scale = si_factor(model.gauges[places[dof]]['units']) ** 2
        asked = _level(spec, dof, f)
        test = sum((damage_index(asked * 10.0 ** (each['db'] / 10.0), f, each['duration_s'],
                                 b=b, q=q) for each in levels), np.zeros(len(f)))
        whole, each_level = np.zeros(len(f)), []
        for (what, k), (seconds, bound) in counted.items():
            autos = model.autospectra(k)
            assert autos is not None
            put = damage_index(autos[there][:, places[dof]] * scale, f, seconds, b=b, q=q)
            share = np.where(np.isfinite(test) & np.isfinite(put), put / test, 0.0)
            whole += share
            each_level.append({'what': what, 'level': k, 'seconds': seconds,
                               'share': float(share.max()), 'at_least': bound})
        if not np.isfinite(test).any():
            notes.append(f'the model holds no line {dof} is specified at')
            continue
        at = int(np.argmax(whole))
        out.append({'dof': dof, 'share': float(whole[at]), 'frequency': float(f[at]),
                    'at_least': at_least, 'levels': each_level})
    return out, notes
