"""What holds an agent to a report that draws on a derivation: it stays one.

A report's approvals, closed findings and authorized names are a person's while it draws on a
derivation (`ops_report`). An agent that took out the last of what ties it there could write
them, or clear a person's, and put the tie back. So whatever request would leave the report
drawing on no more of a derivation is a person's. What an agent wrote before the report drew on
one is marked as no person's when it does (`report.persons`)."""

from __future__ import annotations

from typing import Any, NamedTuple

from hertzforge.core.derivation import being_replayed
from hertzforge.core.report import Report
from hertzforge.report.persons import behind, drawn

from . import acting
from .protocol import refused


class Tie(NamedTuple):
    """A report, by its object and its name, what it draws on of a derivation, and which."""

    report: Report
    name: str
    derivation: str
    on: dict[str, Any]


def before(project: Any) -> list[Tie]:
    """The ties an agent's request has to leave; none for a person, or for a replay."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return []
    return [Tie(report, name, derivation, {each: project[each] for each in shared})
            for name, report in project.items() if isinstance(report, Report)
            for derivation, shared in behind(report, project)]


def kept(ties: list[Tie], project: Any) -> None:
    """Refuse an agent a request after which a report is there and one of its ties is not. An
    object renamed, or made again under its name, is the one it was."""
    for tie in ties:
        report = next((each for each in project.values() if each is tie.report),
                      project.get(tie.name))
        if not isinstance(report, Report):
            continue                                    # what goes with the report is not kept in it
        objects = {id(each) for each in tie.on.values()}
        if not any(each in tie.on or id(project[each]) in objects
                   for each in drawn(report, project)):
            raise refused(
                f'{tie.name} draws on {min(tie.on)}, which the derivation {tie.derivation} rests on, '
                'and this takes out the last of what it draws on there, which is a person\'s act; '
                f'agent "{acting.agent()}" may not. Tell the person: what you would take out of the '
                'report and why, and that they do it in the report editor', 'person_only')
