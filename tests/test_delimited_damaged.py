"""Delimited text with a stray quote or an infinite sample: what the file
holds is read as it stands or refused by line, and the notes are true."""

import csv
import warnings

import numpy as np
import pytest

from hertzforge import Project, io
from hertzforge.io.delimited import read_delimited, text_layout
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

ROWS = [f'{k / 1000:.4f},{np.sin(k / 3):.5f}' for k in range(200)]
HEAD = 'Time (s),1X+ (g)'


def write(tmp_path, rows, head=HEAD, name='x.csv'):
    path = tmp_path / name
    path.write_text('\n'.join([head, *rows]) + '\n')
    return path


def read(path, **options):
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter('always')
        return io.import_file(str(path), **options), [str(w.message) for w in said]


def refused(path):
    state = projects.OpenProject(Project('p'))
    with pytest.raises(ProtocolError) as said:
        projects.import_file(state, {'path': str(path)})
    assert not state.project and not state.modified
    assert 'x.csv' in said.value.message
    return said.value.message


def whole(got):
    assert got.ordinate.shape == (1, 200)
    assert list(got.response_dof) == ['1X+'] and got.ordinate_unit == ['g']


# ---- quotes -------------------------------------------------------------------

@pytest.mark.parametrize('row', [0, 1, 50, 198, 199])
def test_a_stray_quote_is_refused_by_its_line(tmp_path, row):
    rows = list(ROWS)
    rows[row] = '"' + rows[row]
    assert f'line {row + 2} ' in refused(write(tmp_path, rows))


@pytest.mark.parametrize('cell', ['"0.5"7', '0"5', '0.5"', '""0.5""'])
@pytest.mark.parametrize('row', [0, 50])
def test_a_quote_inside_a_field_is_refused_by_its_line(tmp_path, cell, row):
    """A reader that takes the quotes out as it goes makes 0.57 of the first."""
    rows = list(ROWS)
    rows[row] = f'{rows[row].split(",")[0]},{cell}'
    assert f'line {row + 2}' in refused(write(tmp_path, rows))


@pytest.mark.parametrize('between', [',', ', ', ' ,'])
def test_quotes_around_every_field_are_read(tmp_path, between):
    def quoted(line):
        return between.join(f'"{cell}"' for cell in line.split(','))
    got, _ = read(write(tmp_path, [quoted(row) for row in ROWS], quoted(HEAD)))
    whole(got)
    np.testing.assert_allclose(got.ordinate[0, 1], np.sin(1 / 3) * 9.80665, atol=1e-4)


def test_quotes_a_header_needs_are_read(tmp_path):
    """A comma, and a doubled quote, inside a name."""
    path = tmp_path / 'x.csv'
    with open(path, 'w', newline='') as f:
        made = csv.writer(f)
        made.writerow(['Time (s)', 'Mast, 12" up (g)'])
        made.writerows(row.split(',') for row in ROWS)
    got, _ = read(path)
    assert got.ordinate.shape == (1, 200) and got.ordinate_unit == ['g']
    assert text_layout(path).columns == ('Time', 'Mast, 12" up')


@pytest.mark.parametrize('cell', ['0.0x0', 'OVLD', '--'])
def test_a_word_in_the_first_row_does_not_take_the_header(tmp_path, cell):
    said = refused(write(tmp_path, [f'0.0000,{cell}', *ROWS[1:]]))
    assert 'line 2' in said and repr(cell) in said


# ---- infinite samples ----------------------------------------------------------

def test_an_infinite_sample_is_said_to_be_infinite(tmp_path):
    rows = list(ROWS)
    rows[50], rows[51], rows[70] = '0.0500,inf', '0.0510,-inf', '0.0700,'
    got, notes = read(write(tmp_path, rows))
    assert np.isinf(got.ordinate[0, [50, 51]]).all() and np.isnan(got.ordinate[0, 70])
    assert [note for note in notes if 'infinite' in note] == [
        ('x.csv: 1X+ has 2 infinite samples of 200 (the first at sample 51, 0.05 s), kept as '
         'infinite')]
    assert [note for note in notes if 'missing' in note] == [
        'x.csv: 1X+ has 1 missing sample of 200 (the first at sample 71, 0.07 s), kept as missing']


def test_infinite_samples_at_the_end_are_not_dropped(tmp_path):
    rows = [f'{k / 100},{"inf" if k > 15 else k % 3}' for k in range(20)]
    got = read_delimited(write(tmp_path, rows), time_column=0)
    assert got.ordinate.shape == (1, 20)
    path = write(tmp_path, [f'{"inf" if k > 15 else k % 3},{"inf" if k > 15 else k}'
                            for k in range(20)], 'A,B')
    got = read_delimited(path, time_column=False, sample_rate=10)
    assert got.ordinate.shape == (2, 20)


def test_refusing_gaps_names_an_infinite_sample_as_one(tmp_path):
    rows = list(ROWS)
    rows[50] = '0.0500,inf'
    with pytest.raises(ValueError, match='line 52: 1X. has an infinite sample'):
        read_delimited(write(tmp_path, rows), missing='refuse')
