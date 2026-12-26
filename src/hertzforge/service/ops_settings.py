"""A time history's analysis settings, set from the shell: its averaging,
its filter and its truncation span, which Compute Spectra and Compute
PSDs, the filtered history and the truncated one then read. Each is an
operation whose params open on the history's own settings (`setting`)
and whose result draws the setting on one record, and reads back what was
stored. Filter and Truncation are each set and applied in one: with `keep`
they add the filtered or the truncated history and draw that. A filter is
stored only then: until it is applied it is a preview, drawn in frequency
with its pass band to drag. An averaging
and a truncation are also drawn on the history's own plot while their form
is open (`averaging_regions`, `truncation_regions`), where their span is
dragged.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from hertzforge.core.ranges import low_to_high

from . import views as v
from .descriptors import Operation, Option, Param
from .ops_project import MORE, derived_set, more_histories
from .protocol import core_refusals, refused
from .waterfalls import axes, unit_text

HISTORY = Param('source', 'Time history', 'enum', options_from='objects:time_history')
#: the channel the setting is drawn on; not a setting itself
SHOWN = Param('record', 'Drawn on record', 'integer', default=1, min=1, step=1)
#: more frames than this are shaded as one span: a frame a few pixels wide says nothing
MOST_FRAMES_SHADED = 1000

FRAME = Param('frame_length', 'Frame', 'integer', default=4096, unit='samples',
              min=2, step=1024, setting='averaging.frame_length')
OVERLAP = Param('overlap', 'Overlap', 'number', default=0.5, min=0.0, max=0.95,
                step=0.05, setting='averaging.overlap')
WINDOW = Param('window', 'Window', 'enum', default='hann', setting='averaging.window',
               options=tuple(Option(name, label) for name, label in (
                   ('hann', 'Hann'), ('boxcar', 'Rectangular'), ('hamming', 'Hamming'),
                   ('blackman', 'Blackman'), ('blackmanharris', 'Blackman-Harris'),
                   ('flattop', 'Flat top'), ('tukey', 'Tukey'), ('kaiser', 'Kaiser'))))
FRAMES = Param('frames', 'Frames', 'integer', default=1, min=1, step=1,
               setting='averaging.frames')
START = Param('start', 'Start', 'number', default=0.0, unit='s', min=0.0, step=0.1,
              setting='averaging.start')
DETREND = Param('detrend', 'Detrend', 'enum', default='none', setting='averaging.detrend',
                options=(Option('none', 'None'), Option('mean', 'Mean'),
                         Option('linear', 'Linear')))

#: the dragged span of every frame, seconds on the record's clock
SPAN_START = Param('start', 'Span from', 'number', default=0.0, unit='s', step=0.1)
SPAN_STOP = Param('stop', 'Span to', 'number', default=1.0, unit='s', step=0.1)
#: where the span ended before the drag, which tells a left edge dragged from a slide;
#: negative when not known
SPAN_WAS = Param('was_stop', 'Span ended at', 'number', default=-1.0, unit='s', step=0.1)

PASS = Param('kind', 'Filter', 'enum', default='low-pass', setting='filtering.kind',
             options=(Option('low-pass', 'Low-pass'), Option('high-pass', 'High-pass'),
                      Option('band-pass', 'Band-pass')))
LOW = Param('low', 'Low edge', 'number', default=10.0, unit='Hz', min=0.0, step=10.0,
            setting='filtering.low',
            shown_with=('kind', 'high-pass', 'band-pass'))
HIGH = Param('high', 'High edge', 'number', default=1000.0, unit='Hz', min=0.0,
             step=10.0, setting='filtering.high',
             shown_with=('kind', 'low-pass', 'band-pass'))
ORDER = Param('order', 'Order', 'integer', default=4, min=1, max=12, step=1,
              setting='filtering.order')
FILTER_KEEP = Param('keep', 'Add the filtered record (else the preview)', 'boolean',
                    default=False)

CUT_START = Param('start', 'Start', 'number', default=0.0, unit='s', step=0.1,
                  setting='truncation.start')
CUT_STOP = Param('stop', 'Stop', 'number', default=1.0, unit='s', step=0.1,
                 setting='truncation.stop')
CUT_KEEP = Param('keep', 'Add the truncated record (else the span is stored)', 'boolean',
                 default=False)
#: the edges are where a drag on the plot let go, not what the form holds: set from the
#: view, and never asked for
CUT_DRAGGED = Param('dragged', 'Edges from a drag on the plot', 'boolean', default=False,
                    in_view=True)


def settings_of(obj: Any) -> dict[str, dict[str, Any]]:
    """The settings an object carries, as the project summary lists them: a
    time history's {'averaging': {...}, 'filtering': {...}, 'truncation':
    {...}}, each present only when set, a time comparison's
    {'time_comparison': {start, stop}}, a geometry's {'rigid': {...}}, and a
    report's {'features': {key:
    on}} for every report feature and its identification fields
    {'identity': {key: text}}. What a `setting` param opens on."""
    from hertzforge.core.report import Report

    if isinstance(obj, Report):
        from hertzforge.report.features import FEATURES
        from hertzforge.report.identity import FIELDS, value

        held = set(obj.features)
        return {'features': {key: key in held for key in FEATURES},
                'identity': {field.key: _text(value(obj, field.key)) for field in FIELDS}}
    out: dict[str, dict[str, Any]] = {}
    if hasattr(obj, 'suggest_mass_properties') and obj.num_nodes:
        out['rigid'] = _rigid_settings(obj.mass_properties or obj.suggest_mass_properties())
    averaging = getattr(obj, 'averaging', None)
    if averaging is not None:
        out['averaging'] = {
            'frame_length': averaging.frame_length, 'overlap': averaging.overlap,
            'window': averaging.window, 'frames': averaging.frames,
            'start': averaging.start, 'detrend': averaging.detrend}
    filtering = getattr(obj, 'filtering', None)
    if filtering is not None:
        out['filtering'] = {'kind': filtering.kind, 'order': filtering.order,
                            **{edge: getattr(filtering, edge) for edge in ('low', 'high')
                               if getattr(filtering, edge) is not None}}
    from hertzforge.core.data import TimeComparison

    if isinstance(obj, TimeComparison):
        out['time_comparison'] = {'start': obj.start, 'stop': obj.stop}
    truncation = getattr(obj, 'truncation', None)
    if truncation is not None:
        out['truncation'] = {'start': truncation.start, 'stop': truncation.stop}
    return out


def _rigid_settings(properties: Any) -> dict[str, Any]:
    """A geometry's reference point, mass and inertia, as the Rigid Modes form opens on."""
    # a centroid's last digits are rounding, and the form would show them
    x, y, z = (float(f'{value:.12g}') for value in properties.point)
    out: dict[str, Any] = {'x': x, 'y': y, 'z': z, 'normalize': properties.mass is not None}
    if properties.mass is not None:
        out['mass'] = properties.mass
        out.update(zip(('ixx', 'iyy', 'izz', 'ixy', 'ixz', 'iyz'), properties.inertia))
    return out


def _text(held: Any) -> str:
    """An identification field as the form shows it: a list of people
    comma-separated."""
    return ', '.join(map(str, held)) if isinstance(held, list) else str(held or '')


def _rate(history: Any) -> float:
    with core_refusals():
        return float(history.sample_rate)


def _shown(history: Any, name: str, params: dict[str, Any]) -> int:
    number = int(params.get('record', 1))
    if not 1 <= number <= history.num_records:
        raise refused(f'{name} has {history.num_records} records; there is no record {number}')
    return number - 1


def _trace(history: Any, name: str, record: int, regions: list[dict],
           filtered: Any = None) -> dict:
    """One record of a history, peak-decimated, with `regions` shaded
    behind it. With `filtered` (the record through a filter) that is
    drawn over the record, the unfiltered record thin behind it."""
    import hertzforge as hz
    from hertzforge.decimate import peak_decimate
    from hertzforge.drawing.viz.waterfall import POINT_BUDGET, waterfall_arrays

    arrays = waterfall_arrays(history, [record], unit_system=hz.SI, exponents=False,
                              component='real')
    x, y = arrays['curves'][0]
    label = history.record_label(record)
    if filtered is None:
        lines = [v.series(label, 'measured', x, y)]
    else:
        fx, fy = peak_decimate(np.asarray(history.abscissa, dtype=float), filtered,
                               POINT_BUDGET)
        lines = [v.series(f'{label}, filtered', 'measured', fx, fy),
                 v.series(f'{label}, as recorded', 'drive', x, y)]
    return v.spectrum(f'{name}, {label}', *axes(history, record, 'real', arrays), lines,
                      regions=regions)


#: how many points a frame's window is drawn with: it is smooth, so this only has to be
#: finer than the eye at the width of a frame
WINDOW_POINTS = 33


def span_region(name: str, averaging: Any, rate: float, origin: float,
                samples: int | None = None) -> dict:
    """The span of every frame, dragged on the plot: its middle slides the
    frames along the record and an edge adds or removes frames
    (`project.drag_averaging`, which keeps whole frames). The drag carries the
    frame, overlap, window and detrend drawn, so frames typed into the form and
    not yet stored are the ones dragged."""
    bounds = averaging.frame_bounds(rate, origin)
    held = {'source': name, 'frame_length': int(averaging.frame_length),
            'overlap': float(averaging.overlap), 'window': averaging.window,
            'detrend': averaging.detrend, 'was_stop': float(bounds[-1][1])}
    snap = None if samples is None else {
        'frame': averaging.frame_length / rate, 'hop': averaging.hop / rate,
        'low': origin, 'high': origin + samples / rate}
    return v.region(bounds[0][0], bounds[-1][1], 'span',
                    'Drag to slide the frames; drag an edge for more or fewer',
                    v.dragging('project.drag_averaging', held, 'start', 'stop'), snap=snap)


def frame_regions(averaging: Any, rate: float, origin: float) -> list[dict]:
    """The frames spectra are averaged from, each a region carrying its
    window's weights and its row among the frames it overlaps
    (`Averaging.levels`); one span over all of them when there are too
    many to see."""
    from hertzforge.core.averaging import window_shape

    bounds = averaging.frame_bounds(rate, origin)
    if len(bounds) > MOST_FRAMES_SHADED:
        return [v.region(bounds[0][0], bounds[-1][1], 'frame',
                         f'{len(bounds)} frames, {low_to_high(bounds[0][0], bounds[-1][1]):g} s')]
    levels, rows = averaging.levels(rate)
    n = int(averaging.frame_length)
    shape = np.asarray(window_shape(averaging.window, n, averaging.window_parameter),
                       dtype=float)
    at = np.linspace(0, n - 1, min(WINDOW_POINTS, n)).astype(int)
    peak = float(shape.max())
    # as the shading weighs the record: a flat top's small negative lobes draw as none
    weights = [round(float(w), 4)
               for w in np.clip(shape[at] / peak if peak > 0 else shape[at], 0.0, 1.0)]
    return [v.region(a, b, 'frame', f'Frame {k + 1}, {low_to_high(a, b):g} s',
                     window=weights, level=levels[k], rows=rows)
            for k, (a, b) in enumerate(bounds)]


def averaging_regions(name: str, history: Any, averaging: Any = None) -> list[dict]:
    """What draws an averaging on a history's plot: its frames, then the
    span that drags them. `averaging` is the history's own when None."""
    averaging = history.averaging if averaging is None else averaging
    rate = _rate(history)
    origin = float(history.abscissa[0])
    return frame_regions(averaging, rate, origin) + [
        span_region(name, averaging, rate, origin, len(history.abscissa))]


def _averaging_reading(name: str, history: Any) -> dict:
    averaging = history.averaging
    rate = _rate(history)
    samples = len(history.abscissa)
    most = averaging.most_frames(samples, rate)
    rows = [
        v.row('Frame', averaging.frame_length / rate, 's', 'info'),
        v.row('Line spacing', rate / averaging.frame_length, 'Hz', 'info'),
        v.row('Frames averaged', float(averaging.frames), '', 'info'),
        v.row('Frames that fit', float(most), '',
              'pass' if averaging.frames <= most else 'fail'),
        v.row('From', averaging.start, 's', 'info'),
        v.row('To', averaging.stop(rate), 's', 'info'),
        v.row('Window', averaging.window, None, 'info'),
    ]
    from hertzforge.core.averaging import chi_square_factors

    dof = averaging.statistical_dof()
    low, high = chi_square_factors(dof.equivalent, 0.90)
    rows += [
        v.row('DOF (2n)', float(dof.nominal), '', 'info'),
        v.row('Equivalent DOF', dof.equivalent, '', 'info'),
        v.row('90 % band, low', 10.0 * float(np.log10(low)), 'dB', 'info'),
        v.row('90 % band, high', 10.0 * float(np.log10(high)), 'dB', 'info'),
    ]
    return v.reading(f'Averaging of {name}', rows)


def _own_averaging(project: Any, name: str) -> None:
    """Refuse an averaging for a history of transformed responses: it is
    framed as the recording it was made from, and takes that recording's
    averaging (`Project.follow_averaging`)."""
    source = project.transformed_from(name)
    if source is not None:
        raise refused(f'{name} takes its averaging from {source}, which its rows are '
                      f'computed from; set it on {source}')


def _store_averaging(project: Any, name: str, averaging: Any) -> None:
    """An averaging stored on a history and journaled, and given to the
    histories of transformed responses made from it."""
    with core_refusals():
        project.check_not_issued(name)
    project[name].averaging = averaging
    project.record_setting(name, 'averaging', averaging)
    # journaled as the call a script makes after assigning one, and only
    # where there is something to follow
    if any(project.transformed_from(other) == name for other in project.names):
        project.follow_averaging(name)


def set_averaging(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_averaging`: the frames a history's spectra are averaged
    from. Refused when the record cannot hold them, and for a history of
    transformed responses, which takes its recording's."""
    from hertzforge.core.averaging import Averaging

    name = params['source']
    _own_averaging(project, name)
    history = project[name]
    with core_refusals():
        averaging = Averaging(params['frame_length'], params['overlap'],
                              params['window'], params['frames'], params['start'],
                              params['detrend'], start_set=True)
    if not averaging.fits(len(history.abscissa), _rate(history)):
        most = averaging.most_frames(len(history.abscissa), _rate(history))
        raise refused(f'{name} holds {most} such frames from {averaging.start:g} s, '
                      f'not {averaging.frames}')
    record = _shown(history, name, params)
    _store_averaging(project, name, averaging)
    return [_trace(history, name, record, averaging_regions(name, history)),
            _averaging_reading(name, history)]


def spanned(averaging: Any, rate: float, origin: float, samples: int,
            start: float, stop: float, was_stop: float | None = None) -> Any:
    """`averaging` moved to the span `start` to `stop`, seconds on the record's
    clock, with as many whole frames as the span holds, at least one. It starts
    where the span does, unless the span still ends at `was_stop`, where it
    ended before the drag: then its left edge was the one dragged, so the end
    stays and whole frames are added or removed at the start. A span slid past
    the end of the record is slid back until its frames fit, and one dragged
    longer than the record keeps the frames that fit."""
    from dataclasses import replace

    n, hop = int(averaging.frame_length), int(averaging.hop)
    first = max(round((float(start) - origin) * rate), 0)
    last = round((float(stop) - origin) * rate)
    length = last - first
    # a slid span comes back a sample short or long of its frames; that is not a frame lost
    frames = 1 + max(length - n + min(2, hop - 1), 0) // hop
    if was_stop is not None and abs(float(stop) - float(was_stop)) * rate < 1.5:
        # the left edge dragged: the frames end where they did
        frames = max(min(frames, 1 + max(last - n, 0) // hop), 1)
        first = max(last - n - (frames - 1) * hop, 0)
    moved = replace(averaging, start=first / rate, frames=frames, start_set=True)
    if not moved.fits(samples, rate):
        first = min(first, max(samples - moved.span, 0))
        moved = replace(moved, start=first / rate)
    if not moved.fits(samples, rate):
        moved = replace(moved, frames=max(moved.most_frames(samples, rate), 1))
    return moved


def drag_averaging(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.drag_averaging`: a history's frames after their span was
    dragged on its plot to `start` and `stop`, seconds on the record's clock
    (`spanned`), with the frame length, overlap, window and detrend the plot drew.
    A span that still ends at `was_stop` had its left edge dragged."""
    from hertzforge.core.averaging import Averaging

    name = params['source']
    _own_averaging(project, name)
    history = project[name]
    with core_refusals():
        drawn = Averaging(params['frame_length'], params['overlap'], params['window'], 1,
                          0.0, params['detrend'], start_set=True)
    rate = _rate(history)
    moved = spanned(drawn, rate, float(history.abscissa[0]),
                    len(history.abscissa), params['start'], params['stop'],
                    params['was_stop'] if params['was_stop'] >= 0 else None)
    if not moved.fits(len(history.abscissa), rate):
        raise refused(f'{name} is shorter than one frame of {moved.frame_length} samples')
    _store_averaging(project, name, moved)
    return [_averaging_reading(name, history)]


def detect_averaging(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.detect_averaging`: the steady stretch of a history found
    and as many frames as fit in it (`TimeHistory.suggest_averaging`),
    keeping the frame, window and overlap it already has."""
    name = params['source']
    _own_averaging(project, name)
    history = project[name]
    record = _shown(history, name, params)
    with core_refusals():
        found = history.suggest_averaging()
    _store_averaging(project, name, found)
    return [_trace(history, name, record, averaging_regions(name, history)),
            _averaging_reading(name, history)]


#: a pass-band edge let go on the plot is taken to this many figures
EDGE_FIGURES = 3


def _filtering(history: Any, params: dict[str, Any]) -> Any:
    """The filter a form's fields describe: a low-pass takes the high edge, a
    high-pass the low edge and a band-pass both. Refused when an edge is not
    below half the sample rate, or the core will not take it."""
    from hertzforge.core.filters import Filtering

    edges = {'low-pass': {'high': params['high']},
             'high-pass': {'low': params['low']},
             'band-pass': {'low': params['low'], 'high': params['high']}}[params['kind']]
    nyquist = _rate(history) / 2
    for edge, hz in edges.items():
        if not hz < nyquist:
            raise refused(f'the {edge} edge ({hz:g} Hz) must be below half the '
                          f'sample rate ({nyquist:g} Hz)')
    with core_refusals():
        return Filtering(order=params['order'], **edges)


def band_regions(name: str, filtering: Any, record: int, bottom: float, top: float,
                 more: str = '') -> list[dict]:
    """What draws a filter's pass band on a frequency plot that runs from
    `bottom` to `top`: the stop band on each side shaded, then the pass band,
    its edges dragged (`project.set_filter`, the fields of whose form take
    them). A low-pass has its high edge to drag and a high-pass its low edge,
    each alone; a band-pass has both, and its middle slides it. The band
    carries the plot's ends (`within`), so an edge stays on the plot and the
    stop bands follow it while it is dragged, and the reading that draws the
    filter's response at the edges as they stand (`live`,
    `project.filter_response`). `record` is the record drawn, from 1."""
    low = bottom if filtering.low is None else filtering.low
    high = top if filtering.high is None else filtering.high
    held = {'source': name, 'kind': filtering.kind, 'order': filtering.order, 'record': record}
    regions = [v.region(a, b, 'cut', label) for a, b, label in (
        (bottom, low, f'Stop band, below {low:g} Hz'),
        (high, top, f'Stop band, above {high:g} Hz')) if b > a]
    only = {'low-pass': 'high', 'high-pass': 'low', 'band-pass': None}[filtering.kind]
    said = {'low-pass': 'Pass band. Drag its edge',
            'high-pass': 'Pass band. Drag its edge',
            'band-pass': 'Pass band. Drag an edge, or the middle to slide it'}[filtering.kind]
    regions.append(v.region(
        low, high, 'span', said,
        v.dragging('project.set_filter', {**held, **({'more': more} if more else {})},
                   'low', 'high', only=only,
                   live={'op': 'project.filter_response', 'params': held}),
        within=(bottom, top), figures=EDGE_FIGURES))
    return regions


def _through(history: Any, name: str, record: int, filtering: Any) -> tuple[Any, Any]:
    """(the record alone, the same record through the filter): what Apply
    makes of it, by the function Apply calls (`TimeHistory.filter`)."""
    one = history.kept([record])
    try:
        return one, one.filter(filtering)
    except ValueError as error:
        # the core numbers the record in the history it was handed, which holds one
        said = str(error).replace('record 1 ', f'record {record + 1} ', 1)
        raise refused(f'{name}: {said}') from None


def filter_spectrum(name: str, history: Any, record: int, filtering: Any,
                    more: str = '') -> tuple[dict, list[dict]]:
    """(view, rows) of a filter on one record in frequency: the record's
    amplitude spectrum as recorded and through the filter, and the filter's
    response over them (`filters.response`, the zero-phase response the
    record is given, read at the spectrum's own lines), drawn from the
    tallest line of the record down, so its 0 dB lies on that line and the
    axis's decades are its decibels, 20 to the decade. The pass band is a
    span to drag (`band_regions`). A record with nothing above zero has the
    response alone, from 1, and the rows say so."""
    from hertzforge.core.filters import response

    one, through = _through(history, name, record, filtering)
    with core_refusals():
        recorded, passed = one.amplitude_spectrum(), through.amplitude_spectrum()
    f = np.asarray(recorded.frequencies, dtype=float)
    lines = f > 0
    f = f[lines]
    before = np.asarray(recorded.amplitude[0], dtype=float)[lines]
    after = np.asarray(passed.amplitude[0], dtype=float)[lines]
    _f, decibels = response(filtering, _rate(history), frequencies=f)
    label = history.record_label(record)
    seen = v.can_draw(before, above_zero=True)
    rows = []
    if seen.any():
        peak = float(before[seen].max())
        floor = float(before[seen].min())
    else:
        peak, floor = 1.0, 1e-6
        rows.append(v.row('Note', f'{label} is zero on every line above 0 Hz, so only the '
                          "filter's response is drawn", None, 'warn'))
    # a record's mean is at 0 Hz, which a log axis does not hold, but the window spreads it onto
    # the lines just above: there it reads as a tone that is not in the record
    leveled = np.asarray(recorded.leveled[0], dtype=float)[lines]
    if before[0] > 0 and before[0] > 2.0 * leveled[0]:
        # in words alone: a number said here would stay in SI while the plot beside it is
        # drawn in the display units
        rows.append(v.row('Note', f"{label}'s mean reads on the first lines above 0 Hz under "
                          f'the {recorded.window} window: a peak there is the mean, and a '
                          'high-pass takes it out', None, 'warn'))
    gain = peak * 10.0 ** (decibels / 20.0)
    # the response and the filtered record are drawn down to a tenth of the record's own
    # floor: below it there is nothing of the record to read them against, and curves that
    # fall to -240 dB would stretch the axis until the record was a line along its top
    least = floor * 0.1
    # every curve on the same lines, a gap where it is not drawn: the plot then takes new
    # curves in place while an edge is dragged, where curves of another length would have it
    # built again under the pointer
    drawn = [v.series(f'{label}, as recorded', 'drive', f, np.where(seen, before, np.nan)),
             v.series(f'{label}, filtered', 'measured', f,
                      np.where(np.isfinite(after) & (after >= least), after, np.nan)),
             v.series("Filter's response, 0 dB at the tallest line", 'reference', f,
                      np.where(gain >= least, gain, np.nan))]
    unit = unit_text(str(one.ordinate_dim[0]))
    view = v.spectrum(f'{name}, {label}: {filtering.describe()}, order {filtering.order}',
                      v.axis('Frequency', 'Hz', 'log'), v.axis('Amplitude, peak', unit, 'log'),
                      drawn, link='frequency',
                      regions=band_regions(name, filtering, record + 1, float(f[0]),
                                           float(f[-1]), more))
    # the last line is half the sample rate, which no edge may reach: an edge stops a line short
    view['regions'][-1]['within']['high'] = float(f[-2])
    for edge, hz in (('low', filtering.low), ('high', filtering.high)):
        if hz is not None:
            _at, at_edge = response(filtering, _rate(history), frequencies=[hz])
            rows.append(v.row(f'Response at the {edge} edge', float(at_edge[0]), 'dB', 'info'))
    return view, rows


def spectra_stage(name: str, history: Any, record: int, regions: list[dict]) -> dict | None:
    """Every channel's amplitude spectrum on a stage, the channels of the
    quantity `record` holds, with `regions` across it: the pass band dragged
    by the handles on the floor, as it is on the flat plot. None when the
    spectra cannot be read, which the flat plot's refusal has said."""
    try:
        spectrum = history.amplitude_spectrum()
    except ValueError:
        return None
    f = np.asarray(spectrum.frequencies, dtype=float)
    lines = f > 0
    quantity = spectrum.ordinate_dim[record]
    rows = [k for k in range(len(spectrum.response_dof)) if spectrum.ordinate_dim[k] == quantity]
    curves = []
    for k in rows:
        level = np.asarray(spectrum.amplitude[k], dtype=float)[lines]
        # a line at zero has no place on a log axis: a gap
        curves.append((f[lines], np.where(v.can_draw(level, above_zero=True), level, np.nan)))
    title = f'{name}: amplitude spectra'
    if len(rows) < len(spectrum.response_dof):
        title += f' ({len(spectrum.response_dof) - len(rows)} of another quantity left out)'
    stage = v.waterfall(title, v.axis('Frequency', 'Hz', 'log'),
                        v.axis('Amplitude, peak', unit_text(str(quantity)), 'log'),
                        [spectrum.label(k) for k in rows], curves,
                        (float(f[lines][0]), float(f[lines][-1])))
    stage['regions'] = [dict(region) for region in regions]
    return stage


def filter_response(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.filter_response`: a filter on one record in frequency, and
    nothing else (`filter_spectrum`): its spectrum as recorded and through
    the filter, and the filter's response. It changes nothing. The shell runs
    it while a pass-band edge is being dragged, so the curves follow the
    edge."""
    name = params['source']
    history = project[name]
    record = _shown(history, name, params)
    view, _rows = filter_spectrum(name, history, record, _filtering(history, params))
    return [view]


def set_filter(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_filter`: a time history's filter, set and applied in
    one place (Set Filter and Apply Filter were two actions for one thing). A
    low-pass takes the high edge, a high-pass the low edge and a band-pass
    both. Without `keep` it is a preview that changes nothing: the picked
    record's spectrum as recorded and through the filter, with the filter's
    response over them and the pass band to drag (`filter_spectrum`), the
    record in time as recorded and as the filter would leave it, and every
    channel's spectrum on a stage with the same pass band to drag. With
    `keep` the settings are stored on the history and the filtered history is
    added (`Project.filter_data`), every channel at zero phase. With several
    histories picked (`more`) the first is previewed, and Apply filters each
    the same way into a group of their own (`Project.filter_histories`)."""
    name = params['source']
    history = project[name]
    filtering = _filtering(history, params)
    record = _shown(history, name, params)
    more = more_histories(params)
    if params.get('keep'):
        with core_refusals():
            project.check_not_issued(name)
        history.filtering = filtering
        project.record_setting(name, 'filtering', filtering)
        if more:
            return derived_set(project, lambda: project.filter_histories(name, *more,
                                                                         filtering=filtering))
        from .ops_project import _derived

        return _derived(project, lambda: project.filter_data(name))
    view, read = filter_spectrum(name, history, record, filtering, params.get('more', ''))
    # the preview is what Apply will make of this record: the same design, zero phase
    _one, through = _through(history, name, record, filtering)
    rows = [v.row('Filter', filtering.describe(), None, 'info'),
            v.row('Order', float(filtering.order), '', 'info'), *read]
    if more:
        rows.append(v.row('Histories', f'{name} and {len(more)} more, each filtered by Apply',
                          None, 'info'))
    stage = spectra_stage(name, history, record, view['regions'])
    return [view, _trace(history, name, record, [], filtered=np.real(through.ordinate[0])),
            *([stage] if stage is not None else []),
            v.reading(f'Filter of {name}', rows)]


def _ends(history: Any) -> tuple[float, float]:
    """The times of a record's first and last samples."""
    return float(history.abscissa[0]), float(history.abscissa[-1])


def dragged_span(history: Any, start: float, stop: float) -> tuple[float, float]:
    """A span let go on the plot, as a truncation takes it: each edge at the
    time of the sample nearest it, so the span is inside the record and says
    the samples it keeps, and at least two samples long. A pointer is let go
    at a pixel, which is many samples wide and may lie past the record's end;
    the time it reads to twelve figures is not one anyone chose."""
    times = np.asarray(history.abscissa, dtype=float)
    if times.size < 2:
        raise refused('the record holds fewer than two samples, so there is no span to keep')

    def nearest(at: float) -> int:
        above = int(np.clip(np.searchsorted(times, at), 1, times.size - 1))
        return above - 1 if at - times[above - 1] <= times[above] - at else above

    low, high = nearest(float(start)), nearest(float(stop))
    if high <= low:
        high = min(low + 1, times.size - 1)
        low = high - 1
    return float(times[low]), float(times[high])


def truncation_said(history: Any, truncation: Any) -> str:
    """A truncation in words, with how much of the record it keeps."""
    first, last = _ends(history)
    times = np.asarray(history.abscissa, dtype=float)
    kept = int(np.count_nonzero((times >= truncation.start) & (times <= truncation.stop)))
    if truncation.start <= first and truncation.stop >= last:
        return (f'the whole record, {low_to_high(first, last):g} s: drag an edge of the span, or '
                'type a start or a stop')
    return (f'{truncation.describe()}: {truncation.stop - truncation.start:g} s of '
            f'{last - first:g} s, {kept:,} of {times.size:,} samples')


def truncation_regions(name: str, history: Any, truncation: Any, record: int = 1) -> list[dict]:
    """What draws a truncation on a history's plot: each end it cuts, shaded,
    then the span it keeps, an edge dragged or the middle slid
    (`project.set_truncation` with `dragged`). The span carries the record's
    ends (`within`), so it stays on the record while it is dragged and the
    cut ends follow it. `record` is the record a typed form's own trace is
    drawn on, from 1, which the drag carries back."""
    first, last = _ends(history)
    start, stop = truncation.start, truncation.stop
    regions = [v.region(a, b, 'cut', label) for a, b, label in (
        (first, start, f'Cut, {low_to_high(first, start):g} s'),
        (stop, last, f'Cut, {low_to_high(stop, last):g} s')) if b > a]
    regions.append(v.region(
        start, stop, 'span', 'Kept. Drag an edge, or the middle to slide it',
        v.dragging('project.set_truncation', {'source': name, 'record': record, 'dragged': True},
                   'start', 'stop'), within=(first, last)))
    return regions


def set_truncation(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_truncation`: a time history's truncation, set and applied
    in one place, as its filter is. The span is on the record's own clock and
    inside it, and is stored on the history either way. Without `keep` the
    picked record is drawn with the ends that would be cut shaded and the kept
    span to drag; with it the truncated history is added
    (`Project.truncate_data`), every channel cut at the same two times. A
    span that keeps the whole record is refused then, since nothing would be
    cut. With `dragged` the edges are where a drag on the plot let go, and
    each is taken to the sample nearest it (`dragged_span`)."""
    from hertzforge.core.truncate import Truncation

    name = params['source']
    history = project[name]
    first, last = _ends(history)
    start, stop = params['start'], params['stop']
    if params.get('dragged'):
        start, stop = dragged_span(history, start, stop)
    if start < first or stop > last:
        raise refused(f'{name} runs from {first:g} s to {last:g} s; the span '
                      f'{start:g} to {stop:g} s is not inside it')
    record = _shown(history, name, params)
    with core_refusals():
        truncation = Truncation(start, stop)
    if params.get('keep') and start <= first and stop >= last:
        raise refused(f'the span is the whole of {name}, so nothing would be cut: drag an '
                      'edge of the span on the plot, or type a start or a stop')
    with core_refusals():
        project.check_not_issued(name)
    history.truncation = truncation
    project.record_setting(name, 'truncation', history.truncation)
    if params.get('keep'):
        from .ops_project import _derived

        return _derived(project, lambda: project.truncate_data(name))
    times = np.asarray(history.abscissa, dtype=float)
    kept = int(np.count_nonzero((times >= start) & (times <= stop)))
    return [_trace(history, name, record, truncation_regions(name, history, truncation,
                                                             record + 1)),
            v.reading(f'Truncation of {name}', [
        v.row('From', start, 's', 'info'), v.row('To', stop, 's', 'info'),
        v.row('Kept', stop - start, 's', 'info'),
        v.row('Samples kept', f'{kept:,} of {times.size:,}', None, 'info')])]


OPERATIONS = (
    Operation(
        id='project.set_averaging', title='Averaging', workspace='signals', everywhere=True,
        summary='The frames a time history\'s spectra are averaged from: their '
                'length, overlap, window, number and start.',
        params=(HISTORY, FRAME, OVERLAP, WINDOW, FRAMES, START, DETREND, SHOWN),
        outputs=('spectrum', 'reading'), run=set_averaging, edits=True),
    Operation(
        id='project.drag_averaging', title='Drag Averaging', workspace='signals', everywhere=True,
        summary='A time history\'s frames after their span was dragged on its plot: '
                'slid along the record, or made more or fewer.',
        params=(HISTORY, FRAME, OVERLAP, WINDOW, DETREND, SPAN_START, SPAN_STOP, SPAN_WAS),
        outputs=('reading',), run=drag_averaging,
        edits=True),
    Operation(
        id='project.detect_averaging', title='Detect Averaging', workspace='signals', everywhere=True,
        summary='The steady stretch of a time history found, and as many frames '
                'as fit in it, keeping its frame length, window and overlap.',
        params=(HISTORY, SHOWN), outputs=('spectrum', 'reading'), run=detect_averaging, edits=True),
    Operation(
        id='project.set_filter', title='Filter', workspace='signals', everywhere=True,
        summary='A time history filtered to a pass band at zero phase. The plot draws the '
                'filter\'s response over a record\'s spectrum: drag the edges of the pass '
                'band on it, or type them, and Apply adds the filtered history. With several '
                'histories picked, the first is drawn and each is filtered into a group of '
                'their own.',
        params=(HISTORY, PASS, LOW, HIGH, ORDER, SHOWN, MORE, FILTER_KEEP),
        outputs=('spectrum', 'reading', 'waterfall'), run=set_filter, edits=True,
        edits_when=lambda params: params['keep'], commits='keep', previews=True,
        previews_in_place=True),
    Operation(
        id='project.filter_response', title='Filter Response', workspace='signals',
        everywhere=True,
        summary='A filter on one record in frequency: its spectrum as recorded and through '
                'the filter, with the filter\'s response over them. It changes nothing, and '
                'is what the Filter plot draws while an edge of the pass band is dragged.',
        params=(HISTORY, PASS, LOW, HIGH, ORDER, SHOWN), outputs=('spectrum',),
        run=filter_response),
    Operation(
        id='project.set_truncation', title='Truncation', workspace='signals', everywhere=True,
        summary='A time history cut to a span of its record: drag the span\'s edges on the '
                'plot, or type its start and stop, and Apply adds the truncated history.',
        params=(HISTORY, CUT_START, CUT_STOP, SHOWN, CUT_DRAGGED, CUT_KEEP),
        outputs=('spectrum', 'reading', 'waterfall'), run=set_truncation, edits=True,
        commits='keep'),
)
