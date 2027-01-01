"""A damaged file is refused in words, whatever is wrong with it: it does not
end the process, raise a library's own error, or change the project."""

import contextlib
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import h5py
import numpy as np
import openpyxl
import pytest
import run_folders
import scipy.io
import scipy.sparse
import test_component
import test_component_map
import test_derivation_article_model
import test_tailoring_policy
from importer_files import OTHERS, TWO, WRITERS, history, project_file, rich_mat

from hertzforge import Project, io
from hertzforge.core import (
    article_model,
    run_log_files,
    sensor_record,
    station_record,
    test_series,
)
from hertzforge.core.canonical import shared_digest
from hertzforge.core.component import Component, Region
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.progress import Cancelled
from hertzforge.core.report import Report
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.io import (
    apart,
    drive_convert,
    mat5,
    mat_arrays,
    native,
    reference_convert,
    report_template,
    run_folder,
    tables,
)
from hertzforge.io.refusals import UncheckedFile
from hertzforge.service import ops_files, ops_specify_names, projects
from hertzforge.service.protocol import ProtocolError

#: words of the libraries underneath, which say nothing to whoever holds the file
LIBRARY = re.compile(
    r'Traceback|RAISED|Errno|codec|NetCDF:|HDF error|object has no|not subscriptable|index out of'
    r'|out of range|could not convert|invalid literal|unable to|can.t (open|decode|read)|to unpack'
    r'|NoneType|ndarray|dtype|broadcast|reshape|Expecting|allow_pickle|Error\b|<class', re.IGNORECASE)


def test_every_importer_has_a_file_to_damage():
    assert set(WRITERS) == {imp.name for imp in io.importers()}


@pytest.mark.parametrize('name', [*WRITERS, *OTHERS])
def test_a_damaged_file_is_read_or_refused_in_words(name, tmp_path):
    here = Path(__file__).resolve().parent
    run = subprocess.run(
        [sys.executable, str(here / 'damaged_reads.py'), name, str(tmp_path)],
        env={**os.environ, 'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)},
        capture_output=True, text=True, timeout=900, check=False)
    lines = [json.loads(line) for line in
             (tmp_path / 'results.txt').read_text(encoding='utf-8').splitlines()]
    assert run.returncode == 0, (f'{lines[-1]} ended the process ({run.returncode}): '
                                 f'{run.stderr[-600:]}')
    pairs = list(zip(lines[::2], lines[1::2], strict=True))
    whole = [got for case, got in pairs if case['case'] == 'nothing']
    assert not whole[-1]['said'], whole
    wrong = [(case, got) for case, got in pairs
             # Model Finder's reader says what is no JSON in the words of the library it reads with
             if LIBRARY.search(re.sub(r'^model\.json is not JSON: .*', '', got['said']))
             or not got['kept'] or got['took'] > 30
             or (got['said'] and 'broken' not in got['said'] and 'model.json' not in got['said'])]
    assert not wrong, wrong[:5]
    empty = [got for case, got in pairs if case['case'] == 'emptied']
    assert all('empty' in got['said'] for got in empty), empty


# ---- one fault at a time ----------------------------------------------------

def refused(path, **options):
    with pytest.raises(ProtocolError) as said:
        projects.import_file(projects.OpenProject(Project('p')),
                             {'path': str(path), 'units': options})
    return said.value.message


def _small_mat(tmp_path, **options):
    path = tmp_path / 'x.mat'
    scipy.io.savemat(path, {'t': np.arange(4.0)}, **options)
    return path, bytearray(path.read_bytes())


def test_a_mat_variable_with_a_wrong_type_is_refused_before_scipy_has_it(tmp_path):
    """scipy's compiled reader takes the type number of a variable's numbers as an index into a
    table without looking whether it is in it, and the process ends there."""
    path, data = _small_mat(tmp_path)
    data[176] = 0
    path.write_bytes(data)
    run = subprocess.run([sys.executable, '-c', (
        'import sys\n'
        'from hertzforge.io import import_file\n'
        'try:\n'
        '    import_file(sys.argv[1])\n'
        'except ValueError as error:\n'
        '    print(error)\n'), str(path)], capture_output=True, text=True, timeout=120, check=False,
        env={**os.environ, 'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)})
    assert run.returncode == 0, run.stderr[-300:]
    assert 'x.mat' in run.stdout


@pytest.mark.parametrize('cut', [64, 127, 130, 170])
def test_a_mat_cut_short_is_refused(tmp_path, cut):
    path, data = _small_mat(tmp_path)
    path.write_bytes(data[:cut])
    assert 'x.mat' in refused(path)


def test_a_compressed_mat_that_does_not_unpack_is_refused(tmp_path):
    path, data = _small_mat(tmp_path, do_compression=True)
    data[-3] ^= 255
    path.write_bytes(data)
    assert 'x.mat' in refused(path)


@pytest.mark.parametrize('form', ['5', '4'])
@pytest.mark.parametrize('packed', [False, True])
def test_a_whole_mat_reads_as_scipy_reads_it(tmp_path, form, packed):
    if form == '5':
        path, _ = rich_mat(tmp_path)
        held = scipy.io.loadmat(path, squeeze_me=True, struct_as_record=False)
        kept = {'accel': held['accel'], 's': held['s'], 'z': held['z'], 'l': held['l'],
                'w': held['w'], 'one': 3.0, 'none': np.zeros((0, 3)), 'long' * 3: np.arange(5)}
        scipy.io.savemat(path, kept, do_compression=packed)
    else:
        path = tmp_path / 'four.mat'
        scipy.io.savemat(path, {'a': TWO[:, :9], 'z': TWO[:, :4] * (1 + 2j), 'w': 'text',
                                's': scipy.sparse.csc_matrix(np.eye(4))}, format='4')
    ours, theirs = mat5.loadmat(path), scipy.io.loadmat(path)
    assert list(ours) == list(theirs)
    for name, value in theirs.items():
        mine = ours[name]
        if scipy.sparse.issparse(value):
            assert (mine != value).nnz == 0
        elif isinstance(value, np.ndarray):
            assert mine.dtype == value.dtype
            np.testing.assert_array_equal(mine, value)
        else:
            assert mine == value
    some = [name for name in theirs if not name.startswith('__')][1]
    assert list(mat5.loadmat(path, variable_names=[some])) == list(
        scipy.io.loadmat(path, variable_names=[some]))
    assert mat5.whosmat(path) == scipy.io.whosmat(path)


@pytest.mark.parametrize('at', [849, 3584])
def test_a_wrong_byte_the_hdf5_library_does_not_survive_is_contained(tmp_path, at):
    """The first of these bytes ends the process that reads the attributes, and the second sends
    the library round a loop with no end, where no handler and no signal but a kill reaches it."""
    path = tmp_path / 'notes.hforge'
    with h5py.File(path, 'w') as f:
        for k in range(40):
            f.attrs[f'note{k}'] = 'x' * 40
    data = bytearray(path.read_bytes())
    data[at] = 255
    path.write_bytes(data)
    run = subprocess.run([sys.executable, '-c', (
        'import sys\n'
        'from hertzforge.io import apart\n'
        'apart.STALLED = 3.0\n'
        'try:\n'
        '    with apart.open_hdf5(sys.argv[1]) as f:\n'
        '        dict(f.attrs)\n'
        'except ValueError as error:\n'
        '    print(error)\n'), str(path)], capture_output=True, text=True, timeout=60, check=False,
        env={**os.environ, 'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)})
    assert run.returncode == 0, run.stderr[-300:]
    assert 'notes.hforge' in run.stdout


def test_a_reader_that_dies_is_a_refusal_and_the_next_try_reads(tmp_path):
    path, _ = WRITERS['escdf'](tmp_path)
    apart.check(path)
    os.utime(path, (1, 1))                           # not the file that was checked
    apart._walker._worker._process.kill()
    apart._walker._worker._process.wait()
    assert 'its process ended early' in refused(path)
    projects.import_file(projects.OpenProject(Project('p')), {'path': str(path)})


class Checks:
    """Every file handed to the process that checks files, of which those `loses` picks, by the
    file's name, whether it is read as netCDF and how many were handed over before, are lost:
    the process goes quiet, or with `dies` it ends."""

    def __init__(self, monkeypatch, loses, dies=False):
        self.asked, ask = [], apart._Worker.ask

        def asking(worker, job, args, stalled):
            lost = loses(os.path.basename(args[0]), args[1], len(self.asked))
            self.asked.append(os.path.basename(args[0]))
            if not lost:
                return ask(worker, job, args, stalled)
            if dies:
                return None
            raise TimeoutError
        monkeypatch.setattr(apart._Worker, 'ask', asking)
        monkeypatch.setattr(apart, '_checked', type(apart._checked)())


@pytest.mark.parametrize('dies', [False, True])
@pytest.mark.parametrize(('name', 'netcdf'), [('rattlesnake', True), ('rattlesnake', False),
                                              ('exodus', True), ('escdf', False)])
def test_a_check_that_did_not_finish_says_so_and_is_made_again_at_the_next_try(
        tmp_path, monkeypatch, name, netcdf, dies):
    """A sound file whose check goes quiet once, as on a busy computer, was refused until the
    program was started again, and as a file of another kind."""
    path, _ = WRITERS[name](tmp_path)
    lost = []

    def once(_name, as_netcdf, _before):
        if as_netcdf is not netcdf or lost:
            return False
        lost.append(True)
        return True
    Checks(monkeypatch, once, dies)
    with pytest.raises(UncheckedFile) as said:
        Project('p').import_file(path)
    assert lost
    assert path.name in str(said.value) and 'did not finish' in str(said.value)
    assert 'another kind' not in str(said.value) and not LIBRARY.search(str(said.value))
    assert Project('p').import_file(path)


@pytest.mark.parametrize('netcdf', [{False}, {True}, {False, True}])
def test_one_import_of_a_file_with_no_end_waits_for_it_once(tmp_path, monkeypatch, netcdf):
    """The app asks every importer whether the file is its kind, and then imports it, which asks
    them again."""
    path, _ = WRITERS['rattlesnake'](tmp_path)
    lost = []

    def always(_name, as_netcdf, _before):
        lost.extend([True] * (as_netcdf in netcdf))
        return as_netcdf in netcdf
    Checks(monkeypatch, always)
    for tries in (1, 2):
        assert 'did not finish' in refused(path)
        assert len(lost) == tries


def test_a_file_found_damaged_is_not_checked_again(tmp_path, monkeypatch):
    path = tmp_path / 'claims.h5'
    with h5py.File(path, 'w') as f:
        f.create_dataset('x', shape=(10**9,), dtype='f8', chunks=(1000,))
    checks = Checks(monkeypatch, lambda *_: False)
    said = [refused(path) for _ in range(3)]
    assert 'claims 8e+09 bytes' in said[0] and said == said[:1] * 3
    assert checks.asked == ['claims.h5']


def test_a_folder_names_the_file_whose_check_did_not_finish_with_why(tmp_path, monkeypatch):
    path, _ = WRITERS['rattlesnake'](tmp_path)
    np.savetxt(tmp_path / 'other.csv', np.column_stack([np.arange(8) / 8, np.arange(8.0)]),
               delimiter=',', header='Time (s),1X+ (g)', comments='')
    (tmp_path / 'letter.odt').write_bytes(b'no data')
    checks = Checks(monkeypatch, lambda name, *_: name == path.name)
    views = ops_specify_names.import_files(Project('p'), {'paths': str(tmp_path),
                                                          'full_scale': ''})
    (bad,) = [view for view in views if 'not imported' in view['title']]
    ((name, why),) = bad['rows']
    assert name == path.name and 'did not finish' in why
    (notes,) = [view for view in views if view['title'] == 'Look at this']
    assert 'letter.odt' in str(notes) and path.name not in str(notes)
    assert checks.asked == [path.name]


def test_whoever_opens_a_file_whose_check_did_not_finish_says_so(tmp_path, monkeypatch):
    """Each of these had words of its own for a file that does not open: not a readable file, not
    a Rattlesnake run, or of a format no importer recognizes."""
    run, _ = WRITERS['rattlesnake'](tmp_path)
    held = tmp_path / 'held.hforge'
    mat = tmp_path / 'held.mat'
    for path in (held, mat):
        with h5py.File(path, 'w') as f:
            f['x'] = np.arange(8.0)
    Checks(monkeypatch, lambda *_: True)
    with pytest.raises(tables.TableFileError, match='did not finish'):
        tables._hforge_holding(str(held), held.name, 'breakpoints')
    with pytest.raises(UncheckedFile) as said:
        mat_arrays.arrays(mat)
    assert 'not a readable' not in str(said.value)
    with pytest.raises(ProtocolError, match='did not finish'):
        ops_files._run(str(run))
    described = run_log_files.describe(run)
    assert 'did not finish' in described.holds and 'recognizes' not in described.holds


def test_a_reader_a_file_made_grow_is_not_kept_for_the_next_file(tmp_path, monkeypatch):
    """The library keeps the memory a file made it take: one of 20 MB with a
    great many small chunks leaves the process holding a gigabyte, as long as
    the program runs. A process that holds more than `_SPENT` is let go."""
    first, second = tmp_path / 'first.h5', tmp_path / 'second.h5'
    for path in (first, second):
        with h5py.File(path, 'w') as f:
            f['x'] = np.arange(8.0)
    apart._walker.let_go()                               # not one an earlier file made grow
    apart.check(first)
    kept = apart._walker._worker
    assert kept is not None and 0 < kept.held <= apart._SPENT
    apart.check(second)
    assert apart._walker._worker is kept                 # a small file: the same process
    os.utime(first, (1, 1))                              # not the file that was checked
    # the limit is put under this process for this file alone: another just started holds as much,
    # to a few pages, and under the same limit would be let go as well
    with monkeypatch.context() as patched:
        patched.setattr(apart, '_SPENT', kept.held - 1)
        apart.check(first)
    assert apart._walker._worker is None
    assert kept._process.poll() is not None              # and it is gone, not left running
    os.utime(second, (1, 1))
    apart.check(second)                                  # the next file starts another
    assert apart._walker._worker is not None and apart._walker._worker is not kept


def test_a_damaged_project_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(apart, 'STALLED', 3.0)       # some of these send the library round a loop
    path, _ = project_file(tmp_path)
    whole, rng = path.read_bytes(), np.random.default_rng(1)
    for _ in range(25):
        data = bytearray(whole)
        for at in rng.integers(0, 6000, 4):
            data[at] = int(rng.integers(256))
        path.write_bytes(data)
        try:
            projects.import_file(projects.OpenProject(Project('p')), {'path': str(path)})
        except ProtocolError as error:
            assert not LIBRARY.search(error.message), error.message


def test_an_import_that_fails_partway_leaves_the_project_as_it_was(tmp_path, monkeypatch):
    """A saved project is added an object at a time, so one that is refused after the first would
    leave the first behind."""
    path, _ = project_file(tmp_path)
    state = projects.OpenProject(Project('p'))
    state.project.add('Kept', history())
    link, index = [dict(g) for g in state.project.object_groups], repr(
        state.project.data_index.records())
    journal, add = list(state.project.journal), Project.add

    def third(self, name, obj, *args, **kwargs):
        if len(self) == 3:
            raise RuntimeError('list index out of range')
        return add(self, name, obj, *args, **kwargs)
    monkeypatch.setattr(Project, 'add', third)
    with pytest.raises(ProtocolError, match='project.hforge'):
        projects.import_file(state, {'path': str(path)})
    assert list(state.project) == ['Kept'] and not state.modified
    assert state.project.journal == journal and state.project.project_type is None
    assert state.project.object_groups == link
    assert repr(state.project.data_index.records()) == index


def test_a_stopped_import_is_not_called_damage(tmp_path):
    path, _ = project_file(tmp_path)
    state = projects.OpenProject(Project('p'))

    def stop(done, total):
        raise Cancelled('stopped')
    with pytest.raises(Cancelled):
        projects.import_file(state, {'path': str(path)}, progress=stop)
    assert not state.project


def test_an_option_the_reader_does_not_take_is_not_called_damage(tmp_path):
    path, _ = WRITERS['wav'](tmp_path)
    said = refused(path, nonsense='1')
    assert "'nonsense'" in said and 'damaged' not in said


def test_a_project_file_written_by_a_newer_version_is_not_opened(tmp_path):
    path, _ = project_file(tmp_path)
    with h5py.File(path, 'r+') as f:
        f.attrs[native.STAMP] = native.SCHEMA_VERSION + 1
    for read in (lambda: projects.open_file({'path': str(path)}),
                 lambda: projects.import_file(projects.OpenProject(Project('p')),
                                              {'path': str(path)})):
        with pytest.raises(ProtocolError, match='newer Hertzforge') as said:
            read()
        assert 'project.hforge' in said.value.message and 'Update' in said.value.message


@pytest.mark.parametrize('error', [RuntimeError('list index out of range'), KeyError('objects'),
                                   PermissionError(13, 'Permission denied')])
def test_whatever_opening_a_project_raises_is_refused_in_words(tmp_path, monkeypatch, error):
    path, _ = project_file(tmp_path)

    def fail(*_args, **_kwargs):
        raise error
    monkeypatch.setattr(Project, 'open', fail)
    with pytest.raises(ProtocolError, match='project.hforge') as said:
        projects.open_file({'path': str(path)})
    assert not LIBRARY.search(said.value.message) and "'objects'" not in said.value.message


# ---- files of JSON: an article model, a check ledger, a test series, a policy --------------------

def _series():
    series = test_series.TestSeries('Life', 'Series', 'Notes')
    series.tests.append({
        **dict.fromkeys(test_series.KEYS, ''), 'name': 'Cruise', 'pass_conditions': [], 'controls': [],
        'specification': dict.fromkeys(('name', 'object', 'revision', 'sha256'), ''),
        'derivation': {'name': '', 'sha256': ''}, 'article_model': None, 'required_s': 60.0,
        'levels': [{'db': 0.0, 'duration_s': 60.0}], 'setup': None,
        'recipes': [{'name': 'shape', 'version': 1, 'digest': 'x'}]})
    series.policy = {'name': 'Policy', 'sha256': 'x'}
    series.signatures = [{'phase': next(iter(test_series.PHASES)), 'by': 'A', 'at': '', 'text': '',
                          'policy': None, 'envelope': None, 'terms': {}, 'tests': []}]
    series.earlier_signatures = [{'format': test_series.OLDER_FORMAT, 'at': '', 'text': '', 'by': 'A',
                                  'phase': next(iter(test_series.PHASES))}]
    series.chosen = [{'operation': 'add', 'test': 'Cruise', 'at': '', 'chosen': {
        'levels': {'by': 'person', 'name': 'A'}}}]
    return series


def _with_setup(path):
    """Give the series written there a setup, whole and under its hash."""
    held, content = json.loads(path.read_text(encoding='utf-8')), {'sets': [{'path': 'a', 'value': 2.5}]}
    held['tests'][0]['setup'] = {'object': 'Spec', 'sha256': shared_digest(content),
                                 'content': content}
    path.write_text(json.dumps(held, indent=1), encoding='utf-8')


def test_a_part_of_a_series_setup_in_another_form_is_refused_in_words(tmp_path):
    path = Path(test_series.write(_series(), tmp_path / 's.json'))
    _with_setup(path)
    held = json.loads(path.read_text(encoding='utf-8'))
    assert test_series.read(path).tests[0]['setup']['object'] == 'Spec'
    whole = held['tests'][0]['setup']
    for changed in _changed(whole):
        if all(changed.get(key) == whole[key] for key in ('sha256', 'content')) and 'object' in changed:
            continue        # what it was made from is a name, and the hash is not over it
        path.write_text(json.dumps(_with(held, 'tests', [_with(held['tests'][0], 'setup', changed)])))
        with pytest.raises(ValueError) as refused:
            test_series.read(path)
        assert str(refused.value).startswith('s.json: '), changed
        assert not LIBRARY.search(re.sub(r"'\w+'", '', str(refused.value))), str(refused.value)


def _changed(held):
    """Every copy of a JSON value with one part of it left out or put in another form."""
    parts = held.items() if isinstance(held, dict) else enumerate(held)
    for key, value in list(parts):
        without = copy.copy(held)
        del without[key]
        yield without
        for other in (None, 'word', -3.5, [], {}, [[]], [None], 10 ** 400):
            yield _with(held, key, other)
        if isinstance(value, (dict, list)):
            for inner in _changed(value):
                yield _with(held, key, inner)


def _with(held, key, value):
    out = copy.copy(held)
    out[key] = value
    return out


def _model_again(header):
    # the hash made right, so that what is refused is the change
    with contextlib.suppress(OverflowError):
        header = {**header, 'content_hash': article_model.header_hash(header)}
    # a model is checked where it is read, and not where a project's file is opened
    article_model.ArticleModel(header, test_derivation_article_model.model().block).exposure()


def _ledger(held):
    article_model._check_ledger(held, 'the ledger')


FORMS = {
    'article model': (lambda: test_derivation_article_model.model().header, _model_again),
    'ledger': (lambda: test_derivation_article_model.model().ledger, _ledger),
    'test series': (lambda: _series().as_dict(), test_series.TestSeries.from_dict),
    'policy': (lambda: test_tailoring_policy.whole().as_dict(), TailoringPolicy.from_dict),
    'component': (lambda: test_component.component().as_dict(), Component.from_dict),
    'map': (lambda: test_component_map.whole().as_dict(),
            lambda held: ComponentMap.from_dict(held, test_component_map.whole().arrays())),
    'region': (lambda: Region(['1X+', '2Z+'], 'The face').as_dict(), Region.from_dict)}


@pytest.mark.parametrize('kind', FORMS)
def test_a_part_missing_or_in_another_form_is_said_in_words(kind):
    make, read = FORMS[kind]
    held = json.loads(json.dumps(make()))
    read(held)
    refusals, wrong = 0, set()
    for changed in _changed(held):
        try:
            read(changed)
        except ValueError as error:
            refusals += 1
            # the names of the file's own parts are no library's, and `the object` is the whole
            # header, as the reader of an article model calls it
            if LIBRARY.search(re.sub(
                    r"""'\w+'|\bthe object has no "\w+"|"\w+"|\breshape\b|[\w.\[\]]+\.dtype\b""", '',
                    str(error))):
                wrong.add(str(error))
        except Exception as error:  # noqa: BLE001 - what is looked for
            wrong.add(repr(error))
    assert refusals > 5 and not wrong, sorted(wrong)[:12]


@pytest.mark.parametrize('kind', ['article model', 'test series'])
def test_a_damaged_article_model_or_test_series_file_is_refused_in_words(kind, tmp_path):
    """Neither is an importer: each is a file of its own, read by its own operation."""
    if kind == 'article model':
        folder = Path(article_model.write(test_derivation_article_model.model(), tmp_path / 'm'))
        ledger = tmp_path / 'ledger.json'
        ledger.write_text(json.dumps(test_derivation_article_model.model().ledger, indent=1))
        files = [*sorted(folder.iterdir()), ledger]

        def read():
            return article_model.read(folder, ledger)
    else:
        files = [Path(test_series.write(_series(), tmp_path / 's.json'))]
        _with_setup(files[0])

        def read():
            return test_series.read(files[0])
    rng = np.random.default_rng(4)
    whole = read()
    for path in files:
        data = path.read_bytes()
        damaged = [b'', rng.bytes(300), b'[' * 100_000,
                   *(data[:k] for k in rng.integers(1, len(data) - 2, 8))]
        must = len(damaged)
        for at in rng.integers(0, len(data), 60):
            one = bytearray(data)
            one[at] ^= int(rng.integers(1, 256))
            damaged.append(bytes(one))
        for k, one in enumerate(damaged):
            path.write_bytes(one)
            try:
                read()
            except ValueError as error:
                assert not LIBRARY.search(str(error)), str(error)
                assert path.name in str(error) or str(error).startswith('m: '), str(error)
            else:
                assert k >= must, one[:60]
        path.write_bytes(data)
    assert read() == whole


def _sheet(folder):
    book = openpyxl.Workbook()
    book.active.append(['Channel', 'Node', 'Direction', 'Unit'])
    book.active.append([1, 101, 'X+', 'g'])
    book.save(folder / 'channels.xlsx')
    return folder / 'channels.xlsx', lambda path: tables.read(path, 'channels')


def _run(folder):
    return run_folders.random_run(str(folder / 'run'), 64), run_folder.read


def _drive(folder):
    values = np.random.default_rng(2).normal(size=(64, 2))
    return drive_convert.write(values, 1024.0, ['a', 'b'], out=folder / 'drive',
                               source={}), drive_convert.read


def _reference_set(folder):
    t = np.arange(2048) / 1024.0
    lines = [f'{at!r},{np.sin(np.pi * at / 2) ** 2 * np.sin(40 * at):.9f}' for at in t.tolist()]
    path = folder / 'road.csv'
    path.write_text('\n'.join(['Time (s),Front (g)', *lines]) + '\n')
    done = drive_convert.convert_reference(path, ['Front'], out=folder / 'set')
    return done.folder, drive_convert.read_reference


def _reference(folder):
    freqs = np.arange(8) * 4.0
    cpsd = np.tile(np.eye(2, dtype=complex) * 0.01, (8, 1, 1))
    ref = reference_convert.build(cpsd, freqs, df_hz=4.0, lines=9, labels=['a', 'b'], unit='g',
                                  method='hforge', source={}, created_unix_secs=0)
    reference_convert.write(ref, folder / 'ref')
    return folder / 'ref', reference_convert.read


def _copied(name, read):
    def make(folder):
        path = folder / name
        path.write_bytes((GOLDEN / name).read_bytes())
        return path, read
    return make


def _drive_source(name, save):
    def make(folder):
        save(folder / name, np.random.default_rng(3).normal(size=(64, 2)))
        return folder / name, drive_convert.inspect
    return make


def _template(folder):
    path = folder / 'plain.hftemplate'
    report_template.save(Report('Plain'), path)
    return path, report_template.load


GOLDEN = Path(__file__).resolve().parents[1] / 'schema' / 'golden'
READ = {'station record': _copied('calibration_record.json', station_record.read),
        'sensor record': _copied('sensor_calibration_record.json', sensor_record.read),
        'run folder': _run, 'drive folder': _drive, 'reference folder': _reference,
        'reference set': _reference_set, 'report template': _template, 'channel sheet': _sheet,
        'npy drive': _drive_source('d.npy', np.save),
        'npz drive': _drive_source('d.npz', np.savez)}


@pytest.mark.parametrize('kind', READ)
def test_a_damaged_record_folder_or_template_is_refused_in_words(kind, tmp_path):
    """Files read by an operation of their own, not through an importer."""
    source, read = READ[kind](tmp_path)
    source = Path(source)
    files = sorted(p for p in source.rglob('*') if p.is_file()) if source.is_dir() else [source]
    read(source)
    refusals, wrong = 0, set()
    for path in files:
        data = path.read_bytes()
        for one, must in _damaged(path, data, forms=kind != 'sensor record'):
            path.write_bytes(one)
            try:
                read(source)
            except ValueError as error:
                refusals += 1
                said = str(error)
                if (LIBRARY.search(re.sub(r"'[^']*'|\breshape\b|\ba dtype\b", '', said))
                        or source.name not in said):
                    wrong.add(said)
            except Exception as error:  # noqa: BLE001 - what is looked for
                wrong.add(f'{path.name}: {error!r}')
            else:
                if must:
                    wrong.add(f'{path.name} was read: {one[:60]!r}')
        path.write_bytes(data)
    assert refusals > 10 and not wrong, (len(wrong), sorted(wrong)[:12])
    read(source)


def _damaged(path, data, forms):
    """Copies of a file's bytes, damaged, each with whether it has to be refused; with
    `forms`, also whole JSON with a part of it missing or in another form."""
    rng = np.random.default_rng(5)
    whole = path.suffix in ('.json', '.hftemplate', '.xlsx')
    for one in (b'', rng.bytes(300), b'[' * 100_000, b'\xff' + data):
        yield one, whole and one[1:] != data
    for k in rng.integers(1, max(2, len(data) - 2), 8):
        yield data[:k], whole and path.suffix != '.xlsx'
    for at in rng.integers(0, len(data), 40):
        one = bytearray(data)
        one[at] ^= int(rng.integers(1, 256))
        yield bytes(one), False
    if forms and path.suffix in ('.json', '.hftemplate'):
        changed = list(_changed(json.loads(data)))
        for held in changed[::max(1, len(changed) // 1500)]:
            yield json.dumps(held).encode(), False


def test_json_that_breaks_off_says_at_which_line(tmp_path):
    path = Path(test_series.write(_series(), tmp_path / 's.json'))
    lines = path.read_text().splitlines()
    path.write_text('\n'.join(lines[:12]))
    with pytest.raises(ValueError, match='is not a test series: it breaks off at line 12'):
        test_series.read(path)
    path.write_text('\n'.join([*lines[:4], '?', *lines[4:]]))
    with pytest.raises(ValueError, match='line 5, column 1'):
        test_series.read(path)
    held = _series().as_dict()
    del held['title']
    path.write_text(json.dumps(held))
    with pytest.raises(ValueError, match="s.json: the test series lacks a part: it has no 'title'"):
        test_series.read(path)
