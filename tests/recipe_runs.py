"""Simulator-style run folders for the recipe tests, written through the run folder builders
(`run_folders.write_run`): a Random run at a low level on a shaker table, its control channel
shaped to the setup's profile scaled to the run's level, and three inputs that read it as a
fixture does: a monitor in the same axis on a payload with a resonance well above the rigid
band, and a monitor in another axis reading a small fraction of the motion. Each can be
falsified the way a setup goes wrong: a monitor's polarity flipped, a monitor dead, every input
read at the wrong scale, or the payload's resonance moved."""

from __future__ import annotations

import os
from typing import Any

import numpy as np
from run_folders import FS, START, _manifest, random_setup, row, write_run

#: the payload's resonance and damping, and the cross-axis fraction
RESONANCE_HZ = 300.0
DAMPING = 0.03
CROSS = 0.05
#: the noise every input reads, RMS in g
NOISE = 1e-3


def rows() -> list[dict[str, Any]]:
    return [
        row(1, 'control', description='Control', control_group=0,
            extra={'node': '101', 'direction': 'Z+'}),
        row(2, 'monitor', description='Payload', extra={'node': '201', 'direction': 'Z+'}),
        row(3, 'monitor', description='Payload lateral', extra={'node': '201',
                                                                 'direction': 'X+'}),
        row(4, 'drive', 'V', description='Drive', physical={'device': 'Dev1', 'channel': 'ao0'}),
    ]


def table_run(folder: str, *, seed: int = 1, level_db: float = -12.0,
              logged_db: float | None = None, resonance_hz: float = RESONANCE_HZ,
              flip: bool = False, dead: bool = False, scale: float = 1.0,
              seconds: float = 8.0) -> str:
    """A low-level Random run on the table, as the simulator would record it. `logged_db` is
    the level its log says (the level it ran at unless given); `flip` flips the payload
    monitor's sign, `dead` leaves it reading only a trace of noise, `scale` multiplies every
    input (a wrong sensitivity), `resonance_hz` moves the payload's resonance."""
    n = int(seconds * FS)
    rng = np.random.default_rng(seed)
    f = np.fft.rfftfreq(n, 1.0 / FS)
    breakpoints = random_setup()['resolved']['profile']['breakpoints']
    pf = np.log([b['freq_hz'] for b in breakpoints])
    pp = np.log([b['psd_g2_hz'] for b in breakpoints])
    psd = np.zeros_like(f)
    band = (f >= breakpoints[0]['freq_hz']) & (f <= breakpoints[-1]['freq_hz'])
    psd[band] = np.exp(np.interp(np.log(f[band]), pf, pp)) * 10.0 ** (level_db / 10.0)
    spectrum = np.sqrt(psd * FS * n / 2.0) * np.exp(1j * rng.uniform(0, 2 * np.pi, f.size))
    r = f / resonance_hz
    payload = (1 + 2j * DAMPING * r) / (1 - r ** 2 + 2j * DAMPING * r)
    control = np.fft.irfft(spectrum, n)
    monitor = np.fft.irfft(spectrum * payload, n)
    lateral = CROSS * control
    if flip:
        monitor = -monitor
    if dead:
        monitor = np.zeros(n)
    inputs = np.stack([control, monitor, lateral], axis=1)
    inputs = inputs + rng.normal(0.0, NOISE, inputs.shape)
    if dead:
        inputs[:, 1] = rng.normal(0.0, 1e-6, n)
    inputs = inputs * scale
    drives = (control / 10.0)[:, None]
    logged = level_db if logged_db is None else logged_db
    log = [{'seq': 0, 'at_unix': START['unix'], 'frame': START['station_frame'],
            'kind': 'state', 'text': 'armed'},
           {'seq': 1, 'at_unix': START['unix'] + 1, 'frame': START['station_frame'] + 1024,
            'kind': 'level', 'text': f'level {logged:g} dB', 'data': {'level_db': logged}},
           {'seq': 2, 'at_unix': START['unix'] + seconds, 'frame': START['station_frame'] + n,
            'kind': 'state', 'text': 'completed'}]
    uid = f'uid-table-{os.path.basename(folder)}'
    return write_run(
        folder, _manifest('random', run_uid=uid),
        {'revision': 1, 'sha256': 'c' * 64, 'rows': rows()}, random_setup(),
        streams={'inputs': ({'kind': 'inputs', 'fs_hz': FS,
                             'channels': [{'index': i, 'unit': 'g'} for i in (1, 2, 3)],
                             'first_station_frame': START['station_frame'], 'frames': n,
                             'gaps': [], 'complete': True, 'fault': None}, inputs),
                 'drives': ({'kind': 'drives', 'fs_hz': FS,
                             'channels': [{'index': 4, 'unit': 'V'}],
                             'first_station_frame': START['station_frame'], 'frames': n,
                             'gaps': [], 'complete': True, 'fault': None}, drives)},
        log=log,
        end={'run_uid': uid, 'end': {'outcome': 'completed', 'message': 'Completed.',
                                     'at_s': seconds},
             'at_unix': START['unix'] + seconds, 'station_frames': n,
             'streams': {'inputs': {'drops': 0, 'gaps': 0}}, 'summary': {}})
