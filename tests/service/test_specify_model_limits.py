"""What a person is told before relying on a stored article model: how its closing check read, an
abrupt step of its climb, a specification over what was measured, and the exposure as a bound."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl

from .test_environment_ops import run
from .test_specify_tailor import article, flight, issued, series_of, sign, tailored

ABRUPT = 'Do not rely on the model between this level and the one below it'


def climbed(closing='different', step='smooth', **more):
    """The simulated article as a climb left it: one burst kept as the highest level and one that
    was held, with a closing survey that read as `closing`, None for none made. Its last check, made
    after the climb, reads Current."""
    held = article(**more)
    header = copy.deepcopy(held.header)
    header['format_minor'] = 1
    header['provenance']['made_by'] = 'model_finder'
    header['climb'] = {
        'ceiling_share': 1.0, 'ladder_db': [0.0], 'protections': {'growth_cap_db': 3.0},
        'bursts': [{'asked_db': 0.0, 'kind': 'ladder', 'outcome': 'completed', 'level': 1,
                    'verdict': {'step': step, 'error_db': [1.0]}},
                   {'asked_db': 0.0, 'kind': 'retry', 'outcome': 'held', 'stage_db': -3.0}],
        'exposure': [{'part': 'opening_survey', 'time_s': 8.0, 'ceiling_s': 0.1},
                     {'part': 'burst', 'burst': 0, 'time_s': 50.0, 'ceiling_s': 50.0},
                     {'part': 'burst', 'burst': 1, 'time_s': 2.25, 'ceiling_s': 1.0}],
        'ended': 'completed'}
    if closing is not None:
        # over the upper gate, which is what a closing survey that differed reads
        far = 0.0 if closing == 'unchanged' else 2.0 * header['surveys']['gates']['changed_above']
        header['surveys'].update(
            closing={'started': {'unix': 0}, 'time_at_level_s': 4.0},
            closing_reading={
                'method': 'made_up/1', 'whole_band_median': far,
                'worst_third_octave': {'center_hz': 100.0, 'value': far}, 'resonance_shifts': [],
                'resonances_appeared': [], 'resonances_gone': [], 'significant_line_fraction': 1.0})
        header['climb']['closing_state'] = closing
        header['climb']['exposure'].append(
            {'part': 'closing_survey', 'time_s': 4.0, 'ceiling_s': 0.1})
    header['content_hash'] = am.header_hash(header)
    made = am.ArticleModel(header, held.block)
    made.set_ledger(am.checked_now(made, 'current'))
    assert made.refusal is None and made.last_check.current
    return made


def words(views):
    return ' '.join(row['value'] for view in views if view['view'] == 'reading'
                    for row in view['rows'])


@pytest.mark.parametrize('closing, said', [
    ('different', "The model's closing check was not Current: Different at the End of the Run."),
    (None, "The model's closing check was not made")])
def test_a_closing_check_that_was_not_current_is_said_where_the_last_check_is(closing, said):
    project = issued(climbed(closing, step='abrupt'))
    series_of(project)
    (name, made, _predicted), views = tailored(project)
    attach = next(s for s in project[name].steps if s['operation'] == 'project.attach_article_model')
    held = attach['quality'][0]
    assert 'findings' not in held, 'it is said, and nothing waits for it'
    assert said in ' '.join(held['notes']) and ABRUPT in ' '.join(held['notes'])
    assert 'current at check 1; the model\'s closing check was not' in attach['note']
    assert said in words(views) and ABRUPT in words(views)
    # and on what a person reads as they sign
    run(project, 'project.edit_series_test', series='Series', test='Spec', control_law='average')
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person',
        specification=made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    page = words(sign(project, 'before_measuring', policy='Policy'))
    assert said in page and ABRUPT in page


def test_a_climb_that_ended_as_it_began_says_nothing_and_a_level_under_the_step_neither():
    assert tl.rests_on(climbed('unchanged')) == [] == tl.rests_on(article())
    model = climbed('unchanged', step='abrupt')
    assert len(tl.abrupt_said(model)) == 1 and tl.abrupt_said(model, 0) == []


def test_a_specification_over_the_highest_response_measured_says_by_how_much():
    model = article()
    assert model.header['levels'][1]['reached']['overall_db'] == model.header['validity'][
        'highest']['overall_db']
    project = issued(model)
    project.add('Loud', flight(10.0))       # the highest level put 1 g^2/Hz at the control
    said = ('The specification is over the highest response measured, by 10.0 dB at 101Z+ (rms over '
            'the lines both have). The prediction above that level is the model held as it was at '
            'level 1, not measured.')
    given = {'article_model': 'Bracket', 'specification': 'Loud'}
    for op in ('attach_article_model', 'tailor_notches', 'tailor_response'):
        assert said in words(run(project, f'project.{op}', **given)), op
    assert tl.model_findings(model, 'Bracket', project['Loud']) == [], 'nothing waits for it'
    assert said not in words(run(project, 'project.attach_article_model', article_model='Bracket',
                                 specification='Spec'))


def test_the_pretest_is_at_least_what_is_counted_and_says_what_is_left_out():
    project = issued(climbed())
    series_of(project)
    views = run(project, 'project.pretest_exposure', series='Series', test='Spec',
                article_model='Bracket', b=8.0, q=10.0)
    page = words(views)
    assert 'at least 1' in next(row['value'] for view in views if view['view'] == 'reading'
                                for row in view['rows'] if row['label'] == 'With the pretest')
    assert ('1 burst of the climb that no level holds (asked for +0.0 dB; 2.2 s on the article) '
            'left no response spectrum, and is not counted') in page
    assert 'level 0, 1 is worked out from the averaged record alone, a lower bound' in page
    rows = next(view for view in views if view['view'] == 'table')['rows']
    assert [row[1:3] for row in rows] == [
        ['0', 'at least 50'], ['1', 'at least 50'], ['Closing survey, at level 0', '4'],
        ['All, together', '']]
    assert all(row[3].startswith('at least ') for row in (rows[0], rows[1], rows[3]))
    # a survey counts as its time at the level it was run at
    (held,), _notes = share_of(project)
    level, closing = held['levels'][0], held['levels'][2]
    np.testing.assert_allclose(closing['share'] / closing['seconds'],
                               level['share'] / level['seconds'])


def share_of(project):
    from hertzforge.core.series_envelope import pretest_share

    return pretest_share(project['Bracket'], project['Spec'],
                         project['Series'].tests[0]['levels'], 8.0, 10.0)


def sheet(project, name):
    """The rows of the one-page sheet of an issued revision, and the text of its derivation report."""
    from hertzforge.report import derivation as told

    held = told.content(project[name], environment=project['Life'], objects=project)
    report = ' '.join(block['text'] for block in told.specification_blocks(
        project, held['title']['specification']) if block.get('text'))
    return dict(told.sheet_facts(held)), report


@pytest.mark.parametrize('level, over', [(1.0, False), (10.0, True)])
def test_the_printed_sheet_says_what_the_model_it_is_tailored_to_leaves_in_doubt(level, over):
    project = issued(climbed('different', step='abrupt'))
    (name, made, *_rest), _views = tailored(project)
    record = project[name]
    if over:
        project[made].ordinate[:] *= 1000.0
    from hertzforge.report import derivation_kinds as kinds

    record.specification = record.specification or {'name': made}
    said = kinds.known_differences(record, project, [], None)
    page = kinds.differences_said({'known_differences': said})
    assert "The model's closing check was not Current: Different at the End of the Run." in page
    assert 'The response jumped between levels here.' in page
    assert ('The specification is over the highest response measured, by ' in page) is over
    assert ABRUPT in ' '.join(said) and ABRUPT not in page


def test_a_sheet_is_silent_of_a_model_nothing_is_said_against():
    project = issued()
    (name, made, *_rest), _views = tailored(project)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person',
        specification=made)
    facts, _report = sheet(project, name)
    assert 'Known differences' not in facts


def test_the_issued_sheet_and_its_report_carry_them():
    project = issued(climbed('different', step='abrupt'))
    (name, made, *_rest), _views = tailored(project)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person',
        specification=made)
    facts, report = sheet(project, name)
    assert "The model's closing check was not Current" in facts['Known differences']
    assert ABRUPT in report.split('What This Does Not Cover')[1]
