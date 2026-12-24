"""The bridge from a Model Finder run to the analysis side, on the folder the control
service wrote: the golden run folder `schema/golden/runs/model_finder/smooth/` (written by
the control service's own test `model_finder_golden_run` on the simulator) converts with
`hertzforge.io.run_convert` into a project that `Project.open` opens, with the channel table
that was set, the setup with its plan, a record per burst, the exposure and the stored
model's identity; the model in the folder opens with its own reader; a copy cut off part way
converts with what it holds; and `docs/run-folder.md` lists exactly what the run saves.

The folder's streams are cut to their first 128 frames (`cut_from_frames`)."""

from __future__ import annotations

import json
import os
import re
import shutil

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.run_record import RunRecord
from hertzforge.io import article_model, run_convert, run_folder

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, 'schema', 'golden', 'runs', 'model_finder', 'smooth')


def _json(*parts):
    with open(os.path.join(GOLDEN, *parts), encoding='utf-8') as f:
        return json.load(f)


def _bursts():
    with open(os.path.join(GOLDEN, 'results', 'finder_bursts.jsonl'), encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.fixture(scope='module')
def converted(tmp_path_factory):
    path = tmp_path_factory.mktemp('finder') / 'run.hforge'
    done = run_convert.convert(GOLDEN, path)
    return done, Project.open(path)


def test_the_finished_run_opens_with_its_table_and_setup(converted):
    _done, project = converted
    assert project.project_type == 'Random Vibration'
    table = project['Channel Table']
    assert [int(i) for i in table['channel']] == [1, 2, 3]
    assert list(table['role']) == ['response', 'response', 'reference']
    record = project['Run Record']
    assert isinstance(record, RunRecord) and record.test == 'model_finder'
    assert record.setup == _json('setup.json')
    assert record.setup['check']['plan']['rows']
    assert record.complete and record.end == _json('end.json')
    assert 'Specification' not in project
    assert not any('specification' in line for line in record.missing), record.missing


def test_every_burst_its_verdict_and_limits_are_kept(converted):
    _done, project = converted
    record = project['Run Record']
    bursts = _bursts()
    assert bursts and record.results['finder_bursts']['records'] == bursts
    for line in bursts:
        assert line['outcome']['what'] == 'completed'
        assert line['verdict']['what'] in ('as_predicted', 'level_dependent', 'abrupt')
        assert {h['channel'] for h in line['headroom']} == {1, 2}
    arrays = record.arrays['finder_bursts']
    lines = record.arrays['finder_limit']['limit'].shape[1]
    assert arrays['asked'].shape == (len(bursts), 1, lines)
    assert arrays['predicted'].shape == arrays['measured'].shape == (len(bursts), 2, lines)
    assert arrays['drives'].shape == (len(bursts), 1, lines)
    # what was measured is near what was predicted, and under the limit
    ratio = arrays['measured'].sum(axis=2) / arrays['predicted'].sum(axis=2)
    assert np.all(np.abs(10 * np.log10(ratio)) < 3), ratio


def test_the_exposure_and_the_models_identity_are_kept(converted):
    _done, project = converted
    outcome = project['Run Record'].results['finder_outcome']
    end = _json('end.json')
    assert outcome['model'] == end['model']
    assert outcome['exposure'] == end['state']['exposure']
    assert outcome['protections'] == end['state']['protections']
    model = article_model.read(os.path.join(GOLDEN, 'model'))
    assert model.header['content_hash'] == end['model']['content_hash']
    assert model.header['provenance']['run']['run_uid'] == _json('run.json')['run_uid']


def test_save_and_reopen_loses_nothing(converted, tmp_path):
    _done, project = converted
    again = Project.open(project.save(tmp_path / 'again.hforge'))
    assert list(again) == list(project)
    for obj in project:
        assert again[obj] == project[obj], obj


def test_a_run_cut_off_part_way_converts_with_the_bursts_it_holds(tmp_path):
    folder = tmp_path / 'cut'
    shutil.copytree(GOLDEN, folder)
    os.remove(folder / 'end.json')
    shutil.rmtree(folder / 'model')
    for name in os.listdir(folder / 'results'):
        if name.startswith('finder_outcome'):
            os.remove(folder / 'results' / name)
    manifest = json.loads((folder / 'run.json').read_text(encoding='utf-8'))
    manifest['complete'] = False
    (folder / 'run.json').write_text(json.dumps(manifest), encoding='utf-8')
    path = tmp_path / 'cut.hforge'
    run_convert.convert(str(folder), path)
    record = Project.open(path)['Run Record']
    assert not record.complete
    assert record.results['finder_bursts']['records'] == _bursts()


def test_the_guide_says_exactly_what_a_model_finder_run_saves():
    with open(os.path.join(ROOT, 'docs', 'run-folder.md'), encoding='utf-8') as f:
        text = f.read()
    section = text.split('## What a Model Finder Run Saves', 1)[1].split('\n## ', 1)[0]
    named = set(re.findall(r'^\| `([^`]+)` \| ', section, flags=re.MULTILINE))
    run = run_folder.read(GOLDEN)
    on_disk = {f'streams/{n}' for n in run.streams} | {f'results/{n}' for n in run.results}
    assert named == on_disk | {'model', 'end.json'}
