"""Cross terms that the map set and not the data, and a notch of the component's own that the profile
filled: each a look with its size worked by hand. Every level, map and FRF here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import component_map as cm
from hertzforge.core import component_reference as cr
from hertzforge.core.data import HARDWARE, Specification
from hertzforge.core.specify_findings import KINDS, severity_of

from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import SAME, mapped
from .test_specify_component_test import frfs as on_fixture
from .test_specify_component_test import level, resonance
from .test_specify_mimo import found, last

FROM_MAP, NOTCH = 'coherence_from_map', 'shape_fills_notch'


def of(p, kind):
    return [each for each in found(last(p)) if each.kind == kind]


# ---- the independent motions of a map -----------------------------------------------------------


def test_twelve_controls_through_a_rigid_map_have_six_independent_motions():
    p, _names = state('map')
    made = mapped(p)
    done(p, 'derive_reference_matrix', source=made, coherence_confidence=0.0, **SAME, **RECORD)
    (one,) = of(p, FROM_MAP)
    facts = one.details['facts']
    assert len(facts['controls']) == 12 and facts['map'] == 'Map' and facts['records'] == [made]
    assert facts['motions'][0].startswith('6 independent motions')
    assert '12 controls' in one.details['sheet'] and 'from one rigid body' in one.details['sheet']
    assert severity_of(FROM_MAP, KINDS[FROM_MAP][3]) == 'look' and not one.person_only


def test_the_field_matrix_itself_and_as_many_controls_as_motions_are_no_finding():
    p, _names = state('map')
    done(p, 'derive_reference_matrix', source='Table', coherence_confidence=0.0, **SAME, **RECORD)
    assert not of(p, FROM_MAP)
    held = p['Map']
    made = mapped(p)
    six = held.targets[:6]
    assert not cr.coherence(p, [made], six, 20.0, 200.0)
    assert cr.coherence(p, [made], held.targets[:7], 20.0, 200.0)


def test_each_band_has_the_motions_of_its_route():
    p, _names = state('map')
    (band, *_more) = p['Map'].bands
    assert cr.motions(band) == (6, 'one rigid body')
    modal = {**band, 'route': 'modal', 'conditions': {'mode_count': 4},
             'matrix': np.ones((12, 1)) @ np.ones((1, 9))}
    assert cr.motions(modal) == (1, '4 modes')
    # shapes with a phase: the real part of these is nothing at all
    turned = {**modal, 'matrix': 1j * np.eye(3), 'conditions': {'mode_count': 3}}
    assert cr.motions(turned) == (3, '3 modes')
    by_frfs = {'route': 'measured', 'matrix': None, 'conditions': {
        'forces': ['1Z+', '2Z+', '3Z+'], 'by_octave': [{'rank': [2, 3]}, {'rank': [1, 2]}]}}
    assert cr.motions(by_frfs) == (3, '3 forces')
    assert cr.motions({**band, 'route': 'zone'}) is None


def test_two_points_that_take_one_gauge_have_a_coherence_that_is_the_maps():
    near = {'low': 20.0, 'high': 500.0, 'route': 'nearest', 'matrix': [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]]}
    link = cm.ComponentMap('points', ['1X+', '2X+'], ['11X+', '12X+', '13X+'], [near])
    assert cr.motions(link.bands[0]) == (2, 'the nearest gauges, each as it is')
    got = link.apply(np.array([100.0]), np.eye(2)[None]).density[0]
    assert abs(got[0, 1]) ** 2 / (got[0, 0] * got[1, 1]) == pytest.approx(1.0)
    (note,) = [each for each in link.findings('Map', 20.0, 500.0) if each.kind == 'rests_on_level_alone']
    assert '11X+, 12X+ take one gauge, 1X+' in note.details['sheet']
    assert 'coherence of 1' in note.details['sheet'] and '13X+' not in note.details['sheet']
    apart = cm.ComponentMap('points', ['1X+', '2X+'], ['11X+', '13X+'], [
        {**near, 'matrix': [[1.0, 0.0], [0.0, 1.0]]}])
    assert not any('coherence' in each.details['sheet'] for each in apart.findings('Map', 20.0, 500.0)
                   if each.kind == 'rests_on_level_alone')


# ---- a notch the shape fills --------------------------------------------------------------------


def limited(notch_db=20.0, at=100.0):
    """A limit of 0.04 g^2/Hz with a notch of `notch_db` over 90 to 110 Hz, and a derivation for it."""
    p, _names = state('random')
    f = np.arange(20.0, 501.0)
    values = np.where(np.abs(f - at) <= 10.0, 0.04 * 10.0 ** (-notch_db / 10.0), 0.04)
    p.add('Mount', level(values, ['X+'], f))
    p['Mount'].source = HARDWARE
    return p


def shaped(p, **given):
    return done(p, 'shape_profile', limit='Mount', max_breakpoints=2, keep=True, **RECORD, **given)[0]


def test_a_profile_over_a_notch_at_a_typed_resonance_is_said_with_its_size():
    p = limited(notch_db=20.0)
    shaped(p, resonances='100 Hz, 300')
    (one,) = of(p, NOTCH)
    assert one.measured == pytest.approx(20.0, abs=0.05) and one.limit == cr.NOTCH_DB
    assert one.details['facts']['resonances'] == [100.0]
    assert '100 Hz (20.0 dB)' in one.details['sheet'] and 'typed in Hz' in one.details['sheet']
    assert one.default_action == 'keep' and 'hold_response' in one.actions


def test_a_shallow_notch_one_elsewhere_and_no_resonance_are_no_finding():
    for notch, given in ((5.0, {'resonances': '100'}), (20.0, {'resonances': '200'}), (20.0, {})):
        p = limited(notch_db=notch)
        shaped(p, **given)
        assert not of(p, NOTCH), given


@pytest.mark.parametrize('words', ['twenty', '-5', '0', '100 kHz', '1e999'])
def test_what_is_no_frequency_is_refused_by_name(words):
    said = ask(limited(), 'shape_profile', limit='Mount', max_breakpoints=2, resonances=words)
    assert said.kind == 'refused' and 'is no frequency in Hz' in said.said


def test_peaks_are_the_resonances_and_a_small_or_rigid_response_has_none():
    f = np.arange(20.0, 501.0)
    # the peak of the total motion is a little under the natural frequency
    assert cr.peaks(f, np.abs(resonance(f))) == [pytest.approx(100.0, abs=1.0)]
    assert cr.peaks(f, np.abs(resonance(f, q=1.0))) == [] and cr.peaks(f, np.ones((2, f.size))) == []


def test_the_resonance_of_the_component_on_its_fixture_finds_the_notch_behind_a_raised_test():
    p = limited(notch_db=20.0)
    made = shaped(p)
    (raised,) = done(p, 'add_margin', specification=made, margin_db=3.0, reason='ours', **RECORD)
    p.add('On Fixture', on_fixture({'X+': resonance()}))
    p.add('Field', level(0.04, ['50Z+']))
    done(p, 'compare_component_test', specification=raised, frfs='On Fixture', field='Field',
         exponent=7.0, **RECORD)
    (one,) = of(p, NOTCH)
    # of the profile and not of the margin on it
    assert one.measured == pytest.approx(20.0, abs=0.05) and 'read from On Fixture' in one.details['sheet']


def test_a_specification_with_no_profile_behind_it_is_compared_all_the_same():
    p = limited()
    p.add('Typed', level(0.04, ['X+'], kind=Specification))
    assert cr.shaped_over(p, 'Typed') is None
    p.add('On Fixture', on_fixture({'X+': resonance()}))
    p.add('Field', level(0.04, ['50Z+']))
    done(p, 'compare_component_test', specification='Typed', frfs='On Fixture', field='Field',
         exponent=7.0, **RECORD)
    assert not of(p, NOTCH)
