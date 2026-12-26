"""The mission and damage track of the Specify workspace: the damage and the extreme response of
a service life, the test spectrum that does the same damage in a chosen time, a test shortened
by the exponent rule, margin on either, and which track fits an event (`core.mission`).

The life is the derivation's environment: its events, their durations and how often each
happens are read there and never typed again. What a step used of them is kept in its quality,
an `event` a mapping, which is where a replay reads them, since it runs on copies of what the
step read and has no environment.

What a compressed or synthesized spectrum stands for is an attribute of the object in
`core.mission` and is lost when it is saved. Here it is kept in the step that made it
(`stands_for`: the service event, its seconds, and the object and hash of its spectrum) and
read back from the record (`_past`), so a second compression is held to the caps against the
service the first one started from, whatever was saved or reopened between. A spectrum of this
track is therefore made only as a step of a derivation."""

from __future__ import annotations

import contextlib
import copy
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core import mission as ms
from hertzforge.core.data import Psd, Specification, TimeHistory
from hertzforge.core.derivation import (
    STAGES,
    DerivationRecord,
    acceptance_of,
    accepts,
    asked_for,
    being_replayed,
    made_from,
    sources_hash,
)
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.fatigue import B_RANGE, CAP, DENSITY, Q_RANGE, psd_spectra, spectrum_refusal
from hertzforge.core.kurtosis import channel_kurtosis
from hertzforge.core.ranges import hertz, lasting
from hertzforge.core.screen_record import samples_of, screen_of
from hertzforge.core.specify_findings import FindingName, SpecifyFinding
from hertzforge.core.srs import octave_frequencies
from hertzforge.core.wording import count_of

from . import band_ends
from . import views as v
from .descriptors import Operation, Option, Param
from .made_names import after
from .op_progress import hook
from .ops_environment import (
    ENVIRONMENT,
    EVENT,
    INSIDE,
    KIND_LABELS,
    Step,
    _op_title,
    _operation,
    offered_at,
    step_of,
)
from .ops_specify_random import _margins_behind, _steps_behind, _typed, picked_margin
from .protocol import bad_request, core_refusals, of_param, refused
from .screened_samples import little_left, screened, unbroken
from .stated_terms import (
    alone,
    applied,
    below_zero,
    cannot_apply,
    margin_finding,
    raised,
    stated_for,
    unequal,
)
from .waterfalls import unit_text
from .whole_steps import all_whole

LIFE, TEST, COMPRESS, MARGIN, SUGGEST = (
    'project.life_damage', 'project.damage_test', 'project.compress_test',
    'project.damage_test_margin', 'project.suggest_test_track')
SCALE = 'project.scale_specification'
#: what makes the reference of an event that is replicated, in the tones and replication module
REPLICATE = 'project.replication_reference'
#: the kinds of event with a density a life's damage is read from
IN_THE_DAMAGE = ('random', 'random_and_tones')
#: a level over the caps that nobody has accepted, worked out so that it can be shown and named
_NOBODY = ms.Acceptance('nobody yet')
#: the shortest band a life is read over, in octaves. This project's own
_LEAST_OCTAVES = 1.0

EVENTS = Param('events', 'Events, a line each; blank for all', 'string', default='',
               multiline=True)
SPECTRA = Param('spectra', 'Their spectra, a line each; blank for the reduced ones', 'string',
                default='', multiline=True,
                required_when='an event has several spectra to choose from')
RECORDS = Param('records', 'Their record numbers, a line each', 'string', default='',
                multiline=True, required_when='a spectrum read holds more than one record')
RESTS = Param('rest_levels', 'Level a time history rests at, by event; blank to read it from the '
              'record', 'string', default='', structured='name_value',
              unit='m/s²', quantity='acceleration', reads='or type the unit, "Drop: 0.2 g"')
TOGETHER = Param('together', 'The Events', 'enum', default='series', options=(
    Option('series', 'All Happen: Damage Adds'),
    Option('alternatives', 'Any One Happens: Damage Envelopes')))
#: neither has a default: each is stated by whoever asks, and an agent's waits for approval
EXPONENT = Param('b', 'Fatigue exponent b, on the rms', 'number', min=B_RANGE[0],
                 max=B_RANGE[1], step=0.5)
Q = Param('q', 'Q', 'number', min=Q_RANGE[0], max=Q_RANGE[1], step=1.0)
BASIS = Param('basis', 'What b and Q rest on', 'string')
STEADY = Param('steady_gaussian', 'Spectra with no time history are steady and Gaussian',
               'boolean', default=False,
               required_when='a spectrum read has no time history behind it')
KURTOSIS = Param('kurtosis_threshold', 'Hold out over a kurtosis of', 'number',
                 default=ms.KURTOSIS_THRESHOLD, min=3.0, max=ms.KURTOSIS_CEILING, step=0.5)
LOW = Param('low', 'From, 0 for the band the spectra share', 'number', default=0.0, unit='Hz',
            min=0.0, step=10.0)
HIGH = Param('high', 'To, 0 for the band the spectra share', 'number', default=0.0, unit='Hz',
             min=0.0, step=100.0)
PER_OCTAVE = Param('per_octave', 'Natural frequencies per octave', 'integer', default=12, min=3,
                   max=48, step=1)
SECONDS = Param('test_duration', 'Test duration', 'number', unit='s', min=0.0, step=10.0)
ALLOWED = Param('allowed_db', 'Extreme response allowed over service', 'number', unit='dB',
                min=0.0, step=0.5)
FORM = Param('form', 'Inversion', 'enum', default='closed_form', options=(
    Option('closed_form', 'Closed Form'), Option('damage_index', 'Damage Index')))
FACTOR = Param('damage_factor', 'Factor on the damage', 'number', default=1.0, min=1.0, step=0.5)
SPAN = Param('span', 'Spectrum', 'enum', default='band', options=(
    Option('band', 'Over the Band'), Option('extended', 'Carried On Past Its Ends')))
TOLERANCE = Param('tolerance_db', 'Shortfall allowed, in level', 'number',
                  default=ms.LEVEL_TOLERANCE_DB, unit='dB', min=0.0, max=6.0, step=0.05)
NAME = Param('name', 'Name', 'string', default='')
SOURCE = Param('source', 'Spectrum', 'enum', options_from='objects:specification|psd')
RECORD = Param('record', 'Record number', 'integer', default=1, min=1, step=1)
RULE_EXPONENT = Param('exponent', 'Fatigue exponent', 'number', min=1.0, max=B_RANGE[1],
                      step=0.25)
CONVENTION = Param('convention', 'It is the power of', 'enum', options=(
    Option('rms_exponent', 'The RMS'), Option('asd_exponent', 'The PSD')))
PRESET = Param('preset', 'Margin', 'enum', options=(
    *(Option(each.name, f'{each.reference.split(",")[0]} {each.purpose.title()}, '
                        f'{each.decibels:g} dB', help=ms.margin_help(each.name))
      for each in ms.MARGINS.values()),
    Option(ms.FREE, 'Your Own Value')))
DECIBELS = Param('decibels', 'Margin, your own', 'number', default=0.0, unit='dB', step=1.0,
                 min=-40.0, max=40.0, shown_with=('preset', ms.FREE))
KEEP = Param('keep', 'Make it (else show it)', 'boolean', default=False)

LADDER = ('Envelope first: where the test can run as long as service, or the level needs no '
          'raising, an envelope with a margin is the test. Where one steady event is too long, '
          'the exponent rule shortens it. Where several events of different level and length are '
          'to be one test, damage equivalence weighs each by how long it lasts. An event that is '
          'not Gaussian is replicated instead.')


# ---- findings and what a person accepted ----------------------------------------------------


def _here(project: Any, record: DerivationRecord, name: str) -> str:
    """What the project calls an object of the record; a replay runs under the names recorded."""
    return name if being_replayed() is not None else record.aliases.get(name, name)


def _record_of(project: Any, params: Mapping[str, Any]) -> DerivationRecord:
    """The derivation this runs in. One is needed: it says which life and which event, and it
    is where what a test stands for is kept."""
    replaying = being_replayed()
    if replaying is not None:
        return replaying[0]
    if not params['derivation']:
        raise refused('this runs as a step of a derivation, which says which event it is for '
                      'and keeps what the test stands for; start one at Sources',
                      detail=of_param('derivation'))
    return project[params['derivation']]


def _acceptance(project: Any, record: DerivationRecord, finding: SpecifyFinding
                ) -> ms.Acceptance | None:
    """Who accepted this finding, from the record alone: no parameter says so."""
    held = acceptance_of(record, finding.name, project)
    return None if held is None else ms.Acceptance(held['by'], held['text'])


def _wait_for(finding: SpecifyFinding, instead: str) -> Exception:
    return refused(f'{finding.shown}. {instead}, or a person accepts the finding by this name '
                   '(Accept) and it is run again')


# ---- what a spectrum stands for, from the record --------------------------------------------


@dataclass
class _Past:
    """What the record says of how a spectrum came to be."""

    #: the service events it stands for, each with the object its spectrum is in
    services: list[tuple[ms.Service, str]] = field(default_factory=list)
    #: the uncertainty in each of those spectra, dB
    adders: list[float] = field(default_factory=list)
    margins: list[ms.Margin] = field(default_factory=list)
    #: the seconds it is a test of; None for one that is no test yet
    seconds: float | None = None
    #: the object whose step says so, and who chose it there
    seconds_from: tuple[str, dict[str, Any]] = ('', {})
    #: what the steps it rests on made it from
    reads: set[str] = field(default_factory=set)


def _held_margin(said: Mapping[str, Any]) -> ms.Margin:
    return ms.MARGINS.get(said['name']) or ms.Margin(
        said['name'], 'chosen by the user', float(said['decibels']), said['reference'])


def _service_of(project: Any, entry: Mapping[str, Any], now_called: str,
                check: bool) -> tuple[ms.Service, str]:
    """One service event back from a step's quality."""
    said = entry['stands_for']
    levels = said.get('levels')
    if levels is not None:
        asd: Any = Specification(levels[0], np.atleast_2d(levels[1]), response_dof=[said['dof']],
                                 ordinate_dim=[DENSITY], ordinate_unit=[None])
    else:
        asd = project.get(now_called)
        if asd is None or (check and content_hash(asd) != said['sha256']):
            raise refused(f'{now_called}, the service spectrum the test stands for, '
                          f'{"is not in the project" if asd is None else "changed since"}, so a '
                          'compression cannot be held to its caps against it')
        asd = raised(asd, float(said.get('adder_db', 0.0)))
    return ms.Service(said['name'], float(said['duration_s']), asd, int(said['record'])), now_called


def _past(project: Any, name: str, seen: set[Any] | None = None,
          before: tuple[Any, int] | None = None) -> _Past:
    """What the derivations of the project say `name` stands for, the margins on it and the
    seconds it is a test of: from the step that made it, and else from what that step read. An
    object no step made is followed to what it was computed from."""
    seen = set() if seen is None else seen
    replaying = being_replayed()
    pool = ([(each, len(each.steps)) for each in project.values()
             if isinstance(each, DerivationRecord)] if replaying is None else [replaying])
    sha256 = content_hash(project[name]) if name in project else ''
    for record, count in pool:
        if before is not None and record is before[0]:
            count = min(count, before[1])
        for k in range(count - 1, -1, -1):
            step = record.steps[k]
            made = [i for i, entry in enumerate(step['produced'])
                    if _here(project, record, entry['name']) == name or entry['sha256'] == sha256]
            if (id(record), k) in seen or not made:
                continue
            seen.add((id(record), k))
            out = _Past(reads={each for i in made for each in made_from(step, i)})
            for entry in step.get('quality', ()):
                if 'stands_for' in entry:
                    out.services.append(_service_of(
                        project, entry, _here(project, record, entry['record']),
                        replaying is None))
                    out.adders.append(float(entry['stands_for'].get('adder_db', 0.0)))
                if isinstance(entry.get('test_duration'), (int, float)):
                    out.seconds = float(entry['test_duration'])
                    out.seconds_from = (name, dict(
                        (step.get('chosen') or {}).get('test_duration') or {}))
            older = [_past(project, _here(project, record, entry['name']), seen,
                           (record, k))
                     for entry in step['reads']
                     if entry.get('param') != 'service' and entry['name'] in out.reads]
            if not out.services:
                out.services = [each for past in older for each in past.services]
                out.adders = [each for past in older for each in past.adders]
            if out.seconds is None:
                lasts = {past.seconds for past in older}
                out.seconds = lasts.pop() if len(lasts) == 1 else None
                if out.seconds is not None:
                    out.seconds_from = older[0].seconds_from
            out.margins = [each for past in older for each in past.margins]
            named = [preset for preset in step.get('presets', ())
                     if preset['name'] in ms.MARGINS or preset['name'] == ms.FREE]
            out.margins += [_held_margin({
                **preset, 'decibels': (preset.get('sets') or {}).get('decibels', 0.0)})
                for preset in named]
            # a level raised or lowered by hand is a margin of the user's own
            added = step['params'].get('decibels' if step['operation'] == SCALE else 'margin_db')
            if isinstance(added, (int, float)) and added and not named:
                out.margins.append(ms.margin(ms.Margin(
                    ms.FREE, 'chosen by the user', float(added),
                    "no reference: the user's own value"), _NOBODY))
            out.reads.update(*(past.reads for past in older))
            return out
    source = (project.provenance.get(name) or {}).get('source')
    if isinstance(source, str) and source in project and source not in seen:
        seen.add(source)
        return _past(project, source, seen, before)
    return _Past()


def _with_past(data: Any, past: _Past) -> Any:
    """`data` carrying what the record says of it, on a stand-in: the project's object is not
    touched."""
    if not past.services and not past.margins:
        return data
    out = copy.copy(data)
    out.stands_for = tuple(service for service, _object in past.services)
    out.margins = tuple(past.margins)
    return out


def _decibels_held(project: Any, past: _Past, adder: float) -> tuple[float, float] | None:
    """The margin and the uncertainty, dB, that the level a test is held to already has over the
    event's own: those before the first compression. None where the events it stands for differ in
    them. `adder` is the uncertainty on the level read."""
    if not past.services:
        return sum(each.decibels for each in past.margins), adder
    held = {(round(sum(each.decibels for each in _past(project, source).margins), 9),
             round(each_adder, 9)) for (_service, source), each_adder in zip(past.services, past.adders,
                                                                   strict=True)}
    return held.pop() if len(held) == 1 else None


def _over_words(decibels: float, held: tuple[float, float] | None, again: bool) -> str:
    """A test's level over the one it is held to, and over the event's own where the first has a
    margin or an uncertainty in it."""
    first = 'the service it first stood for'
    if held is None:
        return f'{decibels:+.2f} dB over {first}'
    parts = [f'{size:g} dB {what}' for size, what in zip(held, ('margin', 'of uncertainty'),
                                                         strict=True) if size]
    if not parts:
        return f"{decibels:+.2f} dB over the event's own level"
    return (f'{decibels:+.2f} dB over {f"{first}," if again else "the level"} with its '
            f"{' and '.join(parts)}; {decibels + sum(held):+.2f} dB over the event's own level")


def _lasting(name: str, duration: float, occurrences: float, who: Mapping[str, Any]
             ) -> dict[str, Any]:
    """How long and how often one event is, and who said so, as a step records it."""
    return {'name': name, 'duration_s': duration, 'occurrences': occurrences,
            'chosen': {key: who[key] for key in ('duration_s', 'occurrences') if key in who}}


def _service_said(project: Any, record: DerivationRecord, mission: ms.MissionSpectra
                  ) -> list[dict[str, Any]]:
    """The events a test does the damage of: how long and how often each is, and who said so in
    the environment."""
    replaying, said = being_replayed(), {}
    if replaying is None:
        _name, life = _life_of(project, record)
        said = {each['name']: each.get('chosen', {}) for each in life.events}
    else:
        # a replay has no environment: what the step it makes again was told
        for entry in record.steps[replaying[1]].get('quality', ()):
            said.update({each['name']: each['chosen']
                         for each in entry.get('service_events', ())})
    out = []
    for each in mission.folded:
        out.append(_lasting(each.event.name, each.event.duration, each.event.occurrences,
                            said.get(each.event.name, {})))
    return out


def _service_entries(project: Any, services: Sequence[ms.Service], known: Mapping[int, str],
                     by_event: Mapping[str, str]) -> list[dict[str, Any]]:
    """`services` as a step's quality keeps them. The spectrum is named and hashed where it is an
    object, and written out where it is the steady spectrum of a time history's damage."""
    out = []
    for each in services:
        said: dict[str, Any] = {'name': each.name, 'duration_s': each.duration,
                                'record': each.record}
        holder = known.get(id(each.asd))
        adder = float(getattr(each.asd, 'adder_db', 0.0))
        is_object = holder is not None and project.get(holder) is not None \
            and isinstance(project[holder], Psd) and each.asd.num_records \
            == project[holder].num_records and np.array_equal(
                each.asd.ordinate, raised(project[holder], adder).ordinate)
        if is_object:
            said['sha256'] = content_hash(project[holder])
            if adder:
                said['adder_db'] = adder
        else:
            holder = holder or by_event[each.name]
            said.update(levels=[np.asarray(each.asd.abscissa).tolist(),
                                np.real(each.asd.ordinate[each.record]).tolist()],
                        dof=each.asd.response_dof[each.record], record=0)
        out.append({'record': holder, 'stands_for': said})
    return out


# ---- the life -------------------------------------------------------------------------------


@dataclass
class _Used:
    """One event as a step uses it."""

    name: str
    object: str
    record: int
    duration_s: float
    occurrences: float
    kurtosis: float | None = None
    #: the time history the kurtosis was read from
    kurtosis_from: str = ''
    #: who folded in an event over the threshold: a finding accepted, by, text
    folded_by: dict[str, str] | None = None
    #: the uncertainty its environment adds to its spectrum, applied before the damage is read
    adder_db: float = 0.0
    #: what the event said of its sources, by hash (`core.derivation.sources_hash`)
    sources: str = ''
    #: the class its environment gives the sources of its spectrum, '' where it lists none
    source_class: str = ''
    notes: list[str] = field(default_factory=list)


def _lines(text: str) -> list[str]:
    """The entries of a list typed a line each, or on one line with semicolons between."""
    return [each.strip() for each in text.split('\n' if '\n' in text else ';') if each.strip()]


def _life_of(project: Any, record: DerivationRecord) -> tuple[str, Environment]:
    name = record.aliases.get(record.environment, record.environment)
    life = project.get(name)
    if not isinstance(life, Environment):
        raise refused(f'the environment {name} is not in the project')
    return name, life


def _spectrum_of(project: Any, life_name: str, event: Mapping[str, Any]) -> tuple[str, str]:
    """(object, what to note) of the spectrum or time history that stands for an event: what the
    Reduce stage of its derivations gave, or its one source when nothing was reduced."""
    found: dict[str, None] = {}
    used = set()
    for record in project.values():
        if not isinstance(record, DerivationRecord) \
                or record.event_now(record.event) != event['name'] \
                or record.aliases.get(record.environment, record.environment) != life_name:
            continue
        steps = [step for step in record.steps if step['stage'] == 'reduce']
        for step in steps:
            used |= {entry['name'] for entry in step['reads']}
            for entry in step['produced']:
                name = _here(project, record, entry['name'])
                if isinstance(project.get(name), (Psd, TimeHistory)):
                    found[name] = None
    note = ''
    names = [name for name in found if name not in used]
    if not names:
        names = [each['object'] for each in event['sources']
                 if isinstance(project.get(each['object']), (Psd, TimeHistory))]
        note = 'read from its source as it is; nothing was reduced for it'
        copies = [_screened_copies(project, name) for name in names]
        if len(names) == 1 and len(copies[0]) == 1:
            names, note = copies[0], (f'read from {copies[0][0]}, its source as it was screened; '
                                      'nothing was reduced for it')
    if len(names) != 1:
        raise refused(f'{event["name"]} has '
                      + (f'{count_of(len(names), "spectrum", "spectra")} to choose from '
                         f'({", ".join(names)})' if names else
                         'no reduced spectrum and no PSD or time history among its sources')
                      + '; name one for each event under Their Spectra', detail=of_param('spectra'))
    return names[0], note


def _one_record(data: Any, text: str, of: str) -> int:
    """The record of `data` said, from 1, or its only one."""
    if not text:
        if data.num_records == 1:
            return 0
        raise refused(f'{of} has {count_of(data.num_records, "record")} ('
                      + ', '.join(f'{k + 1} {dof}' for k, dof in
                                  enumerate(data.response_dof[:8]))
                      + '); say which stands for the event, a number for each event',
                      detail=of_param('records'))
    if not text.isdigit() or not 1 <= int(text) <= data.num_records:
        raise refused(f'{of} has records 1 to {data.num_records}, not {text!r}',
                      detail=of_param('records'))
    return int(text) - 1


def _screened_copies(project: Any, name: str) -> list[str]:
    """The copies Screen Data made of a time history, by the steps that made them, whose masks
    hold."""
    found: dict[str, None] = {}
    for record in project.values():
        for step in record.steps if isinstance(record, DerivationRecord) else ():
            if step['operation'] != 'project.screen_data':
                continue
            for entry in step['quality']:
                if _here(project, record, str(entry.get('record', ''))) == name:
                    found |= dict.fromkeys(_here(project, record, step['produced'][k]['name'])
                                           for k in entry.get('made', ()))
    return [each for each in found if isinstance(project.get(each), TimeHistory)
            and screen_of(project[each]) is not None]


def _histories_behind(project: Any, name: str, sources: Sequence[Mapping[str, Any]],
                      past: _Past) -> list[str]:
    """The time histories a spectrum came from: what its steps read, what it was computed from,
    and the time histories listed as sources of its event."""
    waiting = [name, *past.reads]
    seen = set(waiting)
    while waiting:
        source = (project.provenance.get(waiting.pop()) or {}).get('source')
        if isinstance(source, str) and source not in seen:
            seen.add(source)
            waiting.append(source)
    seen |= {each['object'] for each in sources}
    # what the screen took out of a record is in the record it was made from, and says nothing
    held = [each for each in seen if isinstance(project.get(each), TimeHistory)]
    return sorted(each for each in held if not set(_screened_copies(project, each)) & seen)


def _peakedness(project: Any, name: str, record: int, sources: Sequence[Mapping[str, Any]],
                past: _Past) -> tuple[float | None, str]:
    """(kurtosis, the time history it is of) of an event: its own, or the highest of the channels
    at its DOF, or of every acceleration, in the time histories behind its spectrum. None when
    there is none."""
    data = project[name]
    if isinstance(data, TimeHistory):
        got, _kept, _passed = screened(project, name, [record], named=True)
        return float(channel_kurtosis(got.history, [0])[0][1]), name
    worst: tuple[float | None, str] = (None, '')
    dof = data.response_dof[record]
    for each in _histories_behind(project, name, sources, past):
        # a record or a channel the screen left out says nothing of the event
        with core_refusals():
            got = samples_of(project[each])
        history = got.history
        rows = [k for k in got.used if history.known_dim(k) == 'acceleration']
        rows = [k for k in rows if history.response_dof[k] == dof] or rows
        for _label, value in channel_kurtosis(history, rows) if rows else ():
            if math.isfinite(value) and (worst[0] is None or value > worst[0]):
                worst = (float(value), each)
    return worst


def _masked_said(project: Any, read_from: str) -> list[str]:
    """What the screen masked of the time history a kurtosis was read from."""
    if not read_from:
        return []
    with core_refusals():
        said = samples_of(project[read_from]).said(read_from)
    return [f'{said}, and the kurtosis was read without it'] if said else []


def _kurtosis_of_little(project: Any, read_from: str) -> list[SpecifyFinding]:
    return little_left(project, read_from, 'The kurtosis') if read_from else []


def _start(op_id: str, kind: str = 'random') -> str:
    """The id of an operation somebody is pointed to, for one the service has and offers to an
    event of this kind; KeyError for any other."""
    if not any(_operation(op_id).id in offered_at(stage, kind) for stage in STAGES):
        raise KeyError(f'{op_id} is not offered to an event of the kind {kind}')
    return op_id


def _held_out(used: _Used, threshold: float) -> SpecifyFinding | None:
    """The finding of an event that is not Gaussian, or None."""
    if used.kurtosis is None or not used.kurtosis > threshold:
        return None
    return SpecifyFinding.of(
        'event_held_out', record_name=used.name, measured=used.kurtosis, measure='kurtosis',
        limit=threshold,
        effect=f'A Gaussian test does not stand for {used.name}, read from '
               f'{used.kurtosis_from}, so its damage is not in the test. Specify it by '
               'replication: make it an event of the kind Replication and derive that event by '
               f'itself with {_op_title(_start(REPLICATE, "replication"))}.',
        facts={'read_from': used.kurtosis_from},
        details={'object': used.object, 'read_from': used.kurtosis_from})


def _events_used(project: Any, params: Mapping[str, Any], record: DerivationRecord
                 ) -> tuple[list[_Used], list[str], list[SpecifyFinding]]:
    """The events a step uses, from the environment, what was left out, and the weights a person
    accepted are left out; on a replay, the events as the step recorded them."""
    replaying = being_replayed()
    if replaying is not None:
        step = record.steps[replaying[1]]
        return [_Used(entry['event']['name'], entry['record'], int(entry['event']['record']),
                      float(entry['event']['duration_s']), float(entry['event']['occurrences']),
                      entry['event']['kurtosis'], entry['event']['kurtosis_from'],
                      entry['event']['folded_by'],
                      float(entry['event'].get('uncertainty_db', 0.0)),
                      entry['event'].get('sources', ''), entry.get('class', ''))
                for entry in step.get('quality', ()) if 'event' in entry], [], []
    life_name, life = _life_of(project, record)
    wanted = _lines(params['events'])
    with core_refusals():
        chosen = [life.event(name) for name in wanted] or [
            each for each in life.events if each['kind'] in IN_THE_DAMAGE]
    left = [f'{each["name"]} ({KIND_LABELS[each["kind"]].lower()}) is not in the damage: it is '
            'specified by itself' for each in life.events
            if not wanted and each['kind'] not in IN_THE_DAMAGE]
    left += [f'{each["name"]} was left out of the life' for each in life.events
             if wanted and each['name'] not in wanted]
    for each in chosen:
        if each['kind'] not in IN_THE_DAMAGE:
            raise refused(f'{each["name"]} is of the kind {KIND_LABELS[each["kind"]]}, which has '
                          'no density to read damage from; it is specified by itself')
    if not chosen:
        raise refused(f'{life_name} has no random event to read damage from')
    spectra, records = _lines(params['spectra']), _lines(params['records'])
    for what, held in (('spectra', spectra), ('record numbers', records)):
        if held and len(held) != len(chosen):
            raise refused(f'{len(held)} {what} are given for {count_of(len(chosen), "event")} ('
                          + ', '.join(each['name'] for each in chosen) + '); give one for each',
                          detail=of_param('spectra' if held is spectra else 'records'))
    out, weights = [], {}
    little: list[SpecifyFinding] = []
    for k, event in enumerate(chosen):
        name, note = ((spectra[k], '') if spectra else _spectrum_of(project, life_name, event))
        data = project.get(name)
        if not isinstance(data, (Psd, TimeHistory)):
            raise refused(f'{name!r} is not a PSD or a time history of the project')
        row = _one_record(data, records[k] if records else '', name)
        past = _past(project, name)
        used = _Used(event['name'], name, row, float(event['duration_s']),
                     float(event['occurrences']), notes=[note] if note else [])
        if past.services:
            used.notes.append(f'{name} was itself compressed or synthesized, and is held to the '
                              'caps against the service it stands for')
        else:
            used.kurtosis, used.kurtosis_from = _peakedness(project, name, row, event['sources'],
                                                            past)
            used.notes += _masked_said(project, used.kurtosis_from)
        if event['kind'] == 'random_and_tones':
            used.notes.append('only what its spectrum holds is in the damage: tones specified '
                              'apart from it are not')
        little += _kurtosis_of_little(project, used.kurtosis_from)
        found = _held_out(used, params['kurtosis_threshold'])
        accepted = None if found is None else _acceptance(project, record, found)
        if accepted is not None and found is not None:
            used.folded_by = {'finding': found.name, 'by': accepted.by,
                              'text': accepted.reason, 'key': found.key}
        used.sources = sources_hash(event)
        said = stated_for(project, record, event['name']).get(name)
        if said is not None:
            weights[name] = float(said['weight'])
            used.adder_db = float(said['uncertainty_db'])
            used.source_class = said['class']
            if used.adder_db:
                used.notes.append(_added_words(used.adder_db, name, event['name']))
        out.append(used)
    left += alone(weights)
    found = [cannot_apply(
        project, params, 'weight', weights, 'damage_sum',
        'A sum of damage', 'it takes each event for the time it lasts, and a weight has no place '
        'in it')] if unequal(weights) else []
    return out, left, [*found, *{each.record_name: each for each in little}.values()]


def _added_words(decibels: float, name: str, event: str) -> str:
    return (f'{decibels:g} dB of uncertainty added to {name}, as {event} states, before its '
            'damage was read')


@dataclass
class _Life:
    """A life read: its spectra and all that a step or a view says of it."""

    mission: ms.MissionSpectra
    used: list[_Used]
    findings: list[SpecifyFinding]
    notes: list[str]
    #: the object each service spectrum is in, by the id of the spectrum
    known: dict[int, str]

    @property
    def quality(self) -> list[dict[str, Any]]:
        """An entry for each event: what the life was, and what was made of it."""
        out = []
        for used, reading in zip(self.used, self.mission.events, strict=True):
            data = reading.event.data
            out.append({'record': used.object, 'channels': [data.record_label(used.record)],
                        'event': {'name': used.name, 'record': used.record,
                                  'duration_s': used.duration_s,
                                  'occurrences': used.occurrences, 'kurtosis': used.kurtosis,
                                  'kurtosis_from': used.kurtosis_from,
                                  'folded_by': used.folded_by,
                                  'uncertainty_db': used.adder_db, 'sources': used.sources,
                                  'held_out': reading.held is not None},
                        'notes': [(f'{used.name}, {lasting(used.duration_s)}, {used.occurrences:g} '
                                   f'times{", held out" if reading.held is not None else ""}'),
                                  *used.notes, *reading.spectra.notes],
                        'applied': applied(uncertainty_db=used.adder_db),
                        **({'class': used.source_class} if used.source_class else {}),
                        'findings': [each.as_dict() for each in self.findings
                                     if each.record_name in (used.name, used.object)]})
        out[0]['findings'] += [each.as_dict() for each in self.findings
                               if each.kind in ('terms_not_applied', 'mostly_masked')]
        return out

    @property
    def objects(self) -> list[str]:
        return list(dict.fromkeys(used.object for used in self.used))


def _basis(params: Mapping[str, Any]) -> str:
    basis = params['basis'].strip()
    if not basis:
        raise refused('say what the fatigue exponent and Q rest on: neither has a default, and '
                      'the record keeps what they were taken from', detail=of_param('basis'))
    return basis


def _lines_held(data: Psd, record: int) -> tuple[float, float]:
    """The first and the last frequency `data` has a level at. Not the edges of their bins
    (`fatigue.held_band`): a test written there would stand where service has no level."""
    refusal = spectrum_refusal(data, record)
    if refusal is not None:
        raise ValueError(refusal)
    f, level = np.asarray(data.abscissa, dtype=float), np.real(data.ordinate[record])
    held = f[np.isfinite(level) & (level > 0.0) & (f > 0.0)]
    if not held.size:
        raise ValueError(f'record {record + 1} holds no level above zero')
    return float(held.min()), float(held.max())


def _frequencies(params: Mapping[str, Any], spectra: Sequence[tuple[Any, int]]) -> np.ndarray:
    """The natural frequencies: over the band given, or the one the spectra share, whose ends
    are among them."""
    low, high = params['low'], params['high']
    with core_refusals():
        bands = [_lines_held(data, record) for data, record in spectra if isinstance(data, Psd)]
        tops = [each[1] for each in bands] + [data.sample_rate / 20.0 for data, _r in spectra
                                              if isinstance(data, TimeHistory)]
    if not low:
        if not bands:
            raise refused('the life is all time histories, which do not say where their band '
                          'starts: give the lowest natural frequency', detail=of_param('low'))
        low = max(each[0] for each in bands)
    high = high or min(tops)
    if not (low > 0.0 and high >= low * 2.0 ** _LEAST_OCTAVES):
        raise refused(f'the band to read the life over, {hertz(low, high)}, is under an '
                      'octave; give its ends', detail=of_param('low', 'high'))
    # past the lines there is no input: half an octave or so of the band's own edge is read, and
    # a frequency mistyped by a digit is not
    first, last = min((each[0] for each in bands), default=low), max(tops)
    for end, typed, beyond, held in (('From', params['low'], params['low'] < first / 2.0, first),
                                     ('To', params['high'], params['high'] > 2.0 * last, last)):
        if typed and beyond:
            raise bad_request(f'{end} is {hertz(typed)}, more than an octave past what the spectra '
                              f'hold, which end at {hertz(held)}: type a frequency nearer it, or '
                              '0 for the band they share',
                              of_param('low' if end == 'From' else 'high'))
    natural = octave_frequencies(low, high, params['per_octave'])
    return np.append(natural[natural < high * (1.0 - 1e-6)], high)


def _read_life(project: Any, params: Mapping[str, Any]) -> _Life:
    """The damage and the extreme response of the derivation's life."""
    record = _record_of(project, params)
    used, left, findings = _events_used(project, params, record)
    events, accepted, notes = [], {}, list(left)
    known: dict[int, str] = {}
    rests = _typed(params['rest_levels'], 'Level at rest', 'm/s²')
    for name in rests:
        if name not in [each.name for each in used]:
            raise refused(f'a level at rest is given for {name!r}, which is not one of the events '
                          'read: ' + ', '.join(each.name for each in used))
    for each in used:
        past = _past(project, each.object)
        data, ends = band_ends.filled(project, each.object)
        if isinstance(data, TimeHistory):
            data = unbroken(project, each.object, each.record, 'Damage counted by rainflow')
        findings += [found for found in ends if found not in findings]
        data = raised(_with_past(data, past), each.adder_db)
        known[id(data)] = each.object
        known.update({id(service.asd): name for service, name in past.services})
        history = isinstance(data, TimeHistory)
        found = _held_out(each, params['kurtosis_threshold'])
        by = each.folded_by
        folded = None if by is None else FindingName(by['finding'], by.get('key', ''))
        if by is not None and folded is not None and not any(
                accepts(held, folded, held.get('of', ())) for held in record.acceptances):
            asked_for(record, folded)
            raise refused(f'nobody has accepted in this derivation: {by["finding"]}')
        if found is not None and by is None:
            findings.append(found)
        if not history and each.kurtosis is None and not past.services \
                and not params['steady_gaussian']:
            raise refused(f'{each.object}, the spectrum of {each.name}, has no time history '
                          'behind it to read a kurtosis from; say that such spectra are steady '
                          'and Gaussian, or give the event its time history',
                          detail=of_param('steady_gaussian'))
        if found is not None and by is not None:
            if history:
                accepted[each.name] = ms.Acceptance(by['by'], by['text'])
            else:
                notes.append(f'{each.name}: a kurtosis of {each.kurtosis:.3g} accepted in a '
                             f'Gaussian test by {by["by"]}'
                             + (f' ({by["text"]})' if by['text'] else ''))
        with core_refusals():
            events.append(ms.Event(
                each.name, data, each.duration_s, each.occurrences, each.record,
                steady_gaussian=not history,
                route='replication' if found is not None and by is None and not history
                else None, rest=rests.get(each.name)))
    if any(each.kurtosis is None for each in used):
        notes.append('no kurtosis was read for '
                     + ', '.join(each.name for each in used if each.kurtosis is None))
    group = ms.Series if params['together'] == 'series' else ms.Alternatives
    with core_refusals():
        mission = ms.mission_spectra(
            group('life', tuple(events)), b=params['b'], q=params['q'],
            frequencies=_frequencies(params, [(each.data, each.record) for each in events]),
            kurtosis_threshold=params['kurtosis_threshold'], acceptances=accepted,
            progress=hook())
    notes += [each for each in mission.notes if 'held out' not in each]
    return _Life(mission, used, [*findings, *mission.findings], notes, known)


# ---- views ----------------------------------------------------------------------------------


def _curve(name: str, role: Any, x: Any, y: Any) -> dict[str, Any]:
    return v.drawable(name, role, x, y, positive=True, x_above_zero=True)


def _against(mission: ms.MissionSpectra, test: Any = None, name: str = '') -> list[dict]:
    """The life against a test, in damage and in extreme response, on one frequency axis."""
    unit, f = unit_text('acceleration'), mission.frequency
    natural = v.axis('Natural frequency', 'Hz', 'log')
    damage, extreme = [], []
    for each in mission.events:
        said = each.event.name + (' (held out)' if each.held is not None else '')
        damage.append(_curve(said, 'other', f, each.spectra.fds))
        extreme.append(_curve(said, 'other', f, each.spectra.ers))
    if mission.fds is not None:
        damage.insert(0, _curve('Life', 'measured', f, mission.fds))
        extreme.insert(0, _curve('Life', 'measured', f, mission.ers))
    if test is not None:
        damage.append(_curve(name, 'reference', f, test.fds))
        extreme.append(_curve(name, 'reference', f, test.ers))
    beside = 'Life' if test is None else 'Life and Test'
    return [v.spectrum(f'{beside}, Fatigue Damage: b = {mission.b:g}, Q = {mission.q:g}, C = 1',
                       natural, v.axis('Damage', f'({unit})^{mission.b:g}', 'log'), damage,
                       link='frequency'),
            v.spectrum(f'{beside}, Extreme Response: Q = {mission.q:g}', natural,
                       v.axis('Extreme response', unit, 'log'), extreme, link='frequency')]


def _finding_views(project: Any, findings: Sequence[SpecifyFinding], record: DerivationRecord
                   ) -> list[dict]:
    """The findings in the words they are accepted by, and who has accepted each."""
    if not findings:
        return []
    from hertzforge.core.specify_findings import ACTIONS

    rows = []
    for each in findings:
        by = _acceptance(project, record, each)
        rows.append([each.shown, each.effect, ' '.join(
            ACTIONS[action] for action in (each.default_action, *each.actions)),
            f'Accepted by {by.by}' if by else 'Needs a person' if each.person_only else 'Look'])
    return [v.table('Findings', ('Finding', 'What It Does', 'What to Do', 'State'), rows)]


def _shown(title: str, rows: Sequence[dict], notes: Sequence[str]) -> dict[str, Any]:
    return v.reading(title, [*rows, *v.notes(dict.fromkeys(notes), 'warn')])


def _ratio_row(ratio: float, where: float, rms: float) -> list[dict]:
    over = ratio > CAP['asd'] * (1.0 + 1e-9) or rms > CAP['rms'] * (1.0 + 1e-9)
    return [v.row(f'Highest test level over service level, on the PSD, cap {CAP["asd"]:g}',
                  f'{ratio:.4g} at {hertz(where)}' if math.isfinite(ratio) else
                  f'no service level at {hertz(where)}', None, 'fail' if over else 'pass'),
            v.row(f'Test RMS over the loudest event\'s RMS, cap {CAP["rms"]:g}', f'{rms:.4g}', None,
                  'fail' if over else 'pass')]


# ---- findings of a test ---------------------------------------------------------------------


def _over_caps(label: str, ratio: float, where: float | None, rms: float
               ) -> SpecifyFinding | None:
    """The finding of a level over the caps, 4 on the PSD and 2 on the rms; None inside them."""
    on_asd = ratio > CAP['asd'] * (1.0 + 1e-9)
    if not on_asd and not rms > CAP['rms'] * (1.0 + 1e-9):
        return None
    at = () if where is None else ((where, where),)
    if on_asd and not math.isfinite(ratio):
        return SpecifyFinding.of(
            'test_over_caps', record_name=label, bands=at, facts={'service': 0.0},
            effect=f'The test has a level at {hertz(where)} where service has none.')
    measured, what, cap = ((ratio, 'PSD', CAP['asd']) if on_asd else (rms, 'rms', CAP['rms']))
    return SpecifyFinding.of(
        'test_over_caps', record_name=label, bands=at if on_asd else (), measured=measured,
        measure=f'times service on the {what}', limit=cap,
        effect=f'The test is {measured:.4g} times service on the {what}, over the cap of '
               f'{cap:g}. The exponent is not trusted to trade that much level for time.',
        facts={'on_asd': on_asd}, details={'asd_ratio': ratio, 'rms_ratio': rms})


def _below_service(label: str, rms: float) -> SpecifyFinding | None:
    below = -20.0 * math.log10(rms) if rms > 0.0 and math.isfinite(rms) else 0.0
    if below <= ms.LEVEL_TOLERANCE_DB:
        return None
    return SpecifyFinding.of(
        'level_below_service', record_name=label, measured=below, unit='dB',
        measure='below the loudest event on the rms', limit=ms.LEVEL_TOLERANCE_DB,
        effect='What depends on level and not on time, a rattle or a yield, is tested less than '
               'service does.')


def _under_target(label: str, test: ms.SynthesizedTest, at_ends: np.ndarray, tolerance: float,
                  carried: bool) -> list[SpecifyFinding]:
    """The damage a synthesized test does not do, over the tolerance: at the natural
    frequencies, between them, and what the last octave past the ends still leaves out."""
    out = []
    # reading closer is offered where the mission holds what its natural frequencies do not show
    closer = 'read_closer' if ms.closer_helps(test.between_error_db,
                                              test.between_rise_db) else 'keep'
    for frequency, error, where, action in (
            (test.frequency, at_ends, 'at the natural frequencies',
             closer if carried else 'carry_on'),
            (test.between_frequency, test.between_error_db, 'between the natural frequencies',
             closer)):
        low = np.where(np.isfinite(error), -np.asarray(error), -np.inf)
        if not low.size or not low.max() > tolerance:
            continue
        k = int(np.argmax(low))
        out.append(SpecifyFinding.of(
            'damage_under_target', record_name=label, default_action=action,
            bands=((float(frequency[k]), float(frequency[k])),), measured=float(low[k]),
            unit='dB', measure=f'low in level {where}', limit=tolerance,
            effect=f'The test does less than the damage asked for at {int((low > tolerance).sum())}'
                   f' of {count_of(low.size, "frequency", "frequencies")}.',
            facts={'between': frequency is test.between_frequency,
                   'low_at': [int((low > tolerance).sum()), int(low.size)]}))
    if test.edge_error_db > tolerance:
        out.append(SpecifyFinding.of(
            'damage_under_target', record_name=label, default_action='keep',
            measured=test.edge_error_db, unit='dB', limit=tolerance,
            measure='changed by the last octave past the ends', facts={'past_ends': True},
            effect='Carrying the spectrum on further would still change the damage at the ends '
                   'of the band.'))
    return out


def _stacked(label: str, margins: Sequence[ms.Margin]) -> SpecifyFinding | None:
    presets = list(dict.fromkeys(each.name for each in margins if each.name != ms.FREE))
    if len(presets) < 2:
        return None
    return SpecifyFinding.of(
        'margins_stacked', record_name=label, facts={'margins': presets},
        effect=f'It rests on spectra that carry {" and ".join(map(ms.margin_words, presets))}. '
               'Each document\'s margin is the whole of what it asks for, and two are never added.')


def _within(price: ms.ResponsePrice, allowed: float, label: str) -> SpecifyFinding | None:
    with core_refusals():
        found = ms.response_finding(price, allowed)
    return None if found is None else replace(found, record_name=label)


def _price_row(price: ms.ResponsePrice, allowed: float) -> dict[str, Any]:
    return v.row('Extreme response over service, at most', f'{price.largest_db:+.2f} dB at '
                 f'{hertz(price.largest_frequency)}, {allowed:g} dB allowed', None,
                 'pass' if price.largest_db <= allowed else 'warn')


# ---- making a step --------------------------------------------------------------------------


def _write(project: Any, op_id: str, params: Mapping[str, Any], stage: str,
           reads: Mapping[str, Sequence[str]], made: Any, name: str, step_says: Mapping[str, Any]
           ) -> str:
    """Add `made`, linked with what it came from, as a step of the derivation; its name."""
    services = [each['record'] for each in step_says['quality'] if 'stands_for' in each]
    already = {each for names in reads.values() for each in names}
    more = [each for each in dict.fromkeys(services) if each not in already]
    with step_of(project, op_id, params, stage, {**reads, 'service': more}) as step:
        _say(step, step_says)
        added = ''
        if made is not None:
            with core_refusals():
                added = project.add(name, made)
            step.produced.append(added)
            step.of[added] = list(already)
    if added:
        with contextlib.suppress(ValueError):       # a group that will not take it
            project.link(next(iter(already)), added)
    return added


def _say(step: Step, says: Mapping[str, Any]) -> None:
    step.note, step.quality = says['note'], says['quality']
    step.references = list(says.get('references', ()))
    step.presets = list(says.get('presets', ()))


#: what the caps and the damage rest on, as a step's references
_REFERENCES = ('MIL-STD-810H (2019), Method 514.8, Annex A 2.2 (the caps)',
               'MIL-STD-810H (2019), Method 514.8, Annex F Appendix C (the damage index)')


# ---- the operations -------------------------------------------------------------------------


def life_damage(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.life_damage`: the damage and the extreme response of each event of the
    derivation's life and of all of them together (`core.mission.mission_spectra`). With `keep`,
    recorded as a step of the derivation; it makes no object."""
    basis = _basis(params)
    life = _read_life(project, params)
    mission = life.mission
    if params['keep']:
        _write(project, LIFE, params, 'combine', {'spectra': life.objects}, None, '', {
            'note': f'Damage track: the life at b = {params["b"]:g} and Q = {params["q"]:g}, '
                    f'from {basis}',
            'quality': [*life.quality, {'record': life.objects[0], 'notes': life.notes}],
            'references': _REFERENCES})
    rows = [[each.name, each.object, f'{each.duration_s:g}', f'{each.occurrences:g}',
             f'{each.duration_s * each.occurrences:g}',
             'Not read' if each.kurtosis is None else f'{each.kurtosis:.3g}, {each.kurtosis_from}',
             'Held out' if read.held is not None else
             f'In, accepted by {each.folded_by["by"]}' if each.folded_by else 'In']
            for each, read in zip(life.used, mission.events, strict=True)]
    views = [*_against(mission),
             v.table('Events of the Life', ('Event', 'Spectrum', 'Duration [s]', 'Occurrences',
                                            'Total [s]', 'Kurtosis', 'In the Damage'), rows),
             *_finding_views(project, life.findings, _record_of(project, params))]
    views.append(_shown('Life', [
        v.row('In the damage', f'{mission.duration:g}', 's', 'info'),
        v.row('Exponent and Q', f'b = {mission.b:g}, Q = {mission.q:g}, from {basis}', None,
              'info')], life.notes))
    return views


def damage_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.damage_test`: the spectrum that does the life's damage in the test duration
    (`core.mission.synthesize`), read back against the life in damage and in extreme response.
    With `keep`, added as a specification and recorded."""
    basis = _basis(params)
    record = _record_of(project, params)
    life = _read_life(project, params)
    mission, seconds = life.mission, params['test_duration']
    label = f'{", ".join(each.event.name for each in mission.folded)} in {lasting(seconds)}'

    def synthesized(acceptance: ms.Acceptance) -> ms.SynthesizedTest:
        with core_refusals():
            return ms.synthesize(mission, seconds, form=params['form'],
                                 user_damage_factor=params['damage_factor'],
                                 acceptance=acceptance, progress=hook())

    # nobody's, so that a level over the caps can be shown, and named to be accepted
    test = synthesized(_NOBODY)
    carried = params['span'] == 'extended'
    made = test.extended if carried else test.asd
    spectra, errors, price = test.test, test.level_error_db, test.price
    ratio, where, rms = test.asd_ratio, None, test.rms_ratio
    said = ms.over_service(made)
    if said is not None:
        ratio, where, _level, rms = said
    if carried:
        errors = test.extended_error_db
        with core_refusals():
            spectra = psd_spectra(made, b=mission.b, q=mission.q, duration=seconds,
                                  frequencies=mission.frequency)
            price = ms.response_price(mission, spectra)
    over = _over_caps(label, ratio, where, rms)
    accepted = None if over is None else _acceptance(project, record, over)
    if test.acceptance is not None and accepted is not None:
        test = synthesized(accepted)
        made = test.extended if carried else test.asd
    if params['keep'] and over is not None and accepted is None:
        raise _wait_for(over, 'Give the test more time')
    judged = [over, _within(price, params['allowed_db'], label), _below_service(label, rms),
              *_under_target(label, test, errors, params['tolerance_db'], carried),
              _stacked(label, made.margins)]
    found = [each for each in judged if each is not None]
    notes = [*life.notes, *test.notes]
    past = _life_step(record, being_replayed())
    if past is not None and (past['b'], past['q']) != (params['b'], params['q']):
        notes.append(f'the life was read at b = {past["b"]:g} and Q = {past["q"]:g} at Combine, '
                     'and not at the values of this test')
    name = params['name'].strip() or f'{record.event} Damage Test'
    if params['keep']:
        by_event = {each.name: each.object for each in life.used}
        name = _write(project, TEST, params, 'margin_duration', {'spectra': life.objects}, made,
                      name, {
            'note': f'Damage track: {count_of(len(mission.folded), "event")} in '
                    f'{lasting(seconds)} at '
                    f'b = {mission.b:g} and Q = {mission.q:g}, from {basis}',
            'quality': [*life.quality, {
                'record': life.objects[0], 'track': 'damage', 'test_duration': seconds,
                'service_duration': mission.duration, 'service_duration_unit': 's',
                'service_events': _service_said(project, record, mission),
                'edge_error_db': test.edge_error_db,
                'between_error_db': _lowest(test.between_error_db),
                'level_error_db': _lowest(errors),
                'asd_ratio': ratio if math.isfinite(ratio) else 'no service level',
                'rms_ratio': rms if math.isfinite(rms) else 'no service level',
                'price_db': price.largest_db,
                'findings': [each.as_dict() for each in found], 'notes': notes},
                *_service_entries(project, made.stands_for, life.known, by_event)],
            'references': _REFERENCES})
    rows = [v.row('Test', f'{lasting(seconds)} for {lasting(mission.duration)} of '
                          f'service', None, 'info'),
            *_ratio_row(ratio, math.nan if where is None else where, rms),
            _price_row(price, params['allowed_db']),
            _worst_row('Damage at the natural frequencies', errors, params['tolerance_db']),
            _worst_row('Damage between them', test.between_error_db, params['tolerance_db']),
            v.row('Left out past the ends', test.edge_error_db, 'dB',
                  'pass' if test.edge_error_db <= params['tolerance_db'] else 'warn'),
            v.row('Exponent and Q', f'b = {mission.b:g}, Q = {mission.q:g}, from {basis}', None,
                  'info')]
    return [_levels(name, made, made.stands_for), *_against(mission, spectra, name),
            *_finding_views(project, [*life.findings, *found], record), _shown(name, rows, notes)]


def _life_step(record: DerivationRecord, replaying: Any) -> dict[str, Any] | None:
    """The params the life was last read with in this record before the step being made."""
    steps = record.steps if replaying is None else record.steps[:replaying[1]]
    return next((step['params'] for step in reversed(steps) if step['operation'] == LIFE), None)


def _lowest(error: Any) -> float | None:
    held = np.asarray(error)[np.isfinite(error)]
    return float(held.min()) if held.size else None


def _worst_row(label: str, error: Any, tolerance: float) -> dict[str, Any]:
    low = _lowest(error)
    if low is None:
        return v.row(label, 'not read', None, 'info')
    return v.row(f'{label}, least, as level', low, 'dB', 'pass' if low >= -tolerance else 'warn')


def _levels(name: str, made: Any, services: Sequence[ms.Service]) -> dict[str, Any]:
    """A test spectrum over the service spectra it stands for."""
    lines = [v.shaped(f'{each.name}, {lasting(each.duration)}', 'measured', each.asd,
                      *v.drawable_points(each.asd.abscissa, np.real(each.asd.ordinate[each.record]),
                                         True, True)) if each.asd.interpolation == 'log_log' else
             _curve(f'{each.name}, {lasting(each.duration)}', 'measured', each.asd.abscissa,
                    np.real(each.asd.ordinate[each.record])) for each in services]
    lines.append(_curve(name, 'reference', made.abscissa, np.real(made.ordinate[0])))
    return v.spectrum(f'{name} over Service', v.axis('Frequency', 'Hz', 'log'),
                      v.axis('PSD', unit_text(DENSITY), 'log'), lines)


def _source(project: Any, params: Mapping[str, Any], whole: str) -> tuple[Any, int]:
    """The spectrum a step works on and its row. A matrix is refused with what works on all of
    it, `whole`."""
    data = project[params['source']]
    if params['record'] > data.num_records:
        raise refused(f'{params["source"]} has {count_of(data.num_records, "record")}',
                      detail=of_param('record'))
    if any(a != b for a, b in zip(data.reference_dof or data.response_dof, data.response_dof,
                                  strict=True)):
        raise refused(f'{params["source"]} is a matrix with cross terms, and this works on one '
                      f'spectrum, which would leave the rest behind. {whole}')
    return data, params['record'] - 1


def compress_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compress_test`: one steady, Gaussian spectrum shortened by the exponent rule
    (`core.mission.compress_event`), inside caps of 4 on the PSD and 2 on the rms over the
    service it first stood for. What it lasts now is read from the step that made it, or is the
    event's own time in the environment. With `keep`, added and recorded."""
    basis = _basis(params)
    record = _record_of(project, params)
    data, row = _source(project, params, 'Derive Reference Matrix shortens the test and keeps the matrix whole')
    name, replaying = params['source'], being_replayed()
    little: list[SpecifyFinding] = []
    if replaying is not None:
        step = record.steps[replaying[1]]
        own = next(each for each in step['quality'] if 'service_duration' in each)
        service, event, kurtosis = own['service_duration'], own['of_event'], None
        past = _Past([_service_of(project, each, each['record'], False)
                      for each in step['quality'] if 'stands_for' in each] if own['again'] else [],
                     margins=[_held_margin(each) for each in own['margins']])
        adder, told = float(own.get('uncertainty_db', 0.0)), []
        beyond = own.get('over_events_own_level_db')
        within = None if beyond is None else (beyond - own['compression_db'], 0.0)
        in_service = own.get('service_events', [])
    else:
        past = _past(project, name)
        _life, life = _life_of(project, record)
        with core_refusals():
            listed = life.event(record.event)
        event = listed['name']
        service = past.seconds or float(listed['duration_s']) * float(listed['occurrences'])
        in_service = [_lasting(event, listed['duration_s'], listed['occurrences'],
                            listed.get('chosen', {})) if not past.seconds else
                   _lasting(past.seconds_from[0], past.seconds, 1.0,
                            {'duration_s': past.seconds_from[1]} if past.seconds_from[1] else {})]
        kurtosis, read_from = ((None, '') if past.services else
                               _peakedness(project, name, row, listed['sources'], past))
        held = _held_out(_Used(event, name, row, service, 1.0, kurtosis, read_from),
                         params['kurtosis_threshold'])
        if held is not None:
            raise refused(f'{held.shown}. {held.effect} The exponent rule rests on a Gaussian '
                          'response, so no acceptance lets it through')
        if kurtosis is None and not past.services and not params['steady_gaussian']:
            raise refused(f'{name} has no time history behind it to read a kurtosis from; say '
                          'that it is steady and Gaussian', detail=of_param('steady_gaussian'))
        words = stated_for(project, record, event).get(name)
        adder = 0.0 if words is None else float(words['uncertainty_db'])
        told = [_added_words(adder, name, event)] if adder else []
        told += _masked_said(project, read_from)
        little = _kurtosis_of_little(project, read_from)
        told += [] if words is None else alone({name: float(words['weight'])})
        within = _decibels_held(project, past, adder)
    data = raised(_with_past(data, past), adder)
    known = {id(data): name, **{id(each.asd): held for each, held in past.services}}
    seconds = params['test_duration']
    label = f'{name} in {lasting(seconds)}'

    def compressed(acceptance: ms.Acceptance) -> ms.CompressedEvent:
        with core_refusals():
            return ms.compress_event(
                ms.Event(event, data, service, 1.0, row, steady_gaussian=True),
                exponent=params['exponent'], convention=params['convention'], q=params['q'],
                frequencies=_frequencies(params, [(data, row)]), test_duration=seconds,
                acceptance=acceptance)

    done = compressed(_NOBODY)
    total = 10.0 ** (done.compression.total_db / 10.0)
    over = (None if done.compression.acceptance is None else
            _over_caps(label, total, None, math.sqrt(total)))
    accepted = None if over is None else _acceptance(project, record, over)
    if accepted is not None:
        done = compressed(accepted)
    if params['keep'] and over is not None and accepted is None:
        raise _wait_for(over, 'Give the test more time')
    judged = [over, _within(done.price, params['allowed_db'], label),
              _below_service(label, math.sqrt(total)), _stacked(label, done.asd.margins)]
    found = [*(each for each in judged if each is not None), *little]
    b = done.compression.trade.b
    made, called = done.asd, params['name'].strip() or after(name, 'Compressed')
    if params['keep']:
        entry = {'record': name, 'channels': [data.record_label(row)], 'track': 'exponent rule',
                 'of_event': event, 'service_duration': service, 'service_duration_unit': 's',
                 'service_events': in_service, 'test_duration': seconds,
                 'again': bool(past.services), 'level_db': done.compression.level_db,
                 'earlier_db': done.compression.total_db - done.compression.level_db,
                 'compression_db': done.compression.total_db,
                 **({} if within is None else {
                     'over_events_own_level_db': done.compression.total_db + sum(within)}),
                 'kurtosis': kurtosis,
                 'uncertainty_db': adder, 'applied': applied(uncertainty_db=adder),
                 'price_db': done.price.largest_db,
                 'margins': [_margin_said(each) for each in past.margins],
                 'findings': [each.as_dict() for each in found],
                 'notes': [*told, *done.notes]}
        called = _write(project, COMPRESS, params, 'margin_duration', {'source': [name]}, made,
                        called, {
            'note': f'Damage track, by the exponent rule: {lasting(service)} in '
                    f'{lasting(seconds)} at '
                    f'b = {b:g} on the rms, from {basis}',
            'quality': [entry, *_service_entries(project, made.stands_for, known, {event: name})],
            'references': _REFERENCES})
    mission = ms.mission_spectra(
        ms.Event(event, data, service, 1.0, row, steady_gaussian=True), b=b, q=params['q'],
        frequencies=done.test.frequency)
    rows = [v.row('Test', f'{lasting(seconds)} for {lasting(service)}', None, 'info'),
            v.row('Level added', done.compression.level_db, 'dB', 'info'),
            v.row(f'Test level over what it is held to, on the PSD, cap {CAP["asd"]:g}',
                  f'{total:.4g}: '
                  + _over_words(done.compression.total_db, within, bool(past.services)), None,
                  'pass' if over is None else 'fail'),
            _price_row(done.price, params['allowed_db']),
            v.row('Exponent and Q', f'b = {b:g} on the rms, Q = {params["q"]:g}, from {basis}',
                  None, 'info')]
    return [_levels(called, made, made.stands_for), *_against(mission, done.test, called),
            *_finding_views(project, found, record), _shown(called, rows, [*told, *done.notes])]


def _margin_said(each: ms.Margin) -> dict[str, Any]:
    return {'name': each.name, 'decibels': each.decibels, 'reference': each.reference}


def damage_test_margin(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.damage_test_margin`: a test spectrum with one margin added
    (`core.mission.with_margin`). A second preset on one that carries a preset is refused. With
    `keep`, added as a new object and recorded."""
    record = _record_of(project, params)
    data, row = _source(project, params, 'Add Margin raises the matrix whole')
    name, replaying = params['source'], being_replayed()
    if replaying is None:
        past = _past(project, name)
    else:
        held = record.steps[replaying[1]]['quality'][0]['margins']
        past = _Past(margins=[_held_margin(each) for each in held])
    value = params['decibels'] if params['preset'] == ms.FREE else params['preset']
    below = None
    if params['preset'] == ms.FREE:
        # one that is not kept is drawn with the finding on it, and is nothing to issue
        below = (below_zero(project, params, [name], value) if params['keep'] else
                 margin_finding(project, [name], value))
    accepted = None if below is None else _acceptance(project, record, below)
    with core_refusals():
        chosen = ms.margin(value, accepted or (None if below is None else _NOBODY))
        stacked = _stacked(name, [*past.margins, chosen])
        if stacked is not None:
            raise refused(f'{stacked.name} Put the margin on the spectrum before any margin')
        made = ms.with_margin(_with_past(data, past), chosen, row,
                              acceptance=accepted or (None if below is None else _NOBODY))
    # a floor put on at an earlier step stands under the margin this one adds
    floors = [each for each, _on in _margins_behind(project, params[INSIDE.name], name)[1]] \
        if chosen.decibels else []
    order = ms.other_order([chosen.name], floors, ms.FLOOR_FIRST, name)
    found = [each for each in (below, order) if each is not None]
    notes = [f'{ms.margin_words(each.name)} was on it already, {each.decibels:+g} dB' for each in past.margins]
    said = ms.over_service(made)
    if said is not None:
        notes.append(f'with the margin the test is {said[0]:.4g} times service on the PSD at '
                     f'{hertz(said[1])}; the caps hold for the shortening, before margin')
    of_table = '' if chosen.name == ms.FREE else ms.floor_of_table(
        chosen.name, ms.floors_on(_steps_behind(project, params[INSIDE.name]), name))
    floor = ms.floor_said(of_table) if of_table else ''
    ordered = ('Order: floor first, margin after, so the bands raised stand at the floor plus the '
               'margin' if floors else '')
    called = params['name'].strip() or f'{name} with Margin'
    picked = picked_margin(PRESET, chosen.name, chosen.decibels, chosen.reference)
    if params['keep']:
        called = _write(project, MARGIN, params, 'margin_duration', {'source': [name]}, made,
                        called, {
            'note': f'Damage track: {chosen.decibels:+g} dB, {ms.margin_words(chosen.name)}'
                    + (f'; {floor}' if floor else '')
                    + (f'; {ordered}' if ordered else ''),
            'quality': [{'record': name, 'channels': [data.record_label(row)],
                         'margin': picked, 'margins': [_margin_said(each) for each in past.margins],
                         'findings': [each.as_dict() for each in found], 'notes': notes,
                         **({'minimum_workmanship': of_table} if floor else {})}],
            'presets': [{'name': chosen.name, 'sets': {'decibels': chosen.decibels},
                         'reference': '' if chosen.name == ms.FREE else chosen.reference}]})
    f = made.abscissa
    plot = v.spectrum(called, v.axis('Frequency', 'Hz', 'log'),
                      v.axis('PSD', unit_text(DENSITY), 'log'),
                      [_curve(name, 'measured', data.abscissa, np.real(data.ordinate[row])),
                       _curve(called, 'reference', f, np.real(made.ordinate[0]))])
    rows = [v.row('Margin', chosen.decibels, 'dB', 'info'),
            v.row('From', chosen.reference, None, 'info')]
    if floor:
        rows.append(v.row('Floor', floor, None, 'info'))
    if ordered:
        rows.append(v.row('Order', ordered.removeprefix('Order: '), None, 'info'))
    if chosen.axis_seconds is not None:
        rows.append(v.row('The same document asks for, each axis', chosen.axis_seconds, 's',
                          'info'))
    return [plot, *_finding_views(project, found, record), _shown(called, rows, notes)]


# ---- which track ----------------------------------------------------------------------------


def track_for(events: int, exposure: float, test: float, kurtosis: float | None,
              threshold: float = ms.KURTOSIS_THRESHOLD) -> tuple[str, str]:
    """(track, reason) for an event, by rules this project set itself: the ladder.

    Parameters
    ----------
    events : int
        How many random events the life has.
    exposure : float
        The seconds of service the test is to stand for.
    test : float
        The seconds the test can run.
    kurtosis : float or None
        The event's, None when it is not known.
    """
    if kurtosis is not None and kurtosis > threshold:
        return 'Replication', (f'its kurtosis of {kurtosis:.3g} is over {threshold:g}, so a '
                               'Gaussian test does not stand for it')
    ratio = exposure / test
    if ratio <= 1.0:
        return 'Envelope', (f'the test runs {lasting(test)} and service lasts '
                            f'{lasting(exposure)}, so no '
                            'level has to be raised for time: an envelope with a margin is the '
                            'test')
    if events > 1:
        return 'Damage equivalence', (
            f'{count_of(events, "event")} that last {lasting(exposure)} in all are to be one test '
            f'of '
            f'{lasting(test)}, '
            f'{ratio:.4g} to 1; an envelope would hold the loudest for as long as all of them, '
            'and equal damage weighs each by its time')
    return 'Exponent rule', (
        f'one event of {lasting(exposure)} is to be a test of {lasting(test)}, {ratio:.4g} to 1; '
        f'the '
        f'exponent rule raises its envelope for that, by no more than {CAP["asd"]:g} on the PSD')


#: the operation each track starts with, and the kind of event it is run on
_STARTS = {'Envelope': ('project.derive_specification', 'random'),
           'Exponent rule': (COMPRESS, 'random'), 'Damage equivalence': (TEST, 'random'),
           'Replication': (REPLICATE, 'replication')}


def _starts_with(track: str) -> str:
    """What a track starts with, in words."""
    op_id, kind = _STARTS[track]
    return _op_title(_start(op_id, kind)) + (', on an event of the kind Replication, derived by itself'
                                  if track == 'Replication' else '')


def suggest_test_track(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.suggest_test_track`: which track fits an event, by plain rules on
    how long service is over the test, how many events there are and the kurtosis. It changes
    nothing and is not a step."""
    life_name = params['environment']
    life = project[life_name]
    with core_refusals():
        event = life.event(params['event'])
    random = [each for each in life.events if each['kind'] in IN_THE_DAMAGE]
    if event['kind'] not in IN_THE_DAMAGE:
        raise refused(f'{event["name"]} is of the kind {KIND_LABELS[event["kind"]]}; the tracks '
                      'here are for a random event')
    if not params['test_duration'] > 0.0:
        raise refused('give the time the test can run', detail=of_param('test_duration'))
    kurtosis: float | None = None
    read_from, notes = '', []
    try:
        name, _note = _spectrum_of(project, life_name, event)
        data, past = project[name], _past(project, name)
        read = [_peakedness(project, name, k, event['sources'], past)
                for k in (samples_of(data).used if isinstance(data, TimeHistory)
                          else range(data.num_records))]
        kurtosis, read_from = max(read, key=lambda each: each[0] or 0.0)
        notes += _masked_said(project, read_from)
        notes += [each.describe() for each in _kurtosis_of_little(project, read_from)]
    except Exception as error:                      # noqa: BLE001 (said in the reading)
        notes.append(f'no kurtosis was read: {error}')
    if kurtosis is None and not notes:
        notes.append('no kurtosis was read: no time history is behind the spectrum')
    exposure = sum(float(each['duration_s']) * float(each['occurrences']) for each in random)
    track, reason = track_for(len(random), exposure, params['test_duration'], kurtosis)
    return [v.reading('Suggested Track', [
        v.row('Track', track, None, 'info'), v.row('Because', reason, None, 'info'),
        v.row('Start with', _starts_with(track), None, 'info'),
        v.row('Random events', float(len(random)), None, 'info'),
        v.row('Service in all', exposure, 's', 'info'),
        v.row('Kurtosis', 'not read' if kurtosis is None else
              f'{kurtosis:.3g}, from {read_from}', None, 'info'),
        v.row('How it is chosen', f'{LADDER} The rules are this project\'s own.', None, 'info'),
        *v.notes(notes, 'warn')])]


def _keeps(params: Mapping[str, Any]) -> bool:
    return params['keep']


_LIFE_PARAMS = (EXPONENT, Q, BASIS, EVENTS, SPECTRA, RECORDS, RESTS, TOGETHER, STEADY, KURTOSIS, LOW,
                HIGH, PER_OCTAVE)

OPERATIONS = all_whole((
    Operation(
        id=LIFE, title='Life Damage and Response', workspace='specify',
        summary='The fatigue damage and the extreme response of each event of the environment '
                'and of the whole life. Durations and counts are the environment\'s; spectra are '
                'what Reduce gave. The exponent and Q have no default: give them, and say what '
                'they rest on. An event that is not Gaussian is held out until a person accepts '
                'it by name.',
        params=(*_LIFE_PARAMS, INSIDE, KEEP),
        outputs=('spectrum', 'table', 'reading'), run=life_damage, commits='keep',
        edits_when=_keeps),
    Operation(
        id=TEST, title='Test of Equal Damage', workspace='specify',
        summary='The test spectrum that does the life\'s fatigue damage in the time given, with '
                'its extreme response against the life\'s: the price of the shorter time. Over 4 '
                f'on the PSD or 2 on the RMS it takes a person\'s acceptance. {LADDER}',
        params=(SECONDS, ALLOWED, *_LIFE_PARAMS, FORM, FACTOR, SPAN, TOLERANCE, NAME, INSIDE,
                KEEP),
        outputs=('spectrum', 'table', 'reading'), run=damage_test, commits='keep',
        edits_when=_keeps),
    Operation(
        id=COMPRESS, title='Compress Test Time', workspace='specify',
        summary='One steady, Gaussian spectrum raised to run in less time, by the exponent rule, '
                'inside caps of 4 on the PSD and 2 on the RMS over the service it first stood '
                'for, however often it is compressed. An event that is not Gaussian is refused: '
                'replicate it.',
        params=(SOURCE, RECORD, SECONDS, RULE_EXPONENT, CONVENTION, Q, BASIS, ALLOWED, STEADY,
                KURTOSIS, LOW, HIGH, PER_OCTAVE, NAME, INSIDE, KEEP),
        outputs=('spectrum', 'table', 'reading'), run=compress_test, commits='keep',
        edits_when=_keeps),
    Operation(
        id=MARGIN, title='Margin on a Damage Test', workspace='specify',
        summary='One margin added to a synthesized or compressed test, from the document named '
                'or a value of your own. Margins of two documents are never added.',
        params=(SOURCE, RECORD, PRESET, DECIBELS, NAME, INSIDE, KEEP),
        outputs=('spectrum', 'table', 'reading'), run=damage_test_margin, commits='keep',
        edits_when=_keeps),
    Operation(
        id=SUGGEST, title='Suggest a Track', workspace='specify',
        summary=f'Which way to margin and duration fits this event, and why. {LADDER}',
        params=(Param('test_duration', 'Test can run', 'number', default=60.0, unit='s', min=0.0,
                      step=10.0), ENVIRONMENT, EVENT),
        outputs=('reading',), run=suggest_test_track),
))
