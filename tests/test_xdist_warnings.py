"""The xdist controller survives two workers sending hertzforge warnings at once.

Each worker's uncaught warning is rebuilt in the controller, on that worker's
receiving thread, by importing the module its class is defined in. Two at once
imported the package on two threads and deadlocked on the module locks, which
took a worker down and failed the run. `conftest.pytest_configure` makes the
controller rebuild them one at a time; this runs a suite of two tests that
send their warnings at the same moment, with that conftest loaded."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip('xdist')

TWO_WARNINGS = textwrap.dedent('''
    import os
    import time
    import warnings


    def meet(name):
        """Wait for the other test, so the two warnings arrive together."""
        here = os.environ['MEET_DIR']
        open(os.path.join(here, name), 'w').close()
        give_up = time.monotonic() + 60
        while len(os.listdir(here)) < 2 and time.monotonic() < give_up:
            time.sleep(0.001)


    def test_a_scale_warning():
        from hertzforge.core.compliance import ScaleWarning
        meet('scale')
        warnings.warn(ScaleWarning('scaled'))


    def test_an_import_note():
        from hertzforge.io.notes import ImportNote
        meet('note')
        warnings.warn(ImportNote('noted'))
''')


def test_two_workers_sending_hertzforge_warnings_at_once(tmp_path):
    tests = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(tests, '..', 'src')
    (tmp_path / 'test_two.py').write_text(TWO_WARNINGS)
    (tmp_path / 'meet').mkdir()
    env = dict(os.environ, MEET_DIR=str(tmp_path / 'meet'),
               PYTHONPATH=os.pathsep.join([tests, src, os.environ.get('PYTHONPATH', '')]))
    env.pop('PYTEST_XDIST_WORKER', None)
    env.pop('PYTEST_ADDOPTS', None)
    ran = subprocess.run(
        [sys.executable, '-m', 'pytest', 'test_two.py', '-q', '-n', '2', '-p', 'conftest',
         '-p', 'no:cacheprovider', '-W', 'default', '--rootdir', str(tmp_path)],
        check=False, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)
    out = ran.stdout + ran.stderr
    assert 'DeadlockError' not in out, out
    assert ran.returncode == 0, out
    assert '2 passed, 2 warnings' in out, out
