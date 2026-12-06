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
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .record import RecordError

#: the largest picture, in device pixels a side: past it Chrome draws in tiles, slowly
MAX_SIDE = 8192


class FigureError(RecordError):
    """A figure that cannot be drawn, in words for the person drawing it."""


def figure_block(data: Any, *, specification: Any = None, channel: str | None = None,
                 mode: str = 'curves', name: str | None = None, caption: str = '',
                 unit_system: Any = None, channels: Sequence[str] | None = None,
                 max_points: int | None = None,
                 component: str = 'magnitude') -> dict[str, Any]:
    """The figure block the shell's report page draws for `data` (`report.views.page_blocks`):
    its `views`, `caption` and `note`. FigureError when there is nothing to plot, or when the
    plot is a table of plots, which a report draws and a single picture does not."""
    from .report import _figure_payload
    from .report.views import page_blocks

    if data is None:
        raise FigureError('a figure plots data; give the data to draw (a scene of a geometry is '
                          'drawn by hertzforge.still)')
    try:
        report, holder = _figure_payload(data, specification, channel, mode, None, None, None,
                                         name, caption, None, unit_system, False, channels,
                                         max_points, component, report_only=True)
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
    if block.get('grid'):
        raise FigureError('this plot is a table of plots, one a node and direction, as a report '
                          'lays it out; name one channel, or draw it with export_html')
    return block


def figure_page(block: dict[str, Any], width: int, height: int, theme: str) -> str:
    """The report viewer's page with the figure `block`'s views alone on it, `width` by
    `height` CSS pixels, in the `light` or `dark` theme, ready for a browser to draw."""
    from .report.viewer import DATA, THEMES, viewer_page
    from .service import frames

    if theme not in THEMES:
        raise FigureError(f'the theme is light or dark, not {theme!r}')
    setup: dict[str, Any] = {'width': int(width), 'height': int(height)}
    if block.get('caption'):
        setup['caption'] = str(block['caption'])
    if block.get('note'):
        setup['note'] = str(block['note'])
    frame = frames.pack({'type': 'response', 'id': 0,
                         'result': {'figure': {'views': block['views'], 'setup': setup}}})
    data = frame.encode('utf-8') if isinstance(frame, str) else frame
    page = viewer_page()
    if DATA not in page:
        raise FigureError('the report viewer holds no place for data; build it again')
    page = page.replace(DATA, base64.b64encode(data).decode('ascii'), 1)
    return page.replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">', 1)


def draw(page: str, output: str | os.PathLike, width: int, height: int,
         scale: float = 2.0) -> Path:
    """`page` drawn in headless Chrome at `width` by `height` CSS pixels and `scale` device
    pixels to each, and the whole of it written to `output`, a PNG; its path."""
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
            shot = browser.call('Page.captureScreenshot', {
                'format': 'png', 'fromSurface': True,
                'clip': {'x': 0, 'y': 0, 'width': int(width), 'height': int(height),
                         'scale': 1}})
        finally:
            browser.close()
    output.write_bytes(base64.b64decode(shot['data']))
    return output


def save_figure(path: str | os.PathLike, data: Any, *, specification: Any = None,
                channel: str | None = None, mode: str = 'curves', name: str | None = None,
                caption: str = '', theme: str = 'light', unit_system: Any = None,
                channels: Sequence[str] | None = None, max_points: int | None = None,
                component: str = 'magnitude', width: int = 1000, height: int = 600,
                scale: float = 2.0) -> str:
    """Draw one plot to a PNG with no window open.

        hertzforge.save_figure('asd.png', psd, specification=spec, channel='101Z+')
        hertzforge.save_figure('history.png', record, channels=['2Z+'], theme='light')

    The plot is the one a report's figure block draws, and `export_html` writes as a page, drawn
    by the app's own viewers: `data` against `specification` and its zones when one is given, of
    one `channel` when named, in `mode` ('curves', 'stage', 'cmif', 'mac' or 'map'). A spectrum
    is drawn as it was computed, flat across each line's bin. The picture is `width` by `height`
    CSS pixels, and `scale` device pixels to each (2 by default, so a printed figure is sharp).

    Parameters
    ----------
    path : str or path-like
        Where the .png goes.
    data : DataArray or ShapeSet
        What the plot draws.
    specification : Specification, optional
        What `data` is drawn against.
    channel : str, optional
        The one control channel of a comparison to draw.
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

    Returns
    -------
    str
        The path written.

    Raises
    ------
    FigureError
        When there is nothing to plot, when the plot is a table of plots (name one channel),
        for a size or scale out of range, or when Chrome cannot be found or does not draw it.
    """
    width, height = int(width), int(height)
    if width < 160 or height < 120:
        raise FigureError('the picture is at least 160 by 120 pixels')
    if not 0.5 <= float(scale) <= 4:
        raise FigureError(f'the scale is from 0.5 to 4 device pixels a pixel, not {scale}')
    if max(width, height) * float(scale) > MAX_SIDE:
        raise FigureError(f'the picture is at most {MAX_SIDE} device pixels a side; make it '
                          'smaller or lower the scale')
    block = figure_block(data, specification=specification, channel=channel, mode=mode,
                         name=name, caption=caption, unit_system=unit_system,
                         channels=channels, max_points=max_points, component=component)
    page = figure_page(block, width, height, theme)
    return str(draw(page, path, width, height, scale))
