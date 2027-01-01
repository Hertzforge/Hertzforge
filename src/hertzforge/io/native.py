"""The native .hforge file format, which is HDF5, and the reader for
older .vdyn files it started from.

A file with a single object has one group at the root, named for the
object's kind ('geometry', 'data', 'shapes', and so on). A file with a
whole test has an `objects/` group of numbered groups, numbered in the
test's order, with each object's `name` and `kind` as attributes, so a
name may contain anything, including characters h5py would read as a
path. The test's name, active geometry, project type, object groups and
provenance are attributes of the root. Ragged connectivity is stored as
a flat array plus offsets. Every file is stamped with its schema
version, and a file from a newer schema is refused with a message to
update. `docs/hforge-format.md` writes the layout down.

A `.hforge` file is a `.vdyn` file of schema 3 under a new stamp, with
the element-group fields and the object groups under their current
names (`VDYN_NAMES`). A `.vdyn` file is read, by its own stamp, and
never written: saving it again writes `.hforge`.

A project can hold an object by reference to another `.hforge` file
instead of a copy (schema 2): the object's group names the file and the
object, with the file's size and SHA-256, and the reader reads the
object from there (`Reference`).

A converted control run holds a run record (schema 3), the control
service's own record of the run (`core.run_record`), and its streams are
written block by block (`StreamedHistory`), so a run larger than memory
converts.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import mmap
import os
import uuid
import warnings
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core import project_details
from ..core.report import is_banded
from ..core.stored_rows import StoredRows, pieces
from ..project import Project
from .apart import open_hdf5
from .atomic import replacing
from .refusals import reading

if TYPE_CHECKING:                                    # pragma: no cover
    import h5py

    from ..core.article_model import ArticleModel
    from ..core.channel_table import ChannelTable
    from ..core.component import Component, Region
    from ..core.component_map import ComponentMap
    from ..core.data import DataArray
    from ..core.data_index import Reference
    from ..core.derivation import DerivationRecord
    from ..core.environment import Environment
    from ..core.geometry import Geometry
    from ..core.matches import MatchedModes
    from ..core.photos import Photos
    from ..core.prediction import Predictions
    from ..core.report import Report
    from ..core.run_log_extract import RunLogExtract
    from ..core.run_record import RunRecord
    from ..core.shapes import ShapeSet
    from ..core.sine import SineLevelSet, SineSweepSpecification
    from ..core.tailoring import TailoringPolicy
    from ..core.test_series import TestSeries
    from ..core.test_setup import TestSetup

#: the root attribute every file written here is stamped with
STAMP = 'hertzforge_schema'

#: the newest .hforge schema this build reads. Schema 1 holds everything
#: `.vdyn` schema 3 held; schema 2 adds objects held by reference to
#: another file; schema 3 adds the run record; schema 4 adds the test
#: setup; schema 5 adds measured points: elements of a geometry
#: (`MEASURED_POINT`), and for a few days a `scan/` group, which is
#: still read (as a geometry) and no longer written; schema 6 adds the
#: element shape set; schema 7 adds the time comparison; schema 8 stores
#: an element shape set's elasticity in place of its stress; schema 9
#: adds the article model; schema 10 adds the service life, the derivation
#: record, the tailoring policy and the test series; schema 11 adds the
#: element stress and the comparison of two; schema 12 adds the component,
#: the region and the map to a component. The schema grows by
#: addition, and a file is stamped with the earliest version that holds
#: everything in it, so an older build opens every file that does not need a
#: later one.
SCHEMA_VERSION = 12

#: the stamp of a file with no object held by reference
BASE_SCHEMA = 1

#: the stamp of a file with one or more objects held by reference
REFERENCE_SCHEMA = 2

#: the stamp of a file holding a run record (`core.run_record`), the
#: control service's own record of a run, whether held or referred to
RUN_RECORD_SCHEMA = 3

#: the stamp of a file holding a test setup (`core.test_setup`), one test
#: module's configuration as the control service accepts it
TEST_SETUP_SCHEMA = 4

#: the stamp of a file holding a `scan/` group, which no build writes any
#: more: measured points are a geometry (`load_scan`)
SCAN_SCHEMA = 5

#: the stamp of a file holding a geometry with measured points, an
#: element type a build that reads up to schema 4 does not know
MEASURED_POINT_SCHEMA = 5

#: the stamp a file holding an element shape set (`core.element_shapes`)
#: had while the set stored its stress beside its strain; no build writes
#: it any more
ELEMENT_SHAPES_SCHEMA = 6

#: the stamp of a file holding a time comparison (`core.time_compare`),
#: two sets of time responses paired on one clock. Its records are saved
#: as any data object's, under a kind of its own, so a build that reads
#: only up to schema 6 refuses it by name rather than opening it as a time
#: history and losing its pairs
TIME_COMPARISON_SCHEMA = 7

#: the stamp of a file holding an element shape set, its stress left out
#: and each stress point's elasticity stored instead: a build that reads
#: only up to schema 7 looks for the stress, and is told to update
STRAIN_SHAPES_SCHEMA = 8

#: the stamp of a file holding an article model (`core.article_model`), a
#: test article's measured response at rising levels
ARTICLE_MODEL_SCHEMA = 9

#: the stamp of a file holding a service life (`core.environment`), the
#: record of a derivation from one (`core.derivation`), a tailoring policy
#: or a test series
ENVIRONMENT_SCHEMA = 10

#: the stamp of a file holding an element stress or a comparison of two
#: (`core.element_stress`)
ELEMENT_STRESS_SCHEMA = 11

#: the stamp of a file holding a component, a region (`core.component`) or a
#: map to a component (`core.component_map`):
#: what a specification is written for, and a named set of channels
COMPONENT_SCHEMA = 12

#: the smallest object, in bytes stored, that a project imported from
#: another `.hforge` holds by reference rather than copying: the size a
#: run is mapped from rather than read (`MAP_FROM_BYTES`), where a
#: second copy starts to cost
REFERENCE_FROM_BYTES = 64 * 2**20

#: how many references deep the reader follows a chain (a project
#: referring to a project that refers to the run) before calling it
#: broken; a loop would otherwise never end
REFERENCE_DEPTH = 8

#: the stamp of a .vdyn file
VDYN_STAMP = 'visualdynamics_schema'

#: the newest .vdyn schema there is: 3 (2 added predictions, 3 the run log
#: extract). The format stopped changing there.
VDYN_SCHEMA = 3

#: the suffix `save` adds
SUFFIX = '.hforge'

#: the smallest array a compressed save compresses; below it gzip saves
#: too little to pay for the chunk index
COMPRESS_FROM_BYTES = 64 * 1024

#: the bytes in one chunk of a compressed array, the size HDF5's own
#: guidance puts between 10 KB and 1 MB
CHUNK_BYTES = 1024 * 1024

#: whether the save in progress compresses its large arrays (`compressed`)
_compressing: contextvars.ContextVar[bool] = contextvars.ContextVar(
    'compressing', default=False)

#: whether the save in progress is a fingerprint (`fingerprint`), which
#: names a mapped array by where it is mapped instead of copying it
_fingerprinting: contextvars.ContextVar[bool] = contextvars.ContextVar(
    'fingerprinting', default=False)

#: the large arrays of the object being read as it would be saved
#: (`as_saved`), by their place in the file; None for a save
_beside: contextvars.ContextVar[
    dict[str, np.ndarray | StoredRows] | None] = contextvars.ContextVar(
    'beside', default=None)

#: the smallest array `as_saved` leaves where it is instead of copying
BESIDE_FROM_BYTES = 2**20

#: how much of an array is hashed at a time
HASH_BYTES = 8 * 2**20


@contextlib.contextmanager
def compressed(on: bool = True) -> Iterator[None]:
    """Within the block, saves write each array of `COMPRESS_FROM_BYTES`
    or more with gzip and the shuffle filter, chunked along its last axis
    (time, for a time history). Arrays are uncompressed otherwise: gzip
    saved 12% on a random-vibration run and wrote at 58 MB/s, so it is
    for archiving, not for every save.
    Every HDF5 reader reads the file either way."""
    token = _compressing.set(on)
    try:
        yield
    finally:
        _compressing.reset(token)


#: the smallest array the reader maps from the file instead of reading
#: (`_read_array`); below it the bytes are read, which costs less than a
#: mapping kept open
MAP_FROM_BYTES = 64 * 2**20


def _read_array(dataset: h5py.Dataset) -> np.ndarray:
    """A numeric dataset as an array, mapped from the file when it is
    large, or read.

    A mapped array is an ordinary numpy array whose bytes stay in the
    file until something touches them, so opening a 23 GB run reads none
    of its samples, and a span read pages in only that span. It is mapped
    copy-on-write: an edit in memory never reaches the file. Mapping
    needs the bytes laid out plainly in a file on disk, so an array that
    is compressed or chunked (a compressed save), one in a file held in
    memory (the `.mat` and ESCDF readers), are read as before. On
    Windows, where a mapped file cannot be replaced by the next save
    (`REPLACE_WHILE_MAPPED`), only a run's converted file is mapped
    (`is_run_file`): it is never saved over in place while it is mapped,
    so a save goes to a new name. `save` and `save_test` replace a file
    whole (`_replaced`), so saving over a file an open project maps
    leaves the mapping on the bytes it had."""
    if (dataset.nbytes >= MAP_FROM_BYTES
            and dataset.chunks is None and dataset.compression is None
            and dataset.dtype.kind in 'biufc'
            and dataset.file.driver == 'sec2'
            and (REPLACE_WHILE_MAPPED or is_run_file(dataset.file.filename))):
        offset = dataset.id.get_offset()
        if offset is not None:
            mapped = np.memmap(dataset.file.filename, dtype=dataset.dtype,
                               mode='c', offset=offset, shape=dataset.shape)
            _mapped.setdefault(_file_key(dataset.file.filename), []).append(
                weakref.ref(mapped))
            return mapped
    return dataset[()]


#: whether the operating system lets a save replace a file an open
#: project has mapped: everywhere but Windows, where a mapped file is held
#: open and the rename that ends a save fails
REPLACE_WHILE_MAPPED = os.name != 'nt'

#: the arrays mapped from each file, by `_file_key`, for as long as any
#: of them (or a view of one) is held
_mapped: dict[str, list[weakref.ref[np.memmap]]] = {}


def _file_key(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def mapped_files() -> list[str]:
    """The files arrays are mapped from now, by their real paths: what an
    open project still holds open."""
    for key in list(_mapped):
        _mapped[key] = [ref for ref in _mapped[key] if ref() is not None]
        if not _mapped[key]:
            del _mapped[key]
    return sorted(_mapped)


def is_run_file(path: str | os.PathLike) -> bool:
    """Whether `path` is a control run's converted project file: the
    `<run name>.hforge` inside its own run folder, or a later one numbered
    beside it (`run_folder.project_files`). Nothing replaces it in
    place while it is mapped, so it can be mapped on Windows too."""
    from .run_folder import MANIFEST, recorded_in
    return os.path.basename(os.fspath(path)) != MANIFEST and recorded_in(path) is not None


class MappedFileError(PermissionError):
    """A save over a file an open project has mapped, where the operating
    system cannot replace a mapped file (Windows): the file is left as it
    was, and the save is made under a new name instead."""


def _refuse_mapped(path: str) -> None:
    if REPLACE_WHILE_MAPPED or _file_key(path) not in mapped_files():
        return
    raise MappedFileError(
        f'{os.path.basename(path)} is open read-only, mapped from the disk, so it '
        'is never saved over in place; save the project under a new name')


@contextlib.contextmanager
def _replaced(path: str, before: Callable[[str], None] | None = None) -> Iterator[str]:
    """A path beside `path` to write the file to, which takes its place whole
    when the block ends (`io.atomic.replacing`). A crash mid-save therefore
    never costs the last saved file, and an open project whose arrays are
    mapped from `path` keeps reading the bytes it mapped, which the rename does
    not touch. Where a mapped file cannot be replaced (Windows), a save over one
    is refused before anything is written (`MappedFileError`)."""
    _refuse_mapped(path)
    with replacing(path, before) as partial:
        yield partial


def _write_array(group: h5py.Group, name: str, data: Any) -> None:
    """A numeric dataset, compressed when the save asks and the array is
    large enough (`compressed`)."""
    if isinstance(data, StoredRows):
        _write_rows(group, name, data)
        return
    array = np.asarray(data)
    beside = _beside.get()
    if (beside is not None and array.nbytes >= BESIDE_FROM_BYTES
            and array.dtype.kind in 'iufc'):
        # its place and kind are in the file, its values where they already are
        beside[f'{group.name}/{name}'.lstrip('/')] = array
        group.create_dataset(name, shape=array.shape, dtype=array.dtype)
        return
    if _fingerprinting.get() and (mapped := _mapping_of(array)) is not None:
        group.attrs[f'{name}@mapped'] = (
            f'{id(mapped)} {array.__array_interface__["data"][0]} '
            f'{array.shape} {array.strides} {array.dtype.str}')
        return
    if (not _compressing.get() or array.nbytes < COMPRESS_FROM_BYTES
            or array.dtype.kind not in 'biufc'):
        group.create_dataset(name, data=array)
        return
    run = max(1, CHUNK_BYTES // array.itemsize)
    chunks = (*(1,) * (array.ndim - 1), min(array.shape[-1], run))
    group.create_dataset(name, data=array, chunks=chunks, compression='gzip',
                         compression_opts=1, shuffle=True)


def _write_rows(group: h5py.Group, name: str, rows: StoredRows) -> None:
    """The samples of a long record, written as the doubles `_write_array`
    would write of them, a block at a time."""
    beside = _beside.get()
    if beside is not None and rows.nbytes >= BESIDE_FROM_BYTES:
        beside[f'{group.name}/{name}'.lstrip('/')] = rows
        group.create_dataset(name, shape=rows.shape, dtype=np.float64)
        return
    if _fingerprinting.get():
        for k in range(rows.shape[0]):
            _write_array(group, f'{name}_{k}', rows.stored(k))
        return
    stored = ({'chunks': (1, min(rows.shape[1], CHUNK_BYTES // 8)), 'compression': 'gzip',
               'compression_opts': 1, 'shuffle': True}
              if _compressing.get() and rows.nbytes >= COMPRESS_FROM_BYTES else {})
    dataset = group.create_dataset(name, shape=rows.shape, dtype=np.float64, **stored)
    for channel, first, values in rows.blocks():
        dataset[channel, first:first + values.size] = values


def _mapping_of(array: np.ndarray) -> mmap.mmap | None:
    """The file mapping `array`'s bytes are in, or None for an array
    in memory."""
    base = array
    while base is not None:
        if isinstance(base, mmap.mmap):
            return base
        base = getattr(base, 'base', None)
    return None


def _write_ragged(group: h5py.Group, name: str,
                  arrays: Sequence[np.ndarray]) -> None:
    flat = (np.concatenate(arrays) if arrays
            else np.empty(0, dtype=np.int64))
    offsets = np.cumsum([0] + [len(a) for a in arrays])
    _write_array(group, f'{name}_flat', flat)
    _write_array(group, f'{name}_offsets', offsets)


def _read_ragged(group: h5py.Group, name: str) -> list[np.ndarray]:
    flat = group[f'{name}_flat'][()]
    offsets = group[f'{name}_offsets'][()]
    return [flat[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]


def _write_strings(group: h5py.Group, name: str,
                   strings: Sequence[str]) -> None:
    import h5py
    group.create_dataset(name, data=strings, dtype=h5py.string_dtype('utf-8'))


def _read_strings(group: h5py.Group, name: str) -> list[str]:
    return [s.decode('utf-8') for s in group[name][()]]


#: the names `.vdyn` keeps for a geometry's element-group fields, by
#: the name `.hforge` and the code use: element groups were called blocks
#: when the `.vdyn` format was set, and those names stayed on disk.
VDYN_NAMES = {'elem_group': 'elem_block', 'group_id': 'block_id',
              'group_name': 'block_name',
              'group_properties': 'block_properties'}


def _on_disk(group: h5py.Group, name: str) -> str:
    """The name `name` is stored under in the file `group` is in: its
    `.vdyn` name in a `.vdyn` file, itself otherwise."""
    if VDYN_STAMP in group.file.attrs:
        return VDYN_NAMES.get(name, name)
    return name


def save_geometry(geom: Geometry, group: h5py.Group) -> None:
    """Write a geometry into `group`: nodes, coordinate systems and
    elements as datasets, connectivity as a flat array plus offsets.

    The rigid-body settings, view, solids, mates and element-group
    properties are written only when set, so a file from before each
    existed reads back the same.
    """
    group.attrs['dimension'] = geom.dimension
    group.attrs['length_unit'] = geom.length_unit or ''
    # a deck's geometry, whose properties convert with its units, and the
    # mass unit declared for it; absent for any other, so a file from
    # before them reads back the same (2026-10-26)
    if getattr(geom, 'from_deck', False):
        group.attrs['from_deck'] = True
        group.attrs['mass_unit'] = geom.mass_unit or ''
    for name in ('node_id', 'node_xyz', 'node_def_cs', 'node_disp_cs', 'node_color',
                 'cs_id', 'cs_type', 'cs_matrix',
                 'elem_id', 'elem_type', 'elem_color', 'elem_group',
                 'group_id'):
        _write_array(group, name, getattr(geom, name))
    _write_strings(group, 'cs_name', geom.cs_name)
    _write_strings(group, 'group_name', geom.group_name)
    _write_ragged(group, 'elem_conn', geom.elem_conn)
    # the rigid-body settings, when set — the point always, the mass
    # and inertia only when the set is to be mass-normalized, so an
    # unscaled setting and a file from before the setting existed read
    # back the same way (absent, not sentinel-valued)
    properties = getattr(geom, 'mass_properties', None)
    if properties is not None:
        group.attrs['mass_point'] = np.asarray(properties.point)
        if properties.scaled:
            group.attrs['mass'] = properties.mass
            group.attrs['inertia'] = np.asarray(properties.inertia)
    # the view it opens on, when one was set — absent otherwise, so a
    # file from before views existed reads back as the default
    view = getattr(geom, 'view', None)
    if view is not None:
        group.attrs['view_eye'] = np.asarray(view.eye, dtype=np.float64)
        group.attrs['view_up'] = np.asarray(view.up, dtype=np.float64)
    # the solids, as the numbers typed (2026-10-11): a recipe, so the file
    # reopens editable without the geometry kernel; absent when there
    # are none, so a file from before solids reads back the same
    solids = getattr(geom, 'solids', None) or []
    if solids:
        import json

        group.attrs['solids'] = json.dumps([s.as_record() for s in solids])
    # the mated surfaces, as definitions (`core.mates`); absent when there
    # are none, so a file from before them reads back the same
    mates = getattr(geom, 'mates', None) or []
    if mates:
        import json

        group.attrs['mates'] = json.dumps([m.as_record() for m in mates])
    # what was chosen for the accelerometers its measured points locate;
    # absent when nothing was, so a file from before it reads back the same
    choices = getattr(geom, 'sensor_choices', None) or {}
    if choices:
        import json

        group.attrs['sensor_choices'] = json.dumps(choices)
    # which solids each element group was meshed from; absent when there are
    # none, so a file from before it reads back the same
    tied = getattr(geom, 'group_solids', None) or {}
    if tied:
        import json

        group.attrs['group_solids'] = json.dumps({str(k): list(v) for k, v in tied.items()})
    # the family each element group was made for, which places an empty one; absent when
    # none was, so a file from before it reads back the same
    families = getattr(geom, 'group_family', None) or {}
    if families:
        import json

        group.attrs['group_family'] = json.dumps({str(k): v for k, v in families.items()})
    # which coordinates of a node are blank; absent when none is, so a file from before it
    # reads back the same
    blank = getattr(geom, 'blank_xyz', None) or {}
    if blank:
        import json

        group.attrs['blank_xyz'] = json.dumps({str(k): v for k, v in blank.items()})
    # the layout the signals gave, of a geometry Infer Geometry made; a dataset and not an
    # attribute, which HDF5 holds to 64 kB. Absent for every other geometry
    if getattr(geom, 'inferred', None):
        import json

        group.create_dataset('inferred', data=json.dumps(geom.inferred))
    # what each element group is made of, one subgroup per element group that has it:
    # the material's numbers, and a thickness or a section — the model
    # a geometry can build of itself (2026-09-25) — or, for an element group of
    # point masses, the mass alone (2026-10-07)
    groups = getattr(geom, 'group_properties', None) or {}
    if groups:
        holder = group.create_group('group_properties')
        for group_id, props in groups.items():
            entry = holder.create_group(str(int(group_id)))
            if props.mass is not None:
                entry.attrs['mass'] = float(props.mass)
            # a spring's six stiffnesses, NaN where a direction is free;
            # a ground group, the directions it holds, 'X Y Z RX RY RZ'
            # (a39 wrote True for all six, and still reads)
            if props.stiffness is not None:
                entry.attrs['stiffness'] = np.array(
                    [np.nan if k is None else float(k)
                     for k in props.stiffness], dtype=np.float64)
            if props.ground:
                entry.attrs['ground'] = ' '.join(props.ground)
            if props.material is not None:
                entry.attrs['material_name'] = props.material.name
                entry.attrs['youngs_modulus'] = float(
                    props.material.youngs_modulus)
                entry.attrs['density'] = float(props.material.density)
                entry.attrs['poissons_ratio'] = float(
                    props.material.poissons_ratio)
                if props.material.modulus_of_rigidity is not None:
                    entry.attrs['modulus_of_rigidity'] = float(
                        props.material.modulus_of_rigidity)
            if props.thickness is not None:
                entry.attrs['thickness'] = float(props.thickness)
            if props.section is not None:
                entry.attrs['section_name'] = props.section.name
                entry.attrs['section'] = np.array(
                    [props.section.area, props.section.iy,
                     props.section.iz, props.section.j], dtype=np.float64)
                # a section built from a shape keeps it, so the table
                # shows its dimensions again (the four numbers stay, for
                # a reader that knows nothing of shapes)
                if props.section.shape:
                    entry.attrs['section_shape'] = props.section.shape
                    entry.attrs['section_dimensions'] = np.asarray(
                        props.section.dimensions, dtype=np.float64)
            if props.orientation is not None:
                entry.attrs['orientation'] = np.asarray(props.orientation,
                                                       dtype=np.float64)


def _load_group_properties(group) -> dict:
    held = _on_disk(group, 'group_properties')
    if held not in group:
        return {}
    from ..core.fem import GroupProperties, Material, Section

    out = {}
    for key, entry in group[held].items():
        attrs = entry.attrs
        material = None
        if 'youngs_modulus' in attrs:
            material = Material(
                str(attrs.get('material_name', '')),
                float(attrs['youngs_modulus']), float(attrs['density']),
                float(attrs['poissons_ratio']),
                (float(attrs['modulus_of_rigidity'])
                 if 'modulus_of_rigidity' in attrs else None))
        section = None
        if 'section' in attrs:
            area, iy, iz, j = (float(v) for v in attrs['section'])
            section = Section(str(attrs.get('section_name', '')),
                              area, iy, iz, j,
                              str(attrs.get('section_shape', '')),
                              tuple(float(v) for v in
                                    attrs.get('section_dimensions', ())))
        out[int(key)] = GroupProperties(
            material,
            thickness=(float(attrs['thickness']) if 'thickness' in attrs
                       else None),
            section=section,
            orientation=(tuple(float(v) for v in attrs['orientation'])
                         if 'orientation' in attrs else None),
            mass=float(attrs['mass']) if 'mass' in attrs else None,
            stiffness=(tuple(None if np.isnan(k) else float(k)
                             for k in attrs['stiffness'])
                       if 'stiffness' in attrs else None),
            ground=_ground(attrs.get('ground')))
    return out


def _ground(value):
    """A ground group's directions as stored: a name list, or a flag
    from a39 meaning all six."""
    if isinstance(value, bytes):
        value = value.decode('utf-8')
    if isinstance(value, str):
        return value
    return bool(value)


def _load_mass_properties(group):
    if 'mass_point' not in group.attrs:
        return None
    from ..core.rigid import MassProperties

    return MassProperties(
        tuple(group.attrs['mass_point']),
        mass=float(group.attrs['mass']) if 'mass' in group.attrs else None,
        inertia=(tuple(group.attrs['inertia']) if 'inertia' in group.attrs
                 else None))


def load_geometry(group: h5py.Group) -> Geometry:
    """Read a geometry written by `save_geometry`.

    A file from before 2026-09-30, which kept tracelines apart from
    elements, is converted on the way in: each traceline becomes an
    element group of two-node lines, and element groups are split by
    family.
    """
    from ..core.geometry import ELEMENT_TYPES, Geometry

    data = {name: group[_on_disk(group, name)][()] for name in (
        'node_id', 'node_xyz', 'node_def_cs', 'node_disp_cs', 'node_color',
        'cs_id', 'cs_type', 'cs_matrix',
        'elem_id', 'elem_type', 'elem_color', 'elem_group', 'group_id')}
    data['group_name'] = _read_strings(group, _on_disk(group, 'group_name'))
    data['cs_name'] = _read_strings(group, 'cs_name')
    data['elem_conn'] = _read_ragged(group, 'elem_conn')
    data['length_unit'] = group.attrs.get('length_unit', '') or None
    data['group_properties'] = _load_group_properties(group)
    data['from_deck'] = bool(group.attrs.get('from_deck', False))
    data['mass_unit'] = group.attrs.get('mass_unit', '') or None
    unknown = sorted({int(code) for code in data['elem_type']} - set(ELEMENT_TYPES))
    if unknown:
        # an element type this build does not know was added by a newer one
        raise ValueError(
            'The geometry holds elements of type '
            f'{", ".join(str(code) for code in unknown)}, which this build '
            'does not read: it was written by a newer Hertzforge. Update '
            'Hertzforge to open it.')
    geometry = Geometry(**data)
    if 'traceline_conn' in group:
        # a file from before 2026-09-30 carried tracelines apart from
        # elements, and could hold an element group of more than one family: a
        # traceline becomes an element group of two-node line elements with no
        # properties, one element group per id, and the element groups are split by
        # family — the geometry it reads as now, saved back that way
        geometry.split_groups_by_family()
        by_id: dict[int, tuple[str, int, list]] = {}
        for tl_id, color, desc, conn in zip(
                group['traceline_id'][()], group['traceline_color'][()],
                _read_strings(group, 'traceline_desc'),
                _read_ragged(group, 'traceline_conn')):
            _n, _c, runs = by_id.setdefault(int(tl_id), (desc, int(color), []))
            runs.append([int(n) for n in conn])
        geometry.attach_drawn_lines(list(by_id.values()))
    geometry.mass_properties = _load_mass_properties(group)
    if 'view_eye' in group.attrs:
        from ..core.geometry import View

        geometry.view = View(tuple(group.attrs['view_eye']),
                             tuple(group.attrs['view_up']))
    if 'solids' in group.attrs:
        import json

        from ..core.solids import Solid

        geometry.solids = [Solid.from_record(r)
                           for r in json.loads(group.attrs['solids'])]
    if 'mates' in group.attrs:
        import json

        from ..core.mates import MatedSet

        geometry.mates = [MatedSet.from_record(r)
                          for r in json.loads(group.attrs['mates'])]
    if 'sensor_choices' in group.attrs:
        import json

        geometry.sensor_choices = {str(sensor): dict(choice) for sensor, choice
                                   in json.loads(group.attrs['sensor_choices']).items()}
    if 'group_solids' in group.attrs:
        import json

        geometry.group_solids = {int(k): tuple(v)
                                 for k, v in json.loads(group.attrs['group_solids']).items()}
    if 'group_family' in group.attrs:
        import json

        geometry.group_family = {int(k): str(v)
                                 for k, v in json.loads(group.attrs['group_family']).items()}
    if 'blank_xyz' in group.attrs:
        import json

        geometry.blank_xyz = {int(k): str(v)
                              for k, v in json.loads(group.attrs['blank_xyz']).items()}
    if 'inferred' in group:
        import json

        geometry.inferred = json.loads(group['inferred'][()])
    return geometry


def save_data(data: DataArray, group: h5py.Group) -> None:
    """Write a data object into `group`: abscissa, ordinate and the
    per-record strings as datasets, and what its kind carries (an SRS's
    Q, a sine level's tone, interpolation, band constraints, averaging,
    filtering, run identity and so on) beside them, each only when set.

    The class name is stored as well as the function type, because a
    `Specification` shares the PSD's and the code alone cannot say
    which class to rebuild.
    """
    from ..core.data import DataArray  # noqa: F401 (documented schema owner)

    _write_array(group, 'abscissa', data.abscissa)
    _write_array(group, 'ordinate', data.stored)
    _save_data_fields(data, group)


def _save_data_fields(data: DataArray, group: h5py.Group) -> None:
    """Everything `save_data` writes but the abscissa and the ordinate,
    which `save_streamed_history` writes in blocks instead."""
    group.attrs['function_type'] = data.function_type
    _write_strings(group, 'response_dof', data.response_dof)
    if data.reference_dof is not None:
        _write_strings(group, 'reference_dof', data.reference_dof)
    # which repeat a record is, where records are the same measurement more
    # than once; absent entirely when they are not
    if data.block is not None:
        _write_strings(group, 'block', data.block)
    _write_strings(group, 'ordinate_dim', data.ordinate_dim)
    _write_strings(group, 'comment', data.comment)
    # '' marks a record whose units have not been defined
    _write_strings(group, 'ordinate_unit',
                   [u or '' for u in data.ordinate_unit])
    _write_strings(group, 'reference_unit',
                   [u or '' for u in data.reference_unit])
    # what the source said the quantity was, where it said that but gave no
    # scale; '' where it said nothing
    _write_strings(group, 'dimension_hint',
                   [h or '' for h in data.dimension_hint])
    # the concrete class: a Specification shares the PSD function type, so
    # the code alone cannot say which to rebuild
    group.attrs['data_class'] = type(data).__name__
    # a time comparison's pairs, sources and scoring window: JSON, since a
    # pair is two names and two record numbers
    if getattr(data, 'pairs', None) is not None:
        import json

        group.attrs['time_comparison'] = json.dumps({
            'pairs': data.pairs, 'sources': data.sources,
            'start': data.start, 'stop': data.stop})
    # what an SRS was worked out at. Two numbers that change what the
    # curve means, so they travel with it rather than being assumed
    if getattr(data, 'q', None) is not None:
        group.attrs['srs_q'] = float(data.q)
        group.attrs['srs_kind'] = str(data.kind)
    # which specification tone an extracted sine level answers to, and
    # where its sweep was found in the recording
    if getattr(data, 'tone', ''):
        group.attrs['sine_tone'] = str(data.tone)
        group.attrs['sine_onset'] = float(data.onset)
        group.attrs['sine_drift_hz'] = float(getattr(data, 'drift_hz', 0.0))
        if getattr(data, 'seconds', None) is not None:
            group.create_dataset('sine_seconds', data=data.seconds)
        # the noise floor beside each reading and where the tone was
        # under it (2026-09-30): what the plot marks and the judge skips
        if getattr(data, 'floor', None) is not None:
            group.create_dataset('sine_floor', data=data.floor)
        if getattr(data, 'below_floor', None) is not None:
            group.create_dataset('sine_below_floor',
                                 data=data.below_floor.astype(np.uint8))
    # how a spectrum's values are read between the points. It travels
    # because it cannot be worked out again from the numbers: a
    # specification computed from a record and one written by hand can
    # both arrive as several hundred evenly spaced lines — Rattlesnake
    # writes its own on the control lines — and only the first is a
    # density. Left behind, a reopened project drew four thousand lines
    # of one as a power law through themselves.
    if getattr(data, 'interpolation', None) is not None:
        group.attrs['interpolation'] = str(data.interpolation)
    # a specification's band constraints — symmetric, uniform, per
    # channel — are how its sheet moves the bands, not derivable from
    # limits that happen to mirror (2026-09-06)
    if getattr(data, 'band_constraints', None):
        import json

        group.attrs['band_constraints'] = json.dumps(data.band_constraints)
    # a held comparison scale is the user's judgment, not a derivable
    # number — auto-detected scaling is None here and re-detected on
    # every comparison, so only a hand-set value travels
    if getattr(data, 'scale_db', None) is not None:
        group.attrs['scale_db'] = int(data.scale_db)
    # simulated or measured, only when something said; absent reads as
    # unknown, so a file from before the field reads back the same
    if data.source is not None:
        group.attrs['source'] = data.source
    # a mixed-mode floor's narrowbands and the width left out around its
    # tones: attributes of the specification's own group, as its band
    # constraints are, so a mixed test adds no group of its own to the
    # file and an older reader opens the floor as the random
    # specification it is
    if getattr(data, 'narrowbands', ()):
        from ..core.mixed_mode import narrowbands_json

        group.attrs['narrowbands'] = narrowbands_json(data.narrowbands)
    if getattr(data, 'tone_exclusion', None) is not None:
        group.attrs['tone_exclusion'] = float(data.tone_exclusion)
    for name, values in getattr(data, 'limits', {}).items():
        _write_array(group, f'limit_{name}', values)
    # how a time history is to be cut into frames, when something has
    # said — from the file it was imported from, or from the averaging
    # view. Five attributes rather than a group: it is five numbers.
    # each channel's role, when something has said — DOF, quantity and
    # role in threes, flat, as `TimeHistory.roles` holds them keyed
    roles = getattr(data, 'roles', None)
    if roles is not None:
        _write_strings(group, 'roles',
                       [str(v) for (dof, quantity), role in roles.items()
                        for v in (dof, quantity, role)])
    # which run the history is, when something has said: JSON, the
    # known fields and where each came from. Absent when nothing has,
    # so a history without one is stored as it always was
    identity = getattr(data, 'run_identity', None)
    if identity is not None and identity.to_json():
        import json

        group.attrs['run_identity'] = json.dumps(identity.to_json())
    averaging = getattr(data, 'averaging', None)
    if averaging is not None:
        group.attrs['averaging_frame_length'] = averaging.frame_length
        group.attrs['averaging_overlap'] = averaging.overlap
        group.attrs['averaging_window'] = averaging.window
        group.attrs['averaging_frames'] = averaging.frames
        group.attrs['averaging_start'] = averaging.start
        group.attrs['averaging_detrend'] = averaging.detrend
        group.attrs['averaging_start_set'] = bool(averaging.start_set)
        if averaging.window_parameter is not None:
            group.attrs['averaging_window_parameter'] = \
                averaging.window_parameter
    # the low-pass the history is read through, when something has
    # said — two numbers, so two attributes, like the averaging's five
    filtering = getattr(data, 'filtering', None)
    if filtering is not None:
        # a pass-band edge that is not set is *absent*, matching the
        # class: None is the meaning, not a value to spell
        if filtering.low is not None:
            group.attrs['filtering_low'] = filtering.low
        if filtering.high is not None:
            group.attrs['filtering_high'] = filtering.high
        group.attrs['filtering_order'] = filtering.order
    setting = getattr(data, 'sine_extraction', None)
    if setting is not None:
        # the automatic leaves `sine_cycles` out, which is how it reads
        # back as automatic; what it chose travels beside it
        if setting.cycles is not None:
            group.attrs['sine_cycles'] = float(setting.cycles)
        group.attrs['sine_target_db'] = float(setting.target_db)
        group.attrs['sine_refine'] = bool(setting.refine)
        if setting.chosen is not None:
            group.attrs['sine_chosen'] = float(setting.chosen)
    truncation = getattr(data, 'truncation', None)
    if truncation is not None:
        group.attrs['truncation_start'] = truncation.start
        group.attrs['truncation_stop'] = truncation.stop
    # where the shocks are, when something has said. One row of
    # (start, duration) per event rather than attributes: there is no
    # fixed number of them
    # the width of each band, for a spectrum whose bins are not the
    # midpoints between its own lines
    if is_banded(data):
        group.create_dataset('bandwidth', data=np.asarray(data.bandwidth))
    # what each record's average is worth. It travels because it cannot
    # be worked out from the spectrum: the frames it came from are the
    # source history's, which may have been re-framed since or deleted
    if getattr(data, 'statistical_dof', None) is not None:
        group.create_dataset('statistical_dof',
                             data=np.asarray(data.statistical_dof,
                                             dtype=float))
    # and how its window ties neighboring lines, for the same reason
    if getattr(data, 'line_correlation', None) is not None:
        group.create_dataset('line_correlation',
                             data=np.asarray(data.line_correlation,
                                             dtype=float))
    found = getattr(data, 'shocks', None)
    if found:
        group.create_dataset('shocks', data=np.array(
            [[s.start, s.duration] for s in found], dtype=float))
    # the segment marks, as the shocks are: a row of (start, end) per
    # mark, with its kind and its name beside it (2026-10-16 review)
    marks = getattr(data, 'segments', None)
    if marks:
        group.create_dataset('segments', data=np.array(
            [[m[0], m[1]] for m in marks], dtype=float))
        _write_strings(group, 'segment_kinds', [str(m[2]) for m in marks])
        _write_strings(group, 'segment_names',
                       [str(m[3]) if len(m) > 3 else '' for m in marks])


def _load_segments(group):
    if 'segments' not in group:
        return None
    from ..core.replication_segments import Segment

    return tuple(Segment(float(start), float(end), kind, name)
                 for (start, end), kind, name
                 in zip(group['segments'][()],
                        _read_strings(group, 'segment_kinds'),
                        _read_strings(group, 'segment_names')))


def _load_shocks(group):
    if 'shocks' not in group:
        return None
    from ..core.shocks import Shock

    return tuple(Shock(float(start), float(duration))
                 for start, duration in group['shocks'][()])


def _load_averaging(group):
    if 'averaging_frame_length' not in group.attrs:
        return None
    from ..core.averaging import Averaging

    return Averaging(
        frame_length=int(group.attrs['averaging_frame_length']),
        overlap=float(group.attrs['averaging_overlap']),
        window=str(group.attrs['averaging_window']),
        frames=int(group.attrs['averaging_frames']),
        start=_number_in(group, 'averaging_start', least=0.0),
        # absent in every file written before 2026-08-29: the
        # default is the behavior those files were computed with
        detrend=str(group.attrs.get('averaging_detrend', 'none')),
        window_parameter=(
            float(group.attrs['averaging_window_parameter'])
            if 'averaging_window_parameter' in group.attrs
            else None),
        # absent before 2026-09-30: a start those files carried was
        # chosen only if it is not the record's beginning
        start_set=bool(group.attrs.get(
            'averaging_start_set', float(group.attrs['averaging_start']) > 0.0)))


def load_data(group: h5py.Group) -> DataArray:
    """Read a data object written by `save_data`, as the class its name
    was stored under, or by its function type in a file without one.
    An attribute the file lacks leaves the object's default, so older
    files load unchanged."""
    from ..core.data import NAMED_CLASSES, class_for_function_type

    cls = NAMED_CLASSES.get(group.attrs.get('data_class'))
    if cls is None:
        cls = class_for_function_type(group.attrs['function_type'])
    limits = {key[len('limit_'):]: group[key][()]
              for key in group if key.startswith('limit_')}
    if 'bandwidth' in group:
        limits['bandwidth'] = group['bandwidth'][()]
    if 'srs_q' in group.attrs:
        limits['q'] = float(group.attrs['srs_q'])
        limits['kind'] = str(group.attrs['srs_kind'])
    if 'sine_tone' in group.attrs:
        limits['tone'] = str(group.attrs['sine_tone'])
        limits['onset'] = float(group.attrs['sine_onset'])
        limits['drift_hz'] = float(group.attrs.get('sine_drift_hz', 0.0))
        if 'sine_seconds' in group:
            limits['seconds'] = group['sine_seconds'][()]
        if 'sine_floor' in group:
            limits['floor'] = group['sine_floor'][()]
        if 'sine_below_floor' in group:
            limits['below_floor'] = group['sine_below_floor'][()].astype(bool)
    if 'time_comparison' in group.attrs:
        import json

        from ..core.data import TimeComparison

        # a .vdyn wrote its comparison as a time history with the pairs beside it,
        # in the same JSON: it opens as the comparison it is
        cls = TimeComparison
        stored = group.attrs['time_comparison']
        limits.update(json.loads(stored.decode('utf-8') if isinstance(stored, bytes)
                                 else stored))
    data = cls(
        **limits,
        abscissa=_read_array(group['abscissa']),
        ordinate=_read_array(group['ordinate']),
        response_dof=_read_strings(group, 'response_dof'),
        reference_dof=(_read_strings(group, 'reference_dof')
                       if 'reference_dof' in group else None),
        block=_read_strings(group, 'block') if 'block' in group else None,
        ordinate_dim=_read_strings(group, 'ordinate_dim'),
        comment=_read_strings(group, 'comment'),
        ordinate_unit=_read_strings(group, 'ordinate_unit'),
        reference_unit=_read_strings(group, 'reference_unit'),
        dimension_hint=_read_strings(group, 'dimension_hint'),
    )
    if 'interpolation' in group.attrs:
        data.interpolation = str(group.attrs['interpolation'])
    if 'band_constraints' in group.attrs:
        import json

        held = json.loads(str(group.attrs['band_constraints']))
        if not isinstance(held, dict):
            raise ValueError(
                f'band constraints of {_name_of(group)!r} are not by channel in the file: the '
                'file is damaged there. Open an earlier copy of it')
        data.band_constraints = held
    if 'scale_db' in group.attrs:
        data.scale_db = int(group.attrs['scale_db'])
    if 'source' in group.attrs:
        source = group.attrs['source']
        data.source = source.decode('utf-8') if isinstance(source, bytes) else str(source)
    if 'narrowbands' in group.attrs:
        from ..core.mixed_mode import narrowbands_from_json

        data.narrowbands = narrowbands_from_json(
            str(group.attrs['narrowbands']))
    if 'tone_exclusion' in group.attrs:
        data.tone_exclusion = _number_in(group, 'tone_exclusion', least=0.0)
    if 'statistical_dof' in group:
        data.statistical_dof = _numbers_in(group, 'statistical_dof')
    if 'line_correlation' in group:
        data.line_correlation = _numbers_in(group, 'line_correlation')
    averaging = _load_averaging(group)
    if averaging is not None:
        data.averaging = averaging
    if 'roles' in group:
        flat = _read_strings(group, 'roles')
        data.roles = {(dof, quantity): role for dof, quantity, role
                      in zip(flat[::3], flat[1::3], flat[2::3])}
    if 'sine_target_db' in group.attrs:
        from ..core.sine import SineExtraction

        data.sine_extraction = SineExtraction(
            cycles=(float(group.attrs['sine_cycles'])
                    if 'sine_cycles' in group.attrs else None),
            target_db=float(group.attrs['sine_target_db']),
            refine=bool(group.attrs['sine_refine']),
            chosen=(float(group.attrs['sine_chosen'])
                    if 'sine_chosen' in group.attrs else None))
    if 'filtering_low' in group.attrs or 'filtering_high' in group.attrs:
        from ..core.filters import Filtering

        low = group.attrs.get('filtering_low')
        high = group.attrs.get('filtering_high')
        data.filtering = Filtering(
            low=None if low is None else float(low),
            high=None if high is None else float(high),
            order=int(group.attrs['filtering_order']))
    if 'truncation_start' in group.attrs:
        from ..core.truncate import Truncation

        data.truncation = Truncation(
            float(group.attrs['truncation_start']),
            float(group.attrs['truncation_stop']))
    found = _load_shocks(group)
    if found is not None:
        data.shocks = found
    marks = _load_segments(group)
    if marks is not None:
        data.segments = marks
    if 'run_identity' in group.attrs:
        import json

        from ..core.runs import RunIdentity

        stored = group.attrs['run_identity']
        if isinstance(stored, bytes):
            stored = stored.decode('utf-8')
        data.run_identity = RunIdentity.from_json(
            json.loads(stored), str(group.attrs.get('name', 'a time history')))
    return data


def save_channel_table(table: ChannelTable, group: h5py.Group) -> None:
    """Write a channel table into `group`, one dataset per column in its
    order, and its control loops as numbered subgroups: an environment
    name is free text, and h5py reads a slash in a group name as a
    path."""
    group.attrs['column_order'] = table.column_names
    for name in table.column_names:
        # the typed columns decide the storage: node joined channel as an
        # integer when the schema grew rules, and h5py refuses to write
        # int64 through a string dtype rather than coercing it
        if table.COLUMNS[name].kind == 'int':
            group.create_dataset(name, data=table[name])
        else:
            _write_strings(group, name, list(table[name]))
    if not table.environments:
        return
    # the control loops, one subgroup each, numbered rather than named:
    # a controller's environment name is free text, and h5py reads a
    # slash in a group name as a path
    loops = group.create_group('environments')
    for k, (name, environment) in enumerate(table.environments.items()):
        sub = loops.create_group(str(k))
        sub.attrs['name'] = name
        if environment.kind:
            sub.attrs['kind'] = environment.kind
        sub.create_dataset('controls', data=np.asarray(environment.controls,
                                                      dtype=np.int64))
        sub.create_dataset('drives', data=np.asarray(environment.drives,
                                                    dtype=np.int64))
        for form in ('response', 'reference'):
            matrix = environment.matrix(form)
            if matrix is not None:
                sub.create_dataset(f'{form}_transformation', data=matrix)


def load_channel_table(group: h5py.Group) -> ChannelTable:
    """Read a channel table written by `save_channel_table`. Columns are
    read by their stored type rather than the current column specs, so
    a column the schema has since dropped still reads and the
    constructor decides what is kept."""
    from ..core.channel_table import ChannelTable, Environment

    columns = {}
    for name in group.attrs['column_order']:
        # read by what is stored rather than by the column specs, so
        # the storage rule lives once, in the writer — and a column the
        # schema has since dropped still reads (the constructor is what
        # decides which columns survive)
        data = group[name]
        columns[name] = (data[()] if data.dtype.kind in 'iuf'
                         else _read_strings(group, name))
    environments = {}
    if 'environments' in group:
        loops = group['environments']
        for key in sorted(loops, key=int):
            sub = loops[key]
            environments[str(sub.attrs['name'])] = Environment(
                controls=[int(n) for n in sub['controls'][()]],
                drives=[int(n) for n in sub['drives'][()]],
                response_transformation=(
                    sub['response_transformation'][()]
                    if 'response_transformation' in sub else None),
                reference_transformation=(
                    sub['reference_transformation'][()]
                    if 'reference_transformation' in sub else None),
                # a table saved before the kind was kept has none
                kind=str(sub.attrs.get('kind', '')))
    return ChannelTable(columns, environments=environments)


def save_shapes(shapes: ShapeSet, group: h5py.Group) -> None:
    """Write a shape set into `group`: frequencies, damping, shape matrix
    and modal mass as datasets with its strings, mass unit and unscaled
    flag; modal damping, the reference-only DOFs and the references the
    modes were scaled from only when the set has them."""
    group.attrs['mass_unit'] = shapes.mass_unit or ''
    group.attrs['unscaled'] = bool(getattr(shapes, 'unscaled', False))
    group.create_dataset('frequency', data=shapes.frequency)
    group.create_dataset('damping', data=shapes.damping)
    _write_array(group, 'shape_matrix', shapes.shape_matrix)
    group.create_dataset('modal_mass', data=shapes.modal_mass)
    # written only when a source carried one, so an old file and a set
    # that never had it read back identically
    if shapes.modal_damping is not None:
        group.create_dataset('modal_damping', data=shapes.modal_damping)
    _write_strings(group, 'coordinate', shapes.coordinate)
    _write_strings(group, 'comment', shapes.comment)
    _write_strings(group, 'description', shapes.description)
    if getattr(shapes, 'reference_only', None):
        _write_strings(group, 'reference_only', shapes.reference_only)
    if any(getattr(shapes, 'scale_reference', ())):
        _write_strings(group, 'scale_reference', shapes.scale_reference)
    # simulated or measured, written only when something said, as a
    # data object's is
    if getattr(shapes, 'source', None) is not None:
        group.attrs['source'] = shapes.source


def load_shapes(group: h5py.Group) -> ShapeSet:
    """Read a shape set written by `save_shapes`; an empty mass unit
    reads back as None."""
    from ..core.shapes import ShapeSet

    shapes = ShapeSet(
        frequency=group['frequency'][()],
        damping=group['damping'][()],
        coordinate=_read_strings(group, 'coordinate'),
        shape_matrix=_read_array(group['shape_matrix']),
        modal_mass=group['modal_mass'][()],
        comment=_read_strings(group, 'comment'),
        description=_read_strings(group, 'description'),
        mass_unit=group.attrs['mass_unit'] or None,
        unscaled=bool(group.attrs['unscaled']),
        modal_damping=(group['modal_damping'][()]
                       if 'modal_damping' in group else None),
        reference_only=(_read_strings(group, 'reference_only')
                        if 'reference_only' in group else None),
        scale_reference=(_read_strings(group, 'scale_reference')
                         if 'scale_reference' in group else None),
    )
    if 'source' in group.attrs:
        source = group.attrs['source']
        shapes.source = source.decode('utf-8') if isinstance(source, bytes) else str(source)
    return shapes


def _write_label(obj: Any, group: h5py.Group) -> None:
    """Write whether `obj` is simulated or measured, as `data/` does: no
    attribute where nothing has said."""
    label = getattr(obj, 'source', None)
    if label is not None:
        group.attrs['source'] = label


def _read_label(obj: Any, group: h5py.Group) -> Any:
    """`obj` with the label `_write_label` wrote; one with none, as every
    file before it was kept has, says nothing."""
    if 'source' in group.attrs:
        obj.source = str(group.attrs['source'])
    return obj


def save_element_shapes(shapes: Any, group: h5py.Group) -> None:
    """Write an element shape set into `group`: the modes' frequencies and
    damping, each stress point's element, point, position and weight,
    elasticity (lame and shear) and strain (modes x points x 6), with its
    units. The stress is the elasticity times the strain, and is written
    only for a set that has no elasticity (`load_element_shapes`)."""
    group.attrs['mass_unit'] = shapes.mass_unit or ''
    group.attrs['length_unit'] = shapes.length_unit or ''
    group.attrs['comment'] = shapes.comment
    _write_label(shapes, group)
    group.create_dataset('frequency', data=shapes.frequency)
    group.create_dataset('damping', data=shapes.damping)
    group.create_dataset('element', data=shapes.element)
    group.create_dataset('point', data=shapes.point)
    _write_array(group, 'xyz', shapes.xyz)
    _write_array(group, 'weight', shapes.weight)
    _write_array(group, 'strain', shapes.strain)
    if shapes.stated_stress is None:
        _write_array(group, 'lame', shapes.lame)
        _write_array(group, 'shear', shapes.shear)
    else:
        _write_array(group, 'stress', shapes.stated_stress)


def load_element_shapes(group: h5py.Group) -> Any:
    """Read an element shape set written by `save_element_shapes`; an
    empty unit reads back as None. A set from before schema 8 holds its
    stress and no elasticity: the elasticity is found from the two
    (`core.element_shapes.moduli_from`) and the stress is dropped, or kept
    when no isotropic elasticity gives it back."""
    from ..core.element_shapes import ElementShapeSet, moduli_from

    strain = _read_array(group['strain'])
    held: dict[str, Any]
    if 'stress' in group:
        stress = _read_array(group['stress'])
        found = moduli_from(group['element'][()], strain, stress)
        held = {'stress': stress} if found is None else dict(zip(('lame', 'shear'), found,
                                                                 strict=True))
    else:
        held = {name: _read_array(group[name]) for name in ('lame', 'shear')}
    return _read_label(ElementShapeSet(
        frequency=group['frequency'][()], damping=group['damping'][()],
        element=group['element'][()], point=group['point'][()],
        xyz=_read_array(group['xyz']), weight=_read_array(group['weight']),
        strain=strain, **held,
        mass_unit=group.attrs['mass_unit'] or None,
        length_unit=group.attrs['length_unit'] or None,
        comment=str(group.attrs.get('comment', ''))), group)


def save_element_stress(stress: Any, group: h5py.Group) -> None:
    """Write an element stress into `group`: each element's id, centroid, volume and rms von
    Mises stress, with the band it was summed over. `source` is written only when it has one."""
    group.attrs['band'] = np.asarray(stress.band, dtype=np.float64)
    group.attrs['comment'] = stress.comment
    if stress.source:
        group.attrs['source'] = stress.source
    for name in ('element', 'xyz', 'volume', 'rms'):
        _write_array(group, name, getattr(stress, name))


def load_element_stress(group: h5py.Group) -> Any:
    """Read an element stress written by `save_element_stress`."""
    from ..core.element_stress import ElementStress

    low, high = (float(v) for v in group.attrs['band'])
    return ElementStress(
        *(np.asarray(group[name][()]) for name in ('element', 'xyz', 'volume', 'rms')),
        band=(low, high), comment=str(group.attrs.get('comment', '')),
        source=str(group.attrs['source']) if 'source' in group.attrs else None)


#: what a stress comparison holds, by how it is stored: one value per element, and one in all
_COMPARED = ('element', 'field_element', 'xyz', 'volume', 'test', 'field', 'ratio_db')
_SCORED = ('tolerance_db', 'error_db', 'mean_db', 'within')


def save_stress_comparison(compared: Any, group: h5py.Group) -> None:
    """Write a comparison of two element stresses into `group`: the elements matched, by both
    models' ids, both stresses, the ratio and the scores. `source` is written only when it has
    one."""
    for name in _SCORED:
        group.attrs[name] = float(getattr(compared, name))
    group.attrs['judged'] = int(compared.judged)
    group.attrs['unmatched'] = np.asarray(compared.unmatched, dtype=np.int64)
    if compared.source:
        group.attrs['source'] = compared.source
    for name in _COMPARED:
        _write_array(group, name, getattr(compared, name))


def load_stress_comparison(group: h5py.Group) -> Any:
    """Read a comparison written by `save_stress_comparison`."""
    from ..core.element_stress import StressComparison

    first, second = (int(v) for v in group.attrs['unmatched'])
    return StressComparison(
        **{name: np.asarray(group[name][()]) for name in _COMPARED},
        **{name: float(group.attrs[name]) for name in _SCORED},
        judged=int(group.attrs['judged']), unmatched=(first, second),
        source=str(group.attrs['source']) if 'source' in group.attrs else None)


def save_report(report: Report, group: h5py.Group) -> None:
    """Write a report into `group`: title and marking as attributes, its
    blocks as one JSON string. Features and identity are written only
    when entered, so a report with neither is stored as it was before
    they existed."""
    import json

    import h5py

    group.attrs['title'] = report.title
    group.attrs['marking'] = report.marking
    group.attrs['marking_color'] = report.marking_color
    if report.features:
        # written only when there are any, so a report with none is
        # stored exactly as it was before features existed
        group.attrs['features'] = json.dumps(report.features)
    if report.identity:
        # likewise only when entered: identification fields and the
        # issue record (`report/identity.py`)
        group.attrs['identity'] = json.dumps(report.identity)
    group.create_dataset('blocks', data=json.dumps(report.blocks),
                         dtype=h5py.string_dtype('utf-8'))
    _save_brought(report, group)


def load_report(group: h5py.Group) -> Report:
    """Read a report written by `save_report`; a file from before
    features or identity loads with none."""
    import json

    from ..core.report import Report
    from ..report.identity import settled

    blocks = group['blocks'][()]
    if isinstance(blocks, bytes):
        blocks = blocks.decode('utf-8')
    # a file from before report features has none, and loads with none
    features = group.attrs.get('features', '[]')
    if isinstance(features, bytes):
        features = features.decode('utf-8')
    features = json.loads(features)
    identity = group.attrs.get('identity', '{}')
    if isinstance(identity, bytes):
        identity = identity.decode('utf-8')
    return _with_brought(Report(title=str(group.attrs['title']),
                                blocks=json.loads(blocks),
                                marking=str(group.attrs['marking']),
                                marking_color=str(group.attrs['marking_color']),
                                features=features, identity=settled(json.loads(identity))), group)


def save_predictions(predictions: Predictions, group: h5py.Group) -> None:
    """Write a `Predictions` object into `group`: its comment, and one
    subgroup per prediction holding its values as JSON
    (`Prediction.as_record`) and its curve, when it has one."""
    import json

    group.attrs['comment'] = predictions.comment
    group.attrs['count'] = len(predictions)
    for k, prediction in enumerate(predictions):
        # index-named subgroups, in the set's order: a channel is user
        # text, which an HDF5 group name cannot always hold
        sub = group.create_group(str(k))
        sub.attrs['record'] = json.dumps(prediction.as_record())
        if prediction.curve is not None:
            sub.create_dataset('curve_frequency', data=prediction.curve[0])
            sub.create_dataset('curve_values', data=prediction.curve[1])


def load_predictions(group: h5py.Group) -> Predictions:
    """Read a `Predictions` object written by `save_predictions`, each
    prediction rebuilt from its JSON record and its curve."""
    import json

    from ..core.prediction import Prediction, Predictions

    held = []
    for k in range(int(group.attrs['count'])):
        sub = group[str(k)]
        record = sub.attrs['record']
        if isinstance(record, bytes):
            record = record.decode('utf-8')
        curve = ((sub['curve_frequency'][()], sub['curve_values'][()])
                 if 'curve_frequency' in sub else None)
        held.append(Prediction.from_record(json.loads(record), curve))
    return Predictions(held, comment=str(group.attrs['comment']))


def save_photos(photos: Photos, group: h5py.Group) -> None:
    """Write photos into `group`: names and formats as strings, and each
    image as its file's own bytes, neither decoded nor re-encoded."""
    _write_strings(group, 'names', photos.names)
    _write_strings(group, 'formats', photos.formats)
    for i, image in enumerate(photos.images):
        # the file's own bytes, verbatim — no decode, no re-encode
        group.create_dataset(f'image_{i:04d}',
                             data=np.frombuffer(image, dtype=np.uint8))


def load_photos(group: h5py.Group) -> Photos:
    """Read photos written by `save_photos`, each image as the bytes it
    was saved with."""
    from ..core.photos import Photos

    names = _read_strings(group, 'names')
    return Photos(names=names,
                  formats=_read_strings(group, 'formats'),
                  images=[group[f'image_{i:04d}'][()].tobytes()
                          for i in range(len(names))])


def _file_path(group: h5py.Group) -> str | None:
    """The path of the file `group` is in, or None for a file held in
    memory (a MATLAB or ESCDF layout being built), whose name is only a
    label."""
    if group.file.driver in ('core', 'fileobj'):
        return None
    return os.path.abspath(group.file.filename)


def save_run_log_extract(extract: RunLogExtract, group: h5py.Group) -> None:
    """Write a `RunLogExtract` into `group`: the snapshot's JSON Lines
    whole, in a dataset (it can pass the 64 KiB an attribute holds), and
    what it was taken from as attributes. The log's path is stored
    relative to the project file when the log is in the file's folder
    or one beneath it (`run_log_extract.stored_path`), so a project
    moved with its log still finds it."""
    import json

    import h5py

    from ..core.run_log_extract import stored_path

    group.attrs['path'] = stored_path(extract.path, _file_path(group))
    group.attrs['test'] = extract.test
    group.attrs['upto'] = extract.upto
    group.attrs['taken'] = extract.taken.isoformat()
    group.attrs['log_size'] = extract.log_size
    group.attrs['after'] = extract.after
    group.attrs['after_in_test'] = extract.after_in_test
    group.attrs['problems'] = json.dumps(list(extract.problems))
    group.create_dataset('log', data=extract.text,
                         dtype=h5py.string_dtype('utf-8'))


def load_run_log_extract(group: h5py.Group) -> RunLogExtract:
    """Read a `RunLogExtract` written by `save_run_log_extract`. A log
    path stored relative to the project file is resolved against where
    the file is now (`run_log_extract.resolved_path`)."""
    import json

    from ..core.run_log_extract import RunLogExtract, resolved_path

    def text(value: Any) -> str:
        return value.decode('utf-8') if isinstance(value, bytes) else str(value)

    attrs = group.attrs
    return RunLogExtract(
        text(group['log'][()]),
        path=resolved_path(text(attrs['path']), _file_path(group)),
        test=int(attrs['test']), upto=int(attrs['upto']),
        taken=text(attrs['taken']), log_size=int(attrs['log_size']),
        after=int(attrs['after']), after_in_test=int(attrs['after_in_test']),
        problems=json.loads(text(attrs['problems'])))


def save_matches(matches: MatchedModes, group: h5py.Group) -> None:
    """Write matched modes into `group`: the two shape sets' names and
    geometries as attributes, the pairs as an (n, 2) integer array and
    their MACs as committed."""
    group.attrs['first'] = matches.first
    group.attrs['second'] = matches.second
    group.attrs['first_geometry'] = matches.first_geometry or ''
    group.attrs['second_geometry'] = matches.second_geometry or ''
    group.create_dataset('pairs', data=np.asarray(
        matches.pairs, dtype=np.int64).reshape(-1, 2))
    group.create_dataset('macs', data=np.asarray(
        matches.macs, dtype=np.float64))


def load_matches(group: h5py.Group) -> MatchedModes:
    """Read matched modes written by `save_matches`; an empty geometry
    name reads back as None."""
    from ..core.matches import MatchedModes

    return MatchedModes(
        group.attrs['first'], group.attrs['second'],
        pairs=group['pairs'][()].tolist(),
        macs=group['macs'][()].tolist(),
        first_geometry=group.attrs['first_geometry'] or None,
        second_geometry=group.attrs['second_geometry'] or None)


def save_sine_specification(spec: SineSweepSpecification,
                            group: h5py.Group) -> None:
    """Write a sine sweep specification into `group`, one subgroup per
    tone: its breakpoints with the sweep law of each segment, and its
    bands where it has them."""
    _write_strings(group, 'response_dof', spec.response_dof)
    group.attrs['ordinate_dim'] = spec.ordinate_dim
    group.attrs['ordinate_unit'] = spec.ordinate_unit or ''
    group.attrs['comment'] = spec.comment
    _write_label(spec, group)
    _write_strings(group, 'tone_order', [tone.name for tone in spec.tones])
    tones = group.create_group('tones')
    for k, tone in enumerate(spec.tones):
        # index-named subgroups: tone names are user text and h5py
        # group names cannot hold a '/', so the order array holds the
        # names and the groups hold the numbers
        sub = tones.create_group(str(k))
        sub.attrs['name'] = tone.name
        sub.attrs['start_time'] = tone.start_time
        sub.create_dataset('frequency', data=tone.frequency)
        sub.create_dataset('amplitude', data=tone.amplitude)
        sub.create_dataset('phase', data=tone.phase)
        sub.create_dataset('segment_type', data=tone.segment_type)
        sub.create_dataset('segment_rate', data=tone.segment_rate)
        for name, values in tone.limits.items():
            sub.create_dataset(name, data=values)


def load_sine_specification(group: h5py.Group) -> SineSweepSpecification:
    """Read a sine sweep specification written by
    `save_sine_specification`, its tones in `tone_order`'s order; an
    empty unit reads back as None, undeclared."""
    from ..core.sine import SineSweepSpecification, SineTone

    tones = []
    for k, name in enumerate(_read_strings(group, 'tone_order')):
        sub = group['tones'][str(k)]
        limits = {limit: sub[limit][()]
                  for limit in SineTone.LIMITS if limit in sub}
        tones.append(SineTone(
            name=name, start_time=_number_in(sub, 'start_time'),
            frequency=sub['frequency'][()],
            amplitude=sub['amplitude'][()], phase=sub['phase'][()],
            segment_type=sub['segment_type'][()],
            segment_rate=sub['segment_rate'][()], from_file=True, **limits))
    return _read_label(SineSweepSpecification(
        tones=tones, response_dof=_read_strings(group, 'response_dof'),
        ordinate_dim=str(group.attrs['ordinate_dim']),
        ordinate_unit=str(group.attrs['ordinate_unit']) or None,
        comment=str(group.attrs['comment'])), group)


def save_sine_levels(levels: SineLevelSet, group: h5py.Group) -> None:
    """Write a sine level set into `group`, one subgroup per tone, each
    in the ordinary data layout, since the set only groups the levels."""
    _write_strings(group, 'tone_order',
                   [level.tone for level in levels.levels])
    if levels.cycles is not None:
        group.attrs['sine_cycles'] = float(levels.cycles)
    _write_label(levels, group)
    tones = group.create_group('tones')
    for k, level in enumerate(levels.levels):
        save_data(level, tones.create_group(str(k)))


def load_sine_levels(group: h5py.Group) -> SineLevelSet:
    """Read a sine level set written by `save_sine_levels`, each tone's
    level by `load_data`."""
    from ..core.sine import SineLevelSet

    return _read_label(SineLevelSet([load_data(group['tones'][str(k)])
                         for k in range(len(
                             _read_strings(group, 'tone_order')))],
                        cycles=(float(group.attrs['sine_cycles'])
                                if 'sine_cycles' in group.attrs else None)), group)


#: the most bytes of samples `save_streamed_history` asks for at once
STREAM_BLOCK_BYTES = 16 * 2**20

#: a block of samples: the ordinate's rows it fills (a slice, or row
#: numbers in increasing order), the first column, and the values,
#: those rows by as many columns as it holds
StreamBlock = tuple[slice | Sequence[int], int, np.ndarray]


class StreamedHistory:
    """A time history to be saved from blocks of samples, so it is never
    whole in memory.

    A converted run's streams can be larger than the memory of the
    machine converting them. `header` carries everything a time history
    saves but its samples (DOFs, units, roles, averaging, run identity,
    source), with an ordinate of no columns; `blocks()` yields the samples
    a block at a time (`StreamBlock`), and the abscissa is written from
    its first instant and rate. It saves as the `data` kind, and reads
    back as the `TimeHistory` it describes.

    Parameters
    ----------
    header : TimeHistory
        The history's fields, with as many records as the ordinate has
        rows and no samples.
    samples : int
        Columns of the ordinate.
    first : float
        The first instant, seconds.
    rate : float
        Samples per second.
    blocks : callable
        Called once, while saving; returns an iterable of `StreamBlock`
        that fills every row and column between them.
    dtype : numpy dtype, optional
        What the ordinate is stored as: float32 by default, the precision
        the control service records.
    """

    def __init__(self, header: Any, samples: int, first: float, rate: float,
                 blocks: Callable[[], Iterable[StreamBlock]],
                 dtype: Any = np.float32) -> None:
        self.header: Any = header
        self.samples: int = int(samples)
        self.first: float = float(first)
        self.rate: float = float(rate)
        self.blocks: Callable[[], Iterable[StreamBlock]] = blocks
        self.dtype: np.dtype = np.dtype(dtype)

    @property
    def stored_bytes(self) -> int:
        """What its samples and its time axis take in a file."""
        return self.samples * (8 + self.header.num_records * self.dtype.itemsize)


def save_streamed_history(history: StreamedHistory, group: h5py.Group) -> None:
    """Write a `StreamedHistory` into `group` in the layout `save_data`
    writes, the abscissa and ordinate filled block by block, so memory
    holds one block at a time. The arrays are written plainly
    (uncompressed, unchunked) whatever the save asks, so a large one is
    mapped when it is read (`_read_array`)."""
    records = history.header.num_records
    abscissa = group.create_dataset('abscissa', shape=(history.samples,),
                                    dtype=np.float64)
    step = max(1, STREAM_BLOCK_BYTES // 8)
    for start in range(0, history.samples, step):
        stop = min(history.samples, start + step)
        abscissa[start:stop] = (history.first
                                + np.arange(start, stop, dtype=np.float64) / history.rate)
    ordinate = group.create_dataset('ordinate', shape=(records, history.samples),
                                    dtype=history.dtype)
    for rows, column, values in history.blocks():
        values = np.asarray(values, dtype=history.dtype)
        where = rows if isinstance(rows, slice) else list(rows)
        ordinate[where, column:column + values.shape[1]] = values
    _save_data_fields(history.header, group)


def save_run_record(record: RunRecord, group: h5py.Group) -> None:
    """Write a `RunRecord` into `group`: its identity as attributes, each
    JSON member as one UTF-8 string dataset (they pass the 64 KiB an
    attribute holds), the log as JSON Lines, the law file's bytes
    verbatim, and the arrays of results no analysis class holds in
    numbered subgroups, since a result's name is free text."""
    import json

    import h5py

    group.attrs['test'] = record.test
    group.attrs['run_uid'] = record.run_uid
    group.attrs['run_id'] = record.run_id
    group.attrs['title'] = record.title
    group.attrs['complete'] = record.complete
    group.attrs['outcome'] = record.outcome
    if record.source is not None:
        group.attrs['source'] = record.source

    def text(name: str, value: str) -> None:
        group.create_dataset(name, data=value, dtype=h5py.string_dtype('utf-8'))

    for name in ('manifest', 'table', 'setup', 'streams', 'results', 'missing'):
        text(name, json.dumps(getattr(record, name)))
    text('log', ''.join(json.dumps(entry) + '\n' for entry in record.log))
    if record.end is not None:
        text('end', json.dumps(record.end))
    if record.law is not None:
        text('law', json.dumps(record.law))
    if record.law_file is not None:
        held = group.create_dataset(
            'law_file', data=np.frombuffer(record.law_file[1], dtype=np.uint8))
        held.attrs['name'] = record.law_file[0]
    if record.arrays:
        arrays = group.create_group('arrays')
        for k, (result, held_arrays) in enumerate(record.arrays.items()):
            sub = arrays.create_group(f'{k:04d}')
            sub.attrs['result'] = result
            for j, (name, values) in enumerate(held_arrays.items()):
                sub.create_dataset(f'{j:04d}', data=values).attrs['name'] = name


def load_run_record(group: h5py.Group) -> RunRecord:
    """Read a `RunRecord` written by `save_run_record`."""
    import json

    from ..core.run_record import RunRecord

    def text(name: str) -> Any:
        if name not in group:
            return None
        raw = group[name][()]
        return json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)

    raw = group['log'][()]
    lines = (raw.decode('utf-8') if isinstance(raw, bytes) else raw).splitlines()
    law_file = None
    if 'law_file' in group:
        law_file = (str(group['law_file'].attrs['name']),
                    group['law_file'][()].tobytes())
    arrays: dict[str, dict[str, np.ndarray]] = {}
    for key in sorted(group.get('arrays', {})):
        sub = group['arrays'][key]
        arrays[str(sub.attrs['result'])] = {
            str(sub[name].attrs['name']): sub[name][()] for name in sorted(sub)
            if name.isdecimal()}
    return RunRecord(text('manifest'), text('table'), text('setup'),
                     log=[json.loads(line) for line in lines if line],
                     end=text('end'), law=text('law'), law_file=law_file,
                     streams=text('streams'), results=text('results'),
                     arrays=arrays, missing=text('missing'))


def save_test_setup(setup: TestSetup, group: h5py.Group) -> None:
    """Write a `TestSetup` into `group`: its module, protocol, title and
    origin kind as attributes, and its configuration, channel table,
    origin and notes each as one UTF-8 string dataset, the first three
    as JSON; its reference's name as another, only where it has one."""
    import json

    import h5py

    group.attrs['module'] = setup.module
    group.attrs['protocol'] = setup.protocol
    group.attrs['title'] = setup.title
    group.attrs['origin_kind'] = setup.origin['kind']

    def text(name: str, value: str) -> None:
        group.create_dataset(name, data=value, dtype=h5py.string_dtype('utf-8'))

    text('config', json.dumps(setup.config))
    text('table', json.dumps(setup.table))
    text('origin', json.dumps(setup.origin))
    text('notes', setup.notes)
    if setup.reference_name:
        text('reference_name', setup.reference_name)


def load_test_setup(group: h5py.Group) -> TestSetup:
    """Read a `TestSetup` written by `save_test_setup`."""
    import json

    from ..core.test_setup import PROTOCOL, TestSetup

    def text(name: str) -> str | None:
        if name not in group:
            return None
        raw = group[name][()]
        return raw.decode('utf-8') if isinstance(raw, bytes) else str(raw)

    def attr(name: str, default: str) -> str:
        value = group.attrs.get(name, default)
        return value.decode('utf-8') if isinstance(value, bytes) else str(value)

    table, held_origin = text('table'), text('origin')
    return TestSetup(attr('module', ''), json.loads(text('config') or '{}'),
                     protocol=attr('protocol', PROTOCOL),
                     table=json.loads(table) if table else None, title=attr('title', ''),
                     notes=text('notes') or '',
                     origin=json.loads(held_origin) if held_origin else None,
                     reference_name=text('reference_name') or '')


def _text_in(group: h5py.Group, name: str) -> str:
    raw = group[name][()]
    if isinstance(raw, np.number):
        raise ValueError(  # noqa: TRY004 (as `_words_in`)
            f'{name.replace("_", " ")} of {_name_of(group)!r} is not text in the file: the file '
            'is damaged there. Open an earlier copy of it')
    return raw.decode('utf-8') if isinstance(raw, bytes) else str(raw)


def _json_in(group: h5py.Group, name: str) -> Any:
    """The JSON text a dataset holds, refused in words where a project could
    not hold it (`strict_json.parsed`)."""
    from .strict_json import parsed

    return parsed(_text_in(group, name), f'{name!r} of {_name_of(group)}')


#: what every kind of object that has them holds as text, or as a list of texts
_WORDS = ('kind', 'title', 'source', 'interpolation', 'comment', 'ordinate_dim', 'ordinate_unit',
          'data_class')


def _words_in(attrs: h5py.AttributeManager, name: str, of: str) -> None:
    """Refuse a file where an attribute that is words holds something else: read as its text, a
    number put there by damage would be taken for a name somebody gave."""
    said = attrs.get(name, '')
    try:
        whole = not isinstance(said.decode('utf-8') if isinstance(said, bytes) else said,
                               (int, float, np.number, np.bool_))
    except UnicodeDecodeError:
        whole = False
    if not whole:
        raise ValueError(
            f'{name.replace("_", " ")} of {of} is not text in the file: the file is '
            'damaged there. Open an earlier copy of it')


def _number_in(group: h5py.Group, name: str, least: float = -np.inf) -> float:
    """An attribute that is one finite number and no less than `least`, refused otherwise."""
    held = group.attrs[name]
    if not (isinstance(held, (int, float, np.number)) and np.isfinite(held) and held >= least):
        of = _name_of(group if 'name' in group.attrs else group.parent.parent)  # a tone's object
        raise ValueError(f'{name.replace("_", " ")} of {of!r} is not a number it can be: '
                         'the file is damaged there. Open an earlier copy of it')
    return float(held)


def _numbers_in(group: h5py.Group, name: str) -> np.ndarray:
    """A dataset of real numbers, refused where it holds anything else."""
    if group[name].dtype.kind not in 'biuf':
        raise ValueError(f'{name.replace("_", " ")} of {_name_of(group)!r} is not numbers in the '
                         'file: the file is damaged there. Open an earlier copy of it')
    return group[name][()]


def _name_of(group: h5py.Group) -> str:
    """What the object in `group` is called; refused where its name is damaged,
    since nothing else in the file could find it by another."""
    # only an object of a project is written with a name
    raw = group.attrs.get('name', None if group.name.startswith('/objects/') else '')
    try:
        said = (raw.decode('utf-8') if isinstance(raw, bytes)
                else raw if isinstance(raw, str) else None)
    except UnicodeDecodeError:
        said = None
    if said is None:
        place = group.name.rsplit('/', 1)[-1]
        place = str(int(place) + 1) if place.isdigit() else repr(place)
        raise ValueError(f'object {place} of the file has no name that can be read: the file is '
                         'damaged there. Open an earlier copy of it')
    return said


def save_environment(environment: Environment, group: h5py.Group) -> None:
    """Write an `Environment` into `group`: its title as an attribute, its
    notes, its events and issued specifications as JSON, each one
    UTF-8 string dataset, and what a component's environment rests on."""
    import h5py

    from ..core.canonical import canonical

    held = environment.as_dict()
    group.attrs['title'] = held['title']
    text = h5py.string_dtype('utf-8')
    group.create_dataset('notes', data=held['notes'], dtype=text)
    for name in ('events', 'specifications'):
        group.create_dataset(name, data=canonical(held[name]).decode('utf-8'), dtype=text)
    if 'rests_on' in held:
        group.create_dataset('rests_on', data=canonical(held['rests_on']).decode('utf-8'),
                             dtype=text)
    _save_brought(environment, group)


def load_environment(group: h5py.Group) -> Environment:
    """Read an `Environment` written by `save_environment`."""
    from ..core.environment import Environment

    title = group.attrs.get('title', '')
    return _with_brought(Environment.from_dict({
        'title': title.decode('utf-8') if isinstance(title, bytes) else str(title),
        'notes': _text_in(group, 'notes'),
        **{name: _json_in(group, name) for name in ('events', 'specifications', 'rests_on')
           if name != 'rests_on' or name in group}}), group)


def save_derivation(record: DerivationRecord, group: h5py.Group) -> None:
    """Write a `DerivationRecord` into `group`: its canonical JSON as one
    UTF-8 string dataset, the SHA-256 it was issued with as an attribute,
    and what its objects are called now, which its hash leaves out."""
    import h5py

    from ..core.canonical import canonical
    from ..core.derivation import SCHEMA

    text = h5py.string_dtype('utf-8')
    group.attrs['schema'] = SCHEMA
    if record.seal is not None:
        group.attrs['sha256'] = record.seal
    group.create_dataset('record', data=record.to_json(), dtype=text)
    group.create_dataset('aliases', data=canonical(record.aliases).decode('utf-8'), dtype=text)
    if record.event_names:
        group.create_dataset('event_names', data=canonical(record.event_names).decode('utf-8'),
                             dtype=text)
    _save_brought(record, group)


def load_derivation(group: h5py.Group) -> DerivationRecord:
    """Read a `DerivationRecord` written by `save_derivation`. One whose
    content no longer has the SHA-256 it was issued with opens and says so
    (`DerivationRecord.intact`)."""
    from ..core.derivation import DerivationRecord
    from .strict_json import TEXT, of_form

    # an issued record always has one, so a file that lost it does not read as issued intact
    seal = group.attrs.get('sha256', '')
    record = DerivationRecord.from_json(
        _text_in(group, 'record'), seal.decode('utf-8') if isinstance(seal, bytes) else seal)
    for name in ('aliases', 'event_names'):
        if name == 'aliases' or name in group:
            held = _json_in(group, name)
            of_form(held, {'*': TEXT}, (name,))
            setattr(record, name, held)
    return _with_brought(record, group)


def save_article_model(model: ArticleModel, group: h5py.Group) -> None:
    """Write an `ArticleModel` into `group`: its header and the ledger of its
    checks each as one UTF-8 JSON string dataset, and its arrays as the one
    block of bytes the header's hash covers. Where the object is read to be
    hashed (`as_saved`) only the header and the block are: a check, a later
    survey and who brought it in change nothing that was measured."""
    import h5py

    def text(name: str, value: Any) -> None:
        group.create_dataset(name, data=_json_text(value), dtype=h5py.string_dtype('utf-8'))

    text('header', model.header)
    _write_array(group, 'block', np.frombuffer(model.block, np.uint8))
    if _beside.get() is not None:
        return
    text('ledger', model.ledger)
    _save_brought(model, group)
    if model.imported_by is not None:
        text('imported_by', model.imported_by)
    if model.later_surveys:
        text('later_surveys', model.later_surveys)


def load_article_model(group: h5py.Group) -> ArticleModel:
    """Read an `ArticleModel` written by `save_article_model`. Nothing is
    checked here, so a project with a model that was altered still opens and
    says so where the model is read."""
    import json

    from ..core.article_model import ArticleModel
    from .strict_json import TEXT, of_form

    def held(name: str) -> Any:
        try:
            return json.loads(_text_in(group, name))
        except (json.JSONDecodeError, RecursionError):
            return _json_in(group, name)                 # refuses it, in words

    model = ArticleModel(held('header'), group['block'][()].tobytes(),
                         held('ledger') if 'ledger' in group else None)
    if 'imported_by' in group:
        model.imported_by = held('imported_by')
        of_form(model.imported_by, {'by': TEXT}, ('imported_by',))
    if 'later_surveys' in group:
        model.later_surveys = held('later_surveys') or []
    return _with_brought(model, group)


def _save_brought(obj: Any, group: h5py.Group) -> None:
    """Write how an object came by import (`core.brought_in`), but not where it is read to be
    hashed: it is not part of what the object says."""
    import h5py

    if obj.brought is not None and _beside.get() is None:
        group.create_dataset('brought', data=_json_text(obj.brought),
                             dtype=h5py.string_dtype('utf-8'))


def _with_brought(obj: Any, group: h5py.Group) -> Any:
    from .strict_json import COUNT, TEXT, Maybe, of_form

    if 'brought' in group:
        held = _json_in(group, 'brought')
        of_form(held, {'by': {'by': TEXT}, 'at': TEXT, 'file': TEXT, 'first': Maybe(COUNT),
                       'confirmed': Maybe({'by': TEXT, 'at': TEXT, 'sha256': TEXT})}, ('brought',))
        obj.brought = held
    return obj


def _json_text(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':'))


def save_plain(obj: TailoringPolicy | TestSeries | Component | Region | ComponentMap,
               group: h5py.Group) -> None:
    """Write a `TailoringPolicy`, a `TestSeries`, a `Component` or a `Region`
    into `group`, or what a `ComponentMap` says beside its matrices: one JSON text."""
    import h5py

    group.create_dataset('held', data=_json_text(obj.as_dict()), dtype=h5py.string_dtype('utf-8'))
    _save_brought(obj, group)


def load_tailoring_policy(group: h5py.Group) -> TailoringPolicy:
    """Read a `TailoringPolicy` written by `save_plain`."""
    from ..core.tailoring import TailoringPolicy

    return _with_brought(TailoringPolicy.from_dict(_json_in(group, 'held')), group)


def load_test_series(group: h5py.Group) -> TestSeries:
    """Read a `TestSeries` written by `save_plain`."""
    from ..core.test_series import TestSeries

    return _with_brought(TestSeries.from_dict(_json_in(group, 'held')), group)


def load_component(group: h5py.Group) -> Component:
    """Read a `Component` written by `save_plain`."""
    from ..core.component import Component

    return _with_brought(Component.from_dict(_json_in(group, 'held')), group)


def load_region(group: h5py.Group) -> Region:
    """Read a `Region` written by `save_plain`."""
    from ..core.component import Region

    return _with_brought(Region.from_dict(_json_in(group, 'held')), group)


def save_component_map(made: ComponentMap, group: h5py.Group) -> None:
    """Write a `ComponentMap` into `group`: what it says as one JSON text, and
    each band's matrix, with what it holds beside it, as a numeric dataset
    under the name the text gives it."""
    save_plain(made, group)
    for name, matrix in made.arrays().items():
        _write_array(group, name, matrix)


def load_component_map(group: h5py.Group) -> ComponentMap:
    """Read a `ComponentMap` written by `save_component_map`."""
    from ..core.component_map import ARRAYS, ComponentMap

    held = _json_in(group, 'held')
    arrays = {name: _read_array(group[name]) for name in group if name.startswith(ARRAYS)}
    return _with_brought(ComponentMap.from_dict(held, arrays), group)


def load_scan(group: h5py.Group) -> Geometry:
    """Read a `scan/` group as a geometry. Schema 5 stored measured points
    as an object of their own for a few days in November 2026; they are a
    geometry now (`io.point_files.points_geometry`), and a file that holds
    the old group opens as one. Nothing writes the group."""
    from .point_files import points_geometry

    unit = group.attrs.get('length_unit', '')
    unit = unit.decode('utf-8') if isinstance(unit, bytes) else str(unit)
    geometry = points_geometry(
        group['points'][()].T,
        features=_read_strings(group, 'features') if 'features' in group else None,
        feature_of=group['feature_of'][()] if 'feature_of' in group else None)
    # the points were stored in meters once a unit was declared
    geometry.length_unit = unit or None
    return geometry


def _savers():
    from ..core.article_model import ArticleModel
    from ..core.channel_table import ChannelTable
    from ..core.component import Component, Region
    from ..core.component_map import ComponentMap
    from ..core.data import DataArray, TimeComparison
    from ..core.derivation import DerivationRecord
    from ..core.element_shapes import ElementShapeSet
    from ..core.element_stress import ElementStress, StressComparison
    from ..core.environment import Environment
    from ..core.geometry import Geometry
    from ..core.matches import MatchedModes
    from ..core.photos import Photos
    from ..core.prediction import Predictions
    from ..core.report import Report
    from ..core.run_log_extract import RunLogExtract
    from ..core.run_record import RunRecord
    from ..core.shapes import ShapeSet
    from ..core.sine import SineLevelSet, SineSweepSpecification
    from ..core.tailoring import TailoringPolicy
    from ..core.test_series import TestSeries
    from ..core.test_setup import TestSetup

    return [(Geometry, 'geometry', save_geometry),
            (StreamedHistory, 'data', save_streamed_history),
            (RunRecord, 'run_record', save_run_record),
            (TestSetup, 'test_setup', save_test_setup),
            (Environment, 'environment', save_environment),
            (DerivationRecord, 'derivation', save_derivation),
            (ArticleModel, 'article_model', save_article_model),
            (TailoringPolicy, 'tailoring_policy', save_plain),
            (TestSeries, 'test_series', save_plain),
            (Component, 'component', save_plain),
            (Region, 'region', save_plain),
            (ComponentMap, 'component_map', save_component_map),
            (SineSweepSpecification, 'sine_specification',
             save_sine_specification),
            (SineLevelSet, 'sine_levels', save_sine_levels),
            (TimeComparison, 'time_comparison', save_data),
            (DataArray, 'data', save_data),
            (ShapeSet, 'shapes', save_shapes),
            (ElementShapeSet, 'element_shapes', save_element_shapes),
            (ElementStress, 'element_stress', save_element_stress),
            (StressComparison, 'stress_comparison', save_stress_comparison),
            (Report, 'report', save_report),
            (Photos, 'photos', save_photos),
            (MatchedModes, 'matches', save_matches),
            (ChannelTable, 'channel_table', save_channel_table),
            (Predictions, 'predictions', save_predictions),
            (RunLogExtract, 'run_log_extract', save_run_log_extract)]


_LOADERS = {'geometry': load_geometry,
            'sine_specification': load_sine_specification,
            'sine_levels': load_sine_levels,
            'data': load_data,
            'time_comparison': load_data,
            'shapes': load_shapes,
            'element_shapes': load_element_shapes,
            'element_stress': load_element_stress,
            'stress_comparison': load_stress_comparison,
            'report': load_report,
            'photos': load_photos,
            'scan': load_scan,
            'matches': load_matches,
            'channel_table': load_channel_table,
            'predictions': load_predictions,
            'run_log_extract': load_run_log_extract,
            'run_record': load_run_record,
            'test_setup': load_test_setup,
            'environment': load_environment,
            'derivation': load_derivation,
            'article_model': load_article_model,
            'tailoring_policy': load_tailoring_policy,
            'test_series': load_test_series,
            'component': load_component,
            'region': load_region,
            'component_map': load_component_map}


def _loader(kind: str, name: str, path: str) -> Callable[[h5py.Group], Any]:
    """The loader of objects of `kind`. A kind this build does not know
    was added by a newer Hertzforge, so it is refused saying so, by the
    object's name, rather than half loading the project."""
    loader = _LOADERS.get(kind)
    if loader is None:
        raise ValueError(
            f'{path or "The file"}: the object {name!r} is of kind {kind!r}, '
            'which this build does not read: it was written by a newer '
            'Hertzforge. Update Hertzforge to open it.')
    return loader


def _has_measured_points(obj: Any) -> bool:
    from ..core.geometry import MEASURED_POINT, Geometry

    return isinstance(obj, Geometry) and bool(np.any(obj.elem_type == MEASURED_POINT))


def schema_for(kinds: Iterable[str], references: bool = False,
               measured_points: bool = False) -> int:
    """The schema a file holding objects of `kinds` is stamped with: the
    earliest that holds everything in it.

    Parameters
    ----------
    kinds : iterable of str
        The kinds of the objects in the file, held or referred to.
    references : bool, optional
        Whether any object is held by reference to another file.
    measured_points : bool, optional
        Whether any geometry in the file holds measured points.

    Returns
    -------
    int
        `COMPONENT_SCHEMA` when any is a component, a region or a map to
        a component, otherwise
        `ELEMENT_STRESS_SCHEMA` when any is an element stress or a comparison
        of two, otherwise `ENVIRONMENT_SCHEMA` when any is an environment, a
        derivation record, a tailoring policy or a test series, otherwise
        `ARTICLE_MODEL_SCHEMA` when any is an article model, otherwise
        `STRAIN_SHAPES_SCHEMA` when any is an element shape set, otherwise
        `TIME_COMPARISON_SCHEMA` when any is a time comparison,
        otherwise `MEASURED_POINT_SCHEMA` when a geometry holds measured points,
        otherwise `TEST_SETUP_SCHEMA` when any is a test setup, otherwise
        `RUN_RECORD_SCHEMA` when any is a run record, otherwise
        `REFERENCE_SCHEMA` for a file with references, otherwise
        `BASE_SCHEMA`.
    """
    kinds = set(kinds)
    if kinds & {'component', 'region', 'component_map'}:
        return COMPONENT_SCHEMA
    if kinds & {'element_stress', 'stress_comparison'}:
        return ELEMENT_STRESS_SCHEMA
    if kinds & {'environment', 'derivation', 'tailoring_policy', 'test_series'}:
        return ENVIRONMENT_SCHEMA
    if 'article_model' in kinds:
        return ARTICLE_MODEL_SCHEMA
    if 'element_shapes' in kinds:
        return STRAIN_SHAPES_SCHEMA
    if 'time_comparison' in kinds:
        return TIME_COMPARISON_SCHEMA
    if measured_points:
        return MEASURED_POINT_SCHEMA
    if 'test_setup' in kinds:
        return TEST_SETUP_SCHEMA
    if 'run_record' in kinds:
        return RUN_RECORD_SCHEMA
    return REFERENCE_SCHEMA if references else BASE_SCHEMA


#: the root groups of the single-table files `io.tables` writes that hold
#: no object a project holds, by what each holds
TABLE_FILES = {'breakpoint_table': 'a breakpoint table'}


def _saver_for(obj):
    for cls, group_name, saver in _savers():
        if isinstance(obj, cls):
            return group_name, saver
    raise TypeError(f"Don't know how to save {type(obj).__name__}")


def hforge_path(path: str | os.PathLike) -> str:
    """`path` with `.hforge` added when it does not end in it, in capitals or
    not. A `.vdyn` path is refused: `.vdyn` files are opened, never written."""
    path = str(path)
    if path.lower().endswith('.vdyn'):
        raise ValueError(
            f'{path}: Hertzforge saves .hforge files. A .vdyn file opens, '
            'and saving it again writes .hforge.')
    return path if path.lower().endswith(SUFFIX) else path + SUFFIX


def save(obj: Any, path: str | os.PathLike, compress: bool = False) -> None:
    """Save one Hertzforge object to a .hforge (HDF5) file.

    Raises TypeError for an object of a kind the format does not hold,
    and ValueError for a `.vdyn` path.

    Parameters
    ----------
    obj : object
        The object to save.
    path : str or os.PathLike
        Where; `.hforge` is added when the suffix is not there.
    compress : bool, optional
        Write the large arrays with gzip (`compressed`), for archiving.

    Returns
    -------
    None
    """
    import h5py

    with (_replaced(hforge_path(path)) as partial,
          h5py.File(partial, 'w') as f, compressed(compress)):
        save_into(obj, f)


def save_into(obj: Any, f: h5py.File) -> None:
    """Write one object into an open, empty HDF5 file.

    This is `save` without opening the file, so that other formats
    (`io.matlab`, `io.escdf_objects`) can write the same layout into
    memory and store it inside their own files.
    """
    group_name, saver = _saver_for(obj)
    f.attrs[STAMP] = schema_for([group_name], measured_points=_has_measured_points(obj))
    saver(obj, f.create_group(group_name))


def fingerprint(obj: Any) -> str:
    """A digest of everything saving `obj` would write, with each mapped
    array named by where it is mapped rather than read.

    Two fingerprints of one object differ when anything a save would
    write has changed: a unit, a name, a value in memory, or an array
    replaced by another. A project compares them to tell an object it
    holds by reference that is still the one in the other file from one
    edited since, which a reference would lose. A mapped array costs
    nothing here, so a run of any size is fingerprinted in the time its
    small fields take. Within one session only: the mapping's address
    is part of the name.

    What it cannot see is a value changed inside a mapped array in
    place, since the array is named, not read. The core never does that
    without also changing a unit or a name (`DataArray.define_units`
    rescales in place and records the unit); a script that writes into
    a referenced run's samples should copy the array first.
    """
    import h5py

    group_name, saver = _saver_for(obj)
    token = _fingerprinting.set(True)
    try:
        with h5py.File(f'fingerprint-{uuid.uuid4().hex}', 'w', driver='core',
                       backing_store=False) as f:
            saver(obj, f.create_group(group_name))
            return _tree_digest(f)
    finally:
        _fingerprinting.reset(token)


@contextlib.contextmanager
def as_saved(obj: Any) -> Iterator[
        tuple[h5py.File, dict[str, np.ndarray | StoredRows]]]:
    """`obj` as saving would write it: an HDF5 file in memory, and beside it
    the large arrays by their place in the file, which hold no values in the
    file itself, so reading a large object does not copy it."""
    import h5py

    beside: dict[str, np.ndarray | StoredRows] = {}
    # a name of its own: HDF5 opens no two files of one name at once, and two threads may read
    # the same object
    with h5py.File(f'as-saved-{uuid.uuid4().hex}', 'w', driver='core', backing_store=False) as f:
        token = _beside.set(beside)
        try:
            save_into(obj, f)
        finally:
            _beside.reset(token)
        yield f, beside


def blocks(array: np.ndarray | StoredRows, most: int = HASH_BYTES) -> Iterator[np.ndarray]:
    """An array's values in order, as contiguous pieces of at most `most`
    bytes, so none of it is copied whole."""
    if isinstance(array, StoredRows):
        # cut where the array of doubles it stands for would be
        channels, count = array.shape
        together = channels if array.nbytes <= most else most // (8 * count)
        for at in range(0, channels, max(together, 1)):
            if together:
                yield np.stack([array.read(k) for k in range(channels)[at:at + together]])
            else:
                for first, stop in pieces(count, most // 8):
                    yield array.read(at, first, stop)
    elif array.nbytes <= most or array.ndim == 0:
        yield np.ascontiguousarray(array)
    elif array.ndim == 1 or array[0].nbytes <= most:
        rows = max(1, most // array[0].nbytes)
        for at in range(0, len(array), rows):
            yield np.ascontiguousarray(array[at:at + rows])
    else:
        for row in array:
            yield from blocks(row, most)


#: from what size `_scalar_text` writes a number with an exponent: 10 to the digits its kind
#: holds, as numpy 2 does
_POSITIONAL_BELOW = {'float16': 1e3, 'float32': 1e6, 'float64': 1e16}


def _scalar_text(value: Any) -> str:
    """What `repr` gives for a scalar under numpy 2, written here so that a
    digest does not follow a numpy version or its print options."""
    if isinstance(value, np.bool_):
        return f'np.{bool(value)}_'
    if isinstance(value, np.str_):
        return f'np.str_({str(value)!r})'
    if isinstance(value, np.bytes_):
        return f'np.bytes_({bytes(value)!r})'
    if isinstance(value, np.integer):
        return f'np.{value.dtype.name}({int(value)})'
    if isinstance(value, np.floating) and value.dtype.name in ('float16', 'float32', 'float64'):
        size = abs(value)
        if not np.isfinite(value):
            said = str(float(value))
        elif size == 0 or 1e-4 <= float(size) < _POSITIONAL_BELOW[value.dtype.name]:
            said = np.format_float_positional(value, unique=True, trim='0')
        else:
            said = np.format_float_scientific(value, unique=True, trim='-', exp_digits=2)
        return f'np.{value.dtype.name}({said})'
    if isinstance(value, np.generic):       # rare in a file: its kind and its bytes
        return f'{value.dtype.str}:{value.tobytes().hex()}'
    return repr(value)


def _tree_digest(f: h5py.File,
                 beside: Mapping[str, np.ndarray | StoredRows] | None = None) -> str:
    """The SHA-256 of everything in the file, in a fixed order, the values
    of the arrays kept `beside` it (`as_saved`) read from there."""
    import h5py

    hasher = hashlib.sha256()

    def add(value: Any) -> None:
        if isinstance(value, np.ndarray | StoredRows) and value.dtype.kind != 'O':
            hasher.update(value.dtype.str.encode())
            hasher.update(repr(tuple(int(n) for n in value.shape)).encode())
            for block in blocks(value):
                hasher.update(block.reshape(-1).view(np.uint8) if block.size else b'')
        elif isinstance(value, np.ndarray):
            hasher.update(repr(value.tolist()).encode())
        else:
            hasher.update(_scalar_text(value).encode())

    names: list[str] = []
    f.visit(names.append)
    for name in ['', *sorted(names)]:
        item = f[name] if name else f
        hasher.update(f'\0{name}\0'.encode())
        for key in sorted(item.attrs):
            hasher.update(f'@{key}='.encode())
            add(item.attrs[key])
        if isinstance(item, h5py.Dataset):
            add(beside[name] if beside and name in beside else item[()])
    return hasher.hexdigest()


def object_sizes(path: str | os.PathLike) -> dict[str, tuple[str, int]]:
    """{object name: (kind, bytes stored)} for the objects in a
    `.hforge` file, with '' as the name of a file's single object. An
    object the file itself holds by reference stores nothing."""
    import h5py

    def stored(group: h5py.Group) -> int:
        sizes: list[int] = []
        group.visititems(lambda _name, item: sizes.append(
            item.id.get_storage_size()) if isinstance(item, h5py.Dataset)
            else None)
        return sum(sizes)

    with open_hdf5(path) as f:
        if 'objects' in f:
            return {group.attrs['name']: (group.attrs['kind'], stored(group))
                    for group in f['objects'].values()}
        kind = next((kind for kind in _LOADERS if kind in f), None)
        return {} if kind is None else {'': (kind, stored(f[kind]))}


def _tests_in(f: h5py.File) -> list[dict[str, Any]] | None:
    """The project's tests as the file keeps them, None for a file saved before it did."""
    if 'tests' not in f:
        return None
    import json

    raw = f['tests'][()]
    return json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)


#: the attribute that marks a file a run folder was converted to, and nobody saved since
CONVERTED_FROM = 'converted_from'


def run_file_says(path: str | os.PathLike) -> tuple[str | None, dict[str, bool]]:
    """What a run's project file says without an object loaded: the state of the folder it was
    converted from, None for one a person saved since or an earlier build converted, and the
    `run_uid` of each run it holds with whether that run had ended."""
    with open_hdf5(path) as f:
        # listed whole first: h5py's lock is held while its values are gone through, and an error
        # on the way would keep it as long as the error is kept
        mark = f.attrs.get(CONVERTED_FROM)
        held = [group.attrs for group in list(f.get('objects', {}).values())
                if group.attrs.get('kind') == 'run_record']
        return None if mark is None else str(mark), {
            str(each.get('run_uid', '')): bool(each.get('complete')) for each in held}


#: how many objects `glance` goes through to count the runs among them. A file of more says its
#: counts itself (`COUNTS`), since each object asked costs near a millisecond
MOST_GLANCED = 200
#: the attribute with those counts
COUNTS = 'counts'


def glance(path: str | os.PathLike) -> dict[str, Any]:
    """What a project file says it is, with no object loaded: its `title`
    and how many `runs` (run records) and `tests` it holds. `tests` is None
    for a file that keeps none, and all are None for one that holds a
    single object, or is of another format, which would have to be read to
    say. `id` is the project's own, None where the file has none. `runs` is None too for a file of many objects that an earlier build
    saved, which does not say how many are runs.

    Raises
    ------
    ValueError
        For a damaged file, one written by a newer Hertzforge, or one that
        Hertzforge did not write.
    """
    import json

    import h5py

    out: dict[str, Any] = {'title': None, 'id': None, 'runs': None, 'tests': None}
    if not h5py.is_hdf5(path):
        if str(path).lower().endswith(SUFFIX):
            raise ValueError(f'it is not a Hertzforge file, though its name ends in {SUFFIX}')
        return out
    with open_hdf5(path) as f:
        if 'objects' not in f or 'test_name' not in f.attrs:
            if str(path).lower().endswith(SUFFIX) and not any(kind in f for kind in _LOADERS):
                raise ValueError('it holds nothing Hertzforge wrote')
            return out
        if int(f.attrs.get(STAMP, 0)) > SCHEMA_VERSION:
            raise ValueError(f'it was written by a newer Hertzforge (schema '
                             f'{int(f.attrs[STAMP])}; this build reads up to {SCHEMA_VERSION})')
        out['title'] = str(f.attrs['test_name'])
        if 'details' in f:
            out['id'] = project_details.id_in(json.loads(f['details'].asstr()[()]))
        if COUNTS in f.attrs:
            return {**out, **json.loads(f.attrs[COUNTS])}
        tests = _tests_in(f)
        out['tests'] = None if tests is None else len(tests)
        if len(f['objects']) <= MOST_GLANCED:
            out['runs'] = sum(str(group.attrs['kind']) == 'run_record'
                              for group in list(f['objects'].values()))
        return out


def _write_reference(group: h5py.Group, reference: Reference,
                     folder: str) -> None:
    """An object held by reference: where the file is, relative to the
    project's folder and in full, the object's name in it, and the
    file's size, SHA-256 and modification time when it was referenced."""
    try:
        relative = os.path.relpath(reference.path, folder) if folder else ''
    except ValueError:
        # another drive, on Windows: there is no relative path
        relative = ''
    group.attrs['reference_path'] = (relative.replace(os.sep, '/')
                                     or reference.path)
    group.attrs['reference_absolute'] = reference.path
    group.attrs['reference_object'] = reference.object
    group.attrs['reference_size'] = int(reference.size)
    group.attrs['reference_sha256'] = reference.sha256
    group.attrs['reference_modified_ns'] = int(reference.modified_ns)


def _follow(group: h5py.Group, folder: str, depth: int = 0
            ) -> tuple[Any, Reference]:
    """The object a reference group names, and its reference as found.

    The file is looked for by the path relative to `folder` (the
    project's), then at its absolute path, then by its name in `folder`.
    A file with the size and modification time recorded is taken as
    the one referenced; one with another time is hashed, and taken when
    the SHA-256 matches, since a copied or moved file keeps its bytes.
    When no candidate is the file, the object is None and the reference
    says why (`NOT_FOUND`, `CHANGED`)."""

    from ..core.data_index import CHANGED, NOT_FOUND, Reference, digest, file_state

    attrs = group.attrs
    relative = str(attrs['reference_path'])
    absolute = str(attrs['reference_absolute'])
    expected = Reference(
        os.path.join(folder, *relative.split('/'))
        if folder and not os.path.isabs(relative) else absolute,
        str(attrs['reference_object']), str(attrs['kind']),
        int(attrs['reference_size']), str(attrs['reference_sha256']),
        int(attrs['reference_modified_ns']))
    candidates = [expected.path, absolute]
    if folder:
        candidates.append(os.path.join(folder, relative.split('/')[-1]))
    found = False
    for where in dict.fromkeys(os.path.abspath(c) for c in candidates):
        if not os.path.isfile(where):
            continue
        found = True
        size, modified = file_state(where)
        if size != expected.size:
            continue
        if (modified != expected.modified_ns
                and digest(where)[1] != expected.sha256):
            continue
        with open_hdf5(where) as f:
            if expected.object:
                target = next((g for g in f.get('objects', {}).values()
                               if g.attrs['name'] == expected.object), None)
            else:
                target = f.get(expected.kind)
            if target is None:
                continue
            if 'reference_sha256' in target.attrs:
                if depth >= REFERENCE_DEPTH:
                    continue
                return _follow(target, os.path.dirname(where), depth + 1)
            reference = Reference(where, expected.object, expected.kind,
                                  size, expected.sha256, modified)
            return _loader(expected.kind, expected.object, where)(target), reference
    reason = CHANGED if found else NOT_FOUND
    return None, Reference(expected.path, expected.object, expected.kind,
                           expected.size, expected.sha256,
                           expected.modified_ns, reason)


# A whole test read back from one file is a Project: {name: object} in
# saved order, plus what the test carried — its name, active geometry,
# type and links. The alias stays because a saved test is exactly what
# `Project` means, and callers testing `isinstance(x, TestContents)`
# are asking "is this a project, not a foreign reader's dict?"
TestContents = Project


def save_test(path: str | os.PathLike, name: str,
              objects: Mapping[str, Any],
              active_geometry: str | None = None,
              project_type: str | None = None,
              object_groups: Sequence[Mapping[str, Any]] | None = None,
              provenance: Mapping[str, Any] | None = None,
              data_index: Sequence[Mapping[str, Any]] | None = None,
              compress: bool = False,
              projections: Sequence[Mapping[str, Any]] | None = None,
              references: Mapping[str, Reference] | None = None,
              before: Callable[[str], None] | None = None,
              display_units: str | None = None,
              made_from: Mapping[str, Any] | None = None,
              details: Mapping[str, Any] | None = None,
              tests: Sequence[Mapping[str, Any]] | None = None,
              converted_from: str | None = None) -> None:
    """Save a whole test, every named object, to one .hforge file.

    Objects go in numbered groups with the name as an attribute, so a
    name may contain anything h5py would read as a path. `objects` maps
    each name to its object, in order. `object_groups` is the object
    groups, each a mapping with its `members` (object names);
    `provenance` records how each derived object was computed. Both are
    stored as JSON. `data_index` is the project's data index, its
    entries as plain values (`DataIndex.records`), stored as JSON in a
    `data_index` dataset at the root when there are any. `.hforge` is
    added to `path` when it is not there, and a `.vdyn` path raises
    ValueError. `compress` writes the large arrays with gzip
    (`compressed`), for archiving.

    `references` are the objects written as references to other files
    rather than copied, by name (`Reference`): a name in `objects` is
    written as its reference in its place, and any other is written
    after the objects, as a reference kept for an object that is not
    loaded. A file with any reference is stamped schema 2, and one
    without, schema 1. `before` is called with the finished file just before
    it takes the place of the old one, and stops that by raising
    (`io.atomic.replacing`). `display_units` names the unit system the project
    was shown in when it was saved, to show it in again. `details` is what
    the project says of its article and its operator (`Project.details`),
    and `tests` its tests, each with its runs (`Project.tests`).
    `converted_from` marks a file a run folder was converted to with the
    folder's state then.
    """
    import h5py

    with (_replaced(hforge_path(path), before) as partial,
          h5py.File(partial, 'w') as f, compressed(compress)):
        save_test_into(f, name, objects, active_geometry, project_type,
                       object_groups, provenance, data_index, references, projections,
                       display_units, made_from, details, tests)
        if converted_from:
            # what of a run folder the file was converted from (`run_folder.state`). No save of a
            # project writes it, so a file that has it holds what the conversion wrote
            f.attrs[CONVERTED_FROM] = converted_from


def save_test_into(f: h5py.File, name: str, objects: Mapping[str, Any],
                   active_geometry: str | None = None,
                   project_type: str | None = None,
                   object_groups: Sequence[Mapping[str, Any]] | None = None,
                   provenance: Mapping[str, Any] | None = None,
                   data_index: Sequence[Mapping[str, Any]] | None = None,
                   references: Mapping[str, Reference] | None = None,
                   projections: Sequence[Mapping[str, Any]] | None = None,
                   display_units: str | None = None,
                   made_from: Mapping[str, Any] | None = None,
                   details: Mapping[str, Any] | None = None,
                   tests: Sequence[Mapping[str, Any]] | None = None) -> None:
    """`save_test` into an open, empty HDF5 file (see `save_into`).
    References are written relative to the folder the file is in."""
    references = dict(references or {})
    f.attrs[STAMP] = schema_for(
        [*(_saver_for(obj)[0] for name, obj in objects.items() if name not in references),
         *(reference.kind for reference in references.values())],
        bool(references),
        any(_has_measured_points(obj) for name, obj in objects.items()
            if name not in references))
    f.attrs['test_name'] = name
    f.attrs['active_geometry'] = active_geometry or ''
    f.attrs['project_type'] = project_type or ''
    import json
    f.attrs['object_groups'] = json.dumps(object_groups or [])
    # how each derived object was computed, for the staleness
    # badges — settings fingerprints, so they survive the file
    f.attrs['provenance'] = json.dumps(provenance or {})
    if projections:
        # how each pair of shape sets on two geometries is projected when compared, set by
        # Project; written only when one is set, so a project with none is stored as it
        # always was
        f.attrs['projections'] = json.dumps(list(projections))
    if display_units:
        # written only when known, as the projections are; the values are SI whatever it says
        f.attrs['display_units'] = display_units
    if data_index:
        # the files the project rests on, by name, size and SHA-256. A
        # dataset, not an attribute: an attached settings list rides in
        # it, and an HDF5 attribute holds 64 KiB at most. Written only
        # when there is one, so a project with none is stored as it
        # always was; a reader that predates it opens the file and
        # leaves the dataset alone
        import h5py

        f.create_dataset('data_index', data=json.dumps(list(data_index)),
                         dtype=h5py.string_dtype('utf-8'))
    if made_from:
        # what each object outside a derivation was made from, by which it is stale when that is.
        # Written only when there is one, as the data index is
        import h5py

        f.create_dataset('made_from', data=json.dumps(dict(made_from)),
                         dtype=h5py.string_dtype('utf-8'))
    if details:
        # what the project says of its article and its operator, written only when it says
        # something. A dataset, since the notes have no limit and an attribute has
        import h5py

        f.create_dataset('details', data=json.dumps(dict(details)),
                         dtype=h5py.string_dtype('utf-8'))
    if tests:
        # the project's tests by the names of their objects, written only when there is one
        import h5py

        f.create_dataset('tests', data=json.dumps(list(tests)),
                         dtype=h5py.string_dtype('utf-8'))
    container = f.create_group('objects')
    folder = (os.path.dirname(os.path.abspath(f.filename))
              if f.driver != 'core' else '')
    names = [*objects, *(name for name in references if name not in objects)]
    if len(names) > MOST_GLANCED:
        # what a list of recent files says of it, which would take seconds to count
        f.attrs[COUNTS] = json.dumps({
            'runs': sum((references[each].kind if each in references
                         else _saver_for(objects[each])[0]) == 'run_record' for each in names),
            'tests': len(tests) if tests else None})
    for i, obj_name in enumerate(names):
        group = container.create_group(f'{i:04d}')
        group.attrs['name'] = obj_name
        if obj_name in references:
            group.attrs['kind'] = references[obj_name].kind
            _write_reference(group, references[obj_name], folder)
            continue
        kind, saver = _saver_for(objects[obj_name])
        group.attrs['kind'] = kind
        saver(objects[obj_name], group)


def _group_histories_by_origin(project: Project, order: list[str]) -> None:
    """Put a `.vdyn` project's time histories in the groups Hertzforge makes
    for them: one per imported file, named for the file, one per Filter
    batch and one for the rescaled copies, each named as `Project`'s own
    batches are, and one for the histories with no recorded origin.

    A `.vdyn` kept two things apart that a `.hforge` keeps as one. Its links
    joined each filtered copy to its source, a pair at a time, and its tree
    sorted the histories into sets by where they came from, read when it was
    drawn from the data index and each object's provenance. Read as they
    were, the links made a folder of every pair. The pair links are dropped
    here and the sets of two or more become the groups. A history in a group
    with a role (the Basis) stays in it, and so does one alone in its set. A
    link that still holds two objects once its histories have gone (a
    geometry and a time comparison) is kept.
    `order` is the objects' order in the file, which each group keeps.
    """
    from ..core.data import TimeHistory

    held = {name for group in project.object_groups if group['role']
            for name in group['members']}
    present = set(project.names)
    histories = [name for name in order if name in present and name not in held
                 and isinstance(project[name], TimeHistory)]
    if len(histories) < 2:
        return
    imported = {name: entry.name for entry in project.data_index
                if entry.source == 'import' for name in entry.objects}

    def origin(name: str) -> tuple[str, Any]:
        recipe = project.provenance.get(name) or {}
        verb = recipe.get('verb')
        if verb == 'filter_data':
            return 'Filtered', (recipe.get('params') or {}).get('tree_batch')
        if verb in ('scale_time_histories', 'rescale'):
            return 'Rescaled', None
        return '', imported.get(name)

    batches: dict[tuple[str, Any], list[str]] = {}
    for name in histories:
        batches.setdefault(origin(name), []).append(name)
    # A history alone in its set stays in its link: there is no group to move it to.
    batches = {key: names for key, names in batches.items() if len(names) >= 2}
    moved = {name for names in batches.values() for name in names}
    kept = [group if group['role'] else
            {**group, 'members': [m for m in group['members'] if m not in moved]}
            for group in project.object_groups]
    project.object_groups = [group for group in kept if len(group['members']) >= 2]
    # Files first, so a batch made from one file's histories is named for it.
    for (word, which), names in sorted(batches.items(), key=lambda kv: kv[0][0] != ''):
        if word:
            sources = [(project.provenance.get(name) or {}).get('source') for name in names]
            title = project._batch_group_name(
                [source for source in sources if source in present], word)
        else:
            title = which or ''
        project.object_groups.append({'members': names, 'role': None, 'name': title})


def load(path: str | os.PathLike,
         progress: Callable[[int, int], None] | None = None) -> Any:
    """Load a .hforge or .vdyn file: the object it holds, or a whole test.

    The stamp inside the file decides how it is read, not the suffix.

    For a whole test, `progress` is called as (objects loaded, objects
    in the file), once at the start with 0 and once per object, because
    a large project can take minutes to load and only the reader knows
    how far along it is. For a single-object file it is not called,
    since loading one object is a single step.

    Parameters
    ----------
    path : str or os.PathLike
        The `.hforge` or `.vdyn` file.
    progress : callable, optional
        Called as ``progress(loaded, total)``, once up front and once per
        object.

    Returns
    -------
    object
        The object the file holds, or a `Project` for a whole test.

    Raises
    ------
    ValueError
        When the file has neither the `.hforge` nor the `.vdyn` stamp, was
        written with a newer schema,
        or holds nothing this reader recognizes.
    """
    with (reading(path, 'older project file (.vdyn)' if str(path).lower().endswith('.vdyn')
                  else 'Hertzforge file (.hforge)'), open_hdf5(path) as f):
        return load_from(f, progress, str(path))


def load_from(f: h5py.File, progress: Callable[[int, int], None] | None = None,
              path: str = '') -> Any:
    """`load` from an open HDF5 file (see `save_into`). `path` names the
    file in error messages."""
    from ..core.data_index import NOT_FOUND

    # A newer stamp means a newer Hertzforge wrote fields this
    # reader has no idea exist, and half-loading someone's project
    # quietly is worse than telling them to update. A missing stamp
    # means the file is not ours at all — every writer stamps.
    if STAMP in f.attrs:
        written, newest, writer = int(f.attrs[STAMP]), SCHEMA_VERSION, 'Hertzforge'
    elif VDYN_STAMP in f.attrs:
        written, newest, writer = (int(f.attrs[VDYN_STAMP]), VDYN_SCHEMA,
                                   'version of the .vdyn format')
    else:
        raise ValueError(f'{path} is not a .hforge or .vdyn '
                         'file (no schema stamp)')
    if written > newest:
        raise ValueError(
            f'{path} was written by a newer {writer} '
            f'(schema {written}; this build reads up to '
            f'{newest}). Update Hertzforge to open it.')
    if 'objects' in f:
        objects = {}
        followed: dict[str, Reference] = {}
        unresolved: dict[str, Reference] = {}
        folder = os.path.dirname(os.path.abspath(path)) if path else ''
        keys = sorted(f['objects'])
        if progress is not None:
            progress(0, len(keys))
        for done, key in enumerate(keys, start=1):
            group = f['objects'][key]
            name = _name_of(group)
            for each in _WORDS:
                _words_in(group.attrs, each, repr(name))
            if name in objects or name in unresolved:
                raise ValueError(f'the file holds two objects called {name!r}, and a project '
                                 'tells its objects apart by name: the file is damaged')
            if 'reference_sha256' in group.attrs:
                obj, reference = _follow(group, folder)
                if obj is None:
                    unresolved[name] = reference
                else:
                    objects[name] = obj
                    followed[name] = reference
            else:
                objects[name] = _loader(str(group.attrs['kind']), name, path)(group)
            if progress is not None:
                progress(done, len(keys))
        import json
        indexed = []
        if 'data_index' in f:
            raw = f['data_index'][()]
            indexed = json.loads(raw.decode('utf-8') if isinstance(raw, bytes)
                                 else raw)
        made_from = {}
        if 'made_from' in f:
            raw = f['made_from'][()]
            made_from = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
        details = {}
        if 'details' in f:
            raw = f['details'][()]
            details = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
        tests = _tests_in(f)
        for each in ('test_name', 'active_geometry', 'project_type'):
            _words_in(f.attrs, each, 'the project')
        project = Project(f.attrs['test_name'], objects,
                          f.attrs['active_geometry'] or None,
                          f.attrs['project_type'] or None,
                          json.loads(f.attrs['links' if VDYN_STAMP in f.attrs
                                             else 'object_groups']),
                          provenance=json.loads(f.attrs['provenance']),
                          data_index=indexed,
                          projections=json.loads(f.attrs.get('projections', '[]')),
                          made_from=made_from, details=details, tests=tests)
        project.shown_in(f.attrs.get('display_units'))
        if VDYN_STAMP in f.attrs:
            _group_histories_by_origin(project, list(objects))
        for name, reference in followed.items():
            project.hold_by_reference(name, reference)
        project.unresolved = unresolved
        for name, reference in unresolved.items():
            said = ('was not found' if reference.reason == NOT_FOUND
                    else 'has changed since the project referred to it')
            warnings.warn(
                f'{name} is held in {reference.path}, which {said}, so the '
                'project opened without it. Its reference is kept: put the '
                'file back, or beside the project, and open the project again.',
                stacklevel=3)
        return project
    for group_name, loader in _LOADERS.items():
        if group_name in f:
            return loader(f[group_name])
    # a breakpoint table file (`io.tables`) holds a table a test's table
    # editor opens: neither a project nor an object a project holds
    for group_name, what in TABLE_FILES.items():
        if group_name in f:
            raise ValueError(
                f'{os.path.basename(path) or "This file"} holds {what}. A table file is '
                'opened from the table it belongs to, not opened or imported as a project.')
    raise ValueError(f"No recognized content in {path}")
