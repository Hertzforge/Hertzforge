"""What a tailoring works out beside a notch: the control set, the limit
channels a notch rests on, the cross terms a specification left open, and the
levels taken again from the response to be matched.

**Cross terms** (`fill_cross_terms`). A specification of several controls that
writes only levels is put on the lines of the article model, each autospectrum
as `compliance.record_on_lines` reads it, and its cross terms are D C D with D
the square roots of the levels, so no level changes. C, in the
specification's convention conj(X_a)·X_b, is one of:

- `measured`: the coherence and phase the controls had when the model was
  measured at the level read;
- `buzz_test`: that of the article's response to uncorrelated drives of one
  size, through the frequency responses identified at the level read
  (`reference_matrix.from_levels`, its buzz test). The identification of the
  article where it is tested is the laboratory's low-level run;
- `minimum_drive`: that of the drives, correlated or not, of the least total
  mean square that give the levels
  (`reference_matrix.minimum_drive_coherency`). A line where no drives of the
  article give them has cross terms of zero;
- `none`: zero, written as such.

With no level given the buzz test reads the lowest the model was identified
at, since it is a low-level run, and the others read the highest
(`level_read`). Where the model does not hold a line, its cross terms are
zero.

**The levels** (`matched`). For one drive, T = H_gauge / H_control is what the
article makes of the control's motion, so a field response W at a gauge is
matched with W / |T|^2 at the control. Over several gauges to be matched the
control's level is their geometric mean, which is this project's own choice:
it splits the misfit in decibels evenly between them. The derivation is then
run again from these records, with every setting it had
(`core.derivation.run_through`)."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np

from .article_model import ArticleModel, dof_of
from .compliance import record_on_lines
from .data import Psd, Specification, autospectrum
from .ranges import hertz
from .tailoring import Asked, Notch, written_band
from .wording import count_of

#: the ways to fill the cross terms a specification left open
CROSS = {'measured': "the article's own, as it was measured",
         'buzz_test': ("the buzz test's, the article's response to uncorrelated equal drives "
                       'through its identified frequency responses'),
         'minimum_drive': 'those of the least drive that gives the levels',
         'none': 'none'}


# ---- the control set -----------------------------------------------------------------------


def controls_of(specification: Psd) -> list[str]:
    """The degrees of freedom a specification writes a level at, in order."""
    return list(dict.fromkeys(str(specification.response_dof[k])
                              for k in range(specification.num_records)
                              if autospectrum(specification, k)))


def controlled(specification: Psd, controls: Sequence[str]) -> Psd:
    """The part of a specification that is of these controls: their levels and
    the cross terms between them. All of it when none are given."""
    held = controls_of(specification)
    missing = [name for name in controls if name not in held]
    if missing:
        raise ValueError(f'the specification has no level at {", ".join(missing)}; it has '
                         f'{", ".join(held)}')
    if not controls or set(controls) == set(held):
        return specification
    return specification.kept([
        k for k in range(specification.num_records)
        if {str(each) for each in specification.record_pair(k)} <= set(controls)])


def condition_of(model: ArticleModel, controls: Sequence[str], band: tuple[float, float],
                 level: int | None = None) -> float:
    """The largest condition number of the response from the drives to these
    controls over a band: how hard the set is to control."""
    there = model.valid & (model.frequency >= band[0]) & (model.frequency <= band[1])
    response = _at_gauges(model, controls, level)[there]
    response = response[np.isfinite(response).all(axis=(1, 2))]
    if not len(response):
        raise ValueError('the model has no line in the band')
    size = np.linalg.svd(response, compute_uv=False)
    with np.errstate(divide='ignore', invalid='ignore'):
        return float(np.nanmax(size[:, 0] / size[:, -1]))


def _places(model: ArticleModel, names: Sequence[str]) -> list[int]:
    held = {dof_of(model.gauges[k]): k for k in model.placed()}
    missing = [name for name in names if name not in held]
    if missing:
        raise ValueError(f'{", ".join(missing)} is not a gauge of the model ({", ".join(held)})')
    return [held[name] for name in names]


def _at_gauges(model: ArticleModel, names: Sequence[str], level: int | None) -> np.ndarray:
    """The response at these gauges, lines by gauges by drives, in SI."""
    from ..units import si_factor

    at = _places(model, names)
    scale = np.array([si_factor(model.gauges[k]['units']) for k in at])
    return model.response(model.level(level))[:, at] * scale[:, None]


# ---- the limit channels --------------------------------------------------------------------


def limit_channels(bands: Sequence[Mapping[str, Any]], model: ArticleModel, frequency: np.ndarray,
                   limits: Mapping[str, tuple[np.ndarray, str]], notches: Sequence[Notch]
                   ) -> tuple[list[dict[str, Any]], list[str]]:
    """The limit channels a policy's bands name, each as a test module takes
    it, and words for each notch: whether a limit channel enforces it or the
    programmed notch is all there is.

    `limits` is {gauge: (density per line in SI, whose it is)}. Each channel
    is `{"dof", "low", "high", "unit", "limit", "whose", "owner", "basis",
    "predicted"}`: `limit` as [Hz, density] pairs in the unit, a straight
    line between them, or null where no density is known for the gauge, and
    `predicted` the programmed notches the limit is expected to make."""
    from ..units import si_factor

    out, said = [], []
    enforced: dict[Notch, str] = {}
    for band in bands:
        gauge = band['limit_channel']
        if not gauge:
            continue
        (place,) = _places(model, [gauge])
        unit = model.gauges[place]['units']
        top = float('inf') if band['high'] is None else band['high']
        inside = [each for each in notches if each.start >= band['low'] and each.stop <= top]
        held, whose = limits.get(gauge, (None, ''))
        pairs = None
        if held is not None:
            there = (frequency >= band['low']) & (frequency <= top) & np.isfinite(held)
            pairs = _corners(frequency[there], held[there] / si_factor(unit) ** 2) or None
        if pairs:
            enforced.update((each, gauge) for each in inside)
        else:
            said.append(f'the policy names {gauge} as a limit channel from {hertz(band["low"])} '
                        f'and '
                        'no density is known for it there, so it enforces nothing')
        out.append({'dof': gauge, 'low': band['low'], 'high': band['high'],
                    'unit': f'({unit})^2/Hz', 'limit': pairs, 'whose': whose,
                    'owner': band['owner'], 'basis': band['basis'],
                    'predicted': [{'low': each.start, 'high': each.stop,
                                   'depth_db': each.depth_db} for each in inside]})
    for each in notches:
        where = f'the programmed notch at {hertz(each.start, each.stop)} '
        said.append(where + (f'is the prediction of what the limit channel {enforced[each]} will '
                             'do' if each in enforced else
                             'is all there is: no limit channel enforces it'))
    return out, said


def _corners(f: np.ndarray, values: np.ndarray) -> list[list[float]]:
    """The curve without the points on a level run between two others."""
    if not len(f):
        return []
    keep = np.ones(len(f), dtype=bool)
    keep[1:-1] = ~((values[1:-1] == values[:-2]) & (values[1:-1] == values[2:]))
    return [[float(a), float(b)] for a, b in zip(f[keep], values[keep], strict=True)]


def shares_of_limits(prediction: Any, limits: Mapping[int, tuple[np.ndarray, str]]
                     ) -> list[Asked]:
    """The most each gauge's predicted density is of its spectral limit."""
    out = []
    for row, (limit, _whose) in limits.items():
        with np.errstate(divide='ignore', invalid='ignore'):
            share = prediction.asd[:, row] / limit
        if np.isfinite(share).any():
            at = int(np.nanargmax(np.where(np.isfinite(share), share, -np.inf)))
            out.append(Asked(f'Response at {hertz(prediction.frequency[at])}',
                             prediction.rows[row], float(prediction.asd[at, row]),
                             float(limit[at]), 'SI'))
    return out


# ---- the cross terms -----------------------------------------------------------------------


def level_read(model: ArticleModel, cross: str, level: int | None = None) -> int:
    """The level of the model a fill reads: the one given, else the lowest for
    the buzz test, which is a low-level run, and the highest for the others."""
    if level is None and cross == 'buzz_test':
        return model.lowest_level
    return model.level(level)


def fill_cross_terms(model: ArticleModel, specification: Psd, cross: str,
                     level: int | None = None, among: Sequence[str] = (),
                     found: list[dict[str, Any]] | None = None
                     ) -> tuple[Specification, np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """The specification on the model's lines with the cross terms it left
    open, the lines the model gave them at, their ordinary coherence and phase
    in degrees there (lines by pairs), and notes. The module text gives the
    rules. `among` are the controls to fill the cross terms between, every one
    when none are given; the others keep their levels, with cross terms of
    zero. `level` is a level of the model, `level_read`'s when none is given.
    `found`, a list, is given what the buzz test finds of the run.

    Raises
    ------
    ValueError
        For fewer than two controls, a specification that writes a cross
        term, one with narrowbands, and a way the model cannot give.
    """
    if cross not in CROSS:
        raise ValueError(f'the cross terms are {", ".join(CROSS)}, not {cross!r}')
    names = controls_of(specification)
    n = len(names)
    if n < 2:
        raise ValueError('the specification has one control, so it has no cross term to fill')
    if specification.num_records != n:
        raise ValueError('the specification already has cross terms, or a level twice, and only '
                         'one that left all of them open is filled. To fill them from the model, '
                         'start another derivation, make the levels there with Reference from '
                         'Levels and its cross terms set to none, and attach the model to that')
    if getattr(specification, 'narrowbands', ()):
        raise ValueError('the specification has narrowbands laid over it, and cross terms are '
                         'filled for a random spectrum only')
    from .reference_matrix import (
        LEVELS_MET_DB,
        coherency,
        from_levels,
        minimum_drive_coherency,
    )

    level = level_read(model, cross, level)
    df = float(model.header['grid']['df_hz'])
    first, last = written_band(specification)
    lines = np.arange(max(int(np.ceil(first / df - 1e-9)), 1),
                      int(np.floor(last / df + 1e-9)) + 1) * df
    order = [next(k for k in range(n) if str(specification.response_dof[k]) == name)
             for name in names]
    levels = np.real([record_on_lines(specification, k, lines) for k in order]).T
    whole = (np.isfinite(levels) & (levels > 0.0)).all(axis=1)
    if whole.sum() < 2:
        raise ValueError('the specification and the model share fewer than two lines')
    kept = np.flatnonzero(whole)
    holes = int((~whole[kept[0]:kept[-1]]).sum())
    lines, levels = lines[whole], levels[whole]
    if strange := [name for name in among if name not in names]:
        raise ValueError(f'the specification has no level at {", ".join(strange)}; it has '
                         f'{", ".join(names)}')
    among = [name for name in names if name in among] or names
    some = np.ix_([names.index(name) for name in among], [names.index(name) for name in among])
    response = _at_gauges(model, among, level)
    known = np.flatnonzero(model.valid & np.isfinite(response).all(axis=(1, 2)))
    line_numbers = np.rint(model.frequency / df).astype(int)
    ours = np.rint(lines / df).astype(int)
    _same, at, there = np.intersect1d(ours, line_numbers[known], return_indices=True)
    there = known[there]
    c = np.broadcast_to(np.eye(n, dtype=complex), (len(lines), n, n)).copy()
    notes = [] if not holes else [
        (f'{count_of(holes, "line", verb="have")} no level at some control inside the '
         f'specification and {"is" if holes == 1 else "are"} left out')]
    if cross != 'none' and not len(at):
        raise ValueError('the model holds no line the specification is written at')
    if cross == 'measured':
        between = _measured(model, among, level)[there]
    elif cross == 'buzz_test':
        filled = from_levels(lines[at], levels[at][:, some[1][0]], among, cross='buzz_test',
                             frf=response[there])
        between = coherency(filled.matrix)
        notes += [f'the low-level run is the article model\'s identification at level {level}',
                  *filled.notes]
        if found is not None:
            found += filled.findings
    elif cross == 'minimum_drive':
        if len(model.drives) < len(among):
            raise ValueError(f'{count_of(len(model.drives), "drive", verb="do not")} give '
                             f'{count_of(len(among), "control")} their levels '
                             'whatever the cross terms, so there is no least drive')
        between, _drives, error = minimum_drive_coherency(levels[at][:, some[1][0]],
                                                          response[there])
        missed = np.abs(error).max(axis=1) > LEVELS_MET_DB
        if missed.any():
            between[missed] = np.eye(len(among))
            notes.append(f'at {int(missed.sum())} of {count_of(len(at), "line")} no drives of the '
                         f'article '
                         'give the levels, short of a drive out of all proportion, and the cross '
                         'terms there are zero')
    if cross != 'none':
        block = c[at]
        block[(slice(None), *some)] = between
        c[at] = block
    if cross != 'none' and len(at) < len(lines):
        notes.append(f'the model does not hold {len(lines) - len(at)} of '
                     f'{count_of(len(lines), "line")}, '
                     'where the cross terms are zero')
    root = np.sqrt(levels)
    matrix = c * root[:, :, None] * root[:, None, :]
    diagonal = np.arange(n)
    matrix[:, diagonal, diagonal] = levels
    a, b = np.triu_indices(n, 1)
    return (_as_specification(specification, order, names, lines, matrix, cross), lines[at],
            np.abs(c[at][:, a, b]) ** 2, np.degrees(np.angle(c[at][:, a, b])), notes)


def _measured(model: ArticleModel, names: Sequence[str], level: int) -> np.ndarray:
    """The controls' coherency at a level, in the specification's convention."""
    from .reference_matrix import coherency

    full = model.header['storage']['full_gauges']
    numbers = [model.gauges[k]['channel'] for k in _places(model, names)]
    without = [name for name, number in zip(names, numbers, strict=True) if number not in full]
    if without:
        raise ValueError(f'the model kept no cross spectrum of {", ".join(without)}')
    pick = [full.index(number) for number in numbers]
    held = model.read().matrices(level).response
    return coherency(np.conj(held[:, pick][:, :, pick]))


def _as_specification(like: Psd, order: Sequence[int], names: Sequence[str], lines: np.ndarray,
                      matrix: np.ndarray, cross: str) -> Specification:
    n = len(names)
    dims = [like.known_dim(k).removesuffix('**2/frequency') for k in order]
    limits: dict[str, list[np.ndarray]] = {}
    curves = {name: like.limit(name) for name in dict(getattr(like, 'limits', None) or {})}
    rows, resp, refs, said = [], [], [], []
    for i in range(n):
        for j in range(n):
            rows.append(matrix[:, i, j])
            resp.append(names[i])
            refs.append(names[j])
            said.append(f'{dims[i]}**2/frequency' if dims[i] == dims[j]
                        else f'{dims[i]}*{dims[j]}/frequency')
            for name, curve in curves.items():
                limits.setdefault(name, []).append(
                    np.real(record_on_lines(curve, order[i], lines)) if i == j
                    else np.full(len(lines), np.nan))
    out = Specification(lines, np.asarray(rows), response_dof=resp, reference_dof=refs,
                        ordinate_dim=said, comment=f'cross terms: {CROSS[cross]}',
                        **{name: np.asarray(held) for name, held in limits.items()})
    out.interpolation = 'bin'
    out.source = like.source
    return out


# ---- the levels ----------------------------------------------------------------------------


def matched(model: ArticleModel, field: Psd, gauges: Sequence[str], control: str,
            dimension: str, level: int | None = None) -> Psd | None:
    """The control's levels that give the gauges the field's response, a
    record for each the field has of them, on the field's lines the model is
    valid at; None for a field with none of the gauges.

    Raises
    ------
    ValueError
        For an article with more than one drive, or a field with more records
        of one gauge than of another.
    """
    if len(model.drives) != 1:
        raise ValueError(f'the article has {count_of(len(model.drives), "drive")}, and the levels '
                         f'are taken '
                         'from the response only for one')
    held = {name: [k for k in range(field.num_records) if autospectrum(field, k)
                   and str(field.response_dof[k]) == name] for name in gauges}
    if not any(held.values()):
        return None
    counts = {name: len(rows) for name, rows in held.items()}
    if len(set(counts.values())) != 1:
        raise ValueError('the field has not as many records of each gauge to be matched: '
                         + ', '.join(f'{name} {count}' for name, count in counts.items()))
    response = _at_gauges(model, [control, *gauges], level)[:, :, 0]
    known = model.valid & np.isfinite(response).all(axis=1)
    f = np.asarray(field.abscissa, dtype=float)
    x = model.frequency[known]
    there = (f >= x[0]) & (f <= x[-1]) & (f > 0.0)
    if there.sum() < 2:
        raise ValueError('the field and the model share fewer than two lines')
    with np.errstate(divide='ignore', invalid='ignore'):
        ratio = response[known, 1:] / response[known, :1]
    gain = np.array([np.abs(np.interp(f[there], x, ratio[:, k].real)
                            + 1j * np.interp(f[there], x, ratio[:, k].imag)) ** 2
                     for k in range(len(gauges))])
    if not (np.isfinite(gain) & (gain > 0.0)).all():
        raise ValueError('a gauge to be matched, or the control, does not move at a line')
    values = np.real(np.asarray(field.ordinate))[:, there]
    rows = [np.exp(np.mean([np.log(np.maximum(values[held[name][k]], 1e-300) / gain[g])
                            for g, name in enumerate(gauges)], axis=0))
            for k in range(next(iter(counts.values())))]
    out = Psd(f[there], np.array(rows), response_dof=[control] * len(rows),
              ordinate_dim=dimension, comment=f'the response at {", ".join(gauges)} taken to '
                                              f'{control} through the model of '
                                              f'{model.header["identity"]["design"]["name"]}')
    out.source = field.source
    return out


def reshaped(base: Psd, again: Psd, band: tuple[float, float]) -> Psd:
    """`base` with the levels of `again` inside the band, and its own outside
    it, between breakpoints: a step where they differ at an edge."""
    if base.num_records != 1 or again.num_records != 1:
        raise ValueError('the levels are taken again for a specification of one control')
    for each in (base, again):
        if getattr(each, 'interpolation', 'bin') != 'log_log':
            raise ValueError('the levels are taken again for a specification between breakpoints; '
                             'this one is on lines or bands')
    if set(getattr(base, 'limits', None) or {}) != set(getattr(again, 'limits', None) or {}):
        raise ValueError('the specification run again has other tolerance curves')
    first, last = written_band(base)
    low, high = written_band(again)
    low, high = max(first, low, band[0]), min(last, high, band[1])
    if not low < high:
        raise ValueError('the specification run again is written nowhere in the band')
    f, g = (np.asarray(each.abscissa, dtype=float) for each in (base, again))
    inside = np.concatenate([[low], g[(g > low * (1 + 1e-9)) & (g < high * (1 - 1e-9))], [high]])
    before = f[(f >= first) & (f < low * (1 - 2e-6))]
    after = f[(f <= last) & (f > high * (1 + 2e-6))]
    if low > first:
        before = np.append(before, low * (1 - 1e-6))
    if high < last:
        after = np.insert(after, 0, high * (1 + 1e-6))
    outside = np.concatenate([before, after])

    def joined(one: Psd, two: Psd) -> np.ndarray:
        from .compliance import record_at

        a, b = (np.real(record_at(each, 0, x)) for each, x in ((one, outside), (two, inside)))
        return np.concatenate([a[:len(before)], b, a[len(before):]])

    out = copy.deepcopy(base)
    out.ordinate = joined(base, again)[None]
    for name in dict(getattr(base, 'limits', None) or {}):
        out.limits[name] = joined(base.limit(name), again.limit(name))[None]
    out.abscissa = np.concatenate([before, inside, after])
    return out


def carried(record: Any, key: str) -> Any:
    """What the tailoring a derivation ends in says under `key` in a step's
    quality: `controls`, the control set chosen, or `limit_channels`, for the
    test module to enforce (`limit_channels`). None when it says nothing."""
    for step in reversed(record.steps):
        for entry in step.get('quality', ()):
            if key in entry:
                return entry[key]
        if step['operation'] == 'project.attach_article_model':
            return None
    return None


def change_db(before: Psd, after: Psd) -> tuple[np.ndarray, np.ndarray]:
    """The breakpoints of both, and how much higher `after` is there, lines by
    records, in dB."""
    from .tailoring import depth_ratio

    lines = np.union1d(before.abscissa, after.abscissa)
    ratio = depth_ratio(before, after, lines)
    with np.errstate(divide='ignore', invalid='ignore'):
        moved = -10.0 * np.log10(ratio).T
    whole = np.isfinite(moved).all(axis=1)
    return lines[whole], moved[whole]


def field_mapped(model: ArticleModel, gauges: Sequence[str], control: str, dimension: str,
                 level: int | None = None) -> Callable[[Any], Psd | None]:
    """`matched` as what `core.derivation.run_through` puts in place of what
    the derivation read; None for what it leaves as it is."""
    return lambda held: (matched(model, held, gauges, control, dimension, level)
                         if isinstance(held, Psd) else None)
