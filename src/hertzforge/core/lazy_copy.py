"""Copies of plain data that are made as they are read.

A record gives its steps as copies, so that nothing outside it can change
it. A derivation of hundreds of steps is read hundreds of times for one
question, and most readings look at one or two fields of a step. A copy
from here copies a level only when that level is read.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any, Self

__all__ = ['LazyCopy', 'lazy_copy']


def lazy_copy(value: Any) -> Any:
    """A copy of dicts and lists of plain data, free of the original: what
    is changed in one is not changed in the other. Each dict in it is a
    `LazyCopy`, which copies what it holds when it is read. The original's
    own values are to be replaced and not changed where they stand while a
    copy is in use, or the copy may show the change."""
    kind = type(value)
    if kind is dict or kind is LazyCopy:
        return LazyCopy(value)
    if kind is list:
        return [lazy_copy(each) for each in value]
    if kind is tuple:
        return tuple(lazy_copy(each) for each in value)
    if kind in _WHOLE:
        return value
    return copy.deepcopy(value)


#: kinds with nothing in them to copy
_WHOLE = frozenset({str, int, float, bool, type(None), complex, bytes})


class LazyCopy(dict):
    """A dict that copies each value it was made from when it is read
    (`lazy_copy`). It is equal to, and saved as, the plain dict."""

    __slots__ = ('_own',)

    def __init__(self, of: dict[Any, Any]) -> None:
        if type(of) is LazyCopy:
            of._read_all()
        super().__init__()
        dict.update(self, dict.items(of))
        #: the keys whose values are this copy's own already
        self._own: set[Any] = set()

    def __getitem__(self, key: Any) -> Any:
        value = dict.__getitem__(self, key)
        if type(value) in _WHOLE or key in self._own:
            return value
        value = lazy_copy(value)
        dict.__setitem__(self, key, value)
        self._own.add(key)
        return value

    def _read_all(self) -> LazyCopy:
        for key in list(dict.keys(self)):
            self[key]
        return self

    def get(self, key: Any, default: Any = None) -> Any:
        """The value of `key`, or `default`."""
        return self[key] if key in self else default  # noqa: SIM401 (this is that method)

    # overridden so that dict(), ** and json read through it
    def __iter__(self) -> Iterator[Any]:
        return dict.__iter__(self)

    def values(self) -> Any:
        """The values, each a copy."""
        return dict.values(self._read_all())

    def items(self) -> Any:
        """The keys with their values, each a copy."""
        return dict.items(self._read_all())

    def __setitem__(self, key: Any, value: Any) -> None:
        self._own.add(key)
        dict.__setitem__(self, key, value)

    def pop(self, key: Any, *default: Any) -> Any:
        """Take `key` out and give its value."""
        self._read_all()
        return dict.pop(self, key, *default)

    def popitem(self) -> tuple[Any, Any]:
        """Take the last key out and give it with its value."""
        self._read_all()
        return dict.popitem(self)

    def setdefault(self, key: Any, default: Any = None) -> Any:
        """The value of `key`, set to `default` where there is none."""
        if key not in self:
            self[key] = default
        return self[key]

    def update(self, *others: Any, **more: Any) -> None:
        """Set each key given."""
        for key, value in dict(*others, **more).items():
            self[key] = value

    def __or__(self, other: Any) -> dict[Any, Any]:
        return dict(self) | other

    def __ror__(self, other: Any) -> dict[Any, Any]:
        return other | dict(self)

    def __ior__(self, other: Any) -> Self:          # type: ignore[misc]
        self.update(other)
        return self

    def copy(self) -> dict[Any, Any]:
        """A plain dict of the same values."""
        return dict(self)

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[Any, Any]:
        return {key: copy.deepcopy(value, memo) for key, value in dict.items(self)}

    def __reduce__(self) -> tuple[Any, ...]:
        return dict, (), None, None, iter(self.items())
