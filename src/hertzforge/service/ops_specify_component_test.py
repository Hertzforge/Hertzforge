"""Compare Component Test with Field: the response a component's test would give at its response points,
predicted through the component on its fixture, beside the field mapped there (`core.component_test`).

It changes nothing. As a step of a derivation it holds what it found, so the sheet can say it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hertzforge.core import component_test as ct
from hertzforge.core.canonical import text
from hertzforge.core.component_reference import filled, shaped_over
from hertzforge.core.data import HARDWARE
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment, marks_of
from hertzforge.core.ranges import hertz, lasting
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import Needs
from hertzforge.units import si_factor

from . import ops_specify_mimo as mimo
from . import station_limits
from . import views as v
from .descriptors import Operation, Param
from .ops_environment import INSIDE, step_of
from .protocol import bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

COMPARE = ct.COMPARES
SPEC = Param('specification', 'Specification of the component\'s test', 'enum',
             options_from='objects:specification|psd')
MORE = Param('more', 'With, one to a line (the tests along the other axes, run one after another)', 'string',
             default='', multiline=True)
FRFS = Param('frfs', 'FRFs of the component on its fixture, from its base or the shakers', 'enum',
             options_from='objects:frf')
FIELD = Param('field', 'Field level at its response points (Response Limits, or a mapped record)', 'enum',
              options_from='objects:psd|specification')
POINTS = Param('points', 'Response points (DOFs, one to a line; blank: every one both have)', 'string',
               default='', multiline=True, offers='field.dofs')
EXPONENT = Param('exponent', 'Fatigue exponent, on the rms', 'number', min=1.0, max=50.0, step=0.5)
TEST = Param('test_seconds', 'Time on each test (0: its own)', 'number', default=0.0, unit='s', min=0.0)
SERVICE = Param('service_seconds', 'Time in service (0: what the environment records)', 'number',
                default=0.0, unit='s', min=0.0)
#: the curves drawn, of the points furthest from the field
DRAWN = 4


def _names(project: Any, params: Mapping[str, Any]) -> list[str]:
    """The tests named, each once."""
    names = [params['specification'], *mimo._lines(text(params['more']))]
    for name in names[1:]:
        if name not in project or type(project[name]).__name__ not in ('Specification', 'Psd'):
            raise bad_request(f'{name!r} is no random specification of the project', of_param('more'))
    return mimo._named_once(names)


def _in_service(project: Any, names: Sequence[str], typed: float, seconds: float) -> tuple[float, str]:
    """(seconds the field level stands for, what says so): what was typed, or the time in service of the
    event the first test is for, or as long as the longest test."""
    if typed:
        return typed, f'Time in service: {lasting(typed)}, as typed'
    for record in project.values():
        if not isinstance(record, DerivationRecord) or not any(
                record.aliases.get(entry['name'], entry['name']) == names[0]
                for step in record.steps for entry in step['produced']):
            continue
        life = project.get(record.aliases.get(record.environment, record.environment))
        event = None if not isinstance(life, Environment) else next(
            (each for each in life.events if each['name'] == record.event), None)
        if event is not None and event.get('duration_s'):
            whole = float(event['duration_s']) * int(event.get('occurrences') or 1)
            return whole, f'Time in service: {lasting(whole)}, that of {record.event} in {record.environment}'
    return seconds, (f'Nothing says how long the field lasts, so it is taken to last as long as the longest '
                     f'test, {lasting(seconds)}. Type it in {SERVICE.called}')


def _of_frfs(project: Any, name: str) -> str:
    """What the FRFs are, in words: a model's, simulated, measured, or not said."""
    if marks_of(project[name])['predicted']:
        return f'{name}, a model\'s prediction'
    if mimo.rests_on_simulated(project, name):
        return f'{name}, which is simulated'
    return f'{name}, measured on the component on its fixture' if getattr(
        project[name], 'source', None) == HARDWARE else f'{name}, whose origin is not stated'


def _points(params: Mapping[str, Any], heard: Sequence[str], field: str, held: Sequence[str]) -> list[str]:
    typed = mimo._lines(text(params['points']).replace(',', '\n'))
    if not typed:
        both = [each for each in held if each in heard]
        if not both:
            raise Needs(f'{field} has a level at {first_few(list(held), "points") or "no point"}, and '
                        f'{params["frfs"]} a response at {first_few(list(heard), "points")}: they have none in '
                        'common. Give a field level at the response points of the component', 'field')
        return both
    for each in typed:
        for where, there in ((params['frfs'], heard), (field, held)):
            if each not in there:
                raise bad_request(f'{where} has nothing at {each}; it has {first_few(list(there), "points")}',
                                  of_param('points'))
    return list(dict.fromkeys(typed))


def compare_component_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compare_component_test`: each test through the component on its fixture, the largest and
    the summed damage of them beside the field at each response point."""
    with core_refusals():
        names = _names(project, params)
        text(params['points'])
    frfs, field = params['frfs'], params['field']
    with step_of(project, COMPARE, params, 'check_issue', {
            'specification': names[:1], 'more': names[1:], 'frfs': [frfs], 'field': [field]}) as step:
        with core_refusals():
            times = [station_limits.runs_for(project, each, params['test_seconds'], params['derivation'])
                     for each in names]
            tests = [ct.predict(project[frfs], frfs, project[each], each, seconds)
                     for each, (seconds, _said) in zip(names, times, strict=True)]
            points = _points(params, tests[0].points, field, ct.levels_of(project[field]))
            service, lasts = _in_service(project, names, params['service_seconds'],
                                         max(each.seconds for each in tests))
            rows = ct.beside(tests, project[field], points, service, params['exponent'])
            if not rows:
                raise refused(f'the tests and {field} have no two lines in common, so nothing can be '
                              'compared; give the FRFs lines in the band of both', detail=of_param('field'))
            of = _of_frfs(project, frfs)
            past = ct.above(tests, project[field], points)
            found = [*ct.findings(rows, tests, names[0], field, frfs, of, service, params['exponent'], past),
                     *_notches(project, names, frfs)]
        notes = [*(ct.above_said(f'{field} at {first_few(each["points"], "points")}', each) for each in past),
                 *dict.fromkeys(note for test in tests for note in test.notes), lasts,
                 *(said.replace('The peaks are read over', f'{name} is taken to last')
                   for name, (_seconds, said) in zip(names, times, strict=True) if said)]
        verdict = _verdict(rows, found, len(names))
        step.note = f'{verdict}.'
        mimo._quality(step, found, notes, names[0], component_test={
            'tests': names, 'field': field, 'frfs': frfs, 'from': of, 'exponent': params['exponent'],
            'service_seconds': service, 'test_seconds': [each.seconds for each in tests],
            **({'above': past} if past else {}),
            'bands': [{'point': each.point, 'low': each.low, 'high': each.high, 'each_db': dict(each.each),
                       'largest_db': each.largest, 'largest': each.which, 'damage_db': each.damage}
                      for each in rows]})
    return [v.reading('Component Test and Field', [
        v.row('Verdict', verdict, None, 'warn' if found else 'info'),
        v.row('Predicted from', of, None, 'warn' if of.endswith(('prediction', 'simulated')) else 'info'),
        *(v.row(test.name, f'{test.how}, {lasting(test.seconds)}', None, 'info') for test in tests),
        v.row('How it is read', (f'The power in each band. Damage is the level that over {lasting(service)} in '
                                 f'service does the damage of {"every test" if len(names) > 1 else "the test"}, '
                                 f'with an exponent of {params["exponent"]:g}. Said past {ct.APART_DB:g} dB '
                                 'either way, this project\'s own size'), None, 'info')]),
        _table(rows, names), *_curves(project, tests, field, points, rows), *mimo._said(found, notes)]


def _notches(project: Any, names: Sequence[str], frfs: str) -> list[SpecifyFinding]:
    """Where the profile behind a single-axis test is over its limit at a resonance the FRFs show."""
    out = []
    for name in names:
        channels, pair = set(map(str, project[name].response_dof)), shaped_over(project, name)
        if pair is None or len(channels) != 1:
            continue
        profile, limit = pair
        out += filled(project[profile], project[limit], limit,
                      ct.resonances(project[frfs], next(iter(channels))), f'read from {frfs}')
    return out


def _verdict(rows: Sequence[ct.Beside], found: Sequence[SpecifyFinding], many: int) -> str:
    what = 'The tests' if many > 1 else 'The test'
    found = [each for each in found if each.channel_name]
    if not found:
        return f'{what} came within {ct.APART_DB:g} dB of the field in every band at every point compared'
    return (f'{what} came more than {ct.APART_DB:g} dB from the field at '
            f'{first_few([each.channel_name for each in found], "points")}')


def _table(rows: Sequence[ct.Beside], names: Sequence[str]) -> dict:
    several = len(names) > 1
    return v.table('Over the Field, by Point and Band', (
        'Point', 'Band', *(f'{name} [dB]' for name in names),
        *(['Largest [dB]'] if several else []), 'Damage [dB]', 'Highest Line [dB]', 'At'), [
        [each.point, hertz(each.low, each.high),
         *(_signed(each.each[name]) if name in each.each else 'Not tested' for name in names),
         *([_signed(each.largest)] if several else []), _signed(each.damage), _signed(each.peak_db),
         hertz(each.peak_hz)] for each in rows])


def _signed(value: float) -> str:
    return f'{value + 0.0:+.1f}' if abs(value) < float('inf') else 'None'


def _curves(project: Any, tests: Sequence[ct.Predicted], field: str, points: Sequence[str],
            rows: Sequence[ct.Beside]) -> list[dict]:
    """The level of each test and of the field at the points furthest apart."""
    from hertzforge.core.signals import _level_at

    unit = si_factor(mimo.UNITS['acceleration']) ** 2
    far = {point: max((max(abs(each.over), abs(each.under)) for each in rows if each.point == point),
                      default=-1.0) for point in points}
    out = []
    for point in sorted(points, key=lambda each: -far[each])[:DRAWN]:
        if far[point] < 0.0:
            continue
        f = ct.every_line(tests)
        level = _level_at(project[field], ct._record(project[field], point), f)
        out.append(v.spectrum(
            f'Response at {point}', mimo.FREQUENCY, v.axis('Level', 'g²/Hz', 'log'),
            [v.drawable(field, 'reference', f, level / unit, positive=True, x_above_zero=True),
             *(v.drawable(test.name, 'measured', test.frequency,
                          test.levels[:, test.points.index(point)] / unit, positive=True, x_above_zero=True)
               for test in tests)], link='frequency'))
    return out


OPERATIONS = all_whole((
    Operation(
        id=COMPARE, title='Compare Component Test with Field', workspace='specify',
        summary='What a component\'s test would do at its own response points, before it is run: each '
                'specification goes through FRFs of the component on its test fixture, from the motion of '
                'the base or from the shakers, and the response is set beside the field level mapped to '
                'the point, by band. For single-axis tests run one after another it takes the largest of '
                'them and the damage of all of them. It is a prediction, open loop, and as good as the '
                'FRFs: measured ones hold for the level they were measured at, and a model\'s are a '
                'model\'s. It changes nothing.',
        params=(SPEC, MORE, FRFS, FIELD, POINTS, EXPONENT, TEST, SERVICE, INSIDE),
        outputs=('reading', 'table', 'spectrum'), run=compare_component_test, previews=True,
        preview_reads=mimo.preview_reads),
))
