"""The protocol description file's analysis part, `schema/interface.json`, is the
one the analysis service's operation registry generates, and the hello names the
interface version the file carries."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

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


@pytest.mark.parametrize('value, written', [
    (1e-9, '1e-9'), (1e-6, '1e-6'), (1e-5, '0.00001'), (-1.234e-5, '-0.00001234'),
    (1e-4, '0.0001'), (1.5e-7, '1.5e-7'), (-2.5e-10, '-2.5e-10'), (1e15, '1000000000000000.0'),
    (1e16, '1e+16'), (1e17, '1e+17'), (123456789012345680.0, '1.2345678901234568e+17'),
    (5e-324, '5e-324'), (1.7976931348623157e308, '1.7976931348623157e+308'),
    (1.0, '1.0'), (100.0, '100.0'), (-0.0, '-0.0'), (3, '3')])
def test_a_number_is_written_as_the_control_part_writes_it(value, written):
    """The expected strings are serde_json's own (1.0.157, the version `Cargo.lock` holds), taken
    from it and not from its description: a Rust test compares the file's text with its."""
    said = 'a word like 1e-09, "2e-05" and \\ 1e-06'
    assert _maker().text({'n': value, 'said': said}) == (
        '{\n  "n": ' + written + ',\n  "said": ' + json.dumps(said) + '\n}\n')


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
