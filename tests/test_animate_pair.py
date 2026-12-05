"""Two mode shapes overlaid: `core.shapes.paired_mode` turns the second
mode to move with the first, measuring the turn on the projection when the
two sets live on different geometries. The report's overlay block uses it.
"""

from __future__ import annotations

import numpy as np

from hertzforge.core.shapes import ShapeSet


def test_sets_sharing_no_dofs_align_only_through_the_projection():
    """A test set and an FE model rarely share a DOF label; the
    projection — the model carried onto the test DOFs — is what the
    alignment is measured on, and it is applied to the model itself."""
    from hertzforge.core.shapes import paired_mode

    up = np.array([[1.0, 2.0]])
    test = ShapeSet([10.0], [0.01], ['1X+', '2X+'], up)
    model = ShapeSet([10.0], [0.01], ['101X+', '102X+'], -up)
    projected = ShapeSet([10.0], [0.01], ['1X+', '2X+'], -up)
    assert np.allclose(paired_mode(test, 0, model, 0, projected), up[0])
    assert np.allclose(paired_mode(test, 0, model, 0), -up[0]), \
        'without it there is nothing shared to turn by'
