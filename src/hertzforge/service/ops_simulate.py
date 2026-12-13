"""Simulate's plant, from the project's own objects.

A simulated test runs on a plant the simulator is given as a file
(`docs/plant-file.md`). The plant is built from a shape set and the
test's channel table, both picked in the project tree, with the
settings of Simulate's Plant panel (`core.plant`, `Project.simulation_plant`).
Nothing is kept in the project: the plant is built when it is asked for.

`project.simulation_plant` is the panel's preview: the plant's rows
against the table, the response it will play, and what was changed in
the set to make it. `plant_file` (the `project.plant_file` request)
builds the same plant from the same values, writes its file where the
control service can read it, and answers with the path and the SHA-256
the station is selected with.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from typing import Any

import numpy as np

from . import views as v
from .descriptors import REQUIRED, Operation, Param
from .parsing import parse_optional_picks
from .protocol import core_refusals

SOURCE = Param('source', 'Shape set', 'enum', options_from='objects:shape_set')
#: filled from the modes picked under the set
MODES = Param('modes', 'Modes (blank: all)', 'string', default='')
TABLE = Param('table', 'Channel table', 'enum', options_from='objects:channel_table')
#: no default: nothing in a project says what a volt of drive does
FORCE = Param('force_per_volt', 'Force per volt of drive', 'number', default=REQUIRED,
              unit='N', min=0.0, quantity='force')
MAXIMUM = Param('maximum', 'Highest mode kept (0 keeps every mode)', 'number', default=0.0,
                unit='Hz', min=0.0, step=100.0)
RIGID = Param('rigid', 'Rigid', 'number', default=1.0, unit='Hz', min=0.01, step=0.5)
RATE = Param('sample_rate', 'Sample rate of the run (0: not set)', 'number', default=0.0,
             unit='Hz', min=0.0)
BAND = Param('band', 'Fitted to (0: the plain filter)', 'number', default=0.0, unit='Hz',
             min=0.0, step=100.0)
DELAY = Param('delay', 'Delay', 'integer', default=0, unit='samples', min=0, step=1)
NOISE = Param('noise', 'Noise on every output (rms, in its unit)', 'number', default=1e-4,
              min=0.0)
NAME = Param('name', 'Name (blank: the shape set\'s)', 'string', default='')
PARAMS = (SOURCE, TABLE, FORCE, MAXIMUM, RIGID, RATE, BAND, DELAY, NOISE, NAME, MODES)

#: lines in the preview's FRFs
PREVIEW_LINES = 1600
#: the most elements of the FRF matrix the preview draws; a larger plant is drawn at its
#: drive points, or at each drive's first output when it has none
PREVIEW_ELEMENTS = 24


def _plant(project: Any, params: dict[str, Any]) -> Any:
    """The plant `params` describe, refused in the core's words."""
    whole = project[params['source']]
    modes = parse_optional_picks(params.get('modes', ''), whole.num_shapes, 'mode')
    with core_refusals():
        return project.simulation_plant(
            params['source'], params['table'],
            # typed in the display system, here in newtons
            force_per_volt=float(params['force_per_volt']), force_unit='N',
            name=params['name'].strip() or None, modes=modes,
            maximum_frequency=float(params['maximum']) or None,
            rigid_frequency=float(params['rigid']),
            sample_rate=float(params['sample_rate']) or None,
            band_hz=float(params['band']) or None,
            transport_delay_samples=int(params['delay']),
            noise_rms=float(params['noise']))


def _drawn(plant: Any) -> list[tuple[int, int]]:
    """The (output, drive) elements the preview draws: every one of a small plant, else
    each drive's drive point, or its first output."""
    outputs, drives = len(plant.outputs), len(plant.drives)
    if outputs * drives <= PREVIEW_ELEMENTS:
        return [(i, j) for j in range(drives) for i in range(outputs)]
    pairs = []
    for j, drive in enumerate(plant.drives):
        at = [i for i, row in enumerate(plant.outputs)
              if row.quantity == 'acceleration' and row.dof.rstrip('+-') == drive.dof.rstrip('+-')]
        first = [i for i, row in enumerate(plant.outputs) if row.quantity == 'acceleration']
        pairs.append(((at or first or [0])[0], j))
    return pairs


def simulation_plant(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.simulation_plant`: a shape set at a channel table's rows as
    the plant a simulated test runs on (`Project.simulation_plant`). The
    preview: the plant's rows against the table's channels, the FRFs it
    will play, each in its output's unit per volt, and a reading of what
    the plant holds and what was changed in the set to make it. With the
    run's sample rate, the FRFs are the ones the simulator plays at that
    rate, and a mode it would refuse is refused here."""
    plant = _plant(project, params)
    whole = project[params['source']]
    rate = float(params['sample_rate']) or None

    table = v.table(
        f'{plant.name}: rows on {params["table"]}',
        ['Channel', 'Plays as', 'DOF', 'Type', 'Unit'],
        [[row.channel, 'Drive', row.dof, '', row.unit] for row in plant.drives]
        + [[row.channel, 'Output', row.dof, row.quantity, row.unit] for row in plant.outputs])

    top = 1.25 * float(plant.frequency.max())
    if rate is not None:
        # the simulator plays nothing at or above half the sample rate
        top = min(top, 0.5 * rate * (1.0 - 1.0 / PREVIEW_LINES))
    lines = np.linspace(top / PREVIEW_LINES, top, PREVIEW_LINES)
    pairs = _drawn(plant)
    h = plant.frf(lines, rate)
    series = [v.series(f'{plant.outputs[i].dof} / {plant.drives[j].dof}', 'measured', lines,
                       np.abs(h[:, i, j])) for i, j in pairs]
    units = {plant.outputs[i].unit for i, _j in pairs}
    spectrum = v.spectrum(
        f'{plant.name}: FRFs ' + ('as played' if rate is not None else 'of the structure'),
        v.axis('Frequency', 'Hz', 'linear'),
        v.axis('FRF magnitude', f'{units.pop()}/V' if len(units) == 1 else None, 'log'), series)

    elements = len(plant.outputs) * len(plant.drives)
    rows = [v.row('Modes', f'{len(plant.frequency)} of {whole.num_shapes}', None, 'info'),
            v.row('Moved up', float(plant.lifted), '', 'info'),
            v.row('Left out', float(plant.dropped), '', 'info'),
            v.row('Drives', float(len(plant.drives)), '', 'info'),
            v.row('Outputs', float(len(plant.outputs)), '', 'info'),
            v.row('Units', ', '.join(dict.fromkeys(row.unit for row in plant.outputs)),
                  None, 'info'),
            v.row('Delay', float(plant.delay_samples()), 'samples', 'info'),
            v.row('Drawn', f'{len(pairs)} of the {elements} FRFs' if len(pairs) < elements
                  else f'all {elements} FRFs', None, 'info')]
    if plant.band_hz is None:
        rows.append(v.row('Filter', 'plain: each mode is right at its own frequency, and the '
                          'response away from it bends toward half the sample rate; name a '
                          'band to fit the modes over it', None, 'info'))
    else:
        rows.append(v.row('Filter', f'fitted to {plant.band_hz:g} Hz; above it the plant is '
                          'not held to these FRFs', None,
                          'warn' if top > plant.band_hz else 'info'))
    if rate is None:
        rows.append(v.row('Note', "these are the structure's FRFs; with the run's sample rate "
                          'they are the ones the simulator plays, and a mode at or above half '
                          'of it is refused', None, 'warn'))
    return [spectrum, table, v.reading(f'Plant of {params["source"]} on {params["table"]}', rows)]


#: where plant files are written, made on first use and removed at exit: the control service
#: reads a file when a station is selected with it, and holds the plant from then on
_FOLDER: str | None = None


def _folder() -> str:
    global _FOLDER
    if _FOLDER is None:
        _FOLDER = tempfile.mkdtemp(prefix='hertzforge-plant-')
        atexit.register(shutil.rmtree, _FOLDER, ignore_errors=True)
    return _FOLDER


def plant_file(project: Any, params: dict[str, Any]) -> dict[str, Any]:
    """`project.plant_file`: the plant `project.simulation_plant` previews for
    the same values, written as a plant file. Answers the file's path, the
    SHA-256 of its bytes, and the plant's name, kind and summary."""
    plant = _plant(project, params)
    handle, path = tempfile.mkstemp(dir=_folder(), prefix='plant-', suffix='.json')
    os.close(handle)
    with core_refusals():
        checksum = plant.write(path)
    return {'path': path, 'sha256': checksum, 'name': plant.name, 'kind': 'modal',
            'summary': plant.summary()}


OPERATIONS = (
    Operation(
        id='project.simulation_plant', title='Simulation Plant', workspace='simulate',
        summary='A shape set at a channel table\'s rows as the plant a simulated test runs '
                'on: the table\'s Drive rows drive it, in volts, and its other rows read it. '
                'Shows the plant\'s rows, the FRFs it will play and what was changed in the '
                'set to make it.',
        params=PARAMS, outputs=('spectrum', 'table', 'reading'), run=simulation_plant),
)
