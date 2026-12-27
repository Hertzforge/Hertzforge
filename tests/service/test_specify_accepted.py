"""An acceptance is of a finding by what the finding is and not by how it is worded: words that
change neither open one that a person accepted nor settle one that nobody did."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest

import hertzforge
from hertzforge.core import derivation
from hertzforge.core.derivation import (
    RECORD_KINDS,
    DerivationRecord,
    accepts,
    canonical,
    open_findings,
)
from hertzforge.core.environment import Environment
from hertzforge.core.specify_findings import KINDS, FindingName, SpecifyFinding

READ = [{'name': 'Flight', 'sha256': 'f' * 64}]
FOUND = SpecifyFinding.of(
    'kurtosis', record_name='Flight', channel_name='1Z+', channel=0, times=((12.3456, 14.5678),),
    bands=((44.5449, 897.97),), measured=9.767, unit='local standard deviations',
    measure='at the lowest', limit=5.0, effect='The level reads low.')
#: as the program worded it before findings had keys, six figures and the ends by hand
FORMER = ('9.767 local standard deviations at the lowest, against 5, at 12.3456 to 14.5678 s, at '
          '44.5449 to 897.97 Hz')


def recorded(found=FOUND):
    record = DerivationRecord('Life', 'Cruise')
    record.append_step('screen', 'project.screen_data', {}, {}, READ, READ, quality=[
        {'record': 'Flight', 'findings': [found.as_dict()]}])
    return record


def is_open(record, found=FOUND):
    return [each for each in open_findings({}, record) if each.kind == found.kind]


def test_an_acceptance_recorded_in_the_former_words_stands():
    assert FORMER not in FOUND.name, 'the words did change'
    held = recorded().as_dict()
    held['acceptances'] = [{
        'finding': f'{FOUND.title} (Flight, 1Z+): {FORMER}', 'by': 'A. Person', 'text': 'Seen.',
        'at': '2026-12-20T10:00:00+00:00', 'of': ['f' * 64]}]
    assert is_open(recorded())
    assert not is_open(DerivationRecord.from_json(canonical(held)))


@pytest.mark.parametrize('other', [
    {'measured': 12.5}, {'limit': 4.0}, {'channel_name': '2Z+', 'channel': 1},
    {'times': ((30.0, 31.0),)}, {'bands': ((44.5449, 900.5),)}])
def test_it_is_of_no_other_finding(other):
    former = {'finding': f'{FOUND.title} (Flight, 1Z+): {FORMER}'}
    new = {'finding': FOUND.name, 'key': FOUND.key}
    another = replace(FOUND, **other)
    for held in (former, new):
        assert accepts(held, FOUND.name, ())
        assert not accepts(held, another.name, ())


def test_words_that_change_leave_an_acceptance_standing(monkeypatch):
    record = recorded()
    (found,) = is_open(record)
    record.accept(found.finding, 'A. Person', 'Seen.')
    assert record.acceptances[0]['key'] == FOUND.key and not is_open(record)
    monkeypatch.setattr(SpecifyFinding, 'title', 'Said in other words')
    assert FOUND.name.startswith('Said in other words') and not is_open(record)
    (again,) = is_open(recorded())
    assert again.id == found.id, 'and its Id is the same'


def test_words_that_are_the_same_do_not_make_two_findings_one():
    held = {'finding': 'Held to the cap', 'key': 'cap_held | Flight'}
    assert accepts(held, FindingName('Said otherwise', 'cap_held | Flight'), ())
    assert not accepts(held, FindingName('Held to the cap', 'cap_held | Descent'), ())


def test_an_acceptance_follows_a_rename():
    record = recorded()
    record.accept(is_open(record)[0].finding, 'A. Person')
    record.rename_source('Flight', 'Run 7')
    assert record.acceptances[0]['key'] == replace(FOUND, record_name='Run 7').key
    assert not is_open(record)


def test_an_acceptance_is_withdrawn_by_its_words_or_its_id():
    for asked in (lambda found: found.words, lambda found: found.id, lambda found: found.finding):
        record = recorded()
        (found,) = is_open(record)
        record.accept(found.finding, 'A. Person')
        record.withdraw(asked(found), 'A. Person')
        assert is_open(record)


# ---- the key is of facts, whatever the words ----------------------------------------------------

SIZE = {'measured': 720.0, 'unit': 's', 'measure': 'on test', 'limit': 3600.0}
FACTS = {'seconds': 43200.0, 'order': 'margin_first', 'read': ['Flight', 'Descent']}


@pytest.mark.parametrize('kind', KINDS)
def test_a_finding_of_any_kind_keeps_its_key_when_it_is_said_otherwise(kind):
    held = {'record_name': 'Flight', 'bands': ((20.0, 2000.0),), 'facts': FACTS}
    sized = SpecifyFinding.of(kind, **held, **SIZE, effect='It lasts 720 s of 3600 s.')
    for other in (
            {'effect': 'Of 1 h, it lasts 12 min.'}, {'measure': 'for the test'},
            {'measured': 12.0, 'limit': 60.0, 'unit': 'min'}, {'measured': 720.0004}):
        assert replace(sized, **other).key == sized.key, other
    for other in ({'measured': 730.0}, {'limit': 1800.0}, {'unit': 'min'},
                  {'bands': ((20.0, 1990.0),)}, {'record_name': 'Descent'}):
        assert replace(sized, **other).key != sized.key, other

    bare = SpecifyFinding.of(kind, **held, effect='It lasts 43200 s: the margin came first.')
    said = replace(bare, effect='The margin, first; and 12.00 h in all, for 2 records.')
    assert said.key == bare.key and said.describe() != bare.describe()
    for name, value in (('seconds', 43300.0), ('order', 'floor_first'), ('read', ['Flight'])):
        changed = SpecifyFinding.of(kind, **{**held, 'facts': {**FACTS, name: value}},
                                    effect=bare.effect)
        assert changed.key != bare.key and changed.describe() == bare.describe()
    assert SpecifyFinding.from_dict(bare.as_dict()).key == bare.key, 'and it is kept with the step'


@pytest.mark.parametrize('kind', RECORD_KINDS)
def test_a_finding_of_the_record_itself_keeps_its_key_when_it_is_said_otherwise(kind):
    of = ('Flight', 'f' * 64, [3, 4], 3600.0)
    found = derivation._of(kind, 'Flight changed since steps 3 and 4 used it for 3600 s', *of)
    assert found.key == derivation._of(kind, 'Steps 4, 3: Flight, 1 h, is not as it was', *of).key
    for k, other in enumerate(('Descent', 'e' * 64, [3, 5], 3700.0)):
        assert derivation._of(kind, found, *of[:k], other, *of[k + 1:]).key != found.key


def test_a_life_said_in_other_units_is_the_same_change(monkeypatch):
    def found(seconds):
        life = Environment('Life')
        life.events = [{'name': 'Climb', 'duration_s': seconds, 'occurrences': 1.0}]
        (one,) = derivation._life_changed([{'quality': [{'event': {
            'name': 'Climb', 'duration_s': 60.0, 'occurrences': 1.0}}]}], life, 'Cruise')
        return one[2]

    was = found(3600.0)
    assert '1 h' in was and found(5400.0).key != was.key
    monkeypatch.setattr(derivation, 'lasting', lambda seconds: f'{seconds:.1f} s')
    assert '3600.0 s' in found(3600.0) and found(3600.0).key == was.key


SOURCE = Path(hertzforge.__file__).parent
CALLS = [(path.relative_to(SOURCE).as_posix(), node) for part in ('core', 'service', 'io')
         for path in sorted((SOURCE / part).glob('*.py'))
         if 'inding' in (text := path.read_text(encoding='utf-8')) for node in ast.walk(ast.parse(text))
         if isinstance(node, ast.Call)]
#: what words a value: none of it goes into a key
WORDING = {'digits', 'hertz', 'lasting', 'count_of', 'agreeing', 'low_to_high', 'describe',
           'first_few', 'in_words', '_in_words', '_listed', 'join', 'format'}
#: kinds whose effect says a name or the reason of an error, and which the record they are found
#: in, by its content, tells apart
BY_CONTENT = {'rests_on_mapping'}


def called(node):
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')


def facts_given():
    for path, node in CALLS:
        if called(node) == '_of' and path == 'core/derivation.py':
            yield path, node, node.args[2:]
        elif called(node) == 'key_of' and not path.startswith('io/'):
            yield path, node, node.args[1:]
        for each in node.keywords:
            if each.arg == 'facts':
                yield path, node, [each.value]


def test_no_words_go_into_a_key():
    given = list(facts_given())
    assert len(given) > 60
    for path, node, facts in given:
        worded = [each for fact in facts for each in ast.walk(fact)
                  if isinstance(each, ast.JoinedStr)
                  or (isinstance(each, ast.Call) and called(each) in WORDING)]
        # the spans of a finding are written there to four figures, as numbers
        if path == 'core/specify_findings.py' and called(node) == 'key_of':
            continue
        assert not worded, f'{path}:{node.lineno}'


def test_a_finding_that_measured_nothing_keeps_what_it_says_as_facts():
    seen = 0
    for path, node in CALLS:
        given = {each.arg: each.value for each in node.keywords}
        if not {'effect'} <= set(given) or {'measured', 'size', 'facts', None} & set(given):
            continue
        if called(node) not in ('of', '_finding', 'finding') or not node.args:
            continue
        seen += 1
        kind = node.args[0].value if isinstance(node.args[0], ast.Constant) else ''
        says = any(isinstance(each, ast.FormattedValue)     # and not a sentence of the module's
                   and not all(one.id.isupper() for one in ast.walk(each.value)
                               if isinstance(one, ast.Name))
                   for each in ast.walk(given['effect']))
        assert not says or kind in BY_CONTENT, f'{path}:{node.lineno} {kind}'
    assert seen > 5


def test_every_finding_of_the_record_has_a_key():
    """Each `OpenFinding` made is given a name with a key: one made of facts, or one it was handed."""
    for path, node in CALLS:
        if called(node) == 'OpenFinding':
            assert not isinstance(node.args[1], (ast.JoinedStr, ast.Constant, ast.BinOp)), (
                f'{path}:{node.lineno}')
        if called(node) == 'say' and path == 'core/derivation.py':
            assert 'facts' in {each.arg for each in node.keywords}, f'{path}:{node.lineno}'


def test_facts_follow_a_rename():
    found = SpecifyFinding.of('margins_stacked', record_name='Flight', effect='Of Flight.',
                              facts={'terms': [['Flight', 2.0]]})
    record = recorded(found)
    record.accept(is_open(record, found)[0].finding, 'A. Person')
    record.rename_source('Flight', 'Run 7')
    assert record.steps[0]['quality'][0]['findings'][0]['details']['facts'] == {
        'terms': [['Run 7', 2.0]]}
    assert not is_open(record, found)
