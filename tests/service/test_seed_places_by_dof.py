"""A several-shaker seed puts each control's values on the station row at that control's DOF,
whatever order the specification and the station hold them in."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import Specification
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.io import drive_convert, seed_table, seeds
from hertzforge.io import setup_convert as sc

from .test_seeds import SOURCES
from .test_seeds_shakers import spectra, station, waveforms

G = sc.G
MODULES = seed_table.MODULES


def bands(k):
    """The warning and abort bands of control `k`, dB below and above, its own."""
    return {'warning': (1.0 + 0.1 * k, 2.0 + 0.1 * k), 'abort': (4.0 + 0.1 * k, 5.0 + 0.1 * k)}


def floor(dofs):
    """A matrix with a level, bands and a phase to each other channel of its own at each."""
    n = len(dofs)
    frequency = np.arange(100.0, 501.0, 4.0)
    pairs = [(r, c) for r in range(n) for c in range(r, n)]
    level = [0.001 * (k + 1) * G ** 2 for k in range(n)]
    slope = np.linspace(1.0, 2.0, frequency.size)
    ordinate = np.array([slope * (level[r] if r == c else 0.2 * np.sqrt(level[r] * level[c])
                                  * np.exp(1j * (0.3 + 0.5 * r + 0.2 * c))) for r, c in pairs])
    limits = {f'{kind}_{side}': np.array([
        np.real(ordinate[i]) * 10 ** ((-1, 1)[s] * bands(r)[kind][s] / 10) if r == c
        else np.full(frequency.size, np.nan) for i, (r, c) in enumerate(pairs)])
        for kind in ('warning', 'abort') for s, side in enumerate(('lower', 'upper'))}
    return Specification(
        abscissa=frequency, ordinate=ordinate, response_dof=[dofs[r] for r, _ in pairs],
        reference_dof=[dofs[c] for _, c in pairs],
        ordinate_dim=['acceleration**2/frequency' if r == c else
                      'acceleration*acceleration/frequency' for r, c in pairs], **limits)


def sweep(dofs):
    n = len(dofs)
    level = np.tile(np.arange(1.0, n + 1) * G, (2, 1))
    limits = {f'{kind}_{side}': level * np.array(
        [10 ** ((-1, 1)[s] * bands(k)[kind][s] / 20) for k in range(n)])
        for kind in ('warning', 'abort') for s, side in enumerate(('lower', 'upper'))}
    phase = np.tile(np.radians(20.0 * np.arange(n) - 30.0), (2, 1))
    return SineSweepSpecification(
        [SineTone('Sweep', 0.0, [120.0, 200.0], level, [1], [2.0], phase=phase, **limits)],
        list(dofs), ordinate_dim='acceleration', ordinate_unit='m/s**2')


def renamed(spec, dofs):
    spec.response_dof = list(dofs)
    return spec


def made(module, dofs):
    """The project of a `module`'s specification at `dofs`, every control's numbers its own."""
    n, project = len(dofs), Project('Seeds')
    project.add('Spec', {
        'mimo_random': lambda: floor(dofs), 'mimo_mixed': lambda: floor(dofs),
        'mimo_sine': lambda: sweep(dofs),
        'mimo_shock': lambda: renamed(spectra(scale=(1.0, 2.0, 0.5, 3.0)[:n]), dofs),
        'mimo_twr': lambda: renamed(waveforms(peaks=(2.0, 1.0, 3.0, 4.0)[:n]), dofs)}[module]())
    if module == 'mimo_mixed':
        project.add('Tones', sweep(dofs))
    return project


def controls_of(rows):
    """A draft's controls, as every several-shaker screen reads them off the table."""
    return [row for row in rows if row['enabled'] and row['role'] == 'control']


def dof_at(row):
    return f'{row["node"]}{row["direction"]}' if row.get('node') else row['description']


def drafted(found):
    """The configuration a draft holds once the seed is taken and its protective numbers typed.
    A reference set is stored first: the draft then lists its columns in the set's own order."""
    typed = [{'path': each['path'], 'value': each['value']} for each in found['protective']]
    columns = []
    for each in found['imports']:
        at = {dof_at(row): str(row['index']) for row in controls_of(found['channel_table']['rows'])}
        columns = [{'column': name, 'channel': at[name]}
                   for name in drive_convert.read_reference(each['params']['path']).names]
    return seeds.apply({'channels': {'controls': []}, 'reference': {'columns': columns}},
                       found['sets'] + typed)


def terms(spec):
    """Each pair of channels' term, conj(X_a) X_b, whichever half of the matrix holds it."""
    out = {}
    for i in range(spec.num_records):
        a, b = spec.response_dof[i], (spec.reference_dof or spec.response_dof)[i]
        out[a, b] = np.asarray(spec.ordinate[i])
        out[b, a] = np.conj(out[a, b]) if a != b else out[a, b]
    return out


def same_matrix(reference, order, spec):
    back = terms(sc.specification_from_mimo_reference(reference, order))
    asked = terms(spec)
    assert set(back) == set(asked)
    for pair, value in asked.items():
        np.testing.assert_allclose(back[pair], value, rtol=1e-9, err_msg=str(pair))


def reads_back(module, project, found, dofs):
    """Whether the seeded draft, read by the DOF of the station row each control is, is the
    specification."""
    spec, config = project['Spec'], drafted(found)
    order = [dof_at(row) for row in controls_of(found['channel_table']['rows'])]
    assert sorted(order) == sorted(dofs)
    if module == 'mimo_random':
        same_matrix(config['reference'], order, spec)
        for dof, control in zip(order, config['channels']['controls'], strict=True):
            own = bands(dofs.index(dof))
            assert control['alarm_db'] == pytest.approx(own['warning']), dof
            assert control['abort_db'] == pytest.approx(own['abort']), dof
    if module == 'mimo_mixed':
        same_matrix(config['reference'], order, spec)
        body = next(p['body'] for p in config['parts'] if p['body']['kind'] == 'floor')
        tone = next(p['body'] for p in config['parts'] if p['body']['kind'] == 'tone')
        for k, dof in enumerate(order):
            at = dofs.index(dof)
            for held in (body, tone):
                assert held['alarm_db'][k] == pytest.approx(bands(at)['warning']), dof
                assert held['abort_db'][k] == pytest.approx(bands(at)['abort']), dof
            assert tone['amplitude'][k]['g_pk'] == pytest.approx(at + 1.0), dof
            assert tone['phase_deg'][k] == pytest.approx(20.0 * at - 30.0), dof
    if module == 'mimo_sine':
        for dof, control in zip(order, config['channels']['controls'], strict=True):
            at = dofs.index(dof)
            profile = control['profile']
            assert [row['value'] for row in profile['rows']] == pytest.approx([at + 1.0] * 2), dof
            assert profile['alarm_db'] == pytest.approx(bands(at)['warning']), dof
            assert profile['abort_db'] == pytest.approx(bands(at)['abort']), dof
            assert [row['phase_deg'] for row in control['phase']] == pytest.approx(
                [20.0 * at - 30.0] * 2), dof
    if module == 'mimo_shock':
        for dof, control in zip(order, config['target']['controls'], strict=True):
            points = np.array(control['target']['points'])
            np.testing.assert_allclose(points[:, 1] * G, spec.ordinate[dofs.index(dof)],
                                       rtol=1e-9, err_msg=dof)
    if module == 'mimo_twr':
        held = drive_convert.read_reference(found['imports'][0]['params']['path'])
        fed = {each['channel']: each['column'] for each in config['reference']['columns']}
        assert len(fed) == len(config['reference']['columns']) == len(order)
        for row in controls_of(found['channel_table']['rows']):
            dof = dof_at(row)
            wave = held.values[:, held.names.index(fed[str(row['index'])])]
            np.testing.assert_allclose(wave * G, spec.ordinate[dofs.index(dof)], atol=1e-6,
                                       err_msg=dof)
    # what the answer says of its own order is the order it filled
    assert found['controls'] == order
    assert [each['control'] for each in found['mapping']] == dofs
    rows = {row['index']: row for row in found['channel_table']['rows']}
    for k, each in enumerate(found['mapping']):
        assert each['number'] == k + 1 and dof_at(rows[each['channel']]) == each['control']
        assert each['name'] == rows[each['channel']]['description'] and each['puts']


@pytest.mark.parametrize('module', MODULES)
def test_a_station_in_another_order_is_filled_by_dof(module):
    dofs = ['1Z+', '2Z+']
    project = made(module, dofs)
    found = seeds.seed(project, 'Spec', module, table=station(
        (1, 'control', 'Bracket', 2, 'Z+'), (2, 'control', 'Table', 1, 'Z+'),
        (3, 'drive', 'Shaker', None, '')), **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
    try:
        reads_back(module, project, found, dofs)
        assert [each['channel'] for each in found['mapping']] == [2, 1]
        assert not found['stopped']
    finally:
        seeds.discard(found)


@pytest.mark.parametrize('module', MODULES)
def test_four_controls_in_another_order_each_hold_their_own_numbers(module):
    """An order that is not its own inverse: swapped the wrong way round, it does not read back."""
    dofs = ['101Z+', '102Z+', '103Z+', '104Z+']
    project = made(module, dofs)
    found = seeds.seed(project, 'Spec', module, table=station(
        (1, 'control', '104Z+', 104, 'Z+'), (2, 'control', '102Z+', 102, 'Z+'),
        (3, 'control', '101Z+', 101, 'Z+'), (4, 'control', '103Z+', 103, 'Z+'),
        (5, 'drive', 'Shaker', None, '')), **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
    try:
        reads_back(module, project, found, dofs)
        assert [each['channel'] for each in found['mapping']] == [3, 2, 4, 1]
    finally:
        seeds.discard(found)


@pytest.mark.parametrize('module', MODULES)
def test_any_order_of_any_station_reads_back_by_dof(module):
    rng = np.random.default_rng(20261224)
    names = ['1Z+', '2X+', '3Y-', '4Z-', '5X+', '6Y+', '7Z+']
    for _ in range(12):
        n = int(rng.integers(2, 4))
        at = [names[k] for k in rng.permutation(len(names))]
        dofs, others = at[:n], at[n:n + int(rng.integers(0, 4))]
        rows = []
        for k, dof in enumerate(rng.permutation([*dofs, *others]).tolist(), 1):
            named = dof in dofs and rng.random() < 0.3
            role = 'control' if rng.random() < 0.6 else 'monitor'
            rows.append((k * 2, role, dof if named else f'Channel {k}',
                         None if named else int(dof[0]), '' if named else dof[1:]))
        rows.insert(int(rng.integers(0, len(rows) + 1)), (99, 'drive', 'Shaker', None, ''))
        project = made(module, dofs)
        found = seeds.seed(project, 'Spec', module, table=station(*rows),
                           **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
        try:
            reads_back(module, project, found, dofs)
        finally:
            seeds.discard(found)


@pytest.mark.parametrize('module', MODULES)
@pytest.mark.parametrize('rows, control, why', [
    ([(1, 'control', 'Table', 1, 'Z+')], '2Z+', 'no input is at 2Z+'),
    ([(1, 'control', 'A', 1, 'Z+'), (2, 'control', 'B', 2, 'Z+'), (3, 'monitor', 'C', 2, 'Z+')],
     '2Z+', 'channels 2 and 3'),
    ([(1, 'control', 'A', 1, 'Z+'), (2, 'control', 'B', 2, 'Z-')], '2Z+', 'channel 2 is at 2Z-'),
    ([(1, 'control', 'A', 1, 'Z+'), (2, 'monitor', '2Z+', 7, 'X+')], '2Z+', 'no input is at 2Z+')])
def test_a_control_at_no_row_or_at_two_stops_the_seed(module, rows, control, why):
    found = seeds.seed(made(module, ['1Z+', '2Z+']), 'Spec', module, table=station(*rows),
                       **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
    (stopped,) = found['stopped']
    assert stopped['control'] == control and why in stopped['why']
    assert not found['sets'] and not found['protective'] and not found['imports']
    assert [each['matched'] for each in found['mapping']] == ['dof', None]


@pytest.mark.parametrize('module', MODULES)
def test_two_rows_of_one_name_stop_the_seed_and_are_named(module):
    """A row renamed keeps the node and direction it had: neither says alone which control it is."""
    found = seeds.seed(made(module, ['101Z+', '102Z+', '103Z+']), 'Spec', module, table=station(
        (1, 'control', '102Z+', 102, 'Z+'), (3, 'control', '101Z+', 101, 'Z+'),
        (4, 'control', '101Z+', 103, 'Z+')), **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
    assert not found['sets'] and not found['imports'] and not found['protective']
    why = {each['control']: each['why'] for each in found['stopped']}
    assert why == {
        '101Z+': 'channels 3 and 4 are both called 101Z+: channel 4 is called 101Z+ but its node '
                 'and direction are 103Z+',
        '103Z+': 'channel 4 is called 101Z+ but its node and direction are 103Z+'}
    assert 'channel 4 agree' in found['stopped'][1]['how']
    assert [each['channel'] for each in found['mapping']] == [None, 1, None]


@pytest.mark.parametrize('module', MODULES)
@pytest.mark.parametrize('live', [((10, 'control', '101Z+', None, ''), (11, 'monitor', '101Z+', None, '')),
                                  ((10, 'control', 'Tip', None, ''),)])
def test_a_row_switched_off_is_never_taken_over_live_ones_of_its_name(module, live):
    """The node is on a row that is off, the name on rows that are on: nothing says which is meant."""
    rows = station((1, 'control', '102Z+', 102, 'Z+'),
                   (3, 'monitor', live[0][2], 101, 'Z+'), *live)
    rows[1]['enabled'] = False
    found = seeds.seed(made(module, ['101Z+', '102Z+']), 'Spec', module, table=rows,
                       **({'tones': 'Tones'} if module == 'mimo_mixed' else {}))
    assert not found['sets'] and not found['imports'] and not found['protective']
    (stopped,) = found['stopped']
    assert stopped['control'] == '101Z+' and stopped['why'] == (
        'channel 3, at 101Z+, is switched off, and ' + (
            'channels 10 and 11, which are on, are' if len(live) == 2 else
            'channel 10, which is on, is') + f' called {live[0][2]} too')
    assert 'Switch channel 3 on' in stopped['how'] and 'remove channel 3' in stopped['how']
    after = {row['index']: row for row in found['channel_table']['rows']}
    assert not after[3]['enabled'] and after[10]['role'] == 'control'


@pytest.mark.parametrize('place', [(101, 'Z+'), (None, '')])
def test_the_one_row_a_control_can_be_is_switched_on_and_that_is_said(place):
    rows = station((1, 'control', '102Z+', 102, 'Z+'), (3, 'control', '101Z+', *place))
    rows[1]['enabled'] = False
    table = seeds.seed(made('mimo_random', ['101Z+', '102Z+']), 'Spec', 'mimo_random',
                       table=rows)['channel_table']
    assert table['rows'][1]['enabled'] and not table['unmatched']
    assert 'channel 3, which was off, switched on' in table['summary']


def test_an_input_two_rows_claim_gets_no_row_of_its_own():
    """A third row at the DOF would leave it as ambiguous as before."""
    found = seeds.seed(made('mimo_random', ['1Z+', '2Z+']), 'Spec', 'mimo_random', table=station(
        (1, 'control', 'A', 1, 'Z+'), (2, 'control', 'B', 2, 'Z+'), (3, 'control', 'C', 2, 'Z+')))
    table = found['channel_table']
    assert [row['role'] for row in table['rows']] == ['control'] * 3
    assert table['controls'][1] == {'control': '2Z+', 'channel': None, 'matched': None}
    assert not table['turned_monitor']


def test_an_input_of_another_quantity_is_not_a_control():
    rows = station((1, 'control', 'A', 1, 'Z+'), (2, 'control', 'B', 2, 'Z+'))
    rows[1]['units'] = 'in/s'
    found = seeds.seed(made('mimo_random', ['1Z+', '2Z+']), 'Spec', 'mimo_random', table=rows)
    assert 'channel 2 is at 2Z+ but measures in/s' in found['stopped'][0]['why']


def test_a_specification_at_one_place_twice_is_refused():
    project = made('mimo_twr', ['1Z+', '1Z'])
    with pytest.raises(seeds.SeedRefused, match='listed more than once'):
        seeds.seed(project, 'Spec', 'mimo_twr', table=station((1, 'control', 'A', 1, 'Z+')))


@pytest.mark.parametrize('module', [each for each in seeds.FILLS
                                    if each not in (*MODULES, 'playback')])
def test_a_seed_of_one_control_names_no_channel_by_its_place(module):
    """What a one-control test holds for each channel (its limits, its weights) is no seed's."""
    name, make = SOURCES[module]
    project = Project('Seeds')
    project.add(name, make())
    for each in seeds.seed(project, name, module)['sets']:
        assert not {'channels', 'weights', 'monitors', 'limits', 'limit_channels'} & set(
            each['path'].split('.')), each['path']


def test_what_is_shown_names_each_control_by_its_dof():
    found = seeds.seed(made('mimo_sine', ['1Z+', '2Z+']), 'Spec', 'mimo_sine', table=station(
        (1, 'control', 'Bracket', 2, 'Z+'), (2, 'control', 'Table', 1, 'Z+')))
    labels = [each['label'] for each in seeds.shown(found)]
    assert 'Profile, 2Z+' in labels and 'Profile, 1Z+' in labels
