"""A component's test predicted on its own fixture, beside the field at its response points: a single
resonance by hand, the largest and the damage of three tests, and what is said where they miss. Every
FRF and level here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import component_test as ct
from hertzforge.core.data import HARDWARE, SIM, Frf, Psd, Specification
from hertzforge.core.specify_findings import KINDS, severity_of
from hertzforge.service.server import OPERATIONS

from .specify_states import ask, done, state
from .test_specify_allowance import table
from .test_specify_mimo import G, found
from .test_specify_single_axis import _flown, derivation, flown, single, still_open, taken  # noqa: F401

COMPARE = 'compare_component_test'
ASKED = {'specification': 'Test', 'frfs': 'On Fixture', 'field': 'Field', 'exponent': 7.0}
APART, UNKNOWN = 'component_test_apart', 'axis_tests_not_predicted'
Q, NATURAL = 10.0, 100.0
#: a line every 1 Hz, one of them at the resonance
LINES = np.arange(20.0, 501.0)


def resonance(f=LINES, natural=NATURAL, q=Q):
    """The transmissibility of one mass on a spring and a damper, from its base."""
    r = f / natural
    return (1.0 + 1j * r / q) / (1.0 - r ** 2 + 1j * r / q)


def frfs(columns, f=LINES, point='50Z+', dimension='acceleration/acceleration', source=HARDWARE):
    """FRFs to one point, a column by its drive."""
    out = Frf(f, np.array(list(columns.values())), response_dof=[point] * len(columns),
              reference_dof=list(columns), ordinate_dim=dimension)
    out.source = source
    return out


def level(values, dofs, f=LINES, kind=Psd):
    """Autospectra in g^2/Hz."""
    values = np.broadcast_to(np.asarray(values, dtype=float), (len(dofs), len(f)))
    out = kind(f, values * G ** 2, response_dof=list(dofs), ordinate_dim='acceleration**2/frequency')
    out.interpolation, out.source = 'bin', HARDWARE
    return out


@pytest.fixture
def one():
    """A mass on a spring, tested to 0.04 g^2/Hz at its base, and 0.04 in the field at the mass."""
    p, _names = state('at component')
    p.add('Test', level(0.04, ['X+'], kind=Specification))
    p.add('On Fixture', frfs({'X+': resonance()}))
    p.add('Field', level(0.04, ['50Z+']))
    return p


def compared(p, **given):
    said = ask(p, COMPARE, **{**ASKED, **given})
    assert said.kind == 'ok', said.said
    return said


# ---- one test, by hand --------------------------------------------------------------------------


def test_at_resonance_the_response_is_q_times_the_base(one):
    (test,) = [ct.predict(one['On Fixture'], 'On Fixture', one['Test'], 'Test', 60.0)]
    at = int(np.argmin(np.abs(test.frequency - NATURAL)))
    # sqrt(1 + 1/Q^2) of Q is what a damper from the base adds
    amplitude = np.sqrt(test.levels[at, 0] / (0.04 * G ** 2))
    assert amplitude == pytest.approx(Q * np.sqrt(1.0 + 1.0 / Q ** 2), rel=1e-9)
    # the rms over the band is Miles' equation, near enough for a band this wide
    whole = np.sqrt(np.trapezoid(test.levels[:, 0], test.frequency)) / G
    assert whole == pytest.approx(np.sqrt(np.pi / 2 * NATURAL * Q * 0.04), rel=0.04)


def test_the_over_test_is_the_ratio_of_the_two_levels(one):
    said = compared(one)
    rows = table(said, 'Over the Field, by Point and Band')
    peak = 20.0 * np.log10(Q * np.sqrt(1.0 + 1.0 / Q ** 2))
    worst = max(rows, key=lambda each: float(each['Highest Line [dB]']))
    assert float(worst['Highest Line [dB]']) == pytest.approx(peak, abs=0.06) and worst['At'] == '100 Hz'
    # and by band it is the power of the resonance over the field's, summed by hand
    band = (LINES >= 80.0) & (LINES < 160.0)
    want = 10.0 * np.log10(np.mean(np.abs(resonance()[band]) ** 2))
    got = next(each for each in rows if each['Band'] == '80 to 160 Hz')
    assert float(got['Test [dB]']) == pytest.approx(want, abs=0.051)


def test_a_field_that_moved_as_much_as_the_test_is_no_finding(one):
    one['Field'].ordinate = one['Field'].ordinate * np.abs(resonance()) ** 2
    said = compared(one)
    assert 'within 3 dB' in said.said
    assert all(float(each['Test [dB]']) == pytest.approx(0.0, abs=0.05)
               for each in table(said, 'Over the Field, by Point and Band'))


def test_a_base_that_moves_the_other_way_and_a_node_of_it_are_the_same_axis():
    drives = [('1X-', 'acceleration'), ('1Y+', 'acceleration')]
    assert ct.column_of('X+', drives) == (0, -1.0) and ct.column_of('Y+', drives) == (1, 1.0)
    assert ct.column_of('Z+', drives) is None
    assert ct.column_of('X+', [*drives, ('2X+', 'acceleration')]) is None, 'two of them, and no telling'


@pytest.mark.parametrize('coherent', [0.0, 1.0])
def test_two_controls_on_one_motion_of_the_base_move_it_once(coherent):
    """An FRF of 1 from one drive along X, and two controls on it at a density of 1: the base moves at 1,
    whatever the coherence between the two. With a third along Y, their cross terms are kept."""
    flat = np.ones(LINES.size, dtype=complex)
    dofs = ['1X+', '2X+', '3Y+']
    s = np.eye(3, dtype=complex)
    s[0, 1] = s[1, 0] = coherent
    s[:2, 2], s[2, :2] = 0.5j, -0.5j

    def test_of(n, drives):
        spec = Specification(LINES, np.array([s[i, j] * flat for i in range(n) for j in range(n)]),
                             response_dof=[a for a in dofs[:n] for _b in dofs[:n]],
                             reference_dof=dofs[:n] * n, ordinate_dim='acceleration**2/frequency')
        return ct.predict(frfs(drives), 'On Fixture', spec, 'Test', 60.0)

    alone = test_of(2, {'X+': flat})
    # the bin of the first line and of the last is half in the specification
    np.testing.assert_allclose(alone.levels[1:-1, 0], 1.0, rtol=1e-9)
    assert ['1X+, 2X+ of Test are controls on one motion' in each for each in alone.notes] == [True]
    both = test_of(3, {'X+': flat, 'Y+': 1j * flat})
    # conj(1) S_xy 1j and its conjugate, by hand: two of -0.5
    np.testing.assert_allclose(both.levels[1:-1, 0], 1.0 + 1.0 - 2 * 0.5, rtol=1e-9)


def test_shakers_are_driven_to_the_controls_as_a_lab_preview_does(one):
    """One shaker, whose FRFs to the control and to the mass are 2 and 2 T: the drive takes the 2 out."""
    f, t = LINES, resonance()
    rows = Frf(f, np.array([np.full(f.size, 2.0 + 0j), 2.0 * t]), response_dof=['1X+', '50Z+'],
               reference_dof=['9X+', '9X+'], ordinate_dim='acceleration/force')
    one.add('Shaker', rows)
    one.add('At Control', level(0.04, ['1X+'], kind=Specification))
    test = ct.predict(one['Shaker'], 'Shaker', one['At Control'], 'At Control', 60.0)
    np.testing.assert_allclose(test.levels[:, 1], 0.04 * G ** 2 * np.abs(t) ** 2, rtol=1e-9)
    said = ask(one, COMPARE, **{**ASKED, 'frfs': 'Shaker'})
    assert said.kind == 'refused' and 'no response at the control X+' in said.said


def test_a_matrix_at_the_base_is_carried_with_its_coherence():
    """Two axes that move together at the base add in amplitude at the point, 6 dB, and two that do not
    in power, 3 dB. The point follows Y a quarter turn ahead, so it is a Y a quarter turn behind X that
    adds, and one a quarter turn ahead that cancels."""
    both = frfs({'X+': np.ones(LINES.size, complex), 'Y+': np.full(LINES.size, 1j)})
    for cross, want in ((-1j, 4.0), (0.0, 2.0), (1j, 0.0)):
        spec = Psd(LINES, np.array([[1.0], [cross], [1.0]]) * np.ones(LINES.size),
                   response_dof=['X+', 'X+', 'Y+'], reference_dof=['X+', 'Y+', 'Y+'],
                   ordinate_dim='acceleration**2/frequency')
        spec.interpolation = 'bin'
        np.testing.assert_allclose(ct.predict(both, 'FRFs', spec, 'Matrix', 1.0).levels, want, atol=1e-12)


# ---- three tests ----------------------------------------------------------------------------------


@pytest.mark.parametrize('exponent', [4.0, 8.0])
def test_three_equal_tests_do_three_times_the_damage_of_one(one, exponent):
    """The response sees the same level from each axis. The largest is one of them, 0 dB, and three
    times the damage in the time of one is 3^(2/b) in density."""
    one.add('Equal', frfs(dict.fromkeys(('X+', 'Y+', 'Z+'), np.ones(LINES.size, complex))))
    for axis in 'YZ':
        one.add(f'Test {axis}', level(0.04, [f'{axis}+'], kind=Specification))
    said = compared(one, more='Test Y\nTest Z', frfs='Equal', exponent=exponent, test_seconds=60.0,
                    service_seconds=60.0)
    for each in table(said, 'Over the Field, by Point and Band'):
        assert float(each['Largest [dB]']) == pytest.approx(0.0, abs=0.05)
        assert float(each['Damage [dB]']) == pytest.approx(20.0 / exponent * np.log10(3.0), abs=0.051)
    # a third of the time each, and the damage is the field's
    said = compared(one, more='Test Y\nTest Z', frfs='Equal', exponent=exponent, test_seconds=20.0,
                    service_seconds=60.0)
    assert {each['Damage [dB]'] for each in table(said, 'Over the Field, by Point and Band')} == {'+0.0'}


def test_each_test_is_compared_over_its_own_lines(one):
    """One test of the whole band, 6 dB over the field above 200 Hz, beside one that ends there."""
    one.add('Equal', frfs(dict.fromkeys(('X+', 'Y+'), np.ones(LINES.size, complex))))
    one['Test'].ordinate = one['Test'].ordinate * np.where(LINES > 200.0, 4.0, 1.0)
    short = LINES[LINES <= 200.0]
    one.add('Test Y', level(0.04, ['Y+'], f=short, kind=Specification))
    for first, second in (('Test', 'Test Y'), ('Test Y', 'Test')):
        said = compared(one, specification=first, more=second, frfs='Equal', test_seconds=60.0,
                        service_seconds=60.0)
        rows = table(said, 'Over the Field, by Point and Band')
        assert rows[-1]['Band'].endswith(f'{LINES[-1]:g} Hz')
        assert float(rows[-1]['Test [dB]']) == pytest.approx(20.0 * np.log10(2.0), abs=0.05)
        assert float(rows[-1]['Damage [dB]']) == pytest.approx(20.0 * np.log10(2.0), abs=0.05)
        assert rows[-1]['Test Y [dB]'] == 'Not tested' and rows[0]['Test Y [dB]'] != 'Not tested'


@pytest.mark.parametrize('ends, past', [
    ('Test', 'the top line of the test, 200 Hz'), ('On Fixture', 'the FRFs, which end at 200 Hz')])
def test_field_lines_above_the_tests_or_above_the_frfs_are_counted_and_said(one, ends, past):
    said = f'has 300 lines above {past}, 201 to 500 Hz, and no test is compared with them'
    short = LINES[LINES <= 200.0]
    if ends == 'Test':
        one['Test'] = level(1.0, ['X+'], f=short, kind=Specification)
    else:
        one['Test'].ordinate = one['Test'].ordinate * 25.0
        one['On Fixture'] = frfs({'X+': resonance(short)}, short)
    answer = compared(one, derivation='Record', test_seconds=60.0, service_seconds=60.0)
    assert f'Field at 50Z+ {said}' in str(answer.views)
    (apart,) = [each for each in found(one['Record'].steps[-1]) if each.kind == APART]
    assert apart.details['sheet'].endswith(f'. Field {said}.')
    # a field that ends with the test has none
    one['Field'] = level(0.04, ['50Z+'], f=short)
    assert 'compared with them' not in str(compared(one, test_seconds=60.0, service_seconds=60.0).views)


def axes(p, exponent=7.0, scale=1.0):
    """The three single-axis spectra of one record, beside a field at a point they each move alike."""
    single(p)
    names = {axis: taken(p, axis)['Table at Box'] for axis in 'XYZ'}
    f = np.asarray(p[names['X']].abscissa)
    p.add('On Fixture', frfs(dict.fromkeys(('X+', 'Y+', 'Z+'), np.ones(f.size, complex)), f))
    most = np.max([np.real(p[each].ordinate[0]) for each in names.values()], axis=0) / G ** 2
    p.add('Field', level(scale * most, ['50Z+'], f))
    return names, {'specification': names['X'], 'more': f'{names["Y"]}\n{names["Z"]}', 'exponent': exponent,
                   'derivation': derivation(p, 'X')}


def test_what_the_tests_do_is_known_once_it_is_compared_in_every_axis_they_are_of(flown):  # noqa: F811
    names, given = axes(flown, scale=0.1)
    for axis in 'XYZ':
        steps = flown[derivation(flown, axis)].steps
        assert any(each['kind'] == UNKNOWN for each in steps[0]['quality'][0]['findings'])
        assert UNKNOWN in {each.kind for each in still_open(flown, axis)}
    said = compared(flown, **given)
    for axis in 'XYZ':
        assert UNKNOWN not in {each.kind for each in still_open(flown, axis)}, axis
    (one_,) = [each for each in found(flown[derivation(flown, 'X')].steps[-1]) if each.kind == APART]
    # a tenth of the highest of the three at each line is 10 dB, and no one of them is that all through a band
    assert 9.0 < one_.measured < 10.0 and one_.limit == ct.APART_DB and one_.channel_name == '50Z+'
    assert 'the 3 tests, one after another, would be over the level of Field' in one_.details['sheet']
    assert severity_of(APART, KINDS[APART][3]) == 'look' and 'at 50Z+' in said.said
    # and a test changed since is not known again
    flown[names['Y']].ordinate = flown[names['Y']].ordinate * 2.0
    assert UNKNOWN in {each.kind for each in still_open(flown, 'Y')}


def test_a_test_compared_again_with_a_field_that_fits_leaves_nothing_of_the_first(flown):  # noqa: F811
    _names, given = axes(flown, scale=0.1)
    compared(flown, **given)
    assert APART in {each.kind for each in still_open(flown, 'X')}
    flown['Field'].ordinate = flown['Field'].ordinate * 10.0
    compared(flown, **{**given, 'exponent': 20.0}, service_seconds=60.0, test_seconds=60.0)
    assert not [each for each in found(flown[derivation(flown, 'X')].steps[-1]) if each.kind == APART]
    assert APART not in {each.kind for each in still_open(flown, 'X')}


def test_tests_under_the_field_are_said_too_and_time_in_service_counts(flown):  # noqa: F811
    _names, given = axes(flown, scale=1.0)
    compared(flown, **given, service_seconds=1e9)
    (low,) = [each for each in found(flown[derivation(flown, 'X')].steps[-1]) if each.kind == APART]
    assert low.measured < -ct.APART_DB and 'their damage, as a level' in low.details['sheet']
    # the event's own time, ten times 60 s, is taken where none is typed
    said = compared(flown, **given)
    assert '10 min' in said.said and 'Cruise along X' in str(said.views)


# ---- what has no number -------------------------------------------------------------------------


def test_what_has_no_number_says_what_to_give(one):
    for given, words in (
            ({'field': 'Test'}, 'they have none in common'),
            ({'points': '7Z+'}, 'has nothing at 7Z+'), ({'more': 'Nobody'}, 'is no random specification'),
            ({'more': 'Test'}, 'is named twice')):
        said = ask(one, COMPARE, **{**ASKED, **given})
        assert said.kind == 'refused' and words in said.said, said.said
    one.add('Rocks', level(0.04, ['RY+'], kind=Specification))
    said = ask(one, COMPARE, **{**ASKED, 'specification': 'Rocks'})
    assert said.kind == 'refused' and 'its drives are the base along X+' in said.said


def test_its_points_and_the_points_of_a_limit_are_picked_from_the_records_that_hold_them():
    offered = {(each.id, p.name): p.offers for each in OPERATIONS for p in each.params if p.offers}
    assert offered['project.compare_component_test', 'points'] == 'field.dofs'
    assert offered['project.response_limits', 'limited'] == 'source.dofs'
    assert offered['project.response_limits', 'watched'] == 'source.dofs'


def test_a_models_frfs_are_said_to_be_a_models_and_simulated_ones_simulated(one):
    assert 'measured on the component on its fixture' in str(compared(one).views)
    one['On Fixture'].source = SIM
    assert 'which is simulated' in str(compared(one).views)


def test_it_changes_nothing_and_an_agent_may_ask_it(one):
    before = list(one)
    done(one, COMPARE, **ASKED)
    assert list(one) == before
