"""The lab's gauges taken directly: a lab test's matrix at the component, at the level of each field
record. What it gives, what it says of itself, and how far each record is from the lab test at the gauges
both have. Every matrix here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import component_map as cm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.data import HARDWARE, SIM
from hertzforge.core.environment import how_mapped, marks_of

from .specify_states import RECORD, ask, done
from .test_specify_frf_map import (
    MADE,
    TWO,
    a_run,
    drives,
    forced,
    held,  # noqa: F401  (a fixture)
    in_an_event,
    made,
    mapped,
    with_one_more,
)
from .test_specify_mimo import CONTROLS, FIELD_F, GAUGES, G, found, last, matrix_of, psd_of

LAB = {'frfs': '', 'lab': 'Lab Run', 'bands': 'lab'}
N = len(GAUGES)


@pytest.fixture
def lab(held):  # noqa: F811
    """The bar with a lab test's matrix at its gauges and its component, and a map by the lab's gauges."""
    held.truth = a_run(held)
    made(held, 'By Lab', **LAB)
    return held


def field(p, name, factor=1.0, f=FIELD_F):
    """The lab test's own motion at the gauges, at `factor` times its power."""
    at = np.asarray(factor) * np.ones(len(f))
    p.add(name, psd_of(f, at[:, None, None] * p.truth[:, :N, :N], GAUGES))


def of_kind(p, kind):
    return [each for each in found(last(p)) if each.kind == kind]


@pytest.mark.parametrize('up_db', [0.0, 6.0])
def test_a_field_like_the_lab_test_gives_the_lab_matrix_at_the_fields_level(lab, up_db):
    field(lab, 'Alike', 10.0 ** (up_db / 10.0))
    got = matrix_of(mapped(lab, 'By Lab', 'Alike'), len(CONTROLS))
    want = 10.0 ** (up_db / 10.0) * lab.truth[:, N:, N:]
    np.testing.assert_allclose(got, want, atol=1e-9 * np.abs(want).max())
    (one,) = of_kind(lab, 'lab_gauges_difference')
    assert one.severity == 'look' and not one.details['known_difference']
    assert f'{up_db:+.1f} dB from Lab Run' in one.effect and 'They match there' in one.effect


def test_the_factor_is_one_to_a_line_by_the_power_over_all_the_shared_gauges(lab):
    """A field whose gauges are not alike: one real factor scales the whole matrix, so the coherence and
    the phase stay the lab test's, and a gauge with little motion does not decide it."""
    weights = np.sqrt(np.linspace(0.1, 4.0, N))
    tilt = np.linspace(1.0, 9.0, FIELD_F.size)
    s = tilt[:, None, None] * lab.truth[:, :N, :N] * np.outer(weights, weights)
    lab.add('Uneven', psd_of(FIELD_F, s, GAUGES))
    got = matrix_of(mapped(lab, 'By Lab', 'Uneven'), len(CONTROLS))
    factor = np.real(np.einsum('kii->k', s)) / np.real(np.einsum('kii->k', lab.truth[:, :N, :N]))
    want = factor[:, None, None] * lab.truth[:, N:, N:]
    np.testing.assert_allclose(got, want, atol=1e-9 * np.abs(want).max())
    assert np.linalg.eigvalsh(got).min() > -1e-9 * np.abs(got).max(), 'a motion that can exist'


def test_a_gauge_the_lab_test_does_not_have_does_not_scale_its_matrix(lab):
    """A lab test with four of the gauges, and a field at its level there and at a hundred times it at the
    others. A rigid band under it reads all of them; the band by the lab's gauges is as it is alone."""
    few = [*range(4), *range(N, N + len(CONTROLS))]
    lab.add('Few', psd_of(FIELD_F, lab.truth[:, few][:, :, few], [*GAUGES[:4], *CONTROLS]))
    apart = np.where(np.arange(N) < 4, 1.0, 10.0)
    lab.add('Loud Elsewhere', psd_of(FIELD_F, lab.truth[:, :N, :N] * np.outer(apart, apart), GAUGES))
    both = made(lab, 'Both', frfs='', lab='Few', geometry='Bar', bands='300-600: rigid\n600-: lab')
    assert set(both.inputs) > set(both.bands[1]['conditions']['gauges']) == set(GAUGES[:4])
    got = matrix_of(mapped(lab, 'Both', 'Loud Elsewhere'), len(CONTROLS))
    at = FIELD_F >= 600.0
    np.testing.assert_allclose(got[at], lab.truth[at][:, N:, N:], atol=1e-9 * np.abs(got).max())
    assert {round(each['level_db'], 6) for each in last(lab)['quality'][0]['against_the_lab_test']} == {0.0}


def test_a_line_the_lab_test_has_no_power_at_gives_a_number_from_those_beside_it(lab):
    """The record's power over the lab test's would be over nothing there; the line is left out of the
    map, which is read between the two on either side."""
    still = lab.truth.copy()
    still[5] = 0.0
    lab.add('Still', psd_of(FIELD_F, still, [*GAUGES, *CONTROLS]))
    said = ask(lab, 'make_component_map', **{**MADE, **LAB, 'lab': 'Still', 'name': 'By Still'}).said
    assert '1 line of Still inside its span has no level at the gauges' in said
    field(lab, 'Alike')
    got = matrix_of(mapped(lab, 'By Still', 'Alike'), len(CONTROLS))
    assert np.isfinite(got).all() and np.real(np.einsum('kii->k', got))[5] > 0.0


def test_the_interfaces_motions_are_the_rigid_body_of_the_lab_tests_points(lab):
    motions = made(lab, 'Motions', **LAB, give='interface', geometry='Bar')
    xyz = np.asarray(lab['Bar'].node_xyz)[[list(lab['Bar'].node_id).index(n) for n in (6, 23)]]
    arm, unit = xyz - np.asarray(motions.reference_point), np.eye(3)
    body = np.array([[*unit[a], *(np.cross(unit[k], arm[n])[a] for k in range(3))]
                     for n in range(2) for a in range(3)])
    rows = np.linalg.pinv(body)[[tc.MOTIONS.index(each) for each in motions.targets]]
    want = rows @ lab.truth[:, N:, N:] @ rows.T * G ** 2
    np.testing.assert_allclose(motions.bands[0]['matrix'], want, atol=1e-9 * np.abs(want).max())


def test_what_it_is_goes_with_it_in_the_mark_and_as_looks_and_notes(lab):
    field(lab, 'Alike')
    product = mapped(lab, 'By Lab', 'Alike')
    assert how_mapped(product) == 'lab gauges standing in 300 to 3000 Hz'
    assert marks_of(product)['predicted'], 'nobody measured the component in the field'
    (stands,), (scatter,) = (of_kind(lab, kind) for kind in (
        'lab_gauges_stand_in', 'lab_gauges_one_matrix'))
    assert (stands.severity, scatter.severity) == ('look', 'note')
    for words in ('one unit and one test', 'coherence and its phase are the lab test\'s for every record',
                  'nothing checks it at the component'):
        assert words in stands.details['sheet']
    assert 'a limit taken over the records understates it' in scatter.details['sheet']
    assert not any(each.person_only or each.severity == 'blocker' for each in found(last(lab)))
    assert 'nor for the lab test\'s own' in str(last(lab)['quality'])
    shown = ask(lab, 'make_component_map', **{**MADE, **LAB, 'keep': False, 'records': 'Alike'})
    assert cm.LAB_ALONE in shown.said
    (table,) = [each for each in shown.views if each['title'].startswith('Each Field Record')]
    assert {row[-1] for row in table['rows']} == {'Yes'} and len(table['rows']) == 3


@pytest.mark.parametrize('label, simulated', [(SIM, True), (HARDWARE, False)])
def test_a_simulated_lab_run_is_never_said_to_be_measured(lab, label, simulated):
    lab['Lab Run'].source = label
    made(lab, 'Of It', **LAB)
    field(lab, 'Alike')
    product = mapped(lab, 'Of It', 'Alike')
    (stands,) = of_kind(lab, 'lab_gauges_stand_in')
    assert ('from simulated data' in stands.details['sheet']) is simulated
    assert ('measured at the component' in stands.details['sheet']) is not simulated
    assert ('from simulated data' in how_mapped(product)) is simulated


def test_a_record_unlike_the_lab_test_is_a_known_difference_with_what_was_measured(lab):
    """Simulated: the lab's two drives and a third force. By hand from the two matrices at the gauges:
    the level of the one over the other, and what is left at each gauge once that is taken out."""
    with_one_more(lab, 'Gust', 3.0)
    mapped(lab, 'By Lab', 'Gust')
    (one,) = of_kind(lab, 'lab_gauges_difference')
    assert one.details['known_difference'] and one.details['sheet'].startswith('Known difference. ')
    assert one.severity == 'look' and one.measured > one.limit == cm.LAB_MATCH_DB
    assert 'in coherence' in one.effect and 'degrees in phase' in one.effect
    rows = last(lab)['quality'][0]['against_the_lab_test']
    got, ours = matrix_of(lab['Gust'], N), lab.truth[:, :N, :N]
    level = [np.real(np.einsum('kii->ki', s)) for s in (got, ours)]
    factor = level[0].sum(axis=1) / level[1].sum(axis=1)
    left = 10.0 * np.log10(factor[:, None] * level[1] / level[0])
    for k, (low, high) in enumerate(cm.octaves(300.0, 3000.0)):
        at = (low <= FIELD_F) & (FIELD_F <= high if k == 2 else FIELD_F < high)
        rms = np.sqrt(np.mean(left[at] ** 2, axis=0))
        assert rows[k]['left_db'] == pytest.approx(rms.max())
        assert rows[k]['left_at'] == GAUGES[int(rms.argmax())]
        width = np.gradient(FIELD_F)[at]
        assert rows[k]['level_db'] == pytest.approx(10.0 * np.log10(
            (level[0][at].sum(axis=1) * width).sum() / (level[1][at].sum(axis=1) * width).sum()))


@pytest.mark.parametrize('up_db, matches', [(5.9, True), (6.5, False)])
def test_a_lab_test_far_from_the_fields_level_does_not_match_it(lab, up_db, matches):
    field(lab, 'Louder', 10.0 ** (up_db / 10.0))
    mapped(lab, 'By Lab', 'Louder')
    assert {each['matches'] for each in last(lab)['quality'][0]['against_the_lab_test']} == {matches}
    (one,) = of_kind(lab, 'lab_gauges_difference')
    assert one.details['known_difference'] is not matches


@pytest.mark.parametrize('cross, key', [(0.6, 'coherence'), (np.exp(1j), 'phase_deg')])
def test_a_field_of_the_same_levels_and_other_cross_terms_does_not_match(lab, cross, key):
    """Coherence at 0.36 of the lab test's with the phase the same, and the phase of one gauge a radian
    off with the coherence the same."""
    turned = np.full((N, N), cross) if key == 'coherence' else np.ones((N, N), dtype=complex)
    if key == 'phase_deg':
        turned[:12, 12:], turned[12:, :12] = cross, np.conj(cross)
    turned[np.arange(N), np.arange(N)] = 1.0
    lab.add('Otherwise', psd_of(FIELD_F, lab.truth[:, :N, :N] * turned, GAUGES))
    mapped(lab, 'By Lab', 'Otherwise')
    for each in last(lab)['quality'][0]['against_the_lab_test']:
        other = 'phase_deg' if key == 'coherence' else 'coherence'
        assert each['left_db'] < 1e-6 and each[other] < 1e-6 < each[key]
        assert each['matches'] is False


def test_with_one_shared_gauge_nothing_says_whether_they_match(lab):
    done(lab, 'declare_region', name='One', channels=GAUGES[5])
    made(lab, 'By One', **LAB, region='One')
    with_one_more(lab, 'Gust', 3.0)
    mapped(lab, 'By One', 'Gust')
    assert {each['matches'] for each in last(lab)['quality'][0]['against_the_lab_test']} == {None}
    (one,) = of_kind(lab, 'lab_gauges_difference')
    assert one.details['known_difference'] and 'nothing at the shared gauges to say' in one.effect


def test_a_field_with_levels_alone_is_compared_in_level_alone(lab):
    lab.add('Levels', psd_of(FIELD_F, lab.truth[:, :N, :N] * np.eye(N), GAUGES))
    mapped(lab, 'By Lab', 'Levels')
    rows = last(lab)['quality'][0]['against_the_lab_test']
    assert {(each['coherence'], each['phase_deg'], each['matches']) for each in rows} == {
        (None, None, True)}


def test_between_its_lines_it_is_read_and_past_them_it_is_not(lab):
    f = FIELD_F[(FIELD_F >= 600.0) & (FIELD_F <= 2000.0)]
    keep = np.isin(FIELD_F, f)
    lab.add('Short Run', psd_of(f, lab.truth[keep], [*GAUGES, *CONTROLS]))
    both = made(lab, 'Both', frfs='Two Drives', lab='Short Run', geometry='Bar', bands='0-500: rigid\n500-: lab')
    assert [(each['low'], each['high'], each['route']) for each in both.bands] == [
        (0.0, 600.0, 'rigid'), (600.0, 2000.0, 'lab')]
    at = f[:-1] + 10.0
    s = forced(lab, at, [*GAUGES, *CONTROLS], TWO, drives(2, at, 5))
    lab.add('Between', psd_of(at, s[:, :N, :N], GAUGES))
    got = matrix_of(mapped(lab, 'Both', 'Between'), len(CONTROLS))
    level = [np.real(np.einsum('kii->k', each)) for each in (got, s[:, N:, N:])]
    assert np.median(np.abs(10.0 * np.log10(level[0] / level[1]))) < 1.0


def test_the_lab_test_is_no_record_of_the_field(lab):
    """Two field records give two sources, and the lab matrix is behind both and counted in none."""
    for name, up in (('Flight 1', 1.0), ('Flight 2', 4.0)):
        field(lab, name, up)
    life = in_an_event(lab, 'Flight 1', 'Flight 2')
    given = {'environment': life, 'map': 'By Lab', 'name': 'Of the Box'}
    said = ask(lab, 'derive_for_component', **given, keep=True)
    assert said.kind == 'ok', said.said
    sources = lab['Of the Box'].event('Cruise')['sources']
    assert [each['mapped']['record'] for each in sources] == ['Flight 1', 'Flight 2']
    one, two = (matrix_of(lab[each['object']], len(CONTROLS)) for each in sources)
    np.testing.assert_allclose(two, 4.0 * one, atol=1e-9 * np.abs(two).max())
    again = ask(lab, 'derive_for_component', **given, keep=False)
    for answer in (said, again):
        (table,) = [each for each in answer.views if each['title'].startswith('Each Field Record')]
        assert {row[0] for row in table['rows']} == {'Flight 1', 'Flight 2'}
        assert 'Field record and lab test at the shared gauges' in answer.said
    assert 'Scatter is of the level alone' in said.said


def test_it_is_saved_and_read_back_whole_and_an_agent_may_make_it(lab, tmp_path):
    whole = lab['By Lab']
    assert ComponentMap.from_dict(whole.as_dict(), whole.arrays()) == whole
    del lab.truth
    lab.save(tmp_path / 'bar.hforge')
    again = Project.open(tmp_path / 'bar.hforge')['By Lab']
    assert again == whole
    np.testing.assert_array_equal(again.bands[0]['at_gauges'], whole.bands[0]['at_gauges'])
    lab.rename('Lab Run', 'Shaker Run')
    assert lab['By Lab'].read('lab')['name'] == 'Shaker Run' and not lab['By Lab'].changed_since(lab)
    for bands in ('lab', 'measured'):
        said = ask(lab, 'make_component_map', 'helper', **{
            **MADE, 'frfs': '', 'lab': 'Shaker Run', 'bands': bands, 'name': f'Theirs {bands}'})
        assert said.kind == 'ok', said.said
        assert lab[f'Theirs {bands}'].bands[0]['chosen']['by'] != 'person'
        assert ask(lab, 'map_to_component', 'helper', source='Flight', map=f'Theirs {bands}',
                   **RECORD).kind == 'ok'


def test_the_form_says_what_it_needs(lab):
    asked = {**MADE, 'bands': '', 'keep': False, 'frfs': ''}
    assert 'name the matrix of a lab test that gauged the component' in ask(
        lab, 'make_component_map', **asked).said
    lab.add('Face Only', psd_of(FIELD_F, matrix_of(lab['Flight'], N), GAUGES))
    assert 'gauge the component in the lab test' in ask(
        lab, 'make_component_map', **asked, lab='Face Only').said
