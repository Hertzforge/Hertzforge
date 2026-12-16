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


CARGO_RAN = 'dev_app test: cargo was run'


def _run_past_python(tmp_path: pathlib.Path, control_mtime: float | None) -> subprocess.CompletedProcess[str]:
    """The script with a Python that imports hertzforge from this checkout, and stand-ins for
    cargo, npm and npx that say they ran and fail, so the run ends at the first of them."""
    root = SCRIPT.parents[1]
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    python = bin_dir / 'python'
    python.write_text(
        '#!/bin/sh\n'
        f'case "$*" in *sys.executable*) echo "{python}";; *) echo "{root}/src";; esac\n'
    )
    (bin_dir / 'cargo').write_text(f'#!/bin/sh\necho "{CARGO_RAN}"\nexit 1\n')
    for tool in ('npm', 'npx'):
        (bin_dir / tool).write_text('#!/bin/sh\nexit 1\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    target = tmp_path / 'target'
    if control_mtime is not None:
        control = target / 'release' / 'sds-control'
        control.parent.mkdir(parents=True)
        control.write_text('#!/bin/sh\n')
        control.chmod(0o755)
        os.utime(control, (control_mtime, control_mtime))
    env = dict(os.environ, HERTZFORGE_DEV_PYTHON=str(python), CARGO_TARGET_DIR=str(target))
    env['PATH'] = f'{bin_dir}{os.pathsep}{env["PATH"]}'
    return subprocess.run(
        ['bash', str(SCRIPT)], check=False, env=env, capture_output=True, text=True, timeout=120
    )


def test_a_control_service_newer_than_every_rust_input_is_not_rebuilt(tmp_path):
    """A rewritten .git/index rebuilds the build stamp and everything above it, a minute of
    release build with no source changed; the launcher does not ask cargo when nothing the
    build reads is newer than the binary."""
    run = _run_past_python(tmp_path, control_mtime=os.path.getmtime(SCRIPT) + 10 * 365 * 86400)
    assert 'the control service, unchanged since it was built' in run.stdout
    assert CARGO_RAN not in run.stdout


@pytest.mark.parametrize('control_mtime', [0.0, None], ids=['older than the sources', 'not built'])
def test_a_control_service_older_than_its_sources_or_missing_is_built(tmp_path, control_mtime):
    run = _run_past_python(tmp_path, control_mtime)
    assert CARGO_RAN in run.stdout
    assert 'unchanged since it was built' not in run.stdout


NPM_RAN = 'dev_app test: npm ran with'


def _run_in_tree(tmp_path: pathlib.Path, icons_newer: bool | None) -> subprocess.CompletedProcess[str]:
    """The script copied into a tree of its own, so the icons it judges are the test's: a
    picture, icons made before or after it (or none), and a control service newer than
    every input, so the run goes on to the icons and stops at the first npm."""
    root = tmp_path / 'tree'
    (root / 'scripts').mkdir(parents=True)
    script = root / 'scripts' / 'dev_app.sh'
    script.write_text(SCRIPT.read_text())
    for folder in ('src', 'ui/node_modules', 'desktop/node_modules', 'desktop/icons'):
        (root / folder).mkdir(parents=True)
    picture = root / 'desktop' / 'icon.png'
    picture.write_bytes(b'')
    os.utime(picture, (1_000_000_000, 1_000_000_000))
    if icons_newer is not None:
        icons = root / 'desktop' / 'icons' / 'icon.icns'
        icons.write_bytes(b'')
        made = 1_000_000_000 + (1000 if icons_newer else -1000)
        os.utime(icons, (made, made))
    control = root / 'target' / 'release' / 'sds-control'
    control.parent.mkdir(parents=True)
    control.write_text('#!/bin/sh\n')
    control.chmod(0o755)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    python = bin_dir / 'python'
    python.write_text(
        '#!/bin/sh\n'
        f'case "$*" in *sys.executable*) echo "{python}";; *) echo "{root}/src";; esac\n'
    )
    (bin_dir / 'npm').write_text(f'#!/bin/sh\necho "{NPM_RAN} $*" >&2\nexit 1\n')
    (bin_dir / 'npx').write_text('#!/bin/sh\nexit 1\n')
    (bin_dir / 'nc').write_text('#!/bin/sh\nexit 1\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = dict(os.environ, HERTZFORGE_DEV_PYTHON=str(python))
    env.pop('CARGO_TARGET_DIR', None)
    env['PATH'] = f'{bin_dir}{os.pathsep}{env["PATH"]}'
    return subprocess.run(
        ['bash', str(script)], check=False, env=env, capture_output=True, text=True, timeout=60
    )


@pytest.mark.parametrize('icons_newer', [False, None], ids=['older than the picture', 'not made'])
def test_icons_older_than_their_picture_or_missing_are_made_again(tmp_path, icons_newer):
    """The app's icons are made from desktop/icon.png; a checkout that brings a new picture
    keeps the old icons unless the launcher compares their times."""
    run = _run_in_tree(tmp_path, icons_newer)
    assert f'{NPM_RAN} --prefix desktop run icons' in run.stdout + run.stderr


def test_icons_newer_than_their_picture_are_kept(tmp_path):
    run = _run_in_tree(tmp_path, icons_newer=True)
    out = run.stdout + run.stderr
    assert 'run icons' not in out
    assert f'{NPM_RAN} --prefix ui run dev' in out
