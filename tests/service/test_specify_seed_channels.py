"""A seed reads a specification at the channel named, and says what of it a setup cannot hold."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import ShockSpecification, Specification, TransientSpecification
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.io import drive_convert, seeds

from . import specify_states as st
from .specify_clients import RECORD, Client, environment, issue, sheet
from .test_seeds import SOURCES, TONES_OF

G = 9.80665
F = np.array([100.0, 500.0])
DOFS = ['1Z+', '2Z+']


def floor(levels, dofs=DOFS, **limits):
    level = np.array([[each, each] for each in levels]) * G ** 2
    return Specification(abscissa=F, ordinate=level, response_dof=list(dofs)[:len(levels)],
                         ordinate_dim=['acceleration**2/frequency'] * len(levels),
                         **{key: level * each for key, each in limits.items()})


def tones(levels, dofs, start=0.0, **limits):
    return SineSweepSpecification(
        [SineTone.dwell('Blade', 200.0, np.array(levels) * G, 4.0, start_time=start, **limits)],
        dofs, ordinate_dim='acceleration')


def seed(module, channel=None, **objects):
    project = Project('Seeds')
    for name, each in objects.items():
        project.add(name, each)
    more = {} if channel is None else {'channel': channel}
    if len(objects) == 2:
        more['tones'] = 'Tones'
    return Client(project).ask('project.seed', name=next(iter(objects)), module=module, **more)


def of_tone(answer):
    return next(part for each in answer.result['sets'] if each['path'] == 'parts'
                for part in each['value'] if part['kind'] == 'tone')


def test_a_mixed_seed_reads_the_tone_at_the_channel_named():
    answer = seed('mixed', '2Z+', Floor=floor((0.001, 0.004)), Tones=tones((1.0, 3.0), DOFS))
    assert answer.ok, answer.said
    assert of_tone(answer)['amplitude_g'] == pytest.approx(3.0)


def test_unequal_tones_with_no_channel_named_are_not_read_at_the_first():
    assert not seed('mixed', Floor=floor((0.001, 0.001)), Tones=tones((1.0, 3.0), DOFS)).ok


def test_tones_at_a_channel_the_floor_does_not_have():
    answer = seed('mixed', Floor=floor((0.001,)), Tones=tones((1.0,), ['9Z+']))
    assert not answer.ok or any('9Z+' in note for note in answer.result['notes'])


def test_a_tones_start_time_is_said():
    answer = seed('mixed', Floor=floor((0.001,)), Tones=tones((1.0,), ['1Z+'], start=7.0))
    assert answer.ok, answer.said
    assert any('starts 7' in note for note in answer.result['notes']), answer.said


@pytest.mark.parametrize('module', ['random', 'sine'])
def test_a_one_sided_abort_limit_is_said_or_filled(module):
    answer = seed('random', Floor=floor((0.001,), abort_upper=4.0)) if module == 'random' else \
        seed('sine', Tones=tones((1.0,), ['1Z+'], abort_upper=np.array([2 * G])))
    assert answer.ok, answer.said
    assert 'abort' in json.dumps([answer.result['protective'], answer.result['notes']]).lower()


def test_the_sheet_does_not_say_the_bands_stand_at_the_floor_after_a_later_margin():
    _project, person, made = environment(
        (0.1, 0.2), 'envelope', ('add_margin', {'preset': 'nasa_protoflight'}),
        ('workmanship_floor', {'floor': 'nasa_component'}))
    person.do('scale_specification', specification=made, decibels=1.0, **RECORD)
    issue(person, made)
    said = next(line for line in sheet(person, made) if line.startswith('| Margin'))
    assert 'stand at the floor itself' not in said, said


def test_shapes_saved_with_records_typed(tmp_path):
    project, _ = st.state('field')
    answer = Client(project).op('save_as', object='Bar Stress', object_records='1',
                                format='hforge', path=str(tmp_path / 'shapes.hforge'))
    assert answer.ok or answer.error['code'] != 'internal', answer.said


def test_dofs_renamed_with_a_policy_beside_the_source():
    project, _ = st.state('tailor')
    answer = Client(project).op('rename_dofs', source='Spec', more='Full', dofs='1Z+')
    assert answer.ok or answer.error['code'] != 'internal', answer.said


# ---- every test, with channels that differ and stand in no order ---------------------------------

#: the channels in no order, and how much more is asked at each than at the first alone
SCRAMBLED = {'3Z+': 3.0, '1Z+': 1.0, '4Z+': 4.0, '2Z+': 2.0}


def over(spec, factors):
    """A specification of one channel as one of several, each asking for its own share more."""
    dofs, by = list(factors), np.array(list(factors.values()))
    if isinstance(spec, SineSweepSpecification):
        return SineSweepSpecification([SineTone(
            tone.name, tone.start_time, tone.frequency, tone.amplitude * by, tone.segment_type,
            tone.segment_rate, None, **{key: held * by for key, held in tone.limits.items()})
            for tone in spec.tones], dofs, spec.ordinate_dim, spec.ordinate_unit)
    power = by[:, None] ** (2 if type(spec) is Specification else 1)
    held = {key: value[:1] * power for key, value in (getattr(spec, 'limits', None) or {}).items()}
    more = {'q': spec.q, 'kind': spec.kind} if isinstance(spec, ShockSpecification) else {}
    out = type(spec)(spec.abscissa, spec.ordinate[:1] * power, response_dof=dofs,
                     ordinate_dim=[spec.ordinate_dim[0]] * len(by),
                     ordinate_unit=[spec.ordinate_unit[0]] * len(by), **held, **more)
    for key in ('narrowbands', 'tone_exclusion'):
        if hasattr(spec, key):
            setattr(out, key, getattr(spec, key))
    return out


ONE = ('random', 'sine', 'srs', 'classical_shock', 'twr', 'mixed')


@pytest.mark.parametrize('module', ONE)
def test_a_test_of_one_control_is_read_at_the_channel_named(module):
    def filled(factors, channel):
        objects = {'Spec': over(SOURCES[module][1](), factors)}
        if module in TONES_OF:
            # in another order than the floor's
            objects['Tones'] = over(TONES_OF[module](), dict(reversed(factors.items())))
        answer = seed(module, channel, **objects)
        assert answer.ok, answer.said
        return {key: answer.result[key] for key in ('sets', 'protective', 'imports')}

    seen = []
    for dof, factor in SCRAMBLED.items():
        seen.append(filled(SCRAMBLED, dof))
        np.testing.assert_equal(rounded(seen[-1]), rounded(filled({dof: factor}, None)))
    assert all(seen[0] != each for each in seen[1:])
    # none named: refused, or said which it is, where what it reads is a record by its number
    spec = {'Spec': over(SOURCES[module][1](), SCRAMBLED)}
    answer = seed(module, **spec)
    if module in ('classical_shock', 'twr'):
        assert any('3Z+, record 1 of 4' in note for note in answer.result['notes'])
    else:
        assert not answer.ok and 'choose one channel' in answer.said
    assert not seed(module, '9Z+', **spec).ok


def rounded(value):
    """A seed's values to nine digits, a pasted waveform's one by one."""
    if isinstance(value, dict):
        return {key: rounded(each) for key, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [rounded(each) for each in value]
    if isinstance(value, str) and '\n' in value:
        return [rounded(float(each)) for each in value.split()]
    return float(f'{value:.9g}') if isinstance(value, float) else value


@pytest.mark.parametrize('module', ['random', 'sine', 'srs', 'mixed'])
def test_one_level_for_every_channel_is_filled_for_all_and_said(module):
    alike = dict.fromkeys(SCRAMBLED, 1.0)
    objects = {'Spec': over(SOURCES[module][1](), alike)}
    if module in TONES_OF:
        objects['Tones'] = TONES_OF[module]()
        objects['Tones'] = over(objects['Tones'], alike)
    answer = seed(module, **objects)
    assert answer.ok, answer.said
    assert any('4 channels ask for the same' in note for note in answer.result['notes'])


@pytest.mark.parametrize('module', ['random', 'sine', 'srs', 'mixed'])
def test_channels_alike_but_for_their_limits_are_not_read_at_the_first(module):
    spec = over(SOURCES[module][1](), dict.fromkeys(SCRAMBLED, 1.0))
    limits = spec.tones[0].limits if module == 'sine' else spec.limits
    if module == 'sine':
        limits['abort_upper'][:, 2] *= 2.0
    else:
        limits['abort_upper'][2] *= 2.0
    answer = seed(module, Spec=spec)
    assert not answer.ok and 'different limits' in answer.said


def by_control(answer, module, dofs):
    """What a seed of several controls fills, by the channel each control is."""
    found = {dof: [] for dof in dofs}
    for each in [*answer.result['sets'], *answer.result['protective']]:
        keys = each['path'].split('.')
        if keys[:2] == ['channels', 'controls']:
            found[dofs[int(keys[2])]].append((keys[3:], each['value']))
        elif keys == ['reference', 'columns']:
            for row in each['value']:
                found[dofs[int(row['channel']) - 1]].append(row['column'])
        elif each['path'] == 'target':
            for dof, control in zip(dofs, each['value']['controls'], strict=True):
                found[dof].append(control)
        elif each['path'] == 'reference':
            wire, n = each['value'], len(dofs)
            upper = [(r, c) for r in range(n) for c in range(r, n)]
            for k, (r, c) in enumerate(upper):
                cross = np.array(wire['re'][k::len(upper)]) + 1j * np.array(
                    wire['im'][k::len(upper)])
                found[dofs[r]].append((dofs[c], cross.tolist()))
                if r != c:
                    found[dofs[c]].append((dofs[r], np.conj(cross).tolist()))
        elif each['path'] == 'parts':
            for part in each['value']:
                for key in ('amplitude', 'phase_deg'):
                    held = part['body'].get(key)
                    for dof, value in zip(dofs, held if isinstance(held, list) else (), strict=False):
                        found[dof].append((part['name'], key, value))
    for each in answer.result['imports']:
        for dof, row in zip(dofs, each['params'].get('selections') or (), strict=False):
            found[dof].append(row['name'])
        if 'path' in each['params']:
            held = drive_convert.read_reference(each['params']['path'])
            for dof in dofs:
                found[dof].append(held.values[:, held.names.index(dof)].tolist())
    return {dof: sorted(map(repr, rounded_complex(rows))) for dof, rows in found.items()}


def rounded_complex(rows):
    return json.loads(json.dumps(rows, default=lambda z: [0.0 + float(f'{z.real:.6g}'),
                                                          0.0 + float(f'{z.imag:.6g}')]))


def scrambled(spec, order):
    """The same specification with its channels in another order."""
    if isinstance(spec, SineSweepSpecification):
        return SineSweepSpecification([SineTone(
            tone.name, tone.start_time, tone.frequency, tone.amplitude[:, order],
            tone.segment_type, tone.segment_rate, tone.phase[:, order],
            **{key: held[:, order] for key, held in tone.limits.items()})
            for tone in spec.tones], [spec.response_dof[k] for k in order], spec.ordinate_dim,
            spec.ordinate_unit)
    records = list(order)
    if type(spec) is Specification:
        autos = [k for k in range(spec.num_records)
                 if spec.response_dof[k] == spec.reference_dof[k]]
        records = [autos[k] for k in order]
        records += [k for k in reversed(range(spec.num_records)) if k not in autos]
    more = {} if type(spec) is not Specification else {
        'reference_dof': [spec.reference_dof[k] for k in records]}
    if isinstance(spec, ShockSpecification):
        more = {'q': spec.q, 'kind': spec.kind}
    out = type(spec)(spec.abscissa, spec.ordinate[records],
                     response_dof=[spec.response_dof[k] for k in records],
                     ordinate_dim=[spec.ordinate_dim[k] for k in records],
                     ordinate_unit=[spec.ordinate_unit[k] for k in records], **more,
                     **{key: held[records]
                        for key, held in (getattr(spec, 'limits', None) or {}).items()})
    for key in ('narrowbands', 'tone_exclusion'):
        if getattr(spec, key, None):
            setattr(out, key, getattr(spec, key))
    return out


def drives():
    t = np.arange(1024) / 2048.0
    fade = np.sin(np.pi * np.arange(1024) / 1023) ** 2 * np.sin(2 * np.pi * 60 * t)
    return TransientSpecification(t, np.array([0.1, 0.2, 0.3, 0.4])[:, None] * fade,
                                  response_dof=['1Z+', '2Z+', '3Z+', '4Z+'],
                                  ordinate_dim=['voltage'] * 4, ordinate_unit=['V'] * 4)


@pytest.mark.parametrize('module', [each for each in seeds.FILLS if each not in ONE])
def test_a_test_of_several_controls_is_filled_by_the_channels_names(module):
    made = drives() if module == 'playback' else SOURCES[module][1]()
    order = [2, 0, 3, 1]

    def filled(at, tones_at):
        objects = {'Spec': scrambled(made, at)}
        if module in TONES_OF:
            tones = TONES_OF[module]()
            tones.tones[0].amplitude[:] *= [1.0, 2.0, 3.0, 4.0]
            for held in tones.tones[0].limits.values():
                held[:] *= [1.0, 2.0, 3.0, 4.0]
            objects['Tones'] = scrambled(tones, tones_at)
        answer = seed(module, **objects)
        assert answer.ok, answer.said
        dofs = answer.result.get('controls') or list(dict.fromkeys(objects['Spec'].response_dof))
        assert dofs == [f'{k + 1}Z+' for k in at] or module == 'mimo_random'
        out = by_control(answer, module, dofs)
        seeds.discard(answer.result)
        assert all(out.values())
        return dofs, out

    # the tones stand in an order of their own
    plain, again = filled([0, 1, 2, 3], [0, 1, 2, 3]), filled(order, [1, 3, 2, 0])
    assert plain[0] != again[0] and plain[1] == again[1]
    assert module == 'playback' or len({repr(rows) for rows in plain[1].values()}) > 1
    # and none is a channel's alone
    objects = {'Spec': made, **({'Tones': TONES_OF[module]()} if module in TONES_OF else {})}
    assert not seed(module, plain[0][1], **objects).ok


SIDES = [(kind, side) for kind in ('warning', 'abort') for side in ('lower', 'upper')]


@pytest.mark.parametrize('kind, side', SIDES)
@pytest.mark.parametrize('module', [each for each in seeds.FILLS if each not in (
    'classical_shock', 'twr', 'mimo_twr', 'playback')])
def test_a_limit_with_one_side_is_said_by_every_test(module, kind, side):
    """A waveform has no limits; anything else says that the one it has is not filled."""
    spec = SOURCES[module][1]()
    tones = TONES_OF[module]() if module in TONES_OF else None
    for held in ([spec] if tones is None else [spec, tones]):
        limits = held.tones[0].limits if isinstance(held, SineSweepSpecification) else held.limits
        limits.pop(f'{kind}_{side}', None)
        if tones is held and f'{kind}_{"upper" if side == "lower" else "lower"}' not in limits:
            other = 'upper' if side == 'lower' else 'lower'
            limits[f'{kind}_{other}'] = held.tones[0].amplitude * (2.0 if other == 'upper'
                                                                   else 0.5)
    word = 'alarm' if kind == 'warning' else 'abort'
    answer = seed(module, Spec=spec, **({'Tones': tones} if tones else {}))
    assert answer.ok, answer.said
    left = [each for each in answer.result['findings'] if each['kind'] == 'limit_not_held'
            and f'{word} limit at' in each['effect']]
    assert len(left) == (1 if tones is None else 2)
    assert not any(each['path'].endswith(f'{"alarm" if kind == "warning" else "abort"}_db')
                   and 'parts' not in each['path'] for each in answer.result['protective'])


@pytest.mark.parametrize('module', ['mimo_random', 'mimo_mixed'])
def test_a_limit_of_some_channels_is_said(module):
    spec = SOURCES[module][1]()
    spec.limits['abort_lower'][0] = spec.limits['abort_upper'][0] = np.nan
    answer = seed(module, Spec=spec)
    assert answer.ok, answer.said
    assert any('at no other channel' in each['effect'] for each in answer.result['findings'])


def test_a_tone_of_a_test_of_several_shakers_starts_when_it_did():
    tones = TONES_OF['mimo_mixed']()
    tones.tones[0].start_time = 7.0
    answer = seed('mimo_mixed', Spec=SOURCES['mimo_mixed'][1](), Tones=tones)
    parts = next(each['value'] for each in answer.result['sets'] if each['path'] == 'parts')
    assert next(each['window']['on_s'] for each in parts if each['body']['kind'] == 'tone') == 7.0
    assert any('starts 7' in note for note in answer.result['notes'])
