"""`scripts/release.sh --follow` and `--check`, which the tag workflow runs with
nobody watching: what they start, what they rerun and what they refuse. Run here
against a stand-in `gh` and `curl` that answer from a folder of files and write
down every call, with `sleep` returning at once."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / 'scripts' / 'release.sh'

pytestmark = pytest.mark.skipif(sys.platform == 'win32' or shutil.which('bash') is None,
                                reason='the release script runs under bash, on a runner or a Mac')

# What GitHub and PyPI hold, as the stand-ins read and change it:
#   tagged       whether the tag exists
#   release      "<draft> <assets>" as the script asks for it, or null for no release
#   desktop      the desktop run's id, or '' for no run
#   conclusions  what the desktop run ends with, attempt after attempt
#   publish      the PyPI workflow's run id, or ''
#   pypi         the status PyPI answers with
# Starting the desktop workflow makes run 7, and its success publishes the
# release; the PyPI run ending makes PyPI serve the version.
GH = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, pathlib, sys
    here = pathlib.Path(__file__).resolve().parent
    state = json.loads((here / 'state.json').read_text())
    args = sys.argv[1:]
    with open(here / 'calls.log', 'a') as log:
        log.write(' '.join(args) + '\\n')
    code = 0
    if args[0] == 'api':
        code = 0 if state['tagged'] and args[1].endswith('/git/ref/tags/' + state['tag']) else 1
    elif args[:2] == ['release', 'view']:
        if state['release'] is None:
            code = 1
        else:
            print(state['release'])
    elif args[:2] == ['run', 'list']:
        print(state['desktop' if 'desktop.yml' in args else 'publish'])
    elif args[:2] == ['workflow', 'run']:
        state['desktop'] = '7'
    elif args[:2] == ['run', 'view']:
        if args[2] == state['desktop']:
            conclusion = state['conclusions'].pop(0)
            if conclusion == 'success':
                state['release'] = 'false 12'
        else:
            conclusion = state.get('publish_conclusion', 'success')
            if conclusion == 'success':
                state['pypi'] = '200'
        print('completed ' + conclusion)
    elif args[:2] == ['run', 'rerun']:
        pass
    else:
        sys.exit('the stand-in gh has no answer for: ' + ' '.join(args))
    (here / 'state.json').write_text(json.dumps(state))
    sys.exit(code)
    ''')
CURL = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, pathlib
    here = pathlib.Path(__file__).resolve().parent
    print(json.loads((here / 'state.json').read_text())['pypi'], end='')
    ''')

OUT = {'tag': 'v0.1.34', 'tagged': True, 'release': 'false 12', 'desktop': '7',
       'conclusions': ['success'], 'publish': '9', 'pypi': '200'}


def run(tmp_path, mode, **state):
    """Run the script in `mode` on 0.1.34 against the stand-ins; its exit code,
    what it printed and the `gh` calls it made."""
    for name, text in (('gh', GH), ('curl', CURL), ('sleep', '#!/bin/sh\n')):
        tool = tmp_path / name
        tool.write_text(text, encoding='utf-8')
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    (tmp_path / 'state.json').write_text(json.dumps({**OUT, **state}), encoding='utf-8')
    (tmp_path / 'calls.log').write_text('', encoding='utf-8')
    env = {**os.environ, 'PATH': f'{tmp_path}{os.pathsep}{os.environ["PATH"]}'}
    done = subprocess.run(['bash', str(SCRIPT), mode, '0.1.34'], env=env, cwd=tmp_path,
                          capture_output=True, text=True, timeout=120, check=False)
    calls = (tmp_path / 'calls.log').read_text(encoding='utf-8').splitlines()
    return done.returncode, done.stdout + done.stderr, calls


def started(calls):
    return [c for c in calls if c.startswith('workflow run')]


def reruns(calls):
    return [c for c in calls if c.startswith('run rerun')]


def test_check_passes_a_release_that_is_out(tmp_path):
    code, said, calls = run(tmp_path, '--check')
    assert code == 0
    assert 'Hertzforge 0.1.34 released: v0.1.34' in said and '12 assets' in said
    assert not started(calls) and not reruns(calls)


@pytest.mark.parametrize('state, why', [
    ({'tagged': False}, 'v0.1.34 does not exist'),
    ({'release': None}, 'v0.1.34 has no release'),
    ({'release': 'true 12'}, 'still a draft'),
    ({'release': 'false 11'}, 'has 11 assets, not 12'),
    ({'release': 'false 0'}, 'has 0 assets, not 12'),
    ({'pypi': '404'}, 'PyPI does not serve hertzforge 0.1.34'),
])
def test_check_says_what_is_missing(tmp_path, state, why):
    code, said, calls = run(tmp_path, '--check', **state)
    assert code == 1
    assert why in said and 'released:' not in said
    assert not started(calls) and not reruns(calls)


def test_follow_starts_the_build_of_a_tag_that_has_none(tmp_path):
    # the tag a workflow's own token made: no run, no release, nothing on PyPI
    code, said, calls = run(tmp_path, '--follow', release=None, desktop='', pypi='404')
    assert code == 0, said
    assert started(calls) == ['workflow run desktop.yml --repo Hertzforge/Hertzforge --ref v0.1.34']
    assert not reruns(calls)
    assert 'Hertzforge 0.1.34 released' in said


def test_follow_watches_a_build_that_is_running_and_starts_no_second(tmp_path):
    code, said, calls = run(tmp_path, '--follow', release=None, pypi='404')
    assert code == 0, said
    assert not started(calls) and not reruns(calls)


def test_follow_never_builds_a_release_that_is_out(tmp_path):
    # An old release, whose run is no longer among the newest: a second build
    # would write new images over the published ones.
    code, said, calls = run(tmp_path, '--follow', desktop='')
    assert code == 0, said
    assert not started(calls) and not reruns(calls)
    assert 'Hertzforge 0.1.34 released' in said


def test_follow_does_not_build_a_version_that_has_no_tag(tmp_path):
    code, said, calls = run(tmp_path, '--follow', tagged=False, release=None, desktop='',
                            pypi='404')
    assert code == 1
    assert 'v0.1.34 does not exist' in said
    assert not started(calls)


def test_follow_reruns_a_failed_build_twice(tmp_path):
    code, said, calls = run(tmp_path, '--follow', release=None, pypi='404',
                            conclusions=['failure', 'failure', 'success'])
    assert code == 0, said
    assert reruns(calls) == ['run rerun 7 --repo Hertzforge/Hertzforge --failed'] * 2
    assert 'Hertzforge 0.1.34 released' in said


def test_follow_gives_up_after_two_reruns(tmp_path):
    code, said, calls = run(tmp_path, '--follow', release=None, pypi='404',
                            conclusions=['failure', 'cancelled', 'failure', 'success'])
    assert code == 1
    assert len(reruns(calls)) == 2
    assert 'the desktop run 7 ends failure after two reruns' in said
    assert 'released:' not in said and 'with its release published' not in said
    # it stops at the build: no wait for a PyPI upload that is not coming
    assert not [c for c in calls if 'release.yml' in c]


def test_follow_goes_on_when_the_build_fails_with_its_release_published(tmp_path):
    # the app's own checks fail the run, and the release, which waits only for
    # the installers, is out all the same
    code, said, calls = run(tmp_path, '--follow', pypi='404',
                            conclusions=['failure', 'failure', 'failure'])
    assert code == 0, said
    assert len(reruns(calls)) == 2
    assert 'the desktop run 7 ends failure after two reruns, with its release published' in said
    assert 'Hertzforge 0.1.34 released' in said


def test_follow_fails_when_the_pypi_upload_fails(tmp_path):
    code, said, _ = run(tmp_path, '--follow', release=None, pypi='404',
                        publish_conclusion='failure')
    assert code == 1
    assert 'the PyPI publish run 9 ends failure' in said and 'released:' not in said


def test_follow_fails_when_no_pypi_upload_starts(tmp_path):
    code, said, _ = run(tmp_path, '--follow', release=None, pypi='404', publish='')
    assert code == 1
    assert 'no release workflow run started for v0.1.34' in said


@pytest.mark.parametrize('version', ['0.1', '0.1.34rc1', 'v0.1.34', ''])
def test_a_version_that_is_not_three_numbers_is_refused(tmp_path, version):
    done = subprocess.run(['bash', str(SCRIPT), '--check', version], capture_output=True,
                          text=True, cwd=tmp_path, timeout=60, check=False)
    assert done.returncode == 1
    assert 'X.Y.Z' in done.stderr


def test_the_tag_workflow_follows_with_this_script_and_decides_with_the_tool():
    workflow = (ROOT / '.github' / 'workflows' / 'tag.yml').read_text(encoding='utf-8')
    assert 'python3 tools/release_decision.py >> "$GITHUB_OUTPUT"' in workflow
    assert 'bash scripts/release.sh --follow "$VERSION"' in workflow
    assert 'git tag -a "$TAG" -m "Hertzforge $VERSION" "$GITHUB_SHA"' in workflow
    # the desktop workflow can be started on a tag by name, and publishes from one
    desktop = (ROOT / '.github' / 'workflows' / 'desktop.yml').read_text(encoding='utf-8')
    assert 'workflow_dispatch:' in desktop
    assert "if: startsWith(github.ref, 'refs/tags/v')" in desktop


def test_the_upload_runs_the_tests_in_the_setup_the_merge_ran_them_in():
    """A test that passes in CI and fails only in the upload's own setup stops a release
    whose tag is made and whose apps are out."""
    workflows = ROOT / '.github' / 'workflows'
    release = (workflows / 'release.yml').read_text(encoding='utf-8')
    ci = (workflows / 'ci.yml').read_text(encoding='utf-8')
    installs = "pip install {}-e '.[mcp,tdms]' pytest pytest-xdist "
    assert installs.format('') in ci
    assert installs.format('-q ') in release
    # the same tests need the same limit on memory, or the machine is lost partway
    limit = "          MALLOC_ARENA_MAX: '2'\n"
    assert limit in ci.split('- name: Test\n')[1].split('- name:')[0]
    assert limit in release.split('- name: Test\n')[1].split('- name:')[0]
    # the tests come before anything is copied into the package
    assert 0 < release.index('python -m pytest tests') < release.index('src/hertzforge/')


GIT = textwrap.dedent('''\
    #!/usr/bin/env python3
    import sys
    args = sys.argv[1:]
    if args[0] == 'show':
        print('[project]\\nversion = "0.1.34"')
    elif args[0] not in ('status', 'fetch'):
        sys.exit('the stand-in git has no answer for: ' + ' '.join(args))
    ''')


def open_request(tmp_path, *args):
    """Run the script (by default as a maintainer does to open a version pull
    request) with origin/main at 0.1.34, against a `git` that answers only the
    questions asked before the version is judged and a `gh` that answers none."""
    for name, text in (('git', GIT), ('gh', '#!/bin/sh\nexit 3\n')):
        tool = tmp_path / name
        tool.write_text(text, encoding='utf-8')
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    notes = tmp_path / 'notes.md'
    notes.write_text('notes\n', encoding='utf-8')
    env = {**os.environ, 'PATH': f'{tmp_path}{os.pathsep}{os.environ["PATH"]}'}
    args = args if len(args) > 1 else (*args, str(notes))
    return subprocess.run(['bash', str(SCRIPT), *args], env=env, cwd=tmp_path,
                          capture_output=True, text=True, timeout=60, check=False)


@pytest.mark.parametrize('version', ['0.1.035', '0.02.0', '01.0.0'])
def test_a_version_with_a_leading_zero_is_refused_before_anything_is_asked(tmp_path, version):
    # The tag workflow refuses it after the merge (tools/release_decision.py), so
    # the pull request that would carry it is never opened.
    for done in (open_request(tmp_path, '--check', version),
                 open_request(tmp_path, '--follow', version),
                 open_request(tmp_path, version)):
        assert done.returncode == 1
        assert f"the version '{version}' is not X.Y.Z (three numbers, no leading zeros)" \
            in done.stderr


def test_a_version_not_after_main_is_refused_by_the_same_rule(tmp_path):
    done = open_request(tmp_path, '0.1.33')
    assert done.returncode == 1
    assert '0.1.33 is not after 0.1.34: a version only goes up' in done.stderr
