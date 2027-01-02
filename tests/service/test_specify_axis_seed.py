"""A Random test seeded from one axis of a component is set to the control that goes with the way the
axis was taken. The records are simulated."""

from __future__ import annotations

import pytest

from hertzforge.core.data import Specification
from hertzforge.io import seeds

from .specify_states import done
from .test_specify_component_test import level
from .test_specify_single_axis import _flown, derivation, flown, single, still_said, taken  # noqa: F401


def specified(p, sources, name):
    """A profile with a margin over the limit of these records, in one derivation."""
    where = {'derivation': name, 'keep': True}
    (limit,) = done(p, 'combine_sources', source=sources[0], more='\n'.join(sources[1:]),
                    statistic='envelope', **where)
    (profile,) = done(p, 'shape_profile', limit=limit, max_breakpoints=5, **where)
    return done(p, 'add_margin', specification=profile, margin_db=3.0, reason='ours', derivation=name)[0]


def seeded(p, name):
    """(how the control channels combine, or None; what the seed says of it)."""
    part = seeds.seed(p, name, 'random')
    held = [each['value'] for each in part['sets'] if each['path'] == 'control.composite']
    return (held or [None])[0], ' '.join(part['notes']), part


@pytest.mark.parametrize(('way', 'mode', 'words'), [
    ('envelope', 'max', 'control on the maximum of the interface points'),
    ('average', 'weighted_avg', 'control on the average of the interface points'),
    ('reference_point', None, 'name that channel alone as the control')])
def test_the_control_is_the_one_that_goes_with_the_way(flown, way, mode, words):  # noqa: F811
    single(flown, axes='Z', way=way)
    name = specified(flown, list(taken(flown, 'Z').values()), derivation(flown, 'Z'))
    got, said, part = seeded(flown, name)
    assert got == mode and words in said
    lines = [each for each in seeds.shown(part, flown) if each['path'] == 'control.composite']
    assert [each['lines'] for each in lines] == ([] if mode is None else [
        ['Highest channel' if mode == 'max' else 'Weighted average']])
    # the sheet says so only where the seed does it
    assert ('seeded from the specification is set to' in still_said(flown, 'Z')[0].details['sheet']) \
        == (mode is not None)


def test_ways_that_go_with_two_controls_set_neither(flown):  # noqa: F811
    made = [done(flown, 'take_axis', source=source, component='Box', axis='Z', way=way,
                 derivation='Record')[0]
            for source, way in (('Table at Box', 'envelope'), ('Run 2 at Box', 'average'))]
    got, said, _part = seeded(flown, specified(flown, made, 'Record'))
    assert got is None and 'choose how the control channels combine' in said


def test_a_level_that_is_of_no_axis_says_nothing_of_the_control(flown):  # noqa: F811
    single(flown, axes='Z')
    flown.add('Typed', level(0.04, ['Z+'], kind=Specification))
    got, said, _part = seeded(flown, 'Typed')
    assert got is None and 'control' not in said
