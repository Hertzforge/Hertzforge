"""Elements each drawn in the color of one value that does not move: the rms von Mises stress of a
random response (`core.element_stress.ElementStress`), or the ratio in dB of one such stress to
another (`StressComparison`).

The view is the model standing still, with the elements that have a value drawn over it
(`element_map`) and the rest gray, or those elements alone. A stress is on the colormap from zero;
a ratio is on flat steps as wide as its tolerance, gray within it, red above and blue below, with
the scores written over its legend. `stress_scatter` draws a comparison's other reading, the test's
stress against the field's with a point an element.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import views as v
from .mesh import drawn_mesh, outline
from .ops_element_shapes import fanned, outside_faces, with_rows


def score_lines(compared: Any) -> list[str]:
    """What a comparison scores, as its legend says it."""
    if not compared.judged:
        return ['No element was judged: the field has no stress in any of them']
    lines = [f'RMS error {compared.error_db:.1f} dB, mean {compared.mean_db:+.1f} dB',
             f'{100 * compared.within:.0f} % of the volume within ±{compared.tolerance_db:g} dB']
    unjudged = len(compared.element) - compared.judged
    if unjudged:
        lines.append(f'{unjudged:,} element{"s" * (unjudged != 1)} with no field stress not judged')
    return lines


def element_map(stress: Any, color_max: float = 0.0) -> dict:
    """The `element_map` of a stress or a comparison, without its faces: `color_max` (Pa) is the
    top of a stress's scale when above 0, else its largest value."""
    from hertzforge.core.element_stress import StressComparison

    if isinstance(stress, StressComparison):
        if color_max:
            raise ValueError("a ratio's scale is set by its tolerance and has no top to state")
        return {'label': 'Test over field RMS von Mises stress', 'unit': 'dB',
                'elements': len(stress.element),
                'values': np.ascontiguousarray(stress.ratio_db, np.float32),
                'max': stress.tolerance_db, 'tolerance_db': stress.tolerance_db,
                'scores': score_lines(stress)}
    low, high = stress.band
    out = {'label': f'RMS von Mises stress, {low:g} to {high:g} Hz', 'unit': 'Pa',
           'elements': len(stress.element),
           'values': np.ascontiguousarray(stress.rms, np.float32),
           'max': float(color_max) if color_max > 0 else float(stress.rms.max())}
    if color_max > 0:
        out['stated'] = True
    return out


def stress_scatter(compared: Any) -> dict:
    """The test's stress against the field's, a point an element, with a line where they are equal
    and one at each side of the tolerance. The axes open logarithmic, where a ratio in dB is a
    distance from the line, or linear when no element has a stress in both."""
    both = (compared.test > 0) & (compared.field > 0)
    scale: v.Scale = 'log' if both.any() else 'linear'
    factor = 10.0 ** (compared.tolerance_db / 20.0)
    return v.scatter('Test Against Field RMS von Mises Stress',
                     v.axis('Field RMS stress', 'Pa', scale), v.axis('Test RMS stress', 'Pa', scale),
                     compared.field, compared.test, point='Element', ids=compared.element,
                     reads=('Test over field', 'dB', compared.ratio_db),
                     lines=[('Test equals field', [1.0], False),
                            (f'±{compared.tolerance_db:g} dB', [1.0 / factor, factor], True)])


def map_view(geometry: Any, name: str, stress: Any, color_max: float = 0.0,
             alone: bool = False) -> dict:
    """A stress or a comparison drawn on `geometry` (`name`), a model that holds its elements,
    found by where they are (`core.element_stress.elements_at`); with `alone`, those elements and
    nothing else. ValueError when the geometry lacks one."""
    from hertzforge.core.element_stress import elements_at

    held = element_map(stress, color_max)
    try:
        elements = elements_at(geometry, stress)
    except ValueError as error:
        raise ValueError(f'on {name}, {error}') from None
    faces = outside_faces(geometry, elements)
    skin, owner = fanned(faces)
    if alone:
        rows, empty = np.zeros(0, dtype=np.int64), np.zeros((0, 3), dtype=np.int64)
        every, triangles, lines, remap = with_rows(rows, empty, empty[:, :2], skin,
                                                   geometry.num_nodes)
        lines = remap[outline([list(corners) for corners, _owner in faces])]
        # the surface under the colors, which a see-through or uncolored view shows
        triangles = remap[skin]
    else:
        every, triangles, lines, remap = with_rows(*drawn_mesh(geometry), skin,
                                                   geometry.num_nodes)
    held['triangles'] = np.ascontiguousarray(remap[skin], np.uint32)
    held['owner'] = np.ascontiguousarray(owner, np.uint32)
    out = v.shape3d(f'{held["label"]} on {name}', 'm' if geometry.units_defined else 'undefined',
                    np.asarray(geometry.node_xyz, dtype=float)[every], [], triangles=triangles,
                    lines=lines, node_ids=np.asarray(geometry.node_id)[every])
    out['element_map'] = held
    return out
