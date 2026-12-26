"""Steps of a derivation done again, brought up to date, removed and undone: what is open after
each says one thing of one fact, and an act of a person is undone as the one act it was."""

import copy

from hertzforge.core.derivation import DerivationRecord, open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service.ops_environment import _life_now
from hertzforge.service.redo import doing_again

from .specify_projects import asked
from .specify_states import ask
from .test_specify_bring_up import done, shaped


def found(project, name='R'):
    return open_findings(project, project[name], *_life_now(project, project[name]))


def about(project, *kinds, name='R'):
    return [each for each in found(project, name) if each.kind in kinds]


def state(project, name='R'):
    """The steps with what each read and made, and what the project holds."""
    return ([(step['operation'], [(e['name'], e['sha256']) for e in step['reads']],
              [(e['name'], e['sha256']) for e in step['produced']])
             for step in project[name].steps],
            {held: content_hash(obj) for held, obj in project.items()
             if not isinstance(obj, DerivationRecord)})


def combined_again(project, sigma=5.0):
    with doing_again(0):
        done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
             keep=True, sigma_db=sigma, derivation='R')


def shaped_again(project, count):
    with doing_again(1):
        done(project, 'shape_profile', max_breakpoints=count, keep=True, derivation='R',
             limit=project['R'].steps[0]['produced'][0]['name'])


def chain():
    """Combined, shaped, edited in place, with a margin on it."""
    project = shaped()
    profile = project['R'].steps[1]['produced'][0]['name']
    done(project, 'undo_last_step', derivation='R')
    done(project, 'set_band_edge', specification=profile, kind='abort', side='upper',
         segments='1', decibels=5.0, derivation='R')
    done(project, 'add_margin', specification=profile, margin_db=3.0, reason='ours',
         derivation='R')
    return project


def screened(path):
    """A record screened, one finding of it decided by a person, and the record changed since."""
    project, params = asked('apply_finding_action', path / 'spec.hforge')
    name = params['derivation']
    assert ask(project, 'apply_finding_action', **params).kind == 'ok'
    source = project[name].steps[0]['reads'][0]['name']
    changed = copy.deepcopy(project[source])
    changed.ordinate = changed.ordinate * 1.01
    project[source] = changed
    return project, name


def test_a_product_made_again_under_its_name_is_said_to_be_as_it_was():
    project = chain()
    combined_again(project)
    (said,) = about(project, 'step_stale')
    assert 'as it was before step 1 made it again' in said.words
    assert 'replaced with' not in said.words


def test_a_step_done_again_over_an_edit_in_place_is_one_fact():
    project = chain()
    combined_again(project)
    shaped_again(project, 8)
    assert not about(project, 'product_changed', 'changed_outside')
    assert [each.step for each in about(project, 'step_stale')] == [2]


def test_an_edit_in_place_that_was_lost_is_said_by_the_step_that_did_it():
    project = chain()
    shaped_again(project, 8)                      # the same profile, without the edit after it
    (said,) = about(project, 'product_changed', 'changed_outside', 'step_stale')
    assert 'is as step 2 made it, without what step 3 did to it' in said.words
    assert said.action == 'Do step 3 again'
    done(project, 'bring_up_to_date', derivation='R')
    assert not about(project, 'product_changed', 'step_stale')


def test_what_a_removed_step_made_is_not_called_a_source_nobody_listed():
    project = chain()
    done(project, 'remove_derivation_step', derivation='R', step=1)
    assert not [each for each in found(project) if 'Not a source of the event' in each.words]
    (said,) = about(project, 'input_taken_out')
    assert said.words.startswith('Step 1 is stale') and 'taken out' in said.words
    assert 'take it out too' in said.action


def test_a_step_whose_input_was_taken_out_is_not_offered_a_run_that_is_refused():
    project = chain()
    done(project, 'remove_derivation_step', derivation='R', step=1)
    answer = ask(project, 'bring_up_to_date', derivation='R')
    assert answer.kind == 'refused'
    assert 'which is not one of the choices' not in answer.said and 'taken out' in answer.said


def test_a_step_that_changed_an_object_in_place_is_not_recorded_by_hand_too():
    project = chain()
    combined_again(project)
    done(project, 'bring_up_to_date', derivation='R')
    assert len(project['R'].steps) == 4
    assert not any(step.get('by_hand') for step in project['R'].steps)


def test_a_decision_on_a_finding_takes_its_own_place_when_brought_up_to_date(tmp_path):
    project, name = screened(tmp_path)
    before = [step['operation'] for step in project[name].steps]
    assert ask(project, 'bring_up_to_date', derivation=name).kind == 'ok'
    steps = project[name].steps
    assert [step['operation'] for step in steps] == before
    assert not any(step.get('by_hand') for step in steps)
    assert steps[1]['chosen']['action']['by'] == 'person'
    assert not about(project, 'changed_outside', 'product_changed', 'step_stale', name=name)


def test_bringing_up_to_date_is_undone_as_one_act():
    project = chain()
    combined_again(project)
    before = state(project)
    done(project, 'bring_up_to_date', derivation='R')
    assert state(project) != before and not about(project, 'step_stale')
    answer = ask(project, 'undo_last_step', derivation='R')
    assert answer.kind == 'ok' and 'Bringing up to date, which ran 3 steps again' in answer.said
    assert state(project) == before
    assert [each['what'] for each in project['R'].history][-3:] == ['undone'] * 3
    assert not about(project, 'changed_outside', 'product_changed')


def test_a_source_taken_as_it_is_now_is_given_back_with_the_steps(tmp_path):
    project, name = screened(tmp_path)
    before = state(project, name)
    assert ask(project, 'bring_up_to_date', derivation=name).kind == 'ok'
    assert ask(project, 'undo_last_step', derivation=name).kind == 'ok'
    assert state(project, name) == before
    assert about(project, 'source_changed', 'input_changed', name=name)


def test_bringing_up_to_date_is_not_undone_in_part_by_a_program_that_holds_nothing():
    project = chain()
    combined_again(project)
    done(project, 'bring_up_to_date', derivation='R')
    project._before_brought = {}                 # as when the project is opened again
    before = state(project)
    answer = ask(project, 'undo_last_step', derivation='R')
    assert answer.kind == 'refused' and 'until the project is closed' in answer.said
    assert state(project) == before


def test_a_product_edited_since_is_not_written_over_by_an_undo():
    project = chain()
    combined_again(project)
    done(project, 'bring_up_to_date', derivation='R')
    name = project['R'].steps[-1]['produced'][0]['name']
    held = copy.deepcopy(project[name])
    held.ordinate = held.ordinate * 2.0
    project[name] = held
    before = state(project)
    answer = ask(project, 'undo_last_step', derivation='R')
    assert answer.kind == 'refused' and f'{name} was changed after' in answer.said
    assert state(project) == before


def test_a_step_recorded_after_it_is_what_undo_takes_back():
    project = chain()
    combined_again(project)
    done(project, 'bring_up_to_date', derivation='R')
    before = state(project)
    done(project, 'set_band_edge', specification=project['R'].steps[-1]['produced'][0]['name'],
         kind='abort', side='upper', segments='1', decibels=4.0, derivation='R')
    done(project, 'undo_last_step', derivation='R')
    assert state(project) == before


def test_a_step_done_again_in_the_second_another_was_made_is_the_one_undone():
    project = chain()
    before = state(project)
    combined_again(project)
    now = project['R']._steps[0]['at']
    for step in project['R']._steps:
        step['at'] = now
    done(project, 'undo_last_step', derivation='R')
    assert state(project) == before


def undone(project):
    done(project, 'undo_last_step', derivation='R')
    return state(project)


def test_undo_after_undoing_a_step_done_again_goes_on_to_the_step_before():
    project = chain()
    before = state(project)
    combined_again(project)
    assert undone(project) == before
    steps, _held = undone(project)
    assert steps == before[0][:-1]                   # the margin, which was done last
    assert not about(project, 'step_stale')
    assert [each['what'] for each in project['R'].history][-3:] == ['done_again', 'undone', 'undone']


def test_each_undo_takes_back_one_more_of_a_step_done_again_twice():
    project = chain()
    first = state(project)
    combined_again(project)
    second = state(project)
    combined_again(project, 6.0)
    assert undone(project) == second
    assert undone(project) == first
    assert undone(project)[0] == first[0][:-1]


def test_a_step_after_one_done_again_is_undone_before_it():
    project = chain()
    before = state(project)
    combined_again(project)
    again = state(project)
    done(project, 'add_margin', specification=project['R'].steps[1]['produced'][0]['name'],
         margin_db=1.0, reason='another', derivation='R')
    assert undone(project) == again
    assert undone(project) == before
    assert undone(project)[0] == before[0][:-1]


def test_a_step_that_moved_those_that_rest_on_it_is_undone_with_them():
    """A limit made again the same under another name, from what a later step made: the profile
    over it comes after it and reads it, and undoing it gives back the order and the name."""
    limit, other = 'a' * 64, 'b' * 64
    record = DerivationRecord('Life', 'Flight')
    for reads, made in (((), ('Limit', limit)), ((('Limit', limit),), ('Profile', 'c' * 64)),
                        ((), ('Other', other)), ((('Other', other),), ('Limit 2', limit))):
        record.append_step('combine', 'project.combine_sources', {}, {}, reads, [made])
    before = copy.deepcopy(list(record.steps[:3]))
    record.replace_step(0, 'person')
    assert [step['produced'][0]['name'] for step in record.steps] == ['Other', 'Limit 2', 'Profile']
    assert record.steps[2]['reads'][0]['name'] == 'Limit 2'
    record = DerivationRecord.from_json(record.to_json())
    assert record.before_last()[:2] == (1, 0)
    record.put_back('person')
    assert record.steps == before
    assert record.before_last()[:2] == (2, None)
