"""Shared fixtures for the package's tests.

The test data is under `testdata/` at the repository root. The small
fixtures are in the tree; the plate's runs and models (55 MB) are fetched
by `scripts/fetch_testdata.sh`, and a test that needs them is skipped with
that command named when they are not there.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time

import pytest

# no test reads or writes the data folder of whoever runs it
if not os.environ.get('HERTZFORGE_DATA_ROOT'):
    os.environ['HERTZFORGE_DATA_ROOT'] = tempfile.mkdtemp(prefix='hertzforge-tests-')

TESTDATA = os.path.join(os.path.dirname(__file__), '..', 'testdata')
PLATE = os.path.join(TESTDATA, 'plate')
FETCH = 'scripts/fetch_testdata.sh'


def pytest_configure(config):
    """Let the xdist controller rebuild one worker's warning at a time.

    A warning a test leaves uncaught is sent to the controller, which imports
    the module of its class to rebuild it, on the receiving thread of the
    worker that sent it. The controller imports no hertzforge code of its own,
    so two workers sending warnings defined in hertzforge (a ScaleWarning and
    an ImportNote) start two imports of the package at once, on two threads,
    and the module locks deadlock: the controller marks a worker down and the
    run fails. One lock around the rebuilding keeps those imports apart."""
    if hasattr(config, 'workerinput'):
        return
    try:
        from xdist import workermanage
    except ImportError:
        return
    rebuild = getattr(workermanage, 'unserialize_warning_message', None)
    if rebuild is None:
        return
    import functools
    import threading

    lock = threading.Lock()

    @functools.wraps(rebuild)
    def one_at_a_time(data):
        with lock:
            return rebuild(data)

    workermanage.unserialize_warning_message = one_at_a_time


@pytest.fixture(scope='session', autouse=True)
def _a_test_machine_may_stall():
    """A sound file is not refused because the machine stopped for a while.

    A hosted machine has stood still for 18 s with every test on it, and the
    check a file gets first gives up after 15. A check that hangs is tested
    in a process of its own, with a wait of its own."""
    from hertzforge.io import apart

    kept, apart.STALLED = apart.STALLED, 120.0
    yield
    apart.STALLED = kept


def pytest_runtest_setup(item):
    """A wall-clock bound says nothing beside other workers on the same cores: run alone, as
    CI does (`-m timing`), or not at all."""
    if item.get_closest_marker('timing') and os.environ.get('PYTEST_XDIST_WORKER'):
        pytest.skip('a timing test runs alone: pytest -m timing')


@pytest.fixture(scope='session', autouse=True)
def data_folder_of_the_run(tmp_path_factory):
    """The data folder every test writes in: the one `HERTZFORGE_DATA_ROOT` names already, else a
    temporary one for the whole run. Without it a test that reaches `io.data_folder.data_root`, or
    starts a service that does, works in the folder of whoever runs the tests. A test that sets
    or clears the variable itself, with `monkeypatch`, has it back as it was here after."""
    if os.environ.get('HERTZFORGE_DATA_ROOT'):
        yield os.environ['HERTZFORGE_DATA_ROOT']
        return
    with pytest.MonkeyPatch.context() as patch:
        folder = str(tmp_path_factory.mktemp('data_folder'))
        patch.setenv('HERTZFORGE_DATA_ROOT', folder)
        yield folder


class CopiesLeft:
    """The recovery copies this process writes under the data folder, and those being written."""

    def __init__(self):
        self.held, self.lines, self.busy = threading.Condition(), set(), 0
        #: who holds the lock of each line: a page a test never closed, or one that restored it
        self.keepers = {}

    def watch(self, aside, write):
        """`write`, a method of `aside`, the class of the copies, with what it writes noted."""
        def noted(one, project):
            with self.held:
                self.busy += 1
                self.lines.add(one._line())
            try:
                write(one, project)
            finally:
                with self.held:
                    self.busy -= 1
                    self.held.notify_all()

        say = aside._say

        def kept(one, line):
            # here too: a write that outlasted the wait of `clear` leaves its line for the next
            with self.held:
                self.lines.add(one._line())
                self.keepers[one._line()] = one
            say(one, line)

        aside.write, aside._say = noted, kept

    def clear(self, wait_s=30.0):
        """Remove each line and the copy beside it, once nothing is being written, and with nothing
        begun meanwhile. A lock still held is let go of first, since Windows removes no open file.
        A copy beside a project's own file is left to the test whose folder it is in."""
        with self.held:
            self.held.wait_for(lambda: not self.busy, wait_s)
            lines, self.lines = self.lines, set()
            keepers, self.keepers = self.keepers, {}
            for line in lines:
                keeper = keepers.get(line)
                # by its id: the data folder a test had set is not the one in force here any more
                if keeper is not None and os.path.basename(line) == f'{keeper.id}.json':
                    keeper.let_go()
                for end in ('.json', '.recovery.hforge', '.lock'):
                    self._removed(line.removesuffix('.json') + end, wait_s)

    @staticmethod
    def _removed(path, wait_s):
        """Remove `path`. Another worker that asks what copies there are has each open for a
        moment, which Windows refuses to remove, and removes a lock nobody holds itself."""
        until = time.monotonic() + wait_s
        while True:
            try:
                os.unlink(path)
            except FileNotFoundError:
                return
            except PermissionError:
                if time.monotonic() >= until:
                    raise
                time.sleep(0.01)
            else:
                return


COPIES_LEFT = CopiesLeft()


@pytest.fixture(scope='module', autouse=True)
def recovery_copies_of_the_module(data_folder_of_the_run):
    """Take away the recovery copies this process left under the data folder, module by module. A
    page that closes with unsaved work leaves its copy for a later page to find, and a test's page
    does so on purpose or is never closed at all, so a long run would keep every project it opened.
    Nothing this process did not write goes: the folder may hold somebody's unsaved work."""
    recovery = sys.modules.get('hertzforge.service.recovery')
    if recovery is not None and recovery.Aside.write.__name__ != 'noted':
        COPIES_LEFT.watch(recovery.Aside, recovery.Aside.write)
    yield
    COPIES_LEFT.clear()


def fixture_path(*parts):
    """A path into testdata/. Not named test* — pytest would collect it.
    Called from a test it skips that test; called at a module's top level
    it skips the module."""
    if parts and parts[0] == 'plate' and not os.path.isdir(PLATE):
        pytest.skip(f'the plate test data is not fetched; run {FETCH}',
                    allow_module_level=True)
    return os.path.join(TESTDATA, *parts)


def public_definitions(path, package):
    """[(name, node, owner)] for what a reader of the module at `path` can
    call: its public functions and classes, and the methods of those
    classes, `owner` being the class node for a method and None otherwise.
    Read from the source, so nothing is imported. A module whose path has
    a part with a leading underscore is private, and so is everything in
    it; `__init__` and `__main__` are not. A method named with a leading
    underscore is private too, except `__init__`, which documents the
    constructor's parameters."""
    import ast

    parts = path.relative_to(package).with_suffix('').parts
    if any(part.startswith('_') and part not in ('__init__', '__main__')
           for part in parts):
        return []
    found = []
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if node.name.startswith('_'):
            continue
        found.append((node.name, node, None))
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and (not item.name.startswith('_') or item.name == '__init__')):
                    found.append((f'{node.name}.{item.name}', item, node))
    return found


def banded_pair_on_target(cut_at=1000.0, per_octave=6):
    """(banded specification, banded measurement sitting exactly on its
    target): the plate's target cut off above `cut_at`, mid-band, so the
    last written band is only partly covered, banded, and a measurement
    whose matched records carry the banded target itself. Any mark on it
    is a false one."""
    import copy

    import numpy as np

    import hertzforge
    from hertzforge.core.compliance import matched_records

    loaded = hertzforge.import_file(fixture_path('plate', 'random.nc4'))
    spec = copy.deepcopy(loaded['Random_specification'])
    beyond = np.asarray(spec.abscissa) > cut_at
    spec.ordinate = np.where(beyond[None, :], np.nan, np.asarray(spec.ordinate))
    spec.limits = {name: np.where(beyond[None, :], np.nan, np.asarray(values))
                   for name, values in spec.limits.items()}
    # the measurement carries the narrowband target on the lines it is
    # written, and nothing beyond, so the two band onto the very same
    # bins, the end band of each cut at the same place
    narrow = loaded['time_data'].compute_psds()
    narrow.ordinate[:, ~spec.written()] = np.nan
    for _label, si, mi in matched_records(spec, narrow):
        target = np.real(spec.ordinate[si])
        narrow.ordinate[mi] = np.where(np.isfinite(target) & (target > 0),
                                       target, np.nan)
    banded = spec.to_octave(per_octave)
    measured = narrow.to_octave(per_octave)
    measured.scale_db = 0
    return banded, measured


def plate_geometry_and_shapes():
    """The plate's geometry in meters and its truth shapes."""
    import hertzforge

    return (hertzforge.import_file(fixture_path('plate', 'geometry.npz'),
                                   length_unit='m'),
            hertzforge.import_file(fixture_path('plate', 'shapes.npy')))


@pytest.fixture
def project(survey):
    """The plate's geometry, shapes and FRFs as a project dict, what a
    report is generated from."""
    import hertzforge

    shapes, frfs = survey
    return {
        'Geometry': hertzforge.import_file(fixture_path('plate', 'geometry.npz')),
        'Shape Set': shapes,
        'FRF': frfs,
    }


@pytest.fixture
def survey():
    """(truth shapes, matching FRFs): fixtures born from one model, so a
    fit or a synthesis can be checked against exact truth. Fresh objects
    per test, since several tests define units on them."""
    import hertzforge

    return (hertzforge.import_file(fixture_path('plate', 'shapes.npy')),
            hertzforge.import_file(fixture_path('plate', 'frfs.npz')))


def pytest_runtest_logstart(nodeid, location):
    """On CI only: the test about to run, on stderr, unbuffered, so a run
    that stops shows which test it stopped in."""
    import sys

    if os.environ.get('CI'):
        sys.stderr.write(f'>> {nodeid}\n')
        sys.stderr.flush()
