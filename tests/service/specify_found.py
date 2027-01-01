"""A pytest plugin (`-p tests.service.specify_found`) that writes down every finding an operation
of the service recorded while the tests ran, one line of JSON each, to the file named in
`SPECIFY_FOUND`: the finding as it is held and the test that ran. It reads what the operations
themselves hand to the record, so a finding a test wrote by hand is not among them."""

from __future__ import annotations

import json
import os
import sys

from hertzforge.core import derivation, screen_record
from hertzforge.core.specify_findings import SpecifyFinding

#: kinds no step's quality carries: read from the project as it stands, or found by a check or a
#: seed that records no step
READ_AGAIN = frozenset((
    'cannot_be_screened', 'not_listed', 'peak_force', 'target_missed', 'notched',
    'not_synthesized', 'phase_open', 'limit_not_held', 'coherence_open', 'alarm_at_abort',
    'waveform_outside_band', 'routes_disagree'))


def _in_an_operation() -> bool:
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_filename.replace('\\', '/')           # as Windows has it
        if '/hertzforge/service/' in name or '/hertzforge/io/seeds' in name:
            return True
        frame = frame.f_back
    return False


def _write(held) -> None:
    with open(os.environ['SPECIFY_FOUND'], 'a', encoding='utf-8') as out:
        out.write(json.dumps([held, os.environ.get('PYTEST_CURRENT_TEST', '').split(' (')[0]],
                             default=str) + '\n')


def _entries(entries, *rest, _one=derivation._quality_entries, **more):
    out = _one(entries, *rest, **more)
    if _in_an_operation():
        for entry in out:
            for held in entry.get('findings') or ():
                _write(held)
    return out


def _screened(history, screen, *rest, _one=screen_record.with_screen, **more):
    if _in_an_operation():
        for held in screen.get('findings', ()):
            _write(screen_record.finding_of(held).as_dict())
    return _one(history, screen, *rest, **more)


def _of(cls, kind, _one=SpecifyFinding.of.__func__, **given):
    out = _one(cls, kind, **given)
    if kind in READ_AGAIN and _in_an_operation():
        _write(out.as_dict())
    return out


derivation._quality_entries = _entries
screen_record.with_screen = _screened
SpecifyFinding.of = classmethod(_of)
