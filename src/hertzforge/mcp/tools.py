"""The adapter's tools, made from the protocol description (`schema/interface.json`).

One tool per control-service method the description lists, so the tools never drift from the
service: the tool's name is the method's with `_` for `.` (`random.state` is
`random_state`), since some agent hosts take no dots in a tool name; its input schema is the
method's params definition from `schema/protocol.schema.json`, with every definition it refers
to carried inside it; its description says the method, its class, the lowest seat level it
needs and whether it is a person's alone. Nothing here needs the MCP SDK.
"""

from __future__ import annotations

import copy
import fnmatch
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: where the description is found in a checkout of the repository
CHECKOUT_SCHEMA = Path(__file__).resolve().parents[3] / 'schema'
#: the environment variable naming the description's file, when not in a checkout
INTERFACE_ENV = 'HERTZFORGE_INTERFACE'

#: the adapter's own tool, beside the generated ones: the events the connection has received
EVENTS_TOOL = 'events_read'


@dataclass(frozen=True)
class MethodTool:
    """One generated tool: its `name`, the `method` it sends, its `description`, its
    `input_schema`, and whether the method only reads (`read_only`)."""

    name: str
    method: str
    description: str
    input_schema: dict[str, Any] = field(repr=False)
    read_only: bool = False


def find_interface(path: str | Path | None = None) -> Path:
    """The protocol description's file: `path` when given, else the file the environment
    names (`HERTZFORGE_INTERFACE`), else `schema/interface.json` of this checkout.
    `FileNotFoundError` when there is none."""
    named = path or os.environ.get(INTERFACE_ENV)
    if named:
        found = Path(named).expanduser()
        if not found.is_file():
            raise FileNotFoundError(f'no protocol description at {found}')
        return found
    if (CHECKOUT_SCHEMA / 'interface.json').is_file():
        return CHECKOUT_SCHEMA / 'interface.json'
    raise FileNotFoundError('no protocol description: give its file (interface.json) with '
                            f'--interface or {INTERFACE_ENV}')


def load(path: str | Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the protocol description, the schema of its definitions), read from the description's
    file (`find_interface`) and `protocol.schema.json` beside it."""
    interface_path = find_interface(path)
    interface = json.loads(interface_path.read_text(encoding='utf-8'))
    schema_path = interface_path.with_name('protocol.schema.json')
    schema = json.loads(schema_path.read_text(encoding='utf-8'))
    return interface, schema


def tool_name(method: str) -> str:
    """The tool's name for `method`: `.` becomes `_`."""
    return method.replace('.', '_')


def _local(ref: str) -> str:
    """A reference into the definitions, as the tool's own schema spells it."""
    if ref.startswith('protocol.schema.json#'):
        return ref[len('protocol.schema.json'):]
    return ref


def _rewrite(node: Any, seen: set[str]) -> Any:
    """`node` with every reference made local, gathering the names of the definitions it
    refers to in `seen`."""
    if isinstance(node, Mapping):
        out = {}
        for key, value in node.items():
            if key == '$ref' and isinstance(value, str):
                local = _local(value)
                if local.startswith('#/$defs/'):
                    seen.add(local[len('#/$defs/'):].split('/')[0])
                out[key] = local
            else:
                out[key] = _rewrite(value, seen)
        return out
    if isinstance(node, list):
        return [_rewrite(v, seen) for v in node]
    return node


def input_schema(params: Mapping[str, Any], defs: Mapping[str, Any]) -> dict[str, Any]:
    """A self-contained JSON schema of an object for a method's `params` entry: a reference to
    one definition is that definition at the top, any other form (`oneOf`) is kept as it is;
    the definitions referred to, at any depth, go under `$defs`."""
    seen: set[str] = set()
    ref = params.get('$ref') if len(params) == 1 else None
    if isinstance(ref, str) and _local(ref).startswith('#/$defs/'):
        name = _local(ref)[len('#/$defs/'):]
        top = _rewrite(copy.deepcopy(defs[name]), seen)
    else:
        top = _rewrite(copy.deepcopy(dict(params)), seen)
    top.setdefault('type', 'object')
    needed: dict[str, Any] = {}
    pending = sorted(seen)
    while pending:
        name = pending.pop()
        if name in needed:
            continue
        found: set[str] = set()
        needed[name] = _rewrite(copy.deepcopy(defs[name]), found)
        pending.extend(sorted(found - needed.keys()))
    if needed:
        top['$defs'] = dict(sorted(needed.items()))
    return top


def describe(entry: Mapping[str, Any], top: Mapping[str, Any]) -> str:
    """A tool's description: the method, what the description says of it, and its own words
    when its params definition has some."""
    level = entry.get('min_level')
    parts = [f'The sds/1 method {entry["name"]} on the control service',
             f'class {entry.get("class")}']
    if level is not None:
        parts.append(f'seat level {level} or above for an agent client')
    if entry.get('person_only'):
        parts.append('a person\'s alone: an agent client is refused')
    text = '; '.join(parts) + '.'
    if entry.get('mutates') is False:
        text += ' It only reads.'
    words = top.get('description')
    if isinstance(words, str) and words:
        text += f' Params: {words}'
    return text


def method_tools(interface: Mapping[str, Any], schema: Mapping[str, Any],
                 only: Iterable[str] = ()) -> list[MethodTool]:
    """A tool for every control method the description lists, in its order; with `only`
    (patterns such as `random.*`), for the methods that match one. `ValueError` when two
    methods would get the same tool name."""
    patterns = tuple(only)
    defs = schema.get('$defs', {})
    tools: list[MethodTool] = []
    names: dict[str, str] = {}
    for entry in interface['control']['methods']:
        method = entry['name']
        if patterns and not any(fnmatch.fnmatchcase(method, p) for p in patterns):
            continue
        name = tool_name(method)
        if name in names or name == EVENTS_TOOL:
            raise ValueError(f'{method} and {names.get(name, "the adapter")} would both be the '
                             f'tool {name}')
        names[name] = method
        top = input_schema(entry.get('params') or {'type': 'object'}, defs)
        tools.append(MethodTool(name=name, method=method, description=describe(entry, top),
                                input_schema=top, read_only=entry.get('mutates') is False))
    return tools
