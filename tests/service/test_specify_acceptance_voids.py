"""What must void an acceptance, by the kind of finding: every record a finding was computed from,
and every stated number, reason or choice it shows. Each kind is found by a real operation here."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.data import (
    HARDWARE,
    ShockSpecification,
    Specification,
    TimeHistory,
)
from hertzforge.core.derivation import WHY_NOT_ACCEPTED, accepts, open_findings
from hertzforge.core.environment import content_hash
from hertzforge.core.geometry import Geometry
from hertzforge.core.screen_record import screen_of, with_screen
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.shocks import Shock
from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import (
    KINDS,
    OF_EVERY_RECORD,
    SpecifyFinding,
)
from hertzforge.core.time_mask import TimeMask

from . import test_specify_coherence_spread as coherence
from . import test_specify_issue as issue_tests
from . import test_specify_mimo as mimo_tests
from . import test_specify_random as random_tests
from . import test_specify_screen as screens
from . import test_specify_shock_words as words
from . import test_specify_sine as sine_tests
from . import test_specify_tone_phase as phases
from . import test_specify_tones as tone_tests
from .specify_clients import Client
from .specify_states import RECORD, done, flat, life_of, state
from .test_environment_ops import run
from .test_specify_revisions_apart import derived
from .test_specify_time_done_again import checked, lasting

RATE = screens.RATE


#: for each kind, the inputs whose change must open it again though it was accepted: the record it
#: is of, its channel, its size, what that was held against, where, and each fact the step gave with
#: it. `read` is the content of every record the step read. A kind with no list fails.
VOIDS = {
    'gap': 'record measured times',
    'map_check_failed': 'record channel measured limit bands checked_with',
    'map_checked_on_own_data': 'record checked_with',
    'map_chosen_on_check': 'record checked_with',
    'rigid_band_past': 'record measured limit bands',
    'rigid_band_not_judged': 'record bands',
    'rigid_reach_past_studied': 'record measured limit bands',
    'modal_band_not_checked': 'record bands status',
    'rests_on_level_alone': 'record bands route',
    'band_with_no_route': 'record bands',
    'band_cut_to_data': 'record bands asked holds',
    'history_stops_below_band': 'record measured limit bands from stops_at',
    'history_starts_above_band': 'record measured bands routes',
    'map_level_not_the_shocks': 'record bands of',
    'map_on_pyroshock': 'record',
    'lines_outside_mapped_band': 'record bands mapped',
    'tone_off_the_axes': 'record measured limit tones points',
    'tone_not_mapped': 'record bands tones',
    'rests_on_frf_map': 'record bands route frfs',
    'frf_map_stretched': 'record bands route frfs',
    'lab_gauges_stand_in': 'record bands lab',
    'lab_gauges_one_matrix': 'record bands lab',
    'lab_gauges_difference': 'record channel measured limit bands lab',
    'response_only_map': 'record bands route frfs',
    'field_outside_map': 'record measured limit bands route frfs',
    'field_share': 'record measured limit bands route frfs',
    'field_share_not_judged': 'record bands route frfs',
    'axis_way': 'record bands axis way points',
    'rotations_left_out': 'record measured bands by_band',
    'axes_run_apart': 'record measured bands by_band',
    'axes_not_together': 'record measured bands of',
    'interface_not_rigid': 'record measured bands by_band',
    'axis_tests_not_predicted': 'record bands',
    'cross_axis_of_test': 'record measured limit bands axis state',
    'expansion_not_allowed_for': 'record measured limit bands allowance',
    'component_test_apart': ('record channel measured limit bands tests field frfs service_seconds '
                             'test_seconds exponent'),
    'mass_loading_corrected': 'record bands component item structure axis most_lowered_db most_raised_db',
    'shape_fills_notch': 'record measured limit resonances known_from',
    'coherence_from_map': 'record bands map records controls motions',
    'component_differs': 'record map_with field_with rests_on',
    'component_loads_mount': 'record in_place records mass_kg stand_in_kg',
    'map_level_differs': 'record measured limit bands checked_with field',
    'outside_lab_band': 'record bands lab_test',
    'map_not_at_component': 'record bands checked_with',
    'routes_disagree': 'record channel measured limit bands routes',
    'time_order': 'record error',
    'missing': 'record channel measured times',
    'flat': 'record channel measured limit times',
    'empty': 'record channel',
    'dead': 'record channel measured times',
    'level_outlier': 'record channel measured limit',
    'clipped': 'record channel measured limit times',
    'near_range': 'record channel measured limit times',
    'beyond_range': 'record channel measured limit times',
    'spike': 'record channel measured limit times',
    'offset': 'record channel measured limit',
    'trend': 'record channel measured limit bands',
    'kurtosis': 'record channel measured limit times',
    'unsteady': 'record channel measured limit times pieces rises significance tests',
    'noise_floor': 'record channel measured limit bands lines',
    'few_averages': 'record measured limit equivalent_frames frames_filled short_gaps',
    'skew': (
        'record channel measured limit bands drift_unknown from_responses'),
    'drift': 'record channel measured limit against from_responses',
    'skew_not_determined': 'record channel against from_responses why',
    'drift_not_determined': 'record channel against from_responses why',
    'gaps_filled': (
        'record channel measured bands compared_hz gaps largest_at_hz largest_db longest_s'),
    'losses_follow_level': (
        'record channel channels measured limit every_channel_at_once '
        'louder_db share_left_out'),
    'not_screened': 'record samples',
    'cannot_be_screened': 'record',
    'not_listed': 'record',
    'copy_left_out': 'record copy_of',
    'not_checked': 'record channel check samples seconds whole',
    'gap_in_pulse': 'record channel measured times can_be_filled',
    'flat_top': 'record channel measured times range_stated',
    'zero_shift': 'record channel measured times drifting known_change offset share_of_peak',
    'ends_ringing': 'record channel measured times swings_about',
    'net_velocity': 'record channel measured times share_of_peak',
    'polarity': 'record channel measured limit bands at_hz lines positive_over',
    'no_noise_reference': 'record channel measured times',
    'event_cut': 'record channel measured times',
    'event_long': 'record channel measured limit times',
    'event_fills': 'record channel measured times',
    'event_short': 'record measured limit times bands',
    'limit_band_cut': 'record bands why read',
    'written_elsewhere': 'record written of read',
    'under_shock_floor': 'record channel measured bands lines read',
    'event_not_marked': 'record channel measured times against',
    'background_unsteady': 'record channel measured limit times',
    'pseudo_velocity': 'record channel measured limit bands at_hz',
    'timing_open': 'record channel channels',
    'tones_undecided': 'record bands read suggested',
    'tones_assumed': 'record bands read assumed',
    'floor_unbalanced': 'record channel measured limit',
    'reference_scaled': 'record measured limit why',
    'extreme_response_over_service': 'record measured limit bands at_hz event read read_from_s',
    'peak_acceleration': 'record channel measured limit times',
    'peak_velocity': 'record channel measured limit times',
    'peak_displacement': 'record channel measured limit times',
    'peak_force': 'channel measured limit',
    'peak_drive': 'channel measured limit bands',
    'target_missed': 'channel measured',
    'notched': 'channel measured bands below_tolerance',
    'not_synthesized': 'rate rating',
    'cannot_check': 'channel what',
    'few_records': 'record measured limit confidence coverage read records statistic',
    'tolerance_interval_wanted': 'record measured limit read sigma_db',
    'profile_overshoot': (
        'record channel measured limit bands against_its_tolerance allowed band_rule '
        'breakpoints by_points held_by mean_db mean_wanted_db most_db needed'),
    'profile_under_limit': 'record channel measured bands',
    'under_to_keep_rms': 'record measured bands band_rule deepest_db margin_db',
    'profile_ends_short': 'record channel measured bands limit_hz profile_hz',
    'level_from_floor': 'record channel measured bands floor share',
    'floor_beyond_profile': 'record bands',
    'profile_slope': 'record channel measured limit bands floor_ends slopes',
    'event_held_out': 'record measured limit read_from',
    'test_over_caps': 'record measured limit bands on_asd read service',
    'damage_under_target': 'record measured limit bands between low_at past_ends read',
    'level_below_service': 'record measured limit read',
    'margins_stacked': 'record margins',
    'order_not_documents': 'record document_order margin order',
    'terms_not_applied': 'record channel channels by uncertainty_db weight',
    'agent_raised': 'record measured bands steps',
    'levels_not_compared': 'record made why steps',
    'sine_notched': 'record channel channels notches why',
    'sweeps_not_stated': 'record',
    'sine_tolerance_not_stated': 'record not_stated',
    'sweep_not_followed': 'record channel measured limit',
    'sweep_past_its_end': 'record channel bands band_hz least_share',
    'sweep_under_noise': 'record channel bands band_hz least_share',
    'several_sweeps': 'record channel others read',
    'curve_short_of_band': 'record channel measured bands covers_hz of_hz',
    'curve_with_hole': 'record channel bands limit_hz missing_hz',
    'channels_as_one': 'channel channels read',
    'points_as_records': 'record channel measured channels records read',
    'notch_not_judged': 'record channel bands steps_hz unjudged_hz',
    'masked_not_read': 'record channel bands missing_hz',
    'mostly_masked': 'record channel measured limit share_masked',
    'sweep_reach': 'record bands highest_q law rate share',
    'sweep_too_fast': 'record measured limit bands article_q from_hz law rate',
    'frequency_not_held': 'record measured limit band_hz law off_hz percent rate',
    'margin_below_zero': 'record measured limit',
    'cross_terms_repaired': (
        'record channel channels measured bands after how lines read worst_eigenvalue'),
    'pair_zeroed': 'record channel channels measured lines read',
    'cap_held': 'record channel channels measured levels read rule',
    'cap_lifted': 'record channel channels measured limit over_db read why',
    'sum_not_held': 'record channel channels measured hold_db over_db lines_db read',
    'sum_held': 'record channel channels measured hold_db over_db lines_db read',
    'average_low_in_damage': 'record channel channels measured limit event read size',
    'sum_high_in_damage': 'record channel measured limit read size',
    'coherence_disagrees': 'record channel channels measured limit bands event read size',
    'tone_phase_assumed': 'record measured limit controls of read tones',
    'tone_level_shared': 'record measured controls read tones',
    'fewer_units': 'record measured limit read units',
    'levels_out_of_reach': 'record channel measured limit bands fill read size',
    'low_level_unusable': 'record measured limit bands fill read size',
    'rigid_fit': 'record channel measured limit bands read size',
    'rigid_fit_unchecked': 'record read size',
    'gauge_unchecked': 'record channel measured limit read size',
    'motions_poorly_resolved': 'record channel measured limit read size',
    'motions_unresolved': 'record channel read size',
    'limit_in_side_file': 'record channel read',
    'limits_refused_by_controller': 'record channel measured limit read size',
    'transformation_reader': 'record read',
    'model_band_failed': (
        'record measured limit bands accepted gauge not_checked over_allowed read'),
    'model_band_in_part': (
        'record measured limit bands accepted gauge not_checked over_allowed read'),
    'model_band_unchecked': 'record bands accepted gauge not_checked over_allowed read',
    'fit_poorly_conditioned': (
        'record channel measured limit bands allowed_db gauge_error read regularized'),
    'gain_not_judged': 'record channel read',
    'derived_before_mapping': 'record',
    'rests_on_mapping': 'record',
    'averages_inherited': 'record measured',
    'end_bands_left_out': 'record bands covered',
    'end_bands_not_known': 'record bands',
    'ends_held': 'record bands ends octaves',
    'model_not_current': 'record check verdict',
    'model_band': 'record bands written',
    'outside_policy': 'record change_db coherence most notches phase_deg read shares',
    'over_station': 'record channel measured limit',
    'over_response': 'record channel measured limit',
    'phase_open': 'channel parts',
    'limit_not_held': 'channel abort_db',
    'alarm_at_abort': 'bands channel places',
    'coherence_open': 'channel parts',
    'rest_level_not_found': 'record low_by',
    'ends_while_ringing': 'record measured limit bands',
    'under_stated_lowest': 'record measured limit bands lines records',
    'waveform_outside_band': 'channel error_pct gate_pct band_hz',
    'level_conditioned': 'record channel measured limit peak_before peak_after rms_before rms_after',
    'ends_not_at_rest': 'record channel channels measured limit shares',
    'levels_at_noise': 'record channel channels measured limit bands',
    'shock_record_too_long': (
        'record channel channels measured limit bands bands_per_octave held_from_hz highest_hz '
        'longest_record lowest_hz rate_hz'),
}

#: tests that make a real step find each kind with each of those inputs, by module
STEPS = {
    'test_specify_axis_histories': (
        'test_what_the_axes_did_together_is_told_with_its_size',
    ),
    'test_seed_says_before_it_is_taken': (
        'test_every_module_that_takes_bands_says_it',
    ),
    'test_seed_accepted_as_filled': (
        'test_a_spectrum_no_record_holds_is_said_before_the_seed_is_taken',
    ),
    'test_seeds': (
        'test_the_seeded_setup_is_a_configure_request[mimo_mixed]',
    ),
    'test_specify_one_sided_shock': (
        'test_a_line_with_less_than_a_period_in_the_event_is_a_finding',
        'test_a_limit_a_table_cuts_short_says_so[20.0-True]',
        'test_records_cut_to_their_shock_are_marked_by_the_rule',
    ),
    'test_specify_acceptance_voids': (
        'test_a_check_finds_a_control_its_drives_do_not_bring_to_the_level',
        'test_a_model_is_said_not_to_be_checked_in_a_band_where_nothing_predicts_a_gauge',
        'test_a_screen_finds_it[drift--]',
        'test_a_screen_finds_it[empty--]',
        'test_a_screen_finds_it[level_outlier--]',
        'test_a_screen_finds_it[skew--0]',
        'test_a_screen_finds_it[skew--1]',
        'test_a_screen_finds_it[skew--2]',
        'test_a_screen_finds_it[skew_not_determined--0]',
        'test_a_screen_finds_it[skew_not_determined--1]',
        'test_a_screen_finds_it[trend--]',
        'test_a_search_finds_an_event_longer_than_a_shock',
        'test_a_shock_cut_while_it_rings_is_found_by_the_screen_of_shocks',
    ),
    'test_specify_component_map': (
        'test_a_span_no_band_takes_is_a_row_of_the_map_and_is_said_of_what_it_made',
    ),
    'test_specify_frf_map': (
        'test_nothing_is_given_past_the_lines_and_the_band_that_meets_it_takes_them',
        'test_with_fewer_gauges_than_forces_the_map_is_made_and_says_what_it_is_stretched_by',
        'test_a_low_share_is_a_look_and_a_high_one_a_note_that_proves_nothing',
        'test_with_no_gauge_to_spare_the_share_is_not_judged',
        'test_a_map_from_the_responses_alone_says_what_it_is_and_what_it_holds_for',
    ),
    'test_specify_lab_gauges': (
        'test_a_record_unlike_the_lab_test_is_a_known_difference_with_what_was_measured',
    ),
    'test_specify_map_check': (
        'test_what_a_check_found_goes_with_the_map_and_stops_nothing',
        'test_what_the_use_of_a_map_rests_on_is_in_the_step',
    ),
    'test_specify_map_routes': (
        'test_two_routes_that_disagree_are_named_with_their_band',
    ),
    'test_specify_map_suggested': (
        'test_a_level_taken_alone_has_its_mark_and_its_note',
    ),
    'test_replication_records': (
        'test_a_reference_says_what_its_filters_did_to_the_peak_and_the_rms',
    ),
    'test_seeds_shakers': (
        'test_a_waveform_with_content_twr_takes_out_says_so_with_the_error_it_leaves',
    ),
    'test_specify_what_the_records_are': (
        'test_levels_written_at_a_dof_the_records_are_not_of_are_a_finding[1X+-True]',
    ),
    'test_specify_allowance': (
        'test_an_error_nobody_allowed_for_is_said_once_with_its_numbers',
    ),
    'test_specify_component_test': (
        'test_what_the_tests_do_is_known_once_it_is_compared_in_every_axis_they_are_of',
    ),
    'test_specify_mass_loading': (
        'test_a_mass_on_an_equal_mass_falls_to_a_quarter',
    ),
    'test_specify_component_reference': (
        'test_twelve_controls_through_a_rigid_map_have_six_independent_motions',
        'test_a_profile_over_a_notch_at_a_typed_resonance_is_said_with_its_size',
    ),
    'test_specify_configuration': (
        'test_a_band_past_the_lab_tests_own_is_named',
        'test_a_lab_test_run_at_another_level_is_a_known_difference_with_the_size_of_it',
        'test_a_map_nothing_checked_at_the_component_says_so_until_a_test_does',
        ('test_data_taken_without_the_component_says_what_was_there'
         '[mass_simulator-3.0-2.0-its mass was 3 kg, against 2 kg of the component]'),
        'test_the_same_in_both_is_no_finding_and_two_that_differ_are_a_known_difference',
    ),
    'test_specify_agents': (
        'test_a_revision_outside_its_policy_fails',
        'test_no_route_of_an_agent_clears_a_blocking_finding',
    ),
    'test_specify_banded_area': (
        'test_a_specification_derived_in_one_step_says_the_same[conserve]',
    ),
    'test_specify_blank_params': (
        'test_the_request_is_taken_with_nothing_blank[shape_sine]',
    ),
    'test_specify_combining_events': (
        'test_an_average_and_one_event_state_no_excess',
    ),
    'test_specify_copies': (
        'test_a_marked_record_counts_once[duplicated]',
    ),
    'test_specify_drawn': (
        'test_each_view_is_one_the_schema_has[check_feasibility]',
    ),
    'test_specify_expanded': (
        'test_all_that_a_derivation_makes_of_one_rests_on_it_too',
    ),
    'test_specify_fill': (
        'test_a_drift_that_was_rejected_is_not_applied_and_the_step_says_so',
        'test_a_wide_line_is_a_finding_on_the_step_and_screening_afresh_clears_it',
        'test_losses_that_took_the_loud_part_are_a_finding',
        'test_single_samples_lost_everywhere_are_filled_and_the_share_is_a_finding',
    ),
    'test_specify_flow': (
        'test_a_mission_goes_on_from_what_was_reduced_and_names_the_tracks',
    ),
    'test_specify_issue': (
        'test_drives_and_notches_are_read_where_an_frf_is_given',
        'test_each_kind_is_held_to_every_limit[shock]',
    ),
    'test_specify_map_history': (
        'test_a_shock_through_a_map_whose_low_band_is_a_level_says_what_it_lost',
    ),
    'test_specify_map_shock': (
        'test_the_lines_of_a_shock_response_past_the_mapped_band_are_named',
        'test_a_pyroshock_through_a_map_is_a_look_however_it_was_marked',
    ),
    'test_specify_map_tones': (
        'test_equal_tones_in_phase_in_three_axes_are_strongest_between_them',
        'test_a_tone_in_a_band_that_is_a_level_is_left_out_and_the_others_go_on',
    ),
    'test_specify_mimo': (
        ('test_lines_at_the_noise_of_the_record_are_a_look_until_the_band_leaves_them_out'
         '[project.derive_reference_matrix]'),
        'test_a_band_checked_in_part_is_used_only_as_accepted',
        'test_a_buzz_test_with_lines_it_cannot_use_is_a_look',
        'test_a_failed_band_names_its_gauge_and_how_far_it_missed',
        'test_a_gauge_nothing_checks_and_motions_not_resolved_are_findings',
        'test_a_part_that_bends_is_a_finding',
        'test_a_poorly_resolved_motion_is_specified_only_as_accepted',
        'test_a_rotation_alone_has_no_gain_and_takes_no_zone_level',
        'test_a_sum_far_over_the_events_damage_is_a_look',
        'test_a_hold_is_the_figure_a_person_entered_and_the_sheet_says_so[1.5]',
        'test_both_marks_survive_both_orders',
        'test_held_to_the_cap_until_a_person_lifts_it_with_a_reason',
        'test_levels_independent_drives_cannot_give_are_reported',
        'test_limits_on_sensors_that_do_not_resolve_six_motions_will_be_refused',
        'test_records_of_fewer_units_than_records_need_a_look[project.derive_limit_rebuild-rule0]',
        'test_six_sensors_cannot_check_themselves',
        'test_the_condition_of_the_fit_is_always_recorded_and_found_where_it_is_large',
    ),
    'test_specify_levels_compared': (
        'test_what_cannot_be_compared_is_said_and_goes_through',
    ),
    'test_specify_mission': (
        'test_a_level_at_rest_is_asked_for_where_the_record_does_not_show_it[project.life_damage]',
        'test_a_level_over_the_caps_waits_for_an_acceptance_by_name',
        'test_a_margin_below_zero_waits_for_a_person',
        'test_margins_of_two_documents_met_in_one_life_are_found',
        'test_the_extended_spectrum_is_held_to_the_caps_too',
    ),
    'test_specify_mostly_masked': (
        'test_a_shock_window_with_nothing_left_says_so',
        'test_a_sweep_that_is_mostly_masked_says_so',
    ),
    'test_specify_notch_kept': (
        'test_levels_a_person_lowered_and_an_agent_raised_are_a_finding',
    ),
    'test_specify_random': (
        'test_a_deviation_stated_for_many_records_is_noted[15-3.0-said1]',
        'test_a_floor_past_the_profile_and_one_after_a_margin_are_said',
        'test_a_profile_cut_short_is_not_said_to_be_below_its_limit',
        'test_a_step_recorded_with_no_order_replays_as_it_was',
        'test_an_edit_after_a_floor_is_still_held_to_the_limit',
    ),
    'test_specify_refused_whole': (
        'test_a_refused_one_changes_nothing_and_an_accepted_one_can_be_saved[damage_test]',
    ),
    'test_specify_renames': (
        'test_what_a_person_accepted_of_an_event_follows_it',
    ),
    'test_specify_review_fixes': (
        'test_a_replication_does_not_drop_an_adder_in_silence',
        'test_a_sum_of_damage_has_no_place_for_a_weight',
    ),
    'test_specify_screen': (
        'test_a_record_whose_times_cannot_be_read_is_left_out_and_said',
        'test_a_short_gap_beside_a_clipped_run_stays_masked',
    ),
    'test_specify_shock': (
        'test_a_limit_over_the_points_of_each_record_says_how_many_records_it_is_and_their_k',
        'test_a_shift_and_a_held_velocity_and_a_one_sided_pulse_are_found',
        'test_each_fault_is_a_finding_with_its_size_and_its_actions[_loud-given7-noise_floor]',
        'test_undoing_it_gives_the_marks_it_replaced_back',
    ),
    'test_specify_shock_shape': (
        'test_a_limit_for_each_channel_is_shaped_into_a_line_for_each_control',
    ),
    'test_specify_stated_band': (
        'test_a_lower_frequency_typed_is_taken_and_its_lines_are_said[project.combine_sources]',
    ),
    'test_specify_sine': (
        'test_a_frequency_tolerance_is_held_against_the_control_tick[given1-0.00433-False]',
        'test_a_notch_says_where_the_response_is_not_judged',
        'test_a_second_sweep_in_the_record_is_found_and_said_until_one_is_chosen[up]',
        'test_a_source_short_of_the_band_and_one_with_a_hole_are_findings',
        'test_a_stated_q_passes_or_is_a_named_finding[30.0-True]',
        'test_a_sweep_read_past_its_end_is_said[0.0]',
        'test_an_end_of_a_sweep_under_the_noise_is_not_called_past_its_end',
        'test_a_sweep_that_is_not_the_records_own_is_a_finding',
        'test_different_channels_in_one_limit_need_a_look',
    ),
    'test_specify_stale_sets': (
        'test_every_object_a_step_reads_is_its_data_or_beside_it',
    ),
    'test_specify_step_facts': (
        'test_ends_held_past_the_data_are_sent_with_their_step',
    ),
    'test_specify_tailor': (
        'test_a_level_over_its_bound_up_or_down_is_not_an_agent_s[bound1]',
        'test_a_model_that_does_not_fit_stops_it_until_a_person_accepts[band]',
        'test_a_model_that_does_not_fit_stops_it_until_a_person_accepts[never]',
        'test_a_share_of_a_limit_over_the_policy_waits_for_a_person',
        'test_cross_terms_outside_the_bounds_need_a_person',
        'test_the_control_set_is_chosen_from_the_gauges_the_policy_names',
        'test_what_the_station_and_a_gauge_cannot_take_is_said',
    ),
    'test_specify_tone_phase': (
        'test_one_level_at_every_control_is_written_only_when_asked_for_and_is_said',
        'test_records_that_disagree_write_it_in_phase_with_a_finding',
    ),
    'test_specify_tones': (
        'test_a_floor_that_does_not_add_up_is_a_finding',
        'test_a_peak_past_the_station_is_a_finding',
        'test_a_scale_needs_its_reason_and_is_a_finding',
        'test_a_tone_all_tests_agree_on_takes_its_class_as_a_stated_assumption',
        'test_a_tone_whose_tests_disagree_waits_for_a_person',
    ),
}


def _lost():
    keep = np.ones(40 * RATE, bool)
    keep[12000:12300] = False
    return screens.history(screens.noise(), keep=keep)


def _changed(change, channels=3, seconds=40):
    def made():
        x = screens.noise(channels, seconds)
        change(x)
        return screens.history(x)
    return made


def _missing(x):
    x[2, 5000:5003] = np.nan


def _held(x):
    x[1, 6000:6400] = x[1, 6000]


def _empty(x):
    x[1] = np.nan


def _loud(x):
    x[0] *= 40.0


def _drifts(x):
    x[0] += np.linspace(-3.0, 3.0, x.shape[1])


def _late():
    x = screens.noise(1, 20)[0]
    return screens.history(np.vstack([x[10:-10], x[5:-15], screens.noise(1, 20)[0][10:-10]]))


def _slower():
    """One signal of many tones, and the same on a clock that loses a millisecond a second."""
    r = np.random.default_rng(4)
    f, phase = r.uniform(5.0, 120.0, 300), r.uniform(0.0, 6.28, 300)
    t = np.arange(60 * RATE) / RATE
    x = np.zeros((2, t.size))
    for each, start in zip(f, phase, strict=True):
        for row, clock in enumerate((1.0, 0.999)):
            x[row] += np.sin(2.0 * np.pi * each * clock * t + start)
    return screens.history(x)


def _gauges_slower():
    return screens.damped_gauges(5e-5)


def _brief():
    x = screens.noise(1, 5)[0]
    return screens.history(np.vstack([x[10:-10], x[5:-15]]))


@pytest.mark.parametrize('kind, made, given', [
    ('gap', _lost, {}), ('missing', _changed(_missing), {}), ('flat', _changed(_held), {}),
    ('empty', _changed(_empty), {}), ('level_outlier', _changed(_loud), {}),
    ('trend', _changed(_drifts), {}), ('skew', _late, {'shared': '1 2'}),
    ('skew', _slower, {'shared': '1 2'}), ('drift', _slower, {'shared': '1Z+, 2Z+'}), ('skew', _brief, {'shared': '1 2'}),
    ('skew_not_determined', screens.damped_gauges, {'shared': '1 2'}),
    ('skew_not_determined', _gauges_slower, {'shared': '1 2'})],
    ids=lambda each: each if isinstance(each, str) else '')
def test_a_screen_finds_it(kind, made, given):
    project = screens.life({'Flight': made()})
    run(project, screens.SCREEN, derivation='Record', **given)
    assert kind in _kinds(project)


def _kinds(project):
    screen = screen_of(project.get('Flight Screened')) or {}
    return {each['kind'] for each in screen.get('findings', ())} | {
        each['kind'] for step in project['Record'].steps for entry in step['quality']
        for each in entry.get('findings', ())}


def _shock(x, rate):
    t = np.arange(x.size) / rate
    return TimeHistory(t, x[None, :], response_dof=['1Z+'], ordinate_dim='acceleration',
                       ordinate_unit='m/s**2')


def _one_long():
    t = np.arange(40960) / 4096
    return _shock(500.0 * np.exp(-0.9 * t) * np.sin(2 * np.pi * 80.0 * t), 4096)


def test_a_search_finds_an_event_longer_than_a_shock():
    record = _one_long()
    record.source = HARDWARE
    project = screens.life({'Drop': record}, kind='shock')
    run(project, 'project.propose_shocks', source='Drop', derivation='Record', accept='listed',
        events='1')
    assert 'event_long' in _kinds(project)


def test_a_shock_cut_while_it_rings_is_found_by_the_screen_of_shocks():
    ring = 100.0 * words.cut_short(8.25)
    record = _shock(ring, words.RATE)
    record.source = HARDWARE
    record.shocks = (Shock(0.0, ring.size / words.RATE),)
    project = screens.life({'Drop': record}, kind='shock')
    run(project, 'project.screen_shocks', source='Drop', per_octave='12', low=25.0,
        high=2000.0, derivation='Record')
    assert 'ends_ringing' in _kinds(project)


def test_a_model_is_said_not_to_be_checked_in_a_band_where_nothing_predicts_a_gauge():
    """Three gauges and four modes: a gauge is predicted where one mode is used, and not where
    three are, so the map stops below that band and its step says why."""
    project = mimo_tests.project.__wrapped__()
    dofs = ['1X+', '2X+', '3X+', '4X+']
    phi = np.array([[1.0, 1.0, 0.0, 0.1], [1.1, 0.0, 1.0, 0.2], [0.9, 0.1, 0.2, 1.0],
                    [1.0, 0.5, 0.5, 0.5]])
    project.add('Four Modes', ShapeSet(np.array([10.0, 50.0, 70.0, 90.0]),
                                        np.full(4, 0.02), dofs, phi.T))
    f = np.arange(5.0, 105.0, 5.0)
    flat = np.ones((f.size, 1, 1)) * np.outer(phi[:3, 0], phi[:3, 0])
    project.add('Three', mimo_tests.psd_of(f, flat, dofs[:3]))
    mimo_tests.made_by(project, mimo_tests.MAP, source='Three', shapes='Four Modes',
                       controls='4X+', bands='5-30, 40-100', rule='factor', factor=1.2,
                       allowed_db=3.0)
    assert 'model_band_unchecked' in mimo_tests.kinds(mimo_tests.last(project))


def test_a_check_finds_a_control_its_drives_do_not_bring_to_the_level():
    """One shaker and two controls wanted independent, which no one drive makes."""
    project = Project()
    one, two = '1Z+', '2Z+'
    project.add('Spec', Specification(
        [10.0, 3000.0], np.array([[4.0, 4.0], [0.0, 0.0], [0.0, 0.0], [4.0, 4.0]]),
        response_dof=[one, one, two, two], reference_dof=[one, two, one, two],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    project.add('Article', issue_tests.article_frf())
    reading, _ = run(project, issue_tests.FEASIBILITY, specification='Spec', frf='Article',
                     drive_limit=1e-3)
    assert 'Drives that do not reach the target' in [row['label'] for row in reading['rows']], \
        reading['rows']


# ---- what voids an acceptance ---------------------------------------------------------------


def _inputs(held):
    details = held.get('details') or {}
    said = {'record': held.get('record_name'), 'fill': details.get('fill'),
            'channel': held.get('channel_name') or held.get('channel') is not None,
            **{each: held.get(each) is not None for each in ('measured', 'limit')},
            **{each: held.get(each) for each in ('times', 'bands')}}
    return {each for each, there in said.items() if there} | set(details.get('facts') or {})


def _other(value):
    """Another value than this one, of its shape."""
    if isinstance(value, bool) or value is None:
        return not value
    if isinstance(value, (int, float)):
        return value * 1.01 + 0.01
    if isinstance(value, str):
        return value + ' other'
    if isinstance(value, dict):
        return {**value, 'other': 1}
    return [*value, value[-1] if value else 1]


def _changed_in(held, what):
    """The finding as held, with one input changed."""
    details = dict(held.get('details') or {})
    facts = dict(details.get('facts') or {})
    out = {**held, 'details': {**details, 'facts': facts}}
    if what in facts:
        facts[what] = _other(facts[what])
    elif what == 'fill':
        details['fill'] = out['details']['fill'] = _other(details['fill'])
    elif what == 'record':
        out['record_name'] = _other(held['record_name'])
    elif what == 'channel':
        out['channel_name'], out['channel'] = 'another', None
        if 'channels' in facts:
            facts['channels'] = _other(facts['channels'])
    elif what in ('times', 'bands'):
        (low, high), *rest = held[what]
        out[what] = [[low, high * 1.01 + 0.01], *rest]
    else:
        out[what] = _other(held[what])
    return SpecifyFinding.from_dict(out)


@pytest.fixture(scope='module')
def found(tmp_path_factory):
    """{kind: the findings real operations made of it}, from the tests `STEPS` names."""
    folder = tmp_path_factory.mktemp('found')
    out = folder / 'found.jsonl'
    root = Path(__file__).parents[2]
    ran = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', '-p', 'no:xdist',
         '-p', 'tests.service.specify_found', f'--basetemp={folder / "ran"}',
         *(f'tests/service/{module}.py::{each}' for module, tests in STEPS.items()
           for each in tests)],
        check=False, cwd=root, capture_output=True, text=True,
        env={**os.environ, 'SPECIFY_FOUND': str(out), 'PYTHONPATH': os.pathsep.join(
            [str(root), *filter(None, [os.environ.get('PYTHONPATH')])])})
    assert ran.returncode == 0, ran.stdout[-3000:] + ran.stderr[-1000:]
    kinds = {}
    for line in out.read_text(encoding='utf-8').splitlines():
        held, _test = json.loads(line)
        kinds.setdefault(held['kind'], []).append(held)
    return kinds


def test_every_kind_names_what_voids_its_acceptance():
    assert set(VOIDS) == set(KINDS)
    for kind in OF_EVERY_RECORD:
        assert 'read' in VOIDS[kind].split(), f'{kind}: every record it was computed from'


def test_an_acceptance_of_what_a_real_step_found_is_void_once_an_input_of_it_changes(found):
    """Every kind, as a real step found it and not as a test wrote it: accepted, and then open again
    for each of its inputs changed alone, and for no other content of the record it is of. The list
    is all the inputs the steps gave, so one that a step starts to give is asked about here."""
    wrong = []
    assert set(KINDS) == set(found)
    for kind, all_held in found.items():
        listed = set(VOIDS[kind].split())
        given = set().union(*map(_inputs, all_held))
        if given != listed:
            wrong.append(f'{kind}: listed and not given {sorted(listed - given)}, '
                         f'given and not listed {sorted(given - listed)}')
        for what in sorted(listed & given):
            held = next(each for each in all_held if what in _inputs(each))
            name = SpecifyFinding.from_dict(held).name
            accepted = {'finding': str(name), 'key': name.key, 'of': ['a' * 64]}
            assert accepts(accepted, name, ['a' * 64])
            assert not accepts(accepted, name, ['b' * 64]), 'the record it is of has changed'
            if accepts(accepted, _changed_in(held, what).name, ['a' * 64]):
                wrong.append(f'{kind}: another {what} and still accepted')
    assert not wrong, '\n'.join(wrong)


# ---- and as the derivation asks for it ------------------------------------------------------


def _held_by(where, held, level=1.0):
    """A derivation with the finding held by a step that read a record, or by the screened record
    itself, which is `level` times as loud."""
    project = life_of(TimeHistory(np.arange(8) / 8.0, level * np.arange(1.0, 9.0)[None],
                                  response_dof=['1Z+'], ordinate_dim='acceleration'))
    held = {**held, 'record_name': 'S1'}
    if where == 'step':
        project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['S1'], [],
                            quality=[{'record': 'S1', 'findings': [held]}])
        return project
    # one that waits, whatever its own default would do
    project['Screened'] = with_screen(project['S1'], {
        'signal': 'random', 'repairs': [], 'mask': TimeMask(np.zeros(8, np.uint8), 8.0).as_dict(),
        'findings': [{**held, 'default_action': 'keep', 'action': '', 'carried': True,
                      'actions': [each for each in held['actions'] if each != 'keep']}]})
    project.append_step('Record', 'screen', 'project.screen_data', {}, {}, ['S1'], ['Screened'])
    return project


def _with_what_was_accepted(project, before):
    """The derivation, with the acceptances of another as they were recorded."""
    project['Record']._acceptances = before['Record'].acceptances
    return project


@pytest.mark.parametrize('where', ['step', 'record'])
def test_every_kind_is_open_again_once_what_it_was_found_in_is_another(found, where):
    """Through the open findings themselves, for every kind there is: accepted as a person does it,
    still accepted in the same record, and open in one of another content; held by a step, open with
    another input too, which is asked of the same names wherever the finding is held."""
    wrong = []
    for kind in KINDS:
        held = found[kind][0]
        project = _held_by(where, held)
        for each in _open(project, kind):
            done(project, 'accept_derivation_finding', finding=str(each), by='A. Person', **RECORD)
        accepted = project['Record'].acceptances
        if len(accepted) != 1:
            wrong.append(f'{kind}: accepted {len(accepted)} times')
            continue
        if not accepted[0].get('of'):
            wrong.append(f'{kind}: accepted of no content')
        if _open(_with_what_was_accepted(_held_by(where, held), project), kind):
            wrong.append(f'{kind}: open in the same content')
        if not _open(_with_what_was_accepted(_held_by(where, held, 2.0), project), kind):
            wrong.append(f'{kind}: another content and still accepted')
        if where == 'record':
            continue
        for what in sorted(_inputs(held) - {'record', 'read'}):
            other = _changed_in(held, what).as_dict()
            if not _open(_with_what_was_accepted(_held_by(where, other), project), kind):
                wrong.append(f'{kind}: another {what} and still accepted')
    assert not wrong, '\n'.join(wrong)


def _louder(project, name, by=1.5):
    changed = copy.deepcopy(project[name])
    changed.ordinate = changed.ordinate * by
    project[name] = changed


def _step(project, operation, reads, makes, stage='combine', params=None):
    project.append_step('Record', stage, operation, params or {},
                        dict.fromkeys(params or {}, 'person'), reads, makes)


def _made(project, operation, reads, name, stage='combine', params=None):
    project[name] = flat(float(len(project)))
    _step(project, operation, reads, [name], stage, params)


def _chain(kind='random'):
    project = life_of(flat(1.0), flat(2.0), kind=kind)
    _made(project, 'project.combine_sources', ['S1'], 'Limit')
    _made(project, 'project.shape_profile', ['Limit'], 'Profile', 'shape')
    return project


def _a_source_gone():
    project = life_of(flat(1.0), flat(2.0))
    del project['S1']
    yield project
    del project['S2']
    yield project


def _a_source_changed():
    project = _chain()
    _louder(project, 'S1')
    yield project
    _louder(project, 'S1')
    yield project


def _a_source_kept_and_read():
    project = life_of(flat(1.0))
    _louder(project, 'S1')
    (each,) = _open(project, 'source_changed')
    done(project, 'accept_derivation_finding', finding=str(each), by='A. Person', **RECORD)
    _made(project, 'project.combine_sources', ['S1'], 'Limit')
    yield project
    _made(project, 'project.shape_profile', ['S1'], 'Profile', 'shape')
    yield project


def _no_origin():
    project = life_of(flat(1.0))
    for level in (3.0, 4.0):
        project['S1'] = flat(level)
        project['S1'].source = ''
        done(project, 'remove_environment_source', environment='Life', event='E', name='S1')
        done(project, 'add_environment_source', environment='Life', event='E', source='S1',
             source_class='field')
        yield project


def _a_link_changed():
    project = life_of(flat(1.0))
    project.add('Bay', Geometry([1], [[0.0, 0.0, 0.0]]))
    project.link('S1', 'Bay')
    _made(project, 'project.combine_sources', ['S1'], 'Limit')
    for x in (1.0, 2.0):
        project['Bay'] = Geometry([1], [[x, 0.0, 0.0]])
        project.link('S1', 'Bay')
        yield project


def _an_event_changed():
    project = life_of(flat(1.0))
    _made(project, 'project.combine_sources', ['S1'], 'Limit')
    for seconds in (90.0, 120.0):
        done(project, 'edit_environment_event', environment='Life', event='E',
             duration_s=seconds)
        yield project


def _changed_by_hand():
    project = _chain()
    for name in ('Next', 'And Next'):
        _louder(project, 'Limit')
        _made(project, 'project.shape_profile', ['Limit'], name, 'shape')
        yield project


def _an_input_taken_out():
    project = _chain()
    done(project, 'remove_derivation_step', step=1, **RECORD)
    yield project
    _made(project, 'project.combine_sources', ['S2'], 'Limit 2', params={'statistic': 'other'})
    _made(project, 'project.shape_profile', ['Limit 2'], 'Profile 2', 'shape')
    done(project, 'remove_derivation_step', step=2, **RECORD)
    yield project


def _terms_no_step_applied():
    project = life_of(flat(1.0))
    _made(project, 'project.combine_sources', ['S1'], 'Limit')
    for decibels in (2.0, 3.0):
        done(project, 'remove_environment_source', environment='Life', event='E', name='S1')
        done(project, 'add_environment_source', environment='Life', event='E', source='S1',
             source_class='field', uncertainty_db=decibels)
        yield project


def _a_revision_since():
    project, _names = state('issued')
    event = {'environment': 'Life', 'event': project['Record'].event}
    for name in ('Record 2', 'Record 3'):
        done(project, 'start_derivation', name=name, revises='Record', **event)
    for name, following in (('Record 3', 'Record 4'), ('Record 4', None)):
        accept_no_check(project)
        done(project, 'issue_derivation', with_open=True, by='A. Person', derivation=name,
             unchanged=True)
        if following:
            done(project, 'start_derivation', name=following, revises=name, **event)
        yield project, 'Record 2'


def _a_notch_undone():
    """A person's notch gone round by a sweep of the profile before it, and then by a louder one."""
    project = sine_tests.service()
    profile, _ = sine_tests.to_profile(project)
    louder = Client(project).do('margin_sine', source=profile, margin_db=3.0, **RECORD).added[0]
    done(project, 'notch_sine', source=profile, how='hand', center_hz=100.0, width_hz=20.0,
         depth_db=6.0, why='Agreed', **RECORD)
    for source in (profile, louder):
        done(project, 'sweep_sine', source=source, rate='2 oct/min', **RECORD)
        yield project


def _a_notch_elsewhere():
    """A person's notch in the derivation of another event from the same data, and then a deeper."""
    from .test_specify_notched_elsewhere import second
    from .test_specify_tailor import WATCHED, agreed, issued, tailored

    project = agreed(issued())
    tailored(project, limits=f'{WATCHED}: 0.05')
    second(project)
    yield project, 'Second'
    tailored(project, limits=f'{WATCHED}: 0.02')
    yield project, 'Second'


def _a_product_gone():
    project = _chain()
    _made(project, 'project.add_margin', ['Profile'], 'With Margin', 'margin_duration')
    del project['Limit']
    yield project
    del project['Profile']
    yield project


def _not_stated(kind, made):
    def scenario():
        project = life_of(flat(1.0), kind=kind)
        for name in ('One', 'Two'):
            project[name] = made()
            _step(project, 'project.combine_sources', ['S1'], [name],
                  params={'statistic': name})
            yield project
    return scenario


def _the_time_changed():
    project = derived(2.0)
    lasting(project, 90.0)
    checked(project)
    for seconds in (180.0, 240.0):
        lasting(project, seconds)
        yield project, 'R'


def _a_mapped_record_changed():
    project, _names = state('map')
    done(project, 'derive_for_component', environment='Life', map='Map', keep=True)
    name = next(each for each in project if project[each].__class__ is project['Record'].__class__
                and each != 'Record')
    for _again in range(2):
        project['Table'].ordinate = project['Table'].ordinate * 2.0
        yield project, name


def _a_table_beside():
    project = life_of(flat(1.0), flat(2.0))
    project['Spec'] = Specification([10.0, 100.0], [1.0, 1.0], response_dof=['1Z+'],
                                    ordinate_dim='acceleration**2/frequency')
    project['Life'].remove_source('E', 'S2')
    _step(project, 'project.combine_sources', ['S1'], ['Spec'])
    project['Life'].add_source('E', 'S2', project['S2'], 'table')     # after the step ran
    yield project
    project['Life']._source('E', 'S2')['weight'] = 2.0
    yield project


#: for each kind of the derivation's own that a person can accept, a project where it is open and
#: the same one after what it was worded from changed, when it must be open again
CHANGES = {
    'source_missing': _a_source_gone, 'source_changed': _a_source_changed,
    'kept_source_read': _a_source_kept_and_read, 'origin_not_stated': _no_origin,
    'input_changed': _a_source_changed, 'link_changed': _a_link_changed,
    'mapped_since': _a_mapped_record_changed, 'life_changed': _an_event_changed, 'changed_outside': _changed_by_hand,
    'input_taken_out': _an_input_taken_out, 'terms_unspent': _terms_no_step_applied,
    'revision_since': _a_revision_since, 'person_set_undone': _a_notch_undone,
    'person_set_elsewhere': _a_notch_elsewhere,
    'product_missing': _a_product_gone, 'source_beside': _a_table_beside,
    'no_test_time': _not_stated('random', lambda: Specification(
        [10.0, 100.0], [1.0, 1.0], response_dof=['1Z+'],
        ordinate_dim='acceleration**2/frequency')),
    'no_check': _not_stated('random', lambda: Specification(
        [10.0, 100.0], [1.0, 1.0], response_dof=['1Z+'],
        ordinate_dim='acceleration**2/frequency')),
    'check_time': _the_time_changed,
    'no_floor': _not_stated('random_and_tones', lambda: SineSweepSpecification(
        [SineTone('Sweep', 0.0, [10.0, 100.0], [[1.0], [1.0]], [LOG], [2.0])],
        ['1Z+'])),
    'no_shock_count': _not_stated('shock', lambda: ShockSpecification(
        [10.0, 100.0], [1.0, 1.0], response_dof=['1Z+'], ordinate_dim='acceleration')),
}


def test_every_kind_of_the_derivation_s_own_has_a_change_to_be_asked_about():
    assert set(CHANGES) == {kind for kind, why in WHY_NOT_ACCEPTED.items() if not why}


@pytest.mark.parametrize('kind', CHANGES)
def test_a_finding_of_the_derivation_itself_is_open_again_once_its_facts_change(kind):
    states = []
    for made in CHANGES[kind]():
        project, name = made if isinstance(made, tuple) else (made, 'Record')
        said = _open(project, kind, name)
        assert said, f'{kind} is not open {"again" if states else "at first"}'
        if not states:
            for each in said:
                done(project, 'accept_derivation_finding', finding=str(each), by='A. Person',
                     derivation=name)
            assert not _open(project, kind, name), f'{kind}: accepted, and open'
        states.append(said)
    assert len(states) == 2


def test_an_acceptance_of_what_is_open_in_a_derivation_this_one_reads_is_of_its_record():
    """Open there, it is asked about here too, and accepting it here is of the same content."""
    skew = SpecifyFinding.of('skew_not_determined', record_name='S1', channel_name='1Z+',
                             effect='How late it is could not be told.')

    def read(level):
        project = _held_by('step', skew.as_dict(), level)
        project['Theirs'] = flat(1.0)
        project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['S1'],
                            ['Theirs'], quality=[{'record': 'S1', 'findings': [skew.as_dict()]}])
        (each,) = _open(project, 'not_screened')
        done(project, 'accept_derivation_finding', finding=str(each), by='A. Person', **RECORD)
        done(project, 'start_derivation', environment='Life', event='E', name='Whole')
        project['Ours'] = flat(2.0)
        project.append_step('Whole', 'combine', 'project.combine_sources', {}, {}, ['Theirs'],
                            ['Ours'])
        return project
    project = read(1.0)
    (each,) = _open(project, 'skew_not_determined', 'Whole')
    done(project, 'accept_derivation_finding', finding=str(each), by='A. Person',
         derivation='Whole')
    assert not _open(project, 'skew_not_determined', 'Whole')
    (held,) = project['Whole'].acceptances
    other = read(2.0)
    other['Whole']._acceptances = [held]
    assert _open(other, 'skew_not_determined', 'Whole')


def test_a_spike_accepted_in_one_record_is_open_again_in_another():
    """Screened, accepted, the file read again with half of it louder, and brought up to date."""
    def record(louder):
        x = np.random.default_rng(1).standard_normal((1, 2048 * 30))
        x[0, 5000] = 30.0
        x[0, 2048 * 15:] *= louder
        return screens.history(x, rate=2048)
    project = life_of(record(1.0), record(1.0))
    done(project, 'screen_data', source='S1', **RECORD)
    (each,) = _open(project, 'spike')
    done(project, 'accept_derivation_finding', finding=str(each), by='A. Person', **RECORD)
    done(project, 'screen_data', source='S1', **RECORD)
    assert not _open(project, 'spike'), 'the same record is the same finding'
    project['S1'] = record(1.5)
    done(project, 'bring_up_to_date', **RECORD)
    assert _open(project, 'spike')


# ---- the same step done again otherwise -----------------------------------------------------


def _open(project, kind, name='Record'):
    record = project[name]
    life = project[record.environment]
    return [each.finding for each in open_findings(project, record, life, life.event(record.event))
            if each.kind == kind and each.accepts]


def _again(project, kind, op, first, then, change=None):
    """Do the step, accept what it finds, do it again otherwise: the finding is open again."""
    run(project, op, derivation='Record', **first)
    said = _open(project, kind)
    assert said, f'{kind} was not found'
    for each in said:
        run(project, 'project.accept_derivation_finding', derivation='Record', finding=str(each),
            by='A. Person', text='It was looked at')
    assert not _open(project, kind)
    run(project, op, derivation='Record', **first)
    assert not _open(project, kind), 'the same step again is the same finding'
    if change is not None:
        change(project)
    run(project, op, derivation='Record', **{**first, **then})
    assert _open(project, kind), f'{kind}: still accepted'


def _apart(p):
    """Its second record nine times as loud and with the same coherence."""
    p['Run 2'] = mimo_tests.psd_of(coherence.F, coherence.coupled(0.9, 0.3) * 9.0,
                                   coherence.THREE)


def _third(p):
    """A third record, between the two in coherence, so they lie as far apart as before."""
    p.add('Run 3', mimo_tests.psd_of(coherence.F, coherence.coupled(0.9, 0.5), coherence.THREE))
    run(p, 'project.add_environment_source', event='Cruise', source='Run 3', source_class='field')


@pytest.mark.parametrize('change, then', [
    (_apart, {}), (_third, {'more': 'Run 2\nRun 3'})], ids=['the_second_replaced', 'a_third_added'])
def test_records_that_disagree_are_looked_at_again_when_any_of_them_changes(change, then):
    first, second = coherence.coupled(0.9, 0.8), coherence.coupled(0.9, 0.3)
    project = coherence.of(first, second)
    _again(project, 'coherence_disagrees', mimo_tests.ANNEX,
           {'source': 'Run 1', 'more': 'Run 2', **mimo_tests.SAME}, then, change)


def test_a_phase_no_record_has_and_one_that_wanders_are_two_findings():
    times = tone_tests.T
    record = phases.flight(2, 50.0)
    y = np.array(record.ordinate)
    y[1] = tone_tests.noise(21) + 3 * np.sin(
        2 * np.pi * 100 * times + 1.4 + np.radians(320 * times / times[-1]))
    project = tone_tests.lived(('Run 1', phases.flight(1, 50.0, second=0.0)),
                               ('Run 2', tone_tests.history(y, dofs=phases.AT)))
    _again(project, 'tone_phase_assumed', 'project.lift_tones',
           {'source': 'Run 1', 'classes': '100: sine', 'dof': phases.BOTH}, {'more': 'Run 2'})


def test_a_scale_accepted_for_one_reason_is_not_accepted_for_another():
    record = screens.history(screens.noise(1, 20))
    project = screens.life({'Flight': record}, kind='replication')
    _again(project, 'reference_scaled', 'project.replication_reference',
           {'source': 'Flight', 'scale': 0.5, 'taper_s': 0.5,
            'scale_reason': 'The station cannot reach it'},
           {'scale_reason': 'To spare the article'})


def test_a_deviation_accepted_at_one_size_is_not_accepted_at_another():
    project = random_tests.project.__wrapped__()
    project.add('Many', random_tests.spectra(1.0, count=16, seed=5))
    _again(project, 'tolerance_interval_wanted', 'project.combine_sources',
           {'source': 'Many', 'statistic': 'P95/50', 'sigma_db': 3.0, 'keep': True},
           {'sigma_db': 6.0})


def test_an_average_low_in_damage_is_looked_at_again_when_the_margin_goes():
    project = mimo_tests.project.__wrapped__()
    mimo_tests.louder(project, 'Run 2', 20.0)
    _again(project, 'average_low_in_damage', mimo_tests.ANNEX,
           {'source': 'Run 1', 'more': 'Run 2', 'exponent': 7.0, 'service_seconds': 60.0,
            'test_seconds': 60.0, 'combine_by': 'annex', 'margin_db': 3.0}, {'margin_db': 0.0})


@pytest.mark.parametrize('kind, first, then', [
    ('sweep_too_fast', {'rate': '1 oct/min', 'article_q': 400.0},
     {'rate': '4 oct/min', 'article_q': 200.0}),
    ('frequency_not_held', {'rate': '2 oct/min', 'frequency_percent': 0.01},
     {'rate': '4 oct/min', 'frequency_percent': 0.02})])
def test_a_sweep_that_comes_to_the_same_number_by_other_terms_is_looked_at_again(
        kind, first, then):
    project = sine_tests.service()
    profile, _views = sine_tests.to_profile(project)
    _again(project, kind, 'project.sweep_sine', {'source': profile, **first}, then)


@pytest.mark.parametrize('kind, then', [
    ('curve_with_hole', (20.0, 200.0)), ('curve_short_of_band', (5.0, 300.0))])
def test_what_a_source_does_not_reach_is_looked_at_again_over_another_band(kind, then):
    project = sine_tests.service()
    sine_tests.one_table(project, 'Whole', [5.0, 500.0], [1.0, 1.0])
    sine_tests.one_table(project, 'Short', [10.0, 40.0, 60.0, 80.0, 200.0],
                         [2.0, 2.0, np.nan, 2.0, 2.0])
    _again(project, kind, 'project.limit_sines',
           {'source': 'Whole', 'more': 'Short', 'statistic': 'envelope', 'band_low': 5.0,
            'band_high': 200.0}, {'band_low': then[0], 'band_high': then[1]})


def test_two_places_seconds_apart_three_hours_into_a_record_are_two_findings():
    project = screens.life({'Flight': screens.history(screens.noise(1, 4))})
    read = [{'name': 'Flight', 'sha256': content_hash(project['Flight'])}]
    early, late = (SpecifyFinding.of(
        'flat_top', record_name='Flight', channel_name='1Z+', times=((at, at + 0.1),),
        measured=5.0, unit='g', effect='It stays at its top.') for at in (12341.2, 12344.1))
    project['Record'].append_step('screen', 'project.screen_data', {}, {}, read, [], quality=[
        {'record': 'Flight', 'findings': [early.as_dict(), late.as_dict()]}])
    first, second = _open(project, 'flat_top')
    assert first.key != second.key
    run(project, 'project.accept_derivation_finding', derivation='Record', finding=str(first),
        by='A. Person', text='It was looked at')
    assert [each.key for each in _open(project, 'flat_top')] == [second.key]
