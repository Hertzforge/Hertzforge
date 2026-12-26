"""Work that grows with what is asked for, and not with its square. Counted where it can be, and
otherwise by processor time, which a loaded machine moves far less than the clock."""

from __future__ import annotations

import time

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import derivation, environment, fingerprint, reference_matrix, screening
from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.progress import Cancelled
from hertzforge.service import op_progress, projects, reports
from hertzforge.service.server import OPERATIONS

from . import specify_projects  # noqa: F401 (the packages it loads first)
from .specify_requests import spectrum
from .specify_states import ask, done, held

RNG = np.random.default_rng(0)
RECORD = {'derivation': 'R'}


def life(sources=0, events=1):
    """A project of `sources` spectra and a life of `events`."""
    project = Project('Scale')
    for k in range(sources):
        project.add(f'S{k}', spectrum(10 ** RNG.normal(0, 0.15, (2, 60))))
    done(project, 'new_environment', name='L')
    for k in range(events):
        done(project, 'add_environment_event', environment='L', event=f'E{k}', kind='random',
             duration_s=60.0)
    return project


def listed(project, source, event='E0'):
    done(project, 'add_environment_source', environment='L', event=event, source=source,
         source_class='field')


def recorded(minutes, rate=25600.0, channels=2):
    """A life of one record of noise, a derivation of it begun."""
    count = int(minutes * 60 * rate)
    history = TimeHistory(np.arange(count) / rate, np.random.default_rng(0).normal(
        size=(channels, count)), response_dof=[f'{k + 1}Z+' for k in range(channels)],
        ordinate_dim=['acceleration'] * channels, ordinate_unit=['m/s**2'] * channels)
    history.source = HARDWARE
    project = life()
    project.add('S', history)
    listed(project, 'S')
    done(project, 'start_derivation', environment='L', event='E0', name='R')
    return project


def shaped(project, source, event='E0', name='R'):
    """A derivation of one source to a profile."""
    listed(project, source, event)
    done(project, 'start_derivation', environment='L', event=event, name=name)
    limit, = done(project, 'combine_sources', source=source, statistic='envelope', keep=True,
                  derivation=name)
    return done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, derivation=name)[0]


def long(steps):
    """A derivation of so many steps."""
    project = life(1)
    profile = shaped(project, 'S0')
    for k in range(steps - 2):
        done(project, 'add_margin', specification=profile, margin_db=1.0 + 0.001 * k, reason='x',
             **RECORD)
    return project


@pytest.fixture
def forgotten(monkeypatch):
    """Nothing kept from the tests before."""
    for where, name in ((environment, 'HASHES'), (fingerprint, '_TAKEN'),
                        (derivation, '_RECORD_HASHES')):
        monkeypatch.setattr(where, name, type(getattr(where, name))(getattr(where, name).most))


@pytest.fixture
def saves(monkeypatch, forgotten):
    """The objects written as a file to be hashed, one entry a time."""
    from hertzforge.io import native

    seen, real = [], native.as_saved
    monkeypatch.setattr(native, 'as_saved', lambda obj, *a, **k: seen.append(obj) or real(
        obj, *a, **k))
    return seen


def spent(call):
    began = time.process_time()
    answer = call()
    assert getattr(answer, 'kind', 'ok') == 'ok', answer.said
    return time.process_time() - began


def test_a_maximax_takes_time_in_proportion_to_its_record():
    def reduce(project):
        return spent(lambda: ask(project, 'reduce_data', preview=False, source='S',
                                 spectrum='maximax'))
    reduce(recorded(0.1))
    short, whole = recorded(1), recorded(4)
    # the time of the process, each pair one after the other, so that a machine that slows down
    # does so for both: one pair in three has to show it, and work that goes with the square of
    # the record is 16 to 1 in every one
    pairs = []
    for _ in range(3):
        pairs.append((reduce(short), reduce(whole)))
        if pairs[-1][1] < 6.0 * pairs[-1][0]:
            return
    raise AssertionError(pairs)


def test_a_highest_spectrum_is_that_of_each_stretch_alone():
    project = recorded(0.05)
    history = project['S']
    history.ordinate[0, 9000:15000] = np.nan
    mask = screening.on_time_grid(history)[1]
    each = screening.Averaging(1024, overlap=0.5, window='hann', frames=9)
    size, starts = 5120, range(0, history.ordinate.shape[1] - 5120 + 1, 2560)
    found = screening.highest_psd(history, mask, each, size, starts, 0, least=4)
    alone, frames = [], []
    for first in starts:
        cut = TimeHistory(history.abscissa[:size], history.ordinate[:1, first:first + size],
                          response_dof=['1Z+'], ordinate_dim=['acceleration'],
                          ordinate_unit=['m/s**2'])
        try:
            one = screening.masked_psds(cut, None, each)
        except ValueError:
            continue
        if one.quality[0].frames >= 4:
            alone.append(one.spectrum.ordinate[0])
            frames.append(one.quality[0].frames)
    assert 0 < len(alone) < len(starts)
    assert (found.stretches, found.frames) == (len(alone), min(frames))
    np.testing.assert_allclose(found.values, np.max(alone, axis=0), rtol=1e-12)


@pytest.mark.parametrize('op', ['derivation_stages', 'open_findings', 'replay_derivation'])
def test_a_long_derivation_is_read_with_each_object_hashed_once(op, saves):
    project = long(30)
    environment.HASHES._held.clear()
    fingerprint._TAKEN._held.clear()
    saves.clear()
    assert ask(project, op, **RECORD).kind == 'ok'
    # a replay makes each product again, and those are the same
    assert len(saves) <= 2 * len(project), len(saves)


def test_the_steps_are_read_without_being_copied_over_and_over(monkeypatch):
    """The copies the stages view makes grow as its steps do."""
    from hertzforge.core import lazy_copy

    def copied(steps):
        project, seen, real = long(steps), [], lazy_copy.LazyCopy.__init__
        monkeypatch.setattr(lazy_copy.LazyCopy, '__init__',
                            lambda self, *a, **k: seen.append(1) or real(self, *a, **k))
        ask(project, 'derivation_stages', **RECORD)
        monkeypatch.setattr(lazy_copy.LazyCopy, '__init__', real)
        return len(seen)
    assert copied(40) <= 5 * copied(10)


def test_adding_a_source_does_not_hash_those_there(saves):
    project = life(20)
    for k in range(19):
        listed(project, f'S{k}')
    saves.clear()
    listed(project, 'S19')
    spectra = [obj for obj in saves if type(obj).__name__ == 'Psd']
    assert len(spectra) <= 1


def test_a_series_and_an_issue_hash_each_object_once(saves):
    project = life(8, 8)
    for k in range(8):
        profile = shaped(project, f'S{k}', f'E{k}', f'R{k}')
        accept_no_check(project)
        done(project, 'issue_derivation', specification=profile, by='A. Person',
             with_open=True, derivation=f'R{k}')
    saves.clear()
    done(project, 'new_test_series', environment='L', name='T')
    assert len(saves) <= len(project)


def test_a_test_put_in_a_series_reads_no_other(monkeypatch):
    from hertzforge.core.test_series import TestSeries

    project = life(2, 2)
    made = [shaped(project, f'S{k}', f'E{k}', f'R{k}') for k in range(2)]
    for k, profile in enumerate(made):
        accept_no_check(project)
        done(project, 'issue_derivation', specification=profile, by='A. Person',
             with_open=True, derivation=f'R{k}')
    done(project, 'new_test_series', environment='L', name='T')
    project_series = project['T']
    assert isinstance(project_series, TestSeries)
    seen, real = [], TestSeries._covers
    monkeypatch.setattr(TestSeries, '_covers', lambda self, phase, only=None: seen.append(
        only) or real(self, phase, only))
    done(project, 'edit_series_test', series='T', test=project_series.tests[0]['name'], axis='Z')
    assert seen.count(None) <= 8, seen


def test_the_coherence_of_a_pair_reads_the_pair():
    """A matrix's levels are all of its diagonal, and a pair needs two of them."""
    n, lines = 12, 40
    drawn = RNG.normal(size=(lines, n, 30)) + 1j * RNG.normal(size=(lines, n, 30))
    matrix = np.einsum('kia,kja->kij', drawn, drawn.conj())

    class Alone(reference_matrix.ReferenceMatrix):
        """One that says when all its levels are asked for."""

        @property
        def autospectra(self):
            raise AssertionError('every level was read for one pair')

    found = Alone.coherence(type('M', (), {
        'matrix': matrix, 'autospectra': property(lambda self: 1 / 0)})(), 1, 4)
    want = np.abs(matrix[:, 1, 4]) ** 2 / (matrix[:, 1, 1].real * matrix[:, 4, 4].real)
    np.testing.assert_allclose(found, want, rtol=1e-14)


def test_a_report_writes_a_curves_numbers_as_it_writes_one():
    from hertzforge import report

    values = np.concatenate([RNG.normal(size=4000) * 10.0 ** RNG.integers(-300, 300, 4000),
                             [0.0, -0.0, 5e-324, 123456.75, 9999999.5]])
    assert repr(report._compacted(values)) == repr([report._compact(each) for each in values])
    odd = np.array([1.5, np.nan, np.inf, -np.inf])
    assert report._finite(odd)[1:] == [None] * 3


# ---- progress, a stop, and what costs less --------------------------------------------------


def told(project, op_id, stop=None, **params):
    """What an operation says of its progress, or the project after it was stopped at one of
    those."""
    said = []

    def report(done_, total):
        said.append((done_, total))
        if stop is not None and len(said) > stop:
            raise Cancelled
    op = next(op for op in OPERATIONS if op.id == op_id)
    values = op.resolve(params, objects={name: projects.kind_of(obj)
                                         for name, obj in project.items()},
                        verbs=projects.verbs_for(op, project))
    op_progress.running_with(report, op.run, project, values)
    return said


def cases():
    record, spectra = recorded(0.05), long(5)
    screened = recorded(0.05)
    done(screened, 'screen_data', source='S', **RECORD)
    return [(record, 'project.screen_data', {'source': 'S', **RECORD}),
            (record, 'project.reduce_data', {'source': 'S', **RECORD}),
            (record, 'project.reduce_data', {'source': 'S', 'spectrum': 'maximax', **RECORD}),
            (screened, 'project.replay_derivation', RECORD),
            (spectra, 'project.replay_derivation', RECORD)]


def test_long_work_says_how_far_it_is_and_stops_with_the_project_as_it_was(monkeypatch):
    from hertzforge.core import progress

    monkeypatch.setattr(progress.Ticker.__init__, '__defaults__', (0.0,))
    for project, op_id, params in cases():
        was = held(project)
        for stop in range(3):
            with pytest.raises(Cancelled):
                told(project, op_id, stop, **params)
            assert held(project) == was, (op_id, stop)
        said = told(project, op_id, **params)
        parts = [done_ / total for done_, total in said if total > 0]
        assert len(parts) >= 3 and max(parts) <= 1.0, op_id
        assert parts == sorted(parts), op_id


def test_what_can_take_long_says_what_costs_less(validate):
    offered = {op.id: op for op in OPERATIONS if op.cheaper is not None}
    assert set(offered) == {
        'project.screen_data', 'project.reduce_data', 'project.replay_derivation',
        'project.derive_reference_matrix', 'project.derive_limit_rebuild'}
    for op in offered.values():
        validate(op.to_json(), 'operation')
        named = {param.name: param for param in op.params}
        for name, value in op.to_json()['cheaper']['params'].items():
            assert value in [option.value for option in named[name].options]


def test_a_page_of_a_report_is_built_reading_each_object_once(saves):
    project = life(1)
    profile = shaped(project, 'S0')
    accept_no_check(project)
    done(project, 'issue_derivation', specification=profile, by='A. Person', with_open=True,
         **RECORD)
    name = reports.generate(project, {'template': 'specify'})
    saves.clear()
    reports.page_views(project, {'name': name})
    assert len(saves) <= 2 * len(project)
