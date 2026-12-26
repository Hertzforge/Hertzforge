"""How many times a finding is accepted, and by whom, is what a withdrawal and an issue read."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import DerivationRecord, finding_id, open_findings
from hertzforge.core.specify_findings import FindingName

from .specify_clients import Client
from .test_specify_issue import with_findings


@pytest.fixture
def held():
    """A person's client, the derivation, and a finding of it that can be accepted."""
    made = with_findings()
    project = made[0] if isinstance(made, tuple) else made
    name = next(name for name, each in project.items() if isinstance(each, DerivationRecord))
    found = next(each for each in now_open(project, name) if each.accepts)
    return Client(project), name, found.finding


def now_open(project, name):
    record, life = project[name], project['Life']
    return open_findings(project, record, life, life.event(record.event))


def is_open(client, name, finding):
    return finding in [each.finding for each in now_open(client.project, name)]


def accept(client, name, finding, by, text=''):
    client.do('accept_derivation_finding', derivation=name, finding=finding, by=by, text=text)


def of(client, name, finding):
    return [(each['by'], each['text']) for each in client.project[name].acceptances
            if each['finding'] == finding]


def withdraw(client, name, finding, by, **given):
    return client.op('withdraw_acceptance', derivation=name, finding=finding, by=by, **given)


def test_accepted_twice_by_one_person_is_accepted_once(held):
    client, name, finding = held
    for by in ('A. Person', ' A. Person ', 'A. Person\u200b'):
        accept(client, name, finding, by)
    assert of(client, name, finding) == [('A. Person', '')]
    accept(client, name, finding, 'A. Person', 'Looked at')
    assert of(client, name, finding) == [('A. Person', 'Looked at')]
    accept(client, name, finding, 'A. Person')
    assert of(client, name, finding) == [('A. Person', 'Looked at')]
    assert not is_open(*held)
    said = withdraw(client, name, finding, 'A. Person')
    assert said.ok and 'open again' in said.said
    assert of(client, name, finding) == [] and is_open(*held)
    issued = client.op('issue_derivation', derivation=name, by='A. Person')
    assert not issued.ok and not client.project[name].frozen


def test_a_finding_two_people_accepted_is_open_when_neither_does(held):
    client, name, finding = held
    accept(client, name, finding, 'A. Person')
    accept(client, name, finding, 'B. Person')
    other = withdraw(client, name, finding, 'C. Person')
    assert not other.ok and 'accepted by A. Person and by B. Person: say whose' in other.said
    first = withdraw(client, name, finding, 'C. Person', accepted_by='A. Person')
    assert first.ok and 'still accepted by B. Person' in first.said, first.said
    assert of(client, name, finding) == [('B. Person', '')] and not is_open(*held)
    kept = client.project[name].history[-1]
    assert kept['acceptance']['by'] == 'A. Person' and kept['by']['name'] == 'C. Person'
    assert withdraw(client, name, finding, 'C. Person').ok and is_open(*held)


def test_one_person_takes_back_their_own_of_two(held):
    client, name, finding = held
    accept(client, name, finding, 'A. Person')
    accept(client, name, finding, 'B. Person')
    assert withdraw(client, name, finding, 'A. Person').ok
    assert of(client, name, finding) == [('B. Person', '')]


def test_what_one_person_accepted_of_two_contents_is_taken_back_together(held):
    """The finding said of what a source was, and again of what it is now."""
    client, name, finding = held
    record = client.project[name]
    accept(client, name, finding, 'A. Person')
    record._acceptances.append({**record._acceptances[-1], 'of': ['0' * 64]})
    assert withdraw(client, name, finding, 'A. Person').ok
    assert of(client, name, finding) == [] and is_open(*held)


def test_two_people_accepted_it_in_the_words_of_two_versions(held):
    """It is one finding by its key, whatever it was called when each of them accepted it."""
    client, name, finding = held
    accept(client, name, finding, 'A. Person')
    record = client.project[name]
    assert finding.key and record.acceptances[-1]['key'] == finding.key
    content = record.acceptances[-1]['of']
    for by in ('B. Person', 'A. Person'):
        record.accept(FindingName('As it was worded once', finding.key), by, of=content)
    assert [each['by'] for each in record.acceptances
            if each.get('key') == finding.key] == ['A. Person', 'B. Person']
    first = withdraw(client, name, finding_id(finding), 'A. Person')
    assert first.ok and 'still accepted by B. Person' in first.said, first.said
    assert not is_open(*held)
    assert withdraw(client, name, finding_id(finding), 'C. Person').ok and is_open(*held)
