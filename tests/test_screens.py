"""The app's own window pictured from a script (`hertzforge.screens`, `hertzforge screens`): the
settings and steps refused before anything starts, the command line, and, where Chrome and a built
interface are on the machine, a project opened, an object picked, a reading run and pictured."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.__main__ import main
from hertzforge.core.data import TimeHistory
from hertzforge.screens import Screens, ScreensError, _project_path, _testid, run_steps


def _project() -> hertzforge.Project:
    t = np.arange(4096) / 1024.0
    x = np.clip(1.4 * np.sin(2 * np.pi * 40 * t), -1, 1)[None]
    project = hertzforge.Project('Screens')
    project.add('History', TimeHistory(t, x, ['1Z+'], ordinate_dim=['acceleration']))
    project.add('Again', TimeHistory(t, 0.5 * x, ['1Z+'], ordinate_dim=['acceleration']))
    return project


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', head[16:24])


@pytest.mark.parametrize('kwargs, words', [
    ({'theme': 'blue'}, 'light or dark'),
    ({'width': 320}, 'from 640 by 480'),
    ({'scale': 8}, 'from 0.5 to 4'),
])
def test_a_window_that_cannot_be_pictured_is_refused_in_words(kwargs, words):
    with pytest.raises(ScreensError, match=words):
        Screens(**kwargs)


@pytest.mark.parametrize('step, words', [
    ({}, 'names one of'),
    ({'open': 'a.hforge', 'shot': 'b'}, 'names one of'),
    ({'press': 'x'}, 'names one of'),
])
def test_a_step_that_is_not_one_kind_is_refused_before_anything_starts(tmp_path, step, words):
    with pytest.raises(ScreensError, match=f'step 1 {words}'):
        run_steps([step], tmp_path)


def test_a_test_id_is_quoted_as_it_is_written():
    # a CSS string reads an ASCII escape such as \\u00b1 as the letters u00b1, so a tile named
    # with a plus-or-minus sign would never be found
    assert _testid('reading-row-RMS error (±3 dB)') == '[data-testid="reading-row-RMS error (±3 dB)"]'
    assert _testid('a "quoted" name') == '[data-testid="a \\"quoted\\" name"]'


def test_a_missing_project_is_refused(tmp_path):
    with pytest.raises(ScreensError, match='there is no project'):
        _project_path(tmp_path / 'none.hforge')
    with pytest.raises(ScreensError, match='a .hforge path or a Project'):
        _project_path(42)


def test_a_project_is_saved_to_open_it():
    path = _project_path(_project())
    assert path.suffix == '.hforge' and path.is_file()
    assert 'History' in hertzforge.Project.open(path)


def test_the_command_refuses_a_size_and_a_file_that_is_not_steps(tmp_path, capsys):
    steps = tmp_path / 'steps.json'
    steps.write_text('[]')
    assert main(['screens', str(steps), '-o', str(tmp_path), '--size', 'big']) == 1
    assert 'WIDTHxHEIGHT' in capsys.readouterr().out
    steps.write_text('{"open": "a"}')
    assert main(['screens', str(steps), '-o', str(tmp_path)]) == 1
    assert 'a JSON list of steps' in capsys.readouterr().out
    steps.write_text('not json')
    assert main(['screens', str(steps), '-o', str(tmp_path)]) == 1
    assert 'could not be read as JSON' in capsys.readouterr().out


_PICKED = ('Array.from(document.querySelectorAll(\'[role="treeitem"][aria-selected="true"]\'))'
           '.map((e) => e.dataset.testid).sort()')


def _ready():
    from hertzforge.record import RecordError, find_chrome
    from hertzforge.service.server import shell_folder

    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    if shell_folder() is None:
        pytest.skip('no built interface (npm --prefix ui run build)')


@pytest.mark.slow
def test_a_step_waits_for_two_frames_to_be_drawn(monkeypatch):
    from hertzforge import screens as module
    from hertzforge.record import RecordError, _Chrome, find_chrome

    try:
        browser = _Chrome(find_chrome(), 640, 480)
    except RecordError as error:
        pytest.skip(str(error))
    try:
        # each frame a quarter of a second after it is asked for, as on a busy machine
        browser.evaluate('window.drawn = 0; window.requestAnimationFrame = (then) => '
                         'setTimeout(() => { window.drawn += 1; then(0); }, 250); 0')
        window = object.__new__(Screens)
        window._browser = browser
        drawn = []
        monkeypatch.setattr(module.time, 'sleep',
                            lambda _s: drawn.append(browser.evaluate('window.drawn')))
        window._settled()
        assert drawn == [2]
        with pytest.raises(RecordError, match='no such thing'):
            browser.evaluate("Promise.reject(new Error('no such thing'))")
    finally:
        monkeypatch.undo()
        browser.close()


@pytest.mark.slow
def test_a_reading_is_pictured_in_the_window_with_its_control_marked(tmp_path):
    _ready()
    with Screens(width=1024, height=700, scale=1) as screens:
        screens.open(_project())
        screens.select('History')
        plain = screens.shot(tmp_path / 'plain.png')
        marked = screens.shot(tmp_path / 'marked.png', marks=['action-project.time_statistics'])
        # the mark is drawn only for its picture
        unmarked = screens.shot(tmp_path / 'unmarked.png')
        left, top, right, bottom = screens.box('object-History')
        assert 'object-History' in screens.testids('object-')
        # the second is added to the first, with Command on a Mac (a Ctrl click there is a right
        # click), with Ctrl elsewhere
        screens.select('Again', 'History')
        assert screens._js(_PICKED) == ['object-Again', 'object-History']
        screens.select('History')
        assert screens._js(_PICKED) == ['object-History']
        screens.action('project.time_statistics')
        reading = screens.shot(tmp_path / 'reading.png')
    assert _png_size(plain) == _png_size(reading) == (1024, 700)
    assert marked.read_bytes() != plain.read_bytes()
    assert unmarked.read_bytes() == plain.read_bytes()
    assert reading.stat().st_size > 20_000
    # the tree row sits at the window's left, inside it
    assert 0 <= left < right < 1024 / 2 and 0 < top < bottom < 700


@pytest.mark.slow
def test_the_command_runs_a_steps_file(tmp_path, capsys):
    _ready()
    _project().save(tmp_path / 'p.hforge')
    steps = tmp_path / 'steps.json'
    steps.write_text(json.dumps([
        {'open': 'p.hforge'}, {'select': 'History'}, {'action': 'project.time_statistics'},
        {'shot': 'statistics'}]))
    out = tmp_path / 'out'
    assert main(['screens', str(steps), '-o', str(out), '--size', '800x600', '--scale', '1',
                 '--theme', 'dark']) == 0
    assert f'wrote {out / "statistics.png"}' in capsys.readouterr().out
    assert _png_size(out / 'statistics.png') == (800, 600)


@pytest.mark.slow
def test_a_step_that_fails_says_which_and_why(tmp_path):
    _ready()
    _project().save(tmp_path / 'p.hforge')
    with pytest.raises(ScreensError, match=r"step 2 \(select 'Nothing'\).*object-Nothing"):
        run_steps([{'open': str(tmp_path / 'p.hforge')}, {'select': 'Nothing'}], tmp_path,
                  width=800, height=600, scale=1)


@pytest.mark.slow
def test_a_form_is_filled_as_a_person_fills_it(tmp_path):
    """A choice of a few is clicked, a form that applies as its fields are left has its last field
    left, an action inside a closed group is reached, and a form open already is backed out of."""
    _ready()
    js = 'document.querySelector(\'[data-testid="param-detrend-mean"]\').getAttribute("aria-checked")'
    with Screens(width=1024, height=700, scale=1) as screens:
        screens.open(_project())
        screens.select('History')
        screens.action('project.set_averaging', {'frame_length': 512, 'start': 0, 'frames': 3,
                                                 'detrend': 'mean'})
        assert screens._js(js) == 'true'
        # the last field typed was left, so its change applied: nothing has focus
        assert screens._js('document.activeElement === document.body')
        # another action straight from this form: the form is backed out of first
        screens.select('History')
        screens.action('project.time_statistics', run=False)
        assert 'run-op' in screens.testids('run-op')
        screens.click('form-back')
        # Detect Shocks sits in the closed Shocks group: it is opened to reach it (an action with
        # nothing to set runs when it is clicked)
        assert not screens.testids('action-project.detect_shocks')
        screens.action('project.detect_shocks', run=False)
        with pytest.raises(ScreensError, match="none of the action table's groups"):
            screens.action('project.no_such_action')


@pytest.mark.slow
def test_a_plot_is_zoomed_to_a_range_and_a_long_reading_scrolls(tmp_path):
    _ready()
    with Screens(width=1024, height=700, scale=1) as screens:
        screens.open(_project())
        screens.select('History')
        screens.click('read-flat')                         # the trace, on two axes
        (start, end), log = screens._shown('spectrum-area', 'x')
        assert not log and start <= 0.01 and end >= 3.9
        before = screens.shot(tmp_path / 'before.png')
        screens.wheel('spectrum-area', (0.3, 1.05), 1)
        (low, high), _ = screens._shown('spectrum-area', 'x')
        # one notch takes the span to 1.02 ** -15 of itself, about the pointer
        assert high - low == pytest.approx((end - start) * 1.02 ** -15, rel=1e-3)
        screens.zoom(x=(1.0, 2.0), y=(-0.5, 0.5))
        (low, high), _ = screens._shown('spectrum-area', 'x')
        assert (low, high) == pytest.approx((1.0, 2.0), abs=2e-3)
        (low, high), _ = screens._shown('spectrum-area', 'y')
        assert (low, high) == pytest.approx((-0.5, 0.5), abs=2e-3)
        after = screens.shot(tmp_path / 'after.png')
        screens.select('History')
        screens.action('project.time_statistics')
        screens.scroll('view-reading', 'end')
        with pytest.raises(ScreensError, match='start, center, end or nearest'):
            screens.scroll('view-reading', 'bottom')
    assert after.read_bytes() != before.read_bytes()
