"""A unit is carried and never assumed: a value typed with its unit is what it says, a bare one is
in the unit its param names, and what each was understood as is in the answer and in the step.

The operations are asked as a client on the socket asks them, on a connection in its first unit
system (g, in, in/s)."""

from __future__ import annotations

import copy
import re

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.client import ServiceError, SyncClient
from hertzforge.core import assumptions
from hertzforge.report import sheet_lists
from hertzforge.report.shown import in_units
from hertzforge.service import display_units, typed_units
from hertzforge.service import ops_specify_shock as shock_ops
from hertzforge.service.descriptors import Resolved
from hertzforge.service.ops_environment import STAGE_OPERATIONS
from hertzforge.service.server import OPERATIONS
from hertzforge.units import SYSTEMS

from . import test_specify_mimo as mimo
from . import test_specify_random as rnd
from . import test_specify_shock as shock
from .test_specify_end_to_end import Served, Walk, tables
from .test_specify_issue import article_frf, floor

G = 9.80665
SI, INCHES = 'm-kg-N-s', 'in-slinch-lbf-s (g)'
OFFERED = {each.op for offers in STAGE_OPERATIONS.values() for each in offers}
SPECIFY = [op for op in OPERATIONS if op.workspace == 'specify' or op.id in OFFERED]


@pytest.fixture(scope='module')
def served():
    service = Served()
    yield service
    service.close()


@pytest.fixture
def walk(served, tmp_path):
    client = SyncClient(served.url)
    yield Walk(client, tmp_path)
    client.close()


def understood(views):
    """What an answer says each value was understood as, by its label."""
    (last,) = [view for view in views if view.get('title') == 'Values as understood']
    return {row['label']: row['value'] for row in last['rows']}


def station():
    """A random specification whose peak is between 100 m/s^2 and 100 g."""
    p = Project('Station')
    p.add('Spec', floor(20.0, 2000.0, 1.75))
    p.add('Article', article_frf())
    return p


# ---- the two misreadings ---------------------------------------------------------------------


def test_a_station_limit_typed_with_its_unit_is_that_limit(walk):
    walk.open(station())
    views = walk.look('check_feasibility', specification='Spec', acceleration='100 m/s^2')
    (row,) = [each for each in tables(views)['What Spec asks of the station']
              if each['Quantity'] == 'Peak acceleration']
    assert row['Verdict'] == 'Over', row
    assert understood(views)['Acceleration'] == '10.2 g (100 m/s²)'
    # bare, it is the display unit, and the answer says so
    views = walk.look('check_feasibility', specification='Spec', acceleration=100)
    (row,) = [each for each in tables(views)['What Spec asks of the station']
              if each['Quantity'] == 'Peak acceleration']
    assert row['Verdict'] == 'Within'
    assert understood(views)['Acceleration'] == '100 g (980.7 m/s²)'
    walk.client.call('units.system', {'name': 'm-kg-N-s'})
    views = walk.look('check_feasibility', specification='Spec', acceleration=100)
    assert understood(views)['Acceleration'] == '100 m/s²'


def test_a_reference_point_typed_with_its_unit_is_that_point(walk):
    p = mimo.table.__wrapped__()
    op = next(op for op in OPERATIONS if op.id == 'project.derive_table_reference')
    given = {**mimo.FIT, 'states': '6dof'}
    point = (0.1, -0.05, 0.02)
    direct = op.run(p, op.resolve(
        {**given, 'reference_point': ', '.join(map(str, point))},
        objects={name: mimo.projects.kind_of(obj) for name, obj in p.items()}))
    want = next(view for view in direct if view['view'] == 'spectrum')['series'][0]['y']

    walk.open(mimo.table.__wrapped__())
    read = {}
    for typed in ('0.1, -0.05, 0.02 m', '100 mm, -5 cm, 0.02 m', '0.1, -0.05, 0.02'):
        out = walk.client.call('op.run', {'op': op.id, 'params': {
            **given, 'reference_point': typed}, 'preview': True})['views']
        read[typed] = (out, understood(out)['Reference point'])
    first, second, bare = read.values()
    for views, words in (first, second):
        assert words == 'X 3.937 in (0.1 m), Y -1.969 in (-0.05 m), Z 0.7874 in (0.02 m)'
    drawn = [next(view for view in views if view['view'] == 'spectrum')['series'][0]['y']
             for views, _words in (first, second, bare)]
    np.testing.assert_allclose(drawn[0], drawn[1], rtol=1e-9)
    assert not np.allclose(drawn[0], drawn[2], rtol=1e-3), 'the point moves the reference'
    np.testing.assert_allclose(drawn[0], want, rtol=1e-5)
    # bare, the preview shows the reading: inches
    assert bare[1].startswith('X 0.1 in (0.00254 m), Y -0.05 in')


def test_what_was_accepted_is_read_in_the_units_on_show(walk):
    """An acceptance is kept by a name in SI, and read in the display's unit beside the finding."""
    def held(rows):
        shock.shift(rows)
    walk.open(shock.service(a=shock.record(1.0, change=held)))
    walk.look('screen_shocks', source='Drop A', per_octave='12', low=25.0, high=2000.0,
              derivation='Record')
    stages = tables(walk.look('derivation_stages', derivation='Record'))
    asked = next(row for row in stages['Waiting for a person'] if 'm/s' not in row['Shown']
                 and ' in/s' in row['Shown'])
    walk.look('accept_derivation_finding', derivation='Record', finding=asked['Id'], by='A. Person',
              text='Looked at')
    (read,) = tables(walk.look('derivation_stages', derivation='Record'))['What is accepted']
    assert ' in/s' in read['As it is read'] and 'm/s' not in read['As it is read']
    assert read['As it is read'].split(':')[0] == asked['Shown'].split(':')[0]


# ---- every param says its unit -----------------------------------------------------------------

#: a number or a text that is no physical quantity, by its name: a count, a ratio, an exponent, a
#: confidence, an index, a name, words
NO_UNIT = {
    'coverage', 'confidence', 'k', 'q', 'article_q', 'b', 'exponent', 'crest', 'weight', 'factor', 'scale',
    'rigid_share', 'response_share', 'drive_share', 'regularize', 'tolerance', 'condition_limit',
    'coherence_floor', 'coherence_confidence', 'damage_factor', 'damage_b', 'damage_q', 'kurtosis_threshold',
    'weights', 'averages', 'name', 'more', 'event', 'events', 'channels', 'channel', 'records',
    'more_records', 'dofs', 'dof', 'controls', 'test', 'note', 'notes', 'basis', 'title', 'by',
    'new_name', 'location', 'source', 'spectra', 'specification_records', 'frf_records', 'path',
    'profiles_records', 'pass_conditions', 'control_law', 'axis', 'axes', 'text', 'sources', 'segments',
    'shared', 'scale_reason', 'salvage', 'said', 'rows', 'restore', 'reject', 'reason', 'reads',
    'produced', 'params', 'operation', 'match_gauges', 'ledger_path', 'folder', 'findings',
    # an article or a vehicle, by its name; how a test is started, and what judges it, in words
    'unit', 'start_mode', 'recipes',
    'clear', 'combine_events', 'coherence', 'finding', 'column', 'chosen', 'revises', 'paths',
    'candidates', 'before', 'accept_motions', 'why',
    # whose acceptance it is, by name; a line of the sheet's list, by its number or its words
    'accepted_by', 'line',
    # an object or a line of them, and channels, by their names
    'specification', 'shapes', 'limited', 'watched',
    # a point of a component, by its name, and points by their DOFs
    'point', 'points',
    # a share of the largest direction of a line
    'truncation'}
#: what a label writes where its text holds its own units
WRITTEN = re.compile(r'\b(Hz|dB|s|seconds|degrees|octaves?|samples)\b|coherence')


def test_every_physical_quantity_names_its_unit():
    missing = []
    for op in SPECIFY:
        for param in op.params:
            if param.type not in ('number', 'string') or param.name in NO_UNIT:
                continue
            told = param.to_json()
            if not (told.get('reads') or told.get('unit') or WRITTEN.search(told['label'])):
                missing.append(f'{op.id} {param.name} ({param.label})')
            if param.length or param.quantity:
                start = display_units._system(display_units.START).label_text(
                    param.quantity or 'length')
                if f' {start} ' not in told['reads'] or 'units.system' not in told['reads']:
                    missing.append(f'{op.id} {param.name}: which display unit')
    assert not missing, missing


def test_every_number_with_a_unit_takes_it_written():
    """In a unit of its own, and not in one of another kind."""
    other = {'s': ('2 min', 120.0), 'Hz': ('2 kHz', 2000.0), 'm/s²': ('2 g', 2 * G),
             'm/s': ('2 ft/s', 0.6096), 'm': ('2 in', 0.0508), 'N': ('2 kN', 2000.0),
             'kg': ('2 lb', 0.90718474)}
    asked = 0
    for op in SPECIFY:
        for param in op.params:
            if param.type != 'number' or param.unit not in other:
                continue
            text, si = other[param.unit]
            typed = typed_units.Typed(op, {param.name: text}, {}, display_units.START)
            value = typed._exact.get(param.name, typed.given[param.name])
            assert value == pytest.approx(si), (op.id, param.name)
            with pytest.raises(rnd.ProtocolError, match='not a unit of it'):
                typed_units.Typed(op, {param.name: '2 V'}, {}, display_units.START)
            asked += 1
    assert asked > 60


def in_decibels():
    """(operation, param) of every value in decibels a form of the workspace takes."""
    return [(op, param) for op in SPECIFY for param in op.params
            if param.type in ('number', 'string') and (
                param.unit == 'dB' or 'dB' in (param.reads or '') or 'dB' in param.label)]


def test_every_value_in_decibels_takes_dB_written():
    """The shell sends a typed unit only where `reads` says that one may be typed."""
    #: what each text of several values looks like, bare and with its units
    texts = {'warning': ('3, 3', '3 dB, 3 dB'), 'abort': ('6, 6', '6 dB, 6dB'),
             'slopes': ('3, 6', '3 dB per octave, 6 dB/octave')}
    numbers = 0
    for op, param in in_decibels():
        assert 'dB' in param.to_json().get('reads', ''), (op.id, param.name)
        if param.type == 'number':
            for text in ('3 dB', '3dB', '3 db', '3'):
                typed = typed_units.Typed(op, {param.name: text}, {}, display_units.START)
                assert typed.given[param.name] == 3.0, (op.id, param.name, text)
            for text in ('3 Hz', '3 g'):
                with pytest.raises(rnd.ProtocolError, match=rf"in dB, not '{text}'"):
                    typed_units.Typed(op, {param.name: text}, {}, display_units.START)
            numbers += 1
            continue
        one_each = param.name == 'adders' and ':' not in param.reads
        if param.name not in texts and not one_each:
            continue                             # those of names are tested by themselves below
        bare, written = texts.get(param.name, ('3, 2', '3 dB, 2'))
        typed = typed_units.Typed(op, {}, {}, display_units.START)
        out = Resolved({param.name: written}, {param.name})
        typed._text(param.name, out)
        assert out[param.name] == bare, (op.id, param.name)
        with pytest.raises(rnd.ProtocolError, match="'3 Hz'"):
            typed._text(param.name, Resolved({param.name: '2, 3 Hz'}, {param.name}))
    assert numbers >= 25


def test_a_source_and_a_margin_take_dB_as_they_are_typed(walk):
    walk.open(rnd.project.__wrapped__())
    walk.look('add_environment_source', environment='Life', event='Cruise', source='Model',
              source_class='model', uncertainty_db='1 dB')
    with pytest.raises(ServiceError, match="in dB, not '1 Hz'"):
        walk.look('add_environment_source', environment='Life', event='Cruise', source='Model',
                  uncertainty_db='1 Hz')
    views = walk.look('combine_sources', source='Model', sigma_db='3 dB', derivation='Record')
    # "Keep" is the button that applies the form, and no field of it
    assert 'Keep' not in understood(walk.look('combine_sources', source='Model', sigma_db='3 dB',
                                              keep=False, derivation='Record'))
    assert '1 dB of uncertainty added to Model' in str(views)


def test_a_mass_is_said_back_in_pounds_where_the_system_has_slinches():
    from hertzforge.service.typed_units import in_words

    # 40 lb x 0.45359237 kg/lb = 18.14 kg
    assert in_words(40 * 0.45359237, 'mass', 'in-slinch-lbf-s (g)') == '40 lb (18.14 kg)'
    assert in_words(2.0, 'mass', 'm-kg-N-s') == '2 kg'


def test_a_mass_is_typed_and_shown_in_pounds_under_the_inch_system(walk):
    walk.open(station())
    walk.client.call('units.system', {'name': 'in-slinch-lbf-s (g)'})
    # by hand: 40 lb x 0.45359237 kg/lb = 18.1437 kg, typed bare or with its unit
    for typed in (40, '40 lb', '18.143695 kg'):
        views = walk.look('check_feasibility', specification='Spec', force='600 lbf', moving_mass=typed)
        assert understood(views)['Moving mass'] == '40 lb (18.14 kg)'
    held = walk.client.call('units.system', {})['quantities']['mass']
    assert (held['unit'], held['to_si']) == ('lb', pytest.approx(0.45359237))


def test_a_components_mass_and_its_simulators_are_in_pounds_under_the_inch_system(walk):
    walk.open(rnd.project.__wrapped__())
    walk.client.call('units.system', {'name': INCHES})

    def rows(views):
        return {row['label']: row for row in views[0]['rows']}

    # by hand: 40 lb x 0.45359237 kg/lb = 18.1437 kg, typed bare or with its unit
    for name, typed in (('Bare', 40), ('Pounds', '40 lb'), ('Kilograms', '18.143695 kg')):
        views = walk.look('declare_component', name=name, interface_points='0, 0, 0 m', mass=typed)
        assert understood(views)['Mass'] == '40 lb (18.14 kg)'
        assert (rows(views)['Mass']['value'], rows(views)['Mass']['unit']) == (pytest.approx(40.0), 'lb')
    views = walk.look('state_stood', component='Bare', environment='Life', event='Cruise',
                      source='Flight 1', stood='mass_simulator', stand_in_mass=30)
    assert understood(views)['Mass of the simulator'] == '30 lb (13.61 kg)'
    path = walk.folder / 'Masses.hforge'
    walk.client.call('project.save', {'path': str(path)})
    held = Project.open(path)
    assert [held[name].mass_kg for name in ('Bare', 'Pounds', 'Kilograms')] == [
        pytest.approx(18.143695)] * 3
    assert held['Bare'].stood[0]['mass_kg'] == pytest.approx(30 * 0.45359237)
    # the same number under the first system is kilograms
    walk.client.call('units.system', {'name': SI})
    views = walk.look('declare_component', name='Kilos', interface_points='0, 0, 0 m', mass=40)
    assert (rows(views)['Mass']['value'], rows(views)['Mass']['unit']) == (40.0, 'kg')


@pytest.mark.parametrize('system, said', [
    # by hand: 13.6078 / 0.45359237 = 30 and 18.1437 / 0.45359237 = 40
    (INCHES, '30 lb, against 40 lb'), ('ft-slug-lbf-s', '30 lb, against 40 lb'),
    (SI, '13.61 kg, against 18.14 kg')])
def test_a_mass_on_a_sheets_list_is_in_pounds_beside_inches_or_feet(system, said):
    line = {'sheet': 'Its mass was 13.6078 kg, against 18.1437 kg of the component.', 'kind': 'a',
            'known_difference': True, 'records': ['R'], 'accepted': None}
    (block,) = sheet_lists.blocks({'system': [], 'assumptions': assumptions.once([line])}, 'Sheet')
    assert f'Its mass was {said} of the component' in in_units(block['text'], SYSTEMS[system])


@pytest.mark.parametrize('name', display_units.systems())
def test_no_quantity_a_form_asks_for_is_in_slinches_or_slugs(name):
    asked = {param.dimension for op in OPERATIONS for param in op.params if param.dimension}
    held = display_units.quantities_of(name, asked)
    assert not [each for each in held.values() if re.search('slinch|slug', each['unit'])]


def test_the_bands_of_a_policy_take_their_units():
    from hertzforge.service.ops_specify_tailor import _policy_bands

    assert _policy_bands('20-60 Hz; 12 dB; 0.5 octaves; 1Z+; A. Person; a report', 6, 'Hz; ...',
                         lambda *parts: list(parts), 5, ('dB', 'octaves')) == [['20', '60', '12.0', '0.5', '1Z+', 'A. Person',
                                                 'a report']]
    with pytest.raises(rnd.ProtocolError, match='3 Hz'):
        _policy_bands('100-500; 3 Hz; 6', 3, 'Hz; ...', lambda *parts: list(parts), 3, ('dB', 'dB'))


# ---- what is refused, and what is said ----------------------------------------------------------


def test_a_unit_of_another_kind_or_unknown_is_refused(walk):
    walk.open(station())
    for value, why in (('100 in/s', 'not a unit of it'), ('100 blorps', 'not a unit known'),
                       ('fast', 'must be a number')):
        with pytest.raises(ServiceError, match=why):
            walk.look('check_feasibility', specification='Spec', acceleration=value)
    # a drive limit is in the kind of the FRF's own drive
    views = walk.look('check_feasibility', specification='Spec', frf='Article',
                      drive_limit='500 mV')
    assert understood(views)['Peak drive limit'] == '0.5 V'
    with pytest.raises(ServiceError, match='not a unit of it'):
        walk.look('check_feasibility', specification='Spec', frf='Article', drive_limit='5 lbf')


def test_a_step_records_what_its_values_were_understood_as(walk):
    walk.open(shock.service())
    walk.do('screen_shocks', source='Drop A', more='Drop B', per_octave='12', low=25.0,
            high='2 kHz', full_scale='5000 m/s^2', known_change='100 in/s')
    (step,) = [row for title, rows in walk.stages().items() if title.startswith('Record,')
               for row in rows]
    assert 'Range where the channel table states none: 509.9 g (5000 m/s²)' in step['Note']
    assert 'To: 2000 Hz' in step['Note']
    assert 'Velocity change the event had: 100 in/s' in step['Note']


def test_the_status_says_the_display_units(walk):
    walk.open(rnd.project.__wrapped__())
    asked = {'derivation': 'Record', 'suggestions': False}
    held = walk.client.call('project.derivation_status', asked)['units']
    assert held == {'system': display_units.START, 'bare_numbers_in': {
        'acceleration': 'g', 'velocity': 'in/s', 'length': 'in', 'force': 'lbf',
        'mass': 'lb'}}
    walk.client.call('units.system', {'name': 'm-kg-N-s'})
    held = walk.client.call('project.derivation_status', asked)['units']
    assert held['bare_numbers_in']['acceleration'] == 'm/s²'


@pytest.mark.parametrize(('typed', 'used'), [
    ('100', 2.54), ('100 in/s', 2.54), ('2.54 m/s', 2.54), ('1Z+ 100, 2Z+ -1 m/s', None)])
def test_a_velocity_change_is_read_in_the_display_unit(typed, used, walk, monkeypatch):
    walk.open(shock.service())
    read = []
    kept = shock_ops._changes
    monkeypatch.setattr(shock_ops, '_changes', lambda text: read.append(kept(text)) or read[-1])
    walk.do('screen_shocks', source='Drop A', more='Drop B', per_octave='12', low=25.0,
            known_change=typed)
    change = read[-1]
    if used is None:
        assert change == {'1Z+': pytest.approx(2.54), '2Z+': -1.0}
    else:
        assert change == pytest.approx(used)
    # what a step records is that value to whoever opens a form with it, in any units
    held = typed_units._changes(typed, INCHES)[0]
    assert kept(typed_units._changes(held, SI)[0]) == kept(typed_units._changes(held, INCHES)[0])
    (step,) = [row for title, rows in walk.stages().items() if title.startswith('Record,')
               for row in rows]
    assert 'Velocity change the event had: ' + ('1Z+ 100 in/s' if used is None else '100 in/s') \
        in step['Note']


def test_texts_of_several_values_carry_their_units():
    assert typed_units._changes('100 in/s', SI)[0] == '100 in/s'
    assert typed_units._changes('1Z+ 100 in/s, 2Z+ -1', SI)[0] == '1Z+ 100 in/s, 2Z+ -1 m/s'
    assert typed_units._changes('100', INCHES)[0] == '100 in/s'
    assert typed_units._rests('Drop: 0.2; Hit: 1 m/s^2', INCHES)[0] == \
        'Drop: 0.2 g; Hit: 1 m/s^2'
    typed = '20 Hz, 0.01 g^2/Hz\n2 kHz, 1'
    rows = [[float(number) for number, _unit in row]
            for row in typed_units.rows_of(typed, ['(m/s²)²/Hz'])]
    np.testing.assert_allclose(rows, [[20.0, 0.01 * G ** 2], [2000.0, 1.0]])
    text, said_ = typed_units._pieces('102Z+: 96.17038422249999 (m/s^2)^2/Hz',
                                      lambda gauge: '(g)²/Hz', 'Response limits')
    assert float(text.split(':')[1]) == pytest.approx(1.0) and 'g' in said_[0]
    with pytest.raises(rnd.ProtocolError, match='every coordinate'):
        typed_units._point('1 in, 2, 3', 'in', True)
    with pytest.raises(rnd.ProtocolError, match='not defined'):
        typed_units._point('1, 2, 3 m', 'in', False)


# ---- 'name: value' texts ------------------------------------------------------------------------
# Nothing typed is ignored: a value with its unit is honored, or the operation is refused.


def two_records():
    """Two matrices, the second four times the rms of the first, and an environment."""
    p = mimo.project.__wrapped__()
    loud = copy.deepcopy(p['Run 1'])
    loud.ordinate = loud.ordinate * 16.0
    p.add('Loud', loud)
    return p


@pytest.mark.parametrize('combine_by', ['annex', 'damage_weighted'])
def test_the_time_of_an_event_is_read_with_its_unit(walk, combine_by):
    walk.open(two_records())
    given = {'source': 'Run 1', 'more': 'Loud', 'exponent': 7.5, 'service_seconds': 6000.0,
             'test_seconds': 6000.0, 'margin_db': 0.0, 'combine_by': combine_by}
    drawn = {}
    for events in ('Cruise: 60; Dash: 5940', 'Cruise: 1 min; Dash: 99 min',
                   'Cruise: 60 s, Dash: 1.65 h', 'Cruise: 5940; Dash: 60'):
        views = walk.look('derive_reference_matrix', **given, events=events)
        drawn[events] = next(view for view in views if view['view'] == 'spectrum')['series'][0]['y']
        assert understood(views)['Events, one per matrix, with the time in service [s]'] == (
            'Cruise: 1.65 h; Dash: 60 s' if events.startswith('Cruise: 5940') else
            'Cruise: 60 s; Dash: 1.65 h')
    bare, minutes, mixed, other = drawn.values()
    np.testing.assert_allclose(minutes, bare)
    np.testing.assert_allclose(mixed, bare)
    assert not np.allclose(other, bare, rtol=0.01)
    views = walk.look('derive_reference_matrix', **{**given, 'combine_by': 'annex'},
                      events='Cruise; Dash')
    assert understood(views)['Events, one per matrix, with the time in service [s]'] == (
        'Cruise: no time typed; Dash: no time typed')


@pytest.mark.parametrize('time', ['3 kg', 'soon', '1 min 30 s', '', 'nan', '2:30'])
def test_a_time_of_an_event_that_is_none_is_refused_by_name(walk, time):
    walk.open(two_records())
    given = {'source': 'Run 1', 'more': 'Loud', 'exponent': 7.5, 'service_seconds': 6000.0,
             'test_seconds': 6000.0, 'margin_db': 0.0, 'events': f'Cruise: {time}; Dash: 99 min'}
    with pytest.raises(ServiceError, match=f"Cruise.*{re.escape(time.split(':')[0])}"):
        walk.look('derive_reference_matrix', **given)
    p = two_records()
    with pytest.raises(rnd.ProtocolError, match='Cruise'):
        mimo.run(p, 'project.derive_reference_matrix', **given)


def test_the_table_reference_reads_the_times_of_its_events_the_same():
    from hertzforge.service.ops_specify_mimo import _events_typed

    (op,) = [each for each in OPERATIONS if each.id == 'project.derive_table_reference']
    typed = typed_units.Typed(op, {}, {}, 'in-lbf-s (g)')
    out = {'events': 'Cruise: 1 min; Dash: 99 min'}
    typed._text('events', out)
    assert out['events'] == 'Cruise: 60.0; Dash: 5940.0'
    assert typed.read['events'][1] == 'Cruise: 60 s; Dash: 1.65 h'
    assert _events_typed('Cruise: 1 min; Dash', ['a', 'b']) == [('Cruise', 60.0), ('Dash', None)]


def test_an_uncertainty_is_read_in_decibels_and_a_weight_takes_no_unit():
    from hertzforge.service.ops_specify_random import _typed

    assert _typed('Run 1: 3 dB; Run 2: 2', 'Uncertainty', 'dB') == {'Run 1': 3.0, 'Run 2': 2.0}
    with pytest.raises(rnd.ProtocolError, match="Run 1.*'3 kg'"):
        _typed('Run 1: 3 kg', 'Uncertainty', 'dB')
    for text in ('2 dB', '50 %', '3 min'):
        with pytest.raises(rnd.ProtocolError, match=f"Run 1.*'{text}'"):
            _typed(f'Run 1: {text}', 'Weight')
    (op,) = [each for each in OPERATIONS if each.id == 'project.combine_sources']
    typed = typed_units.Typed(op, {}, {}, 'in-lbf-s (g)')
    typed._text('adders', {'adders': 'Run 1: 3 dB\nflight: 2'})
    assert typed.read['adders'][1] == 'Run 1: 3 dB; flight: 2 dB'


def test_the_levels_of_a_test_are_read_with_their_units():
    from hertzforge.service.ops_specify_tailor import _levels

    assert _levels('-12 dB: 1 min, -6: 60 s, 0: 600') == [(-12.0, 60.0), (-6.0, 60.0),
                                                          (0.0, 600.0)]
    for text in ('0: 3 kg', '0 Hz: 60', '0: soon'):
        with pytest.raises(rnd.ProtocolError, match='kg|Hz|soon'):
            _levels(text)
    (op,) = [each for each in OPERATIONS if each.id == 'project.add_series_test']
    typed = typed_units.Typed(op, {}, {}, 'in-lbf-s (g)')
    typed._text('levels', {'levels': '-12: 1 min, 0 dB: 600'})
    assert typed.read['levels'][1] == '-12 dB: 60 s; 0 dB: 10 min'


def test_a_floor_of_ones_own_is_read_with_its_units():
    """Each frequency in hertz and each level in the unit picked, unless another is written."""
    from hertzforge.service import ops_specify_random

    (op,) = [each for each in OPERATIONS if each.id == 'project.workmanship_floor']
    given = {'floor': 'free', 'reason': 'House rule', 'unit': 'g2'}

    def floor(text):
        return ops_specify_random._floor_asked({**given, 'levels': text})[1:3]

    bare = floor('20: 0.01\n2000: 0.02')
    g2 = 9.80665 ** 2
    np.testing.assert_allclose(bare, ([20.0, 2000.0], [0.01 * g2, 0.02 * g2]))
    np.testing.assert_allclose(floor(f'0.02 kHz: 0.01 g^2/Hz; 2 kHz: {0.02 * g2} (m/s^2)^2/Hz'),
                               bare)
    for text in ('20 kg: 0.01\n2000: 0.02', '20: 0.01 m\n2000: 0.02', '20: soon\n2000: 0.02',
                 'low: 0.01\n2000: 0.02'):
        with pytest.raises(rnd.ProtocolError, match='floor.*(kg|m|soon|low)'):
            floor(text)
    typed = typed_units.Typed(op, {}, {}, 'in-lbf-s (g)')
    typed._text('levels', {'levels': '0.02 kHz: 0.01\n2000: 0.02', 'unit': 'g2'})
    assert typed.read['levels'][1] == '20 Hz: 0.01 g²/Hz; 2000 Hz: 0.02 g²/Hz'


def test_the_frequency_of_a_tone_is_read_with_its_unit():
    from hertzforge.service.ops_specify_tones import class_entries

    assert [each[0] for each in class_entries('142.3 Hz: sine; 0.31 kHz: narrowband; 60: sine')
            ] == [142.3, 310.0, 60.0]
    with pytest.raises(rnd.ProtocolError, match='3 kg'):
        class_entries('3 kg: sine')
    (op,) = [each for each in OPERATIONS if each.id == 'project.find_tones']
    typed = typed_units.Typed(op, {}, {}, 'in-lbf-s (g)')
    typed._text('classes', {'classes': '0.31 kHz: narrowband'})
    assert typed.read['classes'][1] == '310 Hz: narrowband'


def test_a_name_given_two_values_is_refused_and_not_read_by_its_last():
    from hertzforge.service.ops_specify_mimo import _ceilings
    from hertzforge.service.ops_specify_shock import _changes
    from hertzforge.service.ops_specify_tailor import _limits

    for read, text in ((_changes, '1Z+ 1, 1Z+ 2'), (_limits, '1Z+: 1, 1Z+: 2')):
        with pytest.raises(rnd.ProtocolError, match='two|twice'):
            read(text)
    for text in ('RX: 1, RX: 2', 'RX RY: 1'):
        with pytest.raises(ValueError, match='RX'):
            _ceilings(text)
    # a unit that is none of the kind is refused where the text is read
    with pytest.raises(rnd.ProtocolError, match='kg'):
        typed_units._pieces('RX: 3 kg', lambda motion: '(rad/s²)²/Hz', 'Ceilings')
    with pytest.raises(rnd.ProtocolError, match='kg'):
        typed_units._pieces('1Z+: 3 kg', lambda gauge: '(g)²/Hz', 'Response limits')
    with pytest.raises(rnd.ProtocolError, match='kg'):
        typed_units._changes('1Z+ 3 kg', SI)
