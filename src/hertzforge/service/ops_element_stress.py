"""The rms von Mises stress of a random response by element (RMS Stress), and one such stress over
another (Compare Stress).

Each draws its result on the model as its form opens and again as a setting changes, and adds it to
the project on Apply. RMS Stress is offered with the model selected; Compare Stress needs only the
two stresses, whose scatter and scores need no model, and draws the map on a geometry selected with
them. The band is dragged on the density's own plot. The numbers are the core's
(`core.element_stress`), and the drawing `element_maps`'.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import views as v
from .descriptors import Operation, Param
from .protocol import core_refusals, refused

SHAPES = Param('source', 'Strain/Stress', 'enum', options_from='objects:element_shape_set')
RESPONSE = Param('response', 'CPSD', 'enum', options_from='objects:psd')
LOW = Param('low', 'Band from (0: lowest line)', 'number', default=0.0, unit='Hz', min=0.0)
HIGH = Param('high', 'Band to (0: highest line)', 'number', default=0.0, unit='Hz', min=0.0)
TEST = Param('test', 'Test', 'enum', options_from='objects:element_stress')
FIELD = Param('field', 'Field', 'enum', options_from='objects:element_stress')
GEOMETRY = Param('geometry', 'Geometry (blank: no map)', 'enum', options_from='objects:geometry',
                 default='')
TOLERANCE = Param('tolerance', 'Tolerance', 'number', default=3.0, unit='dB', min=0.0)
KEEP = Param('keep', 'Add to the project', 'boolean', default=False)

#: the most autospectra drawn behind the band
DRAWN = 12
#: the most elements a stress selected without its model lists
LISTED = 200


def _band(density: Any, low: float, high: float) -> tuple[float, float] | None:
    """The band the form asks for, None for every line; 0 leaves that end where the density's is."""
    if not low and not high:
        return None
    left, right = density.bin_bounds()
    return (low or max(float(left[0]), 0.0), high or float(right[-1]))


def _stage(project: Any, name: str, drawn: Any, geometry: str) -> dict:
    """The stress or comparison `drawn`, called `name`, on `geometry`."""
    from .element_maps import map_view
    from .show import _home

    try:
        view = map_view(project[geometry], geometry, drawn)
    except ValueError as error:
        raise refused(f'{name} cannot be drawn: {error}') from None
    _home(project, [view], [geometry])
    return view


def read_from(project: Any, name: str) -> list[str]:
    """The objects whose geometry a stress or a comparison can be drawn on: itself, and for a
    comparison the field's stress, whose model holds the same component."""
    field = (project.provenance.get(name) or {}).get('params', {}).get('field')
    return [name, *([field] if field in project else [])]


def not_its_model(project: Any, names: list[str], geometry: str) -> str:
    """Why nothing read from `names` is drawn on `geometry`: every one is linked with another.
    '' when one is linked with it, or with none, as a stress read in another project is; its
    elements are then found by place."""
    from .selection import linked_geometry

    homes = [linked_geometry(project, name) for name in names]
    return '' if geometry in homes or None in homes else f'{names[0]} goes with {homes[0]}, not {geometry}'


def _highest(name: str, stress: Any) -> dict:
    """The elements of a stress by their RMS stress, the highest first."""
    order = np.argsort(-stress.rms, kind='stable')[:LISTED]
    title = f'{name}: ' + (f'the {LISTED} highest of {len(stress.rms):,} elements'
                           if len(stress.rms) > LISTED else 'its elements, the highest first')
    return v.table(title, ['Element', 'RMS von Mises stress [Pa]', 'X [m]', 'Y [m]', 'Z [m]'],
                   [[str(int(stress.element[i])), f'{stress.rms[i]:.6g}',
                     *(f'{x:.6g}' for x in stress.xyz[i])] for i in order])


def _stress_rows(stress: Any) -> list[dict]:
    """What an element stress says beside its drawing."""
    top = int(np.argmax(stress.rms))
    low, high = stress.band
    mean = float(np.sqrt(np.average(stress.rms ** 2, weights=stress.volume)))
    rows = [v.row('Band', f'{low:g} to {high:g} Hz', None, 'info'),
            v.row('Elements', float(len(stress.element)), '', 'info'),
            v.row('Highest RMS', float(stress.rms[top]), 'Pa', 'info'),
            v.row('At element', str(int(stress.element[top])), None, 'info'),
            v.row('RMS over the volume', mean, 'Pa', 'info')]
    if stress.comment:
        rows.append(v.row('From', stress.comment, None, 'info'))
    if not stress.rms.any():
        rows.append(v.row('Note', 'the response moves nothing in this band', None, 'warn'))
    return rows


def _comparison_rows(compared: Any) -> list[dict]:
    """What a comparison says beside its drawing: the scores, and what they leave out."""
    from .element_maps import score_lines

    rows = [v.row('Elements compared', float(len(compared.element)), '', 'info')]
    if compared.judged:
        # a test with no stress in some element is infinitely far below, which no number says
        for label, value in (('RMS error', compared.error_db), ('Mean', compared.mean_db)):
            rows.append(v.row(label, value, 'dB', 'info') if np.isfinite(value) else
                        v.row(label, 'not finite: the test has no stress in an element the '
                              'field strains', None, 'warn'))
        rows.append(v.row(f'Within ±{compared.tolerance_db:g} dB', 100.0 * compared.within,
                          '% of volume', 'info'))
        ratio = np.where(np.isnan(compared.ratio_db), 0.0, compared.ratio_db)
        for label, at in (('Furthest above', int(np.argmax(ratio))),
                          ('Furthest below', int(np.argmin(ratio)))):
            if (ratio[at] > 0) == (label == 'Furthest above') and ratio[at]:
                rows.append(v.row(label, f'{ratio[at]:+.1f} dB at element '
                                  f'{int(compared.element[at])}', None, 'info'))
    else:
        rows.append(v.row('Result', score_lines(compared)[0], None, 'warn'))
    if 0 < compared.judged < len(compared.element):
        rows.append(v.row('Not judged', score_lines(compared)[-1], None, 'warn'))
    for count, owner in zip(compared.unmatched, ('test', 'field'), strict=True):
        if count:
            rows.append(v.row('Left out', f'{count:,} of the {owner}\'s elements, which the other '
                              'stress does not hold', None, 'warn'))
    return rows


def stress_views(project: Any, name: str, geometry: str = '') -> list[dict]:
    """A stress or a comparison of the project as it is drawn when it is selected: mapped on the
    `geometry` selected with it. Without one a stress is the table of its elements, and a
    comparison its scatter plot."""
    from hertzforge.core.element_stress import StressComparison

    from .element_maps import stress_scatter

    held = project[name]
    stage = [_stage(project, name, held, geometry)] if geometry else []
    if isinstance(held, StressComparison):
        return [*stage, stress_scatter(held), v.reading(name, _comparison_rows(held))]
    return [*(stage or [_highest(name, held)]), v.reading(name, _stress_rows(held))]


def _density_plot(name: str, density: Any, project: Any, band: tuple[float, float]) -> dict | None:
    """The density's autospectra with the band on them, dragged to read another."""
    from .ops_project import plot

    autos = [i for i in range(density.num_records)
             if density.reference_dof[i] == density.response_dof[i]]
    if not autos:
        return None
    records = ', '.join(str(i + 1) for i in autos[:DRAWN])
    [view] = plot(project, {'data': name, 'records': records, 'component': 'magnitude',
                            'limits': False})
    if len(autos) > DRAWN:
        view['title'] = f'{view["title"]} (the first {DRAWN} of {len(autos)} autospectra)'
    left, right = density.bin_bounds()
    view['regions'] = [v.region(*band, 'span', 'Band',
                                v.dragging('project.compute_element_stress', {}, 'low', 'high'),
                                between=(max(float(left[0]), 0.0), float(right[-1])), figures=4)]
    return view


def compute_element_stress(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compute_element_stress`: each element's rms von Mises stress under a CPSD of
    forces or modal displacements over a band, drawn on the model with the density and its band;
    with `keep`, added to the project (`Project.compute_element_stress`)."""
    source, response = params['source'], params['response']
    density = project[response]
    band = _band(density, params['low'], params['high'])
    with core_refusals():
        if params['keep']:
            added = project.compute_element_stress(source, response, band=band)
            stress = project[added]
        else:
            added, stress = None, project.read_element_stress(source, response, band=band)
    rows = _stress_rows(stress)
    if added:
        rows.insert(0, v.row('Added', added, None, 'info'))
    plotted = _density_plot(response, density, project, stress.band)
    found = project.geometry_for(source)
    if found is None:
        raise refused(f'{source} has no geometry to be drawn on: link it with its model')
    return [_stage(project, source, stress, found[0]), *([plotted] if plotted else []),
            v.reading(added or f'{source} under {response}', rows)]


def compare_element_stresses(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compare_element_stresses`: one element stress over another in dB: the test's
    stress against the field's and the scores, and the ratio on `geometry` when one is given;
    with `keep`, added to the project (`Project.compare_element_stresses`)."""
    from .element_maps import stress_scatter

    test, field, tolerance = params['test'], params['field'], params['tolerance']
    geometry = params['geometry']
    if geometry and (said := not_its_model(project, [test, field], geometry)):
        raise refused(said)
    with core_refusals():
        if params['keep']:
            added = project.compare_element_stresses(test, field, tolerance_db=tolerance)
            compared = project[added]
        else:
            added, compared = None, project.read_stress_comparison(test, field,
                                                                   tolerance_db=tolerance)
    rows = _comparison_rows(compared)
    if added:
        rows.insert(0, v.row('Added', added, None, 'info'))
    stage = [_stage(project, f'{test} over {field}', compared, geometry)] if geometry else []
    return [*stage, stress_scatter(compared),
            v.reading(added or f'{test} over {field}', rows)]


def _kept(params: dict[str, Any]) -> bool:
    return params['keep']


OPERATIONS = (
    Operation(
        id='project.compute_element_stress', title='RMS Stress', workspace='modal',
        summary='Each element\'s RMS von Mises stress under a random response, over a band: from '
                'a CPSD of the forces, or of the modal displacements. Drag the band on the plot.',
        params=(SHAPES, RESPONSE, LOW, HIGH, KEEP), outputs=('shape3d', 'spectrum', 'reading'),
        run=compute_element_stress, edits_when=_kept, commits='keep', opens_previewed=True),
    Operation(
        id='project.compare_element_stresses', title='Compare Stress', workspace='modal',
        summary='The first stress picked over the second on each element, in dB, with the RMS '
                'error, the mean and the share within the tolerance, by volume, and a plot of one '
                'against the other. Select a geometry too to see it on the model.',
        params=(TEST, FIELD, GEOMETRY, TOLERANCE, KEEP), outputs=('shape3d', 'scatter', 'reading'),
        run=compare_element_stresses, edits_when=_kept, commits='keep', opens_previewed=True),
)
