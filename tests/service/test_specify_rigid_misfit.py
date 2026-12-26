"""What a small misfit of a rigid motion is said to show: how well the gauges fit one, and not that
the motion is right where there is no gauge. The sentence goes wherever the misfit is shown."""

import re
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.specify_findings import ACTIONS, ways_out
from hertzforge.core.wording import NOT_WHERE_NO_GAUGE, RIGID_MISFIT
from hertzforge.report import derivation as told
from hertzforge.report import derivation_kinds
from hertzforge.service.ops_specify_mimo import OPERATIONS

from .test_specify_mimo import CORNERS, FIT, TABLE, found, last, made_by, rigid, table
from .test_specify_shakers import accept_all
from .test_specify_shakers import run as run_step

ROOT = Path(__file__).resolve().parents[2]
#: what would read as clearing the motion a map gives, or as a second name for the misfit
CLEARS = re.compile(r'(moves?|act) as a rigid (table|part)|departs? from rigid motion|'
                    r'departure from rigid|Rigid table', re.IGNORECASE)
__all__ = ['table']


def test_the_sentence_is_as_it_was_given():
    assert NOT_WHERE_NO_GAUGE == (
        'A small misfit at the gauges does not show the motion is right where there is no gauge.')
    assert RIGID_MISFIT == 'Rigid misfit at the gauges'


def shown(p, views):
    """Everywhere a step's misfit is shown, by the place."""
    accept_all(p, 'Record')
    run_step(p, 'project.issue_derivation', derivation='Record', by='A. Person', with_open=True,
             specification=last(p)['produced'][-1]['name'])
    record = p['Record']
    first = next(view for view in views if view['view'] == 'reading')['rows'][0]
    held = told.content(record, p['Life'], p)
    report = '\n'.join(str(b.get('text', b)) for b in told.derivation_blocks(p))
    out = {'answer': f'{first["label"]}: {first["value"]}',
           'step': f'{RIGID_MISFIT}: {last(p)["quality"][0]["rigid"]["words"]}',
           'report': report}
    sheet = [f'{name}: {said}' for name, said in derivation_kinds.kind_facts(held, p[
        last(p)['produced'][-1]['name']]) if name == RIGID_MISFIT]
    return out | {'sheet': '\n'.join(sheet)}


@pytest.mark.parametrize('bent', [None, '3Z+'])
def test_the_sentence_goes_wherever_the_misfit_is_shown(table, bent):
    if bent:
        table.add('Bent', rigid(bent=bent)[0])
    _added, views = made_by(table, TABLE, states='6dof', **{
        **FIT, 'source': 'Bent' if bent else 'Table'})
    places = shown(table, views)
    for each in found(last(table)):
        if each.kind == 'rigid_fit':
            places['finding'] = each.describe()
    assert ('finding' in places) == bool(bent)
    for place, text in places.items():
        assert RIGID_MISFIT.lower() in text.lower(), place
        assert NOT_WHERE_NO_GAUGE.removesuffix('.') in text, place
        assert not CLEARS.search(text), (place, CLEARS.search(text))


def test_a_misfit_within_the_limit_is_said_as_the_gauges_fit_and_no_more(table):
    _added, views = made_by(table, TABLE, states='6dof', **FIT)
    row = next(view for view in views if view['view'] == 'reading')['rows'][0]
    assert row['label'] == RIGID_MISFIT
    assert row['value'].startswith('Within the limit: at most ')
    assert "10 % of the gauges' mean autospectrum" in row['value']


def test_a_rigid_transformation_that_leaves_little_says_the_same():
    from .test_spectra_readings import _rigid_project, run

    project, _cpsds, modal = _rigid_project()
    *_views, reading = run(project, 'project.rigid_body_residual', density=modal)
    assert NOT_WHERE_NO_GAUGE in str(reading)


def test_the_guide_the_skill_and_the_help_say_it():
    guide = ' '.join((ROOT / 'docs' / 'specify.md').read_text(encoding='utf-8').split())
    skill = ' '.join((ROOT / 'skills' / 'hertzforge-specify' / 'SKILL.md').read_text(
        encoding='utf-8').split())
    reference = (ROOT / 'skills' / 'hertzforge-specify' / 'references'
                 / 'specify-operations.md').read_text(encoding='utf-8')
    help_text = next(op.summary for op in OPERATIONS if op.id == TABLE)
    for name, text in (('guide', guide), ('skill', skill), ('reference', reference),
                       ('help', help_text)):
        assert NOT_WHERE_NO_GAUGE in text, name
        assert RIGID_MISFIT.lower() in text.lower(), name
        assert not CLEARS.search(text), (name, CLEARS.search(text))


def test_no_source_line_has_another_name_for_the_misfit():
    for path in ('core/table_coordinates.py', 'core/specify_findings.py',
                 'service/ops_specify_mimo.py', 'report/derivation.py',
                 'report/derivation_body.py', 'report/derivation_kinds.py'):
        text = (ROOT / 'src' / 'hertzforge' / path).read_text(encoding='utf-8')
        assert not CLEARS.search(text), (path, CLEARS.search(text))


def test_a_small_misfit_can_go_with_a_wrong_motion_where_there_is_no_gauge():
    """The reason for the sentence, by hand: gauges close together on a part that bends."""
    f = np.array([100.0, 200.0])
    near = 0.1 * CORNERS + np.array([0.2, 0.15, 0.0])
    sensors = tuple(tc.Sensor(f'{k + 1}{a}+', tuple(near[k]), tuple(np.eye(3)['XYZ'.index(a)]))
                    for k in range(4) for a in 'XYZ')
    geometry = tc.RigidGeometry(sensors, (0.2, 0.15, 0.0), 'g', 'm')

    def bent(at):
        """Heave with a bow that grows as the square of the distance from the middle."""
        return 1.0 + 12.0 * ((at[..., 0] - 0.2) ** 2 + (at[..., 1] - 0.15) ** 2)

    moved = np.zeros(12)
    moved[2::3] = bent(near)
    record = rm.RecordMatrix(f, np.array([np.outer(moved, moved)] * 2), tuple(
        s.label for s in sensors), 1e6, 1.0, 'g', 'Bowed', '')
    fit = tc.fit_rigid(geometry)
    assert tc.fit_quality(record, fit).holds(0.9).all(), 'the misfit passes'
    motion = fit.rows(tc.MOTIONS, 'sensor') @ moved
    corner = np.array([0.0, 0.0, 0.0])
    r = corner - np.array([0.2, 0.15, 0.0])
    mapped = motion[2] + motion[3] * r[1] - motion[4] * r[0]
    assert abs(20 * np.log10(mapped / bent(corner))) > 3.0, 'and the far corner is not right'


def test_limiting_the_band_says_what_it_does_to_a_rigid_fit(table):
    """Not what it does to a noise floor, and with no band named as one to use."""
    table.add('Bent', rigid(bent='3Z+')[0])
    _added, views = made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Bent'})
    (finding,) = [each for each in found(last(table)) if each.kind == 'rigid_fit']
    ways = ways_out(finding)
    assert finding.default_action == 'limit_fit_band'
    assert ways[0] == ACTIONS['limit_fit_band'] and RIGID_MISFIT.lower() in ways[0]
    assert not any('noise floor' in way for way in ways) and 'noise floor' not in str(views)
    assert 'band_held' not in str(views)
    assert not re.search(r'\d', ways[0]), 'no band is named'


def test_one_line_within_the_limit_is_no_band_to_fit_over(table):
    """What a finding puts first can be done with the values it gives."""
    from .test_specify_mimo import TWELVE, F

    held, _geometry = rigid()
    y, k = np.array(held.ordinate), TWELVE.index('3Z+')
    off = np.ones(F.size, bool)
    off[10] = False
    y[k * 12 + k, off] += 400.0 * 9.80665 ** 2
    held.ordinate = y
    table.add('Bent', held)
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Bent'})
    (said,) = [each for each in found(last(table)) if each.kind == 'rigid_fit']
    assert said.default_action != 'limit_fit_band', said.effect
