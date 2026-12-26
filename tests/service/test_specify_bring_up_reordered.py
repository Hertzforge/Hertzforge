"""Bring Up to Date where a step added later did an early one again."""

from __future__ import annotations

from hertzforge import Project
from hertzforge.core.derivation import open_findings
from hertzforge.service import ops_specify_redo

from .specify_requests import done, made
from .test_specify_redo import stale
from .test_specify_tailor import WATCHED, article, flight


def tailored():
    """Two spectra taken to a margin and a time on test, and tailored to a model with a notch."""
    p = Project('Tailoring')
    p.add('Flight 1', flight(0.010))
    p.add('Flight 2', flight(0.012))
    done(p, 'new_environment', name='Life')
    done(p, 'add_environment_event', environment='Life', event='Cruise', kind='random',
         duration_s=60.0, occurrences=10)
    for source in ('Flight 1', 'Flight 2'):
        done(p, 'add_environment_source', environment='Life', event='Cruise', source=source,
             source_class='field')
    done(p, 'start_derivation', environment='Life', event='Cruise', name='R')
    done(p, 'combine_sources', source='Flight 1', more='Flight 2', records='1',
         more_records='1', keep=True, derivation='R')
    done(p, 'shape_profile', max_breakpoints=12, limit=made(p), keep=True, derivation='R')
    done(p, 'add_margin', specification=made(p), margin_db=3.0, reason='ours', derivation='R')
    done(p, 'set_test_duration', specification=made(p), test_duration=90.0, reason='ours',
         derivation='R')
    spec = made(p)
    p.add('Bracket', article())
    done(p, 'attach_article_model', derivation='R', article_model='Bracket', specification=spec)
    done(p, 'tailor_notches', derivation='R', article_model='Bracket', specification=spec,
         limits=f'{WATCHED}: 1.0')
    return p


def test_an_agents_own_try_at_an_early_step_is_followed_by_every_step_after_it():
    p = tailored()
    record = p['R']
    before = [step['operation'] for step in record.steps]
    done(p, 'combine_sources', agent='preparer', source='Flight 1', more='Flight 2',
         records='1', more_records='1', keep=True, sigma_db=5.0, derivation='R')
    added = record.steps
    assert len(added) == len(before) + 1, 'a person\'s step stands beside an agent\'s'
    promised = ops_specify_redo.to_run(p, record, open_findings(
        p, record, p['Life'], p['Life'].event('Cruise')))
    for _again in range(2):                                  # and the same once it is undone
        reading, ran, *_ = done(p, 'bring_up_to_date', derivation='R').views
        assert len(ran['rows']) == len(promised) == len(before) - 1
        assert [row['label'] for row in reading['rows']] == ['Steps run again']
        assert [step['operation'] for step in record.steps] == [before[0], *before]
        assert not stale(p)
        done(p, 'undo_last_step', derivation='R')
        assert [step['operation'] for step in record.steps] == [
            step['operation'] for step in added]
