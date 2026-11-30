"""The printed benchmark rig: a hub with four bolt-on arms, an exciter under
each arm's tip, and a gauge on every tip and two on the hub, hung free.

The rig is a low-cost test article for multi-shaker control laws: four small
audio exciters drive it and six accelerometers read it, so a 4 x 6 control
problem fits on a bench. It is 3D printed in PETG. Each printed part is drawn
as a thin-walled box (two skins, a wall round the outline and an internal wall
every 10 mm), so a stock slicer profile prints it fully dense, and this model
puts a flat shell element on every skin and every wall:

- The hub is an octagon 140 mm across the flats and 20 mm deep. Each flat
  carries a seat tab, the lower half of the depth, 30 mm long.
- Four arms, 30 mm wide: two short ones (A, on the +X and -X flats) and two
  long ones (B, on +Y and -Y), so the arms do not share one frequency. An
  arm's tongue is the upper half of its depth and laps over the hub's tab,
  where one screw joins them. The lap is joined over its whole area
  ('whole lap', the stiffest a closed joint can be) or only within 7.5 mm of
  the screw ('near the bolt', the softest a closed joint is likely to be).
- Each arm ends in a 60 mm square pad. An exciter's plate screws to the pad's
  underside: the plate and coil ride on the pad, held rigidly out to the
  voice coil's circle, and the magnet hangs below on the exciter's own
  suspension (a spring), as it does in the part.
- Six gauge seats, one on each pad and two on the hub, each a block through
  the depth of its part (rigid here). Each takes either gauge: an industrial
  accelerometer of 145 g bolted to the seat with its cable plug on its side
  connector ('industrial'), or a small gauge board on standoffs ('board').
- Two members ride on the hub, each a fixed part and a moving mass on a
  spring: a clamped strip (200 Hz at small level, a member that hardens) and
  a magnet member (100 Hz, one that softens). Here they are linear, at their
  small-level frequencies.

Masses with a size that matters to the modes (a gauge, its plug, a member's
fixed parts) are each a cloud of eight point masses joined rigidly to where
the part is held, placed so that the cloud has the part's mass and its
moments of inertia (`_cloud`). A point mass carries no inertia of its own,
and leaving the gauges' out moves the modes from about 100 Hz up by several
percent.

Every number is from the parts' data sheets, the CAD's weights or an
estimate; nothing has been measured on a printed rig. The exciter's magnet
weight is not published (90 g here; 70 to 110 g is possible), and it sets the
modes near 80 to 100 Hz where the magnets bounce among the arms. The PETG's
modulus is taken at 1.6 GPa in the layer plane (makers' sheets give 1.46 to
1.81) and its damping as 1 percent of critical (a loss tangent near 0.02 is
published for printed PETG). With the industrial gauges the rig weighs about
2.39 kg and its first two flexible modes, the arms and magnets moving together,
are near 28 and 46 Hz; with the boards about 1.33 kg and 38 and 59 Hz.

The channel table is set up as a test is: a four-exciter random test
controlled at the arm tips. Channels 1 to 4 are the drives, each exciter's
force up on its pad, in N. Channels 5 to 8 are the tip gauges, the control
channels, one per drive, in one control group with abort levels. Channels 9
and 10 are the hub gauges, responses that are recorded and not controlled,
marked as limit channels because the members that change with level ride on
the hub. The table names its control loop, 'MIMO Random', with those controls
and drives, and carries the gauges' sensitivities, ranges and IEPE settings
from their data sheets. With the modes solved, they are projected onto every
channel ('Benchmark Rig Modes @ Test DOFs').

A drive is the force on the pad alone. The exciter pushes its magnet the
other way with the same force, and the magnet is in the model on its
suspension, but a test geometry node carries one force, so a drive here is
what a shaker bolted to the pad would apply.

    from hertzforge.demo import benchmark_rig

    benchmark_rig.project(solved=True).save('benchmark-rig.hforge')

Run it directly to print the model and its first modes:

    python3 -m hertzforge.demo.benchmark_rig
"""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

import numpy as np

from hertzforge import View, fem
from hertzforge.demo import color_groups

MM = 1e-3

# ---- the grid and the print rule, mm ---------------------------------------
#: every outline and internal wall sits on a grid this fine
GRID = 5.0
#: overall depth of the hub and the arms
DEPTH = 20.0
#: skins, eight printed layers of 0.2 mm
SKIN = 1.6
#: walls, four printed lines of 0.42 mm
WALL = 1.68

# ---- hub and arms, mm -------------------------------------------------------
#: half the hub's width across the flats that carry arms
HUB_HALF = 70.0
#: the corner faces lie on |x| + |y| = HUB_DIAG, so every vertex is on the grid
HUB_DIAG = 100.0
#: the seat tab sticks out this far from a flat
TAB_LENGTH = 30.0
#: arm width
ARM_WIDTH = 30.0
#: arm body length between the tab's end and the pad: A short, B long
BODY_LENGTH = {'A': 30.0, 'B': 45.0}
#: the square tip pad
PAD = 60.0

# ---- PETG, in the layer plane ----------------------------------------------
YOUNGS_MODULUS = 1.6e9     #: Pa
DENSITY = 1270.0           #: kg/m^3
POISSON = 0.38

# ---- the exciter ------------------------------------------------------------
#: plate and coil (9.95 g moving mass on the sheet) and the screws holding them
EXCITER_RIDER = 0.012      #: kg
#: magnet, cup and housing: not published; 70 to 110 g is possible
EXCITER_MAGNET = 0.090     #: kg
#: suspension stiffness from the sheet's resonance (240 Hz) and moving mass
EXCITER_STIFFNESS = (2 * math.pi * 240.0) ** 2 * 9.95e-3   #: N/m
#: the voice coil's diameter; the pad is held rigidly out to this circle, mm
COIL_DIAMETER = 32.0
#: the pad's solid corner blocks and ring wall, which the shells do not draw
PAD_SOLID = 0.0043         #: kg, per pad

# ---- members and hardware on the hub ----------------------------------------
#: (label, where on the hub (mm), fixed parts kg, their inertia kg m^2,
#: moving mass kg, its small-level frequency Hz)
MEMBERS = (('strip', (0.0, -35.0), 0.140, (9e-6, 7.5e-5, 7.5e-5), 0.026, 200.0),
           ('magnet member', (0.0, 35.0), 0.045, (4e-6, 2e-5, 2e-5), 0.006, 100.0))
#: the screw, sleeve, washers, spring and nut at each arm's joint
JOINT_HARDWARE = 0.012     #: kg
#: each of the four unused seat tabs on the hub's corner faces
SPARE_TAB = 0.006          #: kg

# ---- gauge seats and gauges -------------------------------------------------
#: the two gauge positions on the hub, mm
HUB_GAUGES = ((-40.0, 0.0), (40.0, 0.0))
#: a seat runs this far from the bolt toward the connector, and this far the
#: other way, and is this wide, mm
SEAT_BACK, SEAT_FRONT, SEAT_WIDTH = 12.0, 26.0, 26.88
#: the way a gauge's connector points, degrees from the arm's outward
#: direction seen from above (across the arm), and on the hub from +X
GAUGE_TURN, HUB_GAUGE_TURN = 90.0, 90.0
#: the seat's insert(s), in every seat
SEAT_INSERTS = 0.0046      #: kg
#: a seat's plastic beyond the walls the shells already have there
SEAT_SOLID = {'arm': 0.0099, 'hub': 0.0108}   #: kg
#: the industrial gauge: body length (without connector), width, height,
#: overall length with its connector, bolt axis to the connector's face, mm
GAUGE_BODY = (35.3, 25.1, 27.7)
GAUGE_OVERALL, GAUGE_BOLT_TO_SHOULDER = 52.1, 10.5
GAUGE_MASS = 0.145         #: kg
#: its cable's plug: mass, length and diameter, and how far it screws over the
#: connector, mm
PLUG_MASS = 0.036          #: kg
PLUG_LENGTH, PLUG_DIAMETER, PLUG_OVER = 55.0, 22.0, 10.0
#: the gauge board with its screws, spacers and the first of its cable
BOARD_MASS = 0.0046        #: kg

# ---- the model ------------------------------------------------------------
GAUGES = ('industrial', 'board', 'none')
JOINTS = ('whole lap', 'near the bolt')
#: a joint 'near the bolt' holds within this radius of the screw, mm
NEAR_BOLT = 7.5
#: sideways over axial stiffness of a suspension: held stiffly sideways
SIDEWAYS = 1e4
#: the modes: every mode to this frequency, Hz, each given this fraction of
#: critical damping
SOLVE_TO = 1000.0
DAMPING = 0.01
#: the test geometry's node numbers, first of each run
GAUGE_IDS = 101
DRIVE_IDS = 201
#: the arms, in order: (kind, direction in degrees from +X)
ARMS = (('A', 0), ('B', 90), ('A', 180), ('B', 270))
#: each element group's color (`drawing.viz.geometry.PALETTE`): the hub
#: blue, the short arms orange and the long ones green, the gauges red, the
#: exciters purple, the members brown, rigid links gray, springs cyan
VIEW = View(eye=(1.0, -1.4, 1.0), up=(0.0, 0.0, 1.0))


def arm_name(kind: str, degrees: int) -> str:
    """An arm's name, 'arm A at 0'."""
    return f'arm {kind} at {degrees}'


def _turn(degrees: float, dx: float = 0.0):
    """A function taking a part's local (x, y), mm, to the rig's: turned by
    `degrees` (a multiple of 90) about Z after moving `dx` along local x."""
    c, s = round(math.cos(math.radians(degrees))), round(math.sin(math.radians(degrees)))
    return lambda x, y: (c * (x + dx) - s * y, s * (x + dx) + c * y)


def _cloud(mass: float, inertia: tuple[float, float, float]) -> list[tuple[float, float, float]]:
    """Eight offsets, m, at which eight point masses of mass / 8 have `mass`
    and the principal moments of inertia `inertia` (kg m^2, about the global
    axes through their centre): the corners of a box whose second moments are
    those the inertia implies."""
    ix, iy, iz = inertia
    second = [(iy + iz - ix) / 2, (ix + iz - iy) / 2, (ix + iy - iz) / 2]
    half = [math.sqrt(max(s, 0.0) / mass) for s in second]
    return [(sx * half[0], sy * half[1], sz * half[2])
            for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]


class _Builder:
    """Nodes on a grid, shared inside a part and kept apart between parts,
    and the elements on them in element groups, each group one property set."""

    def __init__(self) -> None:
        self.model = fem.Model('Benchmark Rig', length_unit='m')
        self.ids: dict[tuple, int] = {}
        #: {group: GroupProperties} for the shells
        self.shells: dict[str, fem.GroupProperties] = {}
        #: {group: (mass each, [node, ...])}
        self.masses: dict[str, tuple[float, list[int]]] = {}
        #: {group: (stiffness, [(node, node), ...])}
        self.springs: dict[str, tuple[tuple, list[tuple[int, int]]]] = {}

    def node(self, tag: str, x: float, y: float, z: float) -> int:
        key = (tag, round(x * 1000), round(y * 1000), round(z * 1000))
        if key not in self.ids:
            self.ids[key] = len(self.ids) + 1
            self.model.add_node(self.ids[key], x * MM, y * MM, z * MM)
        return self.ids[key]

    def find(self, tag: str, x: float, y: float, z: float) -> int | None:
        return self.ids.get((tag, round(x * 1000), round(y * 1000), round(z * 1000)))

    def shell(self, nodes: list[int], group: str, material: fem.Material,
              thickness: float) -> None:
        """A quad or a triangle in element group `group` (triangles in a group
        of their own, ', triangles' after it), `thickness` in mm."""
        if len(nodes) == 3:
            group += ', triangles'
        self.shells.setdefault(group, fem.GroupProperties(material, thickness * MM))
        add = self.model.add_plate if len(nodes) == 4 else self.model.add_triangle
        add(nodes, material, thickness * MM, group=group)

    def rigid(self, a: int, b: int, group: str) -> None:
        self.model.add_rigid_link(a, b, group=group)

    def mass(self, node: int, kg: float, group: str) -> None:
        each, nodes = self.masses.setdefault(group, (kg, []))
        if not math.isclose(each, kg):
            raise ValueError(f'{group} holds {each} kg masses, not {kg}')
        nodes.append(node)

    def body(self, tag: str, at: tuple[float, float, float], held: int, kg: float,
             inertia: tuple[float, float, float], group: str) -> None:
        """A part of mass `kg` and `inertia` centred at `at` (mm) and held
        rigidly by node `held`: a cloud of eight point masses (`_cloud`)."""
        for k, (dx, dy, dz) in enumerate(_cloud(kg, inertia)):
            node = self.node(f'{tag} {k}', at[0] + dx / MM, at[1] + dy / MM, at[2] + dz / MM)
            self.rigid(held, node, group + ' mounts')
            self.mass(node, kg / 8, group)

    def sprung(self, tag: str, at: tuple[float, float, float], on: int, kg: float,
               stiffness: float, group: str) -> int:
        """A mass at `at` (mm) on a spring from node `on`, `stiffness` (N/m)
        along Z and held stiffly sideways. Returns its node."""
        node = self.node(tag, *at)
        self.mass(node, kg, group)
        k = (SIDEWAYS * stiffness, SIDEWAYS * stiffness, stiffness, None, None, None)
        spring = self.springs.setdefault(group + ' suspensions', (k, []))
        if spring[0] != k:
            raise ValueError(f'{group} suspensions are not all one stiffness')
        spring[1].append((on, node))
        return node

    def box(self, tag: str, place, inside, levels: list[float], materials, span: int = 40,
            xline=lambda k: k % 2 == 0, yline=lambda k: k % 2 == 0,
            skip_wall=lambda a, b: False) -> None:
        """One thin-walled box on the grid. `inside(i, j)` says which grid
        points (local indices, GRID apart) belong to it, `place(x, y)` takes
        local mm to the rig's. Skins on the lowest and highest of `levels`,
        walls on the outline and on the grid lines `xline(i)` / `yline(j)`,
        `materials` the skins' and the walls'."""
        skin, wall = materials
        polygons = []
        for i in range(-span, span):
            for j in range(-span, span):
                corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
                keep = [c for c in corners if inside(*c)]
                if len(keep) >= 3:
                    polygons.append(keep)

        def at(c, z):
            return self.node(tag, *place(c[0] * GRID, c[1] * GRID), z)

        edges: dict[tuple, int] = {}
        for polygon in polygons:
            for z in (levels[0], levels[-1]):
                self.shell([at(c, z) for c in polygon], f'{tag} skins', skin, SKIN)
            for a, b in zip(polygon, polygon[1:] + polygon[:1]):
                key = (min(a, b), max(a, b))
                edges[key] = edges.get(key, 0) + 1
        group = f'{tag} walls' if len(levels) == 3 else f'{tag} half-depth walls'
        for (a, b), count in edges.items():
            if count == 1:
                if skip_wall(a, b):
                    continue
            elif not ((a[0] == b[0] and xline(a[0])) or (a[1] == b[1] and yline(a[1]))):
                continue
            for z0, z1 in pairwise(levels):
                self.shell([at(a, z0), at(b, z0), at(b, z1), at(a, z1)], group, wall, WALL)


def build(gauges: str = 'industrial', joint: str = 'whole lap',
          youngs_modulus: float = YOUNGS_MODULUS) -> Any:
    """The rig as a geometry whose element groups carry their properties, so
    `fem.Model.from_geometry` builds it and a project solves it.

    Parameters
    ----------
    gauges : {'industrial', 'board', 'none'}
        What is on the six seats: the industrial gauge and its plug, the
        gauge board, or nothing (the seats and inserts alone).
    joint : {'whole lap', 'near the bolt'}
        How much of each arm's lap the joint holds.
    youngs_modulus : float
        The PETG's modulus, Pa.

    Returns
    -------
    Geometry
    """
    if gauges not in GAUGES:
        raise ValueError(f'gauges is one of {GAUGES}, not {gauges!r}')
    if joint not in JOINTS:
        raise ValueError(f'joint is one of {JOINTS}, not {joint!r}')
    b = _Builder()
    skin = fem.Material('PETG skin', youngs_modulus, DENSITY, POISSON)
    # walls run between the skins' mid-planes, so a little of each skin is
    # counted twice: thin the walls in density to match
    full = fem.Material('PETG wall', youngs_modulus,
                        DENSITY * (DEPTH - 2 * SKIN) / (DEPTH - SKIN), POISSON)
    half = fem.Material('PETG wall, half depth', youngs_modulus,
                        DENSITY * (DEPTH / 2 - 2 * SKIN) / (DEPTH / 2 - SKIN / 2), POISSON)
    bottom, middle, top = SKIN / 2, DEPTH / 2, DEPTH - SKIN / 2
    n_half, n_diag = round(HUB_HALF / GRID), round(HUB_DIAG / GRID)
    n_tab, n_wide = round(TAB_LENGTH / GRID), round(ARM_WIDTH / 2 / GRID)
    odd = lambda k: k % 2 == 1

    b.box('hub', _turn(0), lambda i, j: abs(i) <= n_half and abs(j) <= n_half
          and abs(i) + abs(j) <= n_diag, [bottom, middle, top], (skin, full))

    def seat(tag: str, at: tuple[float, float], degrees: float, where: str) -> int:
        """A gauge seat on part `tag` with its bolt at `at` (mm), the
        connector pointing `degrees` (a multiple of 90): a rigid block
        through the depth, its inserts, its plastic beyond the shells, and the
        gauge on it. Returns the node at the bolt on the top skin."""
        c, s = round(math.cos(math.radians(degrees))), round(math.sin(math.radians(degrees)))
        master = b.find(tag, at[0], at[1], top)
        for z in (bottom, middle, top):
            for si in range(-int(SEAT_FRONT // GRID), int(SEAT_BACK // GRID) + 1):
                for vi in range(-int(SEAT_WIDTH / 2 // GRID), int(SEAT_WIDTH / 2 // GRID) + 1):
                    node = b.find(tag, at[0] + (si * c - vi * s) * GRID,
                                  at[1] + (si * s + vi * c) * GRID, z)
                    if node and node != master:
                        b.rigid(master, node, 'gauge seats')
        b.mass(master, SEAT_INSERTS, 'gauge seat inserts')
        b.mass(master, SEAT_SOLID[where], f'gauge seat plastic, {where}')
        if gauges == 'board':
            b.mass(master, BOARD_MASS, 'gauge boards')
        if gauges == 'industrial':
            up = DEPTH + GAUGE_BODY[2] / 2
            mm2 = MM * MM
            length, width, height = GAUGE_BODY
            # the gauge's body, a block centred a little way from its bolt,
            # away from the connector
            along = (GAUGE_BOLT_TO_SHOULDER - (length - GAUGE_BOLT_TO_SHOULDER)) / 2
            m = GAUGE_MASS
            lengthwise = m * (width ** 2 + height ** 2) / 12 * mm2
            across = m * (length ** 2 + height ** 2) / 12 * mm2
            vertical = m * (length ** 2 + width ** 2) / 12 * mm2
            inertia = (lengthwise, across, vertical) if c else (across, lengthwise, vertical)
            b.body(f'{tag} gauge {at}', (at[0] + along * c, at[1] + along * s, up), master,
                   m, inertia, 'gauges')
            # the cable's plug, a cylinder on the connector
            along = GAUGE_OVERALL - (length - GAUGE_BOLT_TO_SHOULDER) - PLUG_OVER + PLUG_LENGTH / 2
            m, r2, l2 = PLUG_MASS, (PLUG_DIAMETER / 2) ** 2, PLUG_LENGTH ** 2
            axial, side = m * r2 / 2 * mm2, m * (3 * r2 + l2) / 12 * mm2
            inertia = (axial, side, side) if c else (side, axial, side)
            b.body(f'{tag} plug {at}', (at[0] + along * c, at[1] + along * s, up), master,
                   m, inertia, 'gauge plugs')
        return master

    for kind, degrees in ARMS:
        tag = arm_name(kind, degrees)
        place = _turn(degrees, dx=HUB_HALF)       # local x = 0 at the hub's flat
        n_body, n_pad = round(BODY_LENGTH[kind] / GRID), round(PAD / GRID)
        x1, x2 = n_tab + n_body, n_tab + n_body + n_pad
        # the seat tab, part of the hub: the lower half of the depth
        b.box('hub', place, lambda i, j: 0 <= i <= n_tab and abs(j) <= n_wide,
              [bottom, middle], (skin, half), yline=odd,
              skip_wall=lambda p, q: p[0] == 0 and q[0] == 0)
        # the arm's tongue, the upper half, over the tab
        b.box(tag, place, lambda i, j: 0 <= i <= n_tab and abs(j) <= n_wide,
              [middle, top], (skin, half), yline=odd,
              skip_wall=lambda p, q, n=n_tab: p[0] == n and q[0] == n)
        # the arm's body and tip pad, full depth
        b.box(tag, place, lambda i, j, a=x1, e=x2, p=n_pad: (n_tab <= i <= a and abs(j) <= n_wide)
              or (a <= i <= e and abs(j) <= p // 2), [bottom, middle, top], (skin, full),
              yline=odd)
        # the joint: the tongue held to the tab over the lap or near the screw
        cx = TAB_LENGTH / 2
        for i in range(n_tab + 1):
            for j in range(-n_wide, n_wide + 1):
                x, y = i * GRID, j * GRID
                if joint == 'near the bolt' and math.hypot(x - cx, y) > NEAR_BOLT:
                    continue
                b.rigid(b.find('hub', *place(x, y), middle), b.find(tag, *place(x, y), middle),
                        'arm joints')
        b.mass(b.find('hub', *place(cx, 0.0), bottom), JOINT_HARDWARE, 'joint hardware')
        # the exciter under the pad: held rigidly out to the coil's circle,
        # the plate and coil on it, the magnet on its suspension below
        px = (x1 + n_pad / 2) * GRID
        centre = b.find(tag, *place(px, 0.0), bottom)
        for i in range(-2, 3):
            for j in range(-2, 3):
                if 0 < math.hypot(i, j) * GRID <= COIL_DIAMETER / 2 + 0.5:
                    b.rigid(centre, b.find(tag, *place(px + i * GRID, j * GRID), bottom),
                            'exciter plates')
        b.mass(centre, EXCITER_RIDER, 'exciter plates and coils')
        for i in (-5, 5):
            for j in (-5, 5):
                b.mass(b.find(tag, *place(px + i * GRID, j * GRID), bottom), PAD_SOLID / 4,
                       'pad corner blocks')
        gx, gy = place(px, 0.0)
        b.sprung(f'{tag} magnet', (gx, gy, -10.0), centre, EXCITER_MAGNET,
                                EXCITER_STIFFNESS, 'exciter magnets')
        seat(tag, place(px, 0.0), degrees + GAUGE_TURN, 'arm')
    for sx in (-1, 1):
        for sy in (-1, 1):
            b.mass(b.find('hub', sx * HUB_DIAG / 2, sy * HUB_DIAG / 2, bottom), SPARE_TAB,
                   'spare tabs')
    for at in HUB_GAUGES:
        seat('hub', at, HUB_GAUGE_TURN, 'hub')
    for label, (x, y), fixed, inertia, moving, hz in MEMBERS:
        foot = b.find('hub', x, y, top)
        for i in range(-2, 3):
            for j in range(-2, 3):
                if (i, j) != (0, 0):
                    b.rigid(foot, b.find('hub', x + i * GRID, y + j * GRID, top), 'member feet')
        # the fixed parts centred on the foot, at the top skin's mid-plane
        b.body(label, (x, y, top), foot, fixed, inertia, f'{label} fixed parts')
        b.sprung(label, (x, y, DEPTH + 15.0), foot, moving, (2 * math.pi * hz) ** 2 * moving,
                 f'{label} moving mass')

    geometry = b.model.geometry(beams=False)
    properties = {}
    ids = dict(zip(geometry.group_name, geometry.group_id.tolist(), strict=True))
    for name, props in b.shells.items():
        properties[ids[name]] = props
    for name in ('gauge seats', 'arm joints', 'exciter plates', 'member feet',
                 *[g + ' mounts' for g in b.masses if g + ' mounts' in ids]):
        if name in ids:
            properties[ids[name]] = fem.GroupProperties(fem.RIGID)
    for name, (kg, nodes) in b.masses.items():
        group = geometry.add_group(name)
        geometry.add_elements([[n] for n in nodes], [161] * len(nodes), [group] * len(nodes))
        properties[group] = fem.GroupProperties(mass=kg)
    for name, (stiffness, pairs) in b.springs.items():
        group = geometry.add_group(name)
        geometry.add_elements([list(p) for p in pairs], [21] * len(pairs), [group] * len(pairs))
        properties[group] = fem.GroupProperties(stiffness=stiffness)
    geometry.group_properties = properties
    geometry.view = VIEW
    colors = {}
    for name in geometry.group_name:
        if name.startswith('hub'):
            colors[name] = 1
        elif name.startswith('arm A'):
            colors[name] = 2
        elif name.startswith('arm B'):
            colors[name] = 3
        elif name.startswith('gauge') and 'seat' not in name:
            colors[name] = 4
        elif name.startswith(('exciter', 'pad')):
            colors[name] = 5
        elif name.startswith(('strip', 'magnet member')):
            colors[name] = 6
        elif name.endswith('suspensions'):
            colors[name] = 9
        else:
            colors[name] = 0
    color_groups(geometry, colors)
    return geometry


def _pad_centre(kind: str, degrees: int) -> tuple[float, float]:
    """Where an arm's tip pad is centred, mm: the exciter's axis and the
    tip gauge's bolt."""
    along = TAB_LENGTH + BODY_LENGTH[kind] + PAD / 2
    return _turn(degrees, dx=HUB_HALF)(along, 0.0)


def drives() -> dict[str, tuple[float, float, float]]:
    """{label: point, mm} for the four exciters: each pushes up (+Z) on the
    centre of its pad's underside."""
    return {f'exciter under {arm_name(k, d)}': (*_pad_centre(k, d), SKIN / 2) for k, d in ARMS}


def gauges() -> dict[str, tuple[float, float, float]]:
    """{label: point, mm} for the six gauges, at each seat's bolt on the top
    skin, reading up and down: the four arm tips, then the two on the hub."""
    out = {f'gauge on {arm_name(k, d)}': (*_pad_centre(k, d), DEPTH - SKIN / 2) for k, d in ARMS}
    for x, y in HUB_GAUGES:
        out[f'gauge on the hub at x={x:+g} mm'] = (x, y, DEPTH - SKIN / 2)
    return out


def node_at(geometry: Any, point: tuple[float, float, float]) -> int:
    """The id of the node of `geometry` at `point`, mm."""
    gap = np.linalg.norm(geometry.node_xyz / MM - np.asarray(point), axis=1)
    k = int(gap.argmin())
    if gap[k] > 1e-6:
        raise ValueError(f'no node at {point} mm; the nearest is {gap[k]:.3g} mm off')
    return int(geometry.node_id[k])


#: The test as the channel table sets it up (`channels`): a four-exciter
#: random test controlled at the arm tips. The four exciters are the drives;
#: the four tip gauges are the control channels, one per drive, so the
#: control problem is square; the two hub gauges are responses, recorded and
#: not controlled, and marked as limit channels, since the members that
#: change with level ride on the hub.
CONTROLS = (0, 1, 2, 3)
LIMITS = (4, 5)
#: each gauge as the channel table states it, by `build`'s `gauges`: its
#: sensitivity (mV/g, read through a 305 kilohm input for the board), its
#: own full-scale output (V), whether the input powers it (IEPE), and the
#: acceleration a run aborts at on a control channel (g), 80 % of the
#: gauge's range
GAUGE_SETTINGS = {
    'industrial': {'sensitivity': 100.0, 'sensor_range': 5.0, 'iepe': True, 'abort': 40.0},
    'board': {'sensitivity': 72.0, 'sensor_range': 0.72, 'iepe': False, 'abort': 8.0},
}
#: the input's range, V
DAQ_RANGE = 5.0


def channels(model: Any, gauges_on: str = 'industrial') -> tuple[Any, Any]:
    """The test geometry and channel table on `model` (`build`), set up to
    run: the four drives, the four control channels and the two responses
    (`CONTROLS`, `LIMITS`), with the controller's settings for the gauges
    that are on and the control loop ('MIMO Random') naming the controls and
    drives.

    Drives are in N, the force each exciter puts on its pad; the gauges are
    in g. Every channel reads or pushes up and down (Z+).

    Parameters
    ----------
    model : Geometry
        The rig, as `build` makes it.
    gauges_on : {'industrial', 'board'}
        Which gauge the seats carry, for the settings.

    Returns
    -------
    (Geometry, ChannelTable)
    """
    from hertzforge import ChannelTable
    from hertzforge.core.channel_table import Environment
    from hertzforge.demo.rc_plate import draw, test_geometry

    if gauges_on not in GAUGE_SETTINGS:
        raise ValueError(f'gauges_on is one of {tuple(GAUGE_SETTINGS)}, not {gauges_on!r}')
    settings = GAUGE_SETTINGS[gauges_on]
    rows, ids, fe_nodes = [], [], []
    for node, (label, point) in enumerate(drives().items(), start=DRIVE_IDS):
        fe = node_at(model, point)
        ids.append(node)
        fe_nodes.append(fe)
        rows.append({'node': node, 'role': 'reference', 'control': 'False', 'drive': 'True',
                     'channel_type': 'force', 'unit': 'N',
                     'comment': f'drive: {label} (FE node {fe})'})
    for k, (node, (label, point)) in enumerate(enumerate(gauges().items(), start=GAUGE_IDS)):
        fe = node_at(model, point)
        ids.append(node)
        fe_nodes.append(fe)
        control = k in CONTROLS
        what = 'control' if control else 'response, limit' if k in LIMITS else 'response'
        rows.append({'node': node, 'role': 'response', 'control': str(control),
                     'drive': 'False', 'channel_type': 'acceleration', 'unit': 'g',
                     'sensitivity': f"{settings['sensitivity']:g}",
                     'daq_range': f'{DAQ_RANGE:g}',
                     'sensor_range': f"{settings['sensor_range']:g}",
                     'iepe': str(settings['iepe']),
                     'control_group': '1' if control else '',
                     'abort_accel_g': f"{settings['abort']:g}" if control else '',
                     'limit': str(k in LIMITS),
                     'comment': f'{what}: {label} (FE node {fe})'})
    names = ('node', 'direction', 'role', 'control', 'channel_type', 'unit', 'sensitivity',
             'daq_range', 'sensor_range', 'comment', 'enabled', 'drive', 'iepe',
             'control_group', 'abort_accel_g', 'limit')
    defaults = {'direction': 'Z+', 'enabled': 'True', 'iepe': 'False'}
    columns = {name: [row.get(name, defaults.get(name, '')) for row in rows] for name in names}
    columns['channel'] = list(range(1, len(rows) + 1))
    table = ChannelTable(columns)
    numbers = columns['channel']
    table.set_environment('MIMO Random', Environment(
        controls=[numbers[len(drives()) + k] for k in CONTROLS],
        drives=numbers[:len(drives())], kind='random'))
    geometry = test_geometry(model, ids, fe_nodes, [None] * len(ids))
    tips = list(range(GAUGE_IDS, GAUGE_IDS + 4))
    hub = [GAUGE_IDS + 4, GAUGE_IDS + 5]
    draw(geometry, {
        # each tip to the nearer hub gauge (the Y arms to the +X one), and
        # the hub's two
        'Arms': [[hub[1], tips[0]], [hub[1], tips[1]], [hub[0], tips[2]], [hub[0], tips[3]], hub],
        'Exciters': [[DRIVE_IDS + k, tips[k]] for k in range(4)],
    })
    return geometry, table


def project(solved: bool = False, gauges: str = 'industrial',
            joint: str = 'whole lap') -> Any:
    """A project to open in the app: the rig, its test geometry and channel
    table linked as the Basis group.

        benchmark_rig.project(solved=True).save('benchmark-rig.hforge')

    With `solved`, the modes are solved to `SOLVE_TO` and projected onto every
    channel's DOF ('Benchmark Rig Modes @ Test DOFs', in the Basis group).
    That is the example project the downloads page offers.

    Parameters
    ----------
    solved : bool, default False
        Solve the modes and project them as well.
    gauges, joint : str
        As `build` takes them.

    Returns
    -------
    Project
    """
    from hertzforge.project import Project

    model = build(gauges, joint)
    out = Project('Benchmark Rig')
    out.add('Benchmark Rig', model)
    geometry, table = channels(model, 'board' if gauges == 'board' else 'industrial')
    out.add('Benchmark Rig Test Geometry', geometry)
    out.add('Benchmark Rig Channels', table)
    out.set_basis('Benchmark Rig Test Geometry', 'Benchmark Rig Channels')
    if solved:
        modes = out.solve_modes('Benchmark Rig', maximum_frequency=SOLVE_TO, damping=DAMPING)
        out.project_onto_basis(modes, onto='Benchmark Rig Channels',
                               name='Benchmark Rig Modes @ Test DOFs')
    return out


def describe(modes: int = 10) -> None:
    """Print each build's size and weight and its first `modes` flexible
    frequencies (above 1 Hz)."""
    for gauges in ('industrial', 'board'):
        for joint in JOINTS:
            model = fem.Model.from_geometry(build(gauges, joint))
            shapes = model.eigensolution(maximum_frequency=SOLVE_TO)
            flexible = [f for f in shapes.frequency if f > 1.0][:modes]
            print(f'Benchmark rig, {gauges} gauges, joints {joint}: {model.num_nodes} nodes, '
                  f'{model.total_mass:.3f} kg')
            print('  flexible modes (Hz): ' + ', '.join(f'{f:.1f}' for f in flexible))


if __name__ == '__main__':
    describe()
