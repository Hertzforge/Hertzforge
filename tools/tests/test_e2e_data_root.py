"""The browser scripts of Random, Mixed Mode, TWR and the stored model never write into the
operator's own data folder: each names a scratch one to every control service it starts. A service
that is told none keeps its channel table and its runs in the folder in the operator's home.
"""

from __future__ import annotations

import pathlib
import re

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / 'e2e-sim'
SERVICE = re.compile(r"^.*\bstart\('(?:sds-control|stored_model_bench)',.*$", re.MULTILINE)


@pytest.mark.parametrize('name', ['random_sim', 'mixed_sim', 'twr_sim', 'stored_model_sim'])
def test_every_service_a_script_starts_is_given_a_scratch_data_root(name):
    text = (SCRIPTS / f'{name}.mjs').read_text(encoding='utf-8')
    starts = SERVICE.findall(text)
    assert starts, 'the script starts its own service'
    for line in starts:
        assert 'HERTZFORGE_DATA_ROOT: DATA_ROOT' in line, line.strip()
    root = re.search(r'const DATA_ROOT = (.*);', text)
    assert root and 'fs.mkdtempSync(path.join(os.tmpdir(),' in root.group(1)
