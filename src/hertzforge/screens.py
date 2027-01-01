"""The app's own window, pictured from a script (`hertzforge.screens`, `hertzforge screens`).

A guide or a course shows the app at work: a project open, its objects picked, a reading run and
its panel drawn. Here a script makes those pictures. The analysis service starts with the shell's
built pages, headless Chrome opens the shell as a person would, and each step is the click or
the typing a person would do, found by the shell's own `data-testid`s, so the pictures are the
app as it is and are made again when it changes.

    from hertzforge.screens import Screens

    with Screens(width=1440, height=900, theme='light') as screens:
        screens.open('plate.hforge')
        screens.select('Time History')
        screens.action('project.time_statistics')
        screens.shot('statistics.png', marks=['action-project.time_statistics'])

The same steps can be a list in a JSON file, run by `hertzforge screens STEPS -o FOLDER`, so a
chapter's pictures are data rather than code (`run_steps`).

Chrome, Chromium or Edge must be on the machine, as for `hertzforge record`; the control
service is not started, so the workspaces that need it (Acquire, Simulate) are not shown."""

from __future__ import annotations

import base64
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Self

from .record import RecordError, _Chrome, find_chrome

#: how long a step waits for the shell before it says what it was waiting for
WAIT_S = 60.0
#: the outline drawn round a marked control, inside its edge so a scrolled pane does not cut it
MARK_STYLE = 'outline: 3px solid #E87722 !important; outline-offset: -3px !important;'


class ScreensError(RecordError):
    """A picture of the app that cannot be made, in words for the person running the script."""


def _testid(name: str) -> str:
    """The CSS selector of the element with `data-testid` `name`. The name is quoted as it is,
    not escaped to ASCII: a CSS string reads `\\u00b1` as `u00b1`, so a test id holding a
    character such as ± would never match."""
    return f'[data-testid={json.dumps(name, ensure_ascii=False)}]'


class Screens:
    """The shell open in headless Chrome on its own analysis service, driven step by step.

    `width` and `height` are the window's size in CSS pixels, `scale` the pixels drawn to each
    (2 for a printed page), and `theme` `light` or `dark`. Close it, or use it in a `with`, to
    stop Chrome and the service."""

    def __init__(self, *, width: int = 1440, height: int = 900, scale: float = 2.0,
                 theme: str = 'light', python: str | None = None) -> None:
        if theme not in ('light', 'dark'):
            raise ScreensError(f"the theme is light or dark, not {theme!r}")
        if not (640 <= width <= 3840 and 480 <= height <= 2400):
            raise ScreensError(f'the window is from 640 by 480 to 3840 by 2400, not {width} by '
                               f'{height}')
        if not 0.5 <= scale <= 4:
            raise ScreensError(f'the scale is from 0.5 to 4, not {scale}')
        self.width, self.height, self.scale, self.theme = width, height, scale, theme
        executable = find_chrome()
        from .service.server import shell_folder

        if shell_folder() is None:
            raise ScreensError('this install carries no built interface to picture; in a source '
                               'checkout build it once with `npm ci --prefix ui` and '
                               '`npm --prefix ui run build`')
        self._mac: bool | None = None
        self._service = _start_service(python or sys.executable)
        try:
            self.url: str = self._service_url()
            self._browser = _Chrome(executable, width, height)
        except BaseException:
            self._stop_service()
            raise
        try:
            self._browser.call('Page.enable')
            self._browser.call('Runtime.enable')
            self._browser.call('Emulation.setDeviceMetricsOverride', {
                'width': width, 'height': height, 'deviceScaleFactor': scale, 'mobile': False})
            self._browser.call('Page.navigate', {'url': self.url})
            self._until('the shell connected to its service',
                        "/Connected/.test(document.querySelector("
                        f"{json.dumps(_testid('conn-analysis'))})?.textContent ?? '')")
        except BaseException:
            self.close()
            raise

    # ---- the service ------------------------------------------------------------------

    def _service_url(self) -> str:
        """The shell's address on the service, once it says it is listening."""
        deadline = time.monotonic() + WAIT_S
        heard: list[str] = []
        stream = self._service.stderr
        assert stream is not None
        while time.monotonic() < deadline:
            line = stream.readline()
            if not line:
                if self._service.poll() is not None:
                    break
                continue
            heard.append(line.rstrip())
            if 'listening on ws://' in line:
                address = line.split('ws://', 1)[1].strip().rstrip('/')
                host, port = address.rsplit(':', 1)
                # the rest of what it says is read off so its pipe never fills
                _drain(stream)
                # an address that names a workspace opens on it, past the landing page
                return (f'http://{host}:{port}/?analysis=ws://{host}:{port}/&control=none'
                        f'&theme={self.theme}#signals')
        self._stop_service()
        raise ScreensError('the analysis service did not start: '
                           + (' / '.join(heard[-5:]) or 'it said nothing'))

    def _stop_service(self) -> None:
        if self._service.poll() is None:
            self._service.terminate()
            try:
                self._service.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._service.kill()
                self._service.wait(timeout=10)

    def close(self) -> None:
        """Chrome and the service stopped."""
        browser = getattr(self, '_browser', None)
        if browser is not None:
            browser.close()
            self._browser = None
        self._stop_service()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- the page ---------------------------------------------------------------------

    def _js(self, expression: str) -> Any:
        return self._browser.evaluate(expression)

    def _until(self, what: str, condition: str, seconds: float = WAIT_S) -> None:
        """Wait until the page's `condition` (a JavaScript expression) holds."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._js(f'Boolean({condition})'):
                return
            time.sleep(0.1)
        errors = '; '.join(self._browser.errors[-3:])
        raise ScreensError(f'waited {seconds:g} s for {what}' + (f' (the page: {errors})'
                                                                  if errors else ''))

    def _present(self, testid: str, seconds: float = WAIT_S) -> None:
        self._until(f'{testid!r} on the page',
                    f'document.querySelector({json.dumps(_testid(testid))})', seconds)

    def _settled(self) -> None:
        """Wait until no operation or project load is running and the page has drawn."""
        busy = ', '.join(json.dumps(_testid(t)) for t in ('project-busy', 'op-progress'))
        self._until('the app to finish what it was doing',
                    f'![{busy}].some((s) => document.querySelector(s))')
        # two frames, so what just changed is painted before it is pictured
        self._js('new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))')
        time.sleep(0.3)

    def click(self, testid: str, *, add: bool = False) -> None:
        """Click the control with `data-testid` `testid`; with `add`, as with Ctrl (Command on a
        Mac) held, which adds an object to those picked."""
        self._present(testid)
        selector = json.dumps(_testid(testid))
        box = self._js(f'(() => {{ const e = document.querySelector({selector}); '
                       'e.scrollIntoView({block: "nearest"}); const r = e.getBoundingClientRect(); '
                       'return [r.x + r.width / 2, r.y + r.height / 2, r.width, r.height]; })()')
        x, y, w, h = box
        if w == 0 or h == 0:
            raise ScreensError(f'{testid!r} is on the page but not shown, so it cannot be clicked')
        # Command on a Mac, Ctrl elsewhere, as the shell reads it; on a Mac a Ctrl click is a
        # right click, which opens a menu and picks nothing
        modifiers = (4 if self._on_mac() else 2) if add else 0
        for kind in ('mousePressed', 'mouseReleased'):
            self._browser.call('Input.dispatchMouseEvent', {
                'type': kind, 'x': x, 'y': y, 'button': 'left', 'clickCount': 1,
                'modifiers': modifiers})
        self._settled()

    def _on_mac(self) -> bool:
        """Whether the page runs on a Mac, where Command, not Ctrl, adds to a selection."""
        if self._mac is None:
            self._mac = bool(self._js('/Mac/i.test(navigator.platform || navigator.userAgent)'))
        return self._mac

    def type(self, testid: str, text: str, *, enter: bool = False) -> None:
        """Replace what the field `testid` holds with `text`; with `enter`, press Enter after."""
        self._present(testid)
        selector = json.dumps(_testid(testid))
        self._js(f'(() => {{ const e = document.querySelector({selector}); e.focus(); '
                 'e.select && e.select(); })()')
        self._browser.call('Input.insertText', {'text': str(text)})
        if enter:
            # a key down with its text, as a keyboard sends it, is what submits a form
            self._browser.call('Input.dispatchKeyEvent', {
                'type': 'keyDown', 'key': 'Enter', 'code': 'Enter', 'text': '\r',
                'windowsVirtualKeyCode': 13})
            self._browser.call('Input.dispatchKeyEvent', {
                'type': 'keyUp', 'key': 'Enter', 'code': 'Enter', 'windowsVirtualKeyCode': 13})
        self._settled()

    # ---- what a person does -----------------------------------------------------------

    def workspace(self, name: str) -> None:
        """The workspace `name` (its rail id: signals, random, sine, shock, transient, modal,
        report, ...) brought up."""
        self.click(f'rail-{name}')

    def open(self, project: str | os.PathLike[str] | Any) -> None:
        """The project opened as File > Open does: a `.hforge` path, or a `Project`, which is
        saved to a temporary file first."""
        path = _project_path(project)
        self.click('project-open')
        self.type('project-path', str(path), enter=True)
        self._present('project-tree')
        self._settled()

    def select(self, *names: str) -> None:
        """The objects `names` picked in the project tree, the first alone and the rest added."""
        if not names:
            raise ScreensError('select needs at least one object')
        for index, name in enumerate(names):
            self.click(f'object-{name}', add=index > 0)

    def action(self, op_id: str, values: Mapping[str, Any] | None = None, *,
               run: bool = True) -> None:
        """The action `op_id` (as `project.signature`) chosen in the action table, its form's
        fields set to `values` (by parameter name, as typed), and with `run` run. An action inside
        a group (Detect Shocks under Shocks) has its group opened first, as a person opens it."""
        self._reveal(f'action-{op_id}')
        self.click(f'action-{op_id}')
        # a form that applies each change as its field is left (Averaging) is answered by the
        # service after each one, so each field is left, and the answer waited for, in turn
        live = self._js(f'!!document.querySelector({json.dumps(_testid("form-live"))})')
        for name, value in (values or {}).items():
            field = f'param-{name}'
            # a choice of a few shows as a row of buttons, one a value
            choice = f'{field}-{value}'
            if self._js(f'!!document.querySelector({json.dumps(_testid(choice))})'):
                self.click(choice)
                continue
            self._present(field)
            kind = self._js(f'document.querySelector({json.dumps(_testid(field))}).type')
            if kind == 'checkbox':
                checked = self._js(f'document.querySelector({json.dumps(_testid(field))}).checked')
                if bool(checked) != bool(value):
                    self.click(field)
            elif self._js(f'document.querySelector({json.dumps(_testid(field))}).tagName') \
                    == 'SELECT':
                self._js(f'(() => {{ const e = document.querySelector({json.dumps(_testid(field))}); '
                         f'e.value = {json.dumps(str(value))}; '
                         'e.dispatchEvent(new Event("change", {bubbles: true})); })()')
                self._settled()
            else:
                self.type(field, str(value))
                if live:
                    self._leave()
        if run and self._js(f'!!document.querySelector({json.dumps(_testid("run-op"))})'):
            self.click('run-op')
        elif values:
            self._leave()

    def _leave(self) -> None:
        """Leave the field that has focus, as a click elsewhere would, and let what it applies
        come back from the service."""
        self._js('document.activeElement && document.activeElement.blur()')
        self._settled()
        time.sleep(0.4)
        self._settled()

    def _reveal(self, testid: str) -> None:
        """Open the action table's groups one at a time until `testid` shows, closing each that
        does not hold it; nothing when it already shows."""
        exists = f'!!document.querySelector({json.dumps(_testid(testid))})'
        # an action's form still open from the last step stands in for the table: back out of it
        if not self._js(exists) and self._js(
                f'!!document.querySelector({json.dumps(_testid("form-back"))})'):
            self.click('form-back')
        try:
            self._until(f'{testid!r} on the page', exists, 2.0)
            return
        except ScreensError:
            pass
        for twist in self.testids('action-twist-'):
            if self._js(f'document.querySelector({json.dumps(_testid(twist))})'
                        '.getAttribute("aria-expanded") === "true"'):
                continue
            self.click(twist)
            if self._js(exists):
                return
            self.click(twist)
        raise ScreensError(f'{testid!r} is in none of the action table\'s groups for what is '
                           'picked; pick the object it applies to first')

    def scroll(self, testid: str, where: str = 'start') -> None:
        """Scroll the pane holding the control `testid` until it shows, at the pane's top
        (`start`), middle (`center`) or bottom (`end`): the lower half of a long reading."""
        if where not in ('start', 'center', 'end', 'nearest'):
            raise ScreensError(f'where is start, center, end or nearest, not {where!r}')
        self._present(testid)
        self._js(f'document.querySelector({json.dumps(_testid(testid))})'
                 f'.scrollIntoView({{block: {json.dumps(where)}}})')
        self._settled()

    def wheel(self, testid: str, at: tuple[float, float] = (0.5, 0.5), notches: float = 1.0) -> None:
        """Turn the mouse wheel over the control `testid`, at `at`, fractions of its width and
        height from its top left corner, by `notches` (one notch is 100 pixels of wheel, a positive
        turn zooming a plot in). Over a plot's area (`spectrum-area`) the wheel zooms both axes
        about the pointer; just below the area, `at` = (fx, 1.05), it zooms x alone."""
        self._present(testid)
        box = self._js(f'(() => {{ const r = document.querySelector({json.dumps(_testid(testid))})'
                       '.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()')
        x, y, w, h = box
        if w == 0 or h == 0:
            raise ScreensError(f'{testid!r} is on the page but not shown, so the wheel cannot reach it')
        self._browser.call('Input.dispatchMouseEvent', {
            'type': 'mouseWheel', 'x': x + at[0] * w, 'y': y + at[1] * h,
            'deltaX': 0, 'deltaY': -100.0 * float(notches)})
        self._settled()

    def zoom(self, testid: str = 'spectrum-area', *, x: tuple[float, float] | None = None,
             y: tuple[float, float] | None = None) -> None:
        """Zoom the plot whose area is `testid` to show `x` and `y`, (low, high) in the plot's own
        units, as a person does: the wheel beside an axis to set its span, then a drag along it to
        place it. Either may be left out. The plot's area says what range it shows, so the zoom is
        made, read back and made again until it is within a part in a thousand of the axis."""
        for axis, want in (('x', x), ('y', y)):
            if want is None:
                continue
            for _ in range(4):
                (low, high), log = self._shown(testid, axis)
                at = (lambda v: math.log10(v)) if log else (lambda v: v)
                if log and min(want) <= 0:
                    raise ScreensError(f'{axis} is on a log scale here, so it shows {want} only '
                                       'from above zero')
                lo, hi, to_lo, to_hi = at(low), at(high), at(min(want)), at(max(want))
                if max(abs(to_lo - lo), abs(to_hi - hi)) <= 1e-3 * (hi - lo):
                    break
                # one notch takes a span to 1.02 ** -15 of itself (`wheelScale`)
                notches = -math.log((to_hi - to_lo) / (hi - lo)) / (15 * math.log(1.02))
                beside = (0.5, 1.06) if axis == 'x' else (-0.04, 0.5)
                while abs(notches) > 1e-6:
                    step = max(-4.0, min(4.0, notches))
                    self.wheel(testid, beside, step)
                    notches -= step
                # a drag along the axis carries the range with it, the pointer holding its value;
                # a long way is several drags, each kept beside the area
                for _ in range(12):
                    (low, high), _ = self._shown(testid, axis)
                    lo, hi = at(low), at(high)
                    shift = ((to_lo + to_hi) - (lo + hi)) / 2 / (hi - lo)
                    if abs(shift) <= 1e-4:
                        break
                    step = max(-0.8, min(0.8, shift)) / 2
                    if axis == 'x':
                        self._drag(testid, (0.5 + step, 1.06), (0.5 - step, 1.06))
                    else:
                        self._drag(testid, (-0.04, 0.5 - step), (-0.04, 0.5 + step))

    def _shown(self, testid: str, axis: str) -> tuple[tuple[float, float], bool]:
        self._present(testid)
        said = self._js(f'document.querySelector({json.dumps(_testid(testid))})'
                        f'.dataset.{axis} || ""')
        if not said:
            raise ScreensError(f'{testid!r} does not say what range its {axis} shows')
        low, high, log = said.split()
        return (float(low), float(high)), log == 'true'

    def _drag(self, testid: str, start: tuple[float, float], end: tuple[float, float]) -> None:
        """Press at `start` on the control `testid`, move to `end` in steps, and let go; both
        are fractions of its width and height from its top left corner."""
        left, top, width, height = self._js(
            f'(() => {{ const r = document.querySelector({json.dumps(_testid(testid))})'
            '.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()')
        points = [(left + (start[0] + (end[0] - start[0]) * k / 8) * width,
                   top + (start[1] + (end[1] - start[1]) * k / 8) * height) for k in range(9)]
        self._browser.call('Input.dispatchMouseEvent', {
            'type': 'mousePressed', 'x': points[0][0], 'y': points[0][1], 'button': 'left',
            'buttons': 1, 'clickCount': 1})
        for px, py in points[1:]:
            self._browser.call('Input.dispatchMouseEvent', {
                'type': 'mouseMoved', 'x': px, 'y': py, 'button': 'left', 'buttons': 1})
        self._browser.call('Input.dispatchMouseEvent', {
            'type': 'mouseReleased', 'x': points[-1][0], 'y': points[-1][1], 'button': 'left',
            'buttons': 0, 'clickCount': 1})
        self._settled()

    def wait(self, seconds: float) -> None:
        """A pause, for a view that animates into place."""
        time.sleep(max(0.0, float(seconds)))

    def box(self, testid: str) -> tuple[float, float, float, float]:
        """Where the control `testid` is in a picture `shot` takes: (left, top, right, bottom) in
        the picture's own pixels, the window's CSS pixels times `scale`, for a script that draws
        its own markers or crops a picture to part of the window."""
        self._present(testid)
        x, y, w, h = self._js(
            f'(() => {{ const r = document.querySelector({json.dumps(_testid(testid))})'
            '.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()')
        s = self.scale
        return (x * s, y * s, (x + w) * s, (y + h) * s)

    def testids(self, prefix: str = '') -> list[str]:
        """The `data-testid`s on the page now that start with `prefix`, in page order: what a
        script can click, mark or box at this step."""
        return list(self._js(
            f'[...document.querySelectorAll("[data-testid]")].map((e) => e.dataset.testid)'
            f'.filter((t) => t.startsWith({json.dumps(prefix)}))'))

    def shot(self, path: str | os.PathLike[str], *, marks: Iterable[str] = (),
             element: str | None = None) -> Path:
        """The window pictured to the PNG at `path`, with an outline round each control in
        `marks` (by `data-testid`), as a guide marks what to click; with `element`, only that
        element (by `data-testid`) is pictured. Its path."""
        marks = list(marks)
        for testid in marks:
            self._present(testid)
        self._settled()
        selectors = json.dumps([_testid(t) for t in marks])
        self._js(f'(() => {{ for (const s of {selectors}) {{ const e = document.querySelector(s); '
                 f'e.dataset.screensMark = e.getAttribute("style") ?? ""; '
                 f'e.setAttribute("style", e.dataset.screensMark + {json.dumps(MARK_STYLE)}); }} }})()')
        try:
            params: dict[str, Any] = {'format': 'png', 'captureBeyondViewport': False}
            if element is not None:
                self._present(element)
                x, y, w, h = self._js(
                    f'(() => {{ const r = document.querySelector({json.dumps(_testid(element))})'
                    '.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()')
                params['clip'] = {'x': x, 'y': y, 'width': w, 'height': h, 'scale': 1}
            data = self._browser.call('Page.captureScreenshot', params)['data']
        finally:
            self._js('(() => { for (const e of document.querySelectorAll("[data-screens-mark]")) '
                     '{ const s = e.dataset.screensMark; s ? e.setAttribute("style", s) : '
                     'e.removeAttribute("style"); delete e.dataset.screensMark; } })()')
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(base64.b64decode(data))
        return out


def _project_path(project: Any) -> Path:
    if isinstance(project, (str, os.PathLike)):
        path = Path(project).expanduser().resolve()
        if not path.is_file():
            raise ScreensError(f'there is no project at {path}')
        return path
    save = getattr(project, 'save', None)
    if save is None:
        raise ScreensError(f'open takes a .hforge path or a Project, not {type(project).__name__}')
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix='hertzforge-screens-'))
    path = folder / f'{getattr(project, "name", None) or "project"}.hforge'
    save(path)
    return path


def _start_service(python: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [python, '-m', 'hertzforge.service', '--port', '0', '--log-level', 'WARNING'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def _drain(stream: Any) -> None:
    import threading

    def read() -> None:
        for _ in stream:
            pass

    threading.Thread(target=read, daemon=True).start()


#: the step kinds of a steps file, each the `Screens` method of that name
STEPS = ('workspace', 'open', 'select', 'action', 'click', 'type', 'scroll', 'wheel', 'zoom', 'wait', 'shot')


def run_steps(steps: Sequence[Mapping[str, Any]], out: str | os.PathLike[str], *,
              base: str | os.PathLike[str] | None = None, width: int = 1440, height: int = 900,
              scale: float = 2.0, theme: str = 'light') -> list[Path]:
    """The pictures a list of steps makes, each written into the folder `out`; their paths.

    Each step is one of `STEPS` with its arguments, as
    `{"open": "plate.hforge"}`, `{"select": ["History", "Spec"]}`,
    `{"action": "project.signature", "values": {"band": "1/3"}}`,
    `{"shot": "signature", "marks": ["action-project.signature"]}`. A project path is read
    against `base` (the steps file's folder from the command line); a shot's name is a file in
    `out`, `.png` added."""
    steps = list(steps)
    for number, step in enumerate(steps, 1):
        kinds = [k for k in step if k in STEPS]
        if len(kinds) != 1:
            raise ScreensError(f'step {number} names one of {", ".join(STEPS)}, not '
                               f'{", ".join(step) or "nothing"}')
    folder = Path(out)
    root = Path(base) if base is not None else Path.cwd()
    written: list[Path] = []
    with Screens(width=width, height=height, scale=scale, theme=theme) as screens:
        for number, step in enumerate(steps, 1):
            (kind,) = [k for k in step if k in STEPS]
            argument = step[kind]
            try:
                if kind == 'open':
                    screens.open(root / argument)
                elif kind == 'select':
                    screens.select(*([argument] if isinstance(argument, str) else argument))
                elif kind == 'action':
                    screens.action(argument, step.get('values'), run=step.get('run', True))
                elif kind == 'click':
                    screens.click(argument, add=bool(step.get('add', False)))
                elif kind == 'type':
                    screens.type(argument, step['text'], enter=bool(step.get('enter', False)))
                elif kind == 'scroll':
                    screens.scroll(argument, step.get('where', 'start'))
                elif kind == 'zoom':
                    screens.zoom(argument, x=step.get('x'), y=step.get('y'))
                elif kind == 'wheel':
                    screens.wheel(argument, tuple(step.get('at', (0.5, 0.5))), step.get('notches', 1))
                elif kind == 'shot':
                    name = argument if str(argument).endswith('.png') else f'{argument}.png'
                    written.append(screens.shot(folder / name, marks=step.get('marks', ()),
                                                element=step.get('element')))
                else:
                    getattr(screens, kind)(argument)
            except ScreensError as error:
                raise ScreensError(f'step {number} ({kind} {argument!r}): {error}') from None
    return written
