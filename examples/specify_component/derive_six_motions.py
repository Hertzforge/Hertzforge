"""A component's test in all six motions of its interface, for a table of several shakers, derived
from records made at gauges on the system it is mounted to.

    python examples/specify_component/derive_six_motions.py
    python examples/specify_component/derive_six_motions.py --write some/folder

Nothing here was measured: it is the simulated system of `derive_one_axis.py`, whose records,
component and lab test this reads by the same steps. What differs:

- the map gives the component's response point beside its interface points, by one rigid body
  at the bottom of the band and by the FRFs of the lab test above it;
- the flights' mapped matrices are averaged into the six motions of the interface, with the
  coherence between them, as the reference of a table;
- the response point gets a limit of its own;
- the response the table's test would give there, through the FRFs of the component on a rigid
  fixture, is set beside the field's.

The feet of the component do not move as one body over most of the band, and a table moves them
as one. The analyst accepts that in words, and the sheet says it.
"""

from __future__ import annotations

from typing import Any

import component_system as made_up
import derive_one_axis as one_axis
from component_system import EVENT, G, Session, System

BANDS = '20-60: rigid\n60-1000: measured'
FEET = 'Bench Feet'
#: an example of the choices a program makes, and not a recommendation: the exponent of the
#: damage, the time on test for the life of the event, and the margin
EXPONENT, TEST_S, MARGIN_DB = 4.0, 600.0, 3.0
#: why the reference is kept over the whole band, in the words of the person who accepts it
ACCEPTED = ('The feet bend with the box, and a table cannot make them. The six motions are the best a '
            'table gives, and the response at the beam says what that leaves out')
#: what the example adds to the sheet in its own words
ASSUMED = ('No allowance was added for the map, since the lab test\'s second run agreed with it within '
           '1 dB at every point')
ENGINEER, TEST_NAME = one_axis.ENGINEER, 'Bench Six Motion Random'


def six_motions(session: Session, environment: str, system: System) -> dict[str, str]:
    """The reference in six motions, the limits at the response point, the test beside the field
    there, and the issue."""
    project = session.project
    first, *more = [each['object'] for each in project[environment].event(EVENT)['sources']]
    (record,) = [name for name, each in project.items() if type(each).__name__ == 'DerivationRecord'
                 and each.environment == environment]
    read = {'derivation': record, 'source': first, 'more': '\n'.join(more)}
    times = {'exponent': EXPONENT, 'test_seconds': TEST_S,
             'service_seconds': made_up.EVENT_S * made_up.TIMES}
    session.run('declare_region', name=FEET, channels='\n'.join(system.at_mounts))
    (reference,) = session.run('derive_table_reference', **read, region=FEET, geometry=made_up.GEOMETRY,
                               states='6dof', margin_db=MARGIN_DB, low=made_up.LOW_HZ,
                               high=made_up.HIGH_HZ, **times)
    (limits,) = session.run('response_limits', **read, limited='\n'.join(system.at_beam))
    session.run('compare_component_test', derivation=record, specification=reference,
                frfs=made_up.FIXTURE, field=limits, **times)
    session.run('check_feasibility', derivation=record, specification=reference, **one_axis.STATION)
    session.run('open_findings', derivation=record)
    not_rigid = [row[2] for row in session.table('open_findings', 'Open findings')
                 if row[2].startswith('Part not rigid')]
    session.run('accept_derivation_finding', derivation=record, finding='\n'.join(not_rigid),
                by=ENGINEER, text=ACCEPTED)
    session.run('add_assumption', derivation=record, text=ASSUMED, by=ENGINEER)
    session.run('issue_derivation', derivation=record, specification=reference, name=TEST_NAME,
                with_open=True, by=ENGINEER)
    return {'derivation': record, 'limits': limits, 'final': project[record].specification['name']}


def derive() -> tuple[Session, dict[str, Any]]:
    """The whole example: the project, and the names of what each part made."""
    session = Session('Six Motions of a Component')
    system = one_axis.system_records(session)
    one_axis.declared(session, system)
    session.project.add(made_up.FIXTURE, system.on_fixture())
    environment = one_axis.mapped(session, one_axis.MAP, 'points', BANDS)
    return session, {'system': system, 'at_component': environment,
                     **six_motions(session, environment, system)}


def printed(session: Session, results: dict[str, Any]) -> None:
    """What the job came to, on the screen. Every number is of simulated records."""
    one_axis.printed_map(session, results, BANDS)
    print(f'\n{results["final"]}, the six motions of the interface, simulated:')
    for row in session.table('derive_table_reference', 'Motions'):
        print(f'  {row[0]:3s} {row[1]}, {row[3]}')
    limits = session.project[results['limits']]
    print('\nThe most the response point may move, simulated:')
    for dof, line in zip(limits.response_dof, limits.ordinate, strict=True):
        k = line.real.argmax()
        print(f'  {dof:6s} {line[k].real / G ** 2:.3e} g^2/Hz at the highest, '
              f'{limits.abscissa[k]:.0f} Hz')
    print('\nThe response of the test over the field, simulated:')
    for point, band, power, damage, *_rest in session.table(
            'compare_component_test', 'Over the Field'):
        print(f'  {point:6s} {band:16s} {power:>6s} dB, {damage:>6s} dB by damage')


if __name__ == '__main__':
    one_axis.main(__doc__, derive, printed)
