"""The origin of a source, stated after it was added."""

from __future__ import annotations

from hertzforge.core.environment import HARDWARE
from hertzforge.service.ops_environment import _open_now

from .specify_requests import done, flat, lived, request


def _open(project):
    found = _open_now(project, project['R'])
    return [each for each in found if each.kind == 'origin_not_stated'], {
        each.finding for each in found if each.kind != 'origin_not_stated'}


def test_an_origin_is_stated_of_a_source_that_is_in_already_and_no_step_is_done_again():
    spectra = [flat(1.0), flat(2.0)]
    for each in spectra:
        each.source = None
    project = lived(*spectra)
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='R')
    silent, others = _open(project)
    assert silent
    before = len(project['R'].steps)
    for name in ('S1', 'S2'):
        answer = request(project, 'set_source_origin', 'helper' if name == 'S2' else None,
                         environment='Life', event='E', name=name, origin='measured')
        assert answer.kind == 'ok', answer.said
    # what an agent states waits for a person, as any value it chose does
    assert _open(project) == ([], others | {'An agent chose label of S2'})
    assert len(project['R'].steps) == before
    held = [project['Life']._source('E', name) for name in ('S1', 'S2')]
    assert [each['label'] for each in held] == [HARDWARE, HARDWARE]
    assert [each['chosen']['label']['by'] for each in held] == ['person', 'agent']
