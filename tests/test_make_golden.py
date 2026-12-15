"""`schema/make_golden.py` writes the golden frames every codec is tested against. Run into a
scratch folder, it writes every frame exactly as committed in `schema/golden/`, so regenerating
the frames never changes one by accident."""

from __future__ import annotations

import importlib.util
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
    np.testing.assert_allclose(got[0], bounds, rtol=1e-14)
    want = octave.resample(lines, values, bounds)[0]
    np.testing.assert_allclose(got[1], want, rtol=1e-12, equal_nan=True)
    assert np.isnan(want[0]) and np.isfinite(want[-1]) and want[-1] < want[-2]
    assert script.OCTAVE_PER == octave.PER_OCTAVE
