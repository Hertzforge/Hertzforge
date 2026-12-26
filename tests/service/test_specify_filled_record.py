"""A record whose one-sample gaps were filled is checked again as it is then, what was found of it
unfilled no longer holds up an issue, and every count of gaps is of all of them."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.core.derivation import open_findings

from .test_specify_screen import APPLY, RATE, REDUCE, SCREEN, act, history, life, noise, number, run

NAME = 'Flight Screened'


@pytest.fixture
def blanked():
    """Four channels with one sample in 90 missing in all of them at once, so that no frame is
    whole, and a burst of high peaks in the last channel that nothing could see until then."""
    x = noise(4, 60)
    x[3, 10 * RATE:11 * RATE:16] *= 14.0
    lost = np.arange(100, x.shape[1] - 10, 90)
    x[:, lost] = np.nan
    p = life({'Flight': history(x)})
    views = run(p, SCREEN, derivation='Record')
    return p, lost.size, views


def held(p):
    return kept.screen_of(p[NAME])


def waiting(p):
    return [finding for _number, finding, _said in kept.waiting(held(p))]


def still_open(p):
    return [each for each in open_findings(p, p['Record'], p['Life'], p['Life'].event('Cruise'))
            if each.stage in ('screen', 'reduce')]


def test_a_filled_record_is_checked_again_and_what_was_found_of_it_unfilled_goes(blanked):
    p, _count, _views = blanked
    assert {'not_checked', 'few_averages'} <= {each.kind for each in waiting(p)}
    views = act(p, 'missing', 'interpolate')
    now = {each.kind for each in waiting(p)}
    assert not now & {'not_checked', 'few_averages'}
    # and what only the whole frames can show is found
    (peaky,) = [each for each in waiting(p) if each.kind == 'kurtosis']
    assert peaky.channel_name == '4Z+'
    table = next(view for view in views if view.get('title') == f'Found in {NAME}')
    assert not {'Check not made', 'Few averages'} & {row[1] for row in table['rows']}
    # the lines drawn are a finding to accept: how many, how much, and by what
    filled = [each for each in still_open(p) if each.kind == 'gaps_filled']
    assert len(filled) == 4 and all('straight line' in each.finding for each in filled)
    run(p, REDUCE, derivation='Record', spectrum='density')
    assert not {'not_checked', 'few_averages'} & {each.kind for each in still_open(p)}
    # screened again, the fill is done again and nothing of the unfilled record comes back
    run(p, SCREEN, derivation='Record')
    assert held(p)['repairs']
    assert not {'not_checked', 'few_averages'} & {each.kind for each in waiting(p)}
    assert [each.kind for each in waiting(p)].count('kurtosis') == 1


def test_screened_again_the_result_shown_is_the_filled_records_with_its_kurtosis_and_steadiness(
        blanked):
    p, _count, _views = blanked
    act(p, 'missing', 'interpolate')
    views = run(p, SCREEN, derivation='Record')
    (card,) = [view for view in views if view.get('title') == NAME]
    assert views[0] is card, 'the result of the record comes first'
    said = {row['label']: row['value'] for row in card['rows']}
    assert said['Waiting for an answer'] == str(len(waiting(p)))
    assert said['Valid in every channel'] == '100 %'
    (found,) = [view for view in views if view.get('title') == f'Found in {NAME}']
    assert 'is whole' not in str(found) and 'frames averaged' not in str(found)
    (read,) = [view for view in views if view.get('title', '').startswith('Kurtosis and steady')]
    rows = {row[0]: dict(zip(read['columns'], row, strict=True)) for row in read['rows']}
    assert list(rows) == ['1Z+', '2Z+', '3Z+', '4Z+']
    (peaky,) = [each for each in waiting(p) if each.kind == 'kurtosis']
    assert float(rows['4Z+']['Kurtosis, highest frame']) == pytest.approx(peaky.measured, rel=1e-3)
    assert rows['4Z+']['Result'] == 'Kurtosis over its limit'
    for name in ('1Z+', '2Z+', '3Z+'):
        assert 2.5 < float(rows[name]['Kurtosis, median frame']) < 3.5
        assert rows[name]['Result'] == 'Within both limits'
        assert float(rows[name]['Steady level [standard deviations]']) < float(rows[name]['Steady level limit'])


def test_channels_with_gaps_of_their_own_each_say_how_many_and_where():
    x = noise(2, 60)
    lost = np.arange(100, x.shape[1] - 10, 90), np.arange(140, x.shape[1] - 2000, 90)
    for channel, at in enumerate(lost):
        x[channel, at] = np.nan
    views = run(life({'Flight': history(x)}), SCREEN, derivation='Record')
    table = next(view for view in views if view.get('title') == f'Found in {NAME}')
    (row,) = [row for row in table['rows'] if row[1] == 'Missing values']
    first, second = row[4].split('; 2Z+: ')
    assert first.startswith(f'1Z+: {lost[0].size:,} gaps') and f'{100 / RATE:.4g}' in first
    assert second.startswith(f'{lost[1].size:,} gaps') and f'{140 / RATE:.4g}' in second


def test_a_finding_that_no_longer_holds_takes_no_action(blanked):
    from hertzforge.service.protocol import ProtocolError

    p, _count, _views = blanked
    few = number(p, 'few_averages')
    act(p, 'missing', 'interpolate')
    with pytest.raises(ProtocolError, match='no longer holds'):
        run(p, APPLY, data=NAME, findings=few, action='keep', derivation='Record')


def test_one_cause_in_every_channel_is_one_finding(blanked):
    p, _count, _views = blanked
    (one,) = [each for each in waiting(p) if each.kind == 'not_checked']
    assert one.channels == (0, 1, 2, 3)
    assert 'kurtosis' in one.effect and 'steady level' in one.effect
    act(p, 'not_checked', 'reject_channel')
    assert set(kept.channels_out(held(p))) == {0, 1, 2, 3}


def test_counts_of_gaps_are_of_all_of_them(blanked):
    p, count, views = blanked
    assert count > 200
    table = next(view for view in views if view.get('title') == f'Found in {NAME}')
    where = next(row[4] for row in table['rows'] if row[1] == 'Missing values')
    assert where.startswith(f'{count:,} gaps; the first 3 shown: ')
    (few,) = [each for each in held(p)['findings'] if each['kind'] == 'few_averages']
    # one gap in four channels at once is one
    assert few['details']['facts']['short_gaps'] == count
    missing = next(kept.finding_of(each) for each in held(p)['findings']
                   if each['kind'] == 'missing')
    assert f'and {count - 1:,} more' in missing.name


def test_the_cross_terms_of_a_pair_are_dropped_once():
    from .test_specify_screen import damped_gauges

    p = life({'Flight': damped_gauges(drift=2e-5)})
    run(p, SCREEN, derivation='Record', shared='1 2')
    of_pair = [each for each in held(p)['findings']
               if 'drop_cross_terms' in (each['default_action'], *each['actions'])]
    assert len(of_pair) == 2, [each['kind'] for each in of_pair]
    run(p, APPLY, data=NAME, findings=number(p, of_pair[0]['kind']), action='drop_cross_terms',
        derivation='Record')
    assert not {each['kind'] for each in of_pair} & {each.kind for each in waiting(p)}


def test_the_noise_of_a_quiet_stretch_and_what_was_decided_outlive_the_fill():
    x = noise(2, 60)
    x[:, :10 * RATE] *= 0.4
    x[0] += 2.0
    x[:, 15 * RATE::90] = np.nan
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record', quiet_from_s=0.0, quiet_to_s=9.0)
    act(p, 'offset', 'keep')
    act(p, 'missing', 'interpolate')
    now = held(p)
    mask = kept.mask_of(now)
    assert not mask.valid[:, :9 * RATE].any() and mask.valid[:, 16 * RATE:-RATE].all()
    assert next(each['action'] for each in now['findings'] if each['kind'] == 'offset') == 'keep'
    assert 'not_checked' not in {each.kind for each in waiting(p)}
