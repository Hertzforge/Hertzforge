"""What the record of a tailored specification says of its tailoring.

`tailoring_of` reads it from the steps of a derivation and the project: the article and its model,
the policy and who signed it, the test series, what was outside the policy and who accepted that.
An issue keeps it (`issued['tailoring']`), since a policy can leave the project afterwards and the
record is still to say who signed it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .article_model import ArticleModel
from .derivation import DerivationRecord, accepted_in
from .environment import content_hash
from .person_name import same_name
from .specify_findings import SpecifyFinding
from .tailoring_policy import TailoringPolicy
from .test_series import PHASES, TestSeries
from .wording import count_of

ATTACH = 'project.attach_article_model'
#: the steps that change what is tested, or hold it to a policy, each with what it is called in a
#: sentence
DONE = {'project.tailor_controls': 'its control set chosen',
        'project.tailor_reference': 'its cross terms filled',
        'project.tailor_levels': 'its levels taken again from the measured response',
        'project.tailor_notches': 'notched to the article',
        'project.tailor_feasibility': 'held to the station',
        'project.tailor_response': 'its response predicted'}
#: every key of what `tailoring_of` gives, in order
KEYS = ('article', 'done', 'policies', 'series', 'inside', 'outside', 'says')


def tailoring_of(objects: Mapping[str, Any] | None, record: DerivationRecord
                 ) -> dict[str, Any] | None:
    """`KEYS` of a derivation; None for one tailored to no article. An issued record gives what
    was kept at its issue. `inside` is whether everything was inside the policy, and None where no
    policy that stood was named, which `says` then says."""
    if record.issued is not None and 'tailoring' in record.issued:
        return record.issued['tailoring']
    objects = objects or {}
    steps = record.steps
    at = next((k for k in reversed(range(len(steps))) if steps[k]['operation'] == ATTACH), None)
    if at is None:
        return None
    held = steps[at]['quality'][0]
    article = {'object': held['record'], 'model_hash': held.get('model_hash'), 'level': held.get('level'),
               'design': next((each.header['identity']['design']['name']
                               for each in objects.values() if isinstance(each, ArticleModel)
                               and each.model_hash == held.get('model_hash')), None),
               'check': held.get('check'), 'verdict': held.get('verdict')}
    # the last of each kind of step made since: one done again took the place of the one before
    last = {step['operation']: k for k, step in enumerate(steps)
            if k > at and step['operation'] in DONE}
    policies: dict[str, dict[str, Any]] = {}
    outside, unruled = [], []
    for k in sorted(last.values()):
        step = steps[k]
        named = [read for read in step['reads'] if read.get('param') == 'policy']
        for read in named:
            policies.setdefault(read['sha256'], _policy(objects, record, read))
        apart = next((str(entry['no_standing_policy']) for entry in step.get('quality', ())
                      if 'no_standing_policy' in entry), '')
        if apart or not named:
            unruled.append(apart or 'no policy was named')
        outside += _outside(record, k, step)
    given = {'article': article,
             'done': [{'step': k + 1, 'operation': steps[k]['operation'], 'note': steps[k]['note']}
                      for k in sorted(last.values())],
             'policies': list(policies.values()), 'series': _series(objects, record),
             'inside': None if unruled or not last else not outside, 'outside': outside}
    return {**given, 'says': _says(given, unruled)}


def _policy(objects: Mapping[str, Any], record: DerivationRecord, read: Mapping[str, Any]
            ) -> dict[str, Any]:
    policy = next((each for each in objects.values() if isinstance(each, TailoringPolicy)
                   and content_hash(each) == read['sha256']), None)
    name = record.aliases.get(read['name'], read['name'])
    if policy is None:
        return {'name': name, 'sha256': None, 'signed_by': None, 'signed_at': None,
                'basis': None, 'not_standing': 'it is not in the project'}
    return {'name': name, 'sha256': policy.sha256, 'signed_by': policy.by,
            'signed_at': policy.at, 'basis': policy.basis, 'not_standing': policy.not_standing}


def _outside(record: DerivationRecord, k: int, step: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for entry in step.get('quality', ()):
        for each in entry.get('findings') or ():
            if each['kind'] != 'outside_policy':
                continue
            found = SpecifyFinding.from_dict(
                {**each, 'record_name': each.get('record_name') or entry['record']})
            accepted = accepted_in(record, step, entry['record'], found) or {}
            out.append({'step': k + 1, 'operation': step['operation'], 'reason': found.effect,
                        'accepted_by': accepted.get('by'), 'accepted_at': accepted.get('at'),
                        'text': accepted.get('text') or None})
    return out


def _series(objects: Mapping[str, Any], record: DerivationRecord) -> list[dict[str, Any]]:
    """The series that test the event, each with the signatures that stand."""
    life = record.aliases.get(record.environment, record.environment)
    return [{'name': name, 'tests': [test['name'] for test in each.tests
                                     if test['event'] == record.event],
             'signed': [{'phase': phase, 'by': given['by'], 'at': given['at']}
                        for phase in PHASES for given in [each.signed(phase)]
                        if given is not None and not each.not_standing(objects, phase)]}
            for name, each in objects.items() if isinstance(each, TestSeries)
            and each.environment == life
            and any(test['event'] == record.event for test in each.tests)]


def _says(given: Mapping[str, Any], unruled: list[str]) -> str:
    """One sentence for a sheet."""
    article, policies, outside = given['article'], given['policies'], given['outside']
    said = f'Tailored to {article["design"] or article["object"]}'
    standing = [each for each in policies if not each['not_standing']]
    if standing:
        said += ' under ' + ' and '.join(
            f'{each["name"]}, signed by {each["signed_by"]}' for each in standing)
    # said beside the names, wherever the tailoring is: what a policy that lets one person sign says
    said += ''.join(f'; both signatures of {each["name"]} are by the same person'
                    for each in given['series'] if len(each['signed']) == len(PHASES)
                    and same_name(*(held['by'] for held in each['signed'])))
    if outside:
        accepted = list(dict.fromkeys(each['accepted_by'] for each in outside
                                      if each['accepted_by']))
        waiting = sum(each['accepted_by'] is None for each in outside)
        return (f'{said}; outside {"the policy" if standing else "a policy"} in {count_of(len(outside), "respect")}'
                + (f', accepted by {", ".join(accepted)}' if accepted else '')
                + (f', {waiting} accepted by nobody' if waiting else ''))
    if given['inside'] is None:
        return f'{said}; no policy that stood held all of it: ' + '; '.join(
            dict.fromkeys(unruled or ['nothing was tailored yet']))
    return f'{said}; inside the policy'
