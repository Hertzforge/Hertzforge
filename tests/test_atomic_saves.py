"""A save never costs the file it replaces, and never silently costs another window's work.

The kill test runs in a process of its own that forks a child for each save and
kills it at a different moment, so what is judged is what a stopped program
leaves on the disk, and not what an exception's cleanup does."""

from __future__ import annotations

import contextlib
import ctypes
import io
import ntpath
import os
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.io import ImportNote, atomic
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

FORMATS = ('.hforge', '.mat', '.h5')


def recording(samples=2000, seed=0):
    out = TimeHistory(np.arange(samples) / 1000.0,
                      np.random.default_rng(seed).normal(size=(2, samples)),
                      response_dof=['1Z+', '2Z+'], ordinate_dim=['acceleration'] * 2,
                      ordinate_unit=['m/s**2'] * 2)
    out.source = HARDWARE
    return out


def project(*names, samples=2000):
    out = Project('Test')
    for seed, name in enumerate(names):
        out.add(name, recording(samples, seed))
    return out


KILLS = '''
import os, signal, sys, time
sys.path.insert(0, sys.argv[3])
from tests.test_atomic_saves import project
from hertzforge import Project
path, points = sys.argv[1], int(sys.argv[2])
old, new = project('A', samples=60000), project('A', 'B', samples=60000)
old.save(path)
began = time.perf_counter()
new.save(path, overwrite=True)
whole = time.perf_counter() - began
seen = {'old': 0, 'new': 0}
for k in range(points):
    old.save(path, overwrite=True)
    child = os.fork()
    if child == 0:
        new.save(path, overwrite=True)
        os._exit(0)
    time.sleep(1.1 * whole * k / points)
    os.kill(child, signal.SIGKILL)
    os.waitpid(child, 0)
    held = list(Project.open(path))
    assert held in (['A'], ['A', 'B']), held
    seen['new' if len(held) == 2 else 'old'] += 1
old.save(path, overwrite=True)
print('left', os.listdir(os.path.dirname(path)))
print('seen', seen['old'], seen['new'])
'''


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='the kills are of forked children')
@pytest.mark.parametrize('ending', FORMATS)
def test_a_save_killed_at_any_point_leaves_a_whole_file(ending, tmp_path):
    path = tmp_path / f'T{ending}'
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ran = subprocess.run([sys.executable, '-W', 'ignore', '-c', KILLS, str(path), '16', root],
                         capture_output=True, text=True, timeout=300, check=False)
    assert ran.returncode == 0, ran.stderr[-2000:]
    said = dict(line.split(' ', 1) for line in ran.stdout.splitlines())
    # and what the killed ones left was cleaned by the next
    assert said['left'] == f"['T{ending}']"
    old, new = map(int, said['seen'].split())
    assert old + new == 16
    assert old


@pytest.mark.parametrize('ending', FORMATS)
def test_a_save_that_fails_leaves_the_old_file_and_nothing_beside_it(ending, tmp_path, monkeypatch):
    path = tmp_path / f'T{ending}'
    held = project('A')
    held.save(path)
    was = path.read_bytes()
    held.add('B', recording())
    monkeypatch.setattr(atomic.os, 'replace', lambda *_: (_ for _ in ()).throw(OSError(28, 'full')))
    with pytest.raises(OSError, match='full'):
        held.save(path)
    assert path.read_bytes() == was
    assert os.listdir(tmp_path) == [path.name]


@pytest.mark.parametrize('ending', FORMATS)
def test_the_file_is_on_the_disk_before_its_name_points_at_it(ending, tmp_path, monkeypatch):
    done = []
    sync, replace = os.fsync, os.replace
    monkeypatch.setattr(atomic.os, 'fsync', lambda fd: (done.append('flushed'), sync(fd)))
    monkeypatch.setattr(atomic.os, 'replace', lambda a, b: (done.append('named'), replace(a, b)))
    project('A').save(tmp_path / f'T{ending}')
    assert done.index('flushed') < done.index('named')


def test_a_partial_file_is_cleaned_by_an_open_and_said(tmp_path):
    path = tmp_path / 'T.hforge'
    project('A').save(path)
    (tmp_path / '.T.hforge.99999999.partial').write_bytes(b'x' * 1000)
    (tmp_path / '.Other.hforge.99999999.partial').write_bytes(b'x')
    with pytest.warns(ImportNote, match='1 earlier save of T.hforge was stopped before the end'):
        opened = Project.open(path)
    assert opened.file_notes
    assert sorted(os.listdir(tmp_path)) == ['.Other.hforge.99999999.partial', 'T.hforge']
    assert Project.open(path).file_notes == []


def test_a_partial_file_still_being_written_is_left_alone(tmp_path):
    path = tmp_path / 'T.hforge'
    project('A').save(path)
    running = tmp_path / f'.T.hforge.{os.getppid()}.partial'
    elsewhere = tmp_path / '.T.hforge.00000000.7-1.partial'
    running.write_bytes(b'x')
    elsewhere.write_bytes(b'x')
    with atomic.replacing(path) as mine:
        with open(mine, 'wb') as f:
            f.write(path.read_bytes())
        assert atomic.clean(path) == []
        assert os.path.exists(mine)
    assert elsewhere.exists()
    assert running.exists()
    os.utime(elsewhere, (0, 0))
    assert atomic.clean(path)
    assert not elsewhere.exists()


@pytest.mark.skipif(os.name == 'nt', reason='links and modes are of POSIX')
def test_a_link_stays_and_the_file_keeps_who_may_read_it(tmp_path):
    real, link = tmp_path / 'real.hforge', tmp_path / 'link.hforge'
    project('A').save(real)
    os.chmod(real, 0o600)
    link.symlink_to(real)
    project('A', 'B').save(link)
    assert link.is_symlink()
    assert list(Project.open(real)) == ['A', 'B']
    assert real.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('ending', FORMATS)
def test_a_file_changed_since_it_was_opened_is_not_written_over(ending, tmp_path):
    path = tmp_path / f'T{ending}'
    project('A').save(path)
    one, two = Project.open(path), Project.open(path)
    one.add('From one', recording())
    two.add('From two', recording())
    one.save(path)
    was = path.read_bytes()
    with pytest.raises(atomic.FileChanged, match='was changed by another window of this program'):
        two.save(path)
    assert path.read_bytes() == was
    # each of the three ways on, and each is on record
    two.save(tmp_path / f'Two{ending}')
    assert 'under another name' in two.journal[-2]
    with pytest.raises(atomic.FileChanged):
        two.save(path)
    two.save(path, overwrite=True)
    assert 'saved on purpose over' in two.journal[-2]
    assert 'From two' in Project.open(path)
    two.save(path)
    with pytest.raises(atomic.FileChanged):
        one.save(path)


def test_a_file_only_touched_or_gone_is_saved_as_before(tmp_path):
    path = tmp_path / 'T.hforge'
    held = project('A')
    held.save(path)
    os.utime(path, (1e9, 1e9))
    held.save(path)
    path.unlink()
    held.save(path)
    assert path.exists()


def test_a_file_too_large_to_hash_is_told_by_its_time_and_size(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic, 'HASHED_TO_BYTES', 10)
    path = tmp_path / 'T.hforge'
    held = project('A')
    held.save(path)
    held.save(path)
    os.utime(path, (1e9, 1e9))
    with pytest.raises(atomic.FileChanged):
        held.save(path)


def test_a_file_that_changes_while_the_save_runs_is_not_written_over(tmp_path, monkeypatch):
    path = tmp_path / 'T.hforge'
    held = project('A')
    held.save(path)
    write = Project._write

    def slow(self, *args, **kwargs):
        (tmp_path / 'other').write_bytes(b'theirs')
        os.replace(tmp_path / 'other', path)
        write(self, *args, **kwargs)

    monkeypatch.setattr(Project, '_write', slow)
    with pytest.raises(atomic.FileChanged):
        held.save(path)
    assert path.read_bytes() == b'theirs'
    assert os.listdir(tmp_path) == ['T.hforge']


def test_two_first_saves_to_one_path_at_once_keep_the_first(tmp_path):
    path = tmp_path / 'T.hforge'
    pair = project('A', samples=200000), project('B', samples=200000)
    start = threading.Barrier(2)

    def save(each):
        start.wait()
        try:
            return each.save(path)
        except atomic.FileChanged as changed:
            return changed

    with ThreadPoolExecutor(2) as pool:
        said = list(pool.map(save, pair))
    held = list(Project.open(path))
    won = next(k for k, name in enumerate('AB') if held == [name])
    assert said[won] == str(path)
    # the other was told, unless the first was whole before it asked
    assert isinstance(said[1 - won], atomic.FileChanged)


def test_a_copy_leaves_the_project_with_its_own_file(tmp_path):
    held = project('A')
    held.save(tmp_path / 'T.hforge')
    known = dict(held._known_files)
    held.save_copy(tmp_path / 'copy')
    held.save_copy(tmp_path / 'copy')
    assert held.file == str(tmp_path / 'T.hforge')
    assert held._known_files == known
    assert list(Project.open(tmp_path / 'copy.hforge')) == ['A']


def test_the_first_save_of_a_file_without_an_id_is_a_change_to_another_window(tmp_path):
    path = str(tmp_path / 'T.hforge')
    project('A').save(path)         # as a script writes it, or a version from before ids
    one, two = projects.open_file({'path': path}), projects.open_file({'path': path})
    projects.save(one, {})
    with pytest.raises(ProtocolError) as refused:
        projects.save(two, {})
    assert refused.value.reason == 'file_changed'
    assert Project.open(path).identity == one.project.identity != two.project.identity


def test_the_service_refuses_with_who_when_and_the_choices(tmp_path):
    path = str(tmp_path / 'T.hforge')
    project('A').save(path)
    projects.save(projects.open_file({'path': path}), {})       # the file has an id from here on
    one, two = projects.open_file({'path': path}), projects.open_file({'path': path})
    projects.save(one, {})
    projects.save(two, {})          # what is there is the same, byte for byte or not
    one.project.add('B', recording())
    with contextlib.suppress(ProtocolError):
        projects.save(one, {})
    three = projects.open_file({'path': path})
    three.project.add('C', recording())
    projects.save(three, {})
    with pytest.raises(ProtocolError) as refused:
        projects.save(one, {})
    assert refused.value.reason == 'file_changed'
    assert refused.value.detail['saved_by'] == 'another window of this program'
    assert refused.value.detail['saved_at']
    assert refused.value.detail['choices'] == ['save_as', 'open_again', 'overwrite']
    again = projects.open_file({'path': path})
    projects.opened_again(one, again)
    assert 'opened again' in again.project.journal[0]
    projects.save(one, {'overwrite': True})
    assert 'B' in Project.open(path)


def test_an_uninterrupted_save_writes_what_it_always_did(tmp_path):
    """The bytes of the file are those the writer gives with nothing round it."""
    from hertzforge.io import native

    held = project('A', 'B')
    held.save(tmp_path / 'T.hforge')
    with h5py.File(tmp_path / 'plain', 'w') as f:
        native.save_test_into(f, held.name, dict(held), object_groups=held.object_groups,
                              provenance=held.provenance, data_index=held.data_index.records())
    assert (tmp_path / 'T.hforge').read_bytes() == (tmp_path / 'plain').read_bytes()


@pytest.mark.parametrize('name', ['Mount Z axis', 'Run 3 -6 dB'])
@pytest.mark.parametrize('ending', FORMATS)
def test_a_projects_file_name_does_not_become_its_runs_identity(ending, name, tmp_path):
    held = project('A')
    held.save(tmp_path / f'{name}{ending}')
    assert held['A'].run_identity is None
    assert Project.open(tmp_path / f'{name}{ending}')['A'].run_identity is None


SAVES = '''
import sys, time
sys.path.insert(0, sys.argv[4])
from tests.test_atomic_saves import recording
from hertzforge import Project
from hertzforge.io import atomic
path, name, at = sys.argv[1], sys.argv[2], float(sys.argv[3])
held = Project.open(path)
held.add(name, recording(seed=1))
checked = atomic.check
def slowly(*args):
    checked(*args)
    time.sleep(0.05)
atomic.check = slowly
time.sleep(max(at - time.time(), 0))
try:
    held.save(path)
    print('saved')
except atomic.FileChanged as refused:
    print('refused', refused)
'''


def process(code, *args):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.Popen([sys.executable, '-W', 'ignore', '-c', code, *map(str, args), root],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_of_two_processes_that_save_at_once_one_is_told_it_did_not(tmp_path):
    path = tmp_path / 'T.hforge'
    for _ in range(4):
        project('A').save(path, overwrite=True)
        at = time.time() + 4.0
        two = [process(SAVES, path, name, at) for name in ('B', 'C')]
        told = {}
        for name, each in zip(('B', 'C'), two, strict=True):
            out, err = each.communicate(timeout=60)
            assert each.returncode == 0, err
            told[name] = out.strip()
        saved = [name for name, said in told.items() if said == 'saved']
        assert len(saved) == 1, told
        (other,) = set(told) - set(saved)
        assert 'nothing was written' in told[other]
        assert sorted(Project.open(path)) == ['A', *saved]
        assert os.listdir(tmp_path) == ['T.hforge']


HOLDS = '''
import sys, time
from hertzforge.io import atomic
with atomic.only_here(sys.argv[1]):
    print('held', flush=True)
    time.sleep(60)
'''


def test_a_save_waits_for_a_running_process_and_takes_over_from_one_that_ended(
        tmp_path, monkeypatch):
    path = str(tmp_path / 'T.hforge')
    project('A').save(path)
    holder = process(HOLDS, os.path.realpath(path))
    assert holder.stdout.readline().strip() == 'held'
    monkeypatch.setattr(atomic, 'LOCK_WAIT_S', 0.2)
    changed = project('A', 'B')
    with pytest.raises(atomic.FileBusy, match='this save did not happen') as busy:
        changed.save(path, overwrite=True)
    assert f'process {holder.pid}' in str(busy.value)
    assert list(Project.open(path)) == ['A']
    holder.kill()
    holder.wait(10)
    assert len(os.listdir(tmp_path)) == 2, 'its lock file is left'
    changed.save(path, overwrite=True)
    assert list(Project.open(path)) == ['A', 'B'] and os.listdir(tmp_path) == ['T.hforge']


def test_one_file_has_one_key_and_one_lock_however_it_is_spelled(tmp_path):
    """And two files have two, on whichever kind of disk this is."""
    (tmp_path / 'Runs').mkdir()
    (tmp_path / 'Link').symlink_to(tmp_path / 'Runs')
    for name in ('Café Straße.hforge', f'{"Long é" * 40}.hforge'[-160:]):
        file = tmp_path / 'Runs' / name
        file.write_bytes(b'1')
        for folder in ('Runs', 'RUNS', 'Link'):
            for said in (name, name.upper(), name.casefold(), unicodedata.normalize('NFD', name)):
                other = tmp_path / folder / said
                one = other.exists() and os.path.samefile(file, other)
                assert (atomic.key_of(other) == atomic.key_of(file)) == one, (folder, said)
                if one:
                    with atomic.only_here(str(file)):
                        assert atomic._taken(atomic._lock_of(str(other))) is None


class OnWindows:
    """`os` with the name Windows gives it, and the rest as it is here."""

    name = 'nt'

    def __getattr__(self, name):
        return getattr(os, name)


class Kernel:
    """The calls a process is asked about with, where `codes` are the exit codes of the processes
    there are and `error` is what the system says of any other."""

    def __init__(self, codes, error=87):
        self.codes, self.error, self.held = codes, error, []

    def OpenProcess(self, _rights, _inherit, process):
        if process >= 2**32:
            raise ctypes.ArgumentError('int too long to convert')
        if process not in self.codes:
            return 0
        self.held.append(process)
        return process

    def GetLastError(self):
        return self.error

    def GetExitCodeProcess(self, handle, code):
        code._obj.value = self.codes[handle]
        return 1

    def CloseHandle(self, handle):
        self.held.remove(handle)


def test_a_process_is_asked_about_on_windows_and_not_taken_for_ended(tmp_path, monkeypatch):
    kernel = Kernel({41: 259, 42: 0})
    monkeypatch.setattr(ctypes, 'windll', type('', (), {'kernel32': kernel})(), raising=False)
    names = {process: tmp_path / f'.T.hforge.{process}.partial' for process in (41, 42, 43, 2**32)}
    for each in names.values():
        each.write_bytes(b'x')
    with monkeypatch.context() as patch:
        patch.setattr(atomic, 'os', OnWindows())
        assert atomic.running(os.getpid())
        assert [atomic.running(each) for each in names] == [True, False, False, False]
        assert len(atomic.clean(tmp_path / 'T.hforge')) == 1
        kernel.error = 5                               # another user's, which cannot be asked
        assert atomic.running(43)
    assert not kernel.held
    assert os.listdir(tmp_path) == [names[41].name]


def test_the_process_that_holds_a_lock_is_read_without_reaching_the_locked_byte(
        tmp_path, monkeypatch):
    """Windows refuses a read that takes in the byte `_locked` locks, 1024 bytes in."""
    class Read(io.FileIO):
        def readinto(self, into):
            if self.tell() + len(into) > 1024:
                raise PermissionError(13, 'Permission denied')
            return super().readinto(into)

        def read(self, size=-1):
            if size < 0 or self.tell() + size > 1024:
                raise PermissionError(13, 'Permission denied')
            return super().read(size)

    def opened(path, mode='r', buffering=-1, encoding=None):
        raw = Read(path, 'r')
        if not buffering:
            return raw
        held = io.BufferedReader(raw)
        return held if 'b' in mode else io.TextIOWrapper(held, encoding=encoding)

    path = str(tmp_path / 'T.hforge')
    monkeypatch.setattr(atomic, 'LOCK_WAIT_S', 0.05)
    with atomic.only_here(path):
        monkeypatch.setattr(atomic, 'open', opened, raising=False)
        with pytest.raises(atomic.FileBusy, match=rf'\(process {os.getpid()}\)'), \
                atomic.only_here(path):
            raise AssertionError('the lock was taken')


def test_a_name_is_folded_a_letter_at_a_time_on_windows(monkeypatch):
    """There `ß` and `ss` are two names on one disk, and a folder may tell letter case apart, whose
    answer the end of the key does not undo."""
    class Paths:
        realpath, sep = staticmethod(str), '/'
        normcase = staticmethod(ntpath.normcase)

        def __getattr__(self, name):
            return getattr(os.path, name)

    def same(there, other, _usual):
        return there.startswith('/one') and there.lower() == other.lower()

    windows = OnWindows()
    windows.path, windows.sep = Paths(), '/'
    monkeypatch.setattr(atomic, 'os', windows)
    monkeypatch.setattr(atomic, '_is_one', same)
    assert atomic.key_of('/one/CAFÉ') == atomic.key_of('/one/café')
    assert atomic.key_of('/one/STRAßE') == atomic.key_of('/one/straße')
    assert atomic.key_of('/one/straße') != atomic.key_of('/one/STRASSE')
    assert atomic.key_of('/two/Run') != atomic.key_of('/two/run')


@pytest.mark.parametrize('tells_apart', [True, False])
def test_two_files_that_differ_in_case_have_two_keys_where_the_disk_tells_them_apart(
        tells_apart, monkeypatch):
    def stat(path, **_how):                            # pytest asks too, of a test that failed
        said = str(path) if tells_apart else unicodedata.normalize('NFC', str(path)).casefold()
        if said not in there:
            raise FileNotFoundError(path)
        return os.stat_result((0, there.index(said), 1, 1, 0, 0, 0, 0, 0, 0))

    there = ['/disk', '/disk/Run', '/disk/run'] if tells_apart else ['/disk', '/disk/run']
    monkeypatch.setattr(atomic.os, 'stat', stat)
    monkeypatch.setattr(atomic.os.path, 'realpath', str)
    assert (atomic.key_of('/disk/Run') == atomic.key_of('/disk/run')) != tells_apart


def test_a_partial_file_being_written_stays_when_its_folder_is_spelled_otherwise(tmp_path):
    (tmp_path / 'Runs').mkdir()
    with atomic.replacing(tmp_path / 'Runs' / 'a.bin') as partial:
        with open(partial, 'wb') as file:
            file.write(b'1')
        atomic.clean(tmp_path / 'RUNS' / 'a.bin')
    assert (tmp_path / 'Runs' / 'a.bin').read_bytes() == b'1'


def refusing(call, times, of=lambda *_: True):
    """`call`, refused `times` times as Windows refuses a file that another program has open."""
    left = [times]

    def asked(*args, **kwargs):
        if left[0] and of(*args):
            left[0] -= 1
            raise PermissionError(13, 'Access is denied', args[0])
        return call(*args, **kwargs)
    return asked


def test_a_save_waits_for_a_program_that_has_the_file_open(tmp_path, monkeypatch):
    path = str(tmp_path / 'T.hforge')
    project('A').save(path)
    changed = project('A', 'B')
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(atomic.os, 'replace', refusing(os.replace, 3))
    changed.save(path, overwrite=True)
    assert list(Project.open(path)) == ['A', 'B'] and os.listdir(tmp_path) == ['T.hforge']


def test_a_save_over_a_file_that_stays_open_is_refused_and_leaves_it(tmp_path, monkeypatch):
    path = str(tmp_path / 'T.hforge')
    project('A').save(path)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.05)
    monkeypatch.setattr(atomic.os, 'replace', refusing(os.replace, 10**6))
    with pytest.raises(PermissionError):
        project('A', 'B').save(path, overwrite=True)
    assert list(Project.open(path)) == ['A'] and os.listdir(tmp_path) == ['T.hforge']


def test_a_lock_that_another_process_is_removing_is_taken_once_it_is_gone(tmp_path, monkeypatch):
    lock = str(tmp_path / '.T.hforge.lock')
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(atomic.os, 'open', refusing(os.open, 3, lambda path, *_: path == lock))
    file = atomic._taken(lock)
    assert file is not None and os.path.exists(lock)
    atomic._let_go(lock, file)
    assert not os.listdir(tmp_path)


@pytest.mark.parametrize('wait', [0.0, 30.0])
def test_a_lock_refused_while_it_is_there_and_gone_when_it_is_read_is_made_anew(
        wait, tmp_path, monkeypatch):
    lock = str(tmp_path / '.T.hforge.lock')
    really, asked = os.open, []

    def going(path, flags, *mode):
        if path == lock:
            asked.append(flags)
            if len(asked) == 1:
                raise PermissionError(13, 'Access is denied', path)
            if len(asked) == 2:
                os.remove(path)
        return really(path, flags, *mode)

    (tmp_path / '.T.hforge.lock').write_bytes(b'')
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', wait)
    monkeypatch.setattr(atomic.os, 'open', going)
    file = atomic._taken(lock)
    assert file is not None and os.path.samestat(os.fstat(file), os.stat(lock))
    assert len(asked) == 3 and not asked[1] & os.O_CREAT
    atomic._let_go(lock, file)
    assert not os.listdir(tmp_path)


def test_a_lock_refused_for_a_moment_however_it_is_opened_is_taken_and_cleaned(
        tmp_path, monkeypatch):
    path = str(tmp_path / 'T.hforge')
    lock = atomic._lock_of(path)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    for take in (lambda: atomic._let_go(lock, atomic._taken(lock)), lambda: atomic.clean(path)):
        with open(lock, 'wb'):
            pass
        with monkeypatch.context() as patch:
            patch.setattr(atomic.os, 'open', refusing(os.open, 4, lambda each, *_: each == lock))
            take()
        assert not os.listdir(tmp_path)


@pytest.mark.parametrize('there', [True, False])
@pytest.mark.parametrize('wait', [0.0, 0.05])
def test_a_lock_refused_for_good_is_refused_before_the_wait_for_another_save(
        there, wait, tmp_path, monkeypatch):
    """An unreadable lock of another user, and a folder this user may not write in."""
    path = str(tmp_path / 'T.hforge')
    lock = atomic._lock_of(path)
    if there:
        with open(lock, 'wb'):
            pass
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', wait)
    monkeypatch.setattr(atomic, 'LOCK_WAIT_S', 120.0)
    monkeypatch.setattr(atomic.os, 'open', refusing(
        os.open, 10**6, lambda each, flags, *_: each == lock and (there or flags & os.O_CREAT)))
    slept = []
    monkeypatch.setattr(atomic, 'time', SimpleNamespace(
        monotonic=lambda: sum(slept), sleep=slept.append))
    with pytest.raises(PermissionError), atomic.only_here(path):
        raise AssertionError('the lock was taken')
    assert atomic.clean(path) == []
    assert sum(slept) < 1.0, 'it waited as for another save'
    assert os.listdir(tmp_path) == ([os.path.basename(lock)] if there else [])


def test_another_users_lock_that_can_be_read_holds_a_save_back(tmp_path, monkeypatch):
    path = str(tmp_path / 'T.hforge')
    lock = atomic._lock_of(path)
    theirs = atomic._taken(lock)
    monkeypatch.setattr(atomic, 'LOCK_WAIT_S', 0.1)
    monkeypatch.setattr(atomic.os, 'open', refusing(
        os.open, 10**6, lambda each, flags, *_: each == lock and flags & os.O_CREAT))
    with pytest.raises(atomic.FileBusy), atomic.only_here(path):
        raise AssertionError('the lock was taken')
    os.close(theirs)                                   # as when their process ends
    with atomic.only_here(path):
        assert atomic._taken(lock) is None
    assert not os.listdir(tmp_path)
