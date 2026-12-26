"""What each object of a project was made from, of what its derivations made.

A derivation says when what it made is stale (`core.derivation.stale_in`). A copy of such an
object, one edited where it stands and what an operation makes of one are in no derivation, and
are as stale as what they were made from. So a project keeps for each of these the products it was
made from (`Project.made_from`): a list of links, each a mapping of the product's `name`, the
`sha256` of what it held and the `derivation` that made it. A link is followed by what the product
held, so that a rename loses none, and one that holds what a derivation gives now is not stale. One
whose derivation was taken out of the project says so in `removed`: nothing can tell any more
whether it is what the steps would give."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from .derivation import DerivationRecord, _issued_by, refuse_stale, stale_product
from .environment import Environment, content_hash
from .report import resolve_binding
from .test_series import TestSeries

Link = dict[str, Any]
#: what a file written of a stale object all the same says of itself, on each page and in its data
NOT_CURRENT = 'NOT CURRENT: made from steps that have since changed'
#: said of what a derivation made that was taken out of the project
REMOVED = 'a derivation that is no longer in the project'


def records_of(objects: Mapping[str, Any]) -> Iterator[tuple[str, DerivationRecord]]:
    """(name, record) of each derivation in a project."""
    for name, obj in objects.items():
        if isinstance(obj, DerivationRecord):
            yield name, obj


def links_of(objects: Mapping[str, Any], name: str) -> list[Link]:
    """The links the project keeps of an object."""
    return list(getattr(objects, 'made_from', {}).get(name, ()))


def _made_by(objects: Mapping[str, Any], name: str) -> str | None:
    """The last derivation with a step that made the object of this name."""
    out = None
    for called, record in records_of(objects):
        was = {now: then for then, now in record.aliases.items()}.get(name, name)
        if any(entry['name'] == was for step in record._steps for entry in step['produced']):
            out = called
    return out


def origins(objects: Mapping[str, Any], name: str, _seen: tuple[str, ...] = ()) -> list[Link]:
    """The products an object was made from, itself for one that a derivation made: by what the
    project keeps of it, by what it was computed from, or because it holds what one of them does."""
    if name not in objects or not (getattr(objects, 'made_from', {}) or any(records_of(objects))):
        return []
    by = _made_by(objects, name)
    if by is not None:
        return [{'name': name, 'sha256': content_hash(objects[name]), 'derivation': by}]
    out = links_of(objects, name)
    source = (getattr(objects, 'provenance', {}).get(name) or {}).get('source')
    if source in objects and source not in (*_seen, name):
        out += origins(objects, source, (*_seen, name))
    return _each_once(out) or _alike(objects, name)


def _alike(objects: Mapping[str, Any], name: str) -> list[Link]:
    """The product an object holds the same as."""
    if isinstance(objects[name], (DerivationRecord, Environment)):
        return []
    made = {entry['sha256']: (entry['name'], called) for called, record in records_of(objects)
            for step in record._steps for entry in step['produced']}
    # an object is read whole to be hashed, so only where there is something to find
    held = content_hash(objects[name]) if made else ''
    if held not in made:
        return []
    of, called = made[held]
    return [{'name': of, 'sha256': held, 'derivation': called}]


def _each_once(links: Iterable[Link]) -> list[Link]:
    return list({each['sha256']: copy.deepcopy(dict(each)) for each in links}.values())


def keep(objects: Any, name: str, links: Iterable[Link], beside: bool = False) -> None:
    """Keep these links of an object, `beside` those it has; nothing for one a derivation made,
    whose record says what it rests on."""
    held: MutableMapping[str, list[Link]] = objects.made_from
    links = _each_once([*(held.get(name, ()) if beside else ()), *links])
    if links and _made_by(objects, name) is None:
        held[name] = links
    elif not beside:
        held.pop(name, None)


#: the names changed where they stand inside `changes_told`; None where nobody asked
_CHANGED: ContextVar[set[str] | None] = ContextVar('changed_in_place', default=None)


@contextmanager
def changes_told() -> Iterator[set[str]]:
    """The names of the objects changed where they stand inside, as they are."""
    told: set[str] = set()
    held = _CHANGED.set(told)
    try:
        yield told
    finally:
        _CHANGED.reset(held)


def about_to_change(objects: Any, names: Iterable[str]) -> None:
    """Keep what each object was made from before it is changed where it stands, when nothing but
    what it holds says it."""
    told = _CHANGED.get()
    for name in names:
        if told is not None:
            told.add(name)
        if name in objects and name not in objects.made_from and _made_by(objects, name) is None:
            keep(objects, name, origins(objects, name))


def refuse_stale_use(objects: Mapping[str, Any], names: Iterable[str]) -> None:
    """Raise ValueError, in the words of the findings, where one of these objects rests on what
    its derivation has made again (`core.derivation.refuse_stale`), or is a test series that tests
    one: what every way out of a project asks, of the service, the library and the command line."""
    for name in names:
        refuse_stale(objects, name)
        if isinstance(objects[name], TestSeries):
            for test in objects[name].tests:
                if test['specification']['object'] in objects:
                    refuse_stale(objects, test['specification']['object'])


def refuse_stale_report(objects: Any, name: str) -> None:
    """`refuse_stale_use` for a report that draws one: it was generated before the step was done
    again. One that was issued stays what was issued."""
    from ..report.identity import value

    report = objects[name]
    if value(report, 'status') == 'draft':
        groups = getattr(objects, 'object_groups', [])
        drawn = {resolve_binding(each, objects, groups)
                 for block in report.blocks for key, each in block.items()
                 if isinstance(each, str) and key not in ('kind', 'text', 'title', 'caption')}
        refuse_stale_use(objects, [each for each in objects if each in drawn])


def marked(obj: Any, words: str) -> Any:
    """A copy of an object whose every record's comment starts with `words`: what a file of it
    says of how it stands. The object itself where it has no comments."""
    if not words or not hasattr(obj, 'comment'):
        return obj
    out = copy.copy(obj)
    said = out.comment                                  # one for each record, or one of the whole
    each = ['; '.join(filter(None, (words, one)))
            for one in ([said] if isinstance(said, str) else said)]
    out.comment = each[0] if isinstance(said, str) else each
    return out


def is_refused(refuse: Callable[..., None], *asked: Any, allow_stale: bool = False) -> bool:
    """Whether one of these refuses, raising what it said unless `allow_stale`: what is then
    written says `NOT_CURRENT`."""
    try:
        refuse(*asked)
    except ValueError as error:
        if not allow_stale:
            raise ValueError(f'{error}; to write it all the same, marked as not current, give '
                             'allow_stale=True') from None
        return True
    return False


def about_to_lose(objects: Any, names: Iterable[str]) -> None:
    """Mark what the derivations among `names` made, and what was made of it, before they leave
    the project; not what they issued, whose issue says what it is."""
    going = {name for name in names if isinstance(objects.get(name), DerivationRecord)}
    if not going:
        return
    issued = {sha256 for _name, record in records_of(objects) for sha256 in _issued(record)}
    gone = {entry['sha256'] for name in going for step in objects[name]._steps
            for entry in step['produced']} - issued
    stays = {entry['sha256'] for name, record in records_of(objects) if name not in going
             for step in record._steps for entry in step['produced']}
    for name in [each for each in objects if each not in names]:
        links = origins(objects, name)
        if not any(each['derivation'] in going or each['sha256'] in gone for each in links):
            continue
        kept = [{**each, 'removed': True}
                if each['derivation'] in going and each['sha256'] not in stays else each
                for each in links if each['sha256'] not in issued]
        if kept and not (_made_by(objects, name) not in (None, *going)):
            objects.made_from[name] = _each_once(kept)


def renamed(objects: Any, old: str, new: str) -> None:
    """Follow a rename through the links."""
    held = objects.made_from
    held.pop(new, None)
    if old in held:
        held[new] = held.pop(old)
    for links in held.values():
        for link in links:
            for key in ('name', 'derivation'):
                if link[key] == old:
                    link[key] = new


def brought(objects: Any, links: Mapping[str, Sequence[Link]], mapping: Mapping[str, str]) -> None:
    """Take in the links of an imported project, under the names its objects took."""
    for name, held in links.items():
        if name in mapping and mapping[name] in objects:
            objects.made_from[mapping[name]] = [
                {**each, **{key: mapping.get(each[key], each[key])
                            for key in ('name', 'derivation')}} for each in held]


def _issued(record: DerivationRecord) -> set[str]:
    issued = _issued_by(record)
    return {entry['sha256'] for step in record._steps for entry in step['produced']
            if entry['name'] in issued}


def stale_links(objects: Mapping[str, Any], links: Sequence[Link]) -> list[str]:
    """What the derivations say now, in words, of the products these links name; empty while each
    is one that a step gives or that was issued. A link to a derivation this project never had
    says nothing: the file it came in did not mark it."""
    out: list[str] = []
    records = list(records_of(objects))
    for link in links:
        of, held = link['name'], link['sha256']
        if any(held in _issued(record) for _called, record in records):
            continue
        made = next(((record, entry['name']) for _called, record in reversed(records)
                     for step in reversed(record._steps) for entry in step['produced']
                     if entry['sha256'] == held), None)
        if made is not None:
            out += [f'It was made from {of}: {each}; make it again from what takes the place of '
                    f'{of}' for each in stale_product(objects, *made)]
        elif link.get('removed'):
            out.append(f'It was made by {link["derivation"]}, {REMOVED}')
        elif link['derivation'] in objects:
            out.append(f'It was made from {of} as no step of {link["derivation"]} leaves it now; '
                       f'make it again from what takes the place of {of}')
    return list(dict.fromkeys(out))
