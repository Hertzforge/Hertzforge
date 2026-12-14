"""The rule that lets CI leave the Rust jobs' steps out: which changes reach
Rust, and the scan that holds the Rust sources to it. A check that cannot
fail proves nothing, so each case that must run Rust sits beside one that
must not."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import ci_paths


@pytest.mark.parametrize('path', [
    'src/hertzforge/project.py',
    'src/hertzforge/report/viewer.html',
    'tests/service/test_show.py',
    'ui/src/lib/viz/coherenceMap.ts',
    'ui/package.json',
    'docs/guide.md',
    'site/index.html',
    'README.md',
    'pyproject.toml',
])
def test_a_change_rust_does_not_read_leaves_rust_out(path):
    assert not ci_paths.reaches_rust(path)
    assert not ci_paths.needs_rust([path, 'docs/other.md'])


@pytest.mark.parametrize('path', [
    'crates/hertzforge-dsp/src/lib.rs',
    'modules/random/Cargo.toml',
    'laws/pi/src/lib.rs',
    'abi/control-law.h',
    'wit/control-law/law.wit',
    'schema/protocol.schema.json',
    'schema/PROTOCOL.md',
    'schema/golden/request_sine_configure.json',
    'testdata/mimo_reference/three_channel/x.bin',
    'tests/data/modal_test_windows.json',
    'ui/src-tauri/src/main.rs',
    'ui/Cargo.toml',
    'ui/src-tauri/Cargo.toml',
    'Cargo.lock',
    'Cargo.toml',
    'rust-toolchain.toml',
    'deny.toml',
    'scripts/rust_tests.sh',
    'scripts/build_laws.sh',
    '.github/workflows/ci.yml',
    'tools/ci_paths.py',
    'desktop/src/main.rs',
    'docs-extra/notes.md',
    'crates/hertzforge-dsp/README.md',
    'newfolder/anything',
])
def test_a_change_rust_may_read_runs_rust(path):
    assert ci_paths.reaches_rust(path)
    assert ci_paths.needs_rust(['src/hertzforge/project.py', path])


def test_every_path_the_rule_says_rust_reads_is_in_the_tree():
    # A listed folder that is gone says nothing about what Rust reads now.
    for prefix in ci_paths.READ_BY_RUST:
        assert (ci_paths.ROOT / prefix).is_dir(), prefix


def test_no_changes_at_all_runs_rust():
    assert ci_paths.needs_rust([])


def test_no_rust_source_in_the_tree_reads_a_path_the_rule_skips():
    assert ci_paths.stray_reads() == []


@pytest.mark.parametrize('line, found', [
    ('include_str!("../../../docs/drive-path.md")', ['docs/drive-path.md']),
    ('PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../src/hertzforge/x.py")',
     ['src/hertzforge/x.py']),
    ('PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/data/w.json")', []),
    ('PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden")', []),
])
def test_the_scan_finds_a_rust_source_that_reads_a_skipped_path(tmp_path, line, found):
    crate = tmp_path / 'crates' / 'demo'
    (crate / 'src').mkdir(parents=True)
    (crate / 'Cargo.toml').write_text('[package]\nname = "demo"\n')
    (crate / 'src' / 'lib.rs').write_text(f'fn f() {{ let _ = {line}; }}\n')
    for name in ('docs', 'src/hertzforge', 'tests/data', 'schema'):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    got = [entry.rsplit(': ', 1)[1] for entry in ci_paths.stray_reads(tmp_path)]
    assert got == found


def test_the_command_reads_the_diff_between_two_commits(tmp_path):
    def git(*args):
        return subprocess.run(['git', *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()
    git('init', '-q')
    git('config', 'user.email', 'ci@example.invalid')
    git('config', 'user.name', 'ci')
    (tmp_path / 'README.md').write_text('a\n')
    git('add', '.')
    git('commit', '-qm', 'one')
    base = git('rev-parse', 'HEAD')
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs' / 'guide.md').write_text('b\n')
    git('add', '.')
    git('commit', '-qm', 'two')
    docs = git('rev-parse', 'HEAD')
    (tmp_path / 'Cargo.lock').write_text('c\n')
    git('add', '.')
    git('commit', '-qm', 'three')
    lock = git('rev-parse', 'HEAD')
    assert ci_paths.changed(base, docs, tmp_path) == ['docs/guide.md']
    assert not ci_paths.needs_rust(ci_paths.changed(base, docs, tmp_path))
    assert ci_paths.needs_rust(ci_paths.changed(docs, lock, tmp_path))
