"""What a step finds out is recorded once and read the same everywhere: the check's verdict on the
sheet, that a waveform was returned to rest, a floor that still holds its tones, the one record a
reference is of, and an accepted finding with its unit."""

import numpy as np

from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.service import projects

from .specify_states import done
from .test_specify_sheet_recorded import RECORD, facts, issued, made_by


def last_entry(project, key):
    return next(entry[key] for step in reversed(project['Record'].steps)
                for entry in step['quality'] if key in entry)


def test_the_sheet_says_can_be_run_as_the_check_did():
    project, spec = made_by('derive_reference_matrix')
    alone = last_entry(project, 'realizable')['words']
    done(project, 'check_feasibility', specification=spec, acceleration=1e-3, **RECORD)
    said = facts(issued(project, spec))['Can be run']
    assert said.startswith('No: over a limit of the station')
    assert f'The matrix by itself: {alone[0].lower()}{alone[1:]}' in said, 'both are kept apart'

    project, spec = made_by('derive_reference_matrix')
    done(project, 'check_feasibility', specification=spec, acceleration=1e6, **RECORD)
    assert facts(issued(project, spec))['Can be run'].startswith(
        ('Yes: within every limit given', 'Not known: not all of it could be checked'))


def test_a_reference_of_one_record_keeps_which():
    project, spec = made_by('derive_reference_matrix', more='')
    step = project['Record'].steps[-1]
    assert last_entry(project, 'one_record') == step['params']['source']
    assert facts(issued(project, spec))['Statistic'] == (
        f'One record, `{step["params"]["source"]}`: nothing to average')
    project, _spec = made_by('derive_reference_matrix')
    assert not any('one_record' in entry for entry in project['Record'].steps[-1]['quality'])


def test_a_waveform_put_at_rest_is_recorded_as_repaired():
    project, spec = made_by('replication_reference')
    (repair,) = last_entry(project, 'repairs')
    assert repair['kind'] == 'return_to_rest' and 'sin(pi t/T)' in repair['method']
    assert facts(issued(project, spec))['Repairs'].startswith(
        'velocity and displacement returned to zero at the end')


def test_a_floor_that_still_holds_its_tones_is_said():
    project, _spec = made_by('mixed_specification')
    step = project['Record'].steps[-1]
    assert 'still holds' not in step['note'], 'the floor Lift Tones left'
    floor, tones = project[step['params']['floor']], project[step['params']['tones']]
    # the tone as an unlifted spectrum has it: its mean square over a few lines
    f, at = floor.abscissa, float(tones.tones[0].frequency[0])
    lines = np.unique(np.concatenate([f, at + np.linspace(-4.0, 4.0, 17)]))
    lines = lines[(lines >= f[0]) & (lines <= f[-1])]
    raw = floor.ordinate[0].real
    level = np.interp(lines, f, raw) + np.where(
        np.abs(lines - at) <= 0.5, float(tones.tones[0].amplitude.max()) ** 2 / 2.0, 0.0)
    unlifted = type(floor)(lines, level[None], response_dof=floor.response_dof,
                           reference_dof=floor.reference_dof,
                           ordinate_dim=floor.ordinate_dim)
    project.add('Unlifted', unlifted)
    done(project, 'mixed_specification', **{**step['params'], 'floor': 'Unlifted',
                                           **RECORD})
    note = project['Record'].steps[-1]['note']
    assert 'Unlifted still holds tones that are laid on it here' in note
    assert '100 to 102 Hz at 1Z+' in note


def test_an_accepted_finding_is_listed_with_the_unit_of_its_limit():
    project, spec = made_by('derive_reference_matrix')
    done(project, 'check_feasibility', specification=spec, acceleration=1e-3, **RECORD)
    name = next(str(each) for each in (
        SpecifyFinding.from_dict(f).name for f in last_entry(project, 'findings'))
        if 'against' in each)
    done(project, 'accept_derivation_finding', finding=name, by='A. Person', **RECORD)
    (one, *_rest) = [each for each in projects._accepted(project['Record'], project)
                     if 'acceleration' in each['finding'].lower()]
    assert 'shown' in one and one['shown'].startswith(one['finding'].partition(', against')[0])
    assert one['shown'] != one['finding'] and 'm/s²' in one['shown'].partition('against ')[2]


def test_one_line_off_is_a_line():
    from hertzforge.service.ops_specify_issue import _finding_rows

    rows = _finding_rows([SpecifyFinding.of('target_missed', channel_name=dof, measured=count,
                                            unit='lines', measure='off by more than 1 dB')
                          for dof, count in (('101Z+', 1.0), ('102Z+', 2.0))])
    assert '101Z+ 1 line, 102Z+ 2 lines off by more than 1 dB' in rows[0]['value']
