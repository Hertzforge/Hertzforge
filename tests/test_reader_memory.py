"""A file that says it holds more than it does is refused before room is made for it, within a
stated amount of memory whatever it says."""

import json
import os
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import numpy as np
import pytest
from importer_files import WRITERS
from reads_memory import MOST

from hertzforge.io import classic_netcdf
from hertzforge.io.refusals import DamagedFile

#: what one of these files, a few kilobytes at most, may add to the memory of the process that
#: reads it, and the most the process and the one that checks files for it may ever hold, bytes
A_FILE, IN_ALL = 200 * 2**20, 700 * 2**20


def read_apart(folder):
    """What `reads_memory.py` wrote down of every file of a folder, by its name."""
    here = Path(__file__).resolve().parent
    run = subprocess.run([sys.executable, str(here / 'reads_memory.py'), str(folder)],
                         check=False,
                         env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, sys.path))},
                         capture_output=True, text=True, timeout=600)
    lines = [json.loads(line) for line in run.stdout.splitlines()]
    assert run.returncode == 0, (lines[-1:], run.stderr[-2000:])
    return {each['file']: each for each in lines}


def within(told):
    assert MOST > IN_ALL, 'the program would stop itself before the bound is told'
    for name, each in told.items():
        assert each['grew'] < A_FILE and each['most'] < IN_ALL, (name, each)
        assert not each['said'].startswith('RAISED'), (name, each)


def patched(whole, at, value, form='>I'):
    data = bytearray(whole)
    struct.pack_into(form, data, at, value)
    return bytes(data)


def test_a_damaged_exodus_file_is_refused_within_its_bound(tmp_path):
    from damaged_reads import cases

    files = tmp_path / 'files'
    files.mkdir()
    (tmp_path / 'whole').mkdir()
    whole = WRITERS['exodus'](tmp_path / 'whole')[0].read_bytes()
    held = dict(cases(whole, zlib.crc32(b'exodus')))
    # and every count of its dimensions made half a billion, one at a time
    at, dimensions = whole.index(struct.pack('>I', 10), 8) + 4, []
    count = struct.unpack_from('>I', whole, at)[0]
    at += 4
    for _ in range(count):
        length = struct.unpack_from('>I', whole, at)[0]
        name = whole[at + 4:at + 4 + length].decode()
        at += 4 + length + -length % 4
        dimensions.append(name)
        held[f'dimension {name}'] = patched(whole, at, 500_000_000)
        at += 4
    assert len(dimensions) > 5
    held['records'] = patched(whole, 4, 500_000_000)
    for k, (what, data) in enumerate(held.items()):
        (files / f'{k:02d} {what}.exo').write_bytes(data)
    told = read_apart(files)
    within(told)
    said = {name[3:-4]: each['said'] for name, each in told.items()}
    assert said['nothing'] == ''
    assert 'claims' in said['dimension num_nodes'] and 'is damaged' in said['dimension num_nodes']


def _npz(path, name, claimed, **arrays):
    """A file of arrays in which one says that it is `claimed` long."""
    np.savez(path, **arrays)
    with zipfile.ZipFile(path) as archive:
        members = {each: archive.read(each) for each in archive.namelist()}
    header = np.lib.format.header_data_from_array_1_0(arrays[name])
    whole = members[f'{name}.npy']
    values = whole[len(whole) - arrays[name].nbytes:]
    from io import BytesIO
    made = BytesIO()
    np.lib.format.write_array_header_1_0(made, {**header, 'shape': claimed})
    members[f'{name}.npy'] = made.getvalue() + values
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for each, data in members.items():
            archive.writestr(each, data)


def test_the_readers_beside_it_are_bounded_too(tmp_path):
    files, other = tmp_path / 'files', tmp_path / 'whole'
    files.mkdir()
    other.mkdir()
    size, many = 11, 250_000_000
    _npz(files / 'spec.npz', 'cpsd', (many, 2, 2), f=np.linspace(0, 100, size),
         cpsd=np.ones((size, 2, 2), complex))
    rpc = WRITERS['rpc3'](other)[0].read_bytes()
    at = rpc.index(b'NUM_HEADER_BLOCKS') + 32
    (files / 'run.rsp').write_bytes(rpc[:at] + b'2000000000\0' + rpc[at + 11:])
    wav = WRITERS['wav'](other)[0].read_bytes()
    (files / 'run.wav').write_bytes(patched(wav, wav.index(b'data') + 4, 2_000_000_000, '<I'))
    # in netCDF-4 a variable is as long as its dimensions: one byte written far along a growing
    # one makes every other variable on it a terabyte
    netCDF4 = pytest.importorskip('netCDF4')
    with netCDF4.Dataset(files / 'mesh.exo', 'w') as ds:
        ds.createDimension('steps', None)
        ds.createDimension('nodes', 2000)
        ds.createVariable('one', 'u1', ('steps',), chunksizes=(1000,))[60_000_000:60_000_001] = 1
        ds.createVariable('coordx', 'f8', ('steps', 'nodes'), chunksizes=(10, 2000))
    told = read_apart(files)
    within(told)
    assert set(told) == {'spec.npz', 'run.rsp', 'run.wav', 'mesh.exo', 'the checking process'}
    for name in set(told) - {'the checking process'}:
        assert told[name]['said'], (name, 'read as if nothing was wrong')
    for name in ('spec.npz', 'mesh.exo'):
        assert 'claims' in told[name]['said'], told[name]


def test_a_tdms_count_past_the_file_makes_no_room_for_it(tmp_path):
    pytest.importorskip('nptdms')
    (tmp_path / 'files').mkdir()
    tdms = WRITERS['tdms'](tmp_path)[0].read_bytes()
    length = struct.pack('<Q', 256)
    assert tdms.count(length) == 2, 'the count of each channel of 256 samples'
    (tmp_path / 'files' / 'run.tdms').write_bytes(
        tdms.replace(length, struct.pack('<Q', 250_000_000)))
    within(read_apart(tmp_path / 'files'))


@pytest.mark.parametrize('form', ['NETCDF3_CLASSIC', 'NETCDF3_64BIT_OFFSET', 'NETCDF3_64BIT_DATA'])
@pytest.mark.parametrize('records', [0, 1, 5])
@pytest.mark.parametrize('held', ['a', 'ab', 'sa', 's', 'sab'])
def test_a_whole_file_claims_no_more_than_it_holds(tmp_path, form, records, held):
    netCDF4 = pytest.importorskip('netCDF4')
    path = tmp_path / 'whole.nc'
    with netCDF4.Dataset(path, 'w', format=form) as ds:
        ds.title = 'abcde'
        ds.createDimension('t', None)
        ds.createDimension('n', 3)
        for each in held:
            if each == 's':
                ds.createVariable('s', 'i2', ('n',))[:] = 1
            elif each == 'a':
                ds.createVariable('a', 'i2', ('t', 'n'))[:records] = np.ones((records, 3))
            else:
                ds.createVariable('b', 'f8', ('t',))[:records] = np.ones(records)
    classic_netcdf.check(path)
    if records and held != 's':
        whole = path.read_bytes()
        path.write_bytes(whole[:len(whole) * 2 // 3])
        with pytest.raises(DamagedFile):
            classic_netcdf.check(path)
