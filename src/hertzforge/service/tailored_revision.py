"""What a runner is given of a test whose specification was tailored: the revision, what it came
from, everything a tailoring declared it changed, and the setup of the module that runs it.

`tailored_revision` gives all of `KEYS`, each time, and `reasons`. What a tailoring cannot give is
null and never left out, and `reasons` says why, by key; a change that has no band or no level says why in
itself. Nothing here is worked out that the derivation does not hold, but the notches, which are
worked out again from what the step read, as the recipe `specify.tailored_in_policy` does."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np

from hertzforge.core import tailoring_classes as tc
from hertzforge.core.canonical import plain
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.tailoring_policy import UNCHANGED_DB
from hertzforge.core.test_series import TestSeries, tailored_to, untailored

from . import ops_specify_tailor as ops
from .protocol import ProtocolError

#: every key of what is given, in the order a file lists them. `reasons` follows them: for each
#: that is null, why, in words, and for no other
KEYS = ('revision', 'issued', 'specification_sha256', 'derivation_sha256', 'article_model',
        'controls', 'control_law', 'declared_changes', 'outside_policy', 'setup')
#: every key of one declared change: the class of tailoring, the band in Hz, how far the level
#: moved in dB (below 0 is down), the gauge it is of or for, and what was done
CHANGE = ('class', 'low', 'high', 'db', 'gauge', 'reason')
#: every key of one entry of what is outside the policy: the class of tailoring, what judged it
#: (`recipe`, or the `finding` recorded as it was made) and what is outside, in words
OUTSIDE = ('class', 'from', 'reason')
#: why nothing is said of a tailoring that named no policy
NO_POLICY = 'no policy named'
#: the class of tailoring each step belongs to (`core.tailoring_policy.CLASSES`)
CLASS_OF = {ops.CONTROLS: 'feasibility', ops.NOTCHES: 'notches', ops.REFERENCE: 'reference',
            ops.LEVELS: 'reshape'}


def tailored_revision(project: Any, series: TestSeries, name: str) -> dict[str, Any]:
    """What a runner is given of the test `name` of a series: `KEYS`, and `reasons`.

    Raises
    ------
    ValueError
        When the test runs its specification as it was first issued, or its derivation is not in
        the project.
    RuntimeError
        When a key is null and nothing says why, which is a defect here."""
    test = series.test(name)
    held, record = test['specification'], project.get(test['derivation']['name'])
    if not isinstance(record, DerivationRecord):
        raise ValueError(f'the derivation of {name} is not in the project')  # noqa: TRY004
    steps = _tailoring(record)
    if not steps:
        raise ValueError(f'{name} runs {held["object"]} as it was derived: nothing was tailored')
    setup, no_setup = series.tailored_setup(project, name)
    outside, not_judged = outside_policy(project, test['derivation']['name'], record)
    given = {
        'revision': (held['revision'], ''),
        'issued': (_issued(project, held, record),
                   'the specification it was tailored from was not issued'),
        'specification_sha256': (held['sha256'], ''),
        'derivation_sha256': (test['derivation']['sha256'], ''),
        'article_model': (tailored_to(project, record),
                          'the project no longer has the article model it was tailored to'),
        'controls': (test['controls'] or None, 'the specification names no control'),
        'control_law': (test['control_law'] or None,
                        'one control needs none' if len(test['controls']) < 2 else
                        'nobody has said how its controls are made one level'),
        'declared_changes': (declared_changes(project, record), ''),
        'outside_policy': (outside, not_judged),
        'setup': (setup, no_setup)}
    reasons = {key: given[key][1] for key in KEYS if given[key][0] is None}
    for key, why in reasons.items():
        if not why.strip():
            raise RuntimeError(f'{key} is null and nothing says why')
    return plain({**{key: given[key][0] for key in KEYS}, 'reasons': reasons})


def _tailoring(record: DerivationRecord) -> list[tuple[int, dict[str, Any]]]:
    """The steps from the first model attached on, each with its number."""
    steps = record.steps
    return list(enumerate(steps, 1))[ops._first_attach(steps):]


def _issued(project: Any, held: Mapping[str, Any], record: DerivationRecord) -> str | None:
    for life in project.values():
        for entry in life.specifications if isinstance(life, Environment) else ():
            for revision in entry['revisions']:
                if revision['specification'] == held['object']:
                    made = untailored(entry, revision, record)
                    return None if made is None else made['sha256']
    return None


def _read(project: Any, record: DerivationRecord, step: Mapping[str, Any]) -> dict[str, str]:
    """What a step read, by param, by the names the project has for it now. A ValueError says
    what is gone, or is not as it was read."""
    now = {each['param']: record.aliases.get(each['name'], each['name']) for each in step['reads']}
    for each in step['reads']:
        name = record.aliases.get(each['name'], each['name'])
        there = project.get(name)
        if there is None or content_hash(there) != each['sha256']:
            raise ValueError(f'{name} is {"gone" if there is None else "changed"} since the step '
                             'read it')
    return now


# ---- what was changed ------------------------------------------------------------------------


def _change(of: str, low: Any, high: Any, db: Any, gauge: str | None, reason: str
            ) -> dict[str, Any]:
    return dict(zip(CHANGE, (of, low, high, db, gauge, reason), strict=True))


def declared_changes(project: Any, record: DerivationRecord) -> list[dict[str, Any]]:
    """Each change the tailoring of a derivation declared, in the order it was made, as `CHANGE`
    lists it. One that cannot be worked out again, its inputs gone or changed, is listed still,
    with no band and why."""
    out: list[dict[str, Any]] = []
    for k, step in _tailoring(record):
        of = CLASS_OF.get(step['operation'])
        if of is None:
            continue
        try:
            if step.get('by_hand'):
                raise ValueError('it was done by hand')
            out += _SAYS[of](project, record, step)
        except (ProtocolError, ValueError) as error:
            out.append(_change(of, None, None, None, None,
                               f'step {k} ({step["note"]}) cannot be worked out again: {error}'))
    return out


def _controls(project: Any, record: DerivationRecord, step: Mapping[str, Any]
              ) -> Iterable[dict[str, Any]]:
    chosen = next(each['controls'] for each in step.get('quality', ()) if 'controls' in each)
    yield _change('feasibility', None, None, None, None,
                  f'controlled at {", ".join(chosen)}; no level changes, so it has no band')


def _notches(project: Any, record: DerivationRecord, step: Mapping[str, Any]
             ) -> Iterable[dict[str, Any]]:
    now = _read(project, record, step)
    for each in ops._worked_notches(project, {**step['params'], **now, 'derivation': ''})[2]:
        yield _change('notches', each.start, each.stop, -each.depth_db, each.gauge,
                      each.describe())
    for entry in step.get('quality', ()):
        channels = entry.get('limit_channels', ())
        whose = '' if 'copied_from' not in entry else '; ' + ops._copied_words(
            f'limit channels {", ".join(each["dof"] for each in channels)}', entry)
        for each in channels:
            yield _change('notches', each['low'], each['high'], None, each['dof'],
                          ('a limit channel the test module enforces; how far it lowers the '
                           'level is known only as it runs' if each['limit'] else
                           'a limit channel with no density known, so it enforces nothing')
                          + whose)


def _made(project: Any, record: DerivationRecord, step: Mapping[str, Any]) -> tuple[Any, Any]:
    now = _read(project, record, step)
    made = step['produced'][0]
    there = project.get(record.aliases.get(made['name'], made['name']))
    if there is None or content_hash(there) != made['sha256']:
        raise ValueError(f'{made["name"]}, which it made, is gone or changed')
    return project[now['specification']], there


def _reference(project: Any, record: DerivationRecord, step: Mapping[str, Any]
               ) -> Iterable[dict[str, Any]]:
    _before, after = _made(project, record, step)
    yield _change('reference', float(after.abscissa[0]), float(after.abscissa[-1]), None, None,
                  f'{step["note"]}, so it has no change in dB')


def _levels(project: Any, record: DerivationRecord, step: Mapping[str, Any]
            ) -> Iterable[dict[str, Any]]:
    before, after = _made(project, record, step)
    lines, moved = tc.change_db(before, after)
    said = 0
    for k in range(moved.shape[1]):
        for sign, word in ((1.0, 'up'), (-1.0, 'down')):
            there = sign * moved[:, k] > UNCHANGED_DB
            if there.any():
                said += 1
                yield _change('reshape', float(lines[there][0]), float(lines[there][-1]),
                              float(sign * np.max(sign * moved[there, k])),
                              str(before.response_dof[k]),
                              f'the most a level went {word}, over the band it did: '
                              f'{step["note"]}')
    if not said:
        yield _change('reshape', None, None, None, None, f'no level moved: {step["note"]}')


_SAYS = {'feasibility': _controls, 'notches': _notches, 'reference': _reference,
         'reshape': _levels}


# ---- what is outside the policy --------------------------------------------------------------


def outside_policy(project: Any, name: str, record: DerivationRecord
                   ) -> tuple[list[dict[str, str]] | None, str]:
    """What of a tailoring is outside the policy it was made under, as `OUTSIDE` lists each, and
    why that cannot be said. Of the notches it is what the recipe `specify.tailored_in_policy`
    lists, from `recipe`. That recipe judges no other step, so what each of those recorded as
    outside the policy when it was made follows, from `finding`. An empty list was judged and
    nothing found; a step under no policy leaves nothing to judge by, which is null."""
    from hertzforge.recipes.checks import OPERATIONS, CheckError
    from hertzforge.recipes.data import ProjectData

    steps = [step for _k, step in _tailoring(record)]
    if not all(any(each['param'] == 'policy' for each in step['reads'])
               for step in steps if step['operation'] in CLASS_OF):
        return None, NO_POLICY
    unsigned = [entry['no_standing_policy'] for step in steps for entry in step.get('quality', ())
                if 'no_standing_policy' in entry]
    if unsigned:
        return None, f'no standing policy: {"; ".join(dict.fromkeys(unsigned))}'
    out: list[dict[str, str]] = []
    if any(step['operation'] == ops.NOTCHES for step in steps):
        try:
            rows = OPERATIONS['tailoring_in_policy'](
                ProjectData(None, project, ''), {'derivation': name}, {}).rows
        except CheckError as error:
            return None, str(error)
        for row in rows:
            if row.group == 'tailoring':
                if row.measures['inputs_as_read'] != 1.0:
                    return None, (f'step {row.channel} cannot be judged: what it read has changed '
                                  'since')
                if 'refused' not in row.measures:
                    return None, row.why['refused']
                out += [_outside('notches', 'recipe', why) for why in row.data['why']]
    for step in steps:
        if step['operation'] != ops.NOTCHES:
            # a share of a limit, of the station or of a gauge, is what the first class bounds
            of = CLASS_OF.get(step['operation'], 'feasibility')
            out += [_outside(of, 'finding', finding['effect'])
                    for entry in step.get('quality', ())
                    for finding in entry.get('findings', ()) if finding['kind'] == 'outside_policy']
    return out, ''


def _outside(of: str, source: str, reason: str) -> dict[str, str]:
    return dict(zip(OUTSIDE, (of, source, reason), strict=True))
