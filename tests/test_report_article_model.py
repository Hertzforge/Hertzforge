"""An article model in a report: its identity, its levels over each other, its
resonances against level and its checks; what is said when it has none of
them; and nothing but the reason when it was altered."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from pathlib import Path

import pytest
from test_article_model_project import GOLDEN, held

from hertzforge import Project
from hertzforge.core import article_model_reading as reading
from hertzforge.core.article_model import ArticleModel
from hertzforge.core.report import Report, insert_options, source_options
from hertzforge.drawing.plot import LINE_PATTERNS
from hertzforge.io.article_model import content_hash
from hertzforge.report import article_model as section
from hertzforge.report import render_html, skeleton, views
from hertzforge.service import report_editor
from hertzforge.service.protocol import ProtocolError

BLOCK = {'kind': 'article_model', 'source': 'Model', 'gauge': '', 'drive': '', 'caption': ''}


def built(model, **fields):
    return section.build({**BLOCK, **fields}, {'Model': model})


def altered(change, ledger=True):
    """The golden model after `change` to its header, its hash made again: a
    model someone else wrote, not a damaged one."""
    model = held(ledger)
    header = copy.deepcopy(model.header)
    change(header)
    header['content_hash'] = content_hash(header)
    return ArticleModel(header, model.block)


def words(blocks):
    return ' '.join(block['text'] for block in blocks if block['kind'] == 'text')


def test_the_sections_come_in_reading_order():
    blocks = built(held())
    assert [block['kind'] for block in blocks] == [
        'table', 'plot', 'plot', 'plot', 'text', 'table', 'table', 'text']
    said = dict(blocks[0]['rows'])
    assert said['Design'] == 'Example Bracket, EB-100, revision A'
    assert said['Unit'] == 'Serial 001' and said['Mounting'] == 'Four M8, 20 N m, Upright'
    assert said['Made'] == 'By Model Finder, on the simulator'
    assert said['Content Hash'] == held().model_hash
    assert said['Band'] == '24 to 176 Hz, a line every 8 Hz'


def test_every_level_has_its_own_line_and_is_named():
    magnitude, phase, coherence = built(held())[1:4]
    model = held().read()
    for figure in (magnitude, phase, coherence):
        assert [curve['label'] for curve in figure['curves']] == [
            'Level 0, -13.7 dB', 'Level 1, -5.7 dB']
        assert [curve['style'] for curve in figure['curves']] == ['solid', 'dashed']
    # Base is the model's only control gauge
    assert magnitude['caption'] == 'Frequency response, Base / Shaker 1'
    drawn = [10 ** value for value in magnitude['curves'][1]['y']]
    assert drawn == pytest.approx(abs(model.response(1).frf[:, 0, 0]), rel=1e-5)  # seven digits of the log
    assert len(section.PATTERN_NAMES) == len(LINE_PATTERNS) == len(set(LINE_PATTERNS))
    assert len(set(section.PATTERN_NAMES)) == len(section.PATTERN_NAMES)


def test_more_levels_than_line_patterns_go_on_to_another_figure(monkeypatch):
    monkeypatch.setattr(section, 'PATTERN_NAMES', ('solid',))
    figures = [block for block in built(held()) if block['kind'] == 'plot']
    assert len(figures) == 6 and all(len(f['curves']) == 1 for f in figures)
    assert figures[0]['caption'].endswith('(levels 1 to 1 of 2)')
    assert figures[3]['caption'].endswith('(levels 2 to 2 of 2)')


def test_the_gauge_and_the_drive_are_the_ones_the_block_names():
    figure = built(held(), gauge='3', drive='5')[1]
    assert figure['caption'] == 'Frequency response, Tip / Shaker 2'
    drawn = [10 ** value for value in figure['curves'][0]['y']]
    assert drawn == pytest.approx(abs(held().read().response(0).frf[:, 2, 1]), rel=1e-5)  # seven digits of the log
    # a channel the model has not got is said, not another drawn in its place
    blocks = built(held(), gauge='9')
    assert not [block for block in blocks if block['kind'] == 'plot']
    assert 'no gauge on channel 9' in words(blocks)


def test_the_resonances_are_a_row_a_level_with_the_change():
    table = built(held())[5]
    assert table['rows'] == [
        ['1', '0', '-13.7', '96', 'First', '', '8.00'],
        ['', '1', '-5.7', '94', '-2.00 Hz (-2.08%)', 'Not stated', '8.50']]
    # A model has no error for a damping, so the report gives each and calls none a change.
    assert table['headers'][-1] == 'Damping (%)'
    assert 'not stated as a change' in table['caption']


def test_a_model_with_no_resonance_table_says_so():
    def without(header):
        for level in header['levels']:
            level.pop('resonances', None)

    blocks = built(altered(without))
    assert 'this model has no resonance table' in words(blocks)
    assert not [b for b in blocks if b['kind'] == 'table' and 'Resonances' in b['caption']]


def test_a_climb_with_an_abrupt_change_is_told_and_the_level_a_resonance_left():
    def jumped(header):
        header['levels'][1]['resonances'] = []
        header['climb'] = {'ceiling_share': 0.5, 'bursts': [{'asked_db': -6, 'level': 1, 'outcome': 'completed',
                                       'verdict': {'step': 'abrupt', 'error_db': [9.0]},
                                       'reasons': ['The resonance at 96 Hz is gone.']}],
                           'exposure': [], 'ended': 'completed',
                           'notes': ['Continued after a hold: looked at it (by A Person)']}

    model = held().read()
    header = copy.deepcopy(model.header)
    jumped(header)
    changed = dataclasses.replace(model, header=header)
    (said,) = section._climb(changed)
    assert 'Abrupt change at level 1, asked -12.0 dB. The resonance at 96 Hz is gone.' in said['text']
    assert 'Do not rely on the model' in said['text'] and 'by A Person' in said['text']
    table = section._resonances(reading.resonance_tracks(changed))
    assert table['rows'][-1][1:4] == ['1', '-5.7', 'Not found at this level']
    assert section._climb(model) == [], 'a model no climb made has nothing to say'


def test_a_resonance_a_level_did_not_find_is_not_said_to_have_moved_without_a_word_of_it():
    moved = 'Resonance 1 moved 2.22 percent in one step.'

    def reasons(resonances):
        model = held().read()
        header = copy.deepcopy(model.header)
        header['levels'][1]['resonances'] = resonances
        header['climb'] = {'ceiling_share': 0.5, 'bursts': [
            {'asked_db': -6, 'level': 1, 'outcome': 'completed',
             'verdict': {'step': 'abrupt', 'error_db': [9.0]}, 'reasons': [moved]}],
            'exposure': [], 'ended': 'completed'}
        (row,) = reading.climb(dataclasses.replace(model, header=header))['abrupt']
        assert (row['asked_db'], row['from_ceiling_db']) == (pytest.approx(-12.02, abs=0.01), -6)
        return row['reasons']

    kept = held().read().header['levels'][1]['resonances']
    assert reasons([]) == [f'{moved} {reading.NO_PEAK}']
    assert reasons(kept) == [moved], 'a level that found it says no more'
    rust = (Path(__file__).parents[1] / 'crates/hertzforge-article-model/src/header.rs').read_text()
    assert reading.NO_PEAK in re.sub(r'\\\n\s*', '', rust), 'the control service says the same'


def test_the_typed_ceiling_and_what_the_levels_do_not_certify_are_told():
    from hertzforge.io import article_model

    (said,) = section._climb(article_model.read(GOLDEN / 'article_model_climb'))
    assert 'Ceiling typed by A. Person: ' in said['text']
    assert 'Highest level played: ' in said['text']
    assert 'does not certify any level as safe for another signal' in said['text']


def test_a_model_with_a_typed_ceiling_and_reading_errors_has_both():
    from hertzforge.io import article_model

    climbed = article_model.read(GOLDEN / 'article_model_climb')
    header = copy.deepcopy(climbed.header)
    for level in header['levels']:
        for found in level['resonances']:
            found['f_error_hz'] = 1.0
    header['content_hash'] = content_hash(header)
    block = (GOLDEN / 'article_model_climb' / 'model.bin').read_bytes()
    blocks = built(ArticleModel(header, block))
    assert 'Ceiling typed by A. Person: ' in words(blocks)
    (table,) = [b for b in blocks if b['kind'] == 'table' and 'Resonances' in b['caption']]
    assert table['headers'][4:6] == ['Change', 'Smallest Change Told']
    # 4 times the root sum square of two errors of 1 Hz, on 96 Hz: the 2 Hz are not told
    assert table['rows'][1][4:6] == ['None told', '5.9%']


def test_the_closing_reading_and_each_later_survey_are_told_beside_it():
    from hertzforge.io import article_model

    model = article_model.read(GOLDEN / 'article_model_climb')
    header = copy.deepcopy(model.header)
    header['climb']['closing_state'] = 'different'
    changed = dataclasses.replace(model, header=header)
    later = [{'verdict': 'current', 'size': None, 'label': 'Came Back After 25 min', 'by': 'Shell',
              'message': 'It matches the opening one.', 'started_unix': 1794241500.0}]
    (said,) = section._climb(changed, later)
    header['surveys']['gates'].update(current_below=0.0, changed_above=0.0)
    (large,) = section._climb(changed)
    assert 'At the end of the run: ✕ Different' in large['text'], 'marked by its size'
    first = said['text'].index('At the end of the run: △ Different at the End of the Run.')
    since = said['text'].index('by Shell: ✓ Came Back After 25 min. It matches the opening one.')
    assert first < since


def test_what_the_end_of_the_run_broke_off_is_told_as_left_out():
    from hertzforge.io import article_model

    model = article_model.read(GOLDEN / 'article_model_climb')
    header = copy.deepcopy(model.header)
    header['climb']['notes'] = [('Not finished, left out: the closing survey. It was stopped by A '
                                'after 3.2 s of drive.')]
    (said,) = section._climb(dataclasses.replace(model, header=header))
    assert '- △ Not finished, left out: the closing survey. It was stopped by A after' in said['text']


def test_the_checks_give_each_verdict_by_word_and_mark():
    table, said = built(held())[-2:]
    assert [row[3] for row in table['rows']] == [
        '✓ Current', '✓ Current', '△ Drifted', '○ Compared Only']
    # the last check was of another unit, so it is not the model's verdict
    assert 'Its verdict is Drifted' in table['caption']
    assert 'Resonance 1 went from 96 to 95.4 Hz (-0.62%).' in said['text']
    assert said['text'].count('\n- ') == 4, 'a line a check'
    # a reading and its gates in percent, as the Model Finder's screen has them
    assert re.search(r'differs by \d+\.\d%, at [\d.]+ Hz\..*The gates are \d+\.\d% and \d+\.\d%\.',
                     said['text'])
    assert not re.search(r'reads 0\.\d', said['text'])
    assert 'has not been checked' in words(built(held(ledger=False)))


def test_a_ledger_that_is_another_models_is_not_shown():
    model = held()
    model.ledger['model'] = 'sha256:' + '0' * 64
    blocks = built(model)
    assert 'the record of the checks cannot be shown' in words(blocks)
    assert blocks[0]['kind'] == 'table', 'the model itself still reads'


def test_an_altered_model_shows_the_reason_and_nothing_else():
    good = held()
    spoiled = ArticleModel(good.header, good.block[:-1] + bytes([good.block[-1] ^ 1]),
                           good.ledger)
    (only,) = built(spoiled)
    assert only['kind'] == 'text' and 'refused' in only['text'] and 'hash' in only['text']
    project = Project('B')
    project.add('Model', spoiled)
    page = render_html(Report('R', [dict(BLOCK)]), project)
    assert 'Example Bracket' not in page and good.model_hash not in page


def test_a_source_that_is_no_article_model_draws_nothing():
    assert section.build(BLOCK, {}) is None
    assert section.build(BLOCK, {'Model': object()}) is None


@pytest.fixture
def project():
    project = Project('Bracket')
    project.add('Model', held())
    project.add('Report', Report('R', [dict(BLOCK)]))
    return project


def test_the_page_and_the_shell_draw_the_same_lines(project):
    page = render_html(project['Report'], project)
    assert f'"pattern": {json.dumps(list(LINE_PATTERNS[1]))}, "style": "dashed"' in page
    blocks = views.page_blocks(project['Report'], project)
    assert [block['label'] for block in blocks if block['label']] == [
        'Table 1', 'Figure 1', 'Figure 2', 'Figure 3', 'Table 2', 'Table 3']
    series = blocks[1]['views'][0]['series']
    assert [(one['dash'], one['dash_name']) for one in series] == [
        ([], 'solid'), ([7.0, 4.0], 'dashed')]


def test_the_line_patterns_hold_with_the_plot_conventions_on(project):
    from hertzforge.report import page

    _css, js = page.page_parts(['plot_conventions'])
    assert 'if (curve.pattern) return curve.pattern;' in js
    project.report_features('Report', enable=['plot_conventions'])
    assert '"pattern": [7, 4]' in render_html(project['Report'], project)


def test_the_menu_offers_it_once_the_project_holds_one(project):
    assert ('article_model', 'Article Model') in insert_options(project)
    assert 'article_model' not in dict(insert_options({}))
    assert source_options(BLOCK, project) == ['Model']
    at = report_editor.insert(project['Report'], 'article_model', None, dict(project))
    assert project['Report'].blocks[at] == BLOCK
    symbolic = {**BLOCK, 'source': '@basis:ArticleModel'}
    assert section.build(symbolic, dict(project), project.object_groups) is not None


def test_the_editor_picks_the_gauge_and_the_drive(project):
    fields = {f['field']: f for f in report_editor.pane(project, 'Report', 0)['block']['fields']}
    assert fields['gauge']['options'] == [
        ['', '(first control gauge)'], ['1', '1, Base'], ['2', '2, Arm'], ['3', '3, Tip']]
    assert [value for value, _ in fields['drive']['options']] == ['', '4', '5']
    report_editor.operate(project, 'Report', {'op': 'field', 'at': 0, 'field': 'gauge',
                                              'value': '3'})
    assert project['Report'].blocks[0]['gauge'] == '3'
    with pytest.raises(ProtocolError, match='gauge'):
        report_editor.operate(project, 'Report', {'op': 'field', 'at': 0, 'field': 'gauge',
                                                  'value': '9'})


def test_a_skeleton_counts_it_among_the_results(project):
    project.report_features('Report', enable=[skeleton.FEATURE])
    page = render_html(project['Report'], project)
    assert 'Example Bracket' in page and 'Checks of the model' in page


def test_a_time_driven_reads_as_on_the_models_page():
    from hertzforge.core.article_model_reading import time_words

    assert [time_words(t) for t in (0.3, 47.25, 119.94, 332.4, 3600.0)] == [
        '0.3 s', '47.2 s', '119.9 s', '5 min 32 s', '60 min 0 s']
    assert time_words(332.4, lower_bound=True) == 'at least 5 min 32 s'
