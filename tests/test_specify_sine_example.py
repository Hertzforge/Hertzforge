"""The swept sine example (`examples/specify_sine/derive_sine.py`) runs from end to end."""

import importlib.util
from pathlib import Path

import pytest

from hertzforge.core.sine import SineSweepSpecification

EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'specify_sine' / 'derive_sine.py'


def test_the_example_makes_a_notched_specification_with_its_time_on_test(capsys):
    spec = importlib.util.spec_from_file_location('derive_sine', EXAMPLE)
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    project, name = example.derive()
    assert isinstance(project[name], SineSweepSpecification)
    entry = project['Record'].steps[-1]['quality'][0]
    # four sweeps of log2(100) octaves at 2 octaves a minute
    assert entry['test_seconds'] == pytest.approx(797.3, abs=0.1)
    # 2 g raised 3 dB, times abs(H) of 10.05, held to 10 g
    assert entry['notches'][0]['deepest_db'] == pytest.approx(9.06, abs=0.02)
    example.main()
    assert '797.3 s on test' in capsys.readouterr().out
