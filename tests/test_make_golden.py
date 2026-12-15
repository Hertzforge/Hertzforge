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
    for per in script.OCTAVE_OFFERED:
        bounds = octave.edges(low, right[-1], per)
        got = script._octave_band(line_edges, list(values), per)
        assert got is not None
        # the copy rounds each edge to 10 figures, as the service does; a band whose content
        # is a thin slice of a line's bin moves with its edge by a few parts in 1e9
        np.testing.assert_allclose(got[0], bounds, rtol=1e-9, err_msg=f'1/{per}')
        want = octave.resample(lines, values, bounds)[0]
        np.testing.assert_allclose(got[1], want, rtol=1e-7, equal_nan=True, err_msg=f'1/{per}')
        assert np.isnan(want[0]) and np.isfinite(want[-1])
    assert script.OCTAVE_DEFAULT == octave.PER_OCTAVE


def test_the_edges_round_to_ten_figures_the_same_on_every_platform():
    """The control service and the generator round each band edge to 10 significant figures,
    because `10 ** x` is not correctly rounded in every math library and the golden frames
    are compared byte for byte on macOS, Linux and Windows. That holds only while every edge,
    computed exactly from the float exponent both compute alike, stays clear of a rounding
    midpoint by more than a library's error of a bit or so. A plot opens on the band-average
    law's own bands, 1 to 48 to the octave, so every one of those grids is checked; at 12
    figures some (13, 17, 29 and others) come within a unit of the last place."""
    from decimal import Decimal, getcontext

    getcontext().prec = 80
    script = _script()

    def clearance(per: int, figures: int) -> float:
        step = 0.3 / per
        offset = 0.5 if per % 2 else 0.0
        out = math.inf
        for k in range(math.floor(-3 / step) - 2, math.ceil(7 / step) + 3):   # 1 mHz to 10 MHz
            exact = Decimal(10) ** Decimal(step * (k + offset))
            spacing = Decimal(10) ** (exact.adjusted() - (figures - 1))
            off = abs((exact / spacing) % 1 - Decimal('0.5')) * spacing
            out = min(out, float(off / Decimal(math.ulp(float(exact)))))
        return out

    assert min(clearance(per, 10) for per in range(1, 49)) > 40
    assert clearance(29, 12) < 1          # why 12 figures was not enough
    assert script._octave_edges(1100.0, 1150.0) == [1000.0, 1122.018454, 1258.925412]
