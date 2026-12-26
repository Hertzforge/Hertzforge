"""A swept sine specification from two made-up tables, by the operations the
Specify workspace runs.

    python examples/specify_sine/derive_sine.py

Nothing here was measured. One table is written as a report prints it, in g
peak, and one as a model prints it, in g rms. They are imported as files,
enveloped, shaped with constant displacement and constant acceleration, raised
by a margin, notched to hold a response through the frequency response of a
single degree of freedom, and given a sweep.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import numpy as np

import hertzforge
from hertzforge.core.data import Frf
from hertzforge.figure import reading_views

G = 9.80665
RECORD = {'derivation': 'Record'}

REPORT = """Frequency (Hz), Acceleration (g peak)
5, 0.25
14, 2.0
500, 2.0
"""
MODEL = """# Amplitude: rms
Frequency (Hz), Acceleration (g)
5, 0.1
20, 1.0
500, 1.2
"""


def transmissibility(natural: float = 100.0, q: float = 10.0) -> Frf:
    """The response of a single degree of freedom to the motion of its base."""
    f = np.arange(2.0, 600.0, 0.25)
    r = f / natural
    return Frf(f, [(1 + 1j * r / q) / (1 - r ** 2 + 1j * r / q)], response_dof=['7Z+'],
               reference_dof=['1Z+'], ordinate_dim=['acceleration/acceleration'])


def derive() -> tuple[Any, str]:
    """The project and the name of the specification in it."""
    project = hertzforge.Project('Swept sine')
    with tempfile.TemporaryDirectory() as folder:
        for name, text in (('Report', REPORT), ('Model', MODEL)):
            path = Path(folder) / f'{name}.csv'
            path.write_text(text, encoding='utf-8')
            table = hertzforge.import_file(path)
            table.response_dof = ['1Z+']
            project.add(name, table)
    project.add('Bracket', transmissibility())

    def run(op: str, **given: Any) -> None:
        reading_views(f'project.{op}', project, **given)

    run('new_environment', name='Life')
    run('add_environment_event', environment='Life', event='Rotor', kind='sine', duration_s=600.0)
    run('add_environment_source', environment='Life', event='Rotor', source='Report',
        source_class='table')
    run('add_environment_source', environment='Life', event='Rotor', source='Model',
        source_class='model')
    run('start_derivation', environment='Life', event='Rotor', name='Record')
    run('limit_sines', source='Report', more='Model', statistic='envelope', **RECORD)
    run('shape_sine', limit='Rotor Sine Limit', **RECORD)
    run('margin_sine', source='Rotor Sine Profile', margin_db=3.0, why='Example', **RECORD)
    run('notch_sine', source='Rotor Sine Profile +3 dB', function='Bracket', channel='7Z+',
        response_limit=10.0 * G, why='The most the bracket is allowed', **RECORD)
    made = project['Record'].steps[-1]['produced'][0]['name']
    run('sweep_sine', source=made, rate='2 oct/min', direction='both', sweeps=4, alarm_db=1.5,
        abort_db=3.0, **RECORD)
    return project, project['Record'].steps[-1]['produced'][0]['name']


def main() -> None:
    project, name = derive()
    said = project['Record'].steps[-1]['quality'][0]
    print(f'{name}, {said["band_hz"][0]:g} to {said["band_hz"][1]:g} Hz')
    for each in said['segments']:
        print(f'  {each["low_hz"]:8.2f} to {each["high_hz"]:8.2f} Hz: constant {each["quantity"]}')
    for each in said['notches']:
        print(f'  notch {each["low_hz"]:.4g} to {each["high_hz"]:.4g} Hz, '
              f'{each["deepest_db"]:.3g} dB at {each["deepest_hz"]:.4g} Hz: {each["reason"]}')
    sweep = said['sweep']
    print(f'  {sweep["sweeps"]} sweeps at {sweep["rate"]:g} {sweep["unit"]}, '
          f'{said["test_seconds"]:.4g} s on test')


if __name__ == '__main__':
    main()
