"""What a signed tailoring policy says of each class, and the older form of it."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from hertzforge.core.tailoring import Notch, TailoringPolicy
from hertzforge.core.tailoring_policy import (
    CLASSES,
    OLDER_FORMAT,
    POLICY_FORMAT,
    SECOND_FORMAT,
    STATES,
    TWO_PEOPLE,
)

AGREED = {'low': 250.0, 'high': 400.0, 'owner': 'B. Person', 'limit_channel': '102Z+',
          'deepest_db': 12.0, 'widest_octaves': 0.5, 'basis': 'The strength of the joint'}
OLDER = {'format': OLDER_FORMAT, 'by': 'A. Person', 'at': '2026-12-01T00:00:00+00:00',
         'deepest_db': 6.0, 'widest_octaves': 0.5, 'most': 2, 'never': [[20.0, 50.0]],
         'basis': 'Judgment'}


def notch(low, high, depth):
    return Notch(low, low, high, high, depth, (1,), (300.0,), '102Z+')


def whole():
    return TailoringPolicy('A. Person', basis='Agreed at the review', classes={
        'feasibility': {'state': 'without_person', 'gauges': ['101Z+', '111Z+'], 'drive_share': 0.8},
        'notches': {'state': 'without_person', 'bands': [AGREED], 'most': 3},
        'reference': {'state': 'without_person', 'bands': [{
            'low': 20.0, 'high': 2000.0, 'coherence': [0.0, 0.9], 'phase_deg': [-90.0, 90.0]}]},
        'reshape': {'state': 'with_person', 'gauges': ['102Z+'], 'bands': [
            {'low': 100.0, 'high': 500.0, 'up_db': 3.0, 'down_db': 6.0}]}})


def test_a_class_not_stated_permits_nothing():
    policy = TailoringPolicy('A. Person')
    assert {policy.state(name) for name in CLASSES} == {'not_allowed'}
    assert policy.refuses([notch(300.0, 310.0, 0.1)])
    # one class stated says nothing of the others
    one = TailoringPolicy('A. Person', classes={'reference': {'state': 'with_person'}})
    assert [name for name in CLASSES if one.state(name) != 'not_allowed'] == ['reference']
    shorthand = TailoringPolicy('A. Person', 6.0, 0.1)
    assert [name for name in CLASSES if shorthand.state(name) != 'not_allowed'] == ['notches']


@pytest.mark.parametrize('name, bounds', [
    ('feasibility', {'gauges': ['101Z+']}), ('notches', {'bands': [AGREED]}),
    ('reference', {'bands': []}), ('reshape', {'gauges': ['102Z+']})])
def test_bounds_without_whether_the_class_is_allowed_are_refused(name, bounds):
    with pytest.raises(ValueError, match='does not say whether it is allowed'):
        TailoringPolicy('A. Person', classes={name: bounds})


def test_a_policy_reads_back_what_it_permits_without_contradicting_itself():
    band = {**AGREED, 'low': 300.0, 'high': 600.0, 'deepest_db': 20.0}
    for given in (((), {}), ((0.0, 0.0), {})):
        policy = TailoringPolicy('A. Person', *given[0], classes={
            'notches': {'state': 'without_person', 'bands': [band]},
            'feasibility': {'state': 'with_person'}})
        said = policy.says('notches')
        assert said.index('300 to 600 Hz: up to 20 dB deep') < said.index('elsewhere: no notch')
        assert '0 dB' not in said.replace('20 dB', '') and said.count('no notch') == 1
    who = policy.permits()
    assert who.startswith('What an agent may do alone, inside the bounds below: Notches')
    assert 'a person approves: Feasibility and Drive' in who
    assert who.endswith('Multi-Shaker Reference, Reshaping the Levels') \
        and 'What nobody may do under this policy: ' in who
    everywhere = TailoringPolicy('A. Person', 6.0, 0.1).says('notches')
    assert 'at every frequency: up to 6 dB' in everywhere and 'elsewhere' not in everywhere


@pytest.mark.parametrize('name', CLASSES)
def test_each_class_takes_each_state(name):
    for state in STATES:
        if (name, state) == ('reshape', 'without_person'):
            with pytest.raises(ValueError, match='only with a person'):
                TailoringPolicy('A. Person', classes={name: {'state': state}})
        else:
            policy = TailoringPolicy('A. Person', classes={name: {'state': state}})
            assert policy.state(name) == state
    with pytest.raises(ValueError, match='is one of'):
        TailoringPolicy('A. Person', classes={name: {'state': 'maybe'}})


def test_a_notch_is_held_to_the_band_it_is_agreed_in():
    policy = whole()
    assert policy.refuses([notch(290.0, 310.0, 12.0)]) == []
    assert 'dB deep' in policy.refuses([notch(290.0, 310.0, 12.1)])[0]
    assert 'octaves wide' in policy.refuses([notch(255.0, 395.0, 6.0)])[0]
    assert 'not inside a band' in policy.refuses([notch(390.0, 410.0, 6.0)])[0]
    assert 'allows 3' in policy.refuses([notch(290.0, 291.0, 1.0)] * 4)[0]


def test_cross_terms_and_changes_are_held_to_their_bounds():
    policy, f = whole(), np.array([50.0, 200.0, 3000.0])
    low, right = np.full((3, 1), 0.5), np.zeros((3, 1))
    said = policy.refuses_cross_terms(f, low, right)
    assert len(said) == 1 and 'states no bounds' in said[0] and '1 of 3' in said[0]
    assert policy.refuses_cross_terms(f[:2], low[:2], right[:2]) == []
    assert 'outside its bounds' in policy.refuses_cross_terms(f[:2], low[:2] + 0.45, right[:2])[0]
    assert policy.refuses_cross_terms(f[:2], low[:2], right[:2] + 91.0)
    assert policy.refuses_change(f, np.array([[0.0], [3.0], [0.0]])) == []
    assert '+3.10 dB' in policy.refuses_change(f, np.array([[0.0], [3.1], [0.0]]))[0]
    assert policy.refuses_change(f, np.array([[0.0], [-6.1], [0.0]]))
    assert 'allows no change' in policy.refuses_change(f, np.array([[1.0], [0.0], [0.0]]))[0]
    np.testing.assert_array_equal(policy.raised_db(f), [0.0, 3.0, 0.0])


def test_the_file_is_read_back_and_a_part_missing_is_refused():
    policy = whole()
    held = json.loads(json.dumps(policy.as_dict()))
    assert held['format'] == POLICY_FORMAT
    assert TailoringPolicy.from_dict(held) == policy
    assert TailoringPolicy.from_dict(held).sha256 == policy.sha256
    for spoil in (lambda d: d['classes'].pop('reshape'),
                  lambda d: d['classes']['notches']['bands'][0].pop('owner'),
                  lambda d: d['classes']['notches'].update(margin_db=3.0), lambda d: d.pop('by')):
        wrong = copy.deepcopy(held)
        spoil(wrong)
        with pytest.raises(ValueError, match='lacks|does not state'):
            TailoringPolicy.from_dict(wrong)
    with pytest.raises(ValueError, match='names no owner'):
        TailoringPolicy('A', classes={'notches': {'state': 'with_person', 'bands': [{**AGREED, 'owner': ''}]}})


def test_an_older_file_reads_as_one_band_at_every_frequency_and_keeps_its_hash():
    from hertzforge.core.canonical import digest

    policy = TailoringPolicy.from_dict(OLDER)
    (band,) = policy.classes['notches']['bands']
    assert (band['low'], band['high'], band['deepest_db'], band['owner']) == (
        0.0, None, 6.0, 'A. Person')
    assert band['limit_channel'] is None and policy.never == [(20.0, 50.0)]
    assert policy.refuses([notch(1000.0, 1010.0, 6.0)]) == []
    assert policy.refuses([notch(1000.0, 1010.0, 6.5)])
    assert policy.state('reshape') == 'not_allowed' and not policy.classes['reshape']['bands']
    assert policy.as_dict() == OLDER and policy.sha256 == digest(OLDER)


@pytest.mark.parametrize('said', TWO_PEOPLE)
def test_who_gives_the_two_signatures_is_kept_and_hashed(said):
    without = whole().as_dict()
    held = TailoringPolicy.from_dict({**without, 'two_people': said})
    assert held.two_people == said and held.as_dict() == {**without, 'two_people': said}
    assert held.sha256 != TailoringPolicy.from_dict(without).sha256
    assert TWO_PEOPLE[said] in held.describe()
    assert TailoringPolicy.from_dict(held.as_dict()) == held
    assert 'two_people' not in TailoringPolicy.from_dict(without).as_dict()
    for wrong in ('yes', '', True, None):
        with pytest.raises(ValueError, match='two_people|two people'):
            TailoringPolicy.from_dict({**without, 'two_people': wrong})


#: another value of each member of a policy file, which what is read back has to hold
OTHER = {'by': 'B. Person', 'at': '2026-12-02T00:00:00+00:00', 'basis': 'Another',
         'two_people': 'required', 'classes': {**whole().as_dict()['classes'], 'reference': {
             'state': 'not_allowed', 'bands': []}},
         'deepest_db': 5.0, 'widest_octaves': 0.4, 'most': 1, 'never': []}


@pytest.mark.parametrize('form', [POLICY_FORMAT, SECOND_FORMAT, OLDER_FORMAT])
def test_every_member_of_a_policy_is_kept_and_one_not_known_is_refused(form):
    held = dict(OLDER) if form == OLDER_FORMAT else {
        **whole().as_dict(), 'format': form, 'two_people': 'not_required'}
    before = TailoringPolicy.from_dict(held)
    assert before.as_dict() == held
    for name in set(held) - {'format'}:
        changed = {**held, name: OTHER[name]}
        read = TailoringPolicy.from_dict(changed)
        assert read.as_dict() == changed and read.sha256 != before.sha256, name
    with pytest.raises(ValueError, match="also states 'three_people', which this version"):
        TailoringPolicy.from_dict({**held, 'three_people': 'required'})


@pytest.mark.parametrize('name', CLASSES)
def test_every_bound_of_a_class_is_known_and_another_is_refused(name):
    held = whole().as_dict()
    held['classes'][name]['margin_db'] = 3.0
    with pytest.raises(ValueError, match='does not state margin_db'):
        TailoringPolicy.from_dict(held)
    for band in whole().as_dict()['classes'][name].get('bands', ()):
        held = whole().as_dict()
        held['classes'][name]['bands'] = [{**band, 'margin_db': 3.0}]
        with pytest.raises(ValueError, match='margin_db'):
            TailoringPolicy.from_dict(held)
