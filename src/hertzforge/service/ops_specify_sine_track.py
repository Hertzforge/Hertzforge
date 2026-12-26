"""Measured sine sweeps in the Specify workspace, read through a tracking filter to amplitudes
against frequency (`core.sine_tracking`), so that a swept sine event starts from its records.

A record does not say what sweep it holds: a person states its ends, its rate and its way. Where the
sweep begins is found by matched filter, or stated. How much of the record follows the sweep is
kept with the level, since a filter reads something whatever the record holds."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import sine_environment as sn
from hertzforge.core.data import TimeHistory
from hertzforge.core.progress import Ticker
from hertzforge.core.ranges import as_shown, digits, hertz
from hertzforge.core.screen_record import Samples, samples_of
from hertzforge.core.screening import told_apart
from hertzforge.core.sine import SineLevel
from hertzforge.core.sine_tracking import (
    BLOCK,
    MOST_LEFT_OUT,
    OTHER_SWEEP,
    SineTracking,
    SweepStart,
    sweep_starts,
    track_sine,
)
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.time_mask import runs_of
from hertzforge.core.wording import count_of, joined

from . import op_progress
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .made_names import after
from .ops_environment import INSIDE, step_of
from .ops_generate import FREQUENCY
from .ops_sine_shock import PROPORTIONAL, _positive
from .ops_specify_sine import _UNIT, LEVEL, RATE, _rate, _said_level, preview_reads
from .parsing import in_order
from .protocol import bad_request, core_refusals, of_param, refused
from .screened_samples import little_of
from .sine_answers import TRACK_OP, carried
from .step_facts import ENDS_HELD
from .whole_steps import all_whole

SOURCE = Param('source', 'Record of the sweep', 'enum', options_from='objects:time_history')
MORE = Param('more', 'With', 'string', default='', multiline=True)
CHANNEL = Param('channel', 'Channel, blank for the only one', 'string', default='')
_STATED = 'no earlier step of the derivation says it'
LOW = Param('low_hz', 'Sweep between', 'number', default=0.0, unit='Hz', min=0.0, step=1.0,
            required_when=_STATED)
HIGH = Param('high_hz', 'And', 'number', default=0.0, unit='Hz', min=0.0, step=10.0,
             required_when=_STATED)
WAY = Param('direction', 'Sweep', 'enum', default='up', options=(
    Option('up', 'Up'), Option('down', 'Down')))
ONSET = Param('onset_s', 'Begins at, 0 to find it', 'number', default=0.0, unit='s', min=0.0,
              step=1.0)
FIXED = Param('fixed', 'Fixed band, 0 for the proportional one', 'number', default=0.0, min=0.0,
              step=0.5, unit='Hz')
BAND = Param('proportional', 'Tracking filter, band as a share of the frequency', 'number',
             default=PROPORTIONAL.default, min=1.0, max=199.0, step=5.0, unit='%')

#: under this share of a record's power in the tone, the record may not hold the sweep stated: this
#: project's own. A record of the sweep alone has all of it there
FOLLOWED = 0.5
#: a sweep under the noise is looked for in this many parts of the band, and is there where what
#: follows its phase is this many times what would of noise alone. This project's own
PARTS, OVER_NOISE = 8, 4.0
#: how much nearer than this ratio the first and the last line read are to the ends stated, for the
#: level to be carried to them: a filter reads its first line a cycle or more into the sweep. This
#: project's own
TO_THE_END = 1.05
WAYS = ('up', 'down')


def _names(project: Any, params: Mapping[str, Any]) -> list[str]:
    names = [params['source'], *filter(None, map(str.strip, params['more'].split('\n')))]
    for name in names:
        if not isinstance(project.get(name), TimeHistory):
            raise refused(f'{name!r} is not a time history in the project')
    if len(set(names)) < len(names):
        raise refused('a record is named twice')
    return names


def _rows(history: TimeHistory, name: str, channel: str) -> tuple[list[int], str]:
    """The records of the one channel read, and its DOF."""
    dofs = [str(each) for each in history.response_dof]
    there = list(dict.fromkeys(dofs))
    if channel and channel not in there:
        raise refused(f'{name} has no channel {channel}; it has {first_few(there)}')
    if not channel and len(there) > 1:
        raise refused(f'{name} has {count_of(len(there), "channel")}, {first_few(there)}, and a '
                      'swept sine specification here is for one control per axis. Name one under '
                      f'"{CHANNEL.label.split(",")[0]}", and derive each of the others that is a '
                      'control as an event of its own', detail=of_param('channel'))
    dof = channel or there[0]
    rows = [k for k, each in enumerate(dofs) if each == dof]
    with core_refusals():
        told_apart(history, rows, name)
    other = next((str(history.ordinate_dim[k]) for k in rows
                  if history.ordinate_dim[k] != 'acceleration'), None)
    if other is not None:
        raise refused(f'{name}, {dof} is {other or "without a unit"}; a swept sine starts from '
                      'accelerations in declared units')
    return rows, dof


def _read(history: TimeHistory, rows: list[int], name: str, dof: str) -> Samples:
    """The samples of the records as Screen Data left them; refused where it left one out, and
    where samples are missing that nothing has masked."""
    with core_refusals():
        got = samples_of(history, rows)
    why = got.whole or next(iter(got.out.values()), '')
    if why:
        raise refused(f'Screen Data left {name}, {dof} out: {why}. Track another record, or keep '
                      'it there')
    lost = sum(int(np.count_nonzero(~np.isfinite(got.history.ordinate[k, at:at + BLOCK])))
               for k in range(len(rows)) for at in range(0, got.history.ordinate.shape[1], BLOCK))
    if lost > round(sum(got.seconds) * history.sample_rate):
        raise refused(f'{name}, {dof} has missing samples, and a tracking filter cannot read past '
                      'them. Screen the record first, which masks them, use a part of it without '
                      'them, or repair it')
    return got


def _powers(history: TimeHistory, row: int, level: Any) -> tuple[np.ndarray, ...]:
    """Between each two lines of a level, in the order they were read: the energy of the record,
    that of the tone read, and the frequency at both ends. Samples left out, and stretches beside a
    line left out, count in neither."""
    order = np.argsort(np.asarray(level.seconds, dtype=float), kind='stable')
    f = np.asarray(level.abscissa, dtype=float)[order]
    peak = np.abs(np.atleast_2d(level.ordinate)[0])[order]
    reads = np.round(np.asarray(level.seconds, dtype=float)[order]
                     * history.sample_rate).astype(np.int64)
    energy, held, total, count = np.zeros(reads.size), np.zeros(reads.size), 0.0, 0
    for lo in range(int(reads[0]), int(reads[-1]) + 1, BLOCK):
        hi = min(lo + BLOCK, int(reads[-1]) + 1)
        x = np.asarray(history.ordinate[row, lo:hi], dtype=float)
        good = np.isfinite(x)
        square, many = np.cumsum(np.where(good, x, 0.0) ** 2), np.cumsum(good)
        a, b = np.searchsorted(reads, (lo, hi))
        energy[a:b], held[a:b] = total + square[reads[a:b] - lo], count + many[reads[a:b] - lo]
        total, count = total + float(square[-1]), count + int(many[-1])
    whole, tone = np.diff(energy), (peak[:-1] ** 2 + peak[1:] ** 2) / 4.0 * np.diff(held)
    known = np.isfinite(tone)
    return np.where(known, whole, 0.0), np.where(known, tone, 0.0), f[:-1], f[1:]


def _unswept(powers: tuple[np.ndarray, ...]) -> list[tuple[float, float]]:
    """The bands at either end of a level, in Hz, where less than `FOLLOWED` of the power is in
    the sweep, from the end inward for as long as it is; not those of one stretch alone."""
    whole, tone, start, stop = powers
    under = (tone < FOLLOWED * whole) | (whole == 0.0)
    out = []
    for flags, first, last in ((under[::-1], stop[::-1], start[::-1]), (under, start, stop)):
        run = flags.size if flags.all() else int(np.argmin(flags))
        if 1 < run < flags.size:
            out.append((min(float(first[0]), float(last[run - 1])),
                        max(float(first[0]), float(last[run - 1]))))
    return sorted(out)


def _under_noise(one: TimeHistory, tone: Any, onset: float, level: SineLevel,
                 bands: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Those of the bands of `_unswept` the sweep does run over, under the noise: the record there,
    followed at the sweep's own phase, holds more than noise alone would. Read over the half of
    each band further from the rest, straight from the samples, since a filter rings on past a
    sweep that stopped."""
    f, seconds = np.asarray(level.abscissa, float), np.asarray(level.seconds, float)
    x, rate, out = np.asarray(one.ordinate[0], float), one.sample_rate, []
    for low, high in bands:
        middle = float(np.sqrt(low * high))
        inside = (f >= middle) & (f <= high) if high >= 0.99 * f.max() else (f <= middle) & (
            f >= low)
        if np.count_nonzero(inside) < 2:
            continue
        first, last = (round(float(at) * rate) for at in (seconds[inside].min(),
                                                          seconds[inside].max()))
        in_step, alone = 0.0, 0.0
        for at in np.array_split(np.arange(first, min(last + 1, x.size)), PARTS):
            at = at[np.isfinite(x[at])]
            if not at.size:
                continue
            turned = np.exp(-1j * tone.phase_at(at / rate - onset))
            in_step += 2.0 * abs(np.dot(x[at], turned)) ** 2 / at.size
            alone += 2.0 * float(np.dot(x[at], x[at])) / at.size
        if in_step > OVER_NOISE * alone:
            out.append((low, high))
    return out


def _to_the_ends(level: SineLevel, band: tuple[float, float], rate: float, law: str,
                 past: Sequence[tuple[float, float]]) -> tuple[SineLevel, list[dict[str, Any]]]:
    """A tracked level carried to the ends stated of its sweep, at the level of the first and the
    last line read, and what was carried. An end further off, or one the sweep does not reach
    (`past`), stays where it was read."""
    f = np.asarray(level.abscissa, dtype=float)
    rows, seconds = np.atleast_2d(level.ordinate), np.asarray(level.seconds, dtype=float)
    up, held, moved = bool(f[-1] >= f[0]), [], False
    for end, name, at in ((band[0], 'first', 0 if up else -1), (band[1], 'last', -1 if up else 0)):
        near = float(f[at])
        apart = max(near / end, end / near)
        reached = not any(low <= near * (1 + 1e-9) and near <= high * (1 + 1e-9)
                          for low, high in past)
        if not 1.0 + 1e-9 < apart < TO_THE_END or not reached or (near < end) != (name == 'last') \
                or not np.isfinite(rows[:, at]).any():
            continue
        if as_shown(near, end) == end:
            # the end stated is the line read, to the figures either is shown to
            f, moved = np.where(np.arange(f.size) == at % f.size, end, f), True
            continue
        lasts = sn.sweep_seconds((min(near, end), max(near, end)), rate, law)
        first = at == 0
        where = 0 if first else f.size
        f = np.insert(f, where, end)
        rows = np.insert(rows, where, rows[:, at], axis=1)
        seconds = np.insert(seconds, where, seconds[at] + (-lasts if first else lasts))
        held.append({'end': name, 'level_from_hz': near, 'to_hz': float(end),
                     'octaves': float(np.log2(apart))})
    if not held and not moved:
        return level, []
    return SineLevel(f, rows, response_dof=list(level.response_dof),
                     ordinate_dim=list(level.ordinate_dim), comment=list(level.comment),
                     seconds=seconds), held


def _others(record: np.ndarray, dt: float, tones: Mapping[str, Any], way: str, read: SweepStart,
            ticker: Ticker) -> list[tuple[str, float]]:
    """(way, start) of each other sweep of the ends and the rate stated that the record holds,
    either way, clear of the one read by half a sweep at the least."""
    lasts = tones[way].duration()
    if max(read.onset, record.size * dt - read.onset - lasts) < lasts / 2.0:
        return []
    least = max(OTHER_SWEEP[0] * read.explained, OTHER_SWEEP[1])
    found = [(each.explained, word, each.onset) for word, tone in tones.items()
             for each in sweep_starts(record, dt, tone, past_ends=True, ticker=ticker)
             if each.explained >= least and abs(each.onset - read.onset) >= lasts / 2.0]
    out: list[tuple[str, float]] = []
    for _share, word, at in sorted(found, reverse=True):
        if all(abs(at - other) >= lasts / 2.0 for _word, other in out):
            out.append((word, at))
    return sorted(out, key=lambda each: each[1])


def track_sweep(project: Any, params: Resolved) -> list[dict]:
    """`project.track_sweep`: the peak acceleration of a measured sine sweep against its frequency,
    read through a tracking filter, for each record named."""
    names = _names(project, params)
    params, taken = carried(project, params, TRACK_OP, (
        CHANNEL, LOW, HIGH, RATE, WAY, ONSET, BAND, FIXED))
    if not (params['low_hz'] and params['high_hz']):
        raise refused('a record does not say what sweep it holds: type its two frequencies under '
                      f'"{LOW.label}" and its rate',
                      detail=of_param(LOW.name if not params['low_hz'] else HIGH.name))
    in_order(params['low_hz'], params['high_hz'], LOW.label, HIGH.label)
    rate, law = _rate(params['rate'])
    if params['fixed'] and params['proportional'] != BAND.default:
        raise bad_request(f'"{BAND.label}" and "{FIXED.label.split(",")[0]}" are both set, and a '
                          'filter has one; clear one')
    with core_refusals():
        setting = SineTracking(fixed=params['fixed']) if params['fixed'] else \
            SineTracking(proportional=params['proportional'] / 100.0)
    band = (params['low_hz'], params['high_hz'])
    lasts = sn.sweep_seconds(band, rate, law)
    curves, rows, made, found, notes, low = [], [], [], [], [], 1.0
    ticker = op_progress.ticker(0)
    with step_of(project, TRACK_OP, params, 'reduce',
                 {'source': names[:1], 'more': names[1:]}) as step:
        step.chosen = taken.chosen
        for name in names:
            history = project[name]
            picked, dof = _rows(history, name, params['channel'].strip())
            got = _read(history, picked, name, dof)
            put, levels, powers, noisy = [], [], [], []
            with core_refusals():
                specs = {word: sn.sweep(sn.Profile(np.array(band), np.ones(2)), [dof], rate,
                                        law=law, descending=word == 'down') for word in WAYS}
                tones = {word: each.tones[0] for word, each in specs.items()}
                for k in range(len(picked)):
                    one, onset = _one(got.history, k), params['onset_s']
                    if not onset:
                        x, dt = one.ordinate[0], 1.0 / one.sample_rate
                        read = sweep_starts(x, dt, tones[params['direction']], ticker=ticker)[0]
                        onset = read.onset
                        others = _others(x, dt, tones, params['direction'], read, ticker)
                        if others:
                            put.append(_several(name, dof, onset, params['direction'], others))
                    levels.append(track_sine(one, specs[params['direction']], setting,
                                             channels=[dof], onset=onset, skip_gaps=True,
                                             ticker=ticker)[0])
                    powers.append(_powers(one, 0, levels[-1]))
                    noisy.append(_under_noise(one, tones[params['direction']], onset, levels[-1],
                                              _unswept(powers[-1])))
            level = levels[0] if len(levels) == 1 else _together(levels, name)
            f, amplitude = np.asarray(level.abscissa, float), np.abs(np.atleast_2d(level.ordinate))
            seconds, known = np.asarray(level.seconds, float), np.isfinite(amplitude).any(axis=0)
            if not known.any():
                raise refused(f'{got.said(name)}, and no line of the sweep in {name}, {dof} is '
                              'clear of it')
            whole = float(sum(each[0].sum() for each in powers))
            share = min(float(sum(each[1].sum() for each in powers)) / whole, 1.0) if whole else 0.0
            covers = [float(f[known].min()), float(f[known].max())]
            lost = _missing(f, amplitude)
            quiet = sorted({ends for each in noisy for ends in each})
            past = sorted({ends for each in powers for ends in _unswept(each)} - set(quiet))
            level, held = _to_the_ends(level, band, rate, law, past)
            if held:
                notes.append(f'{name}: the levels begin at ' + ' and end at '.join(
                    hertz(each) for each in covers) + ', the first and the last line read. The '
                    'sweep\'s own ends are kept, at the level of the line beside each.')
            added = project._derive(name, level, after(name, 'Swept Sine'), recipe=('track_sweep', {
                'rate': rate, 'law': law, 'direction': params['direction'], 'band_hz': list(band)}))
            step.produced.append(added)
            step.of[added] = [name]
            made.append(added)
            masked = got.said(name)
            if masked:
                notes.append(f'{masked}: read as nothing, and a line with more than '
                             f'{100.0 * MOST_LEFT_OUT:g} % of the filter\'s weight there is left '
                             'out.')
            step.quality.append({'record': name, 'tracked_sweep': {
                'channel': dof, 'records': len(picked), 'rate': rate, 'unit': _UNIT[law],
                'law': law, 'direction': params['direction'], 'band_hz': list(band),
                'read_from_s': float(seconds.min()), 'read_to_s': float(seconds.max()),
                'covers_hz': covers, 'reading': setting.describe(),
                'power_in_the_sweep': share, 'largest_peak': float(np.nanmax(amplitude))},
                **({ENDS_HELD: held} if held else {})})
            if share < FOLLOWED:
                put.append(SpecifyFinding.of(
                    'sweep_not_followed', record_name=name, channel_name=dof,
                    measured=100.0 * share, unit='%', measure='of the power is in the sweep',
                    limit=100.0 * FOLLOWED,
                    effect='The rest is noise, harmonics or another sweep. Check the ends, the '
                           'rate, the way and where it begins; a wrong one reads low.'))
            else:
                put += [SpecifyFinding.of(
                    'sweep_under_noise', record_name=name, channel_name=dof, bands=((a, b),),
                    facts={'band_hz': [a, b], 'least_share': FOLLOWED},
                    effect=f'From {hertz(a, b)} the sweep runs, and less than '
                           f'{100.0 * FOLLOWED:g} % of the power is in it: the rest is noise, '
                           'which the levels read there have some of and so read high. Use '
                           'a narrower filter, or a record of a louder sweep.')
                    for a, b in quiet]
                put += [SpecifyFinding.of(
                    'sweep_past_its_end', record_name=name, channel_name=dof, bands=((a, b),),
                    facts={'band_hz': [a, b], 'least_share': FOLLOWED},
                    effect=f'From {hertz(a, b)} less than {100.0 * FOLLOWED:g} % of the '
                           'power is in the sweep: it runs over less than the band stated, or '
                           'noise covers it there. The levels read there are not the sweep\'s; '
                           f'type the ends it has under "{LOW.label}" and "{HIGH.label}".')
                    for a, b in past]
            if lost:
                put.append(SpecifyFinding.of(
                    'masked_not_read', record_name=name, channel_name=dof, bands=tuple(lost),
                    facts={'missing_hz': lost},
                    effect='No level is read over ' + ', '.join(
                        hertz(a, b) for a, b in lost) + ', where the sweep passed '
                        'while the record was masked. Read it from another record of the sweep.'))
            first, last = (round(float(at) * history.sample_rate)
                           for at in (seconds.min(), seconds.max()))
            put += little_of(project, name, picked, 'The level', 'the sweep', (first, last + 1),
                             dof=dof)
            if put:
                step.quality[-1]['findings'] = [each.as_dict() for each in put]
                found += [each.describe() for each in put]
            short = covers[0] > 1.05 * band[0] or covers[1] < band[1] / 1.05
            rows.append([added, hertz(covers[0], covers[1])
                         + (', short of the sweep' if short else ''), f'{seconds.min():.4g}',
                         f'{100.0 * share:.4g}', _said_level('acceleration',
                                                             float(np.nanmax(amplitude)))])
            low = min(low, share)
            curves += [_positive(added if len(amplitude) == 1 else f'{added}, record {k}',
                                 'measured', f, row) for k, row in enumerate(amplitude, 1)]
        step.note = joined((
            (f'{hertz(band[0], band[1])}, {params["direction"]}, at {rate:g} {_UNIT[law]}, '
             f'{setting.describe()}.'), *notes, taken.note()))
    return [v.spectrum(f'Swept sine in {", ".join(names)}', FREQUENCY, LEVEL, curves,
                       link='frequency'),
            v.table('Levels tracked', ('Added', 'Read over', 'Sweep read from [s]',
                                       'Power in the sweep [%]', 'Largest peak'), rows),
            v.reading('Tracked sweep', [
                v.row('Least power in the sweep', 100.0 * low, '%',
                      'warn' if low < FOLLOWED else 'pass'), v.row('Time of the sweep', lasts, 's', 'info'),
                v.row('Read as', setting.describe(), None, 'info'), *v.notes(found, 'warn'), *v.notes(notes)]),
            *taken.views()]


def _several(name: str, dof: str, onset: float, way: str,
             others: list[tuple[str, float]]) -> SpecifyFinding:
    said = ', '.join(f'one {word} from {digits(at)} s' for word, at in others)
    return SpecifyFinding.of(
        'several_sweeps', record_name=name, channel_name=dof,
        facts={'read': [way, onset], 'others': [list(each) for each in others]},
        effect=f'It also holds {said}. The one {way} from {digits(onset)} s was read, which has the '
               'most of the sweep stated in it, and it is not always the loudest at every '
               f'frequency. Type where another begins under "{ONSET.label.split(",")[0]}", and '
               'track the record again for each that counts.')


def _missing(f: np.ndarray, amplitude: np.ndarray) -> list[tuple[float, float]]:
    """The bands without a level in any record of a channel, in Hz, out to the lines beside them."""
    return [(float(f[max(a - 1, 0)]), float(f[min(b, f.size - 1)]))
            for a, b in runs_of(~np.isfinite(amplitude).all(axis=0))]


def _one(history: TimeHistory, row: int) -> TimeHistory:
    """One record of a time history by itself."""
    import copy

    one = copy.copy(history)
    one.ordinate = np.asarray(history.ordinate, dtype=float)[row:row + 1]
    for name in ('response_dof', 'ordinate_dim', 'comment'):
        setattr(one, name, list(getattr(history, name))[row:row + 1])
    return one


def _together(levels: list[Any], name: str) -> Any:
    """The levels of several records of one channel as one object, on the lines of the first."""
    f = np.asarray(levels[0].abscissa, dtype=float)
    low = max(float(np.min(each.abscissa)) for each in levels)
    high = min(float(np.max(each.abscissa)) for each in levels)
    keep = (f >= low * (1 - 1e-9)) & (f <= high * (1 + 1e-9))
    if keep.sum() < 2:
        raise refused(f'the records of {name} hold different parts of the sweep')
    # a line left out of one is left out of it alone, and none is read across it
    rows = [sn.between(f[keep], np.asarray(each.abscissa, float),
                       np.maximum(np.abs(np.atleast_2d(each.ordinate)[0]), 1e-300))
            for each in levels]
    return SineLevel(f[keep], np.array(rows),
                     response_dof=[levels[0].response_dof[0]] * len(rows),
                     ordinate_dim=['acceleration'] * len(rows),
                     comment=[each.comment[0] for each in levels],
                     seconds=np.asarray(levels[0].seconds, float)[keep])


OPERATIONS = all_whole((Operation(
    id=TRACK_OP, title='Track Sine Sweep', workspace='specify',
    summary='The peak acceleration of a measured sine sweep against its frequency, read through a '
            'tracking filter, from each record named. The ends, the rate and the way of the sweep '
            'are stated; where it begins is found, or stated too.',
    params=(SOURCE, MORE, CHANNEL, LOW, HIGH, RATE, WAY, ONSET, BAND, FIXED, INSIDE),
    outputs=('spectrum', 'table', 'reading'), run=track_sweep, previews=True,
    preview_reads=preview_reads),))
