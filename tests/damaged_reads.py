"""Read one importer's file damaged in many ways, and write down what came of
each: the program `test_damaged_files.py` runs, apart from the tests, so that
a file which ends the process is one failed test and not the end of them all.

    python damaged_reads.py NAME FOLDER

It writes FOLDER/results.txt, one line of JSON a case as it is done, with the
case named before it is read so that one which ends the process is known.
"""

import json
import sys
import time
import warnings
import zlib
from pathlib import Path

import numpy as np
from importer_files import OTHERS, WRITERS

from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

FLIPS, CUTS = 20, 5


def cases(whole, seed):
    """(what was done, the bytes) of every damaged copy of a file."""
    rng = np.random.default_rng(seed)
    yield 'nothing', whole
    yield 'emptied', b''
    yield 'replaced by random bytes', rng.bytes(max(len(whole), 64))
    for at in sorted({1, *rng.integers(1, len(whole), CUTS - 1).tolist()}):
        yield f'cut to {at} bytes', whole[:at]
    for at in rng.choice(len(whole), min(FLIPS, len(whole)), replace=False):
        data = bytearray(whole)
        data[at] ^= int(rng.integers(1, 256))
        yield f'byte {at} made {data[at]}', bytes(data)


def held(project):
    """What a project holds, to see that a refusal changed none of it."""
    return ([(name, id(obj)) for name, obj in project.items()], list(project.journal),
            project.project_type, project.active_geometry, repr(project.object_groups),
            repr(project.data_index.records()), dict(project.provenance))


def main(name, folder):
    warnings.simplefilter('ignore')
    path, options = {**WRITERS, **OTHERS}[name](folder)
    importer = name.rpartition('@')[2]
    whole, results = path.read_bytes(), folder / 'results.txt'
    bad = path if path.parent.name == 'broken' else folder / f'broken{path.suffix}'
    with open(results, 'w', encoding='utf-8') as out:
        for what, data in cases(whole, zlib.crc32(name.encode())):
            bad.write_bytes(data)
            # as the file is recognized, and as the kind it is said to be; a
            # project file is imported and opened
            for asked in ({}, {**options, 'format': importer} if importer else 'opened'):
                print(json.dumps({'case': what, 'asked': asked}), file=out, flush=True)
                state = projects.OpenProject(Project('p'))
                state.project.add('Kept', TimeHistory(np.arange(4.0), np.arange(4.0), response_dof='1X+'))
                before, began = held(state.project), time.monotonic()
                try:
                    if asked == 'opened':
                        projects.open_file({'path': str(bad)})
                    else:
                        projects.import_file(state, {'path': str(bad), 'units': asked})
                    said, kept = '', True
                except ProtocolError as refusal:
                    said, kept = refusal.message, held(state.project) == before
                except BaseException as error:  # noqa: BLE001 - what is looked for
                    said, kept = f'RAISED {type(error).__name__}: {error}', True
                print(json.dumps({'said': said, 'kept': kept and not (said and state.modified),
                                  'took': time.monotonic() - began}), file=out, flush=True)


if __name__ == '__main__':
    main(sys.argv[1], Path(sys.argv[2]))
