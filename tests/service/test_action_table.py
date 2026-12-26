"""The action table beside the tree: what the objects picked can do together, and
what they draw by themselves, declared so the shell can name it before anything is drawn."""

from __future__ import annotations

import copy
import itertools
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core.data import Psd, Specification, TimeHistory
from hertzforge.core.geometry import Geometry
from hertzforge.core.shapes import ShapeSet
from hertzforge.service import action_table, projects, show, verbs
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


@pytest.fixture(scope='module')
def plate():
    state, _ = projects.import_file(None, {'path': str(PLATE / 'modal.nc4')})
    projects.import_file(state, {'path': str(PLATE / 'modal_spectra.nc4')})
    projects.import_file(state, {'path': str(PLATE / 'geometry.unv'),
                                 'units': {'length_unit': 'mm'}})
    return state


def named(state, kind):
    return next(name for name, obj in state.project.items() if projects.kind_of(obj) == kind)


def table(state, *objects, records=None, part=None, validate=None):
    out = projects.actions(state, {'objects': list(objects), 'records': records or {}, 'part': part})
    if validate:
        validate(out, 'actions')
    return out['table']


def row(col, verb):
    return next(r for r in col['rows'] if r['verb'] == verb)


def verbs_in(col):
    return [r['verb'] for r in col['rows']]


def test_every_operation_has_a_verb_or_is_hidden():
    ids = {op.id for op in OPERATIONS}
    assert ids == set(verbs.VERBS) | verbs.HIDDEN, 'a new operation needs a word in service/verbs.py'
    assert not set(verbs.VERBS) & verbs.HIDDEN
    assert set(verbs.MODULES) <= ids and set(verbs.PARTS) <= ids


def test_every_row_has_a_glyph():
    """The shell draws each row with its glyph (ui/src/lib/workspaces/actionIcons.ts), so a new
    operation, act or default needs one there."""
    import re

    icons = (Path(__file__).resolve().parents[2] / 'ui' / 'src' / 'lib' / 'workspaces'
             / 'actionIcons.ts').read_text(encoding='utf-8')
    glyphs = set(re.findall(r"^\t'([a-z_]+\.[a-z_]+)': '", icons, re.MULTILINE))
    source = Path(action_table.__file__).read_text(encoding='utf-8')
    own = set(re.findall(r"_row\('((?:self|show)\.[a-z_]+)'", source))
    defaults = {f'show.{verb.lower()}' for verb in ('Plot', 'Stack', 'Table', 'Values', 'MAC', 'Animate')}
    offered = {op for op in verbs.VERBS if op not in verbs.UNOFFERED}
    assert 'project.compute_psds' in glyphs and 'self.rename' in glyphs
    assert not (offered | own | defaults) - glyphs, 'a row needs a glyph in actionIcons.ts'


def test_verbs_are_short():
    # two words, but for Auto Compute, which names its kind of test now that the one
    # analysis module offers all six together; under its row they read by the test alone,
    # and Remove Internal Nodes, which says what goes (Brandon, 2026-12-11)
    long = [v for v in verbs.VERBS.values() if len(v.split()) > 2]
    assert all(v.startswith('Auto Compute ') or v == 'Remove Internal Nodes' for v in long)
    work_ups = [v for k, v in verbs.VERBS.items() if 'work_up_' in k]
    assert len(set(work_ups)) == len(work_ups) == 6


def test_every_core_verb_an_operation_takes_has_its_types():
    used = {p.verb for op in OPERATIONS for p in op.params if p.verb}
    assert used <= set(action_table.VERB_WHEN)


def test_modules_narrow_what_was_offered_everywhere():
    by_id = {op.id: op for op in OPERATIONS}
    averaging = verbs.modules_of(by_id['project.set_averaging'])
    assert 'modal' in averaging and 'random' in averaging
    assert 'shock' not in averaging and 'sine' not in averaging
    assert 'shock' in verbs.modules_of(by_id['project.save_as'])
    assert verbs.modules_of(by_id['project.cmif']) == ('modal',)


def test_a_geometry_alone(plate, validate):
    geometry = named(plate, 'geometry')
    first = table(plate, geometry, validate=validate)
    assert first['kinds'] == ['geometry']
    plot = first['rows'][0]
    assert (plot['verb'], plot['kind'], plot['ready']) == ('Plot', 'default', True)
    assert geometry in row(first, 'Export')['fill'].values()
    assert row(first, 'Unlink')['ready'] is False and row(first, 'Unlink')['reason']
    assert 'View Geometry' not in verbs_in(first), 'what it draws by itself is the default row'
    # what else could be picked with it is said as kinds the project holds, never as an action
    assert 'Animate' not in verbs_in(first) and 'Infer Geometry' not in verbs_in(first)
    held = {projects.kind_of(o) for _n, o in plate.project.items()}
    assert {'time_history', 'channel_table'} <= set(first['more']) <= held
    assert 'geometry' not in first['more'], 'there is no second one to pick'


def test_each_object_goes_on_the_param_that_takes_it_whichever_was_picked_first(plate):
    project = plate.project
    project.add('Measured', Psd(**_psd()))
    project.add('Spec', Specification(**_psd()))
    try:
        first = table(plate, 'Spec', 'Measured')
        # nothing picked under either: every record of each
        assert row(first, 'RMS Error')['fill'] == {'spectrum': 'Measured', 'specification': 'Spec',
                                                   'spectrum_records': '',
                                                   'specification_records': ''}
        assert first['rows'][0]['verb'] == 'Compare' and first['rows'][0]['kind'] == 'default'
    finally:
        project.remove('Measured')
        project.remove('Spec')


def test_an_action_uses_every_object_picked(plate):
    """A geometry picked beside a time history is there to be used: the pair offers what reads
    both, and not Averaging, which reads the history alone."""
    both = table(plate, named(plate, 'geometry'), named(plate, 'time_history'))
    ready = [r['verb'] for r in both['rows'] if r['ready']]
    assert {'Animate', 'Infer Geometry', 'Rigid Check'} <= set(ready)
    alone = verbs_in(table(plate, named(plate, 'time_history')))
    for verb in ('Averaging', 'Compute PSDs', 'Filter', 'Integrate'):
        assert verb in alone and verb not in verbs_in(both), verb


def test_a_geometry_that_could_be_either_of_two_roles_is_asked_about(plate, validate):
    """Infer Geometry takes a geometry as the nodes already placed or as the model drawn
    behind: only the person knows which, so the form asks, and asks nothing with none picked."""
    history, geometry = named(plate, 'time_history'), named(plate, 'geometry')
    alone = row(table(plate, history), 'Infer Geometry')
    assert 'roles' not in alone and {'known', 'model'} <= set(alone['omit'])
    assert alone['fill']['known'] == alone['fill']['model'] == ''
    both = row(table(plate, history, geometry, validate=validate), 'Infer Geometry')
    assert both['roles'] == ['known', 'model'] and not {'known', 'model'} & set(both['omit'])
    assert (both['fill']['known'], both['fill']['model']) == (geometry, '')


def test_no_row_names_an_object_that_is_not_picked(rich):
    """The rule the table is for: whatever is picked, an action that can run is filled with
    the objects picked and no others."""
    project = rich.project
    projects.import_file(rich, {'path': str(PLATE / 'frfs.unv')})
    project.add('Shapes', _shapes())
    project.link(named(rich, 'geometry'), 'Shapes')
    names = list(project)
    object_params = {op.id: [p.name for p in action_table._object_params(op)]
                     for op in OPERATIONS}
    for count in (1, 2, 3):
        for picked in itertools.combinations(names, count):
            for found in table(rich, *picked)['rows']:
                if not found['ready'] or found['id'] not in object_params:
                    continue
                named_ = {found['fill'].get(p) for p in object_params[found['id']]} - {None, ''}
                assert named_ <= set(picked), (picked, found['id'])
                asked = set(object_params[found['id']]) - set(found['fill'])
                assert not asked, (picked, found['id'], 'a form would list every object')


def test_an_action_that_reads_a_linked_object_waits_for_it_to_be_picked(rich):
    """Sensors reads the table's geometry and Partial Coherence the history its coherence was
    computed from: neither is taken through a link, so each says what to pick."""
    project = rich.project
    geometry, history = named(rich, 'geometry'), named(rich, 'time_history')
    channels = named(rich, 'channel_table')
    alone = row(table(rich, channels), 'Sensors')
    assert not alone['ready'] and alone['reason'] == f'It needs {geometry} picked too'
    made = project.compute_multiple_coherence(history)
    alone = row(table(rich, made), 'Partial Coherence')
    assert not alone['ready'] and alone['reason'] == f'It needs {history} picked too'
    both = row(table(rich, made, history), 'Partial Coherence')
    assert both['ready'] and both['fill']['coherence'] == made
    # another history is not the one it came from, and is said not to be
    project.add('Another', _forces())
    other = row(table(rich, made, 'Another'), 'Partial Coherence')
    assert not other['ready'] and other['reason'] == f'{made} goes with {history}, not Another'


def test_two_geometries_default_to_the_overlay(plate):
    project = plate.project
    project.add('Second', project[named(plate, 'geometry')])
    try:
        first = table(plate, named(plate, 'geometry'), 'Second')
        assert first['rows'][0]['verb'] == 'Overlay' and first['rows'][0]['kind'] == 'default'
        assert 'Merge' in verbs_in(first) and 'Link' in verbs_in(first)
        assert not row(first, 'Rename')['ready']
    finally:
        project.remove('Second')


def test_a_merge_only_pairs_objects_of_one_type(plate):
    geometry, history = named(plate, 'geometry'), named(plate, 'time_history')
    assert 'Merge' not in verbs_in(table(plate, geometry))
    assert 'Merge' not in verbs_in(table(plate, geometry, history))


def test_three_frfs_picked_merge_in_one_row(plate):
    """Merge takes every object of one type picked in the tree and runs at once: the
    first two fill First and Second, the rest its And, and nothing is asked."""
    project = plate.project
    frf = project[named(plate, 'frf')]
    for i, name in enumerate(('A', 'B', 'C')):
        project.add(name, frf.kept([i]))
    try:
        first = table(plate, 'A', 'B', 'C')
        merge = row(first, 'Merge')
        assert merge['ready'], merge.get('reason')
        assert merge['fill'] == {'first': 'A', 'second': 'B', 'more': 'C', 'name': ''}
        assert {'first', 'second', 'more', 'name'} <= set(merge['omit'])
        assert merge['instant'] is True
        next(op for op in OPERATIONS if op.id == 'project.merge').run(project, merge['fill'])
        assert project['A'].num_records == 3 and 'C' not in project
    finally:
        for name in ('A', 'B', 'C'):
            if name in project:
                project.remove(name)


def test_three_picked_that_do_not_merge_say_why(plate):
    project = plate.project
    frf = project[named(plate, 'frf')]
    for name in ('A', 'B', 'C'):
        project.add(name, frf.kept([0]))
    try:
        merge = row(table(plate, 'A', 'B', 'C'), 'Merge')
        assert not merge['ready'] and merge['reason'] == (
            'The same response/reference pair appears more than once')
    finally:
        for name in ('A', 'B', 'C'):
            project.remove(name)


def test_two_picked_merge_at_once(plate):
    project = plate.project
    frf = project[named(plate, 'frf')]
    project.add('A', frf.kept([0]))
    project.add('B', frf.kept([1]))
    try:
        merge = row(table(plate, 'A', 'B'), 'Merge')
        assert merge['fill'] == {'first': 'A', 'second': 'B', 'more': '', 'name': ''}
        assert {'first', 'second', 'more', 'name'} <= set(merge['omit'])
        assert merge['instant'] is True
    finally:
        project.remove('A')
        project.remove('B')


def test_a_verb_that_cannot_run_says_why(plate):
    first = table(plate, named(plate, 'geometry'))
    solve = row(first, 'Solve')
    assert not solve['ready'] and 'properties' in solve['reason'] and solve['modules'] == ['geometry']


def test_an_frf_starts_a_fit_in_modal_only(plate):
    first = table(plate, named(plate, 'frf'))
    # one Fit Modes, the fitting screen: the band fit is not offered (Brandon, 2026-11-14)
    fit = row(first, 'Fit Modes')
    assert fit['id'] == 'self.fit' and fit['modules'] == ['modal']
    assert [r['id'] for r in first['rows']].count('self.fit') == 1
    assert 'project.fit_modes' not in [r['id'] for r in first['rows']]
    assert 'Edit Fit' not in verbs_in(first), 'it needs the shape set to go on editing'
    plate.project.add('Shapes', _shapes())
    try:
        edit = row(table(plate, named(plate, 'frf'), 'Shapes'), 'Edit Fit')
        assert edit['modules'] == ['modal']
    finally:
        plate.project.remove('Shapes')


def test_picks_fill_the_records(plate):
    frf = named(plate, 'frf')
    first = table(plate, frf, records={frf: [0, 1, 2, 6]})
    assert frf in row(first, 'Mode Indicators')['fill'].values()
    assert row(first, 'Export')['fill'].get('records', '1-3, 7') == '1-3, 7'


def test_a_part_of_a_geometry_brings_its_own_verbs(plate):
    geometry = named(plate, 'geometry')
    assert 'Add Node' not in verbs_in(table(plate, geometry))
    with_part = table(plate, geometry, part={'name': geometry, 'kind': 'part', 'id': 'nodes'})
    assert row(with_part, 'Add Node')['part'] is True
    assert 'Rotate' not in verbs_in(with_part)
    systems = table(plate, geometry, part={'name': geometry, 'kind': 'part', 'id': 'coordinate_systems'})
    # a system is slid and turned in its Edit, by its row or its arrows and rings
    assert verbs_in(systems) == ['Plot', 'Edit', 'Add System']
    edit = row(systems, 'Edit')
    assert edit['fill']['cs'] == -1 and 'cs' in edit['omit']


SHAPES = ['Add Block', 'Add Cylinder', 'Add Cone', 'Add Sphere', 'Add Section', 'Add Plate',
          'Add Disk']


def test_the_geometry_row_leaves_its_parts_verbs_to_its_parts(plate):
    geometry = named(plate, 'geometry')
    own = verbs_in(table(plate, geometry))
    assert {'Export', 'Set View'} <= set(own)
    # a part picked in the tree shows its entities' table, and Delete takes its rows
    assert not {'Show Entities', 'Delete Picks'} & set(own)
    for verb in [*SHAPES, 'Show Solids', 'Mesh', 'Add Element', 'Add Group', 'Set Properties',
                 'Merge Nodes', 'Align', 'Mate', 'Add Node', 'Rotate']:
        assert verb not in own, verb
    # placed by dragging in the tree, removed with Delete, a hole subtracted as a cylinder
    assert not {'Place', 'Remove', 'Add Hole'} & set(own)


def test_a_part_offers_its_own_verbs_alone(plate):
    geometry = named(plate, 'geometry')
    solids = verbs_in(table(plate, geometry, part={'name': geometry, 'kind': 'solids', 'id': 0}))
    assert set(SHAPES) <= set(solids)
    assert 'Mesh' not in solids, 'Mesh meshes the solids picked'
    assert not {'Add Hole', 'Export', 'Add Node', 'Rename', 'Duplicate', 'Boolean'} & set(solids)
    assert 'Reorder' not in solids, 'a solid is reordered by dragging it in the tree'
    assert 'Show Solids' not in solids, 'picking the row shows them'
    nodes = verbs_in(table(plate, geometry, part={'name': geometry, 'kind': 'part', 'id': 'nodes'}))
    assert 'Add Node' in nodes and 'Add Block' not in nodes and 'Merge Nodes' not in nodes


def test_a_family_opens_its_edit_which_adds_its_elements(plate):
    geometry = named(plate, 'geometry')
    family = table(plate, geometry, part={'name': geometry, 'kind': 'family', 'id': 'hexes'})
    # an element is added in Edit's Add mode, which the family fills
    assert row(family, 'Edit')['fill']['family'] == 'hexes'
    assert row(family, 'Edit')['part'] is True and 'Add Group' in verbs_in(family)
    assert 'Add Element' not in verbs_in(family)


def test_element_groups_picked_together_fill_what_ties_them(plate):
    geometry = named(plate, 'geometry')
    one = table(plate, geometry, part={'name': geometry, 'kind': 'group', 'id': 1})
    assert one['parts'] == ['group']
    assert row(one, 'Merge Nodes')['fill']['groups'] == '1'
    for verb in ('Merge Groups', 'Align', 'Mate'):
        assert verb not in verbs_in(one)
    assert one['more'] == (['group'] if len(plate.project[geometry].group_id) > 1 else [])
    both = table(plate, geometry, part={'name': geometry, 'kind': 'group', 'id': 1, 'ids': [1, 2]})
    assert both['parts'] == ['group', 'group']
    for verb in ('Merge Nodes', 'Merge Groups', 'Align', 'Mate', 'Set Properties'):
        assert row(both, verb)['fill']['groups'] == '1, 2'
        assert row(both, verb)['ready'] is True


def test_solids_picked_together_combine(validate):
    state = projects.new({'title': 'x'})
    project = state.project
    project.new_geometry('Part', unit='m')
    for _ in range(3):
        OPS['project.add_solid_block'].run(project, OPS['project.add_solid_block'].resolve(
            {'geometry': 'Part'}, objects={'Part': 'geometry'}, verbs={'Part': []}))
    one = table(state, 'Part', part={'name': 'Part', 'kind': 'solid', 'id': 1},
                validate=validate)
    assert one['parts'] == ['solid'] and 'Boolean' not in verbs_in(one)
    # a block is edited in its own Add form, which takes the place of Edit Solid
    assert row(one, 'Edit')['fill']['solid'] == '1' and 'Edit Solid' not in verbs_in(one)
    # Mesh on the Solids row meshes every part; on solids picked, those
    assert row(one, 'Mesh')['fill']['solids'] == '1' and 'geometry' in row(one, 'Mesh')['modules']
    assert one['more'] == ['solid']
    picked = {'name': 'Part', 'kind': 'solid', 'id': 1, 'ids': [1, 3]}
    both = table(state, 'Part', part=picked, validate=validate)
    assert both['parts'] == ['solid', 'solid']
    for verb in ('Boolean', 'Move Part', 'Pattern', 'Delete Solids'):
        assert row(both, verb)['fill']['solids'] == '1, 3' and row(both, verb)['ready'], verb
    assert row(both, 'Edit Solid')['reason'] == 'Pick one solid in the tree'
    assert row(one, 'Take Apart')['reason'] == 'It is not a boolean or a pattern'
    combine = OPS['project.combine_solids']
    combine.run(state.project, combine.resolve(
        {'geometry': 'Part', 'operation': 'union', 'solids': '1, 2'},
        objects={'Part': 'geometry'}, verbs={'Part': []}))
    union = int(state.project['Part'].solids[-1].id)
    made = table(state, 'Part', part={'name': 'Part', 'kind': 'solid', 'id': union})
    assert row(made, 'Take Apart')['ready'] and row(made, 'Take Apart')['fill']['solids'] == str(union)


def test_a_part_pairs_only_with_its_own_kind(plate):
    geometry = named(plate, 'geometry')
    found = table(plate, geometry, part={'name': geometry, 'kind': 'part', 'id': 'nodes'})
    assert found['parts'] == ['part:nodes'] and found['more'] == []


def test_nothing_selected_is_the_project_alone(plate, validate):
    found = table(plate, validate=validate)
    assert found['kinds'] == [] and found['more'] == []
    assert {'New Geometry', 'New Table'} <= set(verbs_in(found))


def _shapes():
    return ShapeSet(frequency=[10.0, 20.0], damping=[0.01, 0.01], shape_matrix=np.eye(2),
                    coordinate=['1Z+', '2Z+'])


def _psd():
    f = np.linspace(20, 2000, 50)
    return {'abscissa': f, 'ordinate': np.full((2, 50), 0.01), 'response_dof': ['1Z+', '2Z+'],
            'ordinate_unit': ['g**2/Hz'] * 2}


def test_the_declared_pairs_are_what_show_draws(plate):
    """Every pair the table names as drawn by itself has a joint reading, and a
    geometry beside a type it does not name has none."""
    project = plate.project
    project.add('Shapes', _shapes())
    project.add('Shapes 2', _shapes())
    project.add('Measured', Psd(**_psd()))
    project.add('Measured 2', Psd(**_psd()))
    project.add('Spec', Specification(**_psd()))
    project.add('Stage 2', project[named(plate, 'geometry')])
    names = {'geometry': named(plate, 'geometry'), 'time_history': named(plate, 'time_history'),
             'frf': named(plate, 'frf'), 'channel_table': named(plate, 'channel_table'),
             'shape_set': 'Shapes', 'psd': 'Measured', 'specification': 'Spec'}
    second = {'geometry': 'Stage 2', 'shape_set': 'Shapes 2', 'psd': 'Measured 2'}
    try:
        for a, b in action_table.JOINT:
            if a not in names or b not in names:
                continue
            first, other = names[a], second[b] if a == b else names[b]
            try:
                assert show._pair(project, first, other, {}, None) is not None, (a, b)
            except ProtocolError:
                pass  # the pair's own reading, refusing these two objects' DOFs
        assert show._pair(project, names['geometry'], named(plate, 'multiple_coherence'), {}, None) is None
        assert ('geometry', 'multiple_coherence') not in action_table.JOINT
    finally:
        for name in ('Shapes', 'Shapes 2', 'Measured', 'Measured 2', 'Spec', 'Stage 2'):
            project.remove(name)


def test_a_lone_shape_set_animates_only_on_a_geometry(plate):
    project = plate.project
    project.add('Shapes', _shapes())
    try:
        geometry = named(plate, 'geometry')
        assert action_table.defaults(project, ['shape_set'], ['Shapes']) == ['Table']
        assert action_table.defaults(project, ['geometry', 'shape_set'],
                                     [geometry, 'Shapes']) == ['Animate']
        alone = table(plate, 'Shapes')
        assert 'Animate' not in verbs_in(alone) and 'geometry' in alone['more']
    finally:
        project.remove('Shapes')
    assert action_table.defaults(project, ['geometry'], []) == ['Plot']
    assert action_table.defaults(project, ['report'], []) == []


def test_a_set_with_another_geometrys_table_is_not_read_together(plate):
    """A set and a channel table on two geometries share no nodes: neither view is drawn as
    a reading of both, no action claims one is, and the note says why. Its own geometry is
    what the hint line names, though a geometry is picked already."""
    project = plate.project
    geometry, channels = named(plate, 'geometry'), named(plate, 'channel_table')
    assert project.geometry_for(channels)[0] == geometry
    project.add('Shapes', _shapes())
    project.add('Other', Geometry(node_id=[1, 2], node_xyz=np.eye(3)[:2], length_unit='m'))
    try:
        project.link('Other', 'Shapes')
        found = table(plate, 'Shapes', channels)
        assert not [r for r in found['rows'] if r['kind'] == 'default']
        said = show.show(project, ['Shapes', channels], {}, None)['note']
        assert said == (f'Shapes is on Other and {channels} on {geometry}, so the channels '
                        'are not at its nodes')
        assert 'geometry' in table(plate, 'Shapes', geometry)['more']
        assert 'geometry' not in table(plate, 'Shapes', 'Other')['more']
    finally:
        project.remove('Shapes')
        project.remove('Other')


def test_export_lists_the_formats_of_the_object_it_was_reached_from(plate, validate):
    from hertzforge.io import exporters

    name = named(plate, 'geometry')
    first = table(plate, name, validate=validate)
    row = next(r for r in first['rows'] if r['id'] == 'project.save_as')
    assert row['fill'] == {'object': name, 'geometry': '', 'object_records': ''}
    values = [f['value'] for f in row['formats']]
    assert values == ['hforge', *(e.name for e in exporters(plate.project[name]))]
    assert 'unv' in values and 'delimited' not in values and 'sdynpy_shapes' not in values
    assert row['formats'][0]['suffix'] == '.hforge'


def test_a_mate_picked_in_the_tree_fills_the_rows_that_act_on_it(plate, validate):
    from hertzforge import mesh

    project = plate.project
    project.add('Part', mesh.assemble(
        mesh.block((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), 1.0, 'base', unit='m'),
        mesh.block((0, 0, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1), 1.0, 'lid', unit='m'),
        apart=True))
    found = project.mate_surfaces('Part')
    picked = {'name': 'Part', 'kind': 'mate', 'id': found[0]}
    current = table(plate, 'Part', part=picked, validate=validate)
    edit = row(current, 'Edit')
    assert edit['id'] == 'project.mate_surfaces' and edit['fill']['mate'] == str(found[0])
    assert edit['fill']['name'] == 'base on lid' and edit['fill']['normal'] == 'rigid'
    assert {'groups', 'tolerance', 'patch'} <= set(edit['omit'])
    assert row(current, 'Delete Mates')['fill']['mates'] == str(found[0])


def test_a_lone_shape_sets_views_are_a_verb_each(plate, validate):
    project = plate.project
    project.add('Shapes', _shapes())
    try:
        first = table(plate, 'Shapes', validate=validate)
        default = first['rows'][0]
        assert (default['id'], default['kind'], default['ready']) == ('show.table', 'default', True)
        views = [r for r in first['rows'] if r['id'].startswith('show.') and r['kind'] == 'run']
        assert [(r['id'], r['verb'], r['ready']) for r in views] == [
            ('show.mac', 'MAC', True), ('show.values', 'Values', True)]
        # on its geometry: the modes animated, and the MAC whose squares animate
        both = table(plate, named(plate, 'geometry'), 'Shapes', validate=validate)
        assert [(r['id'], r['kind']) for r in both['rows'] if r['id'].startswith('show.')] == [
            ('show.animate', 'default'), ('show.mac', 'run')]
    finally:
        project.remove('Shapes')


OPS = {op.id: op for op in OPERATIONS}


def _refusal(project, op_id, fill):
    """What the operation answers on what the row fills, typing nothing: None when it runs."""
    op = OPS[op_id]
    values = op.resolve(fill, objects={n: projects.kind_of(o) for n, o in project.items()},
                        verbs={n: projects.verbs_of(project, n) for n in project})
    try:
        op.run(copy.deepcopy(project), values)
    except ProtocolError as error:
        return error.message
    return None


@pytest.fixture
def rich():
    """Its own project: these rows are about what objects hold, and some of it is set here."""
    state, _ = projects.import_file(None, {'path': str(PLATE / 'modal.nc4')})
    projects.import_file(state, {'path': str(PLATE / 'geometry.unv'),
                                 'units': {'length_unit': 'mm'}})
    return state


def _offered(state, name, verb, op_id, part=None):
    """The row with the words its operation would refuse on, for the same state."""
    found = row(table(state, name, part=part), verb)
    assert found['id'] == op_id
    return found


def test_mesh_meshes_the_solids_picked_at_the_size_they_hold_at(rich):
    """No ids to type and no size per piece: the solids picked, at one size, the one they
    are likely to hold at, as shells when they are flat."""
    geometry = named(rich, 'geometry')
    assert 'no solids' in _refusal(rich.project, 'project.mesh_solids', {'geometry': geometry})
    for op_id in ('project.add_solid_block', 'project.add_solid_plate'):
        run = OPS[op_id]
        run.run(rich.project, run.resolve(
            {'geometry': geometry}, objects={geometry: 'geometry'}, verbs={geometry: []}))
    block, plate = (int(s.id) for s in rich.project[geometry].solids[-2:])
    found = _offered(rich, geometry, 'Mesh', 'project.mesh_solids',
                     {'name': geometry, 'kind': 'solid', 'id': block})
    assert found['ready'] and found['fill']['solids'] == str(block)
    assert found['fill']['elements'] == 'hexes' and float(found['fill']['size']) > 0
    assert set(found['omit']) == {'solids', 'sizes', 'detect'}
    flat = _offered(rich, geometry, 'Mesh', 'project.mesh_solids',
                    {'name': geometry, 'kind': 'solid', 'id': plate})
    assert flat['fill']['elements'] == 'quads'
    both = _offered(rich, geometry, 'Mesh', 'project.mesh_solids',
                    {'name': geometry, 'kind': 'solid', 'id': block, 'ids': [block, plate]})
    assert both['fill']['solids'] == f'{block}, {plate}' and both['fill']['elements'] == 'hexes'


def test_mesh_detects_a_size_for_the_element_type_chosen():
    import asyncio

    from .test_projects import _exchange

    out = asyncio.run(_exchange([
        ('units.system', {'name': 'in-slinch-lbf-s (g)'}),
        ('op.run', {'op': 'project.new_geometry', 'params': {'name': 'Part', 'unit': 'in'}}),
        ('op.run', {'op': 'project.add_solid_block', 'params': {'geometry': 'Part'}}),
        ('project.mesh_size', {'geometry': 'Part', 'solids': '1', 'elements': 'hexes',
                               'size': 0}),
        ('project.mesh_size', {'geometry': 'Part', 'solids': '1', 'elements': 'tetras'}),
        ('project.mesh_size', {'geometry': 'Part', 'elements': 'tetras'}),
    ]))
    hexes, tetras = out[3][-1]['result']['value'], out[4][-1]['result']['value']
    # a block of 1 in: half its side as bricks, a third as tetras, in inches
    assert hexes == 0.5 and tetras == 0.3333
    assert out[5][-1]['error']['code'] == 'bad_request'


def test_unmark_shock_says_there_are_none_marked(rich):
    history = named(rich, 'time_history')
    found = _offered(rich, history, 'Unmark Shock', 'project.remove_shock')
    assert not found['ready'] and 'no shocks' in found['reason']
    assert _refusal(rich.project, found['id'], {'history': history})
    rich.project.detect_shocks(history)
    if rich.project[history].shocks:
        assert _offered(rich, history, 'Unmark Shock', 'project.remove_shock')['ready']


@pytest.mark.parametrize(('verb', 'op_id'), [('Conditioning', 'project.conditioning'),
                                             ('Realizability', 'project.realizability')])
def test_an_autospectrum_set_says_it_needs_cross_terms(rich, verb, op_id):
    rich.project.add('Autos', Psd(**_psd()))
    found = _offered(rich, 'Autos', verb, op_id)
    assert not found['ready'] and found['reason'] == 'It needs cross terms'
    assert 'no cross terms' in _refusal(rich.project, op_id, {'data': 'Autos'})
    history = named(rich, 'time_history')
    cross = rich.project.compute_cpsds(history)
    assert _offered(rich, cross, verb, op_id)['ready']


def test_transmissibility_says_an_frf_not_computed_here_has_nothing_behind_it(rich):
    projects.import_file(rich, {'path': str(PLATE / 'frfs.unv')})
    outside = next(n for n, o in rich.project.items() if projects.kind_of(o) == 'frf')
    found = _offered(rich, outside, 'Transmissibility', 'project.transmissibility')
    assert not found['ready'] and 'not computed' in found['reason']
    assert 'not an FRF computed' in _refusal(rich.project, found['id'], {'frf': outside})
    made = rich.project.compute_frfs(named(rich, 'time_history'))
    held = {str(dof) for dof in rich.project[made].reference_dof}
    computed = row(table(rich, made, named(rich, 'time_history')), 'Transmissibility')
    assert computed['ready'] == (len(held) == 1)
    assert _refusal(rich.project, found['id'], {'frf': made}) if len(held) > 1 else True


def test_partial_coherence_says_a_coherence_not_computed_here_has_nothing_behind_it(rich):
    project = rich.project
    made = project.compute_multiple_coherence(named(rich, 'time_history'))
    assert row(table(rich, made, named(rich, 'time_history')), 'Partial Coherence')['ready']
    project.add('Outside', project[made])
    found = _offered(rich, 'Outside', 'Partial Coherence', 'project.partial_coherence')
    assert not found['ready'] and 'not computed' in found['reason']
    assert 'neither a time history' in _refusal(project, found['id'], {'coherence': 'Outside'})


def test_sensors_says_a_table_names_no_sensor_model(rich):
    name = named(rich, 'channel_table')
    assert row(table(rich, name), 'Sensors')['reason'] == 'It needs geometry picked too'
    found = row(table(rich, name, named(rich, 'geometry')), 'Sensors')
    assert not found['ready'] and 'no sensor model' in found['reason']
    assert 'no sensor model' in _refusal(rich.project, found['id'], {'table': name})


def test_generate_offers_the_signals_its_source_can_make(rich):
    """A spectrum makes the random kinds at its own band and level; a channel table makes
    those and the pulses, to a band and level typed."""
    of_table = row(table(rich, named(rich, 'channel_table')), 'Generate')
    assert list(of_table['labels']['kind']) == ['random', 'burst', 'periodic', 'impulse', 'pulse']
    assert not {'low', 'high', 'level', 'kind'} & set(of_table.get('omit', ()))
    made = rich.project.compute_psds(named(rich, 'time_history'))
    of_spectrum = row(table(rich, made), 'Generate')
    assert list(of_spectrum['labels']['kind']) == ['random', 'burst', 'periodic']
    assert {'low', 'high', 'level'} <= set(of_spectrum['omit'])
    assert of_spectrum['fill']['kind'] == 'random'


def test_the_filter_form_opens_on_a_filter_the_history_can_take(rich):
    """Its form previews as it opens, so what it opens on has to be a filter: the history's
    own, or the one suggested for its sample rate, never a default above half the rate. The
    edge a filter does not have is filled a decade inside the other, for a change of kind."""
    from hertzforge.core.filters import Filtering

    history = named(rich, 'time_history')
    held = rich.project[history]
    rate = held.sample_rate
    rows = {r['id']: r for r in table(rich, history)['rows']}
    assert 'project.filter_response' not in rows, 'drawn under a drag, never an action'
    fill = rows['project.set_filter']['fill']
    assert (fill['kind'], float(fill['high']), float(fill['low']), fill['order']) == (
        'low-pass', rate / 10, rate / 100, '4')
    typed = {'source': history, 'kind': fill['kind'], 'low': float(fill['low']),
             'high': float(fill['high']), 'order': int(fill['order'])}
    assert _refusal(rich.project, 'project.set_filter', typed) is None
    # every kind it can be switched to is a filter this history takes
    for kind in ('high-pass', 'band-pass'):
        assert _refusal(rich.project, 'project.set_filter', {**typed, 'kind': kind}) is None
    held.filtering = Filtering(low=30.0, order=6)
    fill = _offered(rich, history, 'Filter', 'project.set_filter')['fill']
    assert (fill['kind'], float(fill['low']), float(fill['high']), fill['order']) == (
        'high-pass', 30.0, 300.0, '6')
    # a high edge a decade above the low one would pass half the rate: it stops short of it
    held.filtering = Filtering(low=rate / 4)
    fill = _offered(rich, history, 'Filter', 'project.set_filter')['fill']
    assert float(fill['high']) == rate / 2.5 and float(fill['high']) > float(fill['low'])
    held.filtering = None


def test_truncation_is_one_action_that_opens_on_the_historys_own_span(rich):
    """Set and applied in its one form, as a filter is: Apply Truncation is not a row. The
    form opens on the span the history holds, or on its whole record when it has none, to the
    last digit, so the span drawn on the plot starts at the record's ends and can be applied."""
    history = named(rich, 'time_history')
    rows = {r['id']: r for r in table(rich, history)['rows']}
    assert 'project.truncate_data' not in rows
    found = rows['project.set_truncation']
    assert found['ready'] and found['live'] and 'under' not in found
    held = rich.project[history]
    first, last = float(held.abscissa[0]), float(held.abscissa[-1])
    assert (float(found['fill']['start']), float(found['fill']['stop'])) == (first, last)
    # what the row fills is a span the operation stores as it stands
    typed = {'source': history, 'start': float(found['fill']['start']),
             'stop': float(found['fill']['stop'])}
    assert _refusal(rich.project, found['id'], typed) is None
    held.truncation = type(held.suggest_truncation())(first + 0.25, last - 0.125)
    found = _offered(rich, history, 'Truncation', 'project.set_truncation')
    assert (float(found['fill']['start']), float(found['fill']['stop'])) \
        == (first + 0.25, last - 0.125)


def test_a_set_with_no_mass_unit_says_so_for_a_state_space_model(rich):
    project = rich.project
    project.add('Unscaled', _shapes())
    table_name = named(rich, 'channel_table')
    found = row(table(rich, 'Unscaled', table_name), 'Export Model')
    assert not found['ready'] and 'mass unit' in found['reason']


def _forces():
    time = np.arange(50) / 100.0
    return TimeHistory(time, np.sin(time)[None, :], ['1Z+'], ordinate_dim='force')


def test_modal_responses_need_a_force_channel(rich):
    project = rich.project
    project.add('Shapes', _shapes())
    project.add('Forces', _forces())
    project.add('Quiet', TimeHistory(np.arange(50) / 100.0, np.zeros((1, 50)), ['1Z+'],
                                     ordinate_dim='acceleration'))
    words = 'Modal Responses'
    quiet = row(table(rich, 'Shapes', 'Quiet'), words)
    assert not quiet['ready'] and 'force channel' in quiet['reason']
    assert row(table(rich, 'Shapes', 'Forces'), words)['ready']
    alone = table(rich, 'Shapes')
    assert words not in verbs_in(alone) and 'time_history' in alone['more']


def test_the_table_and_the_core_agree_on_every_pair(rich):
    """One rule for what a pair can do: `Project.selection_verbs`."""
    from hertzforge.project import PARTNER_VERBS

    project = rich.project
    projects.import_file(rich, {'path': str(PLATE / 'frfs.unv')})
    project.add('Shapes', _shapes())
    project.add('Shapes 2', _shapes())
    project.add('Autos', Psd(**_psd()))
    project.add('Forces', _forces())
    names = list(project)
    for first, second in itertools.permutations(names, 2):
        core = {verb for verb, _ in project.selection_verbs(first, second)} & set(PARTNER_VERBS)
        rows = table(rich, first, second)['rows']
        here = {r['id'].removeprefix('project.') for r in rows
                if r['id'].startswith('project.') and r['ready']} & set(PARTNER_VERBS)
        assert here == core, (first, second)


def _played(state):
    project = state.project
    shapes = project.generate_rigid_body_modes(named(state, 'geometry'))
    held = project[shapes]
    time = np.arange(50) / 100.0
    project.add('Responses', TimeHistory(
        time, np.vstack([np.sin((k + 1) * time) for k in range(held.num_shapes)]),
        [f'M{k + 1}' for k in range(held.num_shapes)], ordinate_dim='modal_length',
        comment=[f'{shapes}: modal displacement, mode {k + 1}' for k in range(held.num_shapes)]))
    return shapes


def test_animate_is_promised_only_for_a_history_that_plays(rich):
    """A geometry, a shape set and modal coordinates play; a physical history beside the two
    draws each on its own, so it has no default row."""
    shapes = _played(rich)
    geometry = named(rich, 'geometry')
    physical = next(n for n, o in rich.project.items()
                    if projects.kind_of(o) == 'time_history' and n != 'Responses')
    drawn = projects.show(rich, {'objects': [geometry, shapes, physical], 'records': {}, 'prefs': {}})
    assert 'motion' not in drawn['views'][0], 'what the table has to agree with'
    played = projects.show(rich, {'objects': [geometry, shapes, 'Responses'], 'records': {}, 'prefs': {}})
    assert 'motion' in played['views'][0]

    assert 'Animate' not in verbs_in(table(rich, geometry, shapes, physical))
    assert 'Animate' in verbs_in(table(rich, geometry, shapes, 'Responses'))
    # the shape set is what turns modal coordinates into motion, so it is picked too
    assert 'Animate' not in verbs_in(table(rich, geometry, 'Responses'))


def test_a_group_with_no_shells_is_not_asked_for_a_thickness(plate):
    """A thickness is a shell's: Set Properties on hexes leaves it out of the form."""
    from hertzforge.core.geometry import ELEMENT_TYPES

    geometry = named(plate, 'geometry')
    held = plate.project[geometry]
    group = int(held.group_id[0])
    face = ELEMENT_TYPES[int(held.elem_type[0])][2] == 'face'
    found = row(table(plate, geometry, part={'name': geometry, 'kind': 'group', 'id': group}),
                'Set Properties')
    assert ('thickness' in found['omit']) is not face and 'groups' in found['omit']
    solid = projects.new({'title': 'x'})
    solid.project.new_geometry('Part', unit='m')
    for op_id, given in (('project.add_solid_block', {}),
                         ('project.mesh_solids', {'size': 0.5})):
        OPS[op_id].run(solid.project, OPS[op_id].resolve(
            {'geometry': 'Part', **given}, objects={'Part': 'geometry'}, verbs={'Part': []}))
    hexes = row(table(solid, 'Part', part={'name': 'Part', 'kind': 'group', 'id': 1}),
                'Set Properties')
    # nor for the groups: the ones picked in the tree are the ones it sets
    assert hexes['omit'] == ['groups', 'thickness'] and hexes['fill']['groups'] == '1'


def test_cmif_plots_the_whole_frf_with_no_form(plate):
    """Nothing picked is every record, so the row runs at once (Brandon, 2026-11-14)."""
    frf = named(plate, 'frf')
    cmif = next(r for r in table(plate, frf)['rows'] if r['id'] == 'project.cmif')
    assert cmif['ready'] and cmif['fill']['records'] == '' and cmif['fill']['frf'] == frf
    # drawn as it opens and again as its CMIF/QMIF toggle changes, the toggle in its form
    assert cmif['live'] and cmif['shows'] and 'indicator' not in cmif.get('omit', [])


def test_actions_are_listed_under_the_setting_they_work_from(plate, validate):
    from hertzforge.service.action_table import NESTS, OBJECT_GROUP, OBJECT_ROWS, nested

    history = named(plate, 'time_history')
    rows = {r['id']: r for r in table(plate, history)['rows']}
    # what is computed from the averaging is under it, and it opens showing them
    for child in ('project.compute_psds', 'project.compute_cpsds', 'project.compute_frfs'):
        assert rows[child]['under'] == 'project.set_averaging'
    assert rows['project.set_averaging'].get('open') is True
    assert 'under' not in rows['project.set_averaging']
    # a filter is one action, set and applied in its form; Integrate and Differentiate
    # are under a row that is not an action
    assert 'project.filter_data' not in rows and rows['project.set_filter']['verb'] == 'Filter'
    assert 'under' not in rows['project.set_filter']
    assert rows['group.calculus']['kind'] == 'group'
    assert rows['project.integrate']['under'] == rows['project.differentiate']['under'] \
        == 'group.calculus'
    # so is a truncation
    assert 'project.truncate_data' not in rows and 'under' not in rows['project.set_truncation']
    # the object's own acts are under a row that is not an action
    assert rows[OBJECT_GROUP]['kind'] == 'group'
    assert rows['self.rename']['under'] == OBJECT_GROUP
    assert all(rows[r]['under'] == OBJECT_GROUP for r in OBJECT_ROWS if r in rows)
    # nothing is under two rows, and nothing holds and is held
    children = [child for held in NESTS.values() for child in held]
    assert len(children) == len(set(children)) and not set(children) & set(NESTS)
    assert not set(children) & set(OBJECT_ROWS)
    # a row whose setting cannot run stays where it was
    assert NESTS['project.resample_reading'] == ('project.resample',)
    loose = nested([{'id': 'project.resample_reading', 'verb': 'Resample View', 'kind': 'run',
                     'ready': False, 'reason': 'no'},
                    {'id': 'project.resample', 'verb': 'Resample', 'kind': 'run',
                     'ready': True}])
    assert all('under' not in row for row in loose)


def test_the_averaging_form_opens_on_each_historys_own_frames(plate):
    """Picking another history fills the form with the frames that history's spectra
    would be computed with, not the last history's values: its own averaging, or the
    detector's for one capture with none set."""
    from hertzforge.core.averaging import Averaging
    from hertzforge.core.data import TimeHistory

    project = plate.project
    rate = 1024.0
    t = np.arange(int(rate * 24)) / rate
    rng = np.random.default_rng(8)
    for name in ('Held', 'Unset'):
        project.add(name, TimeHistory(t, rng.standard_normal((2, t.size)),
                                      response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration',
                                      ordinate_unit='m/s**2'))
    try:
        project['Held'].averaging = Averaging(frame_length=512, overlap=0.25, window='hamming',
                                              frames=30, start=1.5, start_set=True)
        fills = {name: next(r for r in table(plate, name)['rows']
                            if r['id'] == 'project.set_averaging')['fill']
                 for name in ('Held', 'Unset')}
        assert fills['Held'] == {'source': 'Held', 'frame_length': '512', 'overlap': '0.25',
                                 'window': 'hamming', 'frames': '30', 'start': '1.5',
                                 'detrend': 'none'}
        found = project['Unset'].suggest_averaging()
        assert fills['Unset']['frame_length'] == str(found.frame_length) != '512'
        assert fills['Unset']['frames'] == str(found.frames)
        assert fills['Unset']['start'] == f'{found.start:.12g}'
        assert project['Unset'].averaging is None, 'opening the form stores nothing'
    finally:
        project.remove('Held')
        project.remove('Unset')


def test_the_projects_own_actions_are_grouped(validate):
    from hertzforge.service.action_table import HEADS

    held = projects.new({'title': 'Empty'})
    rows = table(held, validate=validate)['rows']
    by_id = {r['id']: r for r in rows}
    order = [r['id'] for r in rows]
    # the six computations by kind of test are under one row, which stands where they did
    six = HEADS['group.auto_compute'][1]
    assert len(six) == 6 and all(by_id[op]['under'] == 'group.auto_compute' for op in six)
    assert by_id['group.auto_compute'] == {'id': 'group.auto_compute', 'verb': 'Auto Compute',
                                           'kind': 'group', 'ready': True}
    assert order.index('group.auto_compute') == order.index(six[0]) - 1
    assert all(by_id[op]['verb'].startswith('Auto Compute ') for op in six)
    # the ways a file comes in are under Import, and the rest under rows of their own
    assert by_id['project.import_text']['under'] == 'self.import'
    for head, (_words, ops) in HEADS.items():
        for op in ops:
            if op in by_id:
                assert by_id[op]['under'] == head
    assert {'group.index', 'group.reports', 'group.new'} <= set(by_id)
    assert 'group.object' not in by_id, 'nothing is selected'


def test_an_action_runs_on_what_is_picked_in_the_tree_and_asks_for_no_channel(plate):
    history = named(plate, 'time_history')
    whole = {r['id']: r for r in table(plate, history)['rows']}
    picked = {r['id']: r for r in table(plate, history, records={history: [1, 2]})['rows']}
    # an action on one channel takes every channel picked, or every channel of the object
    role = picked['project.set_channel_role']
    assert role['fill']['picked'] == '2-3' and {'record', 'picked'} <= set(role['omit'])
    assert whole['project.set_channel_role']['fill']['picked'] == 'all'
    # a reading of one record reads the first one picked, and a list takes them all
    assert picked['project.amplitude_spectrum']['fill']['record'] == '2'
    assert 'record' in whole['project.amplitude_spectrum']['omit']
    assert 'record' not in whole['project.amplitude_spectrum']['fill']
    assert picked['project.rescale']['fill']['records'] == '2-3'
    assert whole['project.rescale']['fill']['records'] == ''
    assert 'records' in whole['project.rescale']['omit']
    # no row of an object asks for its channels, records or rows by number; one that asks which
    # record asks by name, among those its row labels (Wavelet)
    by_id = {op.id: op for op in OPERATIONS}
    for row in whole.values():
        op = by_id.get(row['id'])
        if op is None or not row['ready']:
            continue
        asked = {p.name for p in op.params} - set(row.get('omit', ())) - set(row.get('labels', ()))
        assert not asked & {'records', 'channels', 'rows', 'record', 'drawn', 'picked'}, row['id']
    assert set(whole['project.wavelet']['labels']) == {'record'}


def test_a_channels_role_is_set_on_every_channel_picked(plate):
    history = named(plate, 'time_history')
    op = next(o for o in OPERATIONS if o.id == 'project.set_channel_role')
    kinds = {name: projects.kind_of(obj) for name, obj in plate.project.items()}

    def run(**given):
        return op.run(plate.project, op.resolve({'source': history, **given}, objects=kinds))

    run(role='monitor', picked='2-3')
    roles = list(plate.project[history].channel_roles().values())
    assert roles[1] == roles[2] == 'monitor' and roles[0] != 'monitor'
    # called with a channel and no picks, as a script calls it, it is the one channel
    run(role='response', record=2)
    roles = list(plate.project[history].channel_roles().values())
    assert roles[1] == 'response' and roles[2] == 'monitor'
    with pytest.raises(ProtocolError, match='outside'):
        run(role='monitor', picked='999')


def test_modal_test_estimate_again_is_ready_only_on_a_modal_test_runs_frames(rich, tmp_path):
    """Estimate Again is offered on every time history by its type; it is ready only on a
    Modal Test run's measurement frames with a reference and a response, and says why not
    on anything else, as the operation itself would refuse it."""
    import run_folders as rf

    from hertzforge.io import run_convert

    history = named(rich, 'time_history')
    found = _offered(rich, history, 'Estimate Again', 'project.reprocess_modal_test')
    assert not found['ready']
    assert found['reason'] == "It is not a Modal Test run's measurement frames"
    assert _refusal(rich.project, found['id'], {'source': history})
    folder = rf.modal_test_run(str(tmp_path / 'run'), 'fixed_hammer', hits=3)
    state = projects.open_file({'path': run_convert.convert(folder).path})
    frames = 'Measurement 1 frames (point 1)'
    found = _offered(state, frames, 'Estimate Again', 'project.reprocess_modal_test')
    assert found['ready'] and not found.get('reason')
    assert _refusal(state.project, found['id'], {'source': frames}) is None
    held = state.project[frames]
    held.roles = {key: 'response' for key in held.channel_roles()}
    found = _offered(state, frames, 'Estimate Again', 'project.reprocess_modal_test')
    assert not found['ready']
    assert found['reason'] == 'It needs a reference and a response channel'
    assert _refusal(state.project, found['id'], {'source': frames})


def test_drive_points_picks_the_drive_point_records_and_asks_nothing(plate, validate):
    # the act picks in the tree what it finds, among the records picked or every record of an
    # object picked whole, so a shape set picked next resynthesizes those records alone
    from hertzforge.core.data import drive_point_records

    name = named(plate, 'frf')
    frf = plate.project[name]
    found = drive_point_records(frf)
    assert 0 < len(found) < int(frf.num_records)
    current = table(plate, name, validate=validate)
    drive = next(r for r in current['rows'] if r['id'] == 'project.drive_points')
    assert drive['ready'] and drive['picks'] == {name: found}
    others = [r for r in range(int(frf.num_records)) if r not in found]
    among = [found[0], others[0]]
    picked = table(plate, name, records={name: among})
    drive = next(r for r in picked['rows'] if r['id'] == 'project.drive_points')
    assert drive['picks'] == {name: [found[0]]}, 'only those among the records picked'
    none = table(plate, name, records={name: others[:2]})
    drive = next(r for r in none['rows'] if r['id'] == 'project.drive_points')
    assert not drive['ready'] and 'picks' not in drive
    assert drive['reason'] == 'It has no drive points among the records picked'


def test_reciprocal_pairs_picks_the_pairs_and_draws_them(plate, validate):
    # as Drive Points, it picks what it finds among the records picked, every record of an
    # object picked whole; it also shows, so the pairs are drawn as they are picked
    from hertzforge.core.data import reciprocal_pairs

    name = named(plate, 'frf')
    frf = plate.project[name]
    found = sorted(r for a, b, _sign in reciprocal_pairs(frf) for r in (a, b))
    assert 0 < len(found) < int(frf.num_records)
    current = table(plate, name, validate=validate)
    pairs = next(r for r in current['rows'] if r['id'] == 'project.reciprocal_pairs')
    assert pairs['ready'] and pairs['picks'] == {name: found} and pairs['shows']
    others = [r for r in range(int(frf.num_records)) if r not in found]
    none = table(plate, name, records={name: [found[0], *others[:2]]})
    pairs = next(r for r in none['rows'] if r['id'] == 'project.reciprocal_pairs')
    assert not pairs['ready'] and 'picks' not in pairs
    assert pairs['reason'] == 'It has no reciprocal pairs among the records picked'


def test_drive_points_of_a_density_with_no_references_says_why(plate):
    f = np.arange(0.0, 100.0, 5.0)
    plate.project.add('Autos', Psd(f, np.ones((2, len(f))), response_dof=['1X+', '2X+'],
                                   ordinate_dim='acceleration**2/frequency'))
    try:
        current = table(plate, 'Autos')
        drive = next(r for r in current['rows'] if r['id'] == 'project.drive_points')
        assert not drive['ready'] and drive['reason'] == 'It has no references'
        assert 'picks' not in drive
    finally:
        plate.project.remove('Autos')


def _measured_specification():
    """Three channels on even lines, every cross term changing its coherence and its phase
    from line to line, as a measured cross-spectral matrix does."""
    f = np.arange(2.0, 201.0, 2.0)
    dofs = ['1X+', '2X+', '3X+']
    autos = [0.02 * np.ones(len(f)), 0.01 * (1.0 + f / 100.0), 0.03 * np.ones(len(f))]
    response, reference, rows, upper, lower = [], [], [], [], []
    for a in range(3):
        for b in range(3):
            response.append(dofs[a])
            reference.append(dofs[b])
            if a == b:
                rows.append(autos[a].astype(complex))
                upper.append(autos[a] * 10 ** 0.6)
                lower.append(autos[a] * 10 ** -0.6)
                continue
            turn = np.radians((30.0 + 20.0 * (a + b)) * f / f[-1]) * (1 if a < b else -1)
            coherence = 0.2 + 0.6 * f / f[-1]
            rows.append(np.sqrt(coherence * autos[a] * autos[b]) * np.exp(1j * turn))
            upper.append(np.full(len(f), np.nan))
            lower.append(np.full(len(f), np.nan))
    spec = Specification(f, np.array(rows), response_dof=response, reference_dof=reference,
                         ordinate_dim='acceleration**2/frequency',
                         abort_upper=np.array(upper), abort_lower=np.array(lower))
    spec.interpolation = 'bin'
    return spec


def test_autospectra_picks_a_specifications_autospectra_and_edit_spec_edits_them(plate):
    # the workflow: pick the specification, Autospectra picks its autospectra in the tree,
    # and Edit Spec on those sets their abort band and leaves every cross term as it was
    def typed(fill):
        # a row's fill is text; the form sends the drawn channel as a number
        return {**fill, 'drawn': int(fill['drawn'])}

    plate.project.add('Measured', _measured_specification())
    try:
        whole = table(plate, 'Measured')
        pick = next(r for r in whole['rows'] if r['id'] == 'project.drive_points')
        assert pick['verb'] == 'Autospectra' and pick['ready']
        assert pick['picks'] == {'Measured': [0, 4, 8]}
        picked = table(plate, 'Measured', records=pick['picks'])
        edit = row(picked, 'Edit Spec')
        # a sheet is of channels: the autospectra picked, by name, the first of them drawn
        assert edit['ready'] and edit['fill']['channels'] == '1X+, 2X+, 3X+'
        assert edit['fill']['drawn'] == '1'
        before = np.array(plate.project['Measured'].ordinate)
        op = OPS['project.edit_specification']
        values = op.resolve({**typed(edit['fill']), 'abort': '-30, 30'},
                            objects={n: projects.kind_of(o) for n, o in plate.project.items()})
        op.run(plate.project, values)
        after = plate.project['Measured']
        assert after.num_records == 9, 'the six cross terms are still there'
        assert np.allclose(after.ordinate, before, rtol=1e-12, atol=0)
        for record in (0, 4, 8):
            assert np.allclose(after.limits['abort_upper'][record],
                               np.real(after.ordinate[record]) * 1e3)
        # the later autospectra alone: their channels by name, not their record numbers
        two = table(plate, 'Measured', records={'Measured': [4, 8]})
        edit = row(two, 'Edit Spec')
        assert edit['fill']['channels'] == '2X+, 3X+' and edit['fill']['drawn'] == '1'
        assert _refusal(plate.project, edit['id'], typed(edit['fill'])) is None
        # cross terms alone name no channel of a sheet
        cross = table(plate, 'Measured', records={'Measured': [1, 2]})
        edit = row(cross, 'Edit Spec')
        assert not edit['ready']
        assert edit['reason'] == 'It needs an autospectrum among the records picked'
        none = next(r for r in cross['rows'] if r['id'] == 'project.drive_points')
        assert none['verb'] == 'Autospectra'
        assert none['reason'] == 'It has no autospectra among the records picked'
    finally:
        plate.project.remove('Measured')


def test_remove_internal_nodes_is_offered_on_a_geometry_of_solids_alone(plate):
    from hertzforge.core.mesh import block

    state = copy.copy(plate)
    state.project = copy.copy(plate.project)
    state.project.add('Cube', block([0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.5, 'cube'))
    first = table(state, 'Cube')
    keep = row(first, 'Remove Internal Nodes')
    assert keep['ready'] and keep['fill'] == {'geometry': 'Cube', 'shapes': '', 'modes': ''}
    assert {'shapes', 'groups'} <= set(keep['omit']), 'only what is picked in the tree is reduced'
    dofs = [f'{n}{d}+' for n in state.project['Cube'].node_id for d in 'XYZ']
    state.project.add('Cube Modes', ShapeSet([10.0], [0.01], dofs, np.ones((1, len(dofs)))))
    state.project.link('Cube', 'Cube Modes')
    both = row(table(state, 'Cube Modes', 'Cube'), 'Remove Internal Nodes')
    assert both['ready'] and both['fill'] == {'geometry': 'Cube', 'shapes': 'Cube Modes',
                                            'modes': ''}
    some = row(table(state, 'Cube Modes', 'Cube', records={'Cube Modes': [0]}),
               'Remove Internal Nodes')
    assert some['fill']['modes'] == '1' and 'modes' in some['omit']
    plates = row(table(state, named(plate, 'geometry')), 'Remove Internal Nodes')
    assert not plates['ready'] and plates['reason'] == 'It has no solid elements'


def test_remove_internal_nodes_acts_on_the_element_groups_picked(plate):
    """Groups picked fill the groups, alone or with a shape set picked beside them; a group
    of plates picked has nothing inside to remove."""
    from hertzforge.core.mesh import assemble, block, plane

    state = copy.copy(plate)
    state.project = copy.copy(plate.project)
    model = assemble(block([0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.5, 'A'),
                     block([1, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.5, 'B'),
                     plane([0, 0, 1], [1, 0, 0], [0, 1, 0], 0.5, 'P'))
    state.project.add('M', model)
    dofs = [f'{n}{d}+' for n in model.node_id for d in 'XYZ']
    state.project.add('M Modes', ShapeSet([10.0, 20.0], [0.01] * 2, dofs,
                                          np.ones((2, len(dofs)))))
    state.project.link('M', 'M Modes')
    a, b, p = (int(model.group_id[list(model.group_name).index(n)]) for n in 'ABP')
    two = row(table(state, 'M', part={'kind': 'group', 'id': a, 'ids': [a, b]}),
              'Remove Internal Nodes')
    assert two['ready'] and two['fill']['groups'] == f'{a}, {b}'
    assert {'groups', 'shapes'} <= set(two['omit'])
    shell = row(table(state, 'M', part={'kind': 'group', 'id': p}), 'Remove Internal Nodes')
    assert not shell['ready'] and shell['reason'] == 'It has no solid elements'
    with_set = row(table(state, 'M', 'M Modes', records={'M Modes': [1]},
                         part={'kind': 'group', 'id': b}), 'Remove Internal Nodes')
    assert with_set['ready'] and with_set['fill'] == {
        'geometry': 'M', 'shapes': 'M Modes', 'groups': str(b), 'modes': '2'}
