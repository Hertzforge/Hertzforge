"""The systems and Python versions each test job of the CI workflow runs on,
less the ones that already passed on the same code in the merge queue.

    python3 tools/ci_jobs.py >> "$GITHUB_OUTPUT"

A pull request leaves the merge queue when any job of its run fails or never
gets a runner, and goes back in for a whole new run. The hosted macOS runners
are few, so a run is often lost to one job that got none, and the next run
used to test again everything that had passed. When a queue run starts, a job
is left out if it passed in an earlier queue run on the same tree. The tree is
git's name for the content of every file, the workflow and this script
included, so a change to any file, on the pull request or on `main`, runs
everything again.

Three limits keep a pass worth relying on. It counts for a day, since the
dependencies are declared with no pin and a new release upstream is something
new to test. It counts only from the merge queue's own runs of this workflow.
And the newest verdict on a job is the one that counts, so a job that failed
since it passed runs again.

A job with nothing left has an empty list and is skipped, which `ci-ok` takes
as a pass. When the earlier runs cannot be read, every job runs.

The rule is `left`, which takes plain values and is tested without GitHub.
Written for the python3 every runner has: the standard library only.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable

WORKFLOW = '.github/workflows/ci.yml'
COUNTS_FOR = datetime.timedelta(days=1)

Entry = dict[str, str]
Jobs = dict[str, list[Entry]]


def _on(*systems: str) -> list[Entry]:
    return [{'os': system} for system in systems]


# A matrix entry's keys stay in this order: GitHub names the job after their
# values, `analysis (ubuntu-latest, 3.12)`, and `name` looks for that name.
EVERYWHERE: Jobs = {
    'package': [{'python-version': v} for v in ('3.12', '3.13', '3.14')],
    'analysis': [{'os': 'ubuntu-latest', 'python-version': '3.12'},
                 {'os': 'ubuntu-latest', 'python-version': '3.13'},
                 {'os': 'ubuntu-latest', 'python-version': '3.14'},
                 {'os': 'macos-latest', 'python-version': '3.13'},
                 {'os': 'windows-latest', 'python-version': '3.13'}],
    'shell': _on('ubuntu-latest', 'macos-latest', 'windows-latest'),
    'control': _on('ubuntu-latest', 'macos-latest', 'windows-latest'),
}

# A pull request runs on Linux and one Python (the head of the workflow says why).
PULL_REQUEST: Jobs = {
    'package': [{'python-version': '3.14'}],
    'analysis': [{'os': 'ubuntu-latest', 'python-version': '3.13'}],
    'shell': _on('ubuntu-latest'),
    'control': _on('ubuntu-latest'),
}


def name(job: str, entry: Entry) -> str:
    """What GitHub calls the job a matrix entry makes."""
    return f'{job} ({", ".join(entry.values())})'


def passed(verdicts: Iterable[tuple[str, str | None]]) -> set[str]:
    """The jobs whose newest verdict is a pass, from (name, conclusion) pairs,
    newest first. A job still running, cancelled, skipped or never given a
    runner has no verdict."""
    newest: dict[str, str] = {}
    for job, conclusion in verdicts:
        if conclusion in ('success', 'failure', 'timed_out'):
            newest.setdefault(job, conclusion)
    return {job for job, conclusion in newest.items() if conclusion == 'success'}


def left(jobs: Jobs, done: set[str]) -> Jobs:
    """`jobs` without the entries whose job is in `done`."""
    return {job: [e for e in entries if name(job, e) not in done]
            for job, entries in jobs.items()}


def verdicts_on(tree: str, repository: str, now: datetime.datetime,
                ask: Callable[[str], dict]) -> list[tuple[str, str | None]]:
    """(name, conclusion) of every job the merge queue ran on `tree` within
    `COUNTS_FOR` of `now`, the newest run first."""
    actions = f'repos/{repository}/actions'
    since = (now - COUNTS_FOR).strftime('%Y-%m-%dT%H:%M:%SZ')
    runs = ask(f'{actions}/runs?event=merge_group&created=%3E%3D{since}&per_page=100')
    same = [r for r in runs['workflow_runs']
            if r['path'] == WORKFLOW and r['event'] == 'merge_group'
            and r['created_at'] >= since and r['head_commit']['tree_id'] == tree]
    same.sort(key=lambda r: r['created_at'], reverse=True)
    return [(j['name'], j['conclusion']) for r in same
            for j in ask(f'{actions}/runs/{r["id"]}/jobs?per_page=100')['jobs']]


def _gh(path: str) -> dict:
    return json.loads(subprocess.run(['gh', 'api', path], capture_output=True, text=True,
                                     check=True, timeout=60).stdout)


def main(ask: Callable[[str], dict] = _gh) -> int:
    event = os.environ['GITHUB_EVENT_NAME']
    jobs = PULL_REQUEST if event == 'pull_request' else EVERYWHERE
    done: set[str] = set()
    if event == 'merge_group':
        tree = subprocess.run(['git', 'rev-parse', 'HEAD^{tree}'], capture_output=True,
                              text=True, check=True).stdout.strip()
        now = datetime.datetime.now(datetime.UTC)
        try:
            done = passed(verdicts_on(tree, os.environ['GITHUB_REPOSITORY'], now, ask))
        except Exception as e:  # noqa: BLE001  whatever went wrong, everything is tested
            print(f'::warning::The earlier queue runs could not be read, so every job runs: {e}',
                  file=sys.stderr)
    for job, entries in left(jobs, done).items():
        print(f'{job}={json.dumps(entries)}')
    for job in sorted(done & {name(job, e) for job, entries in jobs.items() for e in entries}):
        print(f'{job} is left out: it passed on this code already', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
