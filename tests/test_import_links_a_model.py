"""A model's file that carries its mesh and the shapes on it is imported as
one group, as a controller's run with its channel table is."""
from conftest import fixture_path

import hertzforge


def _model_file(tmp_path):
    shapes = hertzforge.import_file(fixture_path('plate', 'shapes.npy'), mass_unit='kg')
    mesh = hertzforge.import_file(fixture_path('plate', 'geometry.npz'))
    path = str(tmp_path / 'model.exo')
    hertzforge.export_file(shapes, path, format='exodus', geometry=mesh)
    return path


def test_an_exodus_files_geometry_and_shapes_are_linked_on_import(tmp_path):
    project = hertzforge.Project('model')
    added = project.import_file(_model_file(tmp_path))
    kinds = sorted(type(project[name]).__name__ for name in added)
    assert kinds == ['Geometry', 'ShapeSet']
    assert sorted(project.object_group_of(added[0])) == sorted(added)
    (group,) = project.object_groups
    assert group['name'] == 'model.exo'
    assert sorted(group['members']) == sorted(added)


def test_a_file_of_a_geometry_alone_makes_no_group(tmp_path):
    project = hertzforge.Project('model')
    path = str(tmp_path / 'mesh.exo')
    hertzforge.export_file(hertzforge.import_file(fixture_path('plate', 'geometry.npz')),
                           path, format='exodus')
    (name,) = project.import_file(path)
    assert project.object_group_of(name) is None
    assert project.object_groups == []


def test_a_model_whose_link_is_refused_is_still_imported_unlinked(tmp_path, monkeypatch):
    def refused(self, *names, **options):
        raise ValueError('the group cannot carry it')

    monkeypatch.setattr(hertzforge.Project, 'link', refused)
    project = hertzforge.Project('model')
    added = project.import_file(_model_file(tmp_path))
    assert len(added) == 2
    assert all(project.object_group_of(name) is None for name in added)
