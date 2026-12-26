"""Settling, by name, that no check was made of a specification a test is about to issue: for tests
of what an issue does, and not of what a station can run."""

from typing import Any

from hertzforge.core.derivation import DerivationRecord, open_findings


def accept_no_check(project: Any, by: str = 'A. Person') -> None:
    """Accept "No check was made" of each specification of each open derivation, as a person does
    who issues without one. Every other finding stays as it is."""
    for record in [each for each in project.values() if isinstance(each, DerivationRecord)]:
        life = project.get(record.aliases.get(record.environment, record.environment))
        if record.frozen or life is None:
            continue
        event = life.event(record.event_now(record.event))
        for name in list(project):
            for each in open_findings(project, record, life, event, name):
                if each.kind == 'no_check':
                    record.accept(each.finding, by)
