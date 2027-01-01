"""One time history taken to a component by a map (`core.map_history`), as a project holds it: read as
Screen Data left it, with its unit, its marks and what the use of the map rests on. Map to Component
runs it (`ops_specify_map`)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import component_map as cm
from hertzforge.core import map_history as mh
from hertzforge.core.filters import carrying_marks
from hertzforge.core.memory import refuse_over
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import Needs

from . import ops_specify_mimo as mimo
from . import views as v
from .mapped_waveforms import is_pyroshock
from .ops_generate import TIME
from .ops_sine_shock import _trace
from .screened_samples import by_dof
from .waterfalls import unit_text


class AtComponent(NamedTuple):
    """A history at the component: the object `made`, the lines it holds, and what is said of it."""

    name: str
    made: Any
    low: float
    high: float
    reached: str
    checked: str
    routes: dict[str, Any]
    arithmetic: list[dict[str, Any]]
    shares: list[dict[str, Any]]
    notes: list[str]
    findings: list[SpecifyFinding]


def at_inputs(project: Any, name: str, inputs: Sequence[str], reader: str) -> tuple[Any, list[str]]:
    """(the record with a row for each of `inputs`, in their order, in m/s², and what to say of the
    channels passed over)."""
    from hertzforge.core.data import TimeHistory

    got, passed = by_dof(project, name, inputs)
    history = got.history
    dofs = [str(each) for each in history.response_dof]
    missing = [each for each in inputs if each not in dofs]
    if missing:
        raise Needs(f'{name} does not have {first_few(missing)}, which {reader} reads', 'source')
    twice = [each for each in inputs if dofs.count(each) > 1]
    if twice:
        raise Needs(f'{name} has more than one record at {first_few(twice)}: split it into a history '
                    'for each run', 'source')
    at = [dofs.index(each) for each in inputs]
    strange = [each for each, k in zip(inputs, at, strict=True)
               if history.ordinate_dim[k] != 'acceleration']
    if strange:
        raise Needs(f'{name} is not an acceleration at {first_few(strange)}, or does not say what it '
                    'is: state its unit first', 'source')
    if masked := got.said(name):
        passed = [*passed, f'{masked}: no motion is mapped there']
    out = carrying_marks(history, TimeHistory(
        history.abscissa, np.real(np.asarray(history.ordinate))[at], list(inputs),
        ordinate_dim='acceleration'))
    out.source = history.source
    return out, passed


def _routes(held: cm.ComponentMap, over: mh.Reach) -> dict[str, Any]:
    """The route of each band the history went through, by its span."""
    out = {}
    for piece in over.pieces:
        band = held.bands[piece.band]
        past = held.past(band, piece.high)
        out[cm.span_said(piece.low, piece.high)] = {
            'route': band['route'],
            **({'conditions': band['conditions']} if band['route'] in ('modal', *cm.BY_FRFS) else {}),
            **({'suggested': band['why']} if band['why'] else {}),
            **({'past_the_band_suggested': past} if past else {})}
    return out


def history_at_component(project: Any, held: cm.ComponentMap, map_name: str, name: str, kind: str = ''
                         ) -> AtComponent:
    """One time history through the map, for an event of a `kind`."""
    from hertzforge.core.data import TimeHistory

    history, notes = at_inputs(project, name, held.inputs, map_name)
    rate = float(history.sample_rate)
    refuse_over(mh.memory(held, history.abscissa.size), f'Mapping {name}',
                'Truncate the record to the event first')
    events = [each.bounds(rate) for each in history.shocks or ()]
    mapped = mh.through_history(held, history, events)
    over = mapped.reach
    reached = held.reached(over.high, over.low)
    checked = '; '.join(filter(None, (held.checked(over.high, over.low),
                                      held.lab_said(over.high, over.low))))
    said = f'{name} at the component by {map_name}'
    made = carrying_marks(history, TimeHistory(
        history.abscissa, mapped.ordinate, list(held.targets),
        ordinate_dim=[cm.quantity_of(each) for each in held.targets],
        comment=[', '.join(filter(None, (said, mh.holds(mapped, rate))))] * len(held.targets)))
    made.source = mimo._label(project, [name])
    made = mimo._marked(project, made, [name], reached=reached,
                        check=(checked or cm.NOT_CHECKED) if reached else '')
    notes += mh.said(mapped, rate)
    notes += [f'{cm.span_said(p.low, p.high)}: {held.past(held.bands[p.band], p.high)}'
              for p in over.pieces if held.past(held.bands[p.band], p.high)]
    if held.checked(over.high, over.low):
        notes.append(cm.NOT_A_BOUND)
    read = mh.spectra(held, history, mapped)
    if read is None:
        arithmetic: list[dict[str, Any]] = []
        shares: list[dict[str, Any]] = []
        notes.append('its runs are too short to check its spectrum against the mapped matrix')
    else:
        arithmetic, shares = mh.compare(held, read), held.shares(read.frequency, read.matrix)
        if arithmetic:
            worst = max(arithmetic, key=lambda row: abs(row['worst_db']))
            notes.append('its spectrum is within '
                         f'{max(abs(worst["worst_db"]), 0.01):.2g} dB of the record\'s matrix through '
                         'the same map, by octave, which checks the arithmetic and not the map')
    shock = [*(mh.on_a_shock(held, name, over) if kind == 'shock' or history.shocks else []),
             *([mh.on_a_pyroshock(name)] if reached and is_pyroshock(project, name) else [])]
    return AtComponent(name, made, over.low, over.high, reached, checked, _routes(held, over), arithmetic,
                       shares, notes, [*mh.findings(name, mapped, rate), *shock,
                                       *cm.share_findings(name, shares)])


def arithmetic_table(mapped: Sequence[AtComponent]) -> list[dict]:
    """The spectrum of each mapped history beside its record's matrix through the same map."""
    rows = [[*([each.name] if len(mapped) > 1 else []), cm.span_said(row['low'], row['high']),
             f'{row["worst_db"]:+.2g}', row['at']] for each in mapped for row in each.arithmetic]
    return [v.table('Mapped History against the Mapped Matrix, a Check of the Arithmetic', (
        *(['Record'] if len(mapped) > 1 else []), 'Band', 'Largest Difference [dB]', 'At'),
        rows)] if rows else []


def traces(name: str, history: Any) -> dict:
    """The mapped motion against time, the translations where there are rotations beside them."""
    t = np.asarray(history.abscissa, dtype=float)
    lines = []
    for k, dim in enumerate(history.ordinate_dim):
        row = np.asarray(history.ordinate[k])
        good = np.isfinite(row)
        if dim == 'acceleration' and good.any():
            lines.append(v.series(str(history.response_dof[k]), 'measured', *_trace(t[good], row[good])))
    return v.spectrum(name, TIME, v.axis('Acceleration', unit_text('acceleration'), 'linear'),
                      lines, link='time')
