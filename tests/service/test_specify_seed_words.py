"""What a seed fills, in words: an entry a person can read for each thing it is of."""

import copy

import pytest

from hertzforge.core.tone_phase import phased

from .specify_clients import Client
from .specify_states import REQUESTS, state

SEEDED = sorted(op.removeprefix('issue_to_') for op in REQUESTS if op.startswith('issue_to_'))


def seeded(module, tones=None):
    """What a state's issued specification fills, or a copy of it with the tones `tones` makes of
    its own."""
    which, params = REQUESTS[f'issue_to_{module}']
    project, names = state(which)
    name, more = params['specification'].format(**names), {}
    if tones is not None:
        own = next(obj for obj in project.values() if type(obj).__name__ == 'SineSweepSpecification')
        project['Other Tones'] = tones(own)
        project['Other Floor'] = copy.deepcopy(project[name])
        name = 'Other Floor'
        more['tones'] = 'Other Tones'
    answer = Client(project).ask('project.seed', module=module, name=name, **more)
    assert answer.ok, answer.error
    return answer.result


def lines_of(part, label):
    return next(each['lines'] for each in part['shown'] if each['label'] == label)


@pytest.mark.parametrize('module', SEEDED)
def test_every_entry_says_what_it_is_and_no_name_is_said_as_its_own_kind(module):
    part = seeded(module)
    for each in part['shown']:
        assert each['label'] and each['lines']
        for line in each['lines']:
            assert line[0].isupper() or line[0].isdigit() or line[0] == '-', line
            name, _colon, rest = line.partition(': ')
            assert name.lower() != rest.lower() and 'None' not in line, line
    # an entry is put where the draft takes it, so every path is one the seed fills
    filled = {each['path'] for each in part['sets']} | {each['set'] for each in part['imports']}
    assert {each['path'] for each in part['shown']} == filled


def test_a_mixed_seed_says_its_floor_as_one_entry_and_each_tone_in_one_line():
    part = seeded('mixed')
    held = {each['id']: each for each in next(each['value'] for each in part['sets']
                                              if each['path'] == 'parts')}
    floor = lines_of(part, 'Floor')
    assert len(floor) == len(held['floor']['breakpoints']) and floor[0].startswith('1 Hz: ')
    assert lines_of(part, 'Floor alarm band') == ['3 dB below, 3 dB above']
    assert lines_of(part, 'Tones') == [
        'Tone 1: 0.3075 g, 100 to 102 Hz at 0.03342 Hz a second, for the whole test']
    assert lines_of(part, 'Narrowbands') == [
        'Narrowband 1: 0.00421 g²/Hz at 406 Hz, for the whole test, 12.37 Hz wide']


@pytest.mark.parametrize(('degrees', 'where', 'said'), [
    ([0, 30, 0, 0], 'Run 3', 'phase 0, 30, 0, 0 degrees, measured in Run 3'),
    ([0, 0, 0, 0], None, 'phase 0 degrees at each, assumed'),
    ([0, 30, 0, 0], '', 'phase 0, 30, 0, 0 degrees, as specified'),
    ([0, 0, 0, 0], '', 'phase 0 degrees at each, not in the specification')])
def test_a_tone_of_several_controls_says_where_its_phase_is_from(degrees, where, said):
    part = seeded('mimo_mixed', lambda own: phased(own, [degrees], [where]))
    assert lines_of(part, 'Tones') == [
        f'Blade: 1, 0.9, 1.1, 1 g at controls 1 to 4, at 144 Hz, for the whole test; {said}']


def test_a_shock_target_is_an_entry_for_each_control():
    part = seeded('mimo_shock')
    assert lines_of(part, 'Target, 2Z+') == ['1250 Hz: 2.2 g', '1575 Hz: 2.2 g']
