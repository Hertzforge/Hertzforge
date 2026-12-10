"""Simulator-style run folders for the confirmation recipes' tests, written through the run
folder builders (`run_folders.write_run`): a low-level Random run on a shaker table, engaged at
a low level, with a control channel shaped to the setup's profile, a level-check gauge beside
it, a payload monitor in the same axis, a monitor in another axis, and a drive. Each can be
falsified the way a setup goes wrong: the gauge's polarity flipped, a channel dead or dropping
out, a noisy channel, the gauge reading the wrong level, a TEDS sensitivity that is not the
table's, an IEPE bias out of its window, and a drive that would pass its ceiling at full level.

Every run here is SIMULATED (written by this module); nothing in it is evidence about hardware.
"""

from __future__ import annotations

import json
import os
from typing import Any

import numpy as np
from run_folders import FS, START, _manifest, random_setup, row, write_run

#: the channels: control, gauge, payload, lateral, drive
CONTROL, GAUGE, PAYLOAD, LATERAL, DRIVE = 1, 2, 3, 4, 5
RESONANCE_HZ, DAMPING, CROSS, NOISE = 300.0, 0.03, 0.05, 1e-3
#: the drive's volts per g of control, and the drive ceiling of the setup
DRIVE_PER_G, CEILING_VRMS = 0.1, 2.0


def rows(*, bias_v: float | None = 11.5) -> list[dict[str, Any]]:
    return [
        row(CONTROL, 'control', description='Control', control_group=0, interface='iepe',
            iepe_bias_v=bias_v, serial_number='A100', direction='Z+', node=101),
        row(GAUGE, 'monitor', description='Level check', serial_number='A200', direction='Z+',
            node=101),
        row(PAYLOAD, 'monitor', description='Payload', serial_number='A300', direction='Z+',
            node=201),
        row(LATERAL, 'monitor', description='Payload lateral', serial_number='A400',
            direction='X+', node=201),
        row(DRIVE, 'drive', 'V', description='Drive', physical={'device': 'Dev1',
                                                               'channel': 'ao0'}),
    ]


def teds(*, scale: dict[int, float] | None = None) -> dict[str, Any]:
    """The TEDS each input's sensor gives: the table's sensitivity (100 mV/g), its serial
    and units; `scale` multiplies a channel's sensitivity (a wrong TEDS or a wrong table)."""
    scale = scale or {}
    return {'format': 'hertzforge-teds/1', 'channels': [
        {'index': i, 'sensitivity_mv_per_eu': 100.0 * scale.get(i, 1.0), 'units': 'g',
         'serial_number': f'A{i}00', 'make': 'Sensor maker', 'model': 'M1'}
        for i in (CONTROL, GAUGE, PAYLOAD, LATERAL)]}


def low_level_run(folder: str, *, seed: int = 1, level_db: float = -12.0,
                  flip_gauge: bool = False, dead: int | None = None,
                  dropout: int | None = None, noisy: int | None = None,
                  gauge_gain: float = 1.0, drive_gain: float = 1.0, bias_v: float | None = 11.5,
                  with_teds: bool = True, teds_scale: dict[int, float] | None = None,
                  seconds: float = 8.0, sysid_s: float = 0.0, hum: int | None = None,
                  out_of_band: float = 0.0) -> str:
    """A low-level Random run as the simulator would record it, engaged from its first frame.
    `flip_gauge` flips the gauge's sign; `dead` leaves a channel reading a trace of noise;
    `dropout` holds a channel at 0 for a quarter second; `noisy` adds noise of 1 % of range;
    `gauge_gain` scales the gauge; `drive_gain` scales the drive (an amplifier that needs more);
    `bias_v` is the control's recorded IEPE bias; `with_teds` writes `teds.json`; `sysid_s`
    puts an identification of that long first, at the same level but driven ten times harder
    (an unshaped drive), the loop engaged only after it; `hum` leaves a channel floating,
    reading only 60 Hz mains hum and a trace of noise; `out_of_band` adds that rms of noise
    between 3 and 15 Hz, under the profile's band, to the control channel alone (the drive did
    not make it)."""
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
    r = f / RESONANCE_HZ
    payload_h = (1 + 2j * DAMPING * r) / (1 - r ** 2 + 2j * DAMPING * r)
    control = np.fft.irfft(spectrum, n)
    gauge = control * gauge_gain * (-1.0 if flip_gauge else 1.0)
    payload = np.fft.irfft(spectrum * payload_h, n)
    lateral = CROSS * control
    inputs = np.stack([control, gauge, payload, lateral], axis=1)
    inputs = inputs + rng.normal(0.0, NOISE, inputs.shape)
    order = [CONTROL, GAUGE, PAYLOAD, LATERAL]
    if dead is not None:
        inputs[:, order.index(dead)] = rng.normal(0.0, 1e-6, n)
    if noisy is not None:
        inputs[:, order.index(noisy)] += rng.normal(0.0, 0.5, n)
    if hum is not None:
        t = np.arange(n) / FS
        inputs[:, order.index(hum)] = 0.02 * np.sin(2 * np.pi * 60.0 * t) \
            + rng.normal(0.0, 1e-5, n)
    if out_of_band:
        extra = np.zeros(f.size, dtype=complex)
        above = (f >= 3.0) & (f <= 15.0)
        extra[above] = np.exp(1j * rng.uniform(0, 2 * np.pi, int(above.sum())))
        noise = np.fft.irfft(extra, n)
        inputs[:, order.index(CONTROL)] += noise * out_of_band / np.sqrt(np.mean(noise ** 2))
    if dropout is not None:
        at = n // 2
        inputs[at:at + int(FS / 4), order.index(dropout)] = 0.0
    drives = (control * DRIVE_PER_G * drive_gain)[:, None]
    sysid = int(sysid_s * FS)
    drives[:sysid] *= 10.0
    setup = random_setup()
    setup['config']['control']['drive_ceiling_vrms'] = CEILING_VRMS
    setup['resolved']['control'] = {'drive_ceiling_vrms': CEILING_VRMS}
    frame0 = START['station_frame']
    log = [{'seq': 0, 'at_unix': START['unix'], 'frame': frame0 + sysid, 'kind': 'state',
            'text': 'armed to engaged', 'data': {'from': 'armed', 'to': 'engaged',
                                                 'state': 'running'}},
           {'seq': 1, 'at_unix': START['unix'] + 1, 'frame': frame0 + 1024, 'kind': 'level',
            'text': f'level {level_db:g} dB', 'data': {'level_db': level_db}},
           {'seq': 2, 'at_unix': START['unix'] + seconds, 'frame': frame0 + n,
            'kind': 'state', 'text': 'completed'}]
    uid = f'uid-confirm-{os.path.basename(folder)}'
    channels = [{'index': i, 'unit': 'g'} for i in order]
    write_run(
        folder, _manifest('random', run_uid=uid),
        {'revision': 1, 'sha256': 'c' * 64, 'rows': rows(bias_v=bias_v)}, setup,
        streams={'inputs': ({'kind': 'inputs', 'fs_hz': FS, 'channels': channels,
                             'first_station_frame': frame0, 'frames': n, 'gaps': [],
                             'complete': True, 'fault': None}, inputs),
                 'drives': ({'kind': 'drives', 'fs_hz': FS,
                             'channels': [{'index': DRIVE, 'unit': 'V'}],
                             'first_station_frame': frame0, 'frames': n, 'gaps': [],
                             'complete': True, 'fault': None}, drives)},
        log=log,
        end={'run_uid': uid, 'end': {'outcome': 'completed', 'message': 'Completed.',
                                     'at_s': seconds},
             'at_unix': START['unix'] + seconds, 'station_frames': n,
             'streams': {'inputs': {'drops': 0, 'gaps': 0}}, 'summary': {}})
    if with_teds:
        with open(os.path.join(folder, 'teds.json'), 'w', encoding='utf-8') as f:
            json.dump(teds(scale=teds_scale), f, indent=1)
    return folder
