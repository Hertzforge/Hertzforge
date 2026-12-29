"""A saved system-ID package: the measured plant, and its own noise.

Fixtures are synthesized in the layout `save_package_to_netcdf`
writes — (lines, responses, ...) with the sysid settings as group
attributes — with planted values the assertions name.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.io import rattlesnake

FS = 2048.0

FRAME = 256

LINES = FRAME // 2 + 1


def _write_package(path, noise_level=1e-8, with_indices=True):
    import netCDF4 as nc

    ds = nc.Dataset(str(path), 'w')
    g = ds.createGroup('Random')
    g.sysid_sample_rate = FS
    g.sysid_frame_size = FRAME
    g.createDimension('sysid_fft_lines', LINES)
    g.createDimension('sysid_control_channels', 2)
    g.createDimension('sysid_output_channels', 3)
    if with_indices:
        g.createDimension('control_channels', 2)
        var = g.createVariable('control_channel_indices', 'i4',
                               ('control_channels',))
        var[...] = [3, 6]
    shape3 = ('sysid_fft_lines', 'sysid_control_channels',
              'sysid_output_channels')
    for name, value in (('frf_data_real', 2.0), ('frf_data_imag', 0.5)):
        var = g.createVariable(name, 'f8', shape3)
        var[...] = np.full((LINES, 2, 3), value)
    var = g.createVariable('frf_coherence', 'f8',
                           ('sysid_fft_lines', 'sysid_control_channels'))
    var[...] = np.full((LINES, 2), 0.97)
    for prefix, n, driven in (('response', 'sysid_control_channels', 1e-4),
                              ('reference', 'sysid_output_channels', 4e-5)):
        for kind, level in ((f'{prefix}_cpsd', driven),
                            (f'{prefix}_noise_cpsd', noise_level)):
            for part in ('real', 'imag'):
                var = g.createVariable(f'{kind}_{part}', 'f8',
                                       ('sysid_fft_lines', n, n))
                size = 2 if n == 'sysid_control_channels' else 3
                var[...] = (np.broadcast_to(
                    np.eye(size) * level, (LINES, size, size))
                    if part == 'real' else np.zeros((LINES, size, size)))
    ds.close()
    return str(path)


def test_the_package_imports_its_four_readings(tmp_path):
    path = _write_package(tmp_path / 'sysid.nc4')
    assert rattlesnake.sniff(path)
    out = hertzforge.import_file(path)
    frf = out['Random_frf']
    assert frf.num_records == 6, '2 responses x 3 drives'
    assert frf.response_dof[:3] == ['4', '4', '4'], \
        'hardware channel numbers, node-only — real, if incomplete'
    assert frf.reference_dof[0] == '9001', \
        'the file never says which channels the drives were'
    assert frf.abscissa[1] == pytest.approx(FS / FRAME), \
        'the line spacing comes from the sysid settings'
    assert frf.ordinate[0, 5] == pytest.approx(2.0 + 0.5j)
    coherence = out['Random_coherence']
    assert coherence.num_records == 2
    assert coherence.ordinate[0, 0] == pytest.approx(0.97)
    # the driven and ambient autospectra arrive as a PSD pair — the
    # ratio is a reading of the two, not a third object
    driven = out['Random_excitation_psds']
    quiet = out['Random_noise_psds']
    assert driven.num_records == quiet.num_records == 5
    assert driven.response_dof == ['4', '7', '9001', '9002', '9003']
    assert driven.ordinate[0, 3] == pytest.approx(1e-4)
    assert driven.ordinate[2, 3] == pytest.approx(4e-5)
    assert quiet.ordinate[0, 3] == pytest.approx(1e-8)


def test_the_pair_divides_to_the_planted_ratio(tmp_path):
    """Driven 1e-4 over ambient 1e-8: the signal is the driven less the
    ambient, so the planted signal-to-noise is 10 log10(9999), a hair
    under 40 dB, at every line on the response channels; the drives
    plant theirs the same way — read through signal_to_noise, the one
    rule under every ratio view."""
    from hertzforge.core.snr import signal_to_noise

    path = _write_package(tmp_path / 'sysid.nc4')
    out = hertzforge.import_file(path)
    _x, rows, dofs, _dims = signal_to_noise(out['Random_excitation_psds'],
                                   out['Random_noise_psds'])
    assert dofs == ['4', '7', '9001', '9002', '9003']
    response_db = 10 * np.log10(np.real(rows[0, 1:]))
    assert np.allclose(response_db, 10 * np.log10((1e-4 - 1e-8) / 1e-8)), \
        'the planted response signal-to-noise, the noise taken off'
    drive_db = 10 * np.log10(np.real(rows[2, 1:]))
    assert np.allclose(drive_db, 10 * np.log10((4e-5 - 1e-8) / 1e-8))


def test_silent_ambient_reads_as_no_ratio_not_infinity(tmp_path):
    """A simulated run measures perfect silence; a zero ambient line
    has nothing to divide by and answers NaN, never infinity."""
    from hertzforge.core.snr import signal_to_noise

    path = _write_package(tmp_path / 'sysid.nc4', noise_level=0.0)
    out = hertzforge.import_file(path)
    _x, rows, _dofs, _dims = signal_to_noise(out['Random_excitation_psds'],
                                    out['Random_noise_psds'])
    assert np.all(np.isnan(np.real(rows)))


def test_the_package_survives_a_project_and_the_native_format(tmp_path):
    path = _write_package(tmp_path / 'sysid.nc4')
    project = hertzforge.Project('sysid')
    project.import_file(path)
    pair = [name for name in project.names if 'PSD' in name]
    assert len(pair) == 2, 'the driven and ambient densities'
    saved = str(tmp_path / 'sysid.hforge')
    project.save(saved)
    back = hertzforge.Project.open(saved)
    for name in pair:
        assert np.allclose(np.real(back[name].ordinate),
                           np.real(project[name].ordinate),
                           equal_nan=True)


def _write_streamed_sysid(path, seconds=4.0, fs=2048.0, snr_db=30.0,
                          seed=3, with_spec=False):
    """A system-ID run saved as time data: the streaming layout, with
    the ambient noise as the first stream and the driven excitation
    as the second — CREATE_NEW_STREAM's `time_data_1`. `with_spec`
    adds the Random environment and its specification, the way a real
    sysid stream carries its environment's requirement."""
    import netCDF4 as nc

    rng = np.random.default_rng(seed)
    samples = int(seconds * fs)
    noise_rms = 0.1
    driven_rms = noise_rms * 10 ** (snr_db / 20)
    ds = nc.Dataset(str(path), 'w')
    ds.file_version = '3.0.0'
    ds.sample_rate = fs
    ds.createDimension('response_channels', 2)
    ds.createDimension('time_samples', samples)
    ds.createDimension('time_samples_1', samples)
    quiet = ds.createVariable('time_data', 'f8',
                              ('response_channels', 'time_samples'))
    quiet[...] = rng.standard_normal((2, samples)) * noise_rms
    driven = ds.createVariable('time_data_1', 'f8',
                               ('response_channels', 'time_samples_1'))
    driven[...] = rng.standard_normal((2, samples)) * driven_rms
    ch = ds.createGroup('channels')
    ch.createDimension('n', 2)
    for name, column in (('node_number', ['101', '104']),
                         ('node_direction', ['Z+', 'Z+']),
                         ('unit', ['m/s^2', 'm/s^2']),
                         ('feedback_device', ['', ''])):
        var = ch.createVariable(name, str, ('n',))
        for i, value in enumerate(column):
            var[i] = value
    if with_spec:
        ds.createDimension('num_environments', 1)
        ds.createVariable('environment_names', str,
                          ('num_environments',))[0] = 'Random'
        types = ds.createVariable('environment_types', int,
                                  ('num_environments',))
        types[0] = 1
        g = ds.createGroup('Random')
        g.samples_per_frame = 512
        g.frames_in_cpsd = 6
        g.cpsd_overlap = 0.5
        g.cpsd_window = 'hann'
        g.createDimension('control_channels', 2)
        g.createDimension('lines', 4)
        g.createVariable('control_channel_indices', 'i4',
                         ('control_channels',))[...] = [0, 1]
        g.createVariable('specification_frequency_lines', 'f8',
                         ('lines',))[...] = [50.0, 100.0, 200.0, 400.0]
        for name in ('specification_cpsd_matrix_real',
                     'specification_cpsd_matrix_imag'):
            var = g.createVariable(
                name, 'f8', ('lines', 'control_channels',
                             'control_channels'))
            var[...] = np.broadcast_to(
                np.eye(2) * 1e-3 if 'real' in name
                else np.zeros((2, 2)), (4, 2, 2))
    ds.close()
    return str(path)


def test_every_stream_imports_not_just_the_first(tmp_path):
    path = _write_streamed_sysid(tmp_path / 'sysid_stream.nc4')
    out = hertzforge.import_file(path)
    assert 'time_data' in out and 'time_data_2' in out, \
        'the driven excitation is the second stream, and it used to vanish'
    assert out['time_data_2'].ordinate.std() > \
        10 * out['time_data'].ordinate.std(), \
        'the driven stream is the loud one'


def test_the_streams_densities_read_the_planted_ratio(tmp_path):
    """Broadband driven at 30 dB over broadband ambient: compute the
    two PSDs, divide, read the planted number back — the workflow as
    a script, exactly as the app's Ratio reading does it."""
    from hertzforge.core.snr import signal_to_noise

    path = _write_streamed_sysid(tmp_path / 'sysid_stream.nc4')
    project = hertzforge.Project('sysid')
    project.import_file(path)
    driven_psds = project[project.compute_psds('Time History (2)')]
    project['Time History'].averaging = \
        project['Time History (2)'].averaging
    quiet_psds = project[project.compute_psds('Time History')]
    _x, rows, dofs, _dims = signal_to_noise(driven_psds, quiet_psds)
    db = 10 * np.log10(np.real(rows[:, 5:-5]))
    # nanmedian: these densities are one unaveraged frame, whose lines
    # scatter so widely that about one in a thousand driven lines falls
    # under its ambient by chance — no signal there, NaN (`core.snr`)
    assert np.nanmedian(db) == pytest.approx(30.0, abs=1.0)
    assert dofs == ['101Z+', '104Z+']


def test_signal_to_noise_refuses_disjoint_channels():
    from hertzforge.core.data import Psd
    from hertzforge.core.snr import signal_to_noise

    freq = np.linspace(1.0, 100.0, 50)
    a = Psd(abscissa=freq, ordinate=np.ones((1, 50)),
            response_dof=['101Z+'])
    b = Psd(abscissa=freq, ordinate=np.ones((1, 50)),
            response_dof=['999X+'])
    with pytest.raises(ValueError, match='share no'):
        signal_to_noise(a, b)


def test_signal_to_noise_refuses_mismatched_lines():
    from hertzforge.core.data import Psd
    from hertzforge.core.snr import signal_to_noise

    a = Psd(abscissa=np.linspace(1.0, 100.0, 50),
            ordinate=np.ones((1, 50)), response_dof=['101Z+'])
    b = Psd(abscissa=np.linspace(1.0, 200.0, 50),
            ordinate=np.ones((1, 50)), response_dof=['101Z+'])
    with pytest.raises(ValueError, match='frequency lines'):
        signal_to_noise(a, b)


def test_any_number_of_streams_import_in_order(tmp_path):
    """A run can stop and restart its stream as often as it likes —
    system ID makes two, but nothing limits the count. Twelve
    streams, each louder than the last, import in stream order —
    twelve rather than a few because double digits are where a
    string sort would slide _10 in between _1 and _2."""
    from itertools import pairwise

    import netCDF4 as nc

    path = str(tmp_path / 'many.nc4')
    ds = nc.Dataset(path, 'w')
    ds.file_version = '3.0.0'
    ds.sample_rate = 1024.0
    ds.createDimension('response_channels', 1)
    rng = np.random.default_rng(11)
    for k in range(12):
        suffix = '' if k == 0 else f'_{k}'
        ds.createDimension(f'time_samples{suffix}', 512)
        var = ds.createVariable(f'time_data{suffix}', 'f8',
                                ('response_channels',
                                 f'time_samples{suffix}'))
        var[...] = rng.standard_normal((1, 512)) * 2.0 ** k
    ch = ds.createGroup('channels')
    ch.createDimension('n', 1)
    for name, value in (('node_number', '101'), ('node_direction', 'Z+'),
                        ('unit', 'm/s^2'), ('feedback_device', '')):
        var = ch.createVariable(name, str, ('n',))
        var[0] = value
    ds.close()

    out = hertzforge.import_file(path)
    keys = ['time_data'] + [f'time_data_{k}' for k in range(2, 13)]
    assert [key for key in out if key.startswith('time_data')] == keys
    levels = [float(out[key].ordinate.std()) for key in keys]
    assert all(b > 1.5 * a for a, b in pairwise(levels)), \
        'stream order held: each one louder than the one before'


def test_quiet_then_loud_two_streams_earn_the_question(tmp_path):
    from hertzforge.io.rattlesnake import streamed_sysid_candidate

    path = _write_streamed_sysid(tmp_path / 'sysid_stream.nc4')
    assert streamed_sysid_candidate(path)


def test_matched_levels_and_extra_streams_do_not(tmp_path):
    """A run that stopped and restarted its stream once has two halves
    at one level; a run with three streams is not the two-phase shape;
    a spectral package has no streams at all."""
    from hertzforge.io.rattlesnake import streamed_sysid_candidate

    same = _write_streamed_sysid(tmp_path / 'same.nc4', snr_db=0.0)
    assert not streamed_sysid_candidate(same)

    import netCDF4 as nc

    three = _write_streamed_sysid(tmp_path / 'three.nc4')
    with nc.Dataset(three, 'a') as ds:
        ds.createDimension('time_samples_2', 64)
        var = ds.createVariable('time_data_2', 'f8',
                                ('response_channels', 'time_samples_2'))
        var[...] = np.zeros((2, 64))
    assert not streamed_sysid_candidate(three)

    package = _write_package(tmp_path / 'package.nc4')
    assert not streamed_sysid_candidate(package)


def test_a_spectral_package_declares_itself_system_id(tmp_path):
    path = _write_package(tmp_path / 'sysid.nc4')
    assert rattlesnake.project_type(path) == 'System ID'
    project = hertzforge.Project('run')
    project.import_file(path)
    assert project.project_type == 'System ID'


def test_a_streamed_sysid_save_keeps_its_environment_type(tmp_path):
    """A stream from a sysid run is indistinguishable from a run of
    its environment; the person switches the type, the file cannot."""
    path = _write_streamed_sysid(tmp_path / 'stream.nc4')
    assert rattlesnake.project_type(path) is None, \
        'this synthesized stream names no environments at all'


def test_the_sysid_report_renders_from_a_package(tmp_path):
    import json

    from hertzforge.report import render_html

    path = _write_package(tmp_path / 'sysid.nc4')
    project = hertzforge.Project('run')
    project.import_file(path)
    project.set_basis(*list(project))
    name = project.generate_report('sysid')
    html = render_html(project[name], project)
    payload = json.loads(html.split('type="application/json">')[1]
                         .split('</script>')[0])
    captions = [block.get('caption', '') for block in payload['blocks']]
    # no CMIF: a system ID identifies a plant rather than counting
    # modes (Brandon, 2026-08-23). The densities overlaid, the
    # coherence and the ratio are the readings.
    assert not any('Indicator' in c for c in captions)
    assert any('densities overlaid' in c for c in captions)
    assert any('Signal to noise' in c for c in captions)
    # 2-D only (Brandon, 2026-10-05: the stage made the files too
    # large), and the coherence is the map
    assert not any(block.get('kind') == 'stage'
                   for block in payload['blocks']), 'no 3-D figure'
    assert any(block.get('kind') == 'map' for block in payload['blocks']), \
        'the coherence reads as a map'
    assert not any('Drive point' in c for c in captions), \
        'a package has no drive points; that block stays an unbound slot'


def test_a_specification_never_fills_a_density_slot(tmp_path):
    """Delete both PSDs from a System ID project holding the stream's
    imported specification, and both PSD slots must come back gray —
    the spec slid past the per-type narrowing into the noise slot,
    because the type expects no Specification for the narrowing to
    key on (Brandon caught it deleting the demo's PSDs)."""
    from hertzforge.core.data import Psd, Specification
    from hertzforge.core.report import missing_expectations

    freq = np.linspace(2.0, 1000.0, 50)
    objects = {
        'Specification': Specification(
            abscissa=freq, ordinate=np.full((2, 50), 1e-3),
            response_dof=['101Z+', '104Z+'],
            ordinate_dim=['acceleration**2/frequency'] * 2),
    }
    missing = [name for name, *_rest in missing_expectations(
        'System ID', objects)]
    assert missing.count('PSD') == 2, 'both density slots stay gray'
    # and a real density still fills its slot
    objects['PSDs'] = Psd(
        abscissa=freq, ordinate=np.full((2, 50), 1e-4),
        response_dof=['101Z+', '104Z+'],
        ordinate_dim=['acceleration**2/frequency'] * 2)
    missing = [name for name, *_rest in missing_expectations(
        'System ID', objects)]
    assert missing.count('PSD') == 1, 'one density fills one slot'


def test_a_mixed_stream_splits_into_one_figure_per_type():
    """Force and acceleration channels must not share a time axis
    (Brandon, 2026-08-23 — one plot per type): a stream carrying both
    gets one figure per quantity, excitation types first, for each of
    the two streams."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.report import sysid_template

    t = np.arange(64) / 64.0

    def stream(scale):
        return TimeHistory(
            t, np.ones((3, len(t))) * scale,
            response_dof=['9001X+', '101Z+', '104Z+'],
            ordinate_dim=['force', 'acceleration', 'acceleration'],
            ordinate_unit=['N', 'm/s**2', 'm/s**2'])

    report = sysid_template({'Noise': stream(0.01),
                             'Excitation': stream(1.0)})
    plots = [b for b in report.blocks if b.get('kind') == 'plot'
             and b.get('source') in ('Noise', 'Excitation')]
    assert [(b['source'], b.get('select')) for b in plots] == [
        ('Noise', 'dim:force'), ('Noise', 'dim:acceleration'),
        ('Excitation', 'dim:force'), ('Excitation', 'dim:acceleration')]
    assert 'force' in plots[0]['caption']
    assert 'noise' in plots[0]['caption']


def test_the_densities_overlay_per_quantity_and_pair_by_channel():
    """The noise and excitation densities read together, one figure
    per quantity (Brandon, 2026-08-23) — the driven level solid and
    the ambient one dashed in the same color, so a channel and its
    own floor are one pair. No CMIF: a system ID identifies a plant,
    it does not count modes."""
    from hertzforge.core.data import Psd
    from hertzforge.core.report import sysid_template
    from hertzforge.report import _build_block

    f = np.arange(1.0, 9.0)

    def densities(scale):
        return Psd(f, np.ones((3, len(f))) * scale,
                   response_dof=['9001X+', '101Z+', '104Z+'],
                   ordinate_dim=['force**2/frequency',
                                 'acceleration**2/frequency',
                                 'acceleration**2/frequency'],
                   ordinate_unit=['N', 'm/s**2', 'm/s**2'])

    objects = {'Noise PSDs': densities(1e-4),
               'Excitation PSDs': densities(1.0)}
    report = sysid_template(objects)
    assert not [b for b in report.blocks if b.get('mode') == 'cmif'], \
        'the CMIF is gone from this report'
    # one flat figure per quantity (Brandon, 2026-08-23; flat since
    # 2026-10-05, when the report went 2-D only)
    pairs = [b for b in report.blocks if b.get('mode') == 'pair']
    assert [b['select'] for b in pairs] == ['dim:force', 'dim:acceleration']
    assert all(b['source'] == 'Excitation PSDs'
               and b['floor'] == 'Noise PSDs' for b in pairs), \
        'the louder set leads, as it does in the ratio below'
    # the ratio still follows, reading the same pair
    ratio = next(b for b in report.blocks if b.get('mode') == 'ratio')
    assert (ratio['source'], ratio['floor']) == ('Excitation PSDs',
                                                 'Noise PSDs')
    assert report.blocks.index(pairs[-1]) < report.blocks.index(ratio)

    built = _build_block(pairs[1], objects, hertzforge.SI, [])
    assert built['kind'] == 'plot'
    assert [(c['label'], c.get('dash', False)) for c in built['curves']] == [
        ('Excitation PSDs: 101Z+', False), ('Noise PSDs: 101Z+', True),
        ('Excitation PSDs: 104Z+', False), ('Noise PSDs: 104Z+', True)], \
        'the acceleration channels only, each with its ambient dashed'


@pytest.mark.parametrize('budget', [100_000, 60])
def test_overlaid_densities_are_drawn_flat_across_their_bins(monkeypatch, budget):
    """Two densities overlaid were each joined point to point, where either alone is drawn flat
    across its bins. Both the exported page (the curve's `steps`, else the block's, over the
    curve's edges) and the app step them, whole and thinned, each peak across its own bin."""
    from hertzforge import report
    from hertzforge.core.data import Psd
    from hertzforge.report.views import _plot

    monkeypatch.setattr(report, 'MAX_POINTS_PER_CURVE', budget)
    f = np.arange(1.0, 401.0)
    level = 1.0 + np.random.default_rng(3).random((2, f.size))
    level[0, 122], level[1, 301] = 50.0, 80.0
    loud, quiet = (Psd(f, level * scale, response_dof=['1Z+', '2Z+'],
                       ordinate_dim='acceleration**2/frequency', ordinate_unit='m/s**2')
                   for scale in (1.0, 1e-4))
    (built,) = report._build_block(
        {'kind': 'plot', 'mode': 'pair', 'source': 'L', 'floor': 'Q', 'caption': ''},
        {'L': loud, 'Q': quiet}, hertzforge.SI, []),
    drawn = _plot(built, 'L')['series']
    assert len(built['curves']) == len(drawn) == 4
    for k, (curve, line) in enumerate(zip(built['curves'], drawn, strict=True)):
        assert curve.get('steps', built.get('steps')) is True, 'the exported page joins the points'
        assert line['shape'] == 'steps'
        edges = np.asarray(curve.get('edges') or built['edges'], dtype=float)
        assert (len(curve['y']) < f.size) == (budget < f.size)
        assert edges.size == len(curve['y']) + 1 and (np.diff(edges) > 0).all()
        assert edges[0] == 0.5 and edges[-1] == 400.5
        top = int(np.argmax(curve['y']))
        assert edges[top] <= (122.5, 301.5)[k // 2] < edges[top + 1]


def test_a_silent_channel_is_not_a_legend_entry():
    """The ambient recording of a drive channel is exactly zero — the
    shaker was off — and zero has no place on a log axis. A legend
    entry for a curve that draws nothing is a claim the figure does
    not support, so the curve goes and the caption says why."""
    from hertzforge.core.data import Psd
    from hertzforge.report import _build_block

    f = np.arange(1.0, 9.0)
    quiet = Psd(f, np.zeros((1, len(f))), response_dof=['9001X+'],
                ordinate_dim='force**2/frequency', ordinate_unit='N')
    loud = Psd(f, np.ones((1, len(f))), response_dof=['9001X+'],
               ordinate_dim='force**2/frequency', ordinate_unit='N')
    objects = {'Noise': quiet, 'Excitation': loud}
    block = {'kind': 'plot', 'mode': 'pair', 'source': 'Excitation',
             'floor': 'Noise', 'caption': 'Densities overlaid'}
    built = _build_block(block, objects, hertzforge.SI, [])
    assert [c['label'] for c in built['curves']] == ['Excitation: 9001X+']
    assert 'recorded exactly zero' in built['caption']

    # and with both sides real, nothing is dropped and nothing is said
    objects['Noise'] = Psd(f, np.full((1, len(f)), 1e-6),
                           response_dof=['9001X+'],
                           ordinate_dim='force**2/frequency',
                           ordinate_unit='N')
    built = _build_block(block, objects, hertzforge.SI, [])
    assert len(built['curves']) == 2
    assert built['caption'] == 'Densities overlaid'


@pytest.mark.parametrize('template', ['random_template', 'sysid_template'])
def test_the_random_and_system_id_reports_are_2d_only(template):
    """No 3-D stage in the random, random-and-sine or system ID
    reports, and the coherence is the map (Brandon, 2026-10-05: the
    3-D plots made the report files too large)."""
    from hertzforge.core import report as templates
    from hertzforge.core.data import MultipleCoherence, Psd

    f = np.arange(1.0, 9.0)

    def densities(scale):
        return Psd(f, np.ones((2, len(f))) * scale,
                   response_dof=['101Z+', '104Z+'],
                   ordinate_dim='acceleration**2/frequency')

    objects = {'Noise PSDs': densities(1e-4),
               'Excitation PSDs': densities(1.0),
               'Multiple Coherence': MultipleCoherence(
                   f, np.ones((2, len(f))), response_dof=['101Z+', '104Z+'])}
    blocks = getattr(templates, template)(objects, object_groups=[]).blocks
    assert not [b for b in blocks if b.get('mode') == 'stage']
    coherence = [b for b in blocks
                 if b.get('source') == '@basis:MultipleCoherence']
    assert coherence and all(b['mode'] == 'map' for b in coherence)


def test_a_flat_figure_continues_rather_than_dropping_channels():
    """Thirty FRFs are two figures, 24 and 6, and twenty paired
    channels are two figures of a dozen and eight: nothing is dropped
    now the stage that held them all is gone (2026-10-05)."""
    from hertzforge.core.data import Frf, Psd
    from hertzforge.report import _build_block

    f = np.arange(1.0, 9.0)
    dofs = [f'{k}Z+' for k in range(1, 31)]
    frf = Frf(f, np.ones((30, len(f)), dtype=complex), response_dof=dofs,
              reference_dof=['900Z+'] * 30)
    pages = _build_block({'kind': 'plot', 'mode': 'curves', 'source': 'F',
                          'caption': 'Plant'}, {'F': frf},
                         hertzforge.SI, [])
    assert [len(p['curves']) for p in pages] == [24, 6]
    assert pages[1]['caption'].endswith('channels 25–30 of 30')

    def densities(scale):
        return Psd(f, np.ones((20, len(f))) * scale, response_dof=dofs[:20],
                   ordinate_dim='acceleration**2/frequency')

    pairs = _build_block({'kind': 'plot', 'mode': 'pair', 'source': 'D',
                          'floor': 'N', 'caption': 'Pair'},
                         {'D': densities(1.0), 'N': densities(1e-4)},
                         hertzforge.SI, [])
    assert [len(p['curves']) for p in pairs] == [24, 16]
    assert pairs[1]['caption'].endswith('channels 13–20 of 20')
