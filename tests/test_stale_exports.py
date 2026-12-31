"""Nothing that rests on what its derivation has made again leaves a project by the library or the
command line either, unless it is asked for by name, and then what is written says so."""

from __future__ import annotations

import inspect
import re
import shutil
import struct
import subprocess
import zlib

import numpy as np
import pytest

import hertzforge
from hertzforge import Project
from hertzforge.__main__ import main
from hertzforge.core.data import Psd, Specification, TimeHistory
from hertzforge.core.derivation import DerivationRecord, stale_in
from hertzforge.core.made_from import NOT_CURRENT
from hertzforge.core.report import Report
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.io import exporters, import_file
from hertzforge.io.exporters import KEEP_COMMENTS
from hertzforge.record import RecordError, find_chrome
from hertzforge.report.viewer import read_viewer

#: what of a `Project` writes a file, and what each does with an object that is stale
WRITERS = {'export', 'export_report', 'export_report_pdf', 'export_state_space'}
#: what writes the whole project, whose derivations go with it and say what is stale
WHOLE = {'save', 'save_copy'}
#: what takes a path and writes no file of an object
NOT_WRITERS = {'import_file', 'add_run', 'index_file', 'attach_run_log', 'left_out_of'}
#: what of the package itself takes an object and no project, so it cannot know what made it
BARE = {'export_file', 'export_figure', 'export_html', 'save', 'save_figure', 'save_reading',
        'random_vibration_report', 'run_report', 'sine_report', 'system_id_report'}
READERS = {'import_file', 'load'}
#: the commands that write a file from a project, and those that do not
COMMANDS = {'figure', 'export-animation', 'record', 'still'}
OTHER_COMMANDS = {'serve', 'client', 'check-solver', 'convert-run', 'screens', 'certificate'}


def spec(level):
    return Specification([20.0, 2000.0], np.full((1, 2), level), response_dof=['1Z+'],
                         reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency',
                         ordinate_unit='(m/s**2)**2/Hz')


@pytest.fixture
def project():
    """'Spec' made from 'Limit', which was made again since; a report that draws it."""
    out = Project('Stale')
    out.add('Limit', spec(1.0))
    out.add('Spec', spec(2.0))
    out.add('Record', DerivationRecord('Life', 'E'))
    out.add('Measured', spec(0.5))
    out.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['Measured'],
                    ['Limit'])
    out.append_step('Record', 'shape', 'project.shape_profile', {}, {}, ['Limit'], ['Spec'])
    out.add('Report', Report('A Report', [{'kind': 'text', 'text': 'Words'},
                                          {'kind': 'plot', 'source': 'Spec'}],
                             marking='INTERNAL'))
    assert not stale_in(out, 'Spec')
    return out


def made_again(project):
    project['Limit'] = spec(9.0)
    project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['Measured'],
                        ['Limit'])
    assert stale_in(project, 'Spec')


def chrome():
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))


def test_every_writer_of_the_library_and_the_command_line_is_known():
    takes = {'path', 'output', 'folder', 'file', 'directory'}
    of_project = {name for name, each in inspect.getmembers(Project, inspect.isfunction)
                  if not name.startswith('_') and takes & set(inspect.signature(each).parameters)}
    assert of_project == WRITERS | WHOLE | NOT_WRITERS
    of_package = {name for name in hertzforge.__all__ if inspect.isfunction(
        getattr(hertzforge, name)) and takes & set(inspect.signature(
            getattr(hertzforge, name)).parameters)}
    assert of_package <= BARE | READERS, of_package - BARE - READERS


def test_every_command_is_known(capsys):
    with pytest.raises(SystemExit):
        main(['--help'])
    listed = re.search(r'\{([a-z,\-]+)\}', capsys.readouterr().out).group(1).split(',')
    assert set(listed) == COMMANDS | OTHER_COMMANDS


@pytest.mark.parametrize('writer, name', [
    ('export', 'Spec'), ('export_report', 'Report'), ('export_report_pdf', 'Report')])
def test_the_library_refuses_a_stale_one(project, writer, name, tmp_path):
    path = tmp_path / {'export': 'a.h5'}.get(writer, 'a.html')
    made_again(project)
    with pytest.raises(ValueError, match='is stale: it rests on Limit.*allow_stale=True'):
        getattr(project, writer)(name, str(path))
    assert not list(tmp_path.iterdir())


def test_a_current_one_is_written_and_says_nothing_of_it(project, tmp_path):
    project.export('Spec', str(tmp_path / 'a.h5'))
    project.export_report('Report', str(tmp_path / 'a.html'))
    for each in tmp_path.iterdir():
        assert b'NOT CURRENT' not in each.read_bytes()
    assert read_viewer((tmp_path / 'a.html').read_text(encoding='utf-8'))['marking'] == 'INTERNAL'


def test_a_report_of_a_stale_one_asked_for_says_so_on_every_page_and_in_its_data(
        project, tmp_path):
    made_again(project)
    project.export_report('Report', str(tmp_path / 'a.html'), allow_stale=True)
    page = (tmp_path / 'a.html').read_text(encoding='utf-8')
    held = read_viewer(page)
    assert NOT_CURRENT in held['title'] and held['marking'] == f'{NOT_CURRENT}; INTERNAL'
    # the margins of every printed page, top and foot
    (top,), (foot,) = (re.findall(rf'@{at}-center {{ content: ([^}}]*)', held['css'])
                       for at in ('top', 'bottom'))
    assert NOT_CURRENT in top and NOT_CURRENT in foot
    assert re.search(r'<title>[^<]*NOT CURRENT', page)
    assert project['Report'].marking == 'INTERNAL', 'the report itself is as it was'


def test_a_printed_one_says_so_on_every_page(project, tmp_path):
    chrome()
    project['Report'].blocks[:0] = [{'kind': 'text', 'text': '\n\n'.join(['A line.'] * 120)}]
    made_again(project)
    project.export_report_pdf('Report', str(tmp_path / 'a.pdf'), allow_stale=True)
    if shutil.which('pdftotext') is None:
        pytest.skip('pdftotext is not here')
    pages = subprocess.run(['pdftotext', '-layout', str(tmp_path / 'a.pdf'), '-'], check=True,
                           capture_output=True, text=True).stdout.split('\f')[:-1]
    assert len(pages) > 1
    for each in pages:
        # the head is letterspaced, which is read back with spaces in its words
        assert ''.join(each.split()).count(''.join(NOT_CURRENT.split())) >= 2


def written(name):
    """What an exporter writes of these, each of its own way of holding a comment."""
    t = np.arange(64) / 64.0
    objects = {'Spec': spec(1.0), 'PSD': Psd([20.0, 2000.0], np.ones((1, 2)), response_dof=['1Z+'],
                                             reference_dof=['1Z+'],
                                             ordinate_dim='acceleration**2/frequency'),
               'Record': TimeHistory(t, np.sin(t)[None, :], response_dof=['1Z+'],
                                     ordinate_dim='acceleration'),
               'Sweep': SineSweepSpecification([SineTone('Tone 1', 0.0, [20.0, 200.0], np.ones((2, 1)), [1], [3.0])],
                                               ['1Z+'], 'acceleration', 'm/s**2')}
    exporter = next(each for each in exporters() if each.name == name)
    return exporter.suffix, [each for each in objects.values() if exporter.handles(each)]


@pytest.mark.parametrize('name', [each.name for each in exporters()])
def test_an_object_exported_all_the_same_says_so_in_its_file_or_is_refused(name, tmp_path):
    suffix, held = written(name)
    if not held:
        pytest.skip('it writes no records')
    for k, each in enumerate(held):
        (tmp_path / str(k)).mkdir()
        says_so_or_is_refused(name, suffix, each, tmp_path / str(k))


def says_so_or_is_refused(name, suffix, held, tmp_path):
    project = Project('Stale')
    project.add('Record', DerivationRecord('Life', 'E'))
    project.add('Limit', spec(1.0))
    project.add('Thing', held)
    project.made_from['Thing'] = [{'name': 'Limit', 'sha256': '0' * 64, 'derivation': 'Record',
                                   'removed': True}]
    path = tmp_path / f'a{suffix or ".x"}'
    if name not in KEEP_COMMENTS:
        with pytest.raises(ValueError, match='no place to say so'):
            project.export('Thing', str(path), allow_stale=True, format=name)
        assert not path.exists()
        return
    project.export('Thing', str(path), allow_stale=True, format=name)
    back = import_file(str(path))
    if isinstance(back, Project):
        back = next(iter(back.values()))
    back = back[0] if isinstance(back, (list, tuple)) else back
    assert NOT_CURRENT in ''.join(back.comment)
    assert not any(held.comment)


def test_a_format_that_cannot_say_so_names_the_way_to_a_current_one_and_the_formats_that_can(
        project, tmp_path):
    made_again(project)
    with pytest.raises(ValueError) as refused:
        project.export('Spec', str(tmp_path / 'a.unv'), allow_stale=True)
    said = str(refused.value)
    assert 'Run Bring Up to Date, or do the step again, and write it then' in said
    named = re.findall(r'\((\.\w+)\)', said)
    assert named == ['.mat', '.h5'] and not list(tmp_path.iterdir())
    for suffix in named:
        project.export('Spec', str(tmp_path / f'a{suffix}'), allow_stale=True)
        back = import_file(str(tmp_path / f'a{suffix}'))
        back = next(iter(back.values())) if isinstance(back, Project) else back
        assert NOT_CURRENT in ''.join(back.comment)


def test_the_figure_command_refuses_it_or_draws_it_marked(project, tmp_path, capsys):
    made_again(project)
    kept = project.save(str(tmp_path / 'p.hforge'))
    asked = ['figure', kept, '-o', str(tmp_path / 'a.png'), '--data', 'Limit',
             '--specification', 'Spec']
    assert main(asked) == 1
    said = capsys.readouterr().out
    assert 'is stale: it rests on Limit' in said and '--allow-stale' in said
    assert not (tmp_path / 'a.png').exists()
    chrome()
    assert main([*asked, '--allow-stale']) == 0
    held = (tmp_path / 'a.png').read_bytes()
    assert NOT_CURRENT.encode() in held
    # the text chunk is whole, so a viewer still opens the picture
    at, kinds = 8, []
    while at < len(held):
        size, = struct.unpack('>I', held[at:at + 4])
        assert zlib.crc32(held[at + 4:at + 8 + size]) == struct.unpack(
            '>I', held[at + 8 + size:at + 12 + size])[0]
        kinds.append(held[at + 4:at + 8])
        at += 12 + size
    assert at == len(held) and kinds[:2] == [b'IHDR', b'iTXt'] and kinds[-1] == b'IEND'


@pytest.mark.parametrize('command', sorted(COMMANDS - {'figure'}))
def test_the_other_commands_refuse_it(command, project, tmp_path, capsys):
    from hertzforge.core.geometry import Geometry

    t = np.arange(64) / 64.0
    project.add('Motion', TimeHistory(t, np.sin(t)[None, :], response_dof=['1Z+'],
                                      ordinate_dim='acceleration'))
    project.made_from['Motion'] = [{'name': 'Limit', 'sha256': '0' * 64, 'derivation': 'Record'}]
    project.add('Points', Geometry([1, 2], np.eye(3)[:2]))
    kept = project.save(str(tmp_path / 'p.hforge'))
    out = tmp_path / {'export-animation': 'a.html', 'record': 'a.mp4', 'still': 'a.png'}[command]
    assert main([command, kept, '-o', str(out), '--geometry', 'Points', '--data', 'Motion']) == 1
    said = capsys.readouterr().out
    assert 'Motion is not to be used' in said, said
    assert not out.exists()
