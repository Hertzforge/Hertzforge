"""The notches and limits a person set in a derivation, and whether a specification holds them.

A person's notch is part of what the derivation says and not of the object it was made in: that
object can be taken out and typed again, copied, or gone round from the profile before it. So what
is about to be issued is compared with every notch and limit a person set for its event, by its
levels, whatever it is called and however it was made (`undone`). One it does not hold is a finding
of the kind `person_set_undone`: it blocks an issue where an agent's act may have done it, and is a
look where the record shows that a person's step did.

A notching keeps the levels it left inside each notch (`levels_kept`), since the object it made is
written over by the next edit in place."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from . import sine_environment as sn
from . import tailoring as tl
from .article_model import ArticleModel
from .data import Psd, Specification, autospectrum
from .derivation import (
    CHECKS,
    NUMBER_OF_SHOCKS,
    SET_DURATION,
    SET_TOLERANCE,
    DerivationRecord,
    OpenFinding,
    _of,
)
from .environment import Environment, content_hash
from .ranges import digits, hertz
from .sine import SineLevel, SineSweepSpecification
from .specify_findings import first_few

KIND = 'person_set_undone'
#: one set in a derivation of another event from the same data
ELSEWHERE = 'person_set_elsewhere'
NOTCHES, SINE_NOTCH = 'project.tailor_notches', 'project.notch_sine'
#: where a notching keeps the levels it left: a list of {'low_hz', 'high_hz', 'levels': {channel:
#: [[frequency, level], ...]}}, in SI
KEPT = 'notch_levels'
#: steps that move no level of what they read
NO_LEVELS = frozenset((SET_TOLERANCE, SET_DURATION, NUMBER_OF_SHOCKS, *CHECKS,
                       'project.attach_article_model', 'project.tailor_response'))
SINES = (SineLevel, SineSweepSpecification)
Curves = dict[str, tuple[np.ndarray, np.ndarray]]


class Notching(NamedTuple):
    """A notching a person did, approved or issued, and where it is."""

    called: str
    record: DerivationRecord
    number: int                 # of the step in its record, from 1
    step: Mapping[str, Any]
    stands: bool                # False for one an agent did again or left out since

    @property
    def made(self) -> str:
        """The content of the specification it made; empty where it made none."""
        return self.step['produced'][0]['sha256'] if self.step['produced'] else ''

    @property
    def limits(self) -> dict[str, float]:
        """The response limits it was given, by gauge."""
        return limits_of(self.step)


def limits_of(step: Mapping[str, Any]) -> dict[str, float]:
    """The response limits a step was given, "102Z+: 0.2, ...", by gauge."""
    out = {}
    for each in str(step['params'].get('limits') or '').replace('\n', ',').replace(
            ';', ',').split(','):
        gauge, _colon, value = each.rpartition(':')
        if gauge.strip():
            out[gauge.strip()] = float(value)
    return out


def set_by_a_person(record: DerivationRecord, step: Mapping[str, Any],
                    operations: Iterable[str] = (NOTCHES, SINE_NOTCH)) -> bool:
    """Whether a step is a notching a person did, approved or issued."""
    return step['operation'] in operations and (record.frozen or any(
        who['by'] == 'person' or who.get('approved_by') for who in step['chosen'].values()))


def by_an_agent(step: Mapping[str, Any]) -> bool:
    """Whether an agent did a step, whoever approved it since."""
    return step.get('recorded_by', {}).get('by') == 'agent' or any(
        who['by'] == 'agent' for who in step['chosen'].values())


def _records(objects: Mapping[str, Any], own: DerivationRecord | None = None
             ) -> list[tuple[str, DerivationRecord]]:
    held = [(name, each) for name, each in objects.items() if isinstance(each, DerivationRecord)]
    return held if own is None or any(each is own for _name, each in held) else [('', own), *held]


def _left(record: DerivationRecord) -> Iterator[tuple[int, Mapping[str, Any], Mapping[str, Any]]]:
    """(its number, the step, what became of it) for each step a record had and has no more, by
    the last word of its history on it."""
    here = {_key(step) for step in record._steps}
    last = {_key(entry['step']): entry for entry in record._history if 'step' in entry}
    for key, entry in last.items():
        if key not in here:
            yield entry.get('number', 0), entry['step'], entry


def _key(step: Mapping[str, Any]) -> tuple[Any, ...]:
    """What tells a step from every other, in whichever revision it is held."""
    return (step['at'], step['operation'], *(each['sha256'] for each in step['produced']))


def notchings(objects: Mapping[str, Any], own: DerivationRecord | None = None,
              operations: Sequence[str] = (NOTCHES, SINE_NOTCH)) -> list[Notching]:
    """Every notching of a person's in a project, the first done first: those that stand in a
    derivation and those an agent did again or left out, which only a person undoes. One held in
    several revisions is said of the first asked for, `own`, and then of the first there is."""
    records = _records(objects, own)
    records.sort(key=lambda each: each[1] is not own)
    out: dict[tuple[Any, ...], Notching] = {}
    for name, record in records:
        for k, step in enumerate(record._steps):
            if set_by_a_person(record, step, operations):
                out.setdefault(_key(step), Notching(name, record, k + 1, step, True))
    for name, record in records:
        for number, step, entry in _left(record):
            if entry['by']['by'] == 'agent' and set_by_a_person(record, step, operations):
                out.setdefault(_key(step), Notching(name, record, number, step, False))
    # of two in one second, the one of the derivation asked about is the later
    return sorted(out.values(), key=lambda each: (each.step['at'], each.record is own))


class Lineage:
    """What each object of a project comes of, by the steps of every derivation and by what the
    project keeps of its copies (`made_from`)."""

    def __init__(self, objects: Mapping[str, Any], own: DerivationRecord | None = None) -> None:
        self.objects: Mapping[str, Any] = objects
        self.makers: dict[str, list[tuple[DerivationRecord, Mapping[str, Any]]]] = {}
        for _name, record in _records(objects, own):
            for step in (*record._steps, *(step for _n, step, _e in _left(record))):
                for entry in step['produced']:
                    self.makers.setdefault(entry['sha256'], []).append((record, step))

    def _links(self, name: str) -> set[str]:
        return {each['sha256'] for each in getattr(self.objects, 'made_from', {}).get(name, ())}

    def of(self, sha256: str, name: str = '') -> tuple[set[str], dict[tuple, Mapping[str, Any]]]:
        """The hashes of everything that content comes of, itself among them, and the steps that
        made them. `name` is what the project calls it, for one a copy left a link for."""
        of = {sha256, *self._links(name)}
        steps: dict[tuple, Mapping[str, Any]] = {}
        waiting = list(of)
        while waiting:
            for record, step in self.makers.get(waiting.pop(), ()):
                if _key(step) in steps:
                    continue
                steps[_key(step)] = step
                new = {entry['sha256'] for entry in step['reads']}
                for entry in step['reads']:
                    new |= self._links(record.aliases.get(entry['name'], entry['name']))
                waiting += new - of
                of |= new
        return of, steps


def curves(spec: Any) -> Curves:
    """The levels of a specification by channel, at its breakpoints, in SI."""
    from .compliance import record_at

    if isinstance(spec, Psd):
        lines = np.asarray(spec.abscissa, dtype=float)
        return {str(spec.response_dof[k]): (lines, np.real(record_at(spec, k, lines)))
                for k in range(spec.num_records) if autospectrum(spec, k)}
    return {each.dof: (np.asarray(each.frequency), np.asarray(each.level))
            for each in sn.curves_of(spec, 'It')}


def _at(lines: np.ndarray, curve: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """Levels on straight lines on log axes; not a number past the ends."""
    f, level = curve
    with np.errstate(invalid='ignore', divide='ignore'):
        out = np.exp(np.interp(np.log(lines), np.log(f), np.log(level)))
    return np.where((lines >= f[0] * (1 - 1e-9)) & (lines <= f[-1] * (1 + 1e-9)), out, np.nan)


def levels_kept(made: Any, bands: Iterable[Sequence[float]]) -> list[dict[str, Any]]:
    """The levels a notching left inside each of its notches, to be kept with its step."""
    held, out = curves(made), []
    for low, high in bands:
        inside = {}
        for dof, (f, level) in held.items():
            lines = np.unique([low, *f[(f > low) & (f < high)], high])
            there = _at(lines, (f, level))
            inside[dof] = [[float(a), float(b)] for a, b in zip(lines, there, strict=True)
                           if np.isfinite(b)]
        out.append({'low_hz': float(low), 'high_hz': float(high), 'levels': inside})
    return out


def _object(objects: Mapping[str, Any], record: DerivationRecord,
            entry: Mapping[str, Any]) -> Any:
    """What a step read or made, as it was then: under its own name, or whatever it is called."""
    now = objects.get(record.aliases.get(entry['name'], entry['name']))
    if now is not None and content_hash(now) == entry['sha256']:
        return now
    kinds = ArticleModel if entry.get('param') == 'article_model' else (Psd, *SINES)
    return next((each for each in objects.values() if isinstance(each, kinds)
                 and content_hash(each) == entry['sha256']), None)


def kept(objects: Mapping[str, Any], notching: Notching) -> list[dict[str, Any]] | None:
    """The levels a notching left; None where nothing says them any more."""
    for entry in notching.step.get('quality') or ():
        if KEPT in entry:
            return entry[KEPT]
    # a step recorded before they were kept
    made = _object(objects, notching.record, notching.step['produced'][0]) \
        if notching.step['produced'] else None
    if made is None:
        return None
    if isinstance(made, SINES):
        return levels_kept(made, [(each['low_hz'], each['high_hz'])
                                  for entry in notching.step.get('quality') or ()
                                  for each in entry.get('notches', ())])
    read = next((entry for entry in notching.step['reads']
                 if entry.get('param', 'specification') == 'specification'), None)
    was = None if read is None else _object(objects, notching.record, read)
    if was is None:
        return None
    lines = np.union1d(was.abscissa, made.abscissa)
    depth = tl.depth_ratio(was, made, lines)
    if not len(depth):
        return None
    with np.errstate(invalid='ignore'):
        lowered = np.flatnonzero(np.any(depth > 10.0 ** (tl.SAME_DB / 10.0), axis=0))
    if not len(lowered):
        return []
    return levels_kept(made, [
        (lines[max(run[0] - 1, 0)], lines[min(run[-1] + 1, len(lines) - 1)])
        for run in np.split(lowered, np.flatnonzero(np.diff(lowered) > 1) + 1)])


def model_of(objects: Mapping[str, Any], notching: Notching
             ) -> tuple[ArticleModel | None, str]:
    """(the model a person's limit was set with, None where the project does not have it; what it
    is called)."""
    entry = next((each for each in notching.step['reads']
                  if each.get('param') == 'article_model'), None)
    if entry is None:
        return None, ''
    name = notching.record.aliases.get(entry['name'], entry['name'])
    return _object(objects, notching.record, entry), name


#: what was predicted, by the model, what was run and how; the last few
_PREDICTED: dict[tuple[Any, ...], dict[str, float]] = {}


def over_limits(model: ArticleModel, step: Mapping[str, Any], spec: Psd) -> dict[str, float]:
    """{gauge: the most its response to `spec` is of the limit a step set there, as a ratio of
    densities}. Raises ValueError where the model does not say."""
    from . import tailoring_classes as tc

    params, limits = step['params'], limits_of(step)
    controls = [each.strip() for each in str(params.get('controls') or '').replace(
        '\n', ',').replace(';', ',').split(',') if each.strip()]
    level = params.get('level', -1)
    key = (content_hash(model), content_hash(spec), tuple(controls), level, tuple(limits.items()))
    if key not in _PREDICTED:
        predicted = tl.predict(model, tc.controlled(spec, controls),
                               model.level(None if level is None or level < 0 else int(level)))
        out = {}
        for row, (values, _whose) in tl.response_limits(model, predicted, limits).items():
            if predicted.rows[row] in limits:
                with np.errstate(invalid='ignore', divide='ignore'):
                    ratio = predicted.asd[:, row] / values
                ratio = ratio[np.isfinite(ratio)]
                if not len(ratio):
                    raise ValueError(f'the model says no response at {predicted.rows[row]}')
                out[predicted.rows[row]] = float(np.max(ratio))
        while len(_PREDICTED) > 64:
            _PREDICTED.pop(next(iter(_PREDICTED)))
        _PREDICTED[key] = out
    return dict(_PREDICTED[key])


def highest_rise(before: Any, after: Any) -> float:
    """How far any channel of `after` is above the same one of `before`, in dB, at the most;
    infinite where they have none in common."""
    was, now = curves(before), curves(after)
    if set(now) - set(was):
        return np.inf
    most = -np.inf
    for dof, curve in now.items():
        lines = np.union1d(was[dof][0], curve[0])
        with np.errstate(invalid='ignore', divide='ignore'):
            up = np.log10(_at(lines, curve) / _at(lines, was[dof]))
        # written where the other is not is as good as raised
        up[np.isfinite(_at(lines, curve)) & ~np.isfinite(_at(lines, was[dof]))] = np.inf
        most = max(most, float(np.nanmax(np.where(np.isnan(up), -np.inf, up), initial=-np.inf)))
    return most * (10.0 if isinstance(before, Psd) else 20.0)


def may_raise(before: Any, after: Any) -> bool:
    """Whether a response to `after` may be higher than to `before` by the levels alone: one of
    them is raised, or a cross term is not what it was."""
    if highest_rise(before, after) > tl.SAME_DB:
        return True
    if not isinstance(after, Psd) or after.num_records == len(curves(after)):
        return False
    return before.num_records != after.num_records or not (
        np.array_equal(before.abscissa, after.abscissa)
        and np.array_equal(before.ordinate, after.ordinate))


# ---- what a specification does not hold -----------------------------------------------------


def _chain(objects: Mapping[str, Any], record: DerivationRecord) -> list[DerivationRecord]:
    """A derivation and the revisions it revises, the last first."""
    out = [record]
    records = [each for _name, each in _records(objects)]
    while out[-1].supersedes is not None:
        sha256 = out[-1].supersedes['sha256']
        before = next((each for each in records if each.frozen and each.seal == sha256
                       and not any(each is one for one in out)), None)
        if before is None:
            break
        out.append(before)
    return out


def _standing(found: Sequence[Notching], chain: Sequence[DerivationRecord], lineage: Lineage
              ) -> list[Notching]:
    """The notchings that say what holds now: not one a later one of a person's, of the same
    channels and not made from it, took the place of. What another derivation of the event says
    takes no place of what this one and those it revises say."""
    keys = {_key(step) for record in chain for step in (
        *record._steps, *(step for _n, step, _e in _left(record)))}
    out: list[tuple[Notching, bool, set[str]]] = []
    for each in reversed(found):
        own, channels = _key(each.step) in keys, _channels(each)
        if any(each.step['operation'] == later.step['operation'] and (theirs or not own)
               and (not channels or not others or channels & others)
               and each.made not in lineage.of(later.made)[0] for later, theirs, others in out):
            continue
        out.append((each, own, channels))
    return [each for each, _own, _channels_ in reversed(out)]


def _channels(notching: Notching) -> set[str]:
    return {dof for entry in notching.step.get('quality') or () for band in entry.get(KEPT, ())
            for dof in band['levels']}


class _Asked(NamedTuple):
    """A specification asked about, and what is behind it."""

    name: str
    spec: Any
    lineage: set[str]
    steps: dict[tuple, Mapping[str, Any]]
    #: each earlier revision a person issued, and the specification it issued
    issued: list[tuple[DerivationRecord, Any]]


def undone(objects: Mapping[str, Any], record: DerivationRecord, specification: str
           ) -> list[OpenFinding]:
    """A finding for each notch and limit a person set for the event of a derivation, in it, in
    one it revises or in another of the same event, that a specification does not hold."""
    life, event = record.aliases.get(record.environment, record.environment), record.event_now(
        record.event)
    found = [each for each in notchings(objects, record)
             if each.record.aliases.get(each.record.environment, each.record.environment) == life
             and each.record.event_now(each.record.event) == event]
    if not found:
        return []
    names = [record.aliases.get(specification, specification),
             *(record.aliases.get(each['name'], each['name'])
               for each in record.sines_with(specification))]
    lineage, chain = Lineage(objects, record), _chain(objects, record)
    issued = [(held, spec) for held in chain[1:]
              if held.issued and held.specification is not None
              and (spec := _object(objects, held, held.specification)) is not None]
    agents = any(by_an_agent(step) for _name, each in _records(objects, record)
                 if each.event_now(each.event) == event for step in (
                     *each._steps, *(step for _n, step, _e in _left(each))))
    out: list[OpenFinding] = []
    for name in dict.fromkeys(names):
        spec = objects.get(name)
        kinds = (NOTCHES,) if isinstance(spec, Specification) else (
            SINE_NOTCH,) if isinstance(spec, SINES) else ()
        mine = [each for each in found if each.step['operation'] in kinds]
        if not mine:
            continue
        asked = _Asked(name, spec, *lineage.of(content_hash(spec), name), issued)
        for each in _standing(mine, chain, lineage):
            if content_hash(spec) != each.made:
                out += _not_held(objects, record, asked, each, lineage, agents)
    return out


def _called(objects: Mapping[str, Any], name: str, record: DerivationRecord) -> str:
    """What a derivation is called: the specification and the revision it was issued as, or its
    own name while it is open."""
    for life in objects.values():
        for entry in life.specifications if isinstance(life, Environment) else ():
            for revision in entry['revisions']:
                if record.frozen and revision['record_sha256'] == record.seal:
                    return f'{entry["name"]}, Revision {revision["revision"]}'
    return name


def _sources(record: DerivationRecord) -> dict[str, str]:
    """{what each source the steps read is called now: its content}."""
    used = [(step, name) for step in record._steps
            for name in ((step.get('environment') or {}).get('sources') or ())]
    return {record.aliases.get(name, name): entry['sha256'] for step, name in used
            for entry in step['reads'] if entry['name'] == name}


def _measured_on(objects: Mapping[str, Any], record: DerivationRecord, source: str) -> str:
    """The article a derivation's event says a source was measured on; empty where it does not."""
    life = objects.get(record.aliases.get(record.environment, record.environment))
    return next((each.get('unit') or '' for event in getattr(life, 'events', ())
                 if event['name'] == record.event_now(record.event)
                 for each in event['sources'] if each['object'] == source), '')


def elsewhere(objects: Mapping[str, Any], record: DerivationRecord, specification: str
              ) -> list[OpenFinding]:
    """A look for each notch and limit a person set in a derivation of another event that read a
    source this one reads too, of the same article, where this one has no such notch or limit. A
    new derivation is a new piece of work, so it is said and holds nothing."""
    name = record.aliases.get(specification, specification)
    spec, mine = objects.get(name), _sources(record)
    operation = NOTCHES if isinstance(spec, Specification) else \
        SINE_NOTCH if isinstance(spec, SINES) else ''
    records, chain = _records(objects), _chain(objects, record)
    revised = {each.supersedes['sha256'] for _name, each in records if each.supersedes is not None}
    here = (record.aliases.get(record.environment, record.environment),
            record.event_now(record.event))
    if not operation or not mine:
        return []
    own = [Notching('', record, k + 1, step, True) for k, step in enumerate(record._steps)
           if step['operation'] == operation]
    bands = [band for each in own for band in kept(objects, each) or ()]
    limits = {gauge: value for each in own for gauge, value in each.limits.items()}
    asked = _Asked(name, spec, *Lineage(objects, record).of(content_hash(spec), name), [])
    out: dict[str, OpenFinding] = {}
    for called, other in records:
        there = (other.aliases.get(other.environment, other.environment),
                 other.event_now(other.event))
        if there == here or any(other is each for each in chain) \
                or other.frozen and other.seal in revised:
            continue                    # of the same event it is held to them (`undone`)
        shared = [source for source, sha256 in _sources(other).items()
                  if (source in mine or sha256 in mine.values())
                  and len({_measured_on(objects, each, source) for each in (record, other)}
                          - {''}) < 2]
        if not shared:
            continue
        said = _called(objects, called, other)
        for k, step in enumerate(other._steps):
            if not set_by_a_person(other, step, (operation,)):
                continue
            theirs = Notching(called, other, k + 1, step, True)
            left = kept(objects, theirs) or []
            channels = _channels_of(left)
            if channels and not channels & set(curves(spec)) \
                    and _another_place(objects, asked, curves(spec)):
                continue
            notches = [band for band in left if not any(
                band['low_hz'] < each['high_hz'] and band['high_hz'] > each['low_hz']
                for each in bands)]
            unheld = {gauge: value for gauge, value in theirs.limits.items()
                      if limits.get(gauge, np.inf) > value}
            did = [*([f'notched {" and ".join(hertz(b["low_hz"], b["high_hz"]) for b in notches)}']
                     if notches else []),
                   *(f'limited {gauge} to {digits(value)}' for gauge, value in unheld.items())]
            if not did:
                continue
            what = ' or '.join([*(['notch'] if notches else []), *(['limit'] if unheld else [])])
            sources = first_few(shared, 'sources')
            words = (f'A person {" and ".join(did)} in {said}, derived from {sources}; this '
                     f'derivation uses {sources} and has no such {what}')
            out.setdefault(words, OpenFinding(
                'check_issue', _of(ELSEWHERE, words, theirs.made, sorted(shared)),
                f'Set the same {what} here if it holds for this event too', True, 'look',
                of=(theirs.made,), kind=ELSEWHERE))
    return list(out.values())


def _not_held(objects: Mapping[str, Any], record: DerivationRecord, asked: _Asked,
              notching: Notching, lineage: Lineage, agents: bool) -> list[OpenFinding]:
    own = notching.record is record
    where = (f'set in step {notching.number}{"" if own else f" of {notching.called}"}'
             + ('' if notching.stands else ', which an agent did again since'))
    made = next((entry['name'] for entry in notching.step['produced']), '')
    made = notching.record.aliases.get(made, made)
    left = [spec for held, spec in asked.issued if held.issued['at'] > notching.step['at']
            or any(_key(step) == _key(notching.step) for step in held._steps)]

    def say(words: str, facts: Sequence[Any], band: Sequence[float] | None) -> OpenFinding:
        theirs, why = _whose(record, asked, notching, lineage, agents, band)
        return OpenFinding(
            'check_issue', _of(KIND, words, notching.made, *facts),
            f'Issue what holds it, {made}, or do {asked.name} again from that', True,
            'look' if theirs else 'blocks', effect=why, of=(notching.made,), kind=KIND)

    try:
        now = curves(asked.spec)
    except ValueError as error:
        now, unread = {}, str(error)
    else:
        unread = ''
    held = kept(objects, notching)
    if held is None:
        return [say(f"A person's notch, {where}, cannot be checked in {asked.name}: the levels it "
                    'left are not in the record, and what it made is not in the project',
                    ['unknown', content_hash(asked.spec)], None)]
    if not held and not notching.limits:
        return []
    channels = _channels_of(held) or set(now)
    missing = sorted(channels - set(now))
    if missing:
        if not unread and _another_place(objects, asked, now):
            return []
        what = 'notch' if held else 'limit'
        return [say(f"A person's {what}, {where}, cannot be checked in {asked.name}: " + (
            unread or f'it has no level at {first_few(missing, "channels")}, where it was set'),
                    ['channels', missing, content_hash(asked.spec)], None)]
    out = []
    power = 10.0 if isinstance(asked.spec, Psd) else 20.0
    unit = '(m/s²)²/Hz' if isinstance(asked.spec, Psd) else 'm/s²'
    for band in held:
        low, high, worst = band['low_hz'], band['high_hz'], (tl.SAME_DB, 0.0, 0.0, 0.0, '')
        for dof, points in band['levels'].items():
            if len(points) < 2:
                continue
            points_at = (np.array([each[0] for each in points]), np.array([each[1] for each in points]))
            lines = np.union1d(points_at[0], now[dof][0])
            lines = lines[(lines > low) & (lines < high)]
            if not len(lines):
                lines = np.array([np.sqrt(low * high)])
            allowed = _at(lines, points_at)
            for spec in left:           # a person issued it so
                try:
                    there = curves(spec) if isinstance(spec, type(asked.spec)) else {}
                except ValueError:      # several tones, which leave no one level
                    there = {}
                if dof in there:
                    allowed = np.fmax(allowed, _at(lines, there[dof]))
            is_at = _at(lines, now[dof])
            with np.errstate(invalid='ignore', divide='ignore'):
                up = power * np.log10(is_at / allowed)
            up = np.where(np.isfinite(up), up, 0.0)
            k = int(np.argmax(up))
            if up[k] > worst[0]:
                worst = (float(up[k]), float(lines[k]), float(is_at[k]), float(allowed[k]), dof)
        if worst[4]:
            up_db, at, level, was, dof = worst
            out.append(say(
                f"A person's notch, {hertz(low, high)}, {where}, is not in {asked.name}: "
                f'{hertz(at)} is at {digits(level)} {unit} where the notch held '
                f'{digits(was)} {unit}' + (f' at {dof}' if len(now) > 1 else ''),
                ['notch', low, high, dof, round(up_db, 2)], (low, high)))
    return out + _limits_not_held(objects, asked, notching, left, where, say)


def _limits_not_held(objects: Mapping[str, Any], asked: _Asked, notching: Notching,
                     left: Sequence[Any], where: str, say: Any) -> list[OpenFinding]:
    limits = notching.limits
    made = _object(objects, notching.record, notching.step['produced'][0]) \
        if limits and notching.step['produced'] else None
    allowed = [each for each in (made, *left) if isinstance(each, Psd)]
    if not limits or any(not may_raise(each, asked.spec) for each in allowed):
        return []
    model, called = model_of(objects, notching)
    why = f'the model {called} it was set with is not in the project as it was'
    if model is not None:
        try:
            now = over_limits(model, notching.step, asked.spec)
            then = [over_limits(model, notching.step, each) for each in allowed]
        except ValueError as error:
            why = f'the model {called} it was set with gives no response to it, since {error}'
        else:
            least = 10.0 ** (tl.SAME_DB / 10.0)
            return [say(f"A person's limit of {digits(value)} at {gauge}, {where}, is not held by "
                        f'{asked.name}: the response there is '
                        f'{10.0 * np.log10(now[gauge]):.2f} dB over it',
                        ['limit', gauge, value, round(10.0 * np.log10(now[gauge]), 2)], None)
                    for gauge, value in limits.items()
                    if now[gauge] > max([1.0, *(each[gauge] for each in then)]) * least]
    said = ' and '.join(f'{digits(value)} at {gauge}' for gauge, value in limits.items())
    return [say(f"A person's limit of {said}, {where}, cannot be checked in {asked.name}: {why}",
                ['limit', sorted(limits.items()), called, content_hash(asked.spec)], None)]


def _channels_of(kept: Sequence[Mapping[str, Any]]) -> set[str]:
    return {dof for band in kept for dof in band['levels']}


def _another_place(objects: Mapping[str, Any], asked: _Asked, now: Curves) -> bool:
    """Whether a specification is of other channels that were measured too, as one axis beside
    another is, and not of the notched one's under another name."""
    measured = {str(dof) for each in objects.values()
                if isinstance(each, Psd) and not isinstance(each, Specification)
                and content_hash(each) in asked.lineage for dof in each.response_dof}
    return bool(now) and set(now) <= measured


def _whose(record: DerivationRecord, asked: _Asked, notching: Notching, lineage: Lineage,
           agents: bool, band: Sequence[float] | None) -> tuple[bool, str]:
    """Whether the record shows that a person's step undid what a person set, and what it says of
    who did, in words. While the specification comes of what was notched, an agent that raised it
    there was refused, so a person's step that raised it is what did."""
    before = lineage.of(notching.made)[1]
    since = [step for key, step in asked.steps.items()
             if key not in before and step['operation'] not in NO_LEVELS]
    persons = [step for step in since if not by_an_agent(step)]
    acts = [step for step in since if by_an_agent(step)]
    if notching.made in asked.lineage and persons:
        raised = [bands for step in persons for entry in step.get('quality') or ()
                  for bands in entry.get('levels_moved', {}).get('raised', ())]
        theirs = not acts or any(band is None or (low < band[1] and high > band[0])
                                 for low, high in raised)
    else:
        out = any(_key(step) == _key(notching.step) and entry['by']['by'] == 'person'
                  for _number, step, entry in _left(record))
        theirs = not acts and bool(persons or out) or not agents
    if theirs:
        return True, 'A person did this since, by the steps of the derivation.'
    who = sorted({step['recorded_by']['name'] for step in acts
                  if step.get('recorded_by', {}).get('name')})
    return False, (f'Agent {first_few([chr(34) + each + chr(34) for each in who], "agents")} made '
                   'levels it rests on. ' if who else 'No step of a person\'s says that it was to '
                   'go. ') + 'A person says whether it may.'
