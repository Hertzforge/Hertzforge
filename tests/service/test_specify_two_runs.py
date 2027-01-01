"""A map made on one run of a lab test and checked on another: what the check says of itself, and which run
the form suggests for which. Every matrix here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import TimeHistory

from .specify_states import ask
from .test_specify_frf_map import (
    MADE,
    TWO,
    a_run,
    forced,
    held,  # noqa: F401  (a fixture)
    made,
)
from .test_specify_map_check import checked, kinds
from .test_specify_mimo import CONTROLS, FIELD_F, FORCES, GAUGES, psd_of

OWN = 'map_checked_on_own_data'
RUN = {'frfs': '', 'lab': 'Lab Run'}



def together(p, name='Together', drove=FORCES, factor=1.0):
    """A run whose drives all carry one signal, but for a hundredth of their power."""
    count = len(drove)
    each = np.full((count, count), 0.99) + 0.01 * np.eye(count)
    dofs = [*GAUGES, *CONTROLS]
    p.add(name, psd_of(FIELD_F, forced(p, FIELD_F, dofs, drove, factor * np.broadcast_to(
        each, (FIELD_F.size, count, count))), dofs))
    return name


@pytest.mark.parametrize('bands', ['measured', 'lab'])
def test_a_map_made_from_a_run_says_it_was_checked_on_it_without_being_told(held, bands):  # noqa: F811
    a_run(held)
    made(held, 'Mine', bands=bands, **RUN)
    check, said = checked(held, 'Mine', against='Lab Run')
    assert check['own_data'] and check['fitted_on']['name'] == 'Lab Run'
    assert 'checked on its own data' in said and 'needs its time history, and is not built' in said
    assert OWN in kinds(held['Mine'].findings('Mine'))
    assert check['made_with']['fitted_on'] == '', 'nobody typed it'
    # and against another run it is not, and says what such a check shows
    other = together(held, drove=TWO)
    check, said = checked(held, 'Mine', against=other)
    assert not check['own_data'] and check['fitted_on']['name'] == 'Lab Run'
    assert 'made from Lab Run, and the map was checked on Together' in said
    assert 'forces the lab test never applied' in said


def test_the_run_is_known_under_another_name_and_by_what_it_holds(held):  # noqa: F811
    """A second copy of the matrix is the same data; so is the run once it has been renamed."""
    a_run(held)
    made(held, 'Mine', bands='measured', **RUN)
    a_run(held, 'Copy')
    assert checked(held, 'Mine', against='Copy')[0]['own_data']
    held.rename('Lab Run', 'Shaker Run')
    assert checked(held, 'Mine', against='Shaker Run')[0]['own_data']


def test_frfs_and_a_matrix_of_one_record_are_one_run(held):  # noqa: F811
    """Both computed from one time history, as the project records it."""
    a_run(held)
    a_run(held, 'Second Run')
    held['Second Run'].ordinate = held['Second Run'].ordinate * 1.5
    for name in ('First History', 'Second History'):
        held.add(name, TimeHistory(np.arange(8) / 8.0, np.zeros((1, 8)), response_dof=['1X+']))
    for name, record in (('Lab FRFs', 'First History'), ('Lab Run', 'First History'),
                         ('Second Run', 'Second History')):
        held.provenance[name] = {'verb': 'compute', 'source': record, 'params': {}}
    made(held, 'By Drives')
    assert 'First History' in held['By Drives'].bands[0]['conditions']['runs']
    check, _said = checked(held, 'By Drives', against='Lab Run')
    assert check['own_data'] and 'Second Run also has' in check['rests_on']
    check, _said = checked(held, 'By Drives', against='Second Run')
    assert not check['own_data'] and check['fitted_on']['name'] == 'Lab FRFs'


def test_frfs_whose_run_nothing_recorded_say_that_and_take_the_one_typed(held):  # noqa: F811
    a_run(held)
    made(held, 'By Drives')
    for given, own, words in (
            ({}, False, 'Which run Lab FRFs was measured in is not recorded'),
            ({'fitted_on': 'Lab Run'}, True, 'checked on its own data')):
        check, _said = checked(held, 'By Drives', against='Lab Run', **given)
        assert check['own_data'] is own and words in check['rests_on']


def test_a_check_on_its_own_data_names_the_other_run_there_is(held):  # noqa: F811
    a_run(held)
    made(held, 'Mine', bands='measured', **RUN)
    assert 'check the map with that' not in checked(held, 'Mine', against='Lab Run')[1]
    together(held)
    rests = checked(held, 'Mine', against='Lab Run')[0]['rests_on']
    assert 'Together also has the gauges and the component' in rests
    assert 'Flight' not in rests, 'a field record has nothing at the component'


def test_the_form_suggests_making_it_on_the_run_with_the_most_directions(held):  # noqa: F811
    """Six drives that are not correlated and six with one signal, simulated: the first is the one to
    learn a map from, whichever was added first."""
    asked = {**MADE, 'bands': '', 'keep': False}
    alone = together(held)
    assert 'Make a measured map from' not in ask(held, 'make_component_map', **asked).said
    a_run(held, 'Apart', drove=FORCES)
    said = ask(held, 'make_component_map', **asked).said
    assert f'Make a measured map from Apart and check it on {alone}' in said
    assert 'learns only the directions its run excites' in said
    typed = ask(held, 'make_component_map', **{**asked, 'bands': 'rigid', 'geometry': 'Bar'}).said
    assert 'Make a measured map from' not in typed, 'a rigid map is made from no run'
