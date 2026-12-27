"""What the operations of the Specify workspace say against what they do, from the spectra to the
level a module is handed: the tones a margin raises, the tones an issue is made with, the weights
and adders a combination applies, and what holds an issue.

Every record is synthetic with its answer known."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.derivation import open_findings, replay
from hertzforge.core.environment import MISSING, content_hash
from hertzforge.io import seeds
from hertzforge.report.derivation import blocks_from, content
from hertzforge.service import ops_environment as env
from hertzforge.service import projects as service_projects
from hertzforge.service import rests_on
from hertzforge.service.ops_specify import listed_sources
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import _preview_copy

from . import test_specify_mimo as shakers
from . import test_specify_mission as life
from . import test_specify_shock as shock
from . import test_specify_tones as tones
from .specify_requests import made_since
from .test_environment_ops import run, unscreened

G = 9.80665

#: records with a sine of 3 m/s² near 100 Hz and a narrow band at 406 Hz
two_runs, lifted_once, lifted = tones.two_runs, tones.lifted_once, tones.lifted


def last(p, record='Record'):
    return p[record].steps[-1]


def issue(p, name, record='Record', **given):
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation=record, specification=name, by='A. Person',
        **given)


def parts_of(p, name):
    """The parts a Mixed Mode test is seeded with, whose levels the operation shows a person."""
    views = run(p, 'project.issue_to_mixed', specification=name)
    lines = [row[1] for each in views if each['view'] == 'table' for row in each['rows']]
    part = seeds.seed(p, name, 'mixed', tones=seeds.tones_with(p, name))
    parts = next(each['value'] for each in part['sets'] if each['path'] == 'parts')
    for tone in parts:
        if tone['kind'] == 'tone':
            assert any(line.startswith(f'{tone["name"]}: {tone["amplitude_g"]:.4g} g, ') for line in lines)
    return parts


# ---- a margin on the tones --------------------------------------------------------------------


def test_a_margin_with_the_sines_blank_raises_the_specifications_own(lifted):
    p = lifted
    tones.mixed(p)
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
        derivation='Record')
    step = last(p)
    assert step['params']['tones'] == 'Mixed Specification Sines'
    assert step['chosen']['tones'] == {'by': 'default'}
    assert [each['name'] for each in step['reads']] == ['Mixed Specification',
                                                        'Mixed Specification Sines']
    name = 'Mixed Specification, +6 dB on Tones'
    assert f'{name} Sines' in p
    issue(p, name)
    parts = parts_of(p, name)
    sine = next(each for each in parts if each['kind'] == 'tone')
    band = next(each for each in parts if each['kind'] == 'narrowband')
    # by hand: a sine of 3 m/s² is 0.3059 g, and 6 dB is 1.995 times that, 0.6104 g
    assert sine['amplitude_g'] == pytest.approx(3.0 / G * 10.0 ** (6.0 / 20.0), rel=0.01)
    before = p['Mixed Specification'].narrowbands[0].level
    assert band['level_g2_hz'] * G ** 2 == pytest.approx(before * 10.0 ** 0.6, rel=1e-6)
    # what the step says it raised is what was raised, each with its level before and after
    was, now = (p[f'{each} Sines'].tones[0].amplitude.max() for each in
                ('Mixed Specification', name))
    assert now == pytest.approx(was * 10.0 ** 0.3)
    assert f'{was:.4g} m/s² to {now:.4g} m/s²' in step['note']
    assert f'{before:.4g} (m/s²)²/Hz to {before * 10.0 ** 0.6:.4g} (m/s²)²/Hz' in step['note']
    assert replay(p, p['Record'], env.run_operation)['identical']


def test_a_margin_does_not_take_other_sines_for_those_that_are_gone(lifted):
    p = lifted
    tones.mixed(p)
    kept = p.pop('Mixed Specification Sines')
    with pytest.raises(ProtocolError, match='Mixed Specification Sines, are not in the project'):
        run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
            derivation='Record')
    p.add('Mixed Specification Sines', kept)
    kept.tones[0].amplitude[:] *= 2.0
    with pytest.raises(ProtocolError, match='changed since they were made'):
        run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
            derivation='Record')


def test_a_mixed_specification_of_narrow_bands_alone_says_it_has_no_sines(lifted):
    p = lifted
    run(p, 'project.derive_specification', source='Run 1 Floor', statistic='envelope',
        derivation='Record')
    run(p, 'project.mixed_specification', floor=last(p)['produced'][0]['name'],
        narrowbands='Narrowbands of Run 1', derivation='Record')
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
        derivation='Record')
    assert 'Mixed Specification has no sines, and none was raised' in last(p)['note']
    assert [each['name'] for each in last(p)['produced']] == ['Mixed Specification, +6 dB on Tones']


# ---- the tones an issue is made with ----------------------------------------------------------


@pytest.fixture
def two_revisions(lifted):
    """Revision A at the measured level, and revision B with 6 dB on its tones."""
    p = lifted
    tones.mixed(p)
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=6.0,
        derivation='Record')
    issue(p, 'Mixed Specification', earlier=True)
    run(p, 'project.start_derivation', event='Cruise', revises='Record', name='Next')
    run(p, 'project.margin_on_tones', floor='Mixed Specification', margin_db=9.0,
        derivation='Next')
    run(p, 'project.margin_on_tones', floor='Mixed Specification, +9 dB on Tones', margin_db=12.0,
        derivation='Next')
    issue(p, 'Mixed Specification, +9 dB on Tones', 'Next', earlier=True)
    return p


def sine_of(p, name):
    (part,) = [each for each in parts_of(p, name)
               if each['kind'] == 'tone']
    return part['amplitude_g']


def test_each_issued_revision_hands_over_its_own_sines(two_revisions):
    p = two_revisions
    assert sine_of(p, 'Mixed Specification') == pytest.approx(3.0 / G, rel=0.01)
    assert sine_of(p, p['Next'].specification['name']) == pytest.approx(
        3.0 / G * 10.0 ** (9.0 / 20.0), rel=0.01)
    offered = {each['name']: each.get('tones') for each in seeds.offers(p, 'mixed')}
    assert offered['Mixed Specification'] == 'Mixed Specification Sines'
    # each revision names its own, by name and by hash
    held = [revision['tones'] for revision in p['Life'].specifications[0]['revisions']]
    assert held == [{'name': name, 'sha256': content_hash(p[name])} for name in
                    ('Mixed Specification Sines', 'Mixed Specification, +9 dB on Tones Sines')]


def test_the_sines_of_an_issue_are_protected_and_others_are_not(two_revisions):
    p = two_revisions
    assert p.issued_as('Mixed Specification Sines') == ('Life', 'A')
    assert p.issued_as('Mixed Specification, +9 dB on Tones Sines') == ('Life', 'B')
    assert p.issued_as('Mixed Specification, +9 dB on Tones, +12 dB on Tones Sines') is None
    assert p.issued_as('Mixed Specification, +6 dB on Tones Sines') is None
    p.rename('Mixed Specification Sines', 'Orders')
    assert p.issued_as('Orders') == ('Life', 'A')
    assert sine_of(p, 'Mixed Specification') == pytest.approx(3.0 / G, rel=0.01)


@pytest.mark.parametrize('change', ['gone', 'changed'])
def test_an_issue_whose_sines_are_not_as_issued_goes_to_no_module(two_revisions, change):
    p, name = two_revisions, 'Mixed Specification'
    if change == 'gone':
        p.pop(f'{name} Sines')
    else:
        p[f'{name} Sines'].tones[0].amplitude[:] *= 2.0
    said = {'gone': 'its tones, Mixed Specification Sines, are gone',
            'changed': 'its tones, Mixed Specification Sines, changed since'}[change]
    with pytest.raises(ProtocolError, match=said):
        run(p, 'project.issue_to_mixed', specification=name)
    with pytest.raises(seeds.SeedRefused):
        seeds.seed(p, name, 'mixed')
    with pytest.raises(ProtocolError):
        run(p, 'project.issue_to_mixed', specification=name,
            tones='Mixed Specification, +9 dB on Tones, +12 dB on Tones Sines')


def test_an_issue_takes_no_other_sines_than_its_own(two_revisions):
    with pytest.raises(ProtocolError, match='was issued with the tones Mixed Specification Sines'):
        run(two_revisions, 'project.issue_to_mixed', specification='Mixed Specification',
            tones='Mixed Specification, +9 dB on Tones, +12 dB on Tones Sines')


def test_an_issue_listed_before_its_sines_were_named_still_finds_its_own(two_revisions):
    p = two_revisions
    for revision in p['Life'].specifications[0]['revisions']:
        del revision['tones']
    assert sine_of(p, 'Mixed Specification') == pytest.approx(3.0 / G, rel=0.01)
    assert p.issued_as('Mixed Specification Sines') == ('Life', 'A')


def test_a_feasibility_check_does_not_take_a_floor_whose_sines_changed_for_one_with_none(lifted):
    p = lifted
    tones.mixed(p)
    given = {'specification': 'Mixed Specification', 'duration': 60.0}
    said = str(run(p, 'project.check_feasibility', **given))
    assert 'The tones are those of Mixed Specification Sines' in said
    p['Mixed Specification Sines'].tones[0].amplitude[:] *= 2.0
    with pytest.raises(ProtocolError, match='changed since they were made'):
        run(p, 'project.check_feasibility', **given)


# ---- what an event says of a source goes with what is made of it ------------------------------


def weighed(p, event='Cruise', **said):
    """`p` with its sources listed anew, each as `said` says by its name with no space."""
    for name in [each['object'] for each in p['Life'].event(event)['sources']]:
        given = said.get(name.replace(' ', ''))
        if given is not None:
            run(p, 'project.remove_environment_source', event=event, name=name)
            run(p, 'project.add_environment_source', event=event, source=name, **given)
    return p


def added(p, op_id, **given):
    before = dict(p)
    run(p, op_id, **given)
    return sorted(made_since(p, before))


def terms_of(p, name, record='Record'):
    held = listed_sources(p, record)[name]
    return held['class'], held['weight'], held['uncertainty_db']


UNSURE = {'source_class': 'model', 'uncertainty_db': 6.0}


def test_an_adder_goes_with_the_floor_its_tones_were_lifted_from(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1=UNSURE, Run2=UNSURE)
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    floors = {'source': 'Run 1 Floor', 'more': 'Run 2 Floor', 'keep': True}
    (inside,) = added(p, 'project.combine_sources', derivation='Record', **floors)
    (outside,) = added(p, 'project.combine_sources', **floors)
    # by hand: 6 dB on every record of a set moves its mean and leaves its scatter, so its limit
    # is 6 dB up at every line
    np.testing.assert_allclose(
        10.0 * np.log10(p[inside].ordinate.real / p[outside].ordinate.real), 6.0, atol=1e-9)


def test_each_product_has_the_word_of_what_it_was_made_of(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1={**UNSURE, 'weight': 2.0},
                Run2={'source_class': 'lab', 'uncertainty_db': 1.0})
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    assert terms_of(p, 'Run 1 Floor') == ('model', 2.0, 6.0)
    assert terms_of(p, 'Run 2 Floor') == ('lab', 1.0, 1.0)
    # the tones are of both: the larger adder, and that they were not said alike
    both = listed_sources(p, 'Record')['Tones of Run 1']
    assert (both['class'], both['uncertainty_db']) == ('model, lab', 6.0)
    assert list(both['apart']) == ['Run 1', 'Run 2']
    p.rename('Run 1', 'Flight')
    p.rename('Run 1 Floor', 'Rest')
    assert terms_of(p, 'Rest') == ('model', 2.0, 6.0)
    p['Rest'].ordinate[:] *= 2.0
    assert 'Rest' not in listed_sources(p, 'Record'), 'it is not what the step made'


def test_an_adder_a_step_applied_is_not_applied_again(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1=UNSURE, Run2=UNSURE)
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    (limit,) = added(p, 'project.combine_sources', source='Run 1 Floor', more='Run 2 Floor',
                     keep=True, derivation='Record')
    assert terms_of(p, limit) == ('model', 1.0, 0.0)
    (profile,) = added(p, 'project.shape_profile', max_breakpoints=12, limit=limit, keep=True, derivation='Record')
    assert terms_of(p, profile) == ('model', 1.0, 0.0)
    assert last(p, 'Record')['operation'] == 'project.shape_profile'


def test_an_adder_goes_with_a_shock_spectrum():
    p = weighed(shock.service(), 'Release', DropA=UNSURE)
    added(p, 'project.reduce_shocks', source='Drop A', more='Drop B', derivation='Record',
          low=25.0, high=2000.0, per_octave='12')
    assert terms_of(p, 'Drop A shock SRS') == ('model', 1.0, 6.0)
    assert terms_of(p, 'Drop B shock SRS') == ('field', 1.0, 0.0)


# ---- a stated weight or adder is applied, or the operation refuses ------------------------------


def refusal(p, op_id, **given):
    """The name of the finding an operation waits for a person to accept."""
    count = len(p['Record'].steps)
    with pytest.raises(ProtocolError) as error:
        run(p, op_id, derivation='Record', **given)
    assert len(p['Record'].steps) == count, 'a refused step is not recorded'
    return str(error.value.message).split('"')[1]


def accept(p, finding):
    run(p, 'project.accept_derivation_finding', derivation='Record', finding=finding,
        by='A. Person', text='It was looked at')


def applied_in(p):
    return {entry['record']: entry['applied'] for entry in last(p)['quality']
            if 'applied' in entry}


def found_in(p):
    return [f['kind'] for entry in last(p)['quality'] for f in entry.get('findings', ())]


def again(p):
    return replay(p, p['Record'], env.run_operation)['identical']


SHOCKS = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'low': 25.0, 'high': 2000.0,
          'derivation': 'Record'}


def shock_limit(statistic='envelope', **said):
    p = weighed(shock.service(), 'Release', **said)
    (limit,) = added(p, 'project.limit_shocks', statistic=statistic, **SHOCKS)
    return p, limit, 20.0 * np.log10(p[limit].ordinate[0].real)


def test_an_adder_raises_a_shock_limit_and_what_is_shaped_over_it():
    p, limit, with_it = shock_limit(DropA=UNSURE, DropB=UNSURE)
    # by hand: the largest of records each 6 dB up is 6 dB up
    np.testing.assert_allclose(with_it - shock_limit()[2], 6.0, atol=1e-9)
    assert applied_in(p) == {name: {'weight': 1.0, 'uncertainty_db': 6.0}
                             for name in ('Drop A', 'Drop B')}
    assert '6 dB of uncertainty added to Drop A' in last(p)['note']
    # what is made of the limit is made of the raised one, and carries no adder of its own
    p.rename('Drop A', 'First Drop')
    (spec,) = added(p, 'project.shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                    derivation='Record')
    under = np.interp(np.log10(p[limit].abscissa), np.log10(p[spec].abscissa),
                      20.0 * np.log10(p[spec].ordinate[0].real))
    assert np.all(under >= with_it - 1e-5)
    assert terms_of(p, spec) == ('model', 1.0, 0.0)


def test_a_weight_enters_a_shock_limit_as_it_does_a_random_one():
    p, _limit, weighed_db = shock_limit('mean_k', DropA={'source_class': 'field', 'weight': 3.0})
    assert applied_in(p)['Drop A']['weight'] == 3.0
    levels = shock_limit('mean_k')[2]
    assert np.abs(weighed_db - levels).max() > 0.1
    assert again(p)


def test_a_weight_an_envelope_cannot_take_waits_for_a_person():
    p = weighed(shock.service(), 'Release', DropA={'source_class': 'field', 'weight': 3.0})
    given = {key: value for key, value in SHOCKS.items() if key != 'derivation'}
    finding = refusal(p, 'project.limit_shocks', statistic='envelope', **given)
    assert 'Drop A weight 3' in finding
    accept(p, finding)
    run(p, 'project.limit_shocks', statistic='envelope', **SHOCKS)
    assert 'terms_not_applied' in found_in(p) and again(p)


def test_an_adder_is_in_the_damage_a_test_is_made_to_do():
    plain, unsure = life.project.__wrapped__(), life.project.__wrapped__()
    for name in ('Cruise', 'Climb'):
        weighed(unsure, name, **{f'{name}PSD': UNSURE})
    levels = []
    for p in (plain, unsure):
        (test,) = added(p, life.om.TEST, derivation='Record', keep=True, test_duration=660.0,
                        **life.TEST)
        levels.append(10.0 * np.log10(p[test].ordinate[0].real))
    # by hand: every service density 6 dB up, and the same time, is a test 6 dB up
    np.testing.assert_allclose(levels[1] - levels[0], 6.0, atol=1e-3)
    assert applied_in(unsure)['Climb PSD'] == {'weight': 1.0, 'uncertainty_db': 6.0}
    assert '6 dB of uncertainty added to Climb PSD' in str(last(unsure)['quality'])
    assert terms_of(unsure, test)[1:] == (1.0, 0.0)
    assert again(unsure)
    # and a compression after it is held to the caps against the service so raised
    (short,) = added(unsure, life.om.COMPRESS, derivation='Record', keep=True, source=test,
                     test_duration=300.0, **life.RULE)
    assert short in unsure and again(unsure)


def test_an_adder_is_in_a_spectrum_compressed_by_the_exponent():
    plain, unsure = life.project.__wrapped__(), life.project.__wrapped__()
    weighed(unsure, CruisePSD=UNSURE)
    (one, two) = (added(p, life.om.COMPRESS, derivation='Record', keep=True, source='Cruise PSD',
                        test_duration=150.0, **life.RULE)[0] for p in (plain, unsure))
    np.testing.assert_allclose(10.0 * np.log10(unsure[two].ordinate.real / plain[one].ordinate.real),
                               6.0, atol=1e-9)
    assert last(unsure)['quality'][0]['applied']['uncertainty_db'] == 6.0 and again(unsure)


def test_a_sum_of_damage_has_no_place_for_a_weight():
    p = weighed(life.project.__wrapped__(), CruisePSD={'source_class': 'field', 'weight': 2.0})
    given = {'keep': True, 'test_duration': 660.0, **life.TEST}
    finding = refusal(p, life.om.TEST, **given)
    assert 'Cruise PSD weight 2' in finding
    accept(p, finding)
    run(p, life.om.TEST, derivation='Record', **given)
    assert 'terms_not_applied' in found_in(p) and again(p)


def test_a_preview_has_the_events_adders(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1=UNSURE)
    scratch = _preview_copy(p, 'Run 1', 'Record')
    assert listed_sources(scratch, 'Record')['Run 1']['uncertainty_db'] == 6.0


def test_a_weight_recorded_by_name_follows_a_rename(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1={**UNSURE, 'weight': 2.0})
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    run(p, 'project.combine_sources', source='Run 1 Floor', more='Run 2 Floor', keep=True,
        statistic='mean_k', derivation='Record')
    p.rename('Run 1 Floor', 'Rest')
    assert last(p)['params']['weights'] == 'Rest: 2.0\nRun 2 Floor: 1.0\n'
    # it runs again to the same levels, and the name its comment has for a source is no result
    step = replay(p, p['Record'], env.run_operation)['steps'][-1]
    assert step['status'] == 'identical' and not step['why']


def report_of(p):
    report = p[p.generate_report('specify', name='Report')]
    return '\n'.join(b['text'] for b in report.blocks if b['kind'] == 'text')


def test_the_report_says_what_was_applied_from_the_step(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1={**UNSURE, 'weight': 2.0}, Run2=UNSURE)
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    (made,) = added(p, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
                    statistic='mean_k', max_breakpoints=6, derivation='Record')
    issue(p, made)
    said = report_of(p)
    # what the step did to one record is on that record's line, and to both on a line of both
    assert '| 2 | `Run 1 Floor` | weight 2 applied; ' in said
    assert '| 2 | `Run 1 Floor`, `Run 2 Floor` | 6 dB of uncertainty applied |' in said
    # nothing applied it to the record itself, and it is not printed as if something had
    assert 'uncertainty adder 6 dB stated by the event and not applied to it' in said


def test_an_adder_scales_a_reference_matrix_and_leaves_its_coherence_and_phase():
    plain, unsure = shakers.project.__wrapped__(), shakers.project.__wrapped__()
    weighed(unsure, Run1=UNSURE, Run2=UNSURE)
    given = {'source': 'Run 1', 'more': 'Run 2'}
    for op, rule in ((shakers.ANNEX, shakers.SAME), (shakers.LIMIT, {})):
        one, two = (p[added(p, op, derivation='Record', **given, **rule)[0]].ordinate
                    for p in (plain, unsure))
        # by hand: 6 dB on a density is 10^0.6, and a complex ratio of it keeps every phase, and
        # every coherence, whose top and bottom are both raised
        np.testing.assert_allclose(two, one * 10.0 ** 0.6, rtol=1e-9)
        assert applied_in(unsure)['Run 2']['uncertainty_db'] == 6.0
        assert '6 dB of uncertainty added to Run 2' in str(last(unsure)['quality'])
        assert terms_of(unsure, last(unsure)['produced'][0]['name'])[1:] == (1.0, 0.0)
        assert again(unsure)


def test_the_events_weights_are_in_a_reference_matrix():
    p, typed = shakers.project.__wrapped__(), shakers.project.__wrapped__()
    weighed(p, Run1={'source_class': 'field', 'weight': 3.0})
    given = {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record', **shakers.SAME}
    (mine,), (want,) = added(p, shakers.ANNEX, **given), added(typed, shakers.ANNEX,
                                                              weights='3, 1', **given)
    np.testing.assert_array_equal(p[mine].ordinate, typed[want].ordinate)
    assert last(p)['params']['weights'] == '3.0, 1.0' and again(p)
    # the limit's levels are a statistic of the records alike, which no weight is in
    finding = refusal(p, shakers.LIMIT, source='Run 1', more='Run 2')
    accept(p, finding)
    run(p, shakers.LIMIT, source='Run 1', more='Run 2', derivation='Record')
    assert 'terms_not_applied' in found_in(p) and again(p)


MIXED = {'floor': 'Run 1 Floor Derived Specification', 'tones': 'Tones of Run 1',
         'narrowbands': 'Narrowbands of Run 1'}


def ready_to_mix(two_runs, **said):
    p = weighed(copy.deepcopy(two_runs), **said)
    run(p, 'project.lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES,
        derivation='Record')
    run(p, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
        statistic='mean_k', max_breakpoints=6, derivation='Record')
    return p


def test_an_adder_is_in_the_tones_of_a_mixed_specification(two_runs):
    levels = []
    for said in ({}, {'Run1': UNSURE, 'Run2': UNSURE}):
        p = ready_to_mix(two_runs, **said)
        (spec, sines) = added(p, 'project.mixed_specification', derivation='Record', **MIXED)
        levels.append((p[sines].tones[0].amplitude.max(), p[spec].narrowbands[0].level))
    # by hand: 6 dB is 10^(6/20) on an amplitude and 10^(6/10) on a density
    assert levels[1][0] / levels[0][0] == pytest.approx(10.0 ** 0.3)
    assert levels[1][1] / levels[0][1] == pytest.approx(10.0 ** 0.6)
    assert applied_in(p)['Tones of Run 1']['uncertainty_db'] == 6.0
    assert terms_of(p, spec)[1:] == (1.0, 0.0) and again(p)


def test_weights_between_the_records_tones_were_found_in_wait_for_a_person(two_runs):
    p = ready_to_mix(two_runs, Run1={'source_class': 'field', 'weight': 2.0})
    finding = refusal(p, 'project.mixed_specification', **MIXED)
    accept(p, finding)
    run(p, 'project.mixed_specification', derivation='Record', **MIXED)
    assert 'terms_not_applied' in found_in(p) and again(p)


def test_a_replication_does_not_drop_an_adder_in_silence(two_runs):
    p = weighed(copy.deepcopy(two_runs), Run1=UNSURE)
    finding = refusal(p, 'project.replication_reference', source='Run 1')
    assert '6 dB of uncertainty' in finding
    accept(p, finding)
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    assert 'terms_not_applied' in found_in(p) and again(p)
    drop = weighed(shock.service(), 'Release', DropA=UNSURE)
    accept(drop, refusal(drop, 'project.replicate_shock', source='Drop A', event=1))
    run(drop, 'project.replicate_shock', source='Drop A', event=1, derivation='Record')
    assert 'terms_not_applied' in found_in(drop) and again(drop)


def test_an_adder_no_step_applied_holds_the_issue(two_runs):
    p = copy.deepcopy(two_runs)
    run(p, 'project.lift_tones', source='Run 1', classes=tones.CLASSES, derivation='Record')
    (spec,) = added(p, 'project.derive_specification', source='Run 1 Floor', statistic='envelope',
                    max_breakpoints=6, derivation='Record')
    # stated after it was made, of the specification itself: nothing is left to combine it in
    run(p, 'project.add_environment_source', event='Cruise', source=spec, **UNSURE)
    with pytest.raises(ProtocolError, match='what no step applied to .*: 6 dB of uncertainty'):
        issue(p, spec)


# ---- a margin below zero ------------------------------------------------------------------------


def spectrum_to_lower():
    p, limit, _levels = shock_limit()
    return p, added(p, 'project.shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                    derivation='Record')[0]


def test_every_margin_below_zero_waits_for_a_person(two_runs):
    """A mixed specification, a shock and a damage margin, each held to the one rule; a random
    one has it already."""
    p = ready_to_mix(two_runs)
    run(p, 'project.mixed_specification', derivation='Record', **MIXED)
    drop, spec = spectrum_to_lower()
    for project, op, given, bigger in (
            (p, 'project.margin_on_tones', {'floor': 'Mixed Specification'}, 'margin_db'),
            (drop, 'project.margin_shock', {'specification': spec}, 'margin_db'),
            (life.project.__wrapped__(), life.om.MARGIN,
             {'source': 'Cruise PSD', 'preset': life.ms.FREE, 'keep': True}, 'decibels')):
        finding = refusal(project, op, **given, **{bigger: -20.0})
        assert finding.startswith('Margin below zero') and '-20 dB' in finding
        with pytest.raises(ProtocolError, match="person's alone"):
            run(project, 'project.accept_derivation_finding', 'helper', derivation='Record',
                finding=finding, by='A. Person')
        accept(project, finding)
        assert '-19 dB' in refusal(project, op, **given, **{bigger: -19.0}), 'and of no other'
        run(project, op, derivation='Record', **given, **{bigger: -20.0})
        assert 'margin_below_zero' in found_in(project) and again(project)


# ---- what a specification rests on is listed and looked at --------------------------------------


def fresh():
    """An event with one measured record, nobody having looked at it."""
    p = Project('Fresh')
    p.add('Run 1', tones.tonal(1, 100.0))
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(p, 'project.add_environment_source', event='Cruise', source='Run 1', source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def derived_from(p, source):
    return added(p, 'project.derive_specification', source=source, statistic='envelope',
                 max_breakpoints=6, derivation='Record')[0]


def open_now(p):
    """What is open, but for the kind of event's fewest records and that nothing was checked."""
    event = p['Life'].event('Cruise')
    return {each.finding.split(' (')[0]: each.severity
            for each in open_findings(p, p['Record'], p['Life'], event)
            if not each.finding.startswith('Fewer records') and each.kind != 'no_check'}


def test_a_record_nobody_screened_holds_the_issue_until_a_person_takes_it():
    p = fresh()
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    name = last(p)['produced'][0]['name']
    assert open_now(p) == {'Record not screened': 'blocks'}
    with pytest.raises(ProtocolError, match='Record not screened'):
        issue(p, name)
    accept(p, unscreened('Run 1'))
    issue(p, name)
    assert p['Record'].frozen


def test_an_unscreened_record_accepted_is_not_another_of_its_name():
    p = fresh()
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    accept(p, unscreened('Run 1'))
    assert 'Record not screened' not in open_now(p)
    p['Run 1'].ordinate[:] *= 2.0
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    assert open_now(p)['Record not screened'] == 'blocks'


def test_an_acceptance_carries_to_the_next_revision_while_what_it_is_of_is_unchanged():
    p = fresh()
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    accept(p, unscreened('Run 1'))
    issue(p, last(p)['produced'][0]['name'])
    run(p, 'project.start_derivation', event='Cruise', name='Next', revises='Record')
    (held,) = p['Next'].acceptances
    assert held['carried_from'] == 'A' and held['by'] == p['Record'].acceptances[0]['by']


    def waits(record):
        run(p, 'project.replication_reference', source='Run 1', derivation=record)
        return [each for each in open_findings(p, p[record], p['Life'], p['Life'].event('Cruise'))
                if 'Record not screened' in each.finding]
    assert waits('Next') == []
    issue(p, last(p, 'Next')['produced'][0]['name'], 'Next', unchanged=True)
    said = str(blocks_from(content(p['Next'], p['Life']), 'Next'))
    assert ', for revision A, of the same content' in said
    run(p, 'project.start_derivation', event='Cruise', name='Third', revises='Next')
    assert p['Third'].acceptances == [held]             # still the revision it was given in
    p['Run 1'].ordinate[:] *= 2.0
    assert len(waits('Third')) == 1


def test_a_screened_record_leaves_nothing_to_look_at():
    p = fresh()
    (copy_of,) = added(p, 'project.screen_data', source='Run 1', derivation='Record')
    run(p, 'project.replication_reference', source=copy_of, derivation='Record')
    assert 'Record not screened' not in open_now(p)


def test_a_spectrum_no_event_lists_holds_the_issue():
    p = fresh()
    p.add('Loose', life.psd(1.0))
    spec = derived_from(p, 'Loose')
    assert open_now(p) == {'Not a source of the event': 'blocks', 'Cannot be screened': 'look',
                           'No time on test is set for Loose Derived Specification': 'look'}
    with pytest.raises(ProtocolError, match='Not a source of the event') as held:
        issue(p, spec)
    assert '(Loose)' in str(held.value.message)
    # listed as the source it is, and derived again, only the look is left, which holds nothing
    run(p, 'project.add_environment_source', event='Cruise', source='Loose', source_class='table')
    spec = derived_from(p, 'Loose')
    assert open_now(p) == {'Cannot be screened': 'note',
                           'No time on test is set for Loose Derived Specification': 'look'}
    issue(p, spec)


def test_a_spectrum_no_event_lists_is_still_said_to_be_so_once_it_is_removed():
    """What else the step rests on having changed is said beside it, and does not replace it."""
    p = fresh()
    p.add('Loose', life.psd(1.0))
    spec = derived_from(p, 'Loose')
    record, event = p['Record'], p['Life'].event('Cruise')
    (before,) = [each for each in open_findings(p, record, p['Life'], event)
                 if each.kind == 'not_listed']
    p.remove('Loose')
    after = {each.kind: each for each in open_findings(p, record, p['Life'], event)}
    assert after['not_listed'] == before and 'input_changed' in after
    with pytest.raises(ProtocolError, match='Not a source of the event'):
        issue(p, spec)


def test_a_spectrum_of_a_record_nobody_screened_holds_the_issue_as_the_record_does():
    p = fresh()
    p.rename(p.compute_psds('Run 1'), 'Loose')
    run(p, 'project.add_environment_source', event='Cruise', source='Loose', source_class='field')
    derived_from(p, 'Loose')
    assert open_now(p) == {'Record not screened': 'blocks',
                           'Profile higher over its limit than wanted': 'look',
                           'No time on test is set for Loose Derived Specification': 'look'}


def test_a_step_that_reads_another_events_spectrum_reads_a_source_of_the_life():
    p = life.project.__wrapped__()
    run(p, life.om.TEST, derivation='Record', keep=True, test_duration=660.0, **life.TEST)
    assert 'Not a source of the event' not in open_now(p)
    assert open_now(p)['Cannot be screened'] == 'look'


# ---- a replay reads the life the steps used ------------------------------------------------------


def replay_table(p):
    views = run(p, 'project.replay_derivation', derivation='Record')
    return views[0]['rows'], [dict(zip(each['columns'], row, strict=True)) for each in views
                              if each.get('title') == 'Steps' for row in each['rows']]


def damage_test():
    p = life.project.__wrapped__()
    run(p, life.om.TEST, derivation='Record', keep=True, test_duration=660.0, **life.TEST)
    return p


def shock_step():
    return shock_limit()[0]


def random_step():
    p = fresh()
    p.rename(p.compute_psds('Run 1'), 'Reduced')
    derived_from(p, 'Reduced')
    return p


def matrix_step():
    p = shakers.project.__wrapped__()
    run(p, shakers.ANNEX, source='Run 1', more='Run 2', derivation='Record', **shakers.SAME)
    return p


@pytest.mark.parametrize(('begun', 'event'), [
    (damage_test, 'Cruise'), (damage_test, 'Climb'), (shock_step, 'Release'),
    (random_step, 'Cruise'), (matrix_step, 'Cruise')])
def test_a_replay_says_the_event_changed(begun, event):
    p = begun()
    result, (step,) = replay_table(p)
    assert result[0]['status'] == 'pass' and 'changed' not in step['Why']
    was = p['Life'].event(event)['duration_s']
    run(p, 'project.edit_environment_event', event=event, duration_s=2.0 * was + 1.0)
    result, (step,) = replay_table(p)
    assert result[0]['value'] == 'It does not give what was recorded'
    assert f'the event {event} was changed since' in step['Why']
    assert step['Result'] == env.STATUS['differs']
    run(p, 'project.edit_environment_event', event=event, duration_s=was)
    assert replay_table(p)[0][0]['status'] == 'pass'


def test_a_replay_of_an_issue_names_the_sources_changed_since():
    p = fresh()
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    accept(p, unscreened('Run 1'))
    issue(p, last(p)['produced'][0]['name'])
    assert replay_table(p)[0][0]['status'] == 'pass'
    # the event alone: the numbers are the same and are not for this event
    run(p, 'project.edit_environment_event', event='Cruise', duration_s=90.0)
    result, (step,) = replay_table(p)
    assert result[0]['status'] == 'warn' and result[0]['value'] == (
        'The sources changed since issue: the event Cruise was changed since')
    assert step['Result'] == 'Sources changed since issue'
    run(p, 'project.edit_environment_event', event='Cruise', duration_s=60.0)
    # a source: the numbers follow it
    p['Run 1'].ordinate[:] *= 2.0
    result, (step,) = replay_table(p)
    assert result[0]['value'].startswith(
        'The sources changed since issue: Run 1 was changed since')
    assert step['Result'] == 'Sources changed since issue' and step['Not as recorded']
    p['Run 1'].ordinate[:] *= 0.5
    assert replay_table(p)[0][0]['status'] == 'pass'
    p.remove('Run 1')
    assert 'Run 1 is not in the project' in replay_table(p)[0][0]['value']


def test_an_issue_that_gives_something_else_from_the_same_sources_still_differs(monkeypatch):
    from hertzforge.core.derivation import DIFFERS, replay

    p = fresh()
    run(p, 'project.replication_reference', source='Run 1', derivation='Record')
    accept(p, unscreened('Run 1'))
    issue(p, last(p)['produced'][0]['name'])

    def other(project, op_id, params):
        views = env.run_operation(project, op_id, params)
        project[last(p)['produced'][0]['name']].ordinate[:] *= 2.0
        return views
    said = replay(p, p['Record'], other)
    assert not said['sources_changed'] and said['steps'][0]['status'] == DIFFERS


@pytest.mark.parametrize('event', ['Cruise', 'Climb'])
def test_a_replay_says_what_is_stated_of_a_source_changed(event):
    p = damage_test()
    weighed(p, event, **{f'{event}PSD': UNSURE})
    assert 'changed since' in replay_table(p)[1][0]['Why']
    assert any('says of' in each.finding for each in open_findings(
        p, p['Record'], p['Life'], p['Life'].event('Cruise')))


# ---- what was issued is not taken apart ----------------------------------------------------------


def test_part_of_an_issue_is_not_removed(two_revisions):
    p = copy.deepcopy(two_revisions)
    (entry,) = p['Life'].specifications
    names = {each: entry['revisions'][0][each] for each in ('specification', 'tones')}
    for name in (names['specification'], names['tones']['name'], 'Life'):
        before = list(p)
        with pytest.raises(ProtocolError, match='stays with it'):
            service_projects.remove(SimpleNamespace(project=p, modified=False), {'names': [name]})
        # and said before a person is asked whether to delete it
        with pytest.raises(ProtocolError, match='stays with it'):
            rests_on.answer(SimpleNamespace(project=p), {'names': [name]})
        assert list(p) == before
    assert rests_on.answer(SimpleNamespace(project=p), {'names': ['Run 1']})['rests']
    # what it rests on may go, and the issue says so
    p.remove('Run 1')
    assert p['Life'].source_states(p)['Cruise', 'Run 1'] == MISSING
    p.remove(*list(p))
    assert not list(p)
