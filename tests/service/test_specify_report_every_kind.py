"""The specification sheet and the reports of every kind of specification, in the units a person
reads them in: no SI number among other units, the numbers a test is set up from on the page a
person signs, and what nobody chose or nothing states said as that."""

from __future__ import annotations

import functools
import html
import re

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import G, flight, issued, random, shock

from hertzforge import Project
from hertzforge.core.data import HARDWARE, ShockSpecification
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import KINDS as FINDING_KINDS
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.report import derivation as told
from hertzforge.report import derivation_kinds as kinds
from hertzforge.report import shown
from hertzforge.report.shown import in_units
from hertzforge.report.views import page_blocks
from hertzforge.units import SYSTEMS

from . import test_specify_sine as sine_steps
from .specify_states import done, state
from .test_specify_report_print import KINDS

INCHES, FEET = SYSTEMS['in-slinch-lbf-s (g)'], SYSTEMS['ft-slug-lbf-s']
#: a number in a unit of SI that the units above have another for
SI = re.compile(r'(?<![\w/])(?:m/s(?:\*\*2|\^2|²)?|\(m/s\S*|-?\d[\d.,e+-]* (?:m|mm|N|Pa|kg))'
                r'(?![\w/])')


def made_by(project, op, **given):
    return done(project, op, **given)[0]


def run(project, op, **given):
    done(project, op, **given)


@functools.cache
def a_sweep(margin=0.0):
    """A sine of constant displacement and then constant acceleration, issued."""
    p = sine_steps.service()
    profile = sine_steps.to_profile(p)[0]
    if margin:
        profile = made_by(p, 'margin_sine', source=profile, margin_db=margin,
                             why='Qualification', derivation='Record')
    spec = made_by(p, 'sweep_sine', source=profile, rate='2 oct/min', direction='up', sweeps=1,
                      derivation='Record')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    return p


@functools.cache
def a_table(states='6dof', **given):
    """A reference in table coordinates, issued."""
    p = state('table')[0]
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Ride', kind='random', duration_s=60.0)
    run(p, 'add_environment_source', event='Ride', source='Table', source_class='field')
    run(p, 'start_derivation', event='Ride', name='Record')
    spec = made_by(p, 'derive_table_reference', source='Table', geometry='Fixture',
                      reference_point='0.2, 0.15, 0', states=states, exponent=7.0,
                      service_seconds=60.0, test_seconds=60.0, derivation='Record', **given)
    for each in p['Record'].steps[-1]['quality']:
        for found in each.get('findings', ()):
            named = SpecifyFinding.from_dict(found).name
            if 'Limited motion' in named:
                p['Record'].accept(named, 'A. Person', 'Watched on a measured channel.')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    return p


def project_of(kind):
    if kind == 'sweep issued':
        return a_sweep()
    if kind == 'table issued':
        return a_table()
    return state(kind)[0]


EVERY = (*KINDS, 'sweep issued', 'table issued')


def facts(project, units=INCHES, name=None):
    name = name or next(each for each, obj in project.items()
                        if isinstance(obj, DerivationRecord) and obj.frozen)
    record = project[name]
    page = told.sheet(record, project.get(record.environment), project, told.AS_SHOWN)
    return {of: in_units(line, units) for of, line in page['facts']}, page


def lines_of(project, template, units):
    """Every line of words a page of a report has."""
    out = []
    for block in page_blocks(project[project.generate_report(template)], project, units):
        said = [re.sub(r'<code[^>]*>.*?</code>', '`', block.get('html', ''), flags=re.DOTALL),
                block.get('caption') or '']
        out += [html.unescape(line).strip() for each in said
                for line in re.sub(r'<[^>]+>', '\n', each).split('\n') if line.strip()]
    return out


@pytest.mark.parametrize('units', [INCHES, FEET], ids=['inches', 'feet'])
@pytest.mark.parametrize('kind', EVERY)
def test_no_sheet_or_report_has_an_si_unit_among_others(kind, units):
    for template in ('specify', 'specify_sheet'):
        wrong = [line for line in lines_of(project_of(kind), template, units) if SI.search(line)]
        assert not wrong, wrong


@pytest.mark.parametrize('written, inches, si', [
    ('4.842 m/s at the highest line, against 1.27 m/s',
     '190.6 in/s at the highest line, against 50 in/s', '4.842 m/s at the highest line, against 1.27 m/s'),
    ('rms of 48.91 m/s^2', 'rms of 4.987 g', 'rms of 48.91 m/s²'),
    ('0.04 g²/Hz to 100 Hz', '0.04 g²/Hz to 100 Hz', '3.847 (m/s²)²/Hz to 100 Hz'),
    ('set to 0.2 in (0.00508 m) of 4 kg', 'set to 0.2 in of 0.02284 slinch',
     'set to 0.00508 m of 4 kg'),
    ('from 0.01 to 0.02 m', 'from 0.3937 to 0.7874 in', 'from 0.01 to 0.02 m'),
    ('taken over 10 min, `5 m/s` kept', 'taken over 10 min, `5 m/s` kept',
     'taken over 10 min, `5 m/s` kept')])
def test_a_reading_in_a_recorded_sentence_is_in_the_units_of_the_page(written, inches, si):
    assert in_units(shown.readings(written), INCHES) == inches
    assert in_units(shown.readings(written), SYSTEMS['m-kg-N-s']) == si


@pytest.mark.parametrize('where', ['note', 'finding'])
def test_what_a_step_wrote_in_si_is_shown_in_the_units_of_the_page(where):
    said = {'note': 'It ends at 0.5 m/s, over the 0.1 m/s allowed.'} if where == 'note' else {
        'quality': [{'record': 'Flight', 'findings': [SpecifyFinding.of(
            'pseudo_velocity', record_name='Flight', channel_name='1Z+',
            effect='The velocity ends at 0.5 m/s.').as_dict()]}]}
    p = issued('shock', shock(), **said)
    whole = '\n'.join(lines_of(p, 'specify', INCHES))
    assert '19.69 in/s' in whole and '0.5 m/s' not in whole


# ---- the numbers a test is set up from ----------------------------------------------------------


def three_tones(controls=4):
    names = [f'{k}Z+' for k in range(1, controls + 1)]
    return SineSweepSpecification([
        SineTone.dwell(f'Order {n}', f, G * n * np.arange(1, controls + 1), 60.0,
                       phase=np.radians(30.0 * n * np.arange(controls)))
        for n, f in ((1, 25.0), (2, 50.0), (3, 75.0))],
        names, ordinate_dim='acceleration', ordinate_unit='g')


def test_a_tone_sheet_gives_each_tones_frequency_level_and_phase_at_each_control():
    p = issued('sine', three_tones())
    _said, page = facts(p, name='Record')
    kept = {each['title']: each for each in page['specified']['tables']}['Tones at Each Control']
    assert len(kept['rows']) == 4 and len(kept['columns']) == 4
    assert [re.match(r'Order \d, ([\d.]+) Hz', name).group(1) for name in kept['columns'][1:]] == [
        '25.00', '50.00', '75.00']
    assert in_units(str(kept['rows'][2][2]), INCHES) == '6.000, 120.0°'
    laid = told._laid_out(page)
    assert 'Tones at Each Control' in [heading for heading, _columns, _rows in laid['tables']]


@pytest.mark.parametrize('kind', EVERY)
def test_no_sheet_counts_the_letters_of_what_it_leaves_out(kind):
    said, _page = facts(project_of(kind))
    assert not [line for line in said.values() if 'characters' in line]


def test_a_reference_in_table_coordinates_says_its_point_and_its_motions():
    said, _page = facts(a_table())
    assert said['Reference point'] == 'X 7.874 in, Y 5.906 in, Z 0 in'
    assert said['Motions'].startswith('specified: X, Y, Z, RX, RY, RZ')
    assert ' g/m' in said['Motions'] and 'as chosen' in said['Motions']
    said, _page = facts(a_table('3dof', state_rz='limited'))
    assert said['Motions'].startswith('specified: X, Y, Z; limited by a ceiling, not specified: RZ')
    assert re.search(r'RZ \([\d.]+ rad/s² rms\)', said['Motions']), 'its ceiling, as the step has it'
    assert 'free, neither specified nor limited: RX, RY' in said['Motions']


# ---- what the sources are ------------------------------------------------------------------------


def test_a_source_of_another_event_has_the_class_it_is_listed_with_there():
    p, life = Project('Report'), Environment('Life')
    for event in ('Climb', 'Dash'):
        life.add_event(event, kind='random', duration_s=10.0)
        p.add(event + ' run', flight(HARDWARE))
        life.add_source(event, event + ' run', p[event + ' run'], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Climb'))
    p.add('Spec', random())
    p.append_step('Record', 'combine', 'someone.elses_operation', {}, {},
                  ['Climb run', 'Dash run'], ['Spec'])
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    said, _page = facts(p, name='Record')
    assert said['Sources'].startswith('2 field records')
    assert 'Inherited tables: none; Model predictions: none' in said['Data in it']


def test_what_changed_since_the_issue_is_one_line_with_no_name_of_the_code():
    p = state('issued')[0]
    for name in ('Flight 1', 'Flight 2'):
        p[name].ordinate = p[name].ordinate * 1.1
    text = '\n'.join(in_units(b.get('text', ''), INCHES) for b in told.derivation_blocks(p))
    lines = [line for line in text.split('\n') if 'Changed in the project since the issue' in line]
    assert len(lines) == 1 and 'Flight 1' in lines[0] and 'Flight 2' in lines[0]


# ---- a floor and its tones apart -----------------------------------------------------------------


def with_tones(margin):
    p = state('tones issued')[0]
    record = next(name for name, obj in p.items()
                  if isinstance(obj, DerivationRecord) and obj.frozen)
    new = made_by(p, 'start_derivation', environment='Life', event='Cruise', name='Next',
                  revises=record, by='A. Person')
    spec = made_by(p, 'margin_on_tones', floor='Mixed Specification', margin_db=margin,
                      derivation=new)
    accept_no_check(p)
    run(p, 'issue_derivation', derivation=new, specification=spec, by='A. Person', with_open=True)
    return p, new


def test_a_mixed_sheet_says_the_margin_and_the_statistic_of_its_floor_and_its_tones_apart():
    p, new = with_tones(3.0)
    said, _page = facts(p, name=new)
    floor, on_tones = said['Margin'].split('Tones: ')
    assert floor.startswith('Floor: 0 dB') and "this project's own default" in floor
    assert on_tones.startswith('3 dB: chosen by a person')
    floor, on_tones = said['Statistic'].split('Tones: ')
    assert floor.startswith('Floor: envelope (2 records): chosen by a person')
    assert on_tones.startswith('envelope (2 records)') and "this project's own default" in on_tones


# ---- bands, crossings and conventions ------------------------------------------------------------


def test_a_band_nobody_chose_is_said_to_be_the_projects_own():
    said, _page = facts(state('issued')[0])
    assert said['Tolerance'].endswith("this project's own default, which nobody chose")
    said, _page = facts(state('tones issued')[0])
    assert 'nobody chose' in said['Tolerance']
    # a person picked the document of this one
    said, _page = facts(state('shock issued')[0])
    assert 'nobody' not in said['Tolerance']


def widening(edge=3000.0):
    spec = ShockSpecification.from_breakpoints([100.0, 1000.0, 8000.0], [10.0, 100.0, 100.0], '1Z+',
                                               q=10.0, per_octave=12, ordinate_unit='g')
    level = np.abs(spec.ordinate)
    up = np.where(np.asarray(spec.abscissa) > edge, 10 ** (9 / 20), 10 ** (6 / 20))
    spec.limits.update({'abort_upper': level * up, 'abort_lower': level * 10 ** (-6 / 20)})
    return spec


@pytest.mark.parametrize('recorded', [True, False])
def test_a_band_that_widens_has_a_row_where_it_does_and_says_the_frequency(recorded):
    spec = widening()
    p = issued('shock', spec, **({'quality': [{
        'record': 'Flight', 'breakpoints': [
            {'frequency_hz': f, 'level': level * G}
            for f, level in ((100.0, 10.0), (1000.0, 100.0), (8000.0 * 2 ** (1 / 24), 100.0))],
        'tolerance_band': {'name': 'Its document', 'above_hz': 3000.0,
                                               'above_db': 9.0}}]} if recorded else {}))
    said, page = facts(p, name='Record')
    x = np.asarray(spec.abscissa)
    below, above = x[x <= 3000.0][-1], x[x > 3000.0][0]
    listed = [row[page['table']['columns'].index('Frequency (Hz)')] for row in page['table']['rows']]
    assert any(np.isclose(below, listed)) and any(np.isclose(above, listed))
    assert listed == sorted(listed)
    if recorded:
        assert '+6 dB to 3000 Hz, +9 dB above it' in said['Tolerance']
    else:
        assert re.search(r'\+6 dB to \d+ Hz, \+9 dB from \d+ Hz', said['Tolerance'])


def test_a_displacement_is_peak_to_peak_wherever_it_is_said():
    said, _page = facts(a_sweep())
    assert 'displacement 0.2000 in peak to peak' in said['Peak levels']
    assert 'acceleration 2.000 g peak' in said['Peak levels']
    assert re.search(r'displacement [\d.]+ in peak to peak', said['Largest peaks'])
    text = '\n'.join(lines_of(a_sweep(), 'specify', INCHES))
    assert '0.1000 in' not in text


@pytest.mark.parametrize('controls', [1, 2])
def test_a_shock_sheet_says_what_it_leaves_open_of_timing_and_polarity(controls):
    spec = shock() if controls == 1 else ShockSpecification(
        [10.0, 100.0], np.full((2, 2), 10 * G), response_dof=['1Z+', '2Z+'], q=10.0,
        ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    said, _page = facts(issued('shock', spec), name='Record')
    assert ('not stated' in said['Timing and polarity']) == (controls == 2)
    assert 'which way' in said['Timing and polarity']


def test_the_excess_of_a_sum_is_on_the_sheet_as_its_step_said_it():
    words = ("2.15 dB over the level that does the events' damage at 101X+, the most of 12 controls, over the band, "
             'after the 3 dB cap and less the 3 dB margin asked for: 5.15 dB before it')
    said, _page = facts(issued('random', random(), quality=[
        {'record': 'Flight', 'sum_excess': {'words': words}}]))
    assert said['Excess of the sum'] == words


def test_a_mixed_sheet_with_no_room_for_a_table_says_its_band_and_its_rate_in_a_line():
    """A test cannot be set up from "1 row, in the derivation report"."""
    page = '\n'.join(lines_of(state('tones issued')[0], 'specify_sheet', INCHES))
    assert '399.8 to 412.1 Hz' in page and '0.004210 g²/Hz' in page
    assert '0.03342 Hz/s for 60 s' in page
    assert '1 row' not in page


def test_who_chose_each_band_is_said():
    p = state('issued')[0]
    record = next(obj for obj in p.values() if isinstance(obj, DerivationRecord) and obj.frozen)
    name = record.specification['name']
    last = record._steps[-1]
    at = [dict(each) for each in last['produced'] if each['name'] == name]
    record._steps.append({**last, 'operation': 'project.set_tolerance', 'reads': at, 'produced': at,
                          'params': {'alarm_db': 3.0, 'abort_db': 6.0}, 'quality': [],
                          'chosen': {'alarm_db': {'by': 'person'}, 'abort_db': {'by': 'person'}}})
    assert kinds.chosen_by(p, record, name) == ', chosen by a person'
    record._steps[-1]['chosen'] = {'alarm_db': {'by': 'agent', 'name': 'helper'}}
    assert kinds.chosen_by(p, record, name) == (
        "; the alarm chosen by an agent (`helper`); the abort this project's own default, which nobody "
        'chose')
    assert facts(state('shock issued')[0])[0]['Tolerance'].endswith('MIL-STD-810H, chosen by a person')


def test_a_tone_held_still_is_one_row_of_the_points():
    sines = three_tones(1)
    assert [len(curve[1]) for curve in told._curves(sines, ())[0]] == [1, 1, 1]


def test_every_kind_of_finding_reaches_the_report_in_its_own_words():
    """A kind another step adds is in this list as soon as it has a title."""
    given = [SpecifyFinding.of(kind, record_name='Flight', channel_name=f'{k}Z+',
                               effect=f'Said {k} of it, at 0.5 m/s.').as_dict()
             for k, kind in enumerate(FINDING_KINDS)]
    p = issued('random', random())
    # put in after the issue, which some of them hold
    p['Record']._steps[0]['quality'] = [{'record': 'Flight', 'findings': given}]
    whole = '\n'.join(lines_of(p, 'specify', INCHES))
    left = [kind for k, (kind, (title, *_rest)) in enumerate(FINDING_KINDS.items())
            if title not in whole or f'Said {k} of it, at 19.69 in/s' not in whole]
    assert not left and '0.5 m/s' not in whole
