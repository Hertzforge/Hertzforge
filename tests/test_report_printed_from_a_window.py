"""A report printed from a browser's window, as the app's Print and a reader's own menu do it: every
plot is whole on the paper. `figure.print_pdf` lays the page out at the paper's width before it
draws, so what it prints says nothing about a window wider than the paper."""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import time
import zlib
from pathlib import Path

import numpy as np
import pytest
from test_derivation_report import SHEETS, issued

from hertzforge import Project
from hertzforge.core.data import Specification
from hertzforge.core.report import Report
from hertzforge.io import run_convert
from hertzforge.record import RecordError, _Chrome, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import render_html
from hertzforge.report.contents import _objects
from hertzforge.report.viewer import viewer_html
from hertzforge.service.reports import _printable, generate, page_views

GOLDEN = Path(__file__).resolve().parents[1] / 'schema' / 'golden' / 'runs'
#: in inches, and the side margin of a report's printed page
PAPERS = {'Letter': (8.5, 11.0), 'A4': (8.27, 11.69)}
SIDE = 0.6
#: a plot's own border, a pixel at either side of it
BORDER = 2.0 / 96.0
KINDS = ('random with limits', 'shock', 'tones', '2 controls')


def _times(a, b):
    """The matrix of `a` and then `b`, each a PDF's six numbers."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def pictures(pdf):
    """The left and right edge of every picture a printed PDF places, in inches: a plot's canvas is
    one, placed at its full width even where the page hides the end of it."""
    objects = _objects(pdf)
    out = []
    for body in objects.values():
        if not re.search(rb'/Type\s*/Page\b(?!s)', body):
            continue
        held = objects[int(re.search(rb'/Contents (\d+) 0 R', body)[1])]
        drawn = zlib.decompressobj().decompress(held.partition(b'stream')[2].lstrip(b'\r\n'))
        at, kept, numbers = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), [], []
        named = {name: int(number) for name, number in re.findall(rb'/(X\d+) (\d+) 0 R', body)}
        resources = re.search(rb'/Resources (\d+) 0 R', body)
        if resources:
            named |= {name: int(number) for name, number in re.findall(
                rb'/(X\d+) (\d+) 0 R', objects[int(resources[1])])}
        last = b''
        for word in drawn.split():
            if word == b'q':
                kept.append(at)
            elif word == b'Q':
                at = kept.pop()
            elif word == b'cm':
                at = _times(numbers[-6:], at)
            elif word == b'Do' and b'/Image' in objects[named[last[1:]]][:400]:
                ends = sorted((at[4], at[4] + at[0]))
                out.append((ends[0] / 72, ends[1] / 72))
            try:
                numbers.append(float(word))
            except ValueError:
                numbers = []
            last = word
    return out


def printed(pages, folder, width=1366, plots=True):
    """Each page printed from a window `width` wide, on each paper, once its `plots` are drawn."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    out = {}
    browser = _Chrome(chrome, width, 768)
    try:
        browser.call('Page.enable')
        # the dialog a page asks for has nobody to answer it here
        browser.call('Page.addScriptToEvaluateOnNewDocument',
                     {'source': 'window.asked = 0; window.print = () => { window.asked += 1; };'})
        for k, (name, page) in enumerate(pages.items()):
            path = folder / f'{k}.html'
            path.write_text(page, encoding='utf-8')
            browser.call('Page.navigate', {'url': path.as_uri()})
            deadline = time.monotonic() + 30
            waits = 'window.asked > 0' if name.endswith('by the app') else 'true'
            while not browser.evaluate(
                    f"document.readyState === 'complete' && {waits}"
                    " && document.fonts.status === 'loaded'"
                    f" && document.querySelectorAll('{"canvas" if plots else "table"}').length > 0"
                    " && [...document.querySelectorAll('canvas')].every((c) => c.width > 0)"):
                assert time.monotonic() < deadline, f'{name} did not draw'
                time.sleep(0.1)
            time.sleep(0.3)
            for paper, (across, down) in PAPERS.items():
                got = browser.call('Page.printToPDF', {
                    'preferCSSPageSize': True, 'paperWidth': across, 'paperHeight': down})
                out[name, paper] = base64.b64decode(got['data'])
    finally:
        browser.close()
    return out


def test_every_plot_of_a_sheet_and_its_report_is_whole_on_the_paper(tmp_path):
    pages, wanted = {}, {}
    for kind in KINDS:
        project = SHEETS[kind]()
        blocks = told.derivation_blocks(project)
        project.add('Printed', Report('Printed', blocks))
        page = viewer_html(project['Printed'], project)
        pages |= {f'{kind}, by the app': _printable(page), f'{kind}, by its reader': page,
                  f'{kind}, the core page': render_html(project['Printed'], project)}
    for (name, paper), pdf in printed(pages, tmp_path).items():
        wanted[name, paper] = pictures(pdf)
    assert all(wanted.values()), 'a page was printed with no plot'
    cut = {key: max(right for _left, right in found) for key, found in wanted.items()
           if max(right for _left, right in found) > PAPERS[key[1]][0] - SIDE + BORDER}
    assert not cut


def test_a_channel_table_is_whole_on_the_paper(tmp_path):
    """A run's channel table has more columns than Letter is wide, and the last of them were cut off
    the print: every heading and every value lies inside the paper's margins."""
    reader = shutil.which('pdftotext')
    if reader is None:
        pytest.skip('no pdftotext to read the print with')
    folder = tmp_path / 'mimo_random'
    shutil.copytree(GOLDEN / 'mimo_random', folder)
    project = Project.open(run_convert.convert(str(folder)).path)
    table = project['Channel Table']
    for k in range(table.num_channels):
        for name, value in (('abort_accel_g', 100.0), ('abort_velocity_ips', 150.0),
                            ('abort_displacement_mil', 12.3), ('polarity', 'positive'),
                            ('iepe_bias', 11.0), ('range_max', 500.0),
                            ('comment', f'the plate over shaker {k + 1}, on its stinger')):
            table.set_cell(name, k, value)
    project.add('Report', Report('Report', [
        {'kind': 'table', 'source': 'Channel Table', 'caption': 'Instrumentation'}]))
    last = page_views(project, {'name': 'Report'})['blocks'][0]['views'][0]['columns'][-1]
    page = viewer_html(project['Report'], project)
    pages = {'by the app': _printable(page), 'by its reader': page,
             'the core page': render_html(project['Report'], project)}
    for (name, paper), pdf in printed(pages, tmp_path, plots=False).items():
        path = tmp_path / 'print.pdf'
        path.write_bytes(pdf)
        words = subprocess.run([reader, '-bbox', str(path), '-'], capture_output=True, text=True,
                               check=True).stdout
        found = [(word, float(right)) for right, word in re.findall(
            r'xMax="([\d.]+)"[^>]*>([^<]*)</word>', words)]
        said = ''.join(word for word, _right in found)
        for wanted in ('Sensitivity', 'Displacement', '12.3', 'acceleration', 'stinger',
                       last.split()[0]):
            assert wanted in said, f'{wanted} is not on the {paper} print {name}'
        # a page with no margins of its own is printed with the browser's, a centimeter
        assert max(right for _word, right in found) <= 72.0 * (PAPERS[paper][0] - 1 / 2.54) + 1.0, (
            f'the {paper} print {name} is cut')


def test_no_word_or_button_lies_over_the_curve_of_a_small_plot(tmp_path):
    """The button that draws an axis down to its lowest covered the plots of a sheet; the words are
    under them, on the screen and on paper."""
    f = np.geomspace(5.0, 2000.0, 60)
    level = np.where(f < 20.0, 1e-9, 0.04) * 9.80665 ** 2
    project = issued('random', Specification(
        f, np.tile(level, (2, 1)), response_dof=['1Z+', '2Z+'], reference_dof=['1Z+', '2Z+'],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    project.add('Printed', Report('Printed', told.derivation_blocks(project)))
    path = tmp_path / 'page.html'
    path.write_text(viewer_html(project['Printed'], project), encoding='utf-8')
    try:
        browser = _Chrome(find_chrome(), 1366, 768)
    except RecordError as error:
        pytest.skip(str(error))
    shown = ("[...document.querySelectorAll('{0}')].filter((each) => "
             "getComputedStyle(each).display !== 'none').length")
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': path.as_uri()})
        deadline = time.monotonic() + 30
        while not browser.evaluate("document.querySelectorAll('.lowfoot').length > 0"):
            assert time.monotonic() < deadline, 'no plot of the page has lower values'
            time.sleep(0.1)
        for media in ('screen', 'print'):
            browser.call('Emulation.setEmulatedMedia', {'media': media})
            assert browser.evaluate(shown.format('.panel .lowfoot')) == 0
            assert browser.evaluate(shown.format('.lowsaid')) >= 1
        assert browser.evaluate(shown.format('.lowfoot')) == 0
        # and a plot that shows all of its values says nothing
        whole = SHEETS['shock']()
        whole.add('Printed', Report('Printed', told.derivation_blocks(whole)))
        path.write_text(viewer_html(whole['Printed'], whole), encoding='utf-8')
        browser.call('Page.navigate', {'url': path.as_uri()})
        while not browser.evaluate("document.title.length > 0 && "
                                   "document.querySelectorAll('.lowsaid').length > 0"):
            assert time.monotonic() < deadline, 'the page did not draw'
            time.sleep(0.1)
        assert browser.evaluate("document.querySelectorAll('.lowfoot').length") == 0
        assert browser.evaluate(shown.format('.lowsaid')) == 0
    finally:
        browser.close()


def test_a_print_carries_nothing_to_press(tmp_path):
    """A shock run's spectra are drawn a channel at a time from a list on the screen: paper has no
    list, no button and no slider, and says the other channels are not printed."""
    reader = shutil.which('pdftotext')
    if reader is None:
        pytest.skip('no pdftotext to read the print with')
    folder = tmp_path / 'mimo_shock'
    shutil.copytree(GOLDEN / 'mimo_shock', folder)
    project = Project.open(run_convert.convert(str(folder)).path)
    name = generate(project, {'template': 'run'})
    figures = [block for block in project[name].blocks if block['kind'] == 'plot']
    project.add('Printed', Report('Printed', figures))
    page = _printable(viewer_html(project['Printed'], project, object_groups=project.object_groups))
    path = tmp_path / 'print.pdf'
    path.write_bytes(next(iter(printed({'by the app': page}, tmp_path).values())))
    said = ' '.join(subprocess.run([reader, str(path), '-'], capture_output=True, text=True,
                                   check=True).stdout.split())
    assert 'the others are not printed' in said and 'drop-down' not in said
    for control in ('Copy', 'Reset', 'Save', 'Download'):
        assert control not in said, f'{control} is on the paper'
