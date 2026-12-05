"""The one color scale: the Python table and the shell's are the same
numbers, so a scan, a time comparison and a report color a value as the
shell does."""

from __future__ import annotations

import re
from pathlib import Path

from hertzforge.drawing.theme import VIRIDIS

COLORMAP = Path(__file__).resolve().parents[1] / 'ui' / 'src' / 'lib' / 'viz' / 'colormap.ts'


def test_the_python_viridis_is_the_shells():
    text = COLORMAP.read_text(encoding='utf-8')
    table = re.search(r'const STOPS: \[number, number, number\]\[\] = \[(.*?)\n\];', text,
                      re.DOTALL)
    assert table, 'the shell names its stops STOPS'
    shell = tuple(tuple(int(v) for v in stop)
                  for stop in re.findall(r'\[(\d+), (\d+), (\d+)\]', table.group(1)))
    assert len(shell) == 11
    assert VIRIDIS == shell
