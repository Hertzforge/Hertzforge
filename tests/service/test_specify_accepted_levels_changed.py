"""No check was made, accepted by name; then the levels are four times what they were, and the
acceptance still lets the specification be issued unchecked."""

from __future__ import annotations

from hertzforge.core.derivation import open_findings, void_acceptances
from hertzforge.core.environment import content_hash
from hertzforge.service.ops_environment import _life_now

from . import specify_states as st
from .specify_clients import RECORD, Client
from .specify_requests import done, flat


def test_an_acceptance_of_no_check_is_of_the_levels_it_was_given_for():
    project, names = st.state('random')
    person, spec = Client(project), names['spec']
    was = content_hash(project[spec])
    person.do('accept_derivation_finding', finding=f'No check was made of {spec}', by='A. Person',
              text='The same levels were run last week.', **RECORD)
    project['Flight 1'].ordinate = project['Flight 1'].ordinate * 4.0
    person.do('bring_up_to_date', **RECORD)
    assert content_hash(project[spec]) != was, 'the levels changed'

    def asked():
        return [each.kind for each in open_findings(project, project['Record'], *_life_now(
            project, project['Record']), spec)]

    answer = person.op('issue_derivation', by='A. Person', with_open=True, **RECORD)
    assert 'no_check' in asked() and not answer.ok
    (void,) = void_acceptances(project['Record'], project, *_life_now(project, project['Record']))
    assert void['why'] == 'the data changed' and void['finding'].startswith('No check was made')
    # accepted anew, of the levels there are now
    person.do('accept_derivation_finding', finding=f'No check was made of {spec}', by='A. Person',
              text='Seen again.', **RECORD)
    assert 'no_check' not in asked()


def test_what_the_event_states_and_no_step_applied_is_accepted_of_the_levels_without_it():
    project = st.life_of()
    project['S1'] = flat(1.0)
    done(project, 'add_environment_source', environment='Life', event='E', source='S1',
         source_class='field', uncertainty_db=3.0)

    def unspent():
        return [each for each in open_findings(project, project['Record'], *_life_now(
            project, project['Record']), 'Limit') if each.kind == 'terms_unspent']

    for level in (1.0, 4.0):
        project['Limit'] = flat(level)
        project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['S1'], ['Limit'])
        (found,) = unspent()
        person = Client(project)
        person.do('accept_derivation_finding', finding=found.words, by='A. Person', text='Seen.',
                  **RECORD)
        assert not unspent()
