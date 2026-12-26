"""Which test module runs an issued specification, and the part of its setup
the specification fills, as a test series names and hands over both.

**The module** (`modules_for`) follows from the kind of the specification and
the controls it is tested at. Where more than one can take it, all of them are
given and a person chooses: a random spectrum is played by Random and by Mixed
Mode alike, and several controls with no cross terms by one shaker on an
average or by several shakers.

**The setup** (`setup_of`) is what the module's own seed (`io.seeds.seed`)
fills, less what is said of it at the time: its `notes`, and the names the
project has for things, which a rename changes. So one specification gives one
setup, by content, whenever it is made. `sets` go into the module's
configuration in order; `protective` are the bands an operator types; `imports`
are stored by the control service first. A setup is named by its SHA-256 in the
canonical form of an article model's header (`core.canonical.shared_digest`).

**What is of one computer is left out**, so that it changes no hash. A seed
writes a reference too large for a setup, or one to be imported, as a folder
among the computer's temporary files. Two keys hold such a folder, and neither
is in a setup: `path` in the `params` of one of `imports`, whose entry has the
`sha256` of the file that was in the folder in its place, and `path` in a
`value` of `sets` whose `kind` is 'file', which has that `sha256` already. The
`path` beside a `value` is where the value goes, and stays. The folder itself
is removed: whoever runs the setup has the module's seed written again from the
specification its `origin` names by checksum, and refuses a file of another
hash.
"""

from __future__ import annotations

import copy
import os
import shutil
from collections import ChainMap
from collections.abc import Mapping, Sequence
from typing import Any

#: each module a series can name, with its name on the screens. One no seed
#: fills (`seeded`) can be named; its setup is then blank, with why
MODULES = {
    'random': 'Random', 'sine': 'Sine', 'srs': 'SRS', 'classical_shock': 'Classical Shock',
    'twr': 'TWR', 'mixed': 'Mixed Mode', 'mimo_random': 'MIMO Random', 'mimo_sine': 'MIMO Sine',
    'mimo_shock': 'MIMO Shock', 'mimo_mixed': 'MIMO Mixed Mode', 'mimo_twr': 'MIMO TWR',
    'playback': 'Playback'}


def seeded(module: str) -> bool:
    """Whether an issued specification fills a setup of the module."""
    from ..io.seeds import FILLS

    return module in FILLS


def modules_for(specification: Any, controls: Sequence[str], tones: bool = False
                ) -> tuple[str, ...]:
    """The modules that can run a specification at these controls, none for
    one no module runs. `tones` says that it was issued with sines, which the
    modules that would leave them out are not given for."""
    from .data import ShockSpecification, Specification, TimeHistory, autospectrum
    from .sine import SineSweepSpecification

    several = len(controls) > 1
    if isinstance(specification, ShockSpecification):
        return ('srs', 'mimo_shock') if several else ('srs',)
    if isinstance(specification, SineSweepSpecification):
        return ('mimo_sine',) if several else ('sine',)
    if isinstance(specification, TimeHistory):
        if specification.known_dim(0) == 'voltage':
            return ('playback',)
        return ('mimo_twr',) if several else ('classical_shock', 'twr')
    if not isinstance(specification, Specification):
        return ()
    more = tones or bool(getattr(specification, 'narrowbands', ()))
    crossed = any(not autospectrum(specification, k) for k in range(specification.num_records))
    single = () if crossed else ('mixed',) if more else ('random', 'mixed')
    shakers = () if not (several or crossed) else (
        ('mimo_mixed',) if more else ('mimo_random', 'mimo_mixed'))
    return single + shakers


def _unnamed(value: Any, names: Mapping[str, str]) -> Any:
    """`value` with each name that is a project's own for an object put as
    what the object is by its hash: a `name`, one of `objects`, and the one in
    a `signal`, 'object:<name>:record:<number>'. The `name` of a part of a
    mixed test, or beside a `signal`, is a label of what is in the object, and
    stays, whatever the project calls its objects."""
    if isinstance(value, Mapping):
        if value.get('path') == 'parts':
            return copy.deepcopy(dict(value))
        if value.get('path') == 'title':
            # a seed titles the test after the specification
            return {**value, 'value': names.get(value['value'], value['value'])}
        out = {}
        for key, each in value.items():
            if key == 'name' and isinstance(each, str) and 'signal' not in value:
                out[key] = names.get(each, each)
            elif key == 'objects' and isinstance(each, (list, tuple)):
                out[key] = [names.get(one, one) if isinstance(one, str) else one for one in each]
            elif key == 'signal' and isinstance(each, str) and each.startswith('object:'):
                name, record, number = each.removeprefix('object:').rpartition(':record:')
                out[key] = f'object:{names.get(name, name)}{record}{number}'
            else:
                out[key] = _unnamed(each, names)
        return out
    if isinstance(value, (list, tuple)):
        return [_unnamed(each, names) for each in value]
    return copy.deepcopy(value)


def _placeless(part: Mapping[str, Any]) -> dict[str, Any]:
    """A seed's `sets`, `protective` and `imports` with no folder of this
    computer in them (the module text says which keys), and each temporary
    folder the seed wrote removed. A ValueError says which reference to be
    imported has no hash to know it by."""
    from ..io.drive_convert import read_reference
    from ..io.setup_convert import REFERENCE_PREFIX

    folders: list[Any] = []

    def without(value: Any) -> Any:
        if isinstance(value, Mapping):
            if value.get('kind') == 'file' and 'path' in value:
                folders.append(value['path'])
                value = {key: each for key, each in value.items() if key != 'path'}
            return {key: without(each) for key, each in value.items()}
        if isinstance(value, (list, tuple)):
            return [without(each) for each in value]
        return value

    try:
        sets = [{**each, 'value': without(each['value'])} for each in part['sets']]
        imports = []
        for each in part['imports']:
            params, kept = dict(each.get('params', {})), {}
            if 'path' in params:
                folders.append(params.pop('path'))
                kept = {'sha256': read_reference(folders[-1]).sidecar['sha256']}
            imports.append({**each, 'params': params, **kept})
    finally:
        for folder in map(str, folders):
            for place in (folder, os.path.dirname(folder)):
                if os.path.basename(place).startswith(REFERENCE_PREFIX):
                    shutil.rmtree(place, ignore_errors=True)
    return {'sets': sets, 'protective': part['protective'], 'imports': imports}


def setup_of(objects: Any, name: str, module: str, controls: Sequence[str] = ()
             ) -> dict[str, Any]:
    """The part of a module's setup an issued specification fills.

    Parameters
    ----------
    objects : Project
        The project that holds it.
    name : str
        The specification, by its name there.
    module : str
        One of `MODULES`.
    controls : sequence of str, optional
        The control set it is tested at, where a tailoring chose some of its
        gauges; all of them when omitted.

    Returns
    -------
    dict
        `module`, `sets`, `protective` and `imports`, as `io.seeds.seed` gives
        them, and `origin`: `kind` 'seed', the `checksum` of the
        specification, what it `fills`, `also` (the checksum of tones read
        with it) and `issued` (its `revision` and `record_sha256`).

    Raises
    ------
    ValueError
        With why there is none: no seed fills the module, or the module does
        not take this specification.
    """
    from ..io import seeds
    from .canonical import plain
    from .data import Psd
    from .tailoring_classes import controlled, controls_of

    if module not in MODULES:
        raise ValueError(f'there is no test module {module!r}')
    if not seeded(module):
        raise ValueError(f'nothing fills a {MODULES[module]} setup from a specification yet')
    if name not in objects:
        raise ValueError(f'{name} is not in the project')
    held, checksum = objects, seeds.checksum(objects[name])
    if controls and isinstance(objects[name], Psd) \
            and list(controls) != controls_of(objects[name]):
        held = ChainMap({name: controlled(objects[name], controls)}, objects)
    part = seeds.seed(held, name, module)
    filled = _placeless(part)
    origin, issued = part['origin'], part['origin'].get('issued')
    also = [{'checksum': each['checksum']} for each in origin.get('also', ())]
    # the document is the title again, and both are the project's own name for the specification
    filled['sets'] = [each for each in filled['sets'] if each['path'] != 'specification.document']
    names = {name: f'Specification {checksum[:12]}',
             **{each['value']: f'Specification {checksum[:12]}' for each in filled['sets']
                if each['path'] == 'title'},
             **{each['object']: f'Tones {each["checksum"][:12]}'
                for each in origin.get('also', ())}}
    return plain({
        'module': module, **{key: _unnamed(filled[key], names)
                             for key in ('sets', 'protective', 'imports')},
        'origin': {'kind': 'seed', 'checksum': checksum, 'fills': origin['fills'],
                   **({'also': also} if also else {}),
                   **({'issued': {key: issued[key] for key in ('revision', 'record_sha256')}}
                      if issued else {})}})
