"""A `.vdyn` project's time histories open in the groups Hertzforge makes for them.

A `.vdyn` linked each filtered copy to its source, a pair at a time, and its
tree sorted the histories into sets by origin: the file they were imported
from, the Filter batch that made them, the rescaled copies. Read as they were,
the pair links made a folder of every pair. The files here are written as a
`.hforge` and restamped as a `.vdyn`, so the reader takes its `.vdyn` path.
"""

import h5py
import numpy as np

import hertzforge as hz
from hertzforge.io import native


def _history(dof):
    return hz.TimeHistory(abscissa=np.arange(4.0), ordinate=np.arange(8.0).reshape(2, 4),
                          response_dof=[dof, '1Z+'], ordinate_dim='acceleration',
                          ordinate_unit='m/s**2')


RUN = ['Run - 2Z+', 'Run - 3Z+', 'Run - 4Z+']
MODEL = ['Model - 2Z+', 'Model - 3Z+', 'Model - 4Z+']
FILTERED = [f'{name} Filtered' for name in RUN]


def _project_file(path, *, vdyn=True, extra_links=(), extra_objects=None):
    """A project made the way the old tree made one: two files imported,
    the first one's histories filtered in one batch, each copy linked to
    its source, and the first history and its copy linked to the geometry."""
    objects = {'Geometry': hz.Geometry([2, 3, 4], np.eye(3))}
    objects.update({name: _history(name.split(' - ')[1].split()[0]) for name in RUN + MODEL + FILTERED})
    objects.update(extra_objects or {})
    links = [{'members': [run, copy], 'role': None} for run, copy in zip(RUN[1:], FILTERED[1:])]
    links.append({'members': ['Geometry', RUN[0], FILTERED[0]], 'role': None})
    links += list(extra_links)
    provenance = {copy: {'verb': 'filter_data', 'source': run,
                         'params': {'tree_batch': FILTERED[0]}, 'state': None}
                  for run, copy in zip(RUN, FILTERED)}
    index = [{'name': 'run_3.unv', 'path': 'run_3.unv', 'size': 1, 'sha256': '0' * 64,
              'holds': 'Time History: 2 records', 'format': 'UNV', 'role': 'referenced', 'source': 'import',
              'objects': RUN, 'indexed': '2026-01-01T00:00:00+00:00'},
             {'name': 'model.unv', 'path': 'model.unv', 'size': 1, 'sha256': '1' * 64,
              'holds': 'Time History: 2 records', 'format': 'UNV', 'role': 'referenced', 'source': 'import',
              'objects': MODEL, 'indexed': '2026-01-01T00:00:00+00:00'}]
    native.save_test(path, 'Comparison', objects, 'Geometry', None, links,
                     provenance=provenance, data_index=index)
    if vdyn:
        with h5py.File(path, 'r+') as f:
            del f.attrs[native.STAMP]
            f.attrs[native.VDYN_STAMP] = native.VDYN_SCHEMA
            f.attrs['links'] = f.attrs['object_groups']
            del f.attrs['object_groups']
            for group in f['objects'].values():
                for new, old in native.VDYN_NAMES.items():
                    if new in group:
                        group.move(new, old)
    return path


def _groups(project):
    return [(group.get('name') or '', group['members']) for group in project.object_groups]


def test_the_histories_open_as_one_group_per_file_and_one_per_filter_batch(tmp_path):
    project = native.load(_project_file(tmp_path / 'p.hforge'))
    assert _groups(project) == [('run_3.unv', RUN), ('model.unv', MODEL),
                                ('run_3.unv Filtered', FILTERED)]
    assert 'Geometry' in project.names


def test_a_link_left_with_two_objects_stays_and_a_basis_keeps_its_history(tmp_path):
    """The link of a geometry and something that is no history keeps its
    other members; a Basis keeps the history it holds, and that history is
    no longer counted in its file's group."""
    psd = hz.Psd(abscissa=np.arange(1.0, 5), ordinate=np.ones((1, 4)), response_dof=['2Z+'],
                 reference_dof=['2Z+'], ordinate_dim='acceleration**2/frequency',
                 ordinate_unit='m**2/s**4/Hz')
    project = native.load(_project_file(
        tmp_path / 'p.hforge', extra_objects={'PSD': psd, 'Geometry (2)': hz.Geometry([2], np.zeros((1, 3)))},
        extra_links=[{'members': ['Geometry (2)', 'PSD', MODEL[2]], 'role': 'Basis'}]))
    groups = _groups(project)
    assert ('', ['Geometry (2)', 'PSD', MODEL[2]]) in groups
    assert ('model.unv', MODEL[:2]) in groups


def test_a_history_alone_in_its_set_stays_in_its_link(tmp_path):
    lone = _history('5Z+')
    project = native.load(_project_file(
        tmp_path / 'p.hforge', extra_objects={'Lone': lone, 'Geometry (2)': hz.Geometry([5], np.zeros((1, 3)))},
        extra_links=[{'members': ['Geometry (2)', 'Lone'], 'role': None}]))
    assert ('', ['Geometry (2)', 'Lone']) in _groups(project)


def test_a_rescaled_set_is_named_as_a_rescale_names_its_copies(tmp_path):
    path = _project_file(tmp_path / 'p.hforge', extra_objects={
        f'{name} Scaled': _history(name.split(' - ')[1].split()[0]) for name in MODEL[:2]})
    with h5py.File(path, 'r+') as f:
        import json
        provenance = json.loads(f.attrs['provenance'])
        for name in MODEL[:2]:
            provenance[f'{name} Scaled'] = {'verb': 'scale_time_histories', 'source': name,
                                            'params': {}, 'state': None}
        f.attrs['provenance'] = json.dumps(provenance)
    project = native.load(path)
    assert ('model.unv Rescaled', [f'{name} Scaled' for name in MODEL[:2]]) in _groups(project)


def test_a_hforge_keeps_its_groups_as_saved(tmp_path):
    project = native.load(_project_file(tmp_path / 'p.hforge', vdyn=False))
    assert len(project.object_groups) == 3
    assert ['Geometry', RUN[0], FILTERED[0]] in [group['members'] for group in project.object_groups]
