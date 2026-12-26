"""The public tree's own checks, run on every pull request.

1. **Unaffiliated.** No employer, client, laboratory or partner is named in
   any tracked file. The names are held as truncated SHA-256 hashes of the
   normalized phrase (lower case, punctuation as spaces), so the list that
   keeps them out does not publish them. Every one-, two- and three-word
   run of every line is hashed and looked up. A third-party license
   notice that must be redistributed word for word is listed in
   NOTICES and not read. An address that cannot be written without an
   organization's name, such as a dependency's repository, is listed in
   REFERENCES, as a hash of the exact address; it is taken out of its line
   and the rest of the line is read as usual. One name, listed in CREDITED,
   may stand in the credit files (CREDIT_FILES) as the source of a credited
   concept, on a line with no hardware word (HARDWARE_WORDS).
2. **Every Python file checked.** Every tracked Python file is in a scope of
   `check_licenses.SCOPES`, so `check_licenses.py`, run in each scope's
   installed environment, checks its imports and every package installed
   for it. That check refuses GPL packages by their license metadata.
3. **Permissive npm licenses.** Every package in every tracked npm
   lockfile (the shell's, and any tool's) carries a license on the
   allowlist, read as an SPDX expression by `check_licenses.parse`, with
   its parentheses and precedence: an `OR` needs one allowed side, an
   `AND` needs all of them. LGPL is not on this list: the shell bundles
   its packages rather than loading them as separate libraries.
4. **No path of one person's.** No tracked file names a path under a
   person's home folder. An example uses one of the made-up names in
   EXAMPLE_HOMES, or a folder of IN_ANY_HOME. A checkout may hold more
   patterns to look for in EXTRA_PATTERNS, an optional file git does not
   track: one regular expression a line, `#` for a comment. Without it
   only the patterns here are looked for.

    python tools/check_tree.py                # exit 0 clean, 1 with findings
    python tools/check_tree.py --hash "a name"  # the line to add to NAMES
    python tools/check_tree.py --hash-reference "an address"  # for REFERENCES

Rust crate licenses, bans and sources are checked by cargo-deny
(`cargo deny check`, configured in deny.toml).
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence

import check_licenses

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Hashes of the names the tree must never contain (see the docstring).
#: Add one with `python tools/check_tree.py --hash "the name"`.
NAMES = frozenset({
    '4a654a97330bd592', 'd6c6d1247e12746b', 'e07681543d5c76d6', 'e2a3af9c1d2aa535',
    'bd3b238df5c6bcde', '2d52485274940e77', 'bef51514796755a0', 'd9a88fab7e0b2a48',
    'd603337bb0e81eb6', 'b9dc4892374c9d9f', '846be5fc541c5039', '49e172a78edef3db',
    '8b53b6c84bab7387', '31175d1308492e88', '9c9af8df9f2079ba', '63f87d6c2ab47659',
    '70cabe495f52902c', '78de28dddab5e164', '80cdad1dcf688de4', '1d7cc59f0ff10ab7',
    'ced8f61cd041bb50', '5e4f06885c0ac383', '436f604f3bb414c1', 'e78bdebae031095b',
    '05f6ecf01ac4ebec', 'cb5c36fe59056a6a', '799dda30b3121bbf', 'b426df21b43a09fa',
    '16f45b99abfda636', 'a4074992974e30ed', '4db54b27d524b4a1', '1916eb4a702ef0dd',
    '5bd79a8938028958', '3e4d26effdc5f34d', 'fce9f2383131cd07',
})

#: The credit places (paths from the root): where the source of a borrowed
#: concept is credited, as thanks and provenance, never as an affiliation.
CREDIT_FILES = frozenset({'ACKNOWLEDGMENTS.md', 'site/public/credits.html'})

#: Names in NAMES that a credit place may hold, as a source credit only: one
#: laboratory, credited as the author of the documentation whose concepts are
#: credited. Anywhere else it is blocked as before.
CREDITED = frozenset({'4a654a97330bd592'})

#: A credit line that also speaks of hardware would read as a hardware or
#: affiliation claim, so a credited name on such a line is still blocked.
HARDWARE_WORDS = frozenset({
    'hardware', 'backend', 'backends', 'station', 'stations', 'chassis', 'driver', 'drivers',
    'frontend', 'frontends', 'daq', 'controls', 'controlling', 'drives', 'driving',
})

#: Licenses a shipped or build-time npm package may carry.
ALLOWED_LICENSES = frozenset({
    'MIT', 'ISC', 'BSD-2-Clause', 'BSD-3-Clause', 'Apache-2.0', '0BSD', 'Zlib',
    'OFL-1.1', 'CC0-1.0', 'Unlicense', 'BlueOak-1.0.0', 'Python-2.0', 'CC-BY-4.0',
})

#: Lockfiles name third-party packages, not this project's words.
SKIPPED = frozenset({'package-lock.json', 'uv.lock', 'Cargo.lock'})

#: Third-party license notices the name check does not read, by path from
#: the root. Each is a license whose terms require its copyright line to
#: travel with the files it covers, so it cannot be reworded.
NOTICES = frozenset({
    # BSD-3-Clause, for the ESCDF specification files the reader parses
    'src/hertzforge/io/escdf_specifications/LICENSE',
})

#: Addresses that must name an organization because the name is part of
#: where the thing is, as `reference_hash` of the exact address. Add one
#: with `python tools/check_tree.py --hash-reference "the address"`.
REFERENCES = frozenset({
    # the ESCDF reference implementation, installed in the package job
    '542bd16b80f0fd98',
})

_WORD = re.compile(r'[a-z0-9]+')

#: an address in a line: a scheme, `://`, and everything to the next space,
#: quote or bracket. The scheme is at most 32 characters: unbounded, the search
#: takes time in the square of a line's length on a long run of scheme
#: characters with no `://` (a data URI in a one-file page), hours on one line.
_ADDRESS = re.compile(r'[a-z][a-z0-9+.-]{0,31}://[^\s\'"<>()\[\]]+', re.IGNORECASE)


#: The made-up people whose home folders the examples and tests use.
EXAMPLE_HOMES = ('someone', 'operator', 'op', 'me', 'user', 'runner')

#: What is written after `~/` in any home folder: the platform's and the
#: tools' own folders, this program's data folder, and the examples' builds.
IN_ANY_HOME = ('.cargo', '.config', '.local', '.tauri', 'Applications', 'Hertzforge_Data',
               'Library', 'Models', 'builds')

#: a path under anybody else's home folder
_HOME = re.compile(r'(?:/Users|/home|[A-Za-z]:\\+Users)[/\\]+(?!(?:'
                   + '|'.join(EXAMPLE_HOMES) + r')\b)[A-Za-z0-9_]'
                   r'|(?<![\w~])~/(?!(?:' + '|'.join(map(re.escape, IN_ANY_HOME))
                   + r')/)[\w.-]+/[\w.-]')

#: More patterns to look for, on the machine that has this file (see the
#: docstring). It is optional, and .gitignore names it.
EXTRA_PATTERNS = 'tools/extra_patterns.txt'


def phrase_hash(text: str) -> str:
    """The hash a name is stored and looked up under."""
    normalized = ' '.join(_WORD.findall(text.lower()))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:16]


def reference_hash(address: str) -> str:
    """The hash an exact address is listed under in REFERENCES."""
    return hashlib.sha256(address.encode('utf-8')).hexdigest()[:16]


def without_references(line: str, references: frozenset[str] = REFERENCES) -> str:
    """`line` with every address listed in `references` taken out."""
    return _ADDRESS.sub(
        lambda match: '' if reference_hash(match.group(0)) in references
        else match.group(0), line)


def tracked_files(root: pathlib.Path = ROOT) -> list[pathlib.Path]:
    """Every file git tracks that is still on disk, as paths under `root`.
    A file deleted but not yet committed is still in git's index; it is
    skipped, since the check reads the tree as it stands."""
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=root, check=True,
                         capture_output=True).stdout
    paths = (root / name for name in out.decode('utf-8').split('\0') if name)
    return [path for path in paths if path.exists()]


def _text(path: pathlib.Path) -> str | None:
    """The file as text, or None for a binary file."""
    data = path.read_bytes()
    if b'\0' in data[:8192]:
        return None
    return data.decode('utf-8', errors='replace')


def check_names(files: Iterable[pathlib.Path], root: pathlib.Path = ROOT,
                names: frozenset[str] = NAMES,
                notices: frozenset[str] = NOTICES,
                references: frozenset[str] = REFERENCES,
                credited: frozenset[str] = CREDITED,
                credit_files: frozenset[str] = CREDIT_FILES) -> list[str]:
    """Every line where a run of one to three words hashes to a listed name,
    once the listed references are taken out of it. The finding gives the
    place, never the word. In a credit file (`credit_files`), a name in
    `credited` is allowed on a line with no hardware word; every other listed
    name is blocked there as anywhere."""
    found = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if path.name in SKIPPED or rel in notices:
            continue
        text = _text(path)
        if text is None:
            continue
        credit = rel in credit_files
        # the path itself is part of the tree too
        lines = [str(path.relative_to(root)), *text.splitlines()]
        for number, line in enumerate(lines):
            words = _WORD.findall(without_references(line, references).lower())
            runs = (' '.join(words[i:i + size]) for size in (1, 2, 3)
                    for i in range(len(words) - size + 1))
            hits = {phrase_hash(run) for run in runs} & names
            if credit and number > 0 and not HARDWARE_WORDS.intersection(words):
                hits -= credited
            if hits:
                where = 'its path' if number == 0 else f'line {number}'
                found.append(f'{path.relative_to(root)}: {where} names a listed '
                             'organization')
    return found


def extra_patterns(root: pathlib.Path = ROOT) -> list[re.Pattern[str]]:
    """The patterns of EXTRA_PATTERNS, or none where a checkout has no such file."""
    path = root / EXTRA_PATTERNS
    if not path.is_file():
        return []
    lines = (line.strip() for line in path.read_text(encoding='utf-8').splitlines())
    return [re.compile(line) for line in lines if line and not line.startswith('#')]


def check_paths(files: Iterable[pathlib.Path], root: pathlib.Path = ROOT) -> list[str]:
    """Every line that names a path under a person's home folder, or has a
    pattern of EXTRA_PATTERNS. A finding gives the place, never the text."""
    looked_for = [(_HOME, "names a path under a person's home folder")] + [
        (pattern, f'has a pattern of {EXTRA_PATTERNS}') for pattern in extra_patterns(root)]
    found = []
    for path in files:
        if path.name in SKIPPED:
            continue
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate((_text(path) or '').splitlines(), start=1):
            found += [f'{rel}: line {number} {what}' for pattern, what in looked_for
                      if pattern.search(line)]
    return found


def check_npm_licenses(lockfile: pathlib.Path, root: pathlib.Path = ROOT) -> list[str]:
    """Every package in an npm lockfile whose license is missing or not allowed."""
    packages = json.loads(lockfile.read_text(encoding='utf-8')).get('packages', {})
    found = []
    for key, package in packages.items():
        if not key:
            continue
        name = key.split('node_modules/')[-1]
        license_ = package.get('license')
        if check_licenses.judge_text(license_, ALLOWED_LICENSES) != check_licenses.ALLOWED:
            found.append(f'{lockfile.relative_to(root)}: {name} is licensed '
                         f'{license_ or "with no license stated"}, which is not '
                         'on the allowlist')
    return found


def main(argv: Sequence[str] = (), root: pathlib.Path = ROOT) -> int:
    if len(argv) == 2 and argv[0] == '--hash':
        print(f"    '{phrase_hash(argv[1])}',")
        return 0
    if len(argv) == 2 and argv[0] == '--hash-reference':
        print(f"    '{reference_hash(argv[1])}',")
        return 0
    files = tracked_files(root)
    # every npm lockfile in the tree, the shell's and any tool's
    lockfiles = [path for path in files if path.name == 'package-lock.json']
    findings = (check_names(files, root) + check_paths(files, root)
                + check_licenses.check_scopes([f for f in files if f.suffix == '.py'], root))
    for lockfile in lockfiles:
        findings += check_npm_licenses(lockfile, root)
    for finding in findings:
        print(finding)
    print(f'check_tree: {len(files)} tracked files, {len(lockfiles)} npm lockfiles, '
          f'{len(findings)} findings')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
