"""A file that Windows refuses for a moment, while another process replaces or reads it, is asked
for again, and one refused for good is refused as it always was.

No other system refuses so. What is tested here is the refusal as Python gives it, a
PermissionError, put in the way of one call after another."""

from __future__ import annotations

import ast
import builtins
import os
from pathlib import Path

import h5py
import numpy as np
import pytest
import test_article_model_project
import test_reference_convert
import test_run_log
import test_table_coordinates
from test_atomic_saves import project, refusing

import hertzforge
from hertzforge import Project
from hertzforge.core import article_model as held_model
from hertzforge.core import data_index
from hertzforge.io import apart, article_model, atomic, drive_convert, reference_convert
from hertzforge.io.refusals import DamagedFile

SOURCE = Path(hertzforge.__file__).parent


@pytest.fixture
def patient(monkeypatch):
    """A wait as Windows has, long enough for a busy machine."""
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)


class Openings:
    """Every opening of the file at `path`, by `open` and by the HDF5 library, of which the one
    numbered `refused` is refused once."""

    def __init__(self, monkeypatch, path, refused):
        self.path, self.refused, self.count = str(path), refused, 0
        opened, library = builtins.open, h5py.File
        asked = self

        class File(library):
            def __init__(self, name, *args, **kwargs):
                asked.ask(name)
                super().__init__(name, *args, **kwargs)

        def reading(name, *args, **kwargs):
            self.ask(name)
            return opened(name, *args, **kwargs)

        monkeypatch.setattr(builtins, 'open', reading)
        monkeypatch.setattr(h5py, 'File', File)

    def ask(self, name):
        if str(name) == self.path:
            self.count += 1
            if self.count == self.refused:
                raise PermissionError(13, 'Permission denied', name)


@pytest.mark.parametrize('ending', ['.hforge', '.mat', '.h5'])
def test_a_project_opens_whichever_of_its_openings_is_refused_for_a_moment(
        ending, tmp_path, monkeypatch, patient):
    path = tmp_path / f'T{ending}'
    project('A').save(path)
    with monkeypatch.context() as patch:
        every = Openings(patch, path, 0)
        Project.open(path)
    assert every.count >= 2
    for k in range(1, every.count + 1):
        apart._checked.clear()
        with monkeypatch.context() as patch:
            Openings(patch, path, k)
            assert list(Project.open(path)) == ['A'], k


def test_a_file_refused_as_it_is_checked_is_not_read_unchecked(tmp_path, monkeypatch):
    path = tmp_path / 'T.hforge'
    project('A').save(path)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.0)
    monkeypatch.setattr(apart, 'open', refusing(open, 1), raising=False)
    with pytest.raises(PermissionError):
        apart.open_hdf5(path)
    apart.open_hdf5(path).close()


def test_a_file_no_one_may_read_one_that_is_gone_and_one_that_is_damaged_are_told_as_before(
        tmp_path, monkeypatch):
    path = tmp_path / 'T.hforge'
    project('A').save(path)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.05)
    for module in (atomic, apart):
        monkeypatch.setattr(module, 'open', refusing(open, 10**6), raising=False)
    with pytest.raises(PermissionError):
        Project.open(path)
    monkeypatch.undo()
    # neither of these is waited for
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(atomic.time, 'sleep', lambda _s: pytest.fail('it waited'))
    with pytest.raises(FileNotFoundError):
        Project.open(tmp_path / 'none.hforge')
    whole = path.read_bytes()
    path.write_bytes(whole[:len(whole) // 2])
    with pytest.raises(DamagedFile):
        Project.open(path)
    # nor is a folder, which Windows refuses to open as a file
    monkeypatch.setattr(apart, 'open', refusing(open, 10**6), raising=False)
    apart.check(tmp_path)


@pytest.mark.skipif(os.name == 'nt', reason='Windows refuses for a moment')
def test_nothing_waits_where_the_system_refuses_only_for_good(monkeypatch):
    asked = []

    def call():
        asked.append(1)
        raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr(atomic.time, 'sleep', lambda _s: pytest.fail('it waited'))
    with pytest.raises(PermissionError):
        atomic.once_free(call)
    assert len(asked) == 1


def a_drive(folder):
    drive_convert.write(np.zeros((64, 1)), 1024.0, ['Drive 1'], source={}, out=folder / 'drive')
    drive_convert._rewrite_sidecar(str(folder / 'drive'), {'rate_hz': 1.0})
    return 'drive/drive.bin', 'drive/drive.json'


def a_reference_set(folder):
    drive_convert._write_reference(str(folder), np.zeros((64, 1)), 1024.0, [], None, {}, [], [],
                                   None)
    return drive_convert.REFERENCE_BINARY_FILE, drive_convert.REFERENCE_SIDECAR_FILE


def a_reference(folder):
    reference_convert.write(reference_convert.read(test_reference_convert.GEN.OUT), folder)
    return reference_convert.BINARY_FILE, reference_convert.SIDECAR_FILE


def a_model(folder):
    held_model.write(test_article_model_project.held(), folder / 'model')
    return 'model/model.bin', 'model/model.json'


def a_ledger(folder):
    article_model._put_file(str(folder / 'model.ledger.json'), b'{}')
    return ('model.ledger.json',)


def a_mirror(folder):
    (folder / 'share').mkdir()
    with test_run_log.new_log(folder, mirror=folder / 'share' / 'a.hflog') as log:
        assert log.mirror_problem == ''
    return 'a.hflog', 'share/a.hflog'


def a_table_reference(folder):
    geometry = test_table_coordinates._plate()
    record = test_table_coordinates._record(
        test_table_coordinates._motions(7), geometry, label='run 1', source='SIM')
    test_table_coordinates.derive_table_reference(
        [record], geometry, test_table_coordinates.motion_states('3dof', RZ='limited'),
        rigid_share=0.9, **test_table_coordinates.SAME).write(folder, df_hz=5.0, lines=64)
    return (reference_convert.BINARY_FILE, reference_convert.SIDECAR_FILE,
            test_table_coordinates.GEOMETRY_FILE)


@pytest.mark.parametrize('write', [a_drive, a_reference_set, a_reference, a_model, a_ledger,
                                   a_mirror, a_table_reference])
def test_every_file_put_in_place_waits_for_a_program_that_has_the_old_one(
        write, tmp_path, monkeypatch, patient):
    replace, refused = os.replace, set()

    def once(source, target):
        if (source, target) not in refused:
            refused.add((source, target))
            raise PermissionError(13, 'Access is denied', source, None, target)
        replace(source, target)

    monkeypatch.setattr(os, 'replace', once)
    names = write(tmp_path)
    assert refused
    assert sorted(each.relative_to(tmp_path).as_posix() for each in tmp_path.rglob('*')
                  if each.is_file()) == sorted(names)


def test_no_file_is_renamed_without_waiting():
    """In any module, so that the next one written waits too."""
    plain = [f'{path.relative_to(SOURCE).as_posix()}:{node.lineno}'
             for path in sorted(SOURCE.rglob('*.py'))
             for node in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
             if isinstance(node, ast.Call) and ast.unparse(node.func) in ('os.replace', 'os.rename')]
    assert plain == []


def test_a_file_of_the_data_index_is_hashed_once_it_is_let_go(tmp_path, monkeypatch, patient):
    path = tmp_path / 'run.csv'
    path.write_bytes(b'1,2\n')
    said = data_index.digest(path)
    monkeypatch.setattr(data_index, 'open', refusing(open, 3), raising=False)
    assert data_index.digest(path) == said
