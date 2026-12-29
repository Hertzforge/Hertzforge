"""Readings on the connection's project: numbers read off an object and
judged, without adding
anything to the project.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import display_units
from . import views as v
from .descriptors import Operation, Param
from .ops_sine_shock import _record
from .protocol import core_refusals, of_param, refused
from .screened_samples import without_masked
from .waterfalls import axes, unit_text

SPECTRUM = Param('spectrum', 'Spectrum', 'enum', options_from='objects:psd')
CHECKED = Param('history', 'Checked against (blank: the time history the spectrum came from)',
                'enum', default='', options_from='objects:time_history',
                required_when='the spectrum records no time history it was computed from')
HISTORY = Param('history', 'Time history', 'enum', options_from='objects:time_history')
RECORD = Param('record', 'Record', 'integer', default=1, min=1, step=1)
RANGED = Param('history', 'Time history', 'enum', options_from='verb:overload_check')
RANGES = Param('table', 'Channel table (blank: no range drawn)', 'enum', default='',
               options_from='objects:channel_table')
STEP = Param('step_db', 'Next level', 'number', default=6.0, unit='dB', min=0.0, max=40.0,
             step=1.0)
MARGIN = Param('margin', 'Margin', 'number', default=0.1, unit='%', min=0.0, max=10.0,
               step=0.05)
SHOWN = Param('record', 'Channel', 'integer', default=0, min=0, step=1)


def _band(value: float, band: tuple[float, float]) -> str:
    return 'pass' if band[0] <= value <= band[1] else 'warn'


def rms_check(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rms_check`: one record of an autospectrum against the time
    history it came from (`Project.rms_check`): the RMS from the area under
    the spectrum beside the record's own, and the gap in dB with the core's
    judgment of it (`RmsCheck.passed` and `RmsCheck.verdict`). A gap that
    could not be read is a warning, never a failure: nothing was judged."""
    name = params['spectrum']
    record = _record(project[name], params['record'], name)
    with core_refusals():
        if not params['history'] and project.rms_source(name) is None:
            raise refused(f'{name} does not say which time history it was computed from: choose '
                          f'the one to check it against under "{CHECKED.called}"',
                          detail=of_param('history'))
        check = project.rms_check(name, record, history=params['history'] or None)
    unit = unit_text(project[name].ordinate_dim[record].partition('**')[0])
    gap = check.gap_db
    status = 'pass' if check.passed else 'warn' if check.unjudged else 'fail'
    rows = [v.row('Spectrum RMS', float(check.spectrum_rms), unit, 'info'),
            v.row('Record RMS', float(check.time_rms), unit, 'info'),
            v.row('Gap', float(gap) if np.isfinite(gap) else 'not read', 'dB', status),
            v.row('Verdict', check.verdict[0].upper() + check.verdict[1:], None, status)]
    if check.framed_gap_db is not None:
        framed = float(check.framed_gap_db)
        rows.append(v.row('Gap to the frames averaged',
                          framed if np.isfinite(framed) else 'not read', 'dB', 'info'))
    rows.append(v.row('Lines summed', float(check.lines), '', 'info'))
    rows += [v.row('Note', note, None, 'info') for note in check.notes]
    if check.coverage:
        rows.append(v.row('Lines cover', check.coverage, None, 'warn'))
    return [v.reading(f'RMS check of {name}, {check.dof}', rows)]


def time_statistics(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.time_statistics`: one channel's statistics in the time
    domain, each judged against its band (`TimeHistory.time_statistics`):
    the moments, the crest factor, the tails and the kurtosis frame by
    frame, drawn as the trace, the histogram against the Gaussian and the
    kurtosis of each frame against its band. When the channel `table`
    selected with it gives the channel its range, the samples on the rail are counted and
    the range is drawn on the trace (`TimeHistory.overload_check`)."""
    name = params['history']
    data = without_masked(project, name)
    record = _record(data, params['record'], name)
    table_name = params['table']
    stats = _ranged_statistics(project[table_name], data, record) if table_name else None
    if stats is None:
        with core_refusals():
            stats = data.time_statistics(record)
    unit = unit_text(data.ordinate_dim[record])

    def read(label: str, value: float, row_unit: str | None, status: str) -> dict:
        # a statistic a record too short cannot give is said in words
        value = float(value)
        return (v.row(label, value, row_unit, status) if np.isfinite(value)
                else v.row(label, 'not read', None, 'warn'))

    rows = [
        read('RMS', stats.rms, unit, 'info'),
        read('Mean', stats.mean, unit,
             'pass' if abs(stats.mean) <= stats.offset_share * stats.rms else 'warn'),
        read('Peak', stats.peak, unit, 'info'),
        read('Crest factor', stats.crest, '', _band(stats.crest, stats.crest_band)),
        read('Skewness', stats.skewness, '', _band(stats.skewness, stats.skewness_band)),
        read('Kurtosis', stats.kurtosis, '', _band(stats.kurtosis, stats.kurtosis_band)),
        read('Frames with kurtosis outside its band', stats.frames_outside, '',
             'pass' if not stats.frames_outside else 'warn'),
        read('Expected largest peak, in sigmas', stats.expected_peak, '', 'info')]
    for tail in stats.tails:
        # the record's share beyond each multiple of sigma beside the Gaussian's
        rows.append(v.row(f'Beyond {tail.sigmas:g} σ',
                          f'{tail.share:.3%} against {tail.expected:.3%}', None,
                          'warn' if tail.flagged else 'pass' if tail.judged else 'info'))
    if stats.rail is not None:
        share = stats.rail_share or 0.0
        rows.append(v.row(f'On the rail, range from {table_name}',
                          f'{stats.rail} ({share:.1%})', None,
                          'fail' if stats.rail >= stats.rail_samples else 'pass'))
    rows.append(v.row('Reading', stats.describe(), None, 'warn' if stats.flagged else 'pass'))
    label = data.record_label(record)
    return [*_statistics_plots(data, record, stats, unit, label),
            v.reading(f'Time statistics of {name}, {label}', rows)]


#: the points a statistics trace is drawn with
STATISTICS_POINTS = 8000


def _ranged_statistics(table: Any, data: Any, record: int) -> Any:
    """The record's statistics read against the range a channel table gives
    it, or None when the table gives this channel none."""
    with core_refusals():
        check = data.overload_check(table)
    channel = next((c for c in check.channels if c.record == record), None)
    if channel is None or not channel.has_range or channel.statistics is None:
        return None
    return channel.statistics


def _statistics_plots(data: Any, record: int, stats: Any, unit: str | None,
                      label: str) -> list[dict]:
    """The trace, between its range either way when it has one; the
    histogram in standard deviations against the Gaussian, where a clipped
    record's samples on the rail stand as a spike at each edge; and the
    kurtosis of each frame against its band."""
    from hertzforge.decimate import peak_decimate
    from hertzforge.drawing.plot.time_statistics import histogram

    time = np.asarray(data.abscissa, dtype=float)
    values = np.asarray(data.ordinate[record], dtype=float).real
    lines = [v.series(label, 'measured', *peak_decimate(time, values, STATISTICS_POINTS))]
    if stats.full_scale:
        ends = np.array([time[0], time[-1]])
        lines += [v.series('range', 'limit', ends, np.full(2, stats.full_scale)),
                  v.series('range, below', 'limit', ends, np.full(2, -stats.full_scale))]
    trace = v.spectrum(f'{label}: crest factor {stats.crest:.3g}, kurtosis {stats.kurtosis:.3g}',
                       v.axis('Time', 's', 'linear'), v.axis('Amplitude', unit, 'linear'),
                       lines, link='time')
    sigma = stats.std if stats.std > 0 else 1.0
    edges, density = histogram((values - stats.mean) / sigma)
    centers = (edges[:-1] + edges[1:]) / 2
    bell = np.linspace(edges[0], edges[-1], 241)
    shape = v.spectrum('Histogram against the Gaussian',
                       v.axis('Amplitude, in standard deviations', None, 'linear'),
                       v.axis('Density', None, 'linear'),
                       [v.series('record', 'measured', centers, density, 'steps', edges),
                        v.series('Gaussian', 'reference', bell,
                                 np.exp(-bell ** 2 / 2) / np.sqrt(2 * np.pi))])
    frames = np.asarray(stats.frame_times, dtype=float)
    kurtosis = np.asarray(stats.frame_kurtosis, dtype=float)
    low, high = stats.frame_band
    ends = np.array([frames[0], frames[-1]]) if frames.size else np.array([0.0, 1.0])
    by_frame = v.spectrum(f'Kurtosis by frame, {stats.frames_outside} outside its band',
                          v.axis('Time', 's', 'linear'), v.axis('Kurtosis', None, 'linear'),
                          [v.series('kurtosis', 'measured', *v.drawable_points(frames, kurtosis)),
                           v.sided(v.series('band', 'tolerance', ends, np.full(2, low)), 'lower'),
                           v.sided(v.series('band, above', 'tolerance', ends, np.full(2, high)),
                                   'upper')],
                          link='time')
    return [trace, shape, by_frame]


def _overload_trace(history: Any, channel: Any, title: str) -> dict:
    """One channel's trace over the span read, between its range either
    way and, where the range has held, the largest peak scaled to the next
    level, drawn above the headroom bars."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    arrays = waterfall_arrays(history, [channel.record], unit_system=hz.SI,
                              exponents=False, component='real')
    x, y = v.drawable_points(*arrays['curves'][0])
    lines = [v.series(channel.label, 'measured', x, y)]
    ends = np.array([x[0], x[-1]]) if x.size else np.zeros(2)
    if channel.has_range:
        reach = channel.full_scale
        lines += [v.series('Range', 'abort', ends, np.full(2, reach)),
                  v.series('Range, below zero', 'abort', ends, np.full(2, -reach))]
        if not channel.statistics.rail and not channel.beyond:
            # a clipped record's peak is the range, and scaled up it
            # predicts nothing
            ahead = channel.next_peak
            lines += [v.series(f'Largest peak at +{channel.step_db:g} dB', 'tolerance',
                               ends, np.full(2, ahead)),
                      v.series(f'Largest peak at +{channel.step_db:g} dB, below zero',
                               'tolerance', ends, np.full(2, -ahead))]
    return v.spectrum(title, *axes(history, channel.record, 'real', arrays), lines)


def _channel_rows(channel: Any, unit: str | None) -> list[dict]:
    """The numbers for the channel the trace draws."""
    rows = [v.row('Channel', channel.label, None, 'info')]
    if channel.statistics is None:
        return rows + [v.row('Not read', channel.reason, None, 'warn')]
    stats = channel.statistics
    rows += [v.row('Largest peak', channel.peak, unit, 'info'),
             v.row('RMS', float(channel.rms), unit, 'info'),
             v.row('Crest factor', float(channel.crest), '', 'info')]
    if not channel.has_range:
        return rows + [v.row('No range', channel.reason, None, 'warn')]
    flags = channel.flags()
    # a channel already on the rail is not judged at the next level (`OverloadChannel.flags`):
    # its scaled peak predicts nothing, so it reads as information, not as a pass
    ahead = 'warn' if flags['next'] else ('info' if stats.rail else 'pass')
    rows += [
        v.row('Range', channel.full_scale, unit, 'info'),
        v.row('Headroom', channel.headroom_db if np.isfinite(channel.headroom_db)
              else 'never leaves zero', 'dB', 'fail' if flags['rail'] else 'pass'),
        v.row('On the rail', float(stats.rail), '', 'fail' if flags['rail'] else 'pass'),
        v.row('Rail per second', float(channel.rail_rate), '', 'info'),
        v.row('Peak at next level', channel.next_peak, unit, ahead),
        v.row('Headroom there', channel.next_headroom_db
              if np.isfinite(channel.next_headroom_db) else 'never leaves zero', 'dB', ahead),
        v.row('Kurtosis', float(stats.kurtosis), '', 'info')]
    if channel.beyond:
        rows.append(v.row('Beyond the range', float(channel.beyond), '', 'fail'))
    return rows + [v.row('Note', caution, None, 'warn') for caution in channel.cautions()]


def overload(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.overload`: every channel of a time history read against
    the range its linked channel table gives it (`TimeHistory.overload_check`): one channel's trace
    over its range, the headroom of every channel, that channel's numbers
    and the judgment in words. Channel 0 draws the worst channel."""
    name = params['history']
    history = project[name]
    found = project.channel_table_for(name)
    if found is None:
        raise refused(f'no linked channel table describes {name}: link one, and its '
                      'DAQ Range, Sensor Range and Sensitivity columns give each '
                      'channel its range')
    table_name, table = found
    with core_refusals():
        check = history.overload_check(table, step_db=params['step_db'],
                                       margin=params['margin'] / 100.0)
    channels = list(check.channels)
    if params['record']:
        number = _record(history, params['record'], name)
        shown = next(c for c in channels if c.record == number)
    else:
        shown = check.worst or channels[0]
    unit = unit_text(history.ordinate_dim[shown.record])
    headroom = []
    for channel in channels:
        if channel.has_range:
            value: float | str = (channel.headroom_db if np.isfinite(channel.headroom_db)
                                  else 'never leaves zero')
            status = ('fail' if {'rail', 'beyond'} & set(channel.flagged)
                      else 'warn' if channel.flagged else 'pass')
            headroom.append(v.row(channel.label, value, 'dB', status))
        else:
            headroom.append(v.row(channel.label, 'not read' if channel.statistics is None
                                  else 'no range', None, 'info'))
    # each reason once, rather than on every channel it applies to
    reasons = [v.row('Not read' if c.statistics is None else 'No range', c.reason, None,
                     'info') for c in channels if not c.has_range]
    reasons = list({(r['label'], r['value']): r for r in reasons}.values())
    verdict = ('info' if not check.checked
               else 'fail' if any({'rail', 'beyond'} & set(c.flagged) for c in channels)
               else 'warn' if check.flagged else 'pass')
    said, scale = (display_units.words_in(str(history.ordinate_dim[shown.record]))
                   if unit else ('', 1.0))
    return [_overload_trace(history, shown, f'{name}, {shown.describe(said, 1.0 / scale)}'),
            v.reading(f'Headroom of {name}, ranges from {table_name}',
                      headroom + reasons
                      + [v.row('Judgment', check.describe(), None, verdict)]),
            v.reading(f'{shown.label} against its range', _channel_rows(shown, unit))]


CURVE = Param('source', 'Curve', 'enum', options_from='objects:frf|spectrum')
CURVE_RECORD = Param('record', 'Record', 'integer', default=1, min=1, step=1)
NEAR = Param('near', 'Near (0: the tallest peak)', 'number', default=0.0, min=0.0, step=1.0,
             unit='Hz')
BAND_LOW = Param('low', 'Band from (0: none)', 'number', default=0.0, min=0.0, step=1.0,
                 unit='Hz')
BAND_HIGH = Param('high', 'Band to (0: none)', 'number', default=0.0, min=0.0, step=1.0,
                  unit='Hz')


def half_power(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.half_power`: Q read off one peak of a magnitude curve by its half-power width
    (`core.half_power.read_half_power`), the reading a test engineer makes off a plot: the
    curve with its 0.707 line, the two crossings and the top marked, and the numbers beside
    it. The peak is the one `near` sits on, the tallest line inside the band `low` to `high`
    when a band is given, or the tallest of the curve."""
    import warnings

    from hertzforge.core.half_power import read_half_power

    name = params['source']
    data = project[name]
    row = _record(data, params['record'], name)
    f = np.asarray(data.abscissa, dtype=float)
    m = np.abs(np.asarray(data.ordinate[row]))
    low, high = float(params['low']), float(params['high'])
    within = None
    if low > 0.0 or high > 0.0:
        if not 0.0 <= low < (high if high > 0.0 else np.inf):
            raise refused(f'the band runs from {low:g} Hz to {high:g} Hz: its top is above its '
                          'bottom')
        within = (low, high if high > 0.0 else float(f[-1]))
    dof = str(data.response_dof[row]) if hasattr(data, 'response_dof') else f'record {row + 1}'
    if not np.isfinite(m).any():
        raise refused(f'{name}, {dof} has no finite value, so there is no peak to read')
    if not np.nanmax(m) > 0.0:
        raise refused(f'{name}, {dof} is zero at every line, so there is no peak to read')
    near = float(params['near']) or float(f[int(np.nanargmax(m))])
    with core_refusals(), warnings.catch_warnings():
        warnings.simplefilter('ignore')
        reading = read_half_power(f, m, near, within=within)
    if not reading.height > 0.0:
        raise refused(f'{name}, {dof} is zero at {reading.frequency:.4g} Hz, so there is no peak '
                      'to read there')
    dims = getattr(data, 'ordinate_dim', None)
    unit = unit_text(str(dims[row])) if dims is not None else None
    level = reading.level
    lines = [v.series(dof, 'measured', f, m),
             v.series(f'{reading.fraction:.3g} of the peak', 'tolerance',
                      [float(f[0]), float(f[-1])], [level, level]),
             # the top, a drop from the peak to the half-power line, since a view draws curves
             # and not points; the crossings are the edges of the width's span
             v.series('peak', 'reference', [reading.frequency, reading.frequency],
                      [level, reading.height])]
    regions = ([v.region(reading.low, reading.high, 'span', 'half-power width')]
               if reading.low is not None and reading.high is not None else [])
    view = v.spectrum(f'Half power of {name}, {dof}', v.axis('Frequency', 'Hz', 'log'),
                      v.axis('Magnitude', unit, 'log'), lines, regions=regions)

    def hz(x: float | None) -> float | str:
        return 'not inside the curve' if x is None else float(x)

    rows = [v.row('Channel', dof, None, 'info'),
            v.row('Peak', reading.frequency, 'Hz', 'info'),
            v.row('Height', reading.height, unit, 'info'),
            v.row('Lower crossing', hz(reading.low), None if reading.low is None else 'Hz',
                  'info' if reading.low is not None else 'warn'),
            v.row('Upper crossing', hz(reading.high), None if reading.high is None else 'Hz',
                  'info' if reading.high is not None else 'warn')]
    if reading.q is not None:
        rows += [v.row('Width', reading.width, 'Hz', 'info'),
                 v.row('Q', reading.q, None, 'info'),
                 v.row('Damping ratio', reading.damping, None, 'info')]
    rows.append(v.row('Lines across the width', f'{reading.lines:.1f}' if reading.lines
                      is not None else 'not read', None,
                      'pass' if reading.resolved else 'warn'))
    rows += [v.row('Note', note, None, 'warn') for note in reading.notes]
    return [view, v.reading(f'Half power of {name}', rows)]


OPERATIONS = (
    Operation(
        id='project.rms_check', title='Check RMS', workspace='signals',
        summary='One record of an autospectrum against the time history it came '
                'from: the RMS from the area under the spectrum beside the record\'s '
                'own, and the gap in dB.',
        params=(SPECTRUM, RECORD, CHECKED), outputs=('reading',), run=rms_check),
    Operation(
        id='project.time_statistics', title='Time Statistics', workspace='signals',
        summary='One channel\'s statistics in the time domain, each judged against '
                'its band: the moments, the crest factor and the kurtosis frame by '
                'frame.',
        params=(HISTORY, RANGES, RECORD), outputs=('spectrum', 'reading'),
        run=time_statistics),
    Operation(
        id='project.overload', title='Check Overload', workspace='signals',
        summary='Each channel of a time history against the range its linked channel '
                'table gives it: the headroom over its largest peak, its samples on '
                'the rail, and that peak at the next level of the test. Channel 0 '
                'draws the worst.',
        params=(RANGED, STEP, MARGIN, SHOWN), outputs=('spectrum', 'reading'),
        run=overload),
    Operation(
        id='project.half_power', title='Half Power', workspace='modal',
        summary='Q off one peak of an FRF or a spectrum by its half-power width: the peak, '
                'the two crossings of 0.707 of its height, the width, Q and the damping ratio, '
                'with the curve marked where they are read.',
        params=(CURVE, CURVE_RECORD, NEAR, BAND_LOW, BAND_HIGH),
        outputs=('spectrum', 'reading'), run=half_power),
)
