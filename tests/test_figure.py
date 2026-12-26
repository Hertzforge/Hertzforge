"""A plot drawn to a picture from a script (`hertzforge.save_figure`, `hertzforge figure`): the
figure block it is drawn from, the page that carries it, the refusals, and the command line.
Two tests draw real pictures when Chrome is on the machine."""

from __future__ import annotations

import base64
import struct
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.__main__ import main
from hertzforge.core.data import Psd, Specification, TimeHistory
from hertzforge.figure import FigureError, figure_block, figure_page, save_figure
from hertzforge.record import RecordError, find_chrome
from hertzforge.service import frames


def _pair(lines=200, dofs=('101Z+',)):
    f = np.linspace(20.0, 2000.0, lines)
    level = np.full((len(dofs), f.size), 1e-3)
    spec = Specification(f, level, response_dof=list(dofs),
                         ordinate_dim=['acceleration**2/frequency'] * len(dofs),
                         warning_upper=level * 2, warning_lower=level / 2,
                         abort_upper=level * 4, abort_lower=level / 4)
    measured = level * 1.2 * (1.0 + 0.2 * np.sin(np.arange(f.size) * 0.37))
    psd = Psd(f, measured, response_dof=list(dofs), reference_dof=list(dofs),
              ordinate_dim=['acceleration**2/frequency'] * len(dofs))
    return psd, spec


def _history():
    t = np.arange(1024) / 1024.0
    x = np.vstack([np.sin(2 * np.pi * 8 * t), np.clip(1.4 * np.sin(2 * np.pi * 8 * t), -1, 1)])
    return TimeHistory(t, x, ['2Z+', '3Z+'], ordinate_dim=['acceleration'] * 2)


def _page_figure(page: str) -> dict:
    """The figure a page from `figure_page` carries, as the viewer reads it."""
    start = page.index('<script id="report-data" type="application/octet-stream">')
    start = page.index('>', start) + 1
    data = base64.b64decode(page[start:page.index('</script>', start)].strip())
    return frames.decode(data.decode('utf-8') if data[:1] == b'{' else data)['result']['figure']


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', head[16:24])


def test_a_comparison_is_the_reports_spectrum_with_its_zones():
    psd, spec = _pair()
    block = figure_block(psd, specification=spec, channel='101Z+', caption='Control')
    assert [view['view'] for view in block['views']] == ['spectrum']
    assert block['caption'] == 'Control'
    view = block['views'][0]
    # the same view the report page draws for the same block, its zones keyed under it
    assert view.get('key')


def test_a_history_is_one_spectrum_view_of_every_record():
    block = figure_block(_history())
    (view,) = block['views']
    assert view['view'] == 'spectrum'
    assert len(view['series']) == 2


def test_channels_keep_only_those_records():
    (view,) = figure_block(_history(), channels=['3Z+'])['views']
    assert len(view['series']) == 1


def test_the_page_carries_the_views_and_the_setup():
    psd, spec = _pair()
    block = figure_block(psd, specification=spec, channel='101Z+', caption='Control')
    page = figure_page(block, 800, 500, 'light')
    assert '<html lang="en" data-theme="light">' in page
    figure = _page_figure(page)
    assert figure['setup'] == {'width': 800, 'height': 500, 'caption': 'Control'}
    assert [view['view'] for view in figure['views']] == ['spectrum']


@pytest.mark.parametrize('kwargs, words', [
    ({'width': 100}, 'at least 160 by 120'),
    ({'scale': 5}, 'from 0.5 to 4'),
    ({'width': 3000, 'scale': 3}, 'at most 8192'),
    ({'theme': 'blue'}, 'light or dark'),
    ({'channels': ['9X+']}, '9X+'),
    ({'max_points': 4}, 'max_points'),
])
def test_a_setting_that_cannot_be_drawn_is_refused_in_words(tmp_path, kwargs, words):
    with pytest.raises(FigureError, match=words.replace('+', r'\+')):
        save_figure(tmp_path / 'f.png', _history(), **kwargs)
    assert not (tmp_path / 'f.png').exists()


def test_no_data_is_refused_and_points_to_the_still():
    with pytest.raises(FigureError, match='hertzforge.still'):
        figure_block(None)


def test_a_comparison_of_two_channels_is_one_plot():
    psd, spec = _pair(dofs=('101Z+', '102Z+'))
    block = figure_block(psd, specification=spec)
    assert [view['view'] for view in block['views']] == ['spectrum']
    assert not block.get('grid')


def test_a_missing_chrome_is_said_not_thrown(tmp_path, monkeypatch):
    import hertzforge.record

    def missing():
        raise RecordError('recording needs Chrome, Chromium or Edge')

    monkeypatch.setattr(hertzforge.record, 'find_chrome', missing)
    # the recorder's own error, which `FigureError` is a kind of, so one except catches both
    with pytest.raises(RecordError, match='needs Chrome'):
        save_figure(tmp_path / 'f.png', _history())
    assert not (tmp_path / 'f.png').exists()


def test_the_script_call_is_on_the_package():
    assert hertzforge.save_figure is save_figure
    assert 'save_figure' in hertzforge.__all__


def test_the_command_refuses_a_size_and_a_missing_object(tmp_path, capsys):
    project = hertzforge.Project('Figure')
    project.add('History', _history())
    path = tmp_path / 'p.hforge'
    project.save(path)
    assert main(['figure', str(path), '-o', str(tmp_path / 'f.png'), '--data', 'History',
                 '--size', 'big']) == 1
    assert 'WIDTHxHEIGHT' in capsys.readouterr().out
    assert main(['figure', str(path), '-o', str(tmp_path / 'f.png'), '--data', 'Nothing']) == 1
    assert "no object named 'Nothing'" in capsys.readouterr().out


def _chrome():
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))


def test_a_comparison_draws_to_a_png_of_the_size_asked(tmp_path):
    _chrome()
    psd, spec = _pair()
    out = Path(save_figure(tmp_path / 'asd.png', psd, specification=spec, channel='101Z+',
                           width=640, height=400, scale=2))
    assert _png_size(out) == (1280, 800)
    # a drawn plot is far more than a blank page of one color
    assert out.stat().st_size > 20_000


def test_the_command_draws_a_history_from_a_project(tmp_path, capsys):
    _chrome()
    project = hertzforge.Project('Figure')
    project.add('History', _history())
    path = tmp_path / 'p.hforge'
    project.save(path)
    out = tmp_path / 'th.png'
    assert main(['figure', str(path), '-o', str(out), '--data', 'History', '--size', '480x300',
                 '--scale', '1', '--theme', 'dark']) == 0
    assert f'wrote {out}' in capsys.readouterr().out
    assert _png_size(out) == (480, 300)


def test_a_grid_lays_every_control_channel_out_by_node_and_direction():
    psd, spec = _pair(dofs=('101X+', '101Y+', '101Z+', '102Z+'))
    block = figure_block(psd, specification=spec, grid=True)
    assert block['grid']['columns'] == ['X', 'Y', 'Z']
    assert [row['label'] for row in block['grid']['rows']] == ['Node 101', 'Node 102']
    placed = [p['view'] for row in block['grid']['rows'] for cell in row['cells'] for p in cell]
    assert sorted(placed) == list(range(len(block['views']))) and len(placed) == 4
    figure = _page_figure(figure_page(block, 1200, 700, 'light'))
    assert figure['grid'] == block['grid']


def _autospectra(dofs):
    """Autospectra with no limits, each flat at a level of its own: channel k at k + 1."""
    level = np.repeat(np.arange(1.0, len(dofs) + 1)[:, None], 40, axis=1)
    return Psd(np.arange(20.0, 60.0), level, response_dof=list(dofs), reference_dof=list(dofs),
               ordinate_dim='acceleration**2/frequency', ordinate_unit='m/s**2')


def _cells(block):
    """Each plot of a grid as (its caption, the names of the curves it draws)."""
    return [(p['caption'], [s['name'] for s in block['views'][p['view']]['series']])
            for row in block['grid']['rows'] for cell in row['cells'] for p in cell]


@pytest.mark.parametrize('nodes', [1, 16])
def test_a_grid_of_plain_spectra_draws_each_channel_in_its_own_cell(nodes):
    """With no specification every cell drew every channel under one channel's name, and past
    `MAX_REPORT_CURVES` records the grid failed: 1 node is 3 records, 16 are 48."""
    dofs = [f'{node}{axis}+' for node in range(101, 101 + nodes) for axis in 'XYZ']
    block = figure_block(_autospectra(dofs), grid=True)
    assert _cells(block) == [(dof, [f'{dof}/{dof}']) for dof in dofs]
    levels = np.array([view['series'][0]['y'][0] for view in block['views']])
    assert levels / levels[0] == pytest.approx(np.arange(1.0, len(dofs) + 1), rel=1e-4)


def test_a_channel_of_more_records_than_a_figure_holds_fills_its_cell_with_several():
    """Thirty shocks at each of two channels: a cell holds its own thirty, in two plots."""
    from hertzforge.core.data import Srs

    dofs = ['1X+'] * 30 + ['1Y+'] * 30
    srs = Srs(np.geomspace(10.0, 1000.0, 20), np.ones((60, 20)), response_dof=dofs,
              ordinate_dim='acceleration')
    block = figure_block(srs, grid=True)
    counts = [[len(block['views'][p['view']]['series']) for p in cell]
              for cell in block['grid']['rows'][0]['cells']]
    assert counts == [[24, 6], [24, 6]]
    assert all(name.startswith(caption[:3]) for caption, names in _cells(block)
               for name in names)


def test_a_named_channel_of_plain_data_is_the_one_drawn():
    psd = _autospectra(['101X+', '101Y+', '101Z+'])
    (view,) = figure_block(psd, channel='101Y+')['views']
    assert [s['name'] for s in view['series']] == ['101Y+/101Y+']
    (view,) = figure_block(_history(), channel='3Z+')['views']
    assert [s['name'] for s in view['series']] == ['3Z+']
    with pytest.raises(FigureError, match='nothing in the figure could be drawn'):
        figure_block(psd, channel='7X+')


@pytest.mark.parametrize('mode', ['stage', 'cmif', 'map'])
def test_a_mode_that_draws_every_channel_takes_no_channel_and_no_grid(mode):
    """A stage's grid failed and a CMIF's drew the whole CMIF in every cell; a channel named
    was ignored."""
    psd = _autospectra(['101X+', '101Y+', '101Z+'])
    with pytest.raises(FigureError, match='draw it without grid'):
        figure_block(psd, mode=mode, grid=True)
    with pytest.raises(FigureError, match='keep some of them with channels'):
        figure_block(psd, mode=mode, channel='101Y+')


def test_a_grid_with_one_channel_is_refused():
    psd, spec = _pair(dofs=('101X+', '101Y+'))
    with pytest.raises(FigureError, match='leave out the channel'):
        figure_block(psd, specification=spec, channel='101X+', grid=True)


def test_without_a_grid_the_page_carries_none():
    psd, spec = _pair()
    figure = _page_figure(figure_page(figure_block(psd, specification=spec), 800, 500, 'light'))
    assert 'grid' not in figure


def test_the_data_draws_itself_through_save_figure(monkeypatch):
    import hertzforge.figure

    called = {}

    def drawn(path, data, **options):
        called.update(path=path, data=data, options=options)
        return str(path)

    monkeypatch.setattr(hertzforge.figure, 'save_figure', drawn)
    history = _history()
    assert history.plot('h.png', channels=['2Z+']) == 'h.png'
    assert called == {'path': 'h.png', 'data': history, 'options': {'channels': ['2Z+']}}


def test_a_shape_set_draws_its_mac_through_save_figure(monkeypatch):
    import hertzforge.figure
    from hertzforge.core.shapes import ShapeSet

    called = {}
    monkeypatch.setattr(hertzforge.figure, 'save_figure',
                        lambda path, data, **options: called.update(options) or str(path))
    ShapeSet.plot_mac(object.__new__(ShapeSet), 'mac.png', theme='dark')
    assert called == {'mode': 'mac', 'theme': 'dark'}


@pytest.mark.parametrize('views', [[], [{}], [{'title': 'no kind'}], 'spectrum'])
def test_views_without_a_kind_are_refused(tmp_path, views):
    from hertzforge.figure import save_views

    with pytest.raises(FigureError, match='each with its kind'):
        save_views(tmp_path / 'v.png', views)


def test_the_command_takes_a_grid(tmp_path, capsys):
    psd, spec = _pair(dofs=('101X+', '101Y+'))
    project = hertzforge.Project('Figure')
    project.add('Response', psd)
    project.add('Spec', spec)
    path = tmp_path / 'p.hforge'
    project.save(path)
    assert main(['figure', str(path), '-o', str(tmp_path / 'g.png'), '--data', 'Response',
                 '--specification', 'Spec', '--channel', '101X+', '--grid']) == 1
    assert 'leave out the channel' in capsys.readouterr().out


def test_a_grid_and_a_reading_draw_to_pngs(tmp_path):
    _chrome()
    from hertzforge.figure import save_views

    psd, spec = _pair(dofs=('101X+', '101Y+', '101Z+', '102Z+'))
    grid = Path(psd.plot(tmp_path / 'grid.png', specification=spec, grid=True, width=900,
                         height=600, scale=1))
    assert _png_size(grid) == (900, 600)
    views = figure_block(psd, specification=spec, channel='101Z+')['views']
    reading = Path(save_views(tmp_path / 'views.png', views, width=500, height=300, scale=1,
                              fit=False))
    assert _png_size(reading) == (500, 300)


def test_a_report_prints_to_a_pdf(tmp_path):
    _chrome()
    from hertzforge.core.report import Report

    psd, spec = _pair()
    project = hertzforge.Project('Figure')
    project.add('Response', psd)
    project.add('Spec', spec)
    project.add('Printed', Report('Printed', [
        {'kind': 'text', 'text': 'A paragraph.'},
        {'kind': 'plot', 'source': 'Response', 'specification': 'Spec', 'channel': '101Z+',
         'caption': 'Control'}], marking=''))
    out = Path(project.export_report_pdf('Printed', tmp_path / 'r.pdf'))
    data = out.read_bytes()
    assert data.startswith(b'%PDF')
    # Letter paper, 612 by 792 points
    assert b'/MediaBox [0 0 612 792]' in data
    assert len(data) > 20_000


def test_a_fitted_page_says_so_and_a_plain_one_does_not():
    block = figure_block(_history())
    assert _page_figure(figure_page(block, 800, 400, 'light', fit=True))['setup']['fit'] is True
    assert 'fit' not in _page_figure(figure_page(block, 800, 400, 'light'))['setup']


def test_a_reading_grows_to_hold_its_rows(tmp_path):
    _chrome()
    from hertzforge.figure import save_views

    psd, spec = _pair()
    views = figure_block(psd, specification=spec, channel='101Z+')['views']
    # thirty rows a plot of 120 px cannot hold beside them
    rows = [{'view': 'reading', 'title': 'Rows', 'rows': [
        {'label': f'Row {k}', 'text': f'{k}', 'unit': None, 'status': 'info'}
        for k in range(30)]}]
    grown = Path(save_views(tmp_path / 'grown.png', views + rows, width=600, height=300,
                            scale=1))
    fixed = Path(save_views(tmp_path / 'fixed.png', views + rows, width=600, height=300,
                            scale=1, fit=False))
    assert _png_size(fixed) == (600, 300)
    width, height = _png_size(grown)
    assert width == 600 and height > 600

def test_a_profile_chrome_still_writes_to_is_removed_once_it_stops(tmp_path, monkeypatch):
    import shutil

    from hertzforge import record

    folder = tmp_path / 'profile'
    folder.mkdir()
    real, calls = shutil.rmtree, []

    def busy_twice(path):
        calls.append(path)
        if len(calls) < 3:
            raise OSError(39, 'Directory not empty')
        real(path)

    monkeypatch.setattr(record.shutil, 'rmtree', busy_twice)
    record._remove_profile(folder, pause=0)
    assert len(calls) == 3 and not folder.exists()


def test_a_profile_that_never_frees_is_left_not_raised(tmp_path, monkeypatch):
    from hertzforge import record

    def busy(path):
        raise OSError(39, 'Directory not empty')

    monkeypatch.setattr(record.shutil, 'rmtree', busy)
    record._remove_profile(tmp_path, tries=3, pause=0)  # no exception: the figure is already drawn


def test_a_reading_is_run_from_a_script_as_the_app_runs_it():
    from hertzforge.figure import reading_views

    views = reading_views('project.time_statistics', {'History': _history()}, history='History')
    assert views and all(view.get('view') for view in views)


@pytest.mark.parametrize('op_id, objects, params, words', [
    ('project.time_statistic', {}, {}, 'did you mean project.time_statistics'),
    ('project.time_statistics', [1], {}, 'a Project or a mapping'),
    ('project.time_statistics', {'Spec': None}, {'history': 'Nothing'}, 'project.time_statistics'),
])
def test_a_reading_that_cannot_run_is_refused_in_words(op_id, objects, params, words):
    from hertzforge.figure import reading_views

    objects = {'History': _history()} if objects == {'Spec': None} else objects
    with pytest.raises(FigureError, match=words):
        reading_views(op_id, objects, **params)


def test_save_reading_is_on_the_package():
    assert hertzforge.save_reading is hertzforge.figure.save_reading
    assert 'save_reading' in hertzforge.__all__


def test_a_reading_draws_to_a_png(tmp_path):
    _chrome()
    out = Path(hertzforge.save_reading(tmp_path / 's.png', 'project.time_statistics',
                                       {'History': _history()}, history='History', width=600,
                                       height=300, scale=1))
    width, _ = _png_size(out)
    assert width == 600 and out.stat().st_size > 10_000
