"""Check and issue: what is still open in a derivation, whether a station can run what it made,
and an issued specification taken to the module that runs it.

Every operation here only looks. None writes a step, changes an object or sets anything up: a
check gives findings and no refusal, and what an issued specification fills of a module's setup
is what that module's own seed gives (`io.seeds`), which its screen puts into a draft once the
operator has seen it."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from hertzforge.core.data import SIM, Specification
from hertzforge.core.derivation import DerivationRecord, open_findings
from hertzforge.core.environment import Environment
from hertzforge.core.specify_check import QUANTITIES, check_station, from_drives, from_limits
from hertzforge.core.specify_findings import SEVERITIES, SpecifyFinding

from . import display_units
from . import views as v
from .descriptors import Operation, Option, Param
from .ops_environment import DERIVATION, STAGE_LABELS
from .ops_sine_shock import STROKE_RATINGS
from .protocol import refused, refusing

STATUS = {'blocks': 'fail', 'look': 'warn', 'note': 'info'}


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def list_findings(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.open_findings`: everything open in a derivation, a row each in the order of the
    stages, with how much it matters and what clears it (`core.derivation.open_findings`)."""
    name = params['derivation']
    record: DerivationRecord = project[name]
    life = project.get(record.aliases.get(record.environment, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    found = open_findings(project, record, life, event)
    blocks = sum(1 for each in found if each.severity == 'blocks')
    rows = [[STAGE_LABELS[each.stage], SEVERITIES[each.severity], each.finding, each.effect,
             each.action + ('' if each.accepts else '; accepting it does not settle it'),
             'Yes' if each.accepts else 'No'] for each in found]
    return [v.reading(f'{name}, {record.describe()}', [
                v.row('Can be issued', 'It is issued' if record.frozen and not found else
                      f'No: {blocks} finding{"s" * (blocks != 1)} to settle first' if blocks
                      else 'Nothing found stands in the way', None, 'fail' if blocks else 'pass'),
                v.row('Open findings', str(len(found)), None, 'info')]),
            v.table('Open findings', ('Stage', 'Matters', 'Finding', 'Effect', 'What clears it',
                                      'Can be accepted'), rows)]


# ---- feasibility ----------------------------------------------------------------------------

CHECKED = Param('specification', 'Specification', 'enum',
                options_from='objects:specification|shock_specification|'
                             'transient_specification|sine_sweep_specification')
ACCELERATION = Param('acceleration', 'Acceleration, 0 for none', 'number', default=0.0, min=0.0,
                     unit='m/s²', quantity='acceleration')
RUNS_FOR = Param('duration', 'Duration', 'number', default=60.0, unit='s', min=1.0, step=10.0)
TONES = Param('tones', 'Tones, blank for those made with it', 'enum', default='',
              options_from='objects:sine_sweep_specification')
FRF = Param('frf', 'FRF from the drives, blank for none', 'enum', default='',
            options_from='objects:frf')
DRIVE_LIMIT = Param('drive_limit', 'Drive limit, 0 for none', 'number', default=0.0, min=0.0,
                    step=1.0)
TRANSMISSIBILITY = Param('transmissibility', 'Transmissibility, blank for none', 'enum',
                         default='', options_from='objects:frf')
PROFILES = Param('profiles', 'Limit profiles, blank for the specification\'s own', 'enum',
                 default='', options_from='objects:specification|psd')

_DIMENSION = {'acceleration': 'acceleration', 'velocity': 'velocity', 'displacement': 'length',
              'force': 'force'}


def _finding_rows(found: Sequence[SpecifyFinding]) -> list[dict]:
    return [v.row(each.title, each.describe(), None, STATUS[each.severity]) for each in found]


def check_feasibility(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.check_feasibility`: a specification's peak acceleration, velocity, travel and
    force against the limits typed for a station (`core.specify_check.check_station`), and, with
    an FRF or a transmissibility, its drives and its notches. Nothing is changed or recorded,
    and a limit exceeded is a finding."""
    from hertzforge.core.drive_prediction import predict_drives
    from hertzforge.core.limit_prediction import predict_limits
    from hertzforge.core.shaker import ShakerRating
    from hertzforge.core.stroke import amount
    from hertzforge.io.seeds import tones_with

    name = params['specification']
    spec = project[name]
    rating = refusing(lambda: ShakerRating(
        **{param.name: params[param.name] or None for param in STROKE_RATINGS}))
    density = isinstance(spec, Specification)
    tones = params['tones'] or (tones_with(project, name) if density else None)
    if tones and not density:
        raise refused(f'{name} is not a random specification, so no tones run with it')
    checked = refusing(lambda: check_station(
        spec, rating=rating, acceleration=params['acceleration'] or None,
        duration=params['duration'], tones=project[tones] if tones else None))
    us = display_units.words_system()
    found, said = list(checked.findings), list(checked.notes)
    if getattr(spec, 'source', None) == SIM:
        said.append('The specification rests on simulated data.')
    if tones:
        said.append(f'The tones are those of {tones}.')
    for wanted, how in (('frf', lambda frf: from_drives(predict_drives(
            frf, spec, shakers=None if rating == ShakerRating() else rating,
            drive_limit=params['drive_limit'] or None, duration=params['duration']))),
                        ('transmissibility', lambda frf: from_limits(predict_limits(
            frf, spec, project[params['profiles']] if params['profiles'] else None)))):
        if not params[wanted]:
            continue
        if not density:
            found.append(SpecifyFinding.of('cannot_check', effect=(
                f'{params[wanted]} predicts a random specification\'s '
                f'{"drives" if wanted == "frf" else "notches"} and no other\'s')))
            continue
        try:
            found += how(project[params[wanted]])
        except ValueError as error:
            found.append(SpecifyFinding.of('cannot_check', effect=f'{params[wanted]}: {error}'))
    over = any(each.kind != 'cannot_check' for each in found)
    missing = any(each.kind == 'cannot_check' for each in found)
    verdict = ('Over a limit, or short of the target' if over else
               'Not all of it could be checked' if missing else 'Within every limit given')
    rows = []
    for each in checked.peaks:
        value, limit, dim = each['value'], each['limit'], _DIMENSION[each['quantity']]
        rows.append([each['channel'], QUANTITIES[each['quantity']][0],
                     'Cannot check' if value is None else amount(value, dim, us),
                     'None given' if limit is None else amount(limit, dim, us),
                     '' if value is None or limit is None else f'{100.0 * value / limit:.0f} %',
                     {True: 'Within', False: 'Over', None: 'Cannot check'}[each['within']]])
    return [v.reading(f'Feasibility of {name}', [
                v.row('Verdict', verdict, None, 'fail' if over else 'warn' if missing else 'pass'),
                *_finding_rows(found), *v.notes(said)]),
            v.table(f'What {name} asks of the station',
                    ('Channel', 'Quantity', 'Asked', 'Limit', 'Of the limit', 'Verdict'), rows)]


# ---- an issued specification to the module that runs it -------------------------------------

#: each module a seed fills: its name on the screens, and the kinds of object it takes
MODULES = {
    'random': ('Random', 'specification'),
    'sine': ('Sine', 'sine_sweep_specification'),
    'srs': ('SRS', 'shock_specification'),
    'classical_shock': ('Classical Shock', 'transient_specification'),
    'twr': ('TWR', 'transient_specification'),
    'mixed': ('Mixed Mode', 'specification'),
    'mimo_random': ('MIMO Random', 'specification'),
}


def _issue_to(module: str) -> Any:
    """The run of the operation that takes an issued specification to `module`."""
    title = MODULES[module][0]

    def run(project: Any, params: dict[str, Any]) -> list[dict]:
        from hertzforge.io import seeds

        name = params['specification']
        issue = seeds.issue_of(project, name)
        if issue is None:
            raise refused(f'{name} is not issued; issue its derivation first')
        if issue['state']:
            raise refused(f'{name} is not as revision {issue["revision"]} issued it: '
                          + '; '.join(each[0].lower() + each[1:] for each in issue['state']))
        tones = None
        if module == 'mixed':
            tones = params['tones'] or seeds.tones_with(project, name)
        try:
            part = seeds.seed(project, name, module, channel=params.get('channel') or None,
                              record=params.get('record', 1) - 1,
                              units=params.get('units') or None, tones=tones)
        except seeds.SeedRefused as error:
            raise refused(str(error)) from None
        said = list(part['notes'])
        if module == 'mixed':
            said.append(f'the tones are those of {tones}' if tones else
                        'its derivation made and read no tones that are still as they were, so '
                        'this is the random alone')
        superseded = issue['latest'] != issue['revision']
        rows = [v.row('Issued as', f'Revision {issue["revision"]} of {issue["event"]}, from '
                                   f'{issue["environment"]}', None, 'info'),
                v.row('Now', f'Superseded by revision {issue["latest"]}' if superseded
                      else 'As issued', None, 'warn' if superseded else 'pass'),
                v.row('Fills', _sentence(part['origin']['fills']), None, 'info'),
                v.row('Next', f'Take {name} as the seed on the {title} screen, which shows every '
                              'change before its draft takes it', None, 'info'),
                *v.notes(said)]
        filled = [[each['path'], json.dumps(each['value'])] for each in part['sets']]
        filled += [[each['set'], f'{each["params"]["name"]}, stored by {each["method"]}']
                   for each in part['imports']]
        return [v.reading(f'{name} to {title}', rows),
                v.table(f'What it fills in {title}', ('Setting', 'Value'), filled),
                v.table('Limits the operator types', ('Setting', 'Value', 'What it is'),
                        [[each['path'], json.dumps(each['value']), each['words']]
                         for each in part['protective']])]

    run.__doc__ = (f'`project.issue_to_{module}`: what an issued specification fills of a '
                   f'{title} setup, as that module\'s seed gives it (`io.seeds.seed`), with the '
                   'revision and the hash of its derivation. Nothing is set up.')
    return run


CHANNEL = Param('channel', 'Channel, blank where all agree', 'string', default='')
RECORD = Param('record', 'Record', 'integer', default=1, min=1, step=1)
UNITS = Param('units', 'Control unit', 'enum', default='g', options=(
    Option('g', 'g'), Option('m/s^2', 'm/s²')))
_MORE = {'random': (CHANNEL,), 'srs': (CHANNEL,), 'classical_shock': (RECORD,),
         'twr': (RECORD, UNITS), 'mixed': (TONES, CHANNEL)}


def _to(module: str) -> Operation:
    title, kinds = MODULES[module]
    return Operation(
        id=f'project.issue_to_{module}', title=f'Issue to {title}', workspace='specify',
        summary=f'What an issued specification fills of a {title} setup, with its revision and '
                'the hash of its derivation. Nothing is set up here.',
        params=(Param('specification', 'Issued specification', 'enum',
                      options_from=f'objects:{kinds}'), *_MORE.get(module, ())),
        outputs=('reading', 'table'), run=_issue_to(module))


OPERATIONS = (
    Operation(
        id='project.open_findings', title='Open Findings', workspace='specify',
        summary='Everything still open in a derivation, stage by stage: how much each matters, '
                'what it would do and what clears it.',
        params=(DERIVATION,), outputs=('reading', 'table'), run=list_findings),
    Operation(
        id='project.check_feasibility', title='Check Feasibility', workspace='specify',
        summary='A specification\'s peak acceleration, velocity, travel and force against a '
                'station\'s limits, and its drives and notches where an FRF is given. It says '
                'what it cannot check.',
        params=(CHECKED, ACCELERATION, *STROKE_RATINGS, RUNS_FOR, TONES, FRF, DRIVE_LIMIT,
                TRANSMISSIBILITY, PROFILES),
        outputs=('reading', 'table'), run=check_feasibility),
    *(_to(module) for module in MODULES),
)
