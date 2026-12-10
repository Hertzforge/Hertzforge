"""The workflow guide's concept figures drawn by Hertzforge from a script (`tools/make_guide_figures.py`
and `tools/guide_readings.py`): each concept figure's reading comes from the analysis service,
and the figures Hertzforge has no reading for are the ones listed, and no others."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import numpy as np
import pytest

from hertzforge.core.data import Psd, Specification
from hertzforge.record import RecordError, find_chrome

TOOLS = pathlib.Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))


def _tool(name):
    """A script in tools/, loaded from its file: it is this repository's own code, not an installed package."""
    spec = importlib.util.spec_from_file_location(name, TOOLS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guide_readings = _tool('guide_readings')
make_guide_figures = _tool('make_guide_figures')

#: the figures whose reading Hertzforge does not have, each with why (`guide_readings`)
NO_READING = {'sine_tracking_band', 'plot_composition', 'transformation_residual'}
#: the figures that draw some of their pictures, and not the rest
PARTLY = {'rms_check', 'mixed_mode'}


def _psd():
    f = np.linspace(20.0, 2000.0, 200)
    level = np.full((1, f.size), 1e-3)
    spec = Specification(f, level, response_dof=['101Z+'],
                         ordinate_dim=['acceleration**2/frequency'],
                         abort_upper=level * 4, abort_lower=level / 4)
    psd = Psd(f, level * 1.1, response_dof=['101Z+'], reference_dof=['101Z+'],
              ordinate_dim=['acceleration**2/frequency'])
    return psd, spec


def test_every_figure_of_the_guide_script_is_run():
    names = [name for name in dir(make_guide_figures)
             if not name.startswith('_') and callable(getattr(make_guide_figures, name))
             and getattr(make_guide_figures, name).__module__ == make_guide_figures.__name__
             and name not in ('run_figures', 'write_index', 'parse')]
    assert sorted(names) == sorted(make_guide_figures.FIGURES)


def test_a_reading_comes_back_as_the_shells_views():
    psd, spec = _psd()
    views = guide_readings.run({'PSD': psd, 'Spec': spec}, 'project.spec_lines_out',
                               spectrum='PSD', specification='Spec')
    assert views and all(view.get('view') for view in views)


def test_a_reading_with_no_operation_says_so():
    with pytest.raises(guide_readings.NoReading, match='no operation'):
        guide_readings.run({}, 'project.no_such_reading')


@pytest.mark.slow
def test_the_guide_figures_draw(tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    make_guide_figures.OUT = tmp_path
    rows = make_guide_figures.run_figures(make_guide_figures.FIGURES)
    results = {name: result for name, result, _ in rows}
    assert {n for n, r in results.items() if r == 'failed'} == set()
    assert {n for n, r in results.items() if r == 'no reading'} == NO_READING
    assert {n for n, r in results.items() if r == 'partly drawn'} == PARTLY
    assert len(list(tmp_path.glob('*.png'))) == 49
