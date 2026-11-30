"""Remove the Rust workspace's own build products from target/, leaving its
dependencies', before CI saves target/ for the next run.

A fresh checkout gives every source file a new modification time, so cargo
rebuilds every workspace crate whatever target/ holds; only the dependencies
built from the registry are reused. The workspace's products (its libraries,
test binaries, build-script output and fingerprints) are most of target/'s
size, and keeping them would put the three platforms' saved builds past the
repository's cache allowance.

    python3 tools/prune_target.py [TARGET]       TARGET defaults to target

Both of cargo's layouts are handled: products under deps/ and build/<name>-<hash>,
and the per-package build/<name>/ folders. Written for the python3 every
runner has: the standard library only.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable

ROOT = pathlib.Path(__file__).resolve().parent.parent

_HASH = re.compile(r'-[0-9a-f]{16}(?:\..*)?$')


def workspace_names(root: pathlib.Path = ROOT) -> tuple[set[str], set[str]]:
    """The workspace's package names and its target names (crate names, with
    underscores), from cargo metadata."""
    out = subprocess.run(
        ['cargo', 'metadata', '--no-deps', '--format-version', '1', '--locked'],
        cwd=root, capture_output=True, text=True, check=True).stdout
    return names(json.loads(out))


def names(metadata: dict) -> tuple[set[str], set[str]]:
    """Package and crate names from `cargo metadata --no-deps` output."""
    packages, crates = set(), set()
    for package in metadata['packages']:
        packages.add(package['name'])
        crates.add(package['name'].replace('-', '_'))
        crates.update(target['name'].replace('-', '_') for target in package['targets'])
    return packages, crates


def _crate(name: str) -> str:
    """A product's crate name, underscored: libfoo_bar-0123456789abcdef.rlib
    and foo-bar.exe are both foo_bar."""
    stem = _HASH.sub('', name)
    stem = stem.removeprefix('lib')
    return stem.replace('-', '_')


def profiles(target: pathlib.Path) -> list[pathlib.Path]:
    """The profile folders: target/<profile> and target/<triple>/<profile>,
    each one that holds a deps/, build/ or .fingerprint/ folder."""
    marks = ('deps', 'build', '.fingerprint')
    found = []
    for one in sorted(target.iterdir()) if target.is_dir() else []:
        if not one.is_dir():
            continue
        if any((one / mark).is_dir() for mark in marks):
            found.append(one)
        else:
            found.extend(two for two in sorted(one.iterdir())
                         if two.is_dir() and any((two / mark).is_dir() for mark in marks))
    return found


def prune(target: pathlib.Path, packages: Iterable[str], crates: Iterable[str]) -> list[str]:
    """Remove the workspace's products under `target`; returns what was
    removed, relative to `target`."""
    packages, crates = set(packages), set(crates)
    removed = []

    def drop(path: pathlib.Path) -> None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path.relative_to(target).as_posix())

    for profile in profiles(target):
        for gone in ('incremental', 'examples'):
            if (profile / gone).exists():
                drop(profile / gone)
        for folder in ('build', '.fingerprint'):
            for entry in sorted((profile / folder).iterdir()) if (profile / folder).is_dir() else []:
                name = _HASH.sub('', entry.name)
                if entry.name in packages or name in packages:
                    drop(entry)
        if (profile / 'deps').is_dir():
            for entry in sorted((profile / 'deps').iterdir()):
                if _crate(entry.name) in crates:
                    drop(entry)
        for entry in sorted(profile.iterdir()):
            if entry.is_file() and _crate(entry.name.split('.')[0]) in crates:
                drop(entry)
    return removed


def main(argv: list[str]) -> int:
    target = pathlib.Path(argv[0]) if argv else ROOT / 'target'
    packages, crates = workspace_names()
    removed = prune(target, packages, crates)
    print(f'prune_target: removed {len(removed)} of the workspace\'s products from {target}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
