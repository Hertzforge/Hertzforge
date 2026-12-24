"""The one finding type of the specification checks: what it refuses, and
that every check of the package speaks its vocabulary."""

from __future__ import annotations

import json

import pytest

from hertzforge.core.specify_findings import ACTIONS, KINDS, SpecifyFinding, suggest


def test_every_kind_offers_actions_that_exist():
    offered = set()
    for kind, (title, default, others, person) in KINDS.items():
        assert title
        assert default not in others
        offered |= {default, *others}
        assert SpecifyFinding.of(kind).person_only is person
    assert offered == set(ACTIONS), 'an action no kind offers, or one unknown'


def test_a_finding_that_says_two_things_is_refused():
    with pytest.raises(ValueError, match='unknown kind'):
        SpecifyFinding('odd', default_action='keep')
    with pytest.raises(ValueError, match='unknown kind'):
        SpecifyFinding.of('odd')
    with pytest.raises(ValueError, match='unknown action'):
        SpecifyFinding.of('gap', default_action='reject')
    with pytest.raises(ValueError, match='listed again'):
        SpecifyFinding.of('gap', actions=('mask',))
    with pytest.raises(ValueError, match='only a person'):
        SpecifyFinding.of('gap', default_action='review')


def test_where_is_any_combination_and_how_much_has_its_unit():
    whole = SpecifyFinding.of('unsteady', effect='It rises.')
    assert (whole.channel, whole.times, whole.bands) == (None, (), ())
    both = SpecifyFinding.of(
        'skew', record=1, record_name='run 2', channel=3, channel_name='4Z+',
        times=((0.5, 0.5),), bands=((100.0, 200.0),), measured=7.25,
        unit='degrees', measure='of phase at 200 Hz', limit=5.0,
        effect='Phase is wrong.')
    assert both.describe() == (
        'Skew between channels (run 2, 4Z+): 7.25 degrees of phase at 200 Hz, '
        'against 5. Phase is wrong.')
    back = SpecifyFinding.from_dict(json.loads(json.dumps(both.as_dict())))
    assert back == both


def test_a_default_chosen_for_one_finding_leaves_the_others_on_offer():
    found = SpecifyFinding.of('trend', default_action='high_pass')
    assert found.actions == ('detrend', 'keep')


def test_what_no_default_settles_is_a_persons():
    found = [SpecifyFinding.of('gap'), SpecifyFinding.of('net_velocity'),
             SpecifyFinding.of('peak_velocity')]
    plan = suggest(found)
    assert plan.actions == ('mask', 'reject_channel', 'review')
    assert [f.kind for f in plan.person] == ['net_velocity', 'peak_velocity']
