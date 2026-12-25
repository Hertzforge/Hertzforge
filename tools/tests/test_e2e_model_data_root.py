"""The browser scripts of the stored model's page and of the Model Finder give every service they
start a temporary data folder. A service told of none works in the operator's own."""

import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "e2e-sim"
START = re.compile(r"^.*\bstart\('(?:sds-control|analysis)',.*$", re.MULTILINE)
TEMPORARY = r"const {name} = fs\.mkdtempSync\(path\.join\(os\.tmpdir\(\)"


def without_a_data_root(text):
    """The lines that start a service without a temporary data folder."""
    env = re.search(r"const ENV = \{ \.\.\.process\.env, HERTZFORGE_DATA_ROOT: (\w+)", text)
    kept = env and re.search(TEMPORARY.format(name=env[1]), text)
    return [s.strip() for s in START.findall(text) if not (kept and "{ env: ENV }" in s)]


@pytest.mark.parametrize("name, services", [("article_model_page", 1), ("model_finder_sim", 2)])
def test_every_service_gets_a_temporary_data_folder(name, services):
    text = (SCRIPTS / f"{name}.mjs").read_text("utf-8")
    assert len(START.findall(text)) == services
    assert without_a_data_root(text) == []


def test_a_service_without_one_is_found():
    start = "start('analysis', PYTHON, [], { env: ENV });"
    assert without_a_data_root(start) == [start]
    named = "const ENV = { ...process.env, HERTZFORGE_DATA_ROOT: DATA };\n"
    assert without_a_data_root(named + start) == [start]
    made = "const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'x-'));\n"
    assert without_a_data_root(made + named + start) == []
    assert without_a_data_root(made + named + "start('sds-control', exe, []);") != []
