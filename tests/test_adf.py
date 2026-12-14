"""The native ADF readers and writers, round-tripped.

`.afu`, `.ati` and `.ash` — the I-DEAS-era Associated Data Files —
written by hertzforge and read back by it, values, DOFs, units and
shapes intact. These tests need no fixture beyond what they write
themselves, which is what makes them the ones that travel: they hold
the readers to their own output rather than to a sample set.

The tests that hold them to *other* tooling's output live beside this
file where that sample set does.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

import hertzforge


def all_records(imported):
    """Flatten an import result to one records list, whatever grouped."""
    objects = (imported.values() if isinstance(imported, dict)
               else [imported])
    rows = []
    for obj in objects:
        for k in range(obj.num_records):
            rows.append((obj, k))
    return rows


def _same_functions(a, b):
    A, B = all_records(a), all_records(b)
    assert len(A) == len(B)
    for (obj, k) in A:
        dof = obj.response_dof[k]
        match = next((o, j) for o, j in B if o.response_dof[j] == dof
                     and np.allclose(np.asarray(o.ordinate[j]),
                                     np.asarray(obj.ordinate[k]),
                                     rtol=1e-6, atol=1e-30))
        other, j = match
        assert np.allclose(other.abscissa, obj.abscissa, rtol=1e-6)
        assert other.ordinate_dim[j] == obj.ordinate_dim[k]


def test_a_truncated_file_is_refused():
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.afu', delete=False) as f:
        f.write(b'\xff\xff\xff\xff' + b'\x00' * 100)
        path = f.name
    try:
        with pytest.raises(ValueError, match='is not an Associated Data File'):
            hertzforge.import_file(path, format='adf')
    finally:
        os.unlink(path)


def test_leg1_functions_round_trip(tmp_path):
    from hertzforge.core.data import Frf

    up = np.arange(1, 33, dtype=float)
    frf = Frf(np.arange(32) * 4.0,
              np.array([up * 0.01 + 1j * up[::-1] * 0.02]),
              response_dof=['9X+'], reference_dof=['1Z+'],
              ordinate_dim='acceleration/force',
              ordinate_unit='m/s**2', reference_unit='N',
              comment='leg one')
    hertzforge.export_file(frf, str(tmp_path / 'l1.afu'),
                               format='adf_functions')
    back = hertzforge.import_file(str(tmp_path / 'l1.afu'))
    _same_functions(frf, back)
    assert back.comment[0] == 'leg one'


def test_leg1_time_round_trip(tmp_path):
    t = np.arange(128) / 256.0
    hist = hertzforge.TimeHistory(
        t, np.array([np.cos(2 * np.pi * 7 * t), t * 0.5]),
        response_dof=['3Z+', '4Z-'], ordinate_dim='acceleration',
        ordinate_unit='m/s**2')
    hertzforge.export_file(hist, str(tmp_path / 'l1.ati'),
                               format='adf_time')
    back = hertzforge.import_file(str(tmp_path / 'l1.ati'))
    _same_functions(hist, back)


def test_leg1_shapes_round_trip_with_the_modal_quad(tmp_path):
    from hertzforge.core.shapes import ShapeSet

    s = ShapeSet([12.5, 20.0], [0.02, 0.03],
                 ['1X+', '1Y+', '2X+', '2Y+'],
                 [[1.0, 2.0, 3.0, 4.0], [0.5 + 0.5j, 2j, -1.0, 0.25]],
                 modal_mass=[1.5 + 0.25j, 2.0],
                 modal_damping=[0.033 + 0.044j, 0.05],
                 comment=['one', 'two'])
    hertzforge.export_file(s, str(tmp_path / 'l1.ash'),
                               format='adf_shapes')
    back = hertzforge.import_file(str(tmp_path / 'l1.ash'))
    assert np.allclose(back.shape_matrix, s.shape_matrix, rtol=1e-6)
    assert np.allclose(back.frequency, s.frequency, rtol=1e-6)
    assert np.allclose(back.damping, s.damping, rtol=1e-5)
    assert np.allclose(back.modal_mass, s.modal_mass, rtol=1e-6), (
        'complex modal mass survives whole')
    assert np.allclose(back.modal_damping, s.modal_damping, rtol=1e-5)
    assert back.comment == ['one', 'two']


def test_a_multiple_coherence_round_trips_as_one_with_no_reference(tmp_path):
    from hertzforge.core.data import MultipleCoherence
    from hertzforge.io.adf import BLOCK

    f = np.arange(16) * 2.0
    values = np.array([np.linspace(0.0, 1.0, 16), np.linspace(1.0, 0.2, 16)])
    multiple = MultipleCoherence(f, values, response_dof=['3Z+', '5X-'])
    path = tmp_path / 'm.afu'
    hertzforge.export_file(multiple, str(path), format='adf_functions')
    back = hertzforge.import_file(str(path))
    assert type(back) is MultipleCoherence
    assert back.response_dof == ['3Z+', '5X-']
    assert back.reference_dof is None
    assert np.allclose(back.abscissa, f)
    assert np.allclose(np.asarray(back.ordinate), values, rtol=1e-6, atol=1e-7)
    # the first record's header, after block 0, block 1 and the directory
    raw = path.read_bytes()
    assert int(np.frombuffer(raw, '<i4', 1, 3 * BLOCK + 16)[0]) == 26


def _typed_file(path, objects_and_types):
    """An .afu of the records of each object, each written as the function type given,
    as I-DEAS writes types hertzforge does not (an auto spectrum is type 2)."""
    from hertzforge.io import adf

    records = []
    for obj, function_type in objects_and_types:
        for k in range(obj.num_records):
            record = adf._function_record(obj, k, len(records) + 1)
            header = np.frombuffer(record['header'], '<i4').copy()
            header[4] = function_type
            record['header'] = header.tobytes()
            records.append(record)
    adf._assemble(str(path), adf.FILE_KIND['.afu'], records)


def _auto_spectra():
    from hertzforge.core.data import Psd

    f = np.arange(17) * 8.0
    return Psd(f, np.array([np.linspace(1e-3, 2e-3, 17), np.linspace(4e-2, 1e-2, 17)]),
               response_dof=['302Z-', '100Z+'], ordinate_dim='acceleration',
               ordinate_unit='m/s**2')


def test_an_ideas_auto_spectrum_reads_as_a_density(tmp_path):
    from hertzforge.core.data import Psd

    spectra = _auto_spectra()
    _typed_file(tmp_path / 'auto.afu', [(spectra, 2)])
    _typed_file(tmp_path / 'psd.afu', [(spectra, 9)])
    back = hertzforge.import_file(str(tmp_path / 'auto.afu'))
    density = hertzforge.import_file(str(tmp_path / 'psd.afu'))
    assert type(back) is Psd
    assert back.response_dof == ['302Z-', '100Z+']
    assert np.allclose(back.abscissa, spectra.abscissa)
    assert np.allclose(np.asarray(back.ordinate), np.asarray(spectra.ordinate), rtol=1e-6)
    # read exactly as the same records written as power spectral density
    assert back.ordinate_dim == density.ordinate_dim == ['acceleration', 'acceleration']
    assert back.ordinate_unit == density.ordinate_unit


def test_records_of_a_type_no_class_holds_are_named_not_dropped(tmp_path):
    from hertzforge.core.data import Frf
    from hertzforge.io.notes import ImportNote

    up = np.arange(1, 18, dtype=float)
    frf = Frf(np.arange(17) * 8.0, np.array([up * 0.01 + 1j * up[::-1] * 0.02]),
              response_dof=['9X+'], reference_dof=['1Z+'], ordinate_dim='acceleration/force',
              ordinate_unit='m/s**2', reference_unit='N')
    _typed_file(tmp_path / 'mixed.afu', [(frf, 4), (_auto_spectra(), 3)])
    with pytest.warns(ImportNote, match=r'not read: 2 records of function type 3 '
                                        r'\(cross spectrum\)'):
        back = hertzforge.import_file(str(tmp_path / 'mixed.afu'))
    assert type(back) is Frf and back.response_dof == ['9X+']


def test_a_file_of_nothing_readable_is_refused_with_what_it_holds(tmp_path):
    _typed_file(tmp_path / 'cross.afu', [(_auto_spectra(), 3)])
    with pytest.raises(ValueError, match=r'cross.afu: nothing in the file is read: it holds 2 records '
                                         r'of function type 3 \(cross spectrum\)'):
        hertzforge.import_file(str(tmp_path / 'cross.afu'))


def test_a_universal_files_auto_spectrum_is_named_not_guessed(tmp_path):
    """Other programs write a universal file's type 2 too, not always per Hz, so it is not
    read as a density the way an I-DEAS ADF's is."""
    from hertzforge.core.data import Frf
    from hertzforge.io.notes import ImportNote

    path = tmp_path / 'auto.unv'
    up = np.arange(1, 18, dtype=float)
    frf = Frf(np.arange(17) * 8.0, np.array([up * 0.01 + 1j * up[::-1] * 0.02]),
              response_dof=['9X+'], reference_dof=['1Z+'], ordinate_dim='acceleration/force',
              ordinate_unit='m/s**2', reference_unit='N')
    hertzforge.export_file(frf, str(tmp_path / 'frf.unv'), format='unv')
    hertzforge.export_file(_auto_spectra(), str(tmp_path / 'psd.unv'), format='unv')
    psd = (tmp_path / 'psd.unv').read_text().splitlines()
    # record 6 of each dataset 58: the function type comes first, here 9 made 2
    for k, line in enumerate(psd):
        if line.startswith('    9         '):
            psd[k] = '    2' + line[5:]
    path.write_text((tmp_path / 'frf.unv').read_text() + '\n'.join(psd) + '\n')
    with pytest.warns(ImportNote, match=r'2 records of function type 2 \(auto spectrum\)'):
        back = hertzforge.import_file(str(path))
    assert type(back) is Frf



@pytest.mark.parametrize('code', [0, 1, 999])
def test_a_coherence_reads_as_dimensionless_whatever_its_data_type(tmp_path, code):
    """I-DEAS writes a coherence with data type 0 (unknown). A coherence is dimensionless
    by definition, so it is not left for a person to confirm as an untyped record is."""
    from hertzforge.core.data import Coherence, MultipleCoherence
    from hertzforge.io import adf

    f = np.arange(16) * 2.0
    values = np.array([np.linspace(0.0, 1.0, 16), np.linspace(1.0, 0.5, 16)])
    coherence = Coherence(f, values, response_dof=['3Z+', '4Z+'], reference_dof=['1Z+', '1Z+'])
    for function_type, kind in ((6, Coherence), (26, MultipleCoherence)):
        records = []
        for k in range(2):
            record = adf._function_record(coherence, k, k + 1)
            header = np.frombuffer(record['header'], '<i4').copy()
            header[4] = function_type
            header[19] = code               # the numerator's data type
            record['header'] = header.tobytes()
            records.append(record)
        path = tmp_path / f'{kind.__name__}.afu'
        adf._assemble(str(path), adf.FILE_KIND['.afu'], records)
        back = hertzforge.import_file(str(path))
        assert type(back) is kind
        assert back.ordinate_unit == ['dimensionless', 'dimensionless']
