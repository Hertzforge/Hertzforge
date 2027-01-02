"""The routes of a map to a component that go through FRFs: what they recover of a motion that is known,
what they say of themselves, and what they do between and past the lines they hold. Every matrix and
every FRF here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import component_map as cm
from hertzforge.core import frf_map as fm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.data import HARDWARE, SIM, Frf, TimeHistory
from hertzforge.core.derivation import DerivationRecord, open_findings
from hertzforge.core.drive_prediction import through
from hertzforge.core.environment import PREDICTED, how_mapped, marks_of
from hertzforge.report import derivation as told

from .specify_states import RECORD, ask, done, state
from .test_specify_mimo import (
    CONTROLS,
    FIELD_F,
    FORCES,
    GAUGES,
    G,
    density,
    found,
    frfs_of,
    last,
    matrix_of,
    psd_of,
)

MADE = {'component': 'Box', 'region': 'Face', 'frfs': 'Lab FRFs', 'keep': True,
        'give': 'interface_points'}
#: a force location the lab test did not drive
ELSEWHERE = '13Y+'
#: a lab test with two drives, both across the bar in the other direction
TWO = ['9Z+', '34Z+']
#: a line every 5 Hz
FINE = np.arange(300.0, 3001.0, 5.0)


def frf_of(p, f, dofs, forces):
    """The simulated FRFs of the bar, in g/N, lines x DOFs x forces."""
    values = p['Bar Modes'].synthesize_frf(
        f, [each for each in dofs for _ in forces], [each for _ in dofs for each in forces], power=2)
    return np.asarray(values).T.reshape(len(f), len(dofs), len(forces)) / G


def forced(p, f, dofs, forces, drive):
    """The matrix at `dofs` under a matrix of forces, in g."""
    return through(frf_of(p, f, dofs, forces), drive)


def drives(n, f=FIELD_F, seed=3):
    """Forces that are partly coherent and out of phase, in newtons."""
    return density(n, seed, looks=n + 6, lines=len(f)) * 100.0


@pytest.fixture
def held():
    """A bar with a component on nodes 6 and 23, FRFs from the lab's six drives to the gauges and the
    component, and a field matrix made of forces at the same six points."""
    p, _names = state('field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='6\n23')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    done(p, 'declare_region', name='Four', channels='\n'.join(GAUGES[:4]))
    dofs = [*GAUGES, *CONTROLS]
    p.add('Lab FRFs', frfs_of(FIELD_F, frf_of(p, FIELD_F, dofs, FORCES), dofs, FORCES))
    p.add('Two Drives', frfs_of(FIELD_F, frf_of(p, FIELD_F, dofs, TWO), dofs, TWO))
    p.add('Flight', psd_of(FIELD_F, forced(p, FIELD_F, GAUGES, FORCES, drives(6)), GAUGES))
    return p


def made(p, name='Measured', bands='measured', **given):
    (added,) = done(p, 'make_component_map', **{**MADE, 'name': name, 'bands': bands, **given})
    return p[added]


def mapped(p, name='Measured', source='Flight'):
    (added,) = done(p, 'map_to_component', source=source, map=name, **RECORD)
    return p[added]


def off_db(got, want):
    a, b = (np.real(np.einsum('kii->ki', each)) for each in (got, want))
    return np.abs(10.0 * np.log10(a / b))


def test_a_field_forced_where_the_lab_drove_is_recovered_whole(held):
    """Levels, coherence and phase, whatever the forces were: they are coherent and out of phase, so a
    conjugate taken wrong would show."""
    band = made(held).bands[0]
    want = forced(held, FIELD_F, CONTROLS, FORCES, drives(6))
    got = matrix_of(mapped(held), len(CONTROLS))
    np.testing.assert_allclose(got, want, rtol=0, atol=1e-9 * np.abs(want).max())
    assert np.abs(np.imag(want)).max() > 0.01 * np.abs(want).max(), 'or a conjugate would not show'
    said = band['conditions']
    assert said['forces'] == FORCES and said['gauges'] == GAUGES and said['read'] == 'Lab FRFs'
    assert said['inverse'] == 'truncated' and said['stretched'] == []
    at = np.linalg.cond(frf_of(held, FIELD_F, GAUGES, FORCES)
                        / np.sqrt(np.mean(np.sum(np.abs(frf_of(held, FIELD_F, GAUGES, FORCES)) ** 2,
                                                 axis=1), axis=0)))
    assert max(each['condition'] for each in said['by_octave']) == pytest.approx(at.max())
    assert {tuple(each['rank']) for each in said['by_octave']} == {(6, 6)}


def test_the_interfaces_motions_are_the_rigid_body_of_its_points(held):
    points = made(held)
    motions = made(held, 'Motions', give='interface', geometry='Bar')
    assert motions.targets and motions.targets == [each for each in tc.MOTIONS
                                                  if each in motions.targets]
    xyz = np.asarray(held['Bar'].node_xyz)[[list(held['Bar'].node_id).index(n) for n in (6, 23)]]
    arm = xyz - np.asarray(motions.reference_point)
    unit = np.eye(3)
    body = np.array([[*unit['XYZ'.index(d[-2])], *(np.cross(unit[k], arm[('6', '23').index(d[:-2])])[
        'XYZ'.index(d[-2])] for k in range(3))] for d in points.targets])
    at = [tc.MOTIONS.index(each) for each in motions.targets]
    np.testing.assert_allclose(motions.bands[0]['matrix'],
                               np.linalg.pinv(body)[at] @ points.bands[0]['matrix'], atol=1e-9)


@pytest.mark.parametrize('label, typed, route, words, note', [
    (HARDWARE, 'measured', 'measured', 'carried through a measured map', ''),
    (HARDWARE, 'predicted', 'measured', 'carried through a measured map', 'says itself'),
    (SIM, 'measured', 'measured', 'carried through a measured map (from simulated data)', 'does not say'),
    (SIM, 'predicted', 'predicted', 'carried through a model\'s FRFs', 'does not say'),
    (PREDICTED, 'measured', 'predicted', 'carried through a model\'s FRFs', 'says itself'),
])
def test_the_mark_says_whose_frfs_and_a_models_are_never_called_measured(
        held, label, typed, route, words, note):
    frf = held['Lab FRFs']
    frf.source = SIM if label == PREDICTED else label
    if label == PREDICTED:
        frf.comment = [f'{PREDICTED}: of the bar'] * frf.num_records
    said = ask(held, 'make_component_map', **{**MADE, 'name': 'Map', 'bands': typed}).said
    assert (note in said) if note else 'does not say' not in said
    assert held['Map'].bands[0]['route'] == route
    product = mapped(held, 'Map')
    assert how_mapped(product) == f'{words} 300 to 3000 Hz' and marks_of(product)['predicted']
    assert 'a prediction and not a measurement' in last(held)['note']
    (rests,) = [each for each in found(last(held)) if each.kind == 'rests_on_frf_map']
    assert words in rests.details['sheet'] and '6 forces' in rests.details['sheet']
    assert ('a model\'s prediction' in rests.details['sheet']) is (route == 'predicted')


@pytest.mark.parametrize('typed', ['', 'measured', 'predicted'])
def test_frfs_estimated_from_a_run_are_a_tests_whatever_the_bands_say(held, typed):
    run = TimeHistory(np.arange(64) / 64.0, np.ones((1, 64)), response_dof=['13Y+'],
                      ordinate_dim='force')
    run.source = held['Lab FRFs'].source = SIM
    held.add('Lab Run', run)
    held.provenance['Lab FRFs'] = {'source': 'Lab Run', 'verb': 'frf'}
    said = ask(held, 'make_component_map', **{**MADE, 'name': 'Map', 'bands': typed,
                                              'keep': bool(typed)})
    table = next(each for each in said.views if each.get('columns', [''])[0] == 'Route')
    can = {row[0]: row[1] for row in table['rows']}
    assert not can['Measured map'].startswith('No') and can['Model\'s FRFs'].startswith('No')
    assert 'does not say' not in said.said
    if typed:
        assert held['Map'].bands[0]['route'] == 'measured'
        assert '(from simulated data)' in how_mapped(mapped(held, 'Map'))


@pytest.mark.parametrize('listed', [True, False], ids=['a source mapped', 'a step that maps'])
@pytest.mark.parametrize('whose, said', [('the lab', 'none'), ('a model', '**in it**')])
def test_a_field_record_through_a_measured_map_puts_no_models_prediction_in_the_test(
        held, whose, said, listed):
    if whose == 'a model':
        held['Lab FRFs'].comment = [f'{PREDICTED}: of the bar'] * held['Lab FRFs'].num_records
    done(held, 'add_environment_source', environment='Life', event='Cruise', source='Flight',
         source_class='field')
    made(held, 'Way')
    if listed:
        done(held, 'derive_for_component', environment='Life', map='Way', keep=True)
        name, record = next((name, each) for name, each in held.items()
                            if isinstance(each, DerivationRecord) and name != 'Record')
        source = next(each['object'] for each in held[record.environment].event('Cruise')['sources']
                      if each['mapped']['record'] == 'Flight')
    else:
        mapped(held, 'Way')
        name, source = 'Record', last(held)['produced'][0]['name']
    (limit,) = done(held, 'combine_sources', derivation=name, source=source, records='1',
                    statistic='envelope', keep=True)
    done(held, 'shape_profile', derivation=name, limit=limit, max_breakpoints=8, keep=True)
    accept_no_check(held)
    done(held, 'issue_derivation', derivation=name, by='A. Person', with_open=True)
    (row,) = [line for block in told.sheet_report(held).blocks
              for line in block.get('text', '').splitlines() if line.startswith('| Data in it')]
    assert f'Model predictions: {said} |' in row


def test_the_routes_are_said_before_a_map_is_made(held):
    asked = {**MADE, 'keep': False}
    none = ask(held, 'make_component_map', **{**asked, 'frfs': ''}).said
    assert 'name the FRFs of a system-level lab test' in none and 'name the FRFs of a model' in none
    said = ask(held, 'make_component_map', **asked).said
    assert '6 forces seen by 24 gauges, a rank of 6 used at a condition up to' in said
    few = ask(held, 'make_component_map', **{**asked, 'region': 'Four'}).said
    assert '4 gauges for 6 forces' in few


def test_with_fewer_gauges_than_forces_the_map_is_made_and_says_what_it_is_stretched_by(held):
    made(held, region='Four')
    want = forced(held, FIELD_F, CONTROLS, FORCES, drives(6))
    off = off_db(matrix_of(mapped(held), len(CONTROLS)), want)
    assert np.isfinite(off).all() and np.median(off) > 1.0, 'in dB: it is not the truth'
    (stretched,) = [each for each in found(last(held)) if each.kind == 'frf_map_stretched']
    assert '4 gauges for 6 forces' in stretched.details['sheet'] and stretched.severity == 'look'


def test_a_force_no_gauge_tells_from_another_is_dropped_and_said(held):
    """Two of the drives at one place: the gauges see one direction of the two, and the field, forced
    by both, is still recovered."""
    forces = [*FORCES, '40Z+']
    dofs = [*GAUGES, *CONTROLS]
    h = frf_of(held, FIELD_F, dofs, FORCES)
    held.add('Twice', frfs_of(FIELD_F, np.concatenate([h, 3.0 * h[:, :, :1]], axis=2), dofs, forces))
    band = made(held, frfs='Twice').bands[0]
    assert {tuple(each['rank']) for each in band['conditions']['by_octave']} == {(6, 6)}
    assert band['conditions']['inverse'] == 'truncated'
    assert 'tell only 6 of 7 directions apart' in band['conditions']['stretched'][0]
    want = forced(held, FIELD_F, CONTROLS, FORCES, drives(6))
    assert off_db(matrix_of(mapped(held), len(CONTROLS)), want).max() < 1e-6


def test_the_inverse_is_chosen_by_the_conditioning_and_can_be_typed():
    """A direction that is under the limit at some lines and not at others takes the weight, which
    changes smoothly; one that is under it at all of them is dropped."""
    lines = np.linspace(0.0, 1.0, 40)
    weak = np.where(lines < 0.5, 0.02, 0.005)
    u, _r = np.linalg.qr(np.random.default_rng(1).normal(size=(5, 2)))
    sigma = {name: np.stack([np.ones(40), each], axis=1) for name, each in (
        ('sound', np.full(40, 0.5)), ('comes and goes', weak), ('never', np.full(40, 0.005)))}
    picked = {name: fm.chosen_inverse(each)[0] for name, each in sigma.items()}
    assert picked == {'sound': 'truncated', 'comes and goes': 'tikhonov', 'never': 'truncated'}
    # the weak direction is of two forces together, so scaling each of them leaves it weak
    v = np.array([[1.0, 1.0], [1.0, -1.0]]) / np.sqrt(2.0)
    frf_at = np.einsum('ia,ka,ja->kij', u, sigma['comes and goes'], v)
    at = np.repeat(v[None, 1:], 40, axis=0)
    # what the target gives for a unit of the weak direction, by hand: 1/sigma, nothing, or
    # sigma/(sigma^2 + w)
    for inverse, want in (('truncated', np.where(weak >= 0.01, 1.0 / weak, 0.0)),
                          ('tikhonov', weak / (weak ** 2 + fm.WEIGHT)), ('', None)):
        got = fm.transmissibility(frf_at.astype(complex), at.astype(complex), inverse=inverse)
        if want is None:
            assert got.inverse == 'tikhonov' and 'from 1 to 2' in got.why
            continue
        np.testing.assert_allclose(got.matrix[:, 0] @ u[:, 1], want, rtol=1e-9, atol=1e-9)
        assert got.inverse == inverse


def test_a_unit_of_a_force_does_not_decide_what_is_dropped(held):
    """One drive in volts and the others in newtons: its column is a thousand times as large."""
    dofs = [*GAUGES, *CONTROLS]
    h = frf_of(held, FIELD_F, dofs, FORCES) * np.array([1000.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    held.add('Mixed', frfs_of(FIELD_F, h, dofs, FORCES))
    one, two = made(held), made(held, 'Mixed Map', frfs='Mixed')
    np.testing.assert_allclose(one.bands[0]['matrix'], two.bands[0]['matrix'], atol=1e-9)


def test_between_the_lines_a_record_is_given_what_a_map_on_its_own_lines_gives(held):
    """The map on lines 20 Hz apart, applied halfway between them, against the truth there. Two pairs
    of the bar's resonances are inside the band."""
    at = FIELD_F[:-1] + 10.0
    drive = drives(6, at)
    held.add('Between', psd_of(at, forced(held, at, GAUGES, FORCES, drive), GAUGES))
    made(held)
    got = matrix_of(mapped(held, source='Between'), len(CONTROLS))
    want = forced(held, at, CONTROLS, FORCES, drive)
    modes = held['Bar Modes'].frequency
    assert ((modes > at[0]) & (modes < at[-1])).sum() == 4
    assert off_db(got, want).max() < 0.02, 'in dB, each point at each line'


def test_a_peak_of_the_map_itself_is_followed_across_its_lines(held):
    """One force and one gauge: the map peaks where that gauge stands still, and turns by half a cycle
    there. On lines 5 Hz apart, read halfway between them, against the map worked out there."""
    at = FINE[:-1] + 2.5

    def worked_out(f):
        h = frf_of(held, f, ['1Z+', '6Z+'], ['9Z+'])
        return fm.transmissibility(h[:, :1], h[:, 1:]).matrix[:, 0, 0]

    want = worked_out(at)
    got = fm.between_lines(FINE, worked_out(FINE), at)
    assert np.abs(want).max() > 10.0 * np.abs(want).min(), 'there is a peak to go across'
    assert np.abs(20.0 * np.log10(np.abs(got / want))).max() < 0.25, 'in dB'


def test_nothing_is_given_past_the_lines_and_the_band_that_meets_it_takes_them(held):
    f = FIELD_F[(FIELD_F >= 600.0) & (FIELD_F <= 2000.0)]
    dofs = [*GAUGES, *CONTROLS]
    held.add('Short', frfs_of(f, frf_of(held, f, dofs, FORCES), dofs, FORCES))
    alone = made(held, 'Alone', frfs='Short')
    assert [(each['low'], each['high']) for each in alone.bands] == [(600.0, 2000.0)]
    product = mapped(held, 'Alone')
    assert (product.abscissa[0], product.abscissa[-1]) == (600.0, 2000.0)
    notes = str(last(held)['quality'])
    assert 'is in no band of the map' in notes
    both = made(held, 'Both', frfs='Short', geometry='Bar',
                bands='0-500: rigid\n500-2400: measured\n2400-: nearest')
    assert [(each['low'], each['high'], each['route']) for each in both.bands] == [
        (0.0, 600.0, 'rigid'), (600.0, 2000.0, 'measured'), (2000.0, None, 'nearest')]
    assert mapped(held, 'Both').abscissa.size == FIELD_F.size
    # what was asked and cut is said, and neither what goes on in another band nor a route with no end typed
    made(held, 'Cut', frfs='Short', bands='700-2400: measured')
    mapped(held, 'Cut')
    (cut,) = [each for each in found(last(held)) if each.kind == 'band_cut_to_data']
    assert cut.severity == 'note' and '700 to 2400 Hz was asked of what holds 600 to 2000 Hz' in \
        cut.details['sheet']
    assert not [each for one in (alone, both) for each in one.findings('Any')
                if each.kind == 'band_cut_to_data']
    # a person said where a stated level holds, so it does not go on
    stated = made(held, 'Stated', frfs='Short', basis='As the last test',
                  bands='500-2400: measured\n2400-: stated 0.01 g^2/Hz')
    assert [(each['low'], each['high']) for each in stated.bands] == [(600.0, 2000.0), (2400.0, None)]
    said = ask(held, 'make_component_map', **{**MADE, 'name': 'Off', 'frfs': 'Short',
                                              'bands': '2200-2600: measured'})
    assert said.kind != 'ok' and 'nothing is extrapolated' in said.said


def test_the_map_itself_is_not_read_past_its_lines(held):
    """A map whose band says more than its lines hold, as one built by hand may."""
    whole = made(held)
    band = {**whole.bands[0], 'low': 0.0, 'high': None}
    keep = whole.bands[0]['lines'] <= 1000.0
    for name in ('matrix', 'lines', 'directions'):
        band[name] = band[name][keep]
    wide = ComponentMap('points', whole.inputs, whole.targets, [band])
    s = np.repeat(np.eye(len(GAUGES))[None], FIELD_F.size, axis=0)
    out = wide.apply(FIELD_F, s)
    assert out.frequency[-1] == 1000.0
    assert 'past the lines the map holds, and nothing is extrapolated' in out.notes[0]


def test_it_is_saved_and_read_back_whole_and_follows_a_rename(held, tmp_path):
    whole = made(held)
    assert ComponentMap.from_dict(whole.as_dict(), whole.arrays()) == whole
    held.save(tmp_path / 'bar.hforge')
    again = Project.open(tmp_path / 'bar.hforge')['Measured']
    assert again == whole and again.sha256 == whole.sha256
    for name in ('matrix', 'lines', 'directions'):
        np.testing.assert_array_equal(again.bands[0][name], whole.bands[0][name])
    # an array that is not the one it says it holds is refused
    odd = {**whole.arrays(), 'lines_0': whole.bands[0]['lines'] + 1.0}
    with pytest.raises(ValueError, match='lines of 300 to 3000 Hz'):
        ComponentMap.from_dict(whole.as_dict(), odd)
    held.rename('Lab FRFs', 'Shaker FRFs')
    now = held['Measured']
    assert now.read('frfs')['name'] == now.bands[0]['conditions']['read'] == 'Shaker FRFs'
    assert 'Shaker FRFs' in now.bands[0]['conditions']['runs']
    assert now.made_with['frfs'] == 'Shaker FRFs' and not now.changed_since(held)


def test_frfs_of_another_quantity_and_the_other_way_give_the_same_map(held):
    """Displacement per force, and one gauge read against its positive direction."""
    one = made(held)
    held.add('Moved', copy.deepcopy(held['Lab FRFs']))
    frf: Frf = held['Moved']
    frf.ordinate = frf.ordinate / -(2.0 * np.pi * FIELD_F) ** 2
    frf.ordinate_dim = ['length/force'] * frf.num_records
    turned = [k for k, each in enumerate(frf.response_dof) if each == GAUGES[0]]
    frf.ordinate[turned] *= -1.0
    for k in turned:
        frf.response_dof[k] = GAUGES[0][:-1] + '-'
    two = made(held, 'Moved Map', frfs='Moved')
    np.testing.assert_allclose(one.bands[0]['matrix'], two.bands[0]['matrix'], atol=1e-9)


# ---- the share of the field it carries ----------------------------------------------------------


def with_one_more(p, name, power, f=FIELD_F, drove=TWO):
    """A field forced where the lab drove and at one more point, by an independent force of `power`
    times the others' own."""
    n = len(drove)
    drive = np.zeros((len(f), n + 1, n + 1), dtype=complex)
    drive[:, :n, :n] = drives(n, f)
    drive[:, n, n] = power * np.real(np.einsum('kii->k', drive[:, :n, :n])) / n
    at = [*drove, ELSEWHERE]
    p.add(name, psd_of(f, forced(p, f, GAUGES, at, drive), GAUGES))
    return forced(p, f, CONTROLS, at, drive)


def shares_of(p):
    """The share of the last matrix mapped, an octave at a time, as the step holds it."""
    return [each['share'] for each in last(p)['quality'][0]['share_of_the_field']]


def test_a_force_the_lab_never_drove_gives_a_share_under_one_and_an_error(held):
    """Simulated, for a lab test with two drives: with the field forced there the map gives the truth
    and carries all of it. With a third force, of three times the others' power, it carries 0.76, 0.73
    and 0.89 of it by octave, and is up to 24 dB off at the component, 1.2 dB in the median."""
    made(held, frfs='Two Drives')
    want = with_one_more(held, 'Alike', 0.0)
    assert off_db(matrix_of(mapped(held, source='Alike'), len(CONTROLS)), want).max() < 1e-6
    assert shares_of(held) == pytest.approx([1.0] * 3, abs=1e-9)
    want = with_one_more(held, 'Gust', 3.0)
    off = off_db(matrix_of(mapped(held, source='Gust'), len(CONTROLS)), want)
    assert shares_of(held) == pytest.approx([0.76, 0.73, 0.89], abs=0.01)
    assert off.max() == pytest.approx(24.5, abs=0.5) and np.median(off) == pytest.approx(1.2, abs=0.1)
    # by hand: the part of the power in the columns of the FRFs to the gauges
    s = matrix_of(held['Gust'], len(GAUGES))
    u = np.linalg.svd(frf_of(held, FIELD_F, GAUGES, TWO), full_matrices=False)[0]
    inside = np.real(np.einsum('kgi,kgh,khi->k', u.conj(), s.conj(), u))
    whole = np.real(np.einsum('kgg->k', s))
    for k, (low, high) in enumerate(cm.octaves(300.0, 3000.0)):
        at = (low <= FIELD_F) & (FIELD_F <= high if k == 2 else FIELD_F < high)
        width = np.gradient(FIELD_F[at])
        assert shares_of(held)[k] == pytest.approx(
            (inside[at] * width).sum() / (whole[at] * width).sum())


def test_a_high_share_does_not_show_the_map_is_right(held):
    """Simulated: six drives make nearly every motion of the bar at its gauges, so the map carries 0.97
    of a field forced somewhere else, and is 27 dB off at a line."""
    made(held)
    want = with_one_more(held, 'Elsewhere', 1e4, drove=FORCES)
    off = off_db(matrix_of(mapped(held, source='Elsewhere'), len(CONTROLS)), want)
    assert min(shares_of(held)) > 0.95 and off.max() > 20.0
    (one,) = [each for each in found(last(held)) if each.kind.startswith('field_')]
    assert one.kind == 'field_share' and cm.SHARE_IS_NOT_PROOF in one.details['sheet']


def test_a_low_share_is_a_look_and_a_high_one_a_note_that_proves_nothing(held):
    made(held, frfs='Two Drives')
    for name, power, kinds in (('Small', 1e-4, {'field_share'}), ('Large', 1e4, {'field_outside_map'})):
        with_one_more(held, name, power)
        answer = ask(held, 'map_to_component', source=name, map='Measured', **RECORD)
        of = {each.kind: each for each in found(last(held)) if each.kind.startswith('field_')}
        assert set(of) == kinds, shares_of(held)
        (one,) = of.values()
        assert one.record_name == name and not one.person_only
        assert 'does not show that the map is right' in one.details['sheet']
        assert 'does not show that the map is right' in answer.said
        assert one.measured == pytest.approx(min(shares_of(held)))
        assert one.severity == ('look' if name == 'Large' else 'note')
        if name == 'Large':
            assert 'the map is incomplete' in one.details['sheet'] and 'nine bands in ten' in one.effect


def test_with_no_gauge_to_spare_the_share_is_not_judged(held):
    made(held, region='Four')
    mapped(held)
    assert shares_of(held) == [None] * 3
    (one,) = [each for each in found(last(held)) if each.kind.startswith('field_')]
    assert one.kind == 'field_share_not_judged' and '4 gauges for 6 independent forces' in one.details['sheet']


SPLIT = {'component': 'Box', 'region': 'Face', 'geometry': 'Bar', 'frfs': 'Two Drives',
         'give': 'interface_points'}


@pytest.mark.parametrize('power, routes, beside', [
    (0.0, ['nearest', 'measured', 'nearest'], False),           # it carries all of the field
    (1.0, ['nearest', 'measured'], True),                       # between the two limits, then over
    (1e4, ['nearest'], False),                                  # it carries little
])
def test_the_split_suggested_goes_by_the_share(held, power, routes, beside):
    with_one_more(held, 'Gust', power)
    given = {**SPLIT, 'records': 'Gust', 'name': 'Split', 'bands': 'suggested'}
    shown = ask(held, 'make_component_map', **given)
    whole = made(held, 'Split', **{k: v for k, v in given.items() if k != 'name'})
    got = [each['route'] for each in whole.bands]
    assert list(dict.fromkeys(got)) == list(dict.fromkeys(routes))
    # to the last line of the field record that is named
    assert whole.bands[0]['low'] == 0.0 and whole.bands[-1]['high'] == held['Gust'].abscissa[-1]
    assert ('neither it nor this route is preferred' in shown.said.lower()) is beside
    assert ('As good a choice here' in shown.said) is beside
    if power > 1.0:                             # octaves of 0.53, 0.25 and 0.48, taken as one band
        assert any('carries 0.25 of' in each['why'] for each in whole.bands)
    held_by = [each for each in whole.made_from if each['as'] == 'record']
    assert [each['name'] for each in held_by] == ['Gust']
    # the map is there to be chosen, whatever its share
    assert made(held, 'Mine', frfs='Two Drives', records='Gust').bands[0]['route'] == 'measured'


def test_with_no_field_named_neither_is_preferred_and_the_form_says_what_to_name(held):
    said = ask(held, 'make_component_map', **{**SPLIT, 'bands': ''}).said
    assert 'name a field matrix' in said and 'As good a choice here' in said
    seen = ask(held, 'make_component_map', **{**SPLIT, 'bands': '', 'frfs': 'Lab FRFs', 'records': 'Flight'}).said
    assert cm.SHARE_IS_NOT_PROOF in seen and 'Most of the motion is carried' in seen


def in_an_event(p, *names):
    """The matrices as field records of one event of an environment."""
    life = 'Service'
    done(p, 'new_environment', name=life)
    done(p, 'add_environment_event', environment=life, event='Cruise', kind='random',
         duration_s=60.0, occurrences=1)
    for name in names:
        done(p, 'add_environment_source', environment=life, event='Cruise', source=name,
             source_class='field')
    return life


def test_deriving_for_the_component_shows_the_share_of_each_record_before_and_after(held):
    made(held, frfs='Two Drives')
    with_one_more(held, 'Gust', 1e4)
    life = in_an_event(held, 'Flight', 'Gust')
    given = {'environment': life, 'map': 'Measured', 'name': 'Of the Box'}
    for keep in (False, True, False):               # before, as it is made, and once it stands
        said = ask(held, 'derive_for_component', **given, keep=keep)
        assert said.kind == 'ok', said.said
        (table,) = [each for each in said.views if each['title'].startswith('Share of the Field')]
        of = {name: [float(row[2]) for row in table['rows'] if row[0] == name]
              for name in ('Flight', 'Gust')}
        assert len(of['Gust']) == 3 and max(of['Gust']) < 0.6, of
        assert 'Field motion the map does not carry' in said.said
        assert cm.SHARE_IS_NOT_PROOF in said.said


def test_a_recording_changed_behind_the_maps_frfs_is_told_until_they_are_computed_again(held):
    """The recording of a lab run changes and its FRFs are left as they were: the hash of what the map
    was made from is the same, and the project knows the FRFs are out of date."""
    rate, count = 8192.0, 16384
    rng = np.random.default_rng(8)
    dofs = [*GAUGES, *CONTROLS]
    run = TimeHistory(np.arange(count) / rate, rng.normal(size=(len(dofs) + 2, count)),
                      response_dof=[*dofs, *TWO],
                      ordinate_dim=['acceleration'] * len(dofs) + ['force'] * 2)
    run.source = SIM
    held.add('Bench Run', run)
    frfs = held.compute_frfs('Bench Run', 'H1')
    made(held, frfs=frfs)
    life = in_an_event(held, 'Flight')
    given = {'map': 'Measured', 'keep': True}
    assert ask(held, 'derive_for_component', environment=life, name='Of the Box', **given).kind == 'ok'
    (record,) = [each for each in held.values() if isinstance(each, DerivationRecord)
                 and each.environment == 'Of the Box']

    def told():
        own = held['Of the Box']
        return [each.finding for each in open_findings(held, record, own, own.event('Cruise'))
                if each.kind == 'mapped_since']

    assert not told() and not held['Measured'].out_of_date(held)
    held['Bench Run'].ordinate = np.asarray(held['Bench Run'].ordinate) * 1.5
    assert held.stale() == {frfs: 'its source\'s values have changed'} == held['Measured'].out_of_date(held)
    assert not held['Measured'].changed_since(held)
    (words,) = told()
    assert f'{frfs}, which Measured was made from or checked with, is out of date itself' in words
    said = ask(held, 'derive_for_component', environment='Of the Box', **given)
    assert said.kind == 'ok' and 'compute it again' in said.said and told(), 'no map made again clears it'
    held.refresh(frfs)
    assert not held['Measured'].out_of_date(held) and 'changed' in told()[0]
    assert ask(held, 'derive_for_component', environment='Of the Box', **given).kind == 'ok' and not told()


# ---- from a run's responses alone ---------------------------------------------------------------


def a_run(p, name='Lab Run', noise=0.0, drove=TWO, f=FIELD_F, seed=5):
    """The lab test's own matrix, at the gauges and at the component, with noise on each gauge of
    `noise` times its level, and none at the component."""
    dofs = [*GAUGES, *CONTROLS]
    s = forced(p, f, dofs, drove, drives(len(drove), f, seed))
    k = np.arange(len(GAUGES))
    s[:, k, k] *= 1.0 + noise
    p.add(name, psd_of(f, s, dofs))
    return s


ALONE = {'frfs': '', 'lab': 'Lab Run'}


def test_the_responses_alone_give_the_map_the_drives_give_where_there_is_no_noise(held):
    a_run(held)
    by_drives = made(held, 'By Drives', frfs='Two Drives')
    alone = made(held, 'Alone', **ALONE)
    largest = np.abs(by_drives.bands[0]['matrix']).max()
    np.testing.assert_allclose(alone.bands[0]['matrix'], by_drives.bands[0]['matrix'],
                               atol=1e-6 * largest)
    # another field from the same two places, through the map from that run
    want = with_one_more(held, 'Alike', 0.0)
    assert off_db(matrix_of(mapped(held, 'Alone', 'Alike'), len(CONTROLS)), want).max() < 1e-4


def test_noise_on_the_reference_gauges_makes_it_low(held):
    """Simulated, one gauge and one drive, where it can be worked out: noise of half the gauge's
    level gives 1/1.5 of the map, so a field with none is 3.5 dB low. With all 24 gauges it is low at
    every line too, by 0.27 dB in the median."""
    s = a_run(held, noise=0.5, drove=['9Z+'])
    at = [GAUGES.index('10Z+')]
    points = np.arange(len(GAUGES), len(GAUGES) + len(CONTROLS))
    got = fm.from_responses(s[:, at][:, :, at], s[:, points][:, :, at]).matrix[:, :, 0]
    h = frf_of(held, FIELD_F, ['10Z+', *CONTROLS], ['9Z+'])[:, :, 0]
    np.testing.assert_allclose(got, h[:, 1:] / h[:, :1] / 1.5, atol=1e-9 * np.abs(got).max())
    a_run(held, 'Noisy Run', noise=0.5)
    made(held, 'Noisy', frfs='', lab='Noisy Run')
    want = with_one_more(held, 'Alike', 0.0)
    got = matrix_of(mapped(held, 'Noisy', 'Alike'), len(CONTROLS))
    over = 10.0 * np.log10(np.real(np.einsum('kii->k', got)) / np.real(np.einsum('kii->k', want)))
    assert over.max() < 0.0 and np.median(over) == pytest.approx(-0.27, abs=0.03), 'in dB'


def test_a_map_from_the_responses_alone_says_what_it_is_and_what_it_holds_for(held):
    a_run(held)
    shown = ask(held, 'make_component_map', **{**MADE, **ALONE, 'keep': False}).said
    assert cm.RESPONSES_ALONE in shown
    band = made(held, **ALONE).bands[0]
    assert band['route'] == 'measured' and band['conditions']['from'] == 'responses'
    assert held['Measured'].read('lab')['name'] == 'Lab Run' and not held['Measured'].read('frfs')
    product = mapped(held)
    assert how_mapped(product) == 'carried through a measured map 300 to 3000 Hz'
    (alone,) = [each for each in found(last(held)) if each.kind == 'response_only_map']
    assert alone.severity == 'look' and not alone.person_only
    assert 'makes it low' in alone.details['sheet'] and 'forces that run applied' in alone.details['sheet']
    held.rename('Lab Run', 'Shaker Run')
    assert held['Measured'].made_with['lab'] == 'Shaker Run'
    assert held['Measured'].bands[0]['conditions']['read'] == 'Shaker Run'


def test_levels_with_no_cross_terms_give_no_map_and_say_so(held):
    s = a_run(held)
    apart = s * np.eye(s.shape[1])
    held.add('Levels', psd_of(FIELD_F, apart, [*GAUGES, *CONTROLS]))
    said = ask(held, 'make_component_map', **{**MADE, 'name': 'No', 'frfs': '', 'lab': 'Levels', 'bands': 'measured'})
    assert said.kind != 'ok' and 'no cross terms between the gauges and the component' in said.said
