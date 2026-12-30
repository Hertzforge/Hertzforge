"""The Screen and Reduce stages of the Specify workspace: the checks kept with a record, the
actions on what they find, the spectra made from what is left, and what waits for a person."""

from __future__ import annotations

import json

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import screen_record as kept
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import HARDWARE, SIM, Srs, TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.core.kurtosis import kurtosis
from hertzforge.core.screening import masked_cpsds, masked_psds, remove_trend, screen
from hertzforge.core.shock_environment import highest_high_pass, reduce_event
from hertzforge.core.shocks import Shock
from hertzforge.core.specify_findings import OF_THE_DATA, SpecifyFinding
from hertzforge.service import ops_environment as env
from hertzforge.service import ops_specify_screen as ops
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .test_environment_ops import request, run

RATE = 512
OPS = {op.id: op for op in OPERATIONS}
SCREEN, APPLY, REDUCE = ops.SCREEN, ops.APPLY, ops.REDUCE


def damped_gauges(drift=0.0):
    """Two gauges of a structure whose modes run into one another, 32 s at 4,096 Hz, the second on
    a clock that loses `drift` seconds a second: no one delay stands between them."""
    r = np.random.default_rng(20261225)
    f, at = np.sort(r.uniform(20.0, 1800.0, 1200)), np.arange(32 * 4096) / 4096.0
    turn, modes = r.uniform(0.0, 2.0 * np.pi, f.size), np.linspace(80.0, 1500.0, 7)
    x = np.zeros((2, at.size))
    for row, clock in enumerate((0.0, drift)):
        seen = sum(part * f ** 2 / (m ** 2 - f ** 2 + 0.2j * m * f)
                   for part, m in zip(r.normal(size=modes.size), modes, strict=True))
        for each, tone, lag in zip(np.abs(seen), f, turn + np.angle(seen), strict=True):
            x[row] += each * np.cos(2.0 * np.pi * tone * (1.0 - clock) * at + lag)
        x[row] = x[row] / x[row].std() + 0.1 * r.standard_normal(at.size)
    return history(x, rate=4096.0)


def history(x, rate=RATE, keep=None, label=HARDWARE, **fields):
    t = np.arange(x.shape[1]) / rate
    if keep is not None:
        t, x = t[keep], x[:, keep]
    out = TimeHistory(t, x, response_dof=[f'{k + 1}Z+' for k in range(len(x))],
                      ordinate_dim='acceleration', ordinate_unit='m/s**2', **fields)
    out.source = label
    return out


def noise(channels=3, seconds=40, seed=1):
    return np.random.default_rng(seed).normal(size=(channels, seconds * RATE))


def flawed(label=HARDWARE):
    """A record with a gap, three missing values, an offset and two spikes."""
    x = noise()
    x[0] += 2.0
    x[1, [4000, 9000]] = 60.0
    x[2, 5000:5003] = np.nan
    keep = np.ones(x.shape[1], bool)
    keep[12000:12300] = False
    return history(x, keep=keep, label=label, comment=['Bay 1', '', ''])


def life(objects, kind='random', sources=None):
    p = Project('Screen')
    for name, obj in objects.items():
        p.add(name, obj)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind=kind, duration_s=60.0)
    for name in sources or objects:
        run(p, 'project.add_environment_source', event='Cruise', source=name,
            source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


@pytest.fixture
def project():
    return life({'Flight': flawed()})


@pytest.fixture
def screened(project):
    run(project, SCREEN, derivation='Record')
    return project


def waits(p, stage=None):
    """What is open of the records: what blocks, and what is a caution of the data."""
    event = p['Life'].event('Cruise')
    return [each[:4] for each in open_findings(p, p['Record'], p['Life'], event)
            if stage in (None, each.stage)
            and (each.severity == 'blocks' or each.kind in OF_THE_DATA)]


def number(p, kind, name='Flight Screened', channel=None):
    held = kept.screen_of(p[name])
    return next(str(k) for k, each in enumerate(held['findings'], 1)
                if each['kind'] == kind and channel in (None, each['channel']))


def act(p, kind, action, agent=None, name='Flight Screened', **given):
    return run(p, APPLY, agent, data=name, findings=number(p, kind, name), action=action,
               derivation='Record', **given)


def replayed(p):
    return run(p, 'project.replay_derivation', derivation='Record')[0]['rows'][0]['value']


# ---- Screen ---------------------------------------------------------------------------------


def test_a_screen_is_the_core_s_and_is_kept_with_a_copy_of_the_record(project, validate):
    before = project['Flight'].ordinate.copy()
    views = run(project, SCREEN, derivation='Record')
    wire_views(views, validate)
    direct = screen(project['Flight'], signal='random', names=['Flight'])
    held = kept.screen_of(project['Flight Screened'])
    assert [each['kind'] for each in held['findings']] == [f.kind for f in direct.findings]
    assert {'gap', 'missing', 'offset', 'spike', 'kurtosis'} <= {
        each['kind'] for each in held['findings']}
    np.testing.assert_array_equal(kept.mask_of(held).codes, direct.masks[0].codes)
    np.testing.assert_array_equal(project['Flight Screened'].ordinate,
                                  direct.records[0].ordinate)
    np.testing.assert_array_equal(project['Flight'].ordinate, before)
    assert kept.screen_of(project['Flight']) is None
    # each with its size, its default and what else is allowed
    table = views[1]
    row = next(r for r in table['rows'] if r[1] == 'Offset')
    assert 'standard deviations of offset (limit 0.1)' in row[3]
    assert row[5:7] == ['Remove Mean', 'High-Pass'], 'to leave it, a person accepts it by name'


def test_a_spike_is_never_masked_by_the_screen(screened):
    mask = kept.mask_of(kept.screen_of(screened['Flight Screened']))
    assert mask.valid[1, [4000, 9000]].all() and not mask.runs(1, 'spike')
    assert any('Spikes' in said for _stage, said, _action, _yes in waits(screened, 'screen'))


def test_a_screen_survives_the_file_and_the_record_s_own_comment_is_kept(screened, tmp_path):
    act(screened, 'offset', 'remove_mean')
    screened.save(tmp_path / 'kept.hforge')
    again = Project.open(tmp_path / 'kept.hforge')
    held, now = (kept.screen_of(p['Flight Screened']) for p in (screened, again))
    assert held == now and now['repairs'][0]['kind'] == 'remove_mean'
    assert kept.own_comments(again['Flight Screened'])[0] == 'Bay 1'
    assert waits(again) == waits(screened)


def test_masking_a_spike_settles_the_kurtosis_it_made(screened):
    def shown():
        table = run(screened, 'project.screen_findings', data='Flight Screened')[1]
        return next(row for row in table['rows'] if row[1] == 'High kurtosis')

    assert any('High kurtosis' in said for _s, said, _a, _y in waits(screened, 'screen'))
    peaks = 'peaks are higher than a Gaussian test'
    assert peaks in str(run(screened, 'project.suggest_reduction', source='Flight Screened'))
    act(screened, 'spike', 'mask')
    assert peaks not in str(run(screened, 'project.suggest_reduction', source='Flight Screened'))
    step = screened['Record'].steps[-1]
    assert 'Settled finding' in step['note'] and 'without the masked samples' in step['note']
    held = next(each for each in kept.screen_of(screened['Flight Screened'])['findings']
                if each['kind'] == 'kurtosis')
    x = screened['Flight Screened'].ordinate[1].real
    values = []
    for a, b in held['times']:
        frame = x[round(a * RATE):round(b * RATE)]
        values.append(float(kurtosis(frame[np.abs(frame) < 30.0])))
    assert held['settled'] == {'kurtosis': pytest.approx(max(values), rel=1e-5), 'limit': 5.0}
    assert max(values) < 5.0 and shown()[7].startswith('Settled: ')
    assert not any('High kurtosis' in said for _s, said, _a, _y in waits(screened, 'screen'))
    assert replayed(screened) == 'Every step gave what was recorded, to the bit'


def test_a_kurtosis_the_spike_did_not_make_stays_open_and_says_why():
    x = noise()
    x[1, 4000] = 60.0
    at = slice(9 * RATE, 10 * RATE)
    x[1, at] *= np.where(np.arange(RATE) % 8 == 0, 5.0, 1.0)     # high, and no spike
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    listed = run(p, 'project.open_findings', derivation='Record')[1]
    (open_one,) = [row for row in listed['rows'] if 'High kurtosis' in row[2]]
    assert 'Masking the spikes did not settle it: 1 of its 2 frames is still over 5' in (
        open_one[listed['columns'].index('Effect')])
    assert 'Still open' in p['Record'].steps[-1]['note']


def test_a_record_made_from_a_screened_one_is_not_taken_for_screened(screened):
    name = screened.rescale('Flight Screened', 2.0)
    other = screened[name]
    assert kept.MARKER in other.comment[0], 'the comment came along'
    assert kept.screen_of(other) is None
    with pytest.raises(ProtocolError, match='was not screened'):
        run(screened, 'project.screen_findings', data=name)


def test_the_step_says_what_was_read_and_who_chose(project):
    run(project, SCREEN, derivation='Record', lowest_hz=5.0)
    (step,) = project['Record'].steps
    assert (step['stage'], step['operation']) == ('screen', SCREEN)
    assert [e['name'] for e in step['reads']] == ['Flight']
    assert [e['name'] for e in step['produced']] == ['Flight Screened']
    # a blank record and a blank signal are recorded as what they stood for
    assert step['params']['source'] == 'Flight' and step['params']['signal'] == 'random'
    assert step['chosen']['lowest_hz'] == {'by': 'person'}
    assert step['chosen']['signal'] == {'by': 'default'}
    (quality,) = step['quality']
    assert quality['record'] == 'Flight' and 0.98 < quality['share_valid'] < 1.0
    assert quality['source'] == HARDWARE


def test_every_source_of_the_event_is_screened_and_one_without_samples_is_said():
    x = history(noise(1))
    p = life({'A': x, 'B': history(noise(1, seed=2)), 'Table': x.compute_psds(
        Averaging(RATE, frames=10))})
    views = run(p, SCREEN, derivation='Record')
    assert {'A Screened', 'B Screened'} <= set(p)
    assert 'Table is not a time history' in views[-1]['rows'][0]['value']
    assert 'Table is not a time history' in p['Record'].steps[0]['note']
    run(p, REDUCE, derivation='Record')
    assert [e['name'] for e in p['Record'].steps[1]['reads']] == ['A Screened', 'B Screened']


def test_a_record_whose_times_cannot_be_read_is_left_out_and_said():
    t = np.arange(1000) / RATE
    t[500] = t[499]
    bad = TimeHistory(t, noise(1)[:, :1000], response_dof=['1Z+'], ordinate_dim='acceleration')
    p = life({'Bad': bad, 'Good': history(noise(1))})
    run(p, SCREEN, derivation='Record')
    assert kept.left_out(kept.screen_of(p['Bad Screened'])) == 'Times that cannot be read'
    assert any('Times that cannot be read' in said for _s, said, _a, _y in waits(p, 'screen'))
    with pytest.raises(ProtocolError, match='sample interval stated'):
        act(p, 'time_order', 'state_interval', name='Bad Screened')
    views = run(p, REDUCE, derivation='Record')
    assert 'Bad Screened PSDs' not in p and 'Good Screened PSDs' in p
    assert any('Bad Screened was left out' in row['value'] for row in views[-1]['rows'])
    assert any(entry['record'] == 'Bad Screened' and entry['share_used'] == 0.0
               for entry in p['Record'].steps[-1]['quality'])


def test_screening_afresh_undoes_every_action(screened):
    first = screened['Flight Screened'].comment[0]
    act(screened, 'offset', 'remove_mean')
    act(screened, 'spike', 'mask')
    assert screened['Flight Screened'].comment[0] != first
    run(screened, SCREEN, derivation='Record', afresh=True)
    assert screened['Flight Screened'].comment[0] == first
    assert 'Flight Screened (2)' not in screened
    assert replayed(screened) == 'Every step gave what was recorded, to the bit'


def test_a_copy_an_issued_derivation_read_does_not_change(screened):
    for _stage, said, _action, accepts in waits(screened):
        assert accepts
        run(screened, 'project.accept_derivation_finding', finding=said, by='A Person')
    run(screened, REDUCE, derivation='Record', spectrum='density')
    run(screened, 'project.derive_specification', source='Flight Screened PSDs',
        statistic='envelope', dof='1Z+', derivation='Record')
    accept_no_check(screened, 'A Person')
    assert waits(screened) == []
    run(screened, 'project.issue_derivation', with_open=True, derivation='Record', by='A Person')
    held = screened['Flight Screened']
    with pytest.raises(ProtocolError, match='issued'):
        run(screened, APPLY, data='Flight Screened', findings='1', action='interpolate')
    run(screened, 'project.start_derivation', event='Cruise', name='Next', revises='Record')
    run(screened, SCREEN, derivation='Next')
    assert screened['Flight Screened'] is held and 'Flight Screened (2)' in screened


def test_what_a_screen_finds_holds_no_issue_and_is_on_the_sheet_accepted_or_not():
    from hertzforge.report import derivation as told

    p = life({'Flight': flawed(), 'Flight 2': flawed()})
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record', spectrum='density')
    run(p, 'project.derive_specification', source='Flight Screened PSDs',
        more='Flight 2 Screened PSDs', statistic='envelope', dof='1Z+', derivation='Record')
    accept_no_check(p, 'A Person')
    offset = next(said for _s, said, _a, _y in waits(p) if 'Offset (Flight Screened' in said)
    run(p, 'project.accept_derivation_finding', finding=offset, by='A Person')
    # what is open is asked about once, by the box, and by nothing else
    with pytest.raises(ProtocolError, match='tick Issue with these open'):
        run(p, 'project.issue_derivation', derivation='Record', by='A Person')
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A Person')
    (lines,) = [block['text'] for block in told.sheet_report(p).blocks
                if '### Assumptions and Known Differences' in block.get('text', '')]
    for sentence in (
            ('In each of the 2 records, channel 2Z+ has 2 spikes, the largest 61.1 times the '
             'scatter around them. They were not taken out, so if they are false the level reads high.'),
            'In each of the 2 records, 1.46 percent of the samples were lost, in 1 gap.',
            'channel 1Z+ has an offset of 2 times the standard deviation of the rest of it'):
        assert sentence in lines
    assert 'ccepted by `A Person`' in next(
        line for line in lines.splitlines() if 'has an offset' in line)


def test_a_finding_somebody_settled_is_still_on_the_sheet_and_in_the_report_with_who_and_why():
    from hertzforge.report import derivation as told

    p = life({'Flight': flawed(), 'Flight 2': flawed()})
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'keep', by='A Person', why='A real rattle at the mount')
    act(p, 'spike', 'mask', name='Flight 2 Screened', by='B Person', why='A loose cable')
    act(p, 'offset', 'remove_mean')
    run(p, REDUCE, derivation='Record', spectrum='density')
    run(p, 'project.derive_specification', source='Flight Screened PSDs',
        more='Flight 2 Screened PSDs', statistic='envelope', dof='1Z+', derivation='Record',
        count_repeats=True)
    accept_no_check(p, 'A Person')
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A Person')
    sheet = '\n'.join(each.get('text', '') for each in told.sheet_report(p).blocks)
    report = '\n'.join(each.get('text', '') for each in told.specification_blocks(
        p, p['Record'].specification['name']))
    for text in (sheet, report):
        said = {word: next(line for line in text.splitlines()
                           if word in line and line.startswith('- In Flight'))
                for word in ('rattle', 'loose cable', 'The mean was taken out')}
        assert ('In Flight Screened, channel 2Z+ has 2 spikes, the largest 61.1 times the scatter '
                'around them. They were not taken out, so if they are false the level reads high. '
                'The record was used as it is. Kept by `A Person`, 20') in said['rattle']
        assert 'The frames with them were left out. Decided by `B Person`, 20' in said['loose cable']
        assert 'not taken out' not in said['loose cable'] + said['The mean was taken out']


def test_every_kind_of_caution_that_is_kept_says_what_was_seen_and_that_it_was_kept():
    from hertzforge.core.screen_cautions import settled_as

    details = {'skew_seconds': 1e-3, 'top_frequency': 500.0, 'against_name': '1Z+', 'margin_db': 3.0}
    for kind in sorted(OF_THE_DATA):
        found = SpecifyFinding.of(kind, record_name='Sta. 3', channel=1, channel_name='2Z+',
                                  measured=7.0, limit=5.0, times=((1.0, 2.0),), details=details)
        said = settled_as(found, 'keep')
        assert 'Sta. 3' in said and said.endswith('The record was used as it is.'), kind
        assert 'left out' not in said and 'marked not valid' not in said, kind


def test_every_kind_of_caution_names_its_record_and_what_was_seen():
    from hertzforge.core.screen_cautions import SAID, cautioned

    assert set(SAID) == OF_THE_DATA
    details = {'skew_seconds': 1e-3, 'top_frequency': 500.0, 'against_name': '1Z+', 'margin_db': 3.0}
    for kind in sorted(OF_THE_DATA):
        found = SpecifyFinding.of(kind, record_name='Flight', channel=1, channel_name='2Z+',
                                  measured=7.0, limit=5.0, times=((1.0, 2.0),), details=details)
        said = cautioned(found).details['sheet']
        assert found.severity == 'look' and 'Flight' in said and said.endswith('.'), kind
        assert '2Z+' in said or kind in ('gap', 'few_averages'), 'those are of the whole record'


# ---- Apply Action ---------------------------------------------------------------------------


def test_remove_mean_is_the_core_s_and_is_recorded(screened):
    before = screened['Flight Screened']
    mask = kept.mask_of(kept.screen_of(before))
    direct = remove_trend(before.ordinate[0], mask.valid[0], order=0)
    act(screened, 'offset', 'remove_mean')
    np.testing.assert_array_equal(screened['Flight Screened'].ordinate[0], direct.values)
    step = screened['Record'].steps[-1]
    assert (step['stage'], step['operation']) == ('screen', APPLY)
    assert step['chosen']['action'] == {'by': 'person'}
    (repair,) = step['quality'][0]['repairs']
    assert repair['kind'] == 'remove_mean' and repair['channel'] == '1Z+'
    assert not any('Offset' in said for _s, said, _a, _y in waits(screened))
    # a change is undone by screening again, and is not made twice
    with pytest.raises(ProtocolError, match='screen the record again'):
        act(screened, 'offset', 'keep')


def test_a_repair_clears_only_the_marks_it_repaired(screened):
    views = act(screened, 'missing', 'interpolate')
    mask = kept.mask_of(kept.screen_of(screened['Flight Screened']))
    assert mask.valid[2, 5000:5003].all(), 'three samples were filled'
    assert not mask.valid[:, 12000:12300].any(), 'the gap is too long and stays'
    assert any('Still masked: 1 run' in row['value'] for view in views
               for row in view['rows'] if view['title'] == 'Notes')
    with pytest.raises(ProtocolError, match='stay masked'):
        act(screened, 'gap', 'interpolate')
    act(screened, 'spike', 'interpolate')
    held = kept.screen_of(screened['Flight Screened'])
    assert abs(screened['Flight Screened'].ordinate[1, 4000]) < 10.0
    assert not kept.mask_of(held).valid[:, 12000:12300].any()
    assert [r['kind'] for r in held['repairs']] == ['interpolate', 'interpolate']


def test_a_short_gap_beside_a_clipped_run_stays_masked():
    x = np.clip(noise(1), -1.2, 1.2)
    at = int(np.flatnonzero(x[0] == 1.2)[40])
    x[0, at + 1:at + 3] = np.nan
    x[0, 10000:10002], x[0, 9999], x[0, 10002] = np.nan, 0.1, 0.1
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    act(p, 'missing', 'interpolate')
    mask = kept.mask_of(kept.screen_of(p['Flight Screened']))
    assert mask.valid[0, 10000:10002].all() and not mask.valid[0, at:at + 3].any()


def test_spikes_and_frames_are_masked_only_when_told(screened):
    act(screened, 'spike', 'mask')
    act(screened, 'kurtosis', 'mask')
    mask = kept.mask_of(kept.screen_of(screened['Flight Screened']))
    assert [r.first for r in mask.runs(1, 'spike')] == [4000, 9000]
    assert mask.runs(1, 'user') and not mask.runs(0, 'user')
    # these samples are finite, so only the mask keeps them out of the spectrum
    run(screened, REDUCE, derivation='Record', spectrum='density')
    copy = screened['Flight Screened']
    held, bare = kept.screen_of(copy), kept.without_screen(copy)
    psd, _quality = masked_psds(bare, mask, kept.averaging_of(held))
    np.testing.assert_array_equal(screened['Flight Screened PSDs'].ordinate, psd.ordinate)


def test_an_agent_settles_what_a_default_does_and_not_what_a_person_must(screened, monkeypatch):
    act(screened, 'offset', 'remove_mean', agent='helper')
    assert screened['Record'].steps[-1]['chosen']['action'] == {'by': 'agent', 'name': 'helper'}
    before = screened['Flight Screened']
    with pytest.raises(ProtocolError, match="a person's to settle") as caught:
        act(screened, 'spike', 'mask', agent='helper')
    assert caught.value.reason == 'person_only'
    assert screened['Flight Screened'] is before and len(screened['Record'].steps) == 2


def test_a_replay_an_agent_runs_cannot_confirm_what_a_person_alone_may_do(screened):
    act(screened, 'offset', 'remove_mean')
    act(screened, 'spike', 'mask')
    run(screened, REDUCE, source='Flight Screened', derivation='Record')
    given = {'derivation': 'Record'}
    before = content_hash(screened['Flight Screened'])
    reading, _inputs, steps = run(screened, 'project.replay_derivation', 'helper', **given)
    assert reading['rows'][0]['value'] == ('It cannot be confirmed by an agent: it has a step '
                                           'only a person may take')
    said = [dict(zip(steps['columns'], row, strict=True)) for row in steps['rows']]
    assert [each['Result'] for each in said] == ['Identical'] * 2 + ['Cannot confirm'] * 2
    assert "a person's to settle" in said[2]['Why'] and 'rests on step 3' in said[3]['Why']
    assert content_hash(screened['Flight Screened']) == before
    assert replayed(screened) == 'Every step gave what was recorded, to the bit'
    # one that differs is said to differ, whoever asks
    screened['Flight'].ordinate[0, 0] += 1.0
    reading, *_rest = run(screened, 'project.replay_derivation', 'helper', **given)
    assert reading['rows'][0]['value'] == 'It does not give what was recorded'


def test_an_action_a_finding_does_not_take_is_refused_and_nothing_is_done(screened):
    before = screened['Flight Screened']
    both = f'{number(screened, "offset")}, {number(screened, "spike")}'
    with pytest.raises(ProtocolError, match='takes Remove Mean, High-Pass'):
        act(screened, 'offset', 'mask')
    with pytest.raises(ProtocolError, match='not High-Pass'):
        run(screened, APPLY, data='Flight Screened', findings=both, action='high_pass')
    with pytest.raises(ProtocolError, match='findings 1 to'):
        run(screened, APPLY, data='Flight Screened', findings='99', action='keep')
    assert screened['Flight Screened'] is before


def test_a_record_is_left_out_by_any_of_its_findings(screened):
    act(screened, 'spike', 'reject_record')
    assert waits(screened, 'screen') == [], 'nothing else of it matters'
    with pytest.raises(ProtocolError, match='every record is left out'):
        run(screened, REDUCE, derivation='Record')


def test_a_channel_left_out_is_in_no_spectrum_and_a_dead_one_starts_so():
    x = noise()
    x[2] = 0.0
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    assert kept.channels_out(kept.screen_of(p['Flight Screened'])) == {2: 'Dead channel'}
    run(p, REDUCE, derivation='Record')
    assert p['Flight Screened PSDs'].response_dof == ['1Z+', '2Z+']
    assert any('3Z+ left out: Dead channel' in note
               for note in p['Record'].steps[-1]['quality'][0]['notes'])


def test_a_preview_of_an_action_changes_nothing(screened, monkeypatch):
    before, steps = screened['Flight Screened'], len(screened['Record'].steps)
    out = request(screened, monkeypatch)({'op': APPLY, 'preview': True, 'params': {
        'data': 'Flight Screened', 'findings': number(screened, 'offset'),
        'action': 'remove_mean', 'derivation': 'Record'}})
    assert out['views'][0]['title'] == 'Repairs'
    assert screened['Flight Screened'] is before and len(screened['Record'].steps) == steps


def test_a_trend_an_overlap_and_the_noise_floor():
    x = noise(2, 20)
    x[0] += np.linspace(-3.0, 3.0, x.shape[1])
    x[:, :3 * RATE] = noise(2, 3, seed=9) * 0.5
    h = history(x)
    h.averaging = Averaging(RATE // 2, overlap=0.0, window='hann', frames=40)
    p = life({'Flight': h})
    run(p, SCREEN, derivation='Record', quiet_to_s=3.0)
    act(p, 'trend', 'detrend', order=1)
    held = kept.screen_of(p['Flight Screened'])
    assert held['repairs'][0]['settings']['order'] == 1
    assert held['bands'], 'the level is close to the noise'
    out = run(p, REDUCE, derivation='Record', spectrum='density')
    assert p['Record'].steps[-1]['quality'][0]['bands_not_valid']
    assert out
    act(p, 'noise_floor', 'keep')
    channel = kept.screen_of(p['Flight Screened'])['findings'][
        int(number(p, 'noise_floor')) - 1]['channel']
    assert channel not in kept.bands_of(kept.screen_of(p['Flight Screened']))
    # the reduction made before is of a record that has changed since
    assert any(stage == 'reduce' for stage, *_rest in waits(p))


def test_few_averages_take_an_overlap_or_shorter_frames():
    h = history(noise(1, 20))
    h.averaging = Averaging(RATE, overlap=0.0, frames=20)
    p = life({'Flight': h})
    run(p, SCREEN, derivation='Record')
    assert any('Few averages' in said for _s, said, _a, _y in waits(p, 'screen'))
    act(p, 'few_averages', 'overlap')
    assert kept.screen_of(p['Flight Screened'])['averaging']['overlap'] == 0.5
    run(p, REDUCE, derivation='Record')
    assert p['Record'].steps[-1]['quality'][0]['frames'] == 39
    run(p, SCREEN, derivation='Record', afresh=True)
    act(p, 'few_averages', 'shorten_frames')
    held = kept.screen_of(p['Flight Screened'])['averaging']
    assert held['frame_length'] <= RATE and held['frames'] >= 32


def test_a_skew_is_read_where_a_shared_signal_is_named_and_taken_out():
    x = noise(1, 20)[0]
    late = np.array([x[10:-10], x[5:-15]])
    h = history(np.vstack([late, noise(1, 20)[:, 10:-10] + 0.0]))
    p = life({'Flight': h})
    run(p, SCREEN, derivation='Record', shared='1 2')
    held = kept.screen_of(p['Flight Screened'])['findings'][int(number(p, 'skew')) - 1]
    assert held['details']['skew_seconds'] == pytest.approx(5.0 / RATE, rel=1e-3)
    act(p, 'skew', 'align')
    a, b = p['Flight Screened'].ordinate[:2]
    good = np.isfinite(b)
    assert np.corrcoef(a[good][100:-100], b[good][100:-100])[0, 1] > 0.99
    run(p, SCREEN, derivation='Record', shared='1 2', afresh=True)
    act(p, 'skew', 'drop_cross_terms')
    run(p, REDUCE, derivation='Record')
    assert 'Flight Screened CPSDs' not in p
    with pytest.raises(ProtocolError, match='cross terms'):
        run(p, REDUCE, derivation='Record', spectrum='matrix')
    with pytest.raises(ProtocolError, match='two channels'):
        run(p, SCREEN, derivation='Record', shared='1 9')


# ---- the rules for a shock ------------------------------------------------------------------


def pulses(offset=0.0, rate=10240, count=2):
    t = np.arange(rate) / rate
    x = np.random.default_rng(3).normal(scale=0.05, size=(2, rate))
    for k in range(count):
        at = 0.3 + 0.35 * k
        # a wavelet of 15 half cycles, which leaves no velocity and no displacement
        s = 2 * np.pi * 400 * (t - at)
        ring = np.where((s > 0) & (s < 15 * np.pi), np.sin(s) * np.sin(s / 15), 0.0)
        x += 100.0 * ring * np.array([[1.0], [0.6]])
    h = history(x + offset, rate=rate)
    h.shocks = tuple(Shock(0.29 + 0.35 * k, 0.12) for k in range(count))
    return h


@pytest.mark.parametrize('signal', ['shock', 'pyroshock'])
def test_a_shock_is_high_passed_only_within_its_ceiling(signal):
    p = life({'Pulse': pulses(offset=5.0)}, kind='shock')
    run(p, SCREEN, derivation='Record', signal=signal)
    ceiling = highest_high_pass(1024.0)
    with pytest.raises(ProtocolError, match='Hz or lower'):
        act(p, 'offset', 'high_pass', name='Pulse Screened', corner_hz=ceiling * 1.05)
    act(p, 'offset', 'high_pass', name='Pulse Screened')
    repair = kept.screen_of(p['Pulse Screened'])['repairs'][0]
    assert repair['settings']['corner'] <= ceiling * (1 + 1e-9)
    assert 'the highest a shock' in p['Record'].steps[-1]['note']


def test_the_ceiling_is_not_gone_around():
    p = life({'Pulse': pulses(offset=5.0)}, kind='shock')
    with pytest.raises(ProtocolError, match='a fifth of its sample rate'):
        run(p, SCREEN, derivation='Record', highest_hz=4000.0)
    # held to a high frequency at Screen, and read to a lower one after
    run(p, SCREEN, derivation='Record', highest_hz=2000.0)
    act(p, 'offset', 'high_pass', name='Pulse Screened', corner_hz=2.0)
    with pytest.raises(ProtocolError, match='takes 1 Hz or lower'):
        run(p, REDUCE, derivation='Record', high_hz=1000.0)
    run(p, REDUCE, derivation='Record', high_hz=2000.0)
    run(p, SCREEN, derivation='Record', signal='random')
    with pytest.raises(ProtocolError, match='again as a shock'):
        run(p, REDUCE, derivation='Record')


def test_a_pyroshock_is_offered_no_other_repair():
    h = pulses(offset=5.0)
    h.ordinate[0, 200:203] = np.nan
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record', signal='pyroshock')
    for kind, action in (('offset', 'remove_mean'), ('missing', 'interpolate')):
        with pytest.raises(ProtocolError, match='takes'):
            act(p, kind, action, name='Pulse Screened')
    for each in kept.screen_of(p['Pulse Screened'])['findings']:
        assert not {'interpolate', 'remove_mean', 'detrend'} & {
            each['default_action'], *each['actions']}


def test_a_gap_in_a_shock_is_filled_by_its_events_rule():
    h = pulses()
    h.ordinate[0, 6000] = np.nan                                    # between the events
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    with pytest.raises(ProtocolError, match='stay masked'):
        act(p, 'missing', 'interpolate', name='Pulse Screened')
    h = pulses()
    h.ordinate[0, 4000] = np.nan                                    # in the tail of the first
    h.shocks = ()
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    with pytest.raises(ProtocolError, match='mark the shocks'):
        act(p, 'missing', 'interpolate', name='Pulse Screened')
    h = pulses()
    h.ordinate[0, 4000] = np.nan
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    act(p, 'missing', 'interpolate', name='Pulse Screened')
    mask = kept.mask_of(kept.screen_of(p['Pulse Screened']))
    assert mask.valid.all()


def test_a_shock_event_gives_its_spectra_by_event():
    p = life({'Pulse': pulses()}, kind='shock')
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    made = p['Pulse Screened SRS']
    assert isinstance(made, Srs) and made.kind == 'maximax' and made.source == HARDWARE
    assert {'Pulse Screened Positive SRS', 'Pulse Screened Negative SRS'} <= set(p)
    bare = kept.without_screen(p['Pulse Screened'])
    low = made.abscissa[0]
    assert low == pytest.approx(1.0 / 0.12, rel=1e-3)
    direct = reduce_event(bare, bare.shocks[1], per_octave=12, low=low, high=1024.0,
                          name='shock 2')
    row = [k for k, (dof, block) in enumerate(zip(made.response_dof, made.block, strict=True))
           if (dof, block) == ('2Z+', 'shock 2')]
    np.testing.assert_allclose(made.ordinate[row[0]], direct.spectra['maximax'].ordinate[1],
                               rtol=1e-12)
    assert kept.MARKER not in ''.join(made.comment)
    step = p['Record'].steps[-1]
    assert step['params']['spectrum'] == 'shock'
    assert [entry['event'] for entry in step['quality']] == ['shock 1', 'shock 2']
    assert replayed(p) == 'Every step gave what was recorded, to the bit'


def test_a_shock_channel_that_is_not_valid_is_left_out_and_said():
    h = pulses()
    h.ordinate[1, 3000:3200] = np.nan                               # through the first pulse
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    made = p['Pulse Screened SRS']
    assert list(zip(made.response_dof, made.block, strict=True)) == [
        ('1Z+', 'shock 1'), ('1Z+', 'shock 2'), ('2Z+', 'shock 2')]
    assert np.isfinite(made.ordinate).all()
    assert any('Samples missing inside the event' in note
               for note in p['Record'].steps[-1]['quality'][0]['notes'])
    held = p['Record'].steps[-1]['quality'][0]['findings']
    assert {each['details']['event'] for each in held} == {'shock 1'}
    assert all(each['severity'] == ('blocks' if each['person_only'] else 'look')
               for each in held)
    said = [each[1] for each in waits(p, 'reduce')]
    assert len(said) == sum(each['person_only'] for each in held)


def test_a_shock_finding_only_a_person_settles_holds_the_issue():
    h = pulses()
    # a one-sided push in the first event of one channel, whose velocity never comes back
    h.ordinate[1, 3000:3100] += 20.0
    p = life({'Pulse': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    held = [each for entry in p['Record'].steps[-1]['quality']
            for each in entry.get('findings', ()) if each['kind'] == 'net_velocity']
    assert held and all(each['severity'] == 'blocks' for each in held)
    assert any('Velocity that does not come back' in each[1] for each in waits(p, 'reduce'))


# ---- Reduce ---------------------------------------------------------------------------------


def test_a_reduction_is_the_core_s_and_says_what_it_used(screened, validate):
    act(screened, 'offset', 'remove_mean')
    views = run(screened, REDUCE, derivation='Record')
    wire_views(views, validate)
    copy = screened['Flight Screened']
    held = kept.screen_of(copy)
    bare, mask = kept.without_screen(copy), kept.mask_of(held)
    used = kept.averaging_of(held)
    psd, quality = masked_psds(bare, mask, used, repairs=kept.repairs_of(held))
    np.testing.assert_array_equal(screened['Flight Screened PSDs'].ordinate, psd.ordinate)
    matrix, _quality = masked_cpsds(bare, mask, used)
    made = screened['Flight Screened CPSDs']
    np.testing.assert_array_equal(made.ordinate, matrix.ordinate)
    assert np.iscomplexobj(made.ordinate) and np.abs(made.ordinate.imag).max() > 0.0
    step = screened['Record'].steps[-1]
    assert (step['stage'], step['operation']) == ('reduce', REDUCE)
    assert len(step['quality']) == 4, 'one for each density and one for the matrix'
    first = step['quality'][0]
    assert first['frames'] == quality[0].frames < first['frames_unmasked']
    assert first['share_used'] == pytest.approx(quality[0].share_used)
    assert first['dropped_level_db'] is not None and first['frames_available']
    assert first['repairs'][0]['kind'] == 'remove_mean'
    assert replayed(screened) == 'Every step gave what was recorded, to the bit'


def test_a_reduction_names_its_two_counts_of_frames_for_what_they_are(screened):
    """What the record would have given with nothing masked is not what was masked nowhere."""
    views = run(screened, REDUCE, derivation='Record')
    (table,) = [view for view in views if view.get('title') == 'Reduced']
    first = dict(zip([c['label'] if isinstance(c, dict) else c for c in table['columns']],
                     table['rows'][0], strict=True))
    held = kept.screen_of(screened['Flight Screened'])
    used, mask = kept.averaging_of(held), kept.mask_of(held)
    whole = mask.frame_starts(used.frame_length, used.hop, channel=0).size
    assert whole < used.frames, 'the mask takes some'
    assert first['Frames available'] == str(used.frames)
    assert first['Frames used, nothing masked in them'] == str(whole)
    assert not {'Frames with nothing masked', 'Frames averaged'} & set(first)


def test_a_reduction_waits_when_its_record_was_worked_on_since(screened):
    run(screened, REDUCE, derivation='Record')
    assert not [each for each in waits(screened, 'reduce')]
    act(screened, 'offset', 'remove_mean')
    assert waits(screened, 'reduce'), 'the spectra are of the record as it was'
    run(screened, REDUCE, derivation='Record')
    assert not waits(screened, 'reduce')


def test_a_replay_fails_when_the_record_is_changed(screened):
    run(screened, REDUCE, derivation='Record')
    screened['Flight'].ordinate[0, 100] += 1.0
    assert replayed(screened) != 'Every step gave what was recorded, to the bit'
    assert waits(screened, 'screen')


def test_a_record_that_was_not_screened_is_said_to_be(project):
    views = run(project, REDUCE, derivation='Record')
    assert any('Record not screened' in row[0] for view in views
               if view['title'] == 'Found while reducing' for row in view['rows'])
    (said,) = [each for each in waits(project, 'reduce') if 'not screened' in each[1]]
    assert said[3]
    run(project, 'project.accept_derivation_finding', finding=said[1], by='A Person')
    assert not waits(project, 'reduce')


def test_reducing_the_screened_copy_settles_a_reduction_of_the_record(project):
    run(project, REDUCE, derivation='Record')
    run(project, SCREEN, derivation='Record')
    run(project, REDUCE, derivation='Record')
    assert not waits(project, 'reduce')


def test_a_reduction_records_what_is_open_in_its_quality(screened):
    # the shape the check before an issue reads: a finding's own dictionary, and its severity
    def recorded():
        run(screened, REDUCE, derivation='Record')
        return [each for entry in screened['Record'].steps[-1]['quality']
                for each in entry.get('findings', ())]

    first = recorded()
    assert [each['kind'] for each in first] == ['offset', 'spike', 'kurtosis'], \
        'each once, not once a spectrum, and not those whose default is in force'
    for each in first:
        assert each['severity'] == 'look' and each['record_name'] == 'Flight Screened'
        assert each['details']['sheet'].startswith('In Flight Screened, channel ')
        SpecifyFinding.from_dict({k: v for k, v in each.items() if k != 'severity'})
    act(screened, 'offset', 'remove_mean')
    assert 'offset' in {each['kind'] for each in first}
    assert 'offset' not in {each['kind'] for each in recorded()}


def test_accepting_a_finding_at_screen_settles_it_at_reduce(screened):
    run(screened, REDUCE, derivation='Record')
    for said in [each[1] for each in waits(screened, 'screen')]:
        run(screened, 'project.accept_derivation_finding', finding=said, by='A Person')
    assert not waits(screened)


def test_too_few_frames_wait_at_reduce(screened):
    run(screened, REDUCE, derivation='Record', frame_s=4.0, spectrum='density')
    assert any('Few averages' in said for _s, said, _a, _y in waits(screened, 'reduce'))
    run(screened, REDUCE, derivation='Record', spectrum='density')
    assert not waits(screened, 'reduce')


def test_the_mark_of_a_simulated_record_is_carried():
    p = life({'Model': flawed(SIM)})
    run(p, SCREEN, derivation='Record')
    act(p, 'offset', 'remove_mean', name='Model Screened')
    run(p, REDUCE, derivation='Record')
    run(p, REDUCE, derivation='Record', spectrum='maximax')
    for name in set(p) - {'Life', 'Record'}:
        assert p[name].source == SIM, name
    p = life({'Unknown': flawed(None)})
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    assert p['Unknown Screened PSDs'].source is None


def test_the_marks_a_comment_holds_are_carried():
    h = history(noise(2))
    h.comment = ['model prediction: acceleration'] * 2
    p = life({'Model': h})
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    for name in ('Model Screened', 'Model Screened PSDs', 'Model Screened CPSDs'):
        assert all(text.startswith('model prediction') for text in p[name].comment), name


def test_a_maximax_is_the_highest_of_short_spectra():
    x = noise(1)
    x *= np.linspace(1.0, 5.0, x.shape[1])
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    act(p, 'unsteady', 'maximax')
    run(p, REDUCE, derivation='Record', stretch_s=2.0)
    made = p['Flight Screened Maximax PSDs']
    assert 'Flight Screened PSDs' not in p
    copy = p['Flight Screened']
    n = 2 * RATE // 8
    each = Averaging(n, overlap=0.5, frames=15)
    direct = np.max([masked_psds(copy, None, Averaging(
        n, overlap=0.5, frames=each.frames, start=float(k))).spectrum.ordinate[0]
        for k in range(39)], axis=0)
    np.testing.assert_allclose(made.ordinate[0], direct, rtol=1e-12)
    (entry,) = p['Record'].steps[-1]['quality']
    assert (entry['stretches'], entry['stretches_unmasked'], entry['frames']) == (39, 39, 15)
    assert any('reads high' in note for note in entry['notes'])
    with pytest.raises(ProtocolError, match='Truncate'):
        run(p, SCREEN, derivation='Record')
        act(p, 'unsteady', 'split')


# ---- Suggest --------------------------------------------------------------------------------


def test_what_is_suggested_comes_with_its_reason(screened, validate):
    views = run(screened, 'project.suggest_reduction', derivation='Record')
    wire_views(views, validate)
    row = views[1]['rows'][0]
    assert row[1] == 'Use' and 'whole frames' in row[4] and 'replicate' in row[4]


def test_a_record_mostly_masked_is_suggested_left_out(screened):
    x = noise(2)
    x[1, :15000] = np.nan
    screened.add('Broken', history(x))
    run(screened, SCREEN, source='Broken')
    rows = run(screened, 'project.suggest_reduction', source='Flight Screened',
               more='Broken Screened')[1]['rows']
    assert [row[1] for row in rows] == ['Use', 'Leave out']
    assert '% of it is data' in rows[1][4]
    assert 'Broken Screened PSDs' not in screened, 'a suggestion does nothing'


def test_the_buttons_beside_a_field_answer_a_value_and_why(screened):
    state = projects.OpenProject(screened)
    said = projects.specify_suggestion(state, 'project.frame_length', {'derivation': 'Record'})
    assert said['value'] == 1.0 and 'whole frames' in said['reason']
    said = projects.specify_suggestion(state, 'project.high_pass_corner',
                                       {'data': 'Flight Screened'})
    assert said['value'] == pytest.approx(10.0 / 40.0) and 'length' in said['reason']
    screened.add('Pulse', pulses())
    run(screened, SCREEN, source='Pulse', signal='pyroshock')
    said = projects.specify_suggestion(state, 'project.high_pass_corner',
                                       {'data': 'Pulse Screened'})
    assert said['value'] == pytest.approx(1.024) and said['value'] <= highest_high_pass(1024.0)


# ---- the workspace --------------------------------------------------------------------------


def test_the_stages_offer_the_operations_and_list_what_waits(screened):
    for kind in ('random', 'random_and_tones', 'shock', 'replication'):
        assert SCREEN in env.offered_at('screen', kind)
        assert REDUCE in env.offered_at('reduce', kind)
        for stage in ('screen', 'reduce'):
            assert env.offered_at(stage, kind)[-1] == 'project.add_derivation_step'
    waiting = run(screened, 'project.derivation_stages', derivation='Record')[1]
    held = [row for row in waiting['rows'] if row[0] == 'Screen']
    assert not held, 'what a screen finds of the data is a caution, and waits for nobody'
    held = waits(screened, 'screen')
    assert len(held) == 5 and all(accepts for *_rest, accepts in held)
    assert any('Take the mean out' in action and ', with Apply Action, finding' in action
               for _stage, _said, action, _accepts in held)


def test_a_request_through_the_service_records_what_was_sent(project, monkeypatch, validate):
    call = request(project, monkeypatch, 'helper')
    out = call({'op': SCREEN, 'params': {'derivation': 'Record', 'signal': 'random'}})
    wire_views(out['views'], validate)
    (step,) = project['Record'].steps
    assert step['chosen']['signal'] == {'by': 'agent', 'name': 'helper'}
    assert step['chosen']['source'] == {'by': 'default'}


def test_nothing_named_and_no_derivation_is_refused(project):
    for op in (SCREEN, REDUCE, 'project.suggest_reduction'):
        with pytest.raises(ProtocolError, match='name a time history'):
            run(project, op)
        with pytest.raises(ProtocolError, match='named twice'):
            run(project, op, source='Flight', more='Flight')


# ---- files ----------------------------------------------------------------------------------


def _wav(tmp_path):
    from scipy.io import wavfile

    wavfile.write(tmp_path / 'run.wav', RATE, (noise(2).T * 3000).astype(np.int16))
    return tmp_path / 'run.wav', {}


def _mat(tmp_path):
    from scipy.io import savemat

    savemat(tmp_path / 'run.mat', {'accel': noise(2).T, 'fs': float(RATE)})
    return tmp_path / 'run.mat', {'format': 'mat_arrays', 'data': 'accel', 'sample_rate': 'fs',
                                  'units': 'g'}


def _rpc(tmp_path):
    from test_import_recordings import rpc_file

    return rpc_file(tmp_path / 'run.rsp', noise(2)[:, :2048]), {}


def _tdms(tmp_path):
    pytest.importorskip('nptdms')
    from test_import_recordings import tdms_file, waveform

    return tdms_file(tmp_path / 'run.tdms', [
        ('Run', '1Z+', noise(1)[0], waveform('g'))]), {}


def _asd(tmp_path):
    (tmp_path / 'levels.csv').write_text('Frequency [Hz],ASD [g^2/Hz]\n20,0.01\n80,0.04\n'
                                         '350,0.04\n2000,0.007\n')
    return tmp_path / 'levels.csv', {}


def _srs(tmp_path):
    (tmp_path / 'shock.csv').write_text('Natural Frequency [Hz],SRS [g],Q\n100,20,10\n'
                                        '1000,500,10\n10000,500,10\n')
    return tmp_path / 'shock.csv', {}


def _punch(tmp_path):
    from test_import_spectra import punch

    return punch(tmp_path / 'run.pch', 'ACCELERATION', 'TIME',
                 np.arange(1024) / 1024.0), {'units': 'm/s**2'}


@pytest.mark.parametrize(('write', 'source_class', 'recorded'), [
    (_wav, 'field', True), (_mat, 'field', True), (_rpc, 'lab', True), (_tdms, 'field', True),
    (_asd, 'table', False), (_srs, 'table', False), (_punch, 'model', True)])
def test_a_file_of_each_new_kind_becomes_a_source_of_an_event(tmp_path, write, source_class,
                                                              recorded):
    path, options = write(tmp_path)
    p = life({'First': history(noise(1))})
    _state, added = projects.import_file(projects.OpenProject(p),
                                         {'path': str(path), 'units': options})
    name = next(each for each in added if projects.kind_of(p[each]) != 'channel_table')
    # a sound file states no unit, nor does this punch file for its rotations
    silent = {'data_unit': 'not stated'} if write in (_wav, _punch) else {}
    run(p, 'project.add_environment_source', event='Cruise', source=name,
        source_class=source_class, **silent)
    listed = p['Life'].event('Cruise')['sources'][-1]
    assert (listed['object'], listed['class']) == (name, source_class)
    if recorded:
        run(p, SCREEN, source=name, derivation='Record')
        assert kept.screen_of(p[f'{name} Screened']) is not None
    assert (p[name].source == SIM) == (write is _punch)


def test_a_screen_that_is_damaged_is_no_screen():
    h = kept.with_screen(history(noise(1)), {'findings': [], 'mask': None})
    assert kept.screen_of(h) is not None
    own = h.comment[0]
    h.comment = [own[:-5]]
    assert kept.screen_of(h) is None
    head, line = own.split('\n')
    held = json.loads(line[len(kept.MARKER):])
    held['of']['samples'] += 1
    h.comment = [f'{head}\n{kept.MARKER}{json.dumps(held)}']
    assert kept.screen_of(h) is None


def test_what_a_step_made_belongs_to_the_event_for_the_steps_after_it():
    """A reduced record is the event's source, as measured: it takes the class, the weight and
    the uncertainty the event states, and nobody is told it is not listed."""
    p = life({'Flight': flawed(), 'Other': flawed()}, sources=['Flight'])
    run(p, 'project.remove_environment_source', event='Cruise', name='Flight')
    run(p, 'project.add_environment_source', event='Cruise', source='Flight',
        source_class='field', weight=2.0, uncertainty_db=3.0)
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, source='Flight Screened', derivation='Record')
    made = p['Record'].steps[-1]['produced'][0]['name']
    for op_id in ('project.derive_specification', 'project.combine_sources'):
        given = {'keep': True} if op_id.endswith('sources') else {}
        run(p, op_id, source=made, records='1', sigma_db=3.0, derivation='Record', **given)
        step = p['Record'].steps[-1]
        said = str([step['note'], step['quality']])
        assert 'not listed' not in said and "'class': 'field'" in said
        assert '3 dB of uncertainty added' in said
    # what no step of the derivation made is still said, and so is one edited since
    run(p, REDUCE, source='Other')
    apart = next(name for name in p if name.startswith('Other '))
    run(p, 'project.derive_specification', source=apart, records='1', sigma_db=3.0,
        derivation='Record')
    assert f'{apart} is not listed as a source of Cruise' in p['Record'].steps[-1]['note']
    p[made].ordinate[0] *= 2.0
    run(p, 'project.derive_specification', source=made, records='1', sigma_db=3.0,
        derivation='Record')
    step = next(each for each in reversed(p['Record'].steps)
                if each['operation'] == 'project.derive_specification'
                and each['reads'][0]['name'] == made)
    assert f'{made} is not listed as a source of Cruise' in step['note']


def test_what_reduce_made_is_made_again_by_its_step(screened):
    run(screened, REDUCE, source='Flight Screened', derivation='Record')
    for entry in screened['Record'].steps[-1]['produced']:
        with pytest.raises(ValueError, match="what step 2 of 'Record' made"):
            screened.refresh(entry['name'])


def test_few_averages_scatter_by_what_the_frames_are_worth():
    """Deeply overlapped frames are many and worth few: the table and the finding say both
    counts, and the scatter is of the second."""
    p = life({'Flight': history(noise(1, 6))})
    views = run(p, REDUCE, source='Flight', frame_s=2.0, overlap=75.0, derivation='Record')
    (table,) = [view for view in views if view.get('title') == 'Reduced']
    first = dict(zip([c['label'] if isinstance(c, dict) else c for c in table['columns']],
                     table['rows'][0], strict=True))
    (entry,) = p['Record'].steps[-1]['quality']
    assert (entry['frames'], entry['equivalent_frames']) == (9, pytest.approx(4.94, abs=0.05))
    assert first['Independent frames they are worth'] == f'{entry["equivalent_frames"]:.3g}'
    (few,) = [each for each in entry['findings'] if each['kind'] == 'few_averages']
    assert (few['measured'], few['limit']) == (9.0, 32.0)
    assert f'{100 / entry["equivalent_frames"] ** 0.5:.0f} % of itself' in few['effect']


def test_leaving_a_finding_as_it_is_makes_no_later_step_stale(screened):
    run(screened, REDUCE, derivation='Record')
    was = [said for _s, said, _a, _y in waits(screened)]
    act(screened, 'offset', 'keep', by='A. Person', why='the offset is real')
    assert not [said for _s, said, _a, _y in waits(screened)
                if said not in was and 'worked on at Screen' in said]
    step = screened['Record'].steps[-1]
    assert 'Decided by A. Person: the offset is real.' in step['note']
    # one that changes what is read does
    act(screened, 'offset', 'remove_mean')
    assert [said for _s, said, _a, _y in waits(screened) if 'worked on at Screen' in said]


def test_several_findings_are_accepted_together_and_each_recorded(screened):
    said = [each[1] for each in waits(screened, 'screen')]
    assert len(said) > 1
    run(screened, 'project.accept_derivation_finding', derivation='Record',
        finding='\n'.join(said), by='A. Person', text='all seen')
    held = screened['Record'].acceptances
    assert [each['finding'] for each in held] == said
    assert {(each['by'], each['text']) for each in held} == {('A. Person', 'all seen')}
    assert not waits(screened, 'screen')


# ---- what is lost to every channel at once ---------------------------------------------------


def dropped(channels=24):
    """A record that lost the same three samples of every channel, and three more of the last."""
    x = np.concatenate([noise(k + 1)[:1] for k in range(channels)])
    x[:, 5000:5003] = np.nan
    x[-1, 7000:7003] = np.nan
    return history(x)


def missing(p):
    return [each for each in kept.screen_of(p['Flight Screened'])['findings']
            if each['kind'] == 'missing']


def test_samples_lost_to_every_channel_are_one_finding_that_names_them():
    p = life({'Flight': dropped()})
    run(p, SCREEN, derivation='Record')
    every, last = missing(p)
    labels = [p['Flight'].record_label(k) for k in range(24)]
    assert every['channel'] is None and every['channel_name'].split(', ') == labels[:-1]
    assert last['channel'] == 23 and last['channel_name'] == labels[-1]
    assert every['measured'] == 3 and last['measured'] == 6
    # what is done about it is done to each of them, and to no other
    act(p, 'missing', 'interpolate')
    mask = kept.mask_of(kept.screen_of(p['Flight Screened']))
    assert mask.valid[:-1, 5000:5003].all() and not mask.valid[-1, 5000:5003].any()


def test_a_finding_of_several_channels_waits_until_each_is_left_out():
    p = life({'Flight': dropped(3)})
    run(p, SCREEN, derivation='Record')
    screen_ = kept.screen_of(p['Flight Screened'])
    at, held = next((k, each) for k, each in enumerate(screen_['findings'])
                    if each['kind'] == 'missing')
    held['carried'] = True                          # so that it waits, whatever its default
    assert kept.finding_of(held).channels == (0, 1)

    def waiting(gone):
        said = {**screen_, 'findings': [*screen_['findings'], *(
            {**held, 'kind': 'dead', 'channel': k, 'action': 'reject_channel', 'details': {}}
            for k in gone)]}
        return at + 1 in [number for number, _finding, _said in kept.waiting(said)]

    assert waiting(()) and waiting((0,)) and waiting((0, 2)) and not waiting((0, 1))


# ---- what a screen found, on the record's plot and in the results ----------------------------


def test_a_screened_record_is_drawn_with_what_was_found_marked_on_it(screened, validate):
    from hertzforge.service import show

    said = show.show(screened, ['Flight Screened'], {}, None)
    marked = said['views'][0]['regions']
    held = kept.screen_of(screened['Flight Screened'])['findings']
    lost = next(each for each in held if each['kind'] == 'gap')
    region = next(each for each in marked if each['label'].startswith('Lost samples'))
    assert region['kind'] == 'segment' and region['status'] == 'info'
    assert [region['x0'], region['x1']] == list(lost['times'][0])
    spikes = [each for each in marked if each['label'] == 'Spikes, 2Z+']
    assert len(spikes) == 2 and {each['status'] for each in spikes} == {'warn'}
    # each kind on a caption row of its own
    assert len({each['level'] for each in marked}) == len({each['label'] for each in marked})
    wire_views(said['views'], validate)
    # the channels picked, with what is of every one
    first = show.show(screened, ['Flight Screened'], {'Flight Screened': [0]}, None)
    assert {each['label'] for each in first['views'][0]['regions']} == {'Lost samples'}
    # a record nobody screened has none, and a form's own regions are not covered
    assert 'regions' not in show.show(screened, ['Flight'], {}, None)['views'][0]
    framed = show.show(screened, ['Flight Screened'], {}, None, {'averaging': {}})
    assert not [each for each in framed['views'][0]['regions'] if each['kind'] == 'segment']


def test_findings_that_differ_in_channel_alone_are_one_row_with_their_count(validate):
    x = noise(6, 20)
    x[:5] += np.arange(1.0, 6.0)[:, None]
    p = life({'Flight': history(x)})
    views = run(p, SCREEN, derivation='Record')
    wire_views(views, validate)
    table = views[1]
    offset, = (dict(zip(table['columns'], row, strict=True)) for row in table['rows']
               if row[1] == 'Offset')
    assert offset['Times found'] == '5' and offset['Channel'] == \
        '5 channels: 1Z+, 2Z+, 3Z+ and 2 more'
    held = kept.screen_of(p['Flight Screened'])['findings']
    sizes = [each['measured'] for each in held if each['kind'] == 'offset']
    assert len(sizes) == 5 and offset['Measured'].startswith(
        f'{min(sizes):.4g} to {max(sizes):.4g} standard deviations')
    # its numbers are what Apply Action takes, for all of them at once
    run(p, APPLY, data='Flight Screened', findings=offset['Finding'], action='remove_mean',
        derivation='Record')
    held = kept.screen_of(p['Flight Screened'])['findings']
    assert [each['action'] for each in held if each['kind'] == 'offset'] == ['remove_mean'] * 5


def test_many_records_are_a_row_each_and_those_alike_are_one(validate):
    """Twenty-four records gave twenty-four cards of the same lines."""
    p = life({'Bad': flawed(), **{f'Flight {k}': history(noise(2, 20, seed=k))
                                  for k in range(1, 7)}})
    views = run(p, SCREEN, derivation='Record')
    wire_views(views, validate)
    assert not [view for view in views if view['view'] == 'reading'
                and view['title'].endswith('Screened')]
    table = next(view for view in views if view['title'] == 'Screened')
    rows = [dict(zip(table['columns'], row, strict=True)) for row in table['rows']]
    assert sum(int(row['Records']) for row in rows) == 7
    clean = next(row for row in rows if row['Findings'] == '0')
    assert clean['Records'] == '6' and clean['Record'].startswith('6 records: Flight 1 Screened')
    found = next(view for view in views if view['title'] == 'Found')
    assert {row[0] for row in found['rows']} == {'Bad Screened'}


@pytest.mark.parametrize('late', [0.001, 0.061, -0.035])
def test_align_moves_nothing_by_a_whole_period_of_a_signal_that_repeats(late):
    t = np.arange(32 * 4096) / 4096.0
    r = np.random.default_rng(3)
    size, turn = r.uniform(0.3, 1.0, 30), r.uniform(0.0, 6.28, 30)
    x = [sum(a * np.sin(2.0 * np.pi * 50.0 * k * (t - by) + b)
             for k, (a, b) in enumerate(zip(size, turn, strict=True), 1))
         + 0.05 * r.standard_normal(t.size) for by in (0.0, late)]
    p = life({'Flight 7': history(np.asarray(x), rate=4096.0)})
    run(p, SCREEN, source='Flight 7', shared='1 2', derivation='Record')
    name = p['Record'].steps[-1]['produced'][0]['name']
    found = kept.screen_of(p[name])['findings']
    assert 'skew' not in [each['kind'] for each in found]
    (at,) = [k for k, each in enumerate(found, 1) if each['kind'] == 'skew_not_determined']
    assert 'repeats' in kept.finding_of(found[at - 1]).effect
    was = np.array(p[name].ordinate)
    with pytest.raises(ProtocolError):
        run(p, APPLY, data=name, findings=str(at), action='align', derivation='Record')
    assert np.array_equal(p[name].ordinate, was)


@pytest.mark.parametrize('size', [1e61, 1e200, 1e307, -1e307])
def test_a_sample_too_large_to_screen_is_named(size):
    x = noise(2)
    x[1, 5120] = size
    p = life({'Flight 7': history(x)})
    before = dict(p)
    with pytest.raises(ProtocolError) as said:
        run(p, SCREEN, source='Flight 7', derivation='Record')
    words = said.value.message
    assert said.value.code == 'refused', words
    assert 'Flight 7' in words and '2Z+' in words and '10 s' in words, words
    assert dict(p) == before and not p['Record'].steps


def test_a_large_sample_that_can_be_screened_is():
    p = life({'Flight 7': history(noise(2) * 1e59)})
    run(p, SCREEN, source='Flight 7', derivation='Record')
    assert kept.screen_of(p[p['Record'].steps[-1]['produced'][0]['name']]) is not None


def test_a_suggestion_that_changes_nothing_is_what_the_form_holds(screened):
    # '1 s, in place of 0 s', where 0 is the record's own and already 1 s
    state = projects.OpenProject(screened)
    form = {'derivation': 'Record', 'frame_s': 0.0, 'overlap': 50.0}
    said = projects.specify_suggestion(state, 'project.frame_length', form)
    assert said['value'] == 0.0 and 'already the 1 s suggested' in said['reason']
    said = projects.specify_suggestion(state, 'project.frame_length', {**form, 'overlap': 75.0})
    assert said['value'] == 1.0, 'with a frame given the overlap is the form\'s, and it differs'
    said = projects.specify_suggestion(state, 'project.frame_length', {**form, 'frame_s': 0.5})
    assert said['value'] == 1.0
    said = projects.specify_suggestion(state, 'project.high_pass_corner',
                                       {'data': 'Flight Screened', 'corner_hz': 0.0})
    assert said['value'] == 0.0 and 'already stands for the one suggested, 0.25 Hz' in said['reason']


def test_a_record_of_one_channel_has_no_table_for_several_shakers(screened):
    screened.add('Alone', history(noise(1)))
    run(screened, SCREEN, source='Alone')
    alone = run(screened, 'project.suggest_reduction', source='Alone Screened')
    assert not any('several-shaker' in each.get('title', '') for each in alone)
    both = run(screened, 'project.suggest_reduction', source='Flight Screened')
    assert any('several-shaker' in each.get('title', '') for each in both)


def test_the_reason_a_finding_is_left_for_is_taken_under_the_name_the_card_sends():
    """The card of a finding sends what was typed as `text`; it was refused as no setting."""
    p = life({'Flight': flawed()})
    run(p, 'project.screen_data', derivation='Record')
    run(p, APPLY, data='Flight Screened', findings=number(p, 'spike'), action='keep',
        derivation='Record', text='Hand set down')
    assert p['Record'].steps[-1]['params']['why'] == 'Hand set down'
    with pytest.raises(ProtocolError, match='does not have'):
        run(p, APPLY, data='Flight Screened', findings='1', action='keep', derivation='Record',
            words='x')
