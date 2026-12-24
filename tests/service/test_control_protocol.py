"""The hardware and Random control messages against the schema: every
golden validates as a message and as its own payload, and the schema
refuses what the contract says is wrong (PROTOCOL.md, "Hardware and
Random Control")."""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest

from hertzforge.service import frames

from .conftest import GOLDEN

#: golden -> (path to its payload, the schema definition the payload follows)
PAYLOADS = {
    'request_random_configure': ('params', 'randomConfigureParams'),
    'request_random_subscribe': ('params', 'randomSubscribeParams'),
    'response_random_subscribe': ('result', 'randomSubscribeResult'),
    'response_random_configure': ('result', 'randomConfigureResult'),
    'response_station_list': ('result', 'stationList'),
    'response_station_list_simulate': ('result', 'stationList'),
    'response_channels_get': ('result', 'channelTable'),
    'event_random_state': ('data', 'randomState'),
    'event_session_changed': ('data', 'sessionChanged'),
    'event_random_log': ('data', 'randomLogEvent'),
    'request_random_model_store': ('params', 'mimoModelStoreParams'),
    'request_random_model_load': ('params', 'randomModelLoadParams'),
    'request_random_model_acknowledge': ('params', 'randomModelAcknowledgeParams'),
    'event_random_model': ('data', 'mimoModelEvent'),
    'response_error_controller_held': ('error', None),
    'response_error_table_invalid': ('error.detail', 'report'),
    'request_channels_set_restored': ('params', 'channelsSetParams'),
    'response_channels_get_restored': ('result', 'channelTable'),
    'response_error_table_not_applied': ('error.detail.restored', 'restoredTable'),
    'request_channels_apply': ('params', 'channelsApplyParams'),
    'response_channels_apply': ('result', 'channelsApplyResult'),
}


def _text(name):
    return json.loads((GOLDEN / f'{name}.json').read_text(encoding='utf-8'))


def _at(message, path):
    for key in path.split('.'):
        message = message[key]
    return message


def _live_data():
    wire, _ = frames.to_wire(frames.decode((GOLDEN / 'event_random_live.bin').read_bytes()))
    return wire


def _refused(validate, instance, name):
    with pytest.raises(jsonschema.ValidationError):
        validate(instance, name)


@pytest.mark.parametrize('name', sorted(PAYLOADS))
def test_control_golden_validates(name, validate):
    message = _text(name)
    validate(message)
    path, definition = PAYLOADS[name]
    if definition:
        validate(_at(message, path), definition)


def test_random_live_validates(validate):
    wire = _live_data()
    validate(wire)
    validate(wire['data'], 'randomLive')
    validate(wire['data']['views'], 'views')


def _data():
    wire, _ = frames.to_wire(frames.decode((GOLDEN / 'event_random_data.bin').read_bytes()))
    return wire


def test_random_data_validates(validate):
    wire = _data()
    validate(wire)
    validate(wire['data'], 'randomData')
    for plot in wire['data']['plots']:
        validate(plot, 'dataPlot')


def test_live_and_data_frames_share_every_field_but_views_and_plots(validate):
    live = _live_data()['data']
    data = _data()['data']
    assert [k for k in live if k != 'views'] == [k for k in data if k != 'plots']
    _refused(validate, {**data, 'views': live['views']}, 'randomData')
    level = {k: live[k] for k in ('level_db', 'commanded_db', 'level_s', 'control_error_db')}
    assert level == {'level_db': 0, 'commanded_db': 0, 'level_s': 300, 'control_error_db': -0.06}


def test_a_subscription_is_the_default_or_a_list_of_plots(validate):
    validate({'default': True}, 'randomSubscribeParams')
    validate({'plots': []}, 'randomSubscribeParams')
    _refused(validate, {}, 'randomSubscribeParams')
    _refused(validate, {'default': True, 'plots': []}, 'randomSubscribeParams')
    _refused(validate, {'plots': [], 'rate_hz': 11}, 'randomSubscribeParams')
    _refused(validate, {'plots': [{'id': 'a', 'quantity': 'control', 'channels': [1]}]},
             'randomSubscribeParams')
    _refused(validate, {'plots': [{'id': 'a', 'quantity': 'response', 'points': 100}]},
             'randomSubscribeParams')
    _refused(validate, {'plots': [{'id': 'a', 'quantity': 'time', 'points': 10}]},
             'randomSubscribeParams')
    _refused(validate, {'plots': [{'id': 'a', 'quantity': 'nonsense'}]}, 'randomSubscribeParams')
    validate({'default': True, 'rate_hz': 5, 'plots': None,
              'quantities': ['control']}, 'randomSubscribeResult')
    _refused(validate, {'default': True, 'rate_hz': 5, 'plots': [],
                        'quantities': ['control']}, 'randomSubscribeResult')


def test_every_refusal_carries_a_listed_reason(validate):
    error = _text('response_error_controller_held')
    bad = copy.deepcopy(error)
    bad['error']['reason'] = 'controller_busy'
    _refused(validate, bad, None)
    assert error['error']['detail']['holder'] in error['error']['message']


def test_a_simulate_services_station_list_is_the_simulator_alone(validate):
    result = _text('response_station_list_simulate')['result']
    assert [station['kind'] for station in result['stations']] == ['sim']
    assert result['selected']['simulator']['speed'] == 1.0
    # the simulator is always listed, and nothing but NI after it
    both = _text('response_station_list')['result']['stations']
    _refused(validate, {**result, 'stations': []}, 'stationList')
    _refused(validate, {**result, 'stations': both[1:]}, 'stationList')
    _refused(validate, {**result, 'stations': [*both, both[0]]}, 'stationList')
    # a speed is simulated seconds per second, from 0 (no waiting) to 1000
    selected = result['selected']
    for speed in (0, 0.25, 1000):
        validate({**selected, 'simulator': {**selected['simulator'], 'speed': speed}},
                 'stationSelected')
        validate({'kind': 'sim', 'simulator': {'speed': speed}}, 'stationSelectParams')
    for speed in (-0.5, 1000.5, 'fast'):
        _refused(validate, {**selected, 'simulator': {**selected['simulator'], 'speed': speed}},
                 'stationSelected')
        _refused(validate, {'kind': 'sim', 'simulator': {'speed': speed}}, 'stationSelectParams')
    validate({'kind': 'sim', 'simulator': {'speed': None}}, 'stationSelectParams')


def test_hardware_source_needs_physical_devices(validate):
    # a driver-simulated station, or the simulator, is never HARDWARE
    selected = _text('response_station_list')['result']['selected']
    for cls in ('ni_simulated', 'sim'):
        _refused(validate, {**selected, 'class': cls}, 'stationSelected')
    validate({**selected, 'class': 'ni_simulated', 'source': 'SIM'}, 'stationSelected')

    live = _live_data()['data']
    _refused(validate, {**live, 'class': 'ni_simulated'}, 'randomLive')

    state = _text('event_random_state')['data']
    station = {**state['station'], 'class': 'ni_simulated'}
    _refused(validate, {**state, 'station': station}, 'randomState')
    validate({**state, 'station': station, 'source': 'SIM'}, 'randomState')


def test_a_breakpoint_is_an_anchor_or_a_slope(validate):
    validate({'freq_hz': 20, 'psd_g2_hz': 0.01}, 'breakpoint')
    validate({'freq_hz': 80, 'slope_db_oct': 3}, 'breakpoint')
    _refused(validate, {'freq_hz': 80, 'psd_g2_hz': 0.04, 'slope_db_oct': 3}, 'breakpoint')
    _refused(validate, {'freq_hz': 80}, 'breakpoint')
    _refused(validate, {'freq_hz': 80, 'psd_g2_hz': 0.04, 'alarm_db': [3]}, 'breakpoint')


def test_channel_rows_carry_every_field(validate):
    row = _text('response_channels_get')['result']['channels'][0]
    assert row['interface'] == 'single_ended'
    validate({**row, 'interface': 'iepe', 'iepe_bias_v': 12}, 'channelRow')
    for field in row:
        _refused(validate, {k: v for k, v in row.items() if k != field}, 'channelRow')
    _refused(validate, {**row, 'interface': 'icp'}, 'channelRow')


#: a channel row's optional members, each with a value it holds and one it refuses
OPTIONAL_ROW_MEMBERS = {
    'node': (101, -1), 'direction': ('Z+', 3), 'channel_type': ('acceleration', None),
    'analysis_role': ('response', 'drive'), 'daq_range_v': (5.0, 0),
    'sensor_range_v': (None, -1), 'serial_number': ('0042', 42), 'make': ('Maker', None),
    'model': ('M-1', None), 'triax_dof': ('Z', None), 'expiration': ('2027-03-01', None),
    'analysis_tier': ('decimated:8', 'decimated:0'), 'limit': (True, 'yes'),
    'extra': ({'bay': '3'}, {'bay': 3}),
}


def test_channel_rows_may_carry_the_analysis_columns(validate):
    row = _text('response_channels_get')['result']['channels'][0]
    full = {**row, **{k: good for k, (good, _bad) in OPTIONAL_ROW_MEMBERS.items()}}
    validate(full, 'channelRow')
    for member, (_good, bad) in OPTIONAL_ROW_MEMBERS.items():
        validate({k: v for k, v in full.items() if k != member}, 'channelRow')
        _refused(validate, {**full, member: bad}, 'channelRow')
    _refused(validate, {**full, 'save': True}, 'channelRow')


def test_finished_runs_say_how_they_ended(validate):
    state = _text('event_random_state')['data']
    _refused(validate, {**state, 'end': None}, 'randomState')
    running = {**state, 'state': 'running', 'phase': 'full_level', 'end': None}
    validate(running, 'randomState')
    _refused(validate, {**running, 'end': state['end']}, 'randomState')
    # only a protection abort or a law-fault stop carries a trip, and a trip carries
    # its kind's facts
    end = state['end']
    _refused(validate, {**end, 'outcome': 'operator_abort'}, 'runEnd')
    validate({**end, 'outcome': 'operator_abort', 'trip': None}, 'runEnd')
    trip = {k: v for k, v in end['trip'].items() if k != 'worst_db'}
    _refused(validate, {**end, 'trip': trip}, 'runEnd')
    law = {'kind': 'law_fault', 'reason': 'non_finite', 'consecutive': 3,
           'at_level_db': -6, 'at_loop': 14}
    law_end = {**end, 'outcome': 'law_fault', 'trip': law}
    validate(law_end, 'runEnd')
    _refused(validate, {**law_end, 'trip': None}, 'runEnd')
    _refused(validate, {**law_end, 'trip': {k: v for k, v in law.items() if k != 'reason'}},
             'runEnd')
    _refused(validate, {**law_end, 'trip': {**law, 'reason': 'tired'}}, 'runEnd')


def test_an_unconfigured_run_has_no_run_id(validate):
    state = _text('response_random_configure')['result']['state']
    blank = {**state, 'run_id': None, 'state': 'unconfigured', 'title': None, 'source': None,
             'station': None, 'grid': None, 'mode': None, 'levels_db': None,
             'full_level_s': None}
    validate(blank, 'randomState')
    _refused(validate, {**blank, 'run_id': 'r-0008'}, 'randomState')
    _refused(validate, {**state, 'source': None}, 'randomState')


def test_level_names_a_step_or_a_level_not_both(validate):
    validate({'delta_db': 1}, 'randomLevelParams')
    validate({'to_db': -6}, 'randomLevelParams')
    _refused(validate, {'delta_db': 1, 'to_db': -6}, 'randomLevelParams')
    _refused(validate, {}, 'randomLevelParams')


def test_selecting_ni_names_its_devices(validate):
    validate({'kind': 'sim'}, 'stationSelectParams')
    validate({'kind': 'ni', 'devices': ['cDAQ1Mod1']}, 'stationSelectParams')
    _refused(validate, {'kind': 'ni'}, 'stationSelectParams')
    _refused(validate, {'kind': 'ni', 'devices': []}, 'stationSelectParams')


def test_an_unavailable_ni_station_says_why(validate):
    ni = _text('response_station_list')['result']['stations'][1]
    _refused(validate, {**ni, 'available': False}, 'niStation')
    validate({**ni, 'available': False, 'devices': [],
              'unavailable': {'reason': 'ni_driver_unavailable',
                              'message': 'The NI-DAQmx runtime is not installed.'}},
             'niStation')


def test_selecting_a_dt9837_names_one_device(validate):
    validate({'kind': 'dt9837', 'devices': ['DT9837A-1']}, 'stationSelectParams')
    validate({'kind': 'dt9837', 'devices': ['DT9837A-1'], 'acknowledge_experimental': True},
             'stationSelectParams')
    _refused(validate, {'kind': 'dt9837'}, 'stationSelectParams')
    _refused(validate, {'kind': 'dt9837', 'devices': ['DT9837A-1', 'DT9837A-2']},
             'stationSelectParams')
    _refused(validate, {'kind': 'dt9837', 'devices': ['DT9837A-1'], 'simulator': {}},
             'stationSelectParams')


def test_an_unavailable_dt9837_station_says_why(validate):
    dt = _text('response_station_list')['result']['stations'][2]
    assert dt['kind'] == 'dt9837' and dt['experimental'] is True
    _refused(validate, {**dt, 'available': False}, 'dt9837Station')
    validate({**dt, 'available': False, 'devices': [],
              'unavailable': {'reason': 'dt9837_driver_unavailable',
                              'message': 'The DT9837A driver is not installed.'}},
             'dt9837Station')
    _refused(validate, {**dt, 'available': False, 'devices': [],
                        'unavailable': {'reason': 'ni_driver_unavailable', 'message': 'x'}},
             'dt9837Station')


def test_a_physical_dt9837_is_experimental_and_the_emulator_is_not(validate):
    card = _text('response_station_list')['result']['stations'][2]['devices'][0]
    _refused(validate, {**card, 'experimental': False}, 'dt9837Device')
    validate({**card, 'simulated': True, 'experimental': False}, 'dt9837Device')
    _refused(validate, {**card, 'simulated': True}, 'dt9837Device')


def test_a_lanxi_station_lists_what_answered_and_what_did_not(validate):
    lx = _text('response_station_list')['result']['stations'][3]
    assert lx['kind'] == 'lanxi' and lx['devices'] and lx['unanswered']
    module = lx['devices'][0]
    _refused(validate, {**lx, 'available': False}, 'lanxiStation')
    validate({**lx, 'available': False, 'addresses': [], 'devices': [], 'unanswered': [],
              'unavailable': {'reason': 'no_lanxi_addresses', 'message': 'None was added.'}},
             'lanxiStation')
    # a physical module is experimental, the emulator is not, and neither has an output
    _refused(validate, {**module, 'experimental': False}, 'lanxiDevice')
    validate({**module, 'simulated': True, 'experimental': False}, 'lanxiDevice')
    _refused(validate, {**module, 'outputs': module['inputs'][:1]}, 'lanxiDevice')


def test_a_lanxi_module_is_named_by_its_address(validate):
    validate({'kind': 'lanxi', 'addresses': []}, 'stationAddressesParams')
    validate({'kind': 'lanxi', 'addresses': ['192.168.1.20']}, 'stationAddressesParams')
    _refused(validate, {'kind': 'ni', 'addresses': []}, 'stationAddressesParams')
    _refused(validate, {'kind': 'lanxi', 'addresses': ['192.168.1.20'] * 17},
             'stationAddressesParams')
    validate({'kind': 'lanxi', 'devices': ['192.168.1.20'], 'acknowledge_experimental': True},
             'stationSelectParams')
    _refused(validate, {'kind': 'lanxi'}, 'stationSelectParams')
    lx = _text('response_station_list')['result']['stations'][3]
    _refused(validate, {**lx, 'addresses': ['module.local']}, 'lanxiStation')
    selected = {'kind': 'lanxi', 'devices': ['192.168.1.20'], 'class': 'lanxi_real',
                'source': 'HARDWARE', 'inputs': 4, 'outputs': 0, 'timing_family': None,
                'experimental': True, 'acknowledged_experimental': True}
    validate(selected, 'stationSelected')
    _refused(validate, {**selected, 'source': 'SIM'}, 'stationSelected')
    _refused(validate, {**selected, 'class': 'lanxi_emulated'}, 'stationSelected')


def test_several_lanxi_modules_say_how_they_keep_time(validate):
    two = ['192.168.1.20', '192.168.1.21']
    ask = {'kind': 'lanxi', 'devices': two}
    validate(ask, 'stationSelectParams')
    validate({**ask, 'ptp': {'domain': 7, 'switch': 'nonptp'}}, 'stationSelectParams')
    for ptp in ({'domain': 128}, {'domain': 1.5}, {'switch': 'other'}, {'master': two[1]}):
        _refused(validate, {**ask, 'ptp': ptp}, 'stationSelectParams')
    _refused(validate, {**ask, 'devices': two[:1], 'ptp': {'domain': 7}}, 'stationSelectParams')
    _refused(validate, {**ask, 'devices': two * 9}, 'stationSelectParams')
    _refused(validate, {'kind': 'dt9837', 'devices': ['DT9837A-1', 'DT9837A-2']},
             'stationSelectParams')
    selected = {'kind': 'lanxi', 'devices': two, 'class': 'lanxi_real', 'source': 'HARDWARE',
                'inputs': 8, 'outputs': 0, 'timing_family': None, 'experimental': True,
                'acknowledged_experimental': True,
                'ptp': {'master': two[0], 'domain': 45, 'switch': 'ptp'}}
    validate(selected, 'stationSelected')
    _refused(validate, {k: v for k, v in selected.items() if k != 'ptp'}, 'stationSelected')
    _refused(validate, {**selected, 'devices': two[:1]}, 'stationSelected')


def test_a_dt9837_selection_states_its_class_and_acknowledgment(validate):
    selected = {'kind': 'dt9837', 'devices': ['DT9837A-1'], 'class': 'dt9837_real',
                'source': 'HARDWARE', 'inputs': 4, 'outputs': 0, 'timing_family': None,
                'experimental': True, 'acknowledged_experimental': True}
    validate(selected, 'stationSelected')
    # a physical card is HARDWARE; the emulator never is
    _refused(validate, {**selected, 'source': 'SIM'}, 'stationSelected')
    validate({**selected, 'class': 'dt9837_emulated', 'source': 'SIM', 'experimental': False,
              'acknowledged_experimental': False}, 'stationSelected')
    _refused(validate, {**selected, 'class': 'dt9837_emulated'}, 'stationSelected')
    _refused(validate, {k: v for k, v in selected.items() if k != 'acknowledged_experimental'},
             'stationSelected')
    ni = _text('response_station_list')['result']['selected']
    _refused(validate, {**ni, 'experimental': False}, 'stationSelected')


def test_live_views_come_in_their_stated_order(validate):
    live = _live_data()['data']
    control, drive, reading = live['views']
    _refused(validate, {**live, 'views': [reading, control, drive]}, 'randomLive')
    _refused(validate, {**live, 'views': [control, drive]}, 'randomLive')


def test_a_table_source_is_a_project_or_a_file_with_a_name(validate):
    params = _text('request_channels_set_restored')['params']
    validate(params, 'channelsSetParams')
    for source in ({'kind': 'kept', 'name': 'x'}, {'kind': 'project'},
                   {'kind': 'file', 'name': ''}, 'bench.csv'):
        _refused(validate, {**params, 'source': source}, 'channelsSetParams')
    validate({**params, 'source': None}, 'channelsSetParams')


def test_a_restored_table_names_where_it_came_from_and_when(validate):
    restored = _text('response_channels_get_restored')['result']['restored']
    assert restored['at'].endswith(' UTC')
    for key in ('source', 'name', 'at_unix', 'at'):
        _refused(validate, {k: v for k, v in restored.items() if k != key}, 'restoredTable')
    _refused(validate, {**restored, 'source': 'guess'}, 'restoredTable')
    error = _text('response_error_table_not_applied')['error']
    assert error['reason'] == 'table_not_applied'
    assert restored['name'] in error['message'] and restored['at'] in error['message']
