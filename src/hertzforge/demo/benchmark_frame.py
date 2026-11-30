"""The simulated benchmark rig: one structure of the Hertzforge Open Benchmark
Set, MIMO Random suite 0.2, as a finite element model Hertzforge builds and
solves itself.

The structure is problem `frame-12x6-realistic_s00`, the worked example of the
set: a welded aluminum chassis of square tubes about 0.6 x 0.4 x 0.3 m, with
cantilevered components on stalks, lumped masses for the boxes it carries, and
a member that stiffens with level (a steel bracket holding two thin stainless
strips clamped at both ends, a block at their mid-span), all on a soft
suspension at its four mounts, so the six rigid-body modes sit between 1.8 and
5 Hz. Six shakers drive it and twelve accelerometer channels control it.

`benchmark_frame.json` beside this module is the set's own definition of that
structure, exported from the set's generator (code version 0.2): every beam's
section, modulus, shear modulus, density and roll, every lumped mass and its
rotary inertia, the suspension, the drives and the physical outputs, and the
published frequency and damping of each mode. This module builds the model
from it with Hertzforge's own elements (Euler-Bernoulli beams with consistent
mass, the generator's element too), so the modes are Hertzforge's own; they
agree with the published ones. Each beam carries its own modulus, the scatter
of a second unit built to the same drawing, so each is an element group of its
own. A lumped mass with rotary inertia is a cloud of eight point masses joined
rigidly to its node (`_cloud`), since a point mass carries none.

The model is linear: the structure at small level. How the set's modes soften
and stiffen with level is in the problem's own files, not here. The modes take
the set's published damping, mode by mode.

The channel table is the problem's test, set up to run:

- channels 1 to 6, the drives: each shaker's force, in N (the set states its
  drives in volts, 129.5 N per volt);
- channels 7 to 18, the control channels, in one control group;
- channels 19 to 30, the held-out gauges: four triaxial accelerometers on the
  chassis, recorded and not controlled, which say whether a run that met the
  control channels put the right motion into the rest of the structure;
- channels 31 to 42, the component tips: three axes at each of the three
  stalks' tips and at the member's mid-span block, also recorded and not
  controlled.

The table names its control loop, 'MIMO Random', with those controls and
drives. Test geometry nodes are numbered 1000 plus the node's number in the
set's files, so node 1013 is the set's node 13; the finite element model's
nodes are the set's plus one.

    from hertzforge.demo import benchmark_frame

    benchmark_frame.project(solved=True).save('benchmark-frame.hforge')

Run it directly to print the model and compare its modes with the set's:

    python3 -m hertzforge.demo.benchmark_frame
"""

from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from hertzforge import View, fem
from hertzforge.demo import color_groups

#: the set's definition of the structure (see the module description)
DATA = Path(__file__).with_name('benchmark_frame.json')
#: every mode to this frequency, Hz: the set's 125, to 3981 Hz
SOLVE_TO = 4000.0
#: the test geometry's node numbers: this plus the node's number in the set
TEST_IDS = 1000
#: each part's color (`drawing.viz.geometry.PALETTE`): the chassis blue, the
#: component stalks orange, the member's strips red and its bracket gray, the
#: masses purple, the suspension cyan
COLORS = {'chassis': 1, 'stalk': 2, 'strip': 4, 'bracket': 0, 'link': 0}
VIEW = View(eye=(1.0, -1.3, 0.9), up=(0.0, 0.0, 1.0))
#: the outputs of the set's problem by group, as the channel table states them
KINDS = {'control': 'control', 'gauge': 'held-out gauge', 'tip': 'component tip'}


@cache
def definition() -> dict:
    """The set's definition of the structure (`DATA`), read once."""
    return json.loads(DATA.read_text())


def _cloud(mass: float, inertia: tuple[float, float, float]) -> list[tuple[float, float, float]]:
    """Eight offsets, m, at which eight point masses of mass / 8 have `mass`
    and the principal moments of inertia `inertia` (kg m^2, about the global
    axes through their centre): the corners of a box whose second moments
    are those the inertia implies."""
    ix, iy, iz = inertia
    second = [(iy + iz - ix) / 2, (ix + iz - iy) / 2, (ix + iy - iz) / 2]
    half = [math.sqrt(max(s, 0.0) / mass) for s in second]
    return [(sx * half[0], sy * half[1], sz * half[2])
            for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]


def build() -> Any:
    """The structure as a geometry whose element groups carry their
    properties, so `fem.Model.from_geometry` builds it and a project solves
    it: a beam group per element, the lumped masses as clouds of point
    masses on rigid links, and the suspension as springs to ground.

    Returns
    -------
    Geometry
    """
    data = definition()
    model = fem.Model('Benchmark Frame', length_unit='m')
    for k, xyz in enumerate(data['nodes']):
        model.add_node(k + 1, *xyz)
    properties: dict[str, fem.GroupProperties] = {}
    counts: dict[str, int] = {}
    for e in data['elements']:
        counts[e['group']] = counts.get(e['group'], 0) + 1
        name = f"{e['group']} {counts[e['group']]:02d}"
        material = fem.Material(name, e['modulus'], e['density'], 0.3,
                                modulus_of_rigidity=e['shear_modulus'])
        section = fem.Section(name, e['area'], e['iy'], e['iz'], e['torsion'])
        model.add_beam(e['i'] + 1, e['j'] + 1, material, section, e['orientation'], group=name)
        properties[name] = fem.GroupProperties(material, section=section,
                                               orientation=tuple(e['orientation']))
    clouds: list[tuple[list[int], float]] = []
    next_id = len(data['nodes']) + 1
    for m in data['masses']:
        held = m['node'] + 1
        x, y, z = data['nodes'][m['node']]
        nodes = []
        for dx, dy, dz in _cloud(m['kg'], tuple(m['inertia'])):
            model.add_node(next_id, x + dx, y + dy, z + dz)
            model.add_rigid_link(held, next_id, group='mass mounts')
            nodes.append(next_id)
            next_id += 1
        clouds.append((nodes, m['kg'] / 8))

    geometry = model.geometry()
    ids = dict(zip(geometry.group_name, geometry.group_id.tolist(), strict=True))
    by_id = {ids[name]: props for name, props in properties.items()}
    by_id[ids['mass mounts']] = fem.GroupProperties(fem.RIGID)
    for k, (nodes, each) in enumerate(clouds, start=1):
        group = geometry.add_group(f'lumped mass {k}')
        geometry.add_elements([[n] for n in nodes], [161] * 8, [group] * 8)
        by_id[group] = fem.GroupProperties(mass=each)
    suspension = data['suspension']
    group = geometry.add_group('suspension')
    mounts = [n + 1 for n in suspension['nodes']]
    geometry.add_elements([[n] for n in mounts], [161] * len(mounts), [group] * len(mounts))
    k = suspension['stiffness']
    by_id[group] = fem.GroupProperties(stiffness=(k, k, k, None, None, None))
    geometry.group_properties = by_id
    geometry.view = VIEW
    colors = {}
    for name in geometry.group_name:
        part = name.rsplit(' ', 1)[0]
        colors[name] = (COLORS.get(part, 0) if part in COLORS
                        else 5 if name.startswith('lumped mass') else 9 if name == 'suspension' else 0)
    color_groups(geometry, colors)
    return geometry


def channels(model: Any) -> tuple[Any, Any]:
    """The test geometry and channel table on `model` (`build`), the
    problem's test set up to run: the six drives, the twelve control
    channels in one control group, the twelve held-out gauge channels and the
    twelve component tip channels, and the control loop ('MIMO Random').

    Returns
    -------
    (Geometry, ChannelTable)
    """
    from hertzforge import ChannelTable
    from hertzforge.core.channel_table import Environment
    from hertzforge.demo.rc_plate import draw, test_geometry

    data = definition()
    rows = []
    for d in data['drives']:
        rows.append({'node': TEST_IDS + d['node'], 'direction': d['direction'].upper() + '+',
                     'role': 'reference', 'control': 'False', 'drive': 'True',
                     'channel_type': 'force', 'unit': 'N',
                     'comment': f"drive {d['name']}: shaker at the set's node {d['node']}"})
    member = (data.get('member') or {}).get('mid')
    for o in data['outputs']:
        control = o['role'] == 'control'
        where = "the stiffening member's block, " if o['node'] == member else ''
        rows.append({'node': TEST_IDS + o['node'], 'direction': o['direction'].upper() + '+',
                     'role': 'response', 'control': str(control), 'drive': 'False',
                     'channel_type': 'acceleration', 'unit': 'g',
                     'control_group': '1' if control else '',
                     'comment': f"{KINDS[o['group']]} {o['name']}: {where}the set's node {o['node']}"})
    names = ('node', 'direction', 'role', 'control', 'channel_type', 'unit', 'comment',
             'enabled', 'drive', 'control_group')
    columns = {name: [row.get(name, 'True' if name == 'enabled' else '') for row in rows]
               for name in names}
    columns['channel'] = list(range(1, len(rows) + 1))
    table = ChannelTable(columns)
    n_drives = len(data['drives'])
    table.set_environment('MIMO Random', Environment(
        controls=[c for c, row in zip(columns['channel'], rows, strict=True)
                  if row['control'] == 'True'],
        drives=columns['channel'][:n_drives], kind='random'))
    nodes = sorted({row['node'] for row in rows})
    geometry = test_geometry(model, nodes, [n - TEST_IDS + 1 for n in nodes], [None] * len(nodes))
    draw(geometry, {})
    return geometry, table


def project(solved: bool = False) -> Any:
    """A project to open in the app: the structure, its test geometry and
    channel table linked as the Basis group.

        benchmark_frame.project(solved=True).save('benchmark-frame.hforge')

    With `solved`, the modes are solved to `SOLVE_TO`, given the set's
    published damping mode by mode, and projected onto every channel's DOF
    ('Benchmark Frame Modes @ Test DOFs', in the Basis group). That is the
    example project the downloads page offers.

    Returns
    -------
    Project
    """
    from hertzforge.project import Project

    model = build()
    out = Project('Benchmark Frame')
    out.add('Benchmark Frame', model)
    geometry, table = channels(model)
    out.add('Benchmark Frame Test Geometry', geometry)
    out.add('Benchmark Frame Channels', table)
    out.set_basis('Benchmark Frame Test Geometry', 'Benchmark Frame Channels')
    if solved:
        name = out.solve_modes('Benchmark Frame', maximum_frequency=SOLVE_TO)
        modes = out[name]
        published = definition()['modes']
        if len(modes.frequency) != len(published['zeta']):
            raise ValueError(f"{len(modes.frequency)} modes to {SOLVE_TO:g} Hz, where the set "
                             f"has {len(published['zeta'])}")
        modes.damping = np.asarray(published['zeta'], dtype=float)
        out.project_onto_basis(name, onto='Benchmark Frame Channels',
                               name='Benchmark Frame Modes @ Test DOFs')
    return out


def describe() -> None:
    """Print the model's size and mass, and its modes against the set's."""
    model = fem.Model.from_geometry(build())
    shapes = model.eigensolution(maximum_frequency=SOLVE_TO)
    published = np.asarray(definition()['modes']['f_hz'])
    print(f'Benchmark frame ({definition()["problem"]}): {model.num_nodes} nodes, '
          f'{model.total_mass:.3f} kg, {len(shapes.frequency)} modes to {SOLVE_TO:g} Hz '
          f'(the set: {len(published)})')
    n = min(len(published), len(shapes.frequency))
    worst = np.max(np.abs(shapes.frequency[:n] / published[:n] - 1))
    print('  modes 7 to 16 (Hz): ' + ', '.join(f'{f:.2f}' for f in shapes.frequency[6:16]))
    print(f'  largest difference from the set: {worst:.2e} of the frequency')


if __name__ == '__main__':
    describe()
