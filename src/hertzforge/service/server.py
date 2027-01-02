"""The analysis service: sds/1 over WebSocket.

On connect the server sends `hello`. Each request is answered by a
response with its id; requests run concurrently, so a long `project.open`
does not hold up a `catalog.list` sent after it, and responses may come
back in a different order from the requests. Heavy work (opening a
project, running an operation, framing a large result) runs in a worker
thread so the event loop stays responsive.

Each connection has at most one project of its own (`project.*`), which
every operation runs on and which ends with it. Table files (`tables.*`) are
read and written by path beside it, without touching it.

A plain HTTP request, one that does not ask to upgrade to WebSocket, is
answered with the shell's built pages when the package carries them
(`shell_folder`), so `hertzforge` with no command can open the interface in
a browser from a pip install, or from a source checkout whose shell is built.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import functools
import importlib
import itertools
import json
import logging
import pkgutil
import shutil
import subprocess
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from ..core import names_said
from ..drawing.viz.geometry import forget_drawings
from ..io.atomic import ASKED_FIRST, ASKED_WHERE
from ..recipes import service as recipe_service
from . import (
    acting,
    agent_levels,
    agent_paths,
    article_models,
    dialogs,
    display_units,
    drive_files,
    exports,
    fitting,
    frames,
    hand_edits,
    op_progress,
    ops_simulate,
    ops_specify_shock,
    ops_specify_tones,
    project_files,
    project_tests,
    projects,
    recovery,
    redo,
    reports,
    rests_on,
    run_files,
    run_logs,
    signatures,
    station_saves,
    table_files,
    typed_units,
    uploads,
    verbs,
    zoom,
)
from .descriptors import Operation, json_type
from .ops_environment import ALONE, INSIDE
from .protocol import ProtocolError, bad_request, core_refusals, hello, not_found, refused

log = logging.getLogger('hertzforge.service')

#: the level the agent whose request is being answered was admitted at; a request is a task of
#: its own, so two on one connection keep their own
_LEVEL: ContextVar[int | None] = ContextVar('request_level', default=None)
#: whether the request being answered may change the project (`_may_change`)
_CHANGES: ContextVar[bool] = ContextVar('request_changes', default=True)
#: who the request being answered is run for (`acting`), and, for an agent's that writes, what asks
#: again whether it still may: its work can wait for a worker or the project while a person takes
#: the seat back. Every call of the request on a worker thread is made so (`Service.in_worker`)
_ASKED: ContextVar[tuple[Any, _Still | None]] = ContextVar(
    'request_asked', default=(None, None))
#: how long the seat's holder is asked for before a write that waits on the answer is refused
SEAT_ASKED_S = 10.0
#: whether the request being answered confirms that it may leave a signature not standing
_VOIDS: ContextVar[bool] = ContextVar('request_voids', default=False)
#: what the request being answered does, as a person reads it; '' where that has no name
_DOING: ContextVar[str] = ContextVar('request_doing', default='')

#: what a derivation calls each change of a project no operation makes, where it was made in place
EDIT_TITLES = {'project.rename': 'Rename', 'project.retitle': 'Rename Project',
               'project.set_details': 'Project Details',
               'project.remove': 'Remove', 'project.delete_parts': 'Delete Parts',
               'project.activate': 'Activate Geometry', 'project.duplicate': 'Duplicate',
               'project.refresh': 'Refresh', 'project.save_setup': 'Save Setup',
               'project.put_channel_table': 'Put Channel Table', 'project.import': 'Import',
               'project.new_test': 'New Test', 'project.rename_test': 'Rename Test',
               'project.remove_test': 'Remove Test', 'project.apply_setup': 'Apply Setup',
               'project.add_run': 'Add Run',
               'project.define_units': 'Define Units', 'report.generate': 'Generate Report',
               'report.operate': 'Edit Report', 'report.issue': 'Issue Report'}

#: the operation modules served first, in this order; every other `ops_*` module of this package
#: follows, by name, so a module of operations is served by being added
FIRST_MODULES = ('ops_project', 'ops_settings', 'ops_model', 'ops_specify', 'ops_readings')


def _operations() -> tuple[Operation, ...]:
    """Every `ops_*` module's `OPERATIONS`, the `FIRST_MODULES` first, each saying when a
    specification it takes is stale, and outside Specify what a screen masked of the record it
    reads."""
    from .screened_samples import saying_what_was_masked

    found = [m.name for m in pkgutil.iter_modules([str(Path(__file__).parent)])
             if m.name.startswith('ops_')]
    ordered = [n for n in FIRST_MODULES if n in found] + sorted(
        n for n in found if n not in FIRST_MODULES)
    return tuple(exports.keeping_origins(exports.saying_stale(saying_what_was_masked(op))) for name in ordered
                 for op in importlib.import_module(f'{__package__}.{name}').OPERATIONS)


OPERATIONS: tuple[Operation, ...] = _operations()

#: the requests on a connection's own project
PROJECT_METHODS = ('project.claim', 'project.join', 'project.new', 'project.open', 'project.import',
                   'project.upload',
                   'project.save',
                   'project.drag_out',
                   'project.retitle',
                   'project.rename', 'project.remove', 'project.delete_parts', 'project.activate',
                   'project.duplicate', 'project.refresh',
                   'project.units', 'project.define_units', 'project.children', 'project.entity_rows',
                   'project.mesh_size', 'project.journal',
                   # combining, shaping and margins for a random event
                   'project.suggest_breakpoints',
                   # shock events in Specify
                   'project.suggest_shock_events',
                   # specify, several shakers
                   'project.suggest_controls', 'project.suggest_cross_terms',
                   'project.suggest_combination',
                   'project.suggest_events',
                   'project.show', 'project.element_values', 'project.averaging',
                   'project.truncation',
                   'project.actions',
                   'project.setups', 'project.save_setup', 'project.open_setup',
                   'project.channel_table', 'project.put_channel_table',
                   'project.seeds', 'project.seed', 'project.checksums', 'project.plant_file',
                   # ops_specify_tones: a value suggested for a field, and why
                   'project.suggest_tone_band', 'project.suggest_tone_classes',
                   'project.suggest_tone_follow', 'project.suggest_taper')
# the Screen and Reduce stages (`ops_specify_screen`)
PROJECT_METHODS += ('project.rests_on', 'project.frame_length', 'project.high_pass_corner')
# what a text file's form suggests (`ops_files`)
PROJECT_METHODS += ('project.time_column',)
# where a derivation stands, as data (`specify_status`)
PROJECT_METHODS += ('project.derivation_status',)
# work not saved when a service or a page ended (`recovery`)
PROJECT_METHODS += ('project.recovery', 'project.recover')
# who is at the station
PROJECT_METHODS += ('project.station',)
# what the project is of, and what a list of recent files is (`project_files`)
PROJECT_METHODS += ('project.set_details', 'project.describe')
# the project's tests and their runs (`project_tests`)
PROJECT_METHODS += ('project.new_test', 'project.rename_test', 'project.test_holds',
                    'project.remove_test', 'project.apply_setup', 'project.add_run')

#: the requests, beside operations, that change what a project holds
CHANGES = frozenset({*EDIT_TITLES, 'project.import', 'project.define_units', 'report.generate',
                     'report.operate', 'report.issue'})

#: the requests that put another project in the place of the one open
REPLACES = frozenset({'project.new', 'project.open', 'project.recover'})

#: the requests that change no geometry, so the drawings the views kept stay good across
#: them; any other request forgets them as it starts and as it ends
#: (`viz.geometry.drawing_once`)
KEEPS_DRAWINGS = frozenset({'catalog.list', 'units.system', 'op.cancel', 'project.show',
                            'project.element_values', 'project.actions', 'project.children'})

#: the requests that change nothing the project holds, so what was read of it stands
#: (`projects.reading`). One not named here is taken to change it
CHANGES_NOTHING = KEEPS_DRAWINGS | {
    'project.seeds', 'project.seed', 'project.checksums', 'project.derivation_status',
    'project.rests_on', 'project.setups', 'project.open_setup', 'project.channel_table',
    'project.station', 'project.describe', 'project.test_holds', 'files.choose'}
#: the operations that only show where the project stands, asked for after every change
SHOWS = frozenset({'project.derivation_stages', 'project.open_findings',
                   'project.plan_specifications', 'project.compare_revisions',
                   'project.sheet_assumptions'})

#: the requests that bring in a project or a file's objects, after which what the action
#: table will ask of them is read ahead (`Service.read_ahead`); an operation that changed
#: the project reads ahead too (`Connection.project_op`)
READS_AHEAD = frozenset({'project.claim', 'project.open', 'project.import', 'project.add_run'})

#: the requests a form's Suggest sends the whole form with; the element size reads no number of it
SUGGESTED_FORMS = frozenset(param.suggest for op in OPERATIONS for param in op.params
                            if param.suggest) - {'project.mesh_size'}

#: the largest frame a client may send; requests are small
MAX_INCOMING = 16 * 2**20

#: What the readers and operations reach, imported before the server
#: listens. Loading a compiled extension holds the interpreter lock until it
#: is done, so a first import inside a worker thread stalls the event loop
#: with it: 5.1 s once, opening the first file. Imported here, the cost is
#: paid at startup, before anyone is waiting on the loop.
#: tests/service/test_server.py fails if a session still imports one of these
#: packages for the first time, and names it.
#:
#: Listed module by module, as the readers and operations reach them, not
#: by walking whole packages, which imports every module whether anything
#: uses it or not.
PRELOAD = (
    'hertzforge',
    'hertzforge.drawing.plot',
    'hertzforge.drawing.viz.geometry',
    'hertzforge.drawing.viz.sensors',
    'hertzforge.drawing.viz.waterfall',
    'hertzforge.deform',
    # what showing a selection reaches, imported inside the core at first use
    'hertzforge.service.show',
    # a geometry's bare and measured nodes drawn as points
    'hertzforge.service.scans',
    # the table a selection answers with
    'hertzforge.service.action_table',
    'hertzforge.core.merge',
    # a shape set's partial nodes, read ahead after an open (`projects.read_ahead`)
    'hertzforge.core.correlate',
    'hertzforge.core.classical_pulse',
    'hertzforge.core.filters',
    'hertzforge.core.rigid',
    'hertzforge.core.sensors',
    'hertzforge.core.shaker',
    'hertzforge.core.shock_synthesis',
    'hertzforge.core.signals',
    'hertzforge.core.tables',
    'hertzforge.core.transform',
    # imported inside hertzforge at first use: reading a random run and
    # forming its octave and coherence products
    'hertzforge.core.detect',
    'hertzforge.core.octave',
    # fitting a modal survey's FRFs, and noting an exponential window's
    # damping on each published mode
    'hertzforge.core.modal_fit',
    'hertzforge.core.modal_test',
    'hertzforge.core.partial_coherence',
    # the residual a modal FRFs' response to a force adds
    'hertzforge.core.modal_frf',
    # solving a model's modes
    'hertzforge.core.sparse_solve',
    # what a setup is seeded from, listed for a project (`projects.seeds`)
    'hertzforge.io.seeds',
    # imported inside the readers and solvers, at first use (pandas by the
    # channel table a random run carries)
    'netCDF4',
    'h5py',
    'pandas',
    'scipy.constants',
    'scipy.integrate',
    'scipy.interpolate',
    'scipy.linalg',
    'scipy.ndimage',
    'scipy.optimize',
    'scipy.signal',
    'scipy.sparse',
    'scipy.sparse.linalg',
    'scipy.spatial',
    'scipy.special',
    'scipy.stats',
)


def preload() -> None:
    """Import everything in `PRELOAD`."""
    for name in PRELOAD:
        importlib.import_module(name)


#: The interpreter's switch interval while serving, in seconds. It hands its
#: lock between threads every 5 ms by default; a worker doing pure-Python
#: work (reading a file, fitting modes) then costs the event loop tens of
#: milliseconds per wait. At 1 ms the loop gets the lock back sooner, for a
#: small cost in the worker's speed. Process-wide, so the entry point sets
#: it, never `start`.
SWITCH_INTERVAL = 0.001



def _typed_on(project: Any, op: Any, values: dict[str, Any]) -> Any:
    """The geometry whose units an operation's lengths are typed in: its `geometry`, or
    else the one the first object it names is drawn on; None when it names none."""
    from hertzforge.core.geometry import Geometry

    names = ([values['geometry']] if 'geometry' in values else
             [values[p.name] for p in op.params if (p.kinds or p.verb) and p.name in values])
    for name in names:
        held = project.get(name) if isinstance(name, str) else None
        if isinstance(held, Geometry):
            return held
        found = project.geometry_for(name) if held is not None else None
        if found is not None:
            return found[1]
    return None


def _preview_copy(project: Any, *names: str) -> Any:
    """A project holding only copies of the objects `names`, for an operation to act on while
    its form is typed: nothing it does reaches the project or its journal. Each is linked to
    copies of the geometries linked to it, and the active geometry is copied for an object
    with none, so a preview draws on, and matches against, the geometry Apply would."""
    from hertzforge import Project
    from hertzforge.core.environment import Environment
    from hertzforge.core.geometry import Geometry

    scratch = Project('preview')
    named = list(dict.fromkeys(names))
    for name in named:
        scratch.add(name, copy.deepcopy(project[name]))
    for name in named:
        # what a derivation's event says of its sources is in the result, so it is in the preview
        life = project.get(getattr(project[name], 'environment', None) or '')
        if isinstance(life, Environment) and project[name].environment not in scratch:
            scratch.add(project[name].environment, copy.deepcopy(life))
    lonely = False
    for name in named:
        if isinstance(project[name], Geometry):
            continue
        homes = [m for m in project.object_group_of(name) or ()
                 if m != name and isinstance(project.get(m), Geometry)]
        lonely = lonely or not homes
        for home in homes:
            if home not in scratch:
                scratch.add(home, copy.deepcopy(project[home]))
            scratch.link(home, name)
    active = project.active_geometry
    if lonely and active is not None and active in project:
        if active not in scratch:
            scratch.add(active, copy.deepcopy(project[active]))
        scratch.active_geometry = active
    return scratch


def _whole_preview_copy(project: Any, *names: str) -> Any:
    """The project as Apply would find it, for a Specify operation to preview on: copies of the
    objects `names` and of the environments of the derivations among them, and every other object
    as it is, with how each was made and what is linked. What an operation reads without being
    named it (the sines a floor goes with, what a limit was made from) is there for the preview
    as it is for the run, so the two take and refuse the same."""
    from hertzforge import Project
    from hertzforge.core.environment import Environment

    copied = {name for name in names if name in project}
    copied |= {life for name in tuple(copied)
               if isinstance(project.get(life := getattr(project[name], 'environment', None) or ''),
                             Environment)}
    return Project('preview', {
        name: copy.deepcopy(obj) if name in copied else obj for name, obj in project.items()},
        active_geometry=project.active_geometry,
        object_groups=copy.deepcopy(project.object_groups),
        provenance=copy.deepcopy(project.provenance), made_from=project.made_from,
        details=project.details, tests=project._tests,
        projections=[{'first': pair[0], 'second': pair[1], **held}
                     for pair, held in project.projections.items()])


#: a reading's labels as a preview says them: nothing has happened yet
AS_PREVIEW = {'Added': 'Would add', 'Changed': 'Would change', 'Made': 'Would make'}


def _named_in(op: Operation, values: Mapping[str, Any], *held: Mapping[str, Any]) -> Iterator[str]:
    """What an operation was given by a name, and the names in each project it had."""
    yield from names_said.of_request(op.params, values)
    for each in held:
        yield from names_said.of_project(each)


def _said_as_preview(views: list[dict[str, Any]], units: Any) -> list[dict[str, Any]]:
    """A preview's views in the display units, saying what would be added."""
    for view in views:
        for row in view.get('rows', ()) if view.get('view') == 'reading' else ():
            if row.get('label') in AS_PREVIEW:
                row['label'] = AS_PREVIEW[row['label']]
        if view.get('view') == 'table':
            # a copy's table: its rows are not the project's, so nothing is typed into it
            view.pop('edit', None)
            view.pop('select', None)
    display_units.convert(views, units)
    return views


#: how long the project of a connection that broke off is kept for the browser that had it to
#: take back (`project.claim`), as it does when it connects again a moment later. A project can
#: hold gigabytes, so it is let go after this.
KEPT_S = 600.0
#: the same for a page that went away (close code 1001): a reload comes back within seconds and
#: a closed tab never does, and the two say the same, so this is as long as a reload may take.
#: Its recovery copy is offered to any other page from the first (`recovery.Aside.left`)
RELOAD_S = 60.0

#: the keepalive: the service pings each browser this often and drops one that has not answered
#: within the timeout (`websockets.asyncio.server.serve`'s own defaults, named here so the line
#: that says why a connection closed can name them)
PING_INTERVAL_S = 20.0
PING_TIMEOUT_S = 20.0
#: how long a closing handshake is waited for before the connection is dropped (the library's own
#: default)
CLOSE_TIMEOUT_S = 10.0


@dataclass
class Kept:
    """A broken-off connection's project and what it reads from, until it is claimed."""
    project: projects.OpenProject
    fit: Any
    uploads: uploads.Uploads
    since: float
    aside: recovery.Aside
    person: str = ''
    #: how long it is held, seconds; `KEPT_S` when not given
    held_s: float | None = None
    #: what still writes the last change to the recovery copy
    writing: asyncio.Task | None = None
    #: the lock what still works on the project holds
    lock: _ProjectLock | None = None

    @property
    def over(self) -> bool:
        """Whether it was held as long as it is to be."""
        held = KEPT_S if self.held_s is None else self.held_s
        return time.monotonic() - self.since > held

    def end(self) -> None:
        """Nobody took it back: its recovery copy is left for a later page to find where
        something in it is unsaved."""
        self.uploads.close()
        if self.project.modified:
            self.aside.let_go()
        else:
            self.aside.drop()


class Service:
    """Everything but the transport: the operations and the worker
    threads. One per process."""

    def __init__(self, operations: Sequence[Operation] = OPERATIONS,
                 workers: int = 2, dialogs: bool = False) -> None:
        self.operations: dict[str, Operation] = {op.id: op for op in operations}
        #: the clients connected now, and the event loop's time when the last one left (None
        #: until one has come and gone): `hertzforge` with no command stops once its browser
        #: tab has been closed for a while (`__main__._closed_for`)
        self.connections: int = 0
        self.last_closed: float | None = None
        #: whether `files.choose` shows the system's file dialogs: only for `hertzforge`
        #: with no command, whose browser is on this machine. `hertzforge serve` may run
        #: where its client is not, and a dialog there would wait on a screen nobody sees.
        self.dialogs: bool = dialogs
        self.executor: ThreadPoolExecutor = ThreadPoolExecutor(
            workers, thread_name_prefix='hertzforge-service')
        #: the thread that answers what a selection can take (`project.actions`) and reads
        #: ahead what it will ask (`projects.read_ahead`): its own, so a pick is answered
        #: while both workers are busy with a solve, a drawing or a save
        self.reader: ThreadPoolExecutor = ThreadPoolExecutor(
            1, thread_name_prefix='hertzforge-reader')
        #: the projects of connections that broke off, by the session that claimed them
        self.kept: dict[str, Kept] = {}
        #: the connected pages by the name each gave (`project.claim`), for a second
        #: connection of the same window to work on that page's project (`project.join`)
        self.pages: dict[str, Connection] = {}
        #: how many claims wait for the project of each page, by its name (`waited_for`)
        self.claims: Counter[str] = Counter()
        #: the tasks that write the recovery copies of what was changed (`Connection.set_aside`)
        self.writing: set[asyncio.Task] = set()

    def close(self) -> None:
        """Stop the worker threads without waiting; work not yet started is
        cancelled."""
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.reader.shutdown(wait=False, cancel_futures=True)
        for session in list(self.kept):
            self.kept.pop(session).end()

    async def copies_written(self) -> None:
        """Return once the recovery copy of every change made so far is written: a change that was
        answered is in one before the service stops."""
        while self.writing:
            await asyncio.wait(set(self.writing))

    def keep(self, session: str, kept: Kept) -> None:
        """Hold a project whose connection ended, for its session to claim."""
        self.let_go()
        self.kept[session] = kept
        self._hold(session, kept)

    def _hold(self, session: str, kept: Kept) -> None:
        """Offer the copy of a project held to any page, and let the project go after its time;
        neither while a claim waits for it."""
        if self.claims[session]:
            recovery.Aside.left.discard(kept.aside.id)
            return
        kept.since = time.monotonic()
        recovery.Aside.left.add(kept.aside.id)
        with contextlib.suppress(RuntimeError):
            held = KEPT_S if kept.held_s is None else kept.held_s
            asyncio.get_running_loop().call_later(held + 1.0, self.let_go)

    @contextlib.contextmanager
    def waited_for(self, session: str) -> Iterator[None]:
        """A claim waits for the project of `session`, which is found under that name all the while
        and is not let go. One nobody took by the end is held from then for its whole time."""
        self.let_go()
        self.claims[session] += 1
        if session in self.kept:
            self._hold(session, self.kept[session])
        try:
            yield
        finally:
            self.claims[session] -= 1
            if not self.claims[session]:
                del self.claims[session]
            if session in self.kept:
                self._hold(session, self.kept[session])

    async def kept_written(self) -> None:
        """Return once the copies of the projects held for a page are written to their last change,
        so a page opened as another closes is offered its work."""
        writing = {kept.writing for kept in self.kept.values()
                   if kept.writing is not None and not kept.writing.done()}
        if writing:
            await asyncio.wait(writing)

    def taken(self, ident: Any) -> None:
        """Another page takes or discards the recovery copy `ident` of a project held here: it is
        held for its own page no longer."""
        for session in [s for s, kept in self.kept.items() if kept.aside.id == ident]:
            self.kept.pop(session).end()

    def let_go(self) -> None:
        """Let go of every project held longer than it is to be."""
        for session in [s for s, kept in self.kept.items() if kept.over and not self.claims[s]]:
            self.kept.pop(session).end()

    async def in_worker(self, call: Callable[..., Any], *args: Any) -> Any:
        """`call(*args)` run on a worker thread for whoever asked the request being answered
        (`_ASKED`), awaited without blocking the event loop."""
        who, still = _ASKED.get()
        work = self.executor.submit(_run_for, who, still, call, *args)
        lock = _HOLDS.get()
        if lock is not None:
            lock.work.add(work)
            work.add_done_callback(lock.work.discard)
        return await asyncio.wrap_future(work)

    async def in_reader(self, call: Callable[..., Any], *args: Any) -> Any:
        """`call(*args)` run on the reader thread (`reader`), awaited without
        blocking the event loop."""
        return await asyncio.get_running_loop().run_in_executor(
            self.reader, call, *args)

    def read_ahead(self, state: Any) -> None:
        """Read ahead, on the reader thread, what the action table will ask of
        `state`'s objects (`projects.read_ahead`), so the first pick finds it."""
        self.reader.submit(projects.read_ahead, state)

    # ---- methods --------------------------------------------------------------

    def catalog_list(self, system: str | None = None) -> dict[str, Any]:
        """The `catalog.list` result: every operation's descriptor, in the units of the
        display `system`."""
        return {'operations': [op.to_json(system) for op in self.operations.values()]}

    def operation(self, params: Any) -> Operation:
        """The operation an `op.run` names."""
        _only(params, ('op', 'params', 'preview', 'span', 'derivation', 'preselected',
                       'ask_replace'), 'op.run')
        if not isinstance(params.get('ask_replace', False), bool):
            raise bad_request('op.run "ask_replace" is true or false')
        _preselected(params)
        _of_the_open_one(params)
        op = self.operations.get(params.get('op'))
        if op is None:
            raise not_found(f'No operation named {params.get("op")!r}; '
                            'catalog.list names the ones that exist.')
        return op


def _preselected(params: Mapping[str, Any]) -> frozenset[str]:
    """The params of the request its form filled in and nobody touched."""
    names, sent = params.get('preselected', []), params.get('params', {})
    if not isinstance(names, list) or not all(isinstance(each, str) for each in names):
        raise bad_request('op.run "preselected" is a list of names of the params sent')
    if isinstance(sent, Mapping) and (absent := sorted(set(names) - set(sent))):
        raise bad_request('op.run "preselected" names params that were not sent: '
                          + ', '.join(absent))
    return frozenset(names)


def _may_change(method: Any, params: Any) -> bool:
    """Whether a request may change what the project holds. A preview changes copies."""
    if method == 'op.run' and isinstance(params, Mapping):
        return params.get('preview') is not True and params.get('op') not in SHOWS
    return method not in CHANGES_NOTHING


def _of_the_open_one(params: Mapping[str, Any]) -> None:
    """Refuse an operation whose form was filled in for one derivation and sent while another
    is open: its objects are the other one's, whatever it now names."""
    held = params.get('derivation')
    if held is None:
        return
    if not isinstance(held, Mapping) or set(held) - {'built_for', 'open'} \
            or not all(isinstance(each, str) for each in held.values()):
        raise bad_request('op.run "derivation" names the derivation the form was "built_for" and '
                          'the one that is "open"')
    given = params.get('params')
    named = given.get('derivation') if isinstance(given, Mapping) else None
    names = [*held.values(), *([named] if named else [])]
    if len(set(names)) > 1:
        raise refused(f'This form was filled in for {held.get("built_for") or names[-1]} and '
                      f'{held.get("open") or named} is open. Nothing was done; open the form again')


def _only(params: Any, allowed: Sequence[str], method: str) -> None:
    if not isinstance(params, Mapping):
        raise bad_request(f'{method} "params" must be an object, not '
                          f'{json_type(params)}')
    extra = sorted(set(params) - set(allowed))
    if extra:
        raise bad_request(f'{method} takes {", ".join(map(repr, allowed)) or "no params"}; '
                          f'it has no {", ".join(map(repr, extra))}')


def _confirmed(method: Any, params: Any) -> tuple[Any, bool]:
    """The params of a request without `signatures.CONFIRM`, and whether it is there and true. Any
    request that changes a project takes it."""
    if not isinstance(params, Mapping) or signatures.CONFIRM not in params \
            or not str(method).startswith(('op.run', 'project.', 'fit.')):
        return params, False
    said = params[signatures.CONFIRM]
    if not isinstance(said, bool):
        raise bad_request(f'"{signatures.CONFIRM}" must be true or false, not {json_type(said)}')
    return {key: value for key, value in params.items() if key != signatures.CONFIRM}, said


#: the shortest gap between two `project.progress` events of one file
PROGRESS_INTERVAL_S = 0.1

#: the longest an operation goes without an `op.progress` event: its last one is sent again,
#: so the shell knows it is still running through a stage that cannot count itself
HEARTBEAT_S = 10.0

#: how often the connection names every request it is still working on (`request.working`):
#: a client times a request out only after a stretch with no word of it, so a slow answer is
#: waited for and a service that has stopped is found within a few of these
WORKING_S = 2.0


class _ProjectLock(asyncio.Lock):
    """The lock on a project. What was read of the project is let go of (`forget`) as the lock is
    given up by a request that may have changed it, before the next one has it."""

    def __init__(self, forget: Callable[[], None]) -> None:
        super().__init__()
        self._forget = forget
        #: what runs for its holders on the worker threads. A request ended with its connection
        #: gives the lock up at once, and the thread it started goes on to its end
        self.work: set[Future] = set()
        #: what the last of its holders does, in words, or '' (`_DOING`)
        self.doing: str = ''
        #: whether the project is another connection's now, under that one's lock
        self.retired: bool = False

    async def finished(self) -> None:
        """Return once nothing its holders started is still running."""
        while self.work:
            await asyncio.wait([asyncio.shield(asyncio.wrap_future(each)) for each in self.work])

    def release(self) -> None:
        if _CHANGES.get():
            self._forget()
        super().release()


#: the project lock the request being answered holds, or None
_HOLDS: ContextVar[_ProjectLock | None] = ContextVar('project_lock_held', default=None)


class _Still:
    """Asks, from a worker thread, whether `agent` may still make a request that it was admitted to,
    by the same rule (`agent_levels.admit`), and refuses it where it may not. Made on the loop."""

    def __init__(self, agent: Any, method: str, params: Any) -> None:
        self.agent, self.method, self.params = agent, method, params
        self.loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        #: whether the request's work has begun: a call after the first one, which may only put
        #: its answer together, is asked nothing but where it writes a file
        self.begun: bool = False

    def __call__(self) -> None:
        self.begun = True
        waiting = asyncio.run_coroutine_threadsafe(
            self.agent.standing(self.method, self.params), self.loop)
        try:
            level, holds = waiting.result(SEAT_ASKED_S)
        except TimeoutError:
            waiting.cancel()
            level, holds = self.agent.level, None
        try:
            agent_levels.admit(level, self.agent.name, self.method, self.params, holds)
        except ProtocolError as error:
            raise refused(f'{error.message}. The seat changed while the request waited, so nothing '
                          'was written', error.reason, error.detail) from None


def _run_for(who: Any, still: _Still | None, call: Callable[..., Any],
             *args: Any) -> Any:
    """`call(*args)` as `who` asked for it, on the thread this runs on. `still`, where given, is
    asked when the request's work begins and before each file it writes takes its place, and stops
    it by raising; so is the path of each such file (`agent_paths.check_written`)."""
    if still is None:
        return acting.running_as(who, call, *args)
    if not still.begun:
        still()
    token, where = ASKED_FIRST.set(still), ASKED_WHERE.set(agent_paths.check_written)
    try:
        return acting.running_as(who, call, *args)
    finally:
        ASKED_WHERE.reset(where)
        ASKED_FIRST.reset(token)


def _refuse_stale_issue(project: Any, op: Operation, given: Any) -> None:
    """Say why a specification that rests on a step done again is not issued to a module: that it
    is not among the issued ones, which is all its list knows, would not say what to do."""
    from ..core.derivation import refuse_stale

    for param in op.params if isinstance(given, Mapping) else ():
        name = given.get(param.name)
        if (param.verb or '').startswith('issued_') and isinstance(name, str) and name in project:
            with core_refusals():
                refuse_stale(project, name)


class Connection:
    """One client: its project, its requests in flight, and the lock that
    keeps its frames whole."""

    def __init__(self, service: Service, socket: ServerConnection, agent: Any = None) -> None:
        self.service: Service = service
        self.socket: ServerConnection = socket
        #: the installed agent client on the agent listener (`agent_listener.AgentClient`), its
        #: requests checked against its level (`agent_levels`); None for a person's connection
        self.agent: Any = agent
        #: an empty project to start, as the old app's window opened with one:
        #: an import adds to it, an open or `project.new` replaces it
        self._project: projects.OpenProject = projects.new({})
        #: one project request at a time: two imports must not add to one
        #: project at once, and a save must not write one half-imported
        self._project_lock: _ProjectLock = _ProjectLock(
            lambda: projects.forget_read(self._project))
        #: the page whose project this connection works on in place of one of its own
        #: (`project.join`): the Simulate workspace's frame, on the window's project
        self.follows: Connection | None = None
        #: the mode fit under way on the project (`fit.*`), or None
        self.fit: fitting.Fit | None = None
        #: the unit system views are drawn in (`units.system`); Visual
        #: Dynamics' own to start (in-slinch-lbf-s, accelerations in g)
        self.units: str = display_units.START
        #: the run log this connection keeps (`runlog.*`), its requests one
        #: at a time so entries are written in the order they were sent
        self.run_log: run_logs.Keeper = run_logs.Keeper()
        self.run_log_lock: asyncio.Lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        #: the ids of the requests received and not yet answered, named every WORKING_S
        self.working: set[int] = set()
        #: the operation running on the project, which `op.cancel` stops, and whether it was asked to
        self.running_op: str | None = None
        self.cancel_asked: bool = False
        #: the last `op.progress` event sent: its operation, when (monotonic) and its data
        self.progress_sent: tuple[str, float, dict[str, Any]] | None = None
        self.sending: asyncio.Lock = asyncio.Lock()
        self._seq = itertools.count(1)
        #: the files a browser sent by their contents (`project.upload`), until it goes
        self.uploads: uploads.Uploads = uploads.Uploads()
        #: the session the browser named (`project.claim`): the project is kept under it when
        #: the connection breaks off, for the same page to take back
        self.session: str | None = None
        #: the recovery copy of the project (`recovery`), and the task that writes it
        self._aside: recovery.Aside = recovery.Aside()
        self._writing: asyncio.Task | None = None
        self._changed: bool = False
        #: who is at the station, as the person said (`project.station`); '' for not named
        self.person: str = ''
        #: whether the project was kept when the connection ended (`serve`)
        self.kept: bool = False
        #: whether the page's next connection took the project over (`hand_over`), and whether this
        #: one has ended
        self.handed_over: bool = False
        self.ended: bool = False
        #: the claims received and not yet answered, the one that waits for its project, whether it
        #: waits on work in progress, and whether the page chose to go on without it
        self.claiming: int = 0
        self.bringing: asyncio.Task | None = None
        self.held_up: bool = False
        self.without: bool = False
        station_saves.OPEN.add(self)

    async def send(self, frame: str | bytes) -> None:
        """Send one frame, under the lock, so concurrent responses never
        interleave on the socket."""
        async with self.sending:
            await self.socket.send(frame)

    async def event(self, topic: str, data: dict[str, Any]) -> None:
        """Send one event on `topic`, numbered in this connection's order."""
        try:
            await self.send(frames.encode_text(
                {'type': 'event', 'topic': topic, 'seq': next(self._seq),
                 'data': data}))
        except ConnectionClosed:
            pass

    def progress(self, path: str) -> Callable[[int, int], None]:
        """A (done, total) callable for a reader on a worker thread that
        sends `project.progress` events, at most one per
        PROGRESS_INTERVAL_S and always the last."""
        loop = asyncio.get_running_loop()
        last = [-PROGRESS_INTERVAL_S]

        def report(done: int, total: int) -> None:
            now = time.monotonic()
            if now - last[0] < PROGRESS_INTERVAL_S and done < total:
                return
            last[0] = now
            data = {'done': int(done), 'total': int(total), 'path': path}
            asyncio.run_coroutine_threadsafe(
                self.event('project.progress', data), loop)
        return report

    def op_progress(self, op_id: str) -> Callable[[int, int], None]:
        """A (done, total) callable for an operation on a worker thread: it sends
        `op.progress` events, at most one per PROGRESS_INTERVAL_S but always when the stage or
        its total changes and at the end, and raises `Cancelled` once `op.cancel` is asked."""
        from hertzforge.core.progress import Cancelled

        loop = asyncio.get_running_loop()
        last = [-PROGRESS_INTERVAL_S, None, '']

        def report(done: int, total: int) -> None:
            if self.cancel_asked:
                raise Cancelled(f'{op_id} was cancelled')
            now = time.monotonic()
            step = op_progress.named()
            if (now - last[0] < PROGRESS_INTERVAL_S and total == last[1] and step == last[2]
                    and (total < 0 or done < total)):
                return
            last[0], last[1], last[2] = now, total, step
            data = {'op': op_id, 'done': int(done), 'total': int(total),
                    **({'step': step} if step else {})}
            self.progress_sent = (op_id, now, data)
            asyncio.run_coroutine_threadsafe(self.event('op.progress', data), loop)
        return report

    async def heartbeat(self, op_id: str) -> None:
        """Until cancelled, send `op_id`'s last `op.progress` event again whenever HEARTBEAT_S
        pass without one, or a stage that cannot count itself (`total` -1) when it has sent
        none: the shell waits on an operation for as long as these come."""
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            sent = self.progress_sent
            if sent is not None and sent[0] == op_id:
                if time.monotonic() - sent[1] < HEARTBEAT_S:
                    continue
                data = sent[2]
            else:
                data = {'op': op_id, 'done': 0, 'total': -1}
            self.progress_sent = (op_id, time.monotonic(), data)
            await self.event('op.progress', data)

    def cancel_op(self, params: Any) -> dict[str, Any]:
        """`op.cancel`: stop the operation running on the project at its next report of
        progress. Answers which operation that is, or null when none is running."""
        _only(params, (), 'op.cancel')
        if self.running_op is not None:
            self.cancel_asked = True
        return {'op': self.running_op}

    def _received(self, params: Any, method: str) -> tuple[dict[str, Any], bool]:
        """`params` with the file an `upload` names in place of `path`, and whether it was
        one: a file a browser sent by its contents (`uploads`)."""
        if 'upload' not in params:
            return params, False
        if 'path' in params:
            raise bad_request(f'{method} takes a file by its "path" or by its "upload", not both')
        upload = self.uploads.taken(params['upload'])
        rest = {key: value for key, value in params.items() if key != 'upload'}
        return {**rest, 'path': upload.path}, True

    async def project_request(self, method: str,
                              params: Any) -> dict[str, Any]:
        """Answer one `project.*` request on this connection's project, after
        any still running; what a selection can take is answered at once
        (`actions`)."""
        if method == 'project.actions':
            return await self.actions(params)
        if method == 'project.describe':
            # of files, not of this project, and a drive that does not answer holds up nothing else
            _only(params, ('paths',), method)
            return await asyncio.to_thread(project_files.describe, params)
        # sent with no word yet of what the page has: it was asked nothing about losing it
        early = bool(self.claiming) and method in REPLACES
        if early and self.held_up:
            raise self._being_brought_back()
        if method == 'project.claim' and isinstance(params, Mapping) and params.get('without') \
                and self.bringing is not None:
            self.without = True
            self.bringing.cancel()
        async with self.holding():
            if early and self.project.modified:
                raise self._being_brought_back()
            answer = await self._project_request(method, params)
            if method in SUGGESTED_FORMS or method == 'project.derivation_status':
                with names_said.kept(self._names):
                    answer = display_units.reasons_in(answer, self.units)
        if method in CHANGES:
            self.set_aside()
        if method in READS_AHEAD:
            self.service.read_ahead(self.project)
        return answer

    @staticmethod
    def _being_brought_back() -> ProtocolError:
        return refused('The project of this page is still being brought back, with work in it that '
                       'may not be saved. Nothing was done; ask again once it is open',
                       'bringing_back')

    def _plant_values(self, params: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
        """The project and the values `project.plant_file` builds its plant from: the
        params of `project.simulation_plant`, or of `project.simulation_plant_frf` when
        the source is FRFs, resolved and taken from the display system as `op.run` takes
        them, so the file is the plant that operation previewed."""
        if self.project is None:
            raise refused('project.plant_file works on a project, and none is open')
        project = self.project.project
        values = params.get('params', {})
        source = values.get('source') if isinstance(values, Mapping) else None
        held = project.get(source) if isinstance(source, str) else None
        # a plant from FRFs has its own settings; any other source is the shape set
        # operation's to refuse
        op = self.service.operations[
            'project.simulation_plant_frf' if held is not None
            and projects.kind_of(held) == 'frf' else 'project.simulation_plant']
        typed = typed_units.Typed(op, params.get('params', {}), project, self.units)
        values = op.resolve(
            typed.given,
            objects={name: projects.kind_of(obj) for name, obj in project.items()},
            verbs={})
        return project, typed.into_si(values, _typed_on(project, op, values))

    async def actions(self, params: Any) -> dict[str, Any]:
        """`project.actions`, answered beside whatever holds the project's lock.

        A pick asks it, and the table beside the tree waits on it, so it does
        not queue behind a drawing, a solve or a save, which on a large model
        take minutes: it runs on the reader thread and reads only what the
        objects say of themselves. A table read while an operation changes the
        project is the project as it stood then; an operation run from it
        resolves its objects again under the lock. One that fails while the
        lock is held is read again once it is free, since what failed may have
        been the project changing under it."""
        _only(params, ('objects', 'records', 'part'), 'project.actions')

        def table() -> Any:
            # an Edit row's values are filled in the display units
            return self.service.in_reader(display_units.running_in, self.units,
                                          projects.actions, self.project, params)

        busy = self.project_lock.locked()
        try:
            return await table()
        except ProtocolError:
            raise
        except Exception:
            if not busy and not self.project_lock.locked():
                raise
        async with self.holding():
            return await table()

    async def _project_request(self, method: str,
                               params: Any) -> dict[str, Any]:
        call = self.service.in_worker
        if method == 'project.claim':
            _only(params, ('session', 'without'), method)
            session = params.get('session')
            if not isinstance(params.get('without', False), bool):
                raise bad_request('project.claim "without" is true or false')
            if not isinstance(session, str) or not session:
                raise bad_request('project.claim "session" must be a string that names the page')
            return {'project': projects.summary(self.project)
                    if await self._take_back(session) else None}
        if method == 'project.join':
            _only(params, ('session',), method)
            page = self.service.pages.get(params.get('session'))
            if page is None or page is self or page.follows is not None:
                raise refused('project.join names a connected page, and none is connected '
                              'under that name')
            self.follows = page
            return {'project': projects.summary(self.project)}
        if method == 'project.new':
            _only(params, ('title', 'details', 'units', 'path', 'folder'), method)
            new = await call(acting.running_as, self._asker(), project_files.new, params,
                             self.page.units)
            if self.agent is None:              # a person's choice throws away what was not saved
                await call(self.page._aside.drop)
            else:
                self.page._aside.let_go()
            self.project = new
            self.fit = None
            return {'project': projects.summary(self.project)}
        if method == 'project.upload':
            _only(params, ('upload', 'name', 'size', 'offset', 'data'), method)
            return await call(self.uploads.receive, params)
        if method == 'project.open':
            _only(params, ('path', 'upload'), method)
            params, received = self._received(params, method)
            opened = await call(acting.running_as, self._asker(), projects.open_file,
                                params, received)
            projects.opened_again(self.project, opened)
            if self.agent is None:              # as for a new project: a person was asked first
                await call(self.page._aside.drop)
            else:
                self.page._aside.let_go()
            self.project = opened
            self.fit = None
            left = [] if received or not opened.project.file \
                else await call(acting.running_as, self._asker(), recovery.found, opened.project.file)
            return {'project': projects.summary(self.project), **self._file_notes(),
                    **({'recovery': left} if left else {})}
        if method == 'project.recovery':
            _only(params, (), method)
            await self.service.kept_written()
            return {'copies': await call(acting.running_as, self._asker(), recovery.found)}
        if method == 'project.recover':
            _only(params, ('id', 'action'), method)
            if params.get('action') not in ('restore', 'discard'):
                raise bad_request('project.recover "action" is "restore" or "discard"')
            # one it may not have, or that is not there, is refused with nothing let go of
            await call(acting.running_as, self._asker(), recovery.offered, params)
            self.service.taken(params['id'])
            if params['action'] == 'discard':
                await call(acting.running_as, self._asker(), recovery.discard, params)
                return {'project': projects.summary(self.project)}
            restored, aside = await call(acting.running_as, self._asker(), recovery.restore, params)
            self.page._aside.let_go()
            self.project, self.page._aside, self.fit = restored, aside, None
            return {'project': projects.summary(self.project)}
        if method == 'project.station':
            _only(params, ('name',), method)
            if self.agent is not None:
                raise refused('who is at the station is the person\'s there to say',
                              'person_only')
            name = params.get('name', '')
            if not isinstance(name, str) or len(name) > 200 or not name.isprintable():
                raise bad_request('project.station "name" is a name, or empty for not named')
            self.page.person = name.strip()
            return {'name': self.page.person}
        if method == 'project.import':
            _only(params, ('path', 'upload', 'units', 'reference_node', 'full_scale', 'replaces'),
                  method)
            params, received = self._received(params, method)
            # a question the file raises is answered before it is read: the
            # shell asks it and sends the import again with the answer
            ask = await call(acting.running_as, self._asker(), projects.import_question, params,
                             None if self.project is None else self.project.project)
            if ask is not None:
                if self.project is None:
                    self.project = await call(projects.new, {})
                return {'added': [], 'ask': ask, 'project': projects.summary(self.project)}
            path = params.get('path')
            report = self.progress(path) if isinstance(path, str) else None
            if self.project is None:
                self.project = await call(projects.new, {})
            read: list[str] = []
            added = (await self._edited(EDIT_TITLES[method], projects.import_file, params,
                                        report, received, read))[1]
            look, routine = projects.first_to_look_at(read)
            notes = [*await call(projects.again_notes, self.project.project, added), *look,
                     *projects.unit_notes(self.project.project, added, read),
                     *projects.origin_notes(self.project.project, added), *routine]
            return {'added': added, 'project': projects.summary(self.project),
                    **({'notes': notes} if notes else {})}
        if method == 'project.rests_on':
            return await call(rests_on.answer, self.project, params)
        edits = {'project.rename': (projects.rename, ('name', 'to', 'index', *projects.SUB_ITEMS)),
                 'project.retitle': (projects.retitle, ('title',)),
                 'project.set_details': (project_files.set_details, ('details', 'units')),
                 'project.remove': (projects.remove, ('names',)),
                 'project.delete_parts': (projects.delete_parts, ('parts',)),
                 'project.activate': (projects.activate, ('geometry',)),
                 'project.duplicate': (projects.duplicate, ('names',)),
                 'project.refresh': (projects.refresh, ('names',))}
        tests = {'project.new_test': (project_tests.new_test, ('module', 'name', 'setup', 'table',
                                                                   'opened', 'home')),
                 'project.rename_test': (project_tests.rename_test, ('test', 'name')),
                 'project.remove_test': (project_tests.remove_test, ('test',)),
                 'project.apply_setup': (project_tests.apply_setup,
                                         ('test', 'setup', 'channels', 'environments', 'over',
                                          'opened', 'home'))}
        if method in tests:
            edit, keys = tests[method]
            _only(params, keys, method)
            out = await self._edited(EDIT_TITLES[method], edit, params)
            return {**out, 'project': projects.summary(self.project)}
        if method == 'project.test_holds':
            _only(params, ('test',), method)
            return await call(project_tests.test_holds, self.project, params)
        if method == 'project.add_run':
            _only(params, ('path', 'test', 'histories', 'opened', 'home'), method)
            path = params.get('path')
            report = self.progress(path) if isinstance(path, str) else None
            if self.project is None:
                self.project = await call(projects.new, {})
            out = await self._edited(EDIT_TITLES[method], project_tests.add_run, params, report)
            return {**out, 'project': projects.summary(self.project)}
        if method == 'project.setups':
            _only(params, ('origin',), method)
            return await call(projects.setups, self.project, params)
        if method == 'project.save_setup':
            _only(params, ('name', 'setup', 'replace'), method)
            name = await self._edited(EDIT_TITLES[method], projects.save_setup, params)
            return {'name': name, 'project': projects.summary(self.project)}
        if method == 'project.channel_table':
            _only(params, ('name',), method)
            return await call(projects.channel_table, self.project, params)
        if method == 'project.put_channel_table':
            _only(params, ('name', 'channels', 'environments', 'replace'), method)
            name = await self._edited(EDIT_TITLES[method], projects.put_channel_table,
                                      params)
            return {'name': name, 'project': projects.summary(self.project)}
        if method == 'project.open_setup':
            _only(params, ('name',), method)
            return {'setup': await call(projects.open_setup, self.project, params)}
        if method == 'project.seeds':
            _only(params, ('module',), method)
            return await call(projects.reading, self.project, projects.seeds,
                              self.project, params)
        if method == 'project.checksums':
            _only(params, ('names',), method)
            return await call(projects.reading, self.project, projects.checksums,
                              self.project, params)
        if method == 'project.seed':
            _only(params, ('name', 'module', 'channel', 'record', 'units', 'tones', 'lines',
                           'table'), method)
            return await call(projects.reading, self.project, display_units.running_in,
                              self.units, projects.seed, self.project,
                              params)
        if method == 'project.plant_file':
            _only(params, ('params',), method)
            project, values = self._plant_values(params)
            exports.refuse_stale(project, exports.named_in(project, values))
            return await call(ops_simulate.plant_file, project, values)
        if method == 'project.journal':
            _only(params, (), method)
            return await call(projects.journal, self.project, params)
        if method == 'project.units':
            _only(params, ('name',), method)
            return await call(projects.units, self.project, params)
        if method == 'project.children':
            _only(params, ('name',), method)
            return await call(projects.children, self.project, params)
        if method == 'project.averaging':
            _only(params, ('name', 'averaging'), method)
            return await call(projects.averaging, self.project, params)
        if method == 'project.truncation':
            _only(params, ('name', 'truncation'), method)
            return await call(projects.truncation, self.project, params)
        if method in SUGGESTED_FORMS and self.project is not None:
            # the numbers of the form as the operation it is of would read them
            params = await call(typed_units.form, method, params, self.project.project,
                                self.units)
        if method == 'project.suggest_controls':
            # specify, several shakers: Suggest on the control points, the whole form along
            return await call(projects.suggest_controls, self.project, params)
        if method == 'project.suggest_cross_terms':
            # and on the cross terms of a reference from levels
            from .ops_specify_mimo import suggest_cross_terms

            return await call(lambda state, given: suggest_cross_terms(
                projects._open(state, method).project, given), self.project, params)
        if method == 'project.suggest_combination':
            # and on how the records of a reference matrix are combined
            from .ops_specify_mimo import suggest_combination

            return await call(lambda state, given: suggest_combination(
                projects._open(state, method).project, given), self.project, params)
        if method == 'project.suggest_events':
            # the events a reference may combine, each with its own current matrices
            from .ops_specify_mimo import suggest_events

            return await call(lambda state, given: suggest_events(
                projects._open(state, method).project, given), self.project, params)
        if method == 'project.mesh_size':
            # the whole form comes along; only these are read
            found = await call(projects.mesh_size, self.project, params)
            scale = display_units.length_of(self.units)['to_si'] if found['defined'] else 1.0
            # to four figures, as the row's own fill is
            return {'value': float(f"{found['value'] / scale:.4g}")}
        if method == 'project.time_column':
            return await call(projects.time_column, params)
        # the Screen and Reduce stages (`ops_specify_screen`): a value and why, for the whole form
        if method in ('project.frame_length', 'project.high_pass_corner'):
            return await call(projects.specify_suggestion, self.project, method, params)
        # where a derivation stands, as data (`specify_status`)
        if method == 'project.derivation_status':
            from . import specify_status

            _only(params, ('derivation', 'suggestions'), method)
            # with what each Suggest gives, one of which can take many seconds
            return await self._counted(method, lambda: display_units.running_in(
                self.units, projects.reading,
                # a Suggest reads copies, which are not to be held after it
                None if params.get('suggestions') else self.project,
                specify_status.request, self.project, params))
        # combining, shaping and margins for a random event
        if method == 'project.suggest_breakpoints':
            from .ops_specify_random import suggest_breakpoints

            # the whole form comes along; only what shapes the profile is read
            # it can take many seconds, so it is counted and cancelled as an operation is
            return await self._counted(method, lambda: suggest_breakpoints(
                projects._open(self.project, method).project, params))
        if method in ops_specify_shock.SUGGESTIONS:
            return await call(lambda state, given: ops_specify_shock.SUGGESTIONS[method](
                projects._open(state, method).project, given), self.project, params)
        if method in ops_specify_tones.SUGGESTIONS:
            # the whole form comes along, as for the element size
            return await call(ops_specify_tones.suggestion, self.project, method, params)
        if method == 'project.entity_rows':
            _only(params, ('geometry', 'kind', 'family', 'groups', 'start', 'count'), method)
            page = await call(projects.entity_rows, self.project, params)
            # in the display units, as the table they continue was sent
            from .ops_geometry import FIELDS

            held = {'view': 'table', 'title': '', 'columns': page['columns'], 'rows': page['rows'],
                    'edit': {'op': '', 'params': {}, 'columns': list(FIELDS[params['kind']])}}
            display_units.convert([held], self.units)
            return {'rows': held['rows']}
        if method == 'project.show':
            _only(params, ('objects', 'records', 'part', 'prefs', 'span'), method)
            span = zoom.checked_span(params['span']) if params.get('span') is not None else None
            shown, thinned = await call(zoom.drawn, span, display_units.running_in, self.units,
                                        projects.show, self.project, params)
            if thinned:
                zoom.mark(shown['views'], method, params)
            display_units.convert(shown['views'], self.units)
            if verbs.part_key(params.get('part')) in ('solids', 'solid'):
                # the solids table says its lengths in words, as Move Part's own answer does
                with names_said.kept(self._names):
                    display_units.say_lengths(shown['views'], self.units)
            return shown
        if method == 'project.element_values':
            _only(params, ('objects', 'records', 'part', 'prefs'), method)
            found = await call(projects.element_values, self.project, params)
            return {'element_values': display_units.element_colors_in(
                found['element_values'], found['motion_unit'], self.units)}
        if method == 'project.define_units':
            _only(params, ('name', 'units'), method)
            converted = await self._edited(EDIT_TITLES[method], projects.define_units, params)
            return {'converted': converted, 'project': projects.summary(self.project)}
        if method in edits:
            edit, keys = edits[method]
            _only(params, keys, method)
            await self._edited(EDIT_TITLES[method], edit, params)
            return {'project': projects.summary(self.project)}
        if method == 'project.drag_out':
            _only(params, ('project', 'names'), method)
            return {'paths': await call(acting.running_as, self._asker(), projects.drag_out,
                                        self.project, params)}
        _only(params, ('path', 'compress', 'overwrite', 'leave_out',
                       'ask_replace', 'seen'), method)
        written = await call(acting.running_as, self._asker(), projects.save, self.project, params,
                             self.page.units)
        if not self.project.modified:
            self.page._changed = False
            await call(self.page._aside.drop)
        export = {'export': self.project.export} if self.project.export else {}
        return {'path': written, 'project': projects.summary(self.project), **self._file_notes(),
                **export}

    def _file_notes(self) -> dict[str, list[str]]:
        """What opening or saving found beside the project's file, for the answer: what a save
        stopped before the end had left there, now removed."""
        notes = self.project.project.file_notes if self.project is not None else []
        return {'notes': list(notes)} if notes else {}

    @property
    def page(self) -> Connection:
        """The connection whose project this one works on: itself, or the page it joined."""
        return self if self.follows is None else self.follows

    def _asker(self) -> acting.Agent | acting.Person | None:
        """Who this request is run for: this connection's agent at the level it was admitted at,
        a person by the name they gave, or None for a person not named."""
        if self.agent is not None:
            return acting.Agent(self.agent.name, _LEVEL.get())
        return acting.Person(self.page.person) if self.page.person else None

    async def _edited(self, title: str, edit: Callable[..., Any], params: Mapping[str, Any],
                      *args: Any) -> Any:
        """`edit(state, params, *args)` for whoever asked for it, held to what they may change
        (`_held`)."""
        state = self.project

        def run(_project: Any) -> Any:
            return edit(state, params, *args)

        if state is None:
            return await self.service.in_worker(run, state)
        return await self._held(title, params, run)

    async def _held(self, title: str, params: Mapping[str, Any], call: Callable[[Any], Any],
                    *also: Any) -> Any:
        """`call(project)` on this connection's project for whoever asked for it: what it changes
        in place of a derivation's products refused or recorded there, and the project, with
        what is held `also`, as it was where it is refused (`hand_edits.running`). Every request
        that changes a project and is no operation is run by this."""
        return await self.service.in_worker(
            acting.running_as, self._asker(), acting.voiding, _VOIDS.get(),
            functools.partial(hand_edits.running, also=also), title, params, call,
            self.project.project)

    async def project_op(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """An operation on this connection's project: its views and the
        project's summary, which counts as modified when the operation
        added or removed an object."""
        op = self.service.operation(params)
        span = zoom.checked_span(params['span']) if params.get('span') is not None else None
        if span is not None and op.edits and not params.get('preview'):
            # drawing a span again runs the operation again, which must change nothing; a preview
            # runs on copies
            raise bad_request(f'{op.id} changes the project, so it is not run again for a span')
        async with self.holding():
            state = self.project
            project = state.project
            typed = typed_units.Typed(op, params.get('params', {}), project, self.units)
            _refuse_stale_issue(project, op, typed.given)
            values = op.resolve(
                typed.given,
                objects={name: projects.kind_of(obj)
                         for name, obj in project.items()},
                verbs=projects.verbs_for(op, project))
            if self.agent is not None and INSIDE in op.params and op.id not in ALONE \
                    and not values['derivation']:
                # outside a derivation nothing says that the agent chose the values
                raise refused(f'name the derivation {op.id} is a step of: what agent '
                              f'"{self.agent.name}" chooses is recorded there as its own choice',
                              'needs_derivation')
            if op.id == 'project.save_as' and values['units'] == 'display':
                values['units'] = self.units
            values = typed.into_si(values, _typed_on(project, op, values))
            if agent_levels.writes(op.id):
                exports.refuse_stale(project, exports.named_in(project, values))
            if params.get('preview') and not op.previews:
                raise bad_request(f'{op.id} does not preview')
            if params.get('preview'):
                if op.previews_in_place and op.edits_when is not None \
                        and not op.edits_when(values):
                    # a preview that changes nothing needs no copy to change
                    scratch = project
                else:
                    scratch = (_whole_preview_copy if op.workspace == 'specify'
                               else _preview_copy)(project, *(
                        values[p.name] for p in op.params
                        if (p.kinds or p.verb) and values.get(p.name) in project),
                        # the further sources of an operation that reads several as one
                        *(name for name in map(str.strip, str(values.get('more', '')).split('\n'))
                          if name in project))
                    if op.preview_reads is not None:
                        op.preview_reads(project, scratch, values)
                views, thinned = await self._ran(op, scratch, values, span=span, preview=True,
                                                  typed=typed, filled=_preselected(params))
                if thinned:
                    zoom.mark(views, 'op.run', params)
                return {'views': [*self._as_said(op, _said_as_preview(views, self.units), values,
                                                 project, scratch),
                                  *typed_units.echo(op, typed)]}
            before, journaled = list(project), len(project.journal)
            self.running_op, self.cancel_asked = op.id, False
            try:
                views, thinned = await self._ran(op, project, values, self.op_progress(op.id),
                                                 span=span, typed=typed,
                                                 filled=_preselected(params),
                                                 asks=params.get('ask_replace', False))
            finally:
                self.running_op, self.cancel_asked = None, False
            changed = (op.edits and (op.edits_when is None or op.edits_when(values))
                       or list(project) != before or len(project.journal) != journaled)
            if changed:
                state.modified = True
                self.set_aside()
                self.service.read_ahead(state)
            elif thinned:
                # a run that changed nothing can be run again for the span a zoomed plot shows
                zoom.mark(views, 'op.run', params)
            display_units.convert(views, self.units)
            return {'views': [*self._as_said(op, views, values, project, dict.fromkeys(before)),
                              *typed_units.echo(op, typed)],
                    'project': projects.summary(state)}

    def _names(self) -> Iterator[str]:
        """The names the open project holds, which no answer says in other units."""
        return names_said.of_project({} if self.project is None else self.project.project)

    def _as_said(self, op: Operation, views: list[dict], values: Mapping[str, Any],
                 *held: Mapping[str, Any]) -> list[dict]:
        """The views of an operation in the units shown, worded as Specify words them where it is
        one of its, and with the levels its sentences say in those units where it is a shock's or
        a sine's. What the operation was given by a name, and what the projects `held` have, is
        named as it was."""
        with names_said.kept(functools.partial(_named_in, op, values, *held)):
            if op.workspace == 'specify':
                return display_units.said_as_specify_says(views, self.units)
            return display_units.levels_in_words(views, self.units) \
                if op.workspace in display_units.SAYS_LEVELS else views

    async def _counted(self, method: str, call: Callable[[], Any]) -> Any:
        """What `call` answers for a request that is no operation and can take as long as one:
        its progress goes out as `op.progress` with the method for its `op`, and `op.cancel`
        stops it. It changes nothing in the project."""
        from hertzforge.core.progress import Cancelled

        self.running_op, self.cancel_asked = method, False
        beat = asyncio.create_task(self.heartbeat(method))
        try:
            return await self.service.in_worker(op_progress.running_with,
                                                self.op_progress(method), call)
        except Cancelled:
            raise refused('it was cancelled; the project is as it was') from None
        finally:
            beat.cancel()
            self.running_op, self.cancel_asked = None, False

    async def _ran(self, op: Operation, project: Any, values: dict[str, Any],
                   report: Callable[[int, int], None] | None = None,
                   span: tuple[float, float, int] | None = None,
                   preview: bool = False,
                   typed: typed_units.Typed | None = None,
                   filled: Collection[str] = (), asks: bool = False) -> tuple[list[dict], bool]:
        """The operation's views, with what it says of lengths in words in the display system,
        and whether it thinned a trace (`zoom.drawn`); `report` its progress (`op_progress`),
        which an operation's verb reports to, and `span` the part of x a zoomed plot shows. What
        it changes in place of a derivation's products is refused or recorded there
        (`hand_edits`), but for a `preview`, which changes copies. `typed` holds what the values of
        the request were understood as (`typed_units`), and `filled` the params its form filled
        in, for the step it records; `asks`, to be asked before it replaces a step."""
        from hertzforge.core.progress import Cancelled

        beat = asyncio.create_task(self.heartbeat(op.id))
        try:
            views, thinned = await self.service.in_worker(
                zoom.drawn, span, op_progress.running_with, report,
                acting.running_as, self._asker(), acting.with_preselected, filled,
                redo.asking_first, asks,
                display_units.running_in, self.units, typed_units.saying, op, typed,
                *((projects.reading, self.project) if op.id in SHOWS and not preview else ()),
                *(() if preview else (acting.voiding, _VOIDS.get(), functools.partial(
                    hand_edits.running, edits=op.edits and (
                        op.edits_when is None or op.edits_when(values))), op.title, values)),
                op.run, project, values)
        except Cancelled:
            raise refused(f'{op.title} was cancelled; the project is as it was') from None
        except ProtocolError as error:
            with names_said.kept(functools.partial(_named_in, op, values, project)):
                if op.says_lengths:
                    error.message = display_units.lengths_in_words(error.message, self.units)
                    error.args = (error.message,)
                if op.workspace in display_units.SAYS_LEVELS:
                    error.message = display_units.quantities_in_words(error.message, self.units)
                    error.args = (error.message,)
            raise
        finally:
            beat.cancel()
        if op.says_lengths:
            with names_said.kept(functools.partial(_named_in, op, values, project)):
                display_units.say_lengths(views, self.units)
        return views, thinned

    def set_aside(self) -> None:
        """Have the project written to its recovery copy once nothing is running on it. Changes
        that follow one another while it waits are written together."""
        page = self if self.follows is None else self.follows
        page._changed = True
        if page._writing is None or page._writing.done():
            page._writing = asyncio.create_task(page._write_aside())
            self.service.writing.add(page._writing)
            page._writing.add_done_callback(self.service.writing.discard)

    async def _write_aside(self) -> None:
        _ASKED.set((None, None))                       # it is the service's own, and no request's
        _CHANGES.set(False)
        while self._changed:
            async with self._project_lock:
                if self._project_lock.retired:
                    return      # the project is another connection's, and so is its copy
                self._changed = False
                if self._project.modified and (len(self._project.project)
                                               or self._project.project.file):
                    self._aside.opened = self._project.opened
                    await self.service.in_worker(acting.running_as, self._asker(), self._aside.write,
                                                 self._project.project)

    async def _end_aside(self) -> None:
        """The copy as the connection ends: finished, and removed where nothing is unsaved."""
        if self._writing is not None:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await self._writing
        if self._project.modified:
            self._aside.let_go()
        else:
            self._aside.drop()

    async def report_request(self, method: str, params: Any) -> dict[str, Any]:
        """Answer one `report.*` request on this connection's project."""
        keys = {'report.templates': ('module', 'test'),
                'report.generate': ('template', 'name', 'specification', 'revision', 'run'), 'report.render': ('name', 'theme'),
                'report.views': ('name',),
                'report.export': ('name', 'path', 'anyway'),
                'report.editor': ('name', 'selected'),
                'report.operate': ('name', 'op', 'selected', 'at', 'from', 'to',
                                   'kind', 'field', 'value'),
                'report.print': ('name', 'anyway', 'browser'),
                'report.issue': ('name', 'step', 'path', 'anyway', 'browser')}
        _only(params, keys[method], method)
        call = self.service.in_worker
        async with self.holding():
            if method in CHANGES:
                # asked for with the project held, so a copy that waited before this has not been
                # written yet and is not taken for the one with this change in it
                self.set_aside()
            project = self.project.project
            if method == 'report.templates':
                return await call(reports.templates, project, params)
            if method == 'report.generate':
                name = await self._held(EDIT_TITLES[method], params,
                                        lambda held: reports.generate(held, params))
                self.project.modified = True
                return {'name': name, 'project': projects.summary(self.project)}
            if method == 'report.render':
                html = await call(reports.render, project, params, 'report.render', self.system)
                return {'name': params['name'], 'html': html}
            if method == 'report.views':
                return await call(reports.page_views, project, params, self.system)
            if method == 'report.print':
                return await call(reports.print_page, project, params, self.system)
            if method == 'report.issue':
                done = await self._held(EDIT_TITLES[method], params, lambda held: reports.issue(
                    held, params, self.system))
                self.project.modified = True
                return {**done, 'project': projects.summary(self.project)}
            if method == 'report.editor':
                return await call(reports.edit_page, project, params)
            if method == 'report.operate':
                edited = await self._held(EDIT_TITLES[method], params,
                                          lambda held: reports.operate(held, params))
                self.project.modified = True
                return {**edited, 'project': projects.summary(self.project)}
            return await call(reports.export, project, params, self.system)

    @property
    def system(self) -> Any:
        """The `UnitSystem` this connection draws in."""
        from hertzforge.units import as_read

        return as_read(self.units)

    def fit_state(self, fit: fitting.Fit) -> dict[str, Any]:
        """The fit's state with its CMIF drawn in this connection's units."""
        state = fitting.state(fit)
        display_units.convert([state['view']], self.units)
        return state

    def units_request(self, params: Any) -> dict[str, Any]:
        """`units.system`: the unit system this connection's views are drawn
        in, set when `name` is given; the systems there are."""
        _only(params, ('name',), 'units.system')
        name = params.get('name')
        if name is not None:
            if name not in display_units.systems():
                raise bad_request(f'units.system "name" is one of '
                                  f'{", ".join(display_units.systems())}')
            self.units = name
        return {'name': self.units, 'systems': display_units.systems(),
                'length': display_units.length_of(self.units),
                'quantities': display_units.quantities_of(
                    self.units, {p.quantity for op in self.service.operations.values()
                                 for p in op.params
                                 if p.quantity})}

    async def fit_request(self, method: str, params: Any) -> dict[str, Any]:
        """Answer one `fit.*` request: a step of the mode fit on this
        connection's project, and the fit's state after it."""
        if not isinstance(params, Mapping):
            raise bad_request(f'{method} "params" must be an object, not '
                              f'{json_type(params)}')
        call = self.service.in_worker
        async with self.holding():
            project = self.project.project
            if method == 'fit.start':
                _only(params, ('frf', 'shapes', 'records', 'coherence'), method)
                self.fit = await call(fitting.start, project, params)
                return {'fit': await call(self.fit_state, self.fit)}
            if method == 'fit.end':
                _only(params, (), method)
                self.fit = None
                return {}
            fit = self.fit
            if fit is None:
                raise refused(f'{method} needs a fit under way; fit.start begins one')
            if fit.frf not in project:
                self.fit = None
                raise refused(f'{fit.frf}, the FRF being fitted, is no longer in the '
                              'project; start the fit again')
            if method == 'fit.publish':
                _only(params, ('name',), method)
                name = await self._held('Mode Fit', params, lambda held: fitting.publish(
                    held, fit, params), fit, fit.session)
                self.project.modified = True
                return {'name': name, 'project': projects.summary(self.project),
                        'fit': await call(self.fit_state, fit)}
            keys = {'fit.find': ('low', 'high'), 'fit.move': ('frequency',),
                    'fit.damping': ('damping',), 'fit.confirm': ('description',),
                    'fit.delete': ('modes',), 'fit.edit': ('mode', 'damping', 'description'),
                    'fit.scale': ('modes', 'reference'),
                    'fit.residual': ('show',), 'fit.saved_set': ('show',),
                    'fit.indicator': ('indicator',),
                    'fit.complex': ('complex',)}
            _only(params, keys.get(method, ()), method)

            def step(held: Any) -> bool:
                fitting.act(fit, method, params)
                return method in fitting.SAVES and fitting.save(held, fit)

            # what a step may not write to the project is no step of the fit either
            if await self._held('Mode Fit', params, step, fit, fit.session):
                # kept in the project as it goes: the tree shows the set as modes are confirmed
                self.project.modified = True
                return {'fit': await call(self.fit_state, fit),
                        'project': projects.summary(self.project)}
            return {'fit': await call(self.fit_state, fit)}

    async def _take_back(self, session: str) -> bool:
        """Become the page `session` names, with the project it had: one kept for it, or the one
        its connection before still has. Whether it had one.

        A page that reloads can claim its project before the service has finished with the
        connection before: the closing handshake is still under way, or the connection broke
        and no ping has found it out. Nothing is kept yet then, and answering that nothing is
        would leave the page with an empty project and drop the one it had.

        Either way what still works on the project is waited for, and from then on it is worked
        on under this connection's lock alone. A page that chooses to go on `without` it while
        that lasts begins with an empty project."""
        if self.session == session:
            return True         # asked again by a page that heard no answer
        self.bringing = asyncio.create_task(self._bring(session))
        try:
            return await self.bringing
        except asyncio.CancelledError:
            if self.ended or not self.without:
                raise           # the connection ended as it waited: the page's next one takes it
            self._leave(session)
            return False
        finally:
            self.bringing, self.without = None, False

    async def _bring(self, session: str) -> bool:
        with self.service.waited_for(session):
            while True:
                kept, before = self.service.kept.get(session), self.service.pages.get(session)
                if kept is not None:
                    async with self._finished(kept.lock, kept.project):
                        # another claim of the page may have had it first
                        if self.service.kept.get(session) is kept:
                            del self.service.kept[session]
                            self._take(session, kept)
                            return True
                elif before is not None:
                    async with self._finished(before._project_lock, before._project):
                        if not (before.ended or before.handed_over):
                            self._take(session, before.hand_over())
                            return True
                else:
                    self.session = session
                    self.service.pages[session] = self
                    return False

    @contextlib.asynccontextmanager
    async def _finished(self, lock: _ProjectLock, state: projects.OpenProject) -> AsyncIterator[None]:
        """`lock` held once nothing is running on the project `state` any more, the page told as it
        waits what for."""
        async def tell() -> None:
            while True:
                await self.event('project.waiting', {
                    'title': state.project.name, 'doing': lock.doing,
                    'unsaved': bool(state.modified)})
                await asyncio.sleep(WORKING_S)

        self.held_up = lock.locked() or bool(lock.work)
        telling = asyncio.create_task(tell()) if self.held_up else None
        try:
            async with lock:
                await lock.finished()
                yield
        finally:
            self.held_up = False
            if telling is not None:
                telling.cancel()

    def _leave(self, session: str) -> None:
        """Become the page `session` names without the project it had, whose work does not end. That
        is held under no page's name, so its copy is offered to any."""
        kept, before = self.service.kept.pop(session, None), self.service.pages.get(session)
        lock = kept.lock if kept is not None else None if before is None else before._project_lock
        if before is not None:
            before.session = None       # its copy is left as it ends
        if kept is not None:
            self.service.keep(f'left {uuid.uuid4().hex}', kept)
        self._followed_from(lock)
        self.session = session
        self.service.pages[session] = self

    def _followed_from(self, lock: _ProjectLock | None) -> None:
        """Who joined the page while its project was under `lock` works on this one's now."""
        for each in list(station_saves.OPEN):
            if each.follows is not None and each.project_lock is lock:
                each.follows = self

    def _take(self, session: str, kept: Kept) -> None:
        """Work on what was `kept` in place of this connection's own, with its lock held and
        nothing running on it."""
        kept.lock.retired = True
        self._followed_from(kept.lock)
        recovery.Aside.left.discard(kept.aside.id)
        self.session = session
        self.service.pages[session] = self
        self.uploads.close()
        self.project, self.fit, self.uploads = kept.project, kept.fit, kept.uploads
        self._aside, self.person = kept.aside, kept.person
        if kept.writing is not None and not kept.writing.done():
            self.set_aside()    # the change it had yet to write is this connection's to write

    def _kept_now(self, held_s: float | None = None) -> Kept:
        """This connection's project and what it reads from, to be kept or handed over."""
        return Kept(self._project, self.fit, self.uploads, time.monotonic(), self._aside,
                    self.person, held_s=held_s, writing=self._writing, lock=self._project_lock)

    def hand_over(self) -> Kept:
        """This connection's project, for the connection its page has made since. It is left with
        none of it: a request of it from now on is refused (`holding`)."""
        kept = self._kept_now()
        self.session = None
        self.handed_over = True
        self._project, self.fit = projects.new({}), None
        self.uploads, self._aside = uploads.Uploads(), recovery.Aside()
        return kept

    async def report_working(self) -> None:
        """Until cancelled, send `request.working` every WORKING_S naming the requests not yet
        answered, wherever each one is: queued behind the project's lock, on the reader thread or
        on a worker. It runs on the event loop, so it stops when the loop does."""
        while True:
            await asyncio.sleep(WORKING_S)
            if self.working:
                await self.event('request.working', {'ids': sorted(self.working)})

    async def serve(self) -> None:
        """Send `hello`, then answer each request in its own task until the
        client goes. A frame that will not decode closes the connection with
        1007, a message that is not a request with an integer id with 1008;
        requests still running when it ends are cancelled."""
        await self.send(frames.encode_text(hello(WORKING_S)))
        reporter = asyncio.create_task(self.report_working())
        try:
            async for frame in self.socket:
                try:
                    message = frames.decode(frame)
                except frames.FrameError as error:
                    await self.socket.close(1007, _reason(
                        f'frame not readable as sds/1: {error}'))
                    return
                ident = message.get('id')
                if (message.get('type') != 'request' or isinstance(ident, bool)
                        or not isinstance(ident, int)):
                    await self.socket.close(1008, _reason(
                        'expected a request with an integer "id"; the '
                        'analysis service takes requests only'))
                    return
                self.working.add(ident)
                task = asyncio.create_task(self.answer(message))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
                # and when it ends without answering, cancelled with the connection
                task.add_done_callback(lambda _, ident=ident: self.working.discard(ident))
        except ConnectionClosed:
            pass
        finally:
            self.ended = True
            station_saves.OPEN.discard(self)
            reporter.cancel()
            for task in self.tasks:
                task.cancel()
            # the log's lock is released with the connection, so another
            # writer can take it
            self.run_log.close()
            if self.session is not None and self.service.pages.get(self.session) is self:
                del self.service.pages[self.session]
            if self.follows is not None:
                # the project is the page's: nothing of it ends with this connection
                self.follows = None
                self.session = None
            if self.handed_over:
                pass    # the project and what came with it are the page's next connection's
            elif self.session is not None and (self.service.claims[self.session]
                                               or why_closed(self.socket) is not None):
                # broken off, not closed by its page: the page reconnects and claims it
                self.service.keep(self.session, self._kept_now())
                self.kept = True
            elif self.session is not None and went_away(self.socket):
                # reloaded, or its tab closed: a reload claims it in a moment
                self.service.keep(self.session, self._kept_now(RELOAD_S))
            else:
                self.uploads.close()
                await self._end_aside()

    @property
    def project(self) -> projects.OpenProject:
        """The project the connection works on: its own, or the page's it joined."""
        return self._project if self.follows is None else self.follows.project

    @project.setter
    def project(self, value: projects.OpenProject) -> None:
        if self.follows is None:
            self._project = value
        else:
            self.follows.project = value

    @property
    def project_lock(self) -> _ProjectLock:
        """One project request at a time, across every connection on the project."""
        return self._project_lock if self.follows is None else self.follows.project_lock

    @contextlib.asynccontextmanager
    async def holding(self) -> AsyncIterator[None]:
        """The project's lock held, for one request on the project. One that waited while the
        page's next connection took the project over waits again on the lock it is under now, and
        is refused where the connection it came on is the one that handed it over."""
        while True:
            lock = self.project_lock
            async with lock:
                if lock.retired:
                    if lock is self.project_lock:
                        raise refused('This page connected again since, and its project went with '
                                      'the newer connection. Nothing was done here; reload this '
                                      'page to go on')
                    continue
                held, lock.doing = _HOLDS.set(lock), _DOING.get()
                try:
                    yield
                finally:
                    _HOLDS.reset(held)
                return

    async def choose_files(self, params: Any) -> dict[str, Any]:
        """`files.choose`: the system's open or save dialog on this machine, and the
        paths chosen in it (none when cancelled). Refused where the service shows no
        dialogs or none can be shown here, so the shell asks for a typed path."""
        _only(params, ('purpose', 'name'), 'files.choose')
        purpose = params.get('purpose')
        if purpose not in dialogs.PURPOSES:
            raise bad_request(f'files.choose takes a purpose of {", ".join(dialogs.PURPOSES)}')
        if not self.service.dialogs:
            raise refused('This service shows no file dialogs; type the path instead.')
        name = params.get('name') or ''
        if not isinstance(name, str):
            raise bad_request('files.choose takes a name as text')
        try:
            # a dialog waits on the person for as long as it takes: on a thread of its own,
            # not one of the workers an operation needs
            paths = await asyncio.to_thread(dialogs.choose, purpose, name)
        except dialogs.DialogUnavailable as error:
            raise refused(f'No file dialog could be shown: {error}. Type the path '
                          'instead.') from None
        return {'paths': paths}

    async def answer(self, request: dict[str, Any]) -> None:
        """Run one request and send its response. A ProtocolError becomes an
        error response with its code; any other exception is logged and sent
        as `internal`, so one failing request never ends the connection."""
        ident, method = request['id'], request.get('method')
        params = request.get('params', {})
        started, still = time.perf_counter(), None
        keeps = method in KEEPS_DRAWINGS
        if not keeps:
            forget_drawings()
        changes = _may_change(method, params)
        _CHANGES.set(changes)
        _DOING.set(self._doing(method, params))
        self.claiming += method == 'project.claim'
        try:
            if self.agent is not None:
                level, holds = await self.agent.standing(method, params)
                agent_levels.admit(level, self.agent.name, method, params, holds)
                _LEVEL.set(level)
                self.agent.guard(params)
                agent_paths.check(method, params)
                if agent_levels.level_of(method, params) >= agent_levels.PREPARE:
                    still = _Still(self.agent, method, params)
            _ASKED.set((self._asker(), still))
            params, voids = _confirmed(method, params)
            _VOIDS.set(voids)
            if method == 'catalog.list':
                _only(params, (), 'catalog.list')
                frame = frames.encode_text(
                    {'type': 'response', 'id': ident,
                     'result': self.service.catalog_list(self.units)})
            elif method == 'op.cancel':
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': self.cancel_op(params)})
            elif method == 'op.run':
                result = await self.project_op(params)
                frame = await self.service.in_worker(
                    frames.pack, {'type': 'response', 'id': ident,
                                  'result': result})
            elif method in PROJECT_METHODS:
                result = await self.project_request(method, params)
                if method in ('project.show', 'project.element_values'):
                    # its views carry arrays, as an operation's do
                    frame = await self.service.in_worker(
                        frames.pack, {'type': 'response', 'id': ident, 'result': result})
                else:
                    frame = frames.encode_text({'type': 'response', 'id': ident,
                                                'result': result})
            elif method in reports.REPORT_METHODS:
                result = await self.report_request(method, params)
                if method == 'report.views':
                    # its figures' views carry arrays, as an operation's do
                    frame = await self.service.in_worker(
                        frames.pack, {'type': 'response', 'id': ident, 'result': result})
                else:
                    frame = frames.encode_text({'type': 'response', 'id': ident,
                                                'result': result})
            elif method == 'files.choose':
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': await self.choose_files(params)})
            elif method == 'units.system':
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': self.units_request(params)})
            elif method in run_logs.RUN_LOG_METHODS:
                async with self.run_log_lock:
                    project = self.project.project if self.project is not None else None
                    result = await self.service.in_worker(
                        acting.running_as, self._asker(),
                        run_logs.request, self.run_log, method, params, project, self.system)
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': result})
            elif method in run_files.RUN_METHODS:
                async with self.holding():
                    held = ([self.project.project.file]
                            if self.project is not None and self.project.project.file else [])
                    result = await self.service.in_worker(run_files.request, method, params,
                                                          held)
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': result})
            elif method in table_files.TABLE_METHODS:
                result = await self.service.in_worker(table_files.request, method, params)
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': result})
            elif method in drive_files.DRIVE_METHODS:
                # a file by its path needs nothing of the connection; the open
                # project's objects are read under its lock
                if drive_files.needs_project(params):
                    async with self.holding():
                        project = self.project.project if self.project is not None else None
                        result = await self.service.in_worker(drive_files.request, method,
                                                              params, project)
                else:
                    result = await self.service.in_worker(drive_files.request, method, params)
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': result})
            elif method in article_models.ARTICLE_MODEL_METHODS:
                # a model by its path needs nothing of the connection; one in the
                # open project is read under its lock
                if article_models.needs_project(params):
                    async with self.holding():
                        project = self.project.project if self.project is not None else None
                        result = await self.service.in_worker(article_models.request, method,
                                                              params, project)
                else:
                    result = await self.service.in_worker(article_models.request, method, params)
                frame = await self.service.in_worker(
                    frames.pack, {'type': 'response', 'id': ident, 'result': result})
            elif method in fitting.FIT_METHODS:
                result = await self.fit_request(method, params)
                frame = await self.service.in_worker(
                    frames.pack, {'type': 'response', 'id': ident,
                                  'result': result})
            elif method in recipe_service.RECIPE_METHODS:
                if method == 'recipe.run' and isinstance(params, Mapping) \
                        and not params.get('run'):
                    # it may judge the open project, and replay what its record holds: an
                    # agent's replay does no more than its requests may
                    async with self.holding():
                        result = await self.service.in_worker(
                            acting.running_as, self._asker(),
                            recipe_service.request, method, params,
                            None if self.project is None else self.project.project)
                else:
                    result = await self.service.in_worker(
                        acting.running_as, self._asker(),
                        recipe_service.request, method, params)
                frame = frames.encode_text({'type': 'response', 'id': ident,
                                            'result': result})
            else:
                raise ProtocolError(
                    'unknown_method',
                    f'The analysis service has no method {method!r}; it '
                    'answers catalog.list, op.run, '
                    f'{", ".join(PROJECT_METHODS)}, '
                    f'{", ".join(fitting.FIT_METHODS)}, '
                    f'{", ".join(run_logs.RUN_LOG_METHODS)}, '
                    f'{", ".join(table_files.TABLE_METHODS)}, '
                    f'{", ".join(drive_files.DRIVE_METHODS)}, '
                    f'{", ".join(article_models.ARTICLE_MODEL_METHODS)}, '
                    f'{", ".join(run_files.RUN_METHODS)}, '
                    f'{", ".join(recipe_service.RECIPE_METHODS)} and '
                    f'{", ".join(reports.REPORT_METHODS)}.')
        except ProtocolError as error:
            frame = _error(ident, error.code, error.message, error.reason, error.detail)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.exception('request %s %s failed', ident, method)
            frame = _error(ident, 'internal',
                           f'{method} failed inside the service: '
                           f'{type(error).__name__}: {error}')
        finally:
            if not keeps:
                forget_drawings()
            if changes:
                projects.forget_read(self.project)
        log.info('%s #%s %.3f s', method, ident, time.perf_counter() - started)
        try:
            await self.send(frame)
        except ConnectionClosed:
            pass
        finally:
            # named no more once its answer is out, as soon as it is
            self.working.discard(ident)
            self.claiming -= method == 'project.claim'

    def _doing(self, method: Any, params: Any) -> str:
        """What a request does, as a person reads it; '' where that has no name."""
        op = params.get('op') if method == 'op.run' and isinstance(params, Mapping) else None
        named = self.service.operations.get(op) if isinstance(op, str) else None
        return EDIT_TITLES.get(str(method), '') if named is None else named.title


def _error(ident: int, code: str, message: str, reason: str | None = None,
           detail: dict[str, Any] | None = None) -> str:
    error: dict[str, Any] = {'code': code, 'message': message}
    if reason is not None:
        error['reason'] = reason
    if detail is not None:
        error['detail'] = detail
    # a refusal repeats what was asked, which may hold half of a surrogate pair: no text can be
    # written with one, and a request is answered whatever is in it
    return frames.encode_text(_writable({'type': 'response', 'id': ident, 'error': error}))


def _writable(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode('utf-8', 'backslashreplace').decode('utf-8')
    if isinstance(value, dict):
        return {_writable(key): _writable(one) for key, one in value.items()}
    return [_writable(one) for one in value] if isinstance(value, (list, tuple)) else value


def _reason(text: str) -> str:
    """A close reason fits in 123 bytes of UTF-8."""
    data = text.encode('utf-8')
    return text if len(data) <= 123 else data[:120].decode('utf-8', 'ignore') + '...'


#: what the shell's build holds, by suffix; anything else is sent as bytes
_SHELL_TYPES = {
    '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8', '.json': 'application/json',
    '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon',
    '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf',
    '.wasm': 'application/wasm', '.txt': 'text/plain; charset=utf-8',
}


#: the folder of the `hertzforge` package this module was loaded from
_PACKAGE = Path(__file__).resolve().parents[1]


def _built(folder: Path) -> float | None:
    """When the shell in `folder` was built, in seconds since the epoch, or
    None when it holds no `index.html`."""
    index = folder / 'index.html'
    if not index.is_file():
        return None
    # SvelteKit names every build by the clock when it started, in
    # milliseconds, in _app/version.json. A copy of the build keeps that
    # name while its files take the time of the copy (as `cp -R ui/build
    # src/hertzforge/shell` gives them), so the name is read first and the
    # page's own time only where there is none.
    try:
        return int(json.loads((folder / '_app' / 'version.json').read_text())['version']) / 1000
    except (OSError, ValueError, KeyError, TypeError):
        return index.stat().st_mtime


def shell_folder() -> Path | None:
    """The shell's built pages: `hertzforge/shell` in an installed package
    (the release workflow builds it into the wheel), or `ui/build` in a
    source checkout after `npm --prefix ui run build`. None when neither
    holds an `index.html`.

    A source checkout can hold both, and neither is rebuilt when the
    sources change, so the one built last is served: the build
    `shell_stale` asks for is then the one that opens, whatever older copy
    lies in the package. Of two builds of one time it is the package's."""
    folders = (_PACKAGE / 'shell', _PACKAGE.parents[1] / 'ui' / 'build')
    built = [(when, folder) for folder in folders if (when := _built(folder)) is not None]
    # max keeps the first of equal times
    return max(built, key=lambda pair: pair[0])[1] if built else None


def shell_stale(folder: Path) -> str | None:
    """One line saying the shell built in `folder` is older than the shell's
    sources, with the command that builds it again, or None when it is not.
    The sources are the files of `ui/src` and `ui/static` in a source
    checkout; an installed package has none beside it, so nothing is said
    there.

    A source checkout runs the service's Python as it stands and the shell
    from its last build, so once the sources have changed the service can
    send the built shell a view it draws only in part, and nothing on the
    screen says why."""
    root = _PACKAGE.parents[1]
    # Judged by the files' own times, not by the commit: git gives every file
    # it changes on a pull or a checkout the time it wrote it, an edit that is
    # not committed counts too, and it needs neither git on the path, nor the
    # network, nor a build that records its commit.
    changed = max((entry.stat().st_mtime for part in ('src', 'static')
                   for entry in (root / 'ui' / part).rglob('*') if entry.is_file()),
                  default=None)
    built = _built(folder)
    if changed is None or built is None or changed <= built:
        return None
    where = folder.relative_to(root).as_posix() if folder.is_relative_to(root) else str(folder)
    return (f'The interface in {where} was built before the latest change to its sources in '
            'ui/src, so parts of it may not work with this code. Build it again with '
            '`npm --prefix ui run build`, then start hertzforge again.')


def shell_sources() -> Path | None:
    """The shell's sources beside the package, `ui`, in a source checkout,
    which holds `ui/src`; None in an installed package, which has none."""
    ui = _PACKAGE.parents[1] / 'ui'
    return ui if (ui / 'src').is_dir() else None


def _packages_installed(ui: Path) -> bool:
    """Whether the shell's packages in `ui/node_modules` are the ones its
    lockfile names: every package the lockfile needs on any machine is
    there, at its version. A package marked optional is one npm leaves out
    on other platforms, so it is not asked for."""
    try:
        wanted = json.loads((ui / 'package-lock.json').read_text())['packages']
        # npm keeps what it installed in this file of its own
        have = json.loads((ui / 'node_modules' / '.package-lock.json').read_text())['packages']
    except (OSError, ValueError, KeyError, TypeError):
        return False
    # Compared by content, not by the files' times: a pull rewrites the
    # lockfile, and gives it a new time, whenever any line of it changes
    return all(name in have and have[name].get('version') == entry.get('version')
               for name, entry in wanted.items()
               if name.startswith('node_modules/') and not entry.get('optional'))


def shell_unbuildable() -> str | None:
    """Why the shell of a source checkout cannot be built here without
    downloading anything, with what to run, or None when it can: Node.js is
    on the path and the shell's packages are installed as its lockfile
    names them.

    Installing the packages (`npm ci --prefix ui`) downloads them, which a
    machine on a closed network cannot do and should not be made to try at
    start, so that is named and not run."""
    if shutil.which('npm') is None:
        return ('Node.js is not on the PATH, so the interface is not built again here: build it '
                'with `npm --prefix ui run build`, then start hertzforge again.')
    if not _packages_installed(_PACKAGE.parents[1] / 'ui'):
        return ("The interface's packages are not the ones ui/package-lock.json names, so it is "
                'not built again here. Install them with `npm ci --prefix ui`, which downloads '
                'them, then start hertzforge again.')
    return None


def build_shell() -> str | None:
    """Build the shell of a source checkout from its sources, as
    `npm --prefix ui run build` does, where `shell_unbuildable` finds
    nothing in the way. None once it is built, or else one line saying why
    it was not."""
    why = shell_unbuildable()
    if why is not None:
        return why
    # a failed build is said in words, with its last line, and the older build served
    done = subprocess.run([shutil.which('npm'), 'run', 'build'], cwd=_PACKAGE.parents[1] / 'ui',
                          capture_output=True, text=True, check=False)
    if done.returncode != 0:
        said = (done.stderr or done.stdout or '').strip().splitlines()
        return ('Building the interface failed' + (f': {said[-1].strip()}' if said else '')
                + '. `npm --prefix ui run build` shows the whole of it.')
    return None


def shell_response(folder: Path, request: Request) -> Response | None:
    """The file a plain GET asks for from the shell's `folder`, or None for
    a WebSocket upgrade, which the protocol handles. The shell is a
    single-page app, so a path with no suffix gets `index.html`; a missing
    file with a suffix is a 404, and nothing outside `folder` is served."""
    if 'websocket' in request.headers.get('Upgrade', '').lower():
        return None
    root = folder.resolve()
    wanted = unquote(urlsplit(request.path).path).lstrip('/')
    target = (root / wanted).resolve()
    if not target.is_relative_to(root):
        return _plain(404, 'Not Found', b'not found')
    if not target.is_file():
        if Path(wanted).suffix:
            return _plain(404, 'Not Found', b'not found')
        target = root / 'index.html'
    body = target.read_bytes()
    headers = Headers()
    headers['Content-Type'] = _SHELL_TYPES.get(target.suffix, 'application/octet-stream')
    headers['Content-Length'] = str(len(body))
    # the hashed bundles under _app/immutable never change; the page that
    # names them must be fetched afresh so an upgrade is seen
    headers['Cache-Control'] = ('max-age=31536000, immutable' if '/immutable/' in target.as_posix()
                                else 'no-cache')
    return Response(200, 'OK', headers, body)


def _plain(status: int, reason: str, body: bytes) -> Response:
    headers = Headers()
    headers['Content-Type'] = 'text/plain; charset=utf-8'
    headers['Content-Length'] = str(len(body))
    return Response(status, reason, headers, body)


async def start(service: Service, host: str = '127.0.0.1',
                port: int = 8791, shell: Path | None = None) -> Server:
    """A listening server (port 0 picks a free one; `server.sockets` says
    which). With `shell`, a plain HTTP request is answered from that folder
    of built pages (`shell_response`). It changes nothing beyond the server:
    the process that serves calls `preload` and sets `SWITCH_INTERVAL` first
    (`__main__._serve`)."""

    async def handler(socket: ServerConnection) -> None:
        log.info('connection from %s', socket.remote_address)
        service.connections += 1
        connection = Connection(service, socket)
        try:
            await connection.serve()
        finally:
            service.connections -= 1
            if not service.connections:
                service.last_closed = asyncio.get_running_loop().time()
        why = why_closed(socket)
        if why is None:
            log.info('connection from %s closed', socket.remote_address)
        else:
            kept = (f' Its project is kept for {KEPT_S / 60:.0f} minutes for the page to take '
                    'back when it connects again.' if connection.kept else '')
            log.warning('The connection to the browser closed: %s.%s', why, kept)

    # no per-message compression: loopback, and deflating a dense model's
    # shapes would run on the event loop
    def pages(_connection: ServerConnection, request: Request) -> Response | None:
        return shell_response(shell, request) if shell is not None else None

    return await serve(handler, host, port, compression=None,
                       max_size=MAX_INCOMING, process_request=pages,
                       ping_interval=PING_INTERVAL_S, ping_timeout=PING_TIMEOUT_S,
                       close_timeout=CLOSE_TIMEOUT_S)


def went_away(socket: ServerConnection) -> bool:
    """Whether the page itself left, as one that is reloaded or whose tab is closed does."""
    received = socket.protocol.close_rcvd
    return received is not None and received.code == 1001


def why_closed(socket: ServerConnection) -> str | None:
    """Why a connection ended, for the line the service writes; None when either side closed it
    as a page or a service going away does (a tab closed or reloaded, the service stopped)."""
    received = socket.protocol.close_rcvd
    sent = socket.protocol.close_sent
    if received is not None and (sent is None or socket.protocol.close_rcvd_then_sent):
        if received.code in (1000, 1001):
            return None
        said = f': {received.reason}' if received.reason else ''
        return f'the browser closed it with code {received.code}{said}'
    if sent is not None:
        if sent.code == 1001:
            return None
        if sent.code == 1011 and 'keepalive' in sent.reason:
            return (f'the browser did not answer the service\'s keepalive ping within '
                    f'{PING_TIMEOUT_S:g} s, as a browser or computer that is paused, asleep '
                    'or short of memory does')
        said = f': {sent.reason}' if sent.reason else ''
        return f'the service closed it with code {sent.code}{said}'
    return ('it broke off with no closing handshake from either side, as when the browser\'s '
            'page is ended or the network between them fails')
