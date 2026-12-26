"""Rereading where a derivation stands does not grow with how often its content is asked of: each
object is hashed once in a reading, however many stages and findings ask what it holds."""

from __future__ import annotations

import time

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core import environment
from hertzforge.core.data import TimeHistory
from hertzforge.core.environment import content_hash, nothing_changes
from hertzforge.io import seeds
from hertzforge.service import specify_status
from hertzforge.service.ops_environment import stages
from hertzforge.service.ops_specify_issue import list_findings

from .specify_states import RECORD, done, flat, life_of

STAGES = {'derivation': 'Record', 'environment': '', 'event': ''}
READINGS = {
    'stages': lambda project: stages(project, STAGES),
    'findings': lambda project: list_findings(project, {'derivation': 'Record'}),
    'status': lambda project: specify_status.status(project, 'Record', suggestions=False)}


def _records(channels, samples, many=3):
    rng, t = np.random.default_rng(7), np.arange(samples) / 4096.0
    return [TimeHistory(t, rng.standard_normal((channels, samples)),
                        response_dof=[f'{k + 1}Z+' for k in range(channels)],
                        ordinate_dim=['acceleration'] * channels,
                        ordinate_unit=['m/s**2'] * channels) for _ in range(many)]


def _issued(channels, samples):
    """Three records screened and reduced, a limit and a profile of each of three channels, and
    the last of them issued."""
    project, psds = life_of(*_records(channels, samples)), []
    project.add('Another', flat(9.0))
    for source in ('S1', 'S2', 'S3'):
        project.add(f'{source} Screened', _records(channels, samples, 1)[0])
        project.append_step('Record', 'screen', 'project.screen_data', {}, {},
                            [source], [f'{source} Screened'])
        psds.append(project.add(f'{source} PSDs', flat(*np.arange(1.0, 25.0))))
        project.append_step('Record', 'reduce', 'project.reduce_data', {}, {},
                            [f'{source} Screened'], [psds[-1]])
    for k in range(3):
        limit = project.add(f'Limit {k}', flat(2.0 + k))
        project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, psds, [limit])
        profile = done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)[0]
    accept_no_check(project)
    done(project, 'issue_derivation', specification=profile, by='A. Person', with_open=True,
         **RECORD)
    return project


@pytest.mark.parametrize('reading', READINGS)
def test_a_reading_hashes_each_object_once(reading, monkeypatch):
    project, asked = _issued(2, 2048), []
    monkeypatch.setattr(seeds, 'checksum', lambda obj, take=seeds.checksum: (
        asked.append(id(obj)), take(obj))[1])
    environment.HASHES._held.clear()            # as for a project just opened
    READINGS[reading](project)
    # what an issued record found is in it, so its findings ask for nothing
    assert bool(asked) == (reading != 'findings')
    assert len(asked) == len(set(asked)) <= len(project)


def test_an_object_edited_between_two_readings_is_read_again():
    project = _issued(2, 2048)
    before = content_hash(project['S1'])
    with nothing_changes():
        assert content_hash(project['S1']) == before
    project['S1'].ordinate = project['S1'].ordinate * 2.0
    assert content_hash(project['S1']) != before
    assert environment._READ.get() is None
    assert 'S1 was changed' in str(stages(project, STAGES))


def test_the_stages_of_an_issue_are_reread_in_little_more_than_its_content_is():
    project = _issued(12, 2 ** 19)

    def best(run, times=3):
        took = []
        for _ in range(times):
            start = time.process_time()
            run()
            took.append(time.process_time() - start)
        return min(took)

    once = best(lambda: [content_hash(obj) for obj in project.values()])
    assert best(lambda: stages(project, STAGES)) < 2.0 * once + 0.2
