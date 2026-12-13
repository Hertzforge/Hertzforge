"""Write the analysis part of the protocol description file, `schema/interface.json`.

    python schema/make_interface.py

The analysis service's interface version and its operations, read from its operation registry
(`hertzforge.service.server.OPERATIONS`, what `catalog.list` sends): each one's id,
workspace and param names. Every other member of the file is the control part,
written by `cargo run -p sds-control --example interface` and kept here as it is.
Needs the hertzforge package installed (`pip install -e .`).
"""

from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
PATH = HERE / 'interface.json'


def analysis_part() -> dict:
    """The `analysis` member, from the analysis service's operation registry, with the level
    an agent client needs for each operation and each request method (`agent_levels`; null: a
    person's alone)."""
    from hertzforge.service.agent_levels import METHODS, NAMES
    from hertzforge.service.agent_levels import OPERATIONS as LEVELS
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
        'agent_methods': [{'name': name, 'min_level': level}
                          for name, level in sorted(METHODS.items())],
    }


def text(file: dict) -> str:
    """The file's text, as the control part's generator writes it."""
    return json.dumps(file, indent=2, ensure_ascii=False) + '\n'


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
