"""Whether the commit a workflow run is on gets released, and under which tag.

    python3 tools/release_decision.py >> "$GITHUB_OUTPUT"

A release is asked for by merging a version: when a commit lands on `main`
whose version (`pyproject.toml`) has no `v<version>` tag yet, the tag workflow
(`.github/workflows/tag.yml`) makes that tag on the commit and starts the build
that publishes the apps and the package. A commit that leaves the version alone
releases nothing, since its version has its tag already.

The rule is `decide`, which takes plain values and touches nothing, so it is
tested without GitHub. `main` reads the version from the checkout, the tags from
`origin` and the rest from the environment a workflow run sets, prints the
workflow's outputs (`release`, `version`, `tag`) and says the reason on standard
error and in the run's summary. It exits 1 on a version it refuses, so a version
that can never be released shows as a failed run and not as a release that
quietly never comes.

What makes a version releasable at all is `refusal`, the one copy of the rule:
`scripts/bump_version.py` calls it, and `scripts/release.sh` calls it through
`python3 tools/release_decision.py --version-rule X.Y.Z [NEWEST]`, so a version
the tag workflow would refuse is refused before its pull request is opened.

Written for the python3 every runner has: the standard library only.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from typing import NamedTuple

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The one repository that releases. A fork that follows main runs the same
# workflow, and must not tag and build a release of its own.
UPSTREAM = 'Hertzforge/Hertzforge'
BRANCH = 'refs/heads/main'

# No leading zeros: 0.01.3 and 0.1.3 would be one version under two tags.
_NUMBER = r'(0|[1-9]\d*)'
_VERSION = re.compile(rf'{_NUMBER}\.{_NUMBER}\.{_NUMBER}')


class Decision(NamedTuple):
    release: bool
    tag: str          # the tag to make, '' when nothing is released
    reason: str
    refused: bool     # the version can never be released as it stands


def numbers(version: str) -> tuple[int, int, int] | None:
    """`X.Y.Z` as three integers, or None for anything else."""
    found = _VERSION.fullmatch(version)
    return None if found is None else tuple(int(n) for n in found.groups())


def refusal(version: str, newest: str | None = None) -> str | None:
    """Why `version` cannot be released after `newest`, the newest release, or
    None when it can. A version is three numbers with no leading zeros, and only
    goes up."""
    wanted = numbers(version)
    if wanted is None:
        return f'the version {version!r} is not X.Y.Z (three numbers, no leading zeros)'
    if newest is not None and wanted <= numbers(newest):
        return f'{version} is not after {newest}: a version only goes up'
    return None


def decide(version: str, tags: Iterable[str], *, ref: str = BRANCH,
           repository: str = UPSTREAM) -> Decision:
    """What a run on `ref` of `repository` does with `version`, given the
    names of the tags that exist.

    Only `main` of the upstream repository releases. There, a version whose
    `v<version>` tag exists is released already. One that has no tag is
    released when it is `X.Y.Z` and after every released version; anything
    else is refused, because a tag cannot be moved or taken back.
    """
    if repository != UPSTREAM:
        return Decision(False, '', f'{repository} is not {UPSTREAM}: nothing is released from a '
                                   'fork', False)
    if ref != BRANCH:
        return Decision(False, '', f'{ref} is not {BRANCH}: only main is released', False)
    why = refusal(version)
    if why is not None:
        return Decision(False, '', f'pyproject.toml: {why}, so it has no tag to be released under',
                        True)
    tags = set(tags)
    tag = f'v{version}'
    if tag in tags:
        return Decision(False, '', f'{tag} exists: {version} is released already', False)
    released = [(n, t) for t in tags if t.startswith('v') and (n := numbers(t[1:])) is not None]
    if released:
        newest_tag = max(released)[1]
        why = refusal(version, newest_tag[1:])
        if why is not None:
            return Decision(False, '', f'{version} has no tag, and {why} ({newest_tag} is the '
                                       'newest release)', True)
    return Decision(True, tag, f'{version} has no tag yet: releasing it as {tag}', False)


def version_of(root: pathlib.Path = ROOT) -> str:
    """The version `pyproject.toml` states."""
    return tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))['project'][
        'version']


def tags_of(remote: str = 'origin', root: pathlib.Path = ROOT) -> list[str]:
    """The names of the tags on `remote`. A list that cannot be read stops the
    run: read as empty, it would say that nothing was ever released."""
    out = subprocess.run(['git', 'ls-remote', '--tags', '--refs', remote], cwd=root,
                         capture_output=True, text=True, check=True).stdout
    return [line.split('refs/tags/', 1)[1] for line in out.splitlines() if 'refs/tags/' in line]


def main(root: pathlib.Path = ROOT) -> int:
    env = os.environ
    version = version_of(root)
    decision = decide(version, tags_of(root=root), ref=env.get('GITHUB_REF', ''),
                      repository=env.get('GITHUB_REPOSITORY', ''))
    print(f'release={"true" if decision.release else "false"}')
    print(f'version={version if decision.release else ""}')
    print(f'tag={decision.tag}')
    print(decision.reason, file=sys.stderr)
    summary = env.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as out:
            out.write(decision.reason + '\n')
    return 1 if decision.refused else 0


def version_rule(version: str, newest: str | None = None) -> int:
    """`refusal` for a shell script: prints the reason and returns 1 when the
    version is refused, returns 0 and prints nothing when it is not."""
    why = refusal(version, newest)
    if why is not None:
        print(why)
    return 0 if why is None else 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--version-rule'] and len(sys.argv) in (3, 4):
        sys.exit(version_rule(*sys.argv[2:]))
    sys.exit(main())
