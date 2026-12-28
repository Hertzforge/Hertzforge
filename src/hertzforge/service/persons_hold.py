"""What a person's notch or limit rests on, and an agent does not take out of a project.

A specification that holds a notch or a limit a person set, and the article model a limit is checked
with, stay in the project under their names whatever an agent asks: with the one gone the same
levels could be typed again without the notch, and with the other gone nothing could say that the
limit is passed. An agent works on a specification where it stands, in steps its derivation holds
(`ops_specify_tailor.keeps_notches`), and does what it likes with copies and results of its own.

A person may do each of these. What is then issued is still compared with what they set
(`core.persons_notches`)."""

from __future__ import annotations

from typing import Any, NamedTuple

from hertzforge.core import persons_notches as pn
from hertzforge.core.article_model import ArticleModel
from hertzforge.core.data import Specification
from hertzforge.core.derivation import DerivationRecord, being_replayed
from hertzforge.core.environment import content_hash

from . import acting
from .protocol import refused


class _Held(NamedTuple):
    name: str
    obj: Any
    sha256: str
    #: what a person's notching made that it comes of
    made: str
    what: str


def before(project: Any) -> list[_Held]:
    """What to hold a request to: nothing for a person, or for a replay, which changes nothing."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return []
    found = pn.notchings(project)
    if not found:
        return []
    out: dict[str, _Held] = {}

    def hold(name: str, made: str, what: str) -> None:
        if name in project and name not in out:
            out[name] = _Held(name, project[name], content_hash(project[name]), made, what)

    lineage = pn.Lineage(project)
    for each in found:
        if each.limits:
            model, _called = pn.model_of(project, each)
            for name in [name for name, obj in project.items() if obj is model]:
                hold(name, '', 'a limit a person set is checked with')
        for record in (obj for obj in project.values() if isinstance(obj, DerivationRecord)):
            for step in (each.step, *record.steps) if record is each.record else record.steps:
                if step is not each.step and pn.by_an_agent(step) and not record.frozen:
                    continue                            # an agent's own
                for entry in step['produced']:
                    name = record.aliases.get(entry['name'], entry['name'])
                    if isinstance(project.get(name), (Specification, *pn.SINES)) \
                            and each.made in lineage.of(entry['sha256'])[0]:
                        hold(name, each.made, 'a notch or a limit a person set rests on')
    return list(out.values())


def kept(held: list[_Held], project: Any) -> None:
    """Refuse an agent a request after which one of these is gone, or is another. The project is
    put back by who asks (`hand_edits.running`)."""
    for each in held:
        now = project.get(each.name)
        if now is None or not (now is each.obj or content_hash(now) == each.sha256
                               or _worked_on(project, each, content_hash(now))):
            raise refused(f'{each.name} is what {each.what}, so to remove, replace or rename it is '
                          f'a person\'s act; agent "{acting.agent()}" may not: work on a copy. '
                          'Tell the person: what you would do with it and why, and that they do '
                          'it in the project', 'person_only')


def _worked_on(project: Any, held: _Held, sha256: str) -> bool:
    """Whether what is there is what a step of a derivation made of it where it stands. A step is
    held to the notch itself, and so is one that notches again."""
    if isinstance(held.obj, ArticleModel):
        return False
    lineage = pn.Lineage(project)
    return any(entry['sha256'] == sha256
               and record.aliases.get(entry['name'], entry['name']) == held.name
               and (step['operation'] in (pn.NOTCHES, pn.SINE_NOTCH)
                    or lineage.of(sha256)[0] & {held.sha256, held.made})
               for record in project.values() if isinstance(record, DerivationRecord)
               for step in record.steps for entry in step['produced'])
