"""Which built shell `hertzforge` with no command serves, and what it says
when that build is older than the shell's sources.

A source checkout runs its Python as it stands and its shell from the last
`npm --prefix ui run build`, so after the sources change the two can
disagree with nothing on the screen saying why. Each test builds the folders
of one case under a temporary folder and points the service at them."""

import json
import os

import pytest

from hertzforge import __version__
from hertzforge.__main__ import main
from hertzforge.service import server

BUILD = "`npm --prefix ui run build`"

#: when the sources last changed in every case here, seconds since the epoch
CHANGED = 1_800_000_000.0
BEFORE, AFTER = CHANGED - 3600, CHANGED + 3600


def _source(root, name="src/lib/Plot.svelte", when=CHANGED):
    file = root / "ui" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("<script></script>")
    os.utime(file, (when, when))


def _build(folder, named=None, files=None):
    """A built shell in `folder`: named by the build for the time `named`, as
    SvelteKit names it, with its files written at `files`."""
    (folder / "_app").mkdir(parents=True)
    (folder / "index.html").write_text("<html></html>")
    if named is not None:
        (folder / "_app" / "version.json").write_text(
            json.dumps({"version": str(int(named * 1000))}))
    when = named if files is None else files
    os.utime(folder / "index.html", (when, when))
    return folder


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A source checkout: the package in `src/hertzforge` with the shell's
    sources beside it in `ui/src`, and no build yet."""
    package = tmp_path / "src" / "hertzforge"
    package.mkdir(parents=True)
    _source(tmp_path)
    monkeypatch.setattr(server, "_PACKAGE", package)
    return tmp_path


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """An installed package: `hertzforge` in a `site-packages` with the
    shell the wheel carries, built long before, and no sources anywhere."""
    package = tmp_path / "lib" / "python3.14" / "site-packages" / "hertzforge"
    package.mkdir(parents=True)
    _build(package / "shell", named=BEFORE)
    monkeypatch.setattr(server, "_PACKAGE", package)
    return package


def _run(monkeypatch):
    """`hertzforge` with no command, its service and browser stood in for."""
    import hertzforge.__main__ as command
    import hertzforge.service.__main__ as entry

    async def serve(host, port, *, ready=None, **_):
        ready(host, port)

    monkeypatch.setattr(command, "_free", lambda port: True)
    monkeypatch.setattr("webbrowser.open", lambda url: True)
    monkeypatch.setattr(entry, "_serve", serve)
    return main([])


def test_a_checkout_with_no_build_has_nothing_to_serve(checkout, monkeypatch, capsys):
    assert server.shell_folder() is None
    assert _run(monkeypatch) == 1
    assert "carries no interface" in capsys.readouterr().out


def test_a_build_newer_than_the_sources_is_served_and_nothing_is_said(checkout):
    build = _build(checkout / "ui" / "build", named=AFTER)
    assert server.shell_folder() == build
    assert server.shell_stale(build) is None


def test_a_build_older_than_the_sources_is_named_with_the_command_that_builds_it(checkout):
    build = _build(checkout / "ui" / "build", named=BEFORE)
    assert server.shell_folder() == build
    said = server.shell_stale(build)
    assert said.startswith("The interface in ui/build was built before the latest change")
    assert BUILD in said
    assert "\n" not in said


def test_a_build_of_the_very_time_of_the_last_change_is_not_called_old(checkout):
    build = _build(checkout / "ui" / "build", named=CHANGED)
    assert server.shell_stale(build) is None


def test_the_newest_source_is_the_one_compared(checkout):
    """One file changed after the build is enough, however old the rest."""
    build = _build(checkout / "ui" / "build", named=CHANGED + 60)
    assert server.shell_stale(build) is None
    _source(checkout, "src/routes/+page.svelte", when=AFTER)
    assert BUILD in server.shell_stale(build)


def test_a_change_to_a_static_file_counts(checkout):
    """What is in `ui/static` is copied into the build as it is."""
    build = _build(checkout / "ui" / "build", named=CHANGED + 60)
    _source(checkout, "static/favicon.svg", when=AFTER)
    assert BUILD in server.shell_stale(build)


def test_a_newer_ui_build_is_served_over_an_older_copy_in_the_package(checkout):
    """The package's copy is looked at first in an installed package; in a
    checkout that would keep the build the message asks for from being
    opened."""
    _build(checkout / "src" / "hertzforge" / "shell", named=BEFORE)
    fresh = _build(checkout / "ui" / "build", named=AFTER)
    assert server.shell_folder() == fresh
    assert server.shell_stale(fresh) is None


def test_a_newer_copy_in_the_package_is_served_over_an_older_ui_build(checkout):
    fresh = _build(checkout / "src" / "hertzforge" / "shell", named=AFTER)
    _build(checkout / "ui" / "build", named=BEFORE)
    assert server.shell_folder() == fresh
    assert server.shell_stale(fresh) is None


def test_of_two_builds_of_one_time_the_packages_copy_is_served(checkout):
    copy = _build(checkout / "src" / "hertzforge" / "shell", named=AFTER)
    _build(checkout / "ui" / "build", named=AFTER)
    assert server.shell_folder() == copy


def test_two_old_builds_are_still_called_old(checkout):
    copy = _build(checkout / "src" / "hertzforge" / "shell", named=BEFORE)
    newer = _build(checkout / "ui" / "build", named=BEFORE + 60)
    assert server.shell_folder() == newer
    assert "The interface in ui/build" in server.shell_stale(newer)
    assert "The interface in src/hertzforge/shell" in server.shell_stale(copy)


def test_a_copied_build_is_as_old_as_the_build_it_was_copied_from(checkout):
    """A copy's files carry the time of the copy; the build's own name for
    itself still says when it was made."""
    copy = _build(checkout / "src" / "hertzforge" / "shell", named=BEFORE, files=AFTER + 60)
    assert BUILD in server.shell_stale(copy)
    fresh = _build(checkout / "ui" / "build", named=AFTER)
    assert server.shell_folder() == fresh


@pytest.mark.parametrize("name", [None, "", "{}", '{"version": "a1b2c3"}', "[1]"])
def test_a_build_that_does_not_name_its_time_is_dated_by_its_page(checkout, name):
    for when, old in ((BEFORE, True), (AFTER, False)):
        build = checkout / "ui" / "build"
        _build(build, files=when)
        if name is not None:
            (build / "_app" / "version.json").write_text(name)
        assert (server.shell_stale(build) is not None) is old
        (build / "_app" / "version.json").unlink(missing_ok=True)
        (build / "index.html").unlink()
        (build / "_app").rmdir()


def test_a_build_with_no_source_files_beside_it_has_nothing_to_be_older_than(
        tmp_path, monkeypatch):
    """An empty `ui/src`, as a build copied without its sources leaves."""
    package = tmp_path / "src" / "hertzforge"
    package.mkdir(parents=True)
    (tmp_path / "ui" / "src").mkdir(parents=True)
    monkeypatch.setattr(server, "_PACKAGE", package)
    assert server.shell_stale(_build(tmp_path / "ui" / "build", named=BEFORE)) is None


def test_a_folder_that_holds_no_build_is_not_called_old(checkout):
    (checkout / "ui" / "build").mkdir()
    assert server.shell_stale(checkout / "ui" / "build") is None


def test_an_old_build_outside_the_checkout_is_named_by_its_whole_path(checkout, tmp_path_factory):
    elsewhere = _build(tmp_path_factory.mktemp("elsewhere") / "build", named=BEFORE)
    assert f"The interface in {elsewhere} was built before" in server.shell_stale(elsewhere)


def test_an_installed_package_serves_its_own_shell_and_says_nothing(installed):
    """It has no sources beside it to be older than, however long ago the
    shell in the wheel was built."""
    assert server.shell_folder() == installed / "shell"
    assert server.shell_stale(installed / "shell") is None


def test_the_command_in_an_installed_package_prints_what_it_always_did(
        installed, monkeypatch, capsys):
    assert _run(monkeypatch) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"Starting Hertzforge {__version__}...",
        "Hertzforge is open at http://127.0.0.1:8791/?analysis=ws://127.0.0.1:8791/&control=none",
        "It stops when its browser tab is closed, or press Ctrl-C.",
        "The browser tab was closed; Hertzforge stopped.",
    ]


def test_the_command_says_once_at_start_that_the_build_is_old(checkout, monkeypatch, capsys):
    _build(checkout / "ui" / "build", named=BEFORE)
    assert _run(monkeypatch) == 0
    out = capsys.readouterr().out.splitlines()
    old = [line for line in out if "was built before" in line]
    assert len(old) == 1 and BUILD in old[0]
    assert out.index(old[0]) < out.index(next(line for line in out if "is open at" in line))


def test_the_command_in_a_checkout_with_a_fresh_build_says_nothing_of_it(
        checkout, monkeypatch, capsys):
    _build(checkout / "ui" / "build", named=AFTER)
    assert _run(monkeypatch) == 0
    assert "built before" not in capsys.readouterr().out
