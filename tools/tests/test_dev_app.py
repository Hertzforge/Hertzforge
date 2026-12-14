"""scripts/dev_app.sh refuses a build folder the app cannot start from, before it builds.

On macOS and Linux the window framework takes the app for a development build only when it
runs from a folder named `target`; from any other build folder it looks for an installed
app's resources and stops at start. Each case runs the script with a stand-in Python that
says it was reached and fails, so nothing is built.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'dev_app.sh'
REACHED = 'dev_app test: the Python check was reached'

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='dev_app.sh is for macOS and Linux')


def _run(tmp_path: pathlib.Path, target_dir: str | None) -> subprocess.CompletedProcess[str]:
    python = tmp_path / 'python'
    python.write_text(f'#!/bin/sh\necho "{REACHED}" >&2\nexit 1\n')
    python.chmod(0o755)
    env = dict(os.environ, HERTZFORGE_DEV_PYTHON=str(python))
    env.pop('CARGO_TARGET_DIR', None)
    if target_dir is not None:
        env['CARGO_TARGET_DIR'] = target_dir
    return subprocess.run(
        ['bash', str(SCRIPT)], check=False, env=env, capture_output=True, text=True, timeout=30
    )


@pytest.mark.parametrize('target_dir', ['/builds/sds', '/builds/target.noindex/sds', '/builds/targets'])
def test_a_build_folder_not_named_target_is_refused_before_anything_runs(tmp_path, target_dir):
    run = _run(tmp_path, target_dir)
    assert run.returncode == 1
    assert f'CARGO_TARGET_DIR is {target_dir}' in run.stderr
    assert f'use {target_dir}/target' in run.stderr
    assert REACHED not in run.stderr


@pytest.mark.parametrize('target_dir', [None, '/builds/sds/target', '/builds/sds/target/'])
def test_an_unset_folder_or_one_named_target_goes_on_to_the_python_check(tmp_path, target_dir):
    run = _run(tmp_path, target_dir)
    assert REACHED in run.stderr
    assert 'CARGO_TARGET_DIR is' not in run.stderr
