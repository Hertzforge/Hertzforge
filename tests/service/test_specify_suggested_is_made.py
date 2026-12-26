"""What Suggest says of a count of breakpoints is what is made with that count: the same profile,
as far over the limit, for every shape a form offers and every way a limit is read."""

import re

import numpy as np
import pytest

from hertzforge.core.data import Psd
from hertzforge.core.field_limit import BAND_RULES, fit_envelope
from hertzforge.project import Project
from hertzforge.service.ops_specify_random import (
    MOST_BREAKPOINTS,
    OPERATIONS,
    _limit_of,
    suggest_breakpoints,
)

SHAPE = next(op for op in OPERATIONS if op.id == 'project.shape_profile')


def rough(seed, lines=450, banded=False):
    """A limit of a few broad humps under line-to-line scatter, as a tolerance limit over a
    handful of short records is."""
    rng = np.random.default_rng(seed)
    f = np.geomspace(20.0, 2000.0, 40) if banded else np.linspace(20.0, 2000.0, lines)
    x = np.log10(f)
    level = sum(rng.uniform(4, 14) * np.exp(-((x - at) / rng.uniform(0.05, 0.25)) ** 2)
                for at in rng.uniform(1.4, 3.2, 6))
    if not banded:
        level = level + rng.normal(size=lines) * 0.6
    project = Project('Trial')
    width = {'bandwidth': f * (2 ** (1 / 12) - 2 ** (-1 / 12))} if banded else {}
    project.add('Limit', Psd(f, [10 ** (level / 10)], response_dof=['A'],
                             ordinate_dim='acceleration**2/frequency', **width))
    return project


@pytest.mark.parametrize('rule', BAND_RULES)
@pytest.mark.parametrize('banded', [False, True])
@pytest.mark.parametrize('shape', ['lines', 'plateau'])
def test_apply_makes_what_suggest_said(shape, banded, rule):
    for seed in range(6):
        project = rough(seed, banded=banded)
        asked = {'limit': 'Limit', 'shape': shape, 'max_overshoot_db': 3.0, 'band_rule': rule}
        said = suggest_breakpoints(project, asked)
        promised = re.search(r'(?:at most|gives the least,) ([\d.]+) dB',
                             said['reason'])
        views = SHAPE.run(project, SHAPE.resolve({**asked, 'max_breakpoints': said['value']},
                                                 objects={'Limit': 'psd'}))
        rows = {row['label']: row['value'] for row in views[-1]['rows']}
        assert rows['Breakpoints'] == f'{said["value"]} of {said["value"]} allowed', seed
        assert f'{rows["Most over the limit"]:.2f}' == promised[1], seed
        # and the table lists that count as what is kept with it
        trade = next(each for each in views if each.get('title', '').startswith('Breakpoints ag'))
        row = next((each for each in trade['rows'] if each[0] == str(said['value'])), None)
        if row is not None:
            assert row[2] == f'{rows["Most over the limit"]:.2f}', seed


def test_an_envelope_uses_the_count_it_is_allowed():
    # the envelope of a derivation has the same rule and no Suggest of its own
    for seed in range(6):
        limit, _cut = _limit_of(rough(seed), 'Limit')
        free = fit_envelope(limit, 3.0, max_breakpoints=MOST_BREAKPOINTS)
        held = fit_envelope(limit, 3.0, max_breakpoints=free.breakpoints)
        assert held.met and held.breakpoints == free.breakpoints, seed
