"""Results kept by the content they were read from.

A derivation asks for the hash of the same objects hundreds of times, and a
hash (`core.environment.content_hash`) is taken of an object as saving
writes it, which costs far more than reading the object. What is kept here
is kept under a digest of everything the object holds, arrays included. So
an object changed in place, by whatever means, is read again, and nothing
has to say that it changed.
"""

from __future__ import annotations

import copy
import hashlib
import os
import pickle
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

__all__ = ['Remembered', 'held_digest']


#: the bytes of a long array digested at a time, so that several are at once: a project of
#: recordings holds gigabytes, all read to know that none of it changed. This project's own
PIECE = 8 << 20
#: what digests them, kept because starting it costs more than most arrays do
_AT_ONCE = ThreadPoolExecutor(min(8, os.cpu_count() or 1), thread_name_prefix='digest')


def _of_buffer(raw: memoryview) -> bytes | memoryview:
    """A buffer as it goes into a digest: itself, or the digests of its pieces, in order."""
    if raw.nbytes <= PIECE:
        return raw
    return b''.join(_AT_ONCE.map(
        lambda at: hashlib.sha256(raw[at:at + PIECE]).digest(), range(0, raw.nbytes, PIECE)))


def held_digest(obj: Any) -> bytes | None:
    """A digest of all an object holds in memory, its kind included.

    Two objects with one digest hold the same; one object may have two, by
    the order it came to hold things in. It is for this session alone and
    is never saved. None for an object that cannot be read so, such as one
    that holds an open file.
    """
    hasher = hashlib.sha256()

    def take(buffer: pickle.PickleBuffer) -> None:
        with buffer.raw() as raw:
            hasher.update(raw.nbytes.to_bytes(8, 'little'))
            hasher.update(_of_buffer(raw))

    try:
        rest = pickle.dumps(obj, protocol=5, buffer_callback=take)
    except Exception:  # noqa: BLE001 (any object may refuse, each in its own way)
        return None
    hasher.update(b'rest')
    hasher.update(rest)
    return hasher.digest()


class Remembered:
    """The latest `most` results, each under the content it was read from."""

    def __init__(self, most: int) -> None:
        self.most: int = int(most)
        self._held: OrderedDict[Any, Any] = OrderedDict()
        self._lock = threading.Lock()

    def of(self, obj: Any, read: Callable[[], Any], *also: Any) -> Any:
        """What `read` gives of `obj`, from memory while the object and
        `also` are what they were. A copy, so a caller may change it."""
        return self.under(held_digest(obj), read, *also)

    def under(self, digest: bytes | None, read: Callable[[], Any], *also: Any) -> Any:
        """`of`, for an object whose `held_digest` is at hand."""
        if digest is None:
            return read()
        key = (digest, *also)
        with self._lock:
            if key in self._held:
                self._held.move_to_end(key)
                return copy.deepcopy(self._held[key])
        found = read()
        with self._lock:
            self._held[key] = copy.deepcopy(found)
            while len(self._held) > self.most:
                self._held.popitem(last=False)
        return found
