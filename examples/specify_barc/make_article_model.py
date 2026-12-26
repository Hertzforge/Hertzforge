"""The small simulated article model the guide's section on tailoring uses, and its checks.

    python examples/specify_barc/make_article_model.py

Nothing here was measured. The control is the channel the specification of
`derive_specification.py` is for and follows the drive, as a controlled gauge does. A second
gauge, with a limit on its response, has one resonance, so that Notch at Resonances has something
to do. The model is a closed form, marked simulated, with one check that found it current.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from hertzforge.core import article_model as am

HERE = Path(__file__).resolve().parent
MODEL, CHECKS = 'article_model', 'article_checks.json'
#: the channel the worked example's specification is for
CONTROL = (113, 'Z+')
#: the lines, Hz: the band the worked example asks for, and a little past each end
STEP_HZ, FIRST_HZ, LAST_HZ = 5.0, 10.0, 2050.0
#: the resonance of the watched gauge: its frequency, share of critical damping, and gain there
RESONANCE_HZ, DAMPING, GAIN = 440.0, 0.02, 12.0
#: the density the watched gauge may see, g^2/Hz: an example value, not a recommendation
LIMIT_G2_HZ = 1.0


def model() -> am.ArticleModel:
    """The model, its limit in force when it was measured."""
    f = np.arange(round(FIRST_HZ / STEP_HZ), round(LAST_HZ / STEP_HZ) + 1) * STEP_HZ
    ratio = f / RESONANCE_HZ
    response = np.zeros((f.size, 2, 1), dtype=complex)
    response[:, 0, 0] = 1.0
    response[:, 1, 0] = GAIN * 2 * DAMPING / (1.0 - ratio**2 + 2j * DAMPING * ratio)
    return am.simulated(
        f, response,
        [{'node': CONTROL[0], 'direction': CONTROL[1], 'role': 'control'},
         {'node': 900, 'direction': CONTROL[1], 'role': 'limit'}],
        [{'node': 1, 'direction': CONTROL[1]}], resonances=[(RESONANCE_HZ, DAMPING)],
        name='Example Article',
        limits=[{'channel': 2, 'statistic': 'psd', 'value': LIMIT_G2_HZ}], station={'voltage_peak_v': 50.0, 'voltage_rms_v': 10.0})


def write(folder: Path) -> None:
    """The model's folder and the file of its checks, in `folder`, in place of any there."""
    made = model()
    shutil.rmtree(folder / MODEL, ignore_errors=True)
    am.write(made, folder / MODEL)
    (folder / CHECKS).write_text(json.dumps(made.ledger, indent=1) + '\n', encoding='utf-8')


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__.partition('\n')[0]).parse_args()
    write(HERE)
