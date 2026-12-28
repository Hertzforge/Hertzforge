"""The one required check, `ci-ok`, run as the workflow writes it: it passes
only when every job it needs passed or was left out."""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import textwrap

import pytest

WORKFLOW = pathlib.Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'ci.yml'
JOB = WORKFLOW.read_text(encoding='utf-8').split('\n  ci-ok:\n')[1]
NEEDS = re.search(r'needs: \[(.*)\]', JOB)[1].split(', ')
STEP = textwrap.dedent(JOB.split('        run: |\n')[1])

pytestmark = pytest.mark.skipif(not (shutil.which('bash') and shutil.which('jq')),
                                reason='the step is a bash script that calls jq')


def ci_ok(**results):
    """The step's exit code and what it printed, for jobs that passed but for `results`."""
    needs = {job: {'result': 'success', 'outputs': {}} for job in NEEDS}
    for job, result in results.items():
        assert job in needs, job
        needs[job]['result'] = result
    done = subprocess.run(['bash', '-e', '-c', STEP], capture_output=True, text=True, check=False,
                          env={**os.environ, 'NEEDS': json.dumps(needs)})
    return done.returncode, done.stdout + done.stderr


def test_jobs_that_passed_or_were_left_out_pass():
    assert ci_ok()[0] == 0
    assert ci_ok(branch='skipped', deny='skipped')[0] == 0


# `abandoned` is a job no runner took within GitHub's time; the last two are no result at all
@pytest.mark.parametrize('result', ['failure', 'cancelled', 'abandoned', 'a result not seen yet',
                                    '', None])
def test_any_other_result_fails_and_is_named(result):
    code, said = ci_ok(control=result, branch='skipped')
    assert code == 1
    assert f'::error::Not passed: control ({"null" if result is None else result})\n' in said


def test_every_job_that_did_not_pass_is_named():
    code, said = ci_ok(shell='abandoned', control='failure')
    assert code == 1 and 'Not passed: shell (abandoned), control (failure)' in said
