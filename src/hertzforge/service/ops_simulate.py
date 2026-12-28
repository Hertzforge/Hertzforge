"""Simulate's plant, from the project's own objects.

A simulated test runs on a plant the simulator is given as a file
(`docs/plant-file.md`). The plant is built from a shape set or a set of
FRFs and the test's channel table, each picked in the project tree, with
the settings of Simulate's Plant panel (`core.plant`,
`Project.simulation_plant`). Nothing is kept in the project: the plant
is built when it is asked for.

`project.simulation_plant` is the panel's preview of a plant from a
shape set, and `project.simulation_plant_frf` of one from FRFs: the
plant's rows against the table, the response it will play, and what the
plant holds. Each has the settings of its own kind of source and no
others. `plant_file` (the `project.plant_file` request) builds the same
plant from the same values, writes its file where the control service
can read it, and answers with the path and the SHA-256 the station is
selected with.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from typing import Any

import numpy as np

from . import views as v
from .descriptors import Operation, Param
from .parsing import parse_optional_picks
from .protocol import core_refusals

SOURCE = Param('source', 'Shape set', 'enum', options_from='objects:shape_set')
#: filled from the modes picked under the set
MODES = Param('modes', 'Modes (blank: all)', 'string', default='')
TABLE = Param('table', 'Channel table', 'enum', options_from='objects:channel_table')
#: no default: nothing in a project says what a volt of drive does
FORCE = Param('force_per_volt', 'Force per volt of drive (a table with Drive rows)', 'number',
              default=0.0, unit='N', min=0.0, quantity='force')
#: the object that says where control is; blank leaves the table's own Control flags
SPECIFICATION = Param('specification', 'Specification (blank: the table\'s controls)', 'string',
                      default='')
MAXIMUM = Param('maximum', 'Highest mode kept (0: every mode)', 'number', default=0.0,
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
SOFTENING = Param('softening', 'Largest frequency drop as the modes respond (0: linear)',
                  'number', default=0.0, unit='%', min=0.0, max=90.0, step=1.0)
#: over the rigid-body modes of a structure on soft supports; those at or below `rigid`
#: never soften
SOFTENS_ABOVE = Param('softening_above', 'Modes that soften are above', 'number', default=0.0,
                      unit='Hz', min=0.0, step=1.0)
PARAMS = (SOURCE, TABLE, FORCE, MAXIMUM, RIGID, RATE, BAND, DELAY, NOISE, NAME, MODES,
          SPECIFICATION, SOFTENING, SOFTENS_ABOVE)

FRFS = Param('source', 'FRFs', 'enum', options_from='objects:frf')
#: filled from the records picked under the FRFs
RECORDS = Param('records', 'Records (blank: all)', 'string', default='')
#: 0 for FRFs that are per volt of drive already; FRFs per unit force are refused without it
FRF_FORCE = Param('force_per_volt', 'Force per volt of drive (0: the FRFs are per volt)',
                  'number', default=0.0, unit='N', min=0.0, quantity='force')
BLOCK = Param('block', 'Block', 'integer', default=256, unit='samples', min=1)
FRF_NAME = Param('name', 'Name (blank: the FRFs\')', 'string', default='')
FRF_PARAMS = (FRFS, TABLE, FRF_FORCE, RATE, BLOCK, DELAY, NOISE, FRF_NAME, RECORDS)

#: lines in the preview's FRFs
PREVIEW_LINES = 1600
#: the most elements of the FRF matrix the preview draws; a larger plant is drawn at its
#: drive points, or at each drive's first output when it has none
PREVIEW_ELEMENTS = 24


#: The sample rate a plant for a run is made for when neither its settings nor a
#: flagged specification says one.
RUN_RATE_HZ = 8192.0

#: How far past the top of the test's band a plant for a run is fitted.
BAND_MARGIN = 1.1


def _for_run(project: Any, params: dict[str, Any]) -> dict[str, Any]:
    """`params` with what a plant made for a run takes where they leave it
    unset: the test's sample rate, as a flagged specification seeds it
    (`setup_convert.specification_frame`), and a band the modes are fitted
    over, a little past the top of the specification's. A fitted plant plays
    the structure's own response in the band and keeps every mode given, a
    mode at or above half the sample rate included."""
    from ..core.data import Specification
    from ..io import setup_convert as sc

    rate, top = float(params['sample_rate']), None
    name = params.get('specification', '').strip()
    spec = project[name] if name else None
    if isinstance(spec, Specification):
        frame = sc.specification_frame(spec)
        if frame is not None:
            points, df, top = frame
            rate = rate or points * df
        else:
            top = float(np.max(np.asarray(spec.abscissa, dtype=float)))
    rate = rate or RUN_RATE_HZ
    band = float(params['band']) or (sc.BAND_SHARE_OF_RATE * rate if top is None
                                     else BAND_MARGIN * top)
    return dict(params, sample_rate=rate, band=band)


def _plant(project: Any, params: dict[str, Any]) -> Any:
    """The plant `params` describe, refused in the core's words."""
    whole = project[params['source']]
    if 'block' in params:
        records = parse_optional_picks(params.get('records', ''), whole.num_records, 'record')
        with core_refusals():
            return project.simulation_plant(
                params['source'], params['table'],
                # typed in the display system, here in newtons; 0 is none given
                force_per_volt=float(params['force_per_volt']) or None, force_unit='N',
                name=params['name'].strip() or None, records=records,
                sample_rate=float(params['sample_rate']) or None,
                block_frames=int(params['block']),
                transport_delay_samples=int(params['delay']),
                noise_rms=float(params['noise']))
    if params.get('for_run'):
        params = _for_run(project, params)
    modes = parse_optional_picks(params.get('modes', ''), whole.num_shapes, 'mode')
    with core_refusals():
        return project.simulation_plant(
            params['source'], params['table'],
            # typed in the display system, here in newtons
            force_per_volt=float(params['force_per_volt']) or None, force_unit='N',
            specification=params.get('specification', '').strip() or None,
            name=params['name'].strip() or None, modes=modes,
            maximum_frequency=float(params['maximum']) or None,
            rigid_frequency=float(params['rigid']),
            sample_rate=float(params['sample_rate']) or None,
            band_hz=float(params['band']) or None,
            softening=float(params['softening']) / 100.0 or None,
            softening_above=float(params['softening_above']) or None,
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


def _rows_table(plant: Any, table: str) -> dict:
    """The plant's rows against the table's channels."""
    return v.table(
        f'{plant.name}: rows on {table}',
        ['Channel', 'Plays as', 'DOF', 'Type', 'Unit'],
        [[row.channel, 'Drive', row.dof, '', row.unit] for row in plant.drives]
        + [[row.channel, 'Output', row.dof, row.quantity, row.unit] for row in plant.outputs])


def _frfs_drawn(plant: Any, lines: np.ndarray, rate: float | None
                ) -> tuple[dict, list[tuple[int, int]]]:
    """The spectrum view of the plant's FRFs at `lines`, as played at `rate` when it is
    given, and the elements it draws."""
    pairs = _drawn(plant)
    h = plant.frf(lines, rate)
    series = [v.series(f'{plant.outputs[i].dof} / {plant.drives[j].dof}', 'measured', lines,
                       np.abs(h[:, i, j])) for i, j in pairs]
    units = {plant.outputs[i].unit for i, _j in pairs}
    return v.spectrum(
        f'{plant.name}: FRFs ' + ('as played' if rate is not None else 'of the structure'),
        v.axis('Frequency', 'Hz', 'linear'),
        v.axis('FRF magnitude', f'{units.pop()}/V' if len(units) == 1 else None, 'log'),
        series), pairs


def _counts(plant: Any, pairs: list[tuple[int, int]]) -> list[dict]:
    """The reading's rows every plant has: its drives, outputs and units, and how many of
    its FRFs are drawn."""
    elements = len(plant.outputs) * len(plant.drives)
    return [v.row('Drives', float(len(plant.drives)), '', 'info'),
            v.row('Outputs', float(len(plant.outputs)), '', 'info'),
            v.row('Units', ', '.join(dict.fromkeys(row.unit for row in plant.outputs)),
                  None, 'info'),
            v.row('Drawn', f'{len(pairs)} of the {elements} FRFs' if len(pairs) < elements
                  else f'all {elements} FRFs', None, 'info')]


def simulation_plant_frf(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.simulation_plant_frf`: a set of FRFs at a channel table's
    rows as the plant a simulated test runs on (`Project.simulation_plant`).
    The preview: the plant's rows against the table's channels, the FRFs
    it will play, each in its output's unit per volt, and a reading of
    what the plant holds. With the run's sample rate, the FRFs are the
    ones the simulator plays at that rate, and the reading says when it
    plays less of the impulse response than the FRFs' lines hold."""
    plant = _plant(project, params)
    rate = float(params['sample_rate']) or None

    top = plant.last_hz
    if rate is not None:
        # the simulator plays nothing at or above half the sample rate
        top = min(top, 0.5 * rate * (1.0 - 1.0 / PREVIEW_LINES))
    held = np.arange(max(plant.first_line, 1), len(plant.matrix)) * plant.df_hz
    held = held[held <= top]
    lines = (held if 2 <= len(held) <= PREVIEW_LINES
             else np.linspace(top / PREVIEW_LINES, top, PREVIEW_LINES))
    spectrum, pairs = _frfs_drawn(plant, lines, rate)

    rows = [v.row('Lines', f'{len(plant.matrix) - plant.first_line}, {plant.df_hz:.6g} Hz '
                  f'apart, to {plant.last_hz:.6g} Hz', None, 'info'),
            v.row('Per', 'unit force, scaled by the force per volt'
                  if plant.reference == 'force' else 'volt of drive', None, 'info'),
            *_counts(plant, pairs),
            v.row('Delay', float(plant.delay_samples(rate)), 'samples', 'info')]
    if plant.first_line:
        rows.append(v.row('Below', f'no response below {plant.first_line * plant.df_hz:.6g} '
                          'Hz, where the FRFs start', None, 'warn'))
    if rate is None:
        rows.append(v.row('Note', "these are the FRFs as they are held; with the run's sample "
                          'rate they are the ones the simulator plays, which above '
                          f'{plant.last_hz:.6g} Hz is nothing', None, 'warn'))
        return [spectrum, _rows_table(plant, params['table']),
                v.reading(f'Structure of {params["source"]} on {params["table"]}', rows)]
    if plant.last_hz < 0.5 * rate:
        rows.append(v.row('Above', f'no response above {plant.last_hz:.6g} Hz, the last line '
                          f'of the FRFs; the run reaches {0.5 * rate:.6g} Hz', None, 'warn'))
    grid, taps = plant.played_samples(rate)
    if taps < grid:
        rows.append(v.row(
            'Played', f'{taps / rate:.4g} s of the {grid / rate:.4g} s the lines hold: a peak '
            f'narrower than {rate / taps:.3g} Hz is played wider and lower than the FRFs '
            'have it', None, 'warn'))
    else:
        rows.append(v.row('Played', f'all {taps / rate:.4g} s the lines hold', None, 'info'))
    return [spectrum, _rows_table(plant, params['table']),
            v.reading(f'Structure of {params["source"]} on {params["table"]}', rows)]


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

    table = _rows_table(plant, params['table'])

    top = 1.25 * float(plant.frequency.max())
    if rate is not None:
        # the simulator plays nothing at or above half the sample rate
        top = min(top, 0.5 * rate * (1.0 - 1.0 / PREVIEW_LINES))
    lines = np.linspace(top / PREVIEW_LINES, top, PREVIEW_LINES)
    spectrum, pairs = _frfs_drawn(plant, lines, rate)

    counts = _counts(plant, pairs)
    rows = [v.row('Modes', f'{len(plant.frequency)} of {whole.num_shapes}', None, 'info'),
            v.row('Moved up', float(plant.lifted), '', 'info'),
            v.row('Left out', float(plant.dropped), '', 'info'),
            *counts[:3],
            v.row('Delay', float(plant.delay_samples()), 'samples', 'info'),
            counts[3]]
    if plant.band_hz is None:
        rows.append(v.row('Filter', 'plain: each mode is right at its own frequency, and the '
                          'response away from it bends toward half the sample rate; name a '
                          'band to fit the modes over it', None, 'info'))
    else:
        rows.append(v.row('Filter', f'fitted to {plant.band_hz:g} Hz; above it the structure '
                          'is not held to these FRFs', None,
                          'warn' if top > plant.band_hz else 'info'))
    if plant.softening is not None:
        rows.append(v.row('Softening', f'{plant.softens()}; these are its FRFs before any mode '
                          'has moved', None, 'warn'))
    if rate is None:
        rows.append(v.row('Note', "these are the structure's FRFs; with the run's sample rate "
                          'they are the ones the simulator plays, and a mode at or above half '
                          'of it is refused', None, 'warn'))
    return [spectrum, table, v.reading(f'Structure of {params["source"]} on {params["table"]}', rows)]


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
    plant = _plant(project, dict(params, for_run=True))
    handle, path = tempfile.mkstemp(dir=_folder(), prefix='plant-', suffix='.json')
    os.close(handle)
    with core_refusals():
        checksum = plant.write(path)
    said = {'path': path, 'sha256': checksum, 'name': plant.name, 'kind': plant.kind,
            'summary': plant.summary()}
    # a plant from FRFs is put on the table as it stands: only a plant from modes makes
    # drives of the table's force references, and so has rows of its own to send
    if hasattr(plant, 'rows'):
        said['channels'] = plant.rows
    return said


OPERATIONS = (
    Operation(
        id='project.simulation_plant', title='Simulated Structure', workspace='simulate',
        summary='A shape set at a channel table\'s rows as the structure a simulated test runs '
                'on: the table\'s Drive rows drive it, in volts, and its other rows read it. '
                'Shows the structure\'s rows, the FRFs it will play and what was changed in the '
                'set to make it.',
        params=PARAMS, outputs=('spectrum', 'table', 'reading'), run=simulation_plant),
    Operation(
        id='project.simulation_plant_frf', title='Simulated Structure from FRFs',
        workspace='simulate',
        summary='A set of FRFs at a channel table\'s rows as the structure a simulated test runs '
                'on: the table\'s Drive rows drive it, in volts, and its other rows read the '
                'FRFs of their own quantity at their DOFs. Shows the structure\'s rows, the FRFs '
                'it will play and what the simulator plays of them.',
        params=FRF_PARAMS, outputs=('spectrum', 'table', 'reading'),
        run=simulation_plant_frf),
)
