"""A sentence that gives several numbers one unit, said in each unit system the package offers."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hertzforge.service.display_units import quantities_in_words
from hertzforge.units import SYSTEMS


@pytest.mark.parametrize('name', sorted(SYSTEMS))
@pytest.mark.parametrize('text, dimension', [
    ('20 Hz: 0.9617, 1.058, 1.827, 0.02 (m/s²)²/Hz; and 3 more', 'acceleration**2/frequency'),
    ('It is 0.5 to 2 m/s² over 3 lines', 'acceleration'),
    ('Between 0.5 and 2 m/s', 'velocity'),
    ('Set 4: 0.5, 2 m', 'length')])
def test_every_number_of_a_list_is_said_in_the_unit_after_it(text, dimension, name):
    system, said = SYSTEMS[name], quantities_in_words(text, name)
    unit = system.label_text(dimension)
    listed = re.compile(r'((?:-?[\d.e+-]+(?:, | to | and ))+-?[\d.e+-]+) (\(?[a-zA-Z])')
    was, now = listed.search(text), listed.search(said)
    assert said[:now.start()] == text[:was.start()] and said[now.end(1) + 1:].startswith(unit)
    numbers = [[float(each) for each in re.split(r', | to | and ', held[1])] for held in (was, now)]
    assert numbers[1] == pytest.approx(
        [float(system.from_si(each, dimension)) for each in numbers[0]], rel=6e-4)


def test_a_number_that_belongs_to_a_name_stays():
    assert quantities_in_words('Flight 2, 9.80665 m/s²', 'in-slinch-lbf-s (g)') == 'Flight 2, 1 g'
    # by hand: 0.0254 m/s is 1 in/s and 0.0508 is 2
    assert quantities_in_words('(0.0254 to 0.0508) m/s at the end, 61 % of its peak',
                               'in-slinch-lbf-s (g)') == '(1 to 2) in/s at the end, 61 % of its peak'


def test_a_psd_is_called_one_in_every_text_the_service_has():
    root = Path(__file__).resolve().parents[1] / 'src' / 'hertzforge'
    said = [str(path.relative_to(root)) for path in root.rglob('*.py')
            if 'autospectral densit' in path.read_text('utf-8').lower()]
    # the one place that reads the words of a report issued before
    assert said == [str(Path('report') / 'labels.py')]
