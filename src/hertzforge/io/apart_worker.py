"""The process that opens a file which might bring a process down (`apart`).

Run as a program and spoken to over its standard input and output, one
pickled request and its answers at a time. It lives until its input closes,
so it ends with the process that started it. It imports nothing of the
package until a job needs it: checking an HDF5 file needs only h5py, and is
ready in a fraction of the time.
"""

from __future__ import annotations

import os
import pickle
import struct
import sys
import time
from collections.abc import Callable
from typing import Any

#: a dataset is read whole here up to this size; past it, only the index of
#: its chunks is walked, since reading a long run twice would double its import
_READ_BELOW = 16 * 2**20
#: how much more a dataset may claim than the file stores for it: past what
#: deflate can pack, and with room for a small one that was never written
_PACKED, _UNWRITTEN = 2000, 64 * 2**20


class Refused(Exception):
    """What is wrong with the file, for a person."""


def _hdf5(path: str, tick: Callable[[], None]) -> None:
    import h5py
    import numpy as np

    seen = set()

    def attempt(read: Callable[[], Any]) -> None:
        # a refusal in the library's own way is the reader's to meet and to
        # word; only what does not come back is found here
        try:
            read()
        except Refused:
            raise
        except Exception:  # noqa: BLE001, S110
            pass
        tick()

    def look(item: Any) -> None:
        for name in list(item.attrs):
            attempt(lambda name=name: item.attrs[name])
        if isinstance(item, h5py.Dataset):
            attempt(lambda: values(item))

    def values(item: Any) -> None:
        if item.shape is None:
            return
        stored = item.id.get_storage_size()
        if item.nbytes > _PACKED * stored + _UNWRITTEN:
            raise Refused(f'{item.name} claims {item.nbytes:.3g} bytes and the file stores '
                          f'{stored} for it')
        if item.chunks is not None:
            item.id.get_num_chunks()
        if item.nbytes <= _READ_BELOW:
            item[()]
        elif item.dtype.hasobject:
            step = max(1, len(item) * _READ_BELOW // item.nbytes)
            for at in range(0, len(item), step):
                item[at:at + step]
                tick()
        elif item.chunks is None:
            item[(0,) * item.ndim]
            item[tuple(np.array(item.shape) - 1)]

    def walk(group: Any) -> None:
        for name in list(group):
            def visit(name: str = name) -> None:
                item = group[name]
                where = h5py.h5o.get_info(item.id)
                if (where.fileno, where.addr) in seen:
                    return
                seen.add((where.fileno, where.addr))
                look(item)
                if isinstance(item, h5py.Group):
                    walk(item)
            attempt(visit)

    with h5py.File(path, 'r') as f:
        look(f)
        walk(f)


def _netcdf(path: str, tick: Callable[[], None]) -> None:
    import netCDF4

    size = os.path.getsize(path)

    def walk(group: Any) -> None:
        for name in group.ncattrs():
            group.getncattr(name)
        for variable in group.variables.values():
            for name in variable.ncattrs():
                variable.getncattr(name)
            variable.set_auto_maskandscale(False)
            width = getattr(variable.dtype, 'itemsize', 16) or 16
            # a variable is as long as its dimensions say, and one that was written shorter is
            # filled out to them as it is read
            if variable.size * width > _PACKED * size + _UNWRITTEN:
                raise Refused(f'{variable.name} claims {variable.size * width:.3g} bytes and '
                              f'the whole file is {size}')
            if variable.size * width <= _READ_BELOW:
                variable[...]
            tick()
        for inner in group.groups.values():
            walk(inner)

    with netCDF4.Dataset(path) as ds:
        walk(ds)


def sound(tick: Callable[[], None], path: str, netcdf: bool) -> None:
    """Everything the readers would ask the HDF5 library for, asked here
    first. Returns when it all comes back, whatever the answers were."""
    import h5py

    if netcdf:
        import netCDF4  # noqa: F401 - imported before the clock starts
    tick()
    for check in ([_hdf5] if h5py.is_hdf5(path) else []) + ([_netcdf] if netcdf else []):
        try:
            check(path, tick)
        except Refused:
            raise
        except Exception:  # noqa: BLE001 - see `attempt`
            tick()


def step_parts(tick: Callable[[], None], path: str) -> Any:
    """`step.parts`, the whole of a CAD file's reading."""
    from hertzforge.io import refusals, step

    step.warm()
    tick()
    try:
        return step.parts(path)
    except Exception as error:  # noqa: BLE001 - put in words and sent back
        raise Refused(refusals.words(error)) from None


JOBS = {'sound': sound, 'step_parts': step_parts}


def serve() -> None:
    """Answer requests on standard input until it closes."""
    # what a library prints goes nowhere: the pipe carries answers only
    answers = os.fdopen(os.dup(1), 'wb')
    os.dup2(2, 1)
    asked = sys.stdin.buffer
    ticked = 0.0

    def answer(*said: Any) -> None:
        body = pickle.dumps(said, protocol=5)
        answers.write(struct.pack('<Q', len(body)) + body)
        answers.flush()

    def tick() -> None:
        nonlocal ticked
        now = time.monotonic()
        if now - ticked > 0.5:
            ticked = now
            answer('tick')

    while True:
        try:
            job, args = pickle.load(asked)
        except EOFError:
            return
        ticked = 0.0
        try:
            answer('done', JOBS[job](tick, *args))
        except Refused as said:
            answer('refused', str(said))
        except MemoryError:
            answer('refused', 'it says it holds more than this computer has memory for')


if __name__ == '__main__':
    serve()
