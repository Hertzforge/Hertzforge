"""How a specification was derived, for a report: read from its issued record, so the report
cannot disagree with what was done.

`content` gives the sections as plain data; `derivation_blocks` writes them as the text blocks
of the Specification template (`core.report.specify_template`). Neither knows any operation: a
step says its own name, parameters, note and references."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ..core.data import HARDWARE, SIM
from ..core.derivation import STAGES, DerivationRecord
from ..core.environment import KINDS, Environment, content_hash

#: the stages, as a report names them
STAGE_WORDS = {'sources': 'Sources', 'screen': 'Data quality', 'reduce': 'Reduction',
               'combine': 'Statistics', 'shape': 'Shaping',
               'margin_duration': 'Margin and duration', 'check_issue': 'Check and issue'}
LABEL_WORDS = {SIM: 'simulated', HARDWARE: 'measured'}


def _measure(obj: Any) -> dict[str, Any]:
    """How large a source is: its records, and a history's rate and length."""
    out: dict[str, Any] = {}
    if hasattr(obj, 'num_records'):
        out['records'] = int(obj.num_records)
    if type(obj).__name__ == 'TimeHistory' and len(obj.abscissa) > 1:
        out['length_s'] = float(obj.abscissa[-1] - obj.abscissa[0])
        try:
            out['sample_rate_hz'] = float(obj.sample_rate)
        except ValueError:                          # not evenly sampled: no one rate
            pass
    return out


def content(record: DerivationRecord, environment: Environment | None = None,
            objects: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The content of a derivation report.

    Parameters
    ----------
    record : DerivationRecord
        An issued one.
    environment : Environment, optional
        The one it was issued from, for its title. Everything else is
        read from the record.
    objects : mapping, optional
        The project, for what a source's object says of itself (its
        records, sample rate and length) while it is still the object
        recorded.

    Returns
    -------
    dict
        `title` (environment, event, kind, form, location, duration and
        occurrences, specification, revision, supersedes, issued by and
        at, whether a source is simulated or its label is not known, and
        whether the record is as issued), `inputs`, `stages` (every
        step, by stage), `statistics` (the combine stage's parameters),
        `choices` and `defaults` (each parameter by who chose it),
        `acceptances`, `references`, `limits` and `reproduce`.
    """
    if not record.frozen:
        raise ValueError('an open derivation has no report: issue it first')
    assert record.specification is not None and record.issued is not None
    held = record.event_held or {}
    listed = {source['object']: source for source in held.get('sources', ())}
    steps = record.steps
    labels = {entry['name']: entry.get('label') for step in reversed(steps)
              for entry in step['reads']}

    inputs = []
    for name, sha256 in record.inputs().items():
        source = listed.get(name, {})
        obj = (objects or {}).get(record.aliases.get(name, name))
        same = obj is not None and content_hash(obj) == sha256
        inputs.append({
            'name': name, 'class': source.get('class'),
            'label': labels.get(name) or source.get('label'), 'sha256': sha256,
            'weight': source.get('weight'), 'uncertainty_db': source.get('uncertainty_db'),
            'as_recorded': same, **(_measure(obj) if same else {})})

    stages: dict[str, list[dict[str, Any]]] = {stage: [] for stage in STAGES}
    choices, defaults = [], []
    for k, step in enumerate(steps):
        stages[step['stage']].append({
            'step': k + 1, 'operation': step['operation'], 'params': step['params'],
            'read': [entry['name'] for entry in step['reads']],
            'made': [entry['name'] for entry in step['produced']], 'note': step['note']})
        for name, value in step['params'].items():
            chosen = step['chosen'][name]
            entry = {'step': k + 1, 'operation': step['operation'], 'param': name,
                     'value': value, **chosen}
            (defaults if chosen['by'] == 'default' else choices).append(entry)

    simulated = [each['name'] for each in inputs if each['label'] == SIM]
    unlabeled = [each['name'] for each in inputs if each['label'] not in (SIM, HARDWARE)]
    limits = [f'No step of the stage {STAGE_WORDS[stage]} was recorded.'
              for stage in STAGES if not stages[stage] and stage != 'sources']
    if unlabeled:
        limits.append(f'Whether {", ".join(unlabeled)} is measured or simulated is not recorded.'
                      if len(unlabeled) == 1 else
                      f'Whether {", ".join(unlabeled)} are measured or simulated is not recorded.')
    apart = [each['name'] for each in inputs if held and each['name'] not in listed]
    if apart:
        limits.append(f'Read, and not listed as a source of the event: {", ".join(apart)}.')
    unread = [name for name in listed if name not in {each['name'] for each in inputs}]
    if unread:
        limits.append(f'Listed as a source of the event, and not read: {", ".join(unread)}.')
    limits += [step['note'] for step in steps if step['note']]
    if not record.intact:
        limits.insert(0, 'The record was changed after it was issued, so nothing here can be '
                         'relied on.')

    return {
        'title': {
            'environment': (environment.title if environment is not None else '')
            or record.environment,
            'event': record.event, 'kind': held.get('kind'),
            'form': KINDS.get(held.get('kind', '')), 'location': held.get('location', ''),
            'duration_s': held.get('duration_s'), 'occurrences': held.get('occurrences'),
            'specification': record.specification['name'],
            'specification_sha256': record.specification['sha256'],
            'revision': record.revision, 'supersedes': record.supersedes,
            'issued_by': record.issued['by'], 'issued_at': record.issued['at'],
            'simulated': simulated, 'unlabeled': unlabeled, 'intact': record.intact},
        'inputs': inputs, 'stages': stages,
        'statistics': [{'step': each['step'], 'operation': each['operation'],
                        'params': each['params']} for each in stages['combine']],
        'choices': choices, 'defaults': defaults, 'acceptances': record.acceptances,
        'references': list(dict.fromkeys(each for step in steps
                                         for each in step['references'])),
        'limits': limits,
        'reproduce': {'schema': record.as_dict()['schema'], 'sha256': record.seal,
                      'software': sorted({record.software,
                                          *(step['software'] for step in steps)})}}


def _said(value: Any) -> str:
    """A value as a report's text shows it: as code, so nothing in it is read as markup or as
    a reference to fill in."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = ', '.join(text.split('\n')).replace('`', "'")
    while '{{' in text or '}}' in text:
        text = text.replace('{{', '{ {').replace('}}', '} }')
    return f'`{text}`' if text.strip() else '(blank)'


def _who(entry: Mapping[str, Any]) -> str:
    said = {'person': 'a person', 'agent': 'an agent'}[entry['by']]
    if entry.get('name'):
        said += f' ({_said(entry["name"])})'
    if entry.get('approved_by'):
        said += f', approved by {_said(entry["approved_by"])}'
    return said


def _list(lines: list[str]) -> str:
    return '\n'.join(f'- {line}' for line in lines)


def blocks_from(held: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """`content` as a report's text blocks, a block a section; one with nothing to say is left
    out. `name` is the record's name in the project."""
    title = held['title']
    head = [f'Environment: {_said(title["environment"])}, event {_said(title["event"])}'
            + (f', at {_said(title["location"])}' if title['location'] else '')]
    if title['form']:
        head.append(f'Specified as {title["form"]}')
    if title['duration_s'] is not None:
        head.append(f'Lasts {title["duration_s"]:g} s each time, {title["occurrences"]} '
                    f'time{"s" * (title["occurrences"] != 1)} in the life')
    head += [f'Issued by {_said(title["issued_by"])}, {title["issued_at"]}',
             *([f'Supersedes revision {title["supersedes"]["revision"]}']
               if title['supersedes'] else []),
             (f'Simulated data is in it: {", ".join(map(_said, title["simulated"]))}'
              if title['simulated'] else 'No source is labeled simulated'
              + (', and some have no label' if title['unlabeled'] else ''))]

    inputs = []
    for each in held['inputs']:
        said = [each['class'] or 'class not stated',
                LABEL_WORDS.get(each['label'], 'not stated whether measured or simulated')]
        if 'records' in each:
            said.append(f'{each["records"]} record{"s" * (each["records"] != 1)}')
        if 'sample_rate_hz' in each:
            said.append(f'{each["sample_rate_hz"]:g} samples/s')
        if 'length_s' in each:
            said.append(f'{each["length_s"]:g} s')
        if each['weight'] not in (None, 1.0):
            said.append(f'weight {each["weight"]:g}')
        if each['uncertainty_db']:
            said.append(f'uncertainty adder {each["uncertainty_db"]:g} dB')
        inputs.append(f'{_said(each["name"])}: {", ".join(said)}; SHA-256 `{each["sha256"]}`')

    done = []
    for stage, steps in held['stages'].items():
        for step in steps:
            said = f'Step {step["step"]}, {STAGE_WORDS[stage]}: {_said(step["operation"])}'
            if step['read']:
                said += f' read {", ".join(map(_said, step["read"]))}'
            if step['made']:
                said += (' and' if step['read'] else '') + \
                    f' made {", ".join(map(_said, step["made"]))}'
            done.append((step['step'], said))

    def given(entry: Mapping[str, Any]) -> str:
        return (f'Step {entry["step"]}, {_said(entry["param"])}: {_said(entry["value"])}')

    statistics = [f'Step {step["step"]}, {_said(param)}: {_said(value)}'
                  for step in held['statistics'] for param, value in step['params'].items()]
    reproduce = held['reproduce']
    sections = [
        (f'## Derivation of {_said(title["specification"])}, Revision {title["revision"]}', head),
        ('### Inputs', inputs), ('### Steps', [said for _k, said in sorted(done)]),
        ('### Statistics', statistics),
        ('### Values Chosen', [f'{given(each)}, chosen by {_who(each)}'
                               for each in held['choices']]),
        ('### Defaults Used', [given(each) for each in held['defaults']]),
        ('### Acceptances', [f'{_said(each["finding"])}, accepted by {_said(each["by"])}, '
                             f'{each["at"]}' + (f': {_said(each["text"])}' if each['text'] else '')
                             for each in held['acceptances']]),
        # stated as what was read, not as requirements met
        ('### References', [_said(each) for each in held['references']]),
        ('### Limits', [_said(each) if '{{' in each else each for each in held['limits']]),
        ('### To Reproduce', [
            f'Record `{reproduce["schema"]}`, SHA-256 `{reproduce["sha256"]}`',
            f'Made with Hertzforge {", ".join(reproduce["software"])}',
            f'Replay Derivation (`project.replay_derivation`) on {_said(name)} runs it again']),
    ]
    return [{'kind': 'text', 'text': f'{heading}\n\n{_list(lines)}'}
            for heading, lines in sections if lines]


def derivation_blocks(objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The blocks for every issued derivation in a project, in its order; none when it has
    none, so a report without one is as it was."""
    out: list[dict[str, Any]] = []
    for name, record in objects.items():
        if isinstance(record, DerivationRecord) and record.frozen:
            life = objects.get(record.aliases.get(record.environment, record.environment))
            out += blocks_from(content(record, life if isinstance(life, Environment) else None,
                                       objects), name)
    return out
