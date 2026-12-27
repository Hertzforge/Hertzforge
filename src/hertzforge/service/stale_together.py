"""Several steps that wait to be run again are one finding with one action. A changed source makes
every step after it stale, and a row for each would say one fact many times."""

from __future__ import annotations

import re
from collections.abc import Sequence

from hertzforge.core.canonical import digest
from hertzforge.core.derivation import STAGES, OpenFinding, finding_id
from hertzforge.core.specify_findings import FindingName, key_of

#: the findings that say a step rests on what is not so any more, which running it again settles
STALE = frozenset({'input_changed', 'link_changed', 'life_changed', 'source_added', 'screened_since',
                   'step_stale', 'product_changed', 'product_missing'})
#: with them, the source that changed: it is taken as it is when they are brought up to date
_WITH = STALE | {'source_changed'}
BRING = 'Bring everything up to date'
_MAKER = re.compile(r'Do step (\d+) again')
KIND = 'steps_stale'


def _listed(numbers: Sequence[int]) -> str:
    said = [str(k + 1) for k in numbers]
    return ', '.join(said[:-1]) + (' and ' if len(said) > 1 else '') + said[-1]


def together(found: Sequence[OpenFinding], runs: Sequence[int] = ()
             ) -> tuple[list[OpenFinding], list[OpenFinding]]:
    """The open findings with the stale ones as one, where they are of more than one step or say
    more than one thing; with `runs`, those that bringing up to date runs again, it is of those that
    rest on a stale one too, as that is. And those it stands for, none where they stay as they are. Its name ends
    in a digest of what they are, so one accepted is of what was stale then."""
    held = [each for each in found if each.kind in _WITH]
    numbers = sorted({k for each in held for k in (
        each.steps or (() if each.step is None else (each.step,)))} | set(runs if held else ()))
    # one of an event that says something else now says by itself all there is to say of its steps;
    # what is not listed any more is to be left out of them, which is one thing to do
    # one of a source added since names it, and the steps that are to read it
    if not numbers or len(held) < 2 and (len(numbers) < 2 or held[0].kind == 'source_added'
                                         or held[0].kind == 'life_changed'
                                         and 'not listed now' not in held[0].words):
        return list(found), []
    named = [each.words for each in held if each.kind == 'source_changed']
    many = len(numbers) > 1
    theirs = digest(sorted(finding_id(each.finding) for each in held))[:8]
    one = OpenFinding(
        min((each.stage for each in held), key=STAGES.index),
        FindingName(f'Step{"s" * many} {_listed(numbers)} rest{"s" * (not many)} on what has '
                    f'changed since ({theirs})', key_of(KIND, theirs)),
        _way_out(found, held, numbers), all(each.accepts for each in held), step=numbers[0], steps=tuple(numbers),
        kind=KIND, effect='; '.join(named or [each.words for each in sorted(
            held, key=lambda each: each.kind != 'source_added')[:3]]) + '.',
        of=tuple(sorted({digits for each in held for digits in each.of})))
    first = next(k for k, each in enumerate(found) if each.kind in _WITH)
    return [*(each for each in found[:first] if each.kind not in _WITH), one,
            *(each for each in found[first:] if each.kind not in _WITH)], held


def _way_out(found: Sequence[OpenFinding], held: Sequence[OpenFinding], numbers: Sequence[int]
             ) -> str:
    """What settles them: bringing them up to date, after what that cannot do by itself."""
    if any(each.kind == 'source_missing' for each in found):
        return 'Import each missing source again under its name, then bring everything up to date'
    makers = {int(said[1]) - 1 for each in held if each.kind == 'product_missing'
              and (said := _MAKER.match(each.action))}
    if makers <= set(numbers):              # each is run again with them
        return BRING
    many = len(makers) > 1
    # "Do ... again" of a finding of several steps is read as being of the steps it lists
    return f'Run step{"s" * many} {_listed(sorted(makers))} again, which made what is missing, ' \
           'then bring the rest up to date'


def members(found: Sequence[OpenFinding], finding: str, runs: Sequence[int] = ()) -> list[str]:
    """The findings one name stands for: those it is of, or the one of that name."""
    shown, held = together(found, runs)
    if held and any(each.kind == KIND and each.finding == finding for each in shown):
        return [each.finding for each in held]
    return [finding]
