"""The adapter's tools, made from the protocol description (`schema/interface.json`).

One tool per control-service method the description lists, so the tools never drift from the
service: the tool's name is the method's with `_` for `.` (`random.state` is
`random_state`), since some agent hosts take no dots in a tool name; its input schema is the
method's params definition from `schema/protocol.schema.json`, with every definition it refers
to carried inside it; its description says the method, its class, the lowest seat level it
needs and whether it is a person's alone. For the analysis service (`analysis_tools`) there is
one tool per request an agent may send, `op.run` among them, which runs every operation. Nothing
here needs the MCP SDK.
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
#: where the description is found in an installed package: the release build copies
#: `schema/interface.json` and `schema/protocol.schema.json` here
PACKAGED_SCHEMA = Path(__file__).resolve().parent / 'schema'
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
    names (`HERTZFORGE_INTERFACE`), else `schema/interface.json` of this checkout, else the
    copy an installed package carries. `FileNotFoundError` when there is none."""
    named = path or os.environ.get(INTERFACE_ENV)
    if named:
        found = Path(named).expanduser()
        if not found.is_file():
            raise FileNotFoundError(f'no protocol description at {found}')
        return found
    for folder in (CHECKOUT_SCHEMA, PACKAGED_SCHEMA):
        if (folder / 'interface.json').is_file():
            return folder / 'interface.json'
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
    the definitions referred to, at any depth, go under `$defs`; and a combinator at the top is
    flattened into one object (`flatten`)."""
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
    return flatten(top)


#: the combinators some agent hosts refuse at the top of a tool's input schema
COMBINATORS = ('oneOf', 'anyOf', 'allOf')
#: how a combinator's forms are said in the description
FORMS = {'oneOf': 'exactly one of these forms', 'anyOf': 'one or more of these forms',
         'allOf': 'all of these together'}


def _resolve(node: Mapping[str, Any], defs: Mapping[str, Any]) -> Mapping[str, Any]:
    while set(node) == {'$ref'} and str(node['$ref']).startswith('#/$defs/'):
        node = defs[str(node['$ref'])[len('#/$defs/'):]]
    return node


def flatten(top: dict[str, Any]) -> dict[str, Any]:
    """`top` as a plain object schema, with no `oneOf`, `anyOf` or `allOf` at the top, which
    some agent hosts refuse. The forms' members are merged into one `properties` (a member the
    forms define differently takes each definition under `anyOf`); only the members every form
    needs stay `required` (all the forms' for `allOf`); the members are closed when the schema or
    every form closes them; and the description says which forms there are. The service checks
    the call against the whole definition, so a call outside every form is still refused."""
    kinds = [k for k in COMBINATORS if k in top]
    if not kinds:
        return top
    out = {k: v for k, v in top.items() if k not in COMBINATORS}
    defs = out.get('$defs', {})
    props: dict[str, Any] = dict(out.get('properties') or {})
    required = list(out.get('required') or ())
    closed = out.get('additionalProperties') is False
    every_closed = True
    said = []
    for kind in kinds:
        forms = []
        common: set[str] | None = None
        for branch in top[kind]:
            form = _resolve(branch, defs)
            for name, member in (form.get('properties') or {}).items():
                if name not in props:
                    props[name] = member
                elif props[name] != member:
                    known = (props[name]['anyOf'] if set(props[name]) == {'anyOf'}
                             else [props[name]])
                    if member not in known:
                        props[name] = {'anyOf': [*known, member]}
            every_closed &= form.get('additionalProperties') is False
            needs = list(form.get('required') or ())
            if kind == 'allOf':
                required += [n for n in needs if n not in required]
            common = set(needs) if common is None else common & set(needs)
            words = ('with ' + ', '.join(needs)) if needs else 'with no member required'
            if isinstance(form.get('description'), str):
                words += f' ({form["description"]})'
            forms.append(words)
        required += sorted((common or set()) - set(required))
        said.append(f'Send {FORMS[kind]}: ' + '; '.join(forms) + '.')
    out['type'] = 'object'
    out['properties'] = props
    if required:
        out['required'] = required
    if closed or every_closed:
        out['additionalProperties'] = False
    else:
        out.pop('additionalProperties', None)
    words = ' '.join(said)
    out['description'] = (f'{out["description"]} {words}' if isinstance(
        out.get('description'), str) else words)
    return out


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


def analysis_tools(interface: Mapping[str, Any], schema: Mapping[str, Any],
                   only: Iterable[str] = ()) -> list[MethodTool]:
    """A tool for every analysis request the description gives a level, a person's alone left
    out; with `only`, for those that match a pattern. A request with a params definition
    (`opRunParams` for `op.run`) has it as its schema; any other has the names of its params and
    the words `schema/PROTOCOL.md` says of them, which the description carries."""
    patterns = tuple(only)
    defs = schema.get('$defs', {})
    tools = []
    for entry in interface['analysis']['agent_methods']:
        method, level = entry['name'], entry['min_level']
        if level is None or patterns and not any(fnmatch.fnmatchcase(method, p)
                                                 for p in patterns):
            continue
        first, *rest = method.replace('_', '.').split('.')
        named = first + ''.join(word.capitalize() for word in rest) + 'Params'
        known = named in defs
        # a request with no definition has the names its description lists, of any type, and what
        # must be given is in the words: the service checks each request whole
        top = input_schema({'$ref': f'#/$defs/{named}'} if known else {
            'type': 'object', 'properties': {each: {} for each in entry.get('names', ())}}, defs)
        text = (f'The sds/1 method {method} on the analysis service; seat level {level} or above '
                'for an agent client.')
        if method == interface['analysis']['operations_called_by']:
            text += (' It runs the operation "op" with "params" on the open project; each '
                     'operation has a level of its own, and catalog_list describes them.')
        elif not known:
            said = entry.get('params')
            text += (' It takes no params.' if said == '`{}`' else
                     f' Params, "?" after one that may be left out: {said}.' if said else
                     ' Its params are in schema/PROTOCOL.md.')
        if isinstance(top.get('description'), str):
            text += f' Params: {top["description"]}'
        tools.append(MethodTool(name=tool_name(method), method=method, description=text,
                                input_schema=top))
    return tools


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
