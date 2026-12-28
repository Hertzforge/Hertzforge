"""What a person meets on bringing recordings in: a gap is kept and said, a file is named for
itself, a WAV is asked for its full scale, and one bad file does not stop the good ones."""

import numpy as np
import pytest
from scipy.io import wavfile

from hertzforge.core.data import TimeHistory
from hertzforge.project import Project
from hertzforge.service import projects
from hertzforge.service.ops_files import OPERATIONS as FILES
from hertzforge.service.ops_specify_names import OPERATIONS, unit_given
from hertzforge.service.protocol import ProtocolError

RATE = 1000
G = 9.80665
OPS = {op.id: op for op in (*OPERATIONS, *FILES)}


def run(project, op, **given):
    op = OPS[op]
    return op.run(project, op.resolve(given) if hasattr(op, 'resolve') else {
        **{p.name: p.default for p in op.params}, **given})


@pytest.fixture
def gapped(tmp_path):
    path = tmp_path / 'ascent_flight_1.csv'
    path.write_text('Time (s),Deck_Z (g)\n' + ''.join(
        f'{k / RATE:.4f},{(k * 37 % 101) / 50 - 1:.3f}\n' for k in range(4000)
        if not 1000 <= k < 3000))
    return path


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / 'cruise.wav'
    rng = np.random.default_rng(1)
    wavfile.write(path, RATE, (rng.normal(size=(2000, 2)) * 3000).astype(np.int16))
    return path


def test_every_way_in_keeps_the_gap(gapped):
    ways = {'top': lambda p: projects.import_file(projects.OpenProject(p), {'path': str(gapped)}),
            'several': lambda p: run(p, 'project.import_files', paths=str(gapped)),
            'text': lambda p: run(p, 'project.import_text', path=str(gapped))}
    for way, go in ways.items():
        project = Project('Trial')
        go(project)
        assert list(project) == ['ascent_flight_1'], way
        held = project['ascent_flight_1']
        assert held.abscissa.size == 4000 and np.isnan(held.ordinate[0]).sum() == 2000, way
        again = Project('Again')
        for line in project.journal:
            if line.startswith('project.import_file'):
                exec(line, {'project': again})  # noqa: S102 - the journal is what a script runs
        assert again['ascent_flight_1'].abscissa.size == 4000, way


def test_the_import_says_what_its_reader_said(gapped):
    notes = []
    projects.import_file(None, {'path': str(gapped)}, notes=notes)
    assert any('2 s from 1 s' in each and '2,000 samples' in each for each in notes)


def test_the_text_form_offers_what_to_do_with_missing_rows(gapped):
    for op in ('project.text_preview', 'project.import_text'):
        param = next(p for p in OPS[op].params if p.name == 'uneven')
        assert param.default == 'missing'
    project = Project('Trial')
    run(project, 'project.import_text', path=str(gapped), uneven='keep')
    assert project['ascent_flight_1'].abscissa.size == 2000
    with pytest.raises((ProtocolError, ValueError), match='rows look to be missing'):
        run(Project('Trial'), 'project.import_text', path=str(gapped), uneven='refuse')


def test_a_text_import_is_named_for_its_file_with_no_time_column(gapped):
    project = Project('Trial')
    out = run(project, 'project.import_text', path=str(gapped), time_column='none',
              sample_rate=float(RATE))
    assert list(project) == ['ascent_flight_1']
    said = ' '.join(str(row['value']) for row in out[0]['rows'])
    assert 'not kept as gaps' in said and '2 s is missing from 1 s' in said
    assert 'missing rows cannot be seen' in said and 'with the time column Time' in said


def test_rows_with_no_time_column_at_all_say_that_missing_ones_cannot_be_seen(tmp_path):
    path = tmp_path / 'bay.csv'
    path.write_text('Deck_Z (g)\n' + ''.join(f'{(k * 37 % 101) / 50 - 1:.3f}\n' for k in range(400)))
    out = run(Project('Trial'), 'project.import_text', path=str(path), sample_rate=float(RATE))
    said = ' '.join(str(row['value']) for row in out[0]['rows'])
    assert 'no time column' in said and 'missing rows cannot be seen' in said


def test_the_text_form_offers_the_time_column_the_file_has(gapped, tmp_path):
    for op in ('project.text_preview', 'project.import_text'):
        assert next(p for p in OPS[op].params if p.name == 'time_column').suggest == \
            'project.time_column'
    said = projects.time_column({'path': str(gapped), 'time_column': 'none'})
    assert said['value'] == 'Time' and 'rows missing' in said['reason']
    bare = tmp_path / 'bay.csv'
    bare.write_text('Deck_Z (g)\n0.1\n-0.2\n0.3\n0.1\n-0.5\n0.2\n')
    said = projects.time_column({'path': str(bare)})
    assert said['suggested'] is None and 'no column' in said['reason'].lower()


def test_a_bad_file_is_named_and_the_good_ones_come_in(gapped, tmp_path):
    bad = tmp_path / 'broken.csv'
    bad.write_text('Time (s),A (g)\n0,1\n1,2\n0.5,3\n0.7,4\n')
    project = Project('Trial')
    out = run(project, 'project.import_files', paths=f'{bad}\n{gapped}')
    assert list(project) == ['ascent_flight_1']
    refused = next(each for each in out if 'not imported' in each['title'])
    assert refused['rows'][0][0] == 'broken.csv'
    assert 'time samples in order' in refused['rows'][0][1]
    assert '1 of 2 files imported' == out[0]['title']


def test_how_a_clean_file_was_read_is_not_a_thing_to_look_at(tmp_path):
    clean = tmp_path / 'clean.csv'
    clean.write_text('Time (s),A (g)\n' + ''.join(
        f'{k / 4096:.8f},{(k * 37) % 11}\n' for k in range(400)))
    out = run(Project('Trial'), 'project.import_files', paths=str(clean))
    assert [each['title'] for each in out] == ['1 file imported', 'How the files were read']


def test_with_no_file_that_reads_nothing_is_said_to_be_imported(tmp_path):
    bad = tmp_path / 'broken.csv'
    bad.write_text('Time (s),A (g)\n0,1\n1,2\n0.5,3\n0.7,4\n')
    with pytest.raises(ProtocolError, match='broken.csv'):
        run(Project('Trial'), 'project.import_files', paths=str(bad))


def test_a_recording_of_several_objects_is_named_for_its_file(wav):
    for _ in range(2):
        project = Project('Trial')
        _state, added = projects.import_file(projects.OpenProject(project), {'path': str(wav)})
        assert added == ['cruise', 'cruise Channel Table']
    project = Project('Trial')
    run(project, 'project.import_files', paths=str(wav))
    assert list(project) == ['cruise', 'cruise Channel Table']


def test_a_wav_asks_what_full_scale_reads(wav):
    ask = projects.import_question({'path': str(wav)})
    assert ask['param'] == 'full_scale' and ask['kind'] == 'text' and ask['value'] == ''
    assert projects.import_question({'path': str(wav), 'full_scale': ''}) is None


def test_a_full_scale_scales_and_states_the_unit(wav):
    bare = projects.import_file(None, {'path': str(wav), 'full_scale': ''})[0].project['cruise']
    whole = projects.import_file(None, {'path': str(wav), 'full_scale': '50 g'})[0].project['cruise']
    np.testing.assert_allclose(whole.ordinate, np.asarray(bare.ordinate) * 50 * G, rtol=1e-12)
    each = projects.import_file(None, {'path': str(wav), 'full_scale': '50 g, 10 V'}
                                )[0].project['cruise']
    assert list(each.ordinate_unit) == ['g', 'V']
    project = Project('Trial')
    said = run(project, 'project.import_files', paths=str(wav), full_scale='50 g')
    assert 'cruise.wav: read as 50 g full scale' in str(said), 'as the import of one file says it'
    np.testing.assert_allclose(project['cruise'].ordinate, whole.ordinate, rtol=1e-12)


@pytest.mark.parametrize('typed', ['g', '50 blorps', '0 g', 'fifty g', '100', '50 g, 100'])
def test_a_full_scale_that_is_none_is_refused_at_its_field(wav, typed):
    with pytest.raises(ProtocolError) as said:
        projects.import_file(None, {'path': str(wav), 'full_scale': typed})
    assert said.value.detail['param'] == 'full_scale'
    if typed.endswith('100'):
        assert 'such as 100 g' in str(said.value)


def test_a_full_scale_on_another_file_is_refused(gapped):
    with pytest.raises(ProtocolError, match='not a WAV'):
        projects.import_file(None, {'path': str(gapped), 'full_scale': '50 g'})


def test_fifty_g_is_read_as_the_unit_of_a_source():
    project = Project('Trial')
    project.add('Run', TimeHistory(np.arange(100) / RATE, np.full((2, 100), 0.5) * [[1], [2]],
                                   response_dof=['A', 'B']))
    assert unit_given(project, 'Run', '50 g') == {'data_unit': 'g'}
    held = project['Run']
    np.testing.assert_allclose(held.ordinate[:, 0], [25 * G, 50 * G])
    assert set(held.ordinate_unit) == {'standard_gravity'}      # as 'g' alone is held


def test_the_same_twice_over_is_replayed_by_the_journal():
    history = TimeHistory(np.arange(100) / RATE, np.full((1, 100), 0.5), response_dof=['A'])
    project, again = Project('Trial'), Project('Again')
    project.add('Run', history.rescale(1.0))
    again.add('Run', history.rescale(1.0))
    start = len(project.journal)
    unit_given(project, 'Run', '50 g')
    for line in project.journal[start:]:
        exec(line, {'project': again})  # noqa: S102 - the journal is what a script runs
    np.testing.assert_allclose(again['Run'].ordinate, project['Run'].ordinate)


@pytest.mark.parametrize('typed, unit', [('g', 'g'), ('m/s^2', 'm/s^2')])
def test_a_plain_unit_is_no_scale(typed, unit):
    project = Project('Trial')
    project.add('Run', TimeHistory(np.arange(100) / RATE, np.ones((1, 100)), response_dof=['A']))
    assert unit_given(project, 'Run', typed) == {'data_unit': unit}


def test_a_unit_no_file_states_is_said_at_import(tmp_path):
    path = tmp_path / 'bare.csv'
    path.write_text('Time (s),A\n' + ''.join(f'{k / RATE},{k % 7}\n' for k in range(50)))
    state, added = projects.import_file(None, {'path': str(path)})
    assert any('unit not stated' in each for each in projects.unit_notes(state.project, added))
