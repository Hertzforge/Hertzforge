"""What the forms, the findings and the record say of a shock, a sine and a mixed derivation: no
code word, no advice already taken, and nothing first said on the sheet."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project, Psd
from hertzforge.core.derivation import _of_all, open_findings
from hertzforge.core.environment import form_of
from hertzforge.io.spectrum_tables import asd_from_text
from hertzforge.service import display_units, projects, typed_units
from hertzforge.service.descriptors import Resolved
from hertzforge.service.ops_environment import _opens_with, became
from hertzforge.service.ops_specify_flow import opens_on
from hertzforge.service.server import OPERATIONS

from . import test_specify_shock_words as shock
from . import test_specify_sine as sine


def run(p, verb, **given):
    op = next(each for each in OPERATIONS if each.id == f'project.{verb}')
    return op.run(p, op.resolve(given, objects={
        name: projects.kind_of(obj) for name, obj in p.items()}, verbs={
        name: projects.verbs_of(p, name) for name in p}))


def test_a_sine_profile_far_over_its_limit_is_a_finding_as_a_shock_is():
    p = sine.service()
    sine.to_profile(p, shape='a')
    (found,) = [each for each in sine.findings(p) if each['kind'] == 'profile_overshoot']
    assert found['measured'] > found['limit'] == 6.0


def test_an_event_of_tables_alone_opens_with_them_ticked():
    p = sine.service()
    opened = dict(_opens_with(p, 'Record', 'sine', became(p, 'Record')))
    assert opened['project.limit_sines'].split('\n') == ['Report', 'Model']


def test_what_a_step_read_with_no_origin_stated_is_said_before_the_issue():
    p = sine.service()
    profile, _ = sine.to_profile(p)
    sine.made_by(p, 'notch_sine', source=profile, how='response', function='Transfer',
                 channel='7Z+', response_limit=10.0 * sine.G, why='Bracket', derivation='Record')
    said = [each.finding for each in open_findings(p, p['Record'], p['Life'], p['Life'].events[0])
            if each.kind == 'origin_not_stated']
    assert 'Origin not stated: Transfer' in said


def spectra(kind='random'):
    """An event with a spectrum of two channels as its source."""
    p = Project('Two')
    f = np.arange(20.0, 2001.0, 5.0)
    p.add('Flight', Psd(f, [np.full(f.size, 1.0), np.full(f.size, 2.0)],
                        response_dof=['1Z+', '2Z+'], ordinate_dim=['acceleration**2/frequency'] * 2))
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Cruise', kind=kind, duration_s=60.0)
    run(p, 'add_environment_source', event='Cruise', source='Flight', source_class='field',
        origin='measured')
    run(p, 'start_derivation', event='Cruise', name='Record')
    return p


def test_the_limit_of_one_channel_of_several_is_named_for_it():
    p = spectra()
    for k in ('1', '2'):
        run(p, 'combine_sources', source='Flight', statistic='envelope', records=k, keep=True,
            derivation='Record')
    made = [each['name'] for step in p['Record'].steps for each in step['produced']]
    assert made == ['Flight 1Z+ Limit', 'Flight 2Z+ Limit']


def test_after_a_field_limit_the_shape_is_next_and_not_the_tones():
    p = spectra('random_and_tones')
    run(p, 'field_limit', source='Flight', records='1', keep=True, max_breakpoints=6, statistic='envelope',
        derivation='Record')
    assert opens_on(p, 'Record', 'random_and_tones', 'shape') == 'project.shape_profile'


def test_what_a_person_types_as_zero_or_no_is_said_back():
    op = next(each for each in OPERATIONS if each.id == 'project.limit_shocks')
    given = {'low': 0.0, 'pyroshock': False}
    read = typed_units.Typed(op, given, {}, display_units.START)
    read.into_si(Resolved(given, set(given)), None)
    assert read.read['low'][1] == '0, the lowest the events hold'
    assert read.read['pyroshock'][1] == 'No'


def test_a_value_put_in_place_of_a_kept_one_is_said_as_its_form_shows_it():
    p = shock.service()
    run(p, 'screen_shocks', **shock.GIVEN, pyroshock=True)
    said = str(shock.said(run(p, 'reduce_shocks', **shock.GIVEN, pyroshock=False),
                          'Kept from Before'))
    assert 'is No now, in place of Yes' in said


def test_a_time_history_issued_for_a_shock_is_called_one():
    made = type('TransientSpecification', (), {})()
    assert form_of('shock', made) == 'a time history'
    assert form_of('shock') == 'a shock response spectrum'


def test_a_table_out_of_order_says_what_to_do():
    with pytest.raises(ValueError, match='500 Hz, after one at 700 Hz.*Put the rows in order'):
        asd_from_text('Frequency (Hz)\tASD (g^2/Hz)\n20\t0.01\n700\t0.02\n500\t0.02\n',
                      dof='1Z+')


def test_a_line_names_a_few_of_many_objects():
    names = [f'Run {k}' for k in range(36)]
    assert _of_all(names, 'was changed') == \
        'Run 0, Run 1, Run 2, Run 3, Run 4, Run 5 and 30 more were changed'
    assert _of_all(names[:3], 'was changed') == 'Run 0, Run 1 and Run 2 were changed'
