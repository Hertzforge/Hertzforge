"""A refused step changes nothing.

An operation adds what it made and then records its step, and the record may refuse the step: by
then the object is in the project, or has taken the place of the one that was there. An operation
held by `whole` puts the project back when its run does not finish, whatever stopped it, and every
request that changes a project is held the same way (`hand_edits.running`)."""

from __future__ import annotations

import dataclasses
import functools
import re
from collections.abc import Callable, Iterable
from typing import Any

from ..core.as_it_was import as_it_was
from .descriptors import Operation
from .param_lists import with_lists
from .protocol import ProtocolError
from .same_record import counted_once
from .unused_params import says_unused


def whole(run: Callable[..., Any]) -> Callable[..., Any]:
    """An operation's `run`, which leaves the project as it was unless it finishes."""
    @functools.wraps(run)
    def held_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        put_back = as_it_was(project)
        try:
            return run(project, params, *args, **kwargs)
        except BaseException:                          # a request that is cancelled too
            put_back()
            raise
    return held_run


def _in_words(operation: Operation) -> Callable[[str], str]:
    """What a refusal calls the operation's params: a name in brackets after its label is left
    out, and one that stands alone is its label."""
    labels = {each.name: each.called for each in operation.params}
    bracketed = re.compile(r' \(`?(' + '|'.join(map(re.escape, labels)) + r')`?\)') if labels else None
    codes = [name for name in labels if '_' in name]
    alone = re.compile(r'(?<![\w."\'])(' + '|'.join(map(re.escape, codes)) + r')(?![\w="\'])') \
        if codes else None

    def said(text: str) -> str:
        if bracketed:
            text = bracketed.sub('', text)
        return alone.sub(lambda found: labels[found[1]], text) if alone else text
    return said


def says_words(operation: Operation) -> Callable[..., Any]:
    """The operation's `run`, whose refusals name a field as its form does."""
    run, said = operation.run, _in_words(operation)

    @functools.wraps(run)
    def held_run(*args: Any, **kwargs: Any) -> Any:
        try:
            return run(*args, **kwargs)
        except ProtocolError as error:
            error.message = said(error.message)
            error.args = (error.message, *error.args[1:])
            raise
    return held_run


def all_whole(operations: Iterable[Operation]) -> tuple[Operation, ...]:
    """The operations, each held to `whole`, to saying what it was sent and did not use, and to
    counting a record once (`same_record.counted_once`)."""
    held = (counted_once(dataclasses.replace(with_lists(each), run=says_unused(each)))
            for each in operations)
    return tuple(dataclasses.replace(each, run=whole(says_words(each))) for each in held)
