"""One small valid file for every registered importer, by the importer's name.

`WRITERS[name](folder)` writes the file and returns (path, the options its
importer needs beside the path). The files are written here rather than
kept, so nothing binary is committed and each is what its writer gives today.
"""

import importlib.util
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.io import savemat, wavfile

from hertzforge import Project, io
from hertzforge.core.article_model import simulated, write
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import Frf, TimeHistory
from hertzforge.core.geometry import Geometry
from hertzforge.core.shapes import ShapeSet

ROOT = Path(__file__).resolve().parents[1]
RATE = 512.0
T = np.arange(256) / RATE
TWO = np.vstack([np.sin(2 * np.pi * 16 * T), 3.0 * np.cos(2 * np.pi * 40 * T)])


def geometry():
    return Geometry(node_id=[1, 2, 3, 4], node_xyz=[[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                    elem_id=[1], elem_type=[94], elem_conn=[[1, 2, 3, 4]], length_unit='m')


def shapes():
    return ShapeSet(frequency=[10.0, 25.0], damping=[0.01, 0.02],
                    coordinate=['1Z+', '2Z+', '3Z+', '4Z+'],
                    shape_matrix=[[1.0, 0.5, 0.2, 0.1], [0.3, -0.5, 0.4, -1.0]])


def history():
    return TimeHistory(T, TWO, response_dof=['1Z+', '2Z+'], ordinate_unit=['m/s**2', 'N'])


def frf():
    lines = np.linspace(0.0, 100.0, 51)
    return Frf(lines, [1 / (1 - (lines / 30.3) ** 2 + 0.02j)], response_dof=['1Z+'],
               reference_dof=['2Z+'], ordinate_unit='m/s**2', reference_unit='N')


def table():
    return ChannelTable({'channel': [1, 2], 'node': [1, 2], 'direction': ['Z+', 'Z+'],
                         'unit': ['g', 'N']})


def saved(name, make, suffix, exporter=None):
    def write(folder):
        path = folder / f'{name}{suffix}'
        io.export_file(make(), str(path), format=exporter or name)
        return path, {}
    return write


def _text(name, body):
    def write(folder):
        path = folder / name
        path.write_text(body() if callable(body) else body)
        return path, {}
    return write


def _specification(folder):
    path = folder / 'spec.npz'
    size = 11
    cpsd = np.zeros((size, 2, 2), complex)
    cpsd[:, 0, 0] = cpsd[:, 1, 1] = 0.01
    np.savez(path, f=np.linspace(0, 100, size), cpsd=cpsd)
    return path, {}


def _example(folder):
    spec = importlib.util.spec_from_file_location(
        'make_points', ROOT / 'examples' / 'measured_points' / 'make_points.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = folder / 'probed.csv'
    module.write(str(path))
    return path, {}


def _punch(folder):
    from test_punch import _punch_text
    return _text('modes.pch', _punch_text())(folder)


def _punch_results(folder):
    from test_import_spectra import STEPS, punch
    return punch(folder / 'run.pch', 'ACCELERATION', 'TIME', STEPS), {}


def _femap(folder):
    from test_femap import _block, _element, _header, _node
    return _text('model.neu', _header()
                 + _block(403, *(_node(n, float(n), 0.0, 0.0) for n in range(1, 6)))
                 + _block(404, *_element(1, 4, [1, 2, 3, 4])))(folder)


def _sine(folder):
    from test_rattlesnake_sine_npz import _write
    return Path(_write(folder / 'sweep.npz')), {}


def _step(folder):
    from test_step_import import _write_box
    _write_box(folder / 'box.step')
    return folder / 'box.step', {}


def _signalcalc(folder):
    path = folder / 'calc.mat'
    io.export_file(history(), str(path), format='signalcalc_mat')
    return path, {}


def _arrays(folder):
    path = folder / 'arrays.mat'
    savemat(path, {'accel': TWO, 't': T, 'run': {'name': 'a', 'cells': np.array(
        [np.arange(3.0), 'text'], dtype=object)}})
    return path, {'data': 'accel', 'time': 't'}


def _wav(folder):
    path = folder / 'run.wav'
    wavfile.write(path, 512, np.int16(TWO.T * 1000))
    return path, {}


def _rpc(folder):
    from test_import_recordings import rpc_file
    return rpc_file(folder / 'run.rsp', TWO), {}


def _tdms(folder):
    from test_import_recordings import tdms_file, waveform
    return tdms_file(folder / 'run.tdms', [('Run', '101Z+', TWO[0], waveform('g')),
                                           ('Run', 'Load', TWO[1], waveform('N'))]), {}


def _rattlesnake(folder):
    """A controller's run small enough to read many times: a quarter second of
    the plate's shock run."""
    from hertzforge.io import rattlesnake
    path = folder / 'run.nc4'
    rattlesnake.save_window(ROOT / 'testdata' / 'plate' / 'shock.nc4', path, stop=0.25)
    return path, {}


def _template(folder):
    from hertzforge.core.report import modal_template
    path = folder / 'house.hftemplate'
    io.export_file(modal_template({}), str(path), format='report_template')
    return path, {}


def _model(folder):
    path = folder / 'broken' / 'model.json'              # read by this name only
    write(simulated(np.arange(10.0, 14.0), np.ones((4, 1, 1)),
                    [{'node': 1, 'direction': 'X+', 'role': 'control'}],
                    [{'node': 2, 'direction': 'X+'}]), path.parent)
    return path, {}


WRITERS = {
    'article_model': _model,
    'sdynpy_geometry': saved('sdynpy_geometry', geometry, '.npz'),
    'exodus': saved('exodus', geometry, '.exo'),
    'nastran': saved('nastran', geometry, '.bdf'),
    'punch': _punch,
    'punch_results': _punch_results,
    'femap': _femap,
    'unv': saved('unv', frf, '.unv'),
    'adf': saved('adf', history, '.ati', 'adf_time'),
    'sdynpy_data': saved('sdynpy_data', frf, '.npz'),
    'report_template': _template,
    'rattlesnake_specification': _specification,
    'rattlesnake_sine': _sine,
    'rattlesnake': _rattlesnake,
    'sdynpy_shapes': saved('sdynpy_shapes', shapes, '.npy'),
    'excel': saved('excel', table, '.xlsx'),
    'threemf': saved('threemf', geometry, '.3mf'),
    'step': _step,
    'stl': saved('stl', geometry, '.stl'),
    'signalcalc_mat': _signalcalc,
    'matlab': saved('matlab', frf, '.mat'),
    'mat_arrays': _arrays,
    'wav': _wav,
    'rpc3': _rpc,
    'tdms': _tdms,
    'escdf': saved('escdf', frf, '.h5'),
    'measured_points': _example,
    'points': _text('points.xyz.txt', '0 0 0\n1 0 0\n1 1 0\n0 1 0\n0.5 0.5 1\n'),
    'asd_table': _text('asd.csv', 'Frequency (Hz),ASD (g^2/Hz)\n20,0.01\n80,0.04\n'
                                  '350,0.04\n2000,0.007\n'),
    'srs_table': _text('srs.csv', '# Q: 10\nFrequency (Hz),SRS (g)\n100,20\n1000,500\n10000,500\n'),
    'sine_table': _text('sine.csv', 'Frequency (Hz),Acceleration (g peak)\n5,0.5\n14,2\n500,2\n'),
    'delimited': _text('run.csv', lambda: 'Time (s),1X+ (g)\n' + '\n'.join(
        f'{t!r},{v:.6f}' for t, v in zip(T.tolist(), TWO[0]))),
}


def rich_mat(folder):
    """Every class of variable, uncompressed, so that a wrong byte lands in the structure."""
    path = folder / 'rich.mat'
    savemat(path, {
        'accel': TWO[:, :40], 't': T[:40], 's': sparse.csc_matrix(np.eye(6)),
        'z': TWO[:, :5] * 1j, 'c': np.array([np.arange(3.0), 'text'], dtype=object),
        'run': {'name': 'a', 'deep': {'x': [1, 2, 3], 'y': 'abc'}},
        'l': np.array([True, False]), 'w': np.array(['ab', 'cd'])})
    return path, {'data': 'accel', 'time': 't'}


def project_file(folder):
    from test_derivation_article_model import model

    path = folder / 'project.hforge'
    project = Project('p')
    for name, make in (('g', geometry), ('h', history), ('f', frf), ('t', table), ('s', shapes),
                       ('a', model)):
        project.add(name, make())
    project.save(path)
    return path, {}


def _version_73(folder):
    from test_import_recordings import v73
    return v73(folder / 'v73.mat', accel=TWO, t=T), {'data': 'accel', 'time': 't'}


#: kinds of file an importer reads beside the one `WRITERS` gives it, by
#: "what@importer"; a project file has no importer of its own
OTHERS = {'variables@mat_arrays': rich_mat, 'project@': project_file,
          'binary@unv': saved('unv_binary', frf, '.unv'),
          'geometry@unv': saved('unv', geometry, '.unv'),
          'v73@mat_arrays': _version_73}
