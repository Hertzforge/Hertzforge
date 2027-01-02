"""Every kind of specification derived from its sources to its issue through the served interface,
as a client on the socket does it: a project file opened, each stage's operation run by its id,
what a person must settle accepted by name, the revision issued, its seed read, its derivation
replayed, and its report and one-page sheet written.

Every record is synthetic. The projects are small, so a walk is seconds long, and each reads what
it checks from the answers: the tables a screen shows, the project file it saves, and the HTML of
the report."""

from __future__ import annotations

import asyncio
import copy
import re
import shutil
import sys
import threading

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.client import ServiceError, SyncClient
from hertzforge.core import table_coordinates as tc
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import HARDWARE, SIM, Psd, TimeHistory
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.shocks import Shock
from hertzforge.core.tailoring import TailoringPolicy
from hertzforge.core.transform import matrix_at
from hertzforge.demo import barc
from hertzforge.io import reference_convert
from hertzforge.io.spectrum_tables import srs_from_text
from hertzforge.service.agent_listener import for_service
from hertzforge.service.server import Service, start

from .test_agent_seat import Held, certificates, seat  # noqa: F401
from .test_specify_mimo import psd_of
from .test_specify_tailor import article

PERSON = 'A. Person'
STAGES = ('Sources', 'Screen', 'Reduce', 'Combine', 'Shape', 'Margin and duration',
          'Check and issue')


class Served:
    """The analysis service on a socket of its own, in a thread."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.service = Service()
        self.server = self.run(start(self.service, '127.0.0.1', 0))
        self.url = f'ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}'

    def run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(60)

    def close(self) -> None:
        async def stop():
            self.server.close()
            await self.server.wait_closed()
        self.run(stop())
        self.service.close()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


def tables(views):
    """Every table of an answer: its rows by heading, by the table's title."""
    return {view['title']: [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]
            for view in views if view['view'] == 'table'}


def said(views):
    """Every line of the readings of an answer, by its label."""
    return {row['label']: row for view in views if view['view'] == 'reading'
            for row in view['rows']}


#: how the finding starts that is there until a check is made or it is accepted by name
UNCHECKED = 'No check was made of '


class Walk:
    """One client deriving one specification: `do` runs a step of the derivation, `look` an
    operation that is none."""

    def __init__(self, client, folder, record='Record', life='Life') -> None:
        self.client, self.folder, self.record, self.life = client, folder, record, life
        self.objects: list[str] = []

    def open(self, project=None) -> Walk:
        path = str(self.folder / 'project.hforge')
        if project is not None:
            project.save(path)
        self.objects = self.names(self.client.call('project.open', {'path': path})['project'])
        return self

    @staticmethod
    def names(summary):
        return [each['name'] for each in summary['objects']]

    def look(self, op, **params):
        return self.answer(op, params)['views']

    def answer(self, op, params):
        out = self.client.call('op.run', {'op': f'project.{op}', 'params': params})
        if out.get('project'):
            self.objects = self.names(out['project'])
        return out

    def do(self, op, **params):
        """What a step made, by name, and its views."""
        before = set(self.objects)
        out = self.answer(op, {'derivation': self.record, **params})
        made = [name for name in self.objects if name not in before]
        return (made[0] if len(made) == 1 else made), out['views']

    def begin(self, kind, sources, *, event='Event', duration_s=60.0, occurrences=1, life=True,
              start=True):
        """The service life, its event and the event's sources, and a derivation begun."""
        if life:
            self.look('new_environment', name=self.life)
        self.look('add_environment_event', environment=self.life, event=event, kind=kind,
                  duration_s=duration_s, occurrences=occurrences)
        for source, how in sources.items():
            self.look('add_environment_source', environment=self.life, event=event,
                      source=source, **how)
        if start:
            self.look('start_derivation', environment=self.life, event=event, name=self.record)

    def stages(self):
        return tables(self.look('derivation_stages', derivation=self.record))

    def open_findings(self, matters=None):
        rows = tables(self.look('open_findings', derivation=self.record))['Open findings']
        return [row for row in rows if matters in (None, row['Matters'])
                and not row['Finding'].startswith(UNCHECKED)]

    def accept_no_check(self):
        """Issue without a check, by name: what a walk is of is the derivation."""
        rows = tables(self.look('open_findings', derivation=self.record))['Open findings']
        for row in rows:
            if row['Finding'].startswith(UNCHECKED):
                self.accept(row['Finding'])

    def accept(self, name, text='Looked at, and right for this article.'):
        self.look('accept_derivation_finding', derivation=self.record, finding=name, by=PERSON,
                  text=text)

    def issue(self, specification, **params):
        self.accept_no_check()
        return self.look('issue_derivation', with_open=True, derivation=self.record,
                         specification=specification, by=PERSON, **params)

    def replayed(self):
        return said(self.look('replay_derivation', derivation=self.record))['Result']

    def change(self, source):
        """The project saved, one sample of a source raised in its file, and the file opened."""
        path = str(self.folder / 'changed.hforge')
        self.client.call('project.save', {'path': path})
        project = Project.open(path)
        held = project[source]
        held.ordinate[0, held.ordinate.shape[1] // 3] *= 1.5
        return self.open(project)

    def report(self):
        name = self.client.call('report.generate', {'template': 'specify', 'name': 'Report'})[
            'name']
        return self.client.call('report.render', {'name': name})['html']


# ---- the synthetic records ------------------------------------------------------------------

RATE = 2048.0


def shaped_noise(seed, level=1.0, seconds=40.0):
    """Gaussian noise about one resonance at 180 Hz over a flat floor, `level` its rms in g."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    f = np.fft.rfftfreq(n, 1.0 / RATE)
    gain = np.sqrt(1.0 + 8.0 / (1.0 + ((f - 180.0) / 25.0) ** 2)) * (f > 10.0) * (f < 900.0)
    x = np.fft.irfft(np.fft.rfft(rng.standard_normal(n)) * gain, n)
    return x * level * 9.80665 / x.std()


def history(rows, label=HARDWARE, rate=RATE, dofs=None, keep=None, comment=None):
    rows = np.atleast_2d(rows)
    t = np.arange(rows.shape[1]) / rate
    if keep is not None:
        t, rows = t[keep], rows[:, keep]
    made = TimeHistory(t, rows, response_dof=dofs or [f'{k + 1}Z+' for k in range(len(rows))],
                       ordinate_dim=['acceleration'] * len(rows),
                       ordinate_unit=['m/s**2'] * len(rows))
    made.source = label
    return made


def flights():
    """Two flights and a model's prediction, one flight with samples lost and a stretch that ran
    into the end of its range, the other with a spike."""
    p = Project('Random')
    x = shaped_noise(1)
    x[int(32 * RATE)] = 90.0
    p.add('Flight 1', history(x))
    x = shaped_noise(2, 1.3)
    at = slice(int(20 * RATE), int(22 * RATE))
    x[at] *= 3.0
    x = np.clip(x, -70.0, 70.0)
    keep = np.ones(x.size, bool)
    keep[int(8 * RATE):int(8.5 * RATE)] = False
    p.add('Flight 2', history(x, keep=keep))
    p.add('Model', history(shaped_noise(3, 0.9), SIM))
    return p


def finish(walk, specification, source, *, seed, form, sheet=()):
    """What every issued derivation is held to: the revision is in the project under its name and
    in the environment's table, every stage is done, its seed is offered by the module it is for,
    it replays, its report opens with its sheet, and a changed source is found out."""
    held = walk.stages()
    states = {row['Stage']: row['State'] for row in held['Stages']}
    assert tuple(states) == STAGES and not held['Waiting for a person']
    assert states['Check and issue'] == 'Done'
    plan = tables(walk.look('plan_specifications', environment=walk.life))
    row = next(row for row in plan[f'Issued from {walk.life}'] if row['Derivation'] == walk.record)
    assert (row['Specification'], row['Revision'], row['Issued by'], row['Now']) == (
        specification, 'A', PERSON, 'As issued')
    planned = next(each for each in plan[f'What {walk.life} issues']
                   if each['Event'] == row['Event'])
    assert planned['Specified as'] == form and 'revision A' in planned['Status']
    with pytest.raises(ServiceError, match='revision A'):
        walk.look('add_derivation_step', derivation=walk.record, stage='shape', operation='late')
    if seed:
        answer = walk.look(f'issue_to_{seed}', specification=specification)
        assert said(answer)['Now']['value'] == 'As issued'
        assert any(title.startswith('What it fills in') and rows
                   for title, rows in tables(answer).items())
    assert walk.replayed()['value'].startswith('Every step gave what was recorded')
    html = walk.report()
    for word in (specification, PERSON, 'Revision A', *sheet):
        assert word in html, word
    walk.change(source)
    assert walk.replayed()['value'] == (
        f'The sources changed since issue: {source} was changed since')
    return html


def chosen(held, step, name):
    """Who chose a value of a step, by the step's number and the value's label."""
    return next(row['Chosen by'] for row in held['Who chose each value']
                if (row['Step'], row['Parameter']) == (str(step), name))


# ---- the walks ------------------------------------------------------------------------------


@pytest.fixture(scope='module')
def served():
    service = Served()
    yield service
    service.close()


@pytest.fixture
def walk(served, tmp_path):
    client = SyncClient(served.url)
    yield Walk(client, tmp_path)
    client.close()


WEIGHED = {'Flight 1': {'source_class': 'field', 'weight': 2.0},
           'Flight 2': {'source_class': 'field'},
           'Model': {'source_class': 'model', 'uncertainty_db': 3.0}}


@pytest.mark.parametrize('renamed', [None, 'Life', 'Model Screened PSDs'])
def test_records_reduced_together_keep_the_weight_and_the_adder_of_their_sources(walk, renamed):
    """One step reads every record of the event, and each spectrum is still its own source's,
    whatever the environment or the spectrum is called since."""
    walk.open(flights()).begin('random', WEIGHED)
    walk.do('screen_data')
    walk.do('apply_finding_action', data='Flight 1 Screened', findings='1,2', action='mask')
    made, _views = walk.do('reduce_data')
    if renamed:
        walk.client.call('project.rename', {'name': renamed, 'to': 'Called Otherwise'})
        made = ['Called Otherwise' if name == renamed else name for name in made]
    _limit, views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                           low=20.0, high=800.0, keep=True)
    notes = str(views)
    assert f'Weighted as the event states: {made[0]} 2' in notes
    assert f'3 dB of uncertainty added to {made[2]}, as the event states' in notes
    assert 'Sources of different classes are combined' in notes


def screened(walk, agent=False):
    """Case (a) from its sources as far as its limit: the records screened, a person's two answers
    given (an agent's are refused, and it goes on without), the spectra made and combined."""
    walk.do('screen_data')
    raised = [row for row in walk.open_findings('Blocks issue') if row['Stage'] == 'Screen'
              and 'An agent chose' not in row['Finding']]
    assert not raised, 'what a screen finds of the data is a caution'

    def cautions():
        return [row['Finding'].split(' (')[0] for row in walk.open_findings('Needs a look')]

    assert sorted(cautions()) == ['Clipping', 'High kurtosis', 'Lost samples', 'Spikes']
    lost = tables(walk.look('screen_findings', data='Flight 2 Screened'))
    assert [(row['What'], row['State']) for row in lost['Found in Flight 2 Screened']] == [
        ('Lost samples', 'In force'), ('Clipping', 'In force')]
    settle = {'data': 'Flight 1 Screened', 'findings': '1,2', 'action': 'mask'}
    if agent:
        with pytest.raises(ServiceError, match="is a person's to settle"):
            walk.do('apply_finding_action', **settle)
    else:
        walk.do('apply_finding_action', **settle)
        assert sorted(cautions()) == ['Clipping', 'Lost samples'], 'what the defaults took out'
        assert not walk.open_findings('Blocks issue')
    made, views = walk.do('reduce_data')
    shares = {row['Record']: float(row['Share used [%]']) for row in tables(views)['Reduced']}
    assert shares['Model Screened'] == 100.0
    assert agent or 90.0 < shares['Flight 1 Screened'] < 100.0
    assert 100.0 > shares['Flight 2 Screened'] > 90.0
    limit, _views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                            statistic='P95/50', low=20.0, high=800.0, keep=True)
    return limit


def test_random_from_three_records_of_two_classes(walk):
    walk.open(flights()).begin('random', WEIGHED, occurrences=10)
    limit = screened(walk)
    # the stretch that clipped was three times as loud, and is in no frame of its flight's average
    screens = [row for row in walk.open_findings() if row['Stage'] == 'Screen']
    low, counted = [row for row in walk.open_findings() if row not in screens]
    assert low['Finding'].startswith('Losses follow the level (Flight 2 Screened')
    assert counted['Finding'].startswith('Fewer records than the limit needs')
    profile, _views = walk.do('shape_profile', limit=limit, max_breakpoints=12, keep=True)
    made, _views = walk.do('add_margin', specification=profile, preset='nasa_acceptance')
    over = [row for row in walk.open_findings() if row['Stage'] == 'Shape']
    for row in (*screens, low, counted, *over):
        assert row['Can be accepted'] == 'Yes'
        walk.accept(row['Finding'])
    missing, = walk.open_findings()
    assert missing['Finding'].startswith('No time on test is set')
    walk.do('set_test_duration', specification=made, preset='nasa_acceptance')
    assert not walk.open_findings()
    walk.issue(made)
    held = walk.stages()
    became = {row['Object']: (row['Of'], row['Step']) for row in held['What each source became']}
    assert became['Flight 1 Screened PSDs'] == ('Flight 1', '3') and limit not in became
    assert chosen(held, 4, 'Limit') == 'PERSON' and chosen(held, 4, 'Coverage') == 'DEFAULT'
    finish(walk, made, 'Flight 1', seed='random', form='A power spectral density',
           sheet=['P95/50', 'Fewer records than the limit needs'])


# ---- random with tones ------------------------------------------------------------------------

G = 9.80665
CLASSES = '101: sine; 406: narrowband'


def with_tones():
    """Two runs of flat noise, each with a sine that moved between them and one narrow band."""
    p = Project('Tones')
    n = int(30 * RATE)
    t, f = np.arange(n) / RATE, np.fft.rfftfreq(n, 1.0 / RATE)
    for k, frequency in enumerate((100.0, 102.0), 1):
        floor = np.random.default_rng(k).standard_normal(n) * np.sqrt(1e-2 * RATE / 2)
        lines = np.fft.rfft(np.random.default_rng(k + 50).standard_normal(n))
        lines[(f < 400.0) | (f > 412.0)] = 0.0
        narrow = np.fft.irfft(lines, n)
        run = history(floor + narrow * np.sqrt(5.0) / narrow.std()
                      + 3.0 * np.sin(2 * np.pi * frequency * t))
        run.averaging = Averaging(2048, 0.5).filled(n, RATE)
        p.add(f'Run {k}', run)
    return p


@pytest.mark.parametrize('classes', [CLASSES, ''], ids=['a_person', 'the_tests'])
def test_random_with_tones_classed_by(walk, classes):
    walk.open(with_tones()).begin('random_and_tones', {
        name: {'source_class': 'field'} for name in ('Run 1', 'Run 2')})
    runs = {'source': 'Run 1', 'more': 'Run 2'}
    _none, views = walk.do('find_tones', **runs)
    assert [row['Class'] for row in tables(views)['Candidates']] == ['sine', 'narrowband']
    assert not walk.open_findings('Blocks issue')
    assumed, = walk.open_findings()
    assert assumed['Finding'].startswith('Class of a tone assumed from its tests')
    if classes:
        walk.do('find_tones', classes=classes, **runs)
        assert not walk.open_findings()
    floors, _views = walk.do('lift_tones', classes=classes, **runs)
    assert floors == ['Run 1 Floor', 'Run 2 Floor', 'Tones of Run 1', 'Narrowbands of Run 1']
    limit, _views = walk.do('combine_sources', source=floors[0], more=floors[1],
                            statistic='envelope', low=20.0, high=900.0, keep=True)
    for row in walk.open_findings():
        walk.accept(row['Finding'])
    shaped, _views = walk.do('shape_profile', limit=limit, max_breakpoints=4, keep=True)
    mixed, _views = walk.do('mixed_specification', floor=shaped, tones=floors[2],
                            narrowbands=floors[3])
    assert mixed == ['Mixed Specification', 'Mixed Specification Sines']
    raised, _views = walk.do('margin_on_tones', floor=mixed[0], tones=mixed[1], margin_db=3.0)
    assert not walk.open_findings('Blocks issue')
    walk.issue(raised[0])
    held = walk.stages()
    if classes:
        assert chosen(held, 2, 'Classes ("142.3: sine; 310: narrowband")') == 'PERSON'
    seeded = walk.client.call('project.seed', {'name': raised[0], 'module': 'mixed',
                                               'tones': raised[1]})
    parts = next(each['value'] for each in seeded['sets'] if each['path'] == 'parts')
    assert [each['kind'] for each in parts] == ['floor', 'tone', 'narrowband']
    assert parts[1]['amplitude_g'] == pytest.approx(3.0 / G * 10 ** 0.15, rel=0.03)
    finish(walk, raised[0], 'Run 2', seed='mixed', form='Tones beside a power spectral density floor',
           sheet=['sine', 'narrowband', *([] if classes else [
               'Class of a tone assumed from its tests', 'taken as a sine: all its tests say so',
               'suggestion'])])


# ---- shock --------------------------------------------------------------------------------------

DROPS = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'low': 25.0, 'high': 2000.0}


def ring(peak, at, size=30720, rate=20480.0, f=200.0):
    """A decaying ring that leaves no velocity behind."""
    t = np.arange(size) / rate - at
    s = 2 * np.pi * f * np.maximum(t, 0.0)
    a = np.gradient((1 - np.exp(-s)) * np.exp(-0.05 * s) * np.sin(s), 1 / rate)
    return a * peak / np.abs(a).max()


def drops(table):
    """Two records of two marked events, one of the four clipped, and levels typed from an old
    report beside them when asked."""
    p = Project('Shock')
    for k, (name, level) in enumerate((('Drop A', 1.0), ('Drop B', 1.3))):
        x = (np.random.default_rng(k).standard_normal(30720) * 0.002
             + ring(100 * level, 0.25) + ring(90 * level, 1.0)) * G
        if not k:
            x[5120:10240] = np.clip(x[5120:10240], -70 * G, 70 * G)
        p.add(name, history(x, rate=20480.0))
        p[name].shocks = (Shock(0.2, 0.3), Shock(0.95, 0.3))
    if table:
        p.add('Old Levels', srs_from_text('Frequency (Hz), SRS (g)\n25, 10\n200, 260\n2100, 260',
                                          dof='1Z+', q=10.0))
    return p


@pytest.mark.parametrize('table', [False, True])
def test_shock_from_four_events_one_left_out(walk, table):
    sources = {name: {'source_class': 'field'} for name in ('Drop A', 'Drop B')}
    if table:
        sources['Old Levels'] = {'source_class': 'table'}
    walk.open(drops(table)).begin('shock', sources, duration_s=0.02, occurrences=3)
    _none, views = walk.do('screen_shocks', **DROPS)
    assert said(views)['Rejected']['value'] == '1 of 4 records'
    raised = walk.open_findings('Blocks issue')
    assert raised and all('Drop A event 1' in row['Finding'] for row in raised)
    walk.do('reduce_shocks', **DROPS)
    limit, views = walk.do('limit_shocks', **DROPS, reject='Drop A event 1, 1Z+',
                           statistic='mean_k', k=1.0, floor='SMC-S-016',
                           table='Old Levels' if table else '')
    assert said(views)['Floor of SMC-S-016']['value'].startswith('governs')
    assert f'over {4 if table else 3} records' in said(views)['Limit']['value']
    assert not walk.open_findings('Blocks issue')
    shaped, _views = walk.do('shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+')
    made, _views = walk.do('margin_shock', specification=shaped, margin_db=3.0)
    pulse, views = walk.do('synthesize_shock_pulse', specification=made, hold_duration=True)
    assert said(views)['Effective duration TE']['status'] == 'pass'
    assert pulse == f'{made} pulse'
    for row in walk.open_findings('Blocks issue') + walk.open_findings('Needs a look'):
        walk.accept(row['Finding'])
    walk.issue(made)
    finish(walk, made, 'Drop B', seed='srs', form='A shock response spectrum', sheet=['SMC-S-016', 'Flat top'])


# ---- replication --------------------------------------------------------------------------------


def test_replication_of_one_record_that_is_not_gaussian(walk):
    p = Project('Replication')
    t = np.arange(int(30 * RATE)) / RATE
    p.add('Run', history(np.random.default_rng(11).standard_normal(t.size) * 3.0
                         * (1.0 + 4.0 * (np.sin(np.pi * t) > 0.9))))
    walk.open(p).begin('replication', {'Run': {'source_class': 'field'}}, duration_s=30.0)
    walk.do('screen_data')
    # the bursts are the environment and are played as they are: said, and nothing to settle
    assert any(row['Finding'].startswith('High kurtosis') for row in walk.open_findings('Note'))
    assert not any(row['Finding'].startswith('High kurtosis')
                   for row in walk.open_findings('Blocks issue'))
    edges = walk.open_findings('Needs a look')
    assert edges, 'their steep edges read as spikes'
    for row in edges:
        number = re.search(r'finding (\d+) of', str(row))
        walk.do('apply_finding_action', data='Run Screened', findings=number[1], action='keep')
    assert not walk.open_findings('Needs a look') and not walk.open_findings('Blocks issue')
    made, views = walk.do('replication_reference', source='Run Screened', trim='2-12',
                          taper_s=1.0, high_pass=10.0, at_rest=True)
    was, now = (float(each) for each in re.findall(
        r'[\d.]+', said(views)['Kurtosis, 1Z+, 3 for Gaussian']['value']))
    assert was > 9.0 and now > 9.0
    walk.issue(made)
    offered = walk.client.call('project.seeds', {'module': 'twr'})['seeds']
    assert made in [each['name'] for each in offered]
    assert walk.client.call('project.seed', {'name': made, 'module': 'twr'})['imports']
    finish(walk, made, 'Run', seed='', form='A time history to replicate')


# ---- a mission ----------------------------------------------------------------------------------

#: event: (the record's level, the share of it that is on, seconds, occurrences)
MISSION = {'Climb': (2.0, 1.0, 30.0, 20), 'Buffet': (1.5, 0.1, 10.0, 5),
           'Cruise': (1.0, 1.0, 600.0, 10)}
DAMAGE = {'q': 10.0, 'basis': 'a stated value', 'per_octave': 3}


def mission(walk, between=0.0):
    """Three events of a life, one of them bursts with `between` of their level between them, their
    records screened and reduced together."""
    p = Project('Mission')
    for k, (event, (level, on, _seconds, _times)) in enumerate(MISSION.items()):
        x = shaped_noise(k, level, 30.0)
        x[int(on * x.size):] *= between
        p.add(f'{event} Run', history(x))
    walk.open(p)
    for event, (_level, _on, seconds, times) in MISSION.items():
        walk.begin('random', {f'{event} Run': {'source_class': 'field'}}, event=event,
                   duration_s=seconds, occurrences=times, life=event == 'Climb',
                   start=event == 'Cruise')
    runs = [f'{event} Run' for event in MISSION]
    copies, _views = walk.do('screen_data', source=runs[0], more='\n'.join(runs[1:]))
    made, _views = walk.do('reduce_data', source=copies[0], more='\n'.join(copies[1:]))
    return {'events': '\n'.join(MISSION), 'spectra': '\n'.join(made), 'low': 20.0,
            'high': 800.0, 'b': 6.0, **DAMAGE}


def test_a_mission_of_equal_damage_with_one_event_held_out(walk):
    # quiet and not silent: Screen Data masks a run of zeros, and what it masks is not read
    life = mission(walk, between=0.01)
    _none, views = walk.do('life_damage', keep=True, **life)
    rows = {row['Event']: row for row in tables(views)['Events of the Life']}
    assert {event: row['In the Damage'] for event, row in rows.items()} == {
        'Climb': 'In', 'Buffet': 'Held out', 'Cruise': 'In'}, 'each has its own record\'s kurtosis'
    assert [rows[event]['Total [s]'] for event in MISSION] == ['600', '50', '6000']
    test, _views = walk.do('damage_test', keep=True, test_duration=3000.0, allowed_db=12.0,
                           **life)
    rule = {'exponent': 6.0, 'convention': 'rms_exponent', 'allowed_db': 12.0, **DAMAGE}
    shorter, views = walk.do('compress_test', keep=True, source=test, test_duration=1500.0,
                             **rule)
    assert said(views)['Test']['value'] == '25 min for 50 min'
    assert all(row['status'] == 'pass' for label, row in said(views).items()
               if label.startswith(('Test level over what', 'Extreme response over service'))), 'inside its caps'
    made, _views = walk.do('damage_test_margin', keep=True, source=shorter,
                           preset='nasa_protoflight')
    for row in walk.open_findings():
        walk.accept(row['Finding'])
    walk.issue(made)
    finish(walk, made, 'Climb Run', seed='random', form='A power spectral density',
           sheet=['Buffet', 'Event held out of the Gaussian test'])


# ---- several shakers ----------------------------------------------------------------------------

ANNEX = {'exponent': 7.0, 'service_seconds': 600.0, 'test_seconds': 300.0, 'margin_db': 0.0}
#: the least gauges that resolve a rigid motion, at three corners of the demonstration model's foot
SIX = ['1X+', '1Y+', '1Z+', '13Y+', '13Z+', '79Y+']
POINT = (0.0, -0.073, 0.0381)


@pytest.fixture(scope='module')
def demonstration():
    return barc.project(0.5, solved=True)


def test_several_shakers_from_records_to_the_reference_folder(walk, demonstration, tmp_path):
    model = demonstration['BARC']
    at = dict(zip(model.node_id.tolist(), model.node_xyz, strict=True))
    fit = tc.RigidGeometry(tuple(tc.Sensor(
        dof, tuple(at[int(dof[:-2])]), tuple(np.eye(3)['XYZ'.index(dof[-2])])) for dof in SIX),
        POINT, 'g', 'm').kinematic_matrix()
    p = Project('Several Shakers')
    p.add('BARC', model)
    for k in range(2):
        moved = np.array([shaped_noise(10 * k + j, level)
                          for j, level in enumerate((1.0, 1.0, 1.5, 0.1, 0.1, 0.1))])
        moved[1] += 0.4 * moved[0]
        moved = fit @ moved
        moved += np.random.default_rng(k + 90).standard_normal(moved.shape) * 0.05
        p.add(f'Run {k + 1}', history(moved, dofs=SIX))
    walk.open(p).begin('random', {f'Run {k}': {'source_class': 'field'} for k in (1, 2)},
                       occurrences=10)
    walk.do('screen_data')
    assert not walk.open_findings()
    made, _views = walk.do('reduce_data', spectrum='matrix')
    runs = {'source': made[0], 'more': made[1], 'low': 20.0, 'high': 800.0, **ANNEX}
    matrix, views = walk.do('derive_reference_matrix', **runs)
    assert 'MIL-STD-810H Method 527.2 Annex E' in said(views)['Method']['value']
    table, views = walk.do('derive_table_reference', geometry='BARC',
                           reference_point=', '.join(f'{x:g} m' for x in POINT), states='3dof',
                           state_rx='limited', **runs)
    states = {row['Motion']: row['State'] for row in tables(views)['Motions']}
    assert states == {'X': 'Specified', 'Y': 'Specified', 'Z': 'Specified', 'RX': 'Limited',
                      'RY': 'Free', 'RZ': 'Free'}
    raised = {row['Finding'].split(' (')[0] for row in walk.open_findings('Blocks issue')}
    assert raised == {'Rigid fit nothing checks', 'Limited motion held only if asked'}
    with pytest.raises(ServiceError, match='refused'):
        walk.issue(table)
    for row in walk.open_findings('Blocks issue'):
        walk.accept(row['Finding'])
    walk.issue(table)
    folder = tmp_path / 'reference'
    walk.look('write_reference_folder', derivation=walk.record, specification=table,
              folder=str(folder))
    back = reference_convert.read(folder)
    assert tuple(back.response_transformation.row_labels) == ('X', 'Y', 'Z')
    assert tuple(back.response_transformation.col_labels) == tuple(SIX)
    assert (folder / 'table_coordinates.json').is_file(), 'the limited motion, beside it'
    seeded = walk.client.call('project.seed', {'name': table, 'module': 'mimo_random'})
    held = next(each['value'] for each in seeded['sets'] if each['path'] == 'reference')
    lines = np.round(np.asarray(held['freqs_hz']) / back.df_hz).astype(int)
    upper = np.triu_indices(3)
    np.testing.assert_allclose(
        np.ravel(held['re']) + 1j * np.ravel(held['im']),
        back.sdm[lines][:, upper[0], upper[1]].ravel(), rtol=1e-9)
    finish(walk, table, 'Run 2', seed='mimo_random', form='A spectral density matrix',
           sheet=[matrix, 'Limited motion held only if asked', 'Annex E'])


def test_a_field_mapped_to_control_points_keeps_its_leave_one_out_check(walk, demonstration):
    model, shapes = demonstration['BARC'], copy.deepcopy(demonstration['BARC Modes'])
    shapes.damping[:] = 0.02
    ids = model.node_id.tolist()
    f = np.arange(100.0, 1001.0, 10.0)
    forces = [f'{ids[k]}{axis}+' for k, axis in ((5, 'Y'), (60, 'X'), (111, 'Z'), (222, 'Y'),
                                                 (333, 'X'), (400, 'Y'))]
    n = len(forces)
    psd = Psd(f, np.array([np.full(f.size, float(i == j)) for i in range(n) for j in range(n)]),
              response_dof=[a for a in forces for _b in forces],
              reference_dof=[b for _a in forces for b in forces],
              ordinate_dim='force**2/frequency')
    modal = np.asarray(modal_response_density(psd, shapes).ordinate).T
    modal = modal.reshape(f.size, shapes.num_shapes, shapes.num_shapes)
    gauges = [f'{ids[k]}{axis}+' for k in np.linspace(0, len(ids) - 1, 12).astype(int)
              for axis in 'XYZ']
    phi = matrix_at(shapes, gauges).values
    p = Project('Field')
    for name, obj in (('BARC', model), ('BARC Modes', shapes),
                      ('Field', psd_of(f, phi @ modal @ phi.T / G ** 2, gauges))):
        p.add(name, obj)
    walk.open(p).begin('random', {'Field': {'source_class': 'field'}})
    mapped, views = walk.do('expand_field', source='Field', shapes='BARC Modes',
                            controls=f'{ids[30]}, {ids[200]}', allowed_db=3.0,
                            bands='100-500, 500-1000', rule='nearest', nearest=10)
    status = {row['Band']: row['Status'] for row in tables(views)['Leave-one-out check']}
    assert status == {'100 to 500 Hz': 'Pass', '500 to 1000 Hz': 'Fail'}
    made, _views = walk.do('derive_reference_matrix', source=mapped, averages='200', high=490.0,
                           **ANNEX)
    held = [row['Finding'] for row in walk.open_findings()]
    assert any(each.startswith('Model fails its check (Field)') for each in held)
    for row in walk.open_findings('Blocks issue'):
        walk.accept(row['Finding'])
    walk.issue(made)
    finish(walk, made, 'Field', seed='mimo_random', form='A spectral density matrix',
           sheet=['Model fails its check', 'BARC Modes', 'prediction'])


# ---- tailoring ----------------------------------------------------------------------------------


def test_a_tailoring_of_an_issued_specification_is_a_new_revision(walk):
    """The whole pass runs on what was issued and leaves it as it was."""
    p = Project('Tailoring')
    f = np.arange(20.0, 1901.0, 5.0)
    for k, level in enumerate((0.010, 0.012), 1):
        flown = Psd(f, [level * G ** 2 * np.ones(f.size)], response_dof=['101Z+'],
                    ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
        flown.source = HARDWARE
        p.add(f'Flight {k}', flown)
    p.add('Bracket', article())
    p.add('Policy', TailoringPolicy(PERSON, 30.0, 1.0, 2, [(20.0, 100.0)]))
    walk.open(p).begin('random', {f'Flight {k}': {'source_class': 'field'} for k in (1, 2)},
                       occurrences=10)
    made, _views = walk.do('derive_specification', source='Flight 1', more='Flight 2')
    for row in walk.open_findings('Blocks issue'):
        walk.accept(row['Finding'])
    walk.issue(made)
    before = set(walk.objects)
    walk.look('tailor_specification', derivation=walk.record, article_model='Bracket',
              limits='102Z+: 1.0')
    new = [name for name in walk.objects if name not in before]
    assert walk.replayed()['value'].startswith('Every step gave what was recorded')
    revision = next(name for name in new if name.endswith('Derivation'))
    tailored = Walk(walk.client, walk.folder, revision)
    tailored.objects = walk.objects
    states = {row['Stage']: row for row in tailored.stages()['Stages']}
    assert states['Check and issue']['State'] != 'Done', 'a draft, for a person to issue'
    spec = next(name for name in new if name.startswith(made) and name != revision)
    for row in tailored.open_findings('Blocks issue'):
        tailored.accept(row['Finding'])
    tailored.issue(spec)
    issued = tables(walk.look('plan_specifications', environment='Life'))['Issued from Life']
    assert {row['Revision']: row['Now'] for row in issued} == {
        'A': 'Superseded by revision B', 'B': 'As issued'}


# ---- an agent's seat ----------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which('openssl') is None or sys.platform == 'win32',
                    reason='needs openssl and a seat setting')
def test_an_agent_derives_and_a_person_issues(served, walk, seat, certificates, tmp_path,  # noqa: F811
                                              monkeypatch):
    """The agent works on a project file in the data folder, over its own listener, and saves it
    for the person. What it chose is marked as its own, and it neither accepts nor issues."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    listener = for_service(served.service, seat, Held())
    served.run(listener.refresh())
    cert, key = certificates['preparer']
    client = SyncClient(f'wss://127.0.0.1:{listener.address[1]}/', cert=cert, key=key,
                        server_cert=certificates['station'][0], service='analysis')
    try:
        with pytest.raises(ServiceError, match="a person's alone"):
            client.call('project.join', {'session': 'page-1'})
        agent = Walk(client, tmp_path)
        agent.open(flights()).begin('random', WEIGHED, occurrences=10)
        limit = screened(agent, agent=True)
        profile, _views = agent.do('shape_profile', limit=limit, max_breakpoints=12, keep=True)
        made, _views = agent.do('add_margin', specification=profile, preset='nasa_acceptance')
        waiting = agent.open_findings()
        for refused in (lambda: agent.accept(waiting[0]['Finding']), lambda: agent.issue(made)):
            with pytest.raises(ServiceError, match="a person's alone"):
                refused()
        client.call('project.save', {'path': str(tmp_path / 'project.hforge')})
    finally:
        client.close()
        served.run(listener._unbind())
    walk.open()
    held = walk.stages()
    assert chosen(held, 3, 'Limit') == 'AGENT' and chosen(held, 3, 'Coverage') == 'DEFAULT'
    assert {row['Name'] for row in held['Who chose each value'] if row['Chosen by'] == 'AGENT'
            } == {'preparer'}
    for row in walk.open_findings():
        if row['Can be accepted'] == 'No':          # approved by the person who issues it
            assert row['Finding'].startswith('An agent chose')
            continue
        walk.accept(row['Finding'])
    with pytest.raises(ServiceError, match='approve'):
        walk.issue(made)
    walk.issue(made, approve_agent=True)
    html = finish(walk, made, 'Flight 1', seed='random', form='A power spectral density')
    assert 'preparer' in html
