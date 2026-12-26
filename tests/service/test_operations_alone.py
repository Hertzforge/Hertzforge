"""The operations that also record a step of a derivation, run with none named: each answers,
adds and refuses as it does in `tests/data/operations_alone.json`, for a person and for an agent.

That file is written by this one, never by hand, where an answer is meant to change; what it
changes there is what changed for a script or a page that runs these alone:

    PYTHONPATH=src python tests/service/test_operations_alone.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import Psd, Srs, TimeHistory
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

FROZEN = Path(__file__).parents[1] / 'data' / 'operations_alone.json'
OPS = {op.id.removeprefix('project.'): op for op in OPERATIONS}


def held() -> Project:
    """A project with measured spectra, simulated ones, shocks, a history and a table."""
    def psd(count, source=None):
        f = np.arange(20.0, 1001.0, 20.0)
        levels = np.array([1e-2 * (1 + 0.3 * k) * (1 + 3 / (1 + ((f - 200) / 30) ** 2))
                           for k in range(count)])
        out = Psd(f, levels, response_dof=['1Z+'] * count,
                  ordinate_dim=['acceleration**2/frequency'] * count)
        out.source = source
        return out

    project = Project('held')
    project.add('Few', psd(2))
    project.add('Many', psd(8))
    project.add('Simulated', psd(4, 'SIM'))
    f = np.geomspace(20, 2000, 40)
    project.add('Shocks', Srs(f, np.array([f * 9.8 * k for k in (1.0, 1.2, 1.5, 0.9)]),
                              response_dof=['1Z+'] * 4, ordinate_dim=['acceleration'] * 4,
                              ordinate_unit=['m/s**2'] * 4, q=10.0, kind='maximax'))
    t = np.arange(4096) / 2048.0
    project.add('Record', TimeHistory(t, np.sin(300 * t + 40 * t * t)[None],
                                      response_dof=['1Z+'], ordinate_dim=['acceleration'],
                                      ordinate_unit=['m/s**2']))
    run(project, 'new_channel_table', name='Table')
    run(project, 'add_channels', table='Table', count=1)
    for column, value in (('channel_type', 'acceleration'), ('node', '101'),
                          ('direction', 'Z+')):
        run(project, 'set_channel_cell', table='Table', row=1, column=column, value=value)
    return project


def run(project, name, /, **params):
    op = OPS[name]
    return op.run(project, op.resolve(
        params, {n: projects.kind_of(obj) for n, obj in project.items()},
        {n: projects.verbs_of(project, n) for n in project}))


SHEET = 'specification'
#: (operation, what it is asked); `SHEET` stands for a specification made first
CASES = {
    'derive, few records': ('derive_specification', {'source': 'Few'}),
    'derive, many records': ('derive_specification', {'source': 'Many', 'margin_db': 3.0}),
    'derive, under zero': ('derive_specification',
                           {'source': 'Many', 'margin_db': -3.0, 'records': '1-4'}),
    'derive, envelope': ('derive_specification', {'source': 'Many', 'statistic': 'envelope'}),
    'derive, refused': ('derive_specification',
                        {'source': 'Many', 'statistic': 'distribution_free'}),
    'derive, simulated': ('derive_specification', {'source': 'Simulated'}),
    'derive, shocks': ('derive_specification', {'source': 'Shocks'}),
    'limit, few records': ('field_limit', {'source': 'Few'}),
    'limit, many records': ('field_limit', {'source': 'Many', 'margin_db': 3.0}),
    'limit, shocks': ('field_limit', {'source': 'Shocks', 'statistic': 'envelope'}),
    'fatigue': ('fatigue', {'source': 'Many', 'test': 'Many', 'test_record': 2,
                            'duration': 100.0, 'test_duration': 50.0}),
    'fatigue, history': ('fatigue', {'source': 'Record'}),
    'create': ('create_specification', {'table': 'Table', 'rows': '1', 'name': 'Sheet'}),
    'edit': ('edit_specification', {SHEET: SHEET}),
    'set breakpoint': ('set_breakpoint',
                       {SHEET: SHEET, 'row': 1, 'column': 'frequency', 'value': '12'}),
    'add breakpoint': ('add_breakpoint', {SHEET: SHEET, 'frequency': 150.0}),
    'remove breakpoint': ('remove_breakpoint', {SHEET: SHEET, 'frequency': 150.0}),
    'scale': ('scale_specification', {SHEET: SHEET, 'decibels': -3.0}),
    'band edge': ('set_band_edge', {SHEET: SHEET, 'kind': 'warning', 'side': 'upper',
                                    'decibels': 2.0}),
}


def _short(value):
    """A view or an array as it is compared: numbers to six figures, a long list of them by its
    length and a few of them."""
    if isinstance(value, dict):
        return {str(k): _short(v) for k, v in value.items()}
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        if len(value) > 12 and all(isinstance(v, (int, float)) for v in value):
            return [len(value), *(_short(v) for v in value[::max(1, len(value) // 6)])]
        return [_short(v) for v in value]
    if isinstance(value, complex):
        return [_short(value.real), _short(value.imag)]
    if isinstance(value, (float, np.floating)):
        return float(f'{value:.6g}')
    return value if value is None or isinstance(value, (str, int, bool)) else str(value)


def asked(case: str) -> tuple[str, Project, dict]:
    """The operation of a case, the project it runs on and what it is asked."""
    name, params = CASES[case]
    project = held()
    if SHEET in params:
        run(project, 'create_specification', table='Table', rows='1', name='Sheet')
        run(project, 'add_breakpoint', specification='Sheet', frequency=150.0)
        params = {**params, SHEET: 'Sheet'}
        if name == 'add_breakpoint':
            params['frequency'] = 300.0
    return name, project, params


def answered(case: str) -> dict:
    """What one case gives: its views, and every object it added or changed, with its record."""
    name, project, params = asked(case)
    before = set(project)
    try:
        views = run(project, name, **params)
    except (ProtocolError, ValueError) as error:
        return {'refused': str(error)}
    made = {}
    for each in project:
        if each in before and each != params.get(SHEET):
            continue
        obj, record = project[each], project.provenance.get(each)
        made[each] = _short({
            'kind': projects.kind_of(obj), 'source': getattr(obj, 'source', None),
            'comment': list(obj.comment or ()), 'at': obj.abscissa,
            'levels': np.abs(obj.ordinate), 'operation': (record or {}).get('operation')})
    return json.loads(json.dumps({'views': _short(views), 'made': made}))


@pytest.mark.parametrize('case', CASES)
def test_an_operation_run_alone_answers_as_it_did(case):
    was = json.loads(FROZEN.read_text())[case]
    differs(answered(case), was, case)


def differs(got, was, where: str) -> None:
    """Fail at the first place two answers are not the same, numbers to five figures."""
    assert type(got) is type(was) or {type(got), type(was)} <= {int, float}, where
    if isinstance(was, dict):
        assert got.keys() == was.keys(), where
        for key in was:
            differs(got[key], was[key], f'{where}: {key}')
    elif isinstance(was, list):
        assert len(got) == len(was), where
        for k, pair in enumerate(zip(got, was, strict=True)):
            differs(*pair, f'{where}[{k}]')
    elif isinstance(was, float):
        assert got == pytest.approx(was, rel=1e-5, abs=1e-12), where
    else:
        assert got == was, where


@pytest.mark.parametrize('case', [
    'derive, few records', 'limit, few records', 'fatigue', 'create', 'edit', 'set breakpoint',
    'add breakpoint', 'remove breakpoint', 'scale', 'band edge'])
def test_an_agent_runs_an_operation_alone_as_a_person_does(case):
    from .test_specify_agents import ask

    name, project, params = asked(case)
    before = set(project)
    out = ask(project, 'helper', f'project.{name}', **params)
    assert out['views'] and not any(
        projects.kind_of(project[each]) == 'derivation_record' for each in project)
    assert {'create': {'Sheet'}}.get(case, set()) <= set(project) - before


if __name__ == '__main__':
    FROZEN.write_text(json.dumps({case: answered(case) for case in CASES}, indent=1) + '\n')
