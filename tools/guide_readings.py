"""The readings behind the guide's concept figures, drawn by Hertzforge (`make_guide_figures.py`).

The earlier toolset drew each concept figure with a `plot_*` call of its own, through its Qt window.
Hertzforge draws the same reading through the analysis service, as the app does: the objects go
into a project, the reading's operation runs on them, and the views it returns are drawn to a
PNG by `hertzforge.figure.save_views`. Each function here takes the arguments the guide script
gives the old call and says which operation stands for it, so the guide script reads as it did.

A reading Hertzforge has no operation for raises `NoReading`, and the guide script lists it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: the picture's size when the guide script names none
SIZE = (1000, 600)


class NoReading(Exception):
    """A guide figure whose reading Hertzforge does not have, in words."""


def run(objects: Mapping[str, Any], op_id: str, links: Sequence[tuple[str, str]] = (),
        prepare: Any = None, **params: Any) -> list[dict]:
    """The views operation `op_id` returns for `objects` (name to object) put in a project,
    linked in pairs by `links`, its other params at their defaults: the shell's own path.
    `prepare`, when given, is called with the project before the operation runs, as a user's
    earlier steps in the app would be (computing FRFs, extracting sine levels), and returns
    params of its own to add."""
    import hertzforge
    from hertzforge.figure import FigureError, reading_views

    project = hertzforge.Project('Guide')
    for name, obj in objects.items():
        project.add(name, obj)
    if prepare is not None:
        for one, other in links:
            project.link(one, other)
        links = ()
        params = {**params, **(prepare(project) or {})}
    try:
        return reading_views(op_id, project, links=links, **params)
    except FigureError as error:
        if 'there is no operation' in str(error):
            raise NoReading(f'no operation {op_id}') from None
        raise


def draw(path: str, views: list[dict], size: Sequence[int] | None = None,
         theme: str = 'light') -> str:
    """The views drawn to `path`, at `size` (width, height) in CSS pixels."""
    from hertzforge.figure import save_views

    width, height = size or SIZE
    return save_views(path, views, width=int(width), height=int(height), theme=theme)


def _figure(path: str, data: Any, size: Sequence[int] | None = None, **options: Any) -> str:
    from hertzforge.figure import save_figure

    width, height = size or SIZE
    return save_figure(path, data, width=int(width), height=int(height), **options)


def _drop(kw: dict, *names: str) -> None:
    for name in names:
        kw.pop(name, None)


COMMON = ('show', 'unit_system', 'theme')


def plot_comparison(measured, specification, path, size=None, **kw):
    """A spectrum against a specification and its zones: a report's comparison figure."""
    return _figure(path, measured, size, specification=specification)


def plot_pulse_check(history, shape, peak, duration, path, size=None, **kw):
    return draw(path, run({'History': history}, 'project.pulse_check', history='History',
                          shape=shape, peak=float(peak), duration=float(duration)), size)


def plot_sine_tracking(history, specification, settings, path, size=None, **kw):
    # one tracking setting, the operation's own, where the old figure drew several side by side
    return draw(path, run({'History': history, 'Spec': specification},
                          'project.sine_extraction', history='History',
                          specification='Spec'), size)


def plot_tracking_filter(history, specification, setting, path, cursor_hz=0.0, size=None,
                         **kw):
    # the onset is found by matched filter, as the app finds it; the guide gives it by hand
    return draw(path, run({'History': history, 'Spec': specification},
                          'project.tracking_band', history='History', specification='Spec',
                          proportional=100.0 * (setting.proportional or 0.0),
                          fixed=setting.fixed or 0.0, at=float(cursor_hz)), size)


def plot_srs_tolerance(spectra, specification, path, outer=(-3.0, 6.0), size=None, **kw):
    # the maximax spectrum, the first given; the operation judges one at a time
    return draw(path, run({'SRS': spectra[0], 'Requirement': specification},
                          'project.srs_points', srs='SRS', requirement='Requirement',
                          outer=True, outer_low=float(outer[0]),
                          outer_high=float(outer[1])), size)


def plot_shock_check(history, path, size=None, **kw):
    # Detect Shocks first, as a user does, so the reading has its shocks marked
    def detected(project):
        run_op(project, 'project.detect_shocks', source='History')
        return {}

    return draw(path, run({'History': history}, 'project.shocks', prepare=detected,
                          history='History'), size)


def plot_confidence(psd, path, size=None, **kw):
    return draw(path, run({'PSD': psd}, 'project.confidence_band', spectrum='PSD'), size)


def plot_octave(psd, path, per_octave=3, size=None, **kw):
    return draw(path, run({'PSD': psd}, 'project.octave_bands', spectrum='PSD',
                          per_octave=str(per_octave)), size)


def plot_tone_readout(asd, frequencies, path, size=None, **kw):
    # the operation reads one tone; the old figure marked several on one plot
    return draw(path, run({'ASD': asd}, 'project.tone_readout', spectrum='ASD',
                          frequency=float(frequencies[len(frequencies) // 2])), size)


def plot_time_statistics(history, record, path, size=None, **kw):
    # the operation counts records from 1, the old call from 0
    return draw(path, run({'History': history}, 'project.time_statistics', history='History',
                          record=int(record) + 1), size)


def plot_overload(history, table, path, size=None, **kw):
    return draw(path, run({'History': history, 'Channel Table': table}, 'project.overload',
                          links=[('History', 'Channel Table')], history='History'), size)


def plot_replication_segments(run_, target, marks, path, band=(5.0, 400.0), window=0.5,
                              size=None, **kw):
    segments = '; '.join(f'{a:g} {b:g} {kind} {name}' for a, b, kind, name in marks)
    return draw(path, run({'Run': run_, 'Reference': target}, 'project.replication_segments',
                          history='Run', reference='Reference', segments=segments,
                          band_low=float(band[0]), band_high=float(band[1]),
                          window=float(window)), size)


def plot_sweep_rate(specification, modes, path, size=None, **kw):
    text = ', '.join(f'{f:g} {q:g}' for f, q in modes)
    return draw(path, run({'Spec': specification}, 'project.sweep_rate',
                          specification='Spec', modes=text), size)


def plot_signature(before, after, modes, path, size=None, **kw):
    text = ', '.join(f'{float(getattr(m, "frequency", m)):g}' for m in modes)
    return draw(path, run({'Before': before, 'After': after}, 'project.signature',
                          before='Before', after='After', modes=text), size)


def _rating(rating) -> dict[str, float]:
    get = rating.get if isinstance(rating, Mapping) else (lambda k, d=None: getattr(rating, k, d))
    return {k: float(get(k) or 0.0) for k in ('force', 'stroke', 'velocity', 'moving_mass',
                                                'body_mass')}


def plot_replication_fit(record, rating, path, size=None, **kw):
    return draw(path, run({'History': record}, 'project.replication_fit', history='History',
                          **_rating(rating)), size)


def plot_stroke(pulse, path, size=None, **ratings):
    _drop(ratings, *COMMON)
    return draw(path, run({'Pulse': pulse}, 'project.stroke', history='Pulse',
                          **_rating(ratings)), size)


def plot_shock_synthesis(specification, rating, path, size=None, **kw):
    return draw(path, run({'Requirement': specification}, 'project.srs_synthesis',
                          requirement='Requirement', **_rating(rating)), size)


def plot_dwell(history, specification, path, size=None, **kw):
    return draw(path, run({'History': history, 'Spec': specification}, 'project.dwell',
                          history='History', specification='Spec', record=2), size)


def plot_transmissibility(history, path, reference='1Z+', size=None, **kw):
    # the operation divides the autospectra behind an FRF the project computed, from the
    # channel a channel table names the reference
    from hertzforge.core.channel_table import ChannelTable

    dofs = [str(d) for d in history.response_dof]
    table = ChannelTable({'channel': list(range(1, len(dofs) + 1)),
                          'node': [int(d[:-2]) for d in dofs],
                          'direction': [d[-2:] for d in dofs],
                          'channel_type': ['acceleration'] * len(dofs),
                          'unit': ['g'] * len(dofs),
                          'role': ['reference' if d == reference else 'response'
                                   for d in dofs]})
    return draw(path, run({'History': history, 'Channel Table': table},
                          'project.transmissibility', links=[('History', 'Channel Table')],
                          prepare=lambda p: {'frf': p.compute_frfs('History', 'H1')}), size)


def plot_conditioning(frf, path, size=None, **kw):
    return draw(path, run({'FRF': frf}, 'project.conditioning', data='FRF'), size)


def plot_realizability(specification, path, size=None, **kw):
    return draw(path, run({'Spec': specification}, 'project.realizability', data='Spec'), size)


def _extracted(project) -> dict:
    """Extract Sine run on the project's history against its specification, as a user does
    before reading distortion or frequency."""
    run_op(project, 'project.extract_sine', source='History', specification='Spec')
    return {}


def run_op(project, op_id: str, **params: Any) -> list[dict]:
    """Operation `op_id` run on `project` as it stands."""
    from hertzforge.service import projects
    from hertzforge.service.server import OPERATIONS

    op = next(o for o in OPERATIONS if o.id == op_id)
    values = op.resolve(params, objects={n: projects.kind_of(o) for n, o in project.items()},
                        verbs={n: projects.verbs_of(project, n) for n in project})
    return op.run(project, values)


def plot_sine_distortion(history, specification, levels, path, size=None, **kw):
    return draw(path, run({'History': history, 'Spec': specification},
                          'project.sine_distortion', prepare=_extracted, history='History',
                          specification='Spec'), size)


def plot_breakpoints(draft, path, size=None, **kw):
    return draw(path, run({'Spec': draft.make()}, 'project.specification_areas',
                          specification='Spec'), size)


def plot_amplitude_spectrum(history, record, path, window='hann', size=None, **kw):
    return draw(path, run({'History': history}, 'project.amplitude_spectrum',
                          history='History', window=window, record=int(record) + 1), size)


def plot_chance(psd, specification, path, combine=8, size=None, **kw):
    return draw(path, run({'PSD': psd, 'Spec': specification}, 'project.spec_chance',
                          spectrum='PSD', specification='Spec', combine=int(combine)), size)


def compose(*args, **kw):
    raise NoReading('a figure composed by hand from pyqtgraph items (compose)')


def plot_rms_check(spectrum, history, path, size=None, **kw):
    # the operation checks an ASD the project computed against its own history; a spectrum
    # made wrong in a script (the guide's second figure) has no history behind it
    if getattr(spectrum, '_guide_scaled', False):
        raise NoReading('an ASD changed in a script, checked against a record it was not '
                        'computed from')
    history.averaging = kw.get('averaging') or history.averaging
    return draw(path, run({'History': history}, 'project.rms_check',
                          prepare=lambda p: {'spectrum': p.compute_psds('History')}), size)


def plot_sine_profile(profile, path, size=None, **kw):
    # the operation reads a sine specification: the profile as one tone at 1 oct/min
    spec = profile.specification(['1Z+'], 1.0)
    return draw(path, run({'Profile': spec}, 'project.sine_profile',
                          specification='Profile'), size)


def plot_sine_frequency(history, specification, levels, path, tolerance=0.02, floor=1.0,
                        size=None, **kw):
    return draw(path, run({'History': history, 'Spec': specification},
                          'project.sine_frequency', prepare=_extracted, history='History',
                          specification='Spec',
                          tolerance=100.0 * float(tolerance), floor=float(floor)), size)


def plot_resample(history, rate, path, frequencies=(), size=None, **kw):
    factor = round(1.0 / (float(history.abscissa[1] - history.abscissa[0]) * float(rate)))
    return draw(path, run({'History': history}, 'project.resample_reading', history='History',
                          factor=int(factor),
                          frequencies=', '.join(f'{f:g}' for f in frequencies)), size)


def plot_import_preview(source, path, size=None, **kw):
    return draw(path, run({}, 'project.text_preview', path=str(source)), size)


def plot_captioned(asd, record, path, caption=None, specification=None, size=None, **kw):
    text = caption.text() if hasattr(caption, 'text') else str(caption or '')
    return _figure(path, asd, size, specification=specification, caption=text,
                   channel=str(asd.response_dof[record]))


def plot_drive_prediction(frf, specification, path, drive_limit=10.0, shakers=None,
                          size=None, **kw):
    rating = _rating(shakers) if shakers is not None else {}
    return draw(path, run({'FRF': frf, 'Spec': specification}, 'project.drive_prediction',
                          frf='FRF', specification='Spec', drive_limit=float(drive_limit),
                          **rating), size)


def plot_mixed_mode(history, specification, path, size=None, **kw):
    # the operation reads a random floor and a sine specification of the tones; narrowbands
    # (random on random) are not among its inputs
    if not getattr(specification, 'tones', None):
        raise NoReading('random on random: narrowbands over a floor (the data sheet reads '
                        'tones only)')
    # the mixed specification holds its tones as a sine specification already
    tones = specification.tones
    return draw(path, run({'History': history, 'Floor': specification.floor, 'Tones': tones},
                          'project.mixed_mode', history='History', floor='Floor',
                          specification='Tones'), size)


def plot_matrix_comparison(specification, cpsd, path, size=None, **kw):
    return draw(path, run({'Spec': specification, 'CPSD': cpsd}, 'project.matrix_comparison',
                          specification='Spec', cpsd='CPSD'), size)


def plot_limit_prediction(frf, specification, profiles, path, size=None, **kw):
    return draw(path, run({'FRF': frf, 'Spec': specification, 'Profiles': profiles},
                          'project.notch_prediction', frf='FRF', specification='Spec',
                          profiles='Profiles'), size)


def plot_multi_point(run_, specification, path, channels=None, individual_band=(-6.0, 6.0),
                     size=None, **kw):
    # the old call judged every channel against the one requirement; the operation pairs a
    # specification's records with the channels by DOF, so the requirement is written for each
    import numpy as np

    from hertzforge.core.data import Specification

    dofs = [str(d) for d in run_.response_dof]
    count = len(dofs)
    each = Specification(
        np.asarray(specification.abscissa),
        np.repeat(np.asarray(specification.ordinate)[:1], count, axis=0),
        response_dof=dofs, ordinate_dim=['acceleration**2/frequency'] * count,
        **{name: np.repeat(np.asarray(values)[:1], count, axis=0)
           for name, values in specification.limits.items()})
    return draw(path, run({'Run': run_, 'Spec': each}, 'project.spec_composite',
                          spectrum='Run', specification='Spec',
                          individual_low=float(individual_band[0]),
                          individual_high=float(individual_band[1])), size)


def plot_partial_coherence(history, dof, path, size=None, **kw):
    # the operation conditions the spectra behind a time history the project holds
    return draw(path, run({'History': history}, 'project.partial_coherence',
                          prepare=lambda p: {'coherence': p.compute_multiple_coherence(
                              'History')}), size)


def plot_transformation_residual(*args, **kw):
    raise NoReading('the rigid-body residual of a transformation built in a script '
                    '(the operation reads a project whose geometry carries it)')


def plot_field_limit(flights, path, statistic='tolerance', coverage=0.95, confidence=0.5,
                     margin_db=3.0, size=None, **kw):
    return draw(path, run({'Flights': flights}, 'project.field_limit', source='Flights',
                          statistic=statistic, coverage=float(coverage),
                          confidence=float(confidence), margin_db=float(margin_db)), size)


def plot_fatigue(field, path, duration=3600.0, against=None, against_duration=360.0,
                 b=7.5, size=None, **kw):
    objects = {'Field': field}
    params: dict[str, Any] = {'source': 'Field', 'b': float(b), 'duration': float(duration)}
    if against is not None:
        objects['Test'] = against
        params.update(test='Test', test_duration=float(against_duration))
    return draw(path, run(objects, 'project.fatigue', **params), size)
