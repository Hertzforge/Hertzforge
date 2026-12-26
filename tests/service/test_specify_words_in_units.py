"""What a derivation's steps say, in the units its reader chose: no sentence of any kind of
specification keeps a level in SI beside the tables that have it in the reader's own unit."""

from __future__ import annotations

import re

import pytest

from hertzforge.service import display_units

from . import test_environment_ops as rnd
from . import test_specify_one_sided_shock as drop
from . import test_specify_shock as shock
from . import test_specify_sine as sine
from . import test_specify_tones as tones

INCHES = 'in-slinch-lbf-s (g)'
#: a unit of acceleration, velocity or length in SI, however it is written
IN_SI = re.compile(r'\bm/s|\d (m|mm|N|kg)\b')
#: a range whose first end has no unit, which stays a bare number in SI where the second is put in
#: another unit
HALF_SAID = re.compile(r'\d to -?[\d.e-]+ (\(m/s|m/s|m\b|N\b|kg\b)')


def shocks():
    p = shock.service()
    for name in ('Drop A', 'Drop B'):
        shock.run(p, 'screen_shocks', source=name, more='', per_octave='12', low=25.0, high=2000.0,
                  full_scale=2000.0, derivation='Record')
    limit, _ = shock.made_by(p, 'limit_shocks', source='Drop A', more='Drop B', per_octave='12',
                             low=25.0, high=2000.0, full_scale=2000.0, derivation='Record')
    spec, _ = shock.made_by(p, 'shape_shock', limit=limit, tolerance='SMC-S-016', dof='1Z+',
                            derivation='Record')
    shock.run(p, 'synthesize_shock_pulse', specification=spec, sample_rate=shock.RATE,
              derivation='Record')
    return p


def pulse():
    p = drop.held(drop.half_sine())
    drop.run(p, 'propose_shocks', **drop.GIVEN, accept='clear', shortest=0.0005)
    drop.run(p, 'limit_shocks', source='Drop with shocks', derivation='Record', per_octave='12',
             low=25.0, high=2000.0, statistic='envelope', known_change='0.6243319999999999 m/s')
    return p


def sweeps():
    p = sine.with_records('Run 1', 'Run 2')
    made = [sine.made_by(p, 'track_sweep', source=name, **sine.SWEPT, derivation='Record')[0]
            for name in ('Run 1', 'Run 2')]
    limit, _ = sine.made_by(p, 'limit_sines', source=made[0], more=made[1], derivation='Record')
    profile, _ = sine.made_by(p, 'shape_sine', limit=limit, shape='typed', derivation='Record',
                              segments='10 to 80 Hz: 10 g')
    notched, _ = sine.made_by(p, 'notch_sine', source=profile, how='hand', center_hz=45.0,
                              width_hz=5.0, depth_db=6.0, why='A mode', derivation='Record')
    sine.run(p, 'sweep_sine', source=notched, rate='2 oct/min', derivation='Record')
    return p


def sines_on_random():
    p = tones.lived(('Run 1', tones.tonal(1, 100.0)), ('Run 2', tones.tonal(2, 102.0)))
    tones.run(p, 'project.find_tones', **tones.BOTH)
    tones.run(p, 'project.lift_tones', classes=tones.CLASSES, **tones.BOTH)
    tones.mixed(p, margin=3.0)
    return p


def random():
    p = rnd.project.__wrapped__()
    rnd.derived(p, margin_db=3.0)
    return p


def words(held, at=''):
    """Every sentence of a record's steps with where it is, a value a person typed left out."""
    if isinstance(held, str):
        yield at, held
    elif isinstance(held, dict):
        for key, each in held.items():
            if key not in ('params', 'unit', 'reference', 'sha256', 'definition'):
                yield from words(each, f'{at}.{key}')
    elif isinstance(held, (list, tuple)):
        for each in held:
            yield from words(each, at)


@pytest.mark.parametrize('kind', [shocks, pulse, sweeps, sines_on_random, random],
                         ids=lambda each: each.__name__)
def test_no_sentence_of_a_step_keeps_a_level_in_si(kind):
    left = []
    for step in kind()['Record'].steps:
        for at, said in words({key: step[key] for key in ('note', 'quality')}):
            shown = display_units.quantities_in_words(said, INCHES)
            if IN_SI.search(shown) or HALF_SAID.search(said):
                left.append((step['operation'], at, shown))
    assert left == []


def test_a_setting_typed_in_another_unit_is_said_to_four_figures():
    assert display_units.quantities_in_words('the change, 0.6243319999999999 m/s', INCHES) == \
        'the change, 24.58 in/s'
