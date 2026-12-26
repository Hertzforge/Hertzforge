"""What a tones form says is read once and carried: its Suggest reads its numbers as the operation
does, its defaults work on a record as recorded, Lift Tones takes what Find Tones was told, and
the record says whether each tone was followed."""

from __future__ import annotations

import copy
import re

import numpy as np
import pytest

from hertzforge.service import display_units, typed_units
from hertzforge.service import ops_specify_tones as ops
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, SUGGESTED_FORMS

from .test_environment_ops import run
from .test_specify_tones import CLASSES, lived, mixed, notes, table, tonal, two_runs

G = 'm-kg-N-s (g)'
__all__ = ['two_runs']


@pytest.fixture
def project(two_runs):
    return copy.deepcopy(two_runs)


def numbered():
    """(request, operation, param) of every number with a unit in a form that has a Suggest."""
    return [(method, op, param) for method in sorted(SUGGESTED_FORMS) for op in OPERATIONS
            if any(each.suggest == method for each in op.params)
            for param in op.params if param.type == 'number' and param.unit and not param.length]


@pytest.mark.parametrize('method, op, param', numbered(),
                         ids=lambda each: getattr(each, 'id', getattr(each, 'name', each)))
def test_every_number_of_a_suggesting_form_is_read_with_its_unit(method, op, param, project):
    """Typed with its unit and typed in SI are one value; a bare one is in the display unit."""
    said = {**{each.name: '' for each in op.params}, param.name: f'2 {param.unit}'}
    held = typed_units.form(method, said, project, G)[param.name]
    assert held == pytest.approx(2.0)
    bare = typed_units.form(method, {**said, param.name: '2'}, project, G)[param.name]
    assert bare == pytest.approx(2.0 * 9.80665 if param.quantity == 'acceleration' else 2.0)
    with pytest.raises(ProtocolError, match=param.name):
        typed_units.form(method, {**said, param.name: '2 candela'}, project, G)


def test_a_suggestion_reads_a_line_spacing_typed_with_its_unit(project):
    form = typed_units.form('project.suggest_tone_classes',
                            {'source': 'Run 1', 'resolution': '1 Hz', 'sigma_db': ''}, project, G)
    assert ops.suggest_classes(project, form)['value'].startswith('99.99')


def test_a_band_is_read_with_its_unit():
    assert ops.spans('0.5-2 kHz', 'a band', 'Hz') == [(500.0, 2000.0)]
    assert ops.spans('200 ms - 1.5 s; 2-3', 'a span') == [(0.2, 1.5), (2.0, 3.0)]
    assert ops.spans('1e-3-2', 'a span') == [(0.001, 2.0)]
    with pytest.raises(ProtocolError, match='not a unit of it'):
        ops.spans('20-2000 kg', 'a band', 'Hz')



def test_the_default_line_spacing_works_on_a_record_as_recorded():
    record = tonal(1, 100.0)
    record.averaging = None
    p = lived(('Run 1', record))
    views = run(p, 'project.find_tones', source='Run 1', derivation='Record')
    assert float(table(views, 'Candidates')['rows'][0][1]) == pytest.approx(100.0, abs=0.01)
    assert "own choice; type another in Line spacing" in notes(views)
    assert 'at a line spacing of 0.6001 Hz' in str(p['Record'].steps[-1]['quality'][0]['notes'])
    assert ops.suggest_classes(p, {'source': 'Run 1'})['value']
    assert ops.suggest_band(p, {'source': 'Run 1'})['reason']


def test_lift_tones_takes_what_find_tones_was_told_and_says_so(project):
    told = {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record'}
    run(project, 'project.find_tones', classes=CLASSES, resolution=0.5, follow=True, **told)
    views = run(project, 'project.lift_tones', **told)
    step = project['Record'].steps[-1]
    assert step['params']['resolution'] == 0.5 and step['params']['classes'] == CLASSES
    assert step['params']['follow'] is True
    held = next(view for view in views if view['title'] == 'Carried from Find Tones, Step 1')
    assert ('Line spacing', '0.5 Hz') in [(row['label'], row['value']) for row in held['rows']]
    assert 'Carried from step 1, Find Tones: ' in step['note']
    assert step['chosen']['resolution'] == project['Record'].steps[0]['chosen']['resolution']


def test_a_field_lift_tones_sets_is_its_own(project):
    told = {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record'}
    run(project, 'project.find_tones', classes='101: sine; 406: not a tone', resolution=0.5, **told)
    run(project, 'project.lift_tones', classes=CLASSES, resolution=1.0, **told)
    held = project['Record'].steps[-1]['params']
    assert (held['resolution'], held['classes']) == (1.0, CLASSES)


@pytest.mark.parametrize('follow, said, count', [(False, 'No', 0), (True, 'Yes', 2)])
def test_whether_each_tone_was_followed_is_recorded(project, follow, said, count):
    views = run(project, 'project.find_tones', source='Run 1', more='Run 2', classes=CLASSES,
                follow=follow, derivation='Record')
    held = table(views, 'Tones over the records')
    assert [row[held['columns'].index('Followed')] for row in held['rows']] == [
        said, 'A narrow band is not followed']
    sine, narrow = project['Record'].steps[-1]['quality'][0]['tones']
    assert (sine['followed'], sine['not_followed']) == (count, 2 - count)
    assert sine['unit'] == 'm/s²' and sine['records'] == 2 and narrow['class'] == 'narrowband'
    assert narrow['width_hz'] > 0.0 and narrow['followed'] == 0


def test_a_mixed_specification_says_what_each_level_covers(project):
    """The floor alone, the sines and all of it, by hand from their own levels."""
    run(project, 'project.lift_tones', source='Run 1', more='Run 2', derivation='Record',
        classes=CLASSES)
    made = mixed(project, margin=3.0, tolerance_db=1.0)
    levels = project['Record'].steps[-1]['quality'][0]['mixed_levels']
    floor = project[made]
    (rms,) = levels['rms']
    f, y = floor.abscissa, floor.ordinate[0].real
    # each piece a power law between breakpoints, summed
    grid = np.geomspace(f[0], f[-1], 200_001)
    area = np.trapezoid(np.exp(np.interp(np.log(grid), np.log(f), np.log(y))), grid)
    sine = project[f'{made} Sines'].tones[0].amplitude[0, 0]
    (band,) = floor.narrowbands
    assert rms['floor'] == pytest.approx(np.sqrt(area), rel=1e-3)
    assert rms['tones'] == pytest.approx(sine / np.sqrt(2.0))
    assert rms['narrowbands'] == pytest.approx(np.sqrt(band.level * band.width))
    assert rms['total'] == pytest.approx(np.sqrt(
        area + sine ** 2 / 2.0 + band.level * band.width), rel=1e-3)
    assert levels['sine_tolerance_db'] == [1.0, 1.0] and levels['records'] == 2


def test_the_words_of_a_margin_are_in_the_units_shown(project):
    run(project, 'project.lift_tones', source='Run 1', more='Run 2', derivation='Record',
        classes=CLASSES)
    display_units.running_in(G, mixed, project, 3.0)
    said = project['Record'].steps[-1]['note']
    before, now = re.search(r'Hz, (\S+) g to (\S+) g[;)]', said).groups()
    assert float(now) / float(before) == pytest.approx(10 ** 0.15, rel=1e-3)
    assert float(before) == pytest.approx(3.0 / 9.80665, rel=0.05) and 'm/s' not in said
