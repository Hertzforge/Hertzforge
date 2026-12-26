"""Two revisions of a specification on one axis, and what changed between them band by band. A level
can fall where a source was raised, and nobody signs that unseen: the answer of an issue has it, and
any two issued revisions can be put side by side."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from typing import Any

import numpy as np

from hertzforge.core.compliance import log_interpolate, log_log_area
from hertzforge.core.data import Psd, ShockSpecification
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment, issued_revisions, nothing_changes
from hertzforge.core.ranges import hertz
from hertzforge.core.sine import SineSweepSpecification
from hertzforge.core.wording import Needs

from . import views as v
from .descriptors import Operation, Param
from .protocol import core_refusals, of_param, refused

COMPARE = 'project.compare_revisions'
_KINDS = 'objects:specification|shock_specification|transient_specification|sine_sweep_specification'
#: under this a band is said not to have changed, dB
SAME_DB = 0.005
#: the lines a band's level is read over, beside the breakpoints in it
_LINES = 33


def _issued(project: Any, name: str, param: str) -> tuple[dict[str, Any], DerivationRecord]:
    """What the environment lists of the revision an object is, and its record."""
    each = issued_revisions(project).get(name)
    record = None if each is None else project.get(each['derivation'])
    if each is not None and isinstance(record, DerivationRecord):
        return each, record
    raise refused(f'{name} is no issued revision, so there is nothing to compare: choose one that '
                  'was issued', detail=of_param(param))


def _before(project: Any, record: DerivationRecord) -> str | None:
    """The object of the revision this one takes the place of; None for a first, or where the
    project has it no more."""
    return next((each['object'] for life in project.values() if isinstance(life, Environment)
                 for each in life.issues() if record.supersedes and isinstance(
                     held := project.get(each['derivation']), DerivationRecord)
                 and record.supersedes['sha256'] in (held.seal, held.sha256)
                 and each['object'] in project), None)


def revision_before(project: Any, name: str) -> str | None:
    """The object of the issued revision before the one `name` is; None for a first."""
    return _before(project, _issued(project, name, 'revision')[1])


def _bands(low: float, high: float) -> Iterator[tuple[float, float]]:
    """The octave bands about 1000 Hz between two frequencies, those at the ends cut to them."""
    at = np.arange(np.floor(np.log2(low / 1000.0) + 0.5), np.ceil(np.log2(high / 1000.0) + 0.5))
    edges = [low, *(each for each in 1000.0 * 2.0 ** (at + 0.5) if low * 1.01 < each < high / 1.01),
             high]
    yield from pairwise(edges)


def _autos(spec: Any) -> dict[str, int]:
    """The record of each channel's own level, by its DOF."""
    of = getattr(spec, 'reference_dof', None) or spec.response_dof
    return {str(dof): k for k, dof in enumerate(spec.response_dof) if str(of[k]) == str(dof)}


def _level(spec: Any, record: int, low: float, high: float) -> float | None:
    """How large a spectrum is over a band, as a mean square or a largest level; None where it
    does not cover it."""
    f, y = np.asarray(spec.abscissa, float), np.abs(np.asarray(spec.ordinate[record]))
    at = np.unique(np.concatenate([np.geomspace(low, high, _LINES), f[(f > low) & (f < high)]]))
    held = log_interpolate(at, f, y)
    if not np.isfinite(held).all():
        return None
    return float(np.sqrt(log_log_area(at, held))) if isinstance(spec, Psd) else float(held.max())


def _alone(was: Any, now: Any, letters: tuple[str, str]) -> list[dict[str, Any]]:
    """The table of the controls one of two revisions has and the other has not; none for none."""
    from hertzforge.report.revision_change import controls_apart

    rows = [[dof, f'Revision {here}, and not {other}'] for dofs, here, other in zip(
        controls_apart(was, now), letters, letters[::-1], strict=True) for dof in dofs]
    return [v.table('Controls in one revision only', ('Control', 'In'), rows)] if rows else []


def _by_band(was: Any, now: Any, letters: tuple[str, str]) -> list[dict[str, Any]]:
    """The controls in one of two specifications only, and the table of the difference by band of
    two spectra of one kind, a row a band of each channel both have; none for what has no bands."""
    alone = _alone(was, now, letters)
    if type(was) is not type(now) or not isinstance(now, (Psd, ShockSpecification)):
        return alone
    unit = {'acceleration': 'm/s²', 'velocity': 'm/s', 'length': 'm', 'force': 'N'}
    before, rows = _autos(was), []
    for dof, k in _autos(now).items():
        if dof not in before:
            continue
        ends = [np.asarray(each.abscissa, float)[np.abs(np.asarray(each.ordinate[j])) > 0.0]
                for each, j in ((was, before[dof]), (now, k))]
        ends = [each[each > 0.0] for each in ends]
        if not all(each.size for each in ends):
            continue
        said = unit.get(str(now.ordinate_dim[k]).partition('**')[0], '')
        for low, high in _bands(min(each[0] for each in ends), max(each[-1] for each in ends)):
            old, new = _level(was, before[dof], low, high), _level(now, k, low, high)
            by = None if not old or not new else 20.0 * float(np.log10(new / old))
            rows.append([dof, hertz(low, high),
                         *('Not over all of it' if each is None else f'{each:.4g} {said}'.rstrip()
                           for each in (old, new)),
                         '' if by is None else '0' if abs(by) < SAME_DB else f'{by:+.2f}'])
    size = 'rms' if isinstance(now, Psd) else 'largest level'
    return [*alone, *([v.table('Difference by band', (
        'Channel', 'Band', f'Revision {letters[0]}, {size}', f'Revision {letters[1]}, {size}',
        'Difference [dB]'), rows)] if rows else [])]


def _drawn(name: str, spec: Any, role: Any, records: list[int]) -> tuple[Any, list[dict]] | None:
    """The axes and the lines of one revision."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .ops_project import _curve
    from .ops_specify_sine import FREQUENCY, LEVEL
    from .waterfalls import axes

    if isinstance(spec, SineSweepSpecification):
        return (FREQUENCY, LEVEL), [
            v.series(f'{name}, {tone.name}, {spec.response_dof[k]}', role, tone.frequency,
                     tone.amplitude[:, k]) for tone in spec.tones for k in records]
    arrays = waterfall_arrays(spec, records, unit_system=hz.SI, exponents=False,
                              component='magnitude')
    if not arrays['drawn']:
        return None
    return axes(spec, arrays['drawn'][0], 'magnitude', arrays), [
        _curve(f'{name}, {spec.response_dof[record]}', role, spec, x, y, 'magnitude')
        for record, (x, y) in zip(arrays['drawn'], arrays['curves'], strict=True)]


def compared(project: Any, name: str, before: str = '') -> tuple[dict[str, Any] | None, list[dict]]:
    """What the issued revision `name` changes against another, the one before it where none is
    named (`report.revision_change.change_since`), and the views that show it: both on one axis, the
    difference by band, and it in words. (None, []) for a first revision."""
    from hertzforge.report.revision_change import change_between, change_since

    here, record = _issued(project, name, 'revision')
    if before:
        there, earlier = _issued(project, before, 'before')
        change = change_between(project, earlier, record)
    else:
        change = change_since(project, record)
        if change is None:
            return None, []
        before = _before(project, record) or ''
        there = _issued(project, before, 'before')[0] if before else {}
    title = f'Revision {here["revision"]} against {change["before"]}'
    if there and there['specification'] != here['specification']:
        title = (f'{here["specification"]} revision {here["revision"]} against '
                 f'{there["specification"]} revision {there["revision"]}')
    reading = v.reading(title, [v.row('What changed', change['words'], None, 'info')])
    if not before:
        return change, [reading]
    was, now = project[before], project[name]
    letters = str(change['before']), str(here['revision'])
    views: list[dict] = []
    shared = [dof for dof in _autos(now) if dof in _autos(was)]
    if shared and type(was) is type(now):
        drawn = [_drawn(f'Revision {letter}', spec, role, [_autos(spec)[dof] for dof in shared])
                 for letter, spec, role in ((letters[0], was, 'other'),
                                            (letters[1], now, 'reference'))]
        if all(drawn):
            ((axes_of, old), (_same, new)) = drawn          # type: ignore[misc]
            views.append(v.spectrum(title, *axes_of, [*old, *new], link='frequency' if isinstance(
                now, (Psd, ShockSpecification, SineSweepSpecification)) else None))
    return change, [reading, *views, *_by_band(was, now, letters)]


@nothing_changes()
def compare_revisions(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compare_revisions`: any two issued revisions, or one and the one before it."""
    if params['before'] == params['revision']:
        raise refused('choose two revisions: a revision does not differ from itself',
                      detail=of_param('before'))
    with core_refusals():
        change, views = compared(project, params['revision'], params['before'])
        if change is None:
            raise Needs(f'{params["revision"]} is a first revision, with none before it: choose '
                        'the one to compare it with', 'before')
    return views


OPERATIONS = (
    Operation(
        id=COMPARE, title='Compare Revisions', workspace='specify',
        summary='Two issued revisions of a specification on one axis, the difference between them '
                'in decibels band by band, and the change of the overall level, of the time on '
                'test, of the number of shocks or sweeps and of the controls. Nothing is changed.',
        params=(Param('revision', 'Revision', 'enum', options_from=_KINDS, issued=True),
                Param('before', 'Against, blank for the revision before it', 'enum', default='',
                      options_from=_KINDS, issued=True)),
        outputs=('reading', 'spectrum', 'table'), run=compare_revisions),
)
