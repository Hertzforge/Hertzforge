"""The first thing every finding says to do can be done: an operation takes it, with the setting it
names, or accepting the finding by name is what does it."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.core.specify_findings import (
    ACCEPTING,
    ACTIONS,
    KINDS,
    TAKEN,
    SpecifyFinding,
)
from hertzforge.service.ops_environment import _life_now
from hertzforge.service.server import OPERATIONS

from . import specify_states as st

OPS = {op.id.partition('.')[2]: op for op in OPERATIONS}
(APPLIED,) = [param for param in OPS['apply_finding_action'].params if param.name == 'action']
#: what Apply Action does at Screen, from its own form
AT_SCREEN = {option.value for option in APPLIED.options}
#: every other action that is not accepting: the operation that does it and the settings it takes
#: there, a value where the action is one value and None where the person gives it
DONE_BY = {
    'replicate': ('replicate_shock', {}),
    'lengthen_test': ('damage_test', {'test_duration': None}),
    'carry_on': ('damage_test', {'span': 'extended'}),
    'reorder': ('add_margin', {'order': 'floor_first'}),
    'limit_fit_band': ('derive_table_reference', {'low': 20.0, 'high': 500.0}),
    'narrow_the_band': ('derive_reference_matrix', {'low': 20.0, 'high': 500.0}),
    'leave_free': ('derive_table_reference', {'state_x': 'free'}),
    'specify_resolved': ('derive_table_reference', {'state_x': 'free'}),
    'add_gauges': ('derive_table_reference', {'source': None, 'geometry': None}),
    'use_random_module': ('issue_to_mimo_random', {'specification': None}),
    'stop_model': ('expand_field', {'bands': None}),
    'map_first': ('expand_field', {'source': None, 'controls': None}),
    'use_another_station': ('check_feasibility', {'acceleration': None, 'force': None}),
}


def doing(kind):
    return KINDS[kind][1]


@pytest.mark.parametrize('kind', KINDS)
def test_the_first_action_of_every_finding_is_one_somebody_can_take(kind):
    action = doing(kind)
    if action in ACCEPTING or TAKEN.get(kind) == action or action in AT_SCREEN:
        return                                  # accepting it is asked below; Screen has its form
    assert action in DONE_BY, f'{ACTIONS[action]} No operation is named here that does it'
    op, settings = DONE_BY[action]
    taken = {param.name: param for param in OPS[op].params}
    assert set(settings) <= set(taken), op
    for name, value in settings.items():
        if taken[name].options and value is not None:
            assert value in {option.value for option in taken[name].options}


@pytest.mark.parametrize('kind', KINDS)
def test_every_finding_of_a_step_can_be_accepted_or_says_why_not(kind):
    project, names = st.state('random')
    given = SpecifyFinding.of(kind)
    project.append_step('Record', 'combine', 'any.combine', {}, {}, ['Flight 1'], [names['spec']],
                        quality=[{'record': 'Flight 1', 'findings': [given.as_dict()]}])
    record = project['Record']

    def waits():
        return [each for each in open_findings(project, record, *_life_now(project, record),
                                               names['spec'])
                if each.kind == kind and each.severity == 'blocks']

    before = waits()
    assert bool(before) == (given.severity == 'blocks')
    for each in before:
        assert each.accepts != bool(each.why_not), each.words
        if each.accepts:
            st.done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                    derivation='Record')
    assert not [each for each in waits() if each.accepts]


def test_no_action_is_said_to_be_done_that_no_finding_starts_with():
    assert set(DONE_BY) <= {doing(kind) for kind in KINDS} <= set(ACTIONS)
