"""Response Limits: a ceiling at a point whose response a test must not pass, or a level a point is
only watched against, from the records at that point by the limit statistics a reference has.

The levels are an object of their own, an autospectrum for each point, so that the test requirement
of a report can name it as the profile of a limit channel (`core.requirement.LimitChannel`) once the
test has run. Nothing enforces them before that, and the step says so."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from hertzforge.core import reference_matrix as rm
from hertzforge.core.data import Psd
from hertzforge.core.environment import ROUTE_MARKS, how_mapped
from hertzforge.core.ranges import hertz
from hertzforge.core.specify_findings import first_few
from hertzforge.units import si_factor

from . import band_ends, stated_band
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Param
from .made_names import of_several
from .ops_environment import INSIDE, step_of
from .protocol import bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

LIMITS = 'project.response_limits'
NOT_ENFORCED = ('No test module reads these levels: a ceiling is not held in the test, and is reported '
                'after the run, as a watched level is. Name this object as the profile of a limit '
                'channel in the report\'s test requirement')

CEILING = Param('limited', 'Points with a ceiling (DOFs, one to a line)', 'string', default='',
                multiline=True, required_when='no point is watched', offers=f'{mimo.FIRST.name}.dofs')
WATCHED = Param('watched', 'Points only watched (DOFs, one to a line)', 'string', default='',
                multiline=True, required_when='no point has a ceiling',
                offers=f'{mimo.FIRST.name}.dofs')
HELD = {'limited': 'Ceiling', 'watched': 'Watched'}
#: the name a record keeps an rms under, which says its unit to the report
RMS_IN = {'acceleration': 'rms_m_per_s2', 'velocity': 'rms_m_per_s', 'displacement': 'rms_m',
          'force': 'rms_n'}


def _points(params: Mapping[str, Any], channels: Sequence[str]) -> dict[str, str]:
    """{channel: how it is held}, in the order named."""
    out: dict[str, str] = {}
    for name, held in HELD.items():
        for dof in mimo._lines(str(params[name]).replace(',', '\n')):
            if dof in out:
                raise bad_request(f'{dof} is named twice: a point has a ceiling or is watched',
                                  of_param(name))
            if dof not in channels:
                raise bad_request(f'the records do not have {dof}; they have '
                                  f'{first_few(list(channels))}', of_param(name))
            out[dof] = held
    if not out:
        raise bad_request('name the points: those with a ceiling, or those only watched',
                          of_param('limited', 'watched'))
    return out


def _whose(project: Any, names: Sequence[str]) -> str:
    """Whose data the levels are of, in words."""
    how = list(dict.fromkeys(said for name in names if (said := how_mapped(project[name]))))
    if not how:
        return 'the records at the point'
    return 'the system\'s records, ' + '; '.join(
        said if said.startswith(ROUTE_MARKS) else 'mapped through mode shapes' for said in how)


def response_limits(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.response_limits`: the limit of the records at each point named, as a ceiling or a
    watched level."""
    params, joined = mimo._with_events(project, params)
    names = mimo._sources(project, params)
    whole, told, _left = mimo._with_terms(project, type(params)(
        {**params, 'weights': '', 'averages': ''}, params.given), names, False)
    whole, from_stated = stated_band.filled_in(project, whole, names)
    params = type(params)({key: value for key, value in whole.items()
                           if key not in ('weights', 'averages')}, whole.given)
    with step_of(project, LIMITS, params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        with core_refusals():
            # a limit of the levels rests on no count of averages, and a record may not say its own
            records, notes = mimo._records(project, {
                **params, 'weights': '', 'averages': ', '.join(['1'] * len(names))})
            held = _points(params, records[0].channels)
            at = [records[0].channels.index(dof) for dof in held]
            if any(each.channels != records[0].channels for each in records):
                raise refused('the matrices are not all at the same points: name those that are',
                              detail=of_param('source', 'more'))
            combined = rm.combine([replace(each, matrix=each.matrix[:, at][:, :, at],
                                           channels=tuple(held),
                                           unit=tuple(each.unit[k] for k in at))
                                   for each in records],
                                  mimo._band(params, records))
            levels, rows, _settings, _said = rm.limit_levels(**mimo._limit_rule(params))(combined)
            unit = si_factor(mimo.UNITS[params['quantity']])
            made = Psd(combined.frequencies, levels.T * unit ** 2, response_dof=list(held),
                       ordinate_dim=f'{params["quantity"]}**2/frequency')
            made.source = combined.source
            made = mimo._marked(project, made, names)
        added = mimo._added(project, of_several(project, names, 'Response Limits',
                                                params['derivation']), made, names[0])
        step.produced.append(added)
        step.note = NOT_ENFORCED
        whose = _whose(project, names)
        f = combined.frequencies
        said = {dof: {'held': held[dof], RMS_IN[params['quantity']]: row['rms'] * unit,
                      'limit': row['limit'],
                      'whose': whose} for dof, row in zip(held, rows, strict=True)}
        findings = [*band_ends.shared(project, names)[1], *mimo._of_mapped(project, names),
                    *mimo._stated_for_many('limit_rebuild', params, records)]
        notes = [*notes, *joined, *told, *from_stated, NOT_ENFORCED]
        mimo._quality(step, findings, notes, names[0], records, mimo._adders(params, len(names)),
                      response_limits=said)
    unit_said = mimo.UNITS[params['quantity']]
    return [v.reading(added, [
        *mimo._made_row(project, added, names), *mimo._rests_on(project, names),
        v.row('Whose data', whose, None, 'info'),
        v.row('In the test', NOT_ENFORCED, None, 'warn')]),
        v.table('Points', ('Point', 'Held As', f'Rms [{unit_said}]', 'Limit', 'Band'),
                [[dof, held[dof], f'{row["rms"]:.4g}', row['limit'],
                  hertz(float(f[0]), float(f[-1]))] for dof, row in zip(held, rows, strict=True)]),
        *mimo._said(findings, [each for each in notes if each != NOT_ENFORCED])]


OPERATIONS = all_whole((
    Operation(
        id=LIMITS, title='Response Limits', workspace='specify',
        summary='A ceiling at a point whose response a test must not pass, or a level a point is only '
                'watched against, from the records at that point by the limit statistics a reference '
                'has. For a component they are the system\'s records as its map took them there, and '
                'say so. ' + NOT_ENFORCED + '.',
        params=(mimo.FIRST, mimo.MORE, mimo.COMBINE_EVENTS, CEILING, WATCHED, mimo.QUANTITY,
                mimo.ADDERS, mimo.LOW, mimo.HIGH, *mimo._LIMIT, INSIDE),
        outputs=('reading', 'table'), run=response_limits, previews=True,
        preview_reads=mimo.preview_reads),
))
