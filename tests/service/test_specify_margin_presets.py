"""Each document's margin and minimum spectrum go in the order that document has them, and the
levels are the ones that order gives; what no document says is asked."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import mission as ms
from hertzforge.core import profile_shape as ps
from hertzforge.core import shock_environment as se
from hertzforge.core.compliance import log_interpolate
from hertzforge.core.data import Specification
from hertzforge.report import derivation as told
from hertzforge.service import ops_specify_mission as om
from hertzforge.service import ops_specify_random as rnd
from hertzforge.service.protocol import ProtocolError

from .test_specify_random import make, replayed, run

G2 = 9.80665 ** 2
FIRST, LAST = 'margin_first', 'floor_first'

#: (the margin, the floor of its own document, the order that document has them in, the clause)
PRESETS = [
    ('nasa_protoflight', 'nasa_component', FIRST, 'Table 1'),
    ('nasa_protoflight', 'nasa_heavy', FIRST, 'Table 1'),
    ('nasa_qualification', 'nasa_component', LAST, 'Table 1'),
    ('nasa_qualification', 'nasa_heavy', LAST, 'Table 1'),
    ('smc_protoqualification', 'smc_unit', LAST, '6.3.5.3'),
    ('smc_qualification', 'smc_unit', LAST, '6.3.5.3'),
    ('gsfc_protoflight', 'gsfc_component', FIRST, 'Table 2.2-2'),
    ('gsfc_protoflight', 'gsfc_heavy', FIRST, 'Table 2.2-2'),
    ('gsfc_qualification', 'gsfc_component', FIRST, 'Table 2.2-2'),
    ('gsfc_qualification', 'gsfc_heavy', FIRST, 'Table 2.2-2')]


@pytest.fixture
def project():
    held = Project('Bench')
    run(held, 'project.new_environment', name='Life')
    run(held, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(held, 'project.start_derivation', event='Cruise', name='Record')
    return held


def flat(project, level):
    """A flat predicted level from 20 to 2000 Hz, in g^2/Hz."""
    return project.add('Predicted', Specification(
        np.array([20.0, 2000.0]), np.full((1, 2), level, dtype=complex) * G2,
        response_dof=['1Z+'], reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency'))


AT = np.geomspace(20.0, 2000.0, 301)


def levels(project, name):
    made = project[name]
    return log_interpolate(AT, made.abscissa, made.ordinate[0].real) / G2


def test_every_margin_that_is_not_zero_is_asked_about_here():
    assert {preset for preset, *_rest in PRESETS} == {
        name for name, each in ms.MARGINS.items() if each.decibels} == set(ms.MARGIN_ORDERS)


#: a flat level under the floor all over, at its highest level, and over it all over, g^2/Hz
@pytest.mark.parametrize('predicted', [0.001, 0.04, 0.2])
@pytest.mark.parametrize(('preset', 'floor', 'order', 'clause'), PRESETS)
def test_the_levels_are_the_ones_the_documents_order_gives(project, preset, floor, order, clause,
                                                           predicted):
    least = log_interpolate(AT, ps.FLOORS[floor].frequencies, ps.FLOORS[floor].levels_g)
    margin = 10 ** (ms.MARGINS[preset].decibels / 10)
    want = {FIRST: np.maximum(predicted * margin, least),
            LAST: np.maximum(predicted, least) * margin}
    assert predicted > 0.01 or not np.allclose(want[FIRST], want[LAST])
    given = {'derivation': 'Record'}
    added, _ = make(project, rnd.MARGIN, specification=flat(project, predicted), preset=preset,
                    **given)
    made, _ = make(project, rnd.FLOOR, specification=added, floor=floor, **given)
    made = made or added                       # a profile the floor is nowhere over is left
    np.testing.assert_allclose(levels(project, made), want[order], rtol=1e-9)
    step = project['Record'].steps[-1]
    assert step['params']['order'] == order and step['chosen']['order']['by'] == 'default'
    held = ms.MARGIN_ORDERS[preset].reference
    assert clause in held and held in step['note']
    assert replayed(project)


@pytest.mark.parametrize(('preset', 'floor', 'order', 'clause'), PRESETS)
def test_the_floor_first_order_from_the_other_side(project, preset, floor, order, clause):
    """The floor put on ahead of the margin: the same level, or refused."""
    given = {'derivation': 'Record'}
    raised, _ = make(project, rnd.FLOOR, specification=flat(project, 0.001), floor=floor, **given)
    if order == FIRST:
        with pytest.raises(ProtocolError, match='the margin comes first here'):
            make(project, rnd.MARGIN, specification=raised, preset=preset, **given)
        return
    added, _ = make(project, rnd.MARGIN, specification=raised, preset=preset, **given)
    least = log_interpolate(AT, ps.FLOORS[floor].frequencies, ps.FLOORS[floor].levels_g)
    np.testing.assert_allclose(levels(project, added),
                               least * 10 ** (ms.MARGINS[preset].decibels / 10), rtol=1e-9)


@pytest.mark.parametrize(('preset', 'floor'), [
    ('nasa_qualification', 'gsfc_component'), ('gsfc_qualification', 'nasa_component'),
    ('smc_qualification', 'nasa_component'), ('nasa_qualification', 'smc_unit')])
def test_no_document_lends_its_order_to_the_floor_of_another(project, preset, floor):
    added, _ = make(project, rnd.MARGIN, specification=flat(project, 0.001), preset=preset,
                    derivation='Record')
    with pytest.raises(ProtocolError, match='state the order of margin and floor'):
        make(project, rnd.FLOOR, specification=added, floor=floor, derivation='Record')


def test_the_minimum_reduced_for_a_heavy_unit_is_asked_about(project):
    """An own floor beside a margin of SMC-S-016 can be its minimum reduced for a unit over
    50 lb, and that standard does not say on which side of the margin it is reduced."""
    added, _ = make(project, rnd.MARGIN, specification=flat(project, 0.001),
                    preset='smc_qualification', derivation='Record')
    own = {'specification': added, 'derivation': 'Record', 'floor': 'free', 'unit': 'g2',
           'levels': '20: 0.003\n2000: 0.003', 'reason': 'Minimum reduced for a 90 lb unit'}
    with pytest.raises(ProtocolError, match='over 50 lb') as refusal:
        make(project, rnd.FLOOR, **own)
    assert 'B.2.1' in str(refusal.value) and 'does not state' in str(refusal.value)
    assert 'goes first (6.3.5.3)' in str(refusal.value)
    made, _ = make(project, rnd.FLOOR, order=LAST, **own)
    np.testing.assert_allclose(levels(project, made), 0.003 * 10 ** 0.6, rtol=1e-9)
    assert project['Record'].steps[-1]['chosen']['order']['by'] == 'person'


def test_every_presets_help_carries_its_clause():
    for param in (rnd.PRESET, om.PRESET, rnd.FLOOR_OF):
        offered = {each.value: each for each in param.options if each.value != ms.FREE}
        for name, each in offered.items():
            held = ps.FLOORS[name] if param is rnd.FLOOR_OF else ms.MARGINS[name]
            assert held.reference in each.help
            assert each.to_json()['help'] == each.help
            if param is not rnd.FLOOR_OF and held.decibels:
                assert ms.MARGIN_ORDERS[name].reference in each.help
                assert ms.ORDER_SHORT[ms.MARGIN_ORDERS[name].order] in each.help
    smc = next(each for each in rnd.PRESET.options if each.value == 'smc_qualification').help
    assert '6.3.5.3' in smc and '6.3.6.1' in smc


@pytest.mark.parametrize(('preset', 'floor', 'order'), [
    ('smc_qualification', 'smc_unit', LAST), ('gsfc_qualification', 'gsfc_component', FIRST)])
def test_the_sheet_prints_the_order_used(project, preset, floor, order):
    predicted = flat(project, 0.001)
    run(project, 'project.add_environment_source', event='Cruise', source=predicted,
        source_class='field')
    added, _ = make(project, rnd.MARGIN, specification=predicted, preset=preset,
                    derivation='Record')
    made, _ = make(project, rnd.FLOOR, specification=added, floor=floor, derivation='Record')
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification=made)
    said = dict(told.sheet(project['Record'], project['Life'], project)['facts'])['Margin']
    assert f'Order: {ms.ORDER_WORDS[order]}' in said
    assert ms.floor_said('applied') in said


@pytest.mark.parametrize(('preset', 'order'), [('nasa_qualification', LAST),
                                               ('nasa_protoflight', FIRST)])
def test_the_margin_of_a_damage_test_has_the_order_too(project, preset, order):
    added, _ = make(project, om.MARGIN, source=flat(project, 0.001), preset=preset, keep=True,
                    derivation='Record')
    made, _ = make(project, rnd.FLOOR, specification=added, floor='nasa_heavy',
                   derivation='Record')
    want = 0.01 * (10 ** 0.3 if order == LAST else 1.0)
    np.testing.assert_allclose(levels(project, made), want, rtol=1e-9)
    assert project['Record'].steps[-1]['params']['order'] == order
    assert ms.orders_of(project['Record'].steps) == [(1, order)]


def test_the_order_says_when_it_is_needed_and_an_own_floor_its_form(project):
    said = rnd.ORDER.to_json()['required_when']
    assert 'no document says which goes first' in said and 'own floor' in said
    help_ = next(each for each in rnd.FLOOR_OF.options if each.value == ms.FREE).help
    assert '"20: 0.01; 2000: 0.01"' in help_ and '"20: 0.01; 2000: 0.01"' in rnd.OWN_FLOOR.reads
    flat(project, 0.001)
    with pytest.raises(ProtocolError) as refusal:
        make(project, rnd.FLOOR, specification='Predicted', floor=ms.FREE, unit='g2',
             levels='20: 0.01, 1000: 0.01', reason='Own', derivation='Record')
    assert 'apart by semicolons' in str(refusal.value) and 'unit' not in str(refusal.value)


def test_a_refusal_for_the_order_has_no_code_name_in_it(project):
    added, _ = make(project, rnd.MARGIN, specification=flat(project, 0.001),
                    preset='smc_qualification', derivation='Record')
    with pytest.raises(ProtocolError) as refusal:
        make(project, rnd.FLOOR, specification=added, floor='gsfc_component', derivation='Record')
    said = str(refusal.value)
    assert ms.margin_words('smc_qualification') in said and ps.FLOORS['gsfc_component'].title in said
    assert not any(name in said for name in (*ms.MARGINS, *ps.FLOORS) if '_' in name)


def of_order(project):
    return [(each, step) for step in project['Record'].steps for entry in step['quality']
            for each in entry.get('findings') or () if each['kind'] == 'order_not_documents']


@pytest.mark.parametrize(('preset', 'floor', 'order', 'clause'), PRESETS)
def test_a_damage_margin_on_a_raised_spectrum_says_floor_first(project, preset, floor, order,
                                                              clause):
    """And is a finding where the margin's document asks for the margin first."""
    raised, _ = make(project, rnd.FLOOR, specification=flat(project, 0.001), floor=floor,
                     derivation='Record')
    added, _views = make(project, om.MARGIN, source=raised, preset=preset, keep=True,
                         derivation='Record')
    least = log_interpolate(AT, ps.FLOORS[floor].frequencies, ps.FLOORS[floor].levels_g)
    np.testing.assert_allclose(levels(project, added),
                               least * 10 ** (ms.MARGINS[preset].decibels / 10), rtol=1e-9)
    step = project['Record'].steps[-1]
    assert 'Order: floor first, margin after' in step['note']
    assert ms.floor_said('applied') in step['note']
    assert ms.orders_of(project['Record'].steps) == [(1, LAST)]
    found = of_order(project)
    if order == LAST:
        assert found == []
    else:
        ((each, _step),) = found
        assert ms.MARGIN_ORDERS[preset].reference in each['effect'] and clause in each['effect']
        assert 'Apply the margin before the floor.' in each['effect']
        assert each['severity'] == 'look'
    assert replayed(project)


def test_a_damage_margin_on_no_floor_or_another_documents_says_no_order_of_one(project):
    make(project, om.MARGIN, source=flat(project, 0.001), preset='nasa_protoflight', keep=True,
         derivation='Record')
    assert 'Order' not in project['Record'].steps[-1]['note'] and of_order(project) == []
    raised, _ = make(project, rnd.FLOOR, specification='Predicted', floor='gsfc_component',
                     derivation='Record')
    make(project, om.MARGIN, source=raised, preset='nasa_protoflight', keep=True,
         derivation='Record')
    assert 'Order: floor first' in project['Record'].steps[-1]['note'] and of_order(project) == []


@pytest.mark.parametrize(('preset', 'floor', 'order', 'clause'), PRESETS)
def test_the_other_order_stated_by_a_person_is_a_finding(project, preset, floor, order, clause):
    other = LAST if order == FIRST else FIRST
    added, _ = make(project, rnd.MARGIN, specification=flat(project, 0.001), preset=preset,
                    derivation='Record')
    make(project, rnd.FLOOR, specification=added, floor=floor, order=other, derivation='Record')
    ((each, _step),) = of_order(project)
    assert clause in each['effect'] and each['details']['document_order'] == order
    assert ('Apply the floor before the margin.' in each['effect']) == (order == LAST)
    if other == LAST:
        raised, _ = make(project, rnd.FLOOR, specification='Predicted', floor=floor,
                         derivation='Record')
        make(project, rnd.MARGIN, specification=raised, preset=preset, order=other,
             derivation='Record')
        assert len(of_order(project)) == 2
    assert replayed(project)


def test_an_own_floor_beside_a_margin_of_smc_is_asked_about_and_the_help_says_why():
    for name in ('smc_protoqualification', 'smc_qualification'):
        for param in (rnd.PRESET, om.PRESET):
            said = next(each for each in param.options if each.value == name).help
            for part in ('goes first (6.3.5.3)', 'an own floor is that spectrum', 'over 50 lb',
                         'or something else'):
                assert part in said, part
    # and no other margin's does
    assert not any('own floor' in each.help for each in rnd.PRESET.options
                   if each.value != ms.FREE and not each.value.startswith('smc_')
                   or each.value == 'smc_acceptance')


def test_a_shock_has_no_workmanship_spectrum_and_its_lower_limit_is_a_statistic():
    (floor,) = se.SHOCK_FLOORS.values()
    assert floor.reference == 'SMC-S-016 (2014), 3.28'
    from hertzforge.service import ops_specify_shock as shock
    (offered,) = [each for each in shock.FLOOR.options if each.value]
    assert floor.reference in offered.help
    assert 'not a workmanship spectrum' in offered.help
    assert 'workmanship' not in offered.label
