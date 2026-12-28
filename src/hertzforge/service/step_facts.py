"""What a step of a derivation did that a person reading its result has to know, from what the
step recorded, as fields and in words: where a level was held past the data, which channels one
limit pools, where a source has no level outside the band of its limit, and the order a margin
and a floor were applied in. The Specify workspace shows each beside the step, and
`project.derivation_status` gives them as data."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hertzforge.core.mission import ORDER_WORDS, orders_of
from hertzforge.core.ranges import digits, low_to_high
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import count_of

#: the facts there are, by the name each is recorded or read under
ENDS_HELD, CHANNELS_POOLED, ORDER = 'ends_held', 'channels_pooled', 'order'
#: that a derived limit over banded spectra runs to the ends of the band stated
TO_ENDS = 'to_ends'
HOLES_OUTSIDE = 'holes_outside_band'
#: each as a table names it
CALLED = {ENDS_HELD: 'Ends held', CHANNELS_POOLED: 'Channels pooled',
          ORDER: 'Order of margin and floor', HOLES_OUTSIDE: 'Missing outside the limit'}


def _held_said(held: Sequence[Mapping[str, Any]]) -> str:
    return 'Held flat, with no data behind it: ' + ' and '.join(
        f'{digits(each["level_from_hz"])} Hz to {digits(each["to_hz"])} Hz '
        f'({each["octaves"]:.2g} octaves past the {each["end"]} line)' for each in held)


def _pooled_said(channels: Mapping[str, int]) -> str:
    return (f'Records of {count_of(len(channels), "channel")} pooled into one limit: '
            + first_few([f'{name or "no DOF"} {count}' for name, count in channels.items()]))


def holes_said(sources: Sequence[Mapping[str, Any]]) -> str:
    """The bands a source has no level over that the limit does not reach."""
    return 'No level, outside the band of the limit, over ' + '; '.join(
        ', '.join(str(low_to_high(digits(a), digits(b))) for a, b in each['missing_hz']) + ' Hz'
        + (f' ({each["channel"]})' if each['channel'] and len(sources) > 1 else '')
        for each in sources)


_SAID = {ENDS_HELD: _held_said, CHANNELS_POOLED: _pooled_said, HOLES_OUTSIDE: holes_said}


def order_said(order: str, step: Mapping[str, Any]) -> str:
    """The order of a margin and a floor in words, with where a preset has it."""
    source = next((each['reference'] for each in step.get('presets', ())
                   if each['reference'] and 'order' in each.get('sets', {})), '')
    return ORDER_WORDS[order][0].upper() + ORDER_WORDS[order][1:] + (
        f' ({source})' if source else '')


def facts_of(steps: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A mapping for each fact, in the order of the steps: `step` (from 1), `record` (the object
    read that it is of), `fact` (one of the names above), `value` as recorded and `said`."""
    out = [{'step': k + 1, 'record': entry['record'], 'fact': fact, 'value': entry[fact],
            'said': words(entry[fact])}
           for k, step in enumerate(steps) for entry in step.get('quality', ())
           for fact, words in _SAID.items() if entry.get(fact)]
    out += [{'step': k + 1, 'record': steps[k]['reads'][0]['name'], 'fact': ORDER,
             'value': order, 'said': order_said(order, steps[k])}
            for k, order in orders_of(steps)]
    return sorted(out, key=lambda each: each['step'])
