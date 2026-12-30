"""What keeps the browser scripts sound though CI runs none of them.

Every browser script gives the control service a data folder of its own: without one the
service writes its kept channel table and its runs into the user's own data folder. Every
script is one `run_all.mjs` runs, and names only elements the shell has, as the script that
records the demo video does."""

import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'e2e-sim'
DEMO_VIDEO = SCRIPTS.parent / 'demo-video' / 'record.mjs'
#: what the scripts share, and the one that runs them
NOT_RUN = {'harness.mjs', 'run_all.mjs'}


def without_a_data_root(text):
    """The lines that start the control service with no data folder named."""
    starts = [line.strip() for line in text.splitlines() if "start('sds-control'" in line]
    named = re.search(r'const (?:env|ENV) = \{[^\n]*HERTZFORGE_DATA_ROOT', text)
    return [s for s in starts if 'HERTZFORGE_DATA_ROOT' not in s
            and not (named and ('{ env }' in s or '{ env: ENV }' in s))]


def test_no_browser_script_runs_on_the_users_data_folder():
    scripts = sorted(SCRIPTS.glob('*.mjs'))
    found = {p.name: bad for p in scripts if (bad := without_a_data_root(p.read_text('utf-8')))}
    assert found == {}
    assert sum("start('sds-control'" in p.read_text('utf-8') for p in scripts) >= 15


def test_a_script_without_one_is_found():
    bare = "const s = start('sds-control', exe, ['--port', String(port)]);"
    assert without_a_data_root(bare) == [bare]
    assert without_a_data_root("start('sds-control', exe, a, { env });") != []
    assert without_a_data_root("start('sds-control', exe, a, { env: ENV });") != []


def test_every_script_is_one_that_run_all_runs():
    """A script nothing runs goes stale unseen."""
    text = (SCRIPTS / 'run_all.mjs').read_text('utf-8')
    listed = set(re.findall(r"'([a-z_]+\.mjs)'", text))
    assert listed == {p.name for p in SCRIPTS.glob('*.mjs')} - NOT_RUN


def leaves_a_browser(text):
    """Whether a script opens a browser that a failed step would leave open."""
    return ('chromium.launch' in text
            and not re.search(r'^} finally \{\n\s+await browser\.close\(\);', text, re.MULTILINE))


def test_every_script_closes_its_browser_whatever_fails():
    scripts = [p for p in SCRIPTS.parent.rglob('*.mjs') if 'node_modules' not in p.parts]
    opening = [p for p in scripts if 'chromium.launch' in p.read_text('utf-8')]
    assert len(opening) >= 20
    assert [p.name for p in opening if leaves_a_browser(p.read_text('utf-8'))] == []
    assert leaves_a_browser('const browser = await chromium.launch();\nawait browser.close();\n')


def test_no_test_starts_a_service_on_the_users_data_folder():
    """`Service::new()` is the service with its default data folder, the user's own."""
    tests = (SCRIPTS.parents[1] / 'crates/sds-control/tests').rglob('*.rs')
    bad = [p.name for p in tests if 'Service::new()' in p.read_text('utf-8')]
    assert bad == []


UI = SCRIPTS.parents[1] / 'ui/src'
NAMED = re.compile(r"""(?:tid|attr|text|\bclick)\((?:\w+, )?['"]([\w-]+)['"]|data-testid="([\w-]+)"\]""")


def shell_names():
    """What the shell's screens call their elements, whole or in parts: every quoted word of a
    component something uses, and the fixed parts of a name put together."""
    files = {p: p.read_text('utf-8') for p in UI.rglob('*')
             if p.suffix in ('.svelte', '.ts') and '.test.' not in p.name}
    every = '\n'.join(files.values())
    names, starts, ends = set(), set(), set()
    for p, text in files.items():
        if p.suffix == '.svelte' and 'routes' not in p.parts and f"/{p.name}'" not in every:
            continue                                    # nothing shows it any more
        names.update(re.findall(r"""['"`]([\w-]+)['"`]""", text))
        starts.update(re.findall(r"""testid[=:,] ?\{?.{0,60}?["'`]([\w-]+-)\$?\{""", text))
        given = re.findall(r"""\b(?:id|idPrefix|prefix)="([\w-]+)\"""", text)
        starts.update(f'{s}-' for s in given)
        ends.update(re.findall(r"""testid=\{?["`]\$?\{\w+\}(-[\w-]+)["`]""", text))
    return names, tuple(starts), tuple(ends)


def unknown(script, names, starts, ends):
    used = {a or b for a, b in NAMED.findall(script)}
    return sorted(n for n in used - names if not n.startswith(starts) and not n.endswith(ends))


def test_every_element_a_script_names_is_one_the_shell_has():
    """A check that an element is absent passes for ever once the element is renamed."""
    names = shell_names()
    gone = {p.name: bad for p in [*SCRIPTS.glob('*.mjs'), DEMO_VIDEO]
            if (bad := unknown(p.read_text('utf-8'), *names))}
    assert gone == {}


def test_an_element_no_screen_shows_is_found():
    names = shell_names()
    old = """await page.locator('[data-testid="live-badge"]').count(); tid(page, 'sim-badge')"""
    assert unknown(old, *names) == ['live-badge', 'sim-badge']
    assert unknown("tid(page, 'screen-station')", *names) == []
    assert unknown("await click('sim-start', 300);", *names) == ['sim-start']


SERVICE = re.compile(r"^.*\bstart\((?:'sds-control'|'stored_model_bench'|NAME),.*$", re.MULTILINE)


@pytest.mark.parametrize('name', ['random_sim', 'mixed_sim', 'twr_sim', 'stored_model_sim'])
def test_every_service_a_script_starts_is_given_a_scratch_data_root(name):
    text = (SCRIPTS / f'{name}.mjs').read_text('utf-8')
    starts = SERVICE.findall(text)
    assert starts, 'the script starts its own service'
    for line in starts:
        assert 'HERTZFORGE_DATA_ROOT: DATA_ROOT' in line, line.strip()
    root = re.search(r'const DATA_ROOT = (.*);', text)
    assert root and 'fs.mkdtempSync(path.join(os.tmpdir(),' in root.group(1)
