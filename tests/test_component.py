"""What a component and a region say of themselves, and that a file gives both back."""

from __future__ import annotations

import h5py
import numpy as np
import pytest

from hertzforge import Geometry, Project
from hertzforge.core.component import NOT_STATED, Component, Region
from hertzforge.io.native import STAMP


def component() -> Component:
    out = Component('Avionics box', 'As drawn', [
        {'label': 'Bolt 1', 'geometry': 'Bay', 'node': 2}, {'label': 'Bolt 2', 'xyz': [0.0, 1.0, 0.0]}],
        responses=[{'label': 'Lid', 'xyz': [0.0, 0.0, 0.2]}], mass_kg=2.5)
    out.state_stood('Life', 'Cruise', 'Flight 1', 'mass_simulator', 'ab' * 32)
    return out


def test_a_file_gives_a_component_and_a_region_back_and_only_it_has_the_new_version(tmp_path):
    project = Project('P')
    project.add('Bay', Geometry(node_id=[1, 2], node_xyz=[[0, 0, 0], [1.0, 0, 0]]))
    project.save(tmp_path / 'without.hforge')
    project.add('Box', component())
    project.add('Face', Region(['1X+', '2Z+'], 'The mounting face'))
    project.save(tmp_path / 'with.hforge')
    held = Project.open(tmp_path / 'with.hforge')
    assert held['Box'] == project['Box'] and held['Face'] == project['Face']
    assert held['Box'].sha256 == project['Box'].sha256
    assert np.allclose(held['Box'].reference_point(held), [0.5, 0.5, 0.0])
    versions = []
    for name in ('without', 'with'):
        with h5py.File(tmp_path / f'{name}.hforge') as file:
            versions.append(int(file.attrs[STAMP]))
    assert versions[0] < 11 and versions[1] == 11


def test_what_stood_in_its_place_is_not_stated_until_somebody_says():
    box = component()
    assert box.stood_in('Life', 'Cruise', 'Flight 1') == 'mass_simulator'
    assert box.stood_in('Life', 'Cruise', 'Flight 2') == NOT_STATED
    assert box.stood_in('Life', 'Climb', 'Flight 1') == NOT_STATED
    with pytest.raises(ValueError, match='one of component'):
        box.state_stood('Life', 'Cruise', 'Flight 2', NOT_STATED)


@pytest.mark.parametrize('held', [component(), Region(['1X+'])])
def test_a_member_this_version_does_not_know_is_refused_by_name(held):
    with pytest.raises(ValueError, match="'colour'"):
        type(held).from_dict({**held.as_dict(), 'colour': 'red'})


def test_a_region_says_which_of_its_channels_a_source_does_not_have():
    found = Region(['1X+', '9Z+', '2Y+']).select(['2Y+', '3X+', '1X+'], 'Run')
    assert found.kept == ['2Y+', '1X+'] and found.missing == ['9Z+']
    assert 'Run does not have' in found.said and '9Z+' in found.said
