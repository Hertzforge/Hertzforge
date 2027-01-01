"""A component's own environment, derived from the system's and a map: what is in it, what is listed
and not in it, and what bringing it up to date changes and leaves. Every matrix here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import TimeHistory
from hertzforge.core.component_map import reached_short
from hertzforge.core.data import HARDWARE
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import Environment, content_hash, event_hash, how_mapped
from hertzforge.service import projects, show

from .specify_states import ask, done, state
from .test_specify_component_map import matrix
from .test_specify_mimo import TWELVE, F, density, psd_of, rigid

DERIVE = 'derive_for_component'
OWN = 'Box in Life'


def record(seed, dofs=TWELVE):
    """A rigid fixture's own motion, at the gauges `dofs`: twelve gauges that move as one body."""
    _held, geometry = rigid()
    a = geometry.kinematic_matrix()
    at = [TWELVE.index(each) for each in dofs]
    return psd_of(F, (a @ density(6, seed) @ a.T)[:, at][:, :, at], list(dofs), HARDWARE, dof=200.0)


@pytest.fixture
def system():
    """Two events: Cruise with two matrices, a time history nobody reduced and a lab test; Climb with
    a matrix, and one without a gauge the map reads. Descent has nothing to map."""
    p, _names = state('map')
    p.add('Run 2', record(5))
    p.add('Run 3', record(6))
    p.add('Short', record(7, TWELVE[:6]))
    p.add('Bench', record(8))
    raw = TimeHistory(np.arange(2048) / 2048.0, np.random.default_rng(1).normal(size=(12, 2048)),
                      response_dof=TWELVE, ordinate_dim='acceleration')
    raw.source = HARDWARE
    p.add('Raw', raw)
    for event, seconds, many in (('Climb', 30.0, 4), ('Descent', 20.0, 2)):
        done(p, 'add_environment_event', environment='Life', event=event, kind='random',
             duration_s=seconds, occurrences=many, location='Bay 1')
    for event, name, kind, more in (
            ('Cruise', 'Run 2', 'field', {'weight': 0.5, 'uncertainty_db': 1.5, 'unit': 'A'}),
            ('Cruise', 'Raw', 'field', {}), ('Cruise', 'Bench', 'lab', {}),
            ('Climb', 'Run 3', 'field', {}), ('Climb', 'Short', 'field', {}),
            ('Descent', 'Raw', 'field', {})):
        done(p, 'add_environment_source', environment='Life', event=event, source=name,
             source_class=kind, **more)
    return p


def derive(p, agent=None, **given):
    said = ask(p, DERIVE, agent, **{'environment': 'Life', 'map': 'Map', 'keep': True, **given})
    assert said.kind == 'ok', said.said
    return said


def rows(said, title='Records'):
    view = next(each for each in said.views if each['title'] == title)
    return [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]


def sources(p, event, own=OWN):
    return {each['mapped']['record']: each for each in p[own].event(event)['sources']}


def derivation(p, event, own=OWN):
    return next(name for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == own and each.event == event)


def still_open(p, event, own=OWN):
    held = p[derivation(p, event, own)]
    return open_findings(p, held, p[own], p[own].event(event))


# ---- what is made -------------------------------------------------------------------------------


def test_the_events_are_the_systems_each_linked_and_the_header_says_what_it_rests_on(system):
    said = derive(system)
    own, life = system[OWN], system['Life']
    assert isinstance(own, Environment) and 'Carriage Life' in said.said
    assert [(each['name'], each['kind'], each['duration_s'], each['occurrences'], each['location'])
            for each in own.events] == [
        (each['name'], each['kind'], each['duration_s'], each['occurrences'], each['location'])
        for each in life.events]
    assert [each['original'] for each in own.events] == [
        {'event': each['name'], 'sha256': event_hash(each)} for each in life.events]
    assert own.rests_on == {
        'environment': 'Life',
        'component': {'name': 'Box', 'sha256': content_hash(system['Box'])},
        'map': {'name': 'Map', 'sha256': content_hash(system['Map'])}}
    assert 'rests on Life' in own.describe()


def test_the_shell_is_sent_what_reached_each_mapped_source_and_what_the_environment_rests_on(system, validate):
    derive(system)
    summary = projects.summary(projects.OpenProject(system))
    entries = {each['name']: each for each in summary['objects']}
    validate(summary, 'project')
    assert entries[OWN]['rests_on'] == {'environment': 'Life', 'component': 'Box', 'map': 'Map'}
    assert 'rests_on' not in entries['Life']
    sent = [each for event in entries[OWN]['events'] for each in event['sources']]
    held = [each['mapped']['reached'] for event in system[OWN].events for each in event['sources']]
    assert held and [each['reached'] for each in sent] == held
    assert {each['reached_short'] for each in sent} == {'reached by a rigid-body map'}
    # held as a model's class, since no gauge measured it there, and tagged by what is true of any route
    assert {(each['class'], each['tag']) for each in sent} == {('model', 'mapped')}
    assert not any('tag' in each for event in entries['Life']['events'] for each in event['sources'])
    assert not any('reached' in each for event in entries['Life']['events'] for each in event['sources'])
    (reading,) = [each for each in show._alone(system, OWN, [])[0] if each['view'] == 'reading']
    assert reading['rows'][0]['value'] == 'the environment Life, the component Box and the map Map'


def test_the_routes_of_a_plots_legend_are_each_said_once_with_no_band():
    how = ('reached by a rigid-body map 20 to 60 Hz, reached by a modal map (model shapes) 60 to 400 Hz, '
           'reached by a rigid-body map 400 to 500 Hz, carried through a measured map 500 to 1000 Hz')
    assert reached_short(how) == 'reached by a rigid-body map, a modal map, a measured map'
    assert reached_short('expanded through mode shapes') == 'expanded through mode shapes'


def test_each_record_with_a_matrix_is_mapped_as_the_step_maps_it_and_tagged(system):
    by_hand = copy.deepcopy(system)
    derive(system)
    assert set(sources(system, 'Cruise')) == {'Table', 'Run 2'}
    assert set(sources(system, 'Climb')) == {'Run 3'} and not system[OWN].event('Descent')['sources']
    for event, name in (('Cruise', 'Table'), ('Cruise', 'Run 2'), ('Climb', 'Run 3')):
        source = sources(system, event)[name]
        (want,) = done(by_hand, 'map_to_component', source=name, map='Map', derivation='Record')
        got, dofs = matrix(system, source['object'])
        np.testing.assert_allclose(got, matrix(by_hand, want)[0], rtol=1e-12)
        assert dofs == by_hand['Map'].targets
        assert source['class'] == 'model' and source['predicted'] and source['label'] == HARDWARE
        assert source['mapped']['reached'] == how_mapped(system[source['object']]) == \
            'reached by a rigid-body map 20 to 200 Hz'
        assert source['mapped']['matrix'] == name
        # one step a record, whose reads are the matrix and the map by hash
        step = next(each for each in system[derivation(system, event)].steps
                    if each['produced'][0]['name'] == source['object'])
        assert {each['name']: each['sha256'] for each in step['reads']} == {
            name: content_hash(system[name]), 'Map': content_hash(system['Map'])}
        assert 'route_of_each_band' in step['quality'][0]


def test_a_mapped_record_keeps_the_weight_the_adder_and_the_unit_its_event_gave_it(system):
    derive(system)
    held = sources(system, 'Cruise')
    assert (held['Run 2']['weight'], held['Run 2']['uncertainty_db'], held['Run 2']['unit']) == (
        0.5, 1.5, 'A')
    assert held['Table']['weight'] == 1.0 and 'unit' not in held['Table']


def test_what_cannot_be_mapped_is_listed_with_what_to_do_and_the_rest_go_ahead(system):
    said = derive(system)
    held = {(each['Event'], each['Record']): each for each in rows(said)}
    assert len(held) == 7 and sum(each['What Is Done'] == 'Map' for each in held.values()) == 3
    raw = held['Cruise', 'Raw']
    assert raw['What Is Done'] == 'Cannot be mapped' and 'compute its cross spectra' in raw[
        'Why, or What to Do']
    assert '3X+' in held['Climb', 'Short']['Why, or What to Do']
    assert 'Descent: none of its records can be mapped' in said.said
    # the lab test is not meant to be mapped: it is in the table, and no warning counts it
    bench = held['Cruise', 'Bench']
    assert bench['What Is Done'] == 'Not mapped' and 'is not a field record' in bench['Why, or What to Do']
    cannot = sum(each['What Is Done'] == 'Cannot be mapped' for each in held.values())
    (row,) = [each for view in said.views for each in view.get('rows', ())
              if isinstance(each, dict) and each.get('label') == 'Cannot be mapped']
    assert cannot == 3 and row['value'].startswith('3 records')


def test_an_event_of_lab_tests_alone_is_refused_since_no_field_record_can_be_mapped(system):
    done(system, 'new_environment', title='Bay', name='Bay')
    done(system, 'add_environment_event', environment='Bay', event='Test', kind='random', duration_s=60.0,
         occurrences=1)
    done(system, 'add_environment_source', environment='Bay', event='Test', source='Bench', source_class='lab')
    said = ask(system, DERIVE, environment='Bay', map='Map', keep=True)
    assert said.kind == 'refused' and 'A lab test checks a map' in said.said


def test_it_is_shown_before_anything_is_made_and_the_run_does_what_was_shown(system):
    before, content = list(system), content_hash(system['Life'])
    for preview in (False, True):
        shown = ask(system, DERIVE, environment='Life', map='Map', preview=preview)
        assert shown.kind == 'ok' and 'the statistics are taken at the component' in shown.said
        assert list(system) == before and content_hash(system['Life']) == content
        # the map by its name, and the records counted under a label of their own
        assert str(shown.views).count("'label': 'Map',") == 1 and 'Records to map' in str(shown.views)
    made = derive(system)
    assert rows(shown) == rows(made)
    assert 'Records mapped' in str(made.views) and 'Records to map' not in str(made.views)


def test_only_an_environment_with_nothing_to_map_is_refused(system):
    done(system, 'new_environment', name='Bare')
    said = ask(system, DERIVE, environment='Bare', map='Map', keep=True)
    assert said.kind == 'refused' and 'add the field records first' in said.said
    done(system, 'add_environment_event', environment='Bare', event='Climb', kind='random',
         duration_s=1.0)
    done(system, 'add_environment_source', environment='Bare', event='Climb', source='Short',
         source_class='field')
    before = list(system)
    said = ask(system, DERIVE, environment='Bare', map='Map', keep=True)
    assert said.kind == 'refused' and 'no record of Bare can be mapped' in said.said
    assert 'Short does not have 3X+' in said.said and list(system) == before


def test_it_is_held_by_a_file_and_follows_a_rename(system, tmp_path):
    from hertzforge import Project

    derive(system)
    system.save(tmp_path / 'one.hforge')
    back = Project.open(tmp_path / 'one.hforge')
    assert back[OWN] == system[OWN] and content_hash(back[OWN]) == content_hash(system[OWN])
    for old, new in (('Life', 'Service'), ('Map', 'Way'), ('Run 2', 'Second')):
        back.rename(old, new)
    done(back, 'edit_environment_event', environment='Service', event='Climb', new_name='Ascent')
    rests = back[OWN].rests_on
    assert (rests['environment'], rests['map']['name']) == ('Service', 'Way')
    assert back[OWN].event('Climb')['original']['event'] == 'Ascent'
    assert sources(back, 'Cruise')['Second']['mapped']['map'] == 'Way'
    said = derive(back, environment='Service', map='Way')
    assert {each['What Is Done'] for each in rows(said)} == {'As it is', 'Cannot be mapped', 'Not mapped'}
    back.rename('Box', 'Unit')
    assert back[OWN].rests_on['component']['name'] == 'Unit'


# ---- brought up to date -------------------------------------------------------------------------


def louder(p, name, by=2.0):
    """A record measured again under its own name."""
    p[name].ordinate = np.asarray(p[name].ordinate) * by


def weigh(p, environment, event, name, weight):
    """Give a source another weight as a person does: take it out and name it again."""
    held = p[environment]._source(event, name)
    done(p, 'remove_environment_source', environment=environment, event=event, name=name)
    done(p, 'add_environment_source', environment=environment, event=event, source=name,
         source_class=held['class'], weight=weight)


def since(p, event):
    return [each for each in still_open(p, event) if each.kind == 'mapped_since']


def test_nothing_changed_is_nothing_done(system):
    derive(system)
    before = {name: content_hash(each) for name, each in system.items()}
    assert not since(system, 'Cruise') and not since(system, 'Climb')
    assert 'Map again' not in {each['What Is Done'] for each in rows(derive(system))}
    assert {name: content_hash(each) for name, each in system.items()} == before


def test_a_changed_record_is_one_look_with_one_action_that_maps_it_again(system):
    from hertzforge.service.ops_environment import opens_of

    derive(system)
    was = {each: matrix(system, sources(system, 'Cruise')[each]['object'])[0]
           for each in ('Table', 'Run 2')}
    louder(system, 'Run 2')
    (told,) = since(system, 'Cruise')
    assert told.severity == 'look' and 'Run 2 changed' in told.finding
    assert not since(system, 'Climb')
    # told once: the general rules say nothing beside it of the same change
    assert not [each for each in still_open(system, 'Cruise')
                if each.kind in ('input_changed', 'link_changed', 'source_changed')]
    name = derivation(system, 'Cruise')
    (link,) = opens_of(name, system[name], told)
    assert link['operation'] == 'project.derive_for_component'
    many = len(system[derivation(system, 'Cruise')].steps)
    said = derive(system, map='', **link['params'])
    held = {(each['Event'], each['Record']): each['What Is Done'] for each in rows(said)}
    assert held['Cruise', 'Run 2'] == 'Map again' and held['Cruise', 'Table'] == 'As it is'
    assert not since(system, 'Cruise')
    now = {each: matrix(system, sources(system, 'Cruise')[each]['object'])[0]
           for each in ('Table', 'Run 2')}
    np.testing.assert_allclose(now['Run 2'], 2.0 * was['Run 2'], rtol=1e-12)
    np.testing.assert_array_equal(now['Table'], was['Table'])
    assert len(system[derivation(system, 'Cruise')].steps) == many, 'in its place'


def test_a_new_record_and_a_new_event_are_told_of_and_added(system):
    derive(system)
    system.add('Run 4', record(9))
    done(system, 'add_environment_source', environment='Life', event='Climb', source='Run 4',
         source_class='field')
    done(system, 'add_environment_event', environment='Life', event='Landing', kind='random',
         duration_s=5.0, occurrences=2)
    (told,) = since(system, 'Climb')
    assert 'Run 4 can be mapped and is not' in told.finding
    said = derive(system)
    assert 'Landing added' in said.said
    assert set(sources(system, 'Climb')) == {'Run 3', 'Run 4'}
    assert system[OWN].event('Landing')['original']['event'] == 'Landing'


def test_a_changed_event_is_taken_and_one_somebody_changed_here_is_left_and_said(system):
    derive(system)
    done(system, 'edit_environment_event', environment=OWN, event='Climb', duration_s=99.0)
    for event in ('Climb', 'Cruise'):
        done(system, 'edit_environment_event', environment='Life', event=event, duration_s=44.0)
    assert since(system, 'Cruise') and since(system, 'Climb')
    said = derive(system)
    assert system[OWN].event('Cruise')['duration_s'] == 44.0
    assert system[OWN].event('Climb')['duration_s'] == 99.0
    assert 'Climb was changed here' in said.said and '44 s' in said.said
    assert not since(system, 'Cruise') and not since(system, 'Climb')


def test_a_weight_typed_here_and_a_source_taken_out_stay_as_a_person_left_them(system):
    derive(system)
    named = {each: sources(system, 'Cruise')[each]['object'] for each in ('Table', 'Run 2')}
    weigh(system, OWN, 'Cruise', named['Run 2'], 0.25)
    done(system, 'remove_environment_source', environment=OWN, event='Cruise', name=named['Table'])
    weigh(system, 'Life', 'Cruise', 'Run 2', 0.75)
    louder(system, 'Run 2')
    said = derive(system)
    held = sources(system, 'Cruise')
    assert set(held) == {'Run 2'} and held['Run 2']['weight'] == 0.25
    assert 'keeps the weight, adder and unit it was given here' in said.said
    assert next(each for each in rows(said) if each['Record'] == 'Table')['What Is Done'] == 'Left'
    # and again, once the system's changed after that
    weigh(system, 'Life', 'Cruise', 'Run 2', 0.8)
    derive(system)
    assert sources(system, 'Cruise')['Run 2']['weight'] == 0.25
    # one nobody changed here follows the system's
    weigh(system, 'Life', 'Climb', 'Run 3', 0.6)
    derive(system)
    assert sources(system, 'Climb')['Run 3']['weight'] == 0.6


def test_the_later_steps_follow_with_their_values_and_what_was_accepted_stays(system):
    derive(system)
    named = [sources(system, 'Cruise')[each]['object'] for each in ('Table', 'Run 2')]
    held = {'derivation': derivation(system, 'Cruise')}
    (made,) = done(system, 'derive_reference_matrix', source=named[0], more=named[1], exponent=7.0,
                   service_seconds=600.0, test_seconds=60.0, margin_db=2.5,
                   coherence_confidence=0.0, **held)
    before = np.asarray(system[made].ordinate).copy()
    taken = next(each for each in still_open(system, 'Cruise') if each.kind == 'rests_on_mapping'
                 or each.accepts and each.kind not in ('mapped_since',))
    done(system, 'accept_derivation_finding', finding=taken.finding, by='A. Person',
         text='Looked at', **held)
    for each in ('Table', 'Run 2'):
        louder(system, each)
    said = derive(system)
    assert 'the later steps of' in said.said
    np.testing.assert_allclose(system[made].ordinate, 2.0 * before, rtol=1e-9)
    step = system[held['derivation']].steps[-1]
    assert step['params']['margin_db'] == 2.5
    assert [each['text'] for each in system[held['derivation']].acceptances] == ['Looked at']


def test_a_product_changed_by_hand_is_left_and_said(system):
    derive(system)
    name = sources(system, 'Climb')['Run 3']['object']
    louder(system, name, 1.5)
    kept = np.asarray(system[name].ordinate).copy()
    louder(system, 'Run 3')
    said = derive(system)
    np.testing.assert_array_equal(system[name].ordinate, kept)
    assert f'{name} was changed since it was mapped' in said.said


def test_a_changed_region_makes_the_map_again_and_every_record_after_it(system):
    derive(system)
    system['Face'].notes = 'Checked'
    (told,) = since(system, 'Climb')
    assert 'Face, which Map was made from' in told.finding
    said = derive(system)
    assert 'it was made again with the values it had' in said.said
    assert not system['Map'].changed_since(system)
    assert not since(system, 'Climb') and not since(system, 'Cruise')


def test_another_map_given_by_name_takes_the_place_of_the_first(system):
    derive(system)
    many = len(system[derivation(system, 'Cruise')].steps)
    done(system, 'make_component_map', component='Box', region='Face', geometry='Fixture',
         give='interface', bands='rigid', name='Six', keep=True)
    done(system, DERIVE, environment='Life', map='Six', keep=True)
    other = next(name for name, each in system.items() if isinstance(each, Environment)
                 and name not in ('Life', OWN))
    assert system[other].rests_on['map']['name'] == 'Six', 'one environment for each map'
    system.rename(other, 'Beside')
    derive(system, map='Six', name=OWN)
    assert system[OWN].rests_on['map']['name'] == 'Six'
    held = sources(system, 'Cruise')
    assert set(held) == {'Table', 'Run 2'} and {each['mapped']['map'] for each in held.values()
                                                } == {'Six'}
    assert matrix(system, held['Table']['object'])[1][:3] == ['X+', 'Y+', 'Z+']
    assert len(system[derivation(system, 'Cruise')].steps) == many, 'in the places they had'


def test_what_an_open_finding_of_a_record_says_shows_in_the_components_derivation(system):
    """Through the chain any derivation has: what is open on the matrix the system's steps made."""
    (first,) = done(system, 'start_derivation', environment='Life', event='Climb',
                    name='Climb Record')
    system.add('Raw 2', copy.deepcopy(system['Raw']))
    done(system, 'add_environment_source', environment='Life', event='Climb', source='Raw 2',
         source_class='field')
    (made,) = done(system, 'reduce_data', source='Raw 2', spectrum='matrix', frame_s=0.25,
                   low_hz=20.0, high_hz=200.0, derivation=first)
    theirs = [each for each in still_open(system, 'Climb', 'Life') if 'Raw 2' in each.finding]
    derive(system)
    assert sources(system, 'Climb')['Raw 2']['mapped']['matrix'] == made
    assert {each.kind for each in theirs} >= {'not_screened', 'few_averages'}
    (shown,) = [each for each in still_open(system, 'Climb') if each.kind == 'input_blocked']
    assert f'{first}, which made {made}, is itself blocked by 1 finding' in shown.finding
    few = next(each for each in theirs if each.kind == 'few_averages')
    assert few.severity == 'look', 'a caution of the data, which blocks neither'


@pytest.mark.parametrize('bands, model', [('20-200: rigid', False), ('20-200: modal', True)])
def test_that_records_were_mapped_is_said_once_and_of_a_model_only_where_one_is_in_the_map(
        system, bands, model, monkeypatch):
    if model:
        (by,) = done(system, 'make_component_map', **{**system['Map'].made_with, 'name': 'Way', 'keep': True})
        # the words of a map whose band is by a model's shapes
        monkeypatch.setattr(type(system[by]), 'reached', lambda *_: 'reached by a modal map (model shapes) 20 to 200 Hz')
    derive(system, map='Way' if model else 'Map')
    named = [sources(system, 'Cruise')[each]['object'] for each in ('Table', 'Run 2')]
    where = {'derivation': derivation(system, 'Cruise')}
    (made,) = done(system, 'derive_reference_matrix', source=named[0], more=named[1], exponent=7.0,
                   service_seconds=600.0, test_seconds=60.0, margin_db=0.0, **where)
    done(system, 'add_margin', specification=made, margin_db=3.0, reason='Ours', **where)
    (told,) = [each for each in still_open(system, 'Cruise') if each.kind == 'rests_on_mapping']
    assert told.words.startswith('Rests on a mapping, 2 records: ')
    assert all(each in told.words for each in named) and 'what is made of them' in told.words
    assert ('a model\'s prediction' in told.words) is model
    assert ('mapped, and not measured there' in told.words) is not model
    # accepted once, it stays so after another step
    done(system, 'accept_derivation_finding', finding=told.finding, by='A. Person', text='Known', **where)
    done(system, 'add_margin', specification=made, margin_db=1.0, reason='Ours', **where)
    assert not [each for each in still_open(system, 'Cruise') if each.kind == 'rests_on_mapping']
    listed = str(ask(system, 'edit_environment_event', environment=OWN, event='Cruise', location='Bay 2').views)
    assert f'{named[0]} (mapped, ' in listed and '(model, ' not in listed


def test_a_matrix_changed_since_its_step_is_said_to_have_changed_and_not_to_be_absent(system):
    (first,) = done(system, 'start_derivation', environment='Life', event='Cruise', name='Of Cruise')
    (made,) = done(system, 'reduce_data', source='Raw', spectrum='matrix', frame_s=0.25,
                   low_hz=20.0, high_hz=200.0, derivation=first)
    louder(system, made)
    held = {(each['Event'], each['Record']): each['Why, or What to Do'] for each in rows(derive(system))}
    assert held['Cruise', 'Raw'].startswith(f'{made} changed since step 1 of {first} made it')
    assert 'do that step again' in held['Cruise', 'Raw']
    # the same record in an event no step reduced it in has none
    assert held['Descent', 'Raw'].startswith('It has no matrix yet')


def test_a_map_made_under_a_name_in_use_says_it_is_beside_the_old_and_who_reads_that(system):
    derive(system)
    said = ask(system, 'make_component_map', **{**system['Map'].made_with, 'name': 'Map', 'keep': True})
    told = str(said.views)
    assert 'Map was in the project already and stays as it was, and this map is Map (2)' in told
    assert derivation(system, 'Cruise') in told and 'still read Map' in told
    alone = ask(system, 'make_component_map', **{**system['Map'].made_with, 'name': 'Way', 'keep': True})
    assert 'in the project already' not in str(alone.views)


# ---- an agent, and what was issued --------------------------------------------------------------


def referenced(p):
    """The component's Cruise with a reference derived: (its derivation, the reference)."""
    derive(p)
    named = [sources(p, 'Cruise')[each]['object'] for each in ('Table', 'Run 2')]
    name = derivation(p, 'Cruise')
    (made,) = done(p, 'derive_reference_matrix', source=named[0], more=named[1], exponent=7.0,
                   service_seconds=600.0, test_seconds=60.0, margin_db=2.5,
                   coherence_confidence=0.0, derivation=name)
    return name, made


def test_an_agent_makes_it_and_leaves_the_later_steps_to_a_person(system):
    (own,) = [each for each in done(system, DERIVE, 'helper', environment='Life', map='Map',
                                    keep=True) if isinstance(system[each], Environment)]
    chosen = sources(system, 'Cruise', own)['Table']['chosen']
    assert chosen['class']['by'] != 'person'
    name, made = referenced(system)
    louder(system, 'Table')
    before = content_hash(system[made])
    said = derive(system, 'helper')
    assert next(each for each in rows(said) if each['Record'] == 'Table')['What Is Done'
                                                                         ] == 'Map again'
    assert content_hash(system[made]) == before
    assert f'{name} is out of date, and bringing it up to date is a person' in said.said


def test_what_was_issued_stays_and_the_next_revision_is_mapped_again(system):
    name, made = referenced(system)
    accept_no_check(system)
    done(system, 'issue_derivation', with_open=True, by='A. Person', specification=made,
         derivation=name)
    held = {each: content_hash(system[each]) for each in (
        'Map', *(source['object'] for source in sources(system, 'Cruise').values()))}
    louder(system, 'Table')
    system['Face'].notes = 'Checked'
    said = derive(system)
    assert 'an issued specification rests on Map, so it stays as it was made' in said.said
    assert 'start the next revision from it' in said.said
    assert {each: content_hash(system[each]) for each in held} == held
    done(system, 'start_derivation', environment=OWN, event='Cruise', name='Next', revises=name)
    kept = content_hash(system[OWN])
    said = derive(system, 'helper')
    assert 'so changing it or its sources is a person' in said.said
    assert content_hash(system[OWN]) == kept
    said = derive(system)
    assert next(each for each in rows(said) if each['Record'] == 'Table')['What Is Done'
                                                                         ] == 'Map again'
    assert {each: content_hash(system[each]) for each in held} == held, 'the issue keeps its own'
    now = sources(system, 'Cruise')['Table']['object']
    assert now not in held
