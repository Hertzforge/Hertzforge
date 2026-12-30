"""What Screen Data found of a record, as a specification sheet says it.

A finding about the quality of a record (`core.specify_findings.OF_THE_DATA`) is a caution: the
best estimate the record supports is still derived from it, and the sheet and the report say what
it rests on, whether or not somebody accepted the finding. `cautioned` gives a finding its
sentence, as `details['sheet']` (`core.assumptions`), from the numbers it was found with.

A sentence names the record it is of and starts the same way for every record, so that the lines of
several records that differ in a figure alone are printed as one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from .ranges import digits, hertz
from .specify_findings import NAMED, OF_THE_DATA, SpecifyFinding
from .wording import count_of, counted, few_said

#: how the sentence of a high kurtosis ends, and how it does of a record that is played as it was
FEWER_PEAKS = 'A Gaussian test at the level derived has fewer high peaks than the record.'
PEAKS_PLAYED = 'The record is played as it was measured, so its high peaks are in the test.'
#: what becomes of the frames a finding's own default leaves out
FRAMES_OUT = 'The frames with them were left out.'


def _figure(value: Any) -> str:
    """A size to three figures: a sheet is read, and the finding has the rest."""
    return digits(float(f'{float(value):.3g}'))


def _out(finding: SpecifyFinding, otherwise: str = FRAMES_OUT) -> str:
    """What the default took out: the channel, else what `otherwise` says."""
    return 'The channel was left out.' if finding.default_action == 'reject_channel' else otherwise


def _spike(f: SpecifyFinding, of: str) -> str:
    count = int(f.details.get('spikes') or f.times_found)
    size = f'{_figure(f.measured)} times the scatter around {"it" if count == 1 else "them"}'
    return (f'{of} has {count_of(count, "spike")}, '
            f'{size if count == 1 else f"the largest {size}"}. '
            + ('It was not taken out, so if it is' if count == 1 else
               'They were not taken out, so if they are')
            + ' false the level reads high.')


def _unsteady(f: SpecifyFinding, of: str) -> str:
    change = f.details.get('change_db')
    return (f'{of} does not hold a steady level'
            + ('' if change is None else
               f': it changes by {change:+.1f} dB from the first third of the record to the last')
            + '. A level averaged over the whole of it is under its loudest part.')


def _kurtosis(f: SpecifyFinding, of: str) -> str:
    return (f'{of} has a kurtosis of {_figure(f.measured)} in its highest frame, where Gaussian '
            f'data has 3. {FEWER_PEAKS}')


def _outlier(f: SpecifyFinding, of: str) -> str:
    size = float(f.measured or 0.0)
    return (f'{of} reads {abs(size):.1f} dB {"over" if size > 0.0 else "under"} the median of the '
            'channels of its quantity, as one with a failed sensor or a wrong sensitivity would. '
            'It was used as it is.')


def _of_scatter(what: str) -> Callable[[SpecifyFinding, str], str]:
    def said(f: SpecifyFinding, of: str) -> str:
        return (f'{of} has {what} of {_figure(f.measured)} times the standard deviation of the '
                'rest of it, which was not taken out. The lowest lines read high for it.')
    return said


def _clipped(f: SpecifyFinding, of: str) -> str:
    samples = f.details.get('samples')
    count = 'clips' if samples is None else f'clips at {counted(int(samples), "sample")}'
    return f'{of} {count}. ' + _out(f, 'The frames with them were left out, and those are the '
                                       'loudest, so its level can read low.')


def _noise(f: SpecifyFinding, of: str) -> str:
    return (f'{of} is within {_figure(f.details.get("margin_db", 0.0))} dB of its own noise at '
            f'{_figure(f.measured)} percent of its lines. ' + _out(f, 'Those lines are marked not valid.'))


def _few(f: SpecifyFinding, _of: str) -> str:
    frames = int(f.measured or 0)
    if not frames:
        return f'No frame of {f.record_name} is whole.'
    return (f'The spectra of {f.record_name} average {count_of(frames, "frame")}, under the '
            f'{int(f.limit or 0)} asked for, so they scatter more than they should.')


def _against(f: SpecifyFinding) -> str:
    facts: Mapping[str, Any] = f.details.get('facts') or {}
    return str(f.details.get('against_name') or facts.get('against') or 'another channel')


def _skew(f: SpecifyFinding, of: str) -> str:
    return (f'{of} is {_figure(1e3 * abs(f.details["skew_seconds"]))} ms apart in time from '
            f'{_against(f)}, {_figure(f.measured)} degrees of phase at '
            f'{hertz(f.details["top_frequency"])}, which was not taken out. The cross terms between '
            'the two are off by it, and the levels are not.')


def _drift(f: SpecifyFinding, of: str) -> str:
    return (f'{of} drifts in time against {_against(f)}, by {_figure(f.measured)} ms over the '
            'record. The cross terms between the two read low for it, and the levels do not.')


def _not_told(what: str) -> Callable[[SpecifyFinding, str], str]:
    def said(f: SpecifyFinding, of: str) -> str:
        return (f'{of} may be {what} {_against(f)}, which the record could not tell. The cross '
                'terms between the two hold whatever there is.')
    return said


def _losses(f: SpecifyFinding, _of: str) -> str:
    return (f'The spectrum of {f.record_name} reads {float(f.measured or 0.0):.1f} dB low or more '
            f'at {f.channel_name}, since what was lost of the record was louder than the rest.')


def _gap(f: SpecifyFinding, _of: str) -> str:
    return (f'In {f.record_name}, {_figure(f.measured)} percent of the samples were lost, in '
            f'{count_of(int(f.details.get("gaps") or f.times_found), "gap")}. {FRAMES_OUT}')


def _missing(f: SpecifyFinding, of: str) -> str:
    return f'{of} has {counted(int(f.measured or 0), "sample")} with no value. {FRAMES_OUT}'


def _flat(f: SpecifyFinding, of: str) -> str:
    runs = int(f.details.get('runs') or f.times_found)
    return (f'{of} holds one value and does not move in {count_of(runs, "stretch", "stretches")}. '
            + FRAMES_OUT)


def _filled(f: SpecifyFinding, of: str) -> str:
    return (f'{of} has {_figure(f.measured)} percent of its samples filled with a straight line '
            'across its gaps.')


#: {kind: its sentence, of the finding and of how a sentence on its channel starts}
SAID: dict[str, Callable[[SpecifyFinding, str], str]] = {
    'spike': _spike, 'unsteady': _unsteady, 'kurtosis': _kurtosis, 'level_outlier': _outlier,
    'near_range': lambda f, of: (
        f'{of} peaks at {_figure(f.measured)} percent of its range, so it can have clipped, and '
        'its peaks can read low.'),
    'beyond_range': lambda f, of: (
        f'{of} peaks at {_figure(f.measured)} percent of the range stated for it, so the range or '
        'the sensitivity is not the one it was taken with, and its scale is in doubt.'),
    'offset': _of_scatter('an offset'), 'trend': _of_scatter('a slow trend'),
    'clipped': _clipped, 'noise_floor': _noise, 'few_averages': _few, 'skew': _skew,
    'drift': _drift, 'skew_not_determined': _not_told('late or early against'),
    'drift_not_determined': _not_told('drifting in time against'),
    'losses_follow_level': _losses, 'gap': _gap, 'missing': _missing, 'flat': _flat,
    'empty': lambda _f, of: f'{of} holds no value. The channel was left out.',
    'dead': lambda _f, of: f'{of} never moves. The channel was left out.',
    'gaps_filled': _filled,
}


def cautioned(finding: SpecifyFinding) -> SpecifyFinding:
    """A finding of the record it names, with its sentence for a specification sheet as
    `details['sheet']`; one that is not about the quality of the data as it is."""
    if finding.kind not in OF_THE_DATA:
        return finding
    channels = finding.channels
    several = channels is not None and len(channels) > 1
    named = few_said(finding.channel_name.split(', '), NAMED) if several else finding.channel_name
    of = f'In {finding.record_name}, channel{"s" * several} {named}'
    said = SAID[finding.kind](finding, of)
    if several:                                       # "channels A, B hold", not "holds"
        said = said.replace(f'{of} has ', f'{of} each have ', 1)
    return replace(finding, details={**finding.details, 'sheet': said})


#: {action: what it did, as a sheet says it after what was seen}
DONE = {
    'keep': 'The record was used as it is.',
    'interpolate': 'A straight line was put in place of those samples.',
    'reject_channel': 'The channel was left out.', 'reject_record': 'The record was left out.',
    'remove_mean': 'The mean was taken out of the channel.',
    'detrend': 'The trend was taken out of the channel.',
    'high_pass': 'The channel was high-passed.',
    'align': 'The channel was shifted by it.',
    'drop_cross_terms': 'The levels were kept, and the cross terms of the two were left out.',
    'maximax': 'The highest of the short spectra at each frequency was asked for.',
    'limit_band': 'Those lines are marked not valid.',
    'overlap': 'The frames were overlapped further.',
    'shorten_frames': 'Shorter frames were used, with coarser lines.',
    'drop_channel': 'The channel that costs the most frames was left out.'}


def settled_as(finding: SpecifyFinding, action: str) -> str:
    """The sentence of a finding of the data that somebody settled with `action`: what was seen, and
    what was done about it; '' for one that is not of the data. One kept as it is has the whole of
    its caution, but where that says what its default would have taken out."""
    if finding.kind not in OF_THE_DATA:
        return ''
    # a record's name can have a full stop in it, and only what was seen is wanted
    said = cautioned(replace(finding, record_name='\0')).details['sheet']
    seen, _stop, after = said.partition('. ')
    if action == 'keep' and finding.default_action not in ('mask', 'limit_band', 'reject_channel'):
        done = f'{after} {DONE[action]}'.replace('It was used as it is. ', '').strip()
    else:
        done = FRAMES_OUT if action == 'mask' else DONE.get(action, '')
        seen = seen if action == 'keep' else seen.replace(', which was not taken out', '')
    return f'{seen.rstrip(".")}. {done}'.strip().replace('\0', finding.record_name)


__all__ = ['DONE', 'FEWER_PEAKS', 'PEAKS_PLAYED', 'SAID', 'cautioned', 'settled_as']
