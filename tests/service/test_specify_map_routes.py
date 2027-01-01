"""Compare Routes: every route that can run held against the others, what it says where they agree
and where they do not, and that it makes nothing. Every matrix here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.core.specify_findings import SpecifyFinding

from .specify_clients import Client
from .specify_states import RECORD, ask, done, state
from .test_specify_frf_map import a_run
from .test_specify_frf_map import held as ran  # noqa: F401  (a fixture)
from .test_specify_map_check import bar  # noqa: F401  (a fixture)
from .test_specify_mimo import CONTROLS, FIELD_F, FORCES, matrix_of

COMPARE = 'compare_component_routes'
BAR = {'source': 'Field', 'component': 'Box', 'region': 'Face', 'geometry': 'Bar',
       'shapes': 'Bar Modes', 'give': 'interface_points', 'nearest': 10,
       'bands': '300-1500\n1500-3000'}
FEET = {'source': 'Table', 'region': 'Face', 'geometry': 'Fixture', 'give': 'interface_points'}


def views(p, **given):
    answer = Client(p).op(COMPARE, **given)
    assert answer.ok, answer.said
    return answer.result['views']


def rows(p, title, **given):
    (table,) = [each for each in views(p, **given) if each.get('title') == title]
    return table['rows']


@pytest.fixture
def looks(monkeypatch):
    """The findings the operation makes, which no step holds."""
    held, of = [], SpecifyFinding.of.__func__

    def kept(cls, kind, *args, **given):
        out = of(cls, kind, *args, **given)
        held.append(out)
        return out

    monkeypatch.setattr(SpecifyFinding, 'of', classmethod(kept))
    return held


def test_two_routes_that_disagree_are_named_with_their_band(bar, looks):  # noqa: F811
    p = bar
    said = ask(p, COMPARE, **BAR).said
    held = {tuple(each.details['facts']['routes']): each for each in looks
            if each.kind == 'routes_disagree'}
    look = held[('Rigid body', 'Modal, Bar Modes')]
    assert look.severity == 'look' and not look.person_only
    # the same difference from the two maps, each made and applied on its own
    levels = {}
    for name, bands in (('Stiff', '300-1500: rigid\n1500-3000: rigid'),
                        ('Shaped', '300-1500: modal\n1500-3000: modal')):
        done(p, 'make_component_map', name=name, keep=True, component='Box', region='Face',
             geometry='Bar', shapes='Bar Modes', give='interface_points', bands=bands,
             nearest=10)
        (made,) = done(p, 'map_to_component', source='Field', map=name, **RECORD)
        levels[name] = np.real(np.einsum('kii->ki', matrix_of(p[made], len(CONTROLS))))
    off = 10.0 * np.log10(levels['Stiff'] / levels['Shaped'])
    worst = [np.sqrt((off[at] ** 2).mean(axis=0)) for at in (FIELD_F < 1500.0, FIELD_F >= 1500.0)]
    assert look.measured == pytest.approx(max(each.max() for each in worst), abs=0.02)
    assert look.channel_name == CONTROLS[int(max(worst, key=np.max).argmax())]
    assert tuple(look.bands) == ((300.0, 1500.0), (1500.0, 3000.0))
    assert 'Rigid body and Modal, Bar Modes disagree in 300 to 3000 Hz' in said
    assert 'two ways to reach the component' in look.details['sheet']


def test_routes_that_rest_on_different_things_and_agree_are_evidence(looks):
    p, _names = state('map')
    # a rigid fixture, simulated, whose three gauged feet are the component's own
    done(p, 'declare_component', name='Gauged', geometry='Fixture', interface_points='1\n2\n3')
    said = ask(p, COMPARE, component='Gauged', **FEET).said
    assert 'They rest on different things, so that is evidence' in said
    assert not [each for each in looks if each.kind == 'routes_disagree']
    assert {each[-1] for each in rows(p, 'Difference in Level Between Routes',
                                      component='Gauged', **FEET)} == {'Yes'}


def test_routes_that_rest_on_the_same_gauges_are_no_evidence_when_they_agree():
    p, _names = state('map')
    done(p, 'declare_component', name='Foot', geometry='Fixture', interface_points='1')
    done(p, 'declare_region', name='One', channels='1X+\n1Y+\n1Z+')
    said = ask(p, COMPARE, component='Foot', **{**FEET, 'region': 'One'}).said
    assert 'rest on the same thing, so that says little' in said
    assert 'evidence' not in said


def test_the_allowed_difference_decides_what_agrees(bar):  # noqa: F811
    given = {**BAR, 'bands': '300-600'}
    pair = [each for each in rows(bar, 'Difference in Level Between Routes', **given)
            if each[1] == 'Rigid body and Modal, Bar Modes']
    (one,) = pair
    apart = float(one[3])
    for allowed, word in ((apart + 0.1, 'Yes'), (apart - 0.1, 'No')):
        (one,) = [each for each in rows(bar, 'Difference in Level Between Routes', **given,
                                        allowed_db=allowed) if each[1] == pair[0][1]]
        assert one[-1] == word


def test_it_makes_nothing_and_an_agent_may_run_it_to_look(bar):  # noqa: F811
    before = {name: id(bar[name]) for name in bar.ordered_names()}
    assert Client(bar, 'Helper', 0).op(COMPARE, **BAR).ok
    assert before == {name: id(bar[name]) for name in bar.ordered_names()}


def test_with_one_route_there_is_nothing_to_compare_and_it_says_why(bar):  # noqa: F811
    said = ask(bar, COMPARE, **{**BAR, 'geometry': '', 'shapes': ''})
    assert said.kind == 'refused' and 'fewer than two routes can run' in said.said
    assert 'name the geometry the gauges are on' in said.said
    bar['Bar'].length_unit = None
    said = ask(bar, COMPARE, **{**BAR, 'shapes': ''})
    assert said.kind == 'refused' and 'unit' in said.said


LAB = {'source': 'Flight', 'component': 'Box', 'region': 'Face', 'geometry': 'Bar',
       'give': 'interface_points'}


def pairs(p, **given):
    answer = Client(p).op(COMPARE, **{**LAB, **given})
    assert answer.ok, answer.said
    (table,) = [each for each in answer.result['views']
                if each.get('title') == 'Difference in Level Between Routes']
    return {row[1] for row in table['rows']}, answer.said


def test_the_routes_by_a_lab_test_are_compared_with_the_others(ran):  # noqa: F811
    a_run(ran, drove=FORCES)
    named, _said = pairs(ran, frfs='Lab FRFs', lab='Lab Run')
    for one in ('Rigid body and Measured map, Lab FRFs', 'Rigid body and Lab\'s gauges, Lab Run',
                'Measured map, Lab FRFs and Lab\'s gauges, Lab Run'):
        assert one in named, one
    assert any('Measured map, Lab Run' in each for each in pairs(ran, lab='Lab Run')[0])


def test_two_routes_from_one_lab_test_are_no_evidence_and_one_from_a_model_is(ran):  # noqa: F811
    """The lab test's FRFs and its own matrix, and then the FRFs of a model with the same bar: all give
    the truth here, and only the last pair says something."""
    a_run(ran, drove=FORCES)
    ran.add('Flown', ran['Lab Run'])
    given = {'source': 'Flown', 'geometry': '', 'allowed_db': 30.0}
    named, said = pairs(ran, frfs='Lab FRFs', lab='Lab Run', **given)
    assert named == {'Measured map, Lab FRFs and Lab\'s gauges, Lab Run'}
    assert 'rest on the same thing, so that says little' in said and 'evidence' not in said
    ran['Lab FRFs'].synthesized = True
    named, said = pairs(ran, frfs='Lab FRFs', lab='Lab Run', **given)
    assert named == {'Model\'s FRFs, Lab FRFs and Lab\'s gauges, Lab Run'}
    assert 'They rest on different things, so that is evidence' in said


def test_test_shapes_and_frfs_of_one_lab_test_say_little_of_each_other(ran):  # noqa: F811
    test = copy.deepcopy(ran['Bar Modes'])
    test.comment = ['expanded to model DOFs'] * test.num_shapes
    ran.add('Test Shapes', test)
    given = {'frfs': 'Lab FRFs', 'shapes': 'Test Shapes', 'geometry': '', 'allowed_db': 30.0}
    named, said = pairs(ran, **given)
    assert named == {'Modal, Test Shapes and Measured map, Lab FRFs'}
    assert 'rest on the same thing' in said and 'evidence' not in said
