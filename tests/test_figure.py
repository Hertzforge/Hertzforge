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
