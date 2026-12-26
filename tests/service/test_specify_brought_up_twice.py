"""Bring Up to Date, undone and pressed again, gives what the first press gave."""

from __future__ import annotations

import numpy as np
import pytest

from .specify_requests import done, flat
from .test_specify_issue_form import begun
from .test_specify_revisions_apart import TAILS, derived, end, issue


@pytest.mark.parametrize('changed', ['a source', 'a margin'])
@pytest.mark.parametrize('issued', [False, True], ids=['open', 'the next revision'])
@pytest.mark.parametrize('tail', TAILS)
def test_undone_and_brought_up_to_date_again_it_ends_the_same(tail, issued, changed):
    project, record = derived(2.0, TAILS[tail]), 'R'
    if issued:
        issue(project, name='Truck')
        record = begun(project)
    if changed == 'a source':
        project['S2'] = flat(8.0)
    else:
        step = project[record].steps[2]
        done(project, 'add_margin', specification=step['params']['specification'], margin_db=6.0,
             reason='ours', derivation=record)
    done(project, 'bring_up_to_date', derivation=record)
    first, names = project[end(project, record)].ordinate.copy(), set(project)
    steps = [[(e['name'], e['sha256']) for e in s['produced']] for s in project[record].steps]
    done(project, 'undo_last_step', derivation=record)
    done(project, 'bring_up_to_date', derivation=record)
    np.testing.assert_allclose(project[end(project, record)].ordinate, first)
    assert set(project) == names
    assert steps == [
        [(e['name'], e['sha256']) for e in s['produced']] for s in project[record].steps]
