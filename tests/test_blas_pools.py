"""The threads BLAS works with are the whole process's: limits that overlap,
and what the fits of Infer Geometry and Infer Orientations ask for."""

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from hertzforge.core import blas_pools, fem, iterative_modes
from hertzforge.core import motion_geometry as mg


class Pool:
    """A BLAS library as `threadpoolctl` gives it."""

    user_api, internal_api = 'blas', 'openblas'

    def __init__(self, name, threads):
        self.filepath, self.num_threads = name, threads

    def set_num_threads(self, threads):
        self.num_threads = threads


@pytest.fixture
def pools(monkeypatch):
    """Two libraries of eight and six threads, on every platform."""
    loaded = [Pool('numpy', 8), Pool('scipy', 6)]
    monkeypatch.setattr(blas_pools, '_pools', lambda: loaded)
    monkeypatch.delenv('OPENBLAS_NUM_THREADS', raising=False)
    monkeypatch.setattr(fem.os, 'cpu_count', lambda: 8)
    return loaded


def counts(pools):
    return [pool.num_threads for pool in pools]


class Elsewhere:
    """A limit in force in another thread, until `end`."""

    def __init__(self, limit):
        self.begun, self.over = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self.run, args=(limit,), daemon=True)
        self.thread.start()
        assert self.begun.wait(10)

    def run(self, limit):
        with limit:
            self.begun.set()
            self.over.wait(10)

    def end(self):
        self.over.set()
        self.thread.join(10)
        assert not self.thread.is_alive()


def test_two_fits_that_overlap_keep_their_limit_and_give_the_threads_back(pools):
    first = Elsewhere(fem.blas_threads(1))
    second = Elsewhere(fem.blas_threads(1))
    first.end()
    assert counts(pools) == [1, 1], 'the second is still at work'
    second.end()
    assert counts(pools) == [8, 6]


@pytest.mark.parametrize('fit_ends_first', [True, False])
def test_a_large_solve_beside_a_fit_has_its_threads_when_the_fit_is_done(pools, fit_ends_first):
    solve = Elsewhere(fem.blas_threads())
    assert counts(pools) == [2, 2]
    fit = Elsewhere(fem.blas_threads(1))
    assert counts(pools) == [1, 1], 'the fewest of the two'
    if fit_ends_first:
        fit.end()
        assert counts(pools) == [2, 2]
        solve.end()
    else:
        solve.end()
        assert counts(pools) == [1, 1]
        fit.end()
    assert counts(pools) == [8, 6]


def test_a_solve_that_begins_during_a_fit_does_not_lift_its_limit(pools):
    fit = Elsewhere(fem.blas_threads(1))
    solve = Elsewhere(fem.blas_threads())
    assert counts(pools) == [1, 1]
    fit.end()
    assert counts(pools) == [2, 2]
    solve.end()
    assert counts(pools) == [8, 6]


def test_the_iterative_solve_has_every_core_inside_the_sparse_solve_and_not_beside_a_fit(pools):
    with fem.blas_threads():
        with iterative_modes._all_blas_threads():
            assert counts(pools) == [8, 8]
            fit = Elsewhere(fem.blas_threads(1))
            assert counts(pools) == [1, 1]
            fit.end()
            assert counts(pools) == [8, 8]
        assert counts(pools) == [2, 2]
    assert counts(pools) == [8, 6]


def test_a_library_loaded_during_a_limit_gets_its_own_count_back(pools):
    with fem.blas_threads(1):
        pools.append(Pool('late', 4))
        with fem.blas_threads(1):
            assert counts(pools) == [1, 1, 1]
    assert counts(pools) == [8, 6, 4]


FITS = {'six motions': (mg.fit_poses, '_started'), 'weak rotation': (mg.fit_weak, '_refine'),
        'orientations': (mg.fit_directions, '_turned_fit')}


@pytest.mark.parametrize('fit', FITS)
def test_a_fit_works_with_one_thread_and_gives_them_back_when_it_fails(monkeypatch, pools, fit):
    """The matrices of a fit are small, and OpenBLAS's threads wait on one
    another over them."""
    run, step = FITS[fit]
    seen = []

    def fails(*given, **named):
        seen.append(counts(pools))
        raise ArithmeticError('a fit that fails')

    monkeypatch.setattr(mg, step, fails)
    basis = np.linalg.qr(np.random.default_rng(0).standard_normal((15, 6)))[0]
    channels = [mg.Channel((f'{node}{axis}+', 'acceleration', None), node, 'XYZ'.index(axis), 1.0)
                for node in range(1, 6) for axis in 'XYZ']
    motion = SimpleNamespace(channels=channels, basis=basis, six=basis, weights=np.ones(6))
    with pytest.raises(ArithmeticError):
        run(motion)
    assert seen == [[1, 1]]
    assert counts(pools) == [8, 6]


def test_the_pools_found_are_the_ones_the_libraries_loaded():
    """Without the stand-ins: each pool threadpoolctl finds is held to one
    thread and given back."""
    before = counts(blas_pools._pools())
    if not before:
        pytest.skip('no BLAS pool that can be limited (Accelerate)')
    with blas_pools.held(1):
        assert set(counts(blas_pools._pools())) == {1}
    assert counts(blas_pools._pools()) == before
