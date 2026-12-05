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


def test_the_service_colors_by_the_one_interpolation(monkeypatch):
    """A scan's points and a time comparison's stations take their colors
    from `theme.viridis_rgb`, the one interpolation on `VIRIDIS`: its
    stops land on the table's colors and a position between two is
    their mix, rounded."""
    import numpy as np

    from hertzforge.drawing import theme
    from hertzforge.service import ops_time_compare, scans

    at = np.array([0.0, 0.5, 0.05, 1.0, 1.5])
    assert theme.viridis_rgb(at).tolist() == [
        list(VIRIDIS[0]), list(VIRIDIS[5]), [70, 18, 100], list(VIRIDIS[-1]), list(VIRIDIS[-1])]
    asked = []

    def marked(where):
        asked.append(np.asarray(where, dtype=float).tolist())
        return np.zeros((len(where), 3), np.uint8)

    monkeypatch.setattr(theme, 'viridis_rgb', marked)
    scans._by_height(np.array([[0.0, 0.0, 0.0], [10.0, 10.0, 1.0], [0.0, 10.0, 2.0]]))
    ops_time_compare._viridis(np.array([0.0, 1.0, 2.0]), 0.0, 2.0)
    assert asked == [[0.0, 0.5, 1.0], [0.0, 0.5, 1.0]]
