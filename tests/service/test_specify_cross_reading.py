"""What the project recommends for the cross terms of a reference made from levels alone, said the same
way by the guide, the help of both operations and Suggest; and that no fill is chosen for anyone."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from hertzforge.core import reference_matrix as rm
from hertzforge.core.data import Psd
from hertzforge.service import ops_specify_mimo as mimo
from hertzforge.service import ops_specify_tailor as tailor
from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_mimo import buzzed, project  # noqa: F401

FROM_LEVELS = next(each for each in mimo.OPERATIONS if each.id == 'project.reference_from_levels')
FILL = next(each for each in tailor.OPERATIONS if each.id == 'project.tailor_reference')
GUIDE = (Path(__file__).parents[2] / 'docs/specify.md').read_text(encoding='utf-8')


def cross_of(op):
    return next(each for each in op.params if each.name == 'cross')


@pytest.mark.parametrize('text', [FROM_LEVELS.summary, FILL.summary, ' '.join(GUIDE.split())],
                         ids=['reference_from_levels', 'fill_cross_terms', 'guide'])
def test_the_reading_is_said_as_a_reading(text):
    assert rm.CROSS_READING in text
    for words in ('buzz test', 'low-level run', 'minimum drive', 'zero by default',
                  'reading of simulated results', 'not a tested procedure', 'drive estimate'):
        assert words in rm.CROSS_READING, words


@pytest.mark.parametrize('op', [FROM_LEVELS, FILL], ids=lambda op: op.id)
def test_no_fill_is_chosen_for_anyone(op, project):  # noqa: F811
    assert cross_of(op).default is REQUIRED
    if op is FROM_LEVELS:
        buzzed(project)
        with pytest.raises(ProtocolError, match='Cross terms'):
            run(project, op.id, source='Levels')


def test_suggest_follows_the_reading(project):  # noqa: F811
    buzzed(project)
    both = mimo.suggest_cross_terms(project, {'source': 'Levels', 'low_level': 'Low Level',
                                              'frfs': 'Lab FRFs'})
    assert both['suggested'] == 'buzz_test' and 'one of the two' in both['reason']
    drives = mimo.suggest_cross_terms(project, {'source': 'Levels', 'frfs': 'Lab FRFs'})
    assert drives['suggested'] == 'minimum_drive'
    assert 'not a tested procedure' in drives['reason']
    nothing = mimo.suggest_cross_terms(project, {'source': 'Levels'})
    assert nothing['suggested'] is None and nothing['value'] == ''
    assert 'low-level run' in nothing['reason']


def test_a_reference_of_many_pairs_draws_the_map_its_operation_declares():
    names = [f'{k}Z+' for k in range(1, 7)]       # 15 pairs, past the 12 drawn as curves alone
    f = np.array([20.0, 200.0, 2000.0])
    levels = [np.full(3, 100.0 if a == b else 50.0) for a in names for b in names]
    spec = Psd(f, np.array(levels, dtype=complex), [a for a in names for _b in names],
               [b for _a in names for b in names], ordinate_dim='acceleration**2/frequency')
    kinds = [each['view'] for each in tailor._drawn('Six', spec, 'measured')]
    assert kinds.count('heatmap') == 1
    assert set(kinds) <= set(FILL.outputs)
