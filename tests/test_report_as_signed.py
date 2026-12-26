"""The specification sheet and the derivation report as the person who signs them reads them: what a
revision holds and nothing of the one before it, words and not a program's own keys, the bands, the
figures and the hour a signature stands on, and what changed since the last revision."""

from __future__ import annotations

import re
import time

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import (
    DENSITY,
    MANY,
    SHEETS,
    G,
    even,
    issued,
    matrix,
    pages,
    random,
    record_of_motion,
    said_on_each_page,
    sheet_of,
    shock,
    told_of,
    tones,
)

from hertzforge.core.data import ShockSpecification, Specification
from hertzforge.core.derivation import named_content
from hertzforge.core.ranges import figures, lasting_whole
from hertzforge.core.report import Report
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.wording import when_said
from hertzforge.record import RecordError, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report.revision_change import change_since
from hertzforge.report.shown import held as in_text
from hertzforge.report.shown import in_units
from hertzforge.report.views import page_blocks
from hertzforge.service.ops_environment import STAGE_LABELS
from hertzforge.units import SYSTEMS

IN_G = SYSTEMS['m-kg-N-s (g)']


def text_of(blocks):
    return '\n'.join(in_units(block.get('text', ''), IN_G) for block in blocks)


def facts(project, name='Record'):
    page = told.sheet(project[name], project['Life'], project, told.AS_SHOWN)
    return {name: in_units(line, IN_G) for name, line in page['facts']}


def flat(level, **limits):
    """One channel of one level, in g**2/Hz."""
    values = np.full((1, 2), level * G ** 2)
    return Specification([20.0, 2000.0], values, response_dof=['1Z+'], reference_dof=['1Z+'],
                         **{name: values * by for name, by in limits.items()}, **DENSITY)


def two_revisions(kind, first, second, finding=(), seconds=()):
    from test_derivation_report import flight

    from hertzforge import Project
    from hertzforge.core.derivation import DerivationRecord
    from hertzforge.core.environment import Environment

    found = list(finding) or [None, None]
    set_to = [{'test_duration': each} for each in seconds] or [{}, {}]
    p = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=600.0)
    p.add('Flight', flight())
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    record = 'Record'
    for k, (spec, each, given) in enumerate(zip((first, second), found, set_to, strict=True)):
        name = p.add(f'Spec {k + 1}', spec)
        p.append_step(record, 'margin_duration', 'project.set_test_duration' if given else
                      'someone.elses_operation', given, dict.fromkeys(given, 'person'), ['Flight'],
                      [name], quality=[{'record': 'Flight', 'findings': [each.as_dict()]}]
                      if each else [])
        if each:
            p[record].accept(each.name, 'A. Person', f'Seen in {"AB"[k]}.',
                             of=named_content(p, each.name))
        accept_no_check(p)
        p.issue_derivation(record, 'A. Person', specification=name)
        if not k:
            record = p.start_derivation('Life', 'Event', 'Record 2', 'Record', 1, None)
    return p


def steep(slope, low, high):
    return SpecifyFinding.of('profile_slope', measured=slope, unit='dB/octave', record_name='Flight',
                             bands=[(low, high)], effect=f'It rises {slope} dB an octave.')


# ---- a revision's own findings ----------------------------------------------------------------


@pytest.mark.parametrize(('kind', 'made'), [
    ('random', lambda: (flat(0.1), flat(0.2))), ('shock', lambda: (shock(), louder_shock())),
    ('random_and_tones', lambda: (tones(2.0), tones(3.0)))])
def test_a_revision_counts_only_what_was_accepted_of_what_it_holds(kind, made):
    p = two_revisions(kind, *made(), finding=(steep(60.74, 579.0, 619.0),
                                               steep(62.95, 619.0, 659.0)))
    assert facts(p)['Findings'].startswith('2 accepted by a person')    # and that no check was made
    assert facts(p, 'Record 2')['Findings'].startswith('2 accepted by a person')    # and that no check was made
    told_b = text_of(told.specification_blocks(p, 'Spec 2'))
    assert 'Seen in B.' in told_b
    # what was accepted in A is said once, as holding no longer, and settles nothing here
    assert '60.74 dB/octave: accepted' not in told_b
    said = [line for line in told_b.splitlines() if 'Seen in A.' in line or 'for revision A' in line]
    assert len(said) == 1 and said[0].endswith('**No longer holds: the data changed**')
    # and it is still in the report of revision A
    assert 'Seen in A.' in text_of(told.specification_blocks(p, 'Spec 1', 'A'))


def louder_shock():
    return ShockSpecification.from_breakpoints([10.0, 100.0], [20.0, 200.0], '1Z+', q=25.0,
                                               per_octave=3, ordinate_unit='g')


# ---- words, and not a program's own keys --------------------------------------------------------


def quality_of(*entries):
    _sheet, report, _page = told_of('random', random(), quality=[
        {'record': 'Flight', 'channels': ['1Z+'], **each} for each in entries])
    return report.split('### Data Quality')[1].split('\n### ')[0]


def test_the_bands_over_a_limit_are_one_line():
    """As a step records them: a line alone is 'from 25 Hz', a band 'from 40 to 44 Hz'."""
    notes = [f'Over by more than 1.5 dB from {low} Hz' for low in range(25, 60, 2)] + [
        'Over by more than 1.5 dB from 80 to 84 Hz']
    said = quality_of({'notes': notes})
    assert said.count('Over by more than 1.5 dB') == 1, said


def test_bands_over_a_limit_near_each_other_are_one_range():
    """A hundred slivers of one hump are one range, with the most over it and where that is."""
    from types import SimpleNamespace

    from hertzforge.service.ops_specify_random import _over_said, _ranges_over

    f = np.arange(20.0, 2001.0)
    over = np.where((f >= 100) & (f <= 200) & (f % 2 == 0), 2.0, 0.5)
    over[f == 150.0], over[(f >= 1000) & (f <= 1010)] = 3.25, 1.75
    strip = SimpleNamespace(frequencies=f, db=over, amount_db=1.5, bands=[
        *((float(low), float(low)) for low in range(100, 201, 2)), (1000.0, 1010.0)])
    ranges = _ranges_over(strip)
    assert ranges == [(100.0, 200.0, 3.25, 150.0), (1000.0, 1010.0, 1.75, 1000.0)]
    assert _over_said(1.5, ranges) == [
        'Over by more than 1.5 dB in 2 ranges from 100 to 1010 Hz, the most 3.25 dB at 150 Hz']
    assert _over_said(1.5, ranges[1:]) == [
        'Over by more than 1.5 dB from 1000 to 1010 Hz, the most 1.75 dB at 1000 Hz']
    assert _over_said(1.5, []) == []


def test_a_repair_is_said_in_words_with_its_unit():
    """As `core.screening.Repair.as_dict` records them."""
    key = ['1Z+', 'acceleration', None]
    said = quality_of({'repairs': [
        {'kind': 'align', 'samples': 739872, 'largest_change': 225.4 * G, 'runs': [],
         'settings': {'skew_seconds': 0.0123, 'whole_samples': 25, 'part_sample': 0.19,
                      'half_width': 32}, 'channel': '1Z+', 'cleared': {},
         'marked': {'gap': [[0, 25], [749961, 750000]]}, 'key': key},
        {'kind': 'interpolate', 'samples': 8, 'largest_change': 0.0,
         'runs': [[100, 105], [900, 903]], 'settings': {'method': 'linear', 'longest': 8},
         'channel': '1Z+', 'cleared': {'gap': [[100, 105], [900, 903]]}, 'marked': {}, 'key': key},
        {'kind': 'high_pass', 'samples': 750000, 'largest_change': 2.0 * G, 'runs': [],
         'settings': {'corner': 5.0, 'order': 4, 'filter': 'Butterworth'}, 'channel': '1Z+',
         'cleared': {}, 'marked': {}, 'key': key}]})
    said = in_units(said, IN_G)
    for words in ('`1Z+` moved 12.3 ms earlier to line up with the others',
                  '64 samples at its ends marked missing',
                  '8 missing samples of `1Z+` filled with straight lines, in 2 places',
                  '`1Z+` high-pass filtered at 5 Hz, order 4', '225.4 g', '2 g'):
        assert words in said, said
    for raw in ('739872', 'key', 'none', 'marked gap', '749961', 'half width', 'skew seconds'):
        assert raw not in said, said


def test_a_waveforms_repairs_are_said_in_the_same_words():
    p = issued('replication', record_of_motion(), quality=[{
        'record': 'Flight', 'conditioning': [], 'taper_s': 0.0, 'repairs': [
            {'kind': 'remove_mean', 'samples': 1000, 'largest_change': 0.5 * G, 'runs': [],
             'settings': {'order': 0}, 'channel': '1Z+', 'cleared': {}, 'marked': {},
             'key': ['1Z+', 'acceleration', None]}]}])
    assert facts(p)['Repairs'].startswith('mean of `1Z+` removed')


def test_the_stages_are_called_what_the_app_calls_them():
    assert told.STAGE_WORDS == STAGE_LABELS


@pytest.mark.parametrize('kind', ['random of long texts', 'shock', 'tones', '6 controls',
                                  'several shakers at a limit', 'replication',
                                  'random of long names'])
def test_the_report_does_not_point_to_itself(kind):
    said = text_of(told.specification_blocks(SHEETS[kind]()))
    assert 'the derivation report' not in said and 'rest is in this report' not in \
        said.split('## Derivation of')[0]


def test_only_a_sheet_begins_a_page_of_the_report():
    """Every other section follows the one before it on the same page."""
    for kind in ('random with limits', 'shock', 'tones', '2 controls'):
        blocks = told.specification_blocks(SHEETS[kind]())
        new = [block['text'] for block in blocks if block.get('new_page')]
        assert [each.startswith('## Specification Sheet') for each in new] == [True]
        first = next(k for k, block in enumerate(blocks) if block.get('new_page'))
        # and what is not of the sheet is ahead of it, so that nothing begins under one
        assert not any('## Derivation of' in block.get('text', '') for block in blocks[first:])


def test_one_thing_has_one_name():
    p = issued('random', random(), {'exponent': 4.0, 'test_duration': 60.0,
                                    'convention': 'asd_exponent'},
               quality=[{'record': 'Flight', 'asd_ratio': 1.2}])
    said = text_of(told.specification_blocks(p))
    assert 'power spectral density' in said
    assert not re.search(r'\bASDs?\b|[Aa]utospectral', said)


# ---- what a signature stands on -----------------------------------------------------------------


def test_a_level_has_four_figures_with_the_zeros_that_end_it():
    assert [figures(each) for each in (0.0135, 0.125, 30.0, 6.3561, 1234.56, 0.0, 9.99996, 2.5e-9)] == [
        '0.01350', '0.1250', '30.00', '6.356', '1235', '0', '10.00', '2.500e-09']
    sheet = text_of(sheet_of(issued('random', flat(0.0135))))
    assert '| 20 | 0.01350 |' in sheet, sheet
    assert '| 20 |  |' not in sheet
    # a text written before says what it said
    assert in_units('{{si:2.0:acceleration}}', SYSTEMS['m-kg-N-s']) == '2 m/s²'
    assert in_units(in_text(2.0, 'acceleration', full=True), SYSTEMS['m-kg-N-s']) == '2.000 m/s²'


@pytest.mark.parametrize(('kind', 'made', 'level'), [
    ('shock', shock, '10.00'), ('random_and_tones', tones, '2.000')])
def test_the_levels_of_every_kind_have_their_zeros(kind, made, level):
    assert f'| {level} |' in text_of(sheet_of(issued(kind, made())))


def test_a_specification_with_no_limits_is_drawn_in_the_bands_the_app_draws():
    """Told apart by their dash and by words, and said not to be the specification's."""
    p = issued('random', flat(0.1))
    (_text, plot, *_rest) = sheet = sheet_of(p)
    said = facts(p)['Tolerance']
    assert said.startswith('alarm +3 dB, −3 dB; abort +6 dB, −6 dB') and 'states none' in said
    assert 'alarm limits dashed, abort limits dotted' in plot['caption']
    (view,) = next(block['views'] for block in page_blocks(Report('One', sheet), p, IN_G)
                   if block['kind'] == 'figure')
    lines = {each['name']: each for each in view['series'] if each.get('dash')}
    assert {name: each['dash_name'] for name, each in lines.items()} == {
        'Alarm, lower': 'dashed', 'Alarm, upper': 'dashed', 'Abort, lower': 'dotted',
        'Abort, upper': 'dotted'}
    assert np.allclose(lines['Abort, upper']['y'], 0.1 * 10 ** 0.6, rtol=2e-3)
    assert not p['Spec'].limits, 'the specification itself is as it was issued'
    # and one that states its own is drawn in those alone
    stated = issued('random', flat(0.1, abort_upper=2.0))
    assert 'states none' not in facts(stated)['Tolerance']
    assert 'dashed' not in sheet_of(stated)[1]['caption']


@pytest.mark.parametrize('channels', [2, 4])
def test_every_control_is_drawn_in_its_bands(channels):
    p = issued('random', even(channels, 3))
    for block in sheet_of(p):
        if block['kind'] == 'plot':
            assert 'alarm limits dashed, abort limits dotted' in block['caption']


def test_the_sheet_says_the_level_the_shorter_test_added():
    p = issued('random', flat(0.1), {'test_duration': 60.0, 'exponent': 7.0}, quality=[
        {'record': 'Flight', 'service_duration': 1200.0, 'level_db': 2.408,
         'compression_db': 2.408, 'earlier_db': 0.0}])
    assert 'on test 60 s for 20 min (1,200 s) of service, level added 2.408 dB' in \
        facts(p)['Duration']


def test_a_duration_is_written_one_way():
    assert [lasting_whole(each) for each in (45.0, 1200.0, 5400.0, 90000.0)] == [
        '45 s', '20 min (1,200 s)', '1.5 h (5,400 s)', '25 h (90,000 s)']


@pytest.fixture
def phoenix(monkeypatch):
    monkeypatch.setenv('TZ', 'America/Phoenix')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_time_is_the_clocks_with_its_zone(phoenix, monkeypatch):
    assert when_said('2026-12-24T10:24:42+00:00') == '2026-12-24 03:24 MST (UTC-7)'
    assert when_said('2026-12-24T10:24:42') == '2026-12-24 10:24'
    monkeypatch.setenv('TZ', 'Asia/Kolkata')
    time.tzset()
    assert when_said('2026-12-24T10:24:42+00:00') == '2026-12-24 15:54 IST (UTC+5:30)'
    monkeypatch.setenv('TZ', 'UTC')
    time.tzset()
    assert when_said('2026-12-24T03:24:42-07:00') == '2026-12-24 10:24 UTC'


@pytest.mark.parametrize('kind', ['random', 'random with limits', 'shock', 'tones', 'tones alone',
                                  '2 controls', '6 controls', 'several shakers at a limit',
                                  'a field mapped to 6 controls', 'replication'])
def test_every_sheet_has_its_lines_to_sign_at_its_foot(kind, tmp_path):
    p = SHEETS[kind]()
    sheet = sheet_of(p)
    drawn = page_blocks(Report('One', sheet), p, IN_G)[-1]['html']
    assert re.findall(r'(Prepared by|Approved by|Date)', drawn) == [
        'Prepared by', 'Date', 'Approved by', 'Date']


@pytest.mark.parametrize('kind', ['random', 'random with limits', 'shock', 'tones alone',
                                  'replication'])
def test_a_sheet_of_one_control_is_one_page_with_everything_on_it(kind, tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    p = SHEETS[kind]()
    report = told.sheet_report(p)
    left = re.findall(r'\| Not here \| (.*) \|', report.blocks[0]['text'])
    # a waveform has no table to leave out, and the page says that
    assert left == (['A waveform has no table: the plot shows it.'] if kind == 'replication' else [])
    p.add('Printed', report)
    out = p.export_report_pdf('Printed', str(tmp_path / 'sheet.pdf'))
    with open(out, 'rb') as file:
        assert pages(file.read()) == 1
    (said,) = said_on_each_page(out)
    assert 'Prepared by' in said and 'Approved by' in said and said.count('Date') == 2


def test_what_was_lost_with_the_level_is_on_the_sheet():
    finding = SpecifyFinding.of('losses_follow_level', record_name='Flight', channel_name='1Z+',
                                measured=1.2, unit='dB',
                                measure='low over the whole band, or more')
    p = issued('random', random(), quality=[{'record': 'Flight', 'channels': ['1Z+'],
                                             'dropped_level_db': 4.51,
                                             'findings': [finding.as_dict()]}],
               accept=finding.name)
    said = facts(p)['Lost data']
    assert 'the frames left out were 4.51 dB louder' in said and 'reads low' in said
    # a record made before that was a finding
    p = issued('random', random(), quality=[{'record': 'Flight', 'channels': ['1Z+'],
                                             'dropped_level_db': 4.51}])
    assert '4.51 dB louder' in facts(p)['Lost data']
    assert 'Lost data' not in facts(issued('random', random(), quality=[
        {'record': 'Flight', 'channels': ['1Z+'], 'dropped_level_db': -2.0}]))


# ---- a revision against the one before -----------------------------------------------------------


def test_a_revision_says_how_far_its_level_and_its_time_moved():
    by = 10.0 ** (-0.83 / 10.0)
    p = two_revisions('random', flat(0.1), flat(0.1 * by), seconds=(60.0, 1200.0))
    said = 'Revision B against A: overall level -0.83 dB; time on test 20 min (1,200 s), was 60 s'
    assert facts(p, 'Record 2')['Change'] == said
    assert said in text_of(told.specification_blocks(p, 'Spec 2')).split('## Specification Sheet')[0]
    assert 'Change' not in facts(p)
    change = change_since(p, p['Record 2'])
    assert change['before'] == 'A' and change['words'] == said.partition(': ')[2]
    assert change['level_db'] == pytest.approx([-0.83, -0.83], abs=1e-6)
    assert (change['duration_s'], change['duration_before_s']) == (1200.0, 60.0)


@pytest.mark.parametrize(('kind', 'made', 'words'), [
    ('shock', lambda: (shock(), louder_shock()), 'largest level +6.02 dB'),
    ('random_and_tones', lambda: (tones(2.0), tones(4.0)), 'largest peak +6.02 dB'),
    ('random', lambda: (matrix(4, 5), louder_matrix()), 'overall level +3.01 dB at 1Z+, unchanged at the other 3 controls')])
def test_every_kind_says_its_change(kind, made, words):
    p = two_revisions(kind, *made())
    assert facts(p, 'Record 2')['Change'].startswith(f'Revision B against A: {words}')


def test_a_revision_names_the_controls_taken_out_and_added_before_its_level():
    def held(*dofs):
        one = flat(0.1)
        return Specification(one.abscissa, np.repeat(one.ordinate[:1], len(dofs), axis=0),
                             response_dof=list(dofs), ordinate_dim='acceleration**2/frequency')

    p = two_revisions('random', held('1Z+', '2Z+'), held('2Z+', '3Z+', '4Z+'))
    assert facts(p, 'Record 2')['Change'].startswith(
        'Revision B against A: control 1Z+ taken out; controls 3Z+, 4Z+ added; overall level ')


def louder_matrix():
    spec = matrix(4, 5)
    spec.ordinate[0] *= 2.0
    return spec


def test_a_revision_whose_earlier_one_is_gone_says_so():
    p = two_revisions('random', flat(0.1), flat(0.2))
    del p['Spec 1']
    assert facts(p, 'Record 2')['Change'] == (
        'The project does not hold revision A as it was issued, so the change from it is not known')


def test_a_revision_not_issued_yet_is_compared_too():
    p = two_revisions('random', flat(0.1), flat(0.2))
    record = p.start_derivation('Life', 'Event', 'Record 3', 'Record 2', 0, None)
    p.add('Spec 3', flat(0.1))
    p.append_step(record, 'combine', 'someone.elses_operation', {}, {}, ['Flight'], ['Spec 3'])
    change = change_since(p, p[record], 'Spec 3')
    assert change['before'] == 'B' and change['level_db'] == pytest.approx([-3.0103] * 2, abs=1e-3)


@pytest.mark.parametrize('kind', list(SHEETS))
def test_no_sheet_uses_a_program_key(kind):
    p = issued('random', random(), MANY) if kind == 'random' else SHEETS[kind]()
    assert 'autospectral' not in text_of(sheet_of(p))
