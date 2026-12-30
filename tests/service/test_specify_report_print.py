"""What a derivation report and a specification sheet print, read as a person reads the page: no
name only code has, each fact once, nothing drawn that says nothing, and pages that hold together."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from issue_checks import accept_no_check
from work import calls

from hertzforge import Project
from hertzforge.core import data
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.report import Report
from hertzforge.figure import print_pdf
from hertzforge.record import RecordError, find_chrome
from hertzforge.report import derivation_body as body
from hertzforge.report.shown import in_units
from hertzforge.report.views import page_blocks
from hertzforge.service import reports
from hertzforge.units import SYSTEMS

from .specify_states import ask, done, state

UNITS = SYSTEMS['m-kg-N-s (g)']
#: a prepared project of each kind a specification has
KINDS = ('issued', 'reference issued', 'shock issued', 'pulse issued', 'tones issued',
         'sines issued', 'replicated issued', 'mimo_sine issued', 'mimo_shock issued',
         'mimo_mixed issued', 'mimo_twr issued', 'playback issued')
#: a name as code has it, a time as a file has it, a value as Python writes it, a path
CODE = re.compile(r"\b[a-z]+_[a-z_]+\b|\bproject\.\w|\d\d\d\d-\d\d-\d\dT\d|\bNone\b(?=[,)\]])"
                  r"|\[\'|\{\'|Traceback|/Users/|\bnp\.")
HASH = re.compile(r'\b[0-9a-f]{40,}\b')


def lines_of(project, template='specify', **given):
    """Every line of a report of a project's specifications, its tables and its captions."""
    name = project.generate_report(template, **given)
    out = []
    for block in project[name].blocks:
        said = in_units(block['text'], UNITS) if block['kind'] == 'text' else block['caption']
        out += said.split('\n')
    for block in page_blocks(project[name], project):
        for view in block.get('views', ()):
            out += [str(view.get('title', '')), *(str(line['name']) for line in view['series'])]
    return out


@pytest.mark.parametrize('kind', KINDS)
def test_no_line_of_a_sheet_or_a_report_is_words_only_code_has(kind):
    """R2 and R3, over every kind: the record's own hash is printed once, where it is reproduced."""
    project = state(kind)[0]
    lines = lines_of(project)
    # an operation by a name no version of the program has is the record's own word for it
    found = [line for line in lines if CODE.search(re.sub(r'`any\.\w+`', '', line))]
    assert found == []
    whole = [line for line in lines if HASH.search(line)]
    assert len(whole) == 1 and 'SHA-256' in whole[0]
    assert not any(HASH.search(line) for line in lines_of(project, 'specify_sheet'))
    assert not any(re.search(r'\b1 [a-z]+s\b(?! )', line) and re.search(
        r'\b1 (drives|channels|records|times|shocks|steps|findings)\b', line) for line in lines)


@pytest.mark.parametrize('kind', KINDS)
def test_a_sheet_of_every_kind_draws_its_lines_and_says_which_is_which(kind):
    """A plot, with each limit it has in a style the page names."""
    project = state(kind)[0]
    (_sheet, *_rest), = [project[project.generate_report('specify_sheet')].blocks],
    figures = [block for block in page_blocks(project[list(project)[-1]], project)
               if block['kind'] == 'figure']
    assert figures and all(view['series'] for each in figures for view in each['views'])
    for each in figures:
        for view in each['views']:
            finite = [np.asarray(line['y'], dtype=float) for line in view['series']]
            assert all(np.isfinite(y).any() for y in finite), 'a line with nothing in it'
        names = {line['name'] for view in each['views'] for line in view['series']}
        if any('larm' in name or 'bort' in name for name in names):
            said = f'{each["caption"]} {each.get("panels")}'
            assert 'dashed' in said and 'dotted' in said


# ---- names and texts as they were written --------------------------------------------------------


def one_of(name='Spec', by='A. Person', source='Flight', level=9.6):
    """One flat specification issued from one record, by the names given."""
    f = np.arange(20.0, 2001.0, 20.0)
    held = {'ordinate_dim': 'acceleration**2/frequency', 'ordinate_unit': '(m/s**2)**2/Hz'}
    p = Project('One')
    flight = data.Psd(f, np.ones((1, f.size)), response_dof=['1Z+'], **held)
    flight.source = data.HARDWARE
    p.add(source, flight)
    life = Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    life.add_source('Event', source, p[source], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    p.append_step('Record', 'combine', 'any.combine', {}, {}, [source])
    spec = data.Specification([20.0, 2000.0], np.full((1, 2), level), response_dof=['1Z+'],
                              reference_dof=['1Z+'], **held)
    p.add(name, spec)
    p.append_step('Record', 'shape', 'any.shape', {}, {}, [source], [name])
    for finding in list(p['Life'].event('Event')['sources']):
        assert finding['object'] == source
    p['Record'].accept(f'Record not screened ({source}): Nobody looked for faults in it: a spike '
                       'or a clipped stretch in it is in the specification', 'A. Person', 'Known.')
    accept_no_check(p)
    p.issue_derivation('Record', by, specification=name)
    return p


def test_a_name_is_printed_letter_for_letter():
    p = one_of(name='A *b* __c__', by='P **Q** `R` <i>')
    pages = reports.page_views(p, {'name': reports.generate(p, {'template': 'specify'})})
    html = '\n'.join(block.get('html', '') for block in pages['blocks'])
    assert '<strong>Q' not in html and '<em>b' not in html and '<i>' not in html
    text = re.sub(r'<[^>]+>', '', html)
    assert 'P **Q** `R` &lt;i&gt;' in text and 'A *b* __c__' in text


# ---- several controls ----------------------------------------------------------------------------


def density(count, lines, seed, simulated=True, apart=False):
    """A matrix of `count` channels, each pair moving together in part; with `apart` the first
    two not at all."""
    f = np.arange(1, lines + 1) * 10.0
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(count, count + 8)) + 1j * rng.normal(size=(count, count + 8))
    turned = a[None] * np.exp(1j * f[:, None] * np.arange(count + 8) * 1e-3)[:, None, :]
    matrix = np.einsum('lik,ljk->ijl', turned, turned.conj()) / (count + 8)
    if apart:
        matrix[0, 1] = matrix[1, 0] = 0.0
    names = [f'{k + 1}Z+' for k in range(count)]
    out = data.Psd(f, matrix.reshape(count * count, lines),
                   response_dof=[name for name in names for _ in names],
                   reference_dof=names * count, ordinate_dim='acceleration**2/frequency',
                   ordinate_unit='(m/s**2)**2/Hz')
    out.statistical_dof = np.full(count * count, 400.0)
    out.source = data.SIM if simulated else data.HARDWARE
    return out


def several(count, lines=40, service_seconds=600.0, **given):
    """A reference matrix of so many controls, issued from two runs."""
    p = Project(f'Matrix {count}')
    done(p, 'new_environment', name='Life')
    done(p, 'add_environment_event', environment='Life', event='Cruise', kind='random',
         duration_s=60.0)
    for k, name in enumerate(('Run 1', 'Run 2')):
        p.add(name, density(count, lines, k, **given))
        done(p, 'add_environment_source', environment='Life', event='Cruise', source=name,
             source_class='field')
    done(p, 'start_derivation', environment='Life', event='Cruise', name='Record')
    made = done(p, 'derive_reference_matrix', source='Run 1', more='Run 2', exponent=7.0,
                service_seconds=service_seconds, test_seconds=60.0, margin_db=3.0, derivation='Record')[0]
    accept_no_check(p)
    answer = ask(p, 'issue_derivation', with_open=True, specification=made, by='A. Person', derivation='Record')
    assert answer.kind == 'ok', answer.said
    return p


@pytest.fixture(scope='module')
def twelve():
    return several(12, 200)


def test_no_line_of_a_report_of_twelve_controls_runs_over_a_page(twelve):
    """Once one item of 11235 characters. What a step found is a table with a row a thing."""
    name = twelve.generate_report('specify')
    html = '\n'.join(block.get('html', '') for block in page_blocks(twelve[name], twelve))
    items = re.findall(r'<(?:li|td)[^>]*>(.*?)</(?:li|td)>', html, re.DOTALL)
    assert max(len(re.sub('<.*?>', '', each)) for each in items) < 1500
    said = [line for block in twelve[name].blocks if block['kind'] == 'text'
            for line in block['text'].split('\n') if len(line) > 60]
    # a table's head stands over every table, and a value nobody set is a row of each source
    again = {line for line in said if said.count(line) > 1 and not line.startswith('| Of |')}
    assert not again, 'said twice'


def test_a_pair_with_no_cross_term_has_no_phase_drawn():
    project = several(4, apart=True)
    name = project.generate_report('specify')
    drawn = [line for block in page_blocks(project[name], project)
             for view in block.get('views', ()) for line in view.get('series', ())
             if 'hase' in f'{view.get("title")} {view["y"]["label"]}']
    assert drawn and not any(np.all(np.asarray(line['y'], dtype=float) == 0.0) for line in drawn)


@pytest.mark.parametrize(('count', 'most'), [(24, 70), (64, 160)])
def test_a_report_of_many_controls_draws_few_plots(count, most):
    """With 24 controls the page drew some 600 plots and a browser that printed it passed 9 GB;
    with 64 the blocks alone took 48 s. What is left is a plot a
    channel, and of the cross terms the six most coherent."""
    project = several(count)
    blocks = page_blocks(project[project.generate_report('specify')], project)
    assert sum(len(block.get('views', ())) for block in blocks) <= most


def test_the_work_of_a_report_grows_no_faster_than_its_pairs_of_controls():
    def made(count):
        project = several(count)
        return calls(lambda: page_blocks(project[project.generate_report('specify')], project))[0]
    # 528 pairs to 78; each pair read once for each control would be 18 to 1
    assert made(32) < 528 / 78 * made(12)


# ---- printed -------------------------------------------------------------------------------------


def printed(project, name, folder):
    """The text of each page of a printed report, and its lines as they are laid out."""
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    if shutil.which('pdftotext') is None:
        pytest.skip('pdftotext reads the printed page')
    path = Path(folder) / 'report.pdf'
    print_pdf(project._viewer_export(name, UNITS), str(path))
    said = subprocess.run(['pdftotext', '-layout', str(path), '-'], capture_output=True, text=True,
                          check=True).stdout
    return said.split('\f')[:-1]


@pytest.fixture(scope='module')
def folder_of_eight(tmp_path_factory):
    return tmp_path_factory.mktemp('eight')


@pytest.fixture(scope='module')
def eight(folder_of_eight):
    project = several(8, 200)
    return printed(project, project.generate_report('specify'), folder_of_eight)


def test_the_scale_of_a_map_is_printed(eight, folder_of_eight):
    """It is a background, which a page is printed without: an empty box from 0 to 1."""
    assert any('the most coherence of each pair' in ' '.join(page.split()) for page in eight)
    assert b'/ShadingType' in (folder_of_eight / 'report.pdf').read_bytes()


def test_the_contents_say_the_page_each_part_is_on(eight):
    front = eight[0]
    assert 'Contents' in front
    entries = [(said, page) for said, page in re.findall(
        r'^ *(\S.*?)[ .]+(\d+) *$', front.split('Contents')[1], re.MULTILINE)
        if not said.startswith('Page ')]
    assert len(entries) > 8
    flat = [re.sub(r'\s', '', page) for page in eight]
    for said, page in entries:
        assert re.sub(r'\s', '', said) in flat[int(page) - 1], said


def test_a_heading_is_on_the_page_of_what_it_heads(eight):
    left = [page for page in eight[1:] if 'Plots Not on the Sheet' in page]
    assert all('Figure' in page for page in left)
    # no page begins or ends a part with a heading and nothing under it, and none is blank
    assert all(len(re.sub(r'\s', '', page)) > 200 or 'Figure' in page for page in eight)


def test_a_long_name_and_a_small_number_are_whole_on_the_page(tmp_path):
    long = 'Unbroken_' + 'x' * 100
    project = one_of(source=long)
    pages = printed(project, project.generate_report('specify'), tmp_path)
    flat = [re.sub(r'\s', '', page) for page in pages]
    assert sum(long in page for page in flat) >= 1
    small = one_of(level=2.5e-6)
    sheet = printed(small, small.generate_report('specify_sheet'), tmp_path)
    assert len(sheet) == 1 and 'e-' in sheet[0]
    assert not re.search(r'\de-(\s|$)', sheet[0])


def test_a_report_of_24_controls_prints(tmp_path):
    """It once did not print in 21 minutes; the printing gives up long before."""
    project = several(24, 200)
    name = project.generate_report('specify')
    pages = printed(project, name, tmp_path)
    assert 5 < len(pages) < 40


# ---- which revision, and what the report is called -----------------------------------------------


@pytest.fixture
def revised():
    """A specification of two revisions, the second named as a next one is by the service."""
    project = state('issued')[0]
    first = project['Record'].specification['name']
    done(project, 'start_derivation', environment='Life', event='Cruise', name='Again',
         revises='Record', steps_kept='1')
    done(project, 'shape_profile', max_breakpoints=12, limit='Cruise Limit', shape='lines', max_overshoot_db=2.0, keep=True,
         derivation='Again')
    last = next(iter(reversed(project['Again'].steps)))['produced'][-1]['name']
    accept_no_check(project)
    answer = ask(project, 'issue_derivation', with_open=True, specification=last, by='B. Person',
                 derivation='Again')
    assert answer.kind == 'ok', answer.said
    return project, first


def test_the_sheet_is_of_the_revision_asked_for(revised):
    project, name = revised
    of = {letter: reports.generate(project, {'template': 'specify_sheet', 'specification': name,
                                             'revision': letter}) for letter in 'AB'}
    for letter, made in of.items():
        assert f'Revision {letter}, ' in project[made].blocks[0]['text']
        assert made.endswith(f', Revision {letter}')
    # a letter as a person types it
    small = reports.generate(project, {'template': 'specify_sheet', 'specification': name,
                                       'revision': 'b', 'name': 'Mine'})
    assert small == 'Mine' and project[small].blocks[0]['text'] == project[of['B']].blocks[0]['text']
    refused = ask_report(project, template='specify_sheet', specification=name, revision='Q')
    assert 'Q' in refused
    assert 'specification' in ask_report(project, template='specify_sheet', revision='A')


def ask_report(project, **params):
    from hertzforge.service.protocol import ProtocolError

    with pytest.raises(ProtocolError) as caught:
        reports.generate(project, params)
    return str(caught.value)


def test_a_report_is_called_what_it_is_of(revised):
    project, name = revised
    said = project.generate_report('specify', specification=name, revision='B')
    assert said == f'Derivation of {name}, Revision B'
    assert project.generate_report('specify_sheet', specification=name, revision='A') == (
        f'Specification Sheet of {name}, Revision A')
    assert project.generate_report('specify') == 'Specifications of Life'
    assert project.generate_report('specify', name='My own') == 'My own'
    assert project.generate_report('empty') == 'Report'


def test_revisions_are_in_order_and_one_that_was_replaced_is_short(revised):
    project, _name = revised
    text = '\n'.join(block['text'] for block in project[project.generate_report('specify')].blocks
                     if block['kind'] == 'text')
    assert text.index('superseded by revision B') < text.index('in force')
    parts = re.split(r'\n(?=## )', text)
    old = [each for each in parts if 'Revision A' in each.split('\n')[0]]
    new = [each for each in parts if each.startswith('## Derivation of')
           and 'Revision B' in each.split('\n')[0]]
    assert old and new and sum(map(len, old)) < len(new[0]) / 2


# ---- what other operations record, read where it is there ----------------------------------------


def test_what_a_reading_of_each_channel_says_alike_is_said_once():
    held = {'findings': [], 'quality': [
        {'step': 1, 'record': 'Run', 'channels': [f'{k}Z+'], 'share_used': 0.5, 'frames': 90 + k,
         'repairs': [], 'notes': [f'{k}Z+ is quiet.']} for k in range(1, 7)]}
    (row,) = body.quality_text(held, set()).splitlines()[2:]
    assert row.count('50 % of the record used') == 1 and row.count('no repairs') == 1
    assert '91 to 96 frames averaged' in row and '`Run` (6 channels)' in row
    assert row.count('is quiet') == 1


def test_a_reading_that_is_the_same_for_every_channel_is_one_line():
    """24 rows of nought were a page of a report of 24 controls."""
    # as long on test as in service: the cap takes nothing off the average, and the sum of one event
    # is the average
    said = '\n'.join(lines_of(several(6, service_seconds=60.0)))
    assert '#### Damage weighted sum over annex, Step 1\n\nThe same for all 6, `1Z+` to `6Z+`: ' \
        in said
    # one that differs keeps its rows, under the name of the one it is called after
    assert "#### Average under Miner sum, Step 1\n\n| Of |" in said


def test_a_matrix_is_counted_by_its_channels():
    said = '\n'.join(lines_of(several(6)))
    assert '| `Run 1` | field, simulated | 6 |' in said


def test_a_map_of_many_channels_is_on_one_page(tmp_path):
    """One of 64 rows ran on to a second page, with the names of its columns and its scale."""
    project = several(64, 8)
    blocks = project[project.generate_report('specify')].blocks
    project.add('Map', Report('Map', [each for each in blocks
                                      if each.get('mode') == 'coherence_map']))
    assert len(project['Map'].blocks) == 1
    (page,) = printed(project, 'Map', tmp_path)
    assert 'the most coherence of each pair' in ' '.join(page.split())


def test_a_range_whose_ends_print_the_same_is_one_value():
    assert body.bands_said([(20.0, 20.0001)]) == 'from 20 Hz'
    assert body.bands_said([(20.0, 30.0)]) == 'from 20 to 30 Hz'


def test_the_series_the_policy_and_the_model_show_no_hash_and_no_time_as_a_file_has_it():
    """The walk read 64-character hashes and 2026-12-24T12:02:19+00:00 in all three."""
    import json

    project, _params = state('tailor')
    for phase, by in (('before_measuring', 'A. Person'), ('tailored_setups', 'B. Person')):
        ask(project, 'sign_test_series', series='Series', phase=phase, by=by,
            policy='Policy')
    views = [ask(project, 'test_series', series='Series').views,
             ask(project, 'new_tailoring_policy', by='A. Person', name='Other', notches='without_person',
                 deepest_db=6.0, widest_octaves=0.5, basis='A reason',
                 two_people='required').views,
             ask(project, 'attach_article_model', article_model='Bracket',
                 specification='Spec').views]
    assert all(views), 'an operation that is refused shows nothing to look at'
    (model,) = views[-1]
    said = {row['label']: row['value'] for row in model['rows']}
    assert project['Bracket'].model_hash not in said.values()
    assert said['Last check'] == project['Bracket'].last_check.describe()
    text = json.dumps(views)
    assert not HASH.search(text)
    assert not re.search(r'\d\d\d\d-\d\d-\d\dT\d', text)
    assert 'UTC' in text
