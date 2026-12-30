"""The figures of a derivation: the sources, the limit and the line that was issued on one plot,
the tones of a specification, and how the channels of a matrix go together.

Each is a mode of a report's plot block (`report._plot_block`), drawn when its page is drawn, in
the units the page is in. What a line is, is said by its pattern and named under the figure
(`LINES`), so that a page printed in gray or read by someone who does not see its colors says the
same."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from ..core.data import DataArray, Psd
from ..core.environment import content_hash

#: what each line of the first figure is, with its pattern, as its legend has them
LINES = {'source': ('Each source record', 'dotted'),
         'ends': ('The least and the most of the source records', 'dotted'),
         'measured': ('Each measured spectrum', 'dotted'),
         'measured_ends': ('The least and the most of the measured spectra', 'dotted'),
         'level': ('Each measured level', 'dotted'),
         'level_ends': ('The least and the most of the measured levels', 'dotted'),
         'table': ('Inherited table', 'dash-dot'),
         'limit': ('Limit', 'dashed'), 'issued': ('Issued', '')}
#: the most source records drawn on one small plot, this project's own choice from looking at them
#: printed; of more, the least and the most at each frequency
MOST_RECORDS = 6
#: the most points of a line on a small plot, two to each of its dots on paper
POINTS = 400
#: the most the ends of a tone's sweep are apart, as a ratio, for it to be drawn as one held at a
#: frequency: this project's own choice, a tenth of the way along a decade's plot
NARROW = 1.1
#: the numbers an axis is labeled at, times a power of ten
_LABELED = (1.0, 2.0, 5.0, 10.0)


def labeled_from(value: float, up: bool) -> float:
    """The labeled number at or over `value`, or at or under it: an axis that ends at one has a
    label at its end."""
    base = 10.0 ** math.floor(math.log10(value))
    held = [step * base for step in _LABELED]
    return min(each for each in held if each >= value * (1.0 - 1e-9)) if up else \
        max(each for each in held if each <= value * (1.0 + 1e-9))


def _line(label: str, of: str, x: np.ndarray, y: np.ndarray, color: int) -> dict[str, Any]:
    """A curve on decades both ways, what it is by its pattern."""
    from . import _decades, _decimate, _finite

    with np.errstate(divide='ignore', invalid='ignore'):
        levels = np.where(y > 0.0, np.log10(np.where(y > 0.0, y, 1.0)), np.nan)
    there = x > 0.0
    cx, cy = _decimate(x[there], levels[there], POINTS)
    return {'label': label, 'x': _finite(_decades(cx, True)), 'y': _finite(cy), 'color': color,
            'dash': LINES[of][1], 'role': {'limit': 'tolerance', 'issued': 'measured'}.get(
                of, 'other')}


def _levels(obj: DataArray, record: int, us: Any) -> tuple[np.ndarray, np.ndarray]:
    """One record's lines and levels in display units; a specification's points with the power
    law between them filled in."""
    from ..core.data import Specification
    from . import as_power_law

    x = np.asarray(obj.display_abscissa(us), dtype=float)
    y = np.abs(np.asarray(obj.display_ordinate(us, [record])[0]))
    if isinstance(obj, Specification):
        x, y = as_power_law(x, y)
    return np.asarray(x, dtype=float), np.asarray(y, dtype=float)


def _over(band: np.ndarray, x: np.ndarray, y: np.ndarray, table: bool = False
          ) -> tuple[np.ndarray, np.ndarray]:
    """A record over the band that was issued: under and over it a record has the skirts of its own
    filters, which take the axis down decades below the line. A `table` of a few points is read at
    the ends of the band, between its own; what was measured ends at its last line in the band,
    since the next can be one the filter emptied. All of a record with no line there."""
    low, high = band.min(), band.max()
    if not table:
        inside = (x >= low * (1.0 - 1e-9)) & (x <= high * (1.0 + 1e-9))
        if np.count_nonzero(inside) > 1:
            return x[inside], y[inside]
    there = (x > low * (1.0 + 1e-9)) & (x < high * (1.0 - 1e-9))
    held = (x > 0.0) & (y > 0.0)
    if np.count_nonzero(held) < 2 or low <= 0.0:
        return (x[there], y[there]) if np.count_nonzero(there) > 1 else (x, y)
    at = np.array([each for each in (low, high)
                   if x[held][0] * (1.0 - 1e-9) <= each <= x[held][-1] * (1.0 + 1e-9)])
    ends = np.exp(np.interp(np.log(at), np.log(x[held]), np.log(y[held]))) if at.size else at
    grid, levels = np.concatenate([x[there], at]), np.concatenate([y[there], ends])
    order = np.argsort(grid, kind='stable')
    return (grid[order], levels[order]) if grid.size > 1 else (x, y)


def least_and_most(drawn: Sequence[tuple[np.ndarray, np.ndarray]]) -> list[tuple[np.ndarray, np.ndarray]]:
    """The least and the most of several records at each line of the first of them."""
    grid = drawn[0][0]
    rows = np.array([np.interp(grid, x, y, left=np.nan, right=np.nan) for x, y in drawn])
    empty = np.all(np.isnan(rows), axis=0)
    rows[:, empty] = 0.0
    return [(grid, np.nanmin(rows, axis=0)), (grid, np.nanmax(rows, axis=0))]


def _grid(cells: list[dict[str, Any]], legend: list[list[str]], block: Mapping[str, Any]
          ) -> dict[str, Any] | None:
    from .one_page import across as usual

    if not cells:
        return None
    across = block.get('across') or (1 if len(cells) == 1 else usual(len(cells)))
    lines = [cells[k:k + across] for k in range(0, len(cells), across)]
    return {'kind': 'grid', 'caption': block.get('caption', ''), 'columns': [''] * across,
            'rows': [{'label': '', 'cells': [[cell] for cell in line]} for line in lines],
            'panels': legend}


def lines_block(block: Mapping[str, Any], source: Any, objects: Mapping[str, Any], us: Any
                ) -> dict[str, Any] | None:
    """The `derived` mode: a small plot a control channel, of the records its level came from, the
    limit taken over them and the line that was issued. The block's `panels` says which: `record`
    of the specification, `label`, `sources` and `limit`, each a name and a record. `holds` has
    the content each was read with; one that has another now is left out, and the note says so."""
    from . import _axis_text, _decades, _finite

    held: dict[str, bool] = {}

    def same(name: str) -> bool:
        if name not in held:
            obj = objects.get(name)
            held[name] = isinstance(obj, DataArray) and content_hash(obj) == block['holds'].get(name)
        return held[name]

    def kept(curve: Sequence[Sequence[float]]) -> tuple[np.ndarray, np.ndarray]:
        # one the block holds, which is of an acceleration in SI
        return np.asarray(curve[0], float), np.asarray(
            us.from_si(np.asarray(curve[1], float), 'acceleration'), float)

    cells, used = [], set()
    for panel in block['panels']:
        curves = []
        issued = kept(panel['line']) if panel.get('line') else \
            _levels(source, panel['record'], us)
        read = [_over(issued[0], *_levels(objects[name], record, us))
                for name, record in panel.get('sources') or () if same(name)]
        kind = 'source'
        if len(read) > MOST_RECORDS:
            read, kind = least_and_most(read), 'ends'
        for k, (x, y) in enumerate(read):
            curves.append(_line(f'{LINES[kind][0]} {k + 1}', kind, x, y, 1))
            used.add(kind)
        if own := panel.get('measured'):
            kind = panel.get('of', 'measured') + ('_ends' if own.get('ends') else '')
            for k, curve in enumerate(own['curves']):
                curves.append(_line(f'{LINES[kind][0]} {k + 1}', kind,
                                    *_over(issued[0], *kept(curve)), 1))
                used.add(kind)
        for k, curve in enumerate([
                *(_levels(objects[name], record, us)
                  for name, record in panel.get('tables') or () if same(name)),
                *map(kept, panel.get('own_tables') or ())]):
            curves.append(_line(f'{LINES["table"][0]} {k + 1}', 'table',
                                *_over(issued[0], *curve, table=True), 3))
            used.add('table')
        if own_limit := panel.get('own_limit'):
            curves.append(_line(LINES['limit'][0], 'limit', *_over(issued[0], *kept(own_limit)), 2))
            used.add('limit')
        if panel.get('limit') and same(panel['limit'][0]):
            name, record = panel['limit']
            curves.append(_line(LINES['limit'][0], 'limit', *_over(
                issued[0], *_levels(objects[name], record, us)), 2))
            used.add('limit')
        curves.append(_line(LINES['issued'][0], 'issued', *issued, 0))
        ends = [each for each in issued[0] if each > 0.0]
        band = _finite(_decades(np.array([labeled_from(min(ends), up=False),
                                          labeled_from(max(ends), up=True)]), True)) \
            if ends and min(ends) < max(ends) else None
        cells.append({'kind': 'plot', 'caption': panel['label'], 'logx': True, 'logy': True,
                      'home_x': band, 'x': curves[-1]['x'], 'xlabel': f'frequency [{us.label_text("frequency")}]',
                      'ylabel': f'peak acceleration [{us.label_text("acceleration")}]'
                      if panel.get('line') else _axis_text(source, us, panel['record']),
                      'curves': curves})
    out = _grid(cells, [[words, dash] for each, (words, dash) in LINES.items()
                        if each in used or each == 'issued'], block)
    gone = [name for name, there in held.items() if not there]
    if out is not None and gone:
        out['note'] = f'Drawn without {", ".join(gone)}: changed, or gone, since the issue'
    return out


#: the two lines of a check point: words, pattern and marker, so that neither needs its color
CHECKED = {'lab': ('', 'circle'), 'map': ('dashed', 'square')}


def checked_block(block: Mapping[str, Any], us: Any) -> dict[str, Any] | None:
    """The `checked` mode: a plot a check point, of the level a lab test has there and the level a map
    gives there. The block's `panels` hold both in SI, as the check of the map compared them
    (`service.ops_specify_map_check.levels_beside`), and `simulated` says the lab test is."""
    from ..drawing.plot import axis_label
    from . import _decades, _finite

    said = {'lab': 'Simulated, in the lab test' if block.get('simulated') else 'Measured in the lab test',
            'map': 'Given by the map'}
    cells = []
    for panel in block['panels']:
        dimension = f'{panel["quantity"]}**2/frequency'
        curves = []
        for k, of in enumerate(CHECKED):
            x, y = (np.asarray(each, float) for each in panel[of])
            dash, marker = CHECKED[of]
            curves.append(_line(said[of], 'source', x, np.asarray(us.from_si(y, dimension), float), k)
                          | {'dash': dash, 'marker': marker, 'role': 'measured' if of == 'lab' else 'other'})
        x = np.asarray(panel['lab'][0], float)
        ends = [labeled_from(float(x[x > 0.0].min()), up=False), labeled_from(float(x.max()), up=True)]
        cells.append({'kind': 'plot', 'caption': panel['label'], 'logx': True, 'logy': True,
                      'home_x': _finite(_decades(np.array(ends), True)), 'x': curves[0]['x'],
                      'xlabel': f'frequency [{us.label_text("frequency")}]',
                      'ylabel': axis_label(dimension, us), 'curves': curves})
    return _grid(cells, [[said[of], *CHECKED[of]] for of in CHECKED], block)


def tones_block(block: Mapping[str, Any], source: Any, us: Any) -> dict[str, Any] | None:
    """The `tones` mode: every tone of a specification on one plot a channel, over the frequencies
    it covers, with its limits by their dash. A tone held at one frequency covers none, and a line
    along it had nothing to draw; here it stands up from the foot of the plot. The frequency axis
    runs between two numbers it is labeled at, however close together the tones are."""
    from ..units import UNKNOWN
    from . import LIMIT_LINES, _decades, _finite

    dimension = source.ordinate_dim if source.ordinate_unit is not None else UNKNOWN
    held = np.concatenate([tone.frequency for tone in source.tones])
    low, high = float(held.min()), float(held.max())
    left, right = labeled_from(low / 1.3, up=False), labeled_from(high * 1.3, up=True)

    def shown_in(values: Any) -> np.ndarray:
        return np.asarray(values if dimension == UNKNOWN else us.from_si(values, dimension), float)

    cells, used = [], set()
    for panel in block['panels']:
        k, drawn = panel['record'], []
        for tone in source.tones:
            # one that covers a few hertz is a dash nobody sees, and stands up as one held still
            swept = np.all(np.diff(tone.frequency) > 0.0) and not tone.dwell_segments() and \
                float(np.max(tone.frequency)) > NARROW * float(np.min(tone.frequency))
            target = source.tone_curve(tone.name) if swept else None
            for name in ('amplitude', *tone.limits):
                if target is not None:
                    held = target.ordinate if name == 'amplitude' else target.limits[name]
                    drawn.append((name, np.asarray(target.abscissa, float),
                                  shown_in(np.real(held[k])), True))
                    continue
                levels = tone.amplitude if name == 'amplitude' else tone.limits[name]
                for n in range(len(tone.frequency) - 1):
                    a, b = sorted((float(tone.frequency[n]), float(tone.frequency[n + 1])))
                    ends = shown_in(levels[n:n + 2, k])
                    if tone.frequency[n] > tone.frequency[n + 1]:
                        ends = ends[::-1]
                    # a hair wide where it is held at one frequency, and a limit over it wide
                    # enough that its dashes show
                    out = 0.0015 if name == 'amplitude' else 0.06
                    drawn.append((name, np.array([a * (1.0 - out), b * (1.0 + out)]), ends, False))
        peaks = [each for _name, _x, y, _swept in drawn for each in y if each > 0.0]
        if not peaks:
            continue
        foot = labeled_from(min(peaks) / 5.0, up=False)
        curves = []
        for n, (name, x, y, swept) in enumerate(drawn):
            role, dash = LIMIT_LINES[name][1:] if name in LIMIT_LINES else ('measured', '')
            used.add(dash)
            if name == 'amplitude' and not swept:
                # each side a hair out from its top: of two points at one frequency a plot draws one
                x = np.array([x[0] * 0.9999, *x, x[-1] * 1.0001])
                y = np.array([foot, *y, foot])
            curves.append({'label': f'{panel["label"]} {n + 1}', 'x': _finite(_decades(x, True)),
                           'y': _finite(np.log10(np.maximum(y, foot))), 'color': 0, 'dash': dash,
                           'role': role,
                           # a line style of its own keeps the plot from marking each after the
                           # first at a point along it, which on a tone is its foot and no level
                           **({} if dash else {'pattern': [], 'style': 'solid'})})
        ends = _decades(np.array([left, right]), True)
        cells.append({'kind': 'plot', 'caption': panel['label'], 'logx': True, 'logy': True,
                      'x': _finite(ends), 'xrange': _finite(ends),
                      'xlabel': f'frequency [{us.label_text("frequency")}]',
                      'ylabel': (f'peak {source.ordinate_dim} [{us.label_text(dimension)}]'
                                 if dimension != UNKNOWN else 'peak level, no unit declared'),
                      'curves': curves})
    return _grid(cells, [[words, dash] for words, dash in (
        ('Peak level of each tone', ''), ('Alarm limits', 'dashed'), ('Abort limits', 'dotted'))
        if dash in used], block)


def _add_bands(held: dict[str, Any] | None, panels: Sequence[Mapping[str, Any]], source: Any,
               us: Any) -> None:
    """Each narrowband of a floor on the floor's plots, as the level it brings the floor to over its
    own band: the figure would else be of the floor alone."""
    from . import _decades, _finite

    bands = getattr(source, 'narrowbands', ()) or ()
    cells = [cell for row in (held or {}).get('rows', ()) for (cell,) in row['cells'] if cell]
    if not bands or len(cells) != len(panels):
        return
    for panel, cell in zip(panels, cells, strict=True):
        x, floor = _levels(source, panel['record'], us)
        for band in bands:
            low, high = band.edges()
            ends = np.array([low, high], float)
            under = np.interp(ends, x, floor)
            added = float(us.from_si(np.max(band.level), source.ordinate_dim[panel['record']]))
            at = np.array([low * 0.9999, *ends, high * 1.0001])
            level = np.array([under[0], *(under + added), under[1]])
            cell['curves'].append({
                'label': f'{panel["label"]} {band.name or "narrowband"}',
                'x': _finite(_decades(at, True)), 'y': _finite(np.log10(level)), 'color': 0,
                'dash': '', 'role': 'reference', 'laid': True})


def mixed_block(block: Mapping[str, Any], source: Any, objects: Mapping[str, Any], us: Any
                ) -> dict[str, Any] | None:
    """The `mixed` mode: a floor, and beside it the tones that stand on it, whose levels are in
    another unit and so on axes of their own. A panel marked `beside` is of the block's `tones`."""
    from . import _as_reported, _panels_block

    own = [each for each in block['panels'] if not each.get('beside')]
    over = [each for each in block['panels'] if each.get('beside')]
    held = _panels_block({**block, 'mode': 'curves', 'panels': own}, source, objects, us) \
        if own else None
    _add_bands(held, own, source, us)
    tones = objects.get(block['tones'])
    if over:
        _as_reported({'source': block['tones'], 'sha256': block['tones_sha256']}, tones)
    beside = tones_block({**block, 'panels': over}, tones, us) if over else None
    cells = [cell for each in (held, beside) if each for row in each['rows']
             for (cell,) in row['cells'] if cell]
    legend = {dash: words for each in (beside, held) if each for words, dash in each['panels']}
    return _grid(cells, [[words, dash] for dash, words in sorted(legend.items(), key=lambda each: (
        '', 'dashed', 'dotted').index(each[0]))], block)


def coherences(spec: Psd, records: Sequence[int]) -> dict[int, np.ndarray]:
    """The coherence of each of a matrix's cross terms at its lines, by record; none for a pair a
    channel of which has no level, and none at a line where either is zero."""
    from ..core.data import autospectrum

    level = {str(spec.response_dof[k]): np.real(spec.ordinate[k])
             for k in range(spec.num_records) if autospectrum(spec, k)}
    out = {}
    for k in records:
        first, second = (level.get(str(each[k])) for each in (spec.response_dof,
                                                              spec.reference_dof))
        if first is None or second is None:
            continue
        with np.errstate(divide='ignore', invalid='ignore'):
            held = np.abs(spec.ordinate[k]) ** 2 / (first * second)
        out[k] = held[np.isfinite(held)]
    return out


def coherence_block(block: Mapping[str, Any], source: Psd) -> dict[str, Any] | None:
    """The `coherence_map` mode: the most coherence of each pair of a matrix's channels, a cell a
    pair, for more pairs than a page can plot one by one."""
    from ..core.data import autospectrum
    from . import _compact

    names = [str(source.response_dof[k]) for k in range(source.num_records)
             if autospectrum(source, k)]
    if not names:
        return None
    at = {name: k for k, name in enumerate(names)}
    held = np.eye(len(names))
    crossed = [k for k in range(source.num_records) if not autospectrum(source, k)]
    for k, values in coherences(source, crossed).items():
        i, j = at[str(source.response_dof[k])], at[str(source.reference_dof[k])]
        held[i, j] = held[j, i] = values.max(initial=0.0)
    return {'kind': 'mac', 'caption': block.get('caption', ''), 'rows': names, 'columns': names,
            'pairs': [], 'matrix': [[_compact(value) for value in row] for row in held],
            'of': 'Coherence', 'axis': 'Control'}
