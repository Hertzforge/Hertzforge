"""What a specification sheet lists under Assumptions and Known Differences: a sentence for each
finding that has one and was open or accepted when the specification was issued, of its own
derivation and of each one it rests on.

A finding has its sentence as `details['sheet']`, and says with `details['known_difference']` that it
is of a difference that is known. Which findings have one is theirs to say, so a new one is listed
without a word here. An issue keeps the list (`issued['assumptions']`), since what the signature
covers is what was true then, and nothing on it has to be settled first."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from os.path import commonprefix
from typing import Any

from . import derivation as dv
from .derivation import DerivationRecord, OpenFinding
from .derivation_inputs import read_from
from .screen_cautions import FEWER_PEAKS, PEAKS_PLAYED, settled_as
from .screen_record import channels_out, finding_of, in_force, left_out, named
from .single_axis import LEFT_OUT
from .specify_findings import OF_THE_DATA
from .wording import few_said, unmarked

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


def _screened(record: DerivationRecord, each: OpenFinding) -> list[str]:
    """The record a finding of a screen is of, which the record itself keeps and no step's quality."""
    if each.kind not in OF_THE_DATA or each.step is None:
        return []
    return max(([entry['name']] for entry in record.steps[each.step]['produced']
                if entry['name'] in each.sheet), key=lambda name: len(name[0]), default=[])


def _numbers(text: str) -> set[int]:
    """The findings an action named by their numbers, such as '1-3, 7'."""
    out: set[int] = set()
    for low, high in re.findall(r'(\d+)(?:\s*-\s*(\d+))?', text):
        ends = sorted((int(low), int(high or low)))
        out |= set(range(ends[0], min(ends[1], ends[0] + 10_000) + 1))
    return out


def _settled(objects: Mapping[str, Any], record: DerivationRecord, played: bool
             ) -> list[dict[str, Any]]:
    """The lines of what a screen found of the data and somebody settled with an action, which is no
    open finding any more: what was seen, what was done about it, and in `settled` who decided it,
    when and why. `played` is where the record is the test and not what one is derived from."""
    steps, out = record.steps, []
    for name, _made, screen in dv.screened_now(objects, steps):
        gone, whole = channels_out(screen), left_out(screen)
        for number, held in in_force(screen):
            found, action = finding_of(held), held['action']
            rejects = action in ('reject_channel', 'reject_record')
            # not one settled by another's action, nor one of what another left out
            if not action or held.get('settled') or not rejects and (whole or (
                    found.channels and all(each in gone for each in found.channels))):
                continue
            said = settled_as(replace(found, record_name=name), action)
            if not said:
                continue
            k = next((k for k in reversed(range(len(steps)))
                      if steps[k]['operation'] == 'project.apply_finding_action'
                      and steps[k]['params'].get('data') == name
                      and number in _numbers(str(steps[k]['params'].get('findings', '')))), None)
            step = {} if k is None else steps[k]
            who = step.get('chosen', {}).get('action', {})
            agent = who.get('by') == 'agent'
            out.append({
                'sheet': said.replace(FEWER_PEAKS, PEAKS_PLAYED) if played else said,
                'known_difference': False, 'kind': found.kind, 'severity': 'note',
                'finding': str(named(found, name)), 'steps': [] if k is None else [k],
                'derivation': '', 'records': [name], 'accepted': None, 'settled': {
                    'action': action, 'agent': agent, 'at': step.get('at', ''),
                    'by': str((who.get('name') if agent else step.get('params', {}).get('by'))
                              or who.get('name') or '').strip(),
                    'text': str(step.get('params', {}).get('why') or '').strip()}})
    return out


def _own(record: DerivationRecord, standing: Iterable[Standing]) -> list[dict[str, Any]]:
    """The lines of a record's own findings, and after them those added to it."""
    found_in = _found_in(record)
    said = [{'sheet': each.sheet, 'known_difference': each.known_difference, 'kind': each.kind,
             'severity': each.severity, 'finding': str(each.finding),
             'steps': list(each.steps), 'derivation': '',
             'records': found_in.get(str(each.finding)) or _screened(record, each),
             'accepted': dv.acceptance_kept(given)}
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
        (who, as a choice has it) and `at`. One somebody settled with Apply Action has `settled`:
        the `action`, `by`, whether that is an `agent`, `at` and `text`, why.
    """
    event = next((each for each in getattr(objects.get(record.aliases.get(
        record.environment, record.environment)), 'events', ()) if each['name'] == record.event), {})
    out = _own(record, standing)
    first_added = next((k for k, each in enumerate(out) if 'added' in each), len(out))
    out[first_added:first_added] = _settled(
        objects, record, event.get('kind') == 'replication'
        or dv._replicated(record.steps, specification))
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
    has who did in `added`, and is after them, apart from one of a finding in the same words.
    Sentences that say the same of several records, each with its own name and figures, are one
    (`_of_records`), and so are those that differ in one part (`_side_by_side`)."""
    out: dict[tuple[bool, str], dict[str, Any]] = {}
    for each in sorted(lines, key=lambda one: 'added' in one):
        sentence = ' '.join(str(each['sheet']).split()).removeprefix(_MARKED)
        held = out.setdefault(('added' in each, sentence), {
            'sheet': sentence, 'known_difference': False, 'kinds': [], 'records': [],
            'accepted': [], 'open': 0, 'added': [], 'settled': []})
        if 'added' in each:
            held['added'].append(each['added'])
        if 'settled' in each and each['settled'] not in held['settled']:
            held['settled'].append(each['settled'])
        held['known_difference'] |= bool(each['known_difference']) \
            or str(each['sheet']).startswith(_MARKED)
        held['kinds'] += [each['kind']] * (each['kind'] not in held['kinds'])
        held['records'] += [name for name in each['records'] if name not in held['records']]
        if each['accepted'] is None:
            held['open'] += 1
        elif each['accepted'] not in held['accepted']:
            held['accepted'].append(each['accepted'])
    return _of_records(list(out.values()))


#: a number that stands alone, with its sign: not in a name such as 3646X+
_NUMBER = r'(?<![\w.,/-])[-+\u2212]?\d[\d,]*(?:\.\d+)?(?:e[-+]?\d+)?(?![\w+]|[.,]\d)'
#: what a measured figure is followed by
_UNIT = (r'(?= ?(?:percent|dB|degrees|averages|times|spikes|samples|in its highest frame'
         r'|g\b|kg\b|s\b))')
#: what may differ between the sentences of two records and still be one thing said: a span of figures,
#: one figure, or which two axes a figure is between. A frequency may not, since it says where
_VARIES = re.compile(
    rf'(?P<low>{_NUMBER}) to (?P<high>{_NUMBER}){_UNIT}|(?P<hertz>{_NUMBER}(?: to {_NUMBER})? Hz)'
    rf'|(?P<one>{_NUMBER}){_UNIT}|(?P<ratio>(?<![A-Z\d] )(?<![\w.,/-])0\.\d+(?![\w+]|\.\d))'
    r'|(?P<pair>between [XYZ] and [XYZ])')
_RECORD = '\0'
#: what a sentence says before its figures by band
_BY_BAND = 'by band, '


def _as_number(text: str) -> float:
    return float(text.replace(',', '').replace('\u2212', '-'))


def _parts(sentence: str, records: Iterable[str]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """(what every record's sentence has to share, what may differ in it), in the order they stand."""
    for name in sorted(records, key=len, reverse=True):
        sentence = re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', _RECORD, sentence)
    fixed, varies, at = [], [], 0
    for found in _VARIES.finditer(sentence):
        if found['hertz']:
            continue
        kind = 'span' if found['low'] else 'pair' if found['pair'] else 'one'
        fixed += [sentence[at:found.start()], kind]
        varies.append((found['low'], found['high']) if found['low'] else (found[0],))
        at = found.end()
    return (*fixed, sentence[at:]), varies


def _joined(kind: str, each: Sequence[tuple[str, ...]]) -> str:
    """One part of a sentence for every record: a figure as its range, and the pairs of axes in turn."""
    if kind == 'pair':
        return ' or '.join(dict.fromkeys(value for (value,) in each))
    ends = [value for values in each for value in values]
    low, high = min(ends, key=_as_number), max(ends, key=_as_number)
    return low if _as_number(low) == _as_number(high) and kind == 'one' else f'{low} to {high}'


def _of_records(lines: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lines with those that say one thing of several records made one: they differ in the name of
    their record, in a figure, which is then given as its range, and in nothing else. Two lines of one
    record are two."""
    groups: list[tuple[Any, list[dict[str, Any]], list[list[tuple[str, ...]]]]] = []
    for each in lines:
        fixed, varies = _parts(each['sheet'], each['records'])
        key = (each['known_difference'], tuple(each['kinds']), fixed)
        for held, mine, parts in groups:
            if held == key and each['records'] and mine[0]['records'] and not each['added'] and not any(
                    set(one['records']) & set(each['records']) for one in mine):
                mine.append(each)
                parts.append(varies)
                break
        else:
            groups.append((key, [each], [varies]))
    out, forms = [], []
    for key, mine, parts in groups:
        said = [key[2][0]]
        for k, values in enumerate(zip(*parts, strict=True)):
            said += [_joined(key[2][2 * k + 1], values), key[2][2 * k + 2]]
        forms.append(''.join(said))
        out.append(_one_of(forms[-1], mine) if len(mine) > 1 else mine[0])
    return _side_by_side(out, forms)


#: the findings each record of a derivation has in the same words but for its own bands and figures
_OF_EACH_RECORD = (*LEFT_OUT, 'rigid_fit')


def _side_by_side(lines: Sequence[dict[str, Any]], forms: Sequence[str]) -> list[dict[str, Any]]:
    """The lines with those of one kind of `_OF_EACH_RECORD` made one where only a part of a sentence
    differs: each record's part beside the others, with its name. `forms` are the sentences with the
    place of the record's name."""
    out: list[dict[str, Any]] = []
    groups: dict[Any, list[int]] = {}
    for k, each in enumerate(lines):
        key = (each['kinds'][0], each['known_difference']) \
            if len(each['kinds']) == 1 and each['kinds'][0] in _OF_EACH_RECORD \
            and each['records'] and not each['added'] else k
        groups.setdefault(key, []).append(k)
    for group in groups.values():
        mine = [lines[k] for k in group]
        names = [name for each in mine for name in each['records']]
        ends = _around([forms[k] for k in group]) if len(mine) > 1 and len(set(names)) == len(names) else None
        if ends is None:
            out += mine
            continue
        start, stop = ends
        parts = (f'{forms[k][start:len(forms[k]) - stop]} ({few_said(lines[k]["records"], 2)})'
                 for k in group)
        first = forms[group[0]]
        out.append(_one_of(first[:start] + '; '.join(parts) + first[len(first) - stop:], mine))
    return out


def _around(forms: Sequence[str]) -> tuple[int, int] | None:
    """How much the sentences share before what differs in them and after it, in characters, cut where
    a part can stand by itself; None where they do not differ in one part of one sentence."""
    shared = commonprefix(forms)
    after = commonprefix([each[::-1] for each in forms])[::-1]
    start = shared.rfind(_BY_BAND) + len(_BY_BAND) if _BY_BAND in shared else max(
        (found.end() for found in re.finditer(r'[,:.] ', shared)), default=0)
    end = re.search(r', beside |\. |\.?$', after)
    stop = len(after) - end.start() if end else 0
    parts = [each[start:len(each) - stop] for each in forms]
    if not start or not all(parts) or any('. ' in each or _RECORD in each for each in parts):
        return None
    return start, stop


def _one_of(form: str, mine: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """One line for several that say the same of the record of each, in the words of `form`."""
    records = list(dict.fromkeys(name for each in mine for name in each['records']))
    sentence = form.replace(_RECORD, f'each of the {len(records)} records')
    accepted: list[Any] = []
    settled: list[Any] = []
    for each in mine:
        accepted += [one for one in each['accepted'] if one not in accepted]
        settled += [one for one in each['settled'] if one not in settled]
    return {**mine[0], 'sheet': sentence[:1].upper() + sentence[1:], 'records': records,
            'accepted': accepted, 'settled': settled, 'open': sum(each['open'] for each in mine)}


__all__ = ['at_issue', 'once']
