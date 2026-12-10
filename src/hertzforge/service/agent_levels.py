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
    'project.new': PLAN,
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
    'project.journal': OBSERVE,
    'project.show': OBSERVE,
    'project.averaging': PLAN,
    'project.truncation': PLAN,
    'project.actions': OBSERVE,
    'project.setups': OBSERVE,
    'project.save_setup': PREPARE,
    'project.open_setup': OBSERVE,
    'project.channel_table': OBSERVE,
    'project.put_channel_table': PREPARE,
    'project.seeds': OBSERVE,
    'project.seed': PLAN,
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
    'fit.start': PLAN,
    'fit.find': PLAN,
    'fit.move': PLAN,
    'fit.damping': PLAN,
    'fit.fit': PLAN,
    'fit.confirm': PLAN,
    'fit.refine': PLAN,
    'fit.delete': PLAN,
    'fit.edit': PLAN,
    'fit.residual': PLAN,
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
    'project.compute_octave': PLAN,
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
    'project.derive_specification': PLAN,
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
    'project.color_element_shapes': PLAN,
    'project.play_element_shapes': PLAN,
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
    'project.merge': PLAN,
    'project.report_features': PLAN,
    'project.report_requirement': PLAN,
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
    'project.attach_run_log': PLAN,
    'project.refresh_run_log': PLAN,
    'project.detach_run_log': PLAN,
    'project.index_run_log_files': PLAN,
    'project.report_identity': PLAN,
    'project.amend_report': PLAN,
    'project.rigid_body_check': PLAN,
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
}


def level_of(method: str, params: Any) -> int | None:
    """The lowest level that may call `method` with `params`. KeyError for a method or an
    operation no table classes."""
    level = METHODS[method]
    if method != 'op.run':
        return level
    op = params.get('op') if isinstance(params, Mapping) else None
    if op not in OPERATIONS:
        raise KeyError(op)
    need = OPERATIONS[op]
    return None if need is None or level is None else max(level, need)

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
        raise refused(f'{method} is a person\'s alone; agent "{agent}" may not call it',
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
                      f'level {level} ({NAMES[level]})', 'level_too_low',
                      {'method': method, 'needs': need, 'level': level})
