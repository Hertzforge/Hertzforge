"""The low-cost physical benchmark rig: a 3D printed hub with bolt-on arms,
an exciter under each arm's tip, and a gauge on every tip and on the hub,
hung free.

The rig is a low-cost test article for multi-shaker control laws: small audio
exciters drive it and accelerometers read it, so a multi-shaker control
problem fits on a bench. It is 3D printed in PETG, for comparing control laws
on one copy; absolute figures come from the simulated benchmarks. Each printed
part is drawn as a thin-walled box (two skins, a wall round the outline and
internal walls on a grid), so a stock slicer profile prints it fully dense,
and this model puts a flat shell element on every skin and every wall:

- The hub is an octagon. Each flat that carries an arm has a seat tab, the
  lower half of the depth; the corner faces carry unused tabs.
- The arms come in two lengths (A and B), so they do not share one
  frequency. An arm's tongue is the upper half of its depth and laps over
  the hub's tab, where one screw joins them. The lap is joined over its whole
  area ('whole lap', the stiffest a closed joint can be) or only near the
  screw ('near the bolt', the softest a closed joint is likely to be).
- Each arm ends in a square pad. An exciter's plate screws to the pad's
  underside: the plate and coil ride on the pad, held rigidly out to the
  voice coil's circle, and the magnet hangs below on the exciter's own
  suspension (a spring), as it does in the part.
- A gauge seat on each pad and on the hub, each a block through the depth of
  its part (rigid here). Each takes either gauge: an industrial
  accelerometer bolted to the seat with its cable plug on its side connector
  ('industrial'), or a small gauge board on standoffs ('board').
- Two members ride on the hub, each a fixed part and a moving mass on a
  spring: a clamped strip that stiffens with level and a magnet member that
  softens. Here they are linear, at their small-level frequencies.

**The design is data.** Every dimension, mass, stiffness and material figure,
and the test the channel table sets up, is read from `physical_rig.json`
beside this module (`design`), which is exported from the design's own
parameter file, the one the CAD is drawn from. The file names its revision
and carries the answers of an independent model of the same design (its
`check` block: each build's mass and modes), which this model reproduces.
To try a change without editing the file, pass a changed copy:

    d = physical_rig.design()
    d['exciter']['magnet_kg'] = 0.110
    physical_rig.build(design=d)

Arms may point only along the grid's axes (0, 90, 180 or 270 degrees). The
grid is in millimeters; everything else is SI.

Masses with a size that matters to the modes (a gauge, its plug, a member's
fixed parts) are each a cloud of eight point masses joined rigidly to where
the part is held, placed so that the cloud has the part's mass and its
moments of inertia (`_cloud`). A point mass carries no inertia of its own,
and leaving the gauges' out moves the modes from about 100 Hz up by several
percent.

Nothing has been measured on a printed rig: every figure is from a data
sheet, a CAD weight or an estimate, and the design file says which build of
the design it is.

The channel table is set up as a test is (the design's `test` block): the
drives first, each exciter's force up on its pad, in N; then the gauges, arm
tips first in the order of the arms, then the hub. The control channels are
in one control group with abort levels, the others are responses, recorded
and not controlled, and some are marked as limit channels (by default the
hub's, since the members that change with level ride on the hub). The table
names its control loop, 'MIMO Random', with those controls and drives, and
carries the gauges' sensitivities, ranges and IEPE settings. With the modes
solved, they are projected onto every channel ('Physical Rig Modes @ Test
DOFs').

A drive is the force on the pad alone. The exciter pushes its magnet the
other way with the same force, and the magnet is in the model on its
suspension, but a test geometry node carries one force, so a drive here is
what a shaker bolted to the pad would apply.

    from hertzforge.demo import physical_rig

    physical_rig.project(solved=True).save('physical-benchmark-rig.hforge')

Run it directly to print the design's builds against its check:

    python3 -m hertzforge.demo.physical_rig
"""

from __future__ import annotations

import copy
import json
import math
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from hertzforge import View, fem
from hertzforge.demo import color_groups

MM = 1e-3
#: the design (see the module description)
DATA = Path(__file__).with_name('physical_rig.json')
GAUGES = ('industrial', 'board', 'none')
JOINTS = ('whole lap', 'near the bolt')
#: the test geometry's node numbers, first of each run
GAUGE_IDS = 101
DRIVE_IDS = 201
VIEW = View(eye=(1.0, -1.4, 1.0), up=(0.0, 0.0, 1.0))


@cache
def _read(path: str) -> dict:
    return json.loads(Path(path).read_text())


def design(path: str | Path | None = None) -> dict:
    """The design, read from `path` (`DATA` when not given): a copy, free to
    change and pass to `build`, `channels` or `project`."""
    return copy.deepcopy(_read(str(path or DATA)))


def arm_name(arm: dict) -> str:
    """An arm's name, 'arm A at 0'."""
    return f"arm {arm['kind']} at {arm['angle_deg']:g}"


def _quarter(degrees: float) -> tuple[int, int]:
    """cos and sin of an angle that must be a multiple of 90 degrees."""
    if degrees % 90:
        raise ValueError(f'an arm or a gauge turns only by multiples of 90 degrees, not {degrees:g}')
    return round(math.cos(math.radians(degrees))), round(math.sin(math.radians(degrees)))


def _turn(degrees: float, dx: float = 0.0):
    """A function taking a part's local (x, y), mm, to the rig's: turned by
    `degrees` (a multiple of 90) about Z after moving `dx` along local x."""
    c, s = _quarter(degrees)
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

    def __init__(self, d: dict) -> None:
        self.d: dict = d
        self.grid: float = d['grid']['pitch']
        self.model: fem.Model = fem.Model('Physical Rig', length_unit='m')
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
        side = self.d['sideways'] * stiffness
        k = (side, side, stiffness, None, None, None)
        spring = self.springs.setdefault(group + ' suspensions', (k, []))
        if spring[0] != k:
            raise ValueError(f'{group} suspensions are not all one stiffness')
        spring[1].append((on, node))
        return node

    def box(self, tag: str, place, inside, levels: list[float], materials, span: int = 40,
            xline=lambda k: k % 2 == 0, yline=lambda k: k % 2 == 0,
            skip_wall=lambda a, b: False) -> None:
        """One thin-walled box on the grid. `inside(i, j)` says which grid
        points (local indices, a grid pitch apart) belong to it, `place(x, y)`
        takes local mm to the rig's. Skins on the lowest and highest of
        `levels`, walls on the outline and on the grid lines `xline(i)` /
        `yline(j)`, `materials` the skins' and the walls'."""
        skin, wall = materials
        h = self.grid
        polygons = []
        for i in range(-span, span):
            for j in range(-span, span):
                corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
                keep = [c for c in corners if inside(*c)]
                if len(keep) >= 3:
                    polygons.append(keep)

        def at(c, z):
            return self.node(tag, *place(c[0] * h, c[1] * h), z)

        edges: dict[tuple, int] = {}
        for polygon in polygons:
            for z in (levels[0], levels[-1]):
                self.shell([at(c, z) for c in polygon], f'{tag} skins', skin, self.d['grid']['skin'])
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
                self.shell([at(a, z0), at(b, z0), at(b, z1), at(a, z1)], group, wall,
                           self.d['grid']['wall'])


def build(gauges: str = 'industrial', joint: str = 'whole lap',
          design: dict | None = None) -> Any:
    """The rig as a geometry whose element groups carry their properties, so
    `fem.Model.from_geometry` builds it and a project solves it.

    Parameters
    ----------
    gauges : {'industrial', 'board', 'none'}
        What is on the seats: the industrial gauge and its plug, the gauge
        board, or nothing (the seats and inserts alone).
    joint : {'whole lap', 'near the bolt'}
        How much of each arm's lap the joint holds.
    design : dict, optional
        The design (`design()`), or a changed copy of it.

    Returns
    -------
    Geometry
    """
    if gauges not in GAUGES:
        raise ValueError(f'gauges is one of {GAUGES}, not {gauges!r}')
    if joint not in JOINTS:
        raise ValueError(f'joint is one of {JOINTS}, not {joint!r}')
    d = design if design is not None else _read(str(DATA))
    g, hub, arms, exc, seats = d['grid'], d['hub'], d['arms'], d['exciter'], d['seats']
    grid, depth, skin_t = g['pitch'], g['depth'], g['skin']
    b = _Builder(d)
    pl = d['plastic']
    skin = fem.Material(f"{pl['name']} skin", pl['youngs_modulus'], pl['density'], pl['poisson'])
    # walls run between the skins' mid-planes, so a little of each skin is
    # counted twice: thin the walls in density to match
    full = fem.Material(f"{pl['name']} wall", pl['youngs_modulus'],
                        pl['density'] * (depth - 2 * skin_t) / (depth - skin_t), pl['poisson'])
    half = fem.Material(f"{pl['name']} wall, half depth", pl['youngs_modulus'],
                        pl['density'] * (depth / 2 - 2 * skin_t) / (depth / 2 - skin_t / 2),
                        pl['poisson'])
    bottom, middle, top = skin_t / 2, depth / 2, depth - skin_t / 2
    n_half, n_diag = round(hub['half_across_flats'] / grid), round(hub['corner_diagonal'] / grid)
    n_tab, n_wide = round(hub['tab_length'] / grid), round(arms['width'] / 2 / grid)
    odd = lambda k: k % 2 == 1

    b.box('hub', _turn(0), lambda i, j: abs(i) <= n_half and abs(j) <= n_half
          and abs(i) + abs(j) <= n_diag, [bottom, middle, top], (skin, full))

    def seat(tag: str, at: tuple[float, float], degrees: float, where: str) -> None:
        """A gauge seat on part `tag` with its bolt at `at` (mm), the
        connector pointing `degrees` (a multiple of 90): a rigid block
        through the depth, its inserts, its plastic beyond the shells, and the
        gauge on it."""
        c, s = _quarter(degrees)
        master = b.find(tag, at[0], at[1], top)
        if master is None:
            raise ValueError(f'a gauge seat at {at} mm is not on {tag}')
        for z in (bottom, middle, top):
            for si in range(-int(seats['front'] // grid), int(seats['back'] // grid) + 1):
                for vi in range(-int(seats['width'] / 2 // grid), int(seats['width'] / 2 // grid) + 1):
                    node = b.find(tag, at[0] + (si * c - vi * s) * grid,
                                  at[1] + (si * s + vi * c) * grid, z)
                    if node and node != master:
                        b.rigid(master, node, 'gauge seats')
        b.mass(master, seats['inserts_kg'], 'gauge seat inserts')
        b.mass(master, seats['solid_kg'][where], f'gauge seat plastic, {where}')
        if gauges == 'board':
            b.mass(master, d['gauges']['board']['kg'], 'gauge boards')
        if gauges == 'industrial':
            gi = d['gauges']['industrial']
            length, width, height = gi['body']
            up = depth + height / 2
            mm2 = MM * MM
            # the gauge's body, a block centred a little way from its bolt,
            # away from the connector
            along = (gi['bolt_to_shoulder'] - (length - gi['bolt_to_shoulder'])) / 2
            m = gi['kg']
            lengthwise = m * (width ** 2 + height ** 2) / 12 * mm2
            across = m * (length ** 2 + height ** 2) / 12 * mm2
            vertical = m * (length ** 2 + width ** 2) / 12 * mm2
            inertia = (lengthwise, across, vertical) if c else (across, lengthwise, vertical)
            b.body(f'{tag} gauge {at}', (at[0] + along * c, at[1] + along * s, up), master,
                   m, inertia, 'gauges')
            # the cable's plug, a cylinder on the connector
            plug = gi['plug']
            along = (gi['overall'] - (length - gi['bolt_to_shoulder']) - plug['over']
                     + plug['length'] / 2)
            m, r2, l2 = plug['kg'], (plug['diameter'] / 2) ** 2, plug['length'] ** 2
            axial, side = m * r2 / 2 * mm2, m * (3 * r2 + l2) / 12 * mm2
            inertia = (axial, side, side) if c else (side, axial, side)
            b.body(f'{tag} plug {at}', (at[0] + along * c, at[1] + along * s, up), master,
                   m, inertia, 'gauge plugs')

    pad = arms['pad']
    for arm in arms['arms']:
        tag = arm_name(arm)
        place = _turn(arm['angle_deg'], dx=hub['half_across_flats'])   # local x = 0 at the flat
        n_body, n_pad = round(arm['body_length'] / grid), round(pad / grid)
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
        cx = hub['tab_length'] / 2
        for i in range(n_tab + 1):
            for j in range(-n_wide, n_wide + 1):
                x, y = i * grid, j * grid
                if joint == 'near the bolt' and math.hypot(x - cx, y) > hub['near_bolt_radius']:
                    continue
                b.rigid(b.find('hub', *place(x, y), middle), b.find(tag, *place(x, y), middle),
                        'arm joints')
        b.mass(b.find('hub', *place(cx, 0.0), bottom), hub['joint_hardware_kg'], 'joint hardware')
        # the exciter under the pad: held rigidly out to the coil's circle,
        # the plate and coil on it, the magnet on its suspension below
        px = (x1 + n_pad / 2) * grid
        centre = b.find(tag, *place(px, 0.0), bottom)
        reach = math.ceil((exc['coil_diameter'] / 2 + 0.5) / grid)
        for i in range(-reach, reach + 1):
            for j in range(-reach, reach + 1):
                if 0 < math.hypot(i, j) * grid <= exc['coil_diameter'] / 2 + 0.5:
                    b.rigid(centre, b.find(tag, *place(px + i * grid, j * grid), bottom),
                            'exciter plates')
        b.mass(centre, exc['rider_kg'], 'exciter plates and coils')
        corner = pad / 2 - grid             # the pad's solid corner blocks, at its corner cells
        for sx in (-1, 1):
            for sy in (-1, 1):
                b.mass(b.find(tag, *place(px + sx * corner, sy * corner), bottom),
                       exc['pad_solid_kg'] / 4, 'pad corner blocks')
        gx, gy = place(px, 0.0)
        b.sprung(f'{tag} magnet', (gx, gy, -exc['magnet_below']), centre, exc['magnet_kg'],
                 exc['suspension_stiffness'], 'exciter magnets')
        seat(tag, place(px, 0.0), arm['angle_deg'] + seats['arm_turn_deg'], 'arm')
    for sx in (-1, 1):
        for sy in (-1, 1):
            b.mass(b.find('hub', sx * hub['corner_diagonal'] / 2, sy * hub['corner_diagonal'] / 2,
                          bottom), hub['spare_tab_kg'], 'spare tabs')
    for at in seats['hub_gauges']:
        seat('hub', tuple(at), seats['hub_turn_deg'], 'hub')
    for mem in d['members']:
        x, y = mem['at']
        foot = b.find('hub', x, y, top)
        for i in range(-2, 3):
            for j in range(-2, 3):
                if (i, j) != (0, 0):
                    b.rigid(foot, b.find('hub', x + i * grid, y + j * grid, top), 'member feet')
        # the fixed parts centred on the foot, at the top skin's mid-plane
        b.body(mem['label'], (x, y, top), foot, mem['fixed_kg'], tuple(mem['fixed_inertia']),
               f"{mem['label']} fixed parts")
        b.sprung(mem['label'], (x, y, depth + mem['moving_above']), foot, mem['moving_kg'],
                 (2 * math.pi * mem['hz']) ** 2 * mem['moving_kg'], f"{mem['label']} moving mass")

    geometry = b.model.geometry(beams=False)
    properties = {}
    ids = dict(zip(geometry.group_name, geometry.group_id.tolist(), strict=True))
    for name, props in b.shells.items():
        properties[ids[name]] = props
    for name in ('gauge seats', 'arm joints', 'exciter plates', 'member feet',
                 *[g + ' mounts' for g in b.masses]):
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
    # each element group's color (`drawing.viz.geometry.PALETTE`): the hub
    # blue, the A arms orange and the B arms green, the gauges red, the
    # exciters purple, the members brown, rigid links gray, springs cyan
    labels = tuple(m['label'] for m in d['members'])
    colors = {}
    for name in geometry.group_name:
        if name.startswith('hub'):
            colors[name] = 1
        elif name.startswith('arm A'):
            colors[name] = 2
        elif name.startswith('arm '):
            colors[name] = 3
        elif name.startswith('gauge') and 'seat' not in name:
            colors[name] = 4
        elif name.startswith(('exciter', 'pad')):
            colors[name] = 5
        elif labels and name.startswith(labels):
            colors[name] = 6
        elif name.endswith('suspensions'):
            colors[name] = 9
        else:
            colors[name] = 0
    color_groups(geometry, colors)
    return geometry


def _pad_centre(d: dict, arm: dict) -> tuple[float, float]:
    """Where an arm's tip pad is centred, mm: the exciter's axis and the tip
    gauge's bolt."""
    along = d['hub']['tab_length'] + arm['body_length'] + d['arms']['pad'] / 2
    return _turn(arm['angle_deg'], dx=d['hub']['half_across_flats'])(along, 0.0)


def drives(design: dict | None = None) -> dict[str, tuple[float, float, float]]:
    """{label: point, mm} for the exciters: each pushes up (+Z) on the centre
    of its pad's underside."""
    d = design if design is not None else _read(str(DATA))
    return {f'exciter under {arm_name(a)}': (*_pad_centre(d, a), d['grid']['skin'] / 2)
            for a in d['arms']['arms']}


def gauges(design: dict | None = None) -> dict[str, tuple[float, float, float]]:
    """{label: point, mm} for the gauges, at each seat's bolt on the top skin,
    reading up and down: the arm tips in the order of the arms, then the hub's."""
    d = design if design is not None else _read(str(DATA))
    top = d['grid']['depth'] - d['grid']['skin'] / 2
    out = {f'gauge on {arm_name(a)}': (*_pad_centre(d, a), top) for a in d['arms']['arms']}
    for x, y in d['seats']['hub_gauges']:
        out[f'gauge on the hub at x={x:+g} y={y:+g} mm'] = (x, y, top)
    return out


def node_at(geometry: Any, point: tuple[float, float, float]) -> int:
    """The id of the node of `geometry` at `point`, mm."""
    gap = np.linalg.norm(geometry.node_xyz / MM - np.asarray(point), axis=1)
    k = int(gap.argmin())
    if gap[k] > 1e-6:
        raise ValueError(f'no node at {point} mm; the nearest is {gap[k]:.3g} mm off')
    return int(geometry.node_id[k])


def channels(model: Any, gauges_on: str = 'industrial',
             design: dict | None = None) -> tuple[Any, Any]:
    """The test geometry and channel table on `model` (`build`), set up to
    run as the design's `test` block says: the drives, the control channels
    and the responses (some marked as limits), with the controller's settings
    for the gauges that are on and the control loop ('MIMO Random') naming
    the controls and drives.

    Parameters
    ----------
    model : Geometry
        The rig, as `build` makes it from the same design.
    gauges_on : {'industrial', 'board'}
        Which gauge the seats carry, for the settings.
    design : dict, optional
        The design `model` was built from.

    Returns
    -------
    (Geometry, ChannelTable)
    """
    from hertzforge import ChannelTable
    from hertzforge.core.channel_table import Environment
    from hertzforge.demo.rc_plate import draw, test_geometry

    d = design if design is not None else _read(str(DATA))
    if gauges_on not in d['gauges']:
        raise ValueError(f"gauges_on is one of {tuple(d['gauges'])}, not {gauges_on!r}")
    gauge, test = d['gauges'][gauges_on], d['test']
    points = gauges(d)
    for k in (*test['controls'], *test['limits']):
        if not 0 <= k < len(points):
            raise ValueError(f'the test names gauge {k}; the design has {len(points)} (0 to {len(points) - 1})')
    abort = test['abort_fraction_of_range'] * gauge['range_g']
    rows, ids, fe_nodes = [], [], []
    for node, (label, point) in enumerate(drives(d).items(), start=DRIVE_IDS):
        fe = node_at(model, point)
        ids.append(node)
        fe_nodes.append(fe)
        rows.append({'node': node, 'role': 'reference', 'control': 'False', 'drive': 'True',
                     'channel_type': 'force', 'unit': 'N',
                     'comment': f'drive: {label} (FE node {fe})'})
    for k, (node, (label, point)) in enumerate(enumerate(points.items(), start=GAUGE_IDS)):
        fe = node_at(model, point)
        ids.append(node)
        fe_nodes.append(fe)
        control, limit = k in test['controls'], k in test['limits']
        what = 'control' if control else 'response, limit' if limit else 'response'
        rows.append({'node': node, 'role': 'response', 'control': str(control),
                     'drive': 'False', 'channel_type': 'acceleration', 'unit': 'g',
                     'sensitivity': f"{gauge['sensitivity_mv_per_g']:g}",
                     'daq_range': f"{test['daq_range_v']:g}",
                     'sensor_range': f"{gauge['sensor_range_v']:g}",
                     'iepe': str(gauge['iepe']),
                     'control_group': '1' if control else '',
                     'abort_accel_g': f'{abort:g}' if control else '',
                     'limit': str(limit),
                     'comment': f'{what}: {label} (FE node {fe})'})
    names = ('node', 'direction', 'role', 'control', 'channel_type', 'unit', 'sensitivity',
             'daq_range', 'sensor_range', 'comment', 'enabled', 'drive', 'iepe',
             'control_group', 'abort_accel_g', 'limit')
    defaults = {'direction': 'Z+', 'enabled': 'True', 'iepe': 'False'}
    columns = {name: [row.get(name, defaults.get(name, '')) for row in rows] for name in names}
    columns['channel'] = list(range(1, len(rows) + 1))
    table = ChannelTable(columns)
    n_drives = len(d['arms']['arms'])
    table.set_environment('MIMO Random', Environment(
        controls=[n_drives + 1 + k for k in test['controls']],
        drives=list(range(1, n_drives + 1)), kind='random'))
    geometry = test_geometry(model, ids, fe_nodes, [None] * len(ids))
    tips = list(range(GAUGE_IDS, GAUGE_IDS + n_drives))
    hubs = list(range(GAUGE_IDS + n_drives, GAUGE_IDS + len(points)))
    traces = {'Exciters': [[DRIVE_IDS + k, tips[k]] for k in range(n_drives)]}
    if hubs:
        # each tip to the nearest hub gauge, and the hub's gauges in a line
        xyz = dict(zip(geometry.node_id.tolist(), geometry.node_xyz, strict=True))
        traces['Arms'] = [[min(hubs, key=lambda h, t=t: np.linalg.norm(xyz[h] - xyz[t])), t]
                          for t in tips] + ([hubs] if len(hubs) > 1 else [])
    draw(geometry, traces)
    return geometry, table


def project(solved: bool = False, gauges: str = 'industrial', joint: str = 'whole lap',
            design: dict | None = None) -> Any:
    """A project to open in the app: the rig, its test geometry and channel
    table linked as the Basis group.

        physical_rig.project(solved=True).save('physical-benchmark-rig.hforge')

    With `solved`, the modes are solved to the design's `solve_to_hz`, each
    given its `damping`, and projected onto every channel's DOF ('Benchmark
    Rig Modes @ Test DOFs', in the Basis group). That is the example project
    the downloads page offers.

    Parameters
    ----------
    solved : bool, default False
        Solve the modes and project them as well.
    gauges, joint : str
        As `build` takes them.
    design : dict, optional
        The design (`design()`), or a changed copy of it.

    Returns
    -------
    Project
    """
    from hertzforge.project import Project

    d = design if design is not None else _read(str(DATA))
    model = build(gauges, joint, d)
    out = Project('Low-Cost Physical Benchmark Rig')
    out.add('Physical Rig', model)
    geometry, table = channels(model, 'board' if gauges == 'board' else 'industrial', d)
    out.add('Physical Rig Test Geometry', geometry)
    out.add('Physical Rig Channels', table)
    out.set_basis('Physical Rig Test Geometry', 'Physical Rig Channels')
    if solved:
        modes = out.solve_modes('Physical Rig', maximum_frequency=d['test']['solve_to_hz'],
                                damping=d['test']['damping'])
        out.project_onto_basis(modes, onto='Physical Rig Channels',
                               name='Physical Rig Modes @ Test DOFs')
    return out


def describe(design: dict | None = None) -> None:
    """Print each build the design's check holds, Hertzforge's mass and modes
    against the check's."""
    d = design if design is not None else _read(str(DATA))
    print(f"Benchmark rig, design revision {d['revision']}")
    for case in d['check']['builds']:
        model = fem.Model.from_geometry(build(case['gauges'], case['joint'], d))
        f = [x for x in model.eigensolution(maximum_frequency=d['check']['to_hz']).frequency
             if x > 1.0]
        n = min(len(f), len(case['modes_hz']))
        worst = max(abs(a / b - 1) for a, b in zip(f[:n], case['modes_hz'][:n], strict=True))
        print(f"  {case['gauges']} gauges, joints {case['joint']}: {model.total_mass:.3f} kg "
              f"(check {case['mass_kg']:.3f}), {len(f)} modes (check {len(case['modes_hz'])}), "
              f"first {f[0]:.1f} and {f[1]:.1f} Hz, largest difference {worst:.1e}")


if __name__ == '__main__':
    describe()
