"""Time histories taken through a map to a component: what of a motion known in time they recover, and
where they stop. Every record and every FRF here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import component_map as cm
from hertzforge.core import map_history as mh
from hertzforge.core import table_coordinates as tc
from hertzforge.core.data import SIM, TimeHistory
from hertzforge.core.environment import how_mapped, marks_of
from hertzforge.core.shocks import Shock

from .specify_states import RECORD, ask, done, state
from .test_specify_frf_map import MADE, frf_of, held  # noqa: F401 (a fixture)
from .test_specify_mimo import CONTROLS, FORCES, GAUGES, G, found, frfs_of, last

RATE = 8192.0
COUNT = 8192
T = np.arange(COUNT) / RATE
#: a line every 5 Hz over all the simulated bar does
FINE = np.arange(150.0, 3001.0, 5.0)
#: where the event is, clear of both tapers
EVENT = Shock(0.2, 0.5)


def pushes(low=400.0, high=2200.0, seed=7):
    """Six forces in newtons, each a burst of its own from 0.3 s, with nothing outside a band."""
    rng = np.random.default_rng(seed)
    f = np.fft.rfftfreq(COUNT, 1.0 / RATE)
    burst = np.where((T > 0.3) & (T < 0.4), np.sin(np.pi * (T - 0.3) / 0.1) ** 2, 0.0)
    lines = np.fft.rfft(rng.normal(size=(6, COUNT)) * burst, axis=1)
    rise = np.clip((f - low) / 100.0, 0, 1) * np.clip((high - f) / 100.0, 0, 1)
    return lines * (0.5 - 0.5 * np.cos(np.pi * rise)) * 100.0


def moved(p, dofs, forces):
    """The bar's motion against time at `dofs`, in m/s², by the model's own FRFs at every line."""
    f = np.fft.rfftfreq(COUNT, 1.0 / RATE)
    h = np.zeros((f.size, len(dofs), 6), dtype=complex)
    h[1:] = frf_of(p, f[1:], dofs, FORCES) * G
    return np.fft.irfft(np.einsum('kij,jk->ik', h, forces), n=COUNT, axis=1)


def record(values, dofs, label=SIM, shocks=(EVENT,)):
    out = TimeHistory(T[:np.shape(values)[1]], values, list(dofs), ordinate_dim='acceleration')
    out.source, out.shocks = label, tuple(shocks)
    return out


@pytest.fixture
def bar(held):  # noqa: F811
    """The simulated bar with its FRFs on fine lines, a map from them, and an event against time at the
    gauges whose motion at the component is known."""
    dofs = [*GAUGES, *CONTROLS]
    held.add('Fine FRFs', frfs_of(FINE, frf_of(held, FINE, dofs, FORCES), dofs, FORCES))
    done(held, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Fine',
                                        'bands': 'measured'})
    held.add('Event', record(moved(held, GAUGES, pushes()), GAUGES))
    held.truth = moved(held, CONTROLS, pushes())
    return held


def mapped(p, source='Event', name='Fine', **given):
    (added,) = done(p, 'map_to_component', source=source, map=name, **{**RECORD, **given})
    return p[added]


def rows(got, dofs):
    at = [str(each) for each in got.response_dof]
    return np.asarray(got.ordinate)[[at.index(each) for each in dofs]]


def test_a_rigid_map_gives_the_true_history_sample_by_sample():
    """The fourth foot of a simulated rigid fixture from the other three, to the last sample."""
    p, _names = state('map')
    from .test_specify_mimo import CORNERS, TWELVE

    unit, arm = np.eye(3), CORNERS - CORNERS.mean(axis=0)
    body = np.array([[*unit['XYZ'.index(d[1])], *(np.cross(unit[k], arm[int(d[0]) - 1])[
        'XYZ'.index(d[1])] for k in range(3))] for d in TWELVE])
    truth = body @ np.random.default_rng(5).normal(size=(6, 2048))
    gone = truth.copy()
    gone[:, 700:720] = np.nan
    p.add('Moved', record(gone, TWELVE, shocks=()))
    got = rows(mapped(p, 'Moved', 'Map'), TWELVE)
    np.testing.assert_allclose(got[:, :700], truth[:, :700], atol=1e-9)
    np.testing.assert_allclose(got[:, 720:], truth[:, 720:], atol=1e-9)
    assert np.isnan(got[:, 700:720]).all()
    done(p, 'make_component_map', component='Box', region='Face', geometry='Fixture', keep=True,
         give='interface', bands='rigid', name='Six')
    six = mapped(p, 'Moved', 'Six')
    np.testing.assert_allclose(rows(six, [f'{each}+' for each in tc.MOTIONS])[:, :700],
                               np.linalg.lstsq(body, truth, rcond=None)[0][:, :700], atol=1e-9)
    assert list(six.ordinate_dim) == ['acceleration'] * 3 + ['angular_acceleration'] * 3


def test_a_map_by_frfs_gives_the_true_history_away_from_the_tapers(bar):
    got = mapped(bar)
    off = rows(got, CONTROLS) - bar.truth
    inside = (T > 0.06) & (T < 0.94)
    size = np.sqrt(np.mean(bar.truth[:, inside] ** 2, axis=1))
    wrong = np.sqrt(np.mean(off[:, inside] ** 2, axis=1)) / size
    # a conjugate, or a delay, would be as large as the motion itself
    assert wrong.max() < 1e-3


def test_the_shock_response_of_the_mapped_history_is_that_of_the_true_one(bar):
    truth = record(bar.truth, CONTROLS)
    got, want = mapped(bar).compute_srs(), truth.compute_srs()
    f = np.asarray(want.abscissa)
    at = (f >= 400.0) & (f <= 2000.0)
    order = [list(map(str, got.response_dof)).index(each) for each in map(str, want.response_dof)]
    off = 20.0 * np.log10(np.abs(got.ordinate[order][:, at]) / np.abs(want.ordinate[:, at]))
    assert at.sum() > 5 and np.abs(off).max() < 0.05


def test_the_unit_the_marks_and_the_windows_go_through(bar):
    got = mapped(bar)
    assert set(got.ordinate_dim) == {'acceleration'} and got.source == SIM
    assert how_mapped(got) == 'carried through a measured map 150 to 3000 Hz'
    assert marks_of(got)['predicted'] and got.shocks == bar['Event'].shocks
    assert mh.held_by(got) == (150.0, 3000.0)
    assert [str(each) for each in got.response_dof] == bar['Fine'].targets
    step = last(bar)
    assert {'rests_on_frf_map', 'history_stops_below_band'} <= {each.kind for each in found(step)}


def test_the_answer_holds_the_arithmetic_against_the_mapped_matrix(bar):
    said = ask(bar, 'map_to_component', source='Event', map='Fine', **RECORD)
    (table,) = [each for each in said.views if each.get('title', each.get('name', '')).startswith(
        'Mapped History against')]
    assert table['rows']
    (entry,) = [each for each in last(bar)['quality'] if 'against_the_mapped_matrix' in each]
    worst = [abs(each['worst_db']) for each in entry['against_the_mapped_matrix']]
    assert len(worst) >= 2 and max(worst) < 0.1


def test_a_gap_is_not_mapped_across(bar):
    values = np.asarray(bar['Event'].ordinate).copy()
    first, stop = 5000, 5100
    # what stands in a gap is no motion, however large, on one gauge alone
    values[3, first:stop] = np.nan
    bar.add('Broken', record(values, GAUGES))
    got = np.asarray(mapped(bar, 'Broken').ordinate)
    assert np.isnan(got[:, first:stop]).all()
    assert np.isfinite(got[:, :first]).all() and np.isfinite(got[:, stop:]).all()
    assert '2 unbroken runs mapped apart' in str(last(bar)['quality'])
    # each side is what it is with the other side gone: nothing crosses
    other = values.copy()
    other[:, stop:] *= 50.0
    bar.add('Other Side', record(other, GAUGES))
    np.testing.assert_allclose(np.asarray(mapped(bar, 'Other Side').ordinate)[:, :first],
                               got[:, :first], atol=1e-9 * np.nanmax(np.abs(got)))


def test_a_history_stops_where_the_map_gives_a_level_alone_and_says_so(bar):
    done(bar, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Split', 'geometry': 'Bar',
                                       'bands': '150-1000: measured\n1000-3000: zone'})
    got = mapped(bar, name='Split')
    assert mh.held_by(got) == (150.0, 1000.0)
    lines = np.abs(np.fft.rfft(np.asarray(got.ordinate), axis=1)) ** 2
    f = np.fft.rfftfreq(COUNT, 1.0 / RATE)
    whole = np.abs(np.fft.rfft(bar.truth, axis=1)) ** 2
    assert lines[:, f > 1050].sum() < 1e-4 * whole[:, f > 1050].sum()
    assert lines[:, (f > 500) & (f < 900)].sum() == pytest.approx(
        whole[:, (f > 500) & (f < 900)].sum(), rel=0.1)
    (stops,) = [each for each in found(last(bar)) if each.kind == 'history_stops_below_band']
    assert stops.title == 'Mapped history stops below the band asked' and stops.severity == 'look'
    assert stops.measured == 1000.0 and 'the zone\'s level' in stops.details['sheet']
    done(bar, 'make_component_map', **{**MADE, 'name': 'Level', 'geometry': 'Bar', 'bands': 'zone'})
    none = ask(bar, 'map_to_component', source='Event', map='Level', **RECORD)
    assert none.kind == 'refused' and 'no band of the map gives a waveform' in none.said


def test_a_shock_through_a_map_whose_low_band_is_a_level_says_what_it_lost(bar):
    done(bar, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Split', 'geometry': 'Bar',
                                       'bands': '20-400: zone\n400-3000: measured'})
    assert mh.held_by(mapped(bar, name='Split')) == (400.0, 3000.0)
    (under,) = [each for each in found(last(bar)) if each.kind == 'history_starts_above_band']
    assert under.bands == ((20.0, 400.0),) and "the zone's level" in under.details['sheet']


def through(*bands):
    """What is said of a record sampled at RATE through bands of one point: findings and notes."""
    link = cm.ComponentMap('points', ['1X+'], ['2X+'], [
        {'low': low, 'high': high, 'route': route, 'matrix': [[1.0]]} for low, high, route in bands])
    got = mh.through_history(link, record(np.ones((1, COUNT)), ['1X+']))
    return {each.kind: each for each in mh.findings('Event', got, RATE)}, ' '.join(mh.said(got, RATE)), got


def test_a_low_band_that_is_a_level_is_said_and_is_not_where_the_map_begins():
    some, notes, got = through((0.0, 200.0, 'nearest'), (200.0, None, 'rigid'))
    assert set(some) == {'history_starts_above_band'} and got.reach.low == 200.0
    under = some['history_starts_above_band']
    assert under.severity == 'look' and under.bands == ((0.0, 200.0),) and under.measured == 200.0
    assert "the nearest gauge's level" in under.details['sheet']
    assert 'no motion under that' in under.details['sheet']
    assert 'where the map begins' not in notes and "the nearest gauge's level" in notes
    some, notes, _got = through((200.0, None, 'rigid'))
    assert not some and 'where the map begins' in notes


@pytest.mark.parametrize('between', [(), ((200.0, 300.0, 'zone'),)])
def test_a_history_that_stops_at_a_gap_says_where_a_waveform_is_given_again(between):
    some, _notes, got = through((20.0, 200.0, 'rigid'), *between, (300.0, 2560.0, 'direct'))
    assert got.reach.high == 200.0 and set(some) == {'history_stops_below_band'}
    sheet = some['history_stops_below_band'].details['sheet']
    assert 'gives a waveform again from 300 Hz' in sheet and 'no waveform above' not in sheet
    assert ("the zone's level" in sheet) == bool(between)
    assert ('gives nothing from there to 300 Hz' in sheet) != bool(between)


def test_a_mark_names_no_band_the_record_has_no_line_of():
    link = cm.ComponentMap('points', ['1X+'], ['2X+'], [
        {'low': low, 'high': high, 'route': route, 'matrix': [[1.0]]}
        for low, high, route in ((20.0, 60.0, 'nearest'), (60.0, 1000.0, 'rigid'))])
    assert link.reached(1000.0, 60.0) == 'reached by a rigid-body map 60 to 1000 Hz'
    assert link.reached(60.0, 60.0) == 'reached by a rigid-body map 60 Hz'
    assert link.reached(60.0, 20.0).count('reached by') == 2, 'a record that ends on the line has it'
    assert not [each for each in link.findings('Map', 60.0, 1000.0) if each.kind == 'rests_on_level_alone']


def test_what_cannot_be_mapped_is_said_with_what_to_do(bar):
    mixed = ask(bar, 'map_to_component', source='Event', more='Flight', map='Fine', **RECORD)
    assert mixed.kind == 'refused' and 'in a step each' in mixed.said
    bare = record(np.asarray(bar['Event'].ordinate), GAUGES)
    bar.add('Bare', TimeHistory(T, np.asarray(bare.ordinate), GAUGES))
    said = ask(bar, 'map_to_component', source='Bare', map='Fine', **RECORD)
    assert said.kind == 'refused' and 'state its unit' in said.said
    bar.add('Few', record(np.asarray(bar['Event'].ordinate)[:4], GAUGES[:4]))
    said = ask(bar, 'map_to_component', source='Few', map='Fine', **RECORD)
    assert said.kind == 'refused' and 'does not have' in said.said


def test_a_band_that_begins_where_the_histories_end_is_not_said_of_them(bar):
    done(bar, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Two', 'geometry': 'Bar',
                                       'bands': '100-2000: measured\n2000-: nearest'})
    mapped(bar, name='Two')
    said = [each.kind for each in found(last(bar))]
    assert 'history_stops_below_band' in said and 'rests_on_level_alone' not in said


def test_the_taper_stays_clear_of_the_event():
    """An event near the start of its run is whole, and one against the start is said."""
    band = {'low': 0.0, 'high': 2000.0, 'route': 'rigid', 'matrix': [[2.0]]}
    link = cm.ComponentMap('points', ['1X+'], ['2X+'], [band])
    x = np.zeros((1, COUNT))
    x[0, 150:400] = np.sin(2 * np.pi * 300.0 * T[:250]) * np.hanning(250)
    got = mh.through_history(link, record(x, ['1X+']), [(100, 500)])
    assert got.runs[0].rise <= 100 and not got.in_taper
    np.testing.assert_allclose(got.ordinate[0, 150:400], 2.0 * x[0, 150:400], atol=0.02)
    assert mh.through_history(link, record(x, ['1X+']), [(0, 500)]).in_taper


def test_bands_that_meet_are_blended_and_add_to_one():
    link = cm.ComponentMap('points', ['1X+'], ['2X+'], [
        {'low': 0.0, 'high': 500.0, 'route': 'rigid', 'matrix': [[1.0]]},
        {'low': 500.0, 'high': None, 'route': 'rigid', 'matrix': [[3.0]]}])
    over = mh.reach(link, RATE)
    f = np.arange(0.0, RATE / 2.0 + 1.0)
    np.testing.assert_allclose(mh.weights(link, over, f, RATE / 2.0).sum(axis=0), 1.0)
    value = np.real(mh.value_at(link, over, f, RATE / 2.0))[:, 0, 0]
    assert value[f < 480].max() == 1.0 and value[f > 520].min() == 3.0
    assert np.abs(np.diff(value)).max() < 0.2, 'no step: a step rings'
