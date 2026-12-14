"""The protocol description file's analysis part, `schema/interface.json`, is the
one the analysis service's operation registry generates, and the hello names the
interface version the file carries."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from hertzforge.service import protocol

SCHEMA = Path(__file__).resolve().parents[2] / 'schema'


def _maker():
    spec = importlib.util.spec_from_file_location('make_interface', SCHEMA / 'make_interface.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_analysis_part_is_the_generated_one():
    maker = _maker()
    text = (SCHEMA / 'interface.json').read_text(encoding='utf-8')
    assert text == maker.text(maker.generated(json.loads(text))), (
        'schema/interface.json is stale or was edited by hand; regenerate it with '
        'python schema/make_interface.py and commit the result')


def test_every_served_operation_is_described():
    from hertzforge.service.server import OPERATIONS

    described = {op['id'] for op in
                 json.loads((SCHEMA / 'interface.json').read_text())['analysis']['operations']}
    assert {op.id for op in OPERATIONS} == described


def test_hello_carries_the_files_interface_version():
    file = json.loads((SCHEMA / 'interface.json').read_text(encoding='utf-8'))
    hello = protocol.hello()
    assert hello['interface'] == file['analysis']['interface'] == protocol.INTERFACE
    major, minor = hello['interface'].split('.')
    assert major.isdigit() and minor.isdigit()
    assert hello['protocol'] == 'sds/1'
