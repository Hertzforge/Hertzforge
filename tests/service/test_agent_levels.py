"""Every method and operation the analysis service serves is classed by the level an agent
client needs for it, and anything unclassed is refused to agents (`agent_levels`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from hertzforge.recipes.service import RECIPE_METHODS
from hertzforge.service import (
    agent_levels,
    article_models,
    drive_files,
    fitting,
    reports,
    run_files,
    run_logs,
    table_files,
)
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, PROJECT_METHODS

#: the methods `Connection.answer` answers by name, beside its tables of methods
SINGLE = ('catalog.list', 'op.cancel', 'op.run', 'files.choose', 'units.system')


def served_methods() -> set[str]:
    return {*SINGLE, *PROJECT_METHODS, *reports.REPORT_METHODS, *run_logs.RUN_LOG_METHODS,
            *run_files.RUN_METHODS, *table_files.TABLE_METHODS, *drive_files.DRIVE_METHODS,
            *article_models.ARTICLE_MODEL_METHODS,
            *fitting.FIT_METHODS, *RECIPE_METHODS}


def test_every_served_operation_is_classed():
    served = {op.id for op in OPERATIONS}
    assert served - set(agent_levels.OPERATIONS) == set(), (
        'an operation is served that no level classes; add it to agent_levels.OPERATIONS')
    assert set(agent_levels.OPERATIONS) - served == set(), 'a classed operation is not served'


def test_every_served_method_is_classed():
    assert served_methods() == set(agent_levels.METHODS)


def test_the_levels_are_levels():
    allowed = {None, *agent_levels.NAMES}
    assert set(agent_levels.METHODS.values()) <= allowed
    assert set(agent_levels.OPERATIONS.values()) <= allowed
    # nothing on the analysis side needs Run: that level is the control service's to use
    assert agent_levels.RUN not in {*agent_levels.METHODS.values(),
                                    *agent_levels.OPERATIONS.values()}


def test_an_operation_that_writes_a_file_needs_prepare():
    for op in ('project.save_as', 'project.export_state_space', 'project.export_report_template',
               'project.truncate_rattlesnake_file', 'project.reports_from_runs'):
        assert agent_levels.level_of('op.run', {'op': op}) == agent_levels.PREPARE
    assert agent_levels.level_of('op.run', {'op': 'project.rigid_body_check'}) == \
        agent_levels.PLAN


@pytest.mark.parametrize('method, params', [
    ('project.brand_new', {}),
    ('op.run', {'op': 'project.not_an_operation'}),
    ('op.run', {}),
    ('op.run', 'not an object'),
])
def test_anything_unclassed_is_refused(method, params):
    with pytest.raises(ProtocolError) as refused:
        agent_levels.admit(agent_levels.RUN, 'agent', method, params)
    assert refused.value.code == 'refused' and 'not open to agents' in refused.value.message


def test_a_level_below_the_methods_is_refused_and_one_at_it_is_not():
    with pytest.raises(ProtocolError, match='needs level 2'):
        agent_levels.admit(agent_levels.PLAN, 'a', 'recipe.save', {})
    agent_levels.admit(agent_levels.PREPARE, 'a', 'recipe.save', {})
    agent_levels.admit(agent_levels.PLAN, 'a', 'recipe.run', {})
    with pytest.raises(ProtocolError, match="a person's alone"):
        agent_levels.admit(agent_levels.RUN, 'a', 'runs.delete', {})


OBSERVED = sorted(op for op, level in agent_levels.OPERATIONS.items()
                  if level == agent_levels.OBSERVE)


@pytest.mark.parametrize('op', OBSERVED)
def test_an_observe_operation_runs_at_observe(op):
    """As the guide's table of levels says, with the seat or without it, since it only reads."""
    given = {'op': op, 'params': {}}
    for holds in (True, False, None):
        agent_levels.admit(agent_levels.OBSERVE, 'a', 'op.run', given, holds)
    served = next(each for each in OPERATIONS if each.id == op)
    assert not served.edits


def test_every_observe_operation_is_in_the_guide():
    guide = (Path(__file__).parents[2] / 'docs' / 'specify-agents.md').read_text('utf-8')
    row = next(line for line in guide.splitlines() if line.startswith('| 0 Observe'))
    assert OBSERVED and [each.title for each in OPERATIONS
                         if each.id in OBSERVED and each.title not in row] == []


def test_an_operation_over_observe_is_refused_at_observe():
    for op, level in agent_levels.OPERATIONS.items():
        if level != agent_levels.OBSERVE:
            with pytest.raises(ProtocolError):
                agent_levels.admit(agent_levels.OBSERVE, 'a', 'op.run', {'op': op, 'params': {}})
