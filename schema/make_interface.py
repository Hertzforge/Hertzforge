"""Write the analysis part of the protocol description file, `schema/interface.json`.

    python schema/make_interface.py

The analysis service's interface version and its operations, read from its operation registry
(`hertzforge.service.server.OPERATIONS`, what `catalog.list` sends): each one's id,
workspace and param names, and for a Specify operation, which an agent drives a derivation
with, its stage and its whole form (`specify_part`). Every other member of the file is the control part,
written by `cargo run -p sds-control --example interface` and kept here as it is.
Needs the hertzforge package installed (`pip install -e .`).
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
PATH = HERE / 'interface.json'

#: a row of the protocol description's request tables: the methods, and the params of each
_ROW = re.compile(r'^\| ((?:`[a-z_.]+`(?:, )?)+) \| ((?:[^|\\]|\\.)*?) \|', re.MULTILINE)
#: a string of a JSON text, or a number in it written with an exponent
_STRING_OR_EXPONENT = re.compile(r'"(?:[^"\\]|\\.)*"|(-?)([0-9.]+)e([-+])([0-9]+)')


def specify_part() -> dict:
    """The Specify workspace: its stages in order with the operations offered at each (and the
    kinds of event an operation is for, when not every kind), and each operation's title,
    summary and params as `catalog.list` sends them."""
    from hertzforge.core.environment import KINDS
    from hertzforge.service.ops_environment import STAGE_LABELS, STAGE_OPERATIONS
    from hertzforge.service.server import OPERATIONS

    offered = {each.op for offers in STAGE_OPERATIONS.values() for each in offers}
    return {
        'kinds': [{'kind': kind, 'specified_by': words} for kind, words in KINDS.items()],
        'stages': [{'stage': stage, 'label': STAGE_LABELS[stage],
                    'operations': [{'id': each.op, **({'kinds': list(each.kinds)}
                                                      if each.kinds else {})}
                                   for each in offers]}
                   for stage, offers in STAGE_OPERATIONS.items()],
        'operations': [{'id': op.id, 'title': op.title, 'summary': op.summary,
                        'params': [param.to_json() for param in op.params],
                        **({'previews': True} if op.previews else {}),
                        **({'commits': op.commits} if op.commits else {})}
                       for op in OPERATIONS if op.id in offered],
    }


def _keys(written: str) -> list[str]:
    """The names of an object written as the description writes one, `{"name","part"?}`: those
    of its first level alone."""
    depth, out = 0, []
    for found in re.finditer(r'[{\[]|[}\]]|"(\w+)"', written):
        if found[1] and depth == 1:
            out.append(found[1])
        elif not found[1]:
            depth += 1 if found[0] in '{[' else -1
    return out


def methods_part() -> list[dict]:
    """Each request method, with the level an agent client needs (null: a person's alone), what
    `PROTOCOL.md` says of its params (`params`, null where no table has it) and their names
    (`names`). One asked for a form's values takes the params of the operations the form is of."""
    from hertzforge.service.agent_levels import METHODS
    from hertzforge.service.server import OPERATIONS

    said = {name: params.replace('\\|', '|')
            for names, params in _ROW.findall((HERE / 'PROTOCOL.md').read_text(encoding='utf-8'))
            for name in re.findall('`([^`]+)`', names)}
    forms: dict[str, list[str]] = {}
    for op in OPERATIONS:
        for method in {param.suggest for param in op.params if param.suggest}:
            forms.setdefault(method, []).extend(param.name for param in op.params)
    return [{'name': name, 'min_level': level, 'params': said.get(name),
             'names': list(dict.fromkeys(
                 [key for written in re.findall('`({[^`]*})`', said.get(name, ''))
                  for key in _keys(written)] + forms.get(name, [])))}
            for name, level in sorted(METHODS.items())]


def analysis_part() -> dict:
    """The `analysis` member, from the analysis service's operation registry, with the level
    an agent client needs for each operation and each request method (`agent_levels`; null: a
    person's alone), and the names in the data folder no agent client may name (`agent_kept`),
    which a Rust test holds the control service's own list to."""
    from hertzforge.service.agent_levels import NAMES
    from hertzforge.service.agent_levels import OPERATIONS as LEVELS
    from hertzforge.service.agent_paths import KEPT, RECOVERY_SUFFIX, SIMULATED
    from hertzforge.service.protocol import INTERFACE
    from hertzforge.service.server import OPERATIONS

    return {
        # the analysis service's own: the file's top-level `interface` is the control service's
        'interface': INTERFACE,
        'operations_called_by': 'op.run',
        'operation': {'$ref': 'protocol.schema.json#/$defs/operation'},
        'operations': [
            {'id': op.id, 'workspace': op.workspace,
             'params': [param.name for param in op.params],
             'min_level': LEVELS.get(op.id)}
            for op in OPERATIONS
        ],
        'agent_levels': [{'level': level, 'name': name} for level, name in NAMES.items()],
        'agent_methods': methods_part(),
        'agent_kept': {'names': [{'name': name, 'what': what} for name, what in KEPT.items()],
                       'simulated': SIMULATED, 'recovery_suffix': RECOVERY_SUFFIX},
        'specify': specify_part(),
    }


def _exponent(found: re.Match) -> str:
    """A number `json` wrote with an exponent, as serde_json writes it: a negative exponent has
    no zero before it, and one of -5 is written out. The rest of what matches is kept."""
    sign, digits, way, power = found.groups()
    if way != '-':
        return found.group()  # a string, or an exponent both write alike
    if int(power) == 5:
        return f'{sign}0.0000{digits.replace(".", "")}'
    return f'{sign}{digits}e-{int(power)}'


def text(file: dict) -> str:
    """The file's text, as the control part's generator writes it: its numbers too, since a Rust
    test holds the committed text to the one serde_json writes."""
    written = json.dumps(file, indent=2, ensure_ascii=False, allow_nan=False)
    return _STRING_OR_EXPONENT.sub(_exponent, written) + '\n'


def generated(existing: dict) -> dict:
    """`existing` with its `analysis` member generated anew, last."""
    out = {k: v for k, v in existing.items() if k != 'analysis'}
    out['analysis'] = analysis_part()
    return out


def main() -> int:
    if not PATH.exists():
        print(f'{PATH} is missing; write the control part first with '
              'cargo run -p sds-control --example interface', file=sys.stderr)
        return 1
    existing = json.loads(PATH.read_text(encoding='utf-8'))
    PATH.write_text(text(generated(existing)), encoding='utf-8')
    print(f'wrote {PATH}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
