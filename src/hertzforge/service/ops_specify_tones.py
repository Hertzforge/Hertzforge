"""The Specify workspace's tones and replication: tones found in an event's records and given a
class, taken off the broadband floor, written with it as a mixed-mode specification and raised by
a margin of their own; and one field record conditioned into the reference a replication test
follows.

A tone's class is what the finding cannot settle: the tests suggest, a person decides. So the
classes are a param of the operation that uses them (`classes`), recorded with who chose them,
and an agent's wait for a person's approval like its every other choice. The mathematics is
`core.tones`, `core.mixed_mode` and `core.replication_condition`."""

from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core.canonical import plain
from hertzforge.core.decibels import db_ratio
from hertzforge.core.derivation import being_replayed
from hertzforge.core.mixed_mode import EXCLUSION
from hertzforge.core.ranges import hertz, lasting, low_to_high
from hertzforge.core.sine import LINEAR, LOG
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.tone_phase import (
    PHASE_SPREAD,
    TonePhase,
    carried,
    phase_in_record,
    phase_over_records,
    phased,
    phases_told,
    said_of,
    without_phases,
)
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
    moves,
)
from hertzforge.core.wording import Needs, count_of, joined

from . import acting, display_units, made_names, projects, typed_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .folded import folded
from .mapped_waveforms import mapped_from
from .ops_environment import INSIDE, step_of, who_chose
from .ops_project import MORE_RECORDS, RECORDS, _curve, chosen_records
from .ops_specify import MORE, not_channels, read_alike, typed_dof, unlisted, written_elsewhere
from .ops_specify_random import stated_for_many
from .protocol import bad_request, core_refusals, of_param, refused
from .screened_samples import little_left, screened
from .stated_terms import (
    applied,
    below_zero,
    cannot_apply,
    left_as_measured,
    unspent,
    weighed_apart,
)
from .waterfalls import axes, unit_text
from .whole_steps import all_whole

#: classes a person can give beside the two of `core.tones`: the lines stay in the floor, or a
#: candidate that is several sines is read as each of them
NOT_A_TONE, PARTS = 'not a tone', 'separate sines'
UNDECIDED = 'undecided'
CLASSES = {'sine': SINE, 'narrowband': NARROWBAND, 'narrow band': NARROWBAND,
           NOT_A_TONE: NOT_A_TONE, PARTS: PARTS}
AS_CLASS = {SINE: 'a sine', NARROWBAND: 'a narrow band of random'}
WORDS = {SINE: 'sine', NARROWBAND: 'narrowband', UNRESOLVED: PARTS}

#: the narrowest band of random looked out for, Hz, and the looks at it (the record's length times
#: its width) up to which it can read as a sine; how many times the floor's rms a tone's is, in a
#: band this wide centered on it, Hz, under which its class is not to be relied on; and the
#: coarsest line spacing that is read at. From simulated records; this project's own
LEAST_BAND_HZ, ONE_LOOK, LOW_LEVEL, LEVEL_BAND_HZ, LEVEL_LINES_HZ = 0.1, 1.0, 2.5, 4.0, 1.05
#: what an assumed class is, and how a person takes the tone otherwise
SUGGESTED = ('Nobody chose this: it is the software\'s suggestion. To take a tone otherwise, give '
             'its class in Find Tones, or in Lift Tones if it was lifted already.')
#: in the first entry of a step's quality: that a tone left without a class was given the one all
#: its tests agree on. A step recorded before that was so is done again as it was
AGREED = 'takes_agreed_class'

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
#: the averages the line spacing of a record without an averaging is taken for; this project's own
USUAL_FRAMES = 32
#: records drawn, and candidates named in one finding; the table lists every one
MOST_DRAWN, MOST_NAMED = 8, 12
#: how far to each side the mark of a sine is drawn, as a ratio, for it to be seen
MARK_WIDTH = 1.01

SOURCE = Param('source', 'Record', 'enum', options_from='objects:time_history')
BAND = Param('band', 'Band read, Hz ("20-2000")', 'string', default='',
             suggest='project.suggest_tone_band')
LEAVE_OUT = Param('leave_out', 'Leave out, s ("2-2.5; 8-9"; blank: nothing)', 'string', default='')
CLASS_LIST = Param('classes', 'Classes ("142.3: sine; 310: narrowband")', 'string', default='',
                   suggest='project.suggest_tone_classes', reads=(
                       'a bare frequency is in Hz; or type the unit, "0.31 kHz: narrowband". '
                       'A class is one of sine, narrowband, not a tone and separate sines'),
                   required_when='the tests of a tone found do not agree')
FINDER = (
    SOURCE, RECORDS, MORE, MORE_RECORDS,
    Param('resolution', 'Line spacing (0: the record\'s own, or one its length allows)', 'number', default=0.0, unit='Hz',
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
    Param('sigma_db', 'Std. dev. stated (0: from the records)', 'number', default=0.0, unit='dB', min=0.0, max=30.0,
          step=0.5, shown_with=('statistic', 'tolerance'),
          required_when='a tolerance limit rests on one record'),
    Param('follow', 'Follow each tone through its record', 'boolean', default=False,
          suggest='project.suggest_tone_follow'),
    Param('tracked', 'Level of a followed tone', 'enum', default=HIGHEST, options=(
        Option(HIGHEST, 'Highest it reached'), Option(RECORD, 'Over the whole record')),
        shown_with=('follow', True)),
    CLASS_LIST)


# ---- reading what was asked -------------------------------------------------------------------

_ENDS = r'([\d.]+(?:[eE][-+]?\d+)?)\s*([^\d\s.\-][^\d\-]*?)?'
_SPAN = re.compile(rf'^\s*{_ENDS}\s*(?:-|\bto\b)\s*{_ENDS}\s*$')


def spans(text: str, what: str, unit: str = 's') -> list[tuple[float, float]]:
    """'2-2.5; 8-9' as (low, high) pairs in `unit`; a unit written after the second end, or after
    each, is read ('0.5-2 kHz')."""
    out = []
    for part in (each for each in re.split(r'[;\n]', text) if each.strip()):
        found = _SPAN.match(part)
        try:
            first, of_first, second, of_second = found.groups()      # type: ignore[union-attr]
            float(first), float(second)
        except (AttributeError, ValueError):
            raise bad_request(f'{what} is written "2-2.5", one after another with ";" between; '
                              f'{part.strip()!r} is not') from None
        low, high = (typed_units.quantity(f'{number} {of or of_second or unit}', unit,
                                          f'{what}, {part.strip()!r}')
                     for number, of in ((first, of_first), (second, of_second)))
        if not high > low:
            raise bad_request(f'{what}: {part.strip()!r} does not end after it starts')
        out.append((low, high))
    return out


def _band(text: str) -> tuple[float, float] | None:
    held = spans(text, 'a band', 'Hz')
    if len(held) > 1:
        raise bad_request('tones are read in one band')
    return held[0] if held else None


def class_entries(text: str) -> list[tuple[float, str]]:
    """'142.3: sine; 310: narrowband' as (Hz, class); 'undecided' is a class still to give."""
    out = []
    for part in (each for each in re.split(r'[;\n]', text) if each.strip()):
        where, colon, word = part.partition(':')
        word = ' '.join(word.lower().split())
        frequency = (typed_units.quantity(where, 'Hz', f'Classes, {part.strip()!r}') if colon
                     else 0.0)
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
        raise bad_request(f'records are said for {count_of(len(lines), "more source")}, and there '
                          f'are '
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
        not_channels(project[name], name, text)
        out.append((name, chosen_records(text, count) if text.strip() else list(range(count))))
    return out


def _one_of(history: Any, records: Sequence[int], first: int, stop: int, name: str) -> Any:
    """These records of a history over samples `first` to `stop`, labeled as it is."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.screening import told_apart

    told_apart(history, records, name)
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
    tones after the classes were applied. `assumed` are the candidates whose class is the one
    their tests agree on and nobody chose."""

    reads: list[Read]
    candidates: list[MatchedTone]
    raw: list[ToneFinding]
    classes: list[str]
    tones: list[MatchedTone]
    assumed: list[int] = field(default_factory=list)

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


def _averaging(history: Any, name: str, resolution: float, samples: int
               ) -> tuple[Any, str]:
    """The averaging a record is read with, and what to say of a line spacing nobody chose."""
    from hertzforge.core.averaging import Averaging

    rate, own, said = history.sample_rate, history.averaging, ''
    if resolution > 0.0:
        length = max(round(rate / resolution), 2)
        made = Averaging(length, 0.5, 'hann')
    elif own is not None:
        made = replace(own, start=0.0)
    else:
        # half overlapped, on a round spacing
        usual = float(f'{max(rate * (USUAL_FRAMES + 1) / 2 / samples, 0.1):.1g}')
        made = Averaging(max(round(rate / usual), 2), 0.5, 'hann')
        said = (f'{name} has no averaging of its own: its tones are read at a line spacing of '
                f'{hertz(rate / made.frame_length)}, which gives its {lasting(samples / rate)} '
                f'about '
                f'{USUAL_FRAMES} averages. This project\'s own choice; type another in Line spacing')
    if made.frame_length > samples:
        raise refused(f'{name}: a frame of {count_of(made.frame_length, "sample")} is longer than '
                      f'the '
                      f'{samples} unbroken samples there are; use a coarser line spacing')
    return made.filled(samples, rate), said


def _reads(project: Any, params: Mapping[str, Any]) -> list[Read]:
    """The longest unbroken run of each source's chosen records, and its averaging. A gap is
    never bridged: samples left out, masked by Screen Data or that are not numbers end a run."""
    from hertzforge.core.replication_condition import valid_segments

    out, left = [], spans(params['leave_out'], 'a span to leave out')
    typed = [params['records'], *params['more_records'].split('\n')]
    for k, (name, asked) in enumerate(_sources(project, params)):
        got, records, passed = screened(project, name, asked,
                                        named=k < len(typed) and bool(typed[k].strip()))
        history, own = got.history, list(range(len(records)))
        with core_refusals():
            chosen = _one_of(history, own, 0, history.abscissa.size, name)
            runs = valid_segments(chosen, _good(history, left), 1.0 / chosen.sample_rate)
        if not runs:
            raise refused(f'{name} has no unbroken run of samples to read')
        longest = max(runs, key=lambda run: run.stop - run.first)
        kept = _one_of(history, own, longest.first, longest.stop, name)
        samples = longest.stop - longest.first
        averaging, said = _averaging(history, name, params['resolution'], samples)
        read = Read(name, records, kept, averaging, samples / history.abscissa.size)
        read.notes += passed + ([said] if said else [])
        if masked := got.said(name):
            read.notes.append(f'{masked}, and none of it is read')
        if len(runs) > 1 or samples < history.abscissa.size:
            read.notes.append(f'{name}: read from '
                              f'{low_to_high(longest.start_s, longest.end_s):.6g} s, '
                              f'{100.0 * read.share:.3g} % of it: the longest of '
                              f'{count_of(len(runs), "unbroken run")}, since a gap is not bridged')
        out.append(read)
    return out


def _decided(candidates: Sequence[MatchedTone], entries: Sequence[tuple[float, str]],
             tolerance: float) -> list[str]:
    """The class of each candidate, from the entries by the nearest frequency; '' where no entry
    says."""
    classes = [''] * len(candidates)
    for frequency, word in entries:
        near = [k for k, each in enumerate(candidates)
                if each.low <= frequency <= each.high
                or abs(each.frequency - frequency) <= tolerance * frequency]
        if not near:
            raise refused(f'a class is given for {hertz(frequency)}, and no candidate is there; '
                          f'they are at {_listed(candidates)}')
        k = min(near, key=lambda i: abs(candidates[i].frequency - frequency))
        if classes[k]:
            raise refused(f'two classes are given for the tone at {candidates[k].frequency:.6g} '
                          'Hz')
        classes[k] = word
    return classes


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
            read.notes.append(f'{read.name}: the tone at {hertz(tone.frequency)} was not '
                              f'followed: {error}')
            tones.append(tone)
            continue
        if track.lost > 0.0:
            read.notes.append(f'{read.name}: the tone at {hertz(tone.frequency)} was not seen in '
                              f'{100.0 * track.lost:.3g} % of its frames, which are left out')
        tones.append(tone.with_track(track))
    return replace(finding, tones=tuple(tones))


def _statistic(params: Mapping[str, Any]) -> str | Callable[[np.ndarray], float]:
    from hertzforge.core.tones import across_records

    if params['statistic'] != 'tolerance':
        return params['statistic']
    return across_records(coverage=params['coverage'], confidence=params['confidence'],
                          sigma_db=params['sigma_db'] or None)


def _work(project: Any, params: Mapping[str, Any], by: str = 'person') -> Worked:
    """Tones found in every record, matched over them, given the classes the params state and
    read again as those. One they leave out is given the class all its tests agree on. `by` is
    who chose the classes (`who_chose`)."""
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
        classes, assumed = _decided(candidates, entries, share), []
        for k, stated in enumerate(classes):
            agreed = _agreed(raw, candidates[k]) if _takes_agreed() else ''
            classes[k] = stated or agreed or UNDECIDED
            if agreed and (not stated or (by == 'default' and stated == agreed)):
                assumed.append(k)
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
    return Worked(reads, candidates, raw, classes, tones, assumed)


def _takes_agreed() -> bool:
    replayed = being_replayed()
    return replayed is None or any(
        entry.get(AGREED) for entry in replayed.record.steps[replayed.step].get('quality') or ())


def _agreed(raw: Sequence[ToneFinding], candidate: MatchedTone) -> str:
    """The class every test says in every record the candidate is in; '' where one does not."""
    read = [raw[r].tones[i].evidence for r, i in candidate.members]
    said = {each.suggestion for each in read}
    return said.pop() if len(said) == 1 and all(each.agree for each in read) else ''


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
    """Every candidate, by its letter: what the tests suggest and why, and the class given. A level
    is whole here and rounded once, in the units it is shown in, as it is in the marks."""
    amplitude, _density = _units(worked)
    rows = []
    for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True)):
        best = _best(worked, k)
        # its own notes, not that it is still to be confirmed, which the class column says
        notes = [note for note in each.notes if 'still to be confirmed' not in note]
        if k in worked.assumed:
            notes.insert(0, 'class assumed: every test agrees, and nobody chose it')
        notes += _cautions(worked, k)
        rows.append([letter, f'{each.frequency:.6g}', _suggested(worked, k), worked.classes[k],
                     best.evidence.describe(), f'{best.candidate.rise_db:.3g}',
                     f'{each.amplitude:.8g}', f'{best.width:.4g}',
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
                           'Width [Hz]', 'Level taken as', 'In records', 'Notes', 'Followed'), [
        [f'{t.frequency:.6g}', f'{t.low:.6g}', f'{t.high:.6g}', t.kind or UNDECIDED,
         f'{t.amplitude:.8g}' if t.kind != NARROWBAND else '',
         f'{t.level:.8g}' if t.kind == NARROWBAND else '',
         f'{t.width:.4g}' if t.kind == NARROWBAND else '', t.statistic,
         f'{t.present} of {t.records}', '; '.join(t.notes), _followed_said(worked, t)]
        for t in worked.tones])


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
    return named[:MOST_DRAWN], (f'The plot draws the first {MOST_DRAWN} of '
                                f'{count_of(len(named), "record")}.'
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


def _followed_plot(worked: Worked) -> list[dict[str, Any]]:
    """The frequency of each followed tone against time; none where none was followed."""
    from .ops_generate import TIME

    lines = [v.series(f'{hertz(tone.frequency)}, {read.name}, {read.kept.record_label(k)}',
                      'measured', tone.track.seconds, tone.track.frequency)
             for read in worked.reads for k, finding in enumerate(read.findings)
             for tone in finding.tones if tone.track is not None]
    return [] if not lines else [v.spectrum(
        'Frequency of the tones followed', TIME, v.axis('Frequency', 'Hz', 'linear'),
        lines[:MOST_DRAWN])]


def _floor_curve(finding: ToneFinding) -> Any:
    """The floor a finding judged its lines against, as a PSD to draw."""
    from hertzforge.core.data import Psd

    psd = Psd(finding.psd.abscissa, finding.floor[None], **finding.psd.record_fields())
    psd.interpolation = 'bin'
    return psd


def _stated_for_many(worked: Worked, params: Mapping[str, Any]) -> list[SpecifyFinding]:
    """`stated_for_many` of the tone the most records have."""
    if params['statistic'] != 'tolerance' or not worked.tones:
        return []
    return stated_for_many([read.name for read in worked.reads],
                           max(tone.present for tone in worked.tones), params['sigma_db'])


def _undecided(worked: Worked, name: str) -> list[SpecifyFinding]:
    """The finding that holds an issue until every candidate has a class; none when all do."""
    waits = worked.undecided
    if not waits:
        return []
    said = [f'{hertz(worked.candidates[k].frequency)} (' + (
        'the tests do not decide' if (word := _suggested(worked, k)) == UNDECIDED
        else f'{word} suggested') + ')' for k in waits[:MOST_NAMED]]
    more = len(waits) - len(said)
    spans_hz = [_marks_of(worked, k) for k in waits]
    return [SpecifyFinding.of(
        'tones_undecided', record_name=name, bands=tuple(spans_hz),
        effect=f'{", ".join(said)}{f" and {more} more" if more > 0 else ""}: run Find Tones again '
               'with a class for each',
        details={'count': len(waits),
                 'frequencies': [worked.candidates[k].frequency for k in waits]},
        facts={'suggested': [sorted({worked.raw[r].tones[i].suggestion
                              for r, i in worked.candidates[k].members}) for k in waits]})]


def _cautions(worked: Worked, k: int) -> list[str]:
    """Why the class the tests give a candidate is weak evidence, a sentence each; none where it
    is not."""
    out, seconds = [], [read.kept.abscissa.size / read.kept.sample_rate
                        for read in worked.reads for _each in read.findings]
    longest = max(seconds[r] for r, _i in worked.candidates[k].members)
    # a hair over, for a length that is a whole number of samples
    if _suggested(worked, k) == SINE and longest * LEAST_BAND_HZ <= ONE_LOOK * (1.0 + 1e-6):
        out.append(f'This is weak evidence of a sine: the longest record of it lasts '
                   f'{lasting(longest)}, one short look at a narrow band of random '
                   f'{LEAST_BAND_HZ:g} Hz wide, which can pass for a sine in so short a record. '
                   'A longer record would firm it up.')
    level = _over_the_floor(worked, k)
    if _suggested(worked, k) in (SINE, NARROWBAND) and level is not None and level < LOW_LEVEL:
        out.append(f'Its rms is {level:.2g} times that of the floor in the {LEVEL_BAND_HZ:g} Hz '
                   f'around it, and under {LOW_LEVEL:g} times the class the tests give is not '
                   'reliable. Look at the evidence.')
    return out


def _over_the_floor(worked: Worked, k: int) -> float | None:
    """A candidate's rms over the floor's in `LEVEL_BAND_HZ` centered on it, where it stands
    highest; None where the spectrum does not give it: lines too coarse, a band past what was
    read, or another candidate in it."""
    r, i = max(worked.candidates[k].members,
               key=lambda at: worked.raw[at[0]].tones[at[1]].candidate.rise_db)
    finding = worked.raw[r]
    center, spacing = finding.tones[i].frequency, finding.tones[i].candidate.spacing
    low, high = center - LEVEL_BAND_HZ / 2.0, center + LEVEL_BAND_HZ / 2.0
    f = np.asarray(finding.psd.abscissa, dtype=float)
    if spacing > LEVEL_LINES_HZ or low < f[0] or high > f[-1] or any(
            each.candidate.low < high and each.candidate.high > low
            for j, each in enumerate(finding.tones) if j != i):
        return None
    # each line stands for one spacing about it, and counts by what of that is in the band
    within = np.clip(np.minimum(f + spacing / 2.0, high) - np.maximum(f - spacing / 2.0, low),
                     0.0, None)
    held = within > 0.0
    under = float(np.sum(finding.floor[held] * within[held]))
    whole = float(np.sum(np.real(finding.psd.ordinate[0, held]) * within[held]))
    if not (np.isfinite(under) and under > 0.0):          # the floor is read in the usable band
        return None
    return float(np.sqrt(max(whole - under, 0.0) / under))


def _assumed(worked: Worked, name: str) -> list[SpecifyFinding]:
    """The finding that a class is the software's own suggestion, with the tests it rests on."""
    if not worked.assumed:
        return []
    said, facts = [], []
    for k in worked.assumed:
        each, weak = worked.candidates[k], _cautions(worked, k)
        tests = ', '.join(f'{t.name} {t.value:.3g}' for t in _best(worked, k).evidence.tests)
        taken = (f'{hertz(each.frequency)} is taken as {AS_CLASS[worked.classes[k]]}: all its '
                 f'tests say so in every record it is in ({tests} where it stands highest)')
        said.append(joined((taken, *weak)))
        facts.append([worked.classes[k], len(weak)])
    more = len(said) - MOST_NAMED
    return [SpecifyFinding.of(
        'tones_assumed', record_name=name,
        bands=tuple(_marks_of(worked, k) for k in worked.assumed),
        effect=joined((*said[:MOST_NAMED], f'{more} more are taken alike.' if more > 0 else '',
                       SUGGESTED)),
        details={'count': len(worked.assumed),
                 'frequencies': [worked.candidates[k].frequency for k in worked.assumed]},
        facts={'assumed': facts})]


def _marks_of(worked: Worked, k: int) -> tuple[float, float]:
    held = [worked.raw[r].tones[i].candidate for r, i in worked.candidates[k].members]
    return min(c.low for c in held), max(c.high for c in held)


def _followed_in(worked: Worked, tone: MatchedTone) -> tuple[int, int]:
    """In how many of the records it is in a tone was followed, and in how many it was not."""
    raw = [finding for read in worked.reads for finding in read.findings]
    followed = sum(raw[r].tones[i].track is not None for r, i in tone.members)
    return followed, len(tone.members) - followed


def _followed_said(worked: Worked, tone: MatchedTone) -> str:
    """Whether a tone was followed through its records, as a table and a sheet say it."""
    if tone.kind == NARROWBAND:
        return 'A narrow band is not followed'
    followed, left = _followed_in(worked, tone)
    if not followed:
        return 'No'
    return 'Yes' if not left else f'In {followed} of {followed + left} records'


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
    amplitude, density = _units(worked)
    out[0]['tones'] = [
        {'frequency_hz': t.frequency, 'range_hz': [t.low, t.high], 'class': t.kind or UNDECIDED,
         'level': t.level if t.kind == NARROWBAND else t.amplitude,
         'unit': density if t.kind == NARROWBAND else amplitude,
         **({'width_hz': t.width} if t.kind == NARROWBAND else {}),
         'level_taken_as': t.statistic, 'present': t.present, 'records': t.records,
         **dict(zip(('followed', 'not_followed'), _followed_in(worked, t), strict=True)),
         'level_followed_as': t.tracked} for t in worked.tones]
    if _takes_agreed():
        out[0][AGREED] = True
    apart = disagreeing(worked)
    out[0]['candidates'] = [
        {'mark': letter, 'frequency_hz': each.frequency, 'suggested': _suggested(worked, k),
         'class': worked.classes[k], 'evidence': _best(worked, k).evidence.describe(),
         'present': each.present, 'records': each.records,
         'tests_disagree': each.frequency in apart,
         **({'assumed': True} if k in worked.assumed else {})}
        for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True))]
    return out


def _preset(params: Mapping[str, Any]) -> dict[str, Any]:
    # no published source: `core.tones` states them as this project's own
    return {'name': f'Tone finding: {params["rise_db"]:g} dB over the floor, a chance of '
                    f'{CHANCE:g} of a false one, the same tone within '
                    f'{params["match_percent"]:g} %', 'reference': ''}


def _said(views: list[dict], notes: Sequence[str], found: Sequence[SpecifyFinding] = (),
          records: Sequence[str] = ()) -> list[dict]:
    """The views with what is said of them under them: what was `found` as something to look at,
    then the notes, those alike of many `records` said once."""
    looks = list(dict.fromkeys(each.describe() for each in found))
    held = [note for note in dict.fromkeys(notes) if note and note not in looks]
    rows = [*v.notes(looks, 'warn'), *v.notes(folded(held, records))]
    return [*views, v.reading('Notes', rows)] if rows else views


def _tones_first(worked: Worked, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The tones in a line each, before anything else is said: `rows` are the step's own of them,
    with the level at each control where it has one."""
    if not rows:
        return []
    out = []
    for row in rows:
        band = row['class'] == NARROWBAND
        unit, scale = display_units.words_in(
            worked.reads[0].findings[0].psd.ordinate_dim[0] if band else
            worked.reads[0].kept.ordinate_dim[0])
        if row.get('level_at') == OWN_LEVEL:
            said = '; '.join(f'{scale * each["level"]:.4g} {unit} at {each["control"]}'
                             + (' at most' if each.get('at_most') else '') for each in row['at'])
        else:
            said = f'{scale * row["level"]:.4g} {unit}'
        said_of = row['class']
        if said_of == UNDECIDED:
            # what the tests say is no class until it is given, and is said beside that
            suggested = {_suggested(worked, k) for k, each in enumerate(worked.candidates)
                         if each.frequency == row['frequency_hz']} - {UNDECIDED}
            said_of = f'{suggested.pop()} suggested, no class given' if suggested else said_of
        elif any(worked.candidates[k].frequency == row['frequency_hz'] for k in worked.assumed):
            said_of += ', assumed from its tests'
        out.append(v.row(f'{hertz(row["frequency_hz"])}, {said_of}',
                         f'{said}, in {row["present"]} of {count_of(row["records"], "record")}',
                         None, 'info'))
    return [v.reading('Tones', out)]


def _reads_of(worked: Worked) -> dict[str, list[str]]:
    names = [read.name for read in worked.reads]
    return {'source': names[:1], 'more': names[1:]}


def _names(project: Any, params: Mapping[str, Any]) -> dict[str, list[str]]:
    names = [name for name, _records in _sources(project, params)]
    return {'source': names[:1], 'more': names[1:]}


FIND = 'project.find_tones'


def _carried(project: Any, params: Any) -> tuple[Any, dict[str, Any], list[tuple[str, str]], int]:
    """What the derivation's last Find Tones of these records was told, taken for each field the
    request leaves at its default: the params, who chose each value taken, (label, value) of each
    in words, and the number of that step. A field the request sets is the request's, also one
    set to its default or cleared."""
    if not params['derivation'] or being_replayed() is not None:
        return params, {}, [], 0
    names = [name for name, _records in _sources(project, params)]
    steps = project[params['derivation']].steps
    number, step = next(((k, each) for k, each in reversed(list(enumerate(steps, 1)))
                         if each['operation'] == FIND and not each.get('by_hand')
                         and [entry['name'] for entry in each['reads']] == names), (0, None))
    if step is None:
        return params, {}, [], 0
    values, chosen, said = {}, {}, []
    sent = params.given - acting.preselected()
    for param in FINDER:
        held = step['params'].get(param.name, param.default)
        if param.name in ('source', 'more') or held == param.default or param.name in sent:
            continue
        values[param.name], chosen[param.name] = held, step['chosen'][param.name]
        option = next((each.label for each in param.options if each.value == held), None)
        said.append((typed_units.short_label(param.label), option or (
            'Yes' if held is True else f'{held:.4g} {param.unit or ""}'.rstrip()
            if isinstance(held, float) else str(held))))
    typed_units.kept(dict.fromkeys(values, number))
    return (params.with_values({**params, **values}).unsent_all(values), chosen, said, number)


def _little_left(project: Any, worked: Worked) -> list[SpecifyFinding]:
    return [found for read in worked.reads
            for found in little_left(project, read.name, 'What was found of tones', read.records)]


def find_event_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.find_tones`: the lines that stand over the broadband floor in each record, what
    the tests say each is, and the same tone matched over the records. Nothing is made; inside a
    derivation the step holds the evidence and the class each was given."""
    with step_of(project, 'project.find_tones', params, 'reduce',
                 _names(project, params)) as step:
        worked = _work(project, params, who_chose(params, 'classes'))
        names = _reads_of(worked)
        findings = [*_undecided(worked, names['source'][0]),
                    *_assumed(worked, names['source'][0]), *_stated_for_many(worked, params),
                    *_little_left(project, worked)]
        step.quality += _quality(worked)
        step.quality[0]['findings'] = [each.as_dict() for each in findings]
        step.presets.append(_preset(params))
        tones = sum(each in (SINE, NARROWBAND, PARTS) for each in worked.classes)
        step.note = joined((
            f'{count_of(len(worked.candidates), "candidate")}.' if worked.candidates else
            'No tone found: nothing stands over the floor.',
            '' if not tones else 'The tones stay in the spectrum until Lift Tones takes them off.',
            read_alike(project, params['derivation'], names['source'] + names['more'])))
    shown, left = _drawn(worked)
    # the finding as it was found, so a candidate said to be no tone is still marked
    curves = [(name, 'measured', finding.psd) for name, finding in shown]
    curves += [(f'{name}, floor', 'reference', _floor_curve(finding)) for name, finding in shown]
    views = [*_tones_first(worked, step.quality[0]['tones']),
             _density_plot(f'Tones in {", ".join(names["source"] + names["more"])}', curves,
                           _marks(worked)), *_followed_plot(worked), _candidate_table(worked)]
    if worked.tones:
        views.append(_tone_table(worked, 'Tones over the records'))
    return _said(views, [*(note for read in worked.reads for note in read.notes), step.note, left],
                 findings, [read.name for read in worked.reads])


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


def _typed_dofs(params: Mapping[str, Any]) -> list[str]:
    """The DOFs typed for the tones, one for each control; none for a blank field."""
    typed = [part for each in params['dof'].split(',') if (part := each.strip())]
    if len(typed) > 1 and not all(re.search('[A-Za-z]', part) for part in typed):
        typed = [params['dof']]         # '1,5' is a slip for one DOF, and not a list of two
    dofs = [typed_dof({'dof': part}, params['source']) for part in typed]
    if twice := [dof for dof, count in Counter(dofs).items() if count > 1]:
        raise bad_request(f'{twice[0]} is typed twice: name each control once', of_param('dof'))
    return dofs


def _written_at(worked: Worked, typed: Sequence[str]) -> list[str]:
    """The DOFs the tones are written at: those stated, or the only one there is."""
    dofs = list(dict.fromkeys(str(each) for read in worked.reads
                              for each in read.kept.response_dof))
    if typed:
        return list(typed)
    if len(dofs) > 1:
        raise refused(f'the records are at {", ".join(dofs)}: say the DOF the tones are written '
                      'at, or several separated by commas to write them at each control with the '
                      'phases of the records', detail=of_param('dof'))
    return dofs


#: how the tones are leveled where they are written at several controls
OWN_LEVEL, ONE_LEVEL = 'own', 'one'


@dataclass(frozen=True)
class AtControl:
    """One tone at one control: its level over the records there, an amplitude or a band's
    density, how many of them it is in, and whether it is only the most it can be, for a control
    whose records do not have it."""

    control: str
    level: float
    present: int
    records: int
    most: bool = False

    def as_dict(self) -> dict[str, Any]:
        """The level as a record keeps it, saying so where it is only the most it can be."""
        return {'control': self.control, 'level': self.level, 'present': self.present,
                'records': self.records, **({'at_most': True} if self.most else {})}


def _at_controls(worked: Worked, params: Mapping[str, Any], tone: MatchedTone,
                 controls: Sequence[str]) -> list[AtControl]:
    """A tone's own level at each control, over the records at that control."""
    from hertzforge.core.tones import level_in, most_there

    records = [(str(read.kept.response_dof[k]), finding) for read in worked.reads
               for k, finding in enumerate(read.findings)]
    out = []
    for control in controls:
        here = [number for number, (dof, _finding) in enumerate(records) if dof == control]
        if not here:
            raise refused(f'no record is at {control}, so the level of the tone at '
                          f'{hertz(tone.frequency)} there is not known: leave {control} out of '
                          'Written at DOF, or write one level at every control',
                          detail=of_param('dof', 'level_at'))
        try:
            level, present = level_in(tone, here, _statistic(params))
        except ValueError as error:
            raise refused(f'the tone at {hertz(tone.frequency)} at {control}: {error}',
                          detail=of_param('statistic', 'sigma_db')) from None
        if tone.kind != NARROWBAND:
            level = float(np.sqrt(2.0 * level)) if present else max(
                most_there(records[number][1], tone.low, tone.high) for number in here)
        out.append(AtControl(control, level, present, len(here), not present))
    return out


def _most_said(name: str, each: AtControl) -> str:
    unit, scale = display_units.words_in('acceleration')
    return (f'{name} does not stand over the floor at {each.control}: it is written there at '
            f'{scale * each.level:.4g} {unit}, the most it can be, which is all the record holds '
            'at its frequency')


def _level_shared(record: str, tones: Sequence[tuple[str, float, Sequence[AtControl]]],
                  why: str, bands: bool = False) -> list[SpecifyFinding]:
    """One finding for the tones written at one level at every control that were larger at one
    than at another: each as (its name and frequency, the level written, its own at each)."""
    said, most, held = [], 0.0, []
    for name, level, own in tones:
        over = [(each.control, (10.0 if bands else 20.0) * float(np.log10(level / each.level)))
                for each in own if each.level > 0.0]
        without = [each.control for each in own if not each.level > 0.0]
        high = max((decibels for _control, decibels in over), default=0.0)
        if high < 0.05 and not without:
            continue
        most = max(most, high)
        parts = [f'{decibels:.2g} dB over its own at {control}' for control, decibels in over
                 if decibels >= 0.05]
        parts += [f'not in the records at {control}' for control in without]
        said.append(f'{name}: {"; ".join(parts)}')
        held.append([name, level])
    if not said:
        return []
    more = f'; and {len(said) - MOST_NAMED} more' if len(said) > MOST_NAMED else ''
    return [SpecifyFinding.of(
        'tone_level_shared', record_name=record, measured=most, unit='dB',
        measure='over the level at a control',
        effect=f'{"; ".join(said[:MOST_NAMED])}{more}. {why}',
        facts={'tones': held, 'controls': [each.control for each in tones[0][2]]})]


def _phases(worked: Worked, tones: Sequence[MatchedTone], controls: Sequence[str]
            ) -> list[TonePhase]:
    """The phase of each tone between the controls, as the records have it. The channels of one
    source are on one clock; two sources are not, so an angle is only read within one. A source
    that has a control more than once holds that many runs, in their order."""
    out = []
    for tone in tones:
        there, at, read_in = {member[0] for member in tone.members}, 0, []
        for read in worked.reads:
            dofs = [str(dof) for dof in read.kept.response_dof]
            rows = [[k for k, dof in enumerate(dofs) if dof == control] for control in controls]
            runs = min(map(len, rows))
            for run in range(runs if len({len(each) for each in rows}) == 1 else 0):
                picked = [each[run] for each in rows]
                if all(at + k in there for k in picked):
                    read_in.append(phase_in_record(
                        read.name if runs == 1 else f'{read.name} run {run + 1}', read.kept,
                        picked, tone.low, tone.high, read.averaging.frame_length))
            at += len(dofs)
        out.append(phase_over_records(read_in, controls))
    return out


def _measured_at(worked: Worked, controls: Sequence[str]) -> bool:
    """Whether every control has a record."""
    return set(controls) <= {str(dof) for read in worked.reads for dof in read.kept.response_dof}


def _phase_assumed(record: str, tones: Sequence[tuple[str, str, float | None, Sequence[Any]]],
                   controls: Sequence[str], more: str = '') -> list[SpecifyFinding]:
    """One finding for the tones written in phase because nothing measured says otherwise: each
    as (its name and frequency, why, how far its records spread, the names and angles `why` says)."""
    if not tones:
        return []
    spreads = [spread for _name, _why, spread, _of in tones
               if spread is not None and spread > PHASE_SPREAD]
    said = '; '.join(f'{name}: {why}' for name, why, _spread, _of in tones[:MOST_NAMED])
    if len(tones) > MOST_NAMED:
        said += f'; and {len(tones) - MOST_NAMED} more'
    many = len(tones) > 1
    return [SpecifyFinding.of(
        'tone_phase_assumed', record_name=record,
        **({'measured': max(spreads), 'unit': '°', 'measure': 'across the records',
            'limit': PHASE_SPREAD} if spreads else {}),
        effect=f'{said}. {"The tones are" if many else "The tone is"} written in phase at '
               f'{first_few(controls, "controls")}, and that phase is assumed. The stress in the '
               'article depends on the phase between its controls, so the right level at each can '
               f'still load it less or more than the event did.{more}',
        facts={'tones': [name for name, _why, _spread, _of in tones], 'controls': list(controls),
               'of': [[spread, *of] for _name, _why, spread, of in tones]},
        details={'tones': [{'tone': name, 'why': why, 'spread_deg': spread}
                           for name, why, spread, _of in tones], 'controls': list(controls)})]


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
    specification. A candidate whose tests disagree is refused without a class."""
    from hertzforge.core.data import HARDWARE
    from hertzforge.core.tones import (
        at_each_control,
        tone_floor_specification,
        tone_specification,
    )

    typed = _typed_dofs(params)
    params, chosen, taken_over, number = _carried(project, params)
    if being_replayed() is not None and 'level_at' not in params.given:
        # a step recorded before each control had its own level
        params = params.unsent('level_at', ONE_LEVEL)
    with step_of(project, 'project.lift_tones', params, 'combine',
                 _names(project, params)) as step:
        step.chosen = chosen
        worked = _work(project, params, chosen['classes']['by'] if 'classes' in chosen
                       else who_chose(params, 'classes'))
        if worked.undecided:
            raise refused('a person says what a tone is where its tests disagree: give a class '
                          'for ' + _listed([worked.candidates[k] for k in worked.undecided]),
                          detail=of_param('classes'))
        waiting = [t for t in worked.tones if t.kind is None]
        if waiting:
            raise refused(f'the tone near {hertz(waiting[0].frequency)} was given different '
                          'classes in different records that now match: state them apart with a '
                          'closer match', detail=of_param('match_percent'))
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
                made.append((made_names.after(read.name, 'Floor'), _floor_of(read, lifted)))
                said, found = _sum_check(read, lifted)
                entry['notes'] = [*entry['notes'], ACCURACY, *said]
                entry['findings'] = [each.as_dict() for each in found]
                findings += found
                before_after += [(f'{read.name}, {read.kept.record_label(k)}', finding.psd,
                                  each.floor)
                                 for k, (finding, each) in enumerate(zip(read.findings, lifted,
                                                                         strict=True))]
            many = [*_assumed(worked, names['source'][0]), *_stated_for_many(worked, params),
                    *_little_left(project, worked)]
            quality[0]['findings'] += [each.as_dict() for each in many]
            findings += many
            sines = [t for t in worked.tones if t.kind == SINE]
            bands = [t for t in worked.tones if t.kind == NARROWBAND]
            seconds = max(read.kept.abscissa.size / read.kept.sample_rate
                          for read in worked.reads)
            at = _written_at(worked, typed) if worked.tones else []
            if elsewhere := written_elsewhere(names['source'][0], typed, (
                    str(dof) for read in worked.reads for dof in read.kept.response_dof)):
                quality[0]['findings'] += [each.as_dict() for each in elsewhere]
                findings += elsewhere
            held = []
            if sines:
                spec = tone_specification(sines, seconds, at)
                if len(at) > 1:
                    shared = params['level_at'] == ONE_LEVEL
                    own = [_at_controls(worked, params, tone, at) for tone in sines] \
                        if not shared or _measured_at(worked, at) else []
                    if not shared:
                        spec = at_each_control(spec, [[each.level for each in row]
                                                      for row in own])
                    phases = _phases(worked, sines, at)
                    spec = phased(spec, [each.degrees for each in phases],
                                  [None if each.degrees is None else ', '.join(each.records)
                                   for each in phases])
                    names_of = [f'{written.name} at {hertz(tone.frequency)}'
                                for written, tone in zip(spec.tones, sines, strict=True)]
                    rows = [row for row in quality[0]['tones'] if row['class'] == SINE]
                    for row, each in zip(rows, phases, strict=True):
                        row['phase'] = each.as_dict()
                    for row, each in zip(rows, own, strict=False):
                        row['level_at'] = ONE_LEVEL if shared else OWN_LEVEL
                        row['at'] = [there.as_dict() for there in each]
                    if shared:
                        quality[0]['notes'].append(
                            'One level at every control, as asked: the level of each tone over '
                            f'all the records, written at {first_few(at, "controls")}')
                        together = _level_shared(first, [
                            (name, tone.amplitude, each) for name, tone, each in
                            zip(names_of, sines, own, strict=False)],
                            'One level at every control was asked for in Lift Tones.')
                        quality[0]['findings'] += [each.as_dict() for each in together]
                        findings += together
                    else:
                        quality[0]['notes'] += [
                            _most_said(name, there) for name, each in
                            zip(names_of, own, strict=True) for there in each if there.most]
                    quality[0]['notes'] += [f'{name}: {said_of(each)}' for name, each in
                                            zip(names_of, phases, strict=True)]
                    assumed = _phase_assumed(first, [
                        (name, each.why, each.spread, each.apart) for name, each in
                        zip(names_of, phases, strict=True) if each.degrees is None], at)
                    quality[0]['findings'] += [each.as_dict() for each in assumed]
                    findings += assumed
                if {read.kept.source for read in worked.reads} == {HARDWARE}:
                    spec.comment = '\n'.join(filter(None, (MEASURED, spec.comment)))
                held.append(('Tones of ' + first, spec))
            if bands:
                # narrow bands are kept on a floor (`Specification.narrowbands`): the highest of
                # the first source's, which nothing is written from
                top = _floor_of(worked.reads[0], lifts[0])
                top = _one_record(top, top.ordinate.max(axis=0), at[0],
                                      'holds the narrow bands taken off: no requirement')
                carrier = tone_floor_specification(top, bands, seconds).floor
                held.append(('Narrowbands of ' + first, carrier))
                if len(at) > 1 and _measured_at(worked, at):
                    together = _level_shared(first, [
                        (f'{laid.name} at {hertz(tone.frequency)}', tone.level,
                         _at_controls(worked, params, tone, at))
                        for laid, tone in zip(carrier.narrowbands, bands, strict=True)],
                        'A narrow band has one level over the whole floor, the level over all '
                        'the records.', bands=True)
                    quality[0]['findings'] += [each.as_dict() for each in together]
                    findings += together
        floors = len(made)
        step.produced += _added(
            project, 'project.lift_tones', params, [*made, *held],
            lambda added: [*([read.name, name] for read, name in
                             zip(worked.reads, added[:floors], strict=True)), added[floors:]])
        step.of = {name: [read.name] for read, name in
                   zip(worked.reads, step.produced[:floors], strict=True)}
        step.quality += quality
        step.presets.append(_preset(params))
        taken = '' if not taken_over else f'Carried from step {number}, Find Tones: ' + ', '.join(
            f'{label} {value}' for label, value in taken_over) + '.'
        step.note = ' '.join(filter(None, (taken, read_alike(
            project, params['derivation'], names['source'] + names['more']))))
    curves = [each for name, psd, floor in before_after[:MOST_DRAWN]
              for each in ((f'{name}, as measured', 'measured', psd),
                           (f'{name}, floor', 'reference', floor))]
    views = [*_tones_first(worked, quality[0]['tones']),
             _density_plot('Before and after the tones were taken off', curves, _marks(worked)),
             *_followed_plot(worked),
             *([v.reading(f'Carried from Find Tones, Step {number}', [
                 v.row(label, value, None, 'info') for label, value in taken_over])]
               if taken_over else []),
             v.reading('Made', [v.row('Added', name, None, 'info') for name in step.produced]),
             _tone_table(worked, 'Tones taken off'), _candidate_table(worked)]
    notes = [ACCURACY, *(note for entry in quality for note in entry['notes']), step.note, _drawn(worked)[1]]
    if not worked.tones:
        notes.insert(0, 'No tone was taken off: the floor is the spectrum as measured.')
    return _said(views, notes, findings, [read.name for read in worked.reads])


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
    return tones is not None and 'simulated data' in without_phases(tones.comment)


def _label_of(floor: Any, tones: Any, carrier: Any) -> str | None:
    """Where a mixed specification's values came from: simulated when any part is, and the parts'
    one label only when every one of them has it. The sines say theirs in their comment."""
    from hertzforge.core.data import HARDWARE, SIM

    labels = [floor.source] + ([] if carrier is None else [carrier.source])
    if tones is not None:
        labels.append(SIM if _simulated(tones) else
                      HARDWARE if MEASURED in without_phases(tones.comment) else None)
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


def _every(controls: Sequence[Any]) -> str:
    return str(controls[0]) if len(controls) == 1 else 'Every control'


def _by_control(tones: Any) -> list[tuple[str, Any]]:
    """The tones of a sine specification as (control, row), a row for each control where a tone's
    level differs between them, and one for a tone at one level at all."""
    from hertzforge.core.mixed_mode import Tone

    out: list[tuple[str, Any]] = []
    for tone in () if tones is None else tones.tones:
        rows = [Tone.of(tone, column) for column in range(len(tones.response_dof))]
        if all(np.isclose(row.amplitude, rows[0].amplitude, rtol=1e-6) for row in rows):
            out.append((_every(tones.response_dof), rows[0]))
        else:
            out += [(str(dof), row) for dof, row in zip(tones.response_dof, rows, strict=True)]
    return out


def _part_marks(mixed: Any) -> list[dict[str, Any]]:
    """The sines and the narrow bands of a mixed specification where they stand over its floor,
    each with its level: a sine has none on the axis of a density."""
    amplitude, scale = display_units.words_in('acceleration')
    density, per = display_units.words_in(mixed.floor.ordinate_dim[0])
    marks: dict[tuple[float, float], list[str]] = {}
    for _control, row in _by_control(mixed.tones):
        low, high = sorted((row.frequency, row.sweep_to or row.frequency))
        marks.setdefault((low / MARK_WIDTH, high * MARK_WIDTH), []).append(
            f'{scale * row.amplitude:.4g} {amplitude} peak')
    for band in mixed.narrowbands:
        half = (band.width if band.width is not None else band.share * band.center) / 2.0
        low, high = sorted((band.center, band.sweep_to or band.center))
        marks.setdefault((low - half, high + half), []).append(f'{per * band.level:.4g} {density}')
    return [v.region(low, high, 'segment', first_few(list(dict.fromkeys(levels)), 'levels'),
                     level=k % 3)
            for k, ((low, high), levels) in enumerate(sorted(marks.items()))]


def _parts_table(mixed: Any) -> dict[str, Any]:
    """The tones and the narrow bands of a mixed specification, as a test plays them."""
    def swept(part: Any) -> list[str]:
        if part.sweep_to is None:
            return ['', '']
        unit = 'Hz/s' if part.mode == LINEAR else 'oct/min'
        return [f'{part.sweep_to:.6g}', f'{part.rate:.4g} {unit}']

    density = unit_text(mixed.floor.ordinate_dim[0])
    rows = [['Sine', row.name or 'Tone', f'{row.frequency:.6g}', *swept(row), control,
             f'{row.amplitude:.8g}', '', '']
            for control, row in _by_control(mixed.tones)]
    rows += [['Narrowband', band.name or 'Narrowband', f'{band.center:.6g}', *swept(band),
              _every(mixed.floor.response_dof), '',
              f'{band.level:.8g}',
              f'{band.width if band.width is not None else band.share * band.center:.4g}']
             for band in mixed.narrowbands]
    return v.table('On the floor', ('Part', 'Name', 'Frequency [Hz]', 'Swept to [Hz]', 'Rate',
                                    'Control', 'Amplitude [m/s²]', _headed('Level', density), 'Width [Hz]'),
                   rows)


def _too_many(mixed: Any) -> list[str]:
    counts = Counter({'sines': len(mixed.tone_table()), 'narrow bands': len(mixed.narrowbands)})
    return [f'It has {count} {what}, and a Mixed Mode test plays at most {MOST_PLAYED}.'
            for what, count in counts.items() if count > MOST_PLAYED]


def _toleranced(tones: Any, decibels: float) -> Any:
    """The sines with the tolerance stated on each, as the band its amplitude is held in."""
    if tones is None or not decibels:
        return tones
    from hertzforge.core.sine import SineSweepSpecification, SineTone

    up = db_ratio(decibels, 20.0, 'a tolerance')
    return SineSweepSpecification(
        [SineTone(tone.name, tone.start_time, tone.frequency, tone.amplitude, tone.segment_type,
                  tone.segment_rate, tone.phase,
                  **{**tone.limits, 'warning_lower': tone.amplitude / up,
                     'warning_upper': tone.amplitude * up}) for tone in tones.tones],
        tones.response_dof, tones.ordinate_dim, tones.ordinate_unit, tones.comment)


def with_bands(tones: Any, alarm: float, abort: float) -> Any:
    """The sines with an alarm and an abort on each, in decibels either way about its amplitude."""
    from hertzforge.core.sine import SineSweepSpecification, SineTone

    def limits(tone: Any) -> dict[str, Any]:
        out = dict(tone.limits)
        for band, decibels in (('warning', alarm), ('abort', abort)):
            up = db_ratio(decibels, 20.0, 'a tolerance')
            out |= {f'{band}_lower': tone.amplitude / up, f'{band}_upper': tone.amplitude * up}
        return out

    return SineSweepSpecification(
        [SineTone(tone.name, tone.start_time, tone.frequency, tone.amplitude, tone.segment_type,
                  tone.segment_rate, tone.phase, **limits(tone)) for tone in tones.tones],
        tones.response_dof, tones.ordinate_dim, tones.ordinate_unit, tones.comment)


def tones_banded(project: Any, floor: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """What a step that states the bands of a floor with its tones says of its levels, for its
    sheet (`_levels`), with the bands its tones have now."""
    from hertzforge.core.mixed_mode import MixedSpecification
    from hertzforge.io.seeds import sines_of

    sines = params['sines'] if 'sines' in params else sines_of(project, floor)
    held = _levels(project, params, MixedSpecification(project[floor], project[sines]))
    return {**held, 'sine_tolerance_db': {'alarm': params['alarm_db'], 'abort': params['abort_db']}}


def _tolerance_of(tones: Any) -> list[float] | None:
    """The one tolerance on every sine, dB below and above; None where they state none or
    several."""
    bands = set()
    for tone in getattr(tones, 'tones', ()):
        low, high = tone.limits.get('warning_lower'), tone.limits.get('warning_upper')
        if low is None or high is None:
            return None
        bands.add((round(float(20.0 * np.log10(tone.amplitude[0, 0] / low[0, 0])), 6),
                   round(float(20.0 * np.log10(high[0, 0] / tone.amplitude[0, 0])), 6)))
    return list(bands.pop()) if len(bands) == 1 else None


def _levels(project: Any, params: Mapping[str, Any], mixed: Any) -> dict[str, Any]:
    """What each part of a mixed specification amounts to, for its sheet: the floor alone, the
    sines, the narrow bands and all of them, rms, by channel; the tolerance on the sines; and over
    how many records the tones were read and how, as the last Lift Tones has it."""
    record = project.get(params['derivation'] or '')
    lifted = next((entry['tones'] for step in reversed(() if record is None else record.steps)
                   if step['operation'] == 'project.lift_tones'
                   for entry in step['quality'] if entry.get('tones')), [])
    return {'unit': unit_text('acceleration'),
            'rms': [{'channel': channel, **mixed.reference_rms(channel)}
                    for channel in mixed.channels],
            'sines': len(mixed.tone_table()), 'narrow_bands': len(mixed.narrowbands),
            'sine_tolerance_db': _tolerance_of(mixed.tones),
            **({} if not lifted else {
                'records': max(each['records'] for each in lifted),
                'level_taken_as': list(dict.fromkeys(each['level_taken_as'] for each in lifted))})}


def _levels_view(levels: Mapping[str, Any]) -> dict[str, Any]:
    rows = []
    for each in levels['rms']:
        at = '' if len(levels['rms']) == 1 else f', {each["channel"]}'
        rows += [v.row(f'{words}{at}', float(each[key]), levels['unit'], 'info')
                 for key, words, has in (
                     ('floor', 'Floor alone, rms', True),
                     ('tones', 'Sines alone, rms', levels['sines']),
                     ('narrowbands', 'Narrow bands alone, rms', levels['narrow_bands']),
                     ('total', 'Floor and tones, rms', True)) if has]
    if levels['sines']:
        band = levels['sine_tolerance_db']
        rows.append(v.row('Tolerance on each sine', 'None stated' if band is None else
                          f'-{band[0]:.4g} to +{band[1]:.4g} dB', None,
                          'warn' if band is None else 'info'))
    return v.reading('What each level covers', rows)


def _write_mixed(project: Any, op_id: str, params: Mapping[str, Any], step: Any, mixed: Any,
                 name: str) -> list[dict]:
    """Add a mixed specification: its floor, and its sines linked beside it, which is where the
    Mixed Mode test looks for them."""
    from hertzforge.core.data import HARDWARE, SIM

    made = [(name, mixed.floor)]
    if mixed.tones is not None:
        label = ('from simulated data' if mixed.floor.source == SIM else
                 MEASURED if mixed.floor.source == HARDWARE else '')
        # where each phase came from stays with the sines
        mixed.tones.comment = '\n'.join(filter(None, (label, *(
            line for line in mixed.tones.comment.split('\n') if not without_phases(line)))))
        made.append((made_names.after(name, 'Sines'), mixed.tones))
    # a group of their own: one more sine specification beside the floor and the test could read
    # the wrong tones
    step.produced += _added(project, op_id, params, made, lambda added: [added])
    if mixed.tones is not None:
        step.of[step.produced[1]] = [params['tones']]
    levels = _levels(project, params, mixed)
    step.quality.append({'record': params['floor'], 'mixed_levels': levels})
    return [_density_plot(step.produced[0], [(step.produced[0], 'reference', mixed.floor)],
                          _part_marks(mixed)),
            _levels_view(levels), _parts_table(mixed),
            v.reading('Made', [v.row('Added', each, None, 'info') for each in step.produced])]


def _to_issue(mixed: Any, floor: str) -> str:
    """What issuing it needs: the step makes two objects, and one is issued."""
    return ('' if mixed.tones is None else
            f'To issue it, name {floor}: the sines beside it are issued with it.')


#: a tone is still in a floor where the floor has over this share of the tone's mean square, above
#: the level beside it. This project's own: what Lift Tones leaves is far under it, and a spectrum
#: the tone was never taken off has all of it
STILL_IN = 0.25


def _still_in(name: str, floor: Any, tones: Any) -> str:
    """That a floor still holds tones that are to be laid on it, which would count them twice; ''
    where it does not. Each tone's mean square at a channel is held against what the floor has
    within a few lines of the tone's range, over the level as far again to either side."""
    f = np.asarray(floor.abscissa, dtype=float)
    across = getattr(floor, 'reference_dof', None)
    autos = {str(dof): np.real(floor.ordinate[k]) for k, dof in enumerate(floor.response_dof)
             if across is None or not across[k] or str(across[k]) == str(dof)}

    def read(at: np.ndarray, level: np.ndarray) -> np.ndarray:
        # straight on log scales between its points, as a shaped floor is
        return np.exp(np.interp(np.log(at), np.log(f[f > 0.0]),
                                np.log(np.maximum(level[f > 0.0], 1e-300))))
    held: dict[str, list[str]] = {}
    for tone in tones.tones:
        low, high = float(np.min(tone.frequency)), float(np.max(tone.frequency))
        at = int(np.clip(np.searchsorted(f, high), 1, f.size - 1))
        wide = min(3.0 * float(f[at] - f[at - 1]), 0.1 * low)
        if low - 3.0 * wide < f[0] or high + 3.0 * wide > f[-1]:
            continue
        inside = np.linspace(low - wide, high + wide, 201)
        beside = np.concatenate([np.linspace(low - 3.0 * wide, low - wide, 101),
                                 np.linspace(high + wide, high + 3.0 * wide, 101)])
        for k, dof in enumerate(tones.response_dof):
            level = autos.get(str(dof))
            if level is None and len(autos) == 1:
                level = next(iter(autos.values()))
            if level is None:
                continue
            over = read(inside, level) - np.median(read(beside, level))
            square = float(np.max(tone.amplitude[:, k])) ** 2 / 2.0
            if np.trapezoid(over, inside) > STILL_IN * square:
                held.setdefault(hertz(low, high) if high > low else hertz(low), []).append(str(dof))
    if not held:
        return ''
    where = '; '.join(f'{at} at {first_few(dofs)}' for at, dofs in held.items())
    return (f'{name} still holds tones that are laid on it here, so they are counted twice: {where}. '
            'Use a floor made from what Lift Tones left when it took the tones off')


def mixed_specification(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.mixed_specification`: the shaped floor with the tones taken off it laid back at
    their levels, as `core.tones.tone_floor_specification` writes it."""
    from hertzforge.core.tones import tone_floor_specification

    params, taken = _with_lifted(project, params)
    floor, tones, carrier = (project[params[key]] if params[key] else None
                             for key in ('floor', 'tones', 'narrowbands'))
    parts = [params[key] for key in ('floor', 'tones', 'narrowbands') if params[key]]
    if tones is None and carrier is None:
        raise refused('name the tones, the narrow bands or both: a floor alone is a random '
                      'specification already', detail=of_param('tones', 'narrowbands'))
    if carrier is not None and not getattr(carrier, 'narrowbands', ()):
        raise refused(f'{params["narrowbands"]} holds no narrow band',
                      detail=of_param('narrowbands'))
    if getattr(floor, 'narrowbands', ()):
        raise refused(f'{params["floor"]} has narrow bands of its own already: they would be '
                      'replaced; use a floor without them', detail=of_param('floor'))
    adders, told, left = _mixed_terms(project, params, parts)
    with core_refusals():
        by_sines, up = (db_ratio(adders.get(params[key], 0.0), scale, 'an uncertainty')
                        for key, scale in (('tones', 20.0), ('narrowbands', 10.0)))
    if tones is not None and adders.get(params['tones']):
        tones = _raised(tones, by_sines)
    if carrier is not None and adders.get(params['narrowbands']):
        carrier = copy.copy(carrier)
        carrier.narrowbands = tuple(replace(band, level=band.level * up)
                                    for band in carrier.narrowbands)
    with step_of(project, 'project.mixed_specification', params, 'shape',
                 {key: [params[key]] for key in ('floor', 'tones', 'narrowbands')
                  if params[key]}) as step:
        with core_refusals():
            mixed = tone_floor_specification(
                floor, _as_matched(tones, carrier), params['seconds'],
                sweep_seconds=params['sweep_seconds'] or None,
                mode=LOG if params['sweep'] == 'log' else LINEAR, fixed_hz=params['fixed_hz'],
                exclusion=params['exclusion'])
            mixed.tones = _toleranced(mixed.tones, params['tolerance_db'])
            mixed.tones, leveled = _levels_laid(params['tones'], tones, mixed.tones)
            mixed.tones, assumed = _phases_laid(params['tones'], tones, mixed.tones)
            assumed = [*leveled, *assumed]
            mixed.floor.source = _label_of(floor, tones, carrier)
        views = _write_mixed(project, 'project.mixed_specification', params, step, mixed,
                             'Mixed Specification')
        twice = _still_in(params['floor'], floor, tones) if tones is not None else ''
        if twice:
            views.insert(0, v.reading('The Floor', [v.row('Still holds its tones', twice, None,
                                                          'warn')]))
        # what sweeps is known once the ranges are held to the most a fixed tone moves
        moves = any(each.sweep_to is not None for each in (*mixed.tone_table(),
                                                           *mixed.narrowbands))
        idle = [] if moves or not params['sweep_seconds'] else [(
            f'One pass of {lasting(params["sweep_seconds"])} was not used: no tone moves by more '
            f'than '
            f'{hertz(params["fixed_hz"])}.')]
        if 'seconds' not in params.given - acting.preselected() and being_replayed() is None:
            # said as it is made and not kept: a time set later would leave the record wrong, and
            # the record marks the time as the form's own by itself
            unsaid = [(f'Nobody stated the test time: {lasting(params["seconds"])} is the form\'s '
                      'own. Set Test Duration changes it.')]
        else:
            unsaid = []
        said = [*([twice] if twice else []), *taken, *told, *idle, *(each.describe() for each in (*left, *assumed)), *_too_many(mixed),
                _to_issue(mixed, step.produced[0])]
        held = step.quality[0]
        step.quality = [{'record': name, 'applied': applied(uncertainty_db=adders.get(name, 0.0))}
                        for name in dict.fromkeys(parts)]
        step.quality[0].update(held)
        step.quality[0]['findings'] = [each.as_dict() for each in (*left, *assumed)]
        step.note = joined(said)
    return _said(views, [*said, *unsaid])


def _levels_laid(name: str, tones: Any, laid: Any) -> tuple[Any, list[SpecifyFinding]]:
    """The sines on a floor of several controls at the levels `tones` has at them, and a finding
    where it has none at one of them: they are written there at the highest it has anywhere."""
    from hertzforge.core.tones import at_each_control

    if laid is None:
        return laid, []
    controls = [str(dof) for dof in laid.response_dof]
    own = [str(dof) for dof in tones.response_dof]
    levels = [np.max(tone.amplitude, axis=0) for tone in tones.tones]
    out = at_each_control(laid, [[float(row[own.index(dof)]) if dof in own else float(row.max())
                                  for dof in controls] for row in levels])
    without = [dof for dof in controls if dof not in own]
    if not without or len(controls) < 2:
        return out, []
    return out, _level_shared(name, [
        (f'{tone.name} at {hertz(tone.frequency[0])}', float(row.max()),
         [AtControl(dof, float(row[own.index(dof)]) if dof in own else 0.0, 1, 1)
          for dof in controls if dof not in own or row[own.index(dof)] < row.max()])
        for tone, row in zip(laid.tones, levels, strict=True)],
        f'{name} is written at {first_few(own, "controls")}, so its highest level is used at '
        f'{first_few(without, "controls")}. To write each control\'s own level, name every control '
        'in Written at DOF of Lift Tones, separated by commas.')


def _phases_laid(name: str, tones: Any, laid: Any) -> tuple[Any, list[SpecifyFinding]]:
    """The sines on a floor of several controls with the phases `tones` states at them, and a
    finding for those it states none for. One that was assumed where the tones were lifted was
    found there and is not found again."""
    if laid is None or len(laid.response_dof) < 2:
        return laid, []
    controls, told = list(laid.response_dof), phases_told(tones)
    held = carried(tones, told, controls)
    out = phased(laid, [None if each is None else each[0] for each in held],
                 # nothing is said of a tone its own sines say nothing of: the finding says it, and
                 # sines laid before phases were read are made again as they were
                 ['' if each is None else each[1] for each in held])
    own = [str(dof) for dof in tones.response_dof]
    why = ('nothing says what its phase between them is' if set(controls) <= set(own) else
           f'{name} is written at {first_few(own, "controls")}, and the floor is at '
           f'{first_few(controls, "controls")}')
    return out, _phase_assumed(name, [
        (f'{tone.name} at {hertz(tone.frequency[0])}', why, None, own)
        for tone, each in zip(laid.tones, held, strict=True) if each is None], controls,
        ' To write the phases of the records, name every control in Written at DOF of Lift Tones, '
        'separated by commas.')


def _mixed_terms(project: Any, params: Mapping[str, Any], parts: Sequence[str]
                 ) -> tuple[dict[str, float], list[str], list[SpecifyFinding]]:
    """The uncertainty to add to the sines and the narrow bands, what is said of it, and what a
    person accepted is left out: a weight between the records the tones were found in, since a
    tone has one level, and an adder on a floor that is shaped already."""
    adders = unspent(project, params, parts)
    if being_replayed() is not None:
        return adders, [], []
    left = []
    if apart := weighed_apart(project, params, parts):
        left.append(cannot_apply(
            project, params, 'weight', apart, 'mixed',
            'A mixed specification', 'its tones have one level each, found already'))
    floor = params['floor']
    if adders.get(floor):
        left.append(cannot_apply(
            project, params, 'uncertainty_db', {floor: adders.pop(floor)}, 'mixed',
            'A mixed specification', 'its floor is laid down as it was shaped'))
    return adders, [f'{value:g} dB of uncertainty added to {name}, as the event states.'
                    for name, value in adders.items()], left


def _with_lifted(project: Any, params: Resolved) -> tuple[Resolved, list[str]]:
    """The params with the sines and the narrow bands Lift Tones took off last in the derivation,
    where the form names neither and nobody cleared them, and what was taken in words."""
    if params['tones'] or params['narrowbands'] or not params['derivation'] \
            or being_replayed() is not None \
            or {'tones', 'narrowbands'} & (params.given - acting.preselected()):
        return params, []
    step = next((each for each in reversed(project[params['derivation']].steps)
                 if each['operation'] == 'project.lift_tones'), None)
    made = [] if step is None else [each['name'] for each in step['produced']
                                    if each['name'] in project]
    found = {'tones': next((name for name in made if projects.kind_of(project[name])
                            == 'sine_sweep_specification'), ''),
             'narrowbands': next((name for name in made if getattr(
                 project[name], 'narrowbands', ())), '')}
    if not any(found.values()):
        return params, []
    return (Resolved({**params, **found}, params.given - set(found)),
            ['Taken as Lift Tones left them: ' + ', '.join(filter(None, found.values())) + '.'])


def margin_on_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.margin_on_tones`: the sines and the narrow bands of a mixed specification raised
    by decibels, the floor left as it is. Sines not named are the specification's own
    (`io.seeds.sines_of`), and the step records which. New objects: what they were made from
    stays."""
    from hertzforge.core.mixed_mode import MixedSpecification

    params = _with_own_sines(project, params)
    floor = project[params['floor']]
    tones = project[params['tones']] if params['tones'] else None
    decibels = params['margin_db']
    if tones is None and not getattr(floor, 'narrowbands', ()):
        raise refused(f'{params["floor"]} has no narrow bands and no sines of its own, and none '
                      'are named: there is nothing to raise')
    if decibels == 0.0:
        raise refused('a margin of 0 dB changes nothing')
    lowered = below_zero(project, params, list(filter(None, (params['floor'], params['tones']))),
                         decibels)
    with step_of(project, 'project.margin_on_tones', params, 'margin_duration',
                 {key: [params[key]] for key in ('floor', 'tones') if params[key]}) as step:
        with core_refusals():
            up = db_ratio(decibels, what='a margin')
            bands = [replace(band, level=band.level * up)
                     for band in getattr(floor, 'narrowbands', ()) or ()]
            raised = None if tones is None else _raised(tones, db_ratio(decibels, 20.0, 'a margin'))
            mixed = MixedSpecification(floor, raised, bands)
        mixed.floor.source = _label_of(floor, tones, None)
        views = _write_mixed(project, 'project.margin_on_tones', params, step, mixed,
                             f'{params["floor"]}, {decibels:+g} dB on Tones')
        step.of[step.produced[0]] = [params['floor']]
        if lowered is not None:
            step.quality.append({'record': params['floor'], 'findings': [lowered.as_dict()]})
        said = [_raised_words(params, tones, raised, floor, bands), *_too_many(mixed),
                _to_issue(mixed, step.produced[0])]
        step.note = joined(said)
    return _said(views, said)


def _with_own_sines(project: Any, params: Any) -> Any:
    """The params with a blank "Its sines" filled in, so that the step says which were raised
    and a replay raises the same. One left blank was not chosen by whoever sent the form."""
    from hertzforge.io.seeds import sines_of

    if params['tones']:
        return params
    with core_refusals():
        own = sines_of(project, params['floor'])
    return Resolved({**params, 'tones': own or ''}, params.given - {'tones'})


def _raised_words(params: Mapping[str, Any], tones: Any, raised: Any, floor: Any,
                  bands: Sequence[Any]) -> str:
    """What a margin raised, each part with its level before and after, and what it did not."""
    decibels = params['margin_db']
    unit, scale = display_units.words_in('acceleration')
    density, per = display_units.words_in(floor.ordinate_dim[0])
    parts = []
    if tones is None:
        parts.append(f'{params["floor"]} has no sines, and none was raised')
    else:
        rows = [f'{row.name or "Tone"} at {hertz(row.frequency)}'
                f'{"" if len(tones.response_dof) < 2 or at == "Every control" else f", {at}"}, '
                f'{scale * row.amplitude:.4g} {unit} to {scale * now.amplitude:.4g} {unit}'
                for (at, row), (_at, now) in
                zip(_by_control(tones), _by_control(raised), strict=True)]
        parts.append(f'the sines of {params["tones"]} ({"; ".join(rows)})')
    if bands:
        rows = [f'{band.name or "Narrowband"} at {hertz(band.center)}, {per * band.level:.4g} {density} to '
                f'{per * now.level:.4g} {density}'
                for band, now in zip(floor.narrowbands, bands, strict=True)]
        parts.append(f'the narrow bands of {params["floor"]} ({"; ".join(rows)})')
    else:
        parts.append(f'{params["floor"]} has no narrow bands')
    return f'{decibels:+g} dB on the tones: {", and ".join(parts)}. The floor is unchanged.'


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
    from hertzforge.core.replication_condition import (
        condition,
        ends_findings,
        level_changes,
        level_findings,
        peak_check,
        unrested,
        valid_segments,
    )

    name = params['source']
    asked = (chosen_records(params['records'], project[name].num_records)
             if params['records'].strip() else None)
    got, records, passed = screened(project, name, asked, named=asked is not None)
    history, records = got.history, list(range(len(records)))
    keep = spans(params['trim'], 'the part kept')
    ends = [float(each) for each in project[name].abscissa[[0, -1]]]
    if past := [each for each in keep if each[1] > ends[1] + 1e-9 or each[0] < ends[0] - 1e-9]:
        raise refused(f'{name} begins at {ends[0]:.6g} s and ends at {ends[1]:.6g} s, and the part '
                      f'to keep, {past[0][0]:.6g} to {past[0][1]:.6g} s, goes past it',
                      detail=of_param('trim'))
    if len(keep) > 1:
        raise bad_request('a reference is one unbroken part of the record: a gap is never '
                          'closed up')
    scale, reason = params['scale'], params['scale_reason'].strip()
    if scale != 1.0 and not reason:
        raise refused('the reference is played at its measured level unless the reason is '
                      f'stated: say why it is scaled by {scale:g}', detail=of_param('scale_reason'))
    left = left_as_measured(project, params, name)
    good = None
    with step_of(project, 'project.replication_reference', params, 'check_issue',
                 {'source': [name]}) as step:
        with core_refusals():
            chosen = _one_of(history, records, 0, history.abscissa.size, name)
            good = _good(history, spans(params['leave_out'], 'a span to leave out'))
            rate, notes = chosen.sample_rate, [f'{each}.' for each in passed]
            wanted: float | None = params['sample_rate'] or None
            if wanted is not None and abs(wanted - rate) <= 1e-9 * rate:
                notes.append(f'The record is at {hertz(rate)} already and was not resampled.')
                wanted = None

            def made_with(taper_s: float, at_rest: bool) -> Any:
                return condition(
                    chosen, trim=keep[0] if keep else None, remove_mean=params['remove_mean'],
                    high_pass=params['high_pass'] or None, low_pass=params['low_pass'] or None,
                    filter_order=params['filter_order'], resample_to=wanted,
                    taper_s=taper_s or None, at_rest=at_rest,
                    scale=None if scale == 1.0 else scale, valid=good)

            taper_s = float(params['taper_s'])
            try:
                if params['at_rest'] and not taper_s:
                    # no taper is stated, so one is taken where the ends need it, and a longer one
                    # where a filter after it moves them again
                    plain = made_with(0.0, False).history
                    if np.any(unrested(plain.ordinate)):
                        length = float(plain.abscissa[-1] - plain.abscissa[0])
                        taper_s, _why = taper_for(length, float(params['high_pass'] or 0.0))
                        while 2.0 * taper_s <= MOST_TAPER * length and np.any(
                                unrested(made_with(taper_s, False).history.ordinate)):
                            taper_s *= 2.0
                        notes.append(f'A taper of {lasting(taper_s)} at each end was taken to put '
                                     'its ends at rest: none was stated.')
                ready = made_with(taper_s, params['at_rest'])
            except ValueError as error:
                if 'never bridged' not in str(error):
                    raise
                runs, masked = valid_segments(chosen, good, 1.0 / rate), got.said(name)
                error = ValueError(f'{masked}, and a gap is never bridged' if masked else error)
                if not runs:
                    raise error from None
                run = max(runs, key=lambda each: each.stop - each.first)
                raise Needs(f'{error}. State a part clear of it under "Part kept". The longest unbroken run is {run.start_s:.6g} to '
                            f'{run.end_s:.6g} s', 'trim') from None
            checked = peak_check(ready.history, **{
                quantity: params[f'most_{quantity}'] or None for quantity in _PEAKS})
            mapped = mapped_from(project, name)
            made = ready.specification(f'replication reference: {mapped}' + ''.join(
                f'; {each.said}' for each in ready.steps) if mapped else '')
        kept = _span_of(chosen, ready.history)
        changes = level_changes(made.response_dof, chosen.ordinate[:, kept], ready.history.ordinate)
        findings = [*left, *(replace(each, record_name=name) for each in checked.findings),
                    *level_findings(changes, name, scale), *ends_findings(made, name)]
        if scale != 1.0:
            findings.insert(0, SpecifyFinding.of(
                'reference_scaled', record_name=name, measured=scale, facts={'why': reason},
                measure='times the measured level', limit=1.0,
                effect=f'The article sees {20.0 * np.log10(scale):+.2f} dB of what was measured. '
                       f'The reason stated: {reason}.'))
        before, after = _kurtosis(np.real(chosen.ordinate[:, kept])), \
            _kurtosis(np.real(ready.history.ordinate))
        span = float(ready.history.abscissa[-1] - ready.history.abscissa[0])
        whole = float(chosen.abscissa[-1] - chosen.abscissa[0])
        if masked := got.said(name):
            notes.append(f'{masked}: the part kept has none of it.')
        notes += [each.said[0].upper() + each.said[1:] + '.' for each in ready.steps]
        if not ready.steps:
            notes.append(f'Nothing was done to it here: it is {mapped}.' if mapped else
                         'Nothing was done to it: it is as measured.')
        if not params['at_rest']:
            notes.append('Its ends were not put at rest: a table that plays it as it is moves by '
                         'the velocity and displacement shown.')
        step.quality.append({
            'record': name, 'share_used': span / whole if whole > 0.0 else 1.0, 'notes': notes,
            'applied': applied(), 'test_seconds': span,
            'part_kept_s': [float(ready.history.abscissa[0]), float(ready.history.abscissa[-1])],
            'of_seconds': whole, 'sample_rate_hz': float(ready.history.sample_rate),
            'filters': {'high_pass_hz': params['high_pass'] or None,
                        'low_pass_hz': params['low_pass'] or None,
                        'order': (params['filter_order']
                                  if params['high_pass'] or params['low_pass'] else None)},
            'taper_s': taper_s, 'scale': scale, 'at_rest': params['at_rest'],
            'conditioning': [{'step': each.name, **each.settings} for each in ready.steps],
            **({'repairs': [{'kind': 'return_to_rest', 'method': next(
                each.settings['method'] for each in ready.steps if each.name == 'at_rest')}]}
               if params['at_rest'] else {}),
            'level_kept': changes, 'peaks': checked.peaks,
            'kurtosis': {'measured': before, 'reference': after},
            'findings': [each.as_dict() for each in findings]})
        step.produced += _added(project, 'project.replication_reference', params,
                                [(made_names.after(name, 'Reference'), made)], lambda added: [[name, *added]])
        step.note = unlisted(project, params['derivation'], [name])
    rows = [v.row('Added', step.produced[0], None, 'info')]
    for each in checked.peaks:
        state = {None: 'info', True: 'pass', False: 'fail'}[each['within']]
        rows.append(v.row(f'Peak {each["quantity"]}, {each["channel"]}', float(each['value']),
                          _PEAKS[each['quantity']], state))
        rows.append(v.row(f'Limit on {each["quantity"]}, {each["channel"]}',
                          'Not given, so not judged', None, 'info') if each['limit'] is None else
                    v.row(f'Limit on {each["quantity"]}, {each["channel"]}',
                          float(each['limit']), _PEAKS[each['quantity']], 'info'))
    for each in changes:
        rows += [v.row(f'{what} about the mean, {each["channel"]}, {said}',
                       each[f'{what.lower()}_{when}'], _PEAKS['acceleration'], 'info')
                 for what in ('Peak', 'Rms')
                 for when, said in (('before', 'as measured'), ('after', 'in the reference'))]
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
        f', the first {len(shown)} of '
        f'{count_of(measured.num_records, "channel")}' if left > 0 else ''),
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
                          'sources', detail=of_param('source'))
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
    these records, or what the evidence gives, 'undecided' where it does not say. The reason
    says whether the rules decided every tone, and which are a person's when they did not."""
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
        return {'value': '', 'reason': 'No tone found: nothing stands over the floor in these '
                                       'records.'}
    parts, reasons, open_ = [], [], []
    for k, (letter, each) in enumerate(zip(worked.letters, worked.candidates, strict=True)):
        word = _suggested(worked, k)
        parts.append(f'{each.frequency:.6g}: {word}')
        if word == UNDECIDED:
            open_.append(hertz(each.frequency))
        reasons.append(joined((f'{letter}, {hertz(each.frequency)}: '
                               + _best(worked, k).evidence.describe(),
                               *_cautions(worked, k))).rstrip('.'))
    said = ('The rules give every tone a class' if not open_ else
            f'The rules do not decide {", ".join(open_)}: a person gives '
            f'{"it its class" if len(open_) == 1 else "each its class"}')
    if apart := disagreeing(worked):
        said += (f'. The tests disagree on {", ".join(map(hertz, apart))}: look at '
                 f'{"it" if len(apart) == 1 else "each"} before confirming')
    return {'value': '; '.join(parts), 'reason': f'{said}. {". ".join(reasons)}.'}


def disagreeing(worked: Worked) -> list[float]:
    """The candidates the rules gave a class with a test that says another, by frequency."""
    return [each.frequency for k, each in enumerate(worked.candidates)
            if _suggested(worked, k) != UNDECIDED and any(
                len(tone.evidence.tests) > 1 and not tone.evidence.agree
                for tone in (worked.raw[r].tones[i] for r, i in each.members))]


def suggest_follow(project: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_tone_follow`: whether a tone is worth following through its record, which
    one whose frequency moves is."""
    params = {**_form(project, 'project.find_tones', given), 'classes': '', 'follow': False}
    worked = _work(project, params)
    moving = [each.frequency for each in worked.candidates if any(
        moves(worked.raw[r].tones[i].evidence) for r, i in each.members)]
    if not moving:
        return {'value': False, 'reason': 'No tone in these records moves in frequency.'}
    return {'value': True, 'reason': (
        f'{", ".join(map(hertz, moving))} {"is" if len(moving) == 1 else "are"} steady in amplitude '
        'and wider than one line: a sine whose frequency moves. Following it reads the range it '
        'covers and the highest level it reached.')}


def undecided_tones(classes: str) -> list[str]:
    """The frequencies, in words, that a text of classes leaves without one."""
    return [hertz(at) for at, word in class_entries(classes) if word == UNDECIDED]


def taper_for(length: float, corner: float) -> tuple[float, str]:
    """How long a taper at each end brings `length` seconds to rest, and why: `TAPER_PERIODS` of
    the high-pass `corner` it is run through, or `TAPER_SHARE` of it with none (0)."""
    wanted, why = TAPER_SHARE * length, f'{100 * TAPER_SHARE:g} % of the {lasting(length)} kept'
    if corner:
        wanted, why = TAPER_PERIODS / corner, (f'{TAPER_PERIODS:g} periods of the {hertz(corner)} '
                                               'high-pass, whose filter rings that long')
    value = min(wanted, MOST_TAPER * length)
    if value < wanted:
        why += (f' is {lasting(wanted)}; held to {100 * MOST_TAPER:g} % of the {lasting(length)} '
                'kept, which may not bring the ends to rest')
    return float(f'{value:.4g}'), why


def suggest_taper(project: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_taper`: how long a taper lets the record end at rest."""
    from hertzforge.core.replication_condition import ENDS_AT_REST, unrested

    params = _form(project, 'project.replication_reference', given)
    if params['source'] not in project:
        raise refused(f'the project has no object {params["source"]!r}')
    asked = (chosen_records(params['records'], project[params['source']].num_records)
             if params['records'].strip() else None)
    got, _records, _passed = screened(project, params['source'], asked, named=asked is not None)
    history = got.history
    keep = spans(params['trim'], 'the part kept')
    clock = np.asarray(history.abscissa)
    low, high = keep[0] if keep else (clock[0], clock[-1])
    rows = np.real(history.ordinate[:, (clock >= low) & (clock <= high)])
    if rows.shape[1] < 4:
        raise refused('the part kept holds too few samples to taper')
    if not np.isfinite(rows).all():
        raise refused(f'{got.said(params["source"]) or "Samples are missing"}, and a gap is never '
                      'bridged: state a part clear of it under "Part kept" first',
                      detail=of_param('trim'))
    length = (rows.shape[1] - 1) / history.sample_rate
    corner = float(params['high_pass'] or 0.0)
    if not corner and not np.any(unrested(rows)):
        return {'value': 0.0, 'reason': 'Every channel already starts and ends within '
                                        f'{ENDS_AT_REST:g} of its peak from zero.'}
    value, why = taper_for(length, corner)
    return {'value': value, 'reason': f'{why}. This project\'s own rule.'}


#: the requests that suggest a value for a field, answered with the value and the reason
SUGGESTIONS: dict[str, Callable[[Any, Mapping[str, Any]], dict[str, Any]]] = {
    'project.suggest_tone_band': suggest_band,
    'project.suggest_tone_classes': suggest_classes,
    'project.suggest_tone_follow': suggest_follow,
    'project.suggest_taper': suggest_taper,
}


def suggestion(state: Any, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """The answer to one of `SUGGESTIONS`: `{'value', 'reason'}`."""
    if state is None:
        raise refused(f'{method} needs an open project')
    return SUGGESTIONS[method](state.project, params or {})


#: what a sine specification of several channels says of their relation, and does not
IN_PHASE = ('A tone for several controls has its own level at each. Its phase between controls is '
            f'the records\' own where they agree within {PHASE_SPREAD:g}°, and is written with the '
            'tone. Otherwise the tone is written in phase, and a finding says that this was '
            'assumed. In phase depends on the axis directions chosen.')

OPERATIONS = all_whole((
    Operation(
        id='project.find_tones', title='Find Tones', workspace='specify',
        summary='Lines that stand over the broadband floor of an event\'s records, each with what '
                'tells a sine from a narrow band of random: its width, its kurtosis and how its '
                'level spreads. The same tone is matched over the records. Past a filter\'s '
                'roll-off nothing is judged; a structure that rolls off like a filter needs its '
                'band stated. A tone left without a class is given the one all its tests agree on, '
                'as an assumption the step states. Give the others, or any to be taken otherwise, '
                'a class: sine, narrowband, not a tone or separate sines. '
                'A specification is not issued while one is undecided.',
        params=(*FINDER, INSIDE), outputs=('spectrum', 'table', 'reading'),
        run=find_event_tones, previews=True),
    Operation(
        id='project.lift_tones', title='Lift Tones', workspace='specify',
        summary='Take the tones off each record\'s spectrum, each by its class: the one given, or '
                'the one all its tests agree on. The floors '
                'left are combined and shaped as any random spectra; the sines and narrow bands '
                'are kept for the mixed specification. Name several controls in Written at DOF, '
                f'separated by commas, to write the tones at each, at its own level there. {IN_PHASE} {ACCURACY}',
        params=(*FINDER, Param('dof', 'Written at DOF, or several ("1Z+, 2Z+"; blank: the source\'s)', 'string', default='', offers='source.dofs'),
                Param('level_at', 'Level at each control', 'enum', default=OWN_LEVEL, options=(
                    Option(OWN_LEVEL, 'Its own, over the records there'),
                    Option(ONE_LEVEL, 'One at every control, over all the records'))), INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=lift_event_tones, previews=True),
    Operation(
        id='project.mixed_specification', title='Add Tones to Floor', workspace='specify',
        summary='A sine-on-random or random-on-random specification: the shaped floor with the '
                'tones taken off it laid back at their levels. A tone that moved is swept over '
                'its range; a range no wider than the one stated is a fixed tone in its middle. '
                + IN_PHASE,
        params=(Param('floor', 'Shaped floor', 'enum', options_from='objects:specification'),
                Param('tones', 'Sines (blank: those lifted last)', 'enum', default='',
                      options_from='objects:sine_sweep_specification'),
                Param('narrowbands', 'Narrow bands of', 'enum', default='',
                      options_from='objects:specification'),
                Param('seconds', 'Test time', 'number', default=60.0, unit='s', min=0.001,
                      step=10.0),
                Param('sweep', 'Sweep', 'enum', default='linear',
                      options=(Option('linear', 'Linear'), Option('log', 'Logarithmic'))),
                Param('sweep_seconds', 'One pass (0: the test time)', 'number', default=0.0,
                      unit='s', min=0.0, step=10.0),
                Param('fixed_hz', 'Fixed when it moves no more than', 'number', default=FIXED_HZ,
                      unit='Hz', min=0.0, step=0.5),
                Param('exclusion', 'Left out of the floor beside a tone', 'number',
                      default=EXCLUSION, unit='Hz', min=0.0, step=0.5),
                Param('tolerance_db', 'Tolerance on each sine, either way (0: none stated)',
                      'number', default=0.0, unit='dB', min=0.0, max=20.0, step=0.5), INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=mixed_specification, previews=True),
    Operation(
        id='project.margin_on_tones', title='Margin on Tones', workspace='specify',
        summary='Raise the sines and narrow bands of a mixed specification by decibels, as a step '
                'of its own. The floor stays; its margin is added where it is derived or scaled. '
                'New objects are made.',
        params=(Param('floor', 'Mixed specification', 'enum',
                      options_from='objects:specification'),
                Param('tones', 'Its sines (blank: its own)', 'enum', default='',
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
        params=(SOURCE, RECORDS, Param('trim', 'Part kept, s ("2-9.5"; blank: all)', 'string', default=''),
                LEAVE_OUT, Param('remove_mean', 'Remove the mean', 'boolean', default=False),
                Param('taper_s', 'Taper at each end (0: what rest needs)', 'number', default=0.0, unit='s', min=0.0,
                      step=0.1, suggest='project.suggest_taper'),
                Param('high_pass', 'High-pass (0: none)', 'number', default=0.0, unit='Hz',
                      min=0.0, step=1.0),
                Param('low_pass', 'Low-pass (0: none)', 'number', default=0.0, unit='Hz',
                      min=0.0, step=100.0),
                Param('filter_order', 'Filter order', 'integer', default=4, min=1, max=12,
                      step=1),
                Param('sample_rate', 'Controller\'s sample rate (0: the record\'s)', 'number',
                      default=0.0, unit='Hz', min=0.0, step=1024.0),
                Param('at_rest', 'Put both ends at rest', 'boolean', default=True),
                Param('scale', 'Scale', 'number', default=1.0, min=0.001, max=1000.0, step=0.1),
                Param('scale_reason', 'Reason for a scale', 'string', default='',
                      required_when='the scale is not 1'),
                Param('most_acceleration', 'Station\'s acceleration (0: not judged)', 'number',
                      default=0.0, min=0.0, unit='m/s²', quantity='acceleration'),
                Param('most_velocity', 'Station\'s velocity (0: not judged)', 'number',
                      default=0.0, min=0.0, unit='m/s', quantity='velocity'),
                Param('most_displacement', 'Station\'s displacement, one way (0: not judged)',
                      'number', default=0.0, min=0.0, unit='m', quantity='length'), INSIDE),
        outputs=('spectrum', 'reading'), run=replication_reference, previews=True),
))
