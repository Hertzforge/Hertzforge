"""Read files one after another and write down how much memory each took: the program
`test_reader_memory.py` runs, apart from the tests, since the most a process has held can only
be asked of the process.

    python reads_memory.py FOLDER

It reads every file of FOLDER by name as Hertzforge does and prints a line of JSON for each. The
memory is its own and that of the process that checks files for it (`io.apart`), which end with
it. It stops itself, in words, before `MOST` bytes: a reader that lost its bound does not take
the computer with it."""

import json
import os
import resource
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path

from hertzforge import io
from hertzforge.io import apart_worker

#: this program stops past this, bytes
MOST = 2 * 2**30


def now():
    """The memory this process and its children hold now, bytes."""
    listing = subprocess.run(['ps', '-axo', 'pid=,ppid=,rss='], capture_output=True, text=True,
                             check=True).stdout
    mine = str(os.getpid())
    rows = [line.split() for line in listing.splitlines()]
    return 1024 * sum(int(rss) for pid, parent, rss in rows if mine in (pid, parent))


def watch():
    while True:
        if now() > MOST:
            print(json.dumps({'stopped': f'over {MOST} bytes'}), flush=True)
            os._exit(3)
        time.sleep(0.02)


def held():
    """The most this process has held, bytes. The package's own reading: on Linux
    `getrusage` carries over the most the process that started this one had held, which is
    the test worker's gigabytes."""
    return apart_worker.held()


def main(folder):
    warnings.simplefilter('ignore')
    threading.Thread(target=watch, daemon=True).start()
    for path in sorted(Path(folder).iterdir()):
        before = held()
        try:
            io.import_file(str(path))
            said = ''
        except ValueError as refusal:
            said = str(refusal)
        except BaseException as error:  # noqa: BLE001 - what is looked for
            said = f'RAISED {type(error).__name__}: {error}'
        print(json.dumps({'file': path.name, 'said': said, 'grew': held() - before,
                          'most': held()}), flush=True)
    from hertzforge.io import apart
    apart._walker.let_go()
    unit = 1 if sys.platform == 'darwin' else 1024
    print(json.dumps({'file': 'the checking process', 'said': '', 'grew': 0,
                      'most': unit * resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}),
          flush=True)


if __name__ == '__main__':
    main(sys.argv[1])
