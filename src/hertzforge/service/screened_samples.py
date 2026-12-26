"""The samples a Specify step reads of a time history in the project, after Screen Data
(`core.screen_record.samples_of`): what was masked is no number, a channel left out is not read and
a record left out is refused. Each step says in its note what it did about a masked stretch."""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Mapping, Sequence
from typing import Any

from hertzforge.core.data import TimeHistory
from hertzforge.core.screen_record import (
    Samples,
    channels_out,
    left_out,
    mask_of,
    mostly_masked,
    samples_of,
    screen_of,
)
from hertzforge.core.specify_findings import SpecifyFinding

from . import views as v
from .descriptors import Operation
from .protocol import core_refusals, refused

#: the operations outside Specify that can name a time history and use no sample of it, each with
#: what they do with it. Every other one says what Screen Data masked (`saying_what_was_masked`)
READ_NO_SAMPLE = {
    'project.dof_arrows': 'draws the directions of its channels',
    'project.set_channel_role': 'names what a channel is for',
    'project.rename_dof': 'renames a channel', 'project.rename_dofs': 'renames its channels',
    'project.link': 'links two objects', 'project.unlink': 'takes a link off',
    'project.set_basis': 'names the basis its channels are in',
    'project.place': 'puts it in a group', 'project.set_role': 'names what it is for',
    'project.name_object_group': 'names a group',
    'project.report_run_identity': 'reads what the run was',
}

#: those that leave out what was masked, each with how. The rest need every sample of the record, or
#: draw it, or look for what an instrument did to it
LEAVE_OUT = {
    'project.kurtosis': 'a moment of the samples left, whatever is between them',
    'project.time_statistics': 'moments and shares of the samples left, and their trace with a gap',
}


def screened(project: Any, name: str, channels: Sequence[int] | None = None, *,
             named: bool = False) -> tuple[Samples, list[int], list[str]]:
    """The samples of a record's channels as the screen left them, the channels read, numbered as in
    the record, and what to say of those that were not. `named` says a person asked for these
    channels by name, so one left out is refused; else it is passed over."""
    history = project[name]
    asked = list(range(history.num_records)) if channels is None else [int(k) for k in channels]
    with core_refusals():
        got = samples_of(history, asked)
    if got.whole:
        raise refused(f'Screen Data left {name} out: {got.whole}. Read another record, or keep '
                      'this one there')
    if not got.out:
        return got, asked, []
    said = '; '.join(f'{got.history.record_label(k)}: {why}' for k, why in got.out.items())
    if named or not got.used:
        raise refused(f'Screen Data left out of {name} {said}. Read another channel, or keep it '
                      'there')
    kept = [asked[k] for k in got.used]
    with core_refusals():
        return samples_of(history, kept), kept, [
            f'{name}: not read, since Screen Data left it out: {said}']


def little_left(project: Any, name: str, read: str, channels: Sequence[int] | None = None
                ) -> list[SpecifyFinding]:
    """The finding of a statistic (`read`) of a time history that Screen Data left mostly masked
    (`core.screen_record.mostly_masked`), of the channels not left out where none are given."""
    history = project.get(name)
    screen = screen_of(history) if isinstance(history, TimeHistory) else None
    if screen is None:
        return []
    with core_refusals():
        held = samples_of(history).used if channels is None else channels
    found = mostly_masked(name, mask_of(screen), held, read)
    return [] if found is None else [found]


def little_of(project: Any, name: str, channels: Sequence[int], read: str, part: str,
              within: tuple[int, int], *, called: str = '', dof: str = '') -> list[SpecifyFinding]:
    """The same of one part of a record, `within` its first sample and the one after its last:
    a shock's window, or the time a sweep takes. `called` names it where the record does not."""
    screen = screen_of(project[name])
    found = None if screen is None else mostly_masked(
        called or name, mask_of(screen), channels, read, within=within, part=part,
        channel_name=dof)
    return [] if found is None else [found]


def by_dof(project: Any, name: str, dofs: Sequence[str] = ()) -> tuple[Samples, list[str]]:
    """The same with every channel not left out, and what to say of the others; a channel left out
    that `dofs` names is refused."""
    got, kept, passed = screened(project, name)
    if passed:
        history = project[name]
        gone = [str(dof) for k, dof in enumerate(history.response_dof) if k not in kept]
        if asked := sorted(set(gone) & set(dofs)):
            raise refused(f'{passed[0]}. {", ".join(asked)} cannot be read: name another channel, '
                          'or keep it there')
    return got, passed


def unbroken(project: Any, name: str, record: int, use: str) -> Any:
    """A spectrum as it is, and a time history as the screen left it where nothing of this record
    of it is masked; `use` says what needs it whole."""
    data = project[name]
    if not isinstance(data, TimeHistory):
        return data
    # its own checks refuse a record that is not there or was not finite as measured
    if not 0 <= record < data.num_records:
        return data
    got, _kept, _passed = screened(project, name, [record], named=True)
    if masked := got.said(name):
        raise refused(f'{masked}. {use} needs an unbroken record, and a gap is not bridged: use the '
                      'PSD that Reduce Data makes of it, or a record with nothing masked')
    with core_refusals():
        return samples_of(data).history


def without_masked(project: Any, name: str) -> Any:
    """A time history with no number where Screen Data masked it, for one of `LEAVE_OUT`: as it is
    where nothing was masked, and with its channels and records that were left out, which the
    answer says."""
    history = project[name]
    if not isinstance(history, TimeHistory):
        return history
    with core_refusals():
        return samples_of(history).history


def read_as_measured(project: Any, params: Mapping[str, Any], leaves_out: bool = False
                     ) -> list[str]:
    """What Screen Data masked or left out of each time history these params name, for an
    operation that uses its samples as they were measured, or `leaves_out` the masked ones."""
    from .exports import named_in

    said = []
    for name in named_in(project, params):
        history = project[name]
        screen = screen_of(history) if isinstance(history, TimeHistory) else None
        if screen is None:
            continue
        mask, whole = mask_of(screen), left_out(screen)
        found = [f'the whole record ({whole})'] if whole else []
        if mask is not None and mask.codes.any():
            masked = f'{100.0 * (1.0 - mask.share_valid()):.3g} % of its time'
            if leaves_out:
                said.append(f'Screen Data left out {masked} of {name}, and this leaves it out too')
            else:
                found.append(masked)
        if out := channels_out(screen):
            found.append(', '.join(history.record_label(k) for k in out))
        if found:
            said.append(f'Screen Data left out {" and ".join(found)} of {name}, and this reads them '
                        'as they were measured. The Specify steps leave them out')
    return said


def saying_what_was_masked(operation: Operation) -> Operation:
    """An operation outside Specify, which says in its answer that the samples Screen Data masked
    were used, or left out (`LEAVE_OUT`), where the record it reads has any."""
    takes = any(param.verb or 'time_history' in param.kinds for param in operation.params)
    if operation.workspace == 'specify' or not takes or operation.id in READ_NO_SAMPLE:
        return operation
    run = operation.run

    @functools.wraps(run)
    def said_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        said = read_as_measured(project, params, operation.id in LEAVE_OUT)     # before it changes what it names
        views = run(project, params, *args, **kwargs)
        return [*views, v.reading('Screened Record', v.notes(said, 'warn'))] if said else views

    said_run.says_what_was_masked = True        # type: ignore[attr-defined]
    return dataclasses.replace(operation, run=said_run, outputs=tuple(
        dict.fromkeys((*operation.outputs, 'reading'))))
