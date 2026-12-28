"""Shape Profile answers in a time a person waits through, says how far along it is, and can be
stopped. The work is counted, not timed: a count does not depend on the machine."""

from __future__ import annotations

import asyncio
import itertools

import numpy as np
import pytest
from websockets.asyncio.client import connect

from hertzforge import Project
from hertzforge.core import band_cover as bc
from hertzforge.core import field_limit as fl
from hertzforge.core import profile_shape as ps
from hertzforge.core import progress
from hertzforge.core.data import Psd
from hertzforge.core.progress import BUSY, Cancelled
from hertzforge.service import frames, op_progress
from hertzforge.service.ops_specify_random import suggest_breakpoints
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import Service, start

from .conftest import next_response
from .test_specify_random import SHAPE, run


def ragged(lines, seed=3):
    """A limit with five resonances and the scatter of a narrowband one."""
    rng = np.random.default_rng(seed)
    f = np.geomspace(20.0, 2000.0, lines)
    y = np.full(lines, 1e-2)
    for f0, q, a in ((95, 12, 30), (210, 25, 60), (480, 20, 15), (596, 30, 40), (1300, 18, 8)):
        r = f / f0
        y += 1e-2 * a / ((1 - r**2) ** 2 * q * q + r**2)
    y *= 10 ** (rng.normal(0.0, 0.6, lines) / 10)
    return Psd(f, y[None], ['1Z+'], ['1Z+'], ordinate_dim='acceleration**2/frequency',
               ordinate_unit='(m/s**2)**2/Hz')


def in_project(lines, seed=3):
    p = Project('Time')
    p.add('Limit', ragged(lines, seed))
    return p


@pytest.fixture
def fits(monkeypatch):
    """The covers fitted, each a linear program."""
    fl._splits_of.cache_clear()
    held, real = [], fl._least_cover

    def counted(x, y, points):
        held.append(tuple(points))
        return real(x, y, points)

    monkeypatch.setattr(fl, '_least_cover', counted)
    return held


def test_each_cover_of_a_limit_is_fitted_once(fits):
    p = in_project(600)
    run(p, SHAPE, max_breakpoints=12, limit='Limit', shape='lines')
    # one for every count up to the most a form takes, to say what holds the profile; it was the
    # square of that
    assert len(fits) == len(set(fits)) <= ps.MAX_BREAKPOINTS + 60
    before = len(fits)
    run(p, SHAPE, max_breakpoints=12, limit='Limit', shape='lines')
    suggest_breakpoints(p, {'limit': 'Limit', 'shape': 'lines'})
    assert len(fits) == before


def _by_hand(x, y, allowance, most):
    """The rule of `field_limit.cover` as its text has it, every cover fitted anew."""
    points = [0, len(x) - 1]
    levels = fl._least_cover(x, y, points)
    while np.max(over := fl._lines_at(x, points, levels) - y) > allowance + fl._SLACK_DB:
        if len(points) >= most:
            return points, levels
        spans = [(p, q) for p, q in itertools.pairwise(points) if q - p > 1]
        area = [np.sum((over[p + 1:q + 1] + over[p:q]) * np.diff(x[p:q + 1])) for p, q in spans]
        p, q = spans[int(np.argmax(area))]
        chord = y[p] + (y[q] - y[p]) * (x[p:q + 1] - x[p]) / (x[q] - x[p])
        points = sorted([*points, p + 1 + int(np.argmax(np.abs(y[p:q + 1] - chord)[1:-1]))])
        levels = fl._least_cover(x, y, points)
    removed = True
    while removed:
        removed, k = False, 1
        while k < len(points) - 1:
            trial = points[:k] + points[k + 1:]
            fitted = fl._least_cover(x, y, trial)
            if np.max(fl._lines_at(x, trial, fitted) - y) <= allowance + fl._SLACK_DB:
                points, levels, removed = trial, fitted, True
            else:
                k += 1
    return points, levels


@pytest.mark.parametrize('seed', range(3))
def test_covers_kept_between_calls_are_those_of_the_rule(seed):
    """In any order of counts and allowances, and with what a caller does to its own answer."""
    limit = fl.field_limit(fl.gather(ragged(90, seed)), 'envelope')
    x, y = np.log10(limit.frequencies), limit.levels_db
    for allowance, most in ((3.0, 60), (0.0, 7), (6.0, 60), (0.0, 25), (3.0, 60), (3.0, 5)):
        points, levels = fl.cover(x, y, allowance, most)
        again, expected = _by_hand(x, y, allowance, most)
        assert points == again and len(points) <= most
        np.testing.assert_array_equal(levels, expected)
        assert np.min(fl._lines_at(x, points, levels) - y) >= -1e-9
        points.clear()
        levels[:] = 0.0


def test_the_step_says_how_far_along_it_is():
    fl._splits_of.cache_clear()
    told = []
    op_progress.running_with(
        lambda done, total: told.append((done, total)),
        lambda: run(in_project(300), SHAPE, max_breakpoints=12, limit='Limit', shape='lines'))
    counted = [each for each in told if each[1] != BUSY]
    assert (0, BUSY) in told
    assert [done for done, _total in counted] == sorted(done for done, _total in counted)
    assert counted[-1][0] == counted[-1][1]


@pytest.mark.parametrize('shape', ['lines', 'plateau'])
def test_the_step_stops_when_it_is_cancelled(shape):
    fl._splits_of.cache_clear()

    def stop(done, total):
        if done:
            raise Cancelled

    with pytest.raises(Cancelled):
        op_progress.running_with(stop, lambda: run(in_project(300), SHAPE, max_breakpoints=12, limit='Limit',
                                                   shape=shape))
    # and what it had fitted by then does no harm
    assert run(in_project(300), SHAPE, max_breakpoints=12, limit='Limit', shape=shape)


def in_bands(per_octave=6, seed=3):
    """A project with a limit of bands that takes the fitting rule seconds."""
    rng = np.random.default_rng(seed)
    f = np.arange(5.0, 2505.0)
    y = 1e-3 * 10 ** rng.normal(0.0, 0.4, f.size).clip(-1.0, 1.0)
    for f0 in (90, 230, 610, 1300):
        y *= 1 + 30 / (1 + ((f - f0) / (f0 / 40)) ** 2)
    p = Project('Bands')
    p.add('Limit', Psd(f, y[None], ['1Z+'], ['1Z+'], ordinate_dim='acceleration**2/frequency',
                       ordinate_unit='(m/s**2)**2/Hz').to_octave(per_octave))
    return p


ADVICE = {'limit': 'Limit', 'shape': 'lines', 'max_overshoot_db': 1.5}


def test_the_advice_says_how_far_along_it_is():
    bc._fits_of.cache_clear()
    told = []
    op_progress.running_with(lambda done, total: told.append((done, total)),
                             lambda: suggest_breakpoints(in_bands(1), ADVICE))
    counted = [each for each in told if each[1] != BUSY]
    assert len({done for done, _total in counted}) > 3
    assert [done for done, _total in counted] == sorted(done for done, _total in counted)
    assert len({total for _done, total in counted}) == 1
    assert counted[-1][0] == counted[-1][1]


def test_the_advice_can_be_stopped_inside_one_count(monkeypatch):
    """A count can take seconds, so it is asked at every profile solved, and what was fitted by
    then neither changes the answer nor holds anything up."""
    bc._fits_of.cache_clear()
    whole = suggest_breakpoints(in_bands(1), ADVICE)
    bc._fits_of.cache_clear()
    solved, real = [], bc.solve

    def counted(*args, **how):
        solved.append(1)
        return real(*args, **how)

    monkeypatch.setattr(bc, 'solve', counted)
    monkeypatch.setattr(progress.Ticker, '_tell', lambda self: (
        self.callback and self.callback(self.done, self.total)))
    for most in (3, 40, 150):
        solved.clear()

        def stop(done, total, most=most):
            if len(solved) >= most:
                raise Cancelled

        with pytest.raises(Cancelled):
            op_progress.running_with(stop, lambda: suggest_breakpoints(in_bands(1), ADVICE))
        assert len(solved) <= most + 2
    assert suggest_breakpoints(in_bands(1), ADVICE) == whole


def test_a_cancelled_derive_specification_adds_nothing():
    p = in_bands(1)
    for most in (1, 60, 150):
        bc._fits_of.cache_clear()

        def stop(done, total, most=most):
            if done >= most:
                raise Cancelled

        before, journal = list(p), len(p.journal)
        with pytest.raises(Cancelled):
            op_progress.running_with(stop, lambda: run(
                p, 'project.derive_specification', source='Limit', statistic='envelope',
                max_overshoot_db=0.5, max_breakpoints=6))
        assert list(p) == before and len(p.journal) == journal


def test_the_service_counts_the_advice_and_cancels_it(validate, tmp_path):
    bc._fits_of.cache_clear()
    path = in_bands(12).save(str(tmp_path / 'bands.hforge'))

    async def ask():
        service = Service()
        server = await start(service, port=0)
        port = server.sockets[0].getsockname()[1]
        events = []
        try:
            async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
                frames.decode(await socket.recv())

                async def send(ident, method, params):
                    await socket.send(frames.encode_text({
                        'type': 'request', 'id': ident, 'method': method, 'params': params}))

                await send(1, 'project.open', {'path': str(path)})
                await next_response(socket)
                await send(2, 'project.suggest_breakpoints', ADVICE)
                while len({e['data']['done'] for e in events if e['data']['done']}) < 2:
                    message = frames.decode(await asyncio.wait_for(socket.recv(), 60))
                    assert message['type'] == 'event', message
                    if message['topic'] == 'op.progress':
                        validate(message)
                        events.append(message)
                await send(3, 'op.cancel', {})
                stopped = await next_response(socket)
                answer = await asyncio.wait_for(next_response(socket), 30)
                await send(4, 'op.cancel', {})
                idle = await next_response(socket)
                # nothing is left behind, and the next request is answered
                await send(5, 'project.suggest_breakpoints',
                           {**ADVICE, 'shape': 'plateau', 'max_overshoot_db': 90.0})
                return events, stopped, answer, idle, await next_response(socket)
        finally:
            server.close()
            await server.wait_closed()
            service.close()

    events, stopped, answer, idle, after = asyncio.run(ask())
    assert {e['data']['op'] for e in events} == {'project.suggest_breakpoints'}
    assert stopped['id'] == 3 and stopped['result'] == {'op': 'project.suggest_breakpoints'}
    assert answer['id'] == 2 and answer['error']['code'] == 'refused'
    assert 'it was cancelled; the project is as it was' in answer['error']['message']
    assert idle['result'] == {'op': None}
    assert after['id'] == 5 and ('result' in after or 'cancelled' not in str(after['error']))


def test_a_refusal_at_the_most_overshoot_does_not_advise_more():
    """The limit falls 180 dB in an octave. At the most a form allows, more is no way out."""
    f = np.geomspace(100.0, 200.0, 40)
    p = Project('Time')
    p.add('Limit', Psd(f, (10.0 ** (-18.0 * np.log2(f / 100.0)))[None], ['1Z+'], ['1Z+'],
                       ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    with pytest.raises(ProtocolError) as error:
        run(p, SHAPE, limit='Limit', shape='plateau', slopes='-3, 0, 3', max_breakpoints=4,
            max_overshoot_db=3.0)
    assert 'within 40 dB' in str(error.value) and 'more overshoot' not in str(error.value)
