"""The article model in both languages: each writes models the other reads, with
the same hashes and the same numbers formed from them.

The Rust side is the `model_exchange` example of `hertzforge-article-model`. The
two share the format and the golden models and no code."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from test_client_sim import EXE, ROOT, _cargo_target

from hertzforge.io import article_model as am
from hertzforge.io.article_model_convert import from_plant_file

GOLDEN = ROOT / 'schema' / 'golden'
EXAMPLE = 'model_exchange'


def _binary(environ=os.environ) -> Path | None:
    """Where cargo builds the example, or None without cargo."""
    target = _cargo_target(environ)
    return None if target is None else target / 'debug' / 'examples' / f'{EXAMPLE}{EXE}'


#: a run builds the example again when it is out of date, and never from nothing
BINARY = _binary()


pytestmark = [
    pytest.mark.skipif(shutil.which('cargo') is None, reason='no cargo, so no Rust side'),
    pytest.mark.skipif(BINARY is None or not BINARY.is_file(),
                       reason=f'no {EXAMPLE} example (cargo build -p hertzforge-article-model '
                              f'--example {EXAMPLE})')]


@pytest.fixture(scope='module', autouse=True)
def built() -> None:
    """The example as the checkout has it now, built once for every test here."""
    done = subprocess.run(['cargo', 'build', '--quiet', '--locked', '-p',
                           'hertzforge-article-model', '--example', EXAMPLE], cwd=ROOT,
                          capture_output=True, text=True, check=False, timeout=600)
    assert done.returncode == 0, done.stderr


def _rust(*args) -> dict:
    done = subprocess.run([str(BINARY), *map(str, args)], cwd=ROOT,
                          capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _agrees(said: dict, model: am.ArticleModel) -> None:
    """What the Rust side printed is what this side forms: the same names and
    records, and every number within 1 part in 10^12 of its line's largest."""
    assert said['content_hash'] == model.content_hash
    assert said['binary_sha256'] == model.header['binary']['sha256']
    assert said['highest_level'] == model.highest_level()
    assert [level['level'] for level in said['levels']] == model.random_levels

    def same(theirs, ours):
        assert np.array_equal(np.isnan(theirs), np.isnan(ours))
        axes = tuple(range(1, ours.ndim))
        size = np.max(np.abs(np.nan_to_num(ours)), axis=axes, keepdims=True)
        assert (np.nan_to_num(np.abs(theirs - ours)) <= 1e-12 * size).all()

    def complex_like(flat, ours):
        parts = np.array(flat, dtype=float).reshape(-1, 2)
        return (parts[:, 0] + 1j * parts[:, 1]).reshape(ours.shape)

    def by_gauge(theirs, ours):
        # a list by gauge, None for one with no autospectrum; lines come first here
        ours = np.moveaxis(ours, 1, 0)
        return np.moveaxis(np.array([np.full(one.shape, np.nan) if told is None
                                     else np.reshape(told, one.shape)
                                     for told, one in zip(theirs, ours, strict=True)]), 0, 1)

    for told in said['levels']:
        level = told['level']
        formed = model.response(level)
        assert told['reached_db'] == model.overall_db(level)
        assert np.array_equal(np.reshape(told['source'], formed.source.shape), formed.source)
        same(complex_like(told['frf'], formed.frf), formed.frf)
        controlled = model.controlled_response(level)
        same(complex_like(told['controlled'], controlled), controlled)
        for name in ('multiple_coherence', 'ordinary_coherence'):
            ours = getattr(model, name)(level)
            same(by_gauge(told[name], ours), ours)


@pytest.fixture(scope='module')
def softening(tmp_path_factory) -> Path:
    """A model this side writes: a structure whose first mode softens, at three
    levels, two drives and three gauges."""
    folder = tmp_path_factory.mktemp('softening')
    (folder / 'structure.json').write_text(json.dumps({
        'kind': 'modal',
        'outputs': [{'dof': f'{k}Z+', 'quantity': 'acceleration', 'unit': 'g'}
                    for k in (101, 102, 103)],
        'drives': [{'dof': '1Z+', 'unit': 'V'}, {'dof': '2Z+', 'unit': 'V'}],
        'modes': [{'f_hz': 60.0, 'q': 12.0, 'drive_shape': [2.0, 1.0],
                   'output_shape': [0.5, 0.7, -0.4]},
                  {'f_hz': 140.0, 'q': 20.0, 'drive_shape': [1.0, -1.5],
                   'output_shape': [0.6, -0.3, 0.5]}],
        'discretization': {'kind': 'fitted', 'band_hz': 200.0},
        'softening': {'modes': [0], 'reference_rms': [1e-4], 'fraction': 0.1}}))
    model = from_plant_file(folder / 'structure.json', folder / 'model', sample_rate=1024.0,
                            frame_length=1024, band_hz=(20, 200), levels=(-20, -10, 0),
                            reference_rms=2.0, measured_unix=1.8e9)
    peaks = [level['resonances'][0]['f_hz'] for level in model.levels]
    assert peaks[0] > peaks[1] > peaks[2]
    return folder / 'model'


def test_rust_reads_what_python_wrote(softening):
    said = _rust('read', softening)
    assert len(said['levels']) == 3
    _agrees(said, am.read(softening))


@pytest.mark.parametrize('name', ['softening', 'article_model', 'article_model_partial',
                                  'article_model_climb'])
def test_python_reads_what_rust_wrote(softening, tmp_path, name):
    said = _rust('write', softening if name == 'softening' else GOLDEN / name, tmp_path / 'model')
    _agrees(said, am.read(tmp_path / 'model'))


def test_rust_refuses_what_python_wrote_once_it_is_changed(softening, tmp_path):
    folder = shutil.copytree(softening, tmp_path / 'model')
    raw = bytearray((folder / 'model.bin').read_bytes())
    raw[100] ^= 1
    (folder / 'model.bin').write_bytes(raw)
    with pytest.raises(AssertionError, match=r'model.bin'):
        _rust('read', folder)
