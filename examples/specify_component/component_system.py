"""The made-up system the two component examples derive a specification from.

Nothing here was measured. The system is the demonstration box with its component
(`hertzforge.demo.barc`), free in space, and everything is computed from its model
with fixed seeds and marked simulated:

- three flights, recorded at six gauges on the box and none at the component. The
  forces are at the box's four bottom corners, with a quieter one on each side wall
  that no lab test applies;
- two runs of a system-level lab test on another unit of the same design, driven at
  the four corners alone, with gauges at the six places, at the component's mounting
  points and on the component. The first run gives the FRFs, the second is what a map
  is checked with;
- the component on a rigid fixture, as the FRFs from the motion of its base.

The model is known here, so the motion the flights had at the component is known too,
and a mapped level can be set beside it. A real job has no such record.
"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

import hertzforge
from hertzforge.core import table_coordinates as tc
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, Frf, TimeHistory
from hertzforge.core.transform import matrix_at
from hertzforge.demo import barc
from hertzforge.figure import reading_views
from hertzforge.units import si_factor

G = si_factor('g')
SEED = 2028
RATE_HZ, SECONDS, FRAME_S = 2560.0, 24.0, 0.5
#: the share of critical damping given to every mode, and how far up the modes go, Hz
DAMPING, MODES_TO_HZ = 0.02, 2600.0
#: the band of the job, Hz
LOW_HZ, HIGH_HZ = 20.0, 1000.0

#: where the gauges are on the box, in inches: spread over its walls, none at the component
GAUGES_AT = ((-2.875, 2.5, 2.5), (2.875, 2.5, 0.5), (-2.875, -1.0, 0.5), (2.875, -1.0, 2.5),
             (-1.0, -2.875, 2.0), (1.0, 2.875, 0.5))
#: the four corners of the component's feet on the box, and the middle of its beam
MOUNTS_AT = ((-2.5, 2.875, 1.0), (-2.5, 2.875, 2.0), (2.5, 2.875, 1.0), (2.5, 2.875, 2.0))
BEAM_AT = (0.0, 5.0625, 1.5)
#: the side walls the flight pushes on and the lab does not, and how much quieter that is, dB
WALLS_AT = {(-2.875, 0.0, 1.5): 'X+', (2.875, 0.0, 1.5): 'X-'}
WALLS_DB = -3.0

#: the flights: the level of the corner forces under the demonstration's, dB, and the scatter
#: from flight to flight of the whole and of each force
FLIGHTS = ('Flight 1', 'Flight 2', 'Flight 3')
FORCES_DB, SCATTER_DB = -18.0, (1.0, 1.5)
#: the lab's second run under its first, dB, and how far its unit's modes are from the flown one's
LAB_DB, UNIT_SPREAD = -3.0, 0.01
#: the event: seconds each time, and times
EVENT, EVENT_S, TIMES = 'Descent', 120.0, 10
SYSTEM, COMPONENT, REGION = 'System Life', 'Bench', 'Box Gauges'
GEOMETRY, SHAPES, FIXTURE = 'Box', 'Model Shapes', 'Bench on Fixture'
#: the lab's runs: the one a map is made from, and the one it is checked with
FIRST_RUN, LAB = 'Lab Run 1', 'Lab Run 2'
#: what the project calls the first run's FRFs and its matrix, as it names them itself
FRFS, FITTED = f'{FIRST_RUN} H1 FRFs', f'{FIRST_RUN} CPSDs'
#: a derivation of the system's own event, where the records are screened and reduced
REDUCED = 'Flight Matrices'


class Session:
    """A project, and the workspace's operations run on it."""

    def __init__(self, name: str) -> None:
        self.project = hertzforge.Project(name)
        #: the views each operation gave last, by its id
        self.views: dict[str, list[dict[str, Any]]] = {}

    def run(self, op: str, **params: Any) -> list[str]:
        """Run `project.<op>` as the app does; the names of what it made, in order."""
        before = set(self.project)
        self.views[op] = reading_views(f'project.{op}', self.project, **params)
        return [name for name in self.project if name not in before]

    def rows(self, op: str) -> dict[str, str]:
        """The label and value of every row the operation's readings gave."""
        return {row['label']: str(row['value']) for view in self.views[op]
                if view['view'] == 'reading' for row in view['rows']}

    def table(self, op: str, title: str) -> list[list[str]]:
        """The rows of the operation's table whose title starts with `title`."""
        return next(view['rows'] for view in self.views[op]
                    if view['view'] == 'table' and view['title'].startswith(title))


def _triaxial(nodes: Any) -> list[str]:
    return [f'{node}{axis}+' for node in nodes for axis in 'XYZ']


class System:
    """The model, its places by node, and the records computed from it."""

    def __init__(self) -> None:
        self.model = barc.build()
        self.geometry = barc.geometry()
        self.shapes = self.model.eigensolution(maximum_frequency=MODES_TO_HZ, damping=DAMPING)
        inches = np.asarray(self.geometry.node_xyz) / barc.INCH
        ids = np.asarray(self.geometry.node_id)

        def nearest(place: Any) -> int:
            return int(ids[np.argmin(((inches - np.asarray(place)) ** 2).sum(axis=1))])

        self.gauge_nodes = [nearest(each) for each in GAUGES_AT]
        self.mounts = [nearest(each) for each in MOUNTS_AT]
        self.beam = nearest(BEAM_AT)
        self.gauges, self.at_mounts = _triaxial(self.gauge_nodes), _triaxial(self.mounts)
        self.at_beam = _triaxial([self.beam])
        self.corners = [f'{nearest(corner)}{axis}' for corner in barc.DRIVES.values()
                        for axis in barc.inward(corner)]
        self.walls = [f'{nearest(place)}{axis}' for place, axis in WALLS_AT.items()]
        #: the motion of each flight at the component, which no gauge recorded
        self.truth: dict[str, TimeHistory] = {}

    def motion(self, dofs: list[str], forces: list[str], decibels: Any, rng: np.random.Generator,
               shapes: Any = None) -> tuple[np.ndarray, np.ndarray]:
        """(the acceleration at `dofs`, the forces) over time, for independent random forces whose
        densities are `decibels` over the demonstration's, one to a force."""
        shapes = self.shapes if shapes is None else shapes
        count = int(RATE_HZ * SECONDS)
        modes = np.asarray(shapes.modal_frf(np.fft.rfftfreq(count, 1 / RATE_HZ), power=2)).copy()
        modes[:, 0] = 0.0
        at_forces, at_dofs = (np.asarray(matrix_at(shapes, each).values) for each in (forces, dofs))
        density = barc.FORCE_LEVEL * barc.LBF ** 2 * 10 ** (np.asarray(decibels) / 10)
        size = (len(forces), modes.shape[1])
        force = (np.sqrt(density * RATE_HZ * count / 4)[:, None]
                 * (rng.normal(size=size) + 1j * rng.normal(size=size)))
        motion = np.fft.irfft(at_dofs @ (modes * (at_forces.T @ force)), n=count, axis=1)
        motion += rng.normal(0, 1e-4 * G, motion.shape)
        return motion, np.fft.irfft(force, n=count, axis=1)

    def flights(self, project: Any) -> None:
        """Every flight at the gauges, in the project, and at the component, kept here."""
        rng = np.random.default_rng(SEED)
        forces, dofs = self.corners + self.walls, self.gauges + self.at_mounts + self.at_beam
        quieter = np.where(np.arange(len(forces)) < len(self.corners), 0.0, WALLS_DB)
        for name in FLIGHTS:
            decibels = (FORCES_DB + quieter + rng.normal(0, SCATTER_DB[0])
                        + rng.normal(0, SCATTER_DB[1], len(forces)))
            motion, _force = self.motion(dofs, forces, decibels, rng)
            many = len(self.gauges)
            project.add(name, _history(motion[:many], self.gauges))
            self.truth[name] = _history(motion[many:], dofs[many:])

    def lab(self, project: Any) -> None:
        """The lab test's first run with its FRFs and its matrix, and the matrix of the second."""
        rng = np.random.default_rng(SEED + 1)
        unit = copy.deepcopy(self.shapes)
        unit.frequency = unit.frequency * (1.0 + UNIT_SPREAD * rng.uniform(-1, 1, unit.num_shapes))
        dofs = self.gauges + self.at_mounts + self.at_beam
        motion, force = self.motion(dofs, self.corners, np.full(len(self.corners), FORCES_DB), rng, unit)
        first = TimeHistory(np.arange(motion.shape[1]) / RATE_HZ, np.vstack([motion, force]),
                            response_dof=dofs + self.corners, ordinate_dim=(
                                ['acceleration'] * len(dofs) + ['force'] * len(self.corners)))
        first.source, first.averaging = SIM, averaging()
        project.add(FIRST_RUN, first)
        project.compute_frfs(FIRST_RUN, 'H1')
        project.compute_cpsds(FIRST_RUN)
        second, _force = self.motion(dofs, self.corners, np.full(len(self.corners), FORCES_DB + LAB_DB),
                                     rng, unit)
        project.add(LAB, _history(second, dofs).compute_cpsds(averaging()))
        project[LAB].source = SIM

    def on_fixture(self) -> Frf:
        """The component on a rigid fixture: its beam's acceleration for a unit of each of the six
        motions of the base about the center of its mounting points."""
        box = {int(node) for element in self.geometry.elements_in('box')
               for node in self.geometry.elem_conn[np.flatnonzero(self.geometry.elem_id == element)[0]]}
        held = self.model.eigensolution(maximum_frequency=MODES_TO_HZ, damping=DAMPING, fixed=[
            f'{node}{axis}' for node in box for axis in 'XYZ'])
        ids = list(self.geometry.node_id)
        xyz = np.asarray(self.geometry.node_xyz)
        center = xyz[[ids.index(node) for node in self.mounts]].mean(axis=0)
        dofs = self.model.dof_strings()
        moves = np.zeros((len(dofs), 6))
        for row, dof in enumerate(dofs):
            node, axis = int(dof[:-(3 if 'R' in dof else 2)]), 'XYZ'.index(dof[-2])
            unit = np.eye(3)[axis]
            if 'R' in dof:
                moves[row, 3:] = unit
            else:
                moves[row] = [*unit, *np.cross(xyz[ids.index(node)] - center, unit)]
        mass, _stiffness = self.model.sparse_matrices()
        driven = np.asarray(matrix_at(held, dofs).values).real.T @ (mass @ moves)
        at_beam = np.asarray(matrix_at(held, self.at_beam).values).real
        lines = np.arange(LOW_HZ, HIGH_HZ + 1.0, 1 / FRAME_S)
        share = np.asarray(held.modal_frf(lines, power=2))
        values = (moves[[dofs.index(each) for each in self.at_beam]][:, :, None]
                  - np.einsum('pm,ml,mb->pbl', at_beam, share, driven))
        motions = [f'{each}+' for each in tc.MOTIONS]
        out = Frf(lines, values.reshape(-1, lines.size), response_dof=[
            each for each in self.at_beam for _motion in motions], reference_dof=motions * 3,
            ordinate_dim=(['acceleration/acceleration'] * 3
                          + ['acceleration/angular_acceleration'] * 3) * 3)
        out.source = SIM
        return out


def averaging() -> Averaging:
    """The frames every spectrum here is averaged over: the ones Reduce Data is asked for."""
    return Averaging(int(FRAME_S * RATE_HZ), overlap=0.5, window='hann',
                     frames=int(2 * SECONDS / FRAME_S) - 1)


def _history(motion: np.ndarray, dofs: list[str]) -> TimeHistory:
    history = TimeHistory(np.arange(motion.shape[1]) / RATE_HZ, motion.copy(), response_dof=dofs,
                          ordinate_dim='acceleration')
    history.source = SIM
    return history
