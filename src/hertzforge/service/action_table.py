"""The action table beside the project tree (Brandon, 2026-11-06).

One column: what the selection draws by itself (its defaults), then what can
run on it now, then what cannot and why, which the shell does not show. An
action is offered when it uses every object picked and needs no other
(`selection.fill`), so the list is what the objects picked can do together.
What else could be picked with them is said as kinds of object, `more`, and
never as an action. The rows come from the operations `project.actions` always
read, from the joint readings `show` draws, and from the acts on the
selection itself (rename, remove, link) that are not operations.

The shell filters by module and sorts; every row says which modules offer it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from . import projects, verbs
from .actions import _object_params, _placed
from .descriptors import Operation, Param
from .parsing import ALL_PICKED, picks_text
from .selection import READS, apart, linked_geometry, stage_for
from .selection import fill as filled_by
from .tree import residual_index

#: what two objects draw together, the table of `show._pair`'s branches
#: (tests/service/test_action_table.py holds the two to each other)
JOINT: dict[tuple[str, str], tuple[str, ...]] = {
    ('geometry', 'geometry'): ('Overlay',),
    ('geometry', 'shape_set'): ('Animate',),
    ('channel_table', 'geometry'): ('Arrows',),
    ('geometry', 'time_history'): ('Animate',),
    ('geometry', 'psd'): ('Animate',),
    ('element_stress', 'geometry'): ('Map',),
    ('geometry', 'stress_comparison'): ('Map',),
    ('geometry', 'specification'): ('Animate',),
    ('frf', 'geometry'): ('Animate',),
    ('shape_set', 'shape_set'): ('MAC',),
    ('frf', 'shape_set'): ('Resynthesis',),
    ('channel_table', 'shape_set'): ('Values',),
    ('psd', 'specification'): ('Compare',),
    ('shock_specification', 'srs'): ('Compare',),
    ('time_history', 'transient_specification'): ('Compare',),
    ('sine_level_set', 'sine_sweep_specification'): ('Compare',),
    ('psd', 'psd'): ('Overlay',),
}

#: data objects of one type drawn together (`show._together`)
STACKED = frozenset(('time_history', 'frf', 'coherence', 'multiple_coherence', 'spectrum', 'srs',
                     'specification', 'shock_specification', 'transient_specification'))

#: objects with nothing of their own to draw (`show._alone`'s last answers)
NO_VIEW = frozenset(('report', 'run_log_extract', 'predictions'))

#: objects drawn as one value on each element of their model
STRESSES = ('element_stress', 'stress_comparison')

_HISTORY = ('time_history',)
_RECORDS = ('time_history', 'spectrum', 'frf', 'psd', 'coherence', 'multiple_coherence', 'srs',
            'specification')

_ISSUE_IT = 'It is not issued; issue its derivation first'

#: a core verb's object types, and why one of them may still not take it
#: (`Project.verbs`'s predicates answer only yes or no). A reason of '' means
#: the type is all it takes.
VERB_WHEN: dict[str, tuple[tuple[str, ...], str]] = {
    'integrate': (_HISTORY, 'It holds no quantity that integrates'),
    'differentiate': (_HISTORY, 'It holds no quantity that differentiates'),
    'filter_data': (_HISTORY, ''),
    'truncate_data': (_HISTORY, ''),
    'resample': (_HISTORY, ''),
    'rescale': (_HISTORY, ''),
    'detect_shocks': (_HISTORY, ''),
    'compute_spectra': (_HISTORY, ''),
    'compute_psds': (_HISTORY, ''),
    'compute_cpsds': (_HISTORY, ''),
    'compute_srs': (_HISTORY, ''),
    'compute_frfs': (_HISTORY, 'Its channels need both references and responses'),
    'compute_multiple_coherence': (_HISTORY, 'Its channels need both references and responses'),
    'extract_sine': (_HISTORY, 'The project has no sine sweep specification'),
    'compute_octave': (('psd', 'specification'), ''),
    'make_realizable': (('psd', 'specification'), 'It needs cross terms'),
    'convert_to_specification': (('psd',), ''),
    'convert_to_psd': (('specification',), ''),
    'fit_modes': (('frf',), ''),
    'transform': (_RECORDS, 'No shape set in the project reads it as physical'),
    'expand': (_RECORDS, 'No shape set in the project reads it as modal'),
    'generate_rigid_body_modes': (('geometry',), ''),
    'generate_signal': (('specification', 'transient_specification',
                         'sine_sweep_specification', 'psd', 'srs', 'time_history'),
                        'No signal can be made from it'),
    'solve_modes': (('geometry',), 'Its element groups have no properties yet'),
    'plan_instrumentation': (('shape_set',), 'It needs a mode above 0 Hz on a geometry with elements'),
    'create_sensors': (('geometry',), 'It holds no points measured on accelerometers'),
    'remove_internal_nodes': (('geometry',), 'It has no solid elements'),
    'geometry_from_motion': (
        _HISTORY, 'It needs seven channels of translation with their units declared'),
    'orientations_from_motion': (
        _HISTORY, 'It needs seven channels of translation with their units declared'),
    'align_layout': (('geometry',), 'Infer Geometry did not make it'),
    'rigid_body_check': (
        _HISTORY, 'It needs seven channels of translation with their units declared'),
    'project_onto_basis': (('shape_set',), 'It needs a second shape set'),
    'expand_modes': (('shape_set',), "It needs a model's shape set to expand through"),
    'synthesize_modal_frfs': (('shape_set',), 'It needs real modes'),
    'element_shapes': (('shape_set',), 'It needs real modes on a model with a group of solids'),
    'compute_element_stress': (('element_shape_set',),
                               'Nothing says which modes it was read from: read it again'),
    'compare_element_stresses': (('element_stress',), ''),
    'shape_profile': (
        ('psd',), 'It is not one limit; take one over its records with Combine Sources'),
    'shape_shock': (('srs',), 'It was not made by Shock Limit'),
    # the specifications a derivation issued, by the kind a test module takes
    'issued_specification': (('specification',), _ISSUE_IT),
    'issued_shock_specification': (('shock_specification',), _ISSUE_IT),
    'issued_transient_specification': (('transient_specification',), _ISSUE_IT),
    'issued_sine_sweep_specification': (
        ('sine_sweep_specification',),
        f'{_ISSUE_IT}. The sines issued with a floor go with it to Mixed Mode'),
    'overload_check': (_HISTORY, 'No linked channel table gives its ranges'),
}

#: the operations on the project row that run at once, asking nothing (Brandon, 2026-11-10)
INSTANT = frozenset({'project.new_geometry', 'project.new_channel_table'})
#: the operations on an object that run at once: everything they act on is picked in the tree
PICKED_INSTANT = frozenset({'project.merge', 'project.element_shapes'})
#: forms whose changes are stored as they are made, and drawn where they are seen. One that
#: also makes something (Truncation, whose Apply adds the truncated history) keeps its Apply
#: for that alone; the rest have none
LIVE = frozenset({'project.set_averaging', 'project.set_projection',
                  'project.set_time_comparison_window', 'project.set_truncation'})
#: readings whose form has no Apply either: drawn as the form opens and again after each change,
#: since running them changes nothing. Live rows that carry `shows`
SHOWN_LIVE = frozenset({'project.wavelet', 'project.shocks', 'project.cmif',
                        'project.reciprocal_pairs', 'project.rigid_body_check',
                        # a comparison's Scores: it keeps a window only when it is changed
                        'project.set_time_comparison_window'})
#: forms that open as their object is picked, alone or with its geometry, beside the views it
#: draws, so the settings behind those views are at hand without a click: the views come first
#: with the defaults, and the form is where they are changed
OPENS = frozenset({'project.set_time_comparison_window'})
#: readings of one record that ask which, by name, when more than one is in play: the records
#: picked under the object, or all of them when it is picked whole
CHOOSES_RECORD = frozenset({'project.wavelet'})

#: params that number the channels, records or rows of the object an action runs on:
#: several as text ('1-3, 7', blank for all), or one. They are filled from what is picked
#: in the tree and left off the form.
PICKED_LISTS = frozenset({'records', 'channels', 'rows'})
PICKED_ONE = frozenset({'record', 'drawn'})
#: the actions that read what is picked under more than one object, or under an object that
#: is not the first one picked: each param filled with the picks (records, modes, rows, as
#: '1-3, 7'), and the param that names the object they are picked under. Blank, for every
#: item, when the object is selected whole. An action on one object that has a `records`,
#: `channels` or `rows` param takes that object's picks without being listed here
_TWO_SETS = {'first_modes': 'first', 'second_modes': 'second'}
PICKED = {'project.synthesize_modal_frfs': {'modes': 'source'},
          'project.time_statistics': {'record': 'history'},
          'project.element_shapes': {'modes': 'source'},
          'project.transform': {'modes': 'shapes'},
          'project.project_onto_basis': {'modes': 'source'},
          'project.remove_internal_nodes': {'modes': 'shapes'},
          'project.expand_modes': {'modes': 'source', 'basis': 'onto'},
          'project.export_state_space': {'modes': 'shapes'},
          'project.project_onto_channels': {'modes': 'source', 'rows': 'table'},
          'project.compute_modal_responses': {'modes': 'shapes', 'records': 'source'},
          'project.plan_instrumentation': {'modes': 'source'},
          'project.extract_sine': {'records': 'source'},
          'project.cmif': {'records': 'frf', 'modes': 'shapes'},
          # one channel read against a reference: the measured object's record
          'project.spec_chance': {'record': 'spectrum'},
          'project.rms_check': {'record': 'spectrum'},
          'project.signature': {'record': 'before'},
          'project.srs_points': {'record': 'srs'},
          'project.replication_segments': {'record': 'history'},
          'project.fatigue': {'record': 'source'},
          'project.sine_distortion': {'record': 'history'},
          'project.sine_frequency': {'record': 'history'},
          'project.dwell': {'record': 'history'},
          'project.half_power': {'record': 'source'},
          'project.tracking_band': {'record': 'history'},
          'project.mixed_mode': {'record': 'history'},
          'project.match_modes': _TWO_SETS,
          'project.projection_overlay': _TWO_SETS,
                'project.mac': _TWO_SETS}

#: the actions on an object solved or read on a model that also take some of the model's
#: element groups: the param naming the object, and the one that takes the groups. The groups
#: are the ones picked in the tree beside the object, every one when none is, and the form
#: has no field for them: a group's number is not shown beside its name
GROUPS_BESIDE = {'project.element_shapes': ('source', 'groups'),
                 'project.plan_instrumentation': ('source', 'groups')}

#: the actions that read an object's Residual item, by the param naming the object: its
#: `residual` param is filled from the tree, true when the Residual is picked or the object is
#: selected whole and has one (`tree.residual_index`), and left off the form
RESIDUAL = {'project.synthesize_modal_frfs': 'source'}

#: the actions that take an object whole whatever is picked under it, and why: every other
#: action reads what is picked (`PICKED`, `PICKED_LISTS`)
WHOLE = {
    'project.set_test_duration': 'a time on test is the whole specification\'s',
    'project.compare_revisions': 'a revision is compared whole, with every channel both have',
    'project.set_number_of_shocks': 'a number of shocks is the whole specification\'s',
    'project.same_channels': 'it pairs the names of all the channels of a source with the project\'s',
    'project.set_projection': 'it maps the DOFs of two sets onto each other, which modes do '
                              'not change',
    'project.expand': 'the modes it expands through are the ones its modal records name, and '
                      'those records are what is picked',
    'project.add_matches': 'it is sent the squares picked on the MAC, named by their modes',
    'project.place': 'it moves the object itself',
    'project.set_role': 'it gives the object itself a role',
    'project.compute_element_stress': 'every mode and every cross term of the density moves '
                                      'each element',
    'project.compare_element_stresses': 'its elements are not picked in the tree',
    'project.merge': 'it joins whole objects into one',
    'project.convert_to_specification': 'it changes the object itself into a specification',
    'project.convert_to_psd': 'it changes the object itself into a PSD',
    'project.comparison_scale': 'it holds the level a run is compared at, which every '
                                'channel of the run shares',
    'project.sweep_rate': 'it reads a tone\'s path over time, which every channel of the '
                          'sweep shares',
    'project.sine_extraction': 'it is a setting of the record, which Extract Sine then reads '
                               'the picked channels with',
    'project.rigid_body_residual': 'it reads the transformation of the density, made from '
                                   'every channel the transformation uses',
    'project.reprocess_modal_test': 'it estimates the measurement\'s FRFs again from every '
                                    'channel, its frames numbered by capture',
    'project.draft_finding_from_requirement': 'it reads a row of the requirement\'s own '
                                              'result table',
    'project.report_test_requirements': 'a test is run to the whole specification',
    'project.report_prediction': 'a report block names its objects and reads them whole '
                                 'each time the report is drawn',
    'project.report_run_identity': 'it fills a field of the run itself',
    'project.sensors': 'it is the sheet of every sensor the table holds',
    'project.add_environment_source': 'a source is hashed whole, so a change to any of it '
                                      'shows; the operations that reduce it read the records '
                                      'picked',
    'project.make_component_map': 'the lowest elastic mode of the shapes is read, whichever is '
                                  'picked',
    'project.derive_for_component': 'every field record of the environment is mapped, each matrix '
                                    'whole',
    'project.derive_single_axis': 'every mapped record of the environment is taken, each matrix, '
                                  'time history or set of tones whole',
    'project.state_stood': 'what stood in the component\'s place is the same for every channel of a '
                           'source',
    'project.issue_derivation': 'a specification is issued whole',
    'project.add_channels': 'it adds channels to the table',
    'project.add_controller_settings': 'a controller column belongs to every row of the table',
    'project.remove_controller_settings': 'a controller column belongs to every row of the '
                                          'table',
    # Specify: an operation reads what it takes whole, and its hash in the derivation is of the
    # whole object
    **dict.fromkeys((
        'project.check_feasibility', 'project.issue_to_random', 'project.issue_to_sine',
        'project.issue_to_srs', 'project.issue_to_mixed', 'project.issue_to_mimo_random',
        'project.issue_to_mimo_sine', 'project.issue_to_mimo_shock',
        'project.issue_to_mimo_mixed', 'project.issue_to_mimo_twr',
        'project.issue_to_playback',
        'project.write_reference_folder', 'project.add_series_test',
        'project.check_series_envelope'),
        'a specification is checked, issued and handed on whole; one channel or record of it is '
        'a setting of the form'),
    **dict.fromkeys((
        'project.derive_reference_matrix', 'project.derive_limit_rebuild',
        'project.reference_from_levels', 'project.derive_table_reference',
        'project.expand_field', 'project.map_to_component', 'project.preview_lab_test',
        'project.check_component_map', 'project.compare_component_routes',
        'project.response_limits', 'project.compare_component_test'),
        'a matrix is read whole: a record left out takes its channel\'s cross terms with it'),
    'project.take_axis': 'the motion along an axis is of every channel at the interface: a matrix, a time '
                         'history or tones are read whole',
    'project.correct_mass_loading': 'one factor by line goes on every channel of the record',
    'project.map_tones': 'each tone is taken by the motion of every gauge the map reads',
    'project.choose_gauges_and_controls': 'the mode shapes are read at every mode in the band',
    **dict.fromkeys((
        'project.shape_profile', 'project.workmanship_floor', 'project.add_margin',
        'project.shape_shock', 'project.margin_shock', 'project.shape_sine',
        'project.margin_sine', 'project.notch_sine', 'project.sweep_sine', 'project.mixed_specification',
        'project.margin_on_tones', 'project.add_expansion_allowance'),
        'a limit or a specification is shaped and given its margin whole, so every channel has '
        'the same treatment'),
    **dict.fromkeys((
        'project.attach_article_model', 'project.tailor_notches', 'project.tailor_feasibility',
        'project.tailor_response', 'project.tailor_controls', 'project.tailor_reference',
        'project.tailor_levels'),
        'an article model answers every control of a specification together'),
    **dict.fromkeys((
        'project.screen_data', 'project.screen_findings', 'project.apply_finding_action',
        'project.suggest_reduction', 'project.reduce_data'),
        'a record is screened and reduced whole, and a channel is left out by a finding\'s '
        'action, which the derivation keeps'),
    **dict.fromkeys((
        'project.propose_shocks', 'project.suggest_shock_settings', 'project.screen_shocks',
        'project.condition_shocks',
        'project.reduce_shocks', 'project.limit_shocks', 'project.replicate_shock'),
        'the channels are named in the form, and one left out is named with why, which the '
        'derivation keeps'),
    'project.track_sweep': 'the channel is named in the form, for every record read together',
    'project.limit_sines': 'a limit is over every record of the sources named in the form',
}

#: the objects an action reads whole while it reads what is picked under the others, by the
#: param that names each, and why
_AT_ITS_CHANNEL = 'it is read at the channel of the record picked under the other'
WHOLE_OBJECTS = {
    'project.spec_composite': {'table': 'the channels combined are the ones its Control '
                                        'column marks'},
    'project.time_statistics': {'table': 'the range read is the one of the record\'s own '
                                         'channel'},
    'project.export_state_space': {'table': 'the file matches the table row for row'},
    'project.project_onto_basis': {'onto': 'the DOFs projected onto are every DOF of the '
                                           'target; Project onto Picked Channels takes the '
                                           'rows picked under a channel table'},
    'project.rms_check': {'history': 'the check is of the channel of the spectrum picked'},
    'project.spec_chance': {'specification': _AT_ITS_CHANNEL},
    'project.signature': {'after': _AT_ITS_CHANNEL},
    'project.srs_points': {'requirement': _AT_ITS_CHANNEL},
    'project.replication_segments': {'reference': _AT_ITS_CHANNEL},
    'project.fatigue': {'test': _AT_ITS_CHANNEL},
    'project.sine_distortion': {'specification': _AT_ITS_CHANNEL},
    'project.sine_frequency': {'specification': _AT_ITS_CHANNEL},
    'project.dwell': {'specification': _AT_ITS_CHANNEL},
    'project.tracking_band': {'specification': _AT_ITS_CHANNEL},
    'project.mixed_mode': {'floor': _AT_ITS_CHANNEL, 'specification': _AT_ITS_CHANNEL},
}

#: the rows that read a geometry's nodes, off until it has some
NEEDS_NODES = frozenset(('project.merge_coincident_nodes', 'project.mate_surfaces'))

#: an object param that takes this many types takes anything: it says nothing
#: about what two objects picked together mean, so it is no reason to hint at a kind to add
_ANY = 8


def _roles(project: Any, op: Operation, names: list[str]) -> list[str]:
    """The object params that more than one of the objects picked could fill, which only the
    user can say: the form asks, listing the objects picked and no others. Aligning two
    layouts read from motion, either could be the one that moves, and with a third geometry
    either of the others could be the one that holds the nodes."""
    if op.id != 'project.align_layout':
        return []
    layouts = [name for name in names if project[name].inferred is not None]
    return ([*(['layout'] if len(layouts) > 1 else []), 'known', *(['model'] if len(names) > 2 else [])]
            if len(layouts) > 1 or len(names) > 2 else [])


#: takes objects of one type whatever its params list (`core.merge`), so it is offered on any two of one
_ONE_TYPE = frozenset(('project.merge',))

Chosen = tuple[str, str, list[str]]


def _computed_from_history(project: Any, name: str, verb: str) -> bool:
    from hertzforge.core.data import TimeHistory

    provenance = project.provenance.get(name, {})
    return (provenance.get('verb') == verb
            and isinstance(project.get(provenance.get('source')), TimeHistory))


def _frf_with_its_history(project: Any, name: str) -> str:
    if not _computed_from_history(project, name, 'compute_frfs'):
        return 'It was not computed from a time history in this project'
    references = {str(dof) for dof in project[name].reference_dof}
    return '' if len(references) == 1 else 'It was computed against more than one reference'


def _coherence_with_its_history(project: Any, name: str) -> str:
    return ('' if _computed_from_history(project, name, 'compute_multiple_coherence')
            else 'It was not computed from a time history in this project')


def _cross_terms(project: Any, name: str) -> str:
    from hertzforge.core.data import Psd

    data = project[name]
    return 'It needs cross terms' if isinstance(data, Psd) and data.reference_dof is None else ''


def _fittable(project: Any, name: str) -> str:
    """Why Fit Modes, which fits every record, cannot fit this FRF (`fit_refusal`)."""
    from hertzforge.core.modal_fit import fit_refusal

    return fit_refusal(project[name])


def _solids(project: Any, name: str) -> str:
    return '' if project[name].solids else 'It has no solids yet'


def _holds_solids(geometry: Any, groups: list[Any]) -> bool:
    """Whether any of these element groups holds a solid element."""
    from hertzforge.core.geometry import ELEMENT_TYPES

    wanted = {int(g) for g in groups}
    return any(int(group) in wanted and ELEMENT_TYPES[int(code)][2] == 'volume'
               for code, group in zip(geometry.elem_type, geometry.elem_group, strict=True))


def _groups_beside(project: Any, op: Operation, kinds: list[str], names: list[str],
                   picked: list[Any]) -> str:
    """Why `op` (`GROUPS_BESIDE`) cannot take the element groups `picked` with the object
    it reads: they hold nothing it reads; '' when it can. The geometry they are on is the
    object's own, which is what the two picked together mean (`selection.fill`)."""
    stage = next(name for name, kind in zip(names, kinds, strict=True) if kind == 'geometry')
    if op.id == 'project.element_shapes' and not _holds_solids(project[stage], picked):
        return f'{"They have" if len(picked) > 1 else "It has"} no solid elements'
    return ''


def _reads(project: Any, op: Operation, fill: dict[str, str], picked: list[Any]
           ) -> dict[str, Any]:
    """What an action in `GROUPS_BESIDE` would take, for its form to show in place of the
    field it has none of: the element groups by name, `picked` when they are the ones
    picked in the tree. One with no form says where they are picked, in the row's `tip`."""
    from .ops_element_shapes import PICK, elements_of, group_words
    from .ops_modal_plan import plannable_groups

    holder, key = GROUPS_BESIDE[op.id]
    found = project.geometry_for(fill[holder])
    if found is None:
        return {}
    if op.id in PICKED_INSTANT:
        return {'tip': PICK}
    groups = elements_of(found[1], plannable_groups(found[1], fill[key])[0])
    return {'reads': {'groups': group_words(found[1], groups), 'picked': bool(picked)}}


def _made_of(project: Any, geometry: str, ids: list[Any]) -> bool:
    """Whether one of these solids is made of others (a boolean or a pattern), so
    taking it apart leaves something."""
    from hertzforge.core import solids

    held = project[geometry]
    return any(solids.solid(held, int(i)).operands for i in ids)


def _shocks_to_unmark(project: Any, name: str) -> str:
    history = project[name]
    if history.split_into_frames:
        return 'The file already cut it into captures'
    return '' if history.shocks else 'It has no shocks marked'


def _sensors_placed(project: Any, name: str) -> str:
    try:
        placed, _notes = project.sensors(name)
    except (TypeError, ValueError):
        placed = []
    return '' if placed else 'It names no sensor model at a node of its geometry'


def _waits_for_a_person(project: Any, name: str) -> str:
    """Why an object has no import to confirm: only one an agent brought in waits for it."""
    from hertzforge.core.brought_in import waits

    return '' if waits(project[name]) else 'Nothing in it waits to be confirmed'


def _modal_test_frames(project: Any, name: str) -> str:
    """Why Estimate Again cannot take this time history: it is not a Modal Test run's
    measurement frames (its object group's run record a Modal Test's, holding the frame
    lines), or it has no reference or no response channel to estimate between."""
    from hertzforge.report.run_records import record_of

    record = record_of(project, name)
    if record is None or record.test != 'modal_test':
        return "It is not a Modal Test run's measurement frames"
    if 'modal_frames' not in record.results:
        return 'Its run record holds no frame lines'
    roles = set(project[name].channel_roles().values())
    if not {'reference', 'response'} <= roles:
        return 'It needs a reference and a response channel'
    return ''


#: what an operation needs of an object beyond its type, tested before the click so the row
#: can say so (Brandon, 2026-11-07): the param holding the object, and why it will not do, or ''
WHEN: dict[str, tuple[str, Callable[[Any, str], str]]] = {
    'project.transmissibility': ('frf', _frf_with_its_history),
    'project.partial_coherence': ('coherence', _coherence_with_its_history),
    'project.conditioning': ('data', _cross_terms),
    'project.realizability': ('data', _cross_terms),
    'project.mesh_solids': ('geometry', _solids),
    'project.remove_shock': ('history', _shocks_to_unmark),
    'project.sensors': ('table', _sensors_placed),
    'project.fit_modes': ('frf', _fittable),
    'project.reprocess_modal_test': ('source', _modal_test_frames),
    'project.confirm_brought_in': ('object', _waits_for_a_person),
}

#: why the core (`Project.selection_verbs`) turns down a pair, where the verb's own reason
#: in `VERB_WHEN` does not cover it
PAIR_WHY = {'project.compute_modal_responses': 'It needs a force channel and real shapes',
            'project.export_state_space': 'It needs real shapes with a mass unit and a drive point',
            'project.compute_element_stress': 'It needs a CPSD of forces or modal displacements'}


def _will_not_take(project: Any, op: Operation, fill: dict[str, str]) -> str:
    """Why `op` would refuse the objects in `fill`, as far as they say without typing; ''
    when nothing does. A pair goes by the core's rule, so the table and the core agree."""
    from hertzforge.core.merge import mergeable
    from hertzforge.project import PARTNER_VERBS

    when = WHEN.get(op.id)
    reason = when[1](project, fill[when[0]]) if when else ''
    verb = op.id.removeprefix('project.')
    names = fill.values()
    if op.id in ('project.set_projection', 'project.projection_overlay'):
        return _pair_why(project, fill['first'], fill['second'])
    if op.id == 'project.compare_element_stresses' and fill.get('geometry'):
        from .ops_element_stress import not_its_model

        return not_its_model(project, [fill['test'], fill['field']], fill['geometry'])
    if op.id in _ONE_TYPE:
        said = mergeable([project[n] for n in names]) if len(fill) > 1 else None
        return said[0].upper() + said[1:] if said else ''
    if reason or verb not in PARTNER_VERBS or len(fill) < 2:
        return reason
    if verb in dict(project.selection_verbs(*names)):
        return ''
    if op.id == 'project.project_onto_basis':
        from hertzforge.project import projection_why

        return projection_why(project, fill['source'], fill['onto']) or 'It cannot take this selection'
    return (PAIR_WHY.get(op.id)
            or _why_not(op, [projects.kind_of(project[n]) for n in names])
            or 'It cannot take this selection')


#: what a complex set refuses, since real data cannot carry a complex coordinate
REAL_SETS_ONLY = frozenset({'project.transform', 'project.expand',
                            'project.compute_modal_responses'})


def _rows_of(ops: Iterable[Operation]) -> list[Operation]:
    return [op for op in ops if op.id in verbs.VERBS]


def _kind_takes(param: Param, kind: str) -> bool:
    if param.verb:
        return kind in VERB_WHEN.get(param.verb, ((), ''))[0]
    return kind in param.kinds


def _kinds_fit(op: Operation, kinds: list[str]) -> bool:
    """Whether objects of `kinds` would fill `op`, whatever state they are in:
    one object per param, each used, every required param filled."""
    return (not _mixes_types(op, kinds)
            and _placed(_object_params(op), kinds, _kind_takes) is not None)


def _mixes_types(op: Operation, kinds: list[str]) -> bool:
    return op.id in _ONE_TYPE and len(set(kinds)) > 1


def _takes_anything(op: Operation) -> bool:
    return op.id not in _ONE_TYPE and any(len(p.kinds) >= _ANY for p in _object_params(op))


def defaults(project: Any, kinds: list[str], names: list[str],
             records: dict[str, list[int]] | None = None) -> list[str]:
    """What `show` draws by itself for the objects `names`, of `kinds`: only what those
    objects draw, so a shape set alone is its mode table and animates on the geometry picked
    with it. `records` are the records picked in them: picked across data objects, they
    are drawn together in place of any reading of the whole objects."""
    from . import show

    if records and len(names) > 1 and show._picked_data(project, names, records):
        return ['Stack'] if show._together(project, names, records, show.PREFS) else []
    if len(kinds) == 1:
        kind = kinds[0]
        if kind in ('shape_set', 'element_shape_set', 'channel_table', 'matched_modes',
                    'element_stress', 'component_map'):
            return ['Table']
        # a time comparison's Scores row is its form (`project.set_time_comparison_window`),
        # which draws the same reading
        return [] if kind in NO_VIEW or kind == 'time_comparison' else ['Plot']
    of: dict[str, list[str]] = {}
    for kind, name in zip(kinds, names, strict=True):
        of.setdefault(kind, []).append(name)
    if 'element_shape_set' in of:
        element = show._element_pick(project, names, None)
        plays = element is not None and (element.history is None
                                         or _holds_modal(project, element.history))
        return ['Animate'] if plays else []
    stages, sets = of.get('geometry', []), of.get('shape_set', [])
    history, frf = of.get('time_history', []), of.get('frf', [])
    if stages and sets and len(kinds) == len(stages) + len(sets) + len(of.get('channel_table', [])):
        if len(sets) == 2:
            return ['MAC'] if show._mac_stages(project, sets, stages) is not None else []
        return ['Animate'] if (len(sets) == len(stages) == 1
                               and stage_for(project, sets[0], names)) else []
    if len(stages) == 1 and len(kinds) == 2 and any(kind in STRESSES for kind in kinds):
        return [] if show._stress_apart(project, names) else ['Map']
    if len(sets) == 2 and len(kinds) == 2:
        return [] if apart(project, *sets) else ['MAC']
    if 'matched_modes' in of:
        return ['Animate'] if show._matched_stages(project, names) is not None else []
    if len(stages) == 1 and frf and show._modal_frf_records(
            project[frf[0]], (records or {}).get(frf[0], [])) is not None:
        return ['Animate'] if show._driven_selection(project, names, records or {}) else []
    if len(stages) == 1 and len(history) == 1 and _holds_modal(project, history[0]):
        return ['Animate'] if len(sets) == 1 and len(kinds) == 3 else []
    if len(stages) == 1 and 'channel_table' in of and len(kinds) == 3:
        # the table's arrows and sensors on what the other two draw
        kinds = [kind for kind in kinds if kind != 'channel_table']
    if sorted(kinds) == ['channel_table', 'shape_set'] and apart(project, *names):
        return []
    if len(kinds) == 2:
        joint = JOINT.get(tuple(sorted(kinds)))  # type: ignore[arg-type]
        if joint:
            return list(joint)
    if len(set(kinds)) == 1 and kinds[0] in STACKED:
        return ['Stack']
    return []


def _holds_modal(project: Any, name: str) -> bool:
    """Whether a time history holds modal coordinates, which play through a shape set."""
    from hertzforge.core.validate import modal_coordinate

    return any(modal_coordinate(dof) is not None for dof in project[name].response_dof)


def _shape_views(project: Any, name: str, stage: bool) -> list[dict[str, Any]]:
    """A shape set's other views, each its own verb: the shell asks for one in
    `prefs.shape_view`, and clicking the default comes back. On its geometry (`stage`) the
    MAC's squares animate; alone it is the matrix, beside the values."""
    from .show import SHAPE_VALUES_CELL_LIMIT

    if stage:
        return [_row('show.mac', 'MAC', 'run')]
    shapes = project[name]
    count = int(shapes.num_shapes) * len(shapes.coordinate)
    return [_row('show.mac', 'MAC', 'run'),
            _row('show.values', 'Values', 'run',
                 '' if count <= SHAPE_VALUES_CELL_LIMIT
                 else f'{count:,} shape values, too many for a table')]


#: an action and the actions under it: the setting, or the reading, and what is computed
#: from it or acts on what it shows, so a list reads by what depends on what. Compute
#: PSDs is under Averaging because the averaging is what it computes with (Brandon,
#: 2026-11-17).
NESTS: dict[str, tuple[str, ...]] = {
    'project.set_averaging': ('project.detect_averaging', 'project.compute_psds',
                              'project.compute_cpsds', 'project.compute_frfs',
                              'project.compute_multiple_coherence', 'project.compute_spectra',
                              'project.geometry_from_motion',
                              'project.orientations_from_motion'),
    'project.resample_reading': ('project.resample',),
    # the labels copied from one object's channels pasted onto another's: under the rename
    # of one DOF, which it does for many at once
    'project.rename_dof': ('project.rename_dofs',),
    'project.shocks': ('project.detect_shocks', 'project.set_shock', 'project.remove_shock',
                       'project.pulse_check', 'project.compute_srs'),
    'project.time_statistics': ('project.kurtosis', 'project.amplitude_spectrum',
                                'project.overload'),
    'project.edit_specification': ('project.set_breakpoint', 'project.add_breakpoint',
                                   'project.remove_breakpoint', 'project.scale_specification',
                                   'project.specification_areas'),
    'project.realizability': ('project.make_realizable', 'project.conditioning'),
    'project.convert_to_specification': ('project.derive_specification',),
    'project.add_environment_event': ('project.edit_environment_event',
                                      'project.remove_environment_event'),
    'project.sensors': ('project.set_sensor_model', 'project.calibration_check'),
    'project.set_control': ('project.add_controller_settings',
                            'project.remove_controller_settings'),
    # two shape sets on two geometries, or a shape set and a geometry it is not on: what
    # reads how they are brought onto common DOFs is under DOF Mapping, which sets it, as the
    # spectra are under Averaging (Brandon, 2026-11-21)
    'project.set_projection': ('show.mac', 'project.projection_overlay', 'project.match_modes',
                               'project.add_matches', 'project.project_onto_basis',
                               'project.expand_modes'),
    # with nothing selected: the ways a file is brought in are under Import
    'self.import': ('project.rattlesnake_preview', 'project.import_rattlesnake_part',
                    'project.truncate_rattlesnake_file', 'project.text_preview',
                    'project.import_text'),
}
#: the groups that open with their actions showing: the ones most selections are made for
OPEN_AT_FIRST = frozenset({'project.set_averaging', 'project.set_projection'})
#: the acts every object has, on the object itself and its group, under one row that is
#: not an action
OBJECT_GROUP = 'group.object'
OBJECT_ROWS = ('project.save_as', 'self.units', 'project.set_role', 'self.name_group',
               'self.basis', 'self.unlink', 'self.recompute', 'self.copy', 'self.rename')
#: rows that are not actions and hold the ones that go together: its id, its words and
#: what is under it. Each stands where the first of its rows stood, the object's own last.
#: Auto Compute is the six per-test computations, one a kind of test (Brandon, 2026-11-17:
#: under one row, and no longer called Work Up).
HEADS: dict[str, tuple[str, tuple[str, ...]]] = {
    'group.calculus': ('Calculus', ('project.integrate', 'project.differentiate')),
    'group.auto_compute': ('Auto Compute', tuple(
        f'project.work_up_{test}' for test in ('sysid', 'random', 'shock', 'transient',
                                               'sine', 'modal'))),
    'group.index': ('Data Index', ('project.index_file', 'project.unindex_file',
                                   'project.verify_data_index')),
    'group.reports': ('Reports', ('project.generate_from_template', 'project.reports_from_runs',
                                  'project.series_report', 'project.attach_run_log')),
    'group.new': ('New', ('project.new_channel_table', 'project.new_geometry')),
    OBJECT_GROUP: ('Object', OBJECT_ROWS),
}


def nested(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with each one told what it is under (`NESTS`, `HEADS`).

    A row is put under an action only when that action is among them and can run: a
    row whose setting is not offered stays where it was. A row of `HEADS` is put under
    its head, a row of kind `group` that is not an action, which is added where the
    first of its rows stood (the object's own, `OBJECT_GROUP`, last). The rows keep
    their order; the shell draws a group's rows under it.

    Parameters
    ----------
    rows : list of dict
        The rows, as `_row` makes them.

    Returns
    -------
    list of dict
        The rows, a nested one with `under` (the id of the row it is under), an action
        that opens showing what is under it with `open`, and the head rows added.
    """
    ready = {row['id'] for row in rows if row.get('ready')}
    parent_of = {child: parent for parent, children in NESTS.items() for child in children}
    head_of = {child: head for head, (_words, children) in HEADS.items() for child in children}
    out: list[dict[str, Any]] = []
    placed: set[str] = set()
    for row in rows:
        parent = parent_of.get(row['id'])
        head = head_of.get(row['id'])
        if parent in ready and row['id'] != parent:
            row = {**row, 'under': parent}
        elif head is not None:
            row = {**row, 'under': head}
            if head != OBJECT_GROUP and head not in placed and row.get('ready'):
                # the row that holds them stands where the first of them stood
                placed.add(head)
                out.append(_row(head, HEADS[head][0], 'group'))
        if row['id'] in OPEN_AT_FIRST:
            row = {**row, 'open': True}
        out.append(row)
    if any(row.get('under') == OBJECT_GROUP and row.get('ready') for row in out):
        out.append(_row(OBJECT_GROUP, HEADS[OBJECT_GROUP][0], 'group'))
    return out


def _row(row_id: str, verb: str, kind: str, reason: str = '', **more: Any) -> dict[str, Any]:
    row = {'id': row_id, 'verb': verb, 'kind': kind, 'ready': not reason, **more}
    if reason:
        row['reason'] = reason
    return row


def _record_choices(project: Any, op: Operation, fill: dict[str, str],
                    picked: list[int]) -> dict[str, str] | None:
    """The records a one-record reading can be shown for, by number to label: those picked
    under its object, or every one when it is picked whole. None when there is only one, which
    the form does not ask. Two records with one label (an acceleration and a force at one
    DOF) give every label its quantity, and two that are still alike their number."""
    name = next((fill[p.name] for p in _object_params(op) if fill.get(p.name) in project), None)
    held = project[name] if name is not None else None
    count = getattr(held, 'num_records', 0)
    shown = sorted(picked) if picked else list(range(count))
    if len(shown) < 2:
        return None
    labels = {i: held.record_label(i) for i in shown}
    if len(set(labels.values())) < len(labels):
        labels = {i: f'{text} {held.ordinate_dim[i]}' for i, text in labels.items()}
    texts = list(labels.values())
    return {str(i + 1): f'{text}, record {i + 1}' if texts.count(text) > 1 else text
            for i, text in labels.items()}


def _op_row(op: Operation, reason: str = '', **more: Any) -> dict[str, Any]:
    return _row(op.id, verbs.VERBS[op.id], 'run', reason, modules=list(verbs.modules_of(op)),
                **more)


def _own_rows(project: Any, objects: list[str]) -> list[dict[str, Any]]:
    """The acts on the selection itself, which are the tree's and not operations."""
    one = objects[0] if len(objects) == 1 else None
    groups = project.object_groups
    grouped = next((g for g in groups if one in g['members']), None) if one else None
    stale = project.stale()
    rows = []
    if one and projects.kind_of(project[one]) == 'geometry':
        active = project.active_geometry == one
        rows.append(_row('self.activate', 'Make Active', 'self',
                         'It is the active geometry' if active else ''))
    # a time comparison's units are its sources', declared before it could be made
    units = [getattr(project[n], 'units_defined', None) for n in objects
             if projects.kind_of(project[n]) != 'time_comparison']
    if any(u is not None for u in units):
        issued = project.issued_as(one) if one else None
        rows.append(_row('self.units', 'Units', 'self', 'Select one object' if not one else
                         f'It is issued, as revision {issued[1]}, and does not change'
                         if issued else ''))
    # what is issued, or was made by a step, is not made again from here
    rows.append(_row('self.recompute', 'Recompute', 'self',
                     next(filter(None, map(project.refresh_refusal, filter(stale.get, objects))), '')
                     if any(n in stale for n in objects) else 'Nothing here is out of date'))
    if len(objects) > 1:
        rows.append(_row('self.link', 'Link', 'self'))
    not_grouped = '' if grouped else 'It is in no group' if one else 'Select one object'
    rows.append(_row('self.unlink', 'Unlink', 'self', not_grouped))
    basis = grouped is not None and grouped.get('role') == 'Basis'
    rows.append(_row('self.basis', 'Basis', 'self',
                     'Its group is the Basis' if basis else not_grouped))
    rows.append(_row('self.name_group', 'Name Group', 'self', not_grouped))
    rows.append(_row('self.copy', 'Duplicate', 'self'))
    rows.append(_row('self.rename', 'Rename', 'self', '' if one else 'Select one object'))
    # no Remove: Delete in the tree removes the selection (Brandon, 2026-11-10)
    return rows


def _project_rows(project: Any) -> list[dict[str, Any]]:
    """The acts on the project as a whole, with nothing selected."""
    return [_row('self.open', 'Open', 'self'), _row('self.import', 'Import', 'self'),
            _row('self.save', 'Save', 'self'),
            _row('self.recompute_all', 'Recompute All', 'self',
                 '' if any(not project.refresh_refusal(n) for n in project.stale())
                 else 'Nothing is out of date that can be recomputed')]


def _fit_refusal(project: Any, names: list[str], records: dict[str, list[int]]) -> str:
    """Why this FRF, with this shape set when one is chosen, cannot start a fit,
    in the words `fit.start` would refuse in."""
    from hertzforge.core.modal_fit import fit_refusal
    from hertzforge.core.shapes import ShapeSet

    objects = [project[name] for name in names]
    frf = next(name for name, obj in zip(names, objects) if not isinstance(obj, ShapeSet))
    shapes = next((obj for obj in objects if isinstance(obj, ShapeSet)), None)
    # an Edit Fit takes its set's own records, as the shell starts it
    return fit_refusal(project[frf], None if shapes is not None else records.get(frf) or None, shapes)


def _fit_rows(kinds: list[str], reason: str = '') -> list[dict[str, Any]]:
    """The fitting screen's way in, which is not an operation: an FRF to fit, or an
    FRF with the shape set to go on editing. Every fit is made on the fitting screen,
    one mode at a time; the band fit (`project.fit_modes`) is not offered (Brandon,
    2026-11-14)."""
    if kinds == ['frf']:
        return [_row('self.fit', 'Fit Modes', 'self', reason, modules=['modal'])]
    if sorted(kinds) == ['frf', 'shape_set']:
        return [_row('self.edit_fit', 'Edit Fit', 'self', reason, modules=['modal'])]
    return []


#: operations that take every history of two groups picked together, each group a set
#: (`Project.time_history_sets`), beside the two histories their object params take
SETS_OF_HISTORIES = frozenset({'project.compare_time_histories'})


def _sets_row(project: Any, op: Operation, names: list[str],
              records: dict[str, list[int]]) -> dict[str, Any]:
    """The row of an operation in `SETS_OF_HISTORIES` for more than two objects picked:
    ready when they are every history of two groups, each group a set, and otherwise off
    with the core's reason."""
    if any(records.get(name) for name in names):
        return _op_row(op, 'Pick whole histories to compare two groups')
    try:
        tests, models = project.time_history_sets(*names)
    except ValueError as error:
        said = str(error)
        return _op_row(op, said[0].upper() + said[1:])
    fill = {'first': tests[0], 'second': models[0], 'first_more': '\n'.join(tests[1:]),
            'second_more': '\n'.join(models[1:]), 'first_records': '', 'second_records': ''}
    return _op_row(op, fill=fill, omit=list(fill))


#: operations on one time history that also take several picked together: the first is
#: previewed, and Apply makes a copy of each with the same settings, into a group of their own
#: (`Project.filter_histories`, `Project.rescale_histories`)
SEVERAL_HISTORIES = frozenset({'project.set_filter', 'project.rescale',
                               'project.geometry_from_motion',
                               'project.orientations_from_motion', 'project.rename_dofs'})
#: of those, the ones that read their histories together and take one geometry beside
#: them, as the param named: the nodes already placed (`Project.motion_orientations`)
GEOMETRY_BESIDE = {'project.orientations_from_motion': 'known'}
#: operations on one set of spectra that also take several picked together as one set, all PSDs
#: or all SRSs, and a derivation beside them, as the param named: the one it is a step of
SEVERAL_SPECTRA = {'project.derive_specification': 'derivation'}
# combining, shaping and margins for a random event
SEVERAL_SPECTRA['project.combine_sources'] = 'derivation'
# specify, several shakers (ops_specify_mimo): the matrices of an event, averaged
SEVERAL_SPECTRA |= {'project.derive_reference_matrix': 'derivation',
                    'project.derive_limit_rebuild': 'derivation'}


def _spectra_row(op: Operation, names: list[str], kinds: list[str],
                 records: dict[str, list[int]]) -> dict[str, Any] | None:
    """The row of an operation in `SEVERAL_SPECTRA` for several objects picked, filled as
    `_several_row` fills one; no row unless they are two or more of one kind it takes, and at
    most one derivation."""
    beside = SEVERAL_SPECTRA[op.id]
    param = {p.name: p for p in op.params}
    records_of = [n for n, kind in zip(names, kinds, strict=True) if kind in param[beside].kinds]
    spectra = [n for n in names if n not in records_of]
    found = {kind for n, kind in zip(names, kinds, strict=True) if n in spectra}
    if len(records_of) > 1 or len(spectra) < 2 or len(found) != 1 \
            or not found <= set(param['source'].kinds):
        return None
    fill = {'source': spectra[0], 'more': '\n'.join(spectra[1:]),
            'records': picks_text(records.get(spectra[0], [])),
            'more_records': '\n'.join(picks_text(records.get(n, [])) for n in spectra[1:])}
    if records_of:
        fill[beside] = records_of[0]
    fill = {**{p.name: '' for p in _object_params(op) if p.optional}, **fill}
    # a matrix is read whole, so its operations have no records to fill
    fill = {name: value for name, value in fill.items() if name in param}
    return _op_row(op, fill=fill, omit=list(fill))


def _several_row(op: Operation, names: list[str], kinds: list[str],
                 records: dict[str, list[int]]) -> dict[str, Any] | None:
    """The row of an operation in `SEVERAL_HISTORIES` for several objects picked: the first
    history its source and the rest in `more`, the records picked under each in `records`
    and `more_records` where it reads them; no row unless every object is a time history,
    but for the one geometry an operation in `GEOMETRY_BESIDE` takes with them."""
    beside = GEOMETRY_BESIDE.get(op.id)
    stage = [name for name, kind in zip(names, kinds, strict=True) if kind == 'geometry']
    if beside and len(stage) == 1:
        kinds = [kind for kind in kinds if kind != 'geometry']
        names = [name for name in names if name != stage[0]]
    if any(kind != 'time_history' for kind in kinds) or len(names) < 2:
        return None
    fill = {'source': names[0], 'more': '\n'.join(names[1:])}
    if beside and len(stage) == 1:
        fill[beside] = stage[0]
    params = {p.name for p in op.params}
    fill.update({p.name: '' for p in _object_params(op) if p.optional and p.name not in fill})
    if 'more_records' in params:
        fill['records'] = picks_text(records.get(names[0], []))
        fill['more_records'] = '\n'.join(picks_text(records.get(name, [])) for name in names[1:])
    # the preview draws the first history's first record, as it does for one picked whole
    return _op_row(op, fill=fill, omit=[*fill, *({'record'} & params)])


def _merge_row(project: Any, op: Operation, names: list[str],
               kinds: list[str]) -> dict[str, Any] | None:
    """Merge for more than two objects picked: the first two its First and Second and the
    rest its And, run at once as for two, and off with the core's reason when they do not
    merge. No row when they are of more than one kind, as for two."""
    from hertzforge.core.merge import mergeable

    if len(set(kinds)) > 1:
        return None
    said = mergeable([project[name] for name in names])
    if said:
        return _op_row(op, said[0].upper() + said[1:])
    fill = {'first': names[0], 'second': names[1], 'more': '; '.join(names[2:]), 'name': ''}
    return _op_row(op, fill=fill, omit=list(fill), instant=True)


def _current(project: Any, chosen: list[Chosen], records: dict[str, list[int]],
             part: dict[str, Any] | None, residual: frozenset[str] = frozenset()
             ) -> dict[str, Any]:
    from .ops_files import export_formats
    from .server import OPERATIONS

    names = [c[0] for c in chosen]
    kinds = [c[1] for c in chosen]
    rows = [_row(f'show.{verb.lower()}', verb, 'default')
            for verb in defaults(project, kinds, names, records)]
    if kinds == ['shape_set']:
        rows += _shape_views(project, names[0], False)
    elif sorted(kinds) == ['geometry', 'shape_set'] and rows:
        rows += _shape_views(project, names[kinds.index('shape_set')], True)
    if kinds == ['frf'] or sorted(kinds) == ['frf', 'shape_set']:
        rows += _fit_rows(kinds, _fit_refusal(project, names, records))
    if not chosen:
        rows += _project_rows(project)
    where = verbs.part_key(part)
    for op in _rows_of(OPERATIONS):
        homes = verbs.homes_of(op.id)
        beside = where == 'group' and op.id in GROUPS_BESIDE
        if op.id in verbs.UNOFFERED or (
                not beside and (where not in homes if homes else bool(where))):
            continue
        if not chosen:
            if not _object_params(op):
                # a new geometry or channel table asks for nothing: it is made at once and
                # renamed in the tree
                more = {'instant': True} if op.id in INSTANT else {}
                rows.append(_op_row(op, fill={}, **more))
            continue
        fill, lacks = filled_by(project, op, chosen)
        if fill is None and lacks:
            rows.append(_op_row(op, lacks))
            continue
        if fill is None and op.id in _ONE_TYPE and len(chosen) > 2:
            many = _merge_row(project, op, names, kinds)
            if many is not None:
                rows.append(many)
            continue
        if (fill is None and op.id in SETS_OF_HISTORIES and len(chosen) > 2
                and set(kinds) == {'time_history'}):
            rows.append(_sets_row(project, op, names, records))
            continue
        if fill is None and op.id in SEVERAL_HISTORIES and len(chosen) > 1:
            several = _several_row(op, names, kinds, records)
            if several is not None:
                rows.append(several)
            continue
        if fill is None and op.id in SEVERAL_SPECTRA and len(chosen) > 1:
            several = _spectra_row(op, names, kinds, records)
            if several is not None:
                rows.append(several)
            continue
        if fill is None:
            # a geometry an operation reads through an object is no param of its own
            read = [k for k in kinds if k != 'geometry'] if op.id in READS else kinds
            if _kinds_fit(op, kinds) or _kinds_fit(op, read):
                rows.append(_op_row(op, _why_not(op, kinds) or 'It cannot take this selection'))
            continue
        if _mixes_types(op, kinds):
            continue
        if op.id in REAL_SETS_ONLY and any(kind == 'shape_set' and project[name].is_complex
                                           for name, kind in zip(names, kinds)):
            rows.append(_op_row(op, 'A complex shape set cannot carry real data'))
            continue
        reason = _will_not_take(project, op, fill)
        if reason:
            rows.append(_op_row(op, reason))
            continue
        if op.id in NEEDS_NODES and not project[fill['geometry']].num_nodes:
            rows.append(_op_row(op, 'It has no nodes yet: mesh it first'))
            continue
        # what is picked under a listed object fills its own params (`PICKED`, and a
        # `<object param>_records` param, `ops_project.picks_param`), after the rows below
        # settle which object is which, and never another object's
        explicit = {**PICKED.get(op.id, {}),
                    **{p.name: p.name.removesuffix('_records') for p in op.params
                       if p.name.endswith('_records')
                       and p.name.removesuffix('_records') in fill}}
        picks = [records.get(name, []) for key, name in fill.items()
                 if key not in set(explicit.values())]
        # an action runs on what is picked in the tree: the channels, records or rows it
        # would have asked for by number are the ones picked under the object, every one
        # of them when the object is selected whole, and its form has no field for them
        # (Brandon, 2026-11-17)
        picked = next((r for r in picks if r), [])
        # an object the operation could also take is picked in the tree beside the others: the
        # form never lists one that is not picked, and one left from another time is cleared
        unpicked = [p.name for p in _object_params(op) if p.optional and p.name not in fill]
        fill.update(dict.fromkeys(unpicked, ''))
        unasked = [*explicit, *unpicked]
        named: dict[str, dict[str, str]] = {}
        for param in op.params:
            if param.name in explicit:
                continue
            if param.name == GROUPS_BESIDE.get(op.id, ('', ''))[1]:
                fill[param.name] = (', '.join(str(i) for i in verbs.picked_ids(part))
                                    if beside else '')
                unasked.append(param.name)
            elif param.name in PICKED_LISTS and param.type == 'string':
                fill[param.name] = picks_text(picked) if picked else ''
                unasked.append(param.name)
            elif op.id in SETS_OF_HISTORIES and param.name in ('first_more', 'second_more'):
                # two histories picked: no set has more than its one
                fill[param.name] = ''
                unasked.append(param.name)
            elif op.id in _ONE_TYPE and param.name in ('more', 'name'):
                # two objects picked: there are no more to name, and the merge keeps the
                # first one's name, renamed in the tree like anything else
                fill[param.name] = ''
                unasked.append(param.name)
            elif (op.id in SEVERAL_HISTORIES or op.id in SEVERAL_SPECTRA) \
                    and param.name in ('more', 'more_records'):
                # one picked: there are no more
                fill[param.name] = ''
                unasked.append(param.name)
            elif param.name in PICKED_ONE and param.type == 'integer':
                # Create Spec draws a channel of the sheet it makes, numbered among the
                # rows picked, not a row of the table
                if picked and op.id != 'project.create_specification':
                    fill[param.name] = str(picked[0] + 1)
                choices = (_record_choices(project, op, fill, picked)
                           if op.id in CHOOSES_RECORD else None)
                if choices:
                    named[param.name] = choices
                else:
                    unasked.append(param.name)
            elif param.name == 'picked':
                # an operation on one channel that runs on every channel picked
                # (`parsing.each_picked`): the param that numbers its one channel is not
                # asked for either. A `row` is not taken for a channel anywhere else: a
                # breakpoint's row is a breakpoint.
                fill['picked'] = picks_text(picked) if picked else ALL_PICKED
                unasked += ['picked', getattr(op.run, 'picked_key', 'record')]
        if picked and 'specification' in fill and any(p.name == 'channels' for p in op.params):
            # a sheet is of channels, and what is picked under a specification is records:
            # the sheet's channels are those of the autospectra picked, by name, and the
            # channel it draws the bands of is the first of them
            from hertzforge.core.data import autospectrum

            held = project[fill['specification']]
            channels = [str(held.response_dof[i]) for i in picked if autospectrum(held, i)]
            if not channels:
                rows.append(_op_row(op, 'It needs an autospectrum among the records picked',
                                    fill=fill))
                continue
            fill['channels'] = ', '.join(channels)
            if 'drawn' in fill:
                fill['drawn'] = '1'
        holder = fill.get(RESIDUAL.get(op.id, ''))
        if holder is not None:
            # the Residual is read with the modes: picked under the object, or the object
            # selected whole when it has one; picked alone it has no modes to go with
            if holder in residual and not records.get(holder):
                rows.append(_op_row(op, 'Pick the modes to go with the Residual, or the '
                                        'object whole', fill=fill))
                continue
            carried = holder in residual or (
                not records.get(holder) and residual_index(project, holder) is not None)
            # a row's fill is text, a boolean's 'true' or 'false' (`Param.coerce`)
            fill['residual'] = 'true' if carried else 'false'
            unasked.append('residual')
        if beside:
            said = _groups_beside(project, op, kinds, names, verbs.picked_ids(part))
            if said:
                rows.append(_op_row(op, said, fill=fill, part=True))
                continue
        elif where in ('mate', 'solid', 'group') and part:
            # what is picked in the tree is what the row acts on
            picked = verbs.picked_ids(part)
            if op.id in verbs.TOGETHER.get(where, ()) and len(picked) < 2:
                continue  # offered on two picked together
            if any(p.name == where for p in op.params):
                if len(picked) > 1:
                    rows.append(_op_row(op, f'Pick one {where} in the tree', fill=fill, part=True))
                    continue
                fill[where] = str(part['id'])
            if any(p.name == f'{where}s' for p in op.params):
                fill[f'{where}s'] = ', '.join(str(i) for i in picked)
            if (op.id == 'project.remove_internal_nodes'
                    and not _holds_solids(project[fill['geometry']], picked)):
                rows.append(_op_row(op, f'{"They have" if len(picked) > 1 else "It has"} no '
                                        'solid elements', fill=fill, part=True))
                continue
            if op.id == 'project.separate_solids' and not _made_of(project, fill['geometry'], picked):
                rows.append(_op_row(op, 'It is not a boolean or a pattern', fill=fill, part=True))
                continue
        if where == 'family' and any(p.name == 'family' for p in op.params):
            fill['family'] = str(part['id'])
        more: dict[str, Any] = {'part': True} if homes or beside else {}
        if roles := _roles(project, op, names):
            more['roles'] = roles
            unasked = [name for name in unasked if name not in roles]
        if op.id in GROUPS_BESIDE:
            more.update(_reads(project, op, fill, verbs.picked_ids(part) if beside else []))
        if unasked:
            more['omit'] = list(dict.fromkeys(unasked))
        if named:
            more['labels'] = named
        if where and part:
            # what the pick fills is not asked again: the groups, solids or mates picked are
            # the ones it acts on, and more are picked in the tree (Brandon, 2026-11-10)
            picked_fields = [key for key in dict.fromkeys(
                (where, f'{where}s', 'family')) if key in fill]
            if picked_fields:
                more['omit'] = [*more.get('omit', []), *picked_fields]
        if op.id == 'project.view_entities':
            # a part's Edit opens its own table (Brandon, 2026-11-13)
            fill['kind'] = {'part:nodes': 'nodes', 'part:coordinate_systems': 'coordinate_systems',
                            'family': 'elements', 'group': 'groups'}[where]
            # every field filled, so the row opens the table at once rather than a form
            fill.setdefault('family', '')
            fill.setdefault('groups', '')
            fill.setdefault('cs', -1)
            fill.setdefault('together', '')
            fill.setdefault('whole', False)
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), 'kind', 'family',
                                               'groups', 'cs', 'together', 'whole']))
        if op.id == 'project.add_node':
            # the form names its coordinates as the placement system it holds does
            from .ops_geometry import coordinate_fields

            fields = coordinate_fields(project[fill['geometry']])
            if fields:
                more['fields'] = {'placement_cs': fields}
        if op.id == 'project.mesh_solids' and where == 'solid':
            # the solids picked, all at one size: the size they are likely to hold at,
            # as shells when every one is flat
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), 'solids', 'sizes', 'detect']))
            fill.update(_mesh_fill(project, fill['geometry'], verbs.picked_ids(part)))
        if (op.id == 'project.group_properties' and where == 'group'
                and not _shells_among(project[fill['geometry']], verbs.picked_ids(part))):
            # a thickness is a shell's: a group of solid or beam elements is not asked for one
            more['omit'] = [*more.get('omit', []), 'thickness']
        if op.id in PICKED_INSTANT:
            # what is picked is all it needs: it runs at once (Brandon, 2026-12-02 for Merge,
            # 2026-12-20 for Strain/Stress)
            more['instant'] = True
        if op.id in _ONE_TYPE:
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), 'first', 'second']))
        if where == 'solids' and op.id in _adds():
            # a shape is made at once and then edited (Brandon, 2026-11-10)
            more['instant'] = True
        if where == 'family' and op.id == 'project.add_element_group':
            # a family's group is made at once, numbered next and unnamed: it is renamed
            # in the tree
            more['instant'] = True
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), 'name', 'id', 'family']))
        if op.id == 'project.remove_internal_nodes':
            # what is reduced is what is picked in the tree, the set too: the form never
            # offers one (Brandon, 2026-12-11)
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), 'shapes', 'groups']))
        if op.id == 'project.save_as':
            more['formats'] = export_formats(project[fill['object']])
            if fill['geometry']:
                # a geometry picked beside the object is written in the file: an Exodus file is
                # the only one that holds both, and only on the geometry the object goes with
                more['formats'] = [f for f in more['formats'] if f['value'] == 'exodus']
                if (not more['formats'] or stage_for(project, fill['object'],
                                                     [fill['geometry']]) is None):
                    continue
            elif 'geometry' not in kinds:
                more['formats'] = [f for f in more['formats'] if f['value'] != 'exodus']
        if op.id == 'project.mate_surfaces':
            # one pane makes a mate from the groups picked and edits the mate picked
            # (Brandon, 2026-11-11)
            if where == 'mate':
                fill.update(_mate_fill(project[fill['geometry']], int(fill['mate'])))
                more['omit'] = [*more.get('omit', []), 'groups', 'tolerance', 'patch']
                rows.append({**_op_row(op, fill=fill, **more), 'verb': 'Edit'})
                continue
            more['omit'] = [*more.get('omit', []), 'mate']
        if op.id == 'project.set_projection':
            fill.update(_projection_fill(project, fill))
            words = _direction_words(project, fill['first'], fill['second'])
            if len(words) > 1:
                more['labels'] = {'direction': words}
            else:
                # one way can be made: there is nothing to choose, so nothing is asked
                more['omit'] = [*more.get('omit', []), 'direction']
        if op.id in ('project.project_onto_basis', 'project.expand_modes'):
            from hertzforge.core.channel_table import ChannelTable
            from hertzforge.core.geometry import Geometry
            from hertzforge.core.shapes import ShapeSet
            from hertzforge.project import mapping_why

            method = 'reduction' if op.id == 'project.project_onto_basis' else 'expansion'
            if op.id == 'project.project_onto_basis' and isinstance(project[fill['onto']],
                                                                    Geometry):
                # onto a geometry's nodes at the distance DOF Mapping keeps, asking nothing
                fill.update(_projection_fill(project, {'first': fill['source'],
                                                       'second': fill['onto']},
                                             distance_only=True))
                more['omit'] = [*more.get('omit', []), 'direction', 'distance']
                more['verb'] = 'Reduce'
            elif isinstance(project[fill['onto']], ShapeSet):
                # two sets go the way DOF Mapping maps them, and ask nothing: Reduce takes the
                # set whose nodes are matched at the other's DOFs, and Expand fits the other
                # there with its modes
                source, onto = _mapped(project, fill['source'], fill['onto'], method)
                fill.update({'source': source, 'onto': onto,
                             **_projection_fill(project, {'first': source, 'second': onto},
                                                distance_only=True)})
                more['omit'] = [*more.get('omit', []), 'direction', 'distance']
                more['verb'] = 'Reduce' if method == 'reduction' else 'Expand'
            elif op.id == 'project.project_onto_basis':
                more['omit'] = [*more.get('omit', []), 'direction']
            why = '' if (method == 'reduction' and isinstance(project[fill['onto']], ChannelTable)
                         ) else mapping_why(project, fill['source'], fill['onto'], method)
            if why:
                rows.append(_op_row(op, why, fill=fill))
                continue
        for param, held in explicit.items():
            # what is picked under the object the param reads, every item of one picked whole;
            # a param that numbers one record takes the first picked
            items = records.get(fill.get(held), [])
            if param in PICKED_ONE:
                if items:
                    fill[param] = str(items[0] + 1)
            else:
                fill[param] = picks_text(items) if items else ''
        if op.id in MATCHED and 'distance' not in more.get('omit', ()):
            fill.update(_match_fill(project, op.id, fill))
        if op.id == 'project.set_averaging':
            fill.update(_averaging_fill(project, fill.get('source')))
        if op.id == 'project.set_truncation':
            fill.update(_truncation_fill(project, fill.get('source')))
        if op.id == 'project.set_time_comparison_window':
            from .ops_time_compare import test_and_model

            # the form opens on the window the comparison holds and is drawn at once with it,
            # before the settings it would otherwise read could reach it
            held = project[fill['source']]
            fill.update({'start': repr(held.start), 'stop': repr(held.stop)})
            stages = [name for name, kind in zip(names, kinds, strict=True) if kind == 'geometry']
            if stages:
                fill['geometry'], fill['fem'] = test_and_model(project, fill['source'], stages)
            else:
                # no geometry to draw the scores on: the reading says to select one
                more['omit'] = [*more.get('omit', []), 'correlation']
        if op.id == 'project.set_filter':
            fill.update(_filter_fill(project, fill.get('source')))
        if op.id == 'project.generate_signal':
            offered, unread = _signal_kinds(op, project[fill['source']])
            fill['kind'] = next(iter(offered))
            more['labels'] = {**more.get('labels', {}), 'kind': offered}
            more['omit'] = list(dict.fromkeys([*more.get('omit', []), *unread]))
        if op.id == 'project.set_shock':
            fill.update(_shock_fill(project, fill.get('history')))
        if op.id == 'project.drive_points':
            # it picks the drive points in the tree and asks nothing: the plot of what is picked
            # draws them, and they stay picked when a shape set is selected beside them
            # (Resynthesis of the drive points alone)
            from hertzforge.core.data import Psd, drive_point_records

            data = project[fill['data']]
            # on a density the records it picks are the autospectra, and the row says so
            said = {'verb': 'Autospectra'} if isinstance(data, Psd) else {}
            if data.reference_dof is None:
                rows.append({**_op_row(op, 'It has no references', fill=fill), **said})
                continue
            found = drive_point_records(data, records.get(fill['data']) or None)
            if not found:
                what = 'autospectra' if isinstance(data, Psd) else 'drive points'
                among = ' among the records picked' if records.get(fill['data']) else ''
                rows.append({**_op_row(op, f'It has no {what}{among}', fill=fill), **said})
                continue
            more['picks'] = {fill['data']: found}
            more.update(said)
        if op.id == 'project.reciprocal_pairs':
            # it picks the pairs in the tree, as Drive Points does, and draws them a pair to a
            # color, so a shape set picked next resynthesizes those records alone
            from hertzforge.core.data import reciprocal_pairs

            picked = records.get(fill['frf']) or None
            found = reciprocal_pairs(project[fill['frf']], picked)
            if not found:
                among = ' among the records picked' if picked else ''
                rows.append(_op_row(op, f'It has no reciprocal pairs{among}', fill=fill))
                continue
            more['picks'] = {fill['frf']: sorted(r for a, b, _sign in found for r in (a, b))}
        if op.id in LIVE or op.id in SHOWN_LIVE:
            more['live'] = True
        if op.id in SHOWN_LIVE:
            more['shows'] = True
        if op.id in OPENS and not where:
            more['opens'] = True
        said = more.pop('verb', None)
        rows.append({**_op_row(op, fill=fill, **more), **({'verb': said} if said else {})})
    if where == 'solid' and part and len(verbs.picked_ids(part)) == 1:
        edit = _solid_edit_row(project, names[0], part['id'], OPERATIONS)
        if edit is not None:
            rows = [edit, *(row for row in rows if row['id'] != 'project.edit_solid')]
    # a part picked is acted on by its own rows; the geometry's are its row's
    if chosen and not where:
        rows += _own_rows(project, names)
    table: dict[str, Any] = {'kinds': kinds, 'rows': nested(rows)}
    if where:
        table['parts'] = [where] * len(verbs.picked_ids(part))
    return table


def _adds() -> set[str]:
    from .ops_solids import ADD_OF_KIND

    return set(ADD_OF_KIND.values())


def _solid_edit_row(project: Any, geometry: str, solid_id: Any,
                    operations: Iterable[Operation]) -> dict[str, Any] | None:
    """A solid picked: its shape's Add, as Edit, filled with the solid's own values in the
    display units, each change applied as it is made (`live`). None for a boolean or a
    pattern, which Edit Solid changes."""
    from hertzforge.core import solids

    from . import display_units
    from .ops_solids import ADD_OF_KIND, solid_fill

    held = project[geometry]
    try:
        item = solids.solid(held, int(solid_id))
    except (KeyError, ValueError):
        return None
    op = next((o for o in operations if o.id == ADD_OF_KIND.get(item.kind)), None)
    if op is None:
        return None
    scale = display_units.words_in('length')[1] if held.units_defined else 1.0
    row = _op_row(op, fill={'geometry': geometry, **solid_fill(item, scale)}, part=True,
                  live=True)
    row['verb'] = 'Edit'
    return row


def _mate_fill(geometry: Any, mate_id: int) -> dict[str, str]:
    """Mate Surfaces opened on a kept mate: its name and how it holds, each stiffness in
    the display units."""
    from hertzforge.core import mates

    from . import display_units

    try:
        mated = mates.find(geometry, mate_id)
    except ValueError:
        return {}
    fill = {'name': mated.name, 'normal': mated.normal_mode, 'shear': mated.shear_mode}
    scale = display_units.words_in('force/length')[1]
    for side in ('normal', 'shear'):
        if getattr(mated, f'{side}_mode') == 'stiffness':
            fill[f'{side}_stiffness'] = f'{getattr(mated, f"{side}_stiffness") * scale:.6g}'
    return fill


def _mesh_fill(project: Any, geometry: str, ids: list[Any]) -> dict[str, str]:
    """Mesh's element type and size for the solids picked: shells for flat parts, else
    hexes, and the size they are likely to hold at, in the display units."""
    from hertzforge.core import solids

    from . import display_units
    from .ops_solids import likely_size

    held = project[geometry]
    picked = [int(i) for i in ids]
    elements = 'quads' if all(solids.is_flat(held, i) for i in picked) else 'hexes'
    fill = {'elements': elements}
    try:
        size = likely_size(held, picked, elements)
    except (ValueError, KeyError):
        return fill
    scale = display_units.words_in('length')[1] if held.units_defined else 1.0
    fill['size'] = f'{size * scale:.4g}'
    return fill


def _pair_why(project: Any, first: str, second: str) -> str:
    """Why two shape sets have no projection to set: one geometry between them, or none
    (`project.projection_why`); '' when either can be projected onto the other. A shape set
    and a geometry by whether the set can be reduced onto its nodes."""
    from hertzforge.core.geometry import Geometry
    from hertzforge.project import projection_why

    if isinstance(project[second], Geometry):
        return projection_why(project, first, second)
    ways = [projection_why(project, first, second), projection_why(project, second, first)]
    return '' if not all(ways) else ways[0]


def _direction_words(project: Any, first: str, second: str) -> dict[str, str]:
    """DOF Mapping's ways for a pair, worded after it, only the ones that can be made
    (`project.projection_why`): whose nodes are matched to whose DOFs. A shape set beside a
    geometry goes one way, the set's nodes matched to the geometry's."""
    from hertzforge.core.geometry import Geometry
    from hertzforge.project import projection_why

    out = {}
    for key, (a, b) in (('named', (first, second)), ('reversed', (second, first))):
        if isinstance(project[a], Geometry) or projection_why(project, a, b):
            continue
        at = 'nodes' if isinstance(project[b], Geometry) else 'DOFs'
        out[key] = f'{a} at the {at} of {b}'
    return out


def _mapped(project: Any, first: str, second: str, method: str) -> tuple[str, str]:
    """(the set acted on, the other) for Reduce or Expand of two shape sets, as the pair's DOF
    mapping goes: Reduce takes the set whose nodes are matched at the other's DOFs, and Expand
    fits the other set at those DOFs and takes it to the first one's."""
    source, onto, _distance = project.projection_of(first, second)
    return (source, onto) if method == 'reduction' else (onto, source)


def _signal_kinds(op: Operation, source: Any) -> tuple[dict[str, str], list[str]]:
    """(the kinds of signal `source` can make, with their words; the fields Generate Signal
    does not ask for it): a spectrum holds the band and level a channel table is asked for,
    and a kind is not asked where there is only one."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.signals import kinds_for

    kinds = kinds_for(source)
    words = {str(option.value): option.label
             for param in op.params if param.name == 'kind' for option in param.options
             if option.value in kinds}
    unread = [] if isinstance(source, ChannelTable) else ['low', 'high', 'level']
    return words, [*unread, *(['kind'] if len(words) == 1 else [])]


def _filter_fill(project: Any, name: str | None) -> dict[str, str]:
    """The Filter form's fields for the history `name`: the filter it holds, or the one
    suggested for its sample rate when it has none (`TimeHistory.suggest_filtering`), so the
    form opens on a filter this history can take and its plot has a pass band to drag. The
    edge a filter does not have is filled a decade inside the other, where a change of kind
    then starts. Nothing for an object that is not a time history, or one whose samples
    are not evenly spaced, which the form's own refusal says."""
    from hertzforge.core.data import TimeHistory

    if name is None or name not in project or not isinstance(project[name], TimeHistory):
        return {}
    history = project[name]
    try:
        held = history.filtering or history.suggest_filtering()
    except ValueError:
        return {}
    low = held.low if held.low is not None else held.high / 10.0
    high = held.high if held.high is not None else min(held.low * 10.0,
                                                       history.sample_rate / 2.5)
    return {'kind': held.kind, 'low': f'{low:.12g}', 'high': f'{high:.12g}',
            'order': str(int(held.order))}


def _shock_fill(project: Any, name: str | None) -> dict[str, str]:
    """The Mark Shock form's fields for the history `name`: its first window as it
    stands, so the form opens on a window the record has and running it unchanged moves
    nothing. With none marked it opens on shock 1 over the first tenth of the record, on
    the record's own clock, which a record that does not start at zero needs. Nothing for
    an object that is not a time history, or a record too short to hold a window."""
    from hertzforge.core.data import TimeHistory

    if name is None or name not in project or not isinstance(project[name], TimeHistory):
        return {}
    history = project[name]
    times = history.abscissa
    if len(times) < 2:
        return {}
    origin = float(times[0])
    if history.shocks:
        first = history.shocks[0]
        start, stop = origin + first.start, origin + first.stop
    else:
        start, stop = origin, origin + (float(times[-1]) - origin) / 10.0
    return {'shock': '1', 'start': f'{start:.12g}', 'stop': f'{stop:.12g}'}


def _truncation_fill(project: Any, name: str | None) -> dict[str, str]:
    """The Truncation form's fields for the history `name`: the span it holds, or its whole
    record when it has none, which is where the span on its plot starts
    (`TimeHistory.suggest_truncation`). So the form opens on each history's own span and
    not on the last history's. Nothing for an object that is not a time history."""
    from hertzforge.core.data import TimeHistory

    if name is None or name not in project or not isinstance(project[name], TimeHistory):
        return {}
    history = project[name]
    held = history.truncation or history.suggest_truncation()
    # to the last digit: a stop rounded up would lie past the record's last sample
    return {'start': repr(held.start), 'stop': repr(held.stop)}


def _averaging_fill(project: Any, name: str | None) -> dict[str, str]:
    """The Averaging form's fields for the history `name` as its spectra would be computed
    now (`Project.averaging_in_use`), so the form opens on each history's own frames and
    not on the last history's. Nothing for an object that is not a time history. The
    detector runs here only for a history of one capture with none set, while it is the
    one picked."""
    from hertzforge.core.data import TimeHistory

    from .ops_settings import DETREND, FRAME, FRAMES, OVERLAP, START, WINDOW

    if name is None or name not in project or not isinstance(project[name], TimeHistory):
        return {}
    try:
        used = project.averaging_in_use(name)
    except ValueError:
        # a record the detector cannot frame: Compute PSDs says why when it is asked, and the
        # form opens on its own defaults rather than on the last history's values
        return {p.name: str(p.default) for p in (FRAME, OVERLAP, WINDOW, FRAMES, START, DETREND)}
    return {'frame_length': str(int(used.frame_length)), 'overlap': f'{used.overlap:.12g}',
            'window': str(used.window), 'frames': str(int(used.frames)),
            'start': f'{used.start:.12g}', 'detrend': str(used.detrend)}


def _projection_fill(project: Any, fill: dict[str, str], distance_only: bool = False
                     ) -> dict[str, str]:
    """DOF Mapping's form for a pair as it is mapped now (`Project.projection_of`): whose
    nodes are matched to whose DOFs, and the node match distance it keeps in the display
    units, or 0 for 2 % of the target's size when it keeps none."""
    from . import display_units

    first, second = fill['first'], fill['second']
    source, _onto, distance = project.projection_of(first, second)
    out = {} if distance_only else {'direction': 'named' if source == first else 'reversed'}
    if distance is None:
        return {**out, 'distance': '0'}
    defined = project.geometry_for(source)[1].units_defined
    scale = display_units.words_in('length')[1] if defined else 1.0
    return {**out, 'distance': f'{distance * scale:.6g}'}


#: the projections whose node match tolerance, a distance, the row fills in
MATCHED = frozenset(('project.project_onto_basis',
                     'project.project_onto_channels', 'project.expand'))


def _match_fill(project: Any, op_id: str, fill: dict[str, str]) -> dict[str, str]:
    """A projection's node match tolerance as its form opens: the distance 2 % of the
    target's size comes to for the pair the row projects (`Project.match_distance`), in
    the display units, or in the model's own when its units are not defined. Nothing when
    the pair would not be projected: one geometry between them, or none."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.shapes import ShapeSet

    from . import display_units

    if op_id == 'project.expand':
        # a record through a shape set matches no nodes: only a table on another geometry does
        if not isinstance(project.get(fill['shapes']), ChannelTable):
            return {}
        basis = project.modal_basis(fill['source'])
        if basis is None:
            return {}
        pair = (basis, fill['shapes'])
    elif isinstance(project[fill['onto']], ShapeSet) if 'onto' in fill else False:
        # two sets: the distance is the pair's projection's, filled with it
        return {}
    else:
        pair = (fill['source'], fill.get('onto') or fill['table'])
        if fill.get('direction') == 'reversed':
            pair = pair[::-1]
    distance = project.match_distance(*pair)
    if distance is None:
        return {}
    defined = project.geometry_for(pair[0])[1].units_defined
    scale = display_units.words_in('length')[1] if defined else 1.0
    return {'distance': f'{distance * scale:.4g}'}


def _shells_among(geometry: Any, groups: list[Any]) -> bool:
    """Whether any of these element groups holds shells (face elements)."""
    import numpy as np

    from hertzforge.core.geometry import ELEMENT_TYPES

    held = np.isin(np.asarray(geometry.elem_group, dtype=int), [int(g) for g in groups])
    kinds = np.unique(np.asarray(geometry.elem_type, dtype=int)[held])
    return any(ELEMENT_TYPES.get(int(k), ('', 0, ''))[2] == 'face' for k in kinds)


def _why_not(op: Operation, kinds: list[str]) -> str:
    for param in _object_params(op):
        when = VERB_WHEN.get(param.verb)
        if when and any(k in when[0] for k in kinds) and when[1]:
            return when[1]
    return ''


#: a kind of object, and a kind it does more with that no param of an action names
#: (`selection.READS`, and the views on a geometry)
_BESIDE = {'shape_set': ('geometry', 'channel_table'), 'element_shape_set': ('geometry',),
           'element_stress': ('geometry',), 'stress_comparison': ('geometry',),
           'matched_modes': ('geometry',), 'time_comparison': ('geometry',),
           'channel_table': ('geometry',), 'time_history': ('channel_table',)}


def _more(project: Any, kinds: list[str], names: list[str]) -> list[str]:
    """The kinds of object the project holds that the selection could do more with, for one
    line under its actions: which objects to pick is learned there, and what they do is
    offered once they are picked. What only Specify offers is no reason to pick: its own
    screens ask for its objects, and no module with this table has the action."""
    from .server import OPERATIONS

    offered = [op for op in _rows_of(OPERATIONS) if verbs.modules_of(op) != ('specify',)]
    held = dict.fromkeys(projects.kind_of(obj) for _name, obj in project.items())
    counts = {kind: sum(projects.kind_of(obj) == kind for _name, obj in project.items())
              for kind in held}
    # a geometry one of the objects is on, with another picked in its place
    away = {linked_geometry(project, name) for name, kind in zip(names, kinds, strict=True)
            if 'geometry' in _BESIDE.get(kind, ())} - {None, *names}
    found = []
    for kind in held:
        if counts[kind] <= kinds.count(kind):
            continue
        joined = [*kinds, kind]
        if (kind == 'geometry' and away
                or any(kind in _BESIDE.get(one, ()) for one in kinds) and kind not in kinds
                or len(joined) == 2 and tuple(sorted(joined)) in JOINT
                or any(op.id not in verbs.PARTS and op.id not in verbs.UNOFFERED
                       and op.id not in _ONE_TYPE and not _takes_anything(op)
                       and (_kinds_fit(op, joined) or kind != 'geometry' and op.id in READS
                            # a geometry it reads through another object is no param of its own
                            and _kinds_fit(op, [one for one in joined if one != 'geometry']))
                       for op in offered)):
            found.append(kind)
    return found


def action_table(project: Any, objects: list[str], records: dict[str, list[int]],
                 part: dict[str, Any] | None = None,
                 residual: Iterable[str] = ()) -> dict[str, Any]:
    """`{'kinds': [kind, ...], 'rows': [row, ...], 'more': [kind, ...]}`: what the objects
    picked can do together, and the kinds of object that could be picked with them for more.
    `parts` is added when parts of a geometry are picked, their kind once for each.
    `residual` names the objects whose Residual item is picked (`tree.residual_picks`),
    taken out of `records`."""
    chosen: list[Chosen] = [(name, projects.kind_of(project[name]),
                             projects.verbs_of(project, name)) for name in objects]
    table = _current(project, chosen, records, part, frozenset(residual))
    where = verbs.part_key(part)
    if where:
        # a part picked goes with others of its kind in the same geometry, not with objects
        more = [where] if (where in verbs.TOGETHER and len(objects) == 1
                           and _part_count(project, objects[0], where) > len(verbs.picked_ids(part))
                           ) else []
    else:
        more = _more(project, table['kinds'], objects) if chosen else []
    return {**table, 'more': more}


def _part_count(project: Any, geometry: str, where: str) -> int:
    """How many parts of a kind the tree lists: the solids that stand as parts, or the
    element groups."""
    from hertzforge.core import solids

    held = project[geometry]
    return len(solids.top_level(held)) if where == 'solid' else len(held.group_id)
