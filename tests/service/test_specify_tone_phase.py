"""A sine tone at several controls: the phases the event's records agree on are written with it, and
where they give none, or disagree, the tone is written in phase and a finding says so."""

from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core import tone_phase as core
from hertzforge.core.sine import SineSweepSpecification
from hertzforge.io import native, seeds
from hertzforge.report import derivation as report
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import SI

from .conftest import wire_views
from .test_environment_ops import OPS, run
from .test_seeds_shakers import matrix
from .test_specify_tones import T, history, kinds_of, lived, noise, notes

GUIDE = ' '.join((Path(__file__).parents[2] / 'docs/specify.md').read_text(
    encoding='utf-8').split())
AT = ['1Z+', '2X+']
BOTH = '1Z+, 2X+'
KIND = 'tone_phase_assumed'
SHARED = 'tone_level_shared'


def flight(seed, apart, start=0.7, frequency=100.0, second=3.0):
    """One record at two controls, the tone at the second `apart` degrees from the first."""
    angle = 2 * np.pi * frequency * T + start * seed
    return history(np.vstack([noise(10 * seed) + 3.0 * np.sin(angle),
                              noise(10 * seed + 1) + second * np.sin(angle + np.radians(apart))]),
                   dofs=AT)


def lifted(*apart, dof=BOTH, level_at=None, **given):
    more = {} if level_at is None else {'level_at': level_at}
    p = lived(*((f'Run {k}', flight(k, degrees, **given)) for k, degrees in enumerate(apart, 1)))
    views = run(p, 'project.lift_tones', source='Run 1', classes='100: sine', dof=dof, **more,
                more='\n'.join(f'Run {k}' for k in range(2, len(apart) + 1)), derivation='Record')
    return p, views


def degrees(spec, tone=0):
    return np.degrees(spec.tones[tone].phase)


def on_floor(p, floor=None):
    """The tones laid on a matrix at both controls, and the seed of the several-shaker test."""
    p.add('Shaped', matrix(2) if floor is None else floor)
    views = run(p, 'project.mixed_specification', floor='Shaped', tones='Tones of Run 1',
                derivation='Record')
    return views, seeds.seed(p, 'Mixed Specification', 'mimo_mixed',
                             tones='Mixed Specification Sines')


def tone_part(part):
    parts = next(each['value'] for each in part['sets'] if each['path'] == 'parts')
    return next(each for each in parts if each['body']['kind'] == 'tone')


def test_phases_the_records_agree_on_are_written_and_the_seed_carries_them(validate):
    p, views = lifted(50.0, 54.0)
    spec = p['Tones of Run 1']
    assert spec.response_dof == AT
    # the sign: a control that leads the first by 52 degrees is written at +52
    assert degrees(spec)[0] == pytest.approx([0.0, 52.0], abs=0.5)
    step = p['Record'].steps[-1]
    assert KIND not in kinds_of(step)
    held = step['quality'][0]['tones'][0]['phase']
    assert held['measured'] and held['records'] == ['Run 1', 'Run 2']
    assert held['spread_deg'] == pytest.approx(2.0, abs=0.5) and held['limit_deg'] == 20.0
    said = notes(views)
    for words in ('Run 1 and Run 2', '2X+ 52', 'from 1Z+', '20°'):
        assert words in said, words
    wire_views(views, validate)

    views, part = on_floor(p)
    mixed = p['Mixed Specification Sines']
    assert mixed.response_dof == AT
    assert degrees(mixed)[0] == pytest.approx([0.0, 52.0], abs=0.5)
    assert KIND not in kinds_of(p['Record'].steps[-1])
    assert tone_part(part)['body']['phase_deg'] == pytest.approx([0.0, 52.0], abs=0.5)
    assert 'phase_open' not in [each['kind'] for each in part.get('findings', ())]
    assert 'Tone 1, measured in Run 1, Run 2' in ' '.join(part['notes'])
    # a margin on the tones keeps the phases, and what is known of them
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=3.0,
        derivation='Record')
    raised = p[p['Record'].steps[-1]['produced'][1]['name']]
    assert degrees(raised)[0] == pytest.approx([0.0, 52.0], abs=0.5)
    assert core.phases_told(raised) == {'Tone 1': 'Run 1, Run 2'}


def test_records_that_disagree_write_it_in_phase_with_a_finding(validate):
    p, views = lifted(10.0, 100.0)
    assert not np.any(p['Tones of Run 1'].tones[0].phase)
    step = p['Record'].steps[-1]
    (found,) = [each for entry in step['quality'] for each in entry.get('findings', ())
                if each['kind'] == KIND]
    assert found['severity'] == 'look' and found['limit'] == 20.0
    assert found['measured'] == pytest.approx(48.0, abs=3.0)
    for words in ('assumed', 'stress', '1Z+', '2X+', '100 Hz'):
        assert words in found['effect'], words
    assert not step['quality'][0]['tones'][0]['phase']['measured']
    wire_views(views, validate)
    # said once: the step that lays them on the floor adds nothing to it, and the seed says it
    _views, part = on_floor(p)
    assert KIND not in kinds_of(p['Record'].steps[-1])
    assert tone_part(part)['body']['phase_deg'] == [0.0, 0.0]
    (opened,) = [each for each in part['findings'] if each['kind'] == 'phase_open']
    assert 'Tone 1' in opened['effect'] and 'assumed' in opened['effect']


def test_one_records_phases_are_written_and_said_to_be_of_one():
    p, views = lifted(-120.0)
    assert degrees(p['Tones of Run 1'])[0] == pytest.approx([0.0, -120.0], abs=0.5)
    assert KIND not in kinds_of(p['Record'].steps[-1])
    assert 'one record' in notes(views) and 'whether another would agree' in notes(views)


def test_the_angle_is_a_circles():
    p, _views = lifted(178.0, -178.0)
    assert abs(degrees(p['Tones of Run 1'])[0][1]) == pytest.approx(180.0, abs=1.0)
    assert p['Record'].steps[-1]['quality'][0]['tones'][0]['phase']['spread_deg'] < 3.0


@pytest.mark.parametrize('case', ['one_control', 'no_tone_there', 'not_measured_there'])
def test_no_phase_available_is_never_refused(case):
    if case == 'no_tone_there':
        p, _views = lifted(0.0, 0.0, second=0.0)
    else:
        p, _views = lifted(50.0, 50.0, **({'dof': '1Z+'} if case == 'one_control' else
                                           {'dof': '1Z+, 9Y+', 'level_at': 'one'}))
    if case != 'one_control':
        assert KIND in kinds_of(p['Record'].steps[-1])
        assert not np.any(p['Tones of Run 1'].tones[0].phase)
        return
    # written at one place, as it always was, and laid on a floor of two
    assert p['Tones of Run 1'].response_dof == ['1Z+']
    assert KIND not in kinds_of(p['Record'].steps[-1])
    _views, part = on_floor(p)
    (found,) = [each for entry in p['Record'].steps[-1]['quality']
                for each in entry.get('findings', ()) if each['kind'] == KIND]
    assert 'Written at DOF' in found['effect']
    # the sines hold what they held before phases were read, so an old record makes them again
    assert 'phase' not in p['Mixed Specification Sines'].comment
    assert tone_part(part)['body']['phase_deg'] == [0.0, 0.0]


def test_a_phase_that_wanders_within_a_record_is_none():
    x = flight(1, 0.0)
    x.ordinate[1] = noise(99) + 3.0 * np.sin(2 * np.pi * 100.0 * T + 2 * np.pi * T / T[-1])
    p = lived(('Run 1', x))
    run(p, 'project.lift_tones', source='Run 1', classes='100: sine', dof=BOTH,
        derivation='Record')
    assert KIND in kinds_of(p['Record'].steps[-1])


def test_controls_in_another_order_keep_their_own_phase():
    p, _views = lifted(50.0, 50.0, dof='2X+, 1Z+')
    assert degrees(p['Tones of Run 1'])[0] == pytest.approx([0.0, -50.0], abs=0.5)
    on_floor(p)
    assert degrees(p['Mixed Specification Sines'])[0] == pytest.approx([0.0, 50.0], abs=0.5)


def test_a_dof_typed_twice_is_refused():
    with pytest.raises(ProtocolError, match='twice'):
        lifted(50.0, dof='1Z+, 1Z+')


def test_what_is_known_of_the_phases_is_saved_and_replays(tmp_path):
    from hertzforge.core.derivation import replay

    from .test_specify_mimo import ran

    p, _views = lifted(50.0, 54.0)
    on_floor(p)
    assert replay(p, p['Record'], ran(p))['identical']
    native.save(p['Tones of Run 1'], tmp_path / 'kept.hzf')
    (kept,) = tmp_path.iterdir()
    back = native.load(kept)
    # and the report states where it was measured, with each phase in a table of the tones
    held = report._specified(back, None, SI)
    assert held['said'] == ['Tone 1, phase between controls: measured in Run 1, Run 2']
    table = next(each for each in held['tables'] if each['title'] == 'Tones at Each Control')
    assert table['rows'][1][0] == '2X+' and table['rows'][1][1].endswith(', 51.7°')
    assert isinstance(back, SineSweepSpecification)
    assert core.phases_told(back) == {'Tone 1': 'Run 1, Run 2'}
    plain = copy.copy(back)
    plain.comment = 'measured'
    assert core.phases_told(plain) == {}


def test_the_help_and_the_guide_say_when_phases_are_written():
    for op in ('project.lift_tones', 'project.mixed_specification'):
        for words in ('phase between controls', 'agree within 20°', 'assumed'):
            assert words in OPS[op].summary, words
    for words in ('Phase of a tone between controls assumed', 'agree within 20°',
                  'stress depends on'):
        assert words in GUIDE, words


# ---- the level at each control ------------------------------------------------------------------


def levels(spec, tone=0):
    return spec.tones[tone].amplitude.max(axis=0)


def test_each_control_has_its_own_level_and_the_floor_and_the_seed_take_them(validate):
    p, views = lifted(50.0, 54.0, second=1.5)
    assert levels(p['Tones of Run 1']) == pytest.approx([3.0, 1.5], rel=0.03)
    step = p['Record'].steps[-1]
    held = step['quality'][0]['tones'][0]
    assert held['level_at'] == 'own' and [each['control'] for each in held['at']] == AT
    assert SHARED not in kinds_of(step)
    first = views[0]
    assert first['title'] == 'Tones' and '1Z+' in first['rows'][0]['value']
    wire_views(views, validate)
    views, part = on_floor(p)
    mixed = p['Mixed Specification Sines']
    assert levels(mixed) == pytest.approx([3.0, 1.5], rel=0.03)
    assert degrees(mixed)[0] == pytest.approx([0.0, 52.0], abs=1.0)
    body = tone_part(part)['body']
    first, second = (each['g_pk'] for each in body['amplitude'])
    assert first / second == pytest.approx(2.0, rel=0.05)
    (parts,) = [each for each in views if each.get('title') == 'On the floor']
    assert {'1Z+', '2X+'} <= {row[5] for row in parts['rows']}
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
        derivation='Record')
    raised = p[p['Record'].steps[-1]['produced'][1]['name']]
    assert levels(raised) == pytest.approx(10 ** 0.3 * levels(mixed))
    assert '2X+' in p['Record'].steps[-1]['note']


def test_one_level_at_every_control_is_written_only_when_asked_for_and_is_said(validate):
    p, views = lifted(50.0, 54.0, second=1.5, level_at='one')
    assert levels(p['Tones of Run 1']) == pytest.approx([3.0, 3.0], rel=0.03)
    step = p['Record'].steps[-1]
    (found,) = [each for entry in step['quality'] for each in entry.get('findings', ())
                if each['kind'] == SHARED]
    assert found['measured'] == pytest.approx(6.0, abs=0.4) and '2X+' in found['effect']
    assert step['chosen']['level_at']['by'] == 'person'
    assert 'One level at every control, as asked' in notes(views)
    wire_views(views, validate)


def test_a_control_the_tone_is_not_seen_at_gets_the_most_it_can_be_and_says_so():
    p, views = lifted(50.0, second=0.0)
    high, low = levels(p['Tones of Run 1'])
    assert high == pytest.approx(3.0, rel=0.03) and 0.0 < low < 0.5
    assert 'does not stand over the floor at 2X+' in notes(views)
    assert p['Record'].steps[-1]['quality'][0]['tones'][0]['at'][1]['at_most']


def test_tones_lifted_at_one_control_and_laid_on_two_say_the_level_is_shared():
    p, _views = lifted(50.0, dof='1Z+')
    on_floor(p)
    assert SHARED in kinds_of(p['Record'].steps[-1])


def test_a_control_no_record_is_at_has_no_level_of_its_own():
    with pytest.raises(ProtocolError, match='no record is at 5Y'):
        lifted(50.0, dof='1Z+, 5Y+')


def test_the_time_on_test_of_tones_is_set_with_no_level_changed():
    p, _views = lifted(50.0)
    before = p['Tones of Run 1'].tones[0]
    run(p, 'project.set_test_duration', specification='Tones of Run 1', test_duration=600.0,
        derivation='Record')
    after = p['Tones of Run 1'].tones[0]
    assert after.duration() == pytest.approx(600.0) and before.duration() < 600.0
    assert np.array_equal(after.amplitude, before.amplitude)
    assert '10 min' in p['Record'].steps[-1]['note']
    run(p, 'project.undo_last_step', derivation='Record', by='A. Person')
    assert p['Tones of Run 1'].tones[0].duration() == pytest.approx(before.duration())
