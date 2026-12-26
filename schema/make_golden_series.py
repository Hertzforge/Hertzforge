#!/usr/bin/env python3
"""Generate the golden test series and tailoring policy.

A test series and the tailoring policy it is signed under, each as Specify writes it
(docs/series-files.md), with its SHA-256 beside it. The series names the policy by that hash, is
run by a runner, has an envelope and both signatures, and holds its setup whole; the hash leaves
the setup's `content` out, as the document says. The policy says that one person may give both
signatures (`two_people`), and one does: the second says so in its own words. A second pair, named
`_two_people`, is the same under a policy that asks for two people, signed by two.

Everything is made up. What was tailored is not in it: both signatures are on the specification as
it was issued. Run with: python schema/make_golden_series.py
"""

from __future__ import annotations

import json
import pathlib
from unittest import mock

from hertzforge import Project
from hertzforge.core import derivation, environment, tailoring_policy, test_series
from hertzforge.core.data import SIM, Specification
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.core.test_series import TestSeries
from hertzforge.service.projects import kind_of
from hertzforge.service.server import OPERATIONS

HERE = pathlib.Path(__file__).parent / 'golden'
THEN, BY, OTHER = '2026-01-05T09:00:00+00:00', 'A. Person', 'B. Person'
#: the files of each golden, by what its policy says of who signs
FILES = {'not_required': ('series', 'policy'),
         'required': ('series_two_people', 'policy_two_people')}
#: a recipe by name, version and digest: here one there is none of, since the goldens are of the
#: form and not of what a build has
RECIPE = {'name': 'example.no_change_in_shape', 'version': 1, 'digest': 'ab' * 32}
CLASSES = {
    'feasibility': {'state': 'without_person', 'gauges': ['101Z+'], 'response_share': 0.9},
    'notches': {'state': 'without_person', 'most': 2, 'never': [[20.0, 50.0]], 'bands': [{
        'low': 250.0, 'high': 400.0, 'deepest_db': 12.0, 'widest_octaves': 0.5,
        'limit_channel': '102Z+', 'owner': 'B. Person', 'basis': 'The strength of the joint'}]},
    'reference': {'state': 'without_person', 'bands': [{
        'low': 20.0, 'high': 2000.0, 'coherence': [0.0, 0.9], 'phase_deg': [-90.0, 90.0]}]},
    'reshape': {'state': 'with_person'}}


def check(project: Project, record: str) -> None:
    """The check of what a station can run that an issue asks for, as the operation makes it. Every
    rating is given and none is passed, so it finds nothing: a finding holds what was worked out, and
    the hashes would rest on how a computer rounds it."""
    (op,) = [each for each in OPERATIONS if each.id == 'project.check_feasibility']
    op.run(project, op.resolve(
        {'specification': 'Cruise Level', 'derivation': record, 'acceleration': 1000.0,
         'velocity': 2.0, 'stroke': 0.05, 'force': 50000.0, 'moving_mass': 10.0, 'duration': 600.0},
        objects={name: kind_of(each) for name, each in project.items()}))


def made(two_people: str = 'not_required') -> tuple[Project, TestSeries, TailoringPolicy]:
    """The project the goldens come of, at a fixed time and by a fixed release, with both signatures
    by one person where the policy says that one may give them, and by two where it asks for two."""
    held = [mock.patch.object(module, 'now', lambda: THEN)
            for module in (derivation, environment, tailoring_policy, test_series)]
    held += [mock.patch.object(module, 'software', lambda: 'hertzforge golden')
             for module in (derivation, test_series)]
    held.append(mock.patch.object(test_series, 'unresolved', lambda _recipes: []))
    for each in held:
        each.start()
    try:
        p = Project('Golden')
        p.new_environment('Service Life')
        p['Service Life'].add_event('Cruise', 'random', 600.0, 1)
        spec = Specification([20.0, 100.0, 1000.0, 2000.0], [[0.5, 1.0, 1.0, 0.25]], ['101Z+'],
                             ordinate_dim='acceleration**2/frequency')
        spec.source = SIM
        p.add('Cruise Level', spec)
        record = p.start_derivation('Service Life', 'Cruise', name='Cruise Derivation')
        p.append_step(record, 'combine', 'by hand', {}, {}, [], ['Cruise Level'])
        check(p, record)
        p.issue_derivation(record, BY)
        policy = p['Policy'] = TailoringPolicy(BY, basis='Agreed for the article', classes=CLASSES,
                                               two_people=two_people)
        series = TestSeries('Service Life', 'Qualification', 'Made up, for the goldens',
                            on_drifted='step', on_compared='person', run_by='runner')
        series.add(p, 'Cruise Level', axis='Vertical', levels=[(-6.0, 60.0), (0.0, 600.0)],
                   pass_conditions=['No change of shape over 1 dB'], module='random',
                   start_mode='hold at each level', recipes=[RECIPE])
        series.set_policy(p, 'Policy')
        series.set_envelope(p)
        first, second = test_series.PHASES
        series.sign(p, first, BY, 'Agreed')
        if two_people == 'not_required':
            series.sign(p, second, BY, 'Agreed. Both signatures are by the same person')
        else:
            series.sign(p, second, OTHER, 'Agreed')
        return p, series, policy
    finally:
        for each in held:
            each.stop()


def main() -> None:
    for folder in ('test_series', 'tailoring_policy'):
        (HERE / folder).mkdir(parents=True, exist_ok=True)
    for two_people, (of_series, of_policy) in FILES.items():
        project, series, policy = made(two_people)
        test_series.write(series, HERE / 'test_series' / f'{of_series}.json', project)
        (HERE / 'tailoring_policy' / f'{of_policy}.json').write_text(
            json.dumps(policy.as_dict(), indent=1) + '\n', encoding='utf-8')
        for path, sha256 in ((f'test_series/{of_series}', series.sha256),
                             (f'tailoring_policy/{of_policy}', policy.sha256)):
            (HERE / f'{path}.sha256').write_text(sha256 + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
