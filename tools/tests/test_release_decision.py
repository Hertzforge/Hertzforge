"""The rule that releases a version when it lands on main: which commits get a
tag, and which are refused. A tag cannot be moved or taken back, so each case
that must release sits beside the ones that must not."""

from __future__ import annotations

import importlib.util
import pathlib
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import release_decision
from release_decision import decide

TAGS = ['examples', 'v0.0.1', 'v0.1.9', 'v0.1.10', 'v0.1.32']
ROOT = pathlib.Path(__file__).resolve().parent.parent.parent


@pytest.fixture
def bump(tmp_path, monkeypatch):
    """`scripts/bump_version.py` working on a copy of the files it writes."""
    spec = importlib.util.spec_from_file_location('bump_version',
                                                  ROOT / 'scripts' / 'bump_version.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in (*module.TOML, *module.JSON, *module.NPM_LOCKS, *module.CARGO_LOCKS,
                 'src/hertzforge/__init__.py'):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    return module


def test_a_version_with_no_tag_is_released_under_its_tag():
    decision = decide('0.1.33', TAGS)
    assert decision.release and not decision.refused
    assert decision.tag == 'v0.1.33'
    assert '0.1.33' in decision.reason


def test_a_version_that_has_its_tag_releases_nothing():
    decision = decide('0.1.32', TAGS)
    assert not decision.release and not decision.refused
    assert decision.tag == ''
    assert 'v0.1.32 exists' in decision.reason


def test_the_first_release_needs_no_earlier_tag():
    assert decide('0.1.0', []).tag == 'v0.1.0'
    assert decide('0.1.0', ['examples']).tag == 'v0.1.0'


@pytest.mark.parametrize('version', ['0.2.0', '1.0.0', '0.1.100'])
def test_any_part_of_the_version_may_be_the_one_that_goes_up(version):
    assert decide(version, TAGS).tag == f'v{version}'


@pytest.mark.parametrize('version', ['0.1.31', '0.1.11', '0.0.2', '0.1.8'])
def test_a_version_before_the_newest_release_is_refused(version):
    # 0.1.31 is compared as numbers: as text it sorts after 0.1.10 and before
    # 0.1.9, and v0.1.9 would pass for the newest release.
    decision = decide(version, TAGS)
    assert not decision.release and decision.refused
    assert decision.tag == ''
    assert 'v0.1.32' in decision.reason and version in decision.reason


@pytest.mark.parametrize('version', ['', '0.1', '0.1.33.1', '0.1.33rc1', '0.1.33.dev0', 'v0.1.33',
                                     '0.01.33', '0.1.033', ' 0.1.33', '0.1.33\n', '0.1.x'])
def test_a_version_that_is_not_three_numbers_is_refused_by_name(version):
    decision = decide(version, TAGS)
    assert not decision.release and decision.refused
    assert repr(version) in decision.reason and 'X.Y.Z' in decision.reason


def test_a_tag_that_is_not_a_version_is_not_a_release():
    # `examples` holds the example projects, and a tag such as v2-draft is not
    # a version: neither is a release to be after.
    assert decide('0.1.0', ['examples', 'v2-draft', 'v9', 'vendor-1.2.3']).release


def test_only_main_is_released():
    for ref in ('refs/heads/feature/desktop-app', 'refs/tags/v0.1.33', 'refs/pull/7/merge', ''):
        decision = decide('0.1.33', TAGS, ref=ref)
        assert not decision.release and not decision.refused
        assert 'only main' in decision.reason


def test_a_fork_releases_nothing():
    for repository in ('someone/Hertzforge', 'hertzforge/hertzforge', ''):
        decision = decide('0.1.33', TAGS, repository=repository)
        assert not decision.release and not decision.refused
        assert 'fork' in decision.reason
    # not even a version it would otherwise refuse: a fork's run stays green
    assert not decide('0.1.2', TAGS, repository='someone/Hertzforge').refused


def test_the_tags_are_read_as_names(tmp_path):
    def git(*args, cwd):
        # signing off: a git set to sign every commit and tag has no key for this author
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com',
                        '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', *args],
                       cwd=cwd, check=True, capture_output=True)

    remote = tmp_path / 'remote'
    remote.mkdir()
    git('init', '-q', cwd=remote)
    git('commit', '-q', '--allow-empty', '-m', 'one', cwd=remote)
    git('tag', 'v0.1.0', cwd=remote)                         # a lightweight tag
    git('tag', '-a', 'v0.1.1', '-m', 'annotated', cwd=remote)   # listed once, not twice
    git('tag', 'examples', cwd=remote)
    clone = tmp_path / 'clone'
    git('clone', '-q', str(remote), str(clone), cwd=tmp_path)
    assert sorted(release_decision.tags_of(root=clone)) == ['examples', 'v0.1.0', 'v0.1.1']


def test_tags_that_cannot_be_read_stop_the_run(tmp_path):
    # read as an empty list, a failed listing would release whatever main holds
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    with pytest.raises(subprocess.CalledProcessError):
        release_decision.tags_of(root=tmp_path)


def _run(tmp_path, monkeypatch, capsys, version, tags, **env):
    (tmp_path / 'pyproject.toml').write_text(f'[project]\nname = "x"\nversion = "{version}"\n',
                                             encoding='utf-8')
    monkeypatch.setattr(release_decision, 'tags_of', lambda root: tags)
    summary = tmp_path / 'summary.md'
    for name, value in {'GITHUB_REF': 'refs/heads/main',
                        'GITHUB_REPOSITORY': 'Hertzforge/Hertzforge',
                        'GITHUB_STEP_SUMMARY': str(summary), **env}.items():
        monkeypatch.setenv(name, value)
    code = release_decision.main(tmp_path)
    out = dict(line.split('=', 1) for line in capsys.readouterr().out.splitlines())
    return code, out, summary.read_text(encoding='utf-8')


def test_the_run_prints_the_workflows_outputs(tmp_path, monkeypatch, capsys):
    code, out, summary = _run(tmp_path, monkeypatch, capsys, '0.1.33', TAGS)
    assert code == 0
    assert out == {'release': 'true', 'version': '0.1.33', 'tag': 'v0.1.33'}
    assert 'v0.1.33' in summary


def test_a_released_version_prints_no_tag_and_passes(tmp_path, monkeypatch, capsys):
    code, out, summary = _run(tmp_path, monkeypatch, capsys, '0.1.32', TAGS)
    assert code == 0
    assert out == {'release': 'false', 'version': '', 'tag': ''}
    assert 'released already' in summary


def test_a_refused_version_fails_the_run(tmp_path, monkeypatch, capsys):
    code, out, summary = _run(tmp_path, monkeypatch, capsys, '0.1.31', TAGS)
    assert code == 1
    assert out == {'release': 'false', 'version': '', 'tag': ''}
    assert 'only goes up' in summary


def test_the_run_reads_the_ref_and_the_repository_it_is_on(tmp_path, monkeypatch, capsys):
    code, out, _ = _run(tmp_path, monkeypatch, capsys, '0.1.33', TAGS,
                        GITHUB_REPOSITORY='someone/Hertzforge')
    assert (code, out['release']) == (0, 'false')
    code, out, _ = _run(tmp_path, monkeypatch, capsys, '0.1.33', TAGS,
                        GITHUB_REF='refs/tags/v0.1.32')
    assert (code, out['release']) == (0, 'false')


def test_this_trees_version_is_one_the_rule_can_release():
    # The version every file states (tests/test_versions.py holds them to one) is
    # X.Y.Z, so the next bump is released and not refused.
    assert release_decision.numbers(release_decision.version_of()) is not None


@pytest.mark.parametrize('version', ['0.1.035', '0.02.0', '01.0.0'])
def test_the_bump_refuses_what_the_tag_workflow_refuses(bump, version):
    # Each is after the current version and after every tag, so only the
    # leading zero can refuse it, in both places, with the same words.
    why = f"the version '{version}' is not X.Y.Z (three numbers, no leading zeros)"
    assert release_decision.refusal(version) == why
    assert decide(version, TAGS).refused and why in decide(version, TAGS).reason
    with pytest.raises(SystemExit, match=r'X\.Y\.Z \(three numbers, no leading zeros\)'):
        bump.bump(version)
    assert bump.current() == release_decision.version_of()


def test_the_bump_and_the_tag_workflow_both_refuse_a_version_that_does_not_go_up(bump):
    current = bump.current()
    with pytest.raises(SystemExit, match=f'{current} is not after {current}: a version only goes up'):
        bump.bump(current)
    assert release_decision.refusal(current, current) == (
        f'{current} is not after {current}: a version only goes up')


def test_the_version_rule_for_a_shell_script():
    tool = ROOT / 'tools' / 'release_decision.py'
    for args, code, said in ((['0.1.35', '0.1.34'], 0, ''),
                             (['0.1.35'], 0, ''),
                             (['0.1.34', '0.1.34'], 1, '0.1.34 is not after 0.1.34'),
                             (['0.1.035'], 1, "'0.1.035' is not X.Y.Z")):
        done = subprocess.run([sys.executable, str(tool), '--version-rule', *args],
                              capture_output=True, text=True, check=False)
        assert (done.returncode, said in done.stdout) == (code, True), args
        assert bool(done.stdout) == bool(code), args
