"""A signature under a name other than the station's person, what a first signature leaves unsaid,
and what the policy signed means."""

from hertzforge.core.tailoring_policy import CLASS_SAID, TailoringPolicy
from hertzforge.core.test_series import TestSeries as Series
from hertzforge.project import Project
from hertzforge.report.derivation import derivation_blocks, sheet, sheet_blocks

from .specify_clients import Client
from .test_specify_tailor import derived, issued, series_of

POLICY = {'two_people': 'required', 'basis': 'ours', 'name': 'Bounds'}


def rows_of(answer, title):
    return {row['label']: row for view in answer.result['views'] if view.get('title') == title
            for row in view['rows']}


def at_the_station_of(project, name):
    client = Client(project)
    assert client.ask('project.station', name=name).ok
    return client


def test_a_policy_signed_under_another_name_keeps_both():
    project = issued()
    client = at_the_station_of(project, 'B. Okafor')
    rows = rows_of(client.op('new_tailoring_policy', by='C. Chen', **POLICY), 'Bounds')
    assert rows['Name differs']['value'] == (
        'Signed as C. Chen, and the person at this station is B. Okafor. Both names are kept')
    held = project['Bounds']
    assert (held.by, held.at_station) == ('C. Chen', 'B. Okafor')
    again = TailoringPolicy.from_dict(held.as_dict())
    assert again.at_station == 'B. Okafor' and again.sha256 == held.sha256
    rows = rows_of(client.op('new_tailoring_policy', by='b. okafor', **{**POLICY, 'name': 'Own'}),
                   'Own')
    assert 'Name differs' not in rows and project['Own'].at_station == ''


def test_a_revision_issued_under_another_name_keeps_both(tmp_path):
    project = issued()
    first = project['Record']
    assert 'at_station' not in first.issued         # nobody gave the station a name
    for station, by, kept in (('B. Okafor', 'C. Chen', 'B. Okafor'), ('B. Okafor', 'b. okafor', None)):
        project = derived()
        answer = at_the_station_of(project, station).op(
            'issue_derivation', derivation='Record', by=by, with_open=True)
        rows, held = rows_of(answer, 'To Look At'), project['Record']
        assert held.issued.get('at_station') == kept
        assert ('Name differs' in rows) == bool(kept)
        if kept:
            assert rows['Name differs']['value'] == ('Signed as C. Chen, and the person at this '
                                                     'station is B. Okafor. Both names are kept')
            for blocks in (derivation_blocks(project),
                           sheet_blocks(sheet(held, objects=project))):
                assert 'C. Chen, at the station of B. Okafor' in str(blocks).replace('`', '')
        project.save(tmp_path / f'{by}.hforge')
        again = Project.open(tmp_path / f'{by}.hforge')['Record']
        assert again.issued == held.issued and again.intact


def test_a_policy_says_what_each_class_is_and_one_thing_of_a_class_without_bounds():
    client = Client(issued())
    rows = rows_of(client.op('new_tailoring_policy', by='A. Person', notches='without_person',
                             **POLICY), 'Bounds')
    for title, said in (('Feasibility and Drive', 'feasibility'), ('Reshaping the Levels', 'reshape')):
        assert rows[title]['value'].startswith(CLASS_SAID[said])
    assert 'every change waits for a person' in rows['Notches and Response Limits']['value']
    assert 'What an agent may do alone' not in rows['What it permits']['value']


def test_a_series_signed_under_another_name_keeps_both_and_says_what_is_not_said_yet():
    project = issued()
    series_of(project)
    Client(project).do('edit_series_test', series='Series', test='Spec', clear='pass_conditions')
    client = at_the_station_of(project, 'B. Okafor')
    answer = client.op('sign_test_series', policy='Policy', series='Series',
                       phase='before_measuring', by='C. Chen', said='Agreed')
    rows = rows_of(answer, 'To Look At')
    assert 'B. Okafor' in rows['Name differs']['value']
    test = project['Series'].tests[0]['name']
    assert 'the pass conditions' in rows[f'{test} does not say yet']['value']
    (held,) = project['Series'].signatures
    assert (held['by'], held['at_station'], held['text']) == ('C. Chen', 'B. Okafor', 'Agreed')
    again = Series.from_dict(project['Series'].as_dict())
    assert again.signatures == project['Series'].signatures
    assert not again.changed_since('before_measuring')
