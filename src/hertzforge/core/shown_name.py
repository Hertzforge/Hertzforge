"""The name an object of a project is called.

Lists, fields that take one name a line, reports and refusals all show an object's name, and a
file's name or a file's content may be where it came from. A line break would make it two names, a
mark that turns the reading direction round would show another name than it is, and a character
that prints as nothing would tell apart two objects no reader can."""

from __future__ import annotations

import unicodedata

from .person_name import _JOINERS, unseen


def shown_name(name: str) -> str:
    """`name` as it can be shown on one line: any kind of space or line break a plain space, what
    cannot be seen left out, and no space at its ends. The joiners some scripts are spelled with
    are kept between letters. '' where nothing is left."""
    if name.isprintable():
        return name.strip()
    said = ''.join(' ' if char.isspace() or unicodedata.category(char) == 'Cc' else char
                   for char in name)
    said = ''.join(char for char in said if char in _JOINERS or char == ' ' or not unseen(char))
    return said.strip(' ' + ''.join(_JOINERS))
