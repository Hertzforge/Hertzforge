"""A request that would leave a signature not standing asks first.

A signature on a test series holds the hash of what it covers, so any change to that leaves it not
standing, whichever request made it. Each request that changes a project is therefore looked at
once it is done and before it is kept (`hand_edits.running`): where a signature that stood no
longer does, a person is asked, by a refusal of the code `voids_signature` that names the
signatures and why, and sends the request again with `void_signatures` true to go on. The result
then says first what no longer stands. An agent cannot confirm it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hertzforge.core.derivation import being_replayed
from hertzforge.core.test_series import PHASES, TestSeries
from hertzforge.core.wording import when_said

from . import acting
from . import views as v
from .protocol import refused

#: the member of a request that confirms it
CONFIRM = 'void_signatures'
CODE = 'voids_signature'
#: the title of the reading a result begins with where a signature went
TITLE = 'Signatures That No Longer Stand'


def standing(project: Mapping[str, Any]) -> dict[int, tuple[str, TestSeries, dict[str, str]]]:
    """The signatures that stand: by series, each phase with who signed it and when."""
    out = {}
    for name, each in project.items():
        if isinstance(each, TestSeries):
            signed = {phase: f'{held["by"]}, {when_said(held["at"])}' for phase in PHASES
                      for held in [each.signed(phase)]
                      if held is not None and not each.not_standing(project, phase)}
            if signed:
                out[id(each)] = name, each, signed
    return out


def lost(before: Mapping[int, tuple[str, TestSeries, dict[str, str]]], project: Mapping[str, Any]
         ) -> list[str]:
    """What stood and no longer does, a sentence to a signature: whose, on what, and why."""
    there, out = {id(each) for each in project.values()}, []
    for key, (name, was, signed) in before.items():
        # the object, whatever it is now called, or the one that took its name, as an undo leaves
        now = was if key in there else project.get(name)
        for phase, by in signed.items():
            gone = not isinstance(now, TestSeries) or now.signed(phase) is None
            why = (['it is taken out of the project'] if not isinstance(now, TestSeries) else
                   now.not_standing(project, phase))
            if why or gone:
                out.append(f'{name}, signed on {PHASES[phase]} by {by}: '
                           + '; '.join(why or ['the signature is gone']))
    return out


def ask(before: Mapping[int, tuple[str, TestSeries, dict[str, str]]], project: Mapping[str, Any]
        ) -> list[str]:
    """`lost`, which is refused unless a person confirmed it."""
    gone = lost(before, project) if before and being_replayed() is None else []
    if not gone:
        return []
    agent, said = acting.agent(), '; '.join(gone)
    if agent is not None:
        raise refused(f'this would leave a signature not standing, which is for a person to '
                      f'decide; agent "{agent}" may not. {said}. Tell the person: what you would change '
                      'and why, and that they make the change and sign again', 'person_only')
    if not acting.may_void():
        raise refused(f'This leaves {"a signature" if len(gone) == 1 else "signatures"} not '
                      f'standing. {said}. Nothing was changed. Go on, and sign again after, or '
                      'leave it as it is', CODE)
    return gone


def said_first(gone: list[str], out: Any) -> Any:
    """A result with what no longer stands before all else, where it is a list of views."""
    if not gone or not isinstance(out, list):
        return out
    return [v.reading(TITLE, [*v.notes(gone, 'warn'), v.row(
        'Next', 'Sign again with Sign Test Series once the series is as it is to be', None,
        'info')]), *out]
