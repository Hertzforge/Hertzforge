"""A universal file that does not hold what it says is refused or its gap is
named: what is missing is never left out without a word."""

import warnings
from pathlib import Path

import numpy as np
import pytest

from hertzforge import Project, io
from hertzforge.core.data import TimeHistory
from hertzforge.core.geometry import Geometry
from hertzforge.io import unv
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

FIXTURE = Path(__file__).parent / 'fixtures' / 'units_and_elements.unv'
SAMPLES = np.sin(np.arange(2000) / 9.0)


def refused(path):
    state = projects.OpenProject(Project('p'))
    with pytest.raises(ProtocolError) as said:
        projects.import_file(state, {'path': str(path)})
    assert not state.project and not state.modified and len(state.project.journal) == 1
    assert path.name in said.value.message
    return said.value.message


def read(path):
    """(what was read, the notes)."""
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter('always')
        return io.import_file(str(path)), [str(w.message) for w in said]


def function(tmp_path, count='      2000', step='  1.00000e-03', values=SAMPLES, even=1, kind=1,
             tail=()):
    """A time history of one record, its record 7 as given."""
    head = ['    -1', '    58', 'r', 'NONE', 'n', 'NONE', 'NONE',
            f'{kind:5d}{0:10d}{1:5d}{0:10d} {"NONE":10s}{1:10d}{3:4d} {"NONE":10s}{0:10d}{0:4d}',
            f'{4:10d}{count}{even:10d}{0.:13.5e}{step}{0.:13.5e}']
    head += [f'{c:10d}{0:5d}{0:5d}{0:5d} {"NONE":20s} {"NONE":20s}' for c in (17, 12, 0, 0)]
    path = tmp_path / 'x.unv'
    path.write_text('\n'.join(head + [''.join(f'{v:20.11e}' for v in values[i:i + 4])
                                      for i in range(0, len(values), 4)] + [*tail, '    -1', '']))
    return path


# ---- a file cut short --------------------------------------------------------

def test_a_file_cut_inside_its_nodes_is_refused(tmp_path):
    path = tmp_path / 'x.unv'
    path.write_bytes(FIXTURE.read_bytes()[:627])
    said = refused(path)
    assert 'the file ends inside record' in said and 'dataset 2411' in said


def test_a_file_cut_in_its_first_lines_is_refused(tmp_path):
    path = tmp_path / 'x.unv'
    path.write_bytes(FIXTURE.read_bytes()[:16])
    refused(path)


def _several(tmp_path, form):
    """A geometry's datasets and three functions, one after another."""
    geometry = Geometry(node_id=[1, 2, 3], node_xyz=[[0, 0, 0], [1, 0, 0], [1, 1, 0]],
                        elem_id=[1], elem_type=[91], elem_conn=[[1, 2, 3]], length_unit='m')
    t = np.arange(8) / 64.0
    history = TimeHistory(t, np.sin(np.outer([1, 2, 3], t)), response_dof=['1X+', '2X+', '3X+'],
                          ordinate_unit=['m/s**2'] * 3)
    parts = []
    for name, thing, exporter in (('g', geometry, 'unv'), ('h', history, form)):
        path = tmp_path / f'{name}.unv'
        io.export_file(thing, str(path), format=exporter)
        parts.append(path.read_bytes())
    return b''.join(parts)


@pytest.mark.parametrize('form', ['unv', 'unv_binary'])
def test_a_file_of_several_datasets_cut_anywhere_does_not_lose_part_of_one(tmp_path, form):
    """Whatever the cut leaves is a whole number of datasets or is refused: a file that ends
    between two of them says nothing of the rest, and one that ends inside one does."""
    data = _several(tmp_path, form)
    whole = [(n, records) for n, records, _payload in unv.iter_datasets(data)]
    for at in range(1, len(data)):
        unread = []
        try:
            found = [(n, records) for n, records, _payload in unv.iter_datasets(data[:at], unread)]
        except ValueError as error:
            assert 'the file ends inside' in str(error)
            continue
        assert found == whole[:len(found)], at
        assert unread or data[:at].rstrip().endswith(b'-1') or not found or form == 'unv_binary'


def test_a_line_outside_the_datasets_is_named(tmp_path):
    path = tmp_path / 'x.unv'
    path.write_bytes(FIXTURE.read_bytes() + b'   2411 stray\n')
    _, notes = read(path)
    assert any("outside its datasets" in note and 'stray' in note for note in notes)


def test_a_dataset_that_is_not_read_is_named(tmp_path):
    path = tmp_path / 'x.unv'
    path.write_bytes(FIXTURE.read_bytes() + b'    -1\n   773\n1 2 3\n    -1\n')
    _, notes = read(path)
    assert any('773' in note for note in notes)


@pytest.mark.parametrize('drop, said', [
    (b'         1         2         3', 'nodes'), (None, 'coordinates')])
def test_a_node_or_an_element_short_of_its_numbers_is_refused(tmp_path, drop, said):
    data = _several(tmp_path, 'unv')
    if drop is None:
        lines = data.split(b'\n')
        k = next(k for k, line in enumerate(lines) if line.strip() == b'2411')
        lines[k + 2] = lines[k + 2][:50]
        data = b'\n'.join(lines)
    else:
        assert data.count(drop) == 1
        data = data.replace(drop, b'         1         2')
    path = tmp_path / 'x.unv'
    path.write_bytes(data)
    assert said in refused(path)


# ---- record 7: the count and the step ----------------------------------------

@pytest.mark.parametrize('count', ['1000000000', '      3000', '       100', '         0',
                                   '        -5', '      1999'])
def test_a_count_the_values_do_not_meet_is_refused(tmp_path, count):
    """A count of ten digits fills its field and meets the one before it, so splitting the record
    at its spaces reads the wrong number for it."""
    said = refused(function(tmp_path, count=count))
    assert str(int(count)) in said


def test_a_count_that_fills_its_field_is_read_by_its_columns():
    assert unv._counts(f'{4:10d}{1000000000:10d}{1:10d}{0.:13.5e}') == [4, 1000000000, 1]
    assert unv._counts('4 2000 1 0.0 1e-3 0.0') == [4, 2000, 1]


def test_the_zeros_that_fill_out_a_last_line_are_not_samples(tmp_path):
    got, _ = read(function(tmp_path, count='      1997',
                           values=np.r_[SAMPLES[:1997], 0.0, 0.0, 0.0]))
    np.testing.assert_allclose(got.ordinate[0], SAMPLES[:1997], atol=1e-10)


def test_a_word_among_the_values_does_not_move_the_rest(tmp_path):
    path = function(tmp_path)
    text = path.read_text()
    one = f'{SAMPLES[40]:20.11e}'
    path.write_text(text.replace(one, 'garbage'.rjust(20), 1))
    assert 'garbage' in refused(path)


@pytest.mark.parametrize('step', ['  0.00000e+00', ' -1.00000e-03', '          nan'])
def test_a_step_that_is_not_above_zero_is_refused(tmp_path, step):
    assert 'step' in refused(function(tmp_path, step=step))


def test_times_that_do_not_rise_are_refused(tmp_path):
    pairs = np.c_[np.arange(20) / 100.0, SAMPLES[:20]]
    pairs[7, 0] = 0.01
    path = function(tmp_path, count=f'{20:10d}', even=0, values=pairs.ravel())
    assert 'value 8' in refused(path)
