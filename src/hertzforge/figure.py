"""A plot drawn to a picture from a script, with no window open (`hertzforge.save_figure`,
``hertzforge figure``).

The plot is the one a report's figure block draws for the same data (`export_html` builds the
same block): a spectrum, a time history, a comparison against a specification and its zones, a
stage of every channel, a CMIF, a MAC or a map. It is drawn by the shell's own viewers, in the
report viewer's page (`report/viewer.html`) with a figure in place of a report, so a figure in a
paper and the plot in the app are drawn by the same code. Headless Chrome draws the page, as the
recorder's does (`hertzforge.record`), and the picture is taken of the whole page as a PNG, at
`scale` device pixels to a CSS pixel so a printed figure is sharp.

Chrome (or Chromium, or Edge) is found on the machine, or named by HERTZFORGE_CHROME.
"""

from __future__ import annotations

import base64
import os
import struct
import tempfile
import time
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .record import RecordError

#: the largest picture, in device pixels a side: past it Chrome draws in tiles, slowly
MAX_SIDE = 8192


class FigureError(RecordError):
    """A figure that cannot be drawn, in words for the person drawing it."""


def _stress_block(compared: Any, name: str | None, caption: str,
                  unit_system: Any) -> dict[str, Any]:
    """The figure block of a comparison of two stresses: the test's against the field's, a point an
    element, in `unit_system` or the one every other figure defaults to."""
    from .service import display_units
    from .service.element_maps import stress_scatter
    from .units import DEFAULT_SYSTEM

    view = stress_scatter(compared)
    if name:
        view['title'] = name
    display_units.convert([view], (unit_system or DEFAULT_SYSTEM).name)
    return {'kind': 'figure', 'views': [view], 'caption': caption, 'note': ''}


def figure_block(data: Any, *, specification: Any = None, channel: str | None = None,
                 mode: str = 'curves', name: str | None = None, caption: str = '',
                 unit_system: Any = None, channels: Sequence[str] | None = None,
                 max_points: int | None = None, component: str = 'magnitude',
                 grid: bool = False) -> dict[str, Any]:
    """The figure block the shell's report page draws for `data` (`report.views.page_blocks`):
    its `views`, `caption` and `note`, and with `grid` the table of plots it lays them out in
    (`grid`, a row a node and a column a direction, each cell one control channel's plot), as
    a report's plot block with Grid set draws it. FigureError when there is nothing to plot."""
    from .core.element_stress import StressComparison
    from .report import _figure_payload
    from .report.views import page_blocks

    if data is None:
        raise FigureError('a figure plots data; give the data to draw (a scene of a geometry is '
                          'drawn by hertzforge.still)')
    if isinstance(data, StressComparison):
        given = [said for said, value, unset in (
            ('a specification', specification, None), ('a channel', channel, None),
            ('channels', channels, None), ('a number of points', max_points, None),
            ('a mode', mode, 'curves'), ('a component', component, 'magnitude'),
            ('a grid', grid, False)) if value != unset]
        if given:
            raise FigureError(f'a comparison of two stresses is one plot of every element, which '
                              f'{given[0]} does not change')
        return _stress_block(data, name, caption, unit_system)
    try:
        report, holder = _figure_payload(data, specification, channel, mode, None, None, None,
                                         name, caption, None, unit_system, False, channels,
                                         max_points, component, report_only=True)
        if grid:
            from .report import WHOLE_SET_MODES

            if channel is not None:
                raise FigureError('a grid draws every control channel; leave out the channel')
            if mode in WHOLE_SET_MODES:
                raise FigureError(f'a grid is a plot a channel, and mode {mode!r} draws '
                                  'every channel in one; draw it without grid')
            # the report block's own Grid setting (`report._grid_block`)
            report.blocks[0]['grid'] = True
        blocks = page_blocks(report, dict(holder.items()), unit_system,
                             object_groups=holder.object_groups)
    except ValueError as error:
        raise FigureError(str(error)) from None
    figures = [b for b in blocks if b.get('kind') == 'figure' and b.get('views')]
    if not figures:
        why = next((b.get('was') for b in blocks if b.get('kind') == 'unbound'), None)
        raise FigureError('nothing in the figure could be drawn: the data, specification and '
                          'channel do not meet' + (f' (a {why})' if why else ''))
    block = figures[0]
    if grid and not block.get('grid'):
        raise FigureError('the data names no control channel to lay out in a grid; draw it '
                          'without grid')
    return block


def figure_page(block: dict[str, Any], width: int, height: int, theme: str,
                fit: bool = False) -> str:
    """The report viewer's page with the figure `block`'s views alone on it, `width` by
    `height` CSS pixels, in the `light` or `dark` theme, ready for a browser to draw. With
    `fit` the stage grows to its content and `height` is what its plots share."""
    from .report.viewer import DATA, THEMES, viewer_page
    from .service import frames

    if theme not in THEMES:
        raise FigureError(f'the theme is light or dark, not {theme!r}')
    setup: dict[str, Any] = {'width': int(width), 'height': int(height)}
    if fit:
        setup['fit'] = True
    if block.get('caption'):
        setup['caption'] = str(block['caption'])
    if block.get('note'):
        setup['note'] = str(block['note'])
    figure: dict[str, Any] = {'views': block['views'], 'setup': setup}
    if block.get('grid'):
        figure['grid'] = block['grid']
    frame = frames.pack({'type': 'response', 'id': 0, 'result': {'figure': figure}})
    data = frame.encode('utf-8') if isinstance(frame, str) else frame
    page = viewer_page()
    if DATA not in page:
        raise FigureError('the report viewer holds no place for data; build it again')
    page = page.replace(DATA, base64.b64encode(data).decode('ascii'), 1)
    return page.replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">', 1)


def draw(page: str, output: str | os.PathLike, width: int, height: int,
         scale: float = 2.0, fit: bool = False) -> Path:
    """`page` drawn in headless Chrome at `width` by `height` CSS pixels and `scale` device
    pixels to each, and the whole of it written to `output`, a PNG; its path. With `fit` the
    picture is as tall as the figure stage grew, up to `MAX_SIDE` device pixels."""
    from .record import _Chrome, find_chrome, opened

    chrome = find_chrome()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hertzforge-figure-') as folder:
        path = Path(folder) / 'figure.html'
        path.write_text(page, encoding='utf-8')
        browser = _Chrome(chrome, width, height)
        try:
            browser.call('Emulation.setDeviceMetricsOverride',
                         {'width': int(width), 'height': int(height),
                          'deviceScaleFactor': float(scale), 'mobile': False})
            opened(browser, path)
            if fit:
                grown = browser.evaluate(
                    "Math.ceil(document.querySelector('[data-testid=figure-stage]')"
                    ".getBoundingClientRect().height)")
                height = max(int(height), min(int(grown or 0), int(MAX_SIDE / float(scale))))
                browser.call('Emulation.setDeviceMetricsOverride',
                             {'width': int(width), 'height': height,
                              'deviceScaleFactor': float(scale), 'mobile': False})
                # the page laid out again at the new height before it is captured
                browser.evaluate('new Promise((r) => requestAnimationFrame(() => '
                                 'requestAnimationFrame(() => r(true))))')
            shot = browser.call('Page.captureScreenshot', {
                'format': 'png', 'fromSurface': True,
                'clip': {'x': 0, 'y': 0, 'width': int(width), 'height': int(height),
                         'scale': 1}})
        finally:
            browser.close()
    output.write_bytes(base64.b64decode(shot['data']))
    return output


#: the paper a report is printed on, in inches, when its page sets no size: Letter
PAPER = (8.5, 11.0)
#: what a figure as tall as a page leaves for its caption, in the page's pixels
CAPTION_PX = 72

#: how long a report page is given to draw its figures before it is printed, as the report
#: viewer gives them before its print dialog (`ReportViewer` SETTLE_MS)
SETTLE_S = 1.2


def noted(path: str | os.PathLike, words: str) -> None:
    """Write `words` in a PNG's own data, as the text chunk 'Comment' that a viewer's properties
    show, before the picture's."""
    held = Path(path).read_bytes()
    chunk = b'iTXt' + b'Comment\0\0\0\0\0' + words.encode('utf-8')
    # after the signature and the header chunk, which comes first and is of one length
    at = 8 + 25
    Path(path).write_bytes(held[:at] + struct.pack('>I', len(chunk) - 4) + chunk
                           + struct.pack('>I', zlib.crc32(chunk)) + held[at:])


def print_pdf(page: str, output: str | os.PathLike) -> Path:
    """A report page from `report.viewer.viewer_html` drawn in headless Chrome and printed to
    `output`, a PDF, as the app prints it: on Letter paper unless the page sets its own size,
    with the page's own margins and running heads, and without the screen's backgrounds, as a
    browser prints by default; its path."""
    from .record import READY_S, _Chrome, find_chrome
    from .report import contents
    from .report.identity import MARGINS

    # the margins the report identity's printed page sets (`report.identity.MARGINS`), on
    # every report, so the width a plot is laid out at is the width it is printed at; a plot
    # drawn for the screen's width was cut off at the paper's right edge
    top, side = MARGINS
    width = int((PAPER[0] - 2 * side) * 96)
    chrome = find_chrome()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hertzforge-pdf-') as folder:
        path = Path(folder) / 'report.html'
        path.write_text(page, encoding='utf-8')
        browser = _Chrome(chrome, width, 1000)
        try:
            for domain in ('Page.enable', 'Runtime.enable', 'Inspector.enable'):
                browser.call(domain)
            # laid out at the paper's width and in its print styles, so each plot is drawn
            # once at the size it is printed
            browser.call('Emulation.setDeviceMetricsOverride',
                         {'width': width, 'height': 1000, 'deviceScaleFactor': 2,
                          'mobile': False})
            browser.call('Emulation.setEmulatedMedia', {'media': 'print'})
            browser.call('Page.navigate', {'url': path.as_uri()})
            deadline = time.monotonic() + READY_S
            # the page drawn, its fonts in, and every plot's canvas laid out
            ready = ("!!document.querySelector('[data-testid=report-page], .error')"
                     " && document.fonts.status === 'loaded'"
                     " && [...document.querySelectorAll('canvas')]"
                     ".every((c) => c.width > 0 && c.height > 0)")
            while not browser.evaluate(ready):
                if time.monotonic() > deadline:
                    why = browser.errors[-1] if browser.errors else 'it said nothing'
                    raise FigureError(f'the report did not draw in {READY_S:g} s: {why}')
                time.sleep(0.1)
            failed = browser.evaluate("document.querySelector('.error')?.textContent ?? null")
            if failed:
                raise FigureError(f'the report page could not be drawn: {failed}')
            # a map of many channels has a height a row, which can be more than a page holds with
            # its caption: it is drawn as tall as that, on one page
            room = int((PAPER[1] - 2 * top) * 96) - CAPTION_PX
            browser.evaluate("document.querySelectorAll('.view').forEach((each) => {"
                             f" if (parseFloat(each.style.height) > {room})"
                             f" each.style.height = '{room}px'; }})")
            time.sleep(SETTLE_S)
            # a map's scale is a colored background, which paper goes without unless it is told
            browser.evaluate("document.querySelectorAll('.legend .bar')"
                             ".forEach((each) => { each.style.printColorAdjust = 'exact'; })")

            def printing() -> bytes:
                printed = browser.call('Page.printToPDF', {
                    'printBackground': False, 'preferCSSPageSize': True,
                    'paperWidth': PAPER[0], 'paperHeight': PAPER[1], 'marginTop': top,
                    'marginBottom': top, 'marginLeft': side, 'marginRight': side})
                return base64.b64decode(printed['data'])

            pdf = printing()
            if browser.evaluate("!!document.querySelector('[data-part]')"):
                # the page a part begins on is known once the report is printed, so the contents
                # is filled in from the first printing and the second has it
                browser.evaluate(contents.filled(contents.pages_of(pdf)))
                pdf = printing()
        finally:
            browser.close()
    output.write_bytes(pdf)
    return output


def save_views(path: str | os.PathLike, views: Sequence[Mapping[str, Any]], *,
               caption: str = '', theme: str = 'light', width: int = 1000, height: int = 600,
               scale: float = 2.0, fit: bool = True) -> str:
    """Draw views the analysis service made to a PNG with no window open.

        from hertzforge.service import projects
        from hertzforge.service.ops_spectra import OPERATIONS

        op = {op.id: op for op in OPERATIONS}['project.confidence_band']
        kinds = {name: projects.kind_of(obj) for name, obj in project.items()}
        views = op.run(project, op.resolve({'spectrum': 'Time History PSDs'}, objects=kinds))
        hertzforge.figure.save_views('confidence.png', views)

    Any reading the app shows is a list of the shell's views (`View`), and the figure stage
    draws them as the app does, one under another: a reading's rows or a table take the height
    they need. With `fit` (the default) the picture grows to hold them all and the plots share
    `height`; without it the picture is `height` tall and the plots take what the rows leave. `save_figure` is this for the plot a
    report's figure block draws.

    Parameters
    ----------
    path : str or os.PathLike
        Where the .png goes.
    views : sequence of dict
        The views, each with its `view` kind, as an operation returns them.
    caption : str, optional
        A line written under the views.
    theme : {'light', 'dark'}, default 'light'
        The app's light or dark look.
    width : int, default 1000
        The picture's width in CSS pixels; at least 160.
    height : int, default 600
        The picture's height in CSS pixels, or with `fit` the height its plots share; at
        least 120.
    scale : float, default 2
        Device pixels to a CSS pixel, from 0.5 to 4.
    fit : bool, default True
        Grow the picture to hold every row of a reading.

    Returns
    -------
    str
        The path written.

    Raises
    ------
    FigureError
        When there is no view, a view has no kind, a size or scale is out of range, or Chrome
        cannot be found or does not draw it.
    """
    views = list(views)
    if not views or not all(isinstance(v, Mapping) and v.get('view') for v in views):
        raise FigureError('views is a list of the views an operation returns, each with its '
                          'kind (`view`)')
    width, height = _checked_size(width, height, scale)
    block = {'views': [dict(v) for v in views], 'caption': caption}
    return str(draw(figure_page(block, width, height, theme, fit), path, width, height, scale,
                    fit))


def reading_views(op_id: str, objects: Any, *, links: Sequence[tuple[str, str]] = (),
                  **params: Any) -> list[dict[str, Any]]:
    """The views an operation of the app returns, run from a script as the app runs it.

        views = hertzforge.figure.reading_views(
            'project.pulse_check', {'Shock': history}, history='Shock',
            shape='half-sine', peak=50 * 9.80665, duration=0.011)

    Parameters
    ----------
    op_id : str
        The operation, as the app's action table names it (`project.signature`).
    objects : Project or mapping of str to object
        A project, or the objects by name, put in a new project in that order.
    links : sequence of (str, str), optional
        Pairs of objects linked in the project before the operation runs, as the app links a
        measurement to its specification.
    **params
        The operation's parameters by name, in SI units; an object parameter takes the object's
        name. Those not given take the operation's defaults.

    Returns
    -------
    list of dict
        The views, as `save_views` draws them.

    Raises
    ------
    FigureError
        When there is no such operation, or its parameters are refused, in the operation's
        words.
    """
    import difflib

    from .project import Project
    from .service import projects
    from .service.protocol import ProtocolError
    from .service.server import OPERATIONS

    operations = {op.id: op for op in OPERATIONS}
    op = operations.get(op_id)
    if op is None:
        near = difflib.get_close_matches(op_id, list(operations), n=3)
        raise FigureError(f'there is no operation {op_id!r}'
                          + (f'; did you mean {", ".join(near)}?' if near else ''))
    if isinstance(objects, Project):
        project = objects
    elif isinstance(objects, Mapping):
        project = Project('Reading')
        for name, obj in objects.items():
            project.add(name, obj)
    else:
        raise FigureError(f'objects is a Project or a mapping of name to object, not '
                          f'{type(objects).__name__}')
    for one, other in links:
        project.link(one, other)
    try:
        values = op.resolve(params, objects={n: projects.kind_of(o) for n, o in project.items()},
                            verbs={n: projects.verbs_of(project, n) for n in project})
        views = op.run(project, values)
    except (ProtocolError, KeyError, ValueError, TypeError) as error:
        raise FigureError(f'{op_id}: {error}') from None
    return [dict(v) for v in views or ()]


def save_reading(path: str | os.PathLike, op_id: str, objects: Any, *,
                 links: Sequence[tuple[str, str]] = (), caption: str = '', theme: str = 'light',
                 width: int = 1000, height: int = 600, scale: float = 2.0, fit: bool = True,
                 **params: Any) -> str:
    """Draw what an operation of the app shows to a PNG, from a script: `reading_views` then
    `save_views`.

        hertzforge.save_reading('stroke.png', 'project.stroke', {'Shock': history},
                                history='Shock')

    Parameters
    ----------
    path : str or os.PathLike
        Where the .png goes.
    op_id : str
        The operation, as the app's action table names it.
    objects : Project or mapping of str to object
        What it runs on, as `reading_views` takes it.
    links : sequence of (str, str), optional
        Pairs of objects linked before it runs.
    caption : str, optional
        A line written under the views.
    theme : {'light', 'dark'}, default 'light'
        The app's light or dark look.
    width : int, default 1000
        The picture's width in CSS pixels.
    height : int, default 600
        The height its plots share, in CSS pixels.
    scale : float, default 2
        Device pixels to a CSS pixel, from 0.5 to 4.
    fit : bool, default True
        Grow the picture to hold every row of the reading.
    **params
        The operation's parameters by name.

    Returns
    -------
    str
        The path written.

    Raises
    ------
    FigureError
        As `reading_views` and `save_views` raise it, or when the operation returns no view.
    """
    views = reading_views(op_id, objects, links=links, **params)
    if not views:
        raise FigureError(f'{op_id} returned nothing to draw for these objects')
    return save_views(path, views, caption=caption, theme=theme, width=width, height=height,
                      scale=scale, fit=fit)


def _checked_size(width: Any, height: Any, scale: Any) -> tuple[int, int]:
    """The picture's size in CSS pixels, or FigureError for one too small or too large."""
    width, height = int(width), int(height)
    if width < 160 or height < 120:
        raise FigureError('the picture is at least 160 by 120 pixels')
    if not 0.5 <= float(scale) <= 4:
        raise FigureError(f'the scale is from 0.5 to 4 device pixels a pixel, not {scale}')
    if max(width, height) * float(scale) > MAX_SIDE:
        raise FigureError(f'the picture is at most {MAX_SIDE} device pixels a side; make it '
                          'smaller or lower the scale')
    return width, height


def save_figure(path: str | os.PathLike, data: Any, *, specification: Any = None,
                channel: str | None = None, mode: str = 'curves', name: str | None = None,
                caption: str = '', theme: str = 'light', unit_system: Any = None,
                channels: Sequence[str] | None = None, max_points: int | None = None,
                component: str = 'magnitude', width: int = 1000, height: int = 600,
                scale: float = 2.0, grid: bool = False) -> str:
    """Draw one plot to a PNG with no window open.

        hertzforge.save_figure('asd.png', psd, specification=spec, channel='101Z+')
        hertzforge.save_figure('history.png', record, channels=['2Z+'], theme='light')

    The plot is the one a report's figure block draws, and `export_html` writes as a page, drawn
    by the app's own viewers: `data` against `specification` and its zones when one is given, of
    one `channel` when named, in `mode` ('curves', 'stage', 'cmif', 'mac' or 'map'). A spectrum
    is drawn as it was computed, flat across each line's bin. A comparison of two element stresses
    is the test's stress against the field's, a point an element. The picture is `width` by `height`
    CSS pixels, and `scale` device pixels to each (2 by default, so a printed figure is sharp).

    Parameters
    ----------
    path : str or path-like
        Where the .png goes.
    data : DataArray, ShapeSet or StressComparison
        What the plot draws.
    specification : Specification, optional
        What `data` is drawn against.
    channel : str, optional
        The one channel to draw, by its DOF ('101Z+'), or the pair of a record between two
        ('101Z+/1Z+'): of a comparison, a control channel. The modes that draw every channel
        take none.
    mode : str, default 'curves'
        The plot's reading.
    name : str, optional
        What the legend calls `data`.
    caption : str, optional
        A line written under the plot.
    theme : {'light', 'dark'}, default 'light'
        The app's light or dark look.
    unit_system : UnitSystem, optional
        The units it is drawn in.
    channels : sequence of str, optional
        The records of `data` (and of `specification`) to keep, by response DOF ('101Z+').
    max_points : int, optional
        The most points a curve keeps, every peak and dip kept; at least 16.
    component : {'magnitude', 'phase', 'real', 'imag'}, default 'magnitude'
        How a plot of complex data reads.
    width : int, default 1000
        The picture's width in CSS pixels; at least 160.
    height : int, default 600
        The picture's height in CSS pixels; at least 120.
    scale : float, default 2
        Device pixels to a CSS pixel, from 0.5 to 4.
    grid : bool, default False
        Lay every control channel out as a table of plots, a row a node and a column a
        direction, as a report's plot block with Grid set draws it.

    Returns
    -------
    str
        The path written.

    Raises
    ------
    FigureError
        When there is nothing to plot, when `grid` finds no control channel or is given with
        `channel`, for a size or scale out of range, or when Chrome cannot be found or does not draw it.
    """
    width, height = _checked_size(width, height, scale)
    block = figure_block(data, specification=specification, channel=channel, mode=mode,
                         name=name, caption=caption, unit_system=unit_system,
                         channels=channels, max_points=max_points, component=component,
                         grid=grid)
    page = figure_page(block, width, height, theme)
    return str(draw(page, path, width, height, scale))
