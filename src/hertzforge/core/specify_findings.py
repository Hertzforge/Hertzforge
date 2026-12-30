"""What a check of data or of a derived test found, in one shape.

Deriving a specification runs many checks: on field records
(`core.screening`), on measured shocks (`core.shock_environment`), on a
shortened test (`core.mission`) and on a record to be replicated
(`core.replication_condition`). Each returns a `SpecifyFinding`, so one
list, one screen and one record of what was decided can hold them all.

These are not the findings of a test report, which are deviations,
anomalies and nonconformances written in four parts (`core.findings`).
A `SpecifyFinding` is something to settle before a specification is made.

**Where.** Any combination of a record, a channel of it, spans of time in
seconds on the record's clock (`times`) and spans of frequency in Hz
(`bands`). An instant or a single frequency is a span whose ends are
equal. What is not said is not known or does not apply.

**How much.** One number, `measured`, in `unit`, with `measure` saying of
what, and `limit` in the same unit where it was held against one.
Anything further is in `details` by name.

**What to do.** `default_action` and `actions`, the others allowed, come
from one vocabulary (`ACTIONS`). `person_only` is True when no default
action settles the finding and a person must choose. The default is then
what stands until they do (a channel left out, a record looked at and not
used), and not an answer. A default of `'review'` is always such a
finding.

**How much it matters.** `severity` is one of `SEVERITIES`: it blocks an
issue until it is settled, it needs a look, or it is a note. One not given
follows from the rest (`severity_of`): a finding only a person can settle
blocks. The operation that records findings in a derivation puts them in its
step's quality (`core.derivation.DerivationRecord.append_step`), and
`core.derivation.open_findings` lists those still open. A person accepts one
by its `name`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Any, NamedTuple, Self

import numpy as np

from ..units import UnitError, pretty_unit, si_transform
from .ranges import digits, hertz, low_to_high
from .wording import RIGID_MISFIT, few_said

#: how many times or bands one finding lists; the count is in its
#: details and the mask holds them all. This project's own.
MOST_LISTED = 200
#: how many channels or pairs a finding about many names before it says how many more; every one
#: is in its details. This project's own.
NAMED = 3

#: every action a finding can offer, and what it means
ACTIONS: dict[str, str] = {
    'mask': 'Leave out every frame the marked samples touch.',
    'keep': 'Use it as it is.',
    'review': 'Nothing is done until a person has looked.',
    'interpolate': 'Put a straight line in place of the marked samples.',
    'reject_channel': 'Leave the channel out for this record.',
    'reject_record': 'Leave the record out.',
    'state_interval': 'State the sample interval and read the times again.',
    'remove_mean': 'Take the mean out of the channel.',
    'detrend': 'Take a low-order polynomial out of the channel.',
    'high_pass': 'High-pass the channel, near ten over its length or at a '
                 'stated corner.',
    'split': 'Split the record into events of steady level.',
    'maximax': 'Take the highest short-time spectrum at each frequency.',
    'limit_band': 'Mark the bands near the noise floor not valid.',
    'overlap': 'Overlap the frames by half.',
    'shorten_frames': 'Use shorter frames, and coarser lines.',
    'drop_channel': 'Leave out the channel that costs the most frames.',
    'align': 'Shift the later channels back by the measured skew.',
    'drop_cross_terms': 'Keep the levels and drop the cross terms.',
    'state_velocity_change': 'State the velocity change the event had and '
                             'check again.',
    'reorder': 'Apply the margin and the floor in the order the document has.',
    'lengthen_test': 'Give the test more time, which lowers its level.',
    'accept_excess': 'Accept the excess, with a reason and a name.',
    'choose_another_segment': 'Take another part of the record.',
    'scale': 'Play the record at a lower level.',
    'use_another_station': 'Run it on a station with more reach.',
    # a waveform for replication (`core.replication_condition`)
    'widen_filters': 'Keep a wider band in the filters.',
    'put_at_rest': 'Put both ends at rest, with a taper long enough for it.',
    # a shock specification no several-shaker test holds (`io.shock_record`)
    'raise_lowest': 'Raise the lowest frequency of the specification.',
    'lower_highest': 'Lower the highest frequency, so that the test runs at a lower sample rate.',
    # a reference with lines at the noise of its record (`core.reference_range`)
    'narrow_the_band': 'Derive it again over no more than the band the record was excited in.',
    # combining, shaping and margins for a random event
    'add_records': 'Add records to the set.',
    'name_another_pair': 'Name another pair of channels, one that shares a signal, and screen the '
                         'record again.',
    'state_scatter': 'State a standard deviation in place of the one estimated.',
    'estimate_scatter': 'Leave the standard deviation at zero, so that it is estimated from the '
                        'records.',
    'add_breakpoints': 'Allow more breakpoints.',
    'steepen_slopes': 'Allow steeper slopes, or straight lines of any slope.',
    'state_band': 'State the band the profile covers.',
    # a swept sine profile covers the band of its limit
    'state_sine_band': 'State the band under "Limit from" and "Limit to" in Sine Limit, and shape '
                       'the limit it makes.',
    'choose_constants': 'Choose others under "Hold constant", or type the segments.',
    'limit_to_covered': 'Set the band the limit is taken over to one every source covers.',
    'limit_beside_hole': 'Set the band the limit is taken over to one side of the missing band.',
    'smooth_limit': 'Allow more overshoot, or band the sources first.',
    # mission and damage
    'replicate': 'Specify the event by itself, by replication.',
    'fold_in': 'Fold the event into the Gaussian test, with a reason and a '
               'name.',
    'carry_on': 'Carry the spectrum on past both ends of its band.',
    'read_closer': 'Read the life at closer natural frequencies.',
    'shorten_test': 'Give the test less time, which raises its level.',
    # several shakers: a reference matrix, table coordinates, and mapping gauges to controls
    'none_there': 'Leave the cross terms there at none.',
    'accept_approximate': 'Keep the nearest independent drives\' cross terms.',
    'change_levels': 'Change the levels.',
    'give_class': 'Give the tone its class.',
    'hold_response': 'Carry a ceiling on the response at a point of the component.',
    'fewer_controls': 'Control at fewer points.',
    'change_setup': 'Change the setup the drives act through.',
    'hold_cap': 'Hold the levels at the cap.',
    'accept_unchecked': 'Accept, by name, that nothing checks it.',
    'add_gauges': 'Add gauges.',
    'limit_fit_band': 'Set the lowest and highest frequency so that the reference leaves out the '
                      f'lines where the {RIGID_MISFIT.lower()} is over its limit.',
    'specify_at_gauges': 'Specify at the gauges and not in table coordinates.',
    'leave_gauge_out': 'Leave the gauge out.',
    'state_dof': 'Put the DOF of the records under "Written at DOF".',
    'accept_fit': 'Accept the fit, by name.',
    'leave_free': 'Leave the motion free.',
    'accept_by_name': 'Accept it by name.',
    'specify_resolved': 'Specify the motions that are resolved.',
    'accept_side_file': 'Accept, by name, that the ceiling is held only where the setup asks for '
                        'it.',
    'use_random_module': 'Run it in the random module for several shakers.',
    'stop_model': 'Stop using the model there.',
    'map_first': 'Map each measured matrix to the control points, then derive the '
                 'reference there.',
    'map_to_component_first': 'Map each measured matrix to the component, then derive the '
                              'reference from the mapped ones.',
    # a map to a component (`core.component_map`)
    'map_by_another_route': 'Make the map again with another route in that band.',
    'check_with_another_run': 'Check the map with a run it was neither made from nor chosen by.',
    'allow_for_error': 'Add an allowance for the error of the map, as a level of its own.',
    'state_stood': 'State what stood in the component\'s place for each data set, then map again.',
}

#: the parameter of the step to do again that an action is about, where it is one alone
FIELD_OF = {'state_dof': 'dof'}

#: the actions that leave the result as it is, which is what accepting the finding does and no
#: way of doing the step again
ACCEPTING = frozenset({'keep', 'review', 'accept_excess', 'accept_approximate', 'accept_unchecked',
                       'accept_fit', 'accept_by_name', 'accept_side_file'})
#: and the one a step that found it has already taken, by the kind of finding
TAKEN = {'cap_held': 'hold_cap', 'low_level_unusable': 'none_there'}


def field_cleared(kind: str) -> str:
    """The parameter that clears a kind of finding when its step is done again; '' for none."""
    _title, default, others, _person = KINDS.get(kind, ('', '', (), False))
    return next((FIELD_OF[each] for each in (default, *others) if each in FIELD_OF), '')


def ways_out(found: SpecifyFinding) -> list[str]:
    """What can be done about a finding beside accepting it, each a sentence of `ACTIONS`."""
    return [ACTIONS[each] for each in dict.fromkeys((found.default_action, *found.actions))
            if each not in ACCEPTING and TAKEN.get(found.kind) != each]


def as_one(ways: Sequence[str], then: str = '') -> str:
    """Several things a person can do as one sentence, without its stop, and what they do after any
    of them: *Allow more breakpoints; or state the band the profile covers, and do step 3 again*."""
    ways = [way.rstrip('.') for way in ways]
    if not ways:
        return then[:1].upper() + then[1:]
    said = '; '.join([ways[0], *(f'{"or " * (k == len(ways) - 1)}{way[0].lower()}{way[1:]}'
                                 for k, way in enumerate(ways) if k)])
    if not then:
        return said
    return f'{said}{"," * (len(ways) > 1 or "," in said)} and {then}'


#: how much a finding matters, worst first, and what each means
SEVERITIES: dict[str, str] = {
    'blocks': 'Blocks issue',
    'look': 'Needs a look',
    'note': 'Note',
}

#: a kind whose title depends on which fill of the cross terms was asked for (the finding's
#: `fill` detail): the drives that cannot give the levels are named
TITLE_OF = {('levels_out_of_reach', 'minimum_drive'):
            'Levels no drives can give, by the minimum drive'}

#: what Screen Data finds of the quality of a record. The best estimate the record supports is
#: derived from it all the same, and the finding is a caution the specification's sheet states
#: (`core.screen_cautions`). Not among them: a record nobody could read or screen, and a check
#: that was not made, which are of what is not known of a record
OF_THE_DATA = frozenset((
    'gap', 'missing', 'gaps_filled', 'flat', 'empty', 'dead', 'level_outlier', 'clipped',
    'near_range', 'beyond_range', 'spike', 'offset', 'trend', 'kurtosis', 'unsteady',
    'noise_floor', 'few_averages', 'losses_follow_level', 'skew', 'drift',
    'skew_not_determined', 'drift_not_determined'))

#: the kinds whose severity does not follow from who can settle them. A
#: station that cannot run a specification does not make it wrong
SEVERITY_OF: dict[str, str] = {
    **dict.fromkeys(OF_THE_DATA, 'look'),
    'pseudo_velocity': 'note', 'timing_open': 'note',
    # a check before issue against one station (`core.specify_check`)
    'peak_force': 'look', 'peak_drive': 'look', 'target_missed': 'look',
    # what the filters and the taper did to a waveform, which a person asked for
    'level_conditioned': 'look',
    'waveform_outside_band': 'look',
    'notched': 'look', 'not_synthesized': 'look', 'cannot_check': 'look',
    # points taken as one rigid part that do not move as one: the sheet says by how much
    'rigid_fit': 'look',
    # a damage-weighted sum as it is made where no hold was entered
    'sum_not_held': 'note',
    # several shakers: what a reference rests on, said and not asked
    'rests_on_mapping': 'note', 'averages_inherited': 'note',
    # a map to a component: what its use rests on, which stops nothing
    'map_check_failed': 'look', 'map_checked_on_own_data': 'look', 'map_chosen_on_check': 'look',
    'rigid_band_past': 'look', 'rigid_band_not_judged': 'note',
    'rigid_reach_past_studied': 'note', 'modal_band_not_checked': 'look',
    'rests_on_level_alone': 'note', 'routes_disagree': 'look',
    'band_with_no_route': 'look', 'band_cut_to_data': 'note',
    'rests_on_frf_map': 'note', 'frf_map_stretched': 'look',
    'lab_gauges_stand_in': 'look', 'lab_gauges_one_matrix': 'note', 'lab_gauges_difference': 'look',
    'response_only_map': 'look', 'field_outside_map': 'look', 'field_share': 'note', 'field_share_not_judged': 'note',
    'expansion_not_allowed_for': 'look',
    # what the map and the data were taken with, and over what band and at what level
    'component_differs': 'look', 'component_loads_mount': 'look', 'map_level_differs': 'look',
    'outside_lab_band': 'look', 'map_not_at_component': 'look',
    # a map applied to a waveform
    'history_stops_below_band': 'look', 'history_starts_above_band': 'look',
    'map_level_not_the_shocks': 'look', 'map_on_pyroshock': 'look',
    'lines_outside_mapped_band': 'note', 'tone_off_the_axes': 'look', 'tone_not_mapped': 'look',
    # one axis of an interface: descriptions, and never a test
    'axis_way': 'note', 'rotations_left_out': 'note', 'axes_run_apart': 'note',
    'axes_not_together': 'note',
    'interface_not_rigid': 'note', 'axis_tests_not_predicted': 'note', 'cross_axis_of_test': 'note',
    'component_test_apart': 'look', 'mass_loading_corrected': 'note', 'shape_fills_notch': 'look',
    'coherence_from_map': 'look',
    # a level that is a workmanship floor's and not the data's
    'level_from_floor': 'note',
    # a limit that stands, where a standard asks for the other way at this many records
    'tolerance_interval_wanted': 'note',
    # a limit that counts one record once, which is right as it stands
    'copy_left_out': 'note',
    # a seed for several shakers: what the specification leaves open (`io.seeds`)
    'phase_open': 'note', 'limit_not_held': 'look', 'coherence_open': 'note',
    'alarm_at_abort': 'look',
    'levels_at_noise': 'look',
    # a swept sine: what a person decided, said, and what a laboratory needs and nobody stated
    # a rule a person chose, with what it costs
    'under_to_keep_rms': 'look',
    'sine_notched': 'note', 'sweeps_not_stated': 'look', 'sine_tolerance_not_stated': 'look',
    'sweep_past_its_end': 'look', 'sweep_under_noise': 'look', 'several_sweeps': 'look',
    'curve_short_of_band': 'look', 'curve_with_hole': 'look', 'channels_as_one': 'look',
    'points_as_records': 'note',
    'notch_not_judged': 'look', 'masked_not_read': 'look', 'mostly_masked': 'look',
    'sweep_not_followed': 'look', 'sweep_reach': 'note', 'sweep_too_fast': 'look', 'frequency_not_held': 'look',
    # a record cut to its shock, as a triggered one is
    'event_fills': 'note',
    # bands not used, said and not asked
    'end_bands_left_out': 'note',
    # a lower bound, and nothing to choose
    'ends_while_ringing': 'note',
}

#: the kinds a step finds in all it read together, and not in one record: which of them it was does
#: not say what was read, so the record keeps the content of each beside it (`read_together`)
OF_EVERY_RECORD = frozenset((
    'tolerance_interval_wanted', 'few_records', 'coherence_disagrees', 'tone_phase_assumed',
    'tone_level_shared', 'tones_undecided', 'tones_assumed', 'fewer_units', 'average_low_in_damage', 'sum_high_in_damage',
    'levels_out_of_reach', 'low_level_unusable', 'cross_terms_repaired', 'pair_zeroed',
    'cap_held', 'cap_lifted', 'sum_not_held', 'sum_held', 'rigid_fit', 'rigid_fit_unchecked', 'gauge_unchecked',
    'motions_poorly_resolved', 'motions_unresolved', 'limits_refused_by_controller',
    'limit_in_side_file', 'transformation_reader', 'model_band_failed', 'model_band_in_part',
    'model_band_unchecked', 'fit_poorly_conditioned', 'gain_not_judged',
    'limit_band_cut', 'written_elsewhere', 'under_shock_floor', 'extreme_response_over_service', 'test_over_caps', 'damage_under_target',
    'level_below_service', 'channels_as_one', 'points_as_records', 'outside_policy'))

#: every kind of finding: its title, its default action, the others
#: allowed, and whether no default settles it. A check may narrow these
#: for one finding, as a gap too long to fill offers no fill.
KINDS: dict[str, tuple[str, str, tuple[str, ...], bool]] = {
    'gap': ('Lost samples', 'mask', ('interpolate',), False),
    'time_order': ('Times that cannot be read', 'reject_record',
                   ('state_interval',), True),
    'missing': ('Missing values', 'mask', ('interpolate',), False),
    # what a repair did, and what the samples lost leave of the average
    'gaps_filled': ('Gaps filled with a straight line', 'keep', ('mask',), False),
    # neither more records nor other frames bring back what was lost, so neither is offered
    'losses_follow_level': ('Losses follow the level', 'review', ('reject_record',), True),
    'flat': ('Flat run', 'mask', ('keep',), False),
    'empty': ('No values', 'reject_channel', (), False),
    'dead': ('Dead channel', 'reject_channel', ('keep',), False),
    'level_outlier': ('Level unlike its neighbors', 'review',
                      ('keep', 'reject_channel'), True),
    'clipped': ('Clipping', 'mask', ('reject_channel',), False),
    'near_range': ('Peak near the range', 'review',
                   ('keep', 'reject_channel'), True),
    'beyond_range': ('Samples beyond the range', 'review',
                     ('keep', 'reject_channel'), True),
    'spike': ('Spikes', 'review', ('mask', 'interpolate', 'keep'), True),
    'offset': ('Offset', 'remove_mean', ('high_pass', 'keep'), False),
    'trend': ('Trend', 'detrend', ('high_pass', 'keep'), False),
    'kurtosis': ('High kurtosis', 'review',
                 ('mask', 'reject_channel', 'keep'), True),
    'unsteady': ('Level not steady', 'split', ('maximax', 'keep'), True),
    'noise_floor': ('Near the noise floor', 'limit_band',
                    ('reject_channel', 'keep'), False),
    'few_averages': ('Few averages', 'overlap',
                     ('shorten_frames', 'drop_channel', 'keep'), False),
    'skew': ('Skew between channels', 'align',
             ('drop_cross_terms', 'keep'), False),
    # a clock that runs off another's: aligning takes out the mean skew and leaves this
    'drift': ('Drift between channels', 'drop_cross_terms', ('keep',), False),
    'skew_not_determined': ('Skew between channels not determined', 'keep',
                            ('drop_cross_terms',), False),
    'drift_not_determined': ('Drift between channels not determined', 'keep',
                             ('drop_cross_terms',), False),
    # a check failed on the record, so nothing about it is known
    'not_screened': ('Record not screened', 'review',
                     ('reject_record', 'keep'), True),
    'cannot_be_screened': ('Cannot be screened', 'keep', (), False),
    # read for a specification, and no source of its event
    'not_listed': ('Not a source of the event', 'review', ('keep',), True),
    # one record offered twice: the second is left out of the count
    'copy_left_out': ('Copy of a record left out', 'reject_record', (), False),
    'not_checked': ('Check not made', 'review',
                    ('keep', 'reject_channel', 'name_another_pair'), True),
    # a measured shock
    'gap_in_pulse': ('Samples missing inside the event', 'reject_channel',
                     ('interpolate',), False),
    'flat_top': ('Flat top at the peak', 'reject_channel', ('keep',), True),
    'zero_shift': ('Zero shift', 'reject_channel', ('accept_by_name',), True),
    'ends_ringing': ('Record ends while still ringing', 'reject_channel', ('keep',), False),
    'net_velocity': ('Velocity that does not come back', 'reject_channel',
                     ('state_velocity_change',), True),
    'polarity': ('Positive and negative spectra apart', 'review',
                 ('keep', 'reject_channel'), True),
    'no_noise_reference': ('No quiet stretch to read noise from', 'review',
                           ('keep', 'reject_channel'), True),
    'event_cut': ('Event touches samples that are not data', 'keep', (), False),
    'event_long': ('Event longer than a shock', 'keep', (), False),
    'event_fills': ('Event takes up most of its record', 'keep', (), False),
    'event_short': ('Event too short for the lowest frequency asked', 'keep', (), False),
    'under_shock_floor': ('Limit under the least a standard accepts', 'keep', ('change_levels',),
                          False),
    'written_elsewhere': ('Written at a DOF the records are not of', 'keep',
                          ('state_dof',), False),
    'limit_band_cut': ('Limit does not cover the band asked for', 'keep', ('reject_record',),
                       False),
    'event_not_marked': ('Proposed event not marked', 'keep', (), False),
    'background_unsteady': ('Background not to be relied on', 'keep', (), False),
    'pseudo_velocity': ('Pseudo-velocity over the severity line', 'keep',
                        (), False),
    'timing_open': ('Timing between channels not specified', 'keep', (), False),
    'shock_record_too_long': ('Pulse longer than a several-shaker shock test holds', 'review',
                              ('raise_lowest', 'lower_highest', 'accept_by_name'), True),
    'levels_at_noise': ('Reference levels no several-shaker test holds', 'narrow_the_band',
                        ('keep',), False),
    # tones on a random floor, and a replication reference
    # (`service.ops_specify_tones`)
    'tones_undecided': ('Tones without a class', 'review', ('keep',), True),
    'tones_assumed': ('Class of a tone assumed from its tests', 'keep', ('give_class',), False),
    'floor_unbalanced': ('Floor and tones do not add up', 'review',
                         ('keep',), True),
    'reference_scaled': ('Reference not at its measured level', 'review',
                         ('keep', 'choose_another_segment',
                          'use_another_station'), True),
    'level_conditioned': ('Level changed by the conditioning', 'keep',
                          ('widen_filters', 'choose_another_segment'), False),
    # a seed for TWR (`io.seeds`)
    'waveform_outside_band': ('Part of the waveform outside what TWR corrects', 'keep',
                              ('high_pass',), False),
    'ends_not_at_rest': ('Waveform does not start and end at rest', 'review',
                         ('put_at_rest', 'accept_by_name'), True),
    # a shortened test
    'extreme_response_over_service': (
        'Extreme response over service', 'lengthen_test',
        ('accept_excess',), True),
    # a record against a station's limits; nothing is edited for the
    # user, since every way out changes what the article sees, or which
    # station it is run on
    'peak_acceleration': (
        'Peak acceleration over the limit', 'review',
        ('choose_another_segment', 'scale', 'use_another_station'), True),
    'peak_velocity': (
        'Peak velocity over the limit', 'review',
        ('choose_another_segment', 'high_pass', 'scale',
         'use_another_station'), True),
    'peak_displacement': (
        'Peak displacement over the limit', 'review',
        ('choose_another_segment', 'high_pass', 'scale',
         'use_another_station'), True),
    # a check before issue against one station (`core.specify_check`)
    'peak_force': ('Force over the rating', 'review',
                   ('scale', 'use_another_station'), True),
    'peak_drive': ('Drive over the limit', 'review',
                   ('scale', 'use_another_station'), True),
    'target_missed': ('Drives that do not reach the target', 'review',
                      ('use_another_station',), True),
    'notched': ('Limit channel over its profile', 'review', ('keep',), True),
    'not_synthesized': ('No pulse meets it', 'review',
                        ('use_another_station',), True),
    'cannot_check': ('Cannot check', 'review', ('keep',), True),
    # combining, shaping and margins for a random event
    'few_records': ('Fewer records than the limit needs', 'keep',
                    ('add_records', 'state_scatter'), False),
    'tolerance_interval_wanted': ('More records than an assumed scatter stands for', 'keep',
                                  ('estimate_scatter',), False),
    'profile_overshoot': ('Profile higher over its limit than wanted', 'keep',
                          ('add_breakpoints', 'steepen_slopes', 'state_band',
                           'smooth_limit', 'choose_constants', 'state_sine_band'), False),
    'profile_under_limit': ('Profile below its limit', 'review', ('keep',), True),
    'under_to_keep_rms': ('Profile under its limit to keep the rms', 'keep', (), False),
    'profile_ends_short': ('Profile ends inside its limit', 'keep', (), False),
    'level_from_floor': ('Level from the floor', 'keep', (), False),
    'floor_beyond_profile': ('Floor goes on past the profile', 'keep', (), False),
    'profile_slope': ('Slope steeper than wanted', 'keep', (), False),
    # mission and damage (`core.mission`)
    'event_held_out': ('Event held out of the Gaussian test', 'replicate',
                       ('fold_in',), False),
    'test_over_caps': ('Level over the caps', 'lengthen_test',
                       ('accept_excess',), True),
    'damage_under_target': ('Less damage than asked for', 'carry_on',
                            ('read_closer', 'keep'), False),
    'level_below_service': ('Level below service', 'keep',
                            ('shorten_test',), False),
    'margins_stacked': ('Margins from more than one preset', 'review',
                        ('keep',), True),
    'order_not_documents': ('Margin and floor in the other order', 'reorder', ('keep',), False),
    # any operation that combines sources (`service.stated_terms`)
    'terms_not_applied': ('Weight or uncertainty not applied', 'review', ('keep',), True),
    # an agent's step over what a person's own had lowered (`service.levels_lowered`)
    'agent_raised': ('Levels a person lowered, raised by an agent', 'review', ('keep',), True),
    'levels_not_compared': ('Levels not compared with those before', 'review', ('keep',), True),
    # a swept sine specification
    'sine_notched': ('Sine profile notched', 'keep', (), False),
    'sweeps_not_stated': ('Number of sweeps not stated', 'review', ('keep',), True),
    'sine_tolerance_not_stated': ('Sine tolerance not stated', 'review', ('keep',), True),
    'sweep_not_followed': ('Little of the record follows the sweep', 'review', ('keep',), True),
    'sweep_past_its_end': ('Sweep read past where it runs', 'review', ('keep',), True),
    'sweep_under_noise': ('Response under the noise at an end of the sweep', 'review', ('keep',),
                          True),
    'several_sweeps': ('More than one sweep in the record', 'review', ('keep',), True),
    'curve_short_of_band': ('Source short of the band', 'review',
                            ('limit_to_covered', 'keep'), True),
    'curve_with_hole': ('Source with a band missing inside it', 'review',
                        ('limit_beside_hole', 'keep'), True),
    'channels_as_one': ('Different channels taken as one limit', 'review', ('keep',), True),
    'points_as_records': ('Points of one record counted as records', 'keep', ('add_records',), False),
    'notch_not_judged': ('Response not judged over all of the profile', 'review', ('keep',), True),
    # any step that reads a time history Screen Data left with samples masked
    'masked_not_read': ('Masked samples left out', 'review', ('keep',), True),
    'mostly_masked': ('Most of it is masked', 'review', ('keep',), True),
    'sweep_reach': ('What the sweep lets a resonance reach', 'keep', (), False),
    'sweep_too_fast': ('Sweep too fast for the stated Q', 'review', ('keep',), True),
    'frequency_not_held': ('Frequency tolerance the test does not hold', 'review', ('keep',), True),
    # any margin operation
    'margin_below_zero': ('Margin below zero', 'review', ('accept_by_name',), True),
    # several shakers: a reference matrix, table coordinates, and mapping gauges to controls
    'cross_terms_repaired': ('Cross terms repaired', 'keep', ('drop_cross_terms',), False),
    'pair_zeroed': ('Pair set to zero', 'keep', ('drop_cross_terms',), False),
    'cap_held': ('Held to the 3 dB cap', 'hold_cap', ('accept_excess',), False),
    'cap_lifted': ('Above the 3 dB cap, accepted', 'accept_excess', ('hold_cap',), False),
    'average_low_in_damage': ('Average low in damage', 'keep', ('change_levels',), False),
    'sum_high_in_damage': ('Sum high in damage', 'keep', ('change_levels',), False),
    # a damage-weighted sum against the highest measured level; `details['sheet']` of each is its
    # sentence for a specification's sheet
    'sum_not_held': ('Sum not held above the highest measured', 'keep', ('change_levels',), False),
    'sum_held': ('Sum held above the highest measured', 'keep', ('change_levels',), False),
    'coherence_disagrees': ('Records disagree on coherence', 'keep', ('add_records',), False),
    'tone_level_shared': ('Tone at one level at every control', 'keep', ('change_levels',),
                          False),
    'tone_phase_assumed': ('Phase of a tone between controls assumed', 'keep', ('add_records',),
                           False),
    'fewer_units': ('Fewer units than records', 'keep', ('add_records',), False),
    'levels_out_of_reach': ('Levels independent drives cannot give', 'accept_approximate',
                            ('none_there', 'change_levels', 'change_setup'), True),
    'low_level_unusable': ('Low-level run unusable at some lines', 'none_there',
                           ('change_setup',), False),
    'rigid_fit': ('Part not rigid', 'limit_fit_band',
                  ('leave_gauge_out', 'specify_at_gauges', 'accept_fit'), True),
    'rigid_fit_unchecked': ('Rigid fit nothing checks', 'accept_unchecked',
                            ('add_gauges', 'specify_at_gauges'), True),
    'gauge_unchecked': ('Gauge nothing checks', 'accept_unchecked',
                        ('add_gauges', 'specify_at_gauges'), True),
    'motions_poorly_resolved': ('Motions poorly resolved', 'leave_free',
                                ('add_gauges', 'accept_by_name'), True),
    'motions_unresolved': ('Motions not resolved', 'specify_resolved', ('add_gauges',), False),
    'limit_in_side_file': ('Limited motion held only if asked', 'accept_side_file',
                           ('leave_free',), True),
    'limits_refused_by_controller': ('Limited motions the controller will refuse', 'add_gauges',
                                     ('leave_free',), True),
    'transformation_reader': ('Transformation only the random module reads',
                              'use_random_module', ('specify_at_gauges',), False),
    'model_band_failed': ('Model fails its check', 'stop_model', ('add_gauges',), False),
    'model_band_in_part': ('Model checked in part', 'stop_model',
                           ('accept_by_name', 'add_gauges'), False),
    'model_band_unchecked': ('Model not checked', 'stop_model', ('add_gauges',), False),
    'fit_poorly_conditioned': ('Gauge errors grow at a target', 'keep', ('add_gauges',), False),
    'gain_not_judged': ('Gauge errors not judged at a target', 'keep', ('add_gauges',), False),
    # recorded by an earlier version beside the finding of the band the model stops at
    'derived_before_mapping': ('Reference derived before its mapping', 'map_first',
                               ('map_to_component_first', 'accept_by_name'), False),
    'rests_on_mapping': ('Rests on a mapping', 'keep', ('add_gauges',), False),
    'averages_inherited': ('Averages inherited through a mapping', 'keep', (), False),
    # a map to a component; `details['sheet']` of each is its sentence for a specification's
    # assumptions and known differences
    'map_check_failed': ('Map misses the lab test', 'keep',
                         ('map_by_another_route', 'add_gauges'), False),
    'map_checked_on_own_data': ('Map checked on its own data', 'keep',
                                ('check_with_another_run',), False),
    'map_chosen_on_check': ('Map chosen on its check', 'keep', ('check_with_another_run',), False),
    'routes_disagree': ('Two routes disagree', 'keep', ('map_by_another_route',), False),
    'rigid_band_past': ('Rigid body used past the band suggested', 'keep',
                        ('map_by_another_route',), False),
    'rigid_band_not_judged': ('Rigid body used with no elastic mode known', 'keep',
                              ('map_by_another_route', 'check_with_another_run'), False),
    'rigid_reach_past_studied': ('Rigid body reaches past what was studied', 'keep',
                                 ('add_gauges',), False),
    'rests_on_level_alone': ('Rests on the level of gauges elsewhere', 'keep',
                             ('add_gauges', 'map_by_another_route'), False),
    'band_with_no_route': ('Band with no route', 'keep', ('map_by_another_route',), False),
    'band_cut_to_data': ('Band cut to what the data holds', 'keep', ('map_by_another_route',), False),
    'modal_band_not_checked': ('Modal band did not pass a check', 'keep',
                               ('add_gauges', 'map_by_another_route'), False),
    'rests_on_frf_map': ('Rests on a map through FRFs', 'keep',
                         ('check_with_another_run', 'map_by_another_route'), False),
    'frf_map_stretched': ('Map through FRFs is stretched', 'keep',
                          ('add_gauges', 'map_by_another_route'), False),
    'lab_gauges_stand_in': ('Lab gauges stand in for the field', 'keep',
                            ('map_by_another_route',), False),
    'lab_gauges_one_matrix': ('Scatter is of the level alone', 'keep', (), False),
    'lab_gauges_difference': ('Field record and lab test at the shared gauges', 'keep',
                              ('map_by_another_route',), False),
    'response_only_map': ('Map estimated from responses alone', 'keep',
                          ('check_with_another_run', 'map_by_another_route'), False),
    'field_outside_map': ('Field motion the map does not carry', 'keep',
                          ('add_gauges', 'map_by_another_route'), False),
    'field_share': ('Share of the field the map carries', 'keep', (), False),
    'field_share_not_judged': ('Share of the field is not judged', 'keep', ('add_gauges',), False),
    # the error of a map beside the allowance made for it (`core.expansion_allowance`)
    'expansion_not_allowed_for': ('Expansion error not allowed for', 'keep',
                                  ('allow_for_error', 'map_by_another_route'), False),
    # what stood in the component's place (`core.component_configuration`), and what a lab test
    # covered of a map's use
    'component_differs': ('Component differs between the map and the data', 'keep',
                          ('state_stood', 'map_by_another_route'), False),
    'component_loads_mount': ('Component loads its mount', 'keep', ('state_stood',), False),
    'map_level_differs': ('Map made at another level than the data', 'keep',
                          ('check_with_another_run', 'map_by_another_route'), False),
    'outside_lab_band': ('Outside the band the lab test covered', 'keep',
                         ('map_by_another_route', 'check_with_another_run'), False),
    'map_not_at_component': ('Map not checked at the component', 'keep',
                             ('check_with_another_run',), False),
    # a map applied to a time history (`core.map_history`), with its `details['sheet']`
    'history_stops_below_band': ('Mapped history stops below the band asked', 'keep',
                                 ('map_by_another_route',), False),
    'history_starts_above_band': ('Mapped history starts above a band that is a level', 'keep',
                                  ('map_by_another_route',), False),
    'map_level_not_the_shocks': ('Map made at another level than the shock', 'keep',
                                 ('map_by_another_route',), False),
    'map_on_pyroshock': ('Pyroshock taken through a map', 'keep', ('add_gauges',), False),
    'lines_outside_mapped_band': ('Lines outside the mapped band', 'keep', (), False),
    'tone_off_the_axes': ('Tone strongest off the test axes', 'keep', (), False),
    'tone_not_mapped': ('Tone not taken to the component', 'keep', ('map_by_another_route',), False),
    # one axis of a component's interface (`core.single_axis`), each with its `details['sheet']`:
    # what is left out is described, and no amount of it is said to be small
    'axis_way': ('Axis taken one way', 'keep', (), False),
    'rotations_left_out': ('Rotations left out of a single axis', 'keep', (), False),
    'axes_run_apart': ('Axes run one at a time', 'keep', (), False),
    'axes_not_together': ('Motion of the axes together left out', 'keep', (), False),
    'interface_not_rigid': ('Motion no fixture gives', 'keep', (), False),
    'axis_tests_not_predicted': ('Response to the tests not computed', 'keep', (), False),
    'cross_axis_of_test': ('Motion along the other axes', 'keep', (), False),
    # a component's test through the component on its fixture, beside the field at its points
    'component_test_apart': ('Component test misses or exceeds the field at a response point', 'keep',
                             ('change_levels',), False),
    'mass_loading_corrected': ('Corrected for a load by a model', 'keep', (), False),
    'shape_fills_notch': ('Shape fills a notch the component makes', 'keep', ('hold_response',), False),
    'coherence_from_map': ('Coherence set by the map, not the data', 'keep',
                           ('fewer_controls', 'drop_cross_terms'), False),
    # a spectrum in octave bands, and a level carried past the data
    'end_bands_left_out': ('End bands left out', 'keep', (), False),
    'end_bands_not_known': ('End bands not checked', 'keep', (), False),
    'under_stated_lowest': ('Lines under the lowest frequency stated', 'keep', ('state_band',),
                            False),
    'ends_held': ('End levels held past the data', 'keep', (), False),
    # tailoring to a measured model of the article (`core.tailoring`)
    'model_not_current': ('Article model not current', 'review', ('keep',), True),
    'model_band': ('Lines the article model does not hold', 'review', ('keep',), True),
    'outside_policy': ('Tailored outside the policy', 'review', ('keep',), True),
    'over_station': ('Over a station limit', 'use_another_station', ('keep',), False),
    'over_response': ('Response over its limit', 'keep', (), False),
    # a seed for several shakers: what the specification leaves open (`io.seeds`)
    'phase_open': ('Phase between channels not specified', 'keep', (), False),
    'limit_not_held': ('Limit the test does not hold', 'keep', (), False),
    'alarm_at_abort': ('Alarm no narrower than the abort', 'keep', (), False),
    'coherence_open': ('Coherence between channels not specified', 'keep', (), False),
    # a pulse read for its damage (`core.mission`)
    'rest_level_not_found': ('Rest level not found in the record', 'keep', (), False),
    'ends_while_ringing': ('Record ends while the response is still ringing', 'keep', (), False),
}


def severity_of(kind: str, person_only: bool) -> str:
    """How much a finding matters when its check does not say: what
    `SEVERITY_OF` has for its kind, else that it blocks an issue when only a
    person can settle it, and needs a look when a default action does."""
    return SEVERITY_OF.get(kind, 'blocks' if person_only else 'look')


def first_few(names: Sequence[str], what: str = 'channels') -> str:
    """Names as a finding about many of them says them: every one up to `NAMED` and one, else the
    count, the first few and how many more."""
    said = few_said(names, NAMED)
    return said if len(names) <= NAMED + 1 else f'{len(names)} {what}: {said}'


def plain(value: Any) -> Any:
    """`value` as JSON holds it: no numpy, no tuple, and None for a
    number that is not finite."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [plain(v) for v in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


class FindingName(str):
    """What a finding is accepted by, in words, with what it is of: its `key`, the kind and the
    numbers and names it is about, which no wording is in. An acceptance is of a finding by the
    key, so words that change leave it standing (`core.derivation.accepts`). `former` is what it
    was called before findings had keys, for an acceptance recorded then."""

    __slots__ = ('former', 'key')

    def __new__(cls, words: str, key: str = '', former: str = '') -> Self:
        made = super().__new__(cls, words)
        made.key, made.former = key, former
        return made

    def __reduce__(self) -> Any:
        return type(self), (str(self), self.key, self.former)


def key_of(kind: str, *about: Any) -> str:
    """The key of a finding (`FindingName`): its kind and what it is about, a number to the four
    figures a finding says. A mapping is its values by name."""
    def said(each: Any) -> str:
        if isinstance(each, Mapping):
            return ','.join(f'{name}={said(each[name])}' for name in sorted(each))
        if isinstance(each, (tuple, list)):
            return ','.join(map(said, each))
        return f'{each:.4g}' if isinstance(each, (int, float)) else str(each)
    return ' | '.join((kind, *('' if each is None else said(each) for each in about)))


def _in_base(value: float | None, unit: str) -> float | None:
    """A size in the base unit of its own, so that no unit it is shown in tells two apart; as it
    is in one that has none, such as dB or a count."""
    if value is None:
        return None
    try:
        scale, offset = si_transform(unit)
    except UnitError:
        return float(value)
    return float(value) * scale + offset


#: the units that are counts of things
COUNTS = frozenset({'samples', 'frames', 'averages', 'lines', 'units'})
#: the kinds whose band a person types the ends of, to stay beside it
STAYED_BESIDE = frozenset({'curve_with_hole'})


def sized(value: float, unit: str | None = None) -> str:
    """A number as a finding gives it: `ranges.digits`, and a count of things whole, with its
    thousands set apart: *10,010*."""
    return f'{round(value):,}' if unit in COUNTS and float(value).is_integer() else digits(value)


#: a size with its unit and, further on, what it is held against with none
_AGAINST = re.compile(r'(: (?:[^:,]+, )?-?[\d.,]*\d(?:e[-+]?\d+)? (?P<unit>dB|Hz|s|ms|%|g|kg|N|m|mm|V|lbf|'
                      r'[A-Za-z]+(?:\*\*2|²)?/\S+) .*?, against -?[\d.,]*\d(?:e[-+]?\d+)?)'
                      r'(?![\d]|[.,]\d| (?P=unit))')


def with_unit(name: str) -> str:
    """The name a finding was accepted by as a person reads it, where the finding itself is gone:
    with the unit of what it is held against, which a name leaves out (`SpecifyFinding.shown`)."""
    return _AGAINST.sub(r'\1 \g<unit>', name, count=1)


def _of_one(measure: str) -> str:
    """What is counted, "records, the effective count of 4", as one of them is: "record, ..."."""
    return re.sub(r'^(record|channel|event|source|shock|tone|step|breakpoint)s\b', r'\1', measure)


@dataclass(frozen=True)
class SpecifyFinding:
    """One thing a check found, as plain data. The module text says what
    each part means.

    Attributes
    ----------
    kind : str
        One of `KINDS`.
    record : int
        Which record of those checked, counting from 0.
    record_name : str
        What the record is called.
    channel : int or None
        Which channel of the record; None for the record as a whole.
    channel_name : str
        What the channel is called.
    times : tuple of (float, float)
        Where in time, (start, stop) in seconds on the record's clock.
        At most `MOST_LISTED`; `details` then holds the count.
    bands : tuple of (float, float)
        Where in frequency, (low, high) in Hz.
    measured : float or None
        The size of it.
    unit : str
        Its unit, '' for a number without one.
    measure : str
        What `measured` is, in words that follow the unit.
    limit : float or None
        What it was held against, in `unit`.
    effect : str
        What it would do to the result, in a sentence.
    default_action : str
        What to do unless told otherwise, one of `ACTIONS`.
    actions : tuple of str
        The others allowed.
    person_only : bool
        Whether no default action settles it, so a person must choose.
    details : dict
        Further numbers, by name. Its `facts` are what the finding rests on
        beside its size and its place, in base units, by name: a finding
        whose effect says a number, a choice or a name has it there too, for
        `key` reads no words. Where `channel_name` is words and not the names
        of channels, the names are the fact `channels`.
    severity : str
        One of `SEVERITIES`; `severity_of` when not given.
    """

    kind: str
    record: int = 0
    record_name: str = ''
    channel: int | None = None
    channel_name: str = ''
    times: tuple[tuple[float, float], ...] = ()
    bands: tuple[tuple[float, float], ...] = ()
    measured: float | None = None
    unit: str = ''
    measure: str = ''
    limit: float | None = None
    effect: str = ''
    default_action: str = ''
    actions: tuple[str, ...] = ()
    person_only: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    severity: str = ''

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f'unknown kind of finding {self.kind!r}')
        for action in (self.default_action, *self.actions):
            if action not in ACTIONS:
                raise ValueError(f'unknown action {action!r}')
        if self.default_action in self.actions:
            raise ValueError(f'{self.default_action!r} is the default and '
                             'is listed again among the other actions')
        if self.default_action == 'review' and not self.person_only:
            raise ValueError('a finding left for review is one only a '
                             'person can settle')
        if not self.severity:
            object.__setattr__(self, 'severity', severity_of(self.kind, self.person_only))
        if self.severity not in SEVERITIES:
            raise ValueError(f'a finding is one of {", ".join(SEVERITIES)}, '
                             f'not {self.severity!r}')

    @classmethod
    def of(cls, kind: str, **given: Any) -> SpecifyFinding:
        """A finding with its kind's own actions, unless `given`. A default
        given alone leaves the kind's other actions on offer. `facts` are kept
        in its details."""
        if kind not in KINDS:
            raise ValueError(f'unknown kind of finding {kind!r}')
        _title, default, others, person = KINDS[kind]
        chosen = given.setdefault('default_action', default)
        given.setdefault('actions', tuple(
            a for a in (default, *others) if a != chosen))
        given.setdefault('person_only', person)
        facts = given.pop('facts', None)
        given['details'] = plain({**given.get('details', {}), **({'facts': facts} if facts else {})})
        return cls(kind, **given)

    def read_together(self, hashes: Iterable[str]) -> SpecifyFinding:
        """The finding with the content of all a step read among its facts, in no order, where it is
        of all of it (`OF_EVERY_RECORD`): another record in the set, or one fewer, makes it another
        finding."""
        if self.kind not in OF_EVERY_RECORD:
            return self
        facts = {**(self.details.get('facts') or {}), 'read': sorted(hashes)}
        return replace(self, details={**self.details, 'facts': facts})

    @property
    def title(self) -> str:
        """The kind, in words."""
        return TITLE_OF.get((self.kind, self.details.get('fill')), KINDS[self.kind][0])

    @property
    def _amount(self) -> str:
        """The finding without its effect: what, on what, and how much."""
        where = ', '.join(x for x in (self.record_name, self.channel_name) if x)
        said = f'{self.title}{f" ({where})" if where else ""}'
        if self.measured is not None:
            # what the size stands for, in words a person acts on, where the finding has them
            said += ': ' + (f'{first}, ' if (first := self.details.get('in_short')) else '')
            said += ' '.join(x for x in (
                self._sized(self.measured), pretty_unit(self.unit or ''),
                _of_one(self.measure) if self.measured == 1.0 else self.measure) if x)
            if self.limit is not None:
                said += f', against {self._sized(self.limit)}'
        return said

    def _sized(self, value: float) -> str:
        """A size of it, or what one is held against: a count whole, its thousands set apart."""
        return sized(value, self.unit)

    @property
    def channels(self) -> tuple[int, ...] | None:
        """The channels it is of: its own, or each of those that have the same fact, which
        `details` lists; None for the record as a whole."""
        if self.channel is not None:
            return (self.channel,)
        said = self.details.get('alike')
        return tuple(said) if said else None

    @property
    def times_found(self) -> int:
        """How many times it was found, those past `MOST_LISTED` among them."""
        return int(self.details.get('times_found') or len(self.times))

    @property
    def name(self) -> str:
        """What it is accepted by, on one line: what, where, how much to
        four figures, and its effect when nothing was measured. The same
        check on the same data gives the same name."""
        said = self._amount
        for spans, unit in ((self.times, 's'), (self.bands, 'Hz')):
            if not spans:
                continue
            count = self.times_found if unit == 's' else len(spans)
            more = count - 1
            if unit == 'Hz' and ' Hz' in self.measure:      # the size says where it is already
                said += f', in {more + 1} bands' if more else ''
                continue
            said += ', at ' + few_said([hertz(*each, self.kind in STAYED_BESIDE) if unit == 'Hz' else
                                        f'{low_to_high(*each):.6g} s' for each in spans], 1,
                                       ' and ' if more == 1 else ', ', count)
        if self.measured is None and self.effect:
            said += f': {self.effect.rstrip(".")}'
        return FindingName(' '.join(said.split()), self.key, self._former_name)

    @property
    def key(self) -> str:
        """What it is, without a word of how it is said (`FindingName`): the kind, the record and
        the channel, the size and what it was held against in base units, where, and its
        `facts`. Nothing is read from its words."""
        facts = dict(self.details.get('facts') or {})
        return key_of(self.kind, self.details.get('fill'), self.record_name,
                      facts.pop('channels', self.channel_name or self.channel),
                      _in_base(self.measured, self.unit), _in_base(self.limit, self.unit),
                      # a time to the sample, late in a long record too
                      [*(f'{low:.12g} to {high:.12g}' for low, high in self.times),
                       *(f'{low:.4g} to {high:.4g}' for low, high in self.bands)],
                      facts or None)

    @property
    def _former_amount(self) -> str:
        where = ', '.join(x for x in (self.record_name, self.channel_name) if x)
        said = f'{self.title}{f" ({where})" if where else ""}'
        if self.measured is not None:
            said += ': ' + ' '.join(x for x in (
                f'{self.measured:.4g}', pretty_unit(self.unit or ''), self.measure) if x)
            if self.limit is not None:
                said += f', against {self.limit:.4g}'
        return said

    @property
    def _former_name(self) -> str:
        """`name` as it was worded before acceptances kept a key, never to be changed."""
        said = self._former_amount
        for spans, unit in ((self.times, 's'), (self.bands, 'Hz')):
            if spans:
                low, high = spans[0]
                more = len(spans) - 1
                said += (f', at {low:.6g}' + (f' to {high:.6g}' if high != low else '')
                         + f' {unit}' + (f' and {more} more' if more else ''))
        if self.measured is None and self.effect:
            said += f': {self.effect.rstrip(".")}'
        return ' '.join(said.split())

    @property
    def former(self) -> str:
        """`describe` as it was worded then."""
        said = self._former_amount
        if self.measured is not None:
            if self.unit == 'dB':
                said = said.replace(f': {self.measured:.4g} dB', f': {self.measured:.2f} dB', 1)
            unit = pretty_unit(self.unit or '') or self.measure.partition(' ')[0].strip(',')
            if self.limit is not None and unit:
                against = f', against {self.limit:.4g}'
                if f'{against} {unit}' not in said:
                    said = said.replace(against, f'{against} {unit}', 1)
        return f'{said}. {self.effect}'

    @property
    def against(self) -> str:
        """What it is held against with its unit, for a cell of its own; '' for one held against
        nothing."""
        return '' if self.limit is None else \
            f'{self._sized(self.limit)} {pretty_unit(self.unit or "")}'.rstrip()

    @property
    def shown(self) -> str:
        """Its name as a person reads it, by which it can be accepted too."""
        return self.in_words(self.name)

    def describe(self) -> str:
        """The finding in a line or two: what, where, how much, and what
        it would do."""
        return f'{self.in_words(self._amount)}. {self.effect}'

    def in_words(self, name: str) -> str:
        """`name`, this finding's or one made of it, as it is shown: with the symbol of the unit
        of what it is held against, which the name it is accepted by leaves out, and a size in
        dB to two decimals, as an effect says it. A unit that is words is said once."""
        if self.measured is None:
            return name
        if self.unit == 'dB':
            name = name.replace(f': {self._sized(self.measured)} dB',
                                f': {self.measured:.2f} dB', 1)
        if self.limit is None:
            return name
        unit = pretty_unit(self.unit or '')
        against = f', against {self._sized(self.limit)}'
        # a unit of words is said once, and so is one worded here already
        if not unit or (len(unit) > 3 and unit.replace(' ', '').isalpha()) \
                or f'{against} {unit}' in name:
            return name
        return name.replace(against, f'{against} {unit}', 1)

    def as_dict(self) -> dict[str, Any]:
        """The finding as JSON holds it."""
        return {f.name: plain(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> SpecifyFinding:
        """The finding `as_dict` wrote."""
        values = dict(held)
        for name in ('times', 'bands'):
            values[name] = tuple((float(a), float(b))
                                 for a, b in values.get(name, ()))
        values['actions'] = tuple(values.get('actions', ()))
        return cls(**values)


class Suggestion(NamedTuple):
    """What to do about a list of findings.

    `actions` is the default action of each, in order. `person` holds the
    findings that no default settles.
    """

    actions: tuple[str, ...]
    person: tuple[SpecifyFinding, ...]


def suggest(findings: Sequence[SpecifyFinding]) -> Suggestion:
    """The default action for each finding, and the findings a person
    must choose for."""
    return Suggestion(tuple(f.default_action for f in findings),
                      tuple(f for f in findings if f.person_only))
