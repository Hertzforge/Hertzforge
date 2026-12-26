"""Check Feasibility reads its peaks over the time the test runs."""

from __future__ import annotations

from .specify_requests import done, words
from .test_specify_revisions_apart import derived, end


def test_the_time_left_blank_is_the_one_the_derivation_sets_and_the_events_where_none_is():
    project = derived(2.0)
    without = words(done(project, 'check_feasibility', specification=end(project)))
    assert 'how long E lasts, as no step sets a time on test' in without
    done(project, 'set_test_duration', specification=end(project), test_duration=90.0,
         reason='ours', derivation='R')
    said = words(done(project, 'check_feasibility', specification=end(project)))
    assert 'read over 90 s, the time on test its derivation sets' in said
    typed = words(done(project, 'check_feasibility', specification=end(project), duration=90.0))
    assert 'the peaks are read over' not in typed, 'what is typed is the time the test runs'
