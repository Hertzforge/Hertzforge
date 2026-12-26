"""A test specification derived from made-up field records of the demonstration
box and component, by the operations the Specify workspace runs.

    python examples/specify_barc/derive_specification.py
    python examples/specify_barc/derive_specification.py --guide docs/specify.md
    python examples/specify_barc/derive_specification.py --figures docs/screenshots

Nothing here was measured. The records are the response of the model
`hertzforge.demo.barc` to random forces at its four bottom corners, in two
events of different level, three flights each, from fixed seeds. One flight has
a tenth of a second of lost samples, put there on purpose.

Two specifications are taken from them:

- one control point: Screen, Reduce, Combine, Shape and Margin on the louder
  event, issued as a revision and run again, with a test of equal damage beside
  it for comparison (`one_control`);
- several shakers: the field matrices taken from the gauges to four control
  points, the reference matrix there, and a preview of the lab test
  (`several_shakers`). The model is known here, so what the records hold at the
  control points is known too, and the error the leave-one-out check estimates
  can be set beside the true one.

Every operation runs through `hertzforge.figure.reading_views`, which gives its
parameters the same defaults and checks the app does. `docs/specify.md` quotes
the tables `tables` makes, and `--guide` writes them into it.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import Any

import numpy as np

import hertzforge
from hertzforge.core import screen_record
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, Frf, TimeHistory
from hertzforge.core.profile_shape import steep_segments
from hertzforge.core.transform import matrix_at
from hertzforge.demo import barc
from hertzforge.figure import reading_views, save_views
from hertzforge.service import views as v
from hertzforge.units import si_factor

G = si_factor('g')
SEED = 2026
#: the share of critical damping given to every mode of the model
DAMPING = 0.02
RATE_HZ, SECONDS = 4096.0, 24.0
#: each event: its level over the quieter one in dB, seconds each time, and times
EVENTS = {'Cruise': (0.0, 3600.0, 10), 'Descent': (5.0, 120.0, 10)}
FLIGHTS = 3
#: how flights differ: the level of all the forces, and of each force, dB
SCATTER_DB = (1.0, 1.5)
#: the corner forces under those the demonstration project carries, dB
FORCES_DB = -18.0
#: the samples lost from the second flight of the louder event
LOST = slice(40000, 40400)
FRAME_S = 0.5
TEST_S = 60.0
#: the ratings of a station, made up: what it can reach, move and push with a moving mass on it
STATION = {'acceleration': 1000.0, 'velocity': 1.8, 'stroke': 0.025, 'force': 50e3,
           'force_is': 'rms', 'moving_mass': 60.0}
#: the band the one-control specification is asked over, Hz
BAND_HZ = (20.0, 2000.0)
#: why the profile keeps its steep segments, in the words of the person who accepts them
STEEP_KEPT = ('The limit itself moves this fast, at its peaks near 211 and 596 Hz. A gentler profile '
              'would test further over it.')
#: the exponent on the rms and the Q of the damage test: example values, not a recommendation
EXPONENT, Q = 7.0, 10.0
#: the bands the mode shapes are asked to carry, and the modes used in each
BANDS = '100-230, 230-400, 400-540, 540-800'
NEAREST = 8
ALLOWED_DB = 3.0
LIFE, ONE, OTHER, SEVERAL = 'Service Life', 'Descent Level', 'Cruise Level', 'Descent Matrix'


class Session:
    """A project, and the workspace's operations run on it."""

    def __init__(self) -> None:
        self.project = hertzforge.Project('Specification Example')
        #: the views each operation gave last, by its id
        self.views: dict[str, list[dict[str, Any]]] = {}

    def run(self, op: str, **params: Any) -> list[str]:
        """Run `project.<op>` as the app does; the names of what it made."""
        before = set(self.project)
        self.views[op] = reading_views(f'project.{op}', self.project, **params)
        return sorted(set(self.project) - before)

    def rows(self, op: str) -> dict[str, str]:
        """The label and value of every row the operation's readings gave."""
        return {row['label']: str(row['value']) for view in self.views[op]
                if view['view'] == 'reading' for row in view['rows']}

    def table(self, op: str, title: str) -> list[list[str]]:
        """The rows of the operation's table whose title starts with `title`."""
        return next(view['rows'] for view in self.views[op]
                    if view['view'] == 'table' and view['title'].startswith(title))


def made_up_records(session: Session) -> dict[str, Any]:
    """The mode shapes, the gauges and control points suggested from them, and
    the records of every flight at the gauges. What the records' motion is at the
    control points is returned, not put in the project: the field has no gauge there."""
    shapes = barc.build().eigensolution(maximum_frequency=2000.0)
    shapes.damping[:] = DAMPING
    session.project.add('Mode Shapes', shapes)
    geometry = barc.geometry()
    inches = np.asarray(geometry.node_xyz) / 0.0254

    def nearest(point: Any) -> int:
        return int(geometry.node_id[np.argmin(((inches - np.asarray(point)) ** 2).sum(axis=1))])

    # sixty places a gauge could go, drawn over the box and its component
    places = np.random.default_rng(0).uniform([-3, -3, 0], [3, 5, 3], (60, 3))
    nodes = list(dict.fromkeys(nearest(p) for p in places))
    session.run('choose_gauges_and_controls', shapes='Mode Shapes', gauges=8, controls=4,
                bands=BANDS, rule='nearest', nearest=NEAREST,
                candidates=', '.join(map(str, nodes)))
    chosen = session.rows('choose_gauges_and_controls')
    gauges, controls = ([f'{node.strip()}{axis}+' for node in chosen[label].split(',')
                         for axis in 'XYZ'] for label in ('Field gauges', 'Control points'))
    drives = [f'{nearest(corner)}{axis}' for corner in barc.DRIVES.values()
              for axis in barc.inward(corner)]

    count = int(RATE_HZ * SECONDS)
    modes = np.asarray(shapes.modal_frf(np.fft.rfftfreq(count, 1 / RATE_HZ), power=2)).copy()
    modes[:, 0] = 0.0
    at_drives, at_points = (np.asarray(matrix_at(shapes, dofs).values)
                            for dofs in (drives, gauges + controls))
    rng = np.random.default_rng(SEED)
    truth = {}
    for event, (level_db, _seconds, _times) in EVENTS.items():
        for flight in range(1, FLIGHTS + 1):
            decibels = (FORCES_DB + level_db + rng.normal(0, SCATTER_DB[0])
                        + rng.normal(0, SCATTER_DB[1], len(drives)))
            density = barc.FORCE_LEVEL * barc.LBF ** 2 * 10 ** (decibels / 10)
            size = (len(drives), modes.shape[1])
            force = (np.sqrt(density * RATE_HZ * count / 4)[:, None]
                     * (rng.normal(size=size) + 1j * rng.normal(size=size)))
            motion = np.fft.irfft(at_points @ (modes * (at_drives.T @ force)), n=count, axis=1)
            motion += rng.normal(0, 1e-4 * G, motion.shape)
            name = f'{event} {flight}'
            truth[name] = _history(motion[len(gauges):], controls)
            if name == 'Descent 2':
                motion[:len(gauges), LOST] = np.nan
            session.project.add(name, _history(motion[:len(gauges)], gauges))
    return {'shapes': shapes, 'gauges': gauges, 'controls': controls, 'nearest': nearest,
            'truth': truth}


def _history(motion: np.ndarray, dofs: list[str]) -> TimeHistory:
    history = TimeHistory(np.arange(motion.shape[1]) / RATE_HZ, motion.copy(), response_dof=dofs,
                          ordinate_dim='acceleration')
    history.source = SIM
    return history


def service_life(session: Session) -> None:
    """The two events, how long each lasts, and the flights recorded in each."""
    session.run('new_environment', name=LIFE)
    for event, (_level, seconds, times) in EVENTS.items():
        session.run('add_environment_event', environment=LIFE, event=event, kind='random',
                    duration_s=seconds, occurrences=times)
        for flight in range(1, FLIGHTS + 1):
            session.run('add_environment_source', environment=LIFE, event=event,
                        source=f'{event} {flight}', source_class='field')


def screened(session: Session, derivation: str) -> list[list[str]]:
    """Screen an event's records and leave what waits for a person as it is:
    these records are known to be steady and Gaussian, because they were made so."""
    out = []
    for name in session.run('screen_data', derivation=derivation):
        held = screen_record.screen_of(session.project[name])
        found = [(k + 1, screen_record.finding_of(entry), entry['action'])
                 for k, entry in enumerate(held['findings'])]
        waiting = [k for k, finding, action in found if finding.person_only and not action]
        kinds = [finding.title for k, finding, _action in found if k in waiting]
        lost = {channel for _k, finding, _action in found if not finding.person_only
                for channel in finding.channels or ()}
        out.append([name, str(len(lost)), ', '.join(sorted(set(kinds))) or 'None', str(len(waiting))])
        if waiting:
            session.run('apply_finding_action', data=name, action='keep', derivation=derivation,
                        findings=', '.join(map(str, waiting)))
    return out


def one_control(session: Session, gauge: str, record: int) -> dict[str, Any]:
    """The louder event's specification at one channel, issued and run again."""
    out: dict[str, Any] = {'gauge': gauge}
    for event, name in (('Cruise', OTHER), ('Descent', ONE)):
        session.run('start_derivation', environment=LIFE, event=event, name=name)
        found = screened(session, name)
        spectra = session.run('reduce_data', derivation=name, spectrum='density', frame_s=FRAME_S)
        out[event] = {'screen': found, 'spectra': spectra,
                      'reduced': session.table('reduce_data', 'Reduced')}
    banded = []
    for name in out['Descent']['spectra']:
        # 1/6 octave bands of the control channel
        banded += session.run('octave_bands', derivation=ONE, spectrum=name, records=str(record),
                              per_octave=6, keep=True)
    (limit,) = session.run('combine_sources', derivation=ONE, source=banded[0],
                           more='\n'.join(banded[1:]), statistic='P95/50', keep=True)
    out['combine'] = session.rows('combine_sources')
    # the records' lines run past the band the test is asked over, but the last band they fill
    # whole is centered under its end: the level there is held flat to it, and the record says so
    (profile,) = session.run('shape_profile', max_breakpoints=12, derivation=ONE, limit=limit, shape='lines',
                             low=BAND_HZ[0], high=BAND_HZ[1], hold_ends=True, keep=True)
    out['shape'] = session.rows('shape_profile')
    # its steep segments are a finding to look at: a person looks, and says why they stay
    session.run('open_findings', derivation=ONE)
    out['before'] = session.rows('open_findings')
    out['steep'] = [row for row in session.table('open_findings', 'Open findings')
                    if 'steeper than wanted' in row[2]]
    for row in out['steep']:
        session.run('accept_derivation_finding', derivation=ONE, finding=row[2],
                    by='Example Analyst', text=STEEP_KEPT)
    (final,) = session.run('add_margin', derivation=ONE, specification=profile,
                           preset='nasa_protoflight', reason='An example of a protoflight margin')
    out['margin'] = session.rows('add_margin')
    # whether a station can run it: an example of a shaker's ratings, and of no one shaker
    session.run('check_feasibility', derivation=ONE, specification=final, **STATION)
    out['check'] = session.rows('check_feasibility')
    session.run('open_findings', derivation=ONE)
    out['after'] = session.rows('open_findings')
    session.run('issue_derivation', with_open=True, derivation=ONE, specification=final, by='Example Analyst')
    session.run('replay_derivation', derivation=ONE)
    out['replay'] = session.rows('replay_derivation')
    out |= {'banded': banded, 'limit': limit, 'profile': profile, 'final': final}

    session.run('suggest_test_track', environment=LIFE, event='Descent', test_duration=TEST_S)
    spectra = [out[event]['spectra'][0] for event in EVENTS]
    session.run('damage_test', derivation=OTHER, test_duration=TEST_S, allowed_db=ALLOWED_DB, b=EXPONENT, q=Q,
                basis='Example values, not a recommendation', events='\n'.join(EVENTS),
                spectra='\n'.join(spectra), records='\n'.join([str(record)] * 2),
                low=BAND_HZ[0], high=BAND_HZ[1])
    return out


def several_shakers(session: Session, made: dict[str, Any]) -> dict[str, Any]:
    """The same event for several shakers: gauges to control points, then the reference."""
    project = session.project
    out: dict[str, Any] = {}
    session.run('start_derivation', environment=LIFE, event='Descent', name=SEVERAL)
    screened(session, SEVERAL)
    matrices = session.run('reduce_data', derivation=SEVERAL, spectrum='matrix', frame_s=FRAME_S)
    nodes = ', '.join(dict.fromkeys(re.match(r'\d+', dof)[0] for dof in made['controls']))
    mapped, checks, true_db = [], [], []
    for flight, name in enumerate(matrices, start=1):
        mapped += session.run('expand_field', derivation=SEVERAL, source=name, shapes='Mode Shapes',
                              controls=nodes, bands=BANDS, rule='nearest', nearest=NEAREST,
                              allowed_db=ALLOWED_DB)
        checks.append(session.table('expand_field', 'Leave-one-out check'))
        true_db.append(true_error(project[mapped[-1]], made['truth'][f'Descent {flight}']))
        out.setdefault('model', session.rows('expand_field'))
    out |= {'checks': checks, 'true_db': true_db, 'mapped': mapped}
    seconds, times = EVENTS['Descent'][1:]
    (reference,) = session.run(
        'derive_reference_matrix', derivation=SEVERAL, source=mapped[0], more='\n'.join(mapped[1:]),
        exponent=EXPONENT,
        service_seconds=seconds * times, test_seconds=TEST_S, margin_db=3.0)
    out['findings'] = session.table('derive_reference_matrix', 'Findings')
    out['zeroed'] = sum(len(each['details']['pairs']) for entry in project[SEVERAL].steps[-1]['quality']
                        for each in entry.get('findings', ()) if each['kind'] == 'pair_zeroed')
    out['reference'] = reference

    # the lab drives at the middle of the box's sides, not where the field's forces are
    lab = [f"{made['nearest'](place)}{axis}+"
           for place in ((-3, 0, 0), (3, 0, 0), (0, -3, 3), (0, -3, 0)) for axis in 'XYZ']
    points = made['gauges'] + made['controls']
    pairs = [(a, b) for a in points for b in lab]
    lines = np.arange(0.0, 1001.0, 1 / FRAME_S)
    frfs = Frf(lines, made['shapes'].synthesize_frf(
        lines, [a for a, _b in pairs], [b for _a, b in pairs], power=2),
        response_dof=[a for a, _b in pairs], reference_dof=[b for _a, b in pairs],
        ordinate_dim=['acceleration/force'] * len(pairs))
    frfs.source = SIM
    project.add('Lab FRFs', frfs)
    session.run('preview_lab_test', target=mapped[0], frfs='Lab FRFs', field=matrices[0])
    return out


def _densities(history: TimeHistory) -> Any:
    """The densities of a record, averaged as the workspace averaged the field's."""
    return history.compute_psds(Averaging(int(FRAME_S * RATE_HZ), overlap=0.5, window='hann',
                                          frames=int(2 * SECONDS / FRAME_S) - 1))


def true_error(mapped: Any, history: TimeHistory) -> list[tuple[str, float, float]]:
    """For each band the model was used in: the largest rms error in dB at any control
    channel, and the mean over them, against the motion the records were made with."""
    truth = _densities(history)
    lines = np.asarray(mapped.abscissa)
    own = {a: k for k, (a, b) in enumerate(zip(mapped.response_dof, mapped.reference_dof,
                                               strict=True)) if a == b}
    out = []
    for band in BANDS.split(','):
        low, high = map(float, band.split('-'))
        if high > lines[-1] + 1 / FRAME_S:
            continue
        inside = (lines >= low) & (lines < high)
        at = np.searchsorted(truth.abscissa, lines[inside])
        errors = [np.sqrt(np.mean((10 * np.log10(np.abs(mapped.ordinate[k][inside])
                                                / np.abs(truth.ordinate[row][at]))) ** 2))
                  for row, dof in enumerate(history.response_dof) for k in [own[dof]]]
        out.append((f'{low:g} to {high:g} Hz', float(max(errors)), float(np.mean(errors))))
    return out


def derive() -> tuple[Session, dict[str, Any]]:
    """The whole example: the project, and what each part gave."""
    session = Session()
    made = made_up_records(session)
    service_life(session)
    gauge = next(dof for dof in made['gauges'] if dof.startswith('113Z'))
    return session, {'made': made, 'one': one_control(session, gauge,
                                                      made['gauges'].index(gauge) + 1),
                     'several': several_shakers(session, made)}


def _steepest(profile: Any) -> str:
    """The steepest segment of a profile, with its two breakpoints."""
    low, high, slope = max(steep_segments(profile.abscissa, profile.ordinate[0].real),
                           key=lambda each: abs(each[2]))
    return f'{slope:.1f} dB per octave, from {low:.1f} to {high:.1f} Hz'


def tables(session: Session, results: dict[str, Any]) -> dict[str, str]:
    """The tables the guide quotes, as Markdown, by name."""
    one, several, project = results['one'], results['several'], session.project
    shape, combine = one['shape'], one['combine']
    final = project[one['final']]
    level = final.ordinate[0] / G ** 2
    grid = np.geomspace(*BAND_HZ, 20001)
    held = np.exp(np.interp(np.log(grid), np.log(final.abscissa), np.log(level)))
    rms = float(np.sqrt(np.trapezoid(held, grid)))
    row = [r for r in one['Descent']['reduced'] if r[2] == one['gauge']]
    damage = session.rows('damage_test')
    findings = several['findings']
    drives = []
    asked = session.table('preview_lab_test', 'Drives')
    for method, _largest, _over, within in session.table('preview_lab_test', 'Methods'):
        worst = max((r for r in session.table('preview_lab_test', 'Error by gauge')
                     if r[0] == method and r[2] == 'Not controlled'), key=lambda r: float(r[3]))
        largest = max(float(row[2].split()[0].replace(',', '')) for row in asked if row[0] == method)
        drives.append((method, f'{largest:.2g}' if largest < 100 else f'{largest:.0f}',
                       within.split('not controlled ')[1], f'{worst[3]} at {worst[1]}'))
    return {
        'events': _markdown(
            ('Event', 'Level Over Cruise [dB]', 'Each Time [s]', 'Times', 'Total [s]'),
            [(name, f'{db:g}', f'{seconds:g}', times, f'{seconds * times:g}')
             for name, (db, seconds, times) in EVENTS.items()]),
        'screen': _markdown(
            ('Record', 'Channels with Lost Samples', 'Left for a Person', 'How Many'),
            [r for event in EVENTS for r in one[event]['screen']]),
        'reduce': _markdown(
            ('Record', 'Channel', 'Frames Averaged', 'Frames Had Nothing Been Masked',
             'Independent Frames They Are Worth', 'Share Used [%]', 'Left-Out Frames Louder By [dB]'),
            [(r[0], r[2], r[4], r[3], r[5], r[6], r[7] or 'None left out') for r in row]),
        'one': _markdown(('Quantity', 'Value'), [
            ('Limit', combine['Limit']),
            ('Scatter of the records, median', f"{float(combine['Scatter (median)']):.2f} dB"),
            ('Breakpoints', shape['Breakpoints']),
            ('Profile over its limit, at most', f"{float(shape['Most over the limit']):.2f} dB"),
            ('Area the profile adds', f"{float(shape['Area added']):.2f} dB"),
            ('Margin', f"{float(one['margin']['Margin']):g} dB"),
            ('The specification, 20 to 2000 Hz', f'{rms:.2f} g rms'),
            ('Steepest segment', _steepest(project[one['profile']])),
            ('Findings accepted by a person, with a reason',
             len(project[ONE].acceptances)),
            ('Findings open at the issue', one['after']['Open findings']),
            ('Run again', one['replay']['Result'])]),
        'profile': _markdown(('Frequency [Hz]', 'Level [g\u00b2/Hz]'),
                             [(f'{f:.1f}', f'{v:.5f}') for f, v in
                              zip(final.abscissa, level, strict=True)]),
        'damage': _markdown(('Quantity', 'Value'), [
            ('Test', damage['Test']),
            ('Highest test level over service level, on the PSD, cap 4',
             damage['Highest test level over service level, on the PSD, cap 4']),
            ('Test RMS over the loudest event\'s RMS, cap 2',
             damage['Test RMS over the loudest event\'s RMS, cap 2']),
            ('Extreme response over service', damage['Extreme response over service, at most']),
            ('Findings that need a person',
             sum(r[3] == 'Needs a person' for r in session.table('damage_test', 'Findings')))]),
        'check': _markdown(
            ('Band', 'Status', *(f'Flight {k}, Worst Gauge Left Out'
                                 for k in range(1, FLIGHTS + 1)),
             'True Error at the Controls, Worst [dB]'),
            [(band[0], band[1], *(check[k][2] for check in several['checks']),
              f"{max(t[k][1] for t in several['true_db']):.2f}"
              if k < len(several['true_db'][0]) else 'Not used here')
             for k, band in enumerate(several['checks'][0])]),
        'reference': _markdown(('Quantity', 'Value'), [
            ('Model used to', f"{float(several['model']['Model used to']):g} Hz"),
            ('Control channels', len(results['made']['controls'])),
            ('Pairs with lines set to zero', several['zeroed']),
            ('Repair', next(r[2] for r in findings if r[0] == 'Cross terms repaired'
                            and 'cross terms step' in r[1]))]),
        'preview': _markdown(
            ('Method', 'Largest Drive [N rms]', 'Uncontrolled Lines Within 3 dB',
             'Worst Uncontrolled Gauge, Rms Error [dB]'), drives),
    }


def _markdown(heads: Any, rows: Any) -> str:
    return '\n'.join(['| ' + ' | '.join(map(str, line)) + ' |' for line in
                      (heads, ['---'] * len(heads), *rows)])


#: a table of the guide this example writes, between the marks that name it
_BLOCK = re.compile(r'(<!-- example: ([\w-]+) -->\n)(.*?)(<!-- end of example -->)', re.DOTALL)


def quoted(text: str) -> dict[str, str]:
    """The tables a guide quotes from this example, by name."""
    return {name: table.strip() for _mark, name, table, _end in _BLOCK.findall(text)}


def write_guide(path: str | os.PathLike, made: dict[str, str]) -> None:
    """Put the tables into a guide, between the marks that name them."""
    text = Path(path).read_text(encoding='utf-8')
    Path(path).write_text(_BLOCK.sub(lambda m: f'{m[1]}{made[m[2]]}\n{m[4]}', text),
                          encoding='utf-8')


#: the figures, by file name
FIGURES = ('specify-example-profile.png', 'specify-example-damage.png',
           'specify-example-control-point.png')


def write_figures(folder: str | os.PathLike, session: Session, results: dict[str, Any]) -> None:
    """Draw the guide's figures with the app's own viewers; this needs a Chrome or Chromium."""
    folder = Path(folder)
    note = 'Simulated: computed from a model with made-up forces, not measured.'
    look = {'width': 900, 'scale': 1.25}
    one, several = results['one'], results['several']
    # the viewers draw a measured curve solid, a reference dashed and a limit dash-dot-dot, and
    # name each in the legend: one curve of each to a figure, so none is told apart by color alone
    (shaped,) = session.views['shape_profile'][:1]
    *flights, limit, profile = shaped['series']
    highest = {**flights[0], 'name': f"Highest of the three flights, {one['gauge']}",
               'y': np.max([curve['y'] for curve in flights], axis=0)}
    save_views(folder / FIGURES[0], [{**shaped, 'series': [
        highest, {**limit, 'name': 'P95/50 limit'}, {**profile, 'name': 'Profile'}]}],
        height=420, caption=(
        f'{note} The louder event in 1/6 octave bands, the limit over its three flights and the '
        'profile over the limit, over 20 to 2000 Hz, before its margin '
        'was added.'), **look)
    (life,) = session.views['damage_test'][:1]
    cruise, descent, test = life['series']
    save_views(folder / FIGURES[1], [{**life, 'series': [
        cruise, {**descent, 'role': 'limit'}, {**test, 'name': f'Test, {TEST_S:g} s'}]}],
        height=420, caption=(
        f'{note} Both events, and the test that does the damage of the '
        f'whole life at b = {EXPONENT:g} on the rms and Q = {Q:g}, example values.'), **look)

    mapped = session.project[several['mapped'][0]]
    truth = _densities(results['made']['truth']['Descent 1'])
    own = {a: k for k, (a, b) in enumerate(zip(mapped.response_dof, mapped.reference_dof,
                                               strict=True)) if a == b}
    lines = np.asarray(truth.abscissa)
    inside = (lines >= mapped.abscissa[0]) & (lines <= mapped.abscissa[-1])
    # the control channel the model does worst
    row, dof = max(enumerate(results['made']['controls']), key=lambda each: np.mean(np.log10(
        np.abs(mapped.ordinate[own[each[1]]])
        / np.abs(truth.ordinate[each[0]][np.searchsorted(lines, mapped.abscissa)])) ** 2))
    save_views(folder / FIGURES[2], [v.spectrum(
        f'{dof}: from the gauges and as made', v.axis('Frequency', 'Hz', 'log'),
        v.axis('PSD', 'g\u00b2/Hz', 'log'),
        [v.series(f'{dof}, as the record was made', 'measured', lines[inside],
                  truth.ordinate[row][inside] / G ** 2),
         v.series(f'{dof}, from the field gauges through the mode shapes', 'reference',
                  mapped.abscissa, np.abs(mapped.ordinate[own[dof]]) / G ** 2)])],
        height=420, caption=(
        f'{note} One flight of the louder event at the control channel the model does '
        'worst; the field had no gauge there.'), **look)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--guide', help='write the tables into this guide')
    parser.add_argument('--figures', help='draw the figures into this folder')
    parser.add_argument('--project', help='save the project here, to open in the app')
    asked = parser.parse_args()
    session, results = derive()
    made = tables(session, results)
    for name, table in made.items():
        print(f'\n{name}\n{table}')
    if asked.guide:
        write_guide(asked.guide, made)
    if asked.figures:
        write_figures(asked.figures, session, results)
    if asked.project:
        session.project.save(asked.project)


if __name__ == '__main__':
    main()
