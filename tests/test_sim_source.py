"""Simulated data stays labeled.

A Rattlesnake run says what it drove in its `hardware` attribute. What
it measured is labeled `SIM` or `HARDWARE` from that on import, what a
project derives from it carries the same label, and the label is saved
with the object, so a result from a simulated plant can never pass for a
measurement. A result made from several objects is simulated when any of
them is, and is called measured only when every one of them is.
"""

import shutil

import h5py
import netCDF4
import numpy as np
import pytest
from conftest import fixture_path

import hertzforge
from hertzforge.core.data import HARDWARE, SIM, Psd, TimeHistory
from hertzforge.core.shapes import ShapeSet
from hertzforge.io import native, rattlesnake

RUN = fixture_path('plate', 'random.nc4')


def imported(path):
    project = hertzforge.Project('labeled')
    project.import_file(str(path))
    return project


def with_hardware(tmp_path, value):
    path = tmp_path / f'hardware_{value}.nc4'
    shutil.copy(RUN, path)
    with netCDF4.Dataset(path, 'a') as ds:
        ds.hardware = value
    return path


def test_a_run_on_a_simulated_plant_is_labeled_sim_and_its_target_is_not():
    project = imported(RUN)
    assert project['Time History'].source == SIM
    assert project['Specification'].source is None


def test_what_a_project_derives_carries_the_label(tmp_path):
    project = imported(RUN)
    psds = project.compute_psds('Time History')
    assert project[psds].source == SIM
    velocity = project.integrate('Time History')
    assert project[velocity].source == SIM
    assert project[project.compute_psds(velocity)].source == SIM


def test_the_label_is_saved_and_an_unlabeled_object_stays_unlabeled(tmp_path):
    project = imported(RUN)
    path = project.save(tmp_path / 'labeled')
    back = hertzforge.Project.open(path)
    assert back['Time History'].source == SIM
    assert back['Specification'].source is None
    with h5py.File(path) as f:
        kinds = {f['objects'][k].attrs['name']: dict(f['objects'][k].attrs)
                 for k in f['objects']}
    assert kinds['Time History']['source'] == SIM
    assert 'source' not in kinds['Specification']


@pytest.mark.parametrize('value,label', [(0, HARDWARE), (1, HARDWARE), (3, HARDWARE),
                                         (4, SIM), (5, SIM), (6, SIM),
                                         (-1, None), (8, None), (42, None)])
def test_the_hardware_number_decides(tmp_path, value, label):
    assert rattlesnake.HARDWARE_TYPES.get(value) == label
    project = imported(with_hardware(tmp_path, value))
    assert project['Time History'].source == label


def test_a_file_from_before_the_label_reads_unknown():
    project = native.load(str(fixture_path('hforge_corpus', 'schema1.hforge')))
    assert project['Time History'].source is None


# ---- a result made from several objects --------------------------------------

def field_set(*labels):
    """A project of one PSD per label, `Flight 1` on, all at one DOF."""
    project = hertzforge.Project('field')
    f = np.linspace(20.0, 2000.0, 100)
    for k, label in enumerate(labels, 1):
        psd = Psd(f, np.full((1, f.size), 0.01 * k), '1Z+',
                  ordinate_dim='acceleration**2/frequency')
        psd.source = label
        project.add(f'Flight {k}', psd)
    return project


@pytest.mark.parametrize('labels,label', [
    ((HARDWARE, SIM), SIM), ((SIM, HARDWARE), SIM), ((None, SIM), SIM),
    ((HARDWARE, HARDWARE, SIM), SIM),
    ((HARDWARE, HARDWARE), HARDWARE), ((None, None), None),
    ((HARDWARE, None), None), ((None, HARDWARE), None)])
@pytest.mark.parametrize('form', ['names', 'pairs'])
def test_a_specification_from_several_sets_takes_the_label_they_agree_on(labels, label, form):
    project = field_set(*labels)
    names = [f'Flight {k}' for k in range(1, len(labels) + 1)]
    spec = project.derive_specification(
        names if form == 'names' else [(name, 0) for name in names])
    assert project[spec].source == label


def shapes(label=None):
    held = ShapeSet(frequency=[10.0, 20.0], damping=[0.01, 0.01],
                    coordinate=['1X+', '2X+'], shape_matrix=np.eye(2),
                    modal_mass=[1.0, 1.0], mass_unit='kg')
    held.source = label
    return held


def history(label=None):
    t = np.arange(4096) / 1024.0
    held = TimeHistory(t, np.random.default_rng(0).normal(size=(2, t.size)), ['1X+', '2X+'])
    held.define_units('g')
    held.source = label
    return held


def test_a_measurement_read_through_simulated_shapes_is_simulated():
    project = hertzforge.Project('modal')
    project.add('Measured', history(HARDWARE))
    project.add('Simulated Modes', shapes(SIM))
    project.add('Measured Modes', shapes(HARDWARE))
    assert project[project.transform('Measured', 'Simulated Modes')].source == SIM
    assert project[project.transform('Measured', 'Measured Modes')].source == HARDWARE


def test_shapes_expanded_through_a_model_keep_the_tests_label():
    """The result is filed under the model's set, which has no label of its own."""
    from test_correlate import _two_geometries

    project = _two_geometries()
    project['Test Shapes'].source = SIM
    assert getattr(project['FEM Shapes'], 'source', None) is None
    assert project[project.expand_modes('Test Shapes', onto='FEM Shapes')].source == SIM


def test_a_simulated_sweep_specification_does_not_relabel_a_measurement():
    """It says where to look for the tones; the levels are the recording's."""
    from test_extract_sine import _recording, _spec

    project = hertzforge.Project('sine')
    project.add('Run', _recording(_spec()))
    project['Run'].source = HARDWARE
    project.add('Sweep', _spec())
    project['Sweep'].source = SIM
    levels, = project.extract_sine('Run', 'Sweep')
    assert project[levels].source == HARDWARE


@pytest.mark.parametrize('labels,label', [
    ((HARDWARE, SIM), SIM), ((SIM, HARDWARE), SIM), ((HARDWARE, HARDWARE), HARDWARE),
    ((HARDWARE, None), None)])
def test_a_refreshed_specification_keeps_the_label(labels, label):
    project = field_set(*labels)
    spec = project.derive_specification(['Flight 1', 'Flight 2'])
    project.refresh(spec)
    assert project[spec].source == label


def test_a_measurement_read_through_shapes_of_unknown_origin_has_no_label():
    project = hertzforge.Project('modal')
    project.add('Measured', history(HARDWARE))
    project.add('Modes', shapes(None))
    assert getattr(project[project.transform('Measured', 'Modes')], 'source', None) is None


def test_a_label_the_verb_carried_over_itself_does_not_outlast_a_disagreement():
    """A verb that copies its first source's label is held to the rule as well."""
    project = field_set(HARDWARE, None)
    made = Psd(project['Flight 1'].abscissa, np.full((1, 100), 0.01), '1Z+',
               ordinate_dim='acceleration**2/frequency')
    made.source = HARDWARE
    project._carry_label(made, ['Flight 1', 'Flight 2'])
    assert made.source is None


def test_a_channel_table_has_no_say_in_the_label():
    from hertzforge.core.channel_table import ChannelTable

    project = field_set(HARDWARE)
    project.add('Table', ChannelTable({
        'channel': [1], 'node': ['1'], 'direction': ['Z+'],
        'unit': ['g']}))
    made = Psd(project['Flight 1'].abscissa, np.full((1, 100), 0.01), '1Z+',
               ordinate_dim='acceleration**2/frequency')
    project._carry_label(made, ['Flight 1'], ('transform_responses', {'table': 'Table'}))
    assert made.source == HARDWARE


def test_a_refresh_keeps_the_label():
    project = hertzforge.Project('refreshed')
    project.add('Run', history(SIM))
    psds = project.compute_psds('Run')
    project.refresh(psds)
    assert project[psds].source == SIM


@pytest.mark.parametrize('labels,label', [
    ((HARDWARE, SIM), SIM), ((SIM, HARDWARE), SIM), ((None, SIM), SIM), ((SIM, SIM), SIM),
    ((HARDWARE, HARDWARE), HARDWARE), ((None, None), None),
    ((HARDWARE, None), None), ((None, HARDWARE), None)])
def test_a_merge_takes_the_label_its_parts_agree_on(labels, label):
    project = hertzforge.Project('merged')
    for k, each in enumerate(labels, 1):
        project.add(f'Run {k}', history(each))
    merged = project.merge('Run 1', 'Run 2')
    assert project[merged].source == label


def test_merged_shape_sets_are_simulated_when_any_is():
    project = hertzforge.Project('merged')
    project.add('Measured', shapes(HARDWARE))
    project.add('Solved', shapes(SIM))
    assert project[project.merge('Measured', 'Solved')].source == SIM


@pytest.mark.parametrize('label', [SIM, HARDWARE, None])
def test_a_sheet_written_into_a_specification_keeps_its_label(label):
    from hertzforge.core.author import SpecificationDraft

    project = field_set(label, label)
    spec = project.derive_specification(['Flight 1', 'Flight 2'])
    draft = SpecificationDraft.from_specification(project[spec])
    assert project.author_specification(spec, draft, replace=True) == spec
    assert project[spec].source == label


@pytest.mark.parametrize('label', [SIM, HARDWARE, None])
def test_shapes_keep_the_label_through_a_save(tmp_path, label):
    project = hertzforge.Project('modal')
    project.add('Modes', shapes(label))
    path = project.save(str(tmp_path / 'modal.hforge'))
    assert getattr(native.load(path)['Modes'], 'source', None) == label


def sine_levels(label):
    from hertzforge.core.sine import SineLevel, SineLevelSet

    levels = SineLevelSet([SineLevel(
        abscissa=np.linspace(10.0, 100.0, 20), ordinate=np.ones((1, 20)), tone='A',
        response_dof=['1Z+'], ordinate_dim='acceleration', ordinate_unit='m/s**2')])
    levels.source = label
    return levels


def sine_sweep(label):
    from hertzforge.core.sine import SineSweepSpecification, SineTone

    spec = SineSweepSpecification(
        [SineTone('A', 0.0, [10.0, 100.0], [[1.0], [1.0]], [0], [10.0])], ['1Z+'],
        ordinate_dim='acceleration', ordinate_unit='m/s**2')
    spec.source = label
    return spec


def element_shapes(label):
    from hertzforge.core.element_shapes import ElementShapeSet

    made = ElementShapeSet(
        frequency=[10.0], damping=[0.01], element=[1], point=[1], xyz=np.zeros((1, 3)),
        weight=[1.0], strain=np.ones((1, 1, 6)), lame=[1.0], shear=[1.0], mass_unit='kg',
        length_unit='m')
    made.source = label
    return made


@pytest.mark.parametrize('label', [SIM, HARDWARE, None])
@pytest.mark.parametrize('make', [sine_levels, sine_sweep, element_shapes])
def test_every_labeled_kind_keeps_the_label_through_a_save(tmp_path, make, label):
    project = hertzforge.Project('kinds')
    project.add('Made', make(label))
    path = project.save(str(tmp_path / 'kinds.hforge'))
    assert getattr(native.load(path)['Made'], 'source', None) == label
