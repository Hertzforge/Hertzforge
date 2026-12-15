"""`schema/make_golden.py` writes the golden frames every codec is tested against. Run into a
scratch folder, it writes every frame exactly as committed in `schema/golden/`, so regenerating
the frames never changes one by accident."""

from __future__ import annotations

import importlib.util
import math
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden'


def _script():
    spec = importlib.util.spec_from_file_location('make_golden', ROOT / 'schema' / 'make_golden.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_writes_every_golden_frame_as_committed(tmp_path, monkeypatch):
    script = _script()
    monkeypatch.setattr(script, 'HERE', tmp_path)
    script.main()
    written = sorted(p.name for p in tmp_path.iterdir() if p.is_file())
    assert written, 'the script wrote nothing'
    missing = [name for name in written if not (GOLDEN / name).is_file()]
    differ = [name for name in written
              if (GOLDEN / name).is_file() and (GOLDEN / name).read_bytes() != (tmp_path / name).read_bytes()]
    assert not missing, f'written but not committed: {missing}'
    assert not differ, f'written differently from the committed frame: {differ}'


def test_the_octave_bands_are_the_analysis_sides():
    """The control service draws a run's densities on the analysis side's octave bands
    (`hertzforge.core.octave`). The goldens are written with a standard-library copy of that
    rule, and the Rust service is tested against the goldens, so the copy is held to the
    original here: the edges and the banded values, with lines that are not numbers and a band
    the lines only partly cover."""
    import numpy as np

    from hertzforge.core import octave

    script = _script()
    lines = np.arange(0.0, 2049.0) * 2.0
    values = 1e-3 * (1.0 + np.sin(lines / 37.0) ** 2)
    values[:40] = np.nan
    left, right = octave.bin_bounds(lines)
    line_edges = [*left, right[-1]]
    low = float(left[left > 0.0].min())
    bounds = octave.edges(low, right[-1], octave.PER_OCTAVE)
    got = script._octave_band(line_edges, list(values))
    assert got is not None
    # the copy rounds each edge to 12 figures, as the service does; a band whose content is a
    # thin slice of a line's bin moves with its edge by a few parts in 1e11
    np.testing.assert_allclose(got[0], bounds, rtol=1e-11)
    want = octave.resample(lines, values, bounds)[0]
    np.testing.assert_allclose(got[1], want, rtol=1e-9, equal_nan=True)
    assert np.isnan(want[0]) and np.isfinite(want[-1]) and want[-1] < want[-2]
    assert script.OCTAVE_PER == octave.PER_OCTAVE


def test_the_edges_round_to_twelve_figures_the_same_on_every_platform():
    """The control service and the generator round each band edge to 12 significant figures,
    because `10 ** x` is not correctly rounded in every math library and the golden frames
    are compared byte for byte on macOS, Linux and Windows. That holds only while every edge,
    computed exactly from the float exponent both compute alike, stays clear of a 12-figure
    rounding midpoint by more than a library's error of a bit or so: 1/6 octave keeps 30."""
    from decimal import Decimal, getcontext

    getcontext().prec = 80
    script = _script()
    step = 0.3 / script.OCTAVE_PER
    clearance = []
    for k in range(-60, 141):                      # 1 mHz to 10 MHz
        exact = Decimal(10) ** Decimal(step * k)
        spacing = Decimal(10) ** (exact.adjusted() - 11)
        off = abs((exact / spacing) % 1 - Decimal('0.5')) * spacing
        clearance.append(float(off / Decimal(math.ulp(float(exact)))))
    assert min(clearance) > 30
    assert script._octave_edges(1100.0, 1150.0) == [1000.0, 1122.01845430, 1258.92541179]
