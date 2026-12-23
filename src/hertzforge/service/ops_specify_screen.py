"""The Screen and Reduce stages of the Specify workspace: the checks on measured records, what
is done about each thing found, and the spectra the later stages read.

Screen Data makes a copy of each record on its true time, '<record> Screened', which holds its
mask and its findings (`core.screen_record`), and leaves the record itself alone. Apply Action
works on that copy. Screening the record again makes the copy afresh, which undoes every
action. Reduce Data averages over what the mask leaves and says in the step's quality how much
that was.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from hertzforge.core import screen_record as kept
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import TimeHistory
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.screening import (
    FILL_SAMPLES,
    LEAST_FRAMES,
    TREND_ORDER,
    Repair,
    Repaired,
    SharedSignal,
    align,
    check_spikes,
    fill_gap,
    high_pass,
    masked_cpsds,
    masked_psds,
    remove_trend,
    replace_spikes,
    screen,
    with_repair,
)
from hertzforge.core.shock_environment import highest_high_pass, reduce_event, salvage
from hertzforge.core.specify_findings import ACTIONS, SpecifyFinding, plain
from hertzforge.core.srs import DEFAULT_Q
from hertzforge.core.time_mask import TimeMask, on_time_grid, runs_of

from . import acting
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .ops_environment import INSIDE, label_words, step_of
from .parsing import parse_id_runs
from .protocol import bad_request, core_refusals, refused
from .waterfalls import axes

SCREEN, APPLY, REDUCE = ('project.screen_data', 'project.apply_finding_action',
                         'project.reduce_data')

#: what a record is read as: the checks to run on it (`core.screening.SIGNALS`)
SIGNALS = {'random': 'random', 'tones': 'periodic', 'shock': 'transient',
           'pyroshock': 'transient'}
SIGNAL_LABELS = {'random': 'Random', 'tones': 'Tones', 'shock': 'Shock', 'pyroshock': 'Pyroshock'}

#: the frame a record with no averaging of its own is given, in seconds, and the shortest one
#: suggested, in samples. This project's own
FRAME_S, SHORTEST_FRAME = 1.0, 16
#: sub-frames to a stretch of a maximax spectrum, half overlapped. This project's own
SUB_FRAMES = 8
#: channels up to which the cross terms are kept without being asked for. This project's own
MATRIX_CHANNELS = 16
#: the share of a record that is data below which leaving it out is suggested. This project's own
LEAST_VALID = 0.5
#: curves and plots one answer draws
MOST_CURVES, MOST_PLOTS = 24, 6

ACTION_LABELS = {
    'mask': 'Mask', 'interpolate': 'Repair: Straight Line', 'remove_mean': 'Remove Mean',
    'detrend': 'Detrend', 'high_pass': 'High-Pass', 'align': 'Align', 'keep': 'Leave',
    'reject_channel': 'Leave Out Channel', 'reject_record': 'Leave Out Record',
    'limit_band': 'Limit Band', 'maximax': 'Maximax', 'overlap': 'Overlap Frames',
    'shorten_frames': 'Shorten Frames', 'drop_channel': 'Leave Out Costliest Channel',
    'drop_cross_terms': 'Drop Cross Terms', 'split': 'Split', 'state_interval': 'State Interval'}
#: what a finding can propose that is done elsewhere, and where
ELSEWHERE = {
    'split': 'cut each steady stretch out with Truncate and add it to an event of its own',
    'state_interval': 'screen the record again with its sample interval stated'}


# ---- which records --------------------------------------------------------------------------


def _kind(project: Any, name: str) -> str:
    from . import projects

    return projects.kind_of(project[name])


def _event(project: Any, derivation: str) -> dict[str, Any] | None:
    """The event a derivation is of, None where the project has it no more."""
    if not derivation:
        return None
    record = project[derivation]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if not isinstance(life, Environment):
        return None
    return next((each for each in life.events if each['name'] == record.event), None)


def _screened_as(project: Any, derivation: str) -> dict[str, str]:
    """{record: the screened copy of it this derivation made last}."""
    if not derivation:
        return {}
    return {here['name']: there['name'] for step in project[derivation].steps
            if step['operation'] == SCREEN
            for here, there in zip(step['reads'], step['produced'], strict=True)
            if there['name'] in project}


def _named(project: Any, params: Mapping[str, Any], screened: bool) -> tuple[list[str], list[str]]:
    """The time histories an operation is to read, and a note for each source of the event it
    cannot. Those named, or with none named every one of the derivation's event; `screened`
    takes the screened copy of a source in place of it."""
    more = [name.strip() for name in params['more'].split('\n') if name.strip()]
    if params['source']:
        names = [params['source'], *more]
    elif more:
        raise bad_request('name the first record, or none for every source of the event')
    else:
        event = _event(project, params['derivation'])
        if event is None:
            raise refused('name a time history, or the derivation whose event\'s sources are '
                          'to be read')
        held = [source['object'] for source in event['sources']]
        copies = _screened_as(project, params['derivation']) if screened else {}
        names = [copies.get(name, name) for name in held if name in project
                 and _kind(project, name) == 'time_history']
        notes = [f'{name} is not in the project.' if name not in project else
                 f'{name} is not a time history, so there are no samples to check or to average.'
                 for name in held if copies.get(name, name) not in names]
        if not names:
            raise refused(f'{event["name"]} has no time history among its sources')
        return names, notes
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if _kind(project, name) != 'time_history':
            raise refused(f'{name} is not a time history')
    if len(set(names)) != len(names):
        raise refused('a record is named twice')
    return names, []


def _settled(params: Resolved, names: Sequence[str], **values: Any) -> Resolved:
    """The params with the records and the settings that a blank stood for, so that the step
    says what was read and a replay, which has no event, reads the same."""
    return params.with_values({**params, 'source': names[0], 'more': '\n'.join(names[1:]),
                               **values})


def _signal(project: Any, params: Mapping[str, Any]) -> str:
    if params['signal']:
        return params['signal']
    event = _event(project, params['derivation'])
    return 'shock' if event is not None and event['kind'] == 'shock' else 'random'


def _fact(label: str, value: str, status: Any = 'info') -> dict[str, Any]:
    return v.row(label, value, None, status)


# ---- screening ------------------------------------------------------------------------------


def _narrowed(finding: SpecifyFinding, signal: str) -> SpecifyFinding:
    """A finding with no action a pyroshock may not be given: of the repairs it takes a
    high-pass alone, since any other can hide that the record is not valid."""
    if signal != 'pyroshock':
        return finding
    never = ('interpolate', 'remove_mean', 'detrend')
    if finding.default_action in never:                       # no check proposes one of these
        finding = replace(finding, default_action='review', person_only=True)
    return replace(finding, actions=tuple(a for a in finding.actions if a not in never))


def screen_record(history: TimeHistory, name: str, signal: str, *, highest: float = 0.0,
                  lowest: float = 0.0, quiet: tuple[float, float] | None = None,
                  full_scale: float = 0.0, interval: float = 0.0,
                  shared: Sequence[tuple[int, int]] = ()
                  ) -> tuple[TimeHistory, dict[str, Any]]:
    """One record on its true time with what `core.screening.screen` found in it, and that
    (`core.screen_record`)."""
    history = kept.without_screen(history)
    known = None
    if interval > 0.0:
        history, known = on_time_grid(history, sample_interval=interval)
    if full_scale > 0.0 and len(set(history.ordinate_dim)) > 1:
        raise refused(f'{name} holds channels of several quantities, and one range does not '
                      'hold for them all')
    said = screen(history, signal=SIGNALS[signal], names=[name],
                  full_scales=[full_scale] if full_scale > 0.0 else None,
                  quiet=None if quiet is None else [quiet],
                  masks=None if known is None else [known],
                  shared=[SharedSignal((0, a), (0, b)) for a, b in shared],
                  lowest_frequency=lowest if lowest > 0.0 else None)
    placed, mask, used = said.records[0], said.masks[0], said.averagings[0]
    findings = []
    for finding in said.findings:
        more = {}
        if finding.kind == 'spike':
            marks = check_spikes(placed, mask).mask
            more['runs'] = [[r.first, r.stop] for r in marks.runs(finding.channel)]
        findings.append(kept.finding_as_held(_narrowed(finding, signal), **more))
    rate = None if mask is None else mask.sample_rate
    if rate is not None and highest > rate / 5.0:
        raise refused(f'a shock response spectrum of {name} is read to a fifth of its sample '
                      f'rate, {rate / 5.0:.4g} Hz, not {highest:.4g} Hz')
    held = {'signal': signal, 'findings': findings, 'repairs': [], 'dropped': [],
            'mask': None if mask is None else mask.as_dict(),
            'bands': plain(said.bands[0]),
            'averaging': None if used is None else plain(
                {f: getattr(used, f) for f in used.__dataclass_fields__}),
            'averaging_from': said.averaging_from[0], 'skipped': list(said.skipped),
            # a shock is read to a tenth of its rate unless told otherwise
            'highest': highest if highest > 0.0 or rate is None else rate / 10.0}
    return kept.with_screen(placed, held), held


def _held_elsewhere(project: Any, name: str, derivation: str) -> str:
    """Another derivation that names this object, or this one where it is issued; ''."""
    return next((each for each, obj in project.items() if isinstance(obj, DerivationRecord)
                 and (each != derivation or obj.frozen)
                 and any(entry['name'] == name for step in obj.steps
                         for entry in (*step['reads'], *step['produced']))), '')


def _put(project: Any, source: str, made: TimeHistory, derivation: str) -> str:
    """Add a screened copy, or put it in place of the one there is. A copy that another
    derivation read stays as it was read, and a new one is made beside it."""
    base = f'{source} Screened'
    for name in [each for each in project if each == base or each.startswith(f'{base} (')]:
        if kept.screen_of(project[name]) is not None \
                and not _held_elsewhere(project, name, derivation):
            project.check_not_issued(name)
            project._carry_label(made, [source])
            project[name] = made
            return name
    return project._derive(source, made, base)


def _judged(name: str, held: Mapping[str, Any], label: str | None,
            channels: Sequence[str]) -> dict[str, Any]:
    """A step's quality entry of a screened record."""
    mask = kept.mask_of(held)
    out = kept.channels_out(held)
    used = [k for k in range(len(channels)) if k not in out]
    notes = [f'{kept.finding_of(each).describe()} '
             f'{"Chosen" if each["action"] else "Default"}: {ACTIONS[kept.stands(each)]}'
             for each in held['findings']]
    notes += [f'Not checked: {said}' for said in held['skipped']]
    if kept.left_out(held):
        notes.insert(0, 'The record is left out.')
    return {'record': name, 'channels': [channels[k] for k in used],
            'share_valid': None if mask is None or not used
            else mask.take(used).share_valid(),
            'repairs': plain(held['repairs']), 'bands_not_valid': {
                channels[k]: spans for k, spans in kept.bands_of(held).items()},
            'notes': notes, 'source': label}


def _labels(history: TimeHistory) -> list[str]:
    return [history.record_label(k) for k in range(history.num_records)]


def _found(name: str, held: Mapping[str, Any]) -> dict[str, Any]:
    """The table of a screened record's findings: each with its size, what stands for it, and
    what may be chosen."""
    rows = []
    for number, each in enumerate(held['findings'], 1):
        finding = kept.finding_of(each)
        size = '' if finding.measured is None else ' '.join(
            part for part in (f'{finding.measured:.4g}', finding.unit, finding.measure) if part)
        if finding.limit is not None:
            size += f' (limit {finding.limit:.4g})'
        where = [f'{a:.4g} s' if a == b else f'{a:.4g} to {b:.4g} s' for a, b in finding.times[:3]]
        where += [f'{a:.4g} to {b:.4g} Hz' for a, b in finding.bands[:3]]
        more = len(finding.times[3:]) + len(finding.bands[3:])
        state = ('Chosen: ' + _action(each['action']) if each['action'] else
                 'A person chooses' if finding.person_only else
                 'Proposed, not applied' if each['default_action'] in kept.TO_APPLY else
                 'In force')
        rows.append([str(number), finding.title, finding.channel_name, size,
                     '; '.join(where) + (f'; {more} more' if more else ''),
                     _action(finding.default_action),
                     ', '.join(_action(a) for a in finding.actions), state, finding.effect])
    return v.table(f'Found in {name}',
                   ('Finding', 'What', 'Channel', 'Measured', 'Where', 'Default action',
                    'Also allowed', 'State', 'Effect'), rows)


def _action(action: str) -> str:
    return ACTION_LABELS.get(action, action.replace('_', ' ').capitalize())


def _said_of_screen(name: str, held: Mapping[str, Any], label: str | None) -> list[dict]:
    mask = kept.mask_of(held)
    why = kept.left_out(held)
    waits = len(kept.waiting(held))
    rows = [_fact('Read as', SIGNAL_LABELS[held['signal']]),
            _fact('Data', label_words(label)),
            _fact('Valid in every channel', 'Not known' if mask is None
                  else f'{100.0 * mask.share_valid():.4g} %'),
            _fact('Findings', str(len(held['findings']))),
            _fact('Waiting for an answer', str(waits), 'warn' if waits else 'info')]
    if why:
        rows.append(_fact('Left out', why, 'warn'))
    rows += v.notes([f'Not checked: {each}' for each in held['skipped']])
    return [v.reading(name, rows), _found(name, held)]


def _pairs(text: str, name: str, count: int) -> list[tuple[int, int]]:
    out = []
    for line in filter(str.strip, text.split('\n')):
        ids = parse_id_runs(line, 'a channel')
        if len(ids) != 2 or not all(1 <= each <= count for each in ids):
            raise refused(f'{line.strip()!r} is not two channels of {name}, which has {count}')
        out.append((ids[0] - 1, ids[1] - 1))
    return out


def screen_data(project: Any, params: Resolved) -> list[dict]:
    """`project.screen_data`: every check on each record named, or on each time history of the
    derivation's event, kept with a copy of the record on its true time."""
    names, notes = _named(project, params, screened=False)
    signal = _signal(project, params)
    params = _settled(params, names, signal=signal)
    first, stop = params['quiet_from_s'], params['quiet_to_s']
    if stop and not stop > first:
        raise bad_request('the quiet stretch ends after it begins')
    views = []
    with step_of(project, SCREEN, params, 'screen',
                 {'source': names[:1], 'more': names[1:]}) as step:
        made = []
        # all of them before any goes in, so one refused leaves nothing behind
        for name in names:
            history = project[name]
            with core_refusals():
                made.append(screen_record(
                    history, name, signal, highest=params['highest_hz'],
                    lowest=params['lowest_hz'], quiet=(first, stop) if stop else None,
                    full_scale=params['full_scale'], interval=params['interval_s'],
                    shared=_pairs(params['shared'], name, history.num_records)))
        with project.journal_as(f'# Screen Data on {names!r} is not replayable'):
            for name, (history, held) in zip(names, made, strict=True):
                with core_refusals():
                    added = _put(project, name, history, params['derivation'])
                step.produced.append(added)
                step.quality.append(_judged(name, held, history.source, _labels(history)))
                views += _said_of_screen(added, held, history.source)
        step.note = ' '.join(notes)
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


def show_findings(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.screen_findings`: what a screened record holds. Nothing is changed."""
    history = project[params['data']]
    return _said_of_screen(params['data'], _screen(params['data'], history), history.source)


def _screen(name: str, history: TimeHistory) -> dict[str, Any]:
    held = kept.screen_of(history)
    if held is None:
        raise refused(f'{name} was not screened, or its samples were changed since; screen it '
                      'first')
    return held


# ---- one action on one finding --------------------------------------------------------------


def suggested_corner(samples: int, rate: float, signal: str, highest: float) -> tuple[float, str]:
    """A high-pass corner in Hz, and why: ten over the record's length, and for a shock no
    higher than its ceiling (`highest_high_pass`)."""
    corner = 10.0 * rate / samples
    why = f'ten over the record\'s length of {samples / rate:.4g} s'
    if signal in ('shock', 'pyroshock'):
        most = highest_high_pass(highest)
        if corner > most:
            return most, (f'the highest a shock read to {highest:.4g} Hz takes: {why} would be '
                          f'{corner:.4g} Hz, which can hide a zero shift')
    return corner, why


class _Work:
    """A screened record while actions are applied to it: its samples, its mask and its screen,
    copies until the operation puts them back."""

    def __init__(self, name: str, history: TimeHistory, params: Mapping[str, Any]) -> None:
        self.name, self.params = name, params
        self.held: dict[str, Any] = _screen(name, history)
        self.history: TimeHistory = history
        self.mask: TimeMask | None = kept.mask_of(self.held)
        self.signal: str = self.held['signal']
        self.notes: list[str] = []
        self.made: list[Repair] = []

    def finding(self, number: int) -> dict[str, Any]:
        if not 1 <= number <= len(self.held['findings']):
            raise refused(f'{self.name} has findings 1 to {len(self.held["findings"])}, not '
                          f'{number}')
        return self.held['findings'][number - 1]

    def apply(self, number: int, action: str) -> None:
        """Do `action` about one finding, or refuse it."""
        held = self.finding(number)
        finding = kept.finding_of(held)
        allowed = [a for a in (finding.default_action, *finding.actions) if a != 'review']
        # leaving a whole record out is open to any finding of it
        if action not in (*allowed, 'reject_record'):
            raise refused(f'finding {number}, {finding.title.lower()}, takes '
                          f'{", ".join(map(_action, dict.fromkeys((*allowed, "reject_record"))))}'
                          f', not {_action(action)}')
        if finding.person_only and acting.agent() is not None:
            raise refused(f'finding {number}, {finding.title.lower()}, is a person\'s to settle: '
                          'no default does', 'person_only')
        if held.get('done'):
            raise refused(f'finding {number} was settled by {_action(held["action"])}, which '
                          'changed the record; screen the record again to undo it')
        if action in ELSEWHERE:
            raise refused(f'{_action(action)} is not done here: {ELSEWHERE[action]}')
        if self.mask is None and action not in ('reject_record', 'keep'):
            raise refused(f'{self.name} could not be read, so there is nothing to work on')
        if action == 'keep' and self.mask is None:
            raise refused(f'{self.name} could not be read, so it cannot be used as it is')
        done = getattr(self, f'_{action}', None)
        held['done'] = bool(done(finding, held)) if done is not None else False
        held['action'] = action

    # ---- what each action does; True where it changed the samples, the mask or the averaging

    def _channels(self, finding: SpecifyFinding) -> list[int]:
        return (list(range(self.history.num_records)) if finding.channel is None
                else [finding.channel])

    def _put(self, channel: int, repaired: Repaired) -> bool:
        self.history, self.mask, repair = with_repair(self.history, self.mask, channel, repaired)
        self.made.append(repair)
        return True

    def _values(self, channel: int) -> tuple[np.ndarray, np.ndarray]:
        return np.real(self.history.ordinate[channel]), self.mask.valid[channel]

    def _unmoved(self, channel: int) -> None:
        """Spikes and frames were found by sample, and aligning moves the samples."""
        name = self.history.record_label(channel)
        if any(r.kind == 'align' and r.key == self.history.channel_key(channel)
               for r in (*kept.repairs_of(self.held), *self.made)):
            raise refused(f'{name} was aligned since it was screened, so the samples found are '
                          'not where they were; screen the record again and align it last')

    def _mask(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        if finding.kind not in ('spike', 'kurtosis'):
            return False                                        # masked by the screen itself
        self._unmoved(finding.channel)
        if finding.kind == 'spike':
            self.mask = self.mask.mark_runs(held['runs'], 'spike', finding.channel)
            return True
        if finding.details.get('frames_over', len(finding.times)) > len(finding.times):
            raise refused(f'{finding.details["frames_over"]} frames have a high kurtosis, more '
                          'than a finding lists: leave the channel out, or leave it as it is '
                          'and derive the test by a method that keeps the peaks')
        start, rate = self.mask.start, self.mask.sample_rate
        self.mask = self.mask.mark_runs(
            [(round((a - start) * rate), min(round((b - start) * rate), self.mask.samples))
             for a, b in finding.times], 'user', finding.channel)
        return True

    def _keep(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        if finding.kind in ('flat', 'dead'):
            self.mask = self.mask.clear(np.ones(self.mask.samples, bool), finding.channel,
                                        ('flat',))
            return True
        if finding.kind == 'noise_floor':
            self.held['bands'].pop(str(finding.channel), None)
            return True
        return False

    def _interpolate(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        pyro = self.signal == 'pyroshock'
        if finding.kind == 'spike':
            self._unmoved(finding.channel)
            x, ok = self._values(finding.channel)
            return self._put(finding.channel, replace_spikes(
                x, held['runs'], ok, widen=self.params['widen'], pyroshock=pyro))
        if pyro:
            raise refused('no gap in a pyroshock is filled')
        filled = left = 0
        for channel in self._channels(finding):
            done = (self._salvaged(channel) if self.signal == 'shock'
                    else self._bridged(channel, finding.kind))
            if done is not None:
                self._put(channel, done)
                filled += len(done.repair.runs)
            left += sum(r.reason in ('gap', 'missing') for r in self.mask.runs(channel))
        if not filled:
            raise refused(f'no run of missing samples here is of {self.params["longest"]} samples '
                          'or shorter with data on both sides; they stay masked')
        if left:
            self.notes.append(f'Still masked: {left} run{"s" * (left != 1)} of missing samples, '
                              f'longer than {self.params["longest"]} samples or beside other '
                              'masked ones.')
        return True

    def _bridged(self, channel: int, kind: str) -> Repaired | None:
        """The short runs of a channel that are missing and nothing else. One that touches a
        clipped or a held sample is not bridged: the line would start from it."""
        x, ok = self._values(channel)
        done = fill_gap(x, ok, method='linear', longest=self.params['longest'])
        codes = self.mask.codes[channel]
        missing = TimeMask.empty(self.mask.samples, self.mask.sample_rate, 1)
        flags = np.ones(self.mask.samples, bool)
        only = missing.mark(flags, 'gap').mark(flags, 'missing').codes[0, 0]
        runs = [run for run in done.repair.runs if not np.any(codes[run[0]:run[1]] & ~only)]
        if not runs:
            return None
        values, valid = np.array(x, dtype=float), ok.copy()
        for a, b in runs:
            values[a:b], valid[a:b] = done.values[a:b], True
        return Repaired(values, valid, replace(
            done.repair, runs=tuple(runs), samples=sum(b - a for a, b in runs)))

    def _salvaged(self, channel: int) -> Repaired | None:
        """A shock's gaps by the rule of its events (`shock_environment.salvage`)."""
        _x, ok = self._values(channel)
        shocks = self.history.shocks or ()
        if not shocks:
            raise refused('a gap in a shock is filled inside a marked event alone; mark the '
                          'shocks of the record and screen it again')
        rate, history, held = self.mask.sample_rate, self.history, self.mask.valid
        runs = []
        for shock in shocks:
            a, b = shock.bounds(rate)
            here = [(a + r.first, a + r.stop) for r in runs_of(~ok[a:b])]
            if here:
                history, held = salvage(history, shock, str(history.response_dof[channel]), held)
                runs += here
        if not runs:
            return None
        return Repaired(np.real(history.ordinate[channel]), held[channel], Repair(
            'interpolate', sum(b - a for a, b in runs), runs=tuple(runs),
            settings={'method': 'linear', 'of': 'the events of a shock'}))

    def _remove_mean(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._trend(finding, 0)

    def _detrend(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._trend(finding, self.params['order'])

    def _trend(self, finding: SpecifyFinding, order: int) -> bool:
        if self.signal == 'pyroshock':
            raise refused('a pyroshock takes a high-pass alone: taking a trend out can hide a '
                          'zero shift')
        return self._put(finding.channel, remove_trend(*self._values(finding.channel),
                                                       order=order))

    def _high_pass(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        rate, highest = self.mask.sample_rate, self.held['highest']
        shock = self.signal in ('shock', 'pyroshock')
        corner = self.params['corner_hz']
        if not corner:
            corner, why = suggested_corner(self.mask.samples, rate, self.signal, highest)
            self.notes.append(f'High-passed at {corner:.4g} Hz, {why}.')
        x, ok = self._values(finding.channel)
        # a shock and a pyroshock are held to one ceiling
        return self._put(finding.channel, high_pass(
            x, rate, ok, corner=corner, pyroshock=shock, highest=highest if shock else None))

    def _align(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        x, ok = self._values(finding.channel)
        self.notes.append(f'Only {finding.channel_name} was moved. Every channel its recorder '
                          'took is late by as much: name each with the reference to move it.')
        return self._put(finding.channel, align(x, finding.details['skew_seconds'],
                                                self.mask.sample_rate, ok))

    def _drop_channel(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        worst = finding.details.get('costliest_channel')
        if worst is None:
            raise refused('no one channel costs the frames, so leaving one out gains none')
        self.held['dropped'] = sorted({*self.held['dropped'], int(worst)})
        return True

    def _overlap(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._average(overlap=0.5)

    def _shorten_frames(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        used = replace(kept.averaging_of(self.held), overlap=0.5)
        channels = [k for k in range(self.history.num_records)
                    if k not in kept.channels_out(self.held)]
        length, frames = _frames_for(self.mask, channels, used.frame_length)
        if frames < LEAST_FRAMES:
            self.notes.append(f'Even at {length} samples to a frame there are {frames} frames.')
        return self._average(frame_length=length, overlap=0.5)

    def _average(self, **changed: Any) -> bool:
        used = replace(kept.averaging_of(self.held), **changed)
        used = used.filled(self.mask.samples, self.mask.sample_rate)
        self.held['averaging'] = plain({f: getattr(used, f) for f in used.__dataclass_fields__})
        self.notes.append(f'Frames of {used.frame_length} samples, '
                          f'{100.0 * used.overlap:.3g} % overlapped.')
        return True

    def finished(self) -> TimeHistory:
        """The record with what was done in it."""
        if self.mask is not None:
            self.held['mask'] = self.mask.as_dict()
        self.held['repairs'] += [kept.rounded(each.as_dict()) for each in self.made]
        return kept.with_screen(self.history, self.held)


def _frames_for(mask: TimeMask, channels: Sequence[int], longest: int) -> tuple[int, int]:
    """The longest frame of `longest` samples, or that halved, with `LEAST_FRAMES` whole ones
    half overlapped, and how many there are; the shortest where none has as many."""
    common, length = mask.take(channels).common(), int(longest)
    while True:
        frames = int(common.frame_starts(length, max(length // 2, 1)).size)
        if frames >= LEAST_FRAMES or length // 2 < SHORTEST_FRAME:
            return length, frames
        length //= 2


def apply_action(project: Any, params: Resolved) -> list[dict]:
    """`project.apply_finding_action`: one action on the findings numbered, all of them or
    none."""
    name = params['data']
    numbers = list(dict.fromkeys(parse_id_runs(params['findings'], 'a finding')))
    if not numbers:
        raise bad_request('number the findings to act on')
    issued = _held_elsewhere(project, name, params['derivation'])
    if issued and project[issued].frozen:
        raise refused(f'{name} was read by {issued}, which is issued, and does not change; '
                      'screen its record again, which makes a new copy')
    with core_refusals():
        project.check_not_issued(name)
    with step_of(project, APPLY, params, 'screen', {'data': [name]}) as step:
        work = _Work(name, project[name], params)
        with core_refusals():
            for number in numbers:
                work.apply(number, params['action'])
            made = work.finished()
        with project.journal_as(f'# {_action(params["action"])} on findings {numbers} of '
                                f'{name!r} is not replayable'):
            project[name] = made
        step.produced.append(name)
        step.note = ' '.join(work.notes)
        step.quality.append({**_judged(name, work.held, made.source, _labels(made)),
                             'repairs': [each.as_dict() for each in work.made]})
    rows = [_fact(f'{_action(each.kind)}, {each.channel}',
                  f'{each.samples} samples changed, by {each.largest_change:.4g} at most')
            for each in work.made]
    done = [v.reading('Repairs', rows)] if rows else []
    if work.notes:
        done.append(v.reading('Notes', v.notes(work.notes, 'warn')))
    return [*done, *_said_of_screen(name, work.held, made.source)]


# ---- reducing -------------------------------------------------------------------------------


class _Read:
    """A record to reduce: its samples without its screen, its mask, and what is left out."""

    def __init__(self, name: str, history: TimeHistory) -> None:
        self.name, self.screen = name, kept.screen_of(history)
        bare = kept.without_screen(history)
        self.why: str = '' if self.screen is None else kept.left_out(self.screen)
        #: what is not settled, as the step's quality holds it, and how many entries have it
        self.findings: list[dict[str, Any]] = []
        self.told: int = 0
        self.notes: list[str] = []
        self.mask: TimeMask | None
        if self.screen is None:
            self.history, self.mask = on_time_grid(bare)
            for k, row in enumerate(self.history.ordinate):
                self.mask = self.mask.mark(~np.isfinite(row) & self.mask.valid[k], 'missing', k)
            self.out: dict[int, str] = {}
            finding = SpecifyFinding.of(
                'not_screened', record_name=name,
                effect='No check was made on it: only the samples its times or its values show '
                       'to be missing were left out.', details={'samples': self.mask.samples})
            self.holds(finding)
        else:
            self.history, self.mask = bare, kept.mask_of(self.screen)
            self.out = kept.channels_out(self.screen)
            open_ = kept.waiting(self.screen)
            for _number, finding, _said in open_:
                self.holds(finding)
            if open_:
                self.notes.append('Reduced with findings not settled: '
                                  + ', '.join(str(number) for number, *_rest in open_))
        self.channels: list[int] = [k for k in range(self.history.num_records) if k not in self.out]
        labels = _labels(self.history)
        self.notes += [f'{labels[k]} left out: {why}' for k, why in self.out.items()]
        self.repairs: tuple[Repair, ...] = () if self.screen is None else kept.repairs_of(self.screen)
        self.bands: dict[int, list[Any]] = {} if self.screen is None else kept.bands_of(self.screen)

    def holds(self, finding: SpecifyFinding, severity: str = 'blocks') -> None:
        """Record a finding as open. One whose default action was not taken blocks an issue
        whoever may settle it."""
        self.findings.append({**replace(finding, record_name=self.name).as_dict(),
                              'severity': severity})

    def chosen(self, action: str) -> bool:
        return self.screen is not None and any(
            each['action'] == action for each in self.screen['findings'])

    @property
    def shock(self) -> bool:
        return self.screen is not None and SIGNALS[self.screen['signal']] == 'transient'

    def averaging(self, frame_s: float, overlap: float) -> tuple[Averaging, str]:
        """The averaging to use, over the whole record, and where it came from."""
        rate, samples = self.mask.sample_rate, self.mask.samples
        own = (self.history.averaging if self.screen is None
               else kept.averaging_of(self.screen))
        if frame_s > 0.0:
            window = {} if own is None else {'window': own.window, 'detrend': own.detrend,
                                             'window_parameter': own.window_parameter}
            used, said = Averaging(round(frame_s * rate), overlap=overlap / 100.0,
                                   **window), 'given'
        elif own is not None:
            used, said = own, 'the record\'s own'
            if self.screen is not None:
                said = {'default': 'the default'}.get(self.screen['averaging_from'], said)
        else:
            used, said = Averaging(max(min(round(FRAME_S * rate), samples), 2),
                                   overlap=0.5), 'the default'
        if used.frame_length > samples:
            raise refused(f'{self.name} holds {samples} samples, and a frame is '
                          f'{used.frame_length}')
        return replace(used, start=0.0, frames=1).filled(samples, rate), said

    def judged(self, quality: Mapping[str, Any], of: str) -> dict[str, Any]:
        """A quality entry of a step, naming the record it was read from."""
        said = {**quality, 'record': self.name, 'spectrum': of,
                'notes': [*quality.get('notes', ()), *self.notes]}
        # each once, in the first entry after it was found
        new, self.told = self.findings[self.told:], len(self.findings)
        return {**said, 'findings': new} if new else said


def _maximax(read: _Read, averaging: Averaging, stretch_s: float, given: bool
             ) -> tuple[Any, list[dict[str, Any]], Averaging, str]:
    """The highest, at each line, of the spectra of short stretches half overlapped, each one
    an average over frames the mask leaves whole. Unless a frame length was `given`, there are
    `SUB_FRAMES` end to end in a stretch."""
    rate, samples = read.mask.sample_rate, read.mask.samples
    size = min(round(stretch_s * rate), samples)
    length = averaging.frame_length
    if not given:
        length = min(length, max(size // SUB_FRAMES, SHORTEST_FRAME))
    if length > size:
        raise refused(f'a stretch of {stretch_s:g} s of {read.name} is {size} samples, too few '
                      'for a spectrum')
    used = replace(averaging, frame_length=length, overlap=0.5, start=0.0, frames=1)
    whole = masked_psds(read.history, read.mask, used.filled(samples, rate),
                        channels=read.channels, repairs=read.repairs, bands=read.bands)
    each = replace(used, frames=used.most_frames(size, rate))
    starts = range(0, samples - size + 1, max(size // 2, 1))
    top, least = np.full(whole.spectrum.ordinate.shape, -np.inf), [0] * len(read.channels)
    dof = np.full(len(read.channels), np.inf)
    count, most = [0] * len(read.channels), 0
    for k, channel in enumerate(read.channels):
        for first in starts:
            stop = first + size
            there = read.mask.frame_starts(length, used.hop, first=first, stop=stop,
                                           channel=channel).size
            # a stretch the mask took more than half of says little: too few frames, and the
            # highest of many poor estimates is the noise of the estimate
            if there < max(each.frames // 2, 1):
                continue
            one = masked_psds(read.history, read.mask, replace(each, start=first / rate),
                              channels=[channel])
            top[k] = np.maximum(top[k], np.real(one.spectrum.ordinate[0]))
            dof[k] = min(dof[k], float(one.spectrum.statistical_dof[0]))
            least[k] = there if not count[k] else min(least[k], there)
            count[k] += 1
        most = max(most, len(starts))
        if not count[k]:
            raise refused(f'the mask leaves no stretch of {stretch_s:g} s of '
                          f'{read.history.record_label(channel)} half whole')
    spectrum = whole.spectrum
    spectrum.ordinate[:] = top
    spectrum.statistical_dof = dof
    entries = []
    for k, quality in enumerate(whole.quality):
        held = quality.as_dict()
        said = (f'maximax: the highest of {count[k]} of {most} stretches of {size / rate:.4g} s, '
                f'half overlapped, each an average of {least[k]} frames or more. The highest of '
                'several estimates reads high, the more so the fewer frames each has')
        entries.append({**held, 'frames': int(least[k]), 'equivalent_frames': float(dof[k]) / 2.0,
                        'frames_unmasked': int(each.frames), 'stretches': count[k],
                        'stretches_unmasked': most, 'notes': [*held['notes'], said]})
    return spectrum, entries, used, f'{size / rate:.4g} s stretches'


def _keeping_marks(spectrum: Any, history: TimeHistory, channels: Sequence[int] | None,
                   how: str) -> None:
    """Begin a spectrum's comments as its record's begin, which is where a table and a model's
    prediction are marked, and say how it was made."""
    own = [str(text or '').strip() for text in kept.own_comments(history)]
    texts = ([own[k] for k in channels] if channels is not None
             and len(channels) == spectrum.num_records
             else [next((text for text in own if text), '')] * spectrum.num_records)
    spectrum.comment = [f'{text}; {how}' if text else how for text in texts]


def _density(read: _Read, kind: str, params: Mapping[str, Any]
             ) -> tuple[Any, list[dict[str, Any]], str]:
    """(the spectrum, a quality entry for each of its channels or one of the matrix, the
    settings in words)."""
    used, said = read.averaging(params['frame_s'], params['overlap'])
    if kind == 'maximax':
        spectrum, entries, used, more = _maximax(read, used, params['stretch_s'],
                                                  params['frame_s'] > 0.0)
        said = more
    else:
        call = masked_cpsds if kind == 'matrix' else masked_psds
        spectrum, quality = call(read.history, read.mask, used, channels=read.channels,
                                 repairs=read.repairs, bands=read.bands)
        entries = [each.as_dict() for each in quality]
    known = [] if read.screen is None else read.screen['findings']
    if kind != 'maximax' and not any(each['kind'] == 'few_averages' for each in known):
        fewest = min(entries, key=lambda each: each['frames'])
        if fewest['frames'] < LEAST_FRAMES:
            finding = SpecifyFinding.of(
                'few_averages', record_name=read.name, measured=float(fewest['frames']),
                unit='frames', measure='averaged', limit=float(LEAST_FRAMES),
                effect='Each line of the spectrum scatters by about '
                       f'{100.0 / np.sqrt(fewest["frames"]):.0f} % of itself, and an envelope of '
                       'it reads high.')
            read.holds(finding)
    words = (f'{used.frame_length} samples to a frame, {used.window}, '
             f'{100.0 * used.overlap:.3g} % overlap, {said}')
    _keeping_marks(spectrum, read.history, read.channels,
                   {'density': 'autospectral density', 'matrix': 'cross-spectral matrix',
                    'maximax': 'maximax autospectral density'}[kind] + f': {words}')
    return spectrum, [read.judged(each, kind) for each in entries], words


def _band(reads: Sequence[_Read], params: Mapping[str, Any]) -> tuple[float, float]:
    """One band for every event of every record, so that their spectra share lines."""
    top = params['high_hz'] or min(read.mask.sample_rate / 10.0 for read in reads)
    low = params['low_hz'] or max(max(1.0, *(1.0 / shock.duration for shock in read.windows))
                                  for read in reads)
    if not low < top:
        raise refused(f'the spectrum would run from {low:.4g} to {top:.4g} Hz: the shortest '
                      'event holds no cycle of the highest frequency; state the band, or mark '
                      'a longer event')
    return low, top


def _response(read: _Read, params: Mapping[str, Any], band: tuple[float, float]
              ) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """The shock response spectra of a record's events, each kind one object with a curve per
    channel and event, and a quality entry an event."""
    from hertzforge.core.data import Srs

    history = read.history
    dofs = [str(history.response_dof[k]) for k in read.channels
            if history.ordinate_dim[k] == 'acceleration']
    if not dofs:
        raise refused(f'{read.name} has no acceleration channel to read a shock from')
    other = len(read.channels) - len(dofs)
    if other:
        read.notes.append(f'{other} channels are not accelerations and were not read')
    if read.screen is not None and not read.shock:
        raise refused(f'{read.name} was screened as {SIGNAL_LABELS[read.screen["signal"]].lower()}'
                      ' data, whose checks and repairs a shock does not take; screen its record '
                      'again as a shock')
    most = highest_high_pass(band[1])
    for each in read.repairs:
        # the ceiling was held to the highest frequency stated at Screen
        if each.kind == 'high_pass' and each.settings['corner'] > most * (1.0 + 1e-5):
            raise refused(f'{read.name} was high-passed at {each.settings["corner"]:.4g} Hz, and a '
                          f'shock read to {band[1]:.4g} Hz takes {most:.4g} Hz or lower; screen '
                          'it again with that highest frequency')
    pyro = read.screen is not None and read.screen['signal'] == 'pyroshock'
    parts: dict[str, list[Any]] = {}
    entries = []
    for number, shock in enumerate(read.windows, 1):
        event = reduce_event(history, shock, per_octave=int(params['per_octave']),
                             q=params['q'], low=band[0], high=band[1], name=f'shock {number}',
                             dofs=dofs, valid=read.mask.valid, pyroshock=pyro)
        good = [k for k, dof in enumerate(event.dofs) if dof not in event.rejected]
        for kind, spectrum in event.spectra.items():
            parts.setdefault(kind, []).append((spectrum, good))
        bands: dict[str, Any] = {}
        for each in event.findings:
            if each.default_action == 'limit_band' and each.bands:
                bands.setdefault(each.channel_name, []).extend(each.bands)
        for each in event.findings:
            # the default was taken; what only a person can settle blocks an issue all the same
            read.holds(replace(each, details={**each.details, 'event': event.name}),
                       'blocks' if each.person_only else 'look')
        a, b = shock.bounds(read.mask.sample_rate)
        entries.append({
            'channels': [event.dofs[k] for k in good], 'event': event.name,
            'share_valid': float(np.mean(read.mask.valid[read.channels, a:b])),
            'repairs': [each.as_dict() for each in read.repairs], 'bands_not_valid': bands,
            'source': history.source,
            'notes': [f'{event.name}: {each.describe()} {ACTIONS[each.default_action]}'
                      for each in event.findings]
            + [f'{event.name}: {said}' for said in event.not_judged]})
    if not any(good for held in parts.values() for _spectrum, good in held):
        raise refused(f'no channel of {read.name} is valid in any event: '
                      + ' '.join(note for each in entries for note in each['notes']))
    out = {}
    words = (f'Q = {params["q"]:g}, 1/{int(params["per_octave"])} octave, {band[0]:.4g} to '
             f'{band[1]:.4g} Hz, {len(read.windows)} event{"s" * (len(read.windows) != 1)}')
    for kind, held in parts.items():
        rows = [(spectrum, k) for spectrum, good in held for k in good]
        first = held[0][0]
        out[kind] = Srs(
            first.abscissa, np.array([spectrum.ordinate[k] for spectrum, k in rows]),
            response_dof=[spectrum.response_dof[k] for spectrum, k in rows],
            ordinate_dim=['acceleration'] * len(rows),
            ordinate_unit=[spectrum.ordinate_unit[k] for spectrum, k in rows],
            comment=[spectrum.comment[k] for spectrum, k in rows],
            block=[spectrum.block[k] for spectrum, k in rows], q=params['q'], kind=kind)
        out[kind].source = history.source
    return out, [read.judged(each, 'shock') for each in entries], words


SPECTRA = {'density': 'PSDs', 'matrix': 'CPSDs', 'maximax': 'Maximax PSDs'}
RESPONSES = {'maximax': 'SRS', 'positive': 'Positive SRS', 'negative': 'Negative SRS'}


def _wanted(read: _Read, spectrum: str) -> list[str]:
    """What to make of a record: what was asked for, or what it calls for."""
    if spectrum != 'random':
        if spectrum == 'matrix' and read.chosen('drop_cross_terms'):
            raise refused(f'the cross terms of {read.name} were dropped at Screen, for the time '
                          'between its channels')
        return [spectrum]
    if read.chosen('maximax'):
        read.notes.append('maximax: chosen at Screen for a level that is not steady')
        return ['maximax']
    count = len(read.channels)
    if read.chosen('drop_cross_terms'):
        read.notes.append('no cross terms: dropped at Screen')
    elif count > MATRIX_CHANNELS:
        read.notes.append(f'no cross terms: {count} channels, over the {MATRIX_CHANNELS} they are '
                          'made for unasked')
    elif count > 1:
        keys = {read.history.channel_key(k) for k in read.channels}
        if len(keys) == count:
            return ['density', 'matrix']
        read.notes.append('no cross terms: a channel is recorded more than once')
    return ['density']


def reduce_data(project: Any, params: Resolved) -> list[dict]:
    """`project.reduce_data`: the spectra of each record named, or of each time history of the
    derivation's event, its screened copy where it has one."""
    names, notes = _named(project, params, screened=True)
    spectrum = params['spectrum']
    with core_refusals():
        reads = [_Read(name, project[name]) for name in names]
    if not spectrum:
        event = _event(project, params['derivation'])
        shock = (event['kind'] == 'shock' if event is not None
                 else all(read.shock for read in reads))
        spectrum = 'shock' if shock else 'random'
    params = _settled(params, names, spectrum=spectrum)
    views, rows = [], []
    with step_of(project, REDUCE, params, 'reduce',
                 {'source': names[:1], 'more': names[1:]}) as step:
        used = []
        for read in reads:
            if not read.why and not read.channels:
                read.why = 'Every channel is left out: ' + '; '.join(
                    dict.fromkeys(read.out.values()))
            if read.why:
                notes.append(f'{read.name} was left out: {read.why}.')
                step.quality.append({**read.judged({'channels': [], 'share_used': 0.0}, ''),
                                     'notes': [f'Left out: {read.why}']})
            else:
                used.append(read)
        if not used:
            raise refused('every record is left out: ' + ' '.join(notes))
        made: list[tuple[_Read, str, Any]] = []
        with core_refusals():
            if spectrum == 'shock':
                for read in used:
                    read.windows = _windows(read)
                band = _band(used, params)
                for read in used:
                    out, entries, words = _response(read, params, band)
                    made += [(read, RESPONSES[kind], out[kind]) for kind in RESPONSES]
                    step.quality += entries
                    rows += [_row(read, 'SRS', each, words) for each in entries]
            else:
                for read in used:
                    for kind in _wanted(read, spectrum):
                        out, entries, words = _density(read, kind, params)
                        made.append((read, SPECTRA[kind], out))
                        step.quality += entries
                        rows += [_row(read, SPECTRA[kind], each, words) for each in entries]
        with project.journal_as(f'# Reduce Data on {names!r} is not replayable'):
            for read, called, out in made:
                step.produced.append(project._derive(read.name, out, f'{read.name} {called}'))
        step.note = ' '.join(notes)
    notes += [f'{entry["record"]}: {note}' for entry in step.quality
              for note in entry.get('notes', ()) if entry.get('channels')]
    drawn = [name for name in step.produced if not name.endswith(('CPSDs', 'tive SRS'))
             and not _is_matrix(project[name])]
    views += [_plot(project, name) for name in drawn[:MOST_PLOTS]]
    if len(drawn) > MOST_PLOTS:
        notes.append(f'{len(drawn) - MOST_PLOTS} more were made and are not drawn here.')
    views.append(v.table('Reduced', (
        'Record', 'Spectrum', 'Channels', 'Frames averaged', 'Frames with nothing masked',
        'Share used [%]', 'Level of frames left out [dB]', 'Settings', 'Data'), rows))
    waits = [(kept.named(kept.finding_of(each), read.name), ACTIONS[each['default_action']])
             for read in reads for each in read.findings if each['severity'] == 'blocks']
    if waits:
        views.append(v.table('Found while reducing', ('Finding', 'Default action'), waits))
    if notes:
        views.append(v.reading('Notes', v.notes(dict.fromkeys(notes), 'warn')))
    return views


def _windows(read: _Read) -> list[Any]:
    """The events of a shock record: those marked, or the whole record as one, and said."""
    from hertzforge.core.shocks import Shock

    rate, samples = read.mask.sample_rate, read.mask.samples
    if read.history.shocks:
        return [each.clipped(samples, rate) for each in read.history.shocks]
    read.notes.append('no shock is marked, so the whole record was read as one event, with no '
                      'quiet stretch ahead of it')
    return [Shock(0.0, samples / rate)]


def _is_matrix(obj: Any) -> bool:
    return bool(getattr(obj, 'reference_dof', None)) and any(
        a != b for a, b in zip(obj.reference_dof, obj.response_dof, strict=True) if a)


def _row(read: _Read, called: str, entry: Mapping[str, Any], words: str) -> list[str]:
    share, level = entry.get('share_used'), entry.get('dropped_level_db')
    return [read.name, called, ', '.join(entry['channels']),
            '' if entry.get('frames') is None else str(entry['frames']),
            '' if entry.get('frames_unmasked') is None else str(entry['frames_unmasked']),
            '' if share is None else f'{100.0 * share:.4g}',
            '' if level is None else f'{level:.3g}', words, label_words(entry.get('source'))]


def _plot(project: Any, name: str) -> dict[str, Any]:
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays, waterfall_group

    from .ops_project import _curve

    data = project[name]
    records, _left = waterfall_group(data, None)
    drawn = waterfall_arrays(data, records[:MOST_CURVES], unit_system=hz.SI, exponents=False)
    on = axes(data, drawn['drawn'][0], 'magnitude', drawn)
    lines = [_curve(data.record_label(record), 'measured', data, x, y, 'magnitude')
             for record, (x, y) in zip(drawn['drawn'], drawn['curves'], strict=True)]
    more = data.num_records - len(lines)
    return v.spectrum(name + (f', {more} of its curves not drawn' if more else ''), *on, lines)


# ---- suggesting -----------------------------------------------------------------------------


def suggested_frame(project: Any, names: Sequence[str]) -> tuple[float, str, list[list[str]]]:
    """(the frame length in seconds, why, a row per record with what is proposed for it): the
    longest that leaves `LEAST_FRAMES` frames whole in every record used, one for all of them so
    that their lines match."""
    rows, lengths, reasons = [], [], []
    for name in names:
        read = _Read(name, project[name])
        why = read.why or ('' if read.channels else 'Every channel is left out')
        valid = 0.0 if read.mask is None or not read.channels \
            else read.mask.take(read.channels).share_valid()
        if not why and valid < LEAST_VALID:
            why = f'{100.0 * valid:.3g} % of it is data in every channel'
        if why:
            rows.append([name, 'Leave out', '', '', f'{why}.'])
            continue
        rate = read.mask.sample_rate
        longest = min(round(FRAME_S * rate), read.mask.samples)
        length, frames = _frames_for(read.mask, read.channels, longest)
        reason = (f'{length / rate:.4g} s gives lines {rate / length:.4g} Hz apart and {frames} '
                  f'whole frames half overlapped, against the {LEAST_FRAMES} wanted')
        if read.mask.samples / rate < FRAME_S or length < longest:
            reason += '; a longer frame leaves fewer'
        lengths.append(length / rate)
        reasons.append(f'{name}: {reason}')
        rows.append([name, 'Use' if frames >= LEAST_FRAMES else 'Look at it: too few frames',
                     f'{length / rate:.6g}', str(frames), ' '.join([reason + '.', *_becomes(read)])])
    if not lengths:
        raise refused('no record is left to average: ' + ' '.join(f'{r[0]}: {r[4]}' for r in rows))
    at = int(np.argmin(lengths))
    return lengths[at], reasons[at], rows


def _becomes(read: _Read) -> list[str]:
    """What a record's findings say its event is to become."""
    if read.screen is None:
        return ['Not screened, so nothing is known of its level or its peaks.']
    kinds = {each['kind'] for each in read.screen['findings']
             if each['channel'] is None or each['channel'] in read.channels}
    said = []
    if 'unsteady' in kinds:
        said.append('Its level is not steady: split it into events, or take the maximax.')
    if 'kurtosis' in kinds:
        said.append('Its peaks are higher than a Gaussian test of its level gives: replicate '
                    'the record, or derive the test by damage.')
    return said


def suggest_reduction(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.suggest_reduction`: how to average each record and which to leave out, with
    the reason for each. Nothing is changed."""
    names, notes = _named(project, params, screened=True)
    with core_refusals():
        value, why, rows = suggested_frame(project, names)
    views = [v.reading('Suggested', [
        _fact('Frame length', f'{value:.6g} s'), _fact('Overlap', '50 %'),
        *v.notes([f'{why}. One frame length for every record keeps their lines the same.'])]),
        v.table('Records', ('Record', 'Suggested', 'Frame length [s]', 'Frames', 'Why'), rows)]
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


def frame_length(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.frame_length`: what the button beside Reduce Data's frame length fills in, and
    why."""
    given = {key: str(params.get(key) or '') for key in ('source', 'more', 'derivation')}
    if given['derivation'] and not isinstance(project.get(given['derivation']), DerivationRecord):
        raise refused(f'the project has no derivation {given["derivation"]!r}')
    names, _notes = _named(project, given, screened=True)
    with core_refusals():
        value, why, _rows = suggested_frame(project, names)
    return {'value': float(f'{value:.6g}'), 'reason': why}


def high_pass_corner(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.high_pass_corner`: the same for Apply Action's corner."""
    name = str(params.get('data') or '')
    if name not in project or not isinstance(project[name], TimeHistory):
        raise refused(f'the project has no time history {name!r}')
    held = _screen(name, project[name])
    mask = kept.mask_of(held)
    if mask is None:
        raise refused(f'{name} could not be read, so there is nothing to filter')
    value, why = suggested_corner(mask.samples, mask.sample_rate, held['signal'],
                                  held['highest'])
    # rounded down, so that a ceiling stays one
    scale = 10.0 ** (np.floor(np.log10(value)) - 5)
    return {'value': float(f'{np.floor(value / scale) * scale:.6g}'), 'reason': why}


RECORD = Param('source', 'Record', 'enum', options_from='objects:time_history', default='')
MORE = Param('more', 'With', 'string', default='')
SCREENED = Param('data', 'Screened record', 'enum', options_from='objects:time_history')

OPERATIONS = (
    Operation(
        id=SCREEN, title='Screen Data', workspace='specify',
        summary='Check measured records for lost, flat and clipped samples, offsets, spikes, '
                'level and noise. With no record named, every time history of the event is '
                'checked. Each gets a copy with its mask and findings; the record itself is '
                'not changed. Spikes are for you to judge and are never masked here. Screen '
                'again to undo every action.',
        params=(RECORD, MORE,
                Param('signal', 'Read as', 'enum', default='', options=(
                    Option('', 'By the event\'s kind'),
                    *(Option(key, label) for key, label in SIGNAL_LABELS.items()))),
                Param('lowest_hz', 'Lowest frequency of interest', 'number', unit='Hz',
                      default=0.0, min=0.0),
                Param('highest_hz', 'Highest frequency of a shock', 'number', unit='Hz',
                      default=0.0, min=0.0),
                Param('quiet_from_s', 'Quiet from', 'number', unit='s', default=0.0),
                Param('quiet_to_s', 'Quiet to', 'number', unit='s', default=0.0),
                Param('full_scale', 'Range either way, in SI units', 'number', default=0.0,
                      min=0.0),
                Param('interval_s', 'Sample interval, if stated', 'number', unit='s',
                      default=0.0, min=0.0),
                Param('shared', 'Channels with one signal ("1 2" to a line)', 'string',
                      default=''), INSIDE),
        outputs=('reading', 'table'), run=screen_data, edits=True),
    Operation(
        id='project.screen_findings', title='Show Findings', workspace='specify',
        summary='What a screened record holds: each finding with its size, its default action, '
                'what else may be done and what was chosen.',
        params=(SCREENED,), outputs=('reading', 'table'), run=show_findings),
    Operation(
        id=APPLY, title='Apply Action', workspace='specify',
        summary='Do one thing about the findings numbered in a screened record: mask, repair, '
                'high-pass, leave as it is, or leave the channel or the record out. A repair '
                'clears no mark it did not repair. A pyroshock takes only a high-pass, and no '
                'shock takes one over its ceiling.',
        params=(SCREENED, Param('findings', 'Findings', 'string'),
                Param('action', 'Action', 'enum', options=tuple(
                    Option(key, label) for key, label in ACTION_LABELS.items())),
                Param('corner_hz', 'High-pass corner, 0 for the one suggested', 'number',
                      unit='Hz', default=0.0, min=0.0, suggest='project.high_pass_corner',
                      shown_with=('action', 'high_pass')),
                Param('order', 'Order of the trend', 'integer', default=TREND_ORDER, min=1,
                      max=TREND_ORDER, step=1, shown_with=('action', 'detrend')),
                Param('longest', 'Longest gap to fill, in samples', 'integer',
                      default=FILL_SAMPLES, min=1, max=FILL_SAMPLES, step=1,
                      shown_with=('action', 'interpolate')),
                Param('widen', 'Widen each spike by, in samples', 'integer', default=0, min=0,
                      max=32, step=1, shown_with=('action', 'interpolate')), INSIDE),
        outputs=('reading', 'table'), run=apply_action, edits=True, previews=True),
    Operation(
        id='project.suggest_reduction', title='Suggest Settings', workspace='specify',
        summary='How to average each record and which to leave out, with the reason for each. '
                'Nothing is changed.',
        params=(RECORD, MORE, INSIDE), outputs=('reading', 'table'), run=suggest_reduction),
    Operation(
        id=REDUCE, title='Reduce Data', workspace='specify',
        summary='The spectra the later stages read, over what the mask leaves of each record: '
                'autospectral densities with the matrix of their cross terms, the maximax of a '
                'changing level, or the shock response spectra of each event. With no record '
                'named, every time history of the event is reduced. How much of each was used '
                'is recorded with the step.',
        params=(RECORD, MORE,
                Param('spectrum', 'Spectrum', 'enum', default='', options=(
                    Option('', 'By the event\'s kind'),
                    Option('random', 'Densities, as the record calls for'),
                    Option('density', 'Autospectral densities'),
                    Option('matrix', 'Cross-spectral matrix'),
                    Option('maximax', 'Maximax densities'),
                    Option('shock', 'Shock response spectra'))),
                Param('frame_s', 'Frame length, 0 for the record\'s own', 'number', unit='s',
                      default=0.0, min=0.0, suggest='project.frame_length'),
                Param('overlap', 'Overlap, with a frame length given', 'number', unit='%',
                      default=50.0, min=0.0, max=90.0, step=5.0),
                Param('stretch_s', 'Stretch of a maximax', 'number', unit='s', default=1.0,
                      min=0.001, step=0.5),
                Param('per_octave', 'Shock lines per octave', 'enum', default='12',
                      options=(Option('6', '6'), Option('12', '12'))),
                Param('q', 'Shock Q', 'number', default=DEFAULT_Q, min=0.5, max=1000.0),
                Param('low_hz', 'Shock from, 0 for the longest cycle held', 'number', unit='Hz',
                      default=0.0, min=0.0),
                Param('high_hz', 'Shock to, 0 for a tenth of the rate', 'number', unit='Hz',
                      default=0.0, min=0.0), INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=reduce_data),
)
