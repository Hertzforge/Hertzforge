"""The digest of what saving an object would write: what it depends on, and what it costs."""

import contextlib
import hashlib
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import h5py
import numpy as np
import pytest

from hertzforge import TimeHistory
from hertzforge.core.environment import content_hash
from hertzforge.core.fingerprint import compare, take
from hertzforge.io import native


def history(values):
    values = np.atleast_2d(values)
    return TimeHistory(np.arange(values.shape[1]) / 1000.0, values,
                       response_dof=[f'{k + 1}Z+' for k in range(len(values))],
                       ordinate_dim='acceleration', ordinate_unit='m/s**2')


@pytest.mark.parametrize('options', [{'legacy': '1.25'}, {'precision': 3},
                                     {'floatmode': 'fixed'}])
def test_a_digest_does_not_follow_how_numpy_prints(options):
    """A numpy that prints a scalar in another way would otherwise make every recorded object
    read as changed."""
    obj = history(np.arange(10.0))
    was = content_hash(obj)
    with np.printoptions(**options):
        assert content_hash(obj) == was


def test_the_text_of_a_scalar_is_the_one_digests_were_made_with():
    """Digests are held in saved files, so the text is fixed: numpy 2's own."""
    for value, text in (
            (np.float64(1.0), 'np.float64(1.0)'), (np.float64(0.1), 'np.float64(0.1)'),
            (np.float64(1e16), 'np.float64(1e+16)'), (np.float64(-2.5e-5), 'np.float64(-2.5e-05)'),
            (np.float64(123456.0), 'np.float64(123456.0)'), (np.float64('nan'), 'np.float64(nan)'),
            (np.float64('-inf'), 'np.float64(-inf)'), (np.float64(-0.0), 'np.float64(-0.0)'),
            (np.float32(2.5e7), 'np.float32(2.5e+07)'), (np.float32(0.1), 'np.float32(0.1)'),
            (np.int64(-4), 'np.int64(-4)'), (np.uint8(3), 'np.uint8(3)'),
            (np.True_, 'np.True_'), (np.str_("a'"), 'np.str_("a\'")'),
            (np.bytes_(b'a'), "np.bytes_(b'a')"), ('x', "'x'"), (3, '3')):
        assert native._scalar_text(value) == text


def test_many_threads_hash_one_object():
    """HDF5 opens no two files in memory of one name at once."""
    obj = history(np.random.default_rng(0).normal(size=5000))
    was, recorded = take(obj, 'Run')
    with ThreadPoolExecutor(32) as pool:
        assert set(pool.map(lambda _: content_hash(obj), range(200))) == {was}
        assert {each[0] for each in pool.map(lambda _: take(obj, 'Run'), range(64))} == {was}
        assert {each['verdict'] for each in pool.map(lambda _: compare(recorded, obj), range(64))
                } == {'within_tolerance'}


@pytest.mark.parametrize('values', [
    np.random.default_rng(1).normal(size=(3, 200_000)),
    np.random.default_rng(1).normal(size=(200_000, 3)).T,       # held a column at a time
    np.random.default_rng(1).normal(size=(2, 200_000)).astype(np.float32)])
def test_a_large_array_hashes_as_the_file_holding_it_does(values, monkeypatch):
    """It is read in pieces from where it is, and digests made from a whole copy still hold."""
    obj = history(values)
    monkeypatch.setattr(native, 'HASH_BYTES', 10_000)
    in_pieces = content_hash(obj)
    monkeypatch.setattr(native, 'BESIDE_FROM_BYTES', 2**60)
    assert content_hash(obj) == in_pieces


def test_pieces_are_the_array_in_order():
    for array in (np.arange(24.0).reshape(2, 3, 4), np.arange(24.0).reshape(2, 3, 4).T,
                  np.arange(7), np.array(5.0), np.zeros((0, 3))):
        for most in (8, 24, 100, 10_000):
            joined = b''.join(piece.tobytes() for piece in native.blocks(array, most))
            assert joined == array.tobytes()


def test_a_large_history_is_not_copied_to_be_hashed_or_compared():
    obj = history(np.random.default_rng(0).normal(size=4_000_000))
    size = obj.ordinate.nbytes
    recorded = take(obj, 'Run')[1]
    for each in (lambda: content_hash(obj), lambda: take(obj, 'Run'),
                 lambda: compare(recorded, obj), lambda: compare(recorded, obj, held=obj)):
        tracemalloc.start()
        each()
        most = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert most < size


def test_saving_is_not_changed_by_a_hash_that_failed(tmp_path):
    """The arrays are kept beside the file only while an object is being hashed."""
    with contextlib.suppress(Exception), native.as_saved(object()):
        pass
    assert native._beside.get() is None
    obj = history(np.arange(300_000.0))
    with h5py.File(tmp_path / 'one.h5', 'w') as f:
        native.save_into(obj, f)
        assert hashlib.sha256(f['data/ordinate'][()].tobytes()).digest() == \
            hashlib.sha256(obj.ordinate.tobytes()).digest()
