"""What "changed since it was issued" means: what a report says, never how this build draws it.

`data/reports_issued_before_forms.hforge` was written by the code of commit 940de6d09, from before
an issue record named the form of its hash: three reports of the same words and two plots with
limits (one channel, and three), each issued through `reports.issue` with a PDF of one line. One
has the marking that was then the default, one a typed marking, and one none."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.core.report import Report
from hertzforge.report import identity as ri
from hertzforge.report import page, render_html, standing, viewer, views
from hertzforge.report.data_index import RECIPE_CAPTION
from hertzforge.report.first_index import as_issued
from hertzforge.report.viewer import page_text, read_viewer, viewer_html
from hertzforge.service import reports
from hertzforge.service.protocol import ProtocolError

EARLIER = Path(__file__).parent / 'data' / 'reports_issued_before_forms.hforge'
NAMES = ('Default', 'Typed', 'Blank')
FIELDS = {'number': 'HF-001', 'revision': 'A', 'laboratory': 'Bay 2', 'address': 'Here',
          'location': 'Bay 2', 'customer': 'A customer', 'contact': 'A. Contact',
          'received': '2026-11-01', 'tested': '2026-11-02', 'issued': '2026-11-03',
          'authorized': ['B. Signer']}


@pytest.fixture
def earlier(tmp_path):
    return hertzforge.load(shutil.copy(EARLIER, tmp_path / 'earlier.hforge'))


def _exported(project, name, tmp_path):
    return reports.export(project, {'name': name, 'path': str(tmp_path / 'out.html')})['path']


def _reissued(project, name, tmp_path):
    """The report issued by this build, as a draft of the same content would be."""
    project[name].identity = {}
    project.report_identity(name, **FIELDS)
    reports.issue(project, {'name': name, 'step': 'begin'})
    pdf = tmp_path / 'issued.pdf'
    pdf.write_bytes(b'%PDF-1.4\n')
    return reports.issue(project, {'name': name, 'step': 'record', 'path': str(pdf)})['entry']


@pytest.mark.parametrize('name', NAMES)
def test_a_report_issued_before_is_written_again(earlier, tmp_path, name):
    assert 'form' not in earlier[name].identity['record'][0]
    written = Path(_exported(earlier, name, tmp_path)).read_text(encoding='utf-8')
    assert read_viewer(written)['marking'] == {
        'Default': 'UNCLASSIFIED', 'Typed': 'Handle with care', 'Blank': ''}[name]


@pytest.mark.parametrize('name', NAMES)
@pytest.mark.parametrize('issued', ['before', 'now'])
@pytest.mark.parametrize('change', ['text', 'level', 'limit', 'caption', 'marking', 'title',
                                    'laboratory'])
def test_a_real_change_is_refused(earlier, tmp_path, name, issued, change):
    if issued == 'now':
        assert _reissued(earlier, name, tmp_path)['form'] == ri.FORM
        assert _exported(earlier, name, tmp_path)
    report = earlier[name]
    if change == 'text':
        report.blocks[0]['text'] = report.blocks[0]['text'].replace('0.02', '0.03')
    elif change == 'level':
        earlier['Spec 3'].ordinate[2, 1] *= 1.01
    elif change == 'limit':
        earlier['Spec 3'].limits['abort_upper'][2, 1] *= 1.01
    elif change == 'caption':
        report.blocks[1]['caption'] = 'Another'
    elif change == 'laboratory':
        report.identity = {**report.identity, 'laboratory': 'Bay 3'}
    else:
        setattr(report, change, 'Another')
    with pytest.raises(ProtocolError, match='has changed since'):
        _exported(earlier, name, tmp_path)


@pytest.mark.parametrize('issued', ['before', 'now'])
def test_another_builds_styling_is_no_change(earlier, tmp_path, monkeypatch, issued):
    """The stylesheet, the margins' rules, the viewer, a dash and a class are the build's."""
    if issued == 'now':
        for name in NAMES:
            _reissued(earlier, name, tmp_path)
    was = {name: viewer_html(earlier[name], earlier) for name in NAMES}
    monkeypatch.setattr(ri, 'MARGINS', (1.0, 1.0))
    monkeypatch.setattr(standing, 'MARGINS', (1.0, 1.0))
    monkeypatch.setattr(page, '_CSS', page._CSS + '\nbody { font-family: serif; }\n')
    css = views.page_style
    monkeypatch.setattr(views, 'page_style', lambda *a: css(*a) + '\nh2 { color: teal; }\n')
    text = viewer.viewer_page()
    monkeypatch.setattr(viewer, 'viewer_page', lambda: text.replace('<body', '<body data-new="1"'))
    if issued == 'now':
        monkeypatch.setitem(views._ROLE_DASHES, 'abort', 'dashed')
    for name in NAMES:
        assert viewer_html(earlier[name], earlier) != was[name]
        assert _exported(earlier, name, tmp_path)


def test_a_record_of_a_form_this_build_does_not_know_is_said_so(earlier, tmp_path):
    entry = earlier['Typed'].identity['record'][0]
    entry['form'] = ri.FORM + 1
    with pytest.raises(ProtocolError, match='newer Hertzforge') as said:
        _exported(earlier, 'Typed', tmp_path)
    assert 'has changed' not in str(said.value)


def test_the_form_is_kept_in_the_project_file(earlier, tmp_path):
    _reissued(earlier, 'Typed', tmp_path)
    earlier.save(tmp_path / 'again.hforge')
    back = hertzforge.load(tmp_path / 'again.hforge')
    assert back['Typed'].identity['record'][0]['form'] == ri.FORM
    assert _exported(back, 'Typed', tmp_path)


@pytest.mark.parametrize('now, same', [
    ('<div class="tight" style="zoom: .72"><p>Level <b>0.02</b></p></div>', True),
    ('<p>Level <b>0.03</b></p>', False),
    ('<p>Level <b>0.02</b></p><p>FAILED</p>', False),
    ('<p>Level <b class="mark-over">0.02</b></p>', False),
    ('<p>Level <b>0.02</b><img src="data:image/png;base64,AA=="></p>', False),
    ('<p>Lev<b>el 0.02</b></p>', False)])
def test_markup_is_styling_and_words_are_not(now, same):
    said = ri.words_of('<p>Level <b>0.02</b></p>')
    assert (ri.words_of(now) == said) is same


def test_a_report_with_no_marking_and_no_record_holds_nothing_of_an_earlier_form():
    assert 'first_form' not in read_viewer(viewer_html(Report('R'), {}))
    assert page_text(viewer_html(Report('R'), {})) == 'R'


#: every template, block kind and report feature the code of that commit could issue
#: (`testdata/generate_issued_reports.py`), each with three markings
KINDS = {
    'reports_issued_on_main': (
        'random', 'shock', 'transient', 'sine', 'sysid', 'mimo', 'model', 'signals',
        'mixed_mode', 'explorer', 'recorder', 'mimo_shock', 'empty', 'blocks', 'skeleton',
        'run_sections', 'findings', 'requirement', 'uncertainty', 'checks', 'prediction',
        'index', 'calibration', 'captions', 'conventions', 'flash', 'flash_none', 'all',
        'amended'),
    'reports_issued_on_main_plain': ('modal', 'specify', 'flash', 'flash_none')}
MARKS = {'default': 'UNCLASSIFIED', 'typed': 'Handle with care', 'blank': ''}
#: the kinds with no measured number on their page
NO_DATA = ('empty', 'flash', 'flash_none')


#: the kinds whose page lists the project, which one hash of the page cannot tell from the rest
INDEXED = ('index', 'all')


def _changed(project, names):
    """The reports whose page is not the one their record holds the hash of, each drawn once for
    what `identity.guard` compares. The tests that export hold the rest of the way out."""
    return [name for name in names
            if as_issued(project[name], project, object_groups=project.object_groups)[0]
            != project[name].identity['record'][-1]['content']]


@pytest.mark.parametrize('file', KINDS)
def test_every_kind_issued_before_is_written_again_until_it_changes(file):
    """One load of the file and one pass over its reports: each compares as issued, and those of
    one marking are refused once a word, and then once the numbers, have changed."""
    project = hertzforge.load(EARLIER.with_name(file + '.hforge'))
    names = [f'{kind} {mark}' for kind in KINDS[file] for mark in MARKS]
    assert {name for name, held in project.items() if isinstance(held, Report)} == set(names)
    assert all('form' not in entry for name in names for entry in project[name].identity['record'])
    assert [project[name].marking for name in names] == [MARKS[name.split()[1]] for name in names]
    assert _changed(project, names) == []

    names = [name for name in names if name.endswith(' typed')]
    issued = {name: project[name].identity for name in names}
    for name in names:
        project[name].identity = {**issued[name], 'contact': 'D. Another'}
    assert _changed(project, names) == names, 'a word of the identification'
    for name in names:
        project[name].identity = issued[name]
    for held in project.values():
        for each in (held, *(getattr(held, 'levels', None) or ())):
            if isinstance(getattr(each, 'ordinate', None), np.ndarray):
                each.ordinate[...] = each.ordinate * 1.01
    if 'model typed' in names:
        project['Geometry'].node_xyz[0, 0] += 0.01
    drawn = [name for name in names if name.split()[0] not in NO_DATA]
    assert _changed(project, drawn) == drawn, 'the numbers measured or modeled'


@pytest.fixture
def indexed_on_main(tmp_path):
    return hertzforge.load(shutil.copy(EARLIER.with_name('reports_issued_on_main.hforge'),
                                       tmp_path / 'issued.hforge'))


def _indexed_since(project, tmp_path):
    """What a project gains after an issue: a report, a file by hand, and an import."""
    later = [project.generate_report('random')]
    settings = tmp_path / 'later.csv'
    settings.write_text('gain,9\n', encoding='utf-8')
    project.index_file(settings, 'later settings')
    project.import_file(Path(__file__).parents[1] / 'testdata' / 'plate' / 'frfs.unv')
    later.append(project.generate_report('modal'))
    return later


@pytest.mark.parametrize('kind', INDEXED)
def test_an_index_issued_before_is_written_as_it_was_printed(indexed_on_main, tmp_path, kind):
    """Its record does not say what the index listed: the listing is the one that has its hash."""
    project, name = indexed_on_main, f'{kind} typed'
    later = _indexed_since(project, tmp_path)
    said = page_text(Path(_exported(project, name, tmp_path)).read_text(encoding='utf-8'))
    assert RECIPE_CAPTION in said and 'later.csv' not in said and 'frfs.unv' not in said
    assert not set(later) & {line.split('\t')[0] for line in said.splitlines()}


def test_an_index_issued_before_that_cannot_be_found_is_not_called_a_change(indexed_on_main,
                                                                           tmp_path):
    project = indexed_on_main
    project.rename('Run PSDs', 'Renamed PSDs')
    with pytest.raises(ProtocolError, match='its data index cannot be verified') as said:
        _exported(project, 'index typed', tmp_path)
    assert 'has changed' not in str(said.value)


def test_an_amendment_is_numbered_on_the_page_it_is_issued_with(earlier, tmp_path):
    """The page that was printed said Amendment 0 and the page after it Amendment 1, so an
    amended report was refused as changed from the moment it was issued."""
    _reissued(earlier, 'Typed', tmp_path)
    for number, revision in enumerate('BC', 1):
        earlier.amend_report('Typed', [{'where': 'Page 1', 'was': '0.01', 'now': '0.02'}],
                             revision=revision)
        earlier.report_identity('Typed', issued='2026-11-04')
        begun = reports.issue(earlier, {'name': 'Typed', 'step': 'begin'})['html']
        assert f'<td>Amendment {number}</td>' in page_text(begun)
        pdf = tmp_path / 'issued.pdf'
        reports.issue(earlier, {'name': 'Typed', 'step': 'record', 'path': str(pdf)})
        written = Path(_exported(earlier, 'Typed', tmp_path)).read_text(encoding='utf-8')
        assert f'<td>Amendment {number}</td>' in page_text(written)


def test_an_amendment_issued_before_is_written_as_it_was_printed(tmp_path):
    project = hertzforge.load(shutil.copy(EARLIER.with_name('reports_issued_on_main.hforge'),
                                          tmp_path / 'issued.hforge'))
    written = Path(_exported(project, 'amended typed', tmp_path)).read_text(encoding='utf-8')
    assert '<td>Amendment 0</td>' in page_text(written)


def _with(monkeypatch, block):
    """Every report drawn with `block` after its first."""
    import hertzforge.report as drawn

    build = drawn._report_payload

    def built(*args, **kwargs):
        payload = build(*args, **kwargs)
        payload['blocks'].insert(1, dict(block))
        return payload

    monkeypatch.setattr(drawn, '_report_payload', built)


NOT_RECORDED = '<p class="finding-none">Not recorded: who accepted D-1.</p>'
FAILED = '<p>The article FAILED; accepted by Someone</p>'


@pytest.mark.parametrize('key', ['stamp', 'unrecorded'])
@pytest.mark.parametrize('issued', ['before', 'now'])
@pytest.mark.parametrize('words', [
    FAILED, NOT_RECORDED + FAILED, '<p class="index-check">Checked.</p>' + FAILED])
def test_no_key_hides_words_from_the_hash(earlier, tmp_path, monkeypatch, key, issued, words):
    if issued == 'now':
        _reissued(earlier, 'Typed', tmp_path)
    _with(monkeypatch, {'kind': 'text', 'html': words, key: True})
    with pytest.raises(ProtocolError, match='has changed since'):
        _exported(earlier, 'Typed', tmp_path)


def test_who_is_not_on_record_is_part_of_a_report_issued_now(earlier, tmp_path, monkeypatch):
    """A report issued before such a line was drawn has not changed for it. One issued now was
    issued with the line or without it."""
    _reissued(earlier, 'Typed', tmp_path)
    _with(monkeypatch, {'kind': 'text', 'html': NOT_RECORDED, 'unrecorded': True})
    assert _exported(earlier, 'Default', tmp_path)
    with pytest.raises(ProtocolError, match='has changed since'):
        _exported(earlier, 'Typed', tmp_path)


def test_the_cores_own_page_is_held_to_the_same(earlier):
    drawn = render_html(earlier['Typed'], earlier, theme='light')
    first = '"blocks": [{'
    assert first in drawn
    for key, words, form, out in (('unrecorded', FAILED, 1, False), ('stamp', FAILED, 1, False),
                                  ('unrecorded', NOT_RECORDED, 1, True),
                                  ('unrecorded', NOT_RECORDED, 2, False)):
        head, rest = drawn.split('</script>', 1)
        at = head.rindex('}]')           # after the last block
        added = json.dumps({'kind': 'text', 'html': words, key: True}).replace('</', '<\\/')
        page_now = f'{head[:at + 1]}, {added}{head[at + 1:]}</script>{rest}'
        assert json.loads(page_now.split('type="application/json">', 1)[1]
                          .split('</script>', 1)[0])['blocks'][-1][key] is True
        hashed = ri.content_hash if form == 2 else ri._first_form_hash
        assert (hashed(page_now) == hashed(drawn)) is out, (key, words, form)
