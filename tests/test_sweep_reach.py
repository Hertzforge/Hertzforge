"""How sharp a resonance a sweep builds, and how closely a test holds the sweep's frequency."""

import re
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core import sweep_reach as reach
from hertzforge.core.sweep_rate import simulate_sweep

ROOT = Path(__file__).resolve().parents[1]


def test_the_measure_is_the_one_of_the_source():
    """Eq. 10 has the rate in Hz a minute: Q**2 K / (60 fn**2)."""
    assert reach.eta_of(20.0, 25.0, 0.5, 'linear') == pytest.approx(25.0 ** 2 * 30.0 / (60 * 400.0))
    # two octaves a minute at 20 Hz is 20 ln(4) / 60 Hz/s
    assert reach.hertz_per_second(20.0, 2.0, 'log') == pytest.approx(20.0 * np.log(4.0) / 60.0)


@pytest.mark.parametrize('eta', [0.1, 0.3, 0.83, 3.0, 10.0])
def test_the_closed_form_is_what_an_integration_and_a_simulation_give(eta):
    k = 2.0 * eta / np.pi
    s = np.linspace(0.0, 30.0, 60001)
    kernel = np.exp(-s - 0.5j * k * s ** 2)
    direct = max(abs(np.trapezoid(kernel * np.exp(1j * k * x * s), s))
                 for x in np.linspace(0.0, 4.0 + 4.0 / np.sqrt(k), 400))
    assert reach.share_of(eta) == pytest.approx(direct, abs=1e-3)
    q = 300.0
    both = [simulate_sweep(1.0, q, sign * eta / q ** 2, 0).peak_share for sign in (1, -1)]
    assert np.mean(both) == pytest.approx(reach.share_of(eta), abs=4e-3)


def test_95_percent_is_reached_at_an_eta_of_0_83():
    assert reach.light_eta() == pytest.approx(0.8286, abs=1e-3)
    assert reach.share_of(reach.light_eta()) == pytest.approx(0.95, abs=1e-6)
    assert reach.share_of(1e-6) == 1.0


@pytest.mark.parametrize('rate, law', [(2.0, 'log'), (1.0, 'linear')])
@pytest.mark.parametrize('frequency', [5.0, 60.0, 2000.0])
@pytest.mark.parametrize('descending', [False, True])
def test_the_highest_q_reaches_the_share_and_a_sharper_one_does_not(rate, law, frequency, descending):
    q = reach.highest_q(frequency, rate, law, descending=descending)
    assert reach.reached(frequency, q, rate, law, descending=descending) == pytest.approx(
        0.95, abs=2e-3)
    assert reach.reached(frequency, 1.3 * q, rate, law, descending=descending) < 0.945
    assert reach.lowest_frequency(q, rate, law, descending=descending) == pytest.approx(
        frequency, rel=0.05)     # a low Q is read once a cycle, so in steps


def test_a_sweep_too_fast_for_anything_says_so():
    assert reach.highest_q(5.0, 1000.0, 'log') is None


def test_the_step_of_a_tick_and_the_longest_tick_answer_each_other():
    for law, rate in (('log', 2.0), ('linear', 1.0)):
        tick = reach.longest_tick((5.0, 500.0), rate, law, 0.5, 0.1)
        steps = [reach.frequency_step(f, rate, law, tick) / reach.allowed_hz(f, 0.5, 0.1)
                 for f in (5.0, 20.0, 500.0)]
        assert max(steps) == pytest.approx(1.0)


def test_the_ticks_are_the_control_services_own():
    config = (ROOT / 'crates/sds-control/src/sine/config.rs').read_text(encoding='utf-8')
    law = (ROOT / 'crates/hertzforge-sine/src/law/mod.rs').read_text(encoding='utf-8')

    def held(text, name):
        return float(re.search(rf'pub const {name}: f64 = ([\d.]+);', text)[1])

    assert held(config, 'DEFAULT_TICK_MS') == 1000.0 * reach.TICK_S
    assert held(config, 'MAX_TICK_MS') == 1000.0 * reach.LONGEST_TICK_S
    assert held(law, 'MIN_TICK_S_BUILTIN') == reach.SHORTEST_TICK_S
