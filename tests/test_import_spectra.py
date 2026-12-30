"""Breakpoint tables with no measurement behind them, and the responses a
Nastran punch file holds: what comes in, how it is marked, and what is
refused.

The punch fixtures are written by hand from one vendor's public layout, with the
sequence numbers a solver writes in columns 73-80.
"""

from __future__ import annotations

import warnings

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import SIM, Psd, ShockSpecification, Specification, TimeHistory
from hertzforge.io import ImportNote, punch_results, spectrum_tables
from hertzforge.io.spectrum_tables import asd_from_text, is_inherited, srs_from_text

G = 9.80665
INCH = 0.0254


def noted(call):
    """(what it returns, its notes)."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        out = call()
    return out, [str(w.message) for w in caught if issubclass(w.category, ImportNote)]


# ---- ASD tables -----------------------------------------------------------------------

ASD = 'Frequency (Hz),ASD (g²/Hz)\n20,0.01\n80,0.04\n350,0.04\n2000,0.007\n'


def test_an_asd_table_file_is_recognized_and_marked_inherited(tmp_path):
    path = tmp_path / 'levels.csv'
    path.write_text(ASD, encoding='utf-8')
    spec, notes = noted(lambda: hertzforge.import_file(str(path), dof='101Z+'))
    assert type(spec) is Specification and spec.interpolation == 'log_log'
    np.testing.assert_array_equal(spec.abscissa, [20, 80, 350, 2000])
    np.testing.assert_allclose(np.real(spec.ordinate[0]),
                               np.array([0.01, 0.04, 0.04, 0.007]) * G ** 2, rtol=1e-14)
    assert spec.response_dof == spec.reference_dof == ['101Z+']
    assert spec.ordinate_unit == ['g'] and not spec.has_limits and notes == []
    assert is_inherited(spec) and spec.comment == ['inherited table: ASD from levels.csv']
    assert spec.source is None


def test_the_mark_survives_the_project_file(tmp_path):
    asd_from_text(ASD, dof='1Z+').save(tmp_path / 'spec.hforge')
    assert is_inherited(hertzforge.load(tmp_path / 'spec.hforge'))
    derived = Specification([20.0, 2000.0], [[1.0, 1.0]], response_dof='1Z+',
                            reference_dof='1Z+', comment='from data')
    assert not is_inherited(derived)


def test_slopes_give_the_levels_they_reach():
    # 10 log10 of the level ratio, per octave: +3 over two octaves is +6 dB
    spec = asd_from_text('Frequency (Hz)\tASD (g^2/Hz)\tSlope (dB/oct)\n'
                         '20\t0.01\t\n80\t\t3\n350\t0.04\t0\n700\t\t-6\n', dof='1Z+')
    low = 0.01 * 10 ** 0.6
    np.testing.assert_allclose(np.real(spec.ordinate[0]) / G ** 2,
                               [0.01, low, 0.04, 0.04 * 10 ** -0.6], rtol=1e-12)


def test_a_slope_that_contradicts_its_level_is_noted_and_the_level_kept():
    spec, notes = noted(lambda: asd_from_text(
        'Frequency (Hz),ASD (g²/Hz),Slope\n20,0.01,\n40,0.03,3\n', dof='1Z+'))
    assert np.real(spec.ordinate[0, 1]) == pytest.approx(0.03 * G ** 2)
    assert any('breakpoint 2 at 40 Hz gives a level +1.77 dB' in n for n in notes)


@pytest.mark.parametrize('unit, factor', [
    ('g²/Hz', G ** 2), ('G^2/Hz', G ** 2), ('g**2/Hz', G ** 2), ('g2/Hz', G ** 2),
    ('(m/s²)²/Hz', 1.0), ('(in/s^2)^2/Hz', INCH ** 2)])
def test_a_density_unit_is_read_in_each_way_it_is_written(unit, factor):
    spec = asd_from_text('20, 2\n200, 2\n', dof='1Z+', frequency_unit='Hz', level_unit=unit)
    assert spec.ordinate_dim == ['acceleration**2/frequency']
    np.testing.assert_allclose(np.real(spec.ordinate), 2 * factor, rtol=1e-14)


@pytest.mark.parametrize('text, options, said', [
    ('Frequency (Hz),ASD\n20,1\n40,1\n', {}, 'the level has no unit'),
    ('Frequency,ASD (g²/Hz)\n20,1\n40,1\n', {}, 'the frequency has no unit'),
    ('20 1\n40 1\n', {}, 'has no unit'),
    ('Frequency (Hz),ASD (m/s²/Hz)\n20,1\n40,1\n', {}, 'not a density unit'),
    ('Frequency (Hz),ASD (g)\n20,1\n40,1\n', {}, 'not a density unit'),
    (ASD, {'level_unit': '(m/s²)²/Hz'}, 'leave one out'),
    ('Frequency (Hz),ASD (g²/Hz)\n20,1\n', {}, 'has 1 breakpoint;'),
    ('Frequency (Hz),ASD (g²/Hz)\n20,1\n40,1\n30,1\n', {}, 'breakpoint 3 is at 30 Hz'),
    ('Frequency (Hz),ASD (g²/Hz)\n20,1\n40,0\n', {}, 'breakpoint 2 at 40 Hz has a level of 0'),
    ('Frequency (Hz),ASD (g²/Hz)\n20,1\n40,\n', {}, 'neither a level nor a slope'),
    ('Frequency (Hz),ASD (g²/Hz),Slope\n20,,3\n40,1,\n', {}, 'needs a level before it'),
    ('Frequency (Hz),ASD (g²/Hz)\n20,1\n40,high\n', {}, "Row 3, PSD: 'high'"),
])
def test_an_asd_table_that_is_not_pinned_down_is_refused(text, options, said):
    with pytest.raises(ValueError, match='pasted text: ') as caught:
        asd_from_text(text, dof='1Z+', **options)
    assert said in str(caught.value)


def test_one_tolerance_comes_in_as_limits_and_a_changing_one_is_noted():
    spec, notes = noted(lambda: asd_from_text(
        'Frequency (Hz),ASD (g²/Hz),Alarm,Abort-,Abort+\n'
        '20,1,3,6,6\n200,1,3,6,4\n2000,1,,,\n', dof='1Z+'))
    level = G ** 2
    np.testing.assert_allclose(spec.limits['warning_upper'], level * 10 ** 0.3)
    np.testing.assert_allclose(spec.limits['warning_lower'], level * 10 ** -0.3)
    np.testing.assert_allclose(spec.limits['abort_lower'], level * 10 ** -0.6)
    assert 'abort_upper' not in spec.limits
    assert any('abort band above the level changes' in n for n in notes)


def test_a_time_history_is_not_taken_for_a_table(tmp_path):
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),Frequency (Hz)\n' + ''.join(f'{k / 8},5\n' for k in range(16)))
    assert not spectrum_tables.sniff_asd(path) and not spectrum_tables.sniff_srs(path)
    assert isinstance(noted(lambda: hertzforge.import_file(str(path)))[0], TimeHistory)


# ---- a table, or channels against time ------------------------------------------------

SRS = 'Natural Frequency (Hz),SRS (g),Q\n100,20,10\n1200,900,10\n10000,900,10\n'


def imported(tmp_path, text, name='levels.csv', **options):
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return noted(lambda: hertzforge.import_file(str(path), **options))[0]


NO_CLOCK = 'neither a time column nor'


@pytest.mark.parametrize('text, kind, refusal', [
    (ASD, Specification, NO_CLOCK), (SRS, ShockSpecification, NO_CLOCK),
    ('# Sample Rate: 512 kg\n' + ASD, Specification, 'which is not a frequency'),
    ('Frequency (Hz),ASD (g²/Hz),Time (s),Time (ms)\n20,0.01,0,0\n80,0.04,1,1000\n',
     Specification, 'each named for time')])
def test_a_table_delimited_text_refuses_is_a_specification(tmp_path, text, kind, refusal):
    path = tmp_path / 'levels.csv'
    path.write_text(text, encoding='utf-8')
    with pytest.raises(ValueError, match=refusal):
        hertzforge.import_file(str(path), format='delimited')
    assert type(imported(tmp_path, text)) is kind


@pytest.mark.parametrize('text', [ASD, SRS])
@pytest.mark.parametrize('options', [
    {'sample_rate': 512.0}, {'sample_rate': 512.0, 'names': ['a', 'b']},
    {'missing': 'keep', 'sample_rate': 512.0}, {'columns': [1], 'sample_rate': 512.0}])
def test_an_option_of_delimited_text_reads_a_frequency_table_as_channels(tmp_path, text,
                                                                         options):
    if 'names' in options and text is SRS:
        options = {**options, 'names': ['a', 'b', 'c']}
    found = imported(tmp_path, text, **options)
    named = imported(tmp_path, text, format='delimited', **options)
    assert type(found) is TimeHistory
    np.testing.assert_array_equal(found.abscissa, named.abscissa)
    np.testing.assert_array_equal(found.ordinate, named.ordinate)
    assert found.response_dof == named.response_dof


@pytest.mark.parametrize('options, error, said', [
    ({'units': 'g'}, ValueError, NO_CLOCK),
    ({'time_column': 0}, ValueError, 'the time column Frequency is in'),
    ({'sample_rate': -1.0}, ValueError, 'sample_rate must be a positive number'),
    ({'length_unit': 'm'}, TypeError, 'read_delimited')])
def test_an_option_no_table_takes_is_refused_as_delimited_text_refuses_it(tmp_path, options,
                                                                          error, said):
    with pytest.raises(error, match=said):
        imported(tmp_path, ASD, **options)


@pytest.mark.parametrize('text', [
    'Sample Rate: 512\n' + ASD, '# Sample Rate: 512\n' + SRS, 'dt = 0.01 s\n' + ASD,
    'Frequency (Hz),ASD (g²/Hz),Time (s)\n' + ''.join(f'{20 + k},0.01,{k / 8}\n'
                                                       for k in range(8))])
def test_a_frequency_column_in_a_file_that_states_its_sampling_is_a_channel(tmp_path, text):
    found = imported(tmp_path, text)
    assert type(found) is TimeHistory and found.response_dof[0].endswith('Frequency')


def test_a_text_file_whose_first_word_is_tdms_lead_in_is_still_text(tmp_path):
    found = imported(tmp_path, 'TDSm,Time (s)\n' + ''.join(f'{k % 3},{k / 8}\n'
                                                          for k in range(8)))
    assert type(found) is TimeHistory and found.response_dof == ['TDSm']


# ---- SRS tables ---------------------------------------------------------------------------

def test_an_srs_table_keeps_its_points_and_its_q(tmp_path):
    path = tmp_path / 'shock.csv'
    path.write_text('# Q: 25\nNatural Frequency (Hz),SRS (g)\n100,20\n1200,900\n10000,900\n')
    spec, notes = noted(lambda: hertzforge.import_file(str(path), format='srs_table',
                                                       dof=['1X+', '1Y+']))
    assert type(spec) is ShockSpecification and (spec.q, spec.kind) == (25.0, 'maximax')
    np.testing.assert_array_equal(spec.abscissa, [100, 1200, 10000])
    np.testing.assert_allclose(spec.ordinate, np.array([[20, 900, 900]] * 2) * G, rtol=1e-14)
    assert spec.response_dof == ['1X+', '1Y+'] and is_inherited(spec) and notes == []


@pytest.mark.parametrize('heading', ['Frequency_Hz', 'Natural_Frequency_Hz',
                                     'Natural Frequency (Hz)', 'freq_hz'])
def test_a_spectrum_table_takes_more_names_for_its_frequency(tmp_path, heading):
    path = tmp_path / 'levels.csv'
    path.write_text(f'{heading},ASD (g²/Hz)\n20,0.01\n80,0.04\n', encoding='utf-8')
    assert spectrum_tables.sniff_asd(path)
    spec, notes = noted(lambda: hertzforge.import_file(str(path), dof='1Z+'))
    assert type(spec) is Specification and notes == []
    np.testing.assert_array_equal(spec.abscissa, [20, 80])


@pytest.mark.parametrize('text', [
    'Hz g2/Hz\n20 1\n200 1\n',
    'Frequency (Hz) ASD (g²/Hz)\n20 1\n200 1\n',
    '  Frequency [Hz]   ASD [g²/Hz]\n  20   1\n 200   1\n',
    '# levels, rev 2\n\nHz g2/Hz\n20 1\n200 1\n',
    'Frequency (Hz) ASD (g²/Hz) Slope (dB/oct)\n20 1 0\n200 1 0\n'])
def test_a_table_typed_with_spaces_is_read_with_its_heading(text):
    """The rows were split at their spaces and the heading was not, so a heading refused a table
    that reads without one."""
    spec = asd_from_text(text, dof='1Z+')
    assert spec.abscissa.tolist() == [20.0, 200.0]
    assert np.allclose(spec.ordinate, [[G ** 2, G ** 2]])


def test_a_typed_srs_is_read_with_its_heading_and_its_q():
    spec = srs_from_text('Frequency (Hz) SRS (g) Q\n100 20 10\n2000 900 10', dof='1Z+')
    assert spec.q == 10.0 and np.allclose(spec.ordinate, [[20 * G, 900 * G]])


@pytest.mark.parametrize('first', ['.5', '+0.5', '0.5'])
def test_a_typed_value_may_begin_with_a_point_or_a_sign(first):
    # a row of values and no heading, though it has one value fewer than the next
    spec = asd_from_text(f'{first} 1\n20 1 0', dof='1Z+', frequency_unit='Hz', level_unit='g²/Hz')
    assert spec.abscissa.tolist() == [0.5, 20.0]


@pytest.mark.parametrize('text, said', [
    ('Frequency Hz ASD g2/Hz\n20 1\n200 1\n',
     "the heading 'Frequency Hz ASD g2/Hz' does not split at its spaces into the 2 columns"),
    ('Frequency (Hz) ASD (g²/Hz) Slope (dB/oct)\n20 1 3\n\n200 1\n',
     'line 4 has 2 values where another has 3')])
def test_a_typed_table_whose_columns_are_not_pinned_down_is_refused(text, said):
    with pytest.raises(ValueError, match='pasted text: ') as caught:
        asd_from_text(text, dof='1Z+')
    assert said in str(caught.value)


def test_an_srs_q_is_read_from_its_column_or_the_caller():
    table = 'Frequency (Hz),SRS (g),Q\n100,20,10\n2000,900,10\n'
    spec, notes = noted(lambda: srs_from_text(table, dof='1Z+'))
    assert spec.q == 10.0 and notes == []
    assert srs_from_text('100 20\n2000 900', dof='1Z+', q=50, frequency_unit='Hz',
                         level_unit='g').q == 50.0


@pytest.mark.parametrize('text, options, said', [
    ('Frequency (Hz),SRS (g)\n100,20\n2000,900\n', {}, 'states no Q'),
    ('Frequency (Hz),SRS (g),Q\n100,20,10\n2000,900,50\n', {}, 'two Qs, 10 in line 2 and 50'),
    ('Frequency (Hz),SRS (g),Q\n100,20,10\n2000,900,10\n', {'q': 25}, 'states two Qs'),
    ('# Q: high\nFrequency (Hz),SRS (g)\n100,20\n2000,900\n', {}, 'a Q is a positive number'),
    ('Frequency (Hz),SRS\n100,20\n2000,900\n', {'q': 10}, 'the level has no unit'),
    ('Frequency (Hz),SRS (g²/Hz)\n100,20\n2000,900\n', {'q': 10}, "'g²/Hz'"),
    ('Frequency (Hz),SRS (g)\n100,20\n2000,\n', {'q': 10}, 'breakpoint 2 at 2000 Hz'),
])
def test_an_srs_table_that_is_not_pinned_down_is_refused(text, options, said):
    with pytest.raises(ValueError) as caught:
        srs_from_text(text, dof='1Z+', **options)
    assert said in str(caught.value)


# ---- Nastran punch ----------------------------------------------------------------------------

STEPS = np.arange(9) * 1e-3
LINES = np.array([10.0, 25.0, 60.0, 200.0])


def value(grid, component, key):
    """A result no two rows share."""
    return grid * 100.0 + component * 10.0 + key


def punch(path, output, by, keys, *, grids=(1, 5), form='REAL', by_grid=True, subcase=1,
          random=None, says=None, scale=1.0, append=False):
    """A punch as documented: a point's rows are at times where nothing
    follows its id. `random` writes a random id in place of the subcase, and
    `says` other words after the point's id."""
    lines = ['$TITLE   = SYNTHETIC', '$SUBTITLE=', '$LABEL   =', f'${output}',
             f'${form} OUTPUT', f'$SUBCASE ID = {subcase:11d}' if random is None
             else f'$RANDOM ID = {random:11d}']
    if says is None:
        says = '' if by == 'TIME' else f'IDENTIFIED BY {by}'

    def row(first, grid, key):
        v = [scale * value(grid, k, key) for k in range(6)]
        return [f'{first:<17}G' + ''.join(f'{x:18.6E}' for x in v[:3]),
                '-CONT-            ' + ''.join(f'{x:18.6E}' for x in v[3:])]

    if by_grid:
        for grid in grids:
            lines.append(f'$POINT ID = {grid:11d}  {says}')
            for key in keys:
                lines += row(f'{key:17.6E}', grid, key)
    else:
        for key in keys:
            lines.append(f'${by} = {key:15.7E}')
            for grid in grids:
                lines += row(f'{grid:10d}', grid, key)
    text = '\n'.join(f'{line:<72.72}{n + 1:8d}' for n, line in enumerate(lines)) + '\n'
    with open(path, 'a' if append else 'w') as f:
        f.write(text)
    return path


@pytest.mark.parametrize('by_grid', [True, False])
def test_a_punched_transient_reads_as_a_prediction(tmp_path, by_grid):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'TIME', STEPS, by_grid=by_grid)
    history, notes = noted(lambda: hertzforge.import_file(str(path), units='in/s**2'))
    assert isinstance(history, TimeHistory) and history.source == SIM
    assert all(c.startswith('model prediction: acceleration, subcase 1')
               for c in history.comment)
    np.testing.assert_allclose(history.abscissa, STEPS, atol=1e-12)
    assert history.response_dof[:6] == ['1X+', '1Y+', '1Z+', '1RX+', '1RY+', '1RZ+']
    row = history.response_dof.index('5Y+')
    # printed to seven figures
    np.testing.assert_allclose(history.ordinate[row], value(5, 1, STEPS) * INCH, rtol=1e-6)
    turning = history.response_dof.index('5RY+')
    assert history.ordinate_dim[row] == 'acceleration'
    assert history.dimension_hint[turning] == 'angular_acceleration'
    assert history.ordinate_dim[turning] == 'unknown', 'only the translations were stated'
    assert any('angular acceleration' in n for n in notes)


def test_a_punched_random_response_reads_as_a_density(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION - PSDF', 'FREQUENCY', LINES)
    psd, _ = noted(lambda: hertzforge.import_file(str(path), units='in/s**2'))
    assert isinstance(psd, Psd) and psd.source == SIM and psd.interpolation == 'log_log'
    row = psd.response_dof.index('5Z+')
    assert psd.reference_dof[row] == '5Z+'
    assert psd.ordinate_dim[row] == 'acceleration**2/frequency'
    np.testing.assert_allclose(np.real(psd.ordinate[row]), value(5, 2, LINES) * INCH ** 2,
                               rtol=1e-6)


@pytest.mark.parametrize('output', ['ACCELERATION - PSDF', 'VELOCITY - PSDF',
                                    'DISPLACEMENTS - PSD'])
def test_each_random_id_is_a_density_of_its_own(tmp_path, output):
    path = punch(tmp_path / 'run.pch', output, 'FREQUENCY', LINES, by_grid=False, random=3)
    punch(path, output, 'FREQUENCY', LINES, by_grid=False, random=4, scale=2.0, append=True)
    found, _ = noted(lambda: hertzforge.import_file(str(path)))
    word = output.split()[0].lower().rstrip('s')
    assert set(found) == {f'psd - {word}, random 3', f'psd - {word}, random 4'}
    for name, scale in ((f'psd - {word}, random 3', 1.0), (f'psd - {word}, random 4', 2.0)):
        row = found[name].response_dof.index('5Y+')
        # printed to seven figures
        np.testing.assert_allclose(np.real(found[name].ordinate[row]),
                                   scale * value(5, 1, LINES), rtol=1e-6)


@pytest.mark.parametrize('output, options, said', [
    ('ACCELERATION', {'says': 'IDENTIFIED BY TIME'},
     r"'\$POINT ID = +1  IDENTIFIED BY TIME'"),
    ('ACCELERATION', {'says': 'IDENTIFIED BY MODE'}, 'IDENTIFIED BY MODE'),
    ('ACCELERATION - PSDF', {}, r"'\$POINT ID = +1' is under '\$ACCELERATION - PSDF'"),
    ('ACCELERATION', {'random': 3}, r'with \$RANDOM ID 3'),
    ('DISPLACEMENTS (MODAL)', {}, r"'\$DISPLACEMENTS \(MODAL\)' is not one that is read"),
    ('ACCELERATION - RMS', {}, r"'\$ACCELERATION - RMS'"),
    ('ACCELERATION - CRMS', {'by': 'FREQUENCY'}, r"'\$ACCELERATION - CRMS'"),
    ('ACCELERATION - AUTO', {}, r"'\$ACCELERATION - AUTO'"),
    ('ACCELERATION POWER SPECTRAL DENSITY', {'by': 'FREQUENCY'},
     r"'\$ACCELERATION POWER SPECTRAL DENSITY'"),
    ('ACCELERATION\n$PSDF', {'by': 'FREQUENCY'}, r"'\$ACCELERATION \$PSDF'"),
])
def test_a_punch_header_no_document_shows_is_refused_with_its_line(tmp_path, output, options,
                                                                   said):
    options = dict(options)
    path = punch(tmp_path / 'run.pch', output.split('\n')[0], options.pop('by', 'TIME'),
                 STEPS, **options)
    path.write_text(path.read_text().replace('$REAL OUTPUT', '\n'.join(
        [*output.split('\n')[1:], '$REAL OUTPUT'])))
    assert punch_results.sniff(path)
    for result in (None, 'psd'):
        with pytest.raises(ValueError, match=f'run.pch: line .*{said}'):
            hertzforge.import_file(str(path), format='punch_results', result=result)


def test_punched_curves_are_refused_by_their_header(tmp_path):
    # the layout of these is not known; whatever it is, nothing is read from it
    path = tmp_path / 'run.pch'
    path.write_text('$XYPUNCH SYNTHETIC\n         1      1.000000E+00      2.000000E+00\n')
    with pytest.raises(ValueError, match="holds no displacement.*'XYPUNCH SYNTHETIC'"):
        hertzforge.import_file(str(path), format='punch_results')


def test_a_scalar_point_of_one_value_is_left_out(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'TIME', STEPS, by_grid=False)
    lines = []
    for line in path.read_text().splitlines():
        lines.append(line)
        if line.startswith('$TIME'):
            lines.append(f'{7:10d}       S{1.5:18.6E}')
    path.write_text('\n'.join(lines) + '\n')
    history, _ = noted(lambda: hertzforge.import_file(str(path)))
    assert {dof[0] for dof in history.response_dof} == {'1', '5'}
    # a grid point's row that short is still an error
    path.write_text(path.read_text().replace('       S', '       G'))
    with pytest.raises(ValueError, match='line 8: a result row is'):
        hertzforge.import_file(str(path))


def test_results_by_frequency_that_do_not_say_density_wait_for_the_caller(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'FREQUENCY', LINES)
    with pytest.raises(ValueError, match="run.pch.*does not say it is a spectral density"):
        hertzforge.import_file(str(path))
    psd, notes = noted(lambda: hertzforge.import_file(str(path), result='psd'))
    assert isinstance(psd, Psd) and set(psd.ordinate_dim) == {'unknown'}
    assert any('states no units' in n for n in notes)


def test_a_punch_with_a_mix_gives_each_and_names_what_it_left(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'TIME', STEPS)
    punch(path, 'DISPLACEMENTS', 'TIME', STEPS, subcase=2, append=True)
    punch(path, 'SPCF', 'TIME', STEPS, append=True)
    found, notes = noted(lambda: hertzforge.import_file(str(path)))
    assert set(found) == {'time_data - acceleration, subcase 1',
                          'time_data - displacement, subcase 2'}
    assert any('left out SPCF' in n for n in notes)
    with pytest.raises(ValueError, match='state a unit for each'):
        hertzforge.import_file(str(path), units='in')


def test_a_solvers_uneven_steps_are_kept(tmp_path):
    steps = np.r_[STEPS, STEPS[-1] + np.arange(1, 5) * 0.01]
    path = punch(tmp_path / 'run.pch', 'VELOCITY', 'TIME', steps)
    history, notes = noted(lambda: hertzforge.import_file(str(path)))
    np.testing.assert_allclose(history.abscissa, steps, rtol=1e-6)
    assert any('kept as given' in n for n in notes)


def test_a_punch_that_is_not_right_is_refused_by_what_is_wrong(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'FREQUENCY', LINES,
                 form='REAL-IMAGINARY')
    assert punch_results.sniff(path)
    with pytest.raises(ValueError, match='real-imaginary output'):
        hertzforge.import_file(str(path))
    punch(path, 'ACCELERATION', 'TIME', STEPS)
    whole = path.read_text().splitlines()
    path.write_text('\n'.join(whole[:-4]) + '\n')
    with pytest.raises(ValueError, match='grid 5 has no result at 0.007'):
        hertzforge.import_file(str(path))
    whole[7] = whole[7].replace('1.100000E+02', '1.100000Q+02')
    path.write_text('\n'.join(whole) + '\n')
    with pytest.raises(ValueError, match='run.pch: line 8: .*is not a number'):
        hertzforge.import_file(str(path))
    punch(path, 'ACCELERATION', 'TIME', STEPS)
    with pytest.raises(ValueError, match="stated in 'in', which is a displacement unit"):
        hertzforge.import_file(str(path), units='in')


def test_what_is_derived_from_a_prediction_stays_simulated(tmp_path):
    path = punch(tmp_path / 'run.pch', 'ACCELERATION', 'TIME', np.arange(64) * 1e-3)
    project = hertzforge.Project()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        name, = project.import_file(path, units='in/s**2')
        made = project.compute_psds(name)
    made = made if isinstance(made, str) else made[0]
    assert project[made].source == SIM
