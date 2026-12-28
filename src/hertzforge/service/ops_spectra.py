"""Readings of spectra, FRFs and cross-spectral densities shown beside the
object they read: a tone at a frequency, the
transmissibility behind an FRF, the confidence band of an averaged PSD,
the partial coherence behind a multiple coherence, what a rigid-body
transformation leaves, the field limit over a set, the octave bands a
PSD would make, a sine tone read as a profile, and an FRF set's CMIF and
drive points. Each reads what exists and adds nothing to the project.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from hertzforge.core.band_cover import MEAN_SQUARE
from hertzforge.core.derivation import being_replayed
from hertzforge.core.ranges import hertz, low_to_high
from hertzforge.core.wording import NOT_WHERE_NO_GAUGE, agreeing, count_of, few_said, joined

from . import display_units
from . import views as v
from .descriptors import Operation, Option, Param
from .op_progress import Passed, hook
from .ops_environment import INSIDE, step_of
from .ops_project import COMPONENT, picked_records, picks_param
from .ops_sine_shock import _record
from .ops_specify import (
    BAND_RULE,
    BAND_RULE_TITLE,
    BREAKPOINTS,
    CONFIDENCE,
    COVERAGE,
    FROM,
    KEEP,
    MARGIN,
    OVERSHOOT,
    RMS,
    SIGMA,
    STATISTIC,
    TO,
    K,
    counted,
    drawn_sources,
    limit_settings,
    looked_at,
)
from .parsing import parse_optional_picks
from .protocol import core_refusals, of_param, refused
from .same_record import counted_once
from .waterfalls import unit_text

PSD = Param('spectrum', 'Spectrum', 'enum', options_from='objects:psd')
DENSITY = Param('spectrum', 'Spectrum', 'enum', options_from='objects:psd|specification')
FRF = Param('frf', 'FRF', 'enum', options_from='objects:frf')
COHERENCE = Param('coherence', 'Multiple coherence', 'enum',
                  options_from='objects:multiple_coherence')
TRANSFORMED = Param('density', 'Transformed density', 'enum', options_from='objects:psd')
MEASURED = Param('source', 'Measured', 'enum', options_from='objects:psd|srs')
SINE = Param('specification', 'Sine specification', 'enum',
             options_from='objects:sine_sweep_specification')
DIAGONAL = Param('data', 'FRF or CPSD', 'enum', options_from='objects:frf|psd|specification')
RECORD = Param('record', 'Record', 'integer', default=1, min=1, step=1)
OCTAVE_KEEP = Param('keep', 'Add the banded object (else the preview)', 'boolean',
                    default=False)
RECORDS = Param('records', 'Records (blank: all)', 'string', default='')
#: the spectra banded with the first, by the same settings; blank is the first alone
BANDED_WITH = Param('more', 'And these, banded alike', 'string',
                    default='', multiline=True)
AT = Param('frequency', 'At', 'number', default=None, unit='Hz', min=0.0, step=1.0)
TONE_WINDOW = Param('window', 'Window', 'enum', default='averaged', options=(
    Option('averaged', 'As averaged'), Option('hann', 'Hann'), Option('flattop', 'Flat top'),
    Option('boxcar', 'Rectangular'), Option('hamming', 'Hamming'),
    Option('blackman', 'Blackman'), Option('blackmanharris', 'Blackman-Harris'),
    Option('tukey', 'Tukey'), Option('kaiser', 'Kaiser')))
WINDOW_NUMBER = Param('parameter', 'Alpha or beta', 'number', default=None, min=0.0,
                      max=40.0, step=0.05)
LEVEL = Param('level', 'Confidence', 'enum', default=0.9,
              options=(Option(0.9, '90 %'), Option(0.95, '95 %')))
DOF = Param('dof', 'Equivalent DOF', 'number', default=0.0, min=0.0, max=1.0e6, step=1.0)
BANDS = Param('per_octave', 'Spacing', 'enum', default=6, options=tuple(
    Option(n, 'Full octave' if n == 1 else f'1/{n} octave') for n in (1, 2, 3, 6, 12, 24)))
TONE = Param('tone', 'Tone', 'string', default='')
CONTROL = Param('control', 'Control channel', 'string', default='')
SLOPE = Param('slope_tolerance', 'Slope within', 'number', default=0.3, unit='dB/oct',
              min=0.0, max=6.0, step=0.1)
OWN_LEVEL = Param('interpolated', "Tone's own level", 'boolean', default=True)

FREQUENCY = v.axis('Frequency', 'Hz', 'linear')
LOG_FREQUENCY = v.axis('Frequency', 'Hz', 'log')


def _shaped(name: str, role: Any, data: Any, record: int) -> dict:
    """One record of a density drawn, lines
    off the log axis left out."""
    f, y = v.drawable_points(data.abscissa, np.abs(np.asarray(data.ordinate[record])),
                             positive=True, x_above_zero=True)
    return v.shaped(name, role, data, f, y)


def _amplitude_quantity(dimension: str) -> str | None:
    from hertzforge.core.data import channel_quantities
    from hertzforge.units import UNKNOWN

    return None if dimension == UNKNOWN else channel_quantities(dimension)[0]


def tone_readout(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tone_readout`: the tone nearest a frequency read off one
    record of an autospectrum (`Psd.read_tone`): the amplitude and rms, the spike beside the height
    it would have on a line, the floor, the line spacing and the window's
    noise bandwidth. The window is the one the spectrum was averaged with
    (`Project.averaging_of`) unless one is chosen, and Hann, said to be
    assumed, when nothing records one. With no frequency given the
    reading starts on the tallest
    line off DC."""
    name = params['spectrum']
    psd = project[name]
    record = _record(psd, params['record'], name)
    if not psd.can_read_tone(record):
        raise refused(psd.tone_refusal(record))
    averaging = project.averaging_of(name)
    chosen = params['window']
    if chosen != 'averaged':
        window, parameter, source = chosen, params['parameter'] or None, 'chosen'
    elif averaging is not None:
        window, parameter, source = averaging, None, 'the averaging'
    else:
        window, parameter, source = 'hann', None, 'assumed'
    f = np.asarray(psd.abscissa, dtype=float)
    # blank, or 0 as the shell sends a number left empty: where the cursor starts
    frequency = params['frequency']
    if not frequency or not f[0] <= frequency <= f[-1]:
        values = np.abs(np.asarray(psd.ordinate[record]))[1:]
        finite = np.isfinite(values)
        frequency = (float(f[1 + int(np.argmax(np.where(finite, values, -np.inf)))])
                     if finite.any() else float(f[len(f) // 2]))
    with core_refusals():
        reading = psd.read_tone(frequency, record, window=window, parameter=parameter,
                                warn=False)
    channel = str(psd.response_dof[record])
    quantity = _amplitude_quantity(str(psd.ordinate_dim[record]))
    unit = None if quantity is None else unit_text(quantity)
    said = display_units.words_in(quantity) if unit else ('', 1.0)
    density = unit_text(str(psd.ordinate_dim[record]))
    window_name = reading.window if chosen == 'averaged' else chosen
    rows = [v.row('Window from', f'{source} ({window_name})', None, 'info'),
            v.row('Channel', channel, None, 'info'),
            v.row('Tone at', reading.frequency, 'Hz', 'info'),
            v.row('Tone', float(reading.amplitude) if reading.amplitude else 'none',
                  unit if reading.amplitude else None, 'info'),
            v.row('Tone rms', reading.rms, unit, 'info'),
            v.row('Spike', float(reading.spike), density, 'info'),
            v.row('On a line', float(reading.on_line + reading.floor), density, 'info'),
            v.row('Floor', float(reading.floor), density, 'info'),
            v.row('Line spacing', float(reading.spacing), 'Hz', 'info'),
            v.row('Bandwidth', float(reading.noise_bandwidth), 'lines', 'info'),
            v.row('Off its line', abs(float(reading.offset)), 'of a line',
                  'warn' if reading.between_lines else 'info')]
    rows += v.notes(reading.notes_in(*said), 'warn')
    lines = [_shaped(psd.record_label(record), 'measured', psd, record)]
    floor = max(float(reading.floor), 0.0)
    top = floor + float(reading.height)
    if floor > 0.0:
        low, high = float(f[reading.lines[0]]), float(f[reading.lines[1]])
        lines += [v.series('Tone, spike above the floor', 'other',
                           [reading.frequency] * 2, [floor, top]),
                  v.series('Floor taken away', 'reference', [low, high], [floor, floor])]
    title = f'Tone readout of {name}, {channel}: ' + reading.describe(*said)
    view = v.spectrum(title, FREQUENCY, v.axis('PSD', density, 'log'), lines,
                      link='frequency')
    return [view, v.reading(f'Tone Readout, {channel}', rows)]


def transmissibility(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.transmissibility`: the ASD-ratio transmissibility behind
    one record of an FRF computed in the project, beside H1 and the band
    H1's random error puts about it (`Project.read_transmissibility`),
    read at the line nearest a frequency. With no frequency given the
    reading starts on the tallest H1
    off DC that the input accounts for at least half of."""
    name = params['frf']
    frf = project[name]
    record = _record(frf, params['record'], name)
    with core_refusals():
        reading = project.read_transmissibility(name, record)
    estimator = str(project.provenance.get(name, {}).get('params', {}).get('method', ''))
    f = np.asarray(reading.frequency, dtype=float)
    # blank, or 0 as the shell sends a number left empty: where the cursor starts
    frequency = params['frequency']
    if not frequency or not f[0] <= frequency <= f[-1]:
        values = reading.magnitude[1:]
        finite = np.isfinite(values) & (reading.coherence[1:] >= 0.5)
        frequency = (float(f[1 + int(np.argmax(np.where(finite, values, -np.inf)))])
                     if finite.any() else float(f[len(f) // 2]))
    point = reading.at(frequency)
    unit = None if reading.is_transmissibility else unit_text(reading.dimension)
    # two numbers and not a sentence: only a number is taken into the display units
    band = [v.row('Band, low', float(point.lower), unit, 'info')] if point.lower is not None \
        and np.isfinite(point.upper) else []
    if np.isfinite(point.upper):
        band.append(v.row('Band, high', float(point.upper), unit, 'info'))
    else:
        band = [v.row('Band', 'none', None, 'info')]
    rows = [v.row('Channel', f'{reading.response} over {reading.reference}', None, 'info'),
            v.row('FRF drawn', estimator or 'not recorded', None, 'info'),
            v.row('At', point.frequency, 'Hz', 'info'),
            v.row('H1', point.magnitude, unit, 'info'),
            v.row('H1 phase', point.phase, 'deg', 'info'),
            v.row('ASD ratio', point.asd_ratio, unit, 'info')
            if np.isfinite(point.asd_ratio) else v.row('ASD ratio', 'not read', None, 'warn'),
            v.row('Ratio to H1', point.ratio_to_h1_db, 'dB', 'info')
            if np.isfinite(point.ratio_to_h1_db)
            else v.row('Ratio to H1', 'not read', None, 'warn'),
            v.row('Coherence', point.coherence, '', 'info')
            if np.isfinite(point.coherence) else v.row('Coherence', 'not read', None, 'warn'),
            v.row('Random error', 100.0 * point.error, '%', 'info' if point.small else 'warn')
            if np.isfinite(point.error) else v.row('Random error', 'unbounded', None, 'warn'),
            *band,
            v.row('Averages', f'{reading.frames} frames, {reading.averages:.4g} independent',
                  None, 'info')]
    notes = list(reading.notes)
    if not point.small:
        notes.insert(0, 'at this line the random error is past what its expression can '
                        'size: the estimate is poor, by more than the band says')
    if estimator and estimator != 'H1':
        notes.insert(0, f'the FRF drawn is {estimator}; the band and the ratio are against '
                        'H1 from the same frames, drawn with them')
    rows += v.notes(notes)
    lower_edge, upper_edge = reading.band()
    lines = [v.drawable(frf.record_label(record), 'measured', frf.abscissa,
                     np.abs(np.asarray(frf.ordinate[record])), positive=True)]
    if estimator != 'H1':
        lines.append(v.drawable('H1 = Gxy/Gxx', 'other', f, reading.magnitude, positive=True))
    lines += [v.drawable('ASD ratio √(Gyy/Gxx), magnitude only', 'reference', f,
                      reading.asd_ratio, positive=True),
              v.drawable(f'H1 - 1 random error, {reading.averages:.4g} averages', 'tolerance', f,
                      lower_edge, positive=True),
              v.drawable(f'H1 + 1 random error, {reading.averages:.4g} averages', 'tolerance', f,
                      upper_edge, positive=True)]
    said = display_units.words_in(reading.dimension) if unit else ('', 1.0)
    title = (f'{reading.title}, {reading.response} over {reading.reference}: '
             + point.describe(*said))
    view = v.spectrum(title, FREQUENCY, v.axis('FRF magnitude', unit, 'log'), lines,
                      link='frequency')
    return [view, v.reading(f'{reading.title} of {name}', rows)]


def confidence_band(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.confidence_band`: the chi-square band the true spectrum
    lies in about one record of an averaged autospectrum, at 90 or 95 %
    (`Psd.confidence_band`, drawn about the PSD), and what the band is
    (`Psd.confidence_reading`): the degrees of freedom and where they
    came from, and the edges in decibels and as factors. The count is the
    spectrum's own (`Psd.statistical_dof`) unless one is typed; 0 takes
    the spectrum's own."""
    from hertzforge.core.averaging import db_text, dof_text

    name = params['spectrum']
    psd = project[name]
    record = _record(psd, params['record'], name)
    level = float(params['level'])
    typed = params['dof'] or None
    refusal = psd.confidence_refusal()
    if refusal is not None:
        raise refused(refusal)
    if typed is None and psd.statistical_dof is None:
        raise refused(f'{name} does not say what it was averaged over; give the degrees '
                      'of freedom it was averaged to, from the system that computed it')
    with core_refusals():
        lower, upper = psd.confidence_band(level, typed)
        band = psd.confidence_reading(level, typed)[record]
    values = np.real(np.asarray(psd.ordinate[record]))
    if not np.any(np.isfinite(values) & (values > 0.0)):
        raise refused(f'no line of {psd.record_label(record)} is finite and above zero, so '
                      'there is no band to draw or read')
    share = round(level * 100)
    channel = str(psd.response_dof[record])
    rows = [v.row('DOF from', 'typed' if typed is not None else 'the averaging', None, 'info'),
            v.row('Channel', channel, None, 'info'),
            v.row('Equivalent DOF', dof_text(band.dof), None, 'info'),
            v.row('Below', db_text(band.lower_db), None, 'info'),
            v.row('Above', db_text(band.upper_db), None, 'info'),
            v.row('Factors', f'×{band.lower_factor:.3g} to ×{band.upper_factor:.3g}', None,
                  'info'),
            v.row('Note', f'At {share} % confidence the true spectrum lies inside the band at '
                          f'{share} lines in 100; a line outside it is not by itself a fault.',
                  None, 'info')]
    density = unit_text(str(psd.ordinate_dim[record]))
    lines = [_shaped(psd.record_label(record), 'measured', psd, record),
             _shaped(f'{share} % lower bound', 'tolerance', lower, record),
             _shaped(f'{share} % upper bound', 'tolerance', upper, record)]
    view = v.spectrum(f'{name}, {channel}: ' + band.describe(), FREQUENCY,
                      v.axis('PSD', density, 'log'), lines, link='frequency')
    return [view, v.reading(f'Confidence of {name}, {channel}', rows)]


def _coherence_channel(project: Any, name: str, record: int, reading: Any) -> int:
    """Where one record of a multiple coherence is among the responses of
    the reading made from its history. The record names only a DOF, which
    can hold two quantities: its quantity is that of the history's response
    channel in the same place, as `compute_multiple_coherence` wrote them."""
    from hertzforge.core.matrix_checks import channel_labels

    history = project[project.provenance[name]['source']]
    channels = history.response_channels()
    dofs = [str(dof) for dof in project[name].response_dof]
    if [dof for dof, _quantity in channels] != dofs:
        raise refused(f'{name} reads {dofs[record]}, and the responses of {project.provenance[name]['source']} '
                      'are not the ones it was computed from; compute it again')
    labels = channel_labels([*history.reference_channels(), *channels])
    return reading.responses.index(labels[len(labels) - len(channels) + record])


def partial_coherence(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.partial_coherence`: which reference explains one response
    once the others are removed, and whether the references were
    independent (`Project.read_partial_coherence`), behind a multiple
    coherence computed in the project. Drawn as
    three plots on one frequency axis: the multiple coherence over each
    reference's partial coherence, the coherence between the references,
    and the principal references' powers as shares of the first."""
    from hertzforge.core.partial_coherence import COUPLED

    name = params['coherence']
    coherence = project[name]
    record = _record(coherence, params['record'], name)
    with core_refusals():
        reading = project.read_partial_coherence(name, progress=hook())
    k = _coherence_channel(project, name, record, reading)
    x = np.asarray(reading.frequency, dtype=float)
    references = reading.references

    def median(values: np.ndarray) -> float:
        finite = values[np.isfinite(values)]
        return float(np.median(finite)) if finite.size else float('nan')

    medians = [median(row) for row in reading.partial[k]]
    multiple = median(reading.multiple[k])
    rows = [v.row('Response', reading.responses[k], None, 'info'),
            v.row('References', ', '.join(references), None, 'info'),
            v.row('Averages', f'{reading.averages} frames', None, 'info'),
            v.row('Multiple, median', multiple if np.isfinite(multiple) else 'undefined',
                  '' if np.isfinite(multiple) else None, 'info')]
    if np.isfinite(medians).any():
        rows.append(v.row('Explains most', references[int(np.nanargmax(medians))], None,
                          'info'))
    rows += [v.row(f'Partial with {ref}, median', value if np.isfinite(value) else 'undefined',
                   '' if np.isfinite(value) else None, 'info')
             for ref, value in zip(references, medians, strict=True)]
    pairs = [(references[i], references[j], median(reading.reference[i, j]))
             for i in range(len(references)) for j in range(i + 1, len(references))]
    pairs = [pair for pair in pairs if np.isfinite(pair[2])]
    if pairs:
        one, other, value = max(pairs, key=lambda pair: pair[2])
        rows.append(v.row('Most alike', f'{one}, {other}: {value:.2f}', None,
                          'warn' if value > COUPLED else 'info'))
    live = reading.effective_references()
    live = live[live > 0]
    if live.size:
        rows.append(v.row('Drives in effect', f'{int(np.median(live))} of {len(references)}',
                          None, 'info'))
    notes = list(reading.notes)
    coupled = reading.coupled()
    if coupled:
        one, other, share, _top = coupled[0]
        notes.append(f'{one} and {other} are coherent over {COUPLED:g} on {share:.0%} of '
                     'the lines, where the identification cannot tell them apart')
    rows += v.notes(notes)

    unit_axis = v.axis('Coherence', None, 'linear')
    top = v.spectrum(f'{reading.responses[k]} coherence: ' + reading.describe(k), FREQUENCY,
                     unit_axis,
                     [v.drawable('multiple, every reference', 'measured', x, reading.multiple[k])]
                     + [v.drawable(f'partial with {ref}, the others removed', 'other', x,
                                reading.partial[k, i]) for i, ref in enumerate(references)],
                     link='frequency')
    between = [v.drawable(f'{references[i]} with {references[j]}', 'other', x,
                       reading.reference[i, j])
               for i in range(len(references)) for j in range(i + 1, len(references))]
    between.append(v.series(f'coupled, {COUPLED:g}', 'tolerance', x[[0, -1]],
                            [COUPLED, COUPLED]))
    middle = v.spectrum('Between references', FREQUENCY, unit_axis, between, link='frequency')
    first = reading.principal[0]
    with np.errstate(divide='ignore', invalid='ignore'):
        shares = np.where(first > 0.0, reading.principal / first, np.nan)
        decibels = np.maximum(10.0 * np.log10(shares), -60.0)
    principal = []
    for i in range(len(references)):
        virtual = reading.virtual[k, i]
        defined = virtual[np.isfinite(virtual)]
        said = (f', virtual coherence median {np.median(defined):.2f}'
                if defined.size else '')
        principal.append(v.drawable(f'principal {i + 1}{said}', 'measured' if i == 0 else 'other',
                                 x, decibels[i]))
    bottom = v.spectrum('Principal references', FREQUENCY,
                        v.axis('Share of principal 1', 'dB', 'linear'), principal,
                        link='frequency')
    return [top, middle, bottom,
            v.reading(f'Partial Coherence of {name}, {reading.responses[k]}', rows)]


def rigid_body_residual(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rigid_body_residual`: what a rigid-body transformation
    leaves unexplained of the density it was applied to
    (`Project.read_transformation`): the measured power at the channels the transform
    used, the part the six motions explain and the residual, the
    residual's share against frequency, and the transformation's
    conditioning and the frequency the rigid body holds to."""
    from hertzforge.core.transformation import MAX_CONDITION

    name = params['density']
    with core_refusals():
        reading = project.read_transformation(name, progress=hook())
    t = reading.transformation
    condition = float(t.condition)
    singular = t.singular_values
    rows = [v.row('Channels', f'{len(t.inputs)} to {len(t.outputs)} motions', None, 'info'),
            v.row('Conditioning', condition if np.isfinite(condition) else 'infinite',
                  '' if np.isfinite(condition) else None,
                  'info' if condition <= MAX_CONDITION else 'warn'),
            v.row('Singular values', f'{low_to_high(singular[0], singular[-1]):.3g}', None, 'info'),
            v.row('Length scale', float(t.length_scale), 'm', 'info')]
    if np.isfinite(reading.overall):
        holds = reading.holds_to
        rows += [v.row('Residual, band', 100.0 * float(reading.overall), '%',
                       'pass' if reading.overall <= reading.threshold else 'warn'),
                 v.row('Holds to', 'every line' if reading.holds_throughout
                       else float(holds) if holds is not None else 'not at the first line',
                       'Hz' if holds is not None and not reading.holds_throughout else None,
                       'pass' if reading.holds_throughout else 'info')]
    rows.append(v.row('Threshold', f'{reading.threshold:.0%} of the power', None, 'info'))
    worst = reading.worst_channel
    if worst is not None:
        share = reading.channel_fractions[reading.channels.index(worst)]
        rows.append(v.row('Worst channel', f'{worst}, {share:.1%}', None, 'info'))
    # the transformation carries the motion to points that hold no gauge
    notes = [NOT_WHERE_NO_GAUGE]
    if not condition <= MAX_CONDITION:
        notes.append(f'the conditioning is past {MAX_CONDITION:g}: an error at the channels '
                     'reaches the motions that many times larger, and building the '
                     'transformation is refused there unless the limit is raised')
    rows += v.notes(notes + list(reading.notes))
    x = np.asarray(reading.frequency, dtype=float)
    unit = unit_text(reading.dimension)
    spectra = v.spectrum(
        f'{t.describe()}: {reading.describe()}', LOG_FREQUENCY, v.axis('PSD', unit, 'log'),
        [v.drawable('measured, summed over the inputs', 'measured', x, reading.total, True),
         v.drawable('explained by the outputs', 'tolerance', x,
                 np.sum(reading.explained, axis=0), True),
         v.drawable('residual, what the outputs leave', 'reference', x,
                 np.sum(reading.residual, axis=0), True)], link='frequency')
    keep = x > 0.0
    share_lines = [v.drawable('residual share of the measured power', 'measured', x[keep],
                           reading.fraction[keep]),
                   v.series(f'threshold, {reading.threshold:.0%}', 'tolerance',
                            x[keep][[0, -1]], [reading.threshold] * 2)]
    holds = reading.holds_to
    if holds is not None and holds > 0.0 and not reading.holds_throughout:
        share_lines.append(v.series(f'holds to {hertz(holds)}', 'reference', [holds, holds],
                                    [0.0, 1.0]))
    share = v.spectrum('Residual share', LOG_FREQUENCY, v.axis('Residual share', None,
                                                               'linear'),
                       share_lines, link='frequency')
    return [spectra, share, v.reading(f'Rigid-Body Residual of {name}', rows)]


def _one_control(data: Any, name: str, records: Sequence[int]) -> None:
    """Refuse records at several controls where the limit is added to be shaped: it is over records
    of one. A step made before that was refused is made again as it was, with no limit added. Cross
    spectra are at no one control, and the limit itself refuses them."""
    to = data.reference_dof
    if to is not None and any(str(to[k]) not in ('', str(data.response_dof[k])) for k in records):
        return
    at: dict[str, list[str]] = {}
    for record in records:
        at.setdefault(str(data.response_dof[record]), []).append(str(record + 1))
    if len(at) < 2 or being_replayed() is not None:
        return
    said = [f'{"records" if len(those) > 1 else "record"} {few_said(those, 12)} '
            f'{"are" if len(those) > 1 else "is"} {dof}' for dof, those in at.items()]
    raise refused(f'A limit to be shaped is for one control, and {name} has {len(at)}: '
                  f'{few_said(said, 6, "; ")}. Run Field Limit once for each, with its records under "Records"',
                  detail=of_param('records'))


def field_limit(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.field_limit`: the statistical limit over a set of
    measured PSDs or SRSs and the straight-line envelope over it
    (`Project.field_limit`), drawn with the set, the mean in decibels and
    the envelope raised by the margin, and read out. Nothing is added: Derive Specification
    writes the specification shown. The records are one quantity: blank,
    the largest group of the source's records. Without `keep` it is no step of a derivation, and
    what each count of breakpoints costs is listed, alone where none is given."""
    from hertzforge.core.profile_shape import overshoot
    from hertzforge.drawing.plot import as_power_law
    from hertzforge.drawing.viz.waterfall import waterfall_group

    from .made_names import after
    from .ops_project import chosen_records
    from .ops_specify_random import (
        FITTED,
        MOST_OVERSHOOT_DB,
        _added,
        _as_psd,
        _band,
        costs_listed,
        fitting_said,
        one_alone,
        own_preset,
        past_overshoot,
        put_findings,
        source_terms,
        statistic_preset,
        uncounted,
    )
    from .stated_terms import applied

    count_said = ''
    if params[KEEP.name]:
        params, count_said = counted(params)
    params, looking = looked_at(params)
    name = params['source']
    data = project[name]
    named = (chosen_records(params['records'], data.num_records)
             if params['records'].strip() else None)
    records, _left = waterfall_group(data, named)
    if not records:
        raise refused(f'{name} has no records to take a limit over')
    adds = bool(params.get('derivation')) and type(data).__name__ == 'Psd' and not looking
    if adds:
        _one_control(data, name, records)
    params, own = one_alone(params, len(records))
    terms = source_terms(project, {**params, 'weights': '', 'adders': ''}, [name],
                         params['statistic'] in ('envelope', 'distribution_free'))
    band = _band(project, params, [name])
    if looking and params['max_breakpoints'] is None:
        with core_refusals():
            limit = project.source_limit(name, records, band=band, **terms.settings(), **{
                key: value for key, value in limit_settings(params).items() if key not in FITTED})
        lines, on = drawn_sources(project, [(name, records)])
        lines.append(v.drawable(limit.describe(), 'limit', limit.frequencies, limit.levels, True))
        return uncounted(project, limit, params, limit.describe(), lines, on, 'Field Limit',
                         [*own, *terms.notes])
    with core_refusals():
        bar = Passed(2)
        fit = project.field_limit(name, records, band=band, **limit_settings(params),
                                  **terms.settings(), progress=bar.within)
        bar.at(1)
        past = past_overshoot(fit.limit, params, name, bar.within, fit)
        bar.at(2)
    limit = fit.limit
    fieldset = limit.fieldset
    margin = params['margin_db']
    unit = unit_text(fieldset.dim)
    rows = [v.row('Limit', limit.describe(), None, 'info'),
            v.row('Records', float(limit.count), '', 'info')]
    if limit.factor is not None:
        rows.append(v.row('Factor k', float(limit.factor), '', 'info'))
    if limit.sigma_db is not None:
        rows.append(v.row('Scatter (median)', f'{limit.sigma_db:g} dB stated', None, 'info'))
    elif limit.scatter_db is not None:
        rows.append(v.row('Scatter (median)', float(np.median(limit.scatter_db)), 'dB',
                          'info'))
    rows += [v.row('Breakpoints', f'{fit.breakpoints}' + ('' if fit.met else ', the most'),
                   None, 'info' if fit.met else 'warn'),
             v.row('Most over limit', float(fit.overshoot_db), 'dB', 'info')]
    steep = []
    if fit.overshoot_db > MOST_OVERSHOOT_DB:
        f, over = np.asarray(limit.frequencies, float), overshoot(
            fit, params['max_overshoot_db'])
        worst = float(over.frequencies[int(np.nanargmax(over.db))])
        steep = [(f'The profile stands furthest over the limit at {hertz(worst)}, where the levels '
                  'fall away. If only the roll-off of a filter is there, state the band the '
                  f'limit is for under "{FROM.called}" and '
                  f'"{TO.called}": it is over {hertz(f[0], f[-1])} now.')]
        rows += v.notes(steep, 'warn')
    if limit.kind == 'psd':
        rms_unit = unit_text(fieldset.dim.partition('**')[0])
        rows += [v.row('Limit rms', float(fit.limit_rms), rms_unit, 'info'),
                 v.row('Envelope rms', float(fit.envelope_rms), rms_unit, 'info'),
                 v.row('Area added', f'{fit.added_db:+.2f} dB' if fit.rule == 'exceed'
                       else f'kept; {fit.below} '
                       + ('bands' if fit.band_rule == MEAN_SQUARE else 'lines') + ' under',
                       None, 'info')]
        if fit.band_rule is not None:
            rows.append(v.row('Held by', BAND_RULE_TITLE[fit.band_rule], None, 'info'))
    if margin:
        rows.append(v.row('Margin', float(margin), 'dB', 'info'))
    with step_of(project, 'project.field_limit', params.unsent('derivation') if looking else params,
                 'combine', {'source': [name]}) as step:
        step.note = joined([f'{limit.describe()}; {fit.describe()}', *own, count_said])
        if params.get('derivation'):
            step.presets.append(statistic_preset(limit))
            if fit.band_rule is not None:
                step.presets.append(own_preset('Limit of bands', {'band_rule': fit.band_rule}))
            put_findings(step, name, past)
            told = [*fit.notes, *steep, *terms.notes, *fitting_said(limit, params['band_rule'],
                                                            fit.breakpoints)]
            step.quality.append({'record': name, 'notes': told, 'applied': applied(
                1.0, terms.adder_db.get(name, 0.0))})
            controls = sorted(set(limit.fieldset.dofs))
            if adds and len(controls) == 1:
                # the limit goes on to be shaped; of one control of several it is told apart by it
                what = f'{controls[0]} Limit' if len(set(data.response_dof)) > 1 else 'Limit'
                step.produced.append(_added(project, after(name, what), _as_psd(
                    project, limit, name, '', f'{limit.describe()}, from {name}'), [name]))
                rows.append(v.row('Added', step.produced[-1], None, 'info'))
            rows += v.notes(told[len(fit.notes) + len(steep):], 'warn')
    rows.append(v.row('Rests on', limit.rests_on[0].upper() + limit.rests_on[1:], None,
                      'info'))
    rows += v.notes([*fit.notes, *own, *([count_said] if count_said else [])])
    rows += v.notes([each.describe() for each in past], 'warn')
    f = np.asarray(fieldset.frequencies, dtype=float)
    lines = [v.drawable(label, 'drive', f, row, True)
             for label, row in zip(fieldset.labels, fieldset.levels, strict=True)]
    lines += [v.drawable('mean in dB', 'tolerance', f,
                      10.0 ** (limit.mean_db / fieldset.db_scale), True),
              v.drawable(limit.describe(), 'reference', f, limit.levels, True)]

    def envelope(label: str, role: Any, levels: Any) -> dict:
        x, y = as_power_law(np.asarray(fit.frequencies, dtype=float),
                            np.asarray(levels, dtype=float))
        return v.series(label, role, x, y, 'law')

    lines.append(envelope(f'envelope, {fit.breakpoints} breakpoints'
                          + ('' if fit.rule == 'exceed' else ', rms kept'), 'measured',
                          fit.levels))
    if margin:
        lines.append(envelope(f'with {margin:+g} dB margin', 'other', fit.margined(margin)))
    quantity = 'PSD' if limit.kind == 'psd' else 'SRS'
    view = v.spectrum(f'{limit.describe()}; {fit.describe()}', LOG_FREQUENCY,
                      v.axis(quantity, unit, 'log'), lines, link='frequency')
    return [view, *([costs_listed(project, limit, params)] if looking else []),
            v.reading(f'Field Limit over {count_of(limit.count, "record")} of {name}', rows)]


def octave_bands(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.octave_bands`: a spectrum or specification integrated onto
    proportional octave bands (`Psd.to_octave`). Without `keep`, the first
    record picked previewed as steps over the narrowband record it
    integrates, with how many bands the spacing gives; with it, the
    records picked banded and added (`Project.compute_octave`), as a step
    of the derivation named, if one is. The spectra in `more` are banded
    alike, the same records of each, in the same step."""
    from .ops_project import _derived, more_histories
    from .projects import kind_of

    name = params['spectrum']
    psd = project[name]
    per_octave = int(params['per_octave'])
    records = picked_records(project, name, params['records'])
    more = more_histories(params)
    # every one is read before any is added, so a refusal leaves nothing behind
    picked = {name: records}
    for each in more:
        if each in picked:
            raise refused(f'{each} is named twice', detail=of_param('more'))
        if each not in project:
            raise refused(f'the project has no object {each!r}', detail=of_param('more'))
        if kind_of(project[each]) not in DENSITY.kinds:
            raise refused(f'{each} is not a spectrum of random vibration', detail=of_param('more'))
        picked[each] = picked_records(project, each, params['records'])
        with core_refusals():
            project[each].to_octave(per_octave)
    spacing = 'full octave' if per_octave == 1 else f'1/{per_octave} octave'
    if params['keep']:
        with step_of(project, 'project.octave_bands', params, 'reduce',
                     {'spectrum': [name], **({'more': more} if more else {})}) as step:
            def band() -> str:
                step.produced += [project.compute_octave(each, per_octave, records=of)
                                  for each, of in picked.items()]
                return step.produced[0]

            step.note = f'{", ".join(picked)} in {spacing} bands.'
            views = _derived(project, band)
            return [*views, v.reading(f'{len(picked)} spectra banded', [
                v.row(made, f'from {each}', None, 'info')
                for made, each in zip(step.produced, picked, strict=True)])] if more else views
    record = records[0] if records else 0
    with core_refusals():
        banded = psd.to_octave(per_octave)
    values = np.abs(np.asarray(banded.ordinate[record], dtype=complex)).real
    rows = [v.row('Spacing', spacing[:1].upper() + spacing[1:], None, 'info'),
            v.row('Bands', float(len(banded.abscissa)), '', 'info'),
            v.row('Grid', 'ANSI S1.11, base 10', None, 'info'),
            v.row('From', float(banded.bin_edges()[0]), 'Hz', 'info'),
            v.row('To', float(banded.bin_edges()[-1]), 'Hz', 'info'),
            *([v.row('Banded alike', ', '.join(more), None, 'info')] if more else [])]
    density = unit_text(str(psd.ordinate_dim[record]))
    lines = [_shaped(psd.record_label(record), 'measured', psd, record),
             v.series(f'{spacing} bands', 'reference', banded.abscissa,
                      np.where(np.isfinite(values), values, 0.0), 'steps',
                      banded.bin_edges())]
    view = v.spectrum(f'{name}, {psd.record_label(record)}, in {spacing} bands',
                      LOG_FREQUENCY, v.axis('PSD', density, 'log'), lines, link='frequency')
    return [view, v.reading(f'Octave Bands of {name}', rows)]


def sine_profile(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.sine_profile`: one tone of a sine specification read back
    as segments of constant displacement, velocity and acceleration
    (`core.sine_profile.read_profile`), drawn three ways against
    frequency with the tone's own level as it interpolates its
    breakpoints (`core.sine_profile.interpolated`), and every segment,
    crossover and maximum read out."""
    from hertzforge.core.sine_profile import convert, interpolated, read_profile

    from .ops_sine_shock import picked_dofs, sine_dofs

    name = params['specification']
    spec = project[name]
    tone = params['tone'].strip() or None
    control = params['control'].strip() or None
    dofs = picked_dofs(spec, params.get('specification_records', ''))
    if dofs is not None:
        # the control channel picked under the specification is the one read
        if len(dofs) > 1:
            raise refused('a profile is read at one control channel: pick one under '
                          f'{name}')
        control = next(dof for dof in sine_dofs(spec) if dof in dofs)
    with core_refusals():
        profile = read_profile(spec, tone, control,
                               slope_tolerance=params['slope_tolerance'])
        level = interpolated(spec, tone, control) if params['interpolated'] else None
    tone_name = tone or spec.tones[0].name
    low, high = profile.band
    f = np.unique(np.concatenate([np.geomspace(low, high, 400), profile.bounds]))
    crossings = profile.crossings
    bad = sum(not crossing.checks for crossing in crossings)
    maxima = profile.maxima()
    rows = [v.row('Segments', float(len(profile.segments)), '', 'info'),
            v.row('Crossovers', 'none, one segment' if not crossings
                  else f'{bad} of {len(crossings)} {agreeing(bad, "do not")} check' if bad
                  else f'{len(crossings)}, every one checks', None,
                  'warn' if bad else 'pass')]
    units = {'displacement': ('m', ' peak to peak'), 'velocity': ('m/s', ''),
             'acceleration': ('m/s²', '')}
    for quantity, (unit, convention) in units.items():
        at, value = maxima[quantity]
        rows.append(v.row(f'Most {quantity}{convention}', float(value), unit, 'info'))
        rows.append(v.row(f'Most {quantity}, at', float(at), 'Hz', 'info'))
    for line in profile.describe()[:-1]:
        label = 'Crossover' if line.startswith(('crossover', 'joined', 'step')) else 'Segment'
        status = 'warn' if 'does not check' in line or line.startswith('step') else 'info'
        rows.append(v.row(label, line, None, status))
    views = []
    for quantity, (unit, convention) in units.items():
        dimension = 'peak to peak' if quantity == 'displacement' else 'peak'
        lines = [v.drawable(f'{tone_name}, read as a profile', 'measured', f,
                         profile.level(f, quantity, dimension), True)]
        if level is not None:
            lf, la = (np.asarray(a, dtype=float) for a in level)
            shown = convert(la, lf, 'acceleration', quantity)
            if quantity == 'displacement':
                shown = 2.0 * shown
            lines.append(v.drawable('as the tone interpolates its breakpoints', 'reference', lf,
                                 shown, True))
        at, value = maxima[quantity]
        views.append(v.spectrum(
            f'{quantity}: most {value:.4g} {unit}{convention} at {hertz(at)}', LOG_FREQUENCY,
            v.axis(quantity.capitalize() + convention, unit, 'log'), lines,
            link='frequency'))
    return [*views, v.reading(f'Sine Profile of {name}, {tone_name}', rows)]


def cmif(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.cmif`: the Complex Mode Indicator Function of an FRF set
    outside a fit: the singular values of the response-by-reference
    matrix at every line, a missing pair taken as zero
    (`drawing.plot.cmif_curves`, the matrix of
    `core.matrix_checks.frf_matrix`), one curve per singular value; or with `indicator` "qmif"
    those of its quadrature part, the QMIF, whose peaks stand sharper where modes are nearly
    real. Values numerically zero are left out. Records "1-8"; blank for every record. With a
    shape set (`shapes`, picked with the FRF), the set's resynthesis of each singular value
    follows it dashed (`fitting.resynthesized_indicators`): with `resynthesis` "set" the
    set alone, as it resynthesizes wherever it is exported to, and with "fitted" each
    mode's shape and participation fitted to the FRFs, as Edit Fit opens it. The modes
    picked under the set limit the synthesis. "fitted" without a shape set is refused:
    there is nothing to fit."""
    import hertzforge as hz
    from hertzforge.drawing.plot import cmif_curves

    from .ops_project import chosen_records

    name = params['frf']
    frf = project[name]
    records = (chosen_records(params['records'], frf.num_records)
               if params['records'].strip() else None)
    indicator = params.get('indicator', 'cmif')
    resynthesis = params.get('resynthesis', 'set')
    if resynthesis == 'fitted' and not params.get('shapes'):
        raise refused('a resynthesis fitted to the FRFs needs a shape set picked with the FRF')
    if params.get('shapes'):
        from .fitting import resynthesized_indicators

        modes = parse_optional_picks(params.get('modes', ''),
                                     project[params['shapes']].num_shapes, 'mode')
        return [resynthesized_indicators(project, name, records, params['shapes'], modes,
                                         indicator, resynthesis)]
    label = indicator.upper()
    with core_refusals():
        singular, x = cmif_curves(frf, records, hz.SI, indicator)
    if not np.isfinite(singular).any():
        raise refused(f'no line of {name} is a finite matrix to decompose')
    floor = np.nanmax(singular) * 1e-10
    lines = [v.drawable(f'{label} {k + 1}', 'measured', x, singular[k], True)
             for k in range(singular.shape[0]) if np.nanmax(singular[k]) > floor]
    unit = unit_text(str(frf.ordinate_dim[0]))
    return [v.spectrum(f'{label} of {name}: {len(lines)} singular value '
                       f'curve{"s" * (len(lines) != 1)}', FREQUENCY,
                       v.axis(label, unit, 'log'), lines, link='frequency')]


def drive_points(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.drive_points`: only the records of an FRF set whose
    response and reference are one node and axis, either sign, its
    drive points, or the autospectra of a cross-spectral matrix, drawn. With
    the drive points, the sign of each at its resonances, where a negative one
    is a reversed sensor (`drive_point_signs`)."""
    import hertzforge as hz
    from hertzforge.core.data import Psd, drive_point_records
    from hertzforge.core.modal_fit import drive_point_signs, drive_point_warnings
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .ops_project import _curve
    from .waterfalls import axes

    name = params['data']
    data = project[name]
    what = 'autospectra' if isinstance(data, Psd) else 'drive points'
    # among the records picked, every record when none is
    picked = picked_records(project, name, params.get('records', ''))
    if data.reference_dof is None:
        raise refused(f'{name} has no references: every record is an autospectrum')
    records = drive_point_records(data, picked)
    if not records:
        raise refused(f'{name} has no {what}: no record has its response and reference '
                      'at one node and axis')
    arrays = waterfall_arrays(data, records, unit_system=hz.SI, exponents=False,
                              component=params['component'])
    # an autospectrum is a density, drawn flat across its bins as the plot of the object is
    lines = [_curve(data.record_label(record), 'measured', data, x, y, params['component'])
             for record, (x, y) in zip(arrays['drawn'], arrays['curves'], strict=True)]
    left = len(records) - len(arrays['drawn'])
    title = f'{what.capitalize()} of {name}: {len(records)} of {count_of(data.num_records, "record")}'
    if left:
        title += f' ({left} of another quantity left out)'
    views = [v.spectrum(title, *axes(data, arrays['drawn'][0], params['component'], arrays),
                        lines, link='frequency')]
    if isinstance(data, Psd):
        return views
    signs = drive_point_signs(data, records)
    rows = [v.row(sign.name, f'negative at {sign.count}' if sign.negative else
                  f'positive at {sign.judged} {"peak" if sign.judged == 1 else "peaks"}'
                  if sign.judged else 'no clear resonance to read the sign at',
                  None, 'warn' if sign.negative else 'pass' if sign.judged else 'info')
            for sign in signs]
    return [*views, v.reading('Drive Point Sign',
                              [*rows, *v.notes(drive_point_warnings(signs), 'warn')])]


def reciprocal_pairs(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.reciprocal_pairs`: the records of an FRF set measured both
    ways round, H_jk and H_kj (`core.data.reciprocal_pairs`), drawn together
    with the reverse following the first: one pair in the comparison's two
    colors, several each in a color with its reverse dashed. Where the test is
    not reciprocal shows as the two curves parting. The reverse is drawn in the
    first record's directions: a pair written with one direction flipped is
    turned to match, and the first record's label, the one the legend names,
    says so. Records "1-8"; blank for every record."""
    import hertzforge as hz
    from hertzforge.core.data import reciprocal_pairs as pairs_of
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .waterfalls import axes

    name = params['frf']
    frf = project[name]
    picked = picked_records(project, name, params.get('records', ''))
    with core_refusals():
        pairs = pairs_of(frf, picked)
    if not pairs:
        among = ' among the records picked' if picked is not None else ''
        raise refused(f'{name} has no reciprocal pairs{among}: no record has its response and '
                      'reference swapped in another record of the same quantity')
    # a copy of the pairs' records alone (in the object's order), each reverse turned into
    # its first record's directions before any component is read
    turned = frf.kept([record for a, b, _sign in pairs for record in (a, b)])
    at = {record: k for k, record in enumerate(sorted({r for a, b, _s in pairs for r in (a, b)}))}
    rows = np.array(turned.ordinate)
    for _a, b, sign in pairs:
        rows[at[b]] *= sign
    turned.ordinate = rows
    arrays = waterfall_arrays(turned, unit_system=hz.SI, exponents=False,
                              component=params['component'])
    curves = dict(zip(arrays['drawn'], arrays['curves'], strict=True))
    lines: list[dict] = []
    for a, b, sign in pairs:
        if at[a] not in curves or at[b] not in curves:
            continue
        # where several pairs are drawn the legend names the first of each alone (its
        # reverse is dashed in its color), so a reverse turned to match says so there
        for record, follows in ((a, None), (b, len(lines))):
            x, y = curves[at[record]]
            kept = np.isfinite(x) & np.isfinite(y)
            label = frf.record_label(record)
            if follows is None and sign < 0:
                label += ', reverse sign turned'
            lines.append(v.series(label, 'measured', x[kept], y[kept], follows=follows))
    count = len(lines) // 2
    # one pair is two lines alone, which the shell draws in the comparison's two colors;
    # several, each a color with its reverse dashed in it, which the title says
    title = f'Reciprocal pairs of {name}: {count_of(count, "pair")}'
    if count > 1:
        title += ', each reverse dashed in its color'
    if count < len(pairs):
        title += f' ({len(pairs) - count} of another quantity left out)'
    return [v.spectrum(title, *axes(turned, arrays['drawn'][0], params['component'], arrays),
                       lines, link='frequency')]


RESYNTHESIZED = Param('shapes', 'Resynthesized from', 'enum', options_from='objects:shape_set',
                      default='')
RESYNTHESIZED_MODES = Param('modes', 'Modes (blank: all)', 'string', default='')
INDICATOR = Param('indicator', 'Indicator', 'enum', default='cmif',
                  options=(Option('cmif', 'CMIF'), Option('qmif', 'QMIF')))
RESYNTHESIS = Param('resynthesis', 'Resynthesis', 'enum', default='set',
                    options=(Option('set', 'From the set alone'),
                             Option('fitted', 'Fitted to the FRFs')))


OPERATIONS = tuple(map(counted_once, (
    Operation(
        id='project.tone_readout', title='Tone Readout', workspace='sine',
        summary='The tone nearest a frequency read off one record of an autospectrum: its '
                'amplitude beside the spike it stands at, the floor and the window. '
                'Blank starts at the tallest line.',
        params=(PSD, RECORD, AT, TONE_WINDOW, WINDOW_NUMBER),
        outputs=('spectrum', 'reading'), run=tone_readout),
    Operation(
        id='project.transmissibility', title='Transmissibility', workspace='random',
        summary='The ratio of the two autospectra behind one record of an FRF computed '
                'here, beside H1 and the band its random error puts about it, read at a '
                'line. Blank starts at the resonance.',
        params=(FRF, RECORD, AT), outputs=('spectrum', 'reading'), run=transmissibility),
    Operation(
        id='project.confidence_band', title='Confidence', workspace='random',
        summary='The chi-square band the true spectrum lies in about one record of an '
                'averaged PSD, at 90 or 95 %. A count of 0 takes the spectrum\'s own.',
        params=(PSD, RECORD, LEVEL, DOF), outputs=('spectrum', 'reading'),
        run=confidence_band),
    Operation(
        id='project.partial_coherence', title='Partial Coherence', workspace='random',
        summary='Which reference explains a response once the others are removed, how '
                'alike the references are, and how many drives the test had in effect.',
        params=(COHERENCE, RECORD), outputs=('spectrum', 'reading'), run=partial_coherence),
    Operation(
        id='project.rigid_body_residual', title='Rigid-Body Residual', workspace='modal',
        summary='What the six rigid-body motions leave unexplained of a density '
                'transformed through rigid shapes, and the frequency they hold to.',
        params=(TRANSFORMED,), outputs=('spectrum', 'reading'), run=rigid_body_residual),
    Operation(
        id='project.field_limit', title='Field Limit', workspace='specify',
        summary='The statistical limit over a set of measured PSDs or SRSs and the '
                'straight-line envelope over it, before a specification is derived. '
                'A stated deviation of 0 is estimated from the records.',
        params=(MEASURED, RECORDS, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, FROM, TO,
                OVERSHOOT, BREAKPOINTS, RMS, BAND_RULE, MARGIN, KEEP, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=field_limit, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id='project.octave_bands', title='Octave Bands', workspace='random',
        summary='A PSD or specification integrated onto proportional octave bands, its '
                'total power unchanged, previewed as steps over the first record picked; '
                'Apply adds the banded records picked, and those of the other spectra named, '
                'one to a line.',
        params=(DENSITY, BANDS, RECORDS, BANDED_WITH, OCTAVE_KEEP, INSIDE),
        outputs=('spectrum', 'reading', 'waterfall'),
        run=octave_bands, previews=True, previews_in_place=True, commits='keep',
        opens_previewed=True, edits_when=lambda params: params['keep']),
    Operation(
        id='project.sine_profile', title='Sine Profile', workspace='sine',
        summary='A sine tone read back as segments of constant displacement, velocity and '
                'acceleration, every crossover checked. Blank tone and channel take the '
                'first.',
        params=(SINE, TONE, CONTROL, SLOPE, OWN_LEVEL, picks_param('specification')),
        outputs=('spectrum', 'reading'),
        run=sine_profile),
    Operation(
        id='project.cmif', title='Mode Indicators', workspace='modal',
        summary='The singular values of an FRF matrix at every line; peaks mark the '
                'modes. QMIF takes the quadrature part alone, whose peaks stand sharper '
                'where modes are nearly real. Records "1-8"; blank for every record. '
                'Picked with a shape set, the set\'s resynthesis follows each curve: '
                'from the set alone, as it resynthesizes wherever it is exported to, or '
                'fitted to the FRFs, as Edit Fit opens it.',
        params=(FRF, RECORDS, RESYNTHESIZED, RESYNTHESIZED_MODES, INDICATOR, RESYNTHESIS),
        outputs=('spectrum',), run=cmif),
    Operation(
        id='project.drive_points', title='Drive Points', workspace='modal',
        summary='Only the drive-point FRFs, response and reference at one node and '
                'axis, either sign, or the autospectra of a cross-spectral matrix or a '
                'specification. In the project tree it picks them.',
        params=(DIAGONAL, COMPONENT, RECORDS), outputs=('spectrum', 'reading'),
        run=drive_points),
    Operation(
        id='project.reciprocal_pairs', title='Reciprocal Pairs', workspace='modal',
        summary='The FRFs measured both ways round, H_jk beside H_kj on one plot, so '
                'where the test is not reciprocal the two part. In the project tree it '
                'picks them.',
        params=(FRF, COMPONENT, RECORDS), outputs=('spectrum',), run=reciprocal_pairs),
)))
