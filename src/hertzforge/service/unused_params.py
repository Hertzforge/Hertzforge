"""What was typed and is not used is said, never dropped.

A form shows every setting an operation has, and what one of them chooses decides which others are
read: a k is read for "Mean plus k sigma" and for no other limit. One typed all the same would go
without a word, and whoever typed it would take the result to rest on it. `TAKES` says when each
such param is read; `says_unused` adds a sentence, to the step's note and to the notes of the
answer, for each that was sent with a value of its own and is not."""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from hertzforge.core.derivation import being_replayed
from hertzforge.core.mission import FREE

from . import views as v
from .by_rules import _BY_RULES, by_rules
from .descriptors import Operation


class Taken(NamedTuple):
    """When a param is read, and that in words."""

    when: Callable[[Mapping[str, Any]], bool]
    said: str


def _one_of(key: str, *values: Any) -> Callable[[Mapping[str, Any]], bool]:
    return lambda params: params[key] in values


_CONFIDENCE = Taken(_one_of('statistic', 'tolerance', 'distribution_free'),
                    'only a tolerance limit and a distribution-free one take it')
_SPREAD = Taken(_one_of('statistic', 'tolerance', 'mean_k'),
                'only a tolerance limit and the mean plus k sigma take it')
_K = Taken(_one_of('statistic', 'mean_k'), 'only the mean plus k sigma takes it')
_LIMIT = {'coverage': _CONFIDENCE, 'confidence': _CONFIDENCE, 'k': _K, 'sigma_db': _SPREAD}
_OVER_RECORDS = dict.fromkeys(
    ('coverage', 'confidence', 'sigma_db'),
    Taken(_one_of('statistic', 'tolerance'), 'only a tolerance limit over the records takes it'))
_BY_EXPONENT = Taken(_one_of('method', 'annex'), 'a limit of the levels takes no exponent, time or '
                     'margin')
_OF_THE_LEVELS = {key: Taken(
    lambda params, when=held.when: params['method'] != 'annex' and when(params),
    f'the levels are not a limit that takes it: {held.said}') for key, held in _LIMIT.items()}
_ONE_EVENT = Taken(lambda params: bool(params['more'].strip())
                   or params.get('combine_by') == 'damage_weighted',
                   'one matrix has nothing to be weighed against')
#: what each way of combining records is held by, which the other does not read
_HELD_BY = {
    'lift_cap': Taken(lambda params: params['combine_by'] != 'damage_weighted',
                      'the 3 dB cap is the annex\'s, on its average, and a damage-weighted sum has none '
                      'to go past'),
    'hold_db': Taken(_one_of('combine_by', 'damage_weighted'),
                     'only a damage-weighted sum is held at a figure entered')}
_MODES = {'nearest': Taken(_one_of('rule', 'nearest'), 'only the nearest modes take a count'),
          'factor': Taken(_one_of('rule', 'factor'), 'only modes within a factor take one')}
_DRIVES = ('independent_drives', 'minimum_drive')
_SHOCK = Taken(_one_of('spectrum', 'shock'), 'only a shock response spectrum takes it')

def _modes_read(params: Mapping[str, Any]) -> bool:
    """Whether a map to a component tries the modal route: a band is typed so, or the package is
    to suggest the bands."""
    typed = params['bands'].lower()
    return not typed.strip() or 'modal' in typed or 'suggested' in typed


def _by_lines(params: Mapping[str, Any], *routes: str) -> bool:
    """Whether a map to a component tries one of these routes that hold a matrix to a line, or the
    package is to say what they give."""
    typed = params['bands'].lower()
    return not typed.strip() or any(each in typed for each in routes)


_FRF_ROUTES = ('measured', 'predicted', 'suggested')
_BY_FRFS = Taken(lambda params: _by_lines(params, *_FRF_ROUTES) and bool(params['frfs'] or params['lab']),
                 'no band is by FRFs, or nothing is named to make one from')
_POINT = Taken(_one_of('history_way', 'point'), 'only the way of one interface point takes one')
#: by operation, the params that another of its params can leave unread
TAKES: dict[str, dict[str, Taken]] = {
    'project.derive_specification': _LIMIT,
    'project.limit_shocks': _LIMIT,
    'project.limit_sines': _LIMIT,
    # a limit named by its pair says itself what became of one typed, and of a deviation
    'project.combine_sources': {
        'k': _K,
        'above_db': Taken(_one_of('statistic', 'mean_db'), 'only the mean plus decibels takes it'),
        **dict.fromkeys(('coverage', 'confidence'), Taken(
            lambda params: params['statistic'] not in ('envelope', 'mean_k', 'mean_db'),
            _CONFIDENCE.said))},
    'project.find_tones': _OVER_RECORDS,
    'project.lift_tones': _OVER_RECORDS,
    'project.apply_finding_action': {
        'corner_hz': Taken(_one_of('action', 'high_pass'), 'only a high-pass takes it'),
        'order': Taken(_one_of('action', 'detrend'), 'only a trend taken off takes it'),
        **dict.fromkeys(('longest', 'widen'), Taken(
            _one_of('action', 'interpolate'), 'only a repair by a straight line takes it'))},
    'project.reduce_data': {
        'stretch_s': Taken(_one_of('spectrum', 'maximax'), 'only a maximax takes it'),
        'frame_s': Taken(lambda params: params['spectrum'] != 'shock',
                         'a shock response spectrum is not averaged over frames'),
        'overlap': Taken(lambda params: params['spectrum'] not in ('shock', 'maximax')
                         and params['frame_s'] > 0.0,
                         'it goes with a frame length typed beside it, and with an averaged '
                         'spectrum'),
        **dict.fromkeys(('q', 'per_octave', 'low_hz', 'high_hz'), _SHOCK)},
    'project.state_stood': {'stand_in_mass': Taken(
        _one_of('stood', 'mass_simulator'), 'only a mass simulator takes it')},
    'project.take_axis': {'point': _POINT},
    'project.derive_single_axis': {'point': _POINT},
    'project.damage_test_margin': {
        'decibels': Taken(_one_of('preset', FREE), 'the margin picked has its own')},
    'project.shape_profile': {
        'slopes': Taken(_one_of('shape', 'plateau'), 'only flat segments and ramps take them')},
    'project.condition_shocks': {
        'most_missing': Taken(lambda params: bool(params['salvage'].strip()),
                              'no gap was named to fill'),
        'highest': Taken(lambda params: params['high_pass'] > 0.0,
                         'it sets how high a high-pass may be, and none was asked for')},
    'project.replicate_shock': {
        'highest': Taken(lambda params: params['high_pass'] > 0.0,
                         'it sets how high a high-pass may be, and none was asked for')},
    'project.replication_reference': {
        'scale_reason': Taken(lambda params: params['scale'] != 1.0, 'the reference is not scaled'),
        'filter_order': Taken(lambda params: params['high_pass'] > 0.0 or params['low_pass'] > 0.0,
                              'no filter was asked for')},
    'project.derive_reference_matrix': {'events': _ONE_EVENT, **_HELD_BY},
    'project.derive_limit_rebuild': _LIMIT,
    'project.response_limits': _LIMIT,
    'project.derive_table_reference': {
        **_OF_THE_LEVELS, 'events': _ONE_EVENT,
        **dict.fromkeys(('exponent', 'service_seconds', 'test_seconds', 'margin_db'), _BY_EXPONENT),
        **{key: Taken(lambda params, when=held.when: params['method'] == 'annex' and when(params),
                      f'the levels are a limit, or {held.said}') for key, held in _HELD_BY.items()}},
    'project.reference_from_levels': {
        'frfs': Taken(_one_of('cross', *_DRIVES, 'buzz_test'),
                      'only a fill by drives or the buzz test reads FRFs'),
        'measured': Taken(_one_of('cross', 'measured'),
                          'only the measured cross terms read one'),
        'low_level': Taken(_one_of('cross', 'buzz_test'), 'only the buzz test reads one'),
        'drive_levels': Taken(lambda params: params['cross'] == 'buzz_test'
                              and not params['low_level'],
                              'only the buzz test reads them, with FRFs'),
        'unmet': Taken(_one_of('cross', *_DRIVES), 'only a fill by drives has lines it cannot '
                       'give'),
        **dict.fromkeys(('coherence', 'phase_deg'), Taken(
            _one_of('cross', 'constant'), 'only constant coherence and phase takes them'))},
    'project.make_component_map': {
        'basis': Taken(lambda params: 'stated' in params['bands'].lower(), 'no band is stated'),
        'regularize': Taken(lambda params: 'modal' in params['bands'].lower(), 'no band is modal'),
        'shapes_of': Taken(lambda params: _modes_read(params)
                           or bool(params['shapes']) and params['first_mode'] is None,
                           'no band is modal, and no first mode is read from shapes'),
        **{key: Taken(lambda params: _modes_read(params), 'no band is modal')
           for key in ('rule', 'check')},
        **{key: Taken(lambda params, when=held.when: _modes_read(params)
                      and when(params), f'no band is modal, or {held.said}')
           for key, held in _MODES.items()},
        'allowed_db': Taken(lambda params: _modes_read(params) and bool(params['check']),
                            'no modal band is checked with a matrix'),
        'lab': Taken(lambda params: _by_lines(params, 'lab') or not params['frfs']
                     and _by_lines(params, *_FRF_ROUTES),
                     'no band is by the lab\'s gauges, and none is measured with no FRFs named'),
        'records': Taken(lambda params: _by_lines(params, 'lab', *_FRF_ROUTES)
                         and bool(params['frfs'] or params['lab']),
                         'no band is by FRFs or by the lab\'s gauges'),
        'inverse': _BY_FRFS,
        'truncation': Taken(lambda params: _BY_FRFS.when(params)
                            and params['inverse'] != 'tikhonov',
                            'no direction is dropped by a share'),
        'weight': Taken(lambda params: _BY_FRFS.when(params) and params['inverse'] != 'truncated',
                        'a weak direction is dropped and takes no weight')},
    'project.expand_field': {
        **_MODES, 'zone_record': Taken(lambda params: bool(params['zone']),
                                       'no zone level is named')},
    'project.choose_gauges_and_controls': _MODES,
    'project.preview_lab_test': {
        'weight': Taken(_one_of('method', 'all', 'tikhonov', 'iterative_tikhonov'),
                        'only the Tikhonov methods take it'),
        'iterations': Taken(_one_of('method', 'all', 'iterative_tikhonov'),
                            'only the iterative Tikhonov takes it')},
    'project.check_feasibility': {
        'drive_limit': Taken(lambda params: bool(params['frf']), 'no FRF is given to predict the '
                             'drives by'),
        'shakers': Taken(lambda params: bool(params['frf']), 'no FRF is given to predict the '
                         'drives by'),
        'force_is': Taken(lambda params: params['force'] > 0.0, 'no force limit is given'),
        'profiles': Taken(lambda params: bool(params['transmissibility']),
                          'no transmissibility is given to predict the limit channels by')},
}
#: the operations that settle those choices while they run, and ask `unused` themselves
WHILE_RUNNING = ('project.limit_shocks', 'project.reduce_data')


def unused(operation: Operation, params: Any) -> list[str]:
    """A sentence for each param sent with a value of its own that this request does not read."""
    if being_replayed() is not None:
        return []
    given = getattr(params, 'given', frozenset())
    rules = TAKES.get(operation.id, {})
    out = []
    for param in operation.params:
        rule = rules.get(param.name)
        if rule is None or param.name not in given or params[param.name] == param.default \
                or rule.when(params):
            continue
        value = params[param.name]
        said = f'{value:g}' if isinstance(value, float) else str(value)
        unit = f' {param.unit}' if param.unit else ''
        called = param.called
        out.append(f'{called} of {said}{unit} was not used: {rule.said}.')
    return out


def says_unused(operation: Operation) -> Callable[..., Any]:
    """The operation's `run`, which says what it was sent and did not use."""
    run = operation.run
    if operation.id not in TAKES or operation.id in WHILE_RUNNING:
        return run

    @functools.wraps(run)
    def saying(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        said = unused(operation, params)
        if not said:
            return run(project, params, *args, **kwargs)
        why, chosen = _BY_RULES.get()
        with by_rules(' '.join(filter(None, (why, *said))), chosen):
            return with_notes(run(project, params, *args, **kwargs), said)
    return saying


def with_notes(views: list[dict], said: list[str]) -> list[dict]:
    """The views with these among their notes."""
    rows = v.notes(said, 'warn')
    if not rows:
        return views
    if any(each.get('title') == 'Notes' for each in views):
        return [{**each, 'rows': [*each['rows'], *rows]} if each.get('title') == 'Notes' else each
                for each in views]
    return [*views, v.reading('Notes', rows)]
