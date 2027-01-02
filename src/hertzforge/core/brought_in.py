"""What a file brought into a project with a person's acts in it.

A test series, a tailoring policy, a service life, a derivation, the checks of an article model and
a report hold what a person did: a signature, an acceptance, an approval, an issued revision. In a file
these are names and hashes. That a signature covers the content beside it can be checked, and is
wherever it is used; who gave it cannot be, by any code here, since nothing in the file is a proof
of it.

So an object that came by import keeps who brought it, and when (`mark`), beside its content and
not in it: its hash is the hash it was signed or issued with. Where an agent brought it, what it
says a person did holds nothing (`waits`) until a person confirms it at the station (`confirm`),
which is recorded with who, when and the hash of what was confirmed. Where a person brought it, it
holds on that person's word, and is said to (`says`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .canonical import now, plain, text
from .person_name import named
from .wording import Needs, when_said

#: what is said of a person's act that an agent's import brought
WAITS = 'brought in by import, not confirmed at this station'

#: what is checked of a person's act in a file, and what cannot be
ON_ITS_WORD = ('that a signature covers this content is checked; who gave it is a name in the '
               'file, which cannot be checked')


def acts(obj: Any) -> int:
    """How many acts of a person an object says it holds; 0 for one of another kind. What is done
    at the station is added after them."""
    from .article_model import ArticleModel
    from .component import Component
    from .component_map import ComponentMap
    from .derivation import DerivationRecord
    from .environment import Environment
    from .report import Report
    from .tailoring_policy import TailoringPolicy
    from .test_series import TestSeries

    if isinstance(obj, TestSeries):
        return len(obj.signatures)
    if isinstance(obj, TailoringPolicy):
        return 1
    if isinstance(obj, ArticleModel):
        return len(obj.ledger['entries'])
    if isinstance(obj, DerivationRecord):
        return len(obj.as_dict()['acceptances']) + obj.frozen + sum(
            map(_a_persons, (each for step in obj.steps for each in step['chosen'].values()))) + sum(
            _a_persons(each['by']) for each in obj.sheet_lines)
    if isinstance(obj, Environment):
        return sum(len(each['revisions']) for each in obj.specifications) + sum(
            map(_a_persons, (chosen for event in obj.events for held in (event, *event['sources'])
                             for chosen in held.get('chosen', {}).values())))
    if isinstance(obj, Component):
        return sum(_a_persons(each['chosen']) for each in obj.stood)
    if isinstance(obj, ComponentMap):
        # a stated band is a person's judgement; what else was chosen is worked out from the data
        return sum(_a_persons(each['chosen']) for each in obj.bands if each['route'] == 'stated')
    if isinstance(obj, Report):
        # what a person accepted, discarded, entered or named (`core.acts`), and each issue
        return len(obj.identity.get('record', ())) + _done_by_a_person([obj.blocks, obj.identity])
    return 0


def _done_by_a_person(held: Any) -> int:
    """How many acts on record (`core.acts`) in what a report holds are a person's."""
    if isinstance(held, Mapping):
        return ({'act', 'by', 'at', 'of'} <= set(held) and held['by'] == 'person') + sum(
            map(_done_by_a_person, held.values()))
    return sum(map(_done_by_a_person, held)) if isinstance(held, (list, tuple)) else 0


def _a_persons(chosen: Mapping[str, Any]) -> bool:
    return chosen['by'] == 'person' or bool(chosen.get('approved_by'))


def mark(obj: Any, by: Mapping[str, Any], file: str) -> None:
    """Record that `by` (`core.canonical.choice`) brought an object in from `file`. What an agent
    brings waits, whatever the file says was confirmed; what waited in the file waits still."""
    if not acts(obj) or by['by'] != 'agent' and waits(obj):
        return
    from .derivation import DerivationRecord
    from .test_series import TestSeries

    first = (len(obj.signatures) if isinstance(obj, TestSeries) else
             len(obj.as_dict()['acceptances']) if isinstance(obj, DerivationRecord) else None)
    obj.brought = {'by': plain(by), 'at': now(), 'file': text(file), 'first': first,
                   'confirmed': None}


def waits(obj: Any) -> bool:
    """Whether what an object says a person did waits for a person to confirm it."""
    held = getattr(obj, 'brought', None)
    return held is not None and held['by']['by'] == 'agent' and held['confirmed'] is None


def standing(obj: Any, given: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Those of the signatures or the acceptances of an object that hold: without the ones it was
    brought in with, while they wait."""
    return given[obj.brought['first']:] if waits(obj) else given


def with_it(objects: Mapping[str, Any], name: str) -> list[str]:
    """The objects that wait as `name` does and came from the same file by the same agent, itself
    first: what one look at that file settles."""
    held = objects[name].brought
    return [name, *(each for each, obj in objects.items() if each != name and waits(obj) and (
        obj.brought['file'], obj.brought['by'].get('name')) == (held['file'], held['by'].get('name')))]


def confirm(obj: Any, by: str) -> None:
    """Record that the person `by` confirms what an object was brought in with, as it is now."""
    from .environment import content_hash

    by = named(by, 'a confirmation names the person who gives it')
    if not waits(obj):
        raise Needs('nothing in it waits to be confirmed', 'object')
    obj.brought['confirmed'] = {'by': by, 'at': now(), 'sha256': content_hash(obj)}


def says(obj: Any) -> str:
    """How an object with a person's acts in it came into the project, in words; '' for one made
    in it."""
    held = getattr(obj, 'brought', None)
    if held is None:
        return ''
    who = f'agent {held["by"].get("name", "")}'.strip() if held['by']['by'] == 'agent' else 'a person'
    said = f'Brought in from {held["file"]} by {who}, {when_said(held["at"])}'
    if waits(obj):
        return f'{said}; not confirmed at this station, so nothing a person did in it holds'
    done = held['confirmed']
    return f'{said}; confirmed by {done["by"]}, {when_said(done["at"])}' if done else f'{said}; {ON_ITS_WORD}'


def refuse_waiting(name: str, obj: Any) -> None:
    """Raise ValueError for an object whose acts wait to be confirmed."""
    if waits(obj):
        raise ValueError(f'{name} was {WAITS}: look at what it says a person did, and confirm it '
                         'with Confirm Import, which is a person\'s act')
