"""The number a service gives beside a stored model's verdict is the one the verdict
was decided on: in every golden frame it is the larger of the reading's worst band and
worst gauge, and on the verdict's side of the gates, unless what else decided is named.
"""

import json
from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parents[2] / 'schema/golden'
JUDGED = ('current', 'drifted', 'changed')


def _found(node, gates=None):
    """Every object with a `decided` member, and the gates that hold for it."""
    if isinstance(node, dict):
        own = node.get('gates')
        gates = own if own and 'changed_above' in own else gates
        if 'decided' in node:
            yield node, gates
        for v in node.values():
            yield from _found(v, gates)
    elif isinstance(node, list):
        for v in node:
            yield from _found(v, gates)


FRAMES = {p.stem: list(_found(json.loads(p.read_text(encoding='utf-8'))))
          for p in sorted(GOLDEN.glob('*.json'))}
FRAMES = {k: v for k, v in FRAMES.items() if v}


def wrong(said, gates):
    """What is wrong with the number beside the verdict of `said`; None when nothing is."""
    d, read = said['decided'], said.get('reading')
    verdict = said.get('would_read') if said['verdict'] == 'compared_only' else said['verdict']
    if d is None:
        return 'a verdict with no number' if read or verdict in JUDGED else None
    if read:
        worst = max((w for w in (read['worst_third_octave'], read.get('worst_gauge')) if w),
                    key=lambda w: w['value'])
        for m in ('value', 'center_hz', 'channel'):
            if d[m] != worst.get(m):
                return f'{m} is {d[m]}, and the worst reading has {worst.get(m)}'
    if verdict not in JUDGED or not gates:
        return None
    v = d['value']
    side = ('changed' if v > gates['changed_above']
            else 'current' if v < gates['current_below'] else 'drifted')
    given = {'value': side, 'resonance': 'changed', 'gauge_not_judged': 'drifted'}[d['by']]
    return None if verdict == given else f'{v} by {d["by"]} reads {given}, not {verdict}'


@pytest.mark.parametrize('name', FRAMES)
def test_the_number_is_on_the_verdicts_side_of_its_gate(name):
    for said, gates in FRAMES[name]:
        assert wrong(said, gates) is None, f'{name}: {said["verdict"]}: {wrong(said, gates)}'


def test_every_module_has_a_frame_with_a_judged_number():
    for module in ('random', 'mixed', 'twr', 'mimo_random'):
        frames = FRAMES[f'event_{module}_model']
        assert any(gates and s['verdict'] in JUDGED for s, gates in frames), module


def test_a_number_that_did_not_decide_is_found():
    gates = {'current_below': 0.05, 'changed_above': 0.1}
    read = {'worst_third_octave': {'center_hz': 400, 'value': 0.0592},
            'worst_gauge': {'channel': 2, 'center_hz': 500, 'value': 0.104}}
    said = {'verdict': 'changed', 'reading': read,
            'decided': {'by': 'value', 'value': 0.104, 'center_hz': 500, 'channel': 2}}
    assert wrong(said, gates) is None
    band = {'by': 'value', 'value': 0.0592, 'center_hz': 400, 'channel': None}
    assert 'worst reading' in wrong({**said, 'decided': band}, gates)
    assert 'reads drifted, not changed' in wrong({**said, 'reading': None, 'decided': band}, gates)
