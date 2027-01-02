"""The levels an agent client of the analysis service works at, and the class of every method
and every operation it may call (docs/agent-seat.md, "The Analysis Service").

People reach the analysis service on its loopback listener, as before, and nothing here applies
to them. An agent client reaches it only on the agent listener (`agent_listener`), at the level
its installed certificate allows (its own ceiling, never above the site's) and, above Observe,
only while it holds the station's seat, at most at the level it holds it at (`seat_lease`).
Each request is checked against the tables below before it runs:

- `METHODS` classes each request method by the lowest level that may call it; `None` marks a
  method only a person may call (a file dialog on the station's screen, deleting a run, taking
  back a person's kept project);
- `OPERATIONS` classes each operation `op.run` runs;
- a method or an operation in neither table is refused (default deny), so an operation added to
  the service is refused to agents until it is classed here, and `tests/service/
  test_agent_levels.py` fails until it is.

The levels are the control service's: Observe reads; Plan works in the connection's own project,
which nothing outside the connection sees until it is saved, and runs checks that change nothing;
Prepare writes files (a project, a table, a report, an export, a saved recipe); Run is the
control service's to use (starting runs), and the analysis service has no method that needs it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .protocol import refused

OBSERVE, PLAN, PREPARE, RUN = 0, 1, 2, 3
NAMES = {OBSERVE: 'observe', PLAN: 'plan', PREPARE: 'prepare', RUN: 'run'}
PERSON_ONLY = None

#: every request method the analysis service answers, by the lowest level that may call it
METHODS: dict[str, int | None] = {
    'catalog.list': OBSERVE,
    'units.system': OBSERVE,
    'op.cancel': OBSERVE,
    # by the operation it runs (`OPERATIONS`)
    'op.run': PLAN,
    'project.claim': PERSON_ONLY,
    # of an agent's own copies (`recovery`)
    'project.recovery': OBSERVE,
    'project.recover': PLAN,
    'project.station': PERSON_ONLY,
    'project.join': PERSON_ONLY,
    # with a file of its own it writes that file (`level_of`)
    'project.new': PLAN,
    'project.describe': OBSERVE,
    'project.set_details': PLAN,
    'project.new_test': PLAN,
    'project.rename_test': PLAN,
    'project.test_holds': OBSERVE,
    'project.remove_test': PLAN,
    'project.add_run': PLAN,
    'project.open': PLAN,
    'project.import': PLAN,
    'project.upload': PLAN,
    'project.save': PREPARE,
    'project.drag_out': PREPARE,
    'project.retitle': PLAN,
    'project.rename': PLAN,
    'project.remove': PLAN,
    'project.delete_parts': PLAN,
    'project.activate': PLAN,
    'project.duplicate': PLAN,
    'project.refresh': PLAN,
    'project.units': OBSERVE,
    'project.define_units': PLAN,
    'project.children': OBSERVE,
    'project.entity_rows': OBSERVE,
    'project.mesh_size': OBSERVE,
    # reads a file by its path, as the preview of it does
    'project.time_column': PLAN,
    # the Screen and Reduce stages (`ops_specify_screen`)
    'project.frame_length': OBSERVE,
    'project.rests_on': OBSERVE,
    'project.high_pass_corner': OBSERVE,
    # combining, shaping and margins for a random event
    'project.suggest_breakpoints': OBSERVE,
    # shock events in Specify: which of the events proposed to mark, and why
    'project.suggest_shock_events': OBSERVE,
    # ops_specify_tones: a value suggested for a field, and why
    'project.suggest_tone_band': OBSERVE,
    'project.suggest_tone_classes': OBSERVE,
    'project.suggest_tone_follow': OBSERVE,
    'project.suggest_taper': OBSERVE,
    # specify, several shakers: Suggest on the control points and on the cross terms
    'project.suggest_controls': OBSERVE,
    'project.suggest_cross_terms': OBSERVE,
    # and on how records are combined
    'project.suggest_combination': OBSERVE,
    'project.suggest_events': OBSERVE,
    # where a derivation stands, as data (`specify_status`)
    'project.derivation_status': OBSERVE,
    'project.journal': OBSERVE,
    'project.show': OBSERVE,
    'project.element_values': OBSERVE,
    'project.averaging': PLAN,
    'project.truncation': PLAN,
    'project.actions': OBSERVE,
    'project.setups': OBSERVE,
    'project.save_setup': PREPARE,
    'project.apply_setup': PREPARE,
    'project.open_setup': OBSERVE,
    'project.channel_table': OBSERVE,
    'project.put_channel_table': PREPARE,
    'project.seeds': OBSERVE,
    'project.checksums': OBSERVE,
    'project.seed': PLAN,
    'project.plant_file': PREPARE,
    'report.templates': OBSERVE,
    'report.generate': PLAN,
    'report.render': OBSERVE,
    'report.views': OBSERVE,
    'report.export': PREPARE,
    'report.editor': OBSERVE,
    'report.operate': PLAN,
    'report.print': PERSON_ONLY,
    'report.issue': PERSON_ONLY,
    'files.choose': PERSON_ONLY,
    'runlog.new': PREPARE,
    'runlog.open': PREPARE,
    'runlog.close': PREPARE,
    'runlog.reload': OBSERVE,
    'runlog.state': OBSERVE,
    'runlog.form': OBSERVE,
    'runlog.preview': OBSERVE,
    'runlog.write': PREPARE,
    'runlog.export': PREPARE,
    'runlog.run_events': OBSERVE,
    'runlog.accept_event': PREPARE,
    'runs.data_folder': OBSERVE,
    'runs.delete': PERSON_ONLY,
    'tables.load': OBSERVE,
    'tables.save': PREPARE,
    'drive.inspect': OBSERVE,
    'drive.convert': PREPARE,
    'drive.fix_ends': PREPARE,
    'article_model.read': OBSERVE,
    'article_model.response': OBSERVE,
    'article_model.convert': PREPARE,
    'article_model.simulate': PREPARE,
    'article_model.ledger': OBSERVE,
    'article_model.verdict': OBSERVE,
    'article_model.levels': OBSERVE,
    'article_model.resonances': OBSERVE,
    'article_model.exposure': OBSERVE,
    'article_model.directions': OBSERVE,
    'article_model.timeline': OBSERVE,
    'fit.start': PLAN,
    'fit.find': PLAN,
    'fit.move': PLAN,
    'fit.damping': PLAN,
    'fit.fit': PLAN,
    'fit.confirm': PLAN,
    'fit.refine': PLAN,
    'fit.delete': PLAN,
    'fit.edit': PLAN,
    'fit.scale': PLAN,
    'fit.residual': PLAN,
    'fit.saved_set': PLAN,
    'fit.indicator': PLAN,
    'fit.complex': PLAN,
    'fit.publish': PLAN,
    'fit.end': PLAN,
    'recipe.list': OBSERVE,
    'recipe.get': OBSERVE,
    'recipe.run': PLAN,
    'recipe.report': OBSERVE,
    'recipe.verify': OBSERVE,
    'recipe.templates': OBSERVE,
    'recipe.save': PREPARE,
}

#: every operation `op.run` runs, by the lowest level that may run it: Plan for an operation on
#: the connection's own project, Prepare for one that writes a file
OPERATIONS: dict[str, int | None] = {
    'project.waterfall': PLAN,
    'project.plot': PLAN,
    'project.compute_psds': PLAN,
    'project.compute_frfs': PLAN,
    'project.fit_modes': PLAN,
    'project.mac': PLAN,
    'project.mode_shapes': PLAN,
    'project.integrate': PLAN,
    'project.differentiate': PLAN,
    'project.filter_data': PLAN,
    'project.truncate_data': PLAN,
    'project.resample': PLAN,
    'project.rescale': PLAN,
    'project.compute_spectra': PLAN,
    'project.compute_cpsds': PLAN,
    'project.compute_srs': PLAN,
    'project.compute_multiple_coherence': PLAN,
    'project.make_realizable': PLAN,
    'project.convert_to_specification': PLAN,
    'project.convert_to_psd': PLAN,
    'project.detect_shocks': PLAN,
    'project.extract_sine': PLAN,
    'project.transform': PLAN,
    'project.expand': PLAN,
    'project.generate_rigid_body_modes': PLAN,
    'project.solve_modes': PLAN,
    'project.set_projection': PLAN,
    'project.project_onto_basis': PLAN,
    'project.expand_modes': PLAN,
    'project.set_averaging': PLAN,
    'project.drag_averaging': PLAN,
    'project.detect_averaging': PLAN,
    'project.set_filter': PLAN,
    'project.filter_response': PLAN,
    'project.set_truncation': PLAN,
    'project.view_geometry': PLAN,
    'project.group_properties': PLAN,
    'project.merge_coincident_nodes': PLAN,
    'project.element_groups': PLAN,
    'project.merge_element_groups': PLAN,
    'project.delete_element_groups': PLAN,
    'project.tie_elements': PLAN,
    'project.align_meshes': PLAN,
    'project.remove_internal_nodes': PLAN,
    'project.derive_specification': PLAN,
    # combining, shaping and margins for a random event
    'project.combine_sources': PLAN,
    'project.shape_profile': PLAN,
    'project.workmanship_floor': PLAN,
    'project.add_margin': PLAN,
    'project.rms_check': PLAN,
    'project.time_statistics': PLAN,
    'project.overload': PLAN,
    'project.spec_spectra': PLAN,
    'project.spec_rms_error': PLAN,
    'project.spec_lines_out': PLAN,
    'project.spec_chance': PLAN,
    'project.spec_composite': PLAN,
    'project.comparison_scale': PLAN,
    'project.spec_rms': PLAN,
    'project.psd_overlay': PLAN,
    'project.signal_to_noise': PLAN,
    'project.rms_signal_to_noise': PLAN,
    'project.signature': PLAN,
    'project.matrix_comparison': PLAN,
    'project.srs_spectra': PLAN,
    'project.srs_error': PLAN,
    'project.srs_points': PLAN,
    'project.replication_waveforms': PLAN,
    'project.waveform_error': PLAN,
    'project.replication_segments': PLAN,
    'project.element_shapes': PLAN,
    'project.compute_element_stress': PLAN,
    'project.compare_element_stresses': PLAN,
    'project.save_as': PREPARE,
    'project.rattlesnake_preview': PLAN,
    'project.import_rattlesnake_part': PLAN,
    'project.truncate_rattlesnake_file': PREPARE,
    'project.text_preview': PLAN,
    'project.import_text': PLAN,
    'project.generate_signal': PLAN,
    'project.srs_synthesis': PLAN,
    'project.compute_modal_responses': PLAN,
    'project.synthesize_modal_frfs': PLAN,
    'project.sweep_rate': PLAN,
    'project.fatigue': PLAN,
    'project.drive_prediction': PLAN,
    'project.notch_prediction': PLAN,
    'project.conditioning': PLAN,
    'project.realizability': PLAN,
    'project.view_entities': PLAN,
    'project.add_node': PLAN,
    'project.add_coordinate_system': PLAN,
    'project.add_element': PLAN,
    'project.move_elements': PLAN,
    'project.add_element_group': PLAN,
    'project.set_entity': PLAN,
    'project.delete_entities': PLAN,
    'project.rotate_coordinate_system': PLAN,
    'project.slide_coordinate_system': PLAN,
    'project.reset_rotation': PLAN,
    'project.dof_arrows': PLAN,
    'project.sensors': PLAN,
    'project.set_channel_role': PLAN,
    'project.rename_dof': PLAN,
    'project.rename_dofs': PLAN,
    'project.channel_table_view': PLAN,
    'project.set_control': PLAN,
    'project.link': PLAN,
    'project.unlink': PLAN,
    'project.set_basis': PLAN,
    'project.place': PLAN,
    'project.set_role': PLAN,
    'project.name_object_group': PLAN,
    'project.set_entity_cell': PLAN,
    'project.work_up_sysid': PLAN,
    'project.work_up_random': PLAN,
    'project.work_up_shock': PLAN,
    'project.work_up_transient': PLAN,
    'project.work_up_sine': PLAN,
    'project.work_up_modal': PLAN,
    'project.kurtosis': PLAN,
    'project.amplitude_spectrum': PLAN,
    'project.resample_reading': PLAN,
    'project.plan_instrumentation': PLAN,
    'project.export_state_space': PREPARE,
    'project.project_onto_channels': PLAN,
    'project.projection_overlay': PLAN,
    'project.reprocess_modal_test': PLAN,
    'project.geometry_from_motion': PLAN,
    'project.orientations_from_motion': PLAN,
    'project.align_layout': PLAN,
    'project.merge': PLAN,
    'project.report_features': PLAN,
    'project.report_requirement': PLAN,
    'project.report_test_requirements': PLAN,
    'project.report_finding': PLAN,
    'project.draft_finding_fact': PLAN,
    'project.draft_finding_from_requirement': PLAN,
    'project.draft_findings_from_run_log': PLAN,
    'project.accept_finding': PLAN,
    'project.report_check_block': PLAN,
    'project.report_check': PLAN,
    'project.report_test_date': PLAN,
    'project.report_calibration': PLAN,
    'project.report_prediction': PLAN,
    'project.report_run_identity': PLAN,
    'project.report_runs': PLAN,
    'project.report_chronology': PLAN,
    'project.accept_chronology': PLAN,
    'project.report_flash': PLAN,
    'project.index_file': PLAN,
    'project.unindex_file': PLAN,
    'project.verify_data_index': PLAN,
    'project.export_report_template': PREPARE,
    'project.generate_from_template': PLAN,
    'project.reports_from_runs': PREPARE,
    'project.series_report': PLAN,
    'project.attach_run_log': PLAN,
    'project.refresh_run_log': PLAN,
    'project.detach_run_log': PLAN,
    'project.index_run_log_files': PLAN,
    'project.report_identity': PLAN,
    'project.amend_report': PLAN,
    'project.rigid_body_check': PLAN,
    'project.simulation_plant': PLAN,
    'project.simulation_plant_frf': PLAN,
    'project.create_sensors': PLAN,
    'project.set_sensor': PLAN,
    'project.set_scan_set': PLAN,
    'project.new_channel_table': PLAN,
    'project.add_channels': PLAN,
    'project.delete_channels': PLAN,
    'project.set_channel_cell': PLAN,
    'project.add_controller_settings': PLAN,
    'project.remove_controller_settings': PLAN,
    'project.set_sensor_model': PLAN,
    'project.calibration_check': PLAN,
    'project.create_specification': PLAN,
    'project.edit_specification': PLAN,
    'project.set_breakpoint': PLAN,
    'project.specification_areas': PLAN,
    'project.add_breakpoint': PLAN,
    'project.remove_breakpoint': PLAN,
    'project.scale_specification': PLAN,
    'project.set_band_edge': PLAN,
    'project.set_tolerance': PLAN,
    'project.predict': PLAN,
    'project.sine_extraction': PLAN,
    'project.level_error': PLAN,
    'project.sine_distortion': PLAN,
    'project.sine_frequency': PLAN,
    'project.dwell': PLAN,
    'project.mixed_mode': PLAN,
    'project.pulse_check': PLAN,
    'project.stroke': PLAN,
    'project.replication_fit': PLAN,
    'project.wavelet': PLAN,
    'project.set_shock': PLAN,
    'project.remove_shock': PLAN,
    'project.shocks': PLAN,
    'project.new_geometry': PLAN,
    'project.solids': PLAN,
    'project.add_solid_block': PLAN,
    'project.add_solid_cylinder': PLAN,
    'project.add_solid_cone': PLAN,
    'project.add_solid_sphere': PLAN,
    'project.add_solid_section': PLAN,
    'project.add_solid_plate': PLAN,
    'project.add_solid_disk': PLAN,
    'project.add_solid_hole': PLAN,
    'project.edit_solid': PLAN,
    'project.move_solids': PLAN,
    'project.copy_solids': PLAN,
    'project.reorder_solids': PLAN,
    'project.combine_solids': PLAN,
    'project.separate_solids': PLAN,
    'project.delete_solids': PLAN,
    'project.pattern_solids': PLAN,
    'project.mesh_solids': PLAN,
    'project.mate_surfaces': PLAN,
    'project.delete_mated_surfaces': PLAN,
    'project.set_view': PLAN,
    'project.tone_readout': PLAN,
    'project.half_power': PLAN,
    'project.tracking_band': PLAN,
    'project.transmissibility': PLAN,
    'project.confidence_band': PLAN,
    'project.partial_coherence': PLAN,
    'project.rigid_body_residual': PLAN,
    'project.field_limit': PLAN,
    'project.octave_bands': PLAN,
    'project.sine_profile': PLAN,
    'project.cmif': PLAN,
    'project.drive_points': PLAN,
    'project.reciprocal_pairs': PLAN,
    'project.paired_stage': PLAN,
    'project.spec_stage': PLAN,
    'project.table': PLAN,
    'project.describe_mode': PLAN,
    'project.match_modes': PLAN,
    'project.add_matches': PLAN,
    'project.delete_matches': PLAN,
    'project.shape_values': PLAN,
    'project.compare_time_histories': PLAN,
    'project.time_comparison': PLAN,
    'project.set_time_comparison_window': PLAN,
    'project.edit_time_comparison_pairs': PLAN,
    'project.set_time_comparison_pair': PLAN,
    'project.remove_time_comparison_pairs': PLAN,
    'project.time_comparison_map': PLAN,
    'project.new_environment': PLAN,
    'project.add_environment_event': PLAN,
    'project.edit_environment_event': PLAN,
    'project.remove_environment_event': PLAN,
    'project.add_environment_source': PLAN,
    'project.set_source_origin': PLAN,
    'project.remove_environment_source': PLAN,
    # what a specification is for, and the channels read (`ops_specify_component`)
    'project.declare_component': PLAN,
    # a fact about the hardware that only somebody who was there knows: a person's, never guessed
    'project.state_stood': PERSON_ONLY,
    'project.declare_region': PLAN,
    # an agent may not state a level in it, and is refused in words (`ops_specify_map`)
    'project.make_component_map': PLAN,
    'project.map_to_component': PLAN,
    'project.map_tones': PLAN,
    # as a margin is: the amount and its basis are recorded as the agent's
    'project.add_expansion_allowance': PLAN,
    # what a person did there it leaves, and it brings no later step up to date for an agent
    'project.derive_for_component': PLAN,
    # the way an axis is taken is recorded as the agent's, and one a person chose stays
    'project.derive_single_axis': PLAN,
    'project.take_axis': PLAN,
    # what a component's test would do at its response points, held in the derivation
    'project.compare_component_test': PLAN,
    # a record beside the measured one, marked a model's prediction
    'project.correct_mass_loading': PLAN,
    # the check is held by the map, and stops nothing
    'project.check_component_map': PLAN,
    'project.plan_specifications': PLAN,
    'project.start_derivation': PLAN,
    'project.derivation_stages': PLAN,
    'project.add_derivation_step': PLAN,
    'project.accept_derivation_finding': PERSON_ONLY,
    'project.confirm_brought_in': PERSON_ONLY,
    'project.answer_changed_source': PERSON_ONLY,
    'project.issue_derivation': PERSON_ONLY,
    'project.bring_up_to_date': PERSON_ONLY,
    'project.withdraw_acceptance': PERSON_ONLY,
    # a line on the sheet, marked as the agent's; it takes back only an agent's
    'project.add_assumption': PLAN,
    'project.take_back_assumption': PLAN,
    'project.same_channels': PERSON_ONLY,
    'project.import_files': PLAN,
    'project.set_test_duration': PLAN,
    'project.set_number_of_shocks': PLAN,
    'project.remove_derivation_step': PERSON_ONLY,
    'project.undo_last_step': PERSON_ONLY,
    'project.replay_derivation': PLAN,
    # check and issue (service.ops_specify_issue): each only looks
    'project.open_findings': PLAN,
    'project.sheet_assumptions': PLAN,
    'project.compare_revisions': PLAN,
    'project.check_feasibility': PLAN,
    'project.issue_to_random': PLAN,
    'project.issue_to_sine': PLAN,
    'project.issue_to_srs': PLAN,
    'project.issue_to_classical_shock': PLAN,
    'project.issue_to_twr': PLAN,
    'project.issue_to_mixed': PLAN,
    'project.issue_to_mimo_random': PLAN,
    'project.issue_to_mimo_sine': PLAN,
    'project.issue_to_mimo_shock': PLAN,
    'project.issue_to_mimo_mixed': PLAN,
    'project.issue_to_mimo_twr': PLAN,
    'project.issue_to_playback': PLAN,
    # every stage by its own rules (`ops_specify_flow`): the level of the stages it runs
    'project.run_all_stages': PLAN,
    # the Screen and Reduce stages (`ops_specify_screen`)
    'project.screen_data': PLAN,
    'project.screen_findings': PLAN,
    'project.apply_finding_action': PLAN,
    'project.suggest_reduction': PLAN,
    'project.reduce_data': PLAN,
    # mission and damage
    'project.life_damage': PLAN,
    'project.damage_test': PLAN,
    'project.compress_test': PLAN,
    'project.damage_test_margin': PLAN,
    'project.suggest_test_track': PLAN,
    # ops_specify_tones: tones and replication
    'project.find_tones': PLAN,
    'project.lift_tones': PLAN,
    'project.mixed_specification': PLAN,
    'project.margin_on_tones': PLAN,
    'project.replication_reference': PLAN,
    # shock events in Specify (`ops_specify_shock`)
    'project.propose_shocks': PLAN,
    'project.propose_shocks_of_several': PLAN,
    'project.suggest_shock_settings': PLAN,
    'project.screen_shocks': PLAN,
    'project.condition_shocks': PLAN,
    'project.reduce_shocks': PLAN,
    'project.limit_shocks': PLAN,
    'project.shape_shock': PLAN,
    'project.margin_shock': PLAN,
    'project.track_sweep': PLAN,
    'project.limit_sines': PLAN,
    'project.shape_sine': PLAN,
    'project.margin_sine': PLAN,
    'project.notch_sine': PLAN,
    'project.sweep_sine': PLAN,
    'project.synthesize_shock_pulse': PLAN,
    'project.replicate_shock': PLAN,
    # specify, several shakers (ops_specify_mimo): the look-only ones at the lowest level
    'project.derive_reference_matrix': PLAN,
    'project.derive_limit_rebuild': PLAN,
    'project.response_limits': PLAN,
    'project.reference_from_levels': PLAN,
    'project.derive_table_reference': PLAN,
    'project.expand_field': PLAN,
    'project.choose_gauges_and_controls': OBSERVE,
    'project.preview_lab_test': OBSERVE,
    'project.compare_component_routes': OBSERVE,
    'project.write_reference_folder': PREPARE,
    # tailoring to an article model, and the test series (`ops_specify_tailor`): an agent
    # notches only inside a policy a person signed, which the operation holds it to
    'project.import_article_model': PLAN,
    'project.set_model_ledger': PERSON_ONLY,
    'project.new_tailoring_policy': PERSON_ONLY,
    'project.tailor_specification': PLAN,
    'project.attach_article_model': PLAN,
    'project.tailor_controls': PLAN,
    'project.tailor_reference': PLAN,
    'project.tailor_levels': PLAN,
    'project.tailor_notches': PLAN,
    'project.tailor_feasibility': PLAN,
    'project.tailor_response': PLAN,
    'project.new_test_series': PLAN,
    'project.add_series_test': PLAN,
    'project.edit_series_test': PLAN,
    'project.set_series_terms': PLAN,
    'project.remove_series_test': PLAN,
    'project.test_series': OBSERVE,
    'project.sign_test_series': PERSON_ONLY,
    'project.build_series_envelope': PLAN,
    'project.check_series_envelope': OBSERVE,
    'project.series_needs': OBSERVE,
    'project.pretest_exposure': OBSERVE,
    'project.write_test_series': PREPARE,
    'project.read_test_series': PLAN,
}


def level_of(method: str, params: Any) -> int | None:
    """The lowest level that may call `method` with `params`. KeyError for a method or an
    operation no table classes."""
    if method == 'project.new' and isinstance(params, Mapping) and (
            {'path', 'folder'} & set(params)):
        return PREPARE
    if method != 'op.run':
        return METHODS[method]
    op = params.get('op') if isinstance(params, Mapping) else None
    if op not in OPERATIONS:
        raise KeyError(op)
    # the operation's own level: `op.run` itself only carries it
    return OPERATIONS[op]


#: for what is a person's alone: what an agent may do instead, and what it tells the person. A
#: request not named here is told `_ELSE`
INSTEAD = {
    'project.claim': (
        'open a project of your own with project.open or project.new',
        'which project you want to work on, and that they save it where you may open it'),
    'project.join': (
        'open a project of your own with project.open or project.new',
        'which project you want to work on, and that they save it where you may open it'),
    'project.station': (
        'go on: what you do is recorded under your own name',
        'that their name is not set, and that they give it at the station, in the window'),
    'project.accept_derivation_finding': (
        'run the action that clears the finding',
        ('the finding word for word, what clears it, and that accepting it is theirs, in Specify '
         'beside the finding')),
    'project.answer_changed_source': (
        'read both contents and say how they differ',
        'which source changed, and that they choose which content is used, beside its finding'),
    'project.confirm_brought_in': (
        'read what was imported',
        'which object waits, and that Confirm Import is theirs'),
    'project.issue_derivation': (
        ('run project.derivation_status, clear what a step clears, and save the project under a '
         'name of your own'),
        ('the file, each finding still open, each value you chose and why, and that they issue it '
         'at Check and issue')),
    'project.bring_up_to_date': (
        'read which steps are stale in project.derivation_status',
        'which steps are stale and what changed, and that Bring Up to Date is theirs'),
    'project.withdraw_acceptance': (
        'read the finding and what it does to the result',
        'which acceptance you would take back, and why'),
    'project.same_channels': (
        'list the names that look like one channel',
        'which names look like one channel, and that they say so with Same Channels'),
    'project.remove_derivation_step': (
        'do the step again with other values', 'which step you would take out, and why'),
    'project.undo_last_step': (
        'do the step again with other values', 'which step you would take back, and why'),
    'project.set_model_ledger': (
        'read the article model and check it',
        'which model has no record of its checks, and that they give it'),
    'project.new_tailoring_policy': (
        'propose bounds, with the prediction each rests on',
        'the bounds you propose for each class, and that they sign them with Sign Tailoring Policy'),
    'project.sign_test_series': (
        'make and edit the series, and read what it still needs with Test Series',
        'what the series holds and what is not said yet, and that they sign it with Sign Test Series'),
    'report.issue': (
        'generate the report and edit it', 'the report\'s name, and that they issue it in Report'),
    'report.print': (
        'save it with report.export', 'the report\'s name, and that they print it in Report'),
    'files.choose': (
        'name the path of a file in the data folder', 'which file you need, and ask for its path'),
    'runs.delete': ('read the run', 'which run you would delete, and why'),
}
#: what each level opens, for a refusal of what it does not
LEVEL_MAY = {OBSERVE: 'read the project and the station, and run what only shows',
             PLAN: 'run the operations that work on your own open project, and read what they made',
             PREPARE: 'also save and write files in the data folder'}
_ELSE = ('go on with what you may do at your level', 'what you wanted this for, so that they do it')


def instead(what: str) -> str:
    """What an agent refused `what`, a method or an operation, does next, and what it tells the
    person."""
    may, tell = INSTEAD.get(what, _ELSE)
    return f'You may {may}. Tell the person: {tell}'


def writes(op: str) -> bool:
    """Whether an operation writes a file: one an agent runs at Prepare."""
    return OPERATIONS.get(op) == PREPARE


def admit(level: int, agent: str, method: str, params: Any, holds: bool | None = True) -> None:
    """Refuse (`refused`, with the control service's reason names) a request an agent at
    `level` may not make. `holds` is whether the agent holds the station's seat (None: the
    control service could not say): an agent without it may only read, as on the control
    service, and while nobody can say, it may do anything but write."""
    try:
        need = level_of(method, params)
    except KeyError:
        what = (f'the operation {params.get("op")!r}' if method == 'op.run'
                and isinstance(params, Mapping) else f'{method!r}')
        raise refused(f'{what} is not open to agents: it is not classed by level, and the '
                      'analysis service refuses an agent anything unclassed', 'unclassified',
                      {'method': method}) from None
    if need is None:
        what = params['op'] if method == 'op.run' else method
        raise refused(f'{what} is a person\'s alone; agent "{agent}" may not call it. '
                      f'{instead(what)}',
                      'person_only', {'method': method})
    if need == OBSERVE:
        return
    if holds is False:
        raise refused(f'agent "{agent}" does not hold the station\'s seat, so it may only read '
                      f'here; {method} needs the seat at level {need} ({NAMES[need]}). A person '
                      'hands it the seat.', 'not_controller',
                      {'method': method, 'needs': need, 'holder': None})
    if holds is None and need >= PREPARE:
        raise refused(f'the control service cannot be reached to say whether agent "{agent}" '
                      f'holds the seat, so {method}, which writes, is refused until it can',
                      'not_controller', {'method': method, 'needs': need, 'holder': None})
    if level < need:
        raise refused(f'{method} needs level {need} ({NAMES[need]}); agent "{agent}" holds '
                      f'level {level} ({NAMES[level]}). You may '
                      f'{LEVEL_MAY[level]}. Tell the person: '
                      + ('what you did is on your connection only and is lost when it closes, so '
                         f'they hand you level {need} or do it over'
                         if method == 'project.save' else
                         f'what you want this for, and that it takes level {need}'),
                      'level_too_low',
                      {'method': method, 'needs': need, 'level': level})
