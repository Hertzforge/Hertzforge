"""Issue specifications, for `derivations_issued_on_main.hforge` in `tests/data`.

What a person issued keeps the hash it was issued with, whatever later code writes in a new record.
This file is such an issue: a service life with two events, derived by the operations of commit
11946667c, where a step said nothing of the sources its event listed. In `Cruise` two records were
read, and a third the event listed was not; it was issued as revision A and, with more margin, as
revision B. `Handling` holds tables, issued once. It was written by this script with the code of
that commit, and is frozen: later code writes other records, which is not what it is for.

    PYTHONPATH=<that checkout>/src python testdata/generate_issued_derivations.py OUT

Every value is made up. It prints the hash of each derivation, which the test holds.
"""

import sys

import numpy as np

from hertzforge import Project
from hertzforge.core.data import Psd, TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.service.projects import kind_of
from hertzforge.service.server import OPERATIONS

BY = 'A. Person'


def run(project, op_id, /, **params):
    """One operation, as the app runs it; what it put in the project."""
    op = next(each for each in OPERATIONS if each.id == f'project.{op_id}')
    before = set(project)
    op.run(project, op.resolve(params, objects={key: kind_of(obj) for key, obj in project.items()}))
    return [key for key in project if key not in before]


def record(seed):
    t = np.arange(8192) / 2048.0
    made = TimeHistory(t, np.random.default_rng(seed).standard_normal((1, t.size)),
                       response_dof=['1Z+'], ordinate_dim='acceleration')
    made.source = 'EXP'
    return made


def table(level):
    made = Psd(np.linspace(20.0, 2000.0, 100), np.full((1, 100), level), response_dof=['1Z+'],
               reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency')
    made.source = 'EXP'
    return made


def issue(project, name):
    """Accept what a person can, and issue."""
    held = project[name]
    life = project[held.environment]
    for each in open_findings(project, held, life, life.event(held.event)):
        if each.accepts:
            run(project, 'accept_derivation_finding', derivation=name, finding=each.finding, by=BY,
                text='Looked at')
    run(project, 'issue_derivation', derivation=name, by=BY, with_open=True)


def main(out):
    project = Project('Issued')
    for k in range(3):
        project.add(f'Flight {k + 1}', record(k))
    for k, level in enumerate((0.1, 0.2)):
        project.add(f'Table {k + 1}', table(level))
    run(project, 'new_environment', name='Life')
    for event, sources, held in (('Cruise', [f'Flight {k}' for k in (1, 2, 3)], 'field'),
                                 ('Handling', ['Table 1', 'Table 2'], 'table')):
        run(project, 'add_environment_event', environment='Life', event=event, kind='random',
            duration_s=60.0)
        for source in sources:
            run(project, 'add_environment_source', environment='Life', event=event, source=source,
                source_class=held)

    def many(held, **said):
        return {'source': held[0], 'more': '\n'.join(held[1:]), **said}

    run(project, 'start_derivation', environment='Life', event='Cruise', name='Of Cruise')
    of = {'derivation': 'Of Cruise'}
    made = run(project, 'screen_data', **many(['Flight 1', 'Flight 2'], **of))
    made = run(project, 'reduce_data', **many(made, **of))
    made = run(project, 'combine_sources', keep=True, statistic='envelope', **many(made, **of))
    (shaped,) = run(project, 'shape_profile', limit=made[0], max_breakpoints=6, keep=True, **of)
    (margin,) = run(project, 'add_margin', specification=shaped, margin_db=3.0, reason='ours', **of)
    run(project, 'check_feasibility', specification=margin, acceleration=5000.0, **of)
    issue(project, 'Of Cruise')
    run(project, 'start_derivation', environment='Life', event='Cruise', name='Of Cruise B',
        revises='Of Cruise', by=BY)
    run(project, 'add_margin', specification=shaped, margin_db=6.0, reason='ours',
        derivation='Of Cruise B')
    issue(project, 'Of Cruise B')
    run(project, 'start_derivation', environment='Life', event='Handling', name='Of Handling')
    run(project, 'derive_specification', derivation='Of Handling', **many(['Table 1', 'Table 2']))
    issue(project, 'Of Handling')
    project.save(out)
    for name in ('Of Cruise', 'Of Cruise B', 'Of Handling'):
        print(name, project[name].revision, project[name].sha256)


if __name__ == '__main__':
    main(sys.argv[1])
