"""Every browser script gives the control service a data folder of its own: without one the
service writes its kept channel table and its runs into the user's own data folder."""

import re
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'e2e-sim'


def without_a_data_root(text):
    """The lines that start the control service with no data folder named."""
    starts = [line.strip() for line in text.splitlines() if "start('sds-control'" in line]
    named = re.search(r'const env = \{[^\n]*HERTZFORGE_DATA_ROOT', text)
    return [s for s in starts if 'HERTZFORGE_DATA_ROOT' not in s
            and not (named and '{ env }' in s)]


def test_no_browser_script_runs_on_the_users_data_folder():
    scripts = sorted(SCRIPTS.glob('*.mjs'))
    found = {p.name: bad for p in scripts if (bad := without_a_data_root(p.read_text('utf-8')))}
    assert found == {}
    assert sum("start('sds-control'" in p.read_text('utf-8') for p in scripts) >= 15


def test_a_script_without_one_is_found():
    bare = "const s = start('sds-control', exe, ['--port', String(port)]);"
    assert without_a_data_root(bare) == [bare]
    assert without_a_data_root("start('sds-control', exe, a, { env });") != []
