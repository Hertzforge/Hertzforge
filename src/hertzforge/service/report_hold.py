"""What of a report an agent may not undo: what a person entered in it, and that it draws on a
derivation.

What a person is on record for writing in a report is theirs to change or take out, by whatever
request. An agent adds its own beside it, and changes its own.

A report's approvals, closed findings and authorized names are a person's while it draws on a
derivation (`ops_report`). An agent that took out the last of what ties it there could write
them, or clear a person's, and put the tie back. So whatever request would leave the report
drawing on no more of a derivation is a person's. What an agent wrote before the report drew on
one is marked as no person's when it does (`report.persons`)."""

from __future__ import annotations

from typing import Any, NamedTuple

from hertzforge.core.derivation import being_replayed
from hertzforge.core.report import Report
from hertzforge.report.persons import behind, drawn, entries

from . import acting
from .protocol import refused


class Tie(NamedTuple):
    """A report, by its object and its name, what it draws on of a derivation, and which."""

    report: Report
    name: str
    derivation: str
    on: dict[str, Any]


class Entered(NamedTuple):
    """A report, by its object and its name, and what a person entered in it (`entries`)."""

    report: Report
    name: str
    entries: dict[tuple[str, ...], str]


def before(project: Any) -> tuple[list[Tie], list[Entered]]:
    """What an agent's request has to leave; nothing for a person, or for a replay."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return [], []
    entered = [Entered(report, name, theirs) for name, report in project.items()
               if isinstance(report, Report) and (theirs := entries(report))]
    return _ties(project), entered


def _ties(project: Any) -> list[Tie]:
    return [Tie(report, name, derivation, {each: project[each] for each in shared})
            for name, report in project.items() if isinstance(report, Report)
            for derivation, shared in behind(report, project)]


def _now(held: Tie | Entered, project: Any) -> Report | None:
    """The report as it is now; None for one that is gone, with all that was in it."""
    report = next((each for each in project.values() if each is held.report),
                  project.get(held.name))
    return report if isinstance(report, Report) else None


def kept(held: tuple[list[Tie], list[Entered]], project: Any) -> None:
    """Refuse an agent a request after which a report is there and what a person entered in it, or
    one of its ties, is not. An object renamed, or made again under its name, is the one it was."""
    ties, entered = held
    for each in entered:
        report = _now(each, project)
        if report is None:
            continue
        there = entries(report)
        if lost := [called for key, called in each.entries.items() if key not in there]:
            raise refused(
                f'{"; ".join(lost)}: a person entered this in {each.name}, and to change it or take '
                f'it out is a person\'s act; agent "{acting.agent()}" may not. Leave it as it stands '
                'and add your own beside it. Tell the person: what you would change and why, and '
                'that they change it in the report', 'person_only')
    for tie in ties:
        report = _now(tie, project)
        if report is None:
            continue
        objects = {id(each) for each in tie.on.values()}
        if not any(each in tie.on or id(project[each]) in objects
                   for each in drawn(report, project)):
            raise refused(
                f'{tie.name} draws on {min(tie.on)}, which the derivation {tie.derivation} rests on, '
                'and this takes out the last of what it draws on there, which is a person\'s act; '
                f'agent "{acting.agent()}" may not. Tell the person: what you would take out of the '
                'report and why, and that they do it in the report editor', 'person_only')
