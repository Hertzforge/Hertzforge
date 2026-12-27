"""What of a report an agent may not undo: what a person entered in it, and that it draws on a
derivation.

What a person is on record for writing in a report is theirs to change or take out, by whatever
request, and so is the report that holds it. An entry nobody is on record for may be a person's and
is held as one. An agent adds its own beside them, and changes its own.

A report's approvals, closed findings and authorized names are a person's while it draws on a
derivation (`ops_report`). An agent that took out the last of what ties it there could write
them, or clear a person's, and put the tie back. So whatever request would leave the report
drawing on no more of a derivation is a person's. What an agent wrote before the report drew on
one is marked as no person's when it does (`report.persons`)."""

from __future__ import annotations

from typing import Any, NamedTuple

from hertzforge.core.derivation import being_replayed
from hertzforge.core.report import Report
from hertzforge.report.features import FEATURES, enabled
from hertzforge.report.persons import a_person_acted, behind, drawn, entries, under

from . import acting
from .protocol import refused


class Tie(NamedTuple):
    """A report, by its object and its name, what it draws on of a derivation, and which."""

    report: Report
    name: str
    derivation: str
    on: dict[str, Any]


class Entered(NamedTuple):
    """A report a person did something in, by its object and its name, and what stands in it that
    may be theirs (`entries`), and by the feature it is drawn under (`under`)."""

    report: Report
    name: str
    entries: dict[tuple[str, ...], str]
    under: dict[str, list[str]]


def before(project: Any) -> tuple[list[Tie], list[Entered]]:
    """What an agent's request has to leave; nothing for a person, or for a replay."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return [], []
    entered = [Entered(report, name, theirs, under(report)) for name, report in project.items()
               if isinstance(report, Report)
               and ((theirs := entries(report)) or a_person_acted(report))]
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
    """Refuse an agent a request after which what a person entered in a report is gone, by itself or
    with the report, or the report is there and one of its ties is not. An object renamed, or made
    again under its name, is the one it was."""
    ties, entered = held
    for each in entered:
        report = _now(each, project)
        if report is None:
            what = '; '.join(each.entries.values()) or 'what a person did in it'
            raise refused(
                f'{each.name} holds what a person entered or may have ({what}), and removing it is a '
                f'person\'s act; agent "{acting.agent()}" may not. Tell the person: why it is to go, '
                'and that they remove it in the project', 'person_only')
        there = entries(report)
        if lost := [called for key, called in each.entries.items() if key not in there]:
            raise refused(
                f'{"; ".join(lost)}: a person entered this in {each.name}, or may have, and to '
                f'change it or take it out is a person\'s act; agent "{acting.agent()}" may not. Leave it as it stands '
                'and add your own beside it. Tell the person: what you would change and why, and '
                'that they change it in the report', 'person_only')
        if off := [key for key in each.under if key not in enabled(report)]:
            what = '; '.join(f'{FEATURES[key].title} ({", ".join(each.under[key])})' for key in off)
            raise refused(
                f'{each.name} would no longer show {what}: a person entered this, or may have, and '
                f'turning off the section that holds it is a person\'s act; agent "{acting.agent()}" '
                'may not. Tell the person: why it is to be off, and that they turn it off with '
                'Report Features', 'person_only')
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
