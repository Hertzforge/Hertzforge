"""What the tests of a drawn page ask: whether there is a Chrome to draw it, and how large the
picture came out."""

from __future__ import annotations

import struct
from pathlib import Path

from hertzforge.record import RecordError, find_chrome


def chrome() -> str | None:
    """The Chrome a page is drawn in, or None where there is none."""
    try:
        return find_chrome()
    except RecordError:
        return None


def png_size(path: Path) -> tuple[int, int]:
    """The width and height a PNG says it has, in pixels."""
    head = path.read_bytes()[:24]
    assert head[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', head[16:24])
