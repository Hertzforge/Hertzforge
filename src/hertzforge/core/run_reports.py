"""The reports of a run the control service recorded, for the tests whose templates were first
written for a measured recording with no run behind it.

Such a template computes its own verdict from what it holds. A recorded run has one already, its
controller's, with the estimate, the points or the pulses it was made on; these reports give that
one, draw what it was made on, and say nothing a figure or a fact of the run does not show."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .report import (
    NO_HISTORY,
    RUN_RECORD,
    Report,
    _holds_record,
    _named,
    _rec,
    _summary,
    control_channel_labels,
    front_matter,
    instrumentation_text,
    kurtosis_block,
    prune_unbound,
    resolve_binding,
    run_record_block,
    time_data_blocks,
)

Objects = Mapping[str, Any]
Groups = Sequence[Mapping[str, Any]] | None
Blocks = list[dict[str, Any]]

TIME = '@basis:TimeHistory'

#: what a report of a run that kept no spectrum of its control says in place of the figure
NO_ESTIMATE = 'The run kept no control spectrum, so there is none to draw against the specification.'


def _kept(objects: Objects, groups: Groups) -> bool:
    """Whether the run kept a time history to draw."""
    return (resolve_binding(TIME, objects, groups) or '') in objects


def _text(text: str) -> dict[str, Any]:
    return {'kind': 'text', 'text': text}


def opening(objects: Objects, groups: Groups, what: str, kind: str | None = None,
            facts: Sequence[tuple[str, str]] = ()) -> Blocks:
    """What the test was, on what, and the run as its record has it."""
    return [_summary(objects, groups, what),
            _text(instrumentation_text(objects, groups, TIME)),
            *front_matter(objects, groups, TIME, kind),
            run_record_block(objects, groups, facts)]


def verdict_sentence(record: Any) -> str:
    """The conclusion a recorded run supports: its controller's verdict and what it was made on."""
    from ..report.run_readings import judged_something

    if not judged_something(record):
        return (f'This run has no verdict: {_rec("run_judgment")}. It ended {_rec("outcome")}, and '
                'nothing in this report stands for one.')
    return (f'The controller judged the run {_rec("run_verdict")}: {_rec("run_judgment")}. It ended '
            f'{_rec("outcome")}.')


def judged_against(objects: Objects, groups: Groups, measured: str, caption: str, shown: str = ''
                   ) -> tuple[Blocks, bool]:
    """(the figure of a run's control estimate against its specification, whether the run judged
    it); no figure where the run kept no estimate. `shown` 'shown' draws it over the same limits with nothing judged."""
    from ..report.run_judged import SHOWN, VERDICT, estimate

    found = estimate(measured, objects, groups)
    if objects and found is None:
        return [], False
    return ([{'kind': 'plot', 'source': measured, 'specification': '@basis:Specification',
              'mode': 'curves', 'record_caption': True, 'judged': shown or VERDICT,
              'as_run': True, 'caption': caption}],
            found is not None and found.judged and shown != SHOWN)


def _reading(objects: Objects, groups: Groups, judged: bool) -> str:
    """What the two numbers under a judged spectrum are, where they are there."""
    if not judged:
        return ''
    name = resolve_binding('@basis:Specification', objects, groups) or ''
    limits = getattr(objects.get(name), 'limits', None) or {}
    aborts = any(limits.get(side) is not None for side in ('abort_lower', 'abort_upper'))
    lines = ('**% Lines Out** under it is the share of the band outside the abort limits, which '
             'are wider than the alarm limits the controller counts its lines in, and '
             if aborts else 'Under it, ')
    return f' {lines}**RMS Error** is how far the level over the band sits from the specification\'s.'


def framed_before(objects: Objects, groups: Groups = None) -> str:
    """One sentence for a run whose project was converted before a recording was framed over its
    time at full level, with what to do; '' for any other. It shows by its frames: they are where
    a conversion leaves them when it does not look for that time, though one fits in it."""
    from ..report.run_readings import full_level_span

    record, history = _holds_record(objects, groups), objects.get(
        resolve_binding(TIME, objects, groups) or '')
    averaging = getattr(history, 'averaging', None)
    span = None if record is None else full_level_span(record)
    if averaging is None or averaging.start_set or averaging.start or span is None:
        return ''
    axis, rate = history.abscissa, history.sample_rate
    held = min(span[1], float(axis[-1])) - max(span[0], float(axis[0]))
    if held * rate < averaging.frame_length + 1:      # none fits, by a sample either way
        return ''
    count = averaging.frames
    return (' The run was converted to this project by an earlier version, which set the spectra '
            f'of its recording to the first {count} frame{"" if count == 1 else "s"} and not to '
            'its time at full level. For the averaged estimate, convert the run again with '
            '`hertzforge convert-run FOLDER` from a terminal, FOLDER being the run\'s folder: this '
            'replaces the project file made from the run, including any edits made in it, so save '
            'a copy first if the project was edited. What the controller measured and judged is '
            'its own and stays as it is.')


def random_run(objects: Objects, groups: Groups = None) -> Report:
    """A recorded Random run: the control estimate at full level against the specification, as the
    controller judged it, with each control channel's own spectrum where there are several."""
    from ..report.run_judged import CHANNELS
    from ..report.run_readings import full_level_span

    record = _holds_record(objects, groups)
    measured = _named(objects, 'control_psd', 'Psd') or '@basis:Psd'
    held = full_level_span(record) is not None
    channels = control_channel_labels(objects, groups)
    figure, judged = judged_against(objects, groups, measured, 'Control against specification')
    several = len(channels) > 1
    blocks = opening(
        objects, groups,
        'A random vibration test was run: the article was driven with a broadband random '
        'excitation held to a required power spectral density. This report documents the '
        'instrumentation, the run as the control service recorded it, and the control spectrum '
        'against its specification.', 'random')
    blocks += [
        _text(f'## Measured Data\n\n{NO_HISTORY}' if not _kept(objects, groups) else
              '## Measured Data\n\nThe measured time histories, one figure per quantity '
              '({{figure:Measured}}), over the whole recording: the identification, each level and '
              'the ramp down.'
              + (f' The run was at full level for {_rec("run_full_level")}.' if held else '')),
        *time_data_blocks(TIME, objects, groups, 'Measured time histories',
                          'Measured {quantity} time histories', mode='stage', averaging=False),
        _text('## Control\n\n' + NO_ESTIMATE if not figure else
              '## Control\n\nThe control estimate against the specification, its alarm and abort '
              'limits around it ({{figure:Control against specification}}). The estimate is the '
              'spectrum the controller works from'
              + (', the composite of its control channels' if several else '')
              + ', averaged over its loops. One loop alone is a few frames and scatters far more, '
              'so no limit is read against it.'
              + (f' At full level: {_rec("run_judgment")}.' if judged else
                 ' The run judged none of it at full level.')
              + _reading(objects, groups, judged) + framed_before(objects, groups)),
        *figure]
    if several and figure:
        blocks += [
            _text('### Each Control Channel\n\nEach control channel\'s own spectrum in the last '
                  'loop at that level ({{figure:Each control channel}}): one loop, not averaged '
                  'over others and judged against nothing. It shows how the channels stand to each '
                  'other.'),
            {'kind': 'plot', 'source': measured, 'mode': 'curves', 'judged': CHANNELS,
             'caption': 'Each control channel, one loop'}]
    history = objects.get(resolve_binding(TIME, objects, groups) or '')
    if held and getattr(getattr(history, 'averaging', None), 'start_set', False):
        blocks += [
            _text('## Data Quality\n\nPearson kurtosis over the time at full level '
                  '({{figure:Pearson kurtosis}}) reads the distribution of each channel, which its '
                  'spectrum cannot show. Three is Gaussian, as a random excitation is; above the '
                  'band the channel carried peaks its spectrum does not predict, and below it the '
                  'channel was clipped or was not random.'),
            {**kurtosis_block(TIME, 'Pearson kurtosis by channel'), 'at_full_level': True}]
    blocks.append(_text(f'## Conclusions\n\n{verdict_sentence(record)}'))
    return prune_unbound(Report('Random Vibration Test Report', blocks), objects, groups)


def sine_run(objects: Objects, groups: Groups = None) -> Report:
    """A recorded Sine run: the tracked level against the sweep's requirement, and the controller's
    verdict on it. A dwell's or a series' level is against time and has no figure here."""
    from .sine import LOG, SineLevelSet, SineSweepSpecification

    record = _holds_record(objects, groups)
    own = {member for group in groups or () if any(
        objects.get(each) is record for each in group['members']) for member in group['members']} or set(objects)
    levels = next((name for name, obj in objects.items()
                   if name in own and isinstance(obj, SineLevelSet)), '')
    spec = next((name for name, obj in objects.items()
                 if name in own and isinstance(obj, SineSweepSpecification)), '')
    blocks = opening(
        objects, groups,
        'A sine test was run: a tone at a controlled amplitude, so that the article sees each '
        'frequency in turn at a required level. This report documents the instrumentation, the '
        'run as the control service recorded it, and the level the controller tracked against the '
        'level required.', 'sine')
    blocks += [
        _text(f'## Measured Data\n\n{NO_HISTORY}' if not _kept(objects, groups) else
              '## Measured Data\n\nThe measured time histories, one figure per quantity '
              '({{figure:Measured}}), over the whole recording, its identification included.'),
        *time_data_blocks(TIME, objects, groups, 'Measured time histories',
                          'Measured {quantity} time histories', averaging=False)]
    if levels and spec:
        tones = objects[levels].tone_names
        several = len(tones) > 1
        logarithmic = {tone.name for tone in objects[spec].tones
                       if len(tone.segment_type) and all(tone.segment_type == LOG)}
        blocks.append(_text(
            '## Level Against Requirement\n\nThe level the controller tracked against the '
            'amplitude required, with its limits around it ({{figure:'
            + ('Tracked level' if not several else f'{tones[0]}: tracked level') + '}}'
            + (' and following, one per tone' if several else '') + '): the last sweep at the '
            'highest level the run reached, at the frequencies it covered. The first points are '
            'of the controller settling on the tone, which it does not judge.'))
        blocks += [{'kind': 'plot', 'source': levels, 'tone': tone, 'mode': 'curves',
                    'specification': spec, 'limit_lines': True, 'names_curves': 'Tracked level',
                    **({'log_frequency': True} if tone in logarithmic else {}),
                    'caption': f'{tone}: tracked level against the requirement' if several
                    else 'Tracked level against the requirement'} for tone in tones]
    else:
        blocks.append(_text(
            '## Level Against Requirement\n\nThis run\'s tracked levels are not a sweep over '
            'frequency with a requirement to draw them against, so there is no figure of them. '
            f'What the controller found: {_rec("run_judgment")}.'))
    blocks.append(_text(f'## Conclusions\n\n{verdict_sentence(record)}'))
    return prune_unbound(Report('Sine Test Report', blocks), objects, groups)


def _recording(objects: Objects, groups: Groups, history: str, heading: str, start: str) -> Blocks:
    """Every channel over each pulse fired."""
    return [_text(f'## {heading}\n\nEvery channel over each pulse fired ({{{{figure:Measured}}}}), '
                  f'time from the start of {start}.'),
            *time_data_blocks(history, objects, groups, 'Measured shock transients',
                              'Measured {quantity} shock transients', averaging=False)]


def classical_shock_run(objects: Objects, groups: Groups = None) -> Report:
    """A recorded Classical Shock run: the pulse required, the pulses fired over it with its
    tolerance band, and each one's verdict. The shock response spectra are given for information,
    since a classical pulse is judged in time."""
    from ..report.run_shock import highest_fired

    record = _holds_record(objects, groups)
    fired = highest_fired(record)
    history = _named(objects, 'inputs pulse', 'TimeHistory') or _named(
        objects, 'inputs', 'TimeHistory')
    blocks = opening(
        objects, groups,
        'A classical shock test was run: a pulse of a stated shape, amplitude and duration, '
        'judged in time against its tolerance band and its velocity change. This report documents '
        'the instrumentation, the run as the control service recorded it, and the pulses fired '
        'against the pulse required.')
    blocks.append(_text(f'## The Pulse Required\n\nThe test required {_rec("run_pulse_required")}.'))
    if fired is None:
        blocks.append(_text('## The Pulses\n\nThe run fired no pulse, so there is none to draw or '
                            'to judge.'))
    else:
        drawn: Blocks = [{'kind': 'plot', 'source': history, 'mode': 'run_pulses',
                          'specification': _named(objects, 'srs_reference', 'ShockSpecification')
                          or '@basis:ShockSpecification',
                          'caption': 'Pulses against the pulse required and its tolerance band'}]
        said = ('The pulses at the highest level the run fired at, on the control channel, over '
                'the pulse required and its tolerance band ({{figure:Pulses against}}).')
        blocks += [
            _text(f'## The Pulses\n\n{said if history else NO_HISTORY} Every pulse, each judged '
                  'at the level it was fired at, is in {{table:Every pulse}}.'),
            *(drawn if history else []),
            {'kind': 'table', 'source': RUN_RECORD, 'form': 'judged_pulses',
             'caption': 'Every pulse as the controller judged it'},
            *(_recording(objects, groups, history, 'The Recording', 'the main pulse')
              if history else []),
            _text('## Shock Response Spectrum, for Information\n\nThe shock response spectrum of '
                  'each pulse with that of the pulse required ({{figure:Shock response spectra}}). '
                  'It says what the pulse would do to a structure; the verdict above is not made '
                  'on it.'),
            {'kind': 'plot', 'source': '@basis:Srs', 'mode': 'curves',
             'specification': '@basis:ShockSpecification', 'record_caption': True,
             'lone_band': True, 'as_run': True, 'judged_by_run': True,
             'names_curves': 'Measured',
             'caption': 'Shock response spectra of the pulses and of the pulse required'}]
    blocks.append(_text(f'## Conclusions\n\n{verdict_sentence(record)}'))
    return prune_unbound(Report('Classical Shock Test Report', blocks), objects, groups)


def srs_run(objects: Objects, groups: Groups = None) -> Report:
    """A recorded SRS Shock run: the pulses fired, their spectra against the requirement, and each
    one's verdict as the controller gave it."""
    from ..report.run_shock import highest_fired

    record = _holds_record(objects, groups)
    history = _named(objects, 'inputs pulse', 'TimeHistory') or _named(
        objects, 'inputs', 'TimeHistory')
    blocks = opening(
        objects, groups,
        'An SRS shock test was run: the article was given a transient whose shock response '
        'spectrum is held to a required one, whatever the shape of the transient. This report '
        'documents the instrumentation, the run as the control service recorded it, and the '
        'spectrum of each pulse against the requirement.')
    if highest_fired(record) is None:
        blocks.append(_text('## The Pulses\n\nThe run fired no pulse, so there is none to draw or '
                            'to judge.'))
    else:
        blocks += [
            *(_recording(objects, groups, history, 'The Pulses', 'the pulse') if history else
              [_text(f'## The Pulses\n\n{NO_HISTORY}')]),
            _text('## Shock Response Spectrum Against the Requirement\n\nThe shock response '
                  'spectrum of each pulse against the required one and the band around it '
                  '({{figure:Shock response spectra}}): the peak response an oscillator at each '
                  'natural frequency would have reached. Every pulse, as the controller judged it '
                  'at the level it was fired at, is in {{table:Every pulse}}.'),
            {'kind': 'plot', 'source': '@basis:Srs', 'mode': 'curves',
             'specification': '@basis:ShockSpecification', 'record_caption': True,
             'lone_band': True, 'as_run': True, 'judged_by_run': True,
             'names_curves': 'Measured',
             'caption': 'Shock response spectra against the requirement'},
            {'kind': 'table', 'source': RUN_RECORD, 'form': 'judged_pulses',
             'caption': 'Every pulse as the controller judged it'}]
        if history:
            blocks += [
                _text('## Where the Energy Is in Time\n\nThe scalogram ({{figure:Shock scalogram}}) '
                      'reads one channel over one pulse, which its caption names, against time and '
                      'frequency at once: where in frequency the energy sat, and when. The lowest rows lean on the ends of the record for the span the '
                      'caption gives.'),
                {'kind': 'plot', 'source': history, 'mode': 'scalogram', 'select': 'dim:acceleration',
                 **({'pulse': pulse} if (pulse := _drawn_pulse(record, objects[history])) else {}),
                 'caption': 'Shock scalogram'}]
    blocks.append(_text(f'## Conclusions\n\n{verdict_sentence(record)}'))
    return prune_unbound(Report('SRS Shock Test Report', blocks), objects, groups)


def _drawn_pulse(record: Any, history: Any) -> int | None:
    """The pulse the energy in time is read from: the last kept of the highest level fired."""
    from ..report.run_shock import highest_fired

    _level, numbers = highest_fired(record) or (0.0, ())
    kept = set(getattr(history, 'block', None) or ())
    return next((n for n in reversed(numbers) if f'pulse {n}' in kept), None)


#: the report of a recorded run, for the templates that read a recording with no run too
RUN_REPORTS = {'random': random_run, 'sine': sine_run, 'classical_shock': classical_shock_run,
               'srs': srs_run}


def report_of_the_run(objects: Objects, groups: Groups, *tests: str) -> Report | None:
    """The report of the recorded run the project's basis holds, where it is of one of `tests`."""
    record = _holds_record(objects, groups)
    if record is None or record.test not in tests:
        return None
    return RUN_REPORTS[record.test](objects, groups)
