"""A table of sine amplitude against frequency, taken as what its headings say it is."""

import warnings

import numpy as np
import pytest

from hertzforge.core.sine import SineLevel
from hertzforge.core.sine_environment import UNSTATED
from hertzforge.io import import_file

G = 9.80665


def read(tmp_path, text, **given):
    path = tmp_path / 'level.csv'
    path.write_text(text, encoding='utf-8')
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter('always')
        made = import_file(path, **given)
    return made, ' '.join(str(each.message) for each in said)


def test_a_frequency_and_an_acceleration_are_a_sine_level_and_not_a_recording(tmp_path):
    made, said = read(tmp_path, 'Frequency (Hz),Acceleration (m/s^2)\n5,1\n20,16\n2000,16\n')
    assert isinstance(made, SineLevel)
    assert list(made.abscissa) == [5, 20, 2000] and list(made.ordinate[0]) == [1, 16, 16]
    assert made.ordinate_dim == ['acceleration']
    # nothing says it is a peak, so the object says that
    assert UNSTATED in made.comment[0] and UNSTATED in said
    assert '"Acceleration (m/s^2)" read as acceleration in m/s^2' in said


@pytest.mark.parametrize('heading, factor, dim', [
    ('Acceleration (g peak)', G, 'acceleration'), ('Accel [g pk]', G, 'acceleration'),
    ('Acceleration (g) RMS', G * 2 ** 0.5, 'acceleration'),
    ('Acceleration_g peak', G, 'acceleration'), ('Level, peak (m/s2)', 1.0, 'acceleration'),
    ('Velocity (ips pk)', 0.0254, 'velocity'), ('Velocity (mm/s, rms)', 2 ** 0.5e0 / 1000, 'velocity'),
    ('Displacement (in pk-pk)', 0.0127, 'length'),
    ('Disp (mm) peak to peak', 0.0005, 'length')])
def test_the_unit_and_the_amplitude_are_the_headings(tmp_path, heading, factor, dim):
    made, said = read(tmp_path, f'Freq (Hz),"{heading}"\n5,1\n20,2\n')
    assert made.ordinate[0] == pytest.approx([factor, 2 * factor])
    assert made.ordinate_dim == [dim] and UNSTATED not in said


def test_a_comment_line_or_the_caller_says_the_amplitude(tmp_path):
    text = 'Frequency (Hz),Acceleration (g)\n5,1\n20,2\n'
    for made, _said in (read(tmp_path, '# Amplitude: RMS\n' + text),
                        read(tmp_path, text, amplitude='rms')):
        assert made.ordinate[0, 0] == pytest.approx(G * 2 ** 0.5)
    with pytest.raises(ValueError, match='leave one out'):
        read(tmp_path, text.replace('(g)', '(g peak)'), amplitude='rms')


def test_every_column_is_said_and_one_that_is_no_amplitude_is_left_out(tmp_path):
    made, said = read(tmp_path, 'Frequency (Hz),Acceleration (g peak),Phase (deg),Velocity (in/s '
                                'peak)\n5,1,0,2\n20,2,0,3\n')
    assert made.ordinate_dim == ['acceleration', 'velocity']
    assert "left out 'Phase (deg)'" in said and '"Velocity (in/s peak)" read as velocity' in said


@pytest.mark.parametrize('text, why', [
    ('Frequency,Acceleration (g)\n5,1\n20,2\n', 'the frequency has no unit'),
    ('Frequency (Hz),Acceleration\n5,1\n20,2\n', '"Acceleration" has no unit'),
    ('Frequency (Hz),Acceleration (g)\n5,1\n5,2\n', 'line 3 is at 5 Hz'),
    ('Frequency (Hz),Acceleration (g)\n5,1\n20,0\n', 'line 3 has a level of 0'),
    ('Frequency (Hz),Acceleration (g)\n5,1\n20,\n', 'line 3 has no level')])
def test_what_is_not_stated_is_refused_by_name(tmp_path, text, why):
    with pytest.raises(ValueError, match=why):
        read(tmp_path, text)


def test_a_file_that_gives_its_sampling_is_a_recording_as_before(tmp_path):
    made, _said = read(tmp_path, 'Frequency,Acceleration (g)\n5,1\n20,2\n30,1\n', sample_rate=100.0)
    assert not isinstance(made, SineLevel)
    assert np.shape(made.ordinate)[1] == 3
