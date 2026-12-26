"""A name that signs, accepts, approves or issues is one a reader can see."""

import pytest

from hertzforge.core import tailoring_policy as tp
from hertzforge.core.brought_in import confirm
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.mission import Acceptance
from hertzforge.core.person_name import same_name
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.core.test_series import TestSeries as Series

UNSEEN = ['', ' ', '\u200b', ' \u200b\u2060', '\ufeff', '\u202e', '\u3164', '\u2800', '\u200d',
          '\n\t', '\u0301', '\xad']


@pytest.mark.parametrize('by', UNSEEN)
def test_a_name_nobody_sees_signs_nothing(by):
    record = DerivationRecord('Life', 'Cruise')
    record.append_step('sources', 'project.x', {}, {})
    for act in (lambda: TailoringPolicy(by), lambda: Series('Life').sign({}, 'before_measuring', by),
                lambda: record.accept('A finding', by), lambda: record.withdraw('A finding', by),
                lambda: record.approve(by), lambda: record.issue(by, 'Spec', '0' * 64),
                lambda: Environment().approve('Cruise', by), lambda: confirm(record, by),
                lambda: Acceptance(by)):
        with pytest.raises(ValueError, match='name.? the (person|finding)'):
            act()


@pytest.mark.parametrize(('by', 'kept'), [
    ('A.\u200b Person', 'A. Person'), ('\u202eA. Person', 'A. Person'), ('A.\nPerson', 'A. Person'),
    ('\u0645\u06cc\u200c\u062e', '\u0645\u06cc\u200c\u062e'), ('\u738b\u5c0f\u660e', '\u738b\u5c0f\u660e'),
    ('Jose\u0301', 'Jose\u0301'), ('7', '7')])
def test_a_name_is_kept_as_it_is_seen(by, kept):
    assert TailoringPolicy(by).by == kept


@pytest.mark.parametrize('typed', ['Jos\u00e9 D\u00edaz', 'JOSE\u0301 di\u0301az', ' Jos\u00e9  Di\u0301az'])
def test_one_name_is_one_person_however_its_accents_are_written(typed):
    assert same_name(typed, 'Jose\u0301 Di\u0301az') and not same_name(typed, 'Jose Diaz')
    record = DerivationRecord('Life', 'Cruise')
    record.append_step('sources', 'project.x', {}, {})
    record.accept('A finding', 'Jose\u0301 Di\u0301az', 'Seen')
    record.accept('A finding', typed, 'Seen')
    assert len(record.acceptances) == 1
    record.withdraw('A finding', typed)
    assert not record.acceptances


def test_a_policy_in_a_file_signed_by_nobody_seen_is_refused():
    held = TailoringPolicy('A. Person').as_dict()
    with pytest.raises(ValueError, match='names the person who signs it'):
        TailoringPolicy.from_dict({**held, 'by': '\u200b'})
    odd = {**held, 'by': 'A.\u200b Person'}
    assert TailoringPolicy.from_dict(odd).as_dict() == odd, 'its hash is of what the file says'


@pytest.mark.parametrize('name', list(tp.CLASSES))
def test_a_class_given_with_no_state_is_refused_in_every_reader(name):
    with pytest.raises(ValueError, match='does not say whether it is allowed'):
        TailoringPolicy('A. Person', classes={name: {}})
    with pytest.raises(ValueError, match='does not say whether it is allowed'):
        TailoringPolicy('A. Person', 3.0, 1.0, classes={name: {}})
    held = TailoringPolicy('A. Person').as_dict()
    for said in (tp.POLICY_FORMAT, tp.SECOND_FORMAT):
        for without in ({}, {key: value for key, value in held['classes'][name].items()
                             if key != 'state'}):
            with pytest.raises(ValueError, match='does not say whether it is allowed'):
                TailoringPolicy.from_dict({**held, 'format': said, 'classes': {
                    **held['classes'], name: without}})


def test_a_space_beside_a_period_makes_nobody_another_person():
    for typed in ('C.Person', 'C. Person', 'c .  person', 'C.\u200b Person'):
        assert same_name(typed, 'C. Person'), typed
    assert not same_name('C Person', 'C. Person') and not same_name('CA. Person', 'C. A. Person')
    assert same_name('C.A.Person', 'C. A. Person')
    record = DerivationRecord('Life', 'Cruise')
    record.append_step('sources', 'project.x', {}, {})
    record.accept('A finding', 'C. Person', 'Seen')
    record.accept('A finding', 'C.Person', 'Seen')
    assert len(record.acceptances) == 1
