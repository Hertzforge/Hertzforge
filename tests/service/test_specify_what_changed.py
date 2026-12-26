"""What a revision changed says how many shocks or sweeps there are now, and the controls taken out or
put in."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE, Specification
from hertzforge.core.derivation import open_findings
from hertzforge.report.revision_change import _count_words
from hertzforge.service import ops_specify_revisions as revisions
from hertzforge.service.ops_environment import _life_now

from . import specify_states as st
from .specify_requests import done, request, words


def settle(project, name):
    """Accept what stops the issue, until nothing does."""
    for _ in range(4):
        record = project[name]
        for each in open_findings(project, record, *_life_now(project, record)):
            if each.severity == 'blocks':
                record.accept(each.finding, 'A. Person')


def test_a_change_of_the_number_of_shocks_is_said():
    p, names = st.state('shock')
    done(p, 'set_number_of_shocks', specification=names['spec'], number_of_shocks=3, reason='x',
         derivation='Record')
    settle(p, 'Record')
    done(p, 'issue_derivation', derivation='Record', by='A. Person', with_open=True, name='Truck')
    first = next(iter(p[p['Record'].environment].issues()))['object']
    before = set(p)
    done(p, 'start_derivation', environment=p['Record'].environment, event=p['Record'].event,
         revises='Record')
    (record,) = set(p) - before
    done(p, 'set_number_of_shocks', specification=first, number_of_shocks=30, reason='x',
         derivation=record)
    settle(p, record)
    done(p, 'issue_derivation', derivation=record, by='A. Person', with_open=True)
    answer = request(p, 'compare_revisions', revision='Truck')
    assert answer.kind == 'ok', answer.said
    assert 'shocks' in words(answer).lower(), words(answer)
    assert '30 shocks each axis and direction, was 3; largest level' in words(answer)


def test_a_control_in_one_revision_alone_is_said():
    def spec(dofs, levels):
        made = Specification(np.array([20.0, 2000.0]), np.array([[y, y] for y in levels]),
                             response_dof=dofs, ordinate_dim='acceleration**2/frequency')
        made.source = HARDWARE
        return made
    told = str(revisions._by_band(spec(['1Z+', '2Z+'], [1.0, 4.0]),
                                  spec(['2Z+', '3Z+'], [4.0, 9.0]), ('A', 'B')))
    assert '1Z+' in told and '3Z+' in told, told


@pytest.mark.parametrize(('before', 'now', 'said'), [
    ({'sweep': (1, '')}, {'sweep': (4, '')}, ['4 sweeps, was 1']),
    ({'shock': (3, 'in one direction')}, {'shock': (3, 'in each of both directions')},
     ['3 shocks in each of both directions, was 3 shocks in one direction']),
    ({'shock': (3, '')}, {}, ['no number of shocks, was 3 shocks']),
    ({}, {'shock': (1, '')}, ['1 shock, no number was stated']),
    ({'shock': (3, '')}, {'shock': (3, '')}, [])])
def test_a_count_is_said_where_it_changed(before, now, said):
    assert _count_words(before, now) == said
