"""The name a person signs, accepts, approves or issues with.

A name is text, and proves nothing of who gave it. It has at least to be one a reader can see: a
zero-width space or a blank-looking letter alone names nobody, and two names that differ only in
characters nobody sees, or in how an accented letter is written, are one name."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .canonical import text
from .wording import Needs

#: letters and symbols that print as nothing
_BLANK = frozenset('\u115f\u1160\u2800\u3164\uffa0\u17b4\u17b5\u034f')
#: format characters some scripts are spelled with, kept between letters
_JOINERS = frozenset('\u200c\u200d')


def _seen(char: str) -> bool:
    """Whether a character is one to be seen by itself."""
    return char not in _BLANK and unicodedata.category(char)[0] not in 'CZM'


def unseen(char: str) -> bool:
    """Whether a character shows nothing, and is no plain space."""
    return char in _BLANK or unicodedata.category(char) in ('Cc', 'Cf', 'Co', 'Cn', 'Zl', 'Zp')


def _shown(by: Any) -> str:
    """The name without what cannot be seen and with single spaces; '' where nothing is left."""
    said = ' '.join(text(by or '').split())
    said = ''.join(char for char in said if char in _JOINERS or not unseen(char))
    return ' '.join(said.split()).strip(''.join(_JOINERS)) if any(map(_seen, said)) else ''


def _folded(by: Any) -> str:
    """The name as it is compared: in one letter case, its accents apart from their letters before
    and composed after, with no space beside a period, so that how it was typed tells nobody apart."""
    said = re.sub(r' ?\. ?', '.', _shown(by))
    return unicodedata.normalize('NFC', unicodedata.normalize('NFD', said).casefold())


def same_name(one: Any, other: Any) -> bool:
    """Whether two names are of one person as far as a name says: compared as they are kept,
    without regard to capitals or to spaces beside a period ("A.Person" is "A. Person")."""
    return _folded(one) == _folded(other)


def named(by: Any, missing: str, param: str = 'by') -> str:
    """The name as it is kept: `by` without what cannot be seen and with single spaces.

    Raises
    ------
    Needs
        With `missing` as its words and `param` as what is asked for, where nothing that can be
        seen is left."""
    said = _shown(by)
    if not said:
        raise Needs(missing, param)
    return said
