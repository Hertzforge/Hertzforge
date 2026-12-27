"""What a specification sheet lists under Assumptions and Known Differences: a sentence for each
finding that has one and was open or accepted when the specification was issued, of its own
derivation and of each one it rests on.

A finding has its sentence as `details['sheet']`, and says with `details['known_difference']` that it
is of a difference that is known. Which findings have one is theirs to say, so a new one is listed
without a word here. An issue keeps the list (`issued['assumptions']`), since what the signature
covers is what was true then, and nothing on it has to be settled first."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from . import derivation as dv
from .derivation import DerivationRecord, OpenFinding
from .derivation_inputs import read_from
from .wording import unmarked

#: how a sentence of a known difference may start, which a list that marks it says beside it
_MARKED = 'Known difference. '
#: the `kind` of a line a person or an agent added (`DerivationRecord.add_sheet_line`)
ADDED = 'added'

Standing = tuple[OpenFinding, 'dict[str, Any] | None']


def _found_in(record: DerivationRecord) -> dict[str, list[str]]:
    """{the name of a finding: every record the steps found it in}. One of a map is the same finding
    in each record that was taken through it."""
    out: dict[str, list[str]] = {}
    for step in record.steps:
        for entry in step.get('quality', ()):
            for held in entry.get('findings') or ():
                found = dv.SpecifyFinding.from_dict(
                    {**held, 'record_name': held.get('record_name') or entry['record']})
                names = out.setdefault(str(dv._finding_name(step, found)), [])
                if entry['record'] not in names:
                    names.append(entry['record'])
    return out


def _own(record: DerivationRecord, standing: Iterable[Standing]) -> list[dict[str, Any]]:
    """The lines of a record's own findings, and after them those added to it."""
    found_in = _found_in(record)
    said = [{'sheet': each.sheet, 'known_difference': each.known_difference, 'kind': each.kind,
             'severity': each.severity, 'finding': str(each.finding),
             'steps': list(each.steps), 'derivation': '',
             'records': found_in.get(str(each.finding), []), 'accepted': dv.acceptance_kept(given)}
            for each, given in standing if each.sheet]
    return said + [
        {'sheet': each['text'], 'known_difference': each['known_difference'], 'kind': ADDED,
         'severity': 'note', 'finding': '', 'steps': [], 'derivation': '', 'records': [],
         'accepted': None, 'added': {key: each[key] for key in ('by', 'at', 'carried_from')
                                     if key in each}} for each in record.sheet_lines]


def at_issue(objects: Mapping[str, Any], record: DerivationRecord, specification: str,
             standing: Sequence[Standing], _seen: frozenset[int] = frozenset()
             ) -> list[dict[str, Any]]:
    """The lines of what `specification` rests on, its own derivation's first.

    Parameters
    ----------
    objects : mapping
        The project.
    record : DerivationRecord
        The derivation, still open.
    specification : str
        What is issued.
    standing : sequence of (OpenFinding, dict or None)
        `core.derivation.standing_at_issue` of it.

    Returns
    -------
    list of dict
        `sheet` (the sentence), `known_difference`, `kind`, `severity`, `finding` (the name it is
        accepted by there), `steps` (of its own derivation, from 0), `derivation` (the one it is
        of; '' for the record itself), `records` (those it was found in) and `accepted` (None, or
        `by`, `at` and `text`). An acceptance given here of what was open in a derivation below
        stands for it. A line somebody added has the kind `ADDED`, no name, and `added`: `by`
        (who, as a choice has it) and `at`.
    """
    out = _own(record, standing)
    here = {unmarked(str(each.finding)): given for each, given in standing if given is not None}
    below: dict[tuple[str, str, str], dict[str, Any]] = {}
    seen = _seen | {id(record)}
    for read in {(each.derivation, each.made): each
                 for each in read_from(objects, record, specification)}.values():
        if id(read.record) in seen:
            continue
        for line in _of_read(objects, read.record, read.made, seen):
            name = f'{read.derivation}: {line["finding"]}'
            if line['accepted'] is None:
                line['accepted'] = dv.acceptance_kept(here.get(unmarked(name)))
            line |= {'finding': name, 'derivation': line['derivation'] or read.derivation, 'steps': []}
            held = below.setdefault((line['derivation'], line['finding'].rpartition(
                f'{line["derivation"]}: ')[2], line['sheet']), line)
            held['accepted'] = held['accepted'] or line['accepted']
    return [*out, *below.values()]


def _of_read(objects: Mapping[str, Any], held: DerivationRecord, made: str, seen: frozenset[int]
             ) -> list[dict[str, Any]]:
    """The lines of a derivation another one reads: as it was issued with, where it was."""
    if held.issued is not None:
        return [dict(each) for each in held.issued.get('assumptions', ())]
    life = objects.get(held.aliases.get(held.environment, held.environment))
    event = next((each for each in getattr(life, 'events', ()) if each['name'] == held.event), None)
    return at_issue(objects, held, made,
                    dv.standing_at_issue(objects, held, life, event, made), seen)


def once(lines: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each sentence once, however many findings say it: `sheet`, without the words that mark a known
    difference, `known_difference`, `kinds`, `records` (every record of them), and `accepted`, each
    acceptance of one of them, with `open`, how many of them nobody accepted. A line somebody added
    has who did in `added`, and is after them, apart from one of a finding in the same words."""
    out: dict[tuple[bool, str], dict[str, Any]] = {}
    for each in sorted(lines, key=lambda one: 'added' in one):
        sentence = ' '.join(str(each['sheet']).split()).removeprefix(_MARKED)
        held = out.setdefault(('added' in each, sentence), {
            'sheet': sentence, 'known_difference': False, 'kinds': [], 'records': [],
            'accepted': [], 'open': 0, 'added': []})
        if 'added' in each:
            held['added'].append(each['added'])
        held['known_difference'] |= bool(each['known_difference']) \
            or str(each['sheet']).startswith(_MARKED)
        held['kinds'] += [each['kind']] * (each['kind'] not in held['kinds'])
        held['records'] += [name for name in each['records'] if name not in held['records']]
        if each['accepted'] is None:
            held['open'] += 1
        elif each['accepted'] not in held['accepted']:
            held['accepted'].append(each['accepted'])
    return list(out.values())


__all__ = ['at_issue', 'once']
