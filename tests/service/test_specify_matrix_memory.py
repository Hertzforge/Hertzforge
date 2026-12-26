"""A matrix step too large for the memory is refused in words before it reads its sources, and
64 controls by 3,200 lines, from two records, is not."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import memory
from hertzforge.core.data import Frf
from hertzforge.service import ops_specify_mimo as mimo
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_mimo import MAP, MAPPED, SAME, bar, field, psd_of, started  # noqa: F401

SAID = (r'would take about [\d.]+ GB of memory, over the .* one step may take here\. Take fewer '
        r'channels, fewer lines \(a narrower band or a coarser line spacing\) or fewer matrices')


@pytest.fixture
def pair():
    lines = np.arange(20.0, 420.0, 4.0)
    p = Project('Pair')
    names = [f'{k}Z+' for k in range(1, 5)]
    for level, each in enumerate(('A', 'B'), 1):        # two alike would be counted once
        p.add(each, psd_of(lines, np.tile(level * np.eye(4, dtype=complex), (lines.size, 1, 1)),
                           names))
    return started(p, ('A', 'B'))


def never(*_args, **_given):
    raise AssertionError('it read a source')


@pytest.mark.parametrize(('op', 'given', 'begins'), [
    ('project.derive_reference_matrix', {'more': 'B', **SAME}, 'Deriving from 2 matrices of 4'),
    ('project.derive_limit_rebuild', {'more': 'B', 'statistic': 'envelope'},
     'Deriving from 2 matrices of 4 channels by 100 lines'),
    ('project.reference_from_levels', {'cross': 'none'}, 'Making a reference of 1 matrix of 4')])
def test_a_matrix_too_large_is_refused_before_it_is_read(pair, monkeypatch, op, given, begins):
    monkeypatch.setattr(memory, 'MOST_BYTES', 10_000)
    monkeypatch.setattr(mimo, '_square', never)
    before = set(pair)
    with pytest.raises(ProtocolError, match=begins + '.*' + SAID):
        run(pair, op, derivation='Record', source='A', **given)
    assert set(pair) == before


def test_a_mapping_too_large_is_refused_by_the_larger_of_gauges_and_controls(field, monkeypatch):  # noqa: F811
    monkeypatch.setattr(memory, 'MOST_BYTES', 10_000)
    monkeypatch.setattr(mimo, '_square', never)
    with pytest.raises(ProtocolError, match='Mapping 1 matrix of 24 channels.*' + SAID):
        run(field, MAP, derivation='Record', **MAPPED)


def test_a_preview_too_large_is_refused_before_it_is_read(field, monkeypatch):  # noqa: F811
    gauges = field['Field'].response_dof[::24]
    field.add('Lab', Frf(field['Field'].abscissa, np.ones((24, len(field['Field'].abscissa))),
                         response_dof=gauges, reference_dof=['1Z+'] * 24,
                         ordinate_dim='acceleration/force'))
    monkeypatch.setattr(memory, 'MOST_BYTES', 10_000)
    monkeypatch.setattr(mimo, '_square', never)
    with pytest.raises(ProtocolError, match='Predicting from 1 matrix of 24 channels.*' + SAID):
        run(field, 'project.preview_lab_test', target='Field', frfs='Lab')


def test_64_controls_by_3200_lines_are_within_the_limit(monkeypatch):
    class Large:
        def __init__(self):
            self.response_dof = [f'{k}Z+' for k in range(64)]
            self.abscissa = np.arange(3200)

    monkeypatch.setattr('hertzforge.core.data.DataArray', Large)
    project = {'A': Large(), 'B': Large(), 'C': Large(), 'D': Large(), 'E': Large()}
    monkeypatch.setattr(memory, 'physical_memory', lambda: 64 * 2 ** 30)
    mimo._room(project, ['A', 'B'], 'Deriving from', (6.0, 6.7))
    # two of twice the lines were measured to need over 9 GB
    for name in 'AB':
        project[name].abscissa = np.arange(6400)
    with pytest.raises(ValueError, match='Deriving from 2 matrices of 64 channels by 6400 lines'):
        mimo._room(project, ['A', 'B'], 'Deriving from', (6.0, 6.7))
    for name in 'AB':
        project[name].abscissa = np.arange(3200)
    with pytest.raises(ValueError, match='Deriving from 6 matrices of 64 channels by 3200 lines'):
        mimo._room({**project, 'F': Large()}, 'ABCDEF', 'Deriving from', (6.0, 6.7))
