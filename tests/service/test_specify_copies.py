"""One record offered twice to a limit counts once, whatever it is called and however it came."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge import Project

from . import test_specify_mimo as several
from . import test_specify_shock as shocks
from . import test_specify_sine as sines
from .specify_clients import Client
from .test_specify_tailor import flight as flat


def flight(level):
    """A spectrum that is not one level all the way, as none measured is."""
    made = flat(level)
    made.ordinate = np.asarray(made.ordinate) * (1.5 + np.sin(made.abscissa / 90.0))
    return made


def random_spectra():
    project = Project('Random')
    project.add('A', flight(0.010))
    project.add('B', flight(0.012))
    return project, {}


def shock_histories():
    project = shocks.service()
    project.rename('Drop A', 'A')
    project.rename('Drop B', 'B')
    return project, {'per_octave': '12', 'low': 50.0, 'high': 1000.0}


def sine_levels():
    project = Project('Sine')
    project.add('A', sines.document())
    project.add('B', sines.document(0.5))
    return project, {}


def matrices():
    project = Project('Several')
    for name, seed in (('A', 1), ('B', 2)):
        project.add(name, several.psd_of(several.F, several.density(3, seed), several.THREE))
    return project, {}


KINDS = {'derive_specification': (random_spectra, {}), 'combine_sources': (random_spectra, {
    'keep': True, 'statistic': 'tolerance'}),
         'limit_shocks': (shock_histories, {'statistic': 'tolerance'}),
         'limit_sines': (sine_levels, {'statistic': 'tolerance'}),
         'derive_limit_rebuild': (matrices, {}),
         'derive_reference_matrix': (matrices, several.SAME)}


def made(project, op, **given):
    client = Client(project)
    before = set(project)
    answer = client.op(op, **given)
    assert answer.ok, answer.said
    return project[next(name for name in project if name not in before)], answer.said


@pytest.mark.parametrize('op', list(KINDS))
def test_a_copy_is_left_out_of_a_limit_and_said(op):
    build, own = KINDS[op]
    project, given = build()
    twin = copy.deepcopy(project['A'])
    limit, _said = made(project, op, source='A', more='B', **given, **own)
    project.add('Another Name', twin)
    for more in ('B\nAnother Name', 'Another Name\nB'):
        again, said = made(project, op, source='A', more=more, **given, **own)
        assert np.array_equal(np.asarray(again.ordinate), np.asarray(limit.ordinate)), op
        assert 'Copy of a record left out' in said and 'Another Name holds the same as A' in said
        assert '2 records' in said or '2 matrices' in said or 'records (2)' in said, said


def test_what_was_said_of_a_copy_goes_with_it():
    project, _given = random_spectra()
    project.add('Twin', copy.deepcopy(project['A']))
    limit, _said = made(project, 'combine_sources', source='A', more='B', keep=True,
                        statistic='mean_db', above_db=3.0, weights='A: 1; B: 2', records='1', more_records='1')
    again, _said = made(project, 'combine_sources', source='A', more='Twin\nB', keep=True,
                        statistic='mean_db', above_db=3.0, weights='A: 1; Twin: 5; B: 2', records='1', more_records='1\n1')
    assert np.array_equal(again.ordinate, limit.ordinate)
    project, _given = matrices()
    project.add('Twin', copy.deepcopy(project['A']))
    limit, _said = made(project, 'derive_reference_matrix', source='A', more='B',
                        **several.SAME, adders='1, 2')
    again, _said = made(project, 'derive_reference_matrix', source='A', more='Twin\nB',
                        **several.SAME, adders='1, 9, 2')
    assert np.array_equal(again.ordinate, limit.ordinate)


# ---- histories with shocks marked on them ---------------------------------------------------


@pytest.fixture
def one_flight():
    """One record, listed for a shock event with its derivation open."""
    project = shocks.service()
    project.add('Flight', shocks.flight())
    return Client(project)


def marked(client):
    return [name for name in client.project if 'with shocks' in name]


def twice_outside(client):
    for _ in range(2):
        client.do('propose_shocks', source='Flight', accept='clear')
    return marked(client)


def outside_then_inside(client):
    client.do('propose_shocks', source='Flight', accept='clear')
    client.do('propose_shocks', source='Flight', accept='clear', derivation='Record')
    return marked(client)


def duplicated(client):
    client.do('propose_shocks', source='Flight', accept='clear')
    assert client.ask('project.duplicate', names=marked(client)).ok
    return marked(client)


def beside_its_source(client):
    client.do('propose_shocks', source='Flight', accept='clear')
    return ['Flight', *marked(client)]


@pytest.mark.parametrize('way', [twice_outside, outside_then_inside, duplicated,
                                 beside_its_source])
def test_a_marked_record_counts_once(one_flight, way):
    client, given = one_flight, {'per_octave': '12', 'low': 50.0, 'high': 1000.0,
                                 'statistic': 'tolerance'}
    one, two = way(client)
    for name in (one, two):
        client.do('add_environment_source', environment='Life', event='Release', source=name,
                  source_class='field')
    alone = client.op('limit_shocks', source=marked(client)[0], **given)
    both = client.do('limit_shocks', source=one, more=two, derivation='Record', **given)
    limits = [client.project[each.added[0]] for each in (alone, both)]
    assert np.array_equal(*(np.asarray(each.ordinate) for each in limits))
    assert 'over 6 records' in both.said and 'Copy of a record left out' in both.said
    step = client.project['Record'].steps[-1]
    kinds = [each['kind'] for entry in step['quality'] for each in entry.get('findings', ())]
    assert 'copy_left_out' in kinds and step['params']['more'] == ''
    assert 'Every step gave what was recorded' in client.do(
        'replay_derivation', derivation='Record').said


# ---- one record in two objects that are not copies --------------------------------------------


def together(*measured):
    out = copy.deepcopy(measured[0])
    out.ordinate = np.concatenate([np.asarray(each.ordinate) for each in measured])
    for each in ('response_dof', 'reference_dof', 'ordinate_dim', 'ordinate_unit', 'comment'):
        held = getattr(out, each, None)
        if isinstance(held, list):
            setattr(out, each, [value for one in measured for value in getattr(one, each)])
    return out


def test_a_record_held_twice_in_one_object_is_refused_by_its_number():
    project, _given = random_spectra()
    twin = type(project['A'])(project['A'].abscissa, np.repeat(
        np.asarray(project['A'].ordinate), 2, axis=0), response_dof=list(
            project['A'].response_dof) * 2, ordinate_dim='acceleration**2/frequency')
    project.add('Merged', twin)
    client = Client(project)
    for op, given in (('derive_specification', {}), ('field_limit', {})):
        answer = client.op(op, source='Merged', **given)
        assert not answer.ok and 'records 1 and 2 of Merged are the same' in answer.said, op
    assert client.op('derive_specification', source='Merged', count_repeats=True).ok
    beside = client.op('derive_specification', source='A', more='Merged', more_records='1')
    assert not beside.ok and 'of Merged is record 1 of A' in beside.said, beside.said


def test_two_records_alike_but_not_the_same_are_two():
    project, _given = random_spectra()
    near = copy.deepcopy(project['A'])
    near.ordinate = np.asarray(near.ordinate) * (1 + 1e-13)
    project.add('Near', near)
    _limit, said = made(project, 'derive_specification', source='A', more='B\nNear')
    assert '3 records' in said and 'left out' not in said
