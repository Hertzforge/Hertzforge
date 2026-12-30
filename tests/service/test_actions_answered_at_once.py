"""What a selection can take (`project.actions`) is answered at once: beside a drawing,
a solve or a save that holds the project, and without a pass over a large model's DOFs.
A pick on a project with a model of millions of DOFs waited behind whatever held the
project, and then read every DOF string of every shape set in Python, so the table
beside the tree said it was asking for minutes."""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest
from work import Passed, lines

from hertzforge.core import fem
from hertzforge.core.geometry import Geometry
from hertzforge.core.shapes import ShapeSet
from hertzforge.project import Project
from hertzforge.service import projects
from hertzforge.service.server import Connection, Service

ALUMINUM = fem.Material('aluminum', youngs_modulus=70e9, density=2700, poissons_ratio=0.3)


class Counted(list):
    """A DOF list that counts the passes made over it."""

    passes = 0

    def __iter__(self):
        Counted.passes += 1
        return super().__iter__()


def _model(nodes_along: int, modes: int = 2) -> Project:
    """A model of solids with a material, its modes at every node, a test geometry,
    and modes at the test's nodes measured along Z alone, so the action table reads
    which nodes each set holds in fewer than three directions and whether the model's
    modes reach its solids. The nodes are a grid; a few bricks carry the material."""
    i, j, k = np.meshgrid(np.arange(nodes_along), np.arange(nodes_along), np.arange(2),
                          indexing='ij')
    xyz = np.column_stack([i.ravel(), j.ravel(), k.ravel()]).astype(float)
    count = len(xyz)
    ids = np.arange(1, count + 1)

    def at(a, b, c):
        return (a * nodes_along + b) * 2 + c + 1

    bricks = [[at(a, b, 0), at(a + 1, b, 0), at(a + 1, b + 1, 0), at(a, b + 1, 0),
               at(a, b, 1), at(a + 1, b, 1), at(a + 1, b + 1, 1), at(a, b + 1, 1)]
              for a, b in ((0, 0), (1, 1))]
    model = Geometry(ids, xyz, elem_type=[115] * len(bricks), elem_conn=bricks,
                     group_id=[1], group_name=['Block'], length_unit='m',
                     group_properties={1: fem.GroupProperties(ALUMINUM)})
    rng = np.random.default_rng(0)
    dofs = [f'{node}{axis}+' for node in ids for axis in 'XYZ']
    shapes = ShapeSet(np.linspace(10.0, 100.0, modes), np.full(modes, 0.01), dofs,
                      rng.standard_normal((modes, len(dofs))))
    test = Geometry(np.arange(101, 107), xyz[:6] + 0.25, length_unit='m')
    measured = ShapeSet([12.0, 50.0], [0.01, 0.01], [f'{n}Z+' for n in range(101, 107)],
                        rng.standard_normal((2, 6)))
    project = Project('Model')
    project.add('Model', model)
    project.add('Model Modes', shapes)
    project.add('Test Geometry', test)
    project.add('Test Modes', measured)
    project.link('Model', 'Model Modes')
    project.link('Test Geometry', 'Test Modes')
    return project


PICKS = (['Model'], ['Model Modes'], ['Test Geometry'], ['Test Modes'],
         ['Model', 'Test Geometry'], ['Model Modes', 'Test Modes'], ['Model', 'Model Modes'])


def _connection(project: Project, path, read_ahead: bool = True) -> tuple[Service, Connection]:
    project.save(path)
    service = Service()
    connection = Connection(service, None)
    asyncio.run(connection.project_request('project.open', {'path': str(path)}))
    if read_ahead:
        service.reader.submit(lambda: None).result()
    return service, connection


def _ask(connection: Connection, objects: list[str]) -> dict:
    return connection.project_request('project.actions', {'objects': objects, 'records': {}})


def test_a_pick_is_answered_while_the_project_and_both_workers_are_busy(tmp_path):
    service, connection = _connection(_model(4), tmp_path / 'model.hforge')
    release = threading.Event()

    async def picked_while_busy():
        # a save or a solve holds the project, and a drawing and a load hold the workers
        async with connection.project_lock:
            for _ in range(2):
                service.executor.submit(release.wait)
            try:
                return await asyncio.wait_for(_ask(connection, ['Model', 'Test Geometry']), 20)
            finally:
                release.set()

    try:
        answer = asyncio.run(picked_while_busy())
        current = answer['table']
        assert current['kinds'] == ['geometry', 'geometry']
        assert any(row['id'] == 'project.merge' and row['ready'] for row in current['rows'])
    finally:
        release.set()
        service.close()


def test_a_table_that_fails_while_the_project_is_held_is_read_again_once_it_is_free(
        tmp_path, monkeypatch):
    service, connection = _connection(_model(4), tmp_path / 'model.hforge')
    real, calls = projects.actions, []

    def changing_underneath(state, params):
        calls.append(params['objects'])
        if len(calls) == 1:
            raise RuntimeError('dictionary changed size during iteration')
        return real(state, params)

    monkeypatch.setattr(projects, 'actions', changing_underneath)

    async def picked_during_a_change():
        await connection.project_lock.acquire()
        asking = asyncio.ensure_future(_ask(connection, ['Model']))
        deadline = time.monotonic() + 20
        while not calls:
            if time.monotonic() > deadline:
                connection.project_lock.release()
                await asking
                raise AssertionError('the table was not read while the project was held')
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        waited = not asking.done()
        connection.project_lock.release()
        return waited, await asking

    try:
        waited, answer = asyncio.run(picked_during_a_change())
        assert waited, 'the table read again before the change holding the project was done'
        assert len(calls) == 2 and answer['table']['rows']
    finally:
        service.close()


def test_a_table_that_fails_on_a_free_project_says_why(tmp_path, monkeypatch):
    service, connection = _connection(_model(4), tmp_path / 'model.hforge')
    calls = []

    def broken(state, params):
        calls.append(1)
        raise RuntimeError('broken table')

    monkeypatch.setattr(projects, 'actions', broken)
    try:
        with pytest.raises(RuntimeError, match='broken table'):
            asyncio.run(_ask(connection, ['Model']))
        assert len(calls) == 1
    finally:
        service.close()


def test_after_the_read_ahead_no_pick_passes_over_a_sets_dofs(tmp_path):
    project = _model(4)
    service, connection = _connection(project, tmp_path / 'model.hforge')
    try:
        state = connection.project
        for name in ('Model Modes', 'Test Modes'):
            state.project[name].coordinate = Counted(state.project[name].coordinate)
        projects.read_ahead(state)
        assert Counted.passes, 'the read-ahead parses each set once'
        Counted.passes = 0
        for objects in PICKS:
            asyncio.run(_ask(connection, objects))
        assert Counted.passes == 0, f'the picks passed over a DOF list {Counted.passes} times'
        # what the table read from what the read-ahead kept: the model's modes reach its
        # solids, and the test's modes, measured along Z alone, are the set projected onto
        assert 'element_shapes' in projects.verbs_of(state.project, 'Model Modes')
        from hertzforge.core.correlate import partial_nodes

        assert partial_nodes(state.project['Test Modes']) == 6
        assert partial_nodes(state.project['Model Modes']) == 0
    finally:
        Counted.passes = 0
        service.close()


def test_a_pick_does_the_same_work_on_a_model_of_any_size(tmp_path):
    """Read in Python string by string, the first pick of the modes of a model of 2,160,000
    DOFs took 1.8 s, and every pick of its two sets together 0.4 s."""
    def picked(nodes_along):
        service, connection = _connection(_model(nodes_along),
                                          tmp_path / f'{nodes_along}.hforge')
        try:
            state = connection.project
            for name in ('Model Modes', 'Test Modes'):
                shapes = state.project[name]
                held, count, parsed = shapes._parsed_kept
                shapes._parsed_kept = (held, count, tuple(each.view(Passed) for each in parsed))
            Passed.passes, ran = 0, []
            for objects in PICKS:
                ran.append(lines(lambda objects=objects: projects.actions(
                    state, {'objects': objects, 'records': {}}))[0])
            return ran, Passed.passes
        finally:
            service.close()

    picked(4)                              # what a process works out once
    (few, once), (many, passes) = picked(4), picked(30)
    # what the drawing of so small a model asks differs by a few lines; its DOFs are 56 times as many
    assert all(b < 1.05 * a for a, b in zip(few, many, strict=True)), (few, many)
    # NumPy reads the DOFs once, in four calls, in each of the three picks that hold the model's
    # modes: whether they move its solids
    assert once == passes <= 3 * 4, f'the picks passed over the DOFs {passes} times'


def test_the_read_ahead_does_no_python_work_for_each_dof():
    """The first pick waits for it. Sorting the DOFs to count the nodes held in fewer than
    three directions took 0.47 s of a model of 2,160,000."""
    from hertzforge.core import correlate

    def read(nodes_along):
        state = projects.OpenProject.__new__(projects.OpenProject)
        state.project = _model(nodes_along)
        return lines(lambda: projects.read_ahead(state))[0]

    assert read(4) == read(30)
    with pytest.MonkeyPatch.context() as patch:
        for name in ('unique', 'sort', 'argsort', 'lexsort'):
            patch.delattr(np, name)
        assert correlate._fewer_than_three(np.repeat(np.arange(1, 5), 3), np.tile(range(3), 4)) == 0
