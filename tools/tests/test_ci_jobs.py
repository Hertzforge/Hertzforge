"""Which systems the CI workflow's test jobs run on, and which are left out in
the merge queue because they passed on the same code already."""

from __future__ import annotations

import datetime
import json
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))

import ci_jobs

NOW = datetime.datetime(2026, 12, 29, 12, 0, tzinfo=datetime.UTC)
TREE = 'a' * 40

# The names GitHub gave the test jobs of a queue run.
NAMED = {'package (3.12)', 'package (3.13)', 'package (3.14)',
         'analysis (ubuntu-latest, 3.12)', 'analysis (ubuntu-latest, 3.13)',
         'analysis (ubuntu-latest, 3.14)', 'analysis (macos-latest, 3.13)',
         'analysis (windows-latest, 3.13)',
         'shell (ubuntu-latest)', 'shell (macos-latest)', 'shell (windows-latest)',
         'control (ubuntu-latest)', 'control (macos-latest)', 'control (windows-latest)'}


def names(jobs):
    return {ci_jobs.name(job, e) for job, entries in jobs.items() for e in entries}


class GitHub:
    """Answers as the API does, from runs given as (hours ago, {job: conclusion})."""

    def __init__(self, *runs, **changed):
        self.runs, self.jobs = [], {}
        for i, (ago, jobs) in enumerate(runs):
            at = (NOW - datetime.timedelta(hours=ago)).strftime('%Y-%m-%dT%H:%M:%SZ')
            self.runs.append({'id': i, 'event': 'merge_group', 'path': ci_jobs.WORKFLOW,
                              'created_at': at, 'head_commit': {'tree_id': TREE}, **changed})
            self.jobs[i] = [{'name': n, 'conclusion': c} for n, c in jobs.items()]

    def __call__(self, path):
        asked = re.search(r'/runs/(\d+)/jobs', path)
        return {'jobs': self.jobs[int(asked[1])]} if asked else {'workflow_runs': self.runs}

    def left(self):
        done = ci_jobs.passed(ci_jobs.verdicts_on(TREE, 'o/r', NOW, self))
        return names(ci_jobs.left(ci_jobs.EVERYWHERE, done))


def test_the_jobs_are_named_as_github_names_them():
    assert names(ci_jobs.EVERYWHERE) == NAMED


def test_a_pull_request_runs_a_part_of_what_the_queue_runs():
    part = names(ci_jobs.PULL_REQUEST)
    assert part < NAMED and {n.split(' (')[0] for n in part} == set(ci_jobs.EVERYWHERE)


def test_a_job_that_passed_in_any_earlier_run_is_left_out_and_no_other():
    first = {'shell (macos-latest)': 'success', 'control (macos-latest)': 'cancelled'}
    second = {'shell (macos-latest)': 'cancelled', 'package (3.12)': 'success',
              'control (windows-latest)': 'failure', 'analysis (macos-latest, 3.13)': None,
              'package (3.13)': 'skipped', 'shell (windows-latest)': 'abandoned'}
    assert GitHub((3, first), (1, second)).left() == NAMED - {'shell (macos-latest)',
                                                             'package (3.12)'}


@pytest.mark.parametrize('bad', ['failure', 'timed_out'])
def test_the_newest_verdict_counts(bad):
    job = 'control (windows-latest)'
    assert job in GitHub((3, {job: 'success'}), (1, {job: bad})).left()
    assert job not in GitHub((1, {job: 'success'}), (3, {job: bad})).left()


def test_everything_passed_leaves_nothing():
    assert GitHub((1, dict.fromkeys(NAMED, 'success'))).left() == set()


@pytest.mark.parametrize('changed', [
    {'head_commit': {'tree_id': 'b' * 40}},          # other code
    {'event': 'pull_request'},                       # a run anyone can start
    {'path': '.github/workflows/another.yml'},       # another workflow's job of the same name
], ids=['tree', 'event', 'workflow'])
def test_a_pass_elsewhere_does_not_count(changed):
    assert GitHub((1, dict.fromkeys(NAMED, 'success')), **changed).left() == NAMED


def test_a_pass_counts_for_a_day():
    assert GitHub((23.9, dict.fromkeys(NAMED, 'success'))).left() == set()
    assert GitHub((24.1, dict.fromkeys(NAMED, 'success'))).left() == NAMED


def outputs(monkeypatch, capsys, event, ask):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv('GITHUB_EVENT_NAME', event)
    monkeypatch.setenv('GITHUB_REPOSITORY', 'o/r')
    assert ci_jobs.main(ask) == 0
    out, err = capsys.readouterr()
    return {k: json.loads(v) for k, v in (line.split('=', 1) for line in out.splitlines())}, err


def test_the_queue_is_told_what_is_left_on_its_own_tree(monkeypatch, capsys):
    tree = subprocess.run(['git', 'rev-parse', 'HEAD^{tree}'], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    github = GitHub((1, {'shell (macos-latest)': 'success'}), head_commit={'tree_id': tree})
    for run in github.runs:
        run['created_at'] = '9999-01-01T00:00:00Z'
    said, why = outputs(monkeypatch, capsys, 'merge_group', github)
    assert said['shell'] == [{'os': 'ubuntu-latest'}, {'os': 'windows-latest'}]
    assert {k: v for k, v in said.items() if k != 'shell'} == {
        k: v for k, v in ci_jobs.EVERYWHERE.items() if k != 'shell'}
    assert why == 'shell (macos-latest) is left out: it passed on this code already\n'


def refuses(path):
    raise OSError('no answer')


def test_when_the_runs_cannot_be_read_everything_runs(monkeypatch, capsys):
    said, why = outputs(monkeypatch, capsys, 'merge_group', refuses)
    assert said == ci_jobs.EVERYWHERE and '::warning::' in why and 'no answer' in why


@pytest.mark.parametrize('event', ['push', 'schedule', 'workflow_dispatch', 'pull_request'])
def test_only_the_queue_leaves_anything_out(monkeypatch, capsys, event):
    said, why = outputs(monkeypatch, capsys, event, refuses)     # nothing is asked
    assert said == (ci_jobs.PULL_REQUEST if event == 'pull_request' else ci_jobs.EVERYWHERE)
    assert why == ''


@pytest.mark.parametrize('job', sorted(ci_jobs.EVERYWHERE))
def test_the_workflow_takes_each_jobs_list_and_skips_an_empty_one(job):
    text = (ROOT / ci_jobs.WORKFLOW).read_text(encoding='utf-8')
    tested, own = (re.search(rf'\n  {j}:\n(.*?)(?=\n  [a-z-]+:\n|\Z)', text, re.DOTALL)[1]
                   for j in ('tested', job))
    assert f'      {job}: ${{{{ steps.jobs.outputs.{job} }}}}\n' in tested
    assert '    needs: tested\n' in own
    condition = re.search(r'\n    if: (.*)\n', own)[1]
    assert f"&& needs.tested.outputs.{job} != '[]' &&" in condition
    matrix = re.search(r'\n      matrix:\n((?:        .*\n)+)', own)[1]
    assert matrix == f'        include: ${{{{ fromJSON(needs.tested.outputs.{job}) }}}}\n'


def test_the_required_check_needs_the_job_that_makes_the_lists():
    text = (ROOT / ci_jobs.WORKFLOW).read_text(encoding='utf-8')
    needs = re.search(r'needs: \[(.*)\]', text.split('\n  ci-ok:\n')[1])[1].split(', ')
    assert {'tested', *ci_jobs.EVERYWHERE} <= set(needs)
