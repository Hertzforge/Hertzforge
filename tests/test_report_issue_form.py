"""What "changed since it was issued" means: what a report says, never how this build draws it.

`data/reports_issued_before_forms.hforge` was written by the code of commit 940de6d09, from before
an issue record named the form of its hash: three reports of the same words and two plots with
limits (one channel, and three), each issued through `reports.issue` with a PDF of one line. One
has the marking that was then the default, one a typed marking, and one none.

Those records, and the ones of `KINDS`, are of the first form: a hash of the page to the last digit
of its figures, made on one kind of computer. Another kind may compute another last digit, and there
the report is refused, in words that say so (`_as_recorded`)."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.core.report import Report
from hertzforge.report import first_form, page, render_html, standing, viewer, views
from hertzforge.report import identity as ri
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


#: what each report issued before says as closely as a reader can tell (`identity._as_read`): the
#: hash of its blocks, by file and report, the same on every computer. Made, on a computer where
#: each report has the hash its record holds, from `first_form.drawn` of each as loaded, as
#: `_as_recorded` compares it, and made again only when `_as_read` changes
AS_READ = json.loads(EARLIER.with_name('reports_issued_as_read.json').read_text(encoding='utf-8'))
#: the kinds whose page lists the project, which one hash of the page cannot tell from the rest
INDEXED = ('index', 'all')


def _as_recorded(project, name):
    """Whether a report issued before has, on this computer, the hash its record holds. Where it has
    not, no more than the last digits of its figures may differ from what was issued."""
    drawn = first_form.drawn(project[name], project, object_groups=project.object_groups)
    recorded = project[name].identity['record'][-1]['content']
    file = next(file for file, held in AS_READ.items() if {*held} <= {*project}
                and name in held)
    if first_form.digest(drawn) != recorded:
        assert first_form.digest(ri._as_read(drawn['blocks'])) == AS_READ[file][name], (
            f'{name}: more than a last digit differs')
    return recorded in (first_form.digest(drawn), as_issued(
        project[name], project, object_groups=project.object_groups)[0])


def _refused_elsewhere(project, name, tmp_path):
    """A report whose figures end in other digits here is not written, and the reader is told why."""
    words = (('its data index cannot be verified' if name.split()[0] in INDEXED else
              'has changed since; ')
             + '.* a different kind of computer can give another last digit without anything '
               'having changed. .*Amend, then Issue')
    with pytest.raises(ProtocolError, match=words):
        _exported(project, name, tmp_path)
    assert not (tmp_path / 'out.html').exists()


def _one_number_moved(node, move):
    """A page's blocks with the largest number of their first computed series moved, and whether
    there was one. Copied, since a page's arrays may be the project's own."""
    if isinstance(node, np.ndarray) and node.dtype.kind == 'f' and np.any(node):
        node = node.copy()
        at = np.unravel_index(np.nanargmax(np.abs(node)), node.shape)
        node[at] = move(node[at])
        return node, True
    if isinstance(node, (dict, list)):
        node = node.copy()
        for key, each in list(node.items() if isinstance(node, dict) else enumerate(node)):
            node[key], moved = _one_number_moved(each, move)
            if moved:
                return node, True
    return node, False


def _last_digit(value):
    return np.nextafter(value, value.dtype.type(np.inf))


def _sixth_digit(value):
    return value + 10.0 ** (np.floor(np.log10(abs(value))) - 5)


def _computes(monkeypatch, move):
    """From here on every page is drawn with one number of its figures moved."""
    blocks = views.page_blocks
    monkeypatch.setattr(views, 'page_blocks', lambda *args, **kwargs: _one_number_moved(
        blocks(*args, **kwargs), move)[0])


@pytest.fixture(params=['this', 'another'])
def computer(request, monkeypatch):
    """This computer, and one whose arithmetic ends in another last digit."""
    if request.param == 'another':
        _computes(monkeypatch, _last_digit)
    return request.param


@pytest.mark.parametrize('name', NAMES)
def test_a_report_issued_before_is_written_again(earlier, tmp_path, computer, name):
    assert 'form' not in earlier[name].identity['record'][0]
    if not _as_recorded(earlier, name):
        return _refused_elsewhere(earlier, name, tmp_path)
    assert computer == 'this'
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


def test_another_last_digit_is_no_change_and_the_sixth_is(earlier, tmp_path, monkeypatch):
    """A report issued now is written again on a computer of another kind."""
    issued = {name: _reissued(earlier, name, tmp_path)['content'] for name in NAMES}
    exact = {name: first_form.digest(first_form.drawn(earlier[name], earlier)) for name in NAMES}
    with monkeypatch.context() as another:
        _computes(another, _last_digit)
        for name in NAMES:
            assert first_form.digest(first_form.drawn(earlier[name], earlier)) != exact[name]
            written = Path(_exported(earlier, name, tmp_path)).read_text(encoding='utf-8')
            assert ri.content_hash(written) == issued[name]
    _computes(monkeypatch, _sixth_digit)
    for name in NAMES:
        with pytest.raises(ProtocolError, match='has changed since') as said:
            _exported(earlier, name, tmp_path)
        assert 'kind of computer' not in str(said.value)


@pytest.mark.parametrize('was, now, same', [
    ([0.0004070080509425353, 1.0], [0.00040700805094253534, 1.0], True),
    ([0.1, 1.0], [0.1, 1.0000000000000002], True),
    ([0.123456, 1.0], [0.123457, 1.0], False),
    ([0.123456, None], [0.123457, None], False),
    ([1.0, 2.0], [1.00001, 2.00002], False),
    ([1.0, None], [1.0, math.nan], False),
    ([1.0, math.inf], [1.0, -math.inf], False),
    ([0.0, 0.0], [-0.0, 0.0], True),
    ([0.0, 0.0], [0.0, 1e-300], False),
    ([], [0.0], False),
    ([1000000, 1000001], [1000000, 1000002], False),
    (0.8460195684838498, 0.8460195684838496, True),
    (0.846019, 0.846020, False),
    (0.0, -0.0, True),
    (10000001, 10000002, False),
    ('0.8460195684838498', '0.8460195684838496', False),
    ([['0.1234567', 0.5]], [['0.1234568', 0.5]], False)])
def test_a_figures_numbers_are_hashed_as_closely_as_a_reader_tells(was, now, same):
    assert (_figure(was) == _figure(now)) is same


def test_a_series_is_hashed_by_its_values_and_not_as_it_was_held():
    """Both parts of a complex one, under one floor."""
    said = ri._in_steps(np.array([3.0 + 4.0j, 1e-3j, 1.0 - 6e-9j, 1.0 - 4e-9j]))
    assert said['signs'].tolist() == [[1, 0, 1, 1], [1, 1, -1, 0]]
    # a step is a part in a million, so ln(4 / 3) is this many of them
    assert said['steps'][1, 0] - said['steps'][0, 0] == pytest.approx(math.log(4 / 3) * 1e6, abs=2)
    assert ri._in_steps(np.array([], dtype=float))['steps'].size == 0
    whole = np.array([1, 2])
    assert ri._as_read(whole) is whole


def _figure(value):
    held = json.dumps({'title': 'R', 'blocks': [{'kind': 'figure', 'curves': [{'y': value}]}]})
    return ri.content_hash(f'{ri._CORE_DATA}{held}</script>')


@pytest.mark.parametrize('under', [1.0, 1e-3, 1e-7, 3e-9])
def test_a_change_is_seen_wherever_it_stands_on_a_logarithmic_axis(under):
    """One part in 100,000 is a change and one unit in the last place is none, down to the floor
    of a series (90 dB in power). Under the floor a computed zero differs between computers."""
    axis = np.linspace(20.0, 2000.0, 801)       # round numbers, where a rounding would tie
    top = 2000.0
    for value in (*axis[::40] / top * under, under):
        issued = _figure([top, top * value])
        assert (_figure([top, top * value * (1 + 1e-5)]) != issued) is bool(value >= 1e-9)
        assert _figure([top, math.nextafter(top * value, math.inf)]) == issued
    assert _figure([top, 0.0]) == _figure([top, top * 5e-10]) == _figure([top, -1e-17])
    assert _figure(under * (1 + 1e-5)) != _figure(under)


@pytest.mark.parametrize('least', [1.0, 1000.125, 104.575])
def test_no_round_number_stands_where_a_last_digit_moves_it(least):
    axis = least * np.arange(1.0, 2001.0)
    issued = _figure(axis.tolist())
    for to in (0.0, np.inf):
        assert _figure(np.nextafter(axis, to).tolist()) == issued
        assert _figure(float(np.nextafter(least, to))) == _figure(least)


@pytest.mark.parametrize('issued', ['before', 'now'])
def test_another_builds_styling_is_no_change(earlier, tmp_path, monkeypatch, computer, issued):
    """The stylesheet, the margins' rules, the viewer, a dash and a class are the build's."""
    if issued == 'now':
        for name in NAMES:
            _reissued(earlier, name, tmp_path)
    kept = {name: issued == 'now' or _as_recorded(earlier, name) for name in NAMES}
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
        if kept[name]:
            Path(_exported(earlier, name, tmp_path)).unlink()
        else:
            _refused_elsewhere(earlier, name, tmp_path)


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


def _changed(project, names):
    """The reports whose page is not the one their record holds the hash of, each drawn once for
    what `identity.guard` compares. The tests that export hold the rest of the way out."""
    return [name for name in names
            if as_issued(project[name], project, object_groups=project.object_groups)[0]
            != project[name].identity['record'][-1]['content']]


@pytest.mark.parametrize('file', KINDS)
def test_every_kind_issued_before_is_written_again_until_it_changes(file, computer, tmp_path):
    """One load of the file and one pass over its reports: each compares as issued, or is refused
    where the computer's last digits are others, and those of one marking are refused once a word,
    and then once the numbers, have changed. On another computer one marking of each is read."""
    project = hertzforge.load(EARLIER.with_name(file + '.hforge'))
    names = [f'{kind} {mark}' for kind in KINDS[file] for mark in MARKS]
    assert {name for name, held in project.items() if isinstance(held, Report)} == set(names)
    assert all('form' not in entry for name in names for entry in project[name].identity['record'])
    assert [project[name].marking for name in names] == [MARKS[name.split()[1]] for name in names]
    if computer == 'another':
        names = [name for name in names if name.endswith(' typed')]
    elsewhere = [name for name in names if not _as_recorded(project, name)]
    for name in elsewhere:
        _refused_elsewhere(project, name, tmp_path)
    drawn = [name for name in names if name.split()[0] not in NO_DATA]
    assert not set(elsewhere) - set(drawn)
    if computer == 'another':
        assert elsewhere == drawn
        return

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
def test_an_index_issued_before_is_written_as_it_was_printed(indexed_on_main, tmp_path, computer,
                                                             kind):
    """Its record does not say what the index listed: the listing is the one that has its hash."""
    project, name = indexed_on_main, f'{kind} typed'
    kept = _as_recorded(project, name)
    later = _indexed_since(project, tmp_path)
    if not kept:
        return _refused_elsewhere(project, name, tmp_path)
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


def test_an_amendment_issued_before_is_written_as_it_was_printed(tmp_path, computer):
    project = hertzforge.load(shutil.copy(EARLIER.with_name('reports_issued_on_main.hforge'),
                                          tmp_path / 'issued.hforge'))
    if not _as_recorded(project, 'amended typed'):
        return _refused_elsewhere(project, 'amended typed', tmp_path)
    assert computer == 'this'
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


def _overlay_shapes(project, name):
    return {series.get('shape', 'line')
            for block in views.page_blocks(project[name], project, None,
                                           object_groups=project.object_groups)
            for view in block.get('views', ()) if view['view'] == 'spectrum'
            for series in view['series']}


def test_a_report_issued_with_joined_overlays_is_written_as_it_was_issued(earlier, tmp_path,
                                                                         monkeypatch):
    """Two densities overlaid are drawn flat across their bins since, which is another figure: a
    report issued before keeps its lines and is written again, and its amendment has the bins."""
    from hertzforge import report
    from hertzforge.core.data import Psd

    f = np.arange(1.0, 65.0)
    for name, scale in (('Loud', 1.0), ('Quiet', 1e-4)):
        earlier.add(name, Psd(f, scale * (1.0 + np.random.default_rng(4).random((1, f.size))),
                              response_dof=['1Z+'], ordinate_dim='acceleration**2/frequency',
                              ordinate_unit='m/s**2'))
    earlier.add('Overlay', Report('Overlay', [{
        'kind': 'plot', 'mode': 'pair', 'source': 'Loud', 'floor': 'Quiet', 'caption': 'Both'}]))
    earlier.report_features('Overlay', enable=[ri.FEATURE])
    with monkeypatch.context() as before:
        before.setattr(report, 'drawing_shape', lambda *_: 'line')
        entry = _reissued(earlier, 'Overlay', tmp_path)
    held = earlier['Overlay'].identity
    del held['record'][-1]['overlays']      # as the record of an earlier build
    earlier['Overlay'].identity = held
    assert _overlay_shapes(earlier, 'Overlay') == {'line'}
    assert Path(_exported(earlier, 'Overlay', tmp_path)).is_file()

    now = _reissued(earlier, 'Overlay', tmp_path)
    assert now['content'] != entry['content']
    assert _overlay_shapes(earlier, 'Overlay') == {'steps'}
    assert Path(_exported(earlier, 'Overlay', tmp_path)).is_file()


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


def test_who_is_not_on_record_is_part_of_a_report_issued_now(earlier, tmp_path, monkeypatch,
                                                             computer):
    """A report issued before such a line was drawn has not changed for it. One issued now was
    issued with the line or without it."""
    _reissued(earlier, 'Typed', tmp_path)
    kept = _as_recorded(earlier, 'Default')
    _with(monkeypatch, {'kind': 'text', 'html': NOT_RECORDED, 'unrecorded': True})
    if kept:
        assert _exported(earlier, 'Default', tmp_path)
    else:
        _refused_elsewhere(earlier, 'Default', tmp_path)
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
