"""A component's test along one axis, derived from records made at gauges on the system
it is mounted to, by the operations the Specify workspace runs.

    python examples/specify_component/derive_one_axis.py
    python examples/specify_component/derive_one_axis.py --write some/folder

Nothing here was measured: `component_system` computes every record from a model, with
fixed seeds. The job is done as it would be with measured ones, on what there is:

- the flights had gauges on the box and none at the component, so a map takes them there:
  one rigid body at the bottom of the band, the model's mode shapes over the first modes,
  and the FRFs of a lab test above them;
- a second run of the lab test had gauges at the component, and the map is checked with it;
- the flights are mapped, the limit is taken at the component, and one axis of it is shaped
  into a profile;
- the check says how far off the map was, and an allowance for that is added with its basis;
- what nobody could settle is written down, and goes on the sheet with the rest.

The specification sheet and the derivation report are its product. `--write` saves both as
web pages, and the project to open in the app.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import component_system as made_up
import numpy as np
from component_system import COMPONENT, EVENT, G, Session, System

#: the route of each band, one to a line, and the modes a modal band takes
BANDS = '20-60: rigid\n60-400: modal\n400-1000: measured'
NEAREST = 8
MAP, AXIS = 'Box to Bench', 'Z'
#: added for the error of the map, dB by band: an example of a choice, whose basis is the
#: sentence after it, and not a recommendation
ALLOWANCE = '20-400: 1\n400-1000: 2'
BASIS = ('1 dB to 400 Hz is over the median error of the check in every band there. 2 dB above it, where '
         'the check has the same force locations as the map and cannot show what other forces do')
#: what the example adds to the sheet in its own words
ASSUMED = 'The flights were taken to load the box through its bottom corners, as the lab test did'
ENGINEER = 'Example Analyst'
#: the ratings of a station, made up: what it can reach, move and push with a moving mass on it
STATION = {'acceleration': 1000.0, 'velocity': 1.8, 'stroke': 0.025, 'force': 50e3,
           'force_is': 'rms', 'moving_mass': 60.0}
TEST_NAME = 'Bench Z Axis Random'
#: the time on test: as long as the event lasts in the whole of the life, 10 times 2 min
TEST_SECONDS = 1200.0


def system_records(session: Session) -> System:
    """The flights and the lab test in the project, and each flight's matrix at the gauges."""
    system, project = System(), session.project
    system.flights(project)
    system.lab(project)
    project.add(made_up.GEOMETRY, system.geometry)
    project.add(made_up.SHAPES, system.shapes)
    life = {'environment': made_up.SYSTEM, 'event': EVENT}
    session.run('new_environment', name=made_up.SYSTEM)
    session.run('add_environment_event', **life, kind='random', duration_s=made_up.EVENT_S,
                occurrences=made_up.TIMES)
    for name in made_up.FLIGHTS:
        session.run('add_environment_source', **life, source=name, source_class='field')
    for name in (made_up.FIRST_RUN, made_up.LAB):
        session.run('add_environment_source', **life, source=name, source_class='lab')
    session.run('start_derivation', **life, name=made_up.REDUCED)
    session.run('screen_data', derivation=made_up.REDUCED)
    session.run('reduce_data', derivation=made_up.REDUCED, spectrum='matrix', frame_s=made_up.FRAME_S)
    return system


def matrices(session: Session) -> list[str]:
    """The flights' matrices at the gauges, as Reduce Data named them."""
    return [entry['name'] for step in session.project[made_up.REDUCED].steps
            if step['operation'] == 'project.reduce_data' for entry in step['produced']]


def declared(session: Session, system: System) -> None:
    """What the specification is for, what stood in its place, and the gauges that are read."""
    session.run('declare_component', name=COMPONENT, geometry=made_up.GEOMETRY,
                interface_points='\n'.join(map(str, system.mounts)), response_points=str(system.beam))
    for source, stood in (*((name, 'component') for name in made_up.FLIGHTS),
                          (made_up.FIRST_RUN, 'same_design'), (made_up.LAB, 'same_design')):
        session.run('state_stood', component=COMPONENT, environment=made_up.SYSTEM, event=EVENT,
                    source=source, stood=stood)
    session.run('declare_region', name=made_up.REGION, channels='\n'.join(system.gauges))


def mapped(session: Session, name: str, give: str, bands: str) -> str:
    """A map from the gauges to the component, checked with the lab's second run, and the
    component's environment made through it."""
    session.run('make_component_map', name=name, component=COMPONENT, region=made_up.REGION,
                geometry=made_up.GEOMETRY, give=give, bands=bands, shapes=made_up.SHAPES,
                shapes_of='model', nearest=NEAREST, frfs=made_up.FRFS,
                records='\n'.join(matrices(session)), keep=True)
    session.run('check_component_map', map=name, against=made_up.LAB, fitted_on=made_up.FITTED,
                records='\n'.join(matrices(session)))
    (environment,) = [each for each in session.run(
        'derive_for_component', environment=made_up.SYSTEM, map=name, keep=True)
        if type(session.project[each]).__name__ == 'Environment']
    return environment


def one_axis(session: Session, environment: str) -> dict[str, str]:
    """The specification along `AXIS`: the limit over the flights, its profile, the allowance for
    the map, the margin and the issue."""
    project = session.project
    made = session.run('derive_single_axis', environment=environment, axes=AXIS, keep=True)
    (along,) = [each for each in made if type(project[each]).__name__ == 'Environment']
    (record,) = [each for each in made if type(project[each]).__name__ == 'DerivationRecord']
    (event,) = [each['name'] for each in project[along].events]
    first, *more = [each['object'] for each in project[along].event(event)['sources']]
    (limit,) = session.run('combine_sources', derivation=record, source=first, more='\n'.join(more),
                           statistic='P95/50', keep=True)
    (profile,) = session.run('shape_profile', derivation=record, limit=limit, shape='lines',
                             low=made_up.LOW_HZ, high=made_up.HIGH_HZ, max_breakpoints=12, keep=True)
    (allowed,) = session.run('add_expansion_allowance', derivation=record, specification=profile,
                             allowance=ALLOWANCE, basis=BASIS, keep=True)
    (final,) = session.run('add_margin', derivation=record, specification=allowed, margin_db=3.0,
                           reason='An example of a margin')
    session.run('set_test_duration', derivation=record, specification=final, test_duration=TEST_SECONDS,
                reason='As long as the event lasts in the life')
    session.run('check_feasibility', derivation=record, specification=final, **STATION)
    session.run('add_assumption', derivation=record, text=ASSUMED, by=ENGINEER)
    session.run('open_findings', derivation=record)
    session.run('issue_derivation', derivation=record, specification=final, name=TEST_NAME,
                with_open=True, by=ENGINEER)
    return {'environment': along, 'derivation': record, 'limit': limit, 'profile': profile,
            'allowed': allowed, 'final': project[record].specification['name']}


def derive() -> tuple[Session, dict[str, Any]]:
    """The whole example: the project, and the names of what each part made."""
    session = Session('One Axis of a Component')
    system = system_records(session)
    declared(session, system)
    environment = mapped(session, MAP, 'interface_points', BANDS)
    return session, {'system': system, 'at_component': environment, **one_axis(session, environment)}


def true_error(session: Session, results: dict[str, Any], bands: str = BANDS
               ) -> list[tuple[str, float, float]]:
    """By band of the map, how far the mapped flights are from the motion the model gave at the
    mounting points: the median and the largest over points and flights of the level in the band,
    dB. Only a made-up job can be asked this."""
    project, out = session.project, []
    names = [each['object'] for each in project[results['at_component']].event(EVENT)['sources']]
    for line in bands.splitlines():
        band, _colon, _route = line.partition(':')
        low, high = map(float, band.split('-'))
        off = []
        for name, flight in zip(names, made_up.FLIGHTS, strict=True):
            got = project[name]
            truth = results['system'].truth[flight].compute_psds(made_up.averaging())
            here, there = ((np.asarray(each.abscissa) >= low) & (np.asarray(each.abscissa) < high)
                           for each in (got, truth))
            for k, (a, b) in enumerate(zip(got.response_dof, got.reference_dof, strict=True)):
                if a == b and a in truth.response_dof:
                    want = truth.ordinate[list(truth.response_dof).index(a)][there].real.mean()
                    off.append(10 * np.log10(got.ordinate[k][here].real.mean() / want))
        out.append((line, float(np.median(off)), float(max(off, key=abs))))
    return out


def reports(session: Session, specification: str) -> dict[str, str]:
    """The specification sheet and the derivation report, by what each is; the reports' names."""
    return {what: session.project.generate_report(template, specification=specification)
            for what, template in (('sheet', 'specify_sheet'), ('report', 'specify'))}


def printed_map(session: Session, results: dict[str, Any], bands: str) -> None:
    """How far off the map was, by its check and by what the model knows, on the screen."""
    print('Simulated: every record was computed from a model, none was measured.')
    print('\nThe map against the second lab run, by band:')
    for band in session.project[MAP].checks[-1]['bands']:
        print(f'  {band["low"]:6.4g} to {band["high"]:6.4g} Hz  {band["route"]:9s} median '
              f'{band["median_db"]:5.2f} dB, worst {band["worst_db"]:5.2f} dB at {band["worst_point"]}')
    print('\nThe mapped flights against the motion the model gave there, by band:')
    for line, median, worst in true_error(session, results, bands):
        print(f'  {line:20s} median {median:+.2f} dB, largest {worst:+.2f} dB')


def printed(session: Session, results: dict[str, Any]) -> None:
    """What the job came to, on the screen. Every number is of simulated records."""
    printed_map(session, results, BANDS)
    print('\nThe ladder of levels, before the margin:')
    for row in session.table('add_expansion_allowance', 'Ladder of Levels'):
        print('  ' + ', '.join(filter(None, map(str, row))))
    final = session.project[results['final']]
    print(f'\n{results["final"]}, {COMPONENT} along {AXIS}, simulated:')
    for f, level in zip(final.abscissa, final.ordinate[0].real / G ** 2, strict=True):
        print(f'  {f:7.1f} Hz  {level:.3e} g^2/Hz')


def write(session: Session, results: dict[str, Any], folder: Path) -> list[Path]:
    """The sheet and the report as web pages and the project, in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for what, name in reports(session, results['final']).items():
        out.append(folder / f'{results["final"]} {what}.html')
        session.project.export_report(name, out[-1])
    out.append(folder / f'{session.project.name}.hforge')
    session.project.save(out[-1])
    return out


def main(said: str = __doc__, derive: Callable = derive, printed: Callable = printed) -> None:
    parser = argparse.ArgumentParser(description=said.split('\n\n')[0])
    parser.add_argument('--write', type=Path, help='write the sheet, the report and the project here')
    asked = parser.parse_args()
    session, results = derive()
    printed(session, results)
    if asked.write:
        for path in write(session, results, asked.write):
            print(path)


if __name__ == '__main__':
    main()
