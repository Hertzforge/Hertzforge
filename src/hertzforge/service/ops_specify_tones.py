"""The Specify workspace's tones and replication: tones found in an event's records and given a
class, taken off the broadband floor, written with it as a mixed-mode specification and raised by
a margin of their own; and one field record conditioned into the reference a replication test
follows.

A tone's class is what the finding cannot settle: the tests suggest, a person decides. So the
classes are a param of the operation that uses them (`classes`), recorded with who chose them,
and an agent's wait for a person's approval like its every other choice. The mathematics is
`core.tones`, `core.mixed_mode` and `core.replication_condition`."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core.canonical import plain
from hertzforge.core.mixed_mode import EXCLUSION
from hertzforge.core.sine import LINEAR, LOG
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.tones import (
    CHANCE,
    HIGHEST,
    MATCH_SHARE,
    NARROWBAND,
    RECORD,
    RISE_DB,
    SINE,
    UNRESOLVED,
    MatchedTone,
    ToneFinding,
)

from . import projects
from . import views as v
from .descriptors import Operation, Option, Param
from .ops_environment import INSIDE, step_of
from .ops_project import MORE_RECORDS, RECORDS, _curve, chosen_records
from .ops_specify import MORE, read_alike
from .protocol import bad_request, core_refusals, refused
from .waterfalls import axes, unit_text

#: classes a person can give beside the two of `core.tones`: the lines stay in the floor, or a
#: candidate that is several sines is read as each of them
NOT_A_TONE, PARTS = 'not a tone', 'separate sines'
UNDECIDED = 'undecided'
CLASSES = {'sine': SINE, 'narrowband': NARROWBAND, 'narrow band': NARROWBAND,
           NOT_A_TONE: NOT_A_TONE, PARTS: PARTS}
WORDS = {SINE: 'sine', NARROWBAND: 'narrowband', UNRESOLVED: PARTS}

#: how near the floor comes to the true one, as its tests measured it
ACCURACY = ('The floor under the tones is an estimate: within about 1 dB in the mean for most '
            'filter shapes tried, up to about 2 dB on a single line, nearly 3 dB on a line at a '
            '20 Hz high-pass corner, and about 5 dB at the lowest lines of a gentle second-order '
            'high-pass.')
#: a range no wider than this is written as a fixed tone, Hz; this project's own
FIXED_HZ = 1.0
#: what the comment of a sine specification from measured records says
MEASURED = 'from measured data'
#: a taper long enough for the record to end at rest: periods of the high-pass corner, or with
#: none a share of the record, and never more than a share of it; this project's own
TAPER_PERIODS, TAPER_SHARE, MOST_TAPER = 10.0, 0.05, 0.25
#: the tones a Mixed Mode test plays, and its narrow bands (`io.setup_convert.mixed_parts`)
MOST_PLAYED = 12
#: records drawn, and candidates named in one finding; the table lists every one
MOST_DRAWN, MOST_NAMED = 8, 12

SOURCE = Param('source', 'Record', 'enum', options_from='objects:time_history')
BAND = Param('band', 'Band read, Hz ("20-2000")', 'string', default='',
             suggest='project.suggest_tone_band')
LEAVE_OUT = Param('leave_out', 'Leave out, s ("2-2.5; 8-9")', 'string', default='')
CLASS_LIST = Param('classes', 'Classes ("142.3: sine; 310: narrowband")', 'string', default='',
                   suggest='project.suggest_tone_classes')
FINDER = (
    SOURCE, RECORDS, MORE, MORE_RECORDS,
    Param('resolution', 'Line spacing (0, the record\'s own)', 'number', default=0.0, unit='Hz',
          min=0.0, step=0.5),
    Param('rise_db', 'Over the floor', 'number', default=RISE_DB, unit='dB', min=1.0, max=40.0,
          step=1.0),
    BAND, LEAVE_OUT,
    Param('match_percent', 'Same tone within', 'number', default=100.0 * MATCH_SHARE, unit='%',
          min=0.1, max=20.0, step=0.5),
    Param('statistic', 'Level over the records', 'enum', default='envelope', options=(
        Option('envelope', 'Highest'), Option('mean', 'Mean'),
        Option('tolerance', 'Tolerance limit'))),
    Param('coverage', 'Coverage', 'number', default=0.95, min=0.5, max=0.999, step=0.01,
          shown_with=('statistic', 'tolerance')),
    Param('confidence', 'Confidence', 'number', default=0.5, min=0.5, max=0.999, step=0.05,
          shown_with=('statistic', 'tolerance')),
    Param('sigma_db', 'Std. dev. stated', 'number', default=0.0, unit='dB', min=0.0, max=30.0,
          step=0.5, shown_with=('statistic', 'tolerance')),
    Param('follow', 'Follow each tone through its record', 'boolean', default=False),
    Param('tracked', 'Level of a followed tone', 'enum', default=HIGHEST, options=(
        Option(HIGHEST, 'Highest it reached'), Option(RECORD, 'Over the whole record')),
        shown_with=('follow', True)),
    CLASS_LIST)


# ---- reading what was asked -------------------------------------------------------------------

_SPAN = re.compile(r'^\s*([\d.]+(?:[eE][-+]?\d+)?)\s*(?:-|to)\s*([\d.]+(?:[eE][-+]?\d+)?)\s*$')


def spans(text: str, what: str) -> list[tuple[float, float]]:
    """'2-2.5; 8-9' as (low, high) pairs."""
    out = []
    for part in (each for each in re.split(r'[;\n]', text) if each.strip()):
        found = _SPAN.match(part)
        try:
            low, high = (float(each) for each in found.groups())     # type: ignore[union-attr]
        except (AttributeError, ValueError):
            raise bad_request(f'{what} is written "2-2.5", one after another with ";" between; '
                              f'{part.strip()!r} is not') from None
        if not high > low:
            raise bad_request(f'{what}: {part.strip()!r} does not end after it starts')
        out.append((low, high))
    return out


def _band(text: str) -> tuple[float, float] | None:
    held = spans(text, 'a band')
    if len(held) > 1:
        raise bad_request('tones are read in one band')
    return held[0] if held else None


def class_entries(text: str) -> list[tuple[float, str]]:
    """'142.3: sine; 310: narrowband' as (Hz, class); 'undecided' is a class still to give."""
    out = []
    for part in (each for each in re.split(r'[;\n]', text) if each.strip()):
        where, _colon, word = part.partition(':')
        word = ' '.join(word.lower().split())
        try:
            frequency = float(where)
        except ValueError:
            frequency = 0.0
        if not frequency > 0.0 or word not in (*CLASSES, UNDECIDED):
            raise bad_request(f'{part.strip()!r} does not give a tone its class: write its '
                              'frequency in Hz, ":" and one of sine, narrowband, not a tone, '
                              'separate sines or undecided')
        out.append((frequency, CLASSES.get(word, UNDECIDED)))
    return out


def _sources(project: Any, params: Mapping[str, Any]) -> list[tuple[str, list[int]]]:
    """(record object, its records) of each one named, in order; every record when none is
    said."""
    more = [name.strip() for name in params['more'].split('\n') if name.strip()]
    lines = params['more_records'].split('\n') if params['more_records'].strip() else []
    if len(lines) > len(more):
        raise bad_request(f'records are said for {len(lines)} more sources, and there are '
                          f'{len(more)}')
    lines += [''] * (len(more) - len(lines))
    out: list[tuple[str, list[int]]] = []
    for name, text in zip([params['source'], *more], [params['records'], *lines], strict=True):
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if projects.kind_of(project[name]) not in SOURCE.kinds:
            raise refused(f'{name} is not a time history: tones are told apart in the record '
                          'itself, not in its spectrum')
        if any(name == each for each, _records in out):
            raise refused(f'{name} is named twice')
        count = project[name].num_records
        out.append((name, chosen_records(text, count) if text.strip() else list(range(count))))
    return out


def _one_of(history: Any, records: Sequence[int], first: int, stop: int) -> Any:
    """These records of a history over samples `first` to `stop`, labeled as it is."""
    from hertzforge.core.data import TimeHistory

    fields = {key: held if held is None else [held[i] for i in records]
              for key, held in history.record_fields().items()}
    made = TimeHistory(history.abscissa[first:stop],
                       np.real(history.ordinate[list(records), first:stop]), **fields)
    made.source = history.source
    return made


def _good(history: Any, out: Sequence[tuple[float, float]]) -> np.ndarray:
    """True for each sample in none of the spans left out."""
    clock = np.asarray(history.abscissa)
    good = np.ones(clock.size, dtype=bool)
    for low, high in out:
        good &= (clock < low) | (clock > high)
    return good


# ---- finding ----------------------------------------------------------------------------------


@dataclass
class Read:
    """One source's records read: the unbroken run `kept` of the ones chosen, the averaging, a
    `ToneFinding` each and what is to be said of them."""

    name: str
    records: list[int]
    kept: Any
    averaging: Any
    share: float
    findings: list[ToneFinding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Worked:
    """The records read, every candidate matched over them with its letter and class, and the
    tones after the classes were applied."""

    reads: list[Read]
    candidates: list[MatchedTone]
    raw: list[ToneFinding]
    classes: list[str]
    tones: list[MatchedTone]

    @property
    def letters(self) -> list[str]:
        """A, B, ... Z, AA, ..."""
        out = []
        for k in range(len(self.candidates)):
            said, left = '', k + 1
            while left:
                left, digit = divmod(left - 1, 26)
                said = chr(65 + digit) + said
            out.append(said)
        return out

    @property
    def undecided(self) -> list[int]:
        """The candidates no class was given."""
        return [k for k, each in enumerate(self.classes) if each == UNDECIDED]


def _averaging(history: Any, name: str, resolution: float, samples: int) -> Any:
    from hertzforge.core.averaging import Averaging

    rate, own = history.sample_rate, history.averaging
    if resolution > 0.0:
        length = max(round(rate / resolution), 2)
        made = Averaging(length, 0.5, 'hann')
    elif own is not None:
        made = replace(own, start=0.0)
    else:
        raise refused(f'{name} has no averaging of its own: state the line spacing the tones '
                      'are read at')
    if made.frame_length > samples:
        raise refused(f'{name}: a frame of {made.frame_length} samples is longer than the '
                      f'{samples} unbroken samples there are; use a coarser line spacing')
    return made.filled(samples, rate)


def _reads(project: Any, params: Mapping[str, Any]) -> list[Read]:
    """The longest unbroken run of each source's chosen records, and its averaging. A gap is
    never bridged: samples left out, or that are not numbers, end a run."""
    from hertzforge.core.replication_condition import valid_segments

    out, left = [], spans(params['leave_out'], 'a span to leave out')
    for name, records in _sources(project, params):
        history = project[name]
        with core_refusals():
            chosen = _one_of(history, records, 0, history.abscissa.size)
            runs = valid_segments(chosen, _good(history, left), 1.0 / chosen.sample_rate)
        if not runs:
            raise refused(f'{name} has no unbroken run of samples to read')
        longest = max(runs, key=lambda run: run.stop - run.first)
        kept = _one_of(history, records, longest.first, longest.stop)
        samples = longest.stop - longest.first
        read = Read(name, records, kept, _averaging(history, name, params['resolution'], samples),
                    samples / history.abscissa.size)
        if len(runs) > 1 or samples < history.abscissa.size:
            read.notes.append(f'{name}: read from {longest.start_s:.6g} to {longest.end_s:.6g} s, '
                              f'{100.0 * read.share:.3g} % of it: the longest of {len(runs)} '
                              f'unbroken run{"s" * (len(runs) != 1)}, since a gap is not bridged')
        out.append(read)
    return out


def _decided(candidates: Sequence[MatchedTone], entries: Sequence[tuple[float, str]],
             tolerance: float) -> list[str]:
    """The class of each candidate, from the entries by the nearest frequency."""
    classes = [''] * len(candidates)
    for frequency, word in entries:
        near = [k for k, each in enumerate(candidates)
                if each.low <= frequency <= each.high
                or abs(each.frequency - frequency) <= tolerance * frequency]
        if not near:
            raise refused(f'a class is given for {frequency:.6g} Hz, and no candidate is there; '
                          f'they are at {_listed(candidates)}')
        k = min(near, key=lambda i: abs(candidates[i].frequency - frequency))
        if classes[k]:
            raise refused(f'two classes are given for the tone at {candidates[k].frequency:.6g} '
                          'Hz')
        classes[k] = word
    return [each or UNDECIDED for each in classes]


def _listed(candidates: Sequence[MatchedTone]) -> str:
    said = ', '.join(f'{each.frequency:.6g}' for each in candidates[:MOST_NAMED])
    more = len(candidates) - MOST_NAMED
    return f'{said} Hz' + (f' and {more} more' if more > 0 else '') if candidates else 'none'


def _applied(finding: ToneFinding, classes: Mapping[int, str]) -> ToneFinding:
    """A finding with each of its tones given its class, `classes` by its index: one that is no
    tone taken out, and one that is several sines read as each."""
    tones: list[Any] = []
    where: dict[int, int] = {}
    for i, tone in enumerate(finding.tones):
        word = classes[i]
        if word == NOT_A_TONE:
            continue
        if word == PARTS:
            tones += [each.confirm(SINE) for each in tone.parts()]
            continue
        where[i] = len(tones)
        tones.append(tone if word == UNDECIDED else tone.confirm(word))
    families = []
    for family in finding.families:
        members = tuple((where[i], order) for i, order in family.members if i in where)
        if len(members) > 1:
            families.append(replace(family, members=members))
        else:
            for i, _order in members:
                tones[i] = replace(tones[i], family=None, order=None)
    return replace(finding, tones=tuple(tones), families=tuple(families))


def _followed(read: Read, record: int, finding: ToneFinding) -> ToneFinding:
    """A finding with each sine followed through its record; one that cannot be says why."""
    from hertzforge.core.tones import track_tone

    tones = []
    for tone in finding.tones:
        if (tone.kind or tone.suggestion) == NARROWBAND:
            tones.append(tone)
            continue
        c = tone.candidate
        try:
            track = track_tone(read.kept, record, low=max(c.low - c.spacing, c.spacing),
                               high=c.high + c.spacing,
                               frame_length=read.averaging.frame_length)
        except ValueError as error:
            read.notes.append(f'{read.name}: the tone at {tone.frequency:.6g} Hz was not '
                              f'followed: {error}')
            tones.append(tone)
            continue
        if track.lost > 0.0:
            read.notes.append(f'{read.name}: the tone at {tone.frequency:.6g} Hz was not seen in '
                              f'{100.0 * track.lost:.3g} % of its frames, which are left out')
        tones.append(tone.with_track(track))
    return replace(finding, tones=tuple(tones))


def _statistic(params: Mapping[str, Any]) -> str | Callable[[np.ndarray], float]:
    from hertzforge.core.tones import across_records

    if params['statistic'] != 'tolerance':
        return params['statistic']
    return across_records(coverage=params['coverage'], confidence=params['confidence'],
                          sigma_db=params['sigma_db'] or None)


def _work(project: Any, params: Mapping[str, Any]) -> Worked:
    """Tones found in every record, matched over them, given the classes the params state and
    read again as those."""
    from hertzforge.core.tones import find_tones, match_tones

    band, entries = _band(params['band']), class_entries(params['classes'])
    share = params['match_percent'] / 100.0
    reads = _reads(project, params)
    with core_refusals():
        for read in reads:
            for k in range(len(read.records)):
                read.findings.append(find_tones(read.kept, k, averaging=read.averaging,
                                                rise_db=params['rise_db'], band=band))
        raw = [finding for read in reads for finding in read.findings]
        candidates = match_tones(raw, tolerance=share)
        classes = _decided(candidates, entries, share)
        given: list[dict[int, str]] = [{} for _ in raw]
        for each, word in zip(candidates, classes, strict=True):
            for r, i in each.members:
                given[r][i] = word
        at = 0
        for read in reads:
            for k, finding in enumerate(read.findings):
                read.notes += [f'{read.name}, {read.kept.record_label(k)}: {note}'
                               for note in finding.notes]
                made = _applied(finding, given[at])
                read.findings[k] = _followed(read, k, made) if params['follow'] else made
                at += 1
        tones = match_tones([finding for read in reads for finding in read.findings],
                            statistic=_statistic(params), tolerance=share,
                            tracked=params['tracked'])
    return Worked(reads, candidates, raw, classes, tones)


def _suggested(worked: Worked, k: int) -> str:
    """The class the evidence gives a candidate, when every record's says the same."""
    said = {worked.raw[r].tones[i].suggestion for r, i in worked.candidates[k].members}
    return WORDS.get(said.pop(), UNDECIDED) if len(said) == 1 else UNDECIDED


def _best(worked: Worked, k: int) -> Any:
    """A candidate's tone in the record it stands highest in."""
    return max((worked.raw[r].tones[i] for r, i in worked.candidates[k].members),
               key=lambda tone: tone.candidate.rise_db)


def _headed(title: str, unit: str | None) -> str:
    return f'{title} [{unit}]' if unit else title


def _units(worked: Worked) -> tuple[str | None, str | None]:
    """The unit of an amplitude and of a density of the records read."""
    first = worked.reads[0]
    return (unit_text(first.kept.ordinate_dim[0]),
            unit_text(first.findings[0].psd.ordinate_dim[0]))


def _candidate_table(worked: Worked) -> dict[str, Any]:
    """Every candidate, by its letter: what the tests suggest and why, and the class given."""
    amplitude, _density = _units(worked)
    rows = []
    for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True)):
        best = _best(worked, k)
        # its own notes, not that it is still to be confirmed, which the class column says
        notes = [note for note in each.notes if 'still to be confirmed' not in note]
        rows.append([letter, f'{each.frequency:.6g}', _suggested(worked, k), worked.classes[k],
                     best.evidence.describe(), f'{best.candidate.rise_db:.3g}',
                     f'{each.amplitude:.4g}', f'{best.width:.4g}',
                     f'{each.present} of {each.records}',
                     '; '.join(dict.fromkeys([*best.evidence.notes, *notes]))])
    return v.table('Candidates', ('Mark', 'Frequency [Hz]', 'Suggested', 'Class',
                                  'Evidence, where it stands highest', 'Over the floor [dB]',
                                  _headed('Amplitude of a sine of its mean square', amplitude),
                                  'Width [Hz]', 'In records', 'Notes'), rows)


def _tone_table(worked: Worked, title: str) -> dict[str, Any]:
    """The tones as their classes read them, each with its one level over the records."""
    amplitude, density = _units(worked)
    return v.table(title, ('Frequency [Hz]', 'Lowest [Hz]', 'Highest [Hz]', 'Class',
                           _headed('Amplitude', amplitude), _headed('Level', density),
                           'Width [Hz]', 'Level taken as', 'In records', 'Notes'), [
        [f'{t.frequency:.6g}', f'{t.low:.6g}', f'{t.high:.6g}', t.kind or UNDECIDED,
         f'{t.amplitude:.4g}' if t.kind != NARROWBAND else '',
         f'{t.level:.4g}' if t.kind == NARROWBAND else '',
         f'{t.width:.4g}' if t.kind == NARROWBAND else '', t.statistic,
         f'{t.present} of {t.records}', '; '.join(t.notes)] for t in worked.tones])


def _marks(worked: Worked) -> list[dict[str, Any]]:
    """Each candidate's span with its letter written in it, neighbors on rows of their own."""
    out = []
    for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True)):
        held = [worked.raw[r].tones[i].candidate for r, i in each.members]
        out.append(v.region(min(c.low for c in held), max(c.high for c in held), 'segment',
                            letter, level=k % 3))
    return out


def _drawn(worked: Worked) -> tuple[list[tuple[str, ToneFinding]], str]:
    """The records a plot draws, named, and what it leaves out in words."""
    named = [(f'{read.name}, {read.kept.record_label(k)}', finding)
             for read in worked.reads for k, finding in enumerate(read.findings)]
    left = len(named) - MOST_DRAWN
    return named[:MOST_DRAWN], (f'The plot draws the first {MOST_DRAWN} of {len(named)} records.'
                                if left > 0 else '')


def _density_plot(title: str, curves: Sequence[tuple[str, str, Any]],
                  regions: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """PSDs of one record each, as (name, role, PSD), on one pair of axes."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    lines, on = [], None
    for name, role, psd in curves:
        drawn = waterfall_arrays(psd, [0], unit_system=hz.SI, exponents=False)
        on = on or axes(psd, 0, 'magnitude', drawn)
        lines += [_curve(name, role, psd, x, y, 'magnitude') for x, y in drawn['curves']]
    return v.spectrum(title, *on, lines, regions=regions)


def _floor_curve(finding: ToneFinding) -> Any:
    """The floor a finding judged its lines against, as a PSD to draw."""
    from hertzforge.core.data import Psd

    psd = Psd(finding.psd.abscissa, finding.floor[None], **finding.psd.record_fields())
    psd.interpolation = 'bin'
    return psd


def _undecided(worked: Worked, name: str) -> list[SpecifyFinding]:
    """The finding that holds an issue until every candidate has a class; none when all do."""
    waits = worked.undecided
    if not waits:
        return []
    said = [f'{worked.candidates[k].frequency:.6g} Hz ({_suggested(worked, k)} suggested)'
            for k in waits[:MOST_NAMED]]
    more = len(waits) - len(said)
    spans_hz = [_marks_of(worked, k) for k in waits]
    return [SpecifyFinding.of(
        'tones_undecided', record_name=name, bands=tuple(spans_hz),
        effect=f'{", ".join(said)}{f" and {more} more" if more > 0 else ""}: run Find Tones again '
               'with a class for each',
        details={'count': len(waits),
                 'frequencies': [worked.candidates[k].frequency for k in waits]})]


def _marks_of(worked: Worked, k: int) -> tuple[float, float]:
    held = [worked.raw[r].tones[i].candidate for r, i in worked.candidates[k].members]
    return min(c.low for c in held), max(c.high for c in held)


def _quality(worked: Worked) -> list[dict[str, Any]]:
    """What a step says of each source it read."""
    out = []
    for read in worked.reads:
        frames = read.averaging.frames
        out.append({
            'record': read.name, 'share_used': read.share, 'frames': frames,
            'equivalent_frames': read.averaging.statistical_dof().equivalent / 2.0,
            'notes': list(dict.fromkeys(read.notes)),
            'bands_judged': [None if f.band is None else [f.band.low, f.band.high]
                             for f in read.findings]})
    out[0]['candidates'] = [
        {'mark': letter, 'frequency_hz': each.frequency, 'suggested': _suggested(worked, k),
         'class': worked.classes[k], 'evidence': _best(worked, k).evidence.describe(),
         'present': each.present, 'records': each.records}
        for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True))]
    return out


def _preset(params: Mapping[str, Any]) -> dict[str, Any]:
    # no published source: `core.tones` states them as this project's own
    return {'name': f'Tone finding: {params["rise_db"]:g} dB over the floor, a chance of '
                    f'{CHANCE:g} of a false one, the same tone within '
                    f'{params["match_percent"]:g} %', 'reference': ''}


def _said(views: list[dict], notes: Sequence[str]) -> list[dict]:
    held = list(dict.fromkeys(note for note in notes if note))
    return [*views, v.reading('Notes', v.notes(held, 'warn'))] if held else views


def _reads_of(worked: Worked) -> dict[str, list[str]]:
    names = [read.name for read in worked.reads]
    return {'source': names[:1], 'more': names[1:]}


def _names(project: Any, params: Mapping[str, Any]) -> dict[str, list[str]]:
    names = [name for name, _records in _sources(project, params)]
    return {'source': names[:1], 'more': names[1:]}


def find_event_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.find_tones`: the lines that stand over the broadband floor in each record, what
    the tests say each is, and the same tone matched over the records. Nothing is made; inside a
    derivation the step holds the evidence and the class each was given."""
    with step_of(project, 'project.find_tones', params, 'reduce',
                 _names(project, params)) as step:
        worked = _work(project, params)
        names = _reads_of(worked)
        findings = _undecided(worked, names['source'][0])
        step.quality += _quality(worked)
        step.quality[0]['findings'] = [each.as_dict() for each in findings]
        step.presets.append(_preset(params))
        tones = sum(each in (SINE, NARROWBAND, PARTS) for each in worked.classes)
        step.note = ' '.join(each for each in (
            f'{len(worked.candidates)} candidates.',
            '' if not tones else 'The tones stay in the spectrum until Lift Tones takes them off.',
            read_alike(project, params['derivation'], names['source'] + names['more'])) if each)
    shown, left = _drawn(worked)
    # the finding as it was found, so a candidate said to be no tone is still marked
    curves = [(name, 'measured', finding.psd) for name, finding in shown]
    curves += [(f'{name}, floor', 'reference', _floor_curve(finding)) for name, finding in shown]
    views = [_density_plot(f'Tones in {", ".join(names["source"] + names["more"])}', curves,
                           _marks(worked)), _candidate_table(worked)]
    if worked.tones:
        views.append(_tone_table(worked, 'Tones over the records'))
    return _said(views, [*(each.describe() for each in findings),
                         *(note for read in worked.reads for note in read.notes), step.note, left])


# ---- off the floor ----------------------------------------------------------------------------


def _added(project: Any, op_id: str, params: Mapping[str, Any],
           made: Sequence[tuple[str, Any]], together: Callable[[list[str]], Sequence[Sequence[str]]]
           ) -> list[str]:
    """Add what an operation made, linked in the groups `together` gives of their names. The
    journal holds the one line that runs the operation again."""
    held = {key: plain(value) for key, value in params.items() if key != 'derivation'}
    with project.journal_as('hertzforge.service.ops_environment.run_operation(project, '
                            f'{op_id!r}, {held!r})'):
        names = [project.add(name, obj) for name, obj in made]
        for group in together(names):
            if len(group) > 1:
                project.link(*group)
    return names


def _written_at(worked: Worked, dof: str) -> str:
    """The DOF the tones are written at: the one stated, or the only one there is."""
    dofs = list(dict.fromkeys(str(each) for read in worked.reads
                              for each in read.kept.response_dof))
    if dof:
        return dof
    if len(dofs) > 1:
        raise refused(f'the records are at {", ".join(dofs)}: say the DOF the tones are written '
                      'at')
    return dofs[0]


def _floor_of(read: Read, lifted: Sequence[Any]) -> Any:
    """The lifted floors of one source's records as one PSD object."""
    from hertzforge.core.data import Psd

    parts = [each.floor for each in lifted]
    fields = {key: None if held is None else [part.record_fields()[key][0] for part in parts]
              for key, held in parts[0].record_fields().items()}
    fields['comment'] = [parts[0].comment[0]] * len(parts)
    made = Psd(parts[0].abscissa, np.vstack([part.ordinate for part in parts]), **fields)
    made.interpolation = 'bin'
    made.source = read.kept.source
    made.statistical_dof = np.array([float(part.statistical_dof[0]) for part in parts])
    return made


def _sum_check(read: Read, lifted: Sequence[Any]) -> tuple[list[str], list[SpecifyFinding]]:
    """How nearly floor and tones add up in each record, and a finding for one past what is
    called balanced."""
    said, findings = [], []
    for k, each in enumerate(lifted):
        name = read.kept.record_label(k)
        held = (f'{read.name}, {name}: floor and tones are {100.0 * each.error:+.3g} % of its '
                'mean square from the whole')
        if each.not_tones > 0.0:
            held += (f'; {100.0 * each.not_tones / each.total:.3g} % was taken from under the '
                     'level beside the tones and is no tone\'s')
        said.append(held)
        if not each.balanced:
            findings.append(SpecifyFinding.of(
                'floor_unbalanced', record_name=read.name, channel=k, channel_name=name,
                measured=100.0 * each.error, unit='%', measure='of the mean square',
                limit=100.0 * each.tolerance,
                effect='The floor or a tone is not read right: read it at another line spacing '
                       'or in a stated band, or give a tone another class.'))
    return said, findings


def lift_event_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.lift_tones`: the tones given a class are taken off each record's spectrum. The
    floors go on to be combined and shaped as any random spectra; the sines are a sine
    specification and the narrow bands lie on a floor of their own, both held for the mixed
    specification. A candidate without a class is refused."""
    from hertzforge.core.data import HARDWARE
    from hertzforge.core.tones import tone_floor_specification, tone_specification

    with step_of(project, 'project.lift_tones', params, 'combine',
                 _names(project, params)) as step:
        worked = _work(project, params)
        if worked.undecided:
            raise refused('a person says what each tone is before it is taken off: give a class '
                          'for ' + _listed([worked.candidates[k] for k in worked.undecided]))
        waiting = [t for t in worked.tones if t.kind is None]
        if waiting:
            raise refused(f'the tone near {waiting[0].frequency:.6g} Hz was given different '
                          'classes in different records that now match: state them apart with a '
                          'closer match')
        names = _reads_of(worked)
        first = names['source'][0]
        for read in worked.reads:
            for k, dim in enumerate(read.kept.ordinate_dim):
                if dim != 'acceleration':
                    raise refused(f'{read.name}, {read.kept.record_label(k)}: a specification '
                                  'takes accelerations in declared units')
        made: list[tuple[str, Any]] = []
        findings, quality = [], _quality(worked)
        before_after, lifts = [], []
        with core_refusals():
            for read, entry in zip(worked.reads, quality, strict=True):
                lifted = [finding.lift() for finding in read.findings]
                lifts.append(lifted)
                made.append((f'{read.name} Floor', _floor_of(read, lifted)))
                said, found = _sum_check(read, lifted)
                entry['notes'] = [*entry['notes'], ACCURACY, *said]
                entry['findings'] = [each.as_dict() for each in found]
                findings += found
                before_after += [(f'{read.name}, {read.kept.record_label(k)}', finding.psd,
                                  each.floor)
                                 for k, (finding, each) in enumerate(zip(read.findings, lifted,
                                                                         strict=True))]
            sines = [t for t in worked.tones if t.kind == SINE]
            bands = [t for t in worked.tones if t.kind == NARROWBAND]
            seconds = max(read.kept.abscissa.size / read.kept.sample_rate
                          for read in worked.reads)
            dof = _written_at(worked, params['dof'].strip()) if worked.tones else ''
            held = []
            if sines:
                spec = tone_specification(sines, seconds, [dof])
                if {read.kept.source for read in worked.reads} == {HARDWARE}:
                    spec.comment = MEASURED
                held.append(('Tones of ' + first, spec))
            if bands:
                # narrow bands are kept on a floor (`Specification.narrowbands`): the highest of
                # the first source's, which nothing is written from
                top = _floor_of(worked.reads[0], lifts[0])
                top = _one_record(top, top.ordinate.max(axis=0), dof,
                                      'holds the narrow bands taken off: no requirement')
                carrier = tone_floor_specification(top, bands, seconds).floor
                held.append(('Narrowbands of ' + first, carrier))
        floors = len(made)
        step.produced += _added(
            project, 'project.lift_tones', params, [*made, *held],
            lambda added: [*([read.name, name] for read, name in
                             zip(worked.reads, added[:floors], strict=True)), added[floors:]])
        step.quality += quality
        step.presets.append(_preset(params))
        step.note = read_alike(project, params['derivation'], names['source'] + names['more'])
    curves = [each for name, psd, floor in before_after[:MOST_DRAWN]
              for each in ((f'{name}, as measured', 'measured', psd),
                           (f'{name}, floor', 'reference', floor))]
    views = [_density_plot('Before and after the tones were taken off', curves, _marks(worked)),
             v.reading('Made', [v.row('Added', name, None, 'pass') for name in step.produced]),
             _tone_table(worked, 'Tones taken off'), _candidate_table(worked)]
    notes = [ACCURACY, *(each.describe() for each in findings),
             *(note for entry in quality for note in entry['notes']), step.note, _drawn(worked)[1]]
    if not worked.tones:
        notes.insert(0, 'No tone was taken off: the floor is the spectrum as measured.')
    return _said(views, notes)


def _one_record(psd: Any, row: np.ndarray, dof: str, comment: str) -> Any:
    """A PSD of one record at `dof` on the lines of `psd`, labeled as it is."""
    from hertzforge.core.data import Psd

    made = Psd(psd.abscissa, row[None], response_dof=[dof], ordinate_dim=[psd.ordinate_dim[0]],
               ordinate_unit=[psd.ordinate_unit[0]], comment=comment)
    made.interpolation = 'bin'
    made.source = psd.source
    return made


# ---- the mixed specification ------------------------------------------------------------------


def _simulated(tones: Any) -> bool:
    """Whether a sine specification says it is from simulated data: it holds no label, so its
    comment does (`core.tones.tone_specification`)."""
    return tones is not None and 'simulated data' in tones.comment


def _label_of(floor: Any, tones: Any, carrier: Any) -> str | None:
    """Where a mixed specification's values came from: simulated when any part is, and the parts'
    one label only when every one of them has it. The sines say theirs in their comment."""
    from hertzforge.core.data import HARDWARE, SIM

    labels = [floor.source] + ([] if carrier is None else [carrier.source])
    if tones is not None:
        labels.append(SIM if _simulated(tones) else
                      HARDWARE if MEASURED in tones.comment else None)
    return SIM if SIM in labels else labels[0] if len(set(labels)) == 1 else None


def _as_matched(tones: Any, carrier: Any) -> list[MatchedTone]:
    """The sines of a sine specification and the narrow bands on a floor as the tones
    `tone_floor_specification` writes, each over the range it sweeps."""
    from hertzforge.core.data import SIM
    from hertzforge.core.mixed_mode import Tone

    rows = [] if tones is None else [Tone.of(tone) for tone in tones.tones]
    out = []
    for row in rows:
        low, high = sorted((row.frequency, row.sweep_to or row.frequency))
        out.append(MatchedTone(0.5 * (low + high), low, high, SINE, row.amplitude ** 2 / 2.0, 1.0,
                               0.0, 1, 1, (), '', simulated=_simulated(tones)))
    for band in getattr(carrier, 'narrowbands', ()) or ():
        low, high = sorted((band.center, band.sweep_to or band.center))
        center = 0.5 * (low + high)
        width = band.width if band.width is not None else band.share * center
        out.append(MatchedTone(center, low, high, NARROWBAND, band.level * width, band.level,
                               width, 1, 1, (), '', simulated=carrier.source == SIM))
    return out


def _parts_table(mixed: Any) -> dict[str, Any]:
    """The tones and the narrow bands of a mixed specification, as a test plays them."""
    def swept(part: Any) -> list[str]:
        if part.sweep_to is None:
            return ['', '']
        unit = 'Hz/s' if part.mode == LINEAR else 'oct/min'
        return [f'{part.sweep_to:.6g}', f'{part.rate:.4g} {unit}']

    density = unit_text(mixed.floor.ordinate_dim[0])
    rows = [['Sine', row.name or 'Tone', f'{row.frequency:.6g}', *swept(row),
             f'{row.amplitude:.4g}', '', ''] for row in mixed.tone_table()]
    rows += [['Narrowband', band.name or 'Narrowband', f'{band.center:.6g}', *swept(band), '',
              f'{band.level:.4g}',
              f'{band.width if band.width is not None else band.share * band.center:.4g}']
             for band in mixed.narrowbands]
    return v.table('On the floor', ('Part', 'Name', 'Frequency [Hz]', 'Swept to [Hz]', 'Rate',
                                    'Amplitude [m/s²]', _headed('Level', density), 'Width [Hz]'),
                   rows)


def _too_many(mixed: Any) -> list[str]:
    counts = Counter({'sines': len(mixed.tone_table()), 'narrow bands': len(mixed.narrowbands)})
    return [f'It has {count} {what}, and a Mixed Mode test plays at most {MOST_PLAYED}.'
            for what, count in counts.items() if count > MOST_PLAYED]


def _write_mixed(project: Any, op_id: str, params: Mapping[str, Any], step: Any, mixed: Any,
                 name: str) -> list[dict]:
    """Add a mixed specification: its floor, and its sines linked beside it, which is where the
    Mixed Mode test looks for them."""
    from hertzforge.core.data import HARDWARE, SIM

    made = [(name, mixed.floor)]
    if mixed.tones is not None:
        mixed.tones.comment = ('from simulated data' if mixed.floor.source == SIM else
                               MEASURED if mixed.floor.source == HARDWARE else '')
        made.append((f'{name} Sines', mixed.tones))
    # a group of their own: one more sine specification beside the floor and the test could read
    # the wrong tones
    step.produced += _added(project, op_id, params, made, lambda added: [added])
    return [_density_plot(step.produced[0], [(step.produced[0], 'reference', mixed.floor)]),
            _parts_table(mixed),
            v.reading('Made', [v.row('Added', each, None, 'pass') for each in step.produced])]


def _to_issue(mixed: Any, floor: str) -> str:
    """What issuing it needs: the step makes two objects, and one is issued."""
    return ('' if mixed.tones is None else
            f'To issue it, name {floor}: the record that is issued holds the hash of the sines '
            'beside it.')


def mixed_specification(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.mixed_specification`: the shaped floor with the tones taken off it laid back at
    their levels, as `core.tones.tone_floor_specification` writes it."""
    from hertzforge.core.tones import tone_floor_specification

    floor, tones, carrier = (project[params[key]] if params[key] else None
                             for key in ('floor', 'tones', 'narrowbands'))
    if tones is None and carrier is None:
        raise refused('name the tones, the narrow bands or both: a floor alone is a random '
                      'specification already')
    if carrier is not None and not getattr(carrier, 'narrowbands', ()):
        raise refused(f'{params["narrowbands"]} holds no narrow band')
    if getattr(floor, 'narrowbands', ()):
        raise refused(f'{params["floor"]} has narrow bands of its own already: they would be '
                      'replaced; use a floor without them')
    with step_of(project, 'project.mixed_specification', params, 'shape',
                 {key: [params[key]] for key in ('floor', 'tones', 'narrowbands')
                  if params[key]}) as step:
        with core_refusals():
            mixed = tone_floor_specification(
                floor, _as_matched(tones, carrier), params['seconds'],
                sweep_seconds=params['sweep_seconds'] or None,
                mode=LOG if params['sweep'] == 'log' else LINEAR, fixed_hz=params['fixed_hz'],
                exclusion=params['exclusion'])
            mixed.floor.source = _label_of(floor, tones, carrier)
        views = _write_mixed(project, 'project.mixed_specification', params, step, mixed,
                             'Mixed Specification')
        said = [*_too_many(mixed), _to_issue(mixed, step.produced[0])]
        step.note = ' '.join(each for each in said if each)
    return _said(views, said)


def margin_on_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.margin_on_tones`: the sines and the narrow bands of a mixed specification raised
    by decibels, the floor left as it is. New objects: what they were made from stays."""
    from hertzforge.core.mixed_mode import MixedSpecification

    floor = project[params['floor']]
    tones = project[params['tones']] if params['tones'] else None
    decibels = params['margin_db']
    if tones is None and not getattr(floor, 'narrowbands', ()):
        raise refused(f'{params["floor"]} has no narrow bands and no tones are named: there is '
                      'nothing to raise')
    if decibels == 0.0:
        raise refused('a margin of 0 dB changes nothing')
    with step_of(project, 'project.margin_on_tones', params, 'margin_duration',
                 {key: [params[key]] for key in ('floor', 'tones') if params[key]}) as step:
        with core_refusals():
            bands = [replace(band, level=band.level * 10.0 ** (decibels / 10.0))
                     for band in getattr(floor, 'narrowbands', ()) or ()]
            raised = None if tones is None else _raised(tones, 10.0 ** (decibels / 20.0))
            mixed = MixedSpecification(floor, raised, bands)
        mixed.floor.source = _label_of(floor, tones, None)
        views = _write_mixed(project, 'project.margin_on_tones', params, step, mixed,
                             f'{params["floor"]}, {decibels:+g} dB on Tones')
        said = [(f'{decibels:+g} dB on the tones: {10.0 ** (decibels / 20.0):.4g} times a sine\'s '
                 f'amplitude, {10.0 ** (decibels / 10.0):.4g} times a narrow band\'s density. '
                 'The floor is unchanged.'), *_too_many(mixed),
                _to_issue(mixed, step.produced[0])]
        step.note = ' '.join(each for each in said if each)
    return _said(views, said)


def _raised(tones: Any, factor: float) -> Any:
    """A sine specification with every amplitude, and every limit on one, times `factor`."""
    from hertzforge.core.sine import SineSweepSpecification, SineTone

    return SineSweepSpecification(
        [SineTone(tone.name, tone.start_time, tone.frequency, tone.amplitude * factor,
                  tone.segment_type, tone.segment_rate, tone.phase,
                  **{key: held * factor for key, held in tone.limits.items()})
         for tone in tones.tones], tones.response_dof, tones.ordinate_dim, tones.ordinate_unit,
        tones.comment)


# ---- replication ------------------------------------------------------------------------------


def _kurtosis(rows: np.ndarray) -> list[float]:
    """Each row's kurtosis, 3 for a Gaussian signal."""
    rows = rows - rows.mean(axis=1, keepdims=True)
    power = np.mean(rows ** 2, axis=1)
    return [float(m / p ** 2) if p > 0.0 else 0.0
            for m, p in zip(np.mean(rows ** 4, axis=1), power, strict=True)]


_PEAKS = {'acceleration': 'm/s²', 'velocity': 'm/s', 'displacement': 'm'}


def replication_reference(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.replication_reference`: chosen channels of one record conditioned into the
    waveform a replication test follows, by the steps asked for and no other
    (`core.replication_condition.condition`), with the motion a table would have to make. The
    record is not scaled unless a factor and its reason are given, and that is a finding."""
    from hertzforge.core.replication_condition import condition, peak_check, valid_segments

    name = params['source']
    history = project[name]
    records = (chosen_records(params['records'], history.num_records)
               if params['records'].strip() else list(range(history.num_records)))
    keep = spans(params['trim'], 'the part kept')
    if len(keep) > 1:
        raise bad_request('a reference is one unbroken part of the record: a gap is never '
                          'closed up')
    scale, reason = params['scale'], params['scale_reason'].strip()
    if scale != 1.0 and not reason:
        raise refused('the reference is played at its measured level unless the reason is '
                      f'stated: say why it is scaled by {scale:g}')
    good = None
    with step_of(project, 'project.replication_reference', params, 'check_issue',
                 {'source': [name]}) as step:
        with core_refusals():
            chosen = _one_of(history, records, 0, history.abscissa.size)
            good = _good(history, spans(params['leave_out'], 'a span to leave out'))
            rate, notes = chosen.sample_rate, []
            wanted: float | None = params['sample_rate'] or None
            if wanted is not None and abs(wanted - rate) <= 1e-9 * rate:
                notes.append(f'The record is at {rate:g} Hz already and was not resampled.')
                wanted = None
            try:
                ready = condition(
                    chosen, trim=keep[0] if keep else None, remove_mean=params['remove_mean'],
                    high_pass=params['high_pass'] or None, low_pass=params['low_pass'] or None,
                    filter_order=params['filter_order'], resample_to=wanted,
                    taper_s=params['taper_s'] or None, at_rest=params['at_rest'],
                    scale=None if scale == 1.0 else scale, valid=good)
            except ValueError as error:
                if 'never bridged' not in str(error):
                    raise
                runs = valid_segments(chosen, good, 1.0 / rate)
                if not runs:
                    raise
                run = max(runs, key=lambda each: each.stop - each.first)
                raise ValueError(f'{error}. The longest unbroken run is {run.start_s:.6g} to '
                                 f'{run.end_s:.6g} s') from None
            checked = peak_check(ready.history, **{
                quantity: params[f'most_{quantity}'] or None for quantity in _PEAKS})
            made = ready.specification()
        findings = [replace(each, record_name=name) for each in checked.findings]
        if scale != 1.0:
            findings.insert(0, SpecifyFinding.of(
                'reference_scaled', record_name=name, measured=scale,
                measure='times the measured level', limit=1.0,
                effect=f'The article sees {20.0 * np.log10(scale):+.3g} dB of what was measured. '
                       f'The reason stated: {reason}.'))
        before, after = _kurtosis(np.real(chosen.ordinate[:, _span_of(chosen, ready.history)])), \
            _kurtosis(np.real(ready.history.ordinate))
        span = float(ready.history.abscissa[-1] - ready.history.abscissa[0])
        whole = float(chosen.abscissa[-1] - chosen.abscissa[0])
        notes += [each.said[0].upper() + each.said[1:] + '.' for each in ready.steps]
        if not ready.steps:
            notes.append('Nothing was done to it: it is as measured.')
        if not params['at_rest']:
            notes.append('Its ends were not put at rest: a table that plays it as it is moves by '
                         'the velocity and displacement shown.')
        step.quality.append({
            'record': name, 'share_used': span / whole if whole > 0.0 else 1.0, 'notes': notes,
            'conditioning': [{'step': each.name, **each.settings} for each in ready.steps],
            'peaks': checked.peaks, 'kurtosis': {'measured': before, 'reference': after},
            'findings': [each.as_dict() for each in findings]})
        step.produced += _added(project, 'project.replication_reference', params,
                                [(f'{name} Reference', made)], lambda added: [[name, *added]])
        step.note = read_alike(project, params['derivation'], [name])
    rows = [v.row('Added', step.produced[0], None, 'pass')]
    for each in checked.peaks:
        state = {None: 'info', True: 'pass', False: 'fail'}[each['within']]
        rows.append(v.row(f'Peak {each["quantity"]}, {each["channel"]}', float(each['value']),
                          _PEAKS[each['quantity']], state))
        rows.append(v.row(f'Limit on {each["quantity"]}, {each["channel"]}',
                          'Not given, so not judged', None, 'info') if each['limit'] is None else
                    v.row(f'Limit on {each["quantity"]}, {each["channel"]}',
                          float(each['limit']), _PEAKS[each['quantity']], 'info'))
    for k, (was, now) in enumerate(zip(before, after, strict=True)):
        rows.append(v.row(f'Kurtosis, {made.response_dof[k]}, 3 for Gaussian',
                          f'{was:.4g} as measured, {now:.4g} in the reference', None, 'info'))
    return _said([_waveforms(chosen, ready.history, step.produced[0]),
                  v.reading('Reference', rows)],
                 [*(each.describe() for each in findings), *notes, step.note])


def _span_of(history: Any, kept: Any) -> slice:
    """The samples of `history` over the time `kept` covers."""
    clock = np.asarray(history.abscissa)
    half = 0.5 / history.sample_rate
    return slice(int(np.searchsorted(clock, kept.abscissa[0] - half)),
                 int(np.searchsorted(clock, kept.abscissa[-1] + half)))


def _waveforms(measured: Any, reference: Any, name: str) -> dict[str, Any]:
    """The conditioned record over the one it was made from."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    shown = list(range(min(measured.num_records, MOST_DRAWN)))
    lines, on = [], None
    for role, word, data in (('measured', 'as measured', measured),
                             ('reference', 'reference', reference)):
        drawn = waterfall_arrays(data, shown, unit_system=hz.SI, exponents=False)
        on = on or axes(data, 0, 'magnitude', drawn)
        lines += [_curve(f'{data.record_label(k)}, {word}', role, data, x, y, 'magnitude')
                  for k, (x, y) in zip(drawn['drawn'], drawn['curves'], strict=True)]
    left = measured.num_records - len(shown)
    return v.spectrum(f'{name} over the record' + (
        f', the first {len(shown)} of {measured.num_records} channels' if left > 0 else ''),
        *on, lines)


# ---- suggestions ------------------------------------------------------------------------------


def _form(project: Any, op_id: str, given: Mapping[str, Any]) -> dict[str, Any]:
    """The params of a form still being typed. The workspace ticks its sources apart from the
    form's fields, so a form with none reads those of the event its derivation is of: what was
    measured, or every one when nothing was."""
    values = {p.name: given.get(p.name, p.default) for p in _by_id(op_id).params
              if p.name != 'source'}
    source = given.get('source') or ''
    if not source:
        record = project.get(values.get('derivation') or '')
        life = None if record is None else project.get(record.environment)
        listed = [] if life is None else [
            each for each in life.event(record.event)['sources']
            if each['object'] in project
            and projects.kind_of(project[each['object']]) in SOURCE.kinds]
        named = [each['object'] for each in listed if each['class'] in ('field', 'lab')] \
            or [each['object'] for each in listed]
        if not named:
            raise refused('name the record to read: the event has no time history among its '
                          'sources')
        source = named[0]
        if 'more' in values:
            values['more'] = '\n'.join(named[1:])
    return {**values, 'source': source}


def _by_id(op_id: str) -> Operation:
    return next(op for op in OPERATIONS if op.id == op_id)


def suggest_band(project: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_tone_band`: the band between the filters' roll-offs, the narrowest over
    the records; blank, which reads each record's own, when none rolls off."""
    from hertzforge.core.tones import usable_band

    params = {**_form(project, 'project.find_tones', given), 'band': '', 'classes': ''}
    bands = []
    with core_refusals():
        for read in _reads(project, params):
            psds = read.kept.compute_psds(read.averaging)
            bands += [(f'{read.name}, {read.kept.record_label(k)}',
                       usable_band(psds.abscissa, np.real(psds.ordinate[k])))
                      for k in range(len(read.records))]
    said = '; '.join(f'{name}: {band.describe()}' for name, band in bands)
    warning = ('A structure whose response falls as steeply as a filter reads as one: state a '
               'wider band for it.')
    if not any(band.rolls_low or band.rolls_high for _name, band in bands):
        return {'value': '', 'reason': f'No record rolls off, so every line is read. {said}.'}
    low, high = max(band.low for _n, band in bands), min(band.high for _n, band in bands)
    if not high > low:
        raise refused(f'the records have no band in common: {said}')
    return {'value': f'{low:.6g}-{high:.6g}',
            'reason': f'Between the roll-offs of every record. {said}. {warning}'}


def suggest_classes(project: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_tone_classes`: the classes the derivation's last Find Tones was given for
    these records, or what the evidence suggests, 'undecided' where it does not say."""
    params = _form(project, 'project.lift_tones', given)
    record = project.get(params['derivation'] or '')
    names = [name for name, _records in _sources(project, params)]
    for step in reversed(() if record is None else record.steps):
        if step['operation'] == 'project.find_tones' and step['params'].get('classes') \
                and [entry['name'] for entry in step['reads']] == names:
            return {'value': step['params']['classes'],
                    'reason': 'As given to the last Find Tones of these records.'}
    worked = _work(project, {**params, 'classes': ''})
    if not worked.candidates:
        return {'value': '', 'reason': 'Nothing stands over the floor in these records.'}
    parts, reasons = [], []
    for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True)):
        word = _suggested(worked, k)
        parts.append(f'{each.frequency:.6g}: {word}')
        reasons.append(f'{letter}, {each.frequency:.6g} Hz: '
                       f'{_best(worked, k).evidence.describe()}')
    return {'value': '; '.join(parts),
            'reason': 'A person decides each. ' + '. '.join(reasons) + '.'}


def suggest_taper(project: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_taper`: how long a taper lets the record end at rest."""
    from hertzforge.core.replication_condition import ENDS_AT_REST

    params = _form(project, 'project.replication_reference', given)
    if params['source'] not in project:
        raise refused(f'the project has no object {params["source"]!r}')
    history = project[params['source']]
    keep = spans(params['trim'], 'the part kept')
    clock = np.asarray(history.abscissa)
    low, high = keep[0] if keep else (clock[0], clock[-1])
    rows = np.real(history.ordinate[:, (clock >= low) & (clock <= high)])
    if rows.shape[1] < 4:
        raise refused('the part kept holds too few samples to taper')
    length = (rows.shape[1] - 1) / history.sample_rate
    corner = float(params['high_pass'] or 0.0)
    peak = np.max(np.abs(rows), axis=1)
    if not corner and np.all(np.abs(rows[:, [0, -1]]).max(axis=1) <= ENDS_AT_REST * peak):
        return {'value': 0.0, 'reason': 'Every channel already starts and ends within '
                                        f'{ENDS_AT_REST:g} of its peak from zero.'}
    wanted, why = TAPER_SHARE * length, f'{100 * TAPER_SHARE:g} % of the {length:.4g} s kept'
    if corner:
        wanted, why = TAPER_PERIODS / corner, (f'{TAPER_PERIODS:g} periods of the {corner:g} Hz '
                                               'high-pass, whose filter rings that long')
    value = min(wanted, MOST_TAPER * length)
    if value < wanted:
        why += (f' is {wanted:.4g} s; held to {100 * MOST_TAPER:g} % of the {length:.4g} s kept, '
                'which may not bring the ends to rest')
    return {'value': float(f'{value:.4g}'), 'reason': f'{why}. This project\'s own rule.'}


#: the requests that suggest a value for a field, answered with the value and the reason
SUGGESTIONS: dict[str, Callable[[Any, Mapping[str, Any]], dict[str, Any]]] = {
    'project.suggest_tone_band': suggest_band,
    'project.suggest_tone_classes': suggest_classes,
    'project.suggest_taper': suggest_taper,
}


def suggestion(state: Any, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """The answer to one of `SUGGESTIONS`: `{'value', 'reason'}`."""
    if state is None:
        raise refused(f'{method} needs an open project')
    return SUGGESTIONS[method](state.project, params or {})


OPERATIONS = (
    Operation(
        id='project.find_tones', title='Find Tones', workspace='specify',
        summary='Lines that stand over the broadband floor of an event\'s records, each with what '
                'tells a sine from a narrow band of random: its width, its kurtosis and how its '
                'level spreads. The same tone is matched over the records. Past a filter\'s '
                'roll-off nothing is judged; a structure that rolls off like a filter needs its '
                'band stated. Give each a class: sine, narrowband, not a tone or separate sines. '
                'A specification is not issued while one is undecided.',
        params=(*FINDER, INSIDE), outputs=('spectrum', 'table', 'reading'),
        run=find_event_tones, previews=True),
    Operation(
        id='project.lift_tones', title='Lift Tones', workspace='specify',
        summary='Take the tones a person gave a class off each record\'s spectrum. The floors '
                'left are combined and shaped as any random spectra; the sines and narrow bands '
                f'are kept for the mixed specification. {ACCURACY}',
        params=(*FINDER, Param('dof', 'Written at DOF', 'string', default=''), INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=lift_event_tones, previews=True),
    Operation(
        id='project.mixed_specification', title='Add Tones to Floor', workspace='specify',
        summary='A sine-on-random or random-on-random specification: the shaped floor with the '
                'tones taken off it laid back at their levels. A tone that moved is swept over '
                'its range; a range no wider than the one stated is a fixed tone in its middle.',
        params=(Param('floor', 'Shaped floor', 'enum', options_from='objects:specification'),
                Param('tones', 'Sines', 'enum', default='',
                      options_from='objects:sine_sweep_specification'),
                Param('narrowbands', 'Narrow bands of', 'enum', default='',
                      options_from='objects:specification'),
                Param('seconds', 'Test time', 'number', default=60.0, unit='s', min=0.001,
                      step=10.0),
                Param('sweep', 'Sweep', 'enum', default='linear',
                      options=(Option('linear', 'Linear'), Option('log', 'Logarithmic'))),
                Param('sweep_seconds', 'One pass (0, the test time)', 'number', default=0.0,
                      unit='s', min=0.0, step=10.0),
                Param('fixed_hz', 'Fixed when it moves no more than', 'number', default=FIXED_HZ,
                      unit='Hz', min=0.0, step=0.5),
                Param('exclusion', 'Left out of the floor beside a tone', 'number',
                      default=EXCLUSION, unit='Hz', min=0.0, step=0.5), INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=mixed_specification, previews=True),
    Operation(
        id='project.margin_on_tones', title='Margin on Tones', workspace='specify',
        summary='Raise the sines and narrow bands of a mixed specification by decibels, as a step '
                'of its own. The floor stays; its margin is added where it is derived or scaled. '
                'New objects are made.',
        params=(Param('floor', 'Mixed specification', 'enum',
                      options_from='objects:specification'),
                Param('tones', 'Its sines', 'enum', default='',
                      options_from='objects:sine_sweep_specification'),
                Param('margin_db', 'Margin', 'number', default=3.0, unit='dB', min=-40.0,
                      max=40.0, step=1.0), INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=margin_on_tones, previews=True),
    Operation(
        id='project.replication_reference', title='Replication Reference', workspace='specify',
        summary='One field record as the waveform a replication test follows, by the steps asked '
                'for: a part kept, mean, taper, filters, sample rate, ends at rest. It keeps its '
                'level, its length and its peaks: a random level does not stand for a record that '
                'is not Gaussian, and this does. A scale needs a reason and a person\'s '
                'acceptance. A gap is refused, never closed up. The peaks say whether a shaker '
                'can follow it.',
        params=(SOURCE, RECORDS, Param('trim', 'Part kept, s ("2-9.5")', 'string', default=''),
                LEAVE_OUT, Param('remove_mean', 'Remove the mean', 'boolean', default=False),
                Param('taper_s', 'Taper at each end', 'number', default=0.0, unit='s', min=0.0,
                      step=0.1, suggest='project.suggest_taper'),
                Param('high_pass', 'High-pass (0, none)', 'number', default=0.0, unit='Hz',
                      min=0.0, step=1.0),
                Param('low_pass', 'Low-pass (0, none)', 'number', default=0.0, unit='Hz',
                      min=0.0, step=100.0),
                Param('filter_order', 'Filter order', 'integer', default=4, min=1, max=12,
                      step=1),
                Param('sample_rate', 'Controller\'s sample rate (0, the record\'s)', 'number',
                      default=0.0, unit='Hz', min=0.0, step=1024.0),
                Param('at_rest', 'Put both ends at rest', 'boolean', default=False),
                Param('scale', 'Scale', 'number', default=1.0, min=0.001, max=1000.0, step=0.1),
                Param('scale_reason', 'Reason for a scale', 'string', default=''),
                Param('most_acceleration', 'Station\'s acceleration (0, not judged)', 'number',
                      default=0.0, min=0.0, unit='m/s²', quantity='acceleration'),
                Param('most_velocity', 'Station\'s velocity (0, not judged)', 'number',
                      default=0.0, min=0.0, unit='m/s', quantity='velocity'),
                Param('most_displacement', 'Station\'s displacement, one way (0, not judged)',
                      'number', default=0.0, min=0.0, unit='m', quantity='length'), INSIDE),
        outputs=('spectrum', 'reading'), run=replication_reference, previews=True),
)
