"""What is typed into a list: the one id parser, and the number parser every form shares
(`core.lists`). Commas and spaces both separate, and a run reads as the Element Groups table
prints it (`1-16 33-48`), so a space never glues two values into one."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from .descriptors import Param
from .protocol import bad_request, core_refusals, of_param, refused

#: the most ids one typed list names where nothing says how many there are. No model here has a
#: list this long to pick by hand, and a run of digits typed too many would fill the memory
MOST_IDS = 2_000_000


def _runs(text: str, what: str) -> Iterator[tuple[str, int, int]]:
    """Each part typed, with the first and the last id it names. No run is built here, so that
    whoever asks can hold it to what there is first."""
    for part in str(text).replace(',', ' ').split():
        try:
            if '-' in part[1:]:
                head, _, tail = part[1:].partition('-')
                low, high = sorted((int(part[0] + head), int(tail)))
            else:
                low = high = int(part)
        except ValueError:
            raise refused(f'{part!r} is not {what} or a run such as 3-6') from None
        yield part, low, high


def parse_id_runs(text: str, what: str = 'an id', each: Callable[[int], Any] | None = None
                  ) -> list[int]:
    """'1-3, 7 9-10' as [1, 2, 3, 7, 9, 10], in the order named; a run either way round.

    `each` refuses an id there is none of, where the caller knows the first and the last there
    are. It is asked of a run's two ends before the run is built, and so is `MOST_IDS`, which a
    list is held to whoever asks."""
    found: list[int] = []
    for part, low, high in _runs(text, what):
        if each is not None:
            each(low)
            each(high)
        if len(found) + high - low + 1 > MOST_IDS:
            raise refused(f'{part!r} makes a list of more than {MOST_IDS} ids; type the run that '
                          'was meant')
        found.extend(range(low, high + 1))
    return found


def parse_picks(text: str, count: int, what: str) -> list[int]:
    """The 0-based items '1-3, 7' names, numbered from 1 as the shell shows them, each once, in
    the order typed."""
    picked: dict[int, None] = {}
    for _part, low, high in _runs(text, f'a {what} number'):
        for number in (low, high):
            if not 1 <= number <= count:
                raise refused(f'{what}s run from 1 to {count}; {number} is outside them')
        picked.update(dict.fromkeys(range(low, high + 1)))
    if not picked and text.strip():
        raise bad_request(f'{text.strip()!r} names no {what}: type numbers such as 1-3, 7')
    return [number - 1 for number in picked]


def picks_text(indices: Any) -> str:
    """0-based `indices` as `parse_picks` reads them: numbered from 1, sorted, each once, and
    run together where they follow on, '1-3, 7'."""
    runs: list[list[int]] = []
    for n in sorted({int(i) + 1 for i in indices}):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    return ', '.join(f'{r[0]}' if len(r) == 1 else f'{r[0]}-{r[-1]}' for r in runs)


#: every channel of the object, as `picked` says it
ALL_PICKED = 'all'


def each_picked(run: Any, key: str = 'record', source: str = 'source') -> Any:
    """An operation on one channel made to act on every channel picked in the tree.

    The shell's form no longer asks for a channel number: the action table sends what is
    picked in the tree as `picked`, numbers from 1 as '1-3, 7', or `ALL_PICKED` when the
    object is selected whole (Brandon, 2026-11-17). A call with no `picked` is the
    operation as it was, on the one channel `key` names, which is how a script and a
    table's cell call it.

    Parameters
    ----------
    run : callable
        The operation's own run, taking the project and its params.
    key : str
        The param that numbers the channel, from 1.
    source : str
        The param naming the object whose channels they are.

    Returns
    -------
    callable
        A run that calls `run` once a picked channel, in order, and answers the last
        call's views.
    """
    def picked_run(project: Any, params: dict[str, Any]) -> Any:
        text = str(params.get('picked') or '').strip()
        if not text:
            return run(project, params)
        obj = project[params[source]]
        count = int(getattr(obj, 'num_records', None) or getattr(obj, 'num_channels', 0))
        numbers = (range(count) if text == ALL_PICKED
                   else parse_picks(text, count, 'channel'))
        views = None
        for index in numbers:
            views = run(project, {**params, key: index + 1})
        if views is None:
            raise refused(f'{params[source]} has no channels')
        return views

    #: the param that numbers the one channel, which a form filled from the tree's picks
    #: does not ask for (`action_table`)
    picked_run.picked_key = key
    return picked_run


def parse_optional_picks(text: str, count: int, what: str) -> list[int] | None:
    """`parse_picks`, with None for a blank `text`, which each caller reads as its own default."""
    return parse_picks(text, count, what) if text.strip() else None


def parse_numbers(text: str, what: str = 'a list of numbers') -> list[float]:
    """The numbers typed, separated by commas, spaces or semicolons; each one finite
    (`core.lists.parse_numbers`, refused in its words)."""
    from hertzforge.core import lists

    with core_refusals():
        return lists.parse_numbers(text, what)


def both_ends(params: Mapping[str, Any], low: Param, high: Param) -> None:
    """Refuse a band with one end typed and the other left at 0, naming the one that is absent."""
    if (params[low.name] > 0.0) != (params[high.name] > 0.0):
        given, absent = (low, high) if params[low.name] > 0.0 else (high, low)
        said, left = (each.label.split(',')[0] for each in (given, absent))
        raise bad_request(f'"{said}" is {params[given.name]:g} {given.unit} and "{left}" is 0: '
                          'type both ends of the band, or leave both at 0', of_param(absent.name))


def in_order(low: float, high: float, low_called: str, high_called: str, unit: str = 'Hz'
             ) -> None:
    """Refuse a band typed with its ends the wrong way round, or with no width. An end of 0 is
    one left to the data."""
    if low > 0.0 and high > 0.0 and not low < high:
        raise bad_request(f'{low_called} is {low:g} {unit} and {high_called} is {high:g} {unit}: '
                          'the first is typed below the second')
