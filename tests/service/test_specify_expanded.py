"""A record expanded through mode shapes is a model's prediction wherever it goes: it says so and
states its unit, no event takes it as a measurement, and every step that reads it finds it. One
too large to make is refused before it is made."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import ChannelTable, Geometry, Project, ShapeSet
from hertzforge.core import memory
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import HARDWARE, SIM, Frf, Psd, Spectrum, Srs, TimeHistory
from hertzforge.core.environment import PREDICTED
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run

RATE = 2048.0


def shaken(label=HARDWARE, mass_unit=None, unit='g', pulse=False):
    """A project with a record of six gauges, its modal coordinates, and what they expand to."""
    rng = np.random.default_rng(2)
    p = Project('Expanded')
    p.add('Plate', Geometry(np.arange(1, 7), rng.uniform(-1.0, 1.0, (6, 3)), length_unit='m'))
    dofs = [f'{k}Z+' for k in range(1, 7)]
    modes = ShapeSet(frequency=[20.0, 45.0, 90.0], damping=[0.01] * 3,
                     shape_matrix=rng.normal(size=(3, 6)), coordinate=dofs, mass_unit=mass_unit)
    p.add('Modes', modes)
    p.link('Plate', 'Modes')
    t = np.arange(int(8 * RATE)) / RATE
    q = rng.normal(size=(3, t.size))
    if pulse:
        q = 1e-3 * q + 50.0 * np.exp(-((t - 4.0) / 0.02) ** 2) * np.sin(300.0 * (t - 4.0))
    x = TimeHistory(t, modes.shape_matrix.T @ q, response_dof=dofs, ordinate_dim='acceleration',
                    ordinate_unit=unit)
    x.source = label
    p.add('Run', x)
    p.link('Plate', 'Run')
    return p, p.expand(p.transform('Run', 'Modes'), 'Modes')


def event(p, kind, source, source_class):
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='E', kind=kind, duration_s=60.0)
    run(p, 'project.add_environment_source', event='E', source=source, source_class=source_class)
    run(p, 'project.start_derivation', event='E', name='Record')


def kinds(p):
    return [(each.get('record'), found['kind']) for step in p['Record'].steps[-1:]
            for each in step['quality'] for found in each.get('findings', ())]


@pytest.mark.parametrize('label', [HARDWARE, SIM])
def test_an_expanded_record_says_what_it_is(label):
    p, name = shaken(label)
    made = p[name]
    # what a model gave is measured no longer, and what was simulated still is
    assert made.source == (SIM if label == SIM else None)
    assert all(each.startswith(f'{PREDICTED}: expanded through Modes: ') for each in made.comment)
    p['Modes'].shape_matrix[0, 0] *= 1.01
    p.refresh(name)
    assert all(each.startswith(PREDICTED) for each in p[name].comment)


@pytest.mark.parametrize(('mass_unit', 'unit'), [(None, 'g'), ('kg', 'g'), (None, 'm/s**2')])
def test_an_expanded_record_keeps_the_unit_of_the_one_it_came_from(mass_unit, unit):
    p, name = shaken(mass_unit=mass_unit, unit=unit)
    made, given = p[name], p['Run']
    assert made.ordinate_dim == ['acceleration'] * 6
    assert made.ordinate_unit == [unit] * 6
    np.testing.assert_allclose(made.ordinate, given.ordinate, atol=1e-9)


def test_modal_coordinates_of_another_origin_expand_without_a_unit():
    p, _name = shaken()
    modal = p['Run Modal Coordinates']
    p.add('Typed', TimeHistory(modal.abscissa, modal.ordinate, response_dof=modal.response_dof,
                               dimension_hint=modal.dimension_hint))
    assert set(p[p.expand('Typed', 'Modes')].ordinate_dim) == {'unknown'}


@pytest.mark.parametrize('source_class', ['field', 'lab'])
@pytest.mark.parametrize('kind', ['shock', 'replication'])
def test_no_event_takes_an_expanded_record_as_a_measurement(kind, source_class):
    p, name = shaken()
    with pytest.raises(ProtocolError, match='expanded through mode shapes, so it is a model\'s '
                                            'prediction.*class \'model\''):
        event(p, kind, name, source_class)
    assert not p['Life'].event('E')['sources']


def _history():
    return shaken()


def _through(verb):
    """What `verb` makes of the gauges' record, taken to modal coordinates and expanded."""
    def made():
        p, _name = shaken()
        p['Run'].averaging = Averaging(1024, frames=8)
        return p, p.expand(p.transform(getattr(p, verb)('Run'), 'Modes'), 'Modes')
    return made


def _of(verb, **given):
    """What `verb` makes of the expanded record."""
    def made():
        p, name = shaken()
        p[name].averaging = Averaging(1024, frames=8)
        return p, getattr(p, verb)(name, **given)
    return made


def _frfs(at_table):
    def made():
        p, _name = shaken(mass_unit='kg')
        modal = p.synthesize_modal_frfs('Modes', sample_rate=1024.0, frame_length=512)
        if not at_table:
            return p, p.expand(modal, 'Modes')
        p.add('Channels', ChannelTable({
            'channel': [1, 2, 3], 'node': ['1', '1', '3'], 'direction': ['Z+'] * 3,
            'role': ['reference', 'response', 'response'], 'unit': ['N', 'g', 'g'],
            'channel_type': ['force', 'acceleration', 'acceleration']}))
        return p, p.expand(modal, 'Channels')
    return made


#: every kind of object an expansion gives, the mapped matrix aside (`test_specify_mimo.py`), and
#: what an analysis makes of one
EXPANSIONS = {
    'a time history': (_history, TimeHistory),
    'a spectrum': (_through('compute_spectra'), Spectrum),
    'a matrix of densities': (_through('compute_cpsds'), Psd),
    'frequency responses': (_frfs(False), Frf),
    'frequency responses at a channel table': (_frfs(True), Frf),
    'the densities of an expanded record': (_of('compute_psds'), Psd),
    'the shock spectra of an expanded record': (_of('compute_srs'), Srs),
}


@pytest.fixture(params=EXPANSIONS)
def expansion(request):
    make, kind = EXPANSIONS[request.param]
    p, name = make()
    assert type(p[name]) is kind
    return p, name


def test_every_kind_an_expansion_gives_says_what_it_is(expansion):
    p, name = expansion
    of = name if p.provenance[name]['verb'] == 'expand' else p.provenance[name]['source']
    assert p[name].source != HARDWARE
    assert all(each.startswith(f'{PREDICTED}: expanded through ') for each in p[of].comment)
    p['Modes'].damping = [0.02] * 3
    p.refresh(name)
    assert all(each.startswith(PREDICTED) for each in p[of].comment)


@pytest.mark.parametrize('source_class', ['field', 'lab'])
def test_no_kind_an_expansion_gives_is_taken_as_a_measurement(expansion, source_class):
    p, name = expansion
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='E', duration_s=60.0,
        kind='shock' if isinstance(p[name], Srs) else 'random')
    # a form does not offer a spectrum or an FRF; a script can name either
    with pytest.raises(ValueError, match='expanded through mode shapes'):
        p.add_source('Life', 'E', name, source_class)
    assert not p['Life'].event('E')['sources']


@pytest.mark.parametrize('kind', ['shock', 'random'])
def test_every_step_that_reads_one_finds_that_it_rests_on_a_mapping(kind):
    p, name = shaken(pulse=kind == 'shock')
    event(p, kind, name, 'model')
    assert p['Life'].event('E')['sources'][0]['predicted']
    run(p, 'project.screen_data', derivation='Record')
    assert (name, 'rests_on_mapping') in kinds(p)
    screened = p['Record'].steps[-1]['produced'][0]['name']
    if kind == 'random':
        run(p, 'project.reduce_data', derivation='Record')
        assert (screened, 'rests_on_mapping') in kinds(p)


def test_all_that_a_derivation_makes_of_one_rests_on_it_too():
    """Each step that reads the last one's result finds it, and no event takes it as measured."""
    p, name = shaken()
    event(p, 'random', name, 'model')
    run(p, 'project.add_environment_event', event='Other', kind='random', duration_s=60.0)
    made = name
    for op, given in (
            ('screen_data', {}), ('reduce_data', {}),
            ('octave_bands', lambda of: {'spectrum': of, 'per_octave': 6}),
            ('combine_sources', lambda of: {'source': of, 'records': '1', 'statistic': 'envelope'}),
            ('shape_profile', lambda of: {'limit': of, 'shape': 'lines', 'max_breakpoints': 4}),
            ('add_margin', lambda of: {'specification': of, 'margin_db': 3.0, 'reason': 'ours'})):
        run(p, f'project.{op}', derivation='Record',
            **({**given(made), **({} if op == 'add_margin' else {'keep': True})}
               if given else {}))
        assert (made, 'rests_on_mapping') in kinds(p), op
        made = p['Record'].steps[-1]['produced'][0]['name']
        for source_class in ('field', 'lab'):
            with pytest.raises(ProtocolError, match='expanded through mode shapes'):
                run(p, 'project.add_environment_source', event='Other', source=made,
                    source_class=source_class)


def test_an_expansion_too_large_is_refused_before_it_is_made(monkeypatch):
    p, _name = shaken()
    monkeypatch.setattr(memory, 'MOST_BYTES', 1_000_000)

    def made(*_args):
        raise AssertionError('it was begun')

    monkeypatch.setattr('hertzforge.core.transform.to_physical', made)
    with pytest.raises(ValueError, match=(
            r'^Expanding Run Modal Coordinates to the 6 points of Modes, 6 degrees of freedom over '
            r'16384 samples, would take about .* About 4 degrees of freedom fit\. Choose fewer '
            r'points: Project onto Basis DOFs')):
        p.expand('Run Modal Coordinates', 'Modes')
