"""A band its data only partly covers holds what it has over its whole width and reads low, so no
level somebody tests to is taken from one. A flat spectrum on lines from 20 to 2,000 Hz, banded
at every spacing the workspace offers, goes in by each way a banded spectrum can enter a
derivation, and what comes out is held to the flat level at every band."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, Psd
from hertzforge.core.derivation import open_findings, replay
from hertzforge.service import band_ends
from hertzforge.service.protocol import ProtocolError

from . import test_specify_mimo as mimo
from . import test_specify_mission as mission
from .specify_requests import made_since
from .test_specify_end_to_end import said

LINES = np.arange(20.0, 2001.0, 4.0)
G = 9.80665
FLAT = 0.01 * G ** 2
SPACINGS = (1, 3, 6, 12, 24)
COMBINE, SHAPE = 'project.combine_sources', 'project.shape_profile'
LEFT_OUT, UNKNOWN = 'end_bands_left_out', 'end_bands_not_known'
ONE = {'statistic': 'envelope'}


def flat(dofs=('1X+',), matrix=False):
    n = len(dofs)
    if matrix:
        pairs = [(a, b) for a in dofs for b in dofs]
        values = [np.full(LINES.size, FLAT * (1.0 if a == b else 0.3), dtype=complex)
                  for a, b in pairs]
        made = Psd(LINES, np.array(values), response_dof=[a for a, _b in pairs],
                   reference_dof=[b for _a, b in pairs], ordinate_dim='acceleration**2/frequency')
        made.statistical_dof = np.full(n * n, 400.0)
    else:
        made = Psd(LINES, np.full((n, LINES.size), FLAT), response_dof=list(dofs),
                   ordinate_dim='acceleration**2/frequency')
    made.source = HARDWARE
    return made


def banded(per_octave, *, step='', **how):
    """A project with the flat spectrum, its bands and a derivation of it: the bands made in
    Analysis, by a `step` of the derivation, or `by hand`, as a record made before Octave Bands was
    a step holds them."""
    p = Project('Flat')
    p.add('Flat', flat(**how))
    params = {'spectrum': 'Flat', 'per_octave': per_octave}
    if step == 'step':
        mimo.started(p, ['Flat'])
        name, _views = mimo.made_by(p, 'project.octave_bands', keep=True, **params)
        return p, name
    name = p.compute_octave('Flat', per_octave)
    mimo.started(p, ['Flat'])
    if step:
        person = {'by': 'person', 'name': None}
        p.append_step('Record', 'reduce', 'project.octave_bands', params,
                      dict.fromkeys(params, person), ['Flat'], [name], 'octave bands',
                      by_hand=True, recorded_by=person)
    return p, name


def test_several_spectra_are_banded_alike_in_one_step_or_none_of_them():
    p = Project('Flat')
    dofs = ('1X+', '1Y+', '1Z+')
    twice = flat(dofs)
    twice.ordinate = 2.0 * twice.ordinate
    for name, held in (('Flat', flat(dofs)), ('Twice', twice), ('One Line', Psd(
            [100.0], [[FLAT]], response_dof=['1X+'], ordinate_dim='acceleration**2/frequency'))):
        p.add(name, held)
    mimo.started(p, ['Flat', 'Twice'])
    asked = {'spectrum': 'Flat', 'per_octave': 6, 'keep': True, 'derivation': 'Record'}
    before = set(p)
    for more, said_of in (('Twice\nFlat', 'named twice'), ('Twice\nNone', 'no object'),
                          ('Twice\nOne Line', 'need a spectrum with frequency lines')):
        with pytest.raises(ProtocolError, match=said_of):
            mimo.run(p, 'project.octave_bands', more=more, **asked)
    assert set(p) == before and not p['Record'].steps

    mimo.run(p, 'project.octave_bands', more='Twice', records='1, 3', **asked)
    (step,) = p['Record'].steps
    made = [each['name'] for each in step['produced']]
    assert made == ['Flat 1/6 Octave', 'Twice 1/6 Octave']
    assert [(each['param'], each['name']) for each in step['reads']] == [
        ('spectrum', 'Flat'), ('more', 'Twice')]
    # each as it is banded alone, and a flat spectrum keeps its level in a band it fills
    alone = p.compute_octave('Twice', 6, records=[0, 2])
    np.testing.assert_array_equal(p[made[1]].ordinate, p[alone].ordinate)
    at = np.argmin(np.abs(p[made[0]].abscissa - 200.0))
    for name, level in zip(made, (FLAT, 2.0 * FLAT), strict=True):
        assert list(p[name].response_dof) == ['1X+', '1Z+']
        assert np.real(p[name].ordinate[:, at]) == pytest.approx(level, rel=0.05)
    assert replay(p, p['Record'])['matches']


def low_by(data):
    """How far the lowest level of any band of any channel is under the flat one, dB."""
    rows = [k for k in range(data.num_records)
            if data.reference_dof is None or data.reference_dof[k] in (None, data.response_dof[k])]
    levels = np.real(np.asarray(data.ordinate)[rows])
    return float(np.max(10.0 * np.log10(FLAT / levels[levels > 0.0])))


def kinds(p):
    return [each.kind for each in mimo.found(mimo.last(p))]


def test_the_banding_itself_keeps_whole_bands_and_reads_low_at_its_ends():
    p, name = banded(6)
    assert low_by(p[name]) > 10.0


@pytest.mark.parametrize('step', ['', 'step', 'by hand'])
@pytest.mark.parametrize('per_octave', SPACINGS)
def test_a_limit_and_its_profile_use_no_band_partly_covered(per_octave, step):
    p, name = banded(per_octave, step=step)
    limit, views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    assert low_by(p[limit]) < 0.1
    assert len(p[limit].abscissa) < len(p[name].abscissa)
    (finding,) = [each for each in mimo.found(mimo.last(p)) if each.kind == LEFT_OUT]
    assert finding.severity == 'note' and '% covered' in finding.effect
    assert finding.details['left_out'] and 'was not used' in str(views)
    profile, _views = mimo.made_by(p, SHAPE, max_breakpoints=12, limit=limit, keep=True)
    assert low_by(p[profile]) < 0.1
    assert UNKNOWN not in kinds(p), 'the limit read its own sources'
    # and a spectrum of one record shaped with no limit taken first
    profile, _views = mimo.made_by(p, SHAPE, max_breakpoints=12, limit=name, keep=True)
    assert low_by(p[profile]) < 0.1 and LEFT_OUT in kinds(p)


@pytest.mark.parametrize('per_octave', SPACINGS)
def test_derive_specification_uses_none(per_octave):
    p, name = banded(per_octave)
    made, views = mimo.made_by(p, 'project.derive_specification', source=name, **ONE)
    assert low_by(p[made]) < 0.1 and LEFT_OUT in kinds(p)
    # nor alone, outside a derivation, where it says so all the same
    before = dict(p)
    views = mimo.run(p, 'project.derive_specification', source=name, **ONE)
    (alone,) = made_since(p, before)
    assert low_by(p[alone]) < 0.1 and 'was not used' in str(views)


@pytest.mark.parametrize('per_octave', SPACINGS)
@pytest.mark.parametrize(('op', 'given'), [
    (mimo.ANNEX, {**mimo.SAME, 'averages': '200'}),
    (mimo.LIMIT, {'statistic': 'envelope', 'averages': '200'}),
    ('project.reference_from_levels', {'cross': 'none'})])
def test_a_reference_for_several_shakers_uses_none(per_octave, op, given):
    p, name = banded(per_octave, dofs=('1X+', '2Y+', '3Z+'), matrix=True)
    made, _views = mimo.made_by(p, op, source=name, **given)
    assert low_by(p[made]) < 0.1 and LEFT_OUT in kinds(p)


@pytest.mark.parametrize('per_octave', SPACINGS)
def test_a_life_and_its_test_use_none(per_octave):
    p, name = banded(per_octave)
    given = {**mission.TEST, 'spectra': name, 'together': 'series'}
    _none, views = mission.make(p, mission.om.LIFE, **{**mission.LIFE, 'spectra': name})
    assert LEFT_OUT in kinds(p) and 'was not used' in str(views)
    top = max(max(each['x']) for each in views[0]['series'])
    left = mimo.found(mimo.last(p))[0].details['left_out']
    assert top < max(low for low, _high, _share in left)
    test, _views = mission.make(p, mission.om.TEST, test_duration=600.0, **given)
    assert p[test].abscissa[-1] <= top * (1.0 + 1e-9)


def test_a_matrix_mapped_to_the_control_points_uses_none(field):
    source = field.compute_octave('Field', 12)
    made, _views = mimo.made_by(field, mimo.MAP, **{**mimo.MAPPED, 'source': source})
    assert LEFT_OUT in kinds(field)
    (left,) = [each for each in mimo.found(mimo.last(field)) if each.kind == LEFT_OUT]
    for low, high, _share in left.details['left_out']:
        assert not ((field[made].abscissa > low) & (field[made].abscissa < high)).any()


bar, field = mimo.bar, mimo.field


@pytest.mark.parametrize('per_octave', SPACINGS)
def test_bands_from_elsewhere_ask_for_a_look_since_their_cover_is_not_known(per_octave):
    p, name = banded(per_octave)
    other = Project('Other')
    other.add('Table', p[name])
    mimo.started(other, ['Table'])
    limit, views = mimo.made_by(other, COMBINE, source='Table', keep=True, **ONE)
    (finding,) = [each for each in mimo.found(mimo.last(other)) if each.kind == UNKNOWN]
    assert finding.severity == 'look' and 'reads low' in finding.effect
    assert 'reads low' in str(views) and limit in other
    # the band the finding asks for leaves them out, and the limit is then right
    inside = p[name].abscissa[1:-1]
    limit, _views = mimo.made_by(other, COMBINE, source='Table', keep=True, low=inside[0],
                                 high=inside[-1], **ONE)
    assert low_by(other[limit]) < 0.1


def test_the_same_ends_of_several_spectra_are_one_finding_that_names_them():
    p = Project('Flights')
    names = []
    for k in (1, 2, 3):
        flight = flat()
        flight.ordinate = flight.ordinate * (1.0 + k * 1e-9)    # records of their own, not copies
        p.add(f'Flight {k}', flight)
        names.append(p.compute_octave(f'Flight {k}', 6))
    mimo.started(p, ['Flight 1', 'Flight 2', 'Flight 3'])
    mimo.made_by(p, COMBINE, source=names[0], more='\n'.join(names[1:]), keep=True, **ONE)
    (finding,) = [each for each in mimo.found(mimo.last(p)) if each.kind == LEFT_OUT]
    assert finding.details['records'] == names and all(name in finding.effect for name in names)


def test_spectra_on_lines_and_whole_bands_are_as_they_were():
    p = Project('Lines')
    p.add('Flat', flat())
    mimo.started(p, ['Flat'])
    limit, _views = mimo.made_by(p, COMBINE, source='Flat', keep=True, **ONE)
    assert np.array_equal(p[limit].abscissa, LINES) and not {LEFT_OUT, UNKNOWN} & set(kinds(p))


def test_the_ends_are_held_flat_only_where_a_person_says_so():
    p, name = banded(6)
    limit, _views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    first, last = p[limit].abscissa[[0, -1]]
    asked = {'limit': limit, 'low': 15.0, 'high': 2000.0, 'keep': True, 'max_breakpoints': 12}
    with pytest.raises(ProtocolError, match='nothing is carried past it.*Hold the end levels') \
            as refusal:
        mimo.run(p, SHAPE, derivation='Record', **asked)
    assert '"Hold the end levels flat' in str(refusal.value)
    assert 'hold_ends' not in str(refusal.value)
    profile, views = mimo.made_by(p, SHAPE, hold_ends=True, **asked)
    assert p[profile].abscissa[0] == pytest.approx(15.0)
    assert p[profile].abscissa[-1] == pytest.approx(2000.0)
    assert low_by(p[profile]) < 0.1
    step = mimo.last(p)
    assert step['chosen']['hold_ends'] == {'by': 'person'}
    (held,) = [each['ends_held'] for each in step['quality'] if 'ends_held' in each]
    assert [(each['end'], each['level_from_hz'], each['to_hz']) for each in held] == [
        ('first', pytest.approx(first), 15.0), ('last', pytest.approx(last), 2000.0)]
    assert held[1]['octaves'] == pytest.approx(np.log2(2000.0 / last))
    (finding,) = [each for each in mimo.found(step) if each.kind == 'ends_held']
    assert finding.severity == 'look' and 'No data is behind the level there' in finding.effect
    assert 'held flat' in str(views)
    assert '1884 Hz, to 2000 Hz' in finding.effect
    # a band inside the limit extends nothing, whatever the box says
    mimo.made_by(p, SHAPE, max_breakpoints=12, limit=limit, low=100.0, high=1000.0, hold_ends=True, keep=True)
    assert 'ends_held' not in kinds(p)
    assert said(views)


def test_a_tolerance_is_set_on_a_profile_whose_ends_were_held_flat():
    """A tolerance is of the test and not of where its limit was measured. By hand: 2 dB of a
    density is a factor of 10^0.2 = 1.584893, and 5 dB one of 10^0.5 = 3.162278, at every line."""
    from hertzforge.report import derivation, derivation_kinds

    from .test_specify_shakers import accept_all

    p, name = banded(6)
    limit, _views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    first, last = p[limit].abscissa[[0, -1]]
    profile, _views = mimo.made_by(p, SHAPE, limit=limit, low=15.0, high=2000.0, hold_ends=True,
                                   keep=True, max_breakpoints=12)
    views = mimo.run(p, 'project.set_tolerance', derivation='Record', specification=profile,
                     alarm_db=2.0, abort_db=5.0)
    spec = p[profile]
    level = np.real(spec.ordinate)
    for key, factor in (('warning_upper', 1.584893), ('warning_lower', 1 / 1.584893),
                        ('abort_upper', 3.162278), ('abort_lower', 1 / 3.162278)):
        np.testing.assert_allclose(np.real(spec.limits[key]), level * factor, rtol=1e-6)
    # what it assumes, where the band it covers is wider than the limit's
    past = f'measured from {first:.4g} to {last:.4g} Hz'
    assert past in str(views) and '15 to 2000 Hz' in str(views)
    assert past in str(mimo.last(p)['quality'])
    # any other edit in place is run too, and still held against the limit as it was carried out
    mimo.run(p, 'project.scale_specification', derivation='Record', specification=profile,
             decibels=1.0)
    assert not {'profile_under_limit', 'profile_ends_short'} & set(kinds(p))
    assert 'dB over' in str(mimo.last(p)['quality'])
    accept_all(p, 'Record')
    mimo.run(p, 'project.issue_derivation', derivation='Record', by='A. Person', with_open=True)
    issued = p[mimo.last(p)['produced'][-1]['name']]
    held = derivation.content(p['Record'], p['Life'], p)
    assert past in dict(derivation_kinds.kind_facts(held, issued))['Tolerance past the data']


@pytest.mark.parametrize('shape', ['plateau', 'lines'])
def test_an_end_inside_the_limits_end_band_is_inside_the_data(shape):
    """The first band of the limit is centered at 21.13 Hz and starts at 19.95 Hz: 20 Hz asked is
    in it, so nothing is refused, held or left to look at."""
    p, name = banded(6)
    limit, _views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    asked = {'limit': limit, 'shape': shape, 'high': 1000.0, 'keep': True, 'max_breakpoints': 12}
    for hold in (False, True):
        profile, _views = mimo.made_by(p, SHAPE, low=20.0, hold_ends=hold, **asked)
        assert p[profile].abscissa[0] == pytest.approx(20.0)
        assert low_by(p[profile]) < 0.1
        assert 'ends_held' not in kinds(p)
    # both ends in a band's own width, and it is said
    last = p[limit].abscissa[-1]
    _profile, _views = mimo.made_by(p, SHAPE, low=20.0, **{**asked, 'high': last * 1.01})
    assert 'inside the limit\'s end bands' in mimo.last(p)['note']
    with pytest.raises(ProtocolError, match='runs from 21.13 to 1884 Hz.*19 to 1000 Hz was asked'):
        mimo.made_by(p, SHAPE, low=19.0, **asked)


REPLAY = 'project.replay_derivation'


@pytest.mark.parametrize('lines_too', [False, True])
def test_a_record_from_before_the_rule_says_which_bands_are_now_left_out(monkeypatch, lines_too):
    """A level taken over the whole of the bands: run again, the answer names the bands and says
    the rule changed, whether another step reads the lines the bands were made from, and the
    level differs, or none does, and it is the same."""
    p, name = banded(6)
    if lines_too:
        mimo.made_by(p, COMBINE, source='Flat', keep=True, **ONE)
    with monkeypatch.context() as before:
        before.setattr(band_ends, 'SHORT_DB', 1e9)
        limit, _views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    assert low_by(p[limit]) > 10.0 and LEFT_OUT not in kinds(p)
    views = mimo.run(p, REPLAY, derivation='Record')
    (row,) = [each for each in views[0]['rows'] if each['label'] == 'Rule changed']
    left, right = p[name].bin_bounds()
    last = f'{left[-1]:.4g} to {right[-1]:.4g} Hz'
    step = views[-1]['rows'][-1]
    assert step[3] == ('Differs' if lines_too else 'Identical')
    for words in (row['value'], step[5]):
        assert last in words and 'The rule changed after this step was recorded' in words
    assert row['value'].startswith(f'Step {2 if lines_too else 1}. ')


@pytest.mark.parametrize('per_octave', (1, 6))
@pytest.mark.parametrize(('op', 'matrix', 'given'), [
    (COMBINE, False, {**ONE, 'keep': True}), ('project.derive_specification', False, ONE),
    (SHAPE, False, None),
    (mimo.ANNEX, True, {**mimo.SAME, 'averages': '200'}),
    (mimo.LIMIT, True, {'statistic': 'envelope', 'averages': '200'}),
    ('project.reference_from_levels', True, {'cross': 'none'})])
def test_a_step_that_left_bands_out_gives_the_same_when_it_is_run_again(
        per_octave, op, matrix, given):
    p, name = banded(per_octave, matrix=matrix,
                     dofs=('1X+', '2Y+', '3Z+') if matrix else ('1X+',))
    given = {'limit': name, 'keep': True, 'max_breakpoints': 12} if given is None else {'source': name, **given}
    mimo.made_by(p, op, **given)
    assert LEFT_OUT in kinds(p)
    views = mimo.run(p, REPLAY, derivation='Record')
    assert views[0]['rows'][0]['status'] == 'pass', views[-1]['rows']
    assert 'ule changed' not in str(views)


def test_a_life_that_left_bands_out_gives_the_same_when_it_is_run_again():
    p, name = banded(6)
    mission.make(p, mission.om.TEST, test_duration=600.0,
                 **{**mission.TEST, 'spectra': name, 'together': 'series'})
    views = mimo.run(p, REPLAY, derivation='Record')
    assert views[0]['rows'][0]['status'] == 'pass', views[-1]['rows']


def test_the_ends_of_a_limit_typed_back_as_they_are_shown_are_taken():
    """A limit from 30.0004 to 1699.8 Hz is shown as 30 to 1700 Hz, and 30 and 1700 are its ends."""
    from hertzforge.core.shock_environment import _band_lines
    from hertzforge.core.sine_environment import short_of
    from hertzforge.service.ops_specify_random import _cut

    lines = np.r_[30.0004, np.geomspace(40.0, 1000.0, 20), 1699.8]
    data = Psd(lines, np.full((1, lines.size), FLAT), response_dof=['1Z+'],
               ordinate_dim='acceleration**2/frequency')
    cut = _cut(data, 30.0, 1700.0, hold=True)
    assert np.array_equal(cut.data.abscissa, data.abscissa) and not cut.held and not cut.said
    assert _cut(data, 30.0, 1700.0).data.abscissa[-1] == 1699.8
    with pytest.raises(ProtocolError, match='runs from 30 to 1700 Hz.*29.9 to 1701 Hz was asked'):
        _cut(data, 29.9, 1701.0)
    # a shock's profile and a sine limit compare their ends the same way
    assert _band_lines(np.asarray(data.abscissa), (30.0, 1700.0)) == (0, data.abscissa.size)
    curve = SimpleNamespace(label='A', frequency=np.asarray(data.abscissa))
    assert not short_of([curve], (30.0, 1700.0)) and short_of([curve], (29.0, 1700.0))


def test_what_the_data_do_not_fill_is_not_sent_back_to_its_step():
    """Octave Bands done again leaves the same bands out, so it is not said to clear that; and a
    level held past the data is cleared by a band inside them."""
    p, name = banded(6)
    limit, _views = mimo.made_by(p, COMBINE, source=name, keep=True, **ONE)
    mimo.made_by(p, SHAPE, limit=limit, low=15.0, high=2000.0, hold_ends=True, keep=True,
                 max_breakpoints=12)
    ways = {each.kind: each.clearing for each in open_findings(p, p['Record'])}
    assert ways[LEFT_OUT] == ('Nothing to do: the data do not fill those bands, or accept it as '
                              'it is')
    assert ways['ends_held'].startswith('Do step') and 'a band the data cover' in ways['ends_held']


def test_a_specification_derived_over_a_band_runs_to_the_ends_stated():
    """24 to 1,900 Hz asked of 1/6 octave bands. The band about 23.71 Hz runs from 22.39 to
    25.12 Hz and the one about 1,884 Hz from 1,778 to 1,995 Hz, so 24 and 1,900 Hz are each
    inside one, at its level: 0.01 g^2/Hz under 25.12 Hz and 0.04 over it."""
    from hertzforge.core.derivation import replay
    from hertzforge.core.field_limit import gather
    from hertzforge.service.ops_specify_random import against_limit

    p = Project('Stepped')
    lines = np.arange(10.0, 2560.0, 0.02)
    p.add('Flat', Psd(lines, np.where(lines < 25.1189, FLAT, 4.0 * FLAT)[None],
                      response_dof=['1X+'], ordinate_dim='acceleration**2/frequency'))
    p['Flat'].source = HARDWARE
    name = p.compute_octave('Flat', 6)
    held = gather(p[name], band=(24.0, 1900.0), to_ends=True)
    assert held.frequencies[[0, 1, -2, -1]] == pytest.approx([24.0, 26.61, 1883.6, 1900.0], rel=1e-3)
    assert held.levels[0, [0, 1, -1]] / FLAT == pytest.approx([1.0, 4.0, 4.0], rel=0.015)
    # by hand: 0.01 x (25.12 - 24) + 0.04 x (1900 - 25.12) = 75.01 g^2
    assert held.area(held.levels[0]) / G ** 2 == pytest.approx(75.006, rel=1e-3)
    mimo.started(p, ['Flat'])
    made, _views = mimo.made_by(p, 'project.derive_specification', source=name, low=24.0,
                                high=1900.0, **ONE)
    assert p[made].abscissa[[0, -1]] == pytest.approx([24.0, 1900.0])
    # what was asked is reached: nothing outside the band stated is said to be missing
    assert not against_limit(p, 'Record', made)[0]
    assert replay(p, p['Record'])['matches']
    # a step that does not hold the rule, as one from before it, is done again as it then was, from
    # center to center: that is not what this one made
    step = p['Record']._steps[-1]
    assert [entry.pop('to_ends') for entry in step['quality'] if 'to_ends' in entry] == [True]
    assert not replay(p, p['Record'])['matches']
