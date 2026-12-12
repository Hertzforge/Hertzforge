"""Whether a pull request's changes reach the Rust workspace, so CI can leave
the Rust jobs' steps out when they cannot.

The `control` and `deny` jobs take most of a CI run, and most pull requests
change only the Python package, its tests, the shell or the documentation,
none of which the Rust build or its tests read. Those jobs still start on
every pull request and report under their own names, so the required checks
are all there; their steps run only when this script says the changes reach
Rust. Every push to main, every merge-queue run, the weekly run and a run by
hand run everything.

The rule is written as the paths Rust does not read, not the ones it does:
a file nobody thought about (a new top-level folder, a script, the workflow
itself) runs the Rust jobs. The Rust tests read some files under the
skipped folders, and those are taken back out (`READ_BY_RUST`).
`stray_reads` finds a Rust source that names a path into a skipped folder,
and the tree job's tests hold the tree to it, so a Rust test that starts
reading one fails there until the path is listed here.

    python3 tools/ci_paths.py rust BASE HEAD    prints true or false

Written for the python3 every runner has: the standard library only.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Folders the Rust workspace's build and tests do not read.
NOT_READ_BY_RUST = ('src/hertzforge/', 'tests/', 'ui/', 'docs/', 'site/', 'skills/')

# Files at the top of the tree the Rust workspace does not read.
NOT_READ_BY_RUST_FILES = ('pyproject.toml',)

# Paths under those folders that Rust does read: tests/data holds a modal
# test's windows the modal test crate is checked against.
READ_BY_RUST = ('tests/data/',)

# Kinds of file under ui/ that Rust reads: the sim-leak lint in hertzforge-hal-sim
# (tests/no_sim_leak.rs) walks ui/ for Cargo.toml manifests and ui/src-tauri/src
# for Rust sources. The shell has neither today, and one added would be read.
UI_READ_BY_RUST = ('.rs', '/Cargo.toml')

RUST_SOURCES = ('crates', 'modules', 'abi', 'laws')

# A string literal that climbs out of its crate: "../../schema/golden".
_CLIMB = re.compile(r'"((?:\.\./)+)([^"]+)"')


def reaches_rust(path: str) -> bool:
    """Whether a change to `path` (relative to the tree, with forward
    slashes) can change what the Rust build or its tests do."""
    if path.startswith(READ_BY_RUST):
        return True
    if path.startswith('ui/') and path.endswith(UI_READ_BY_RUST):
        return True
    if path.startswith(NOT_READ_BY_RUST) or path in NOT_READ_BY_RUST_FILES:
        return False
    # a Markdown file at the top of the tree: README.md, CONTRIBUTING.md
    return '/' in path or not path.endswith('.md')


def needs_rust(paths: Iterable[str]) -> bool:
    """Whether any of `paths` reaches Rust. No paths at all is read as
    "unknown", and runs Rust."""
    paths = list(paths)
    return not paths or any(reaches_rust(p) for p in paths)


def changed(base: str, head: str, root: pathlib.Path = ROOT) -> list[str]:
    """The paths that differ between two commits, renames as both names."""
    out = subprocess.run(
        ['git', 'diff', '--name-only', '--no-renames', base, head],
        cwd=root, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def stray_reads(root: pathlib.Path = ROOT) -> list[str]:
    """Rust sources that name a path into a folder `reaches_rust` skips, as
    "file:line: path" lines. A path is resolved from the file's own folder."""
    found = []
    for top in RUST_SOURCES:
        for source in sorted((root / top).rglob('*.rs')):
            if 'target' in source.relative_to(root).parts:
                continue
            text = source.read_text(encoding='utf-8', errors='replace')
            for number, line in enumerate(text.splitlines(), 1):
                for climb, rest in _CLIMB.findall(line):
                    # From the file's folder and from its crate's: a
                    # CARGO_MANIFEST_DIR path and an include_str! path
                    # climb from different places.
                    for start in _starts(source, root):
                        target = (start / (climb + rest)).resolve()
                        try:
                            rel = target.relative_to(root.resolve()).as_posix()
                        except ValueError:
                            continue
                        if not reaches_rust(rel):
                            found.append(f'{source.relative_to(root)}:{number}: {rel}')
    return sorted(set(found))


def _starts(source: pathlib.Path, root: pathlib.Path) -> list[pathlib.Path]:
    """The folders a relative path in `source` may be read from: its own and
    the nearest one above it with a Cargo.toml."""
    starts = [source.parent]
    folder = source.parent
    while folder != root and folder != folder.parent:
        if (folder / 'Cargo.toml').exists():
            starts.append(folder)
            break
        folder = folder.parent
    return starts


def main(argv: Sequence[str]) -> int:
    if len(argv) != 3 or argv[0] != 'rust':
        print('usage: ci_paths.py rust BASE HEAD', file=sys.stderr)
        return 2
    paths = changed(argv[1], argv[2])
    print('true' if needs_rust(paths) else 'false')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
