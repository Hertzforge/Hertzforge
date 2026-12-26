"""Issue one report of every kind, for the two `reports_issued_on_main*.hforge` in `tests/data`.

An issued report is written again only while it says what was issued, and an issue record made
before records named the form of their hash is compared with the page as it was then drawn
(`hertzforge.report.first_form`). These files are such records: every template, every block kind
and every report feature, unmarked, with the marking that was then the default, and with a typed
one. They were written by this script with the code and the `testdata` of commit 940de6d09, and
are frozen: later code writes records that name a form, which is not what they are for.

    PYTHONPATH=<that checkout>/src python <that checkout>/testdata/generate_issued_reports.py OUT

`reports_issued_on_main.hforge` holds a run log, which the flash report draws on.
`reports_issued_on_main_plain.hforge` holds none, and neither matched modes nor a sine
specification: that code could not draw the matched modes over each other (an `overlay` block,
which the modal template adds) nor a sine specification as a plot (the specify template), so no
report with either was ever issued. Every value is made up.
"""

import json
import os
import sys

import numpy as np

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import (
    ShockSpecification,
    Specification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.findings import NONE_SENTENCES
from hertzforge.core.report import TEMPLATE_BUILDERS, Report
from hertzforge.report import skeleton
from hertzforge.service import reports

IDENTITY = {'number': 'R-1', 'revision': 'A', 'laboratory': 'Bay 2', 'address': 'Here',
            'location': 'Bay 2', 'customer': 'A customer', 'contact': 'A. Contact',
            'received': '2026-11-01', 'tested': '2026-11-02', 'issued': '2026-11-03',
            'authorized': ['B. Signer']}
#: the templates that cannot be issued in a project with matched modes or a sine specification
PLAIN = ('modal', 'specify')
CONTROLS = ('1Z+', '2Z+', '3Z+')


#: a deviation is entered in the register, and none of the other kinds
WORDS = {'deviations': f"{NONE_SENTENCES['anomaly']} {NONE_SENTENCES['nonconformance']}"}


def limits(level, wide=4.0):
    return {'warning_upper': level * wide / 2, 'warning_lower': level / (wide / 2),
            'abort_upper': level * wide, 'abort_lower': level / wide}


def add_run(project):
    """A run on three controls, its requirement of each kind, and what is computed from it."""
    fs = 2048.0
    t = np.arange(2048) / fs
    noise = np.random.default_rng(7).standard_normal((4, t.size))
    drive = noise[0]
    motion = [gain * np.convolve(drive, np.exp(-np.arange(64) / decay), 'same') / 4
              + 0.05 * own for gain, decay, own in zip((1.0, 1.6, 0.7), (6.0, 9.0, 4.0),
                                                       noise[1:], strict=True)]
    project.add('Run', TimeHistory(
        t, [*motion, drive], response_dof=[*CONTROLS, '9Z+'],
        ordinate_dim=['acceleration'] * 3 + ['force']))
    project['Run'].averaging = Averaging(frame_length=256, overlap=0.5).filled(t.size, fs)
    made = [project.compute_psds('Run'), project.compute_srs('Run')]
    made.append(project.compute_frfs('Run'))
    made.append(project.compute_multiple_coherence('Run'))
    made.append(project.compute_octave(made[0], 6))
    level = np.outer((1.0, 1.5, 0.8), (0.004, 0.01, 0.01, 0.004))
    project.add('Random Specification', Specification(
        [20.0, 80.0, 500.0, 1000.0], level, response_dof=CONTROLS, reference_dof=CONTROLS,
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz',
        **limits(level)))
    lines = np.geomspace(20.0, 1000.0, 9)
    peak = np.outer((1.0, 1.5, 0.8), np.full(lines.size, 5.0))
    project.add('Shock Specification', ShockSpecification(
        lines, peak, response_dof=CONTROLS, ordinate_dim='acceleration', ordinate_unit='m/s**2',
        **limits(peak)))
    pulse = np.where(t < 0.02, np.sin(np.pi * t / 0.02), 0.0)
    project.add('Transient Specification', TransientSpecification(
        t, np.outer((1.0, 1.5, 0.8), pulse), response_dof=CONTROLS, ordinate_dim='acceleration',
        ordinate_unit='m/s**2'))
    return ['Run', *made, 'Random Specification', 'Shock Specification',
            'Transient Specification']


def build(run_log):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import generate_hforge_corpus as corpus

    project = corpus.build_project()
    project.remove('Report')
    if not run_log:
        for name in ('Run Log, Test 1', 'Matches', 'Sine Specification', 'Sine Levels'):
            project.remove(name)
    run = add_run(project)
    project.link(*run)
    # a template draws the first of each type its basis holds, which is to be the run's
    project.set_basis('Geometry', 'Shapes', 'Channel Table', 'Photos', *run)
    basis = next(group for group in project.object_groups if group.get('role') == 'Basis')
    basis['members'] = [name for name in basis['members']
                        if not name.startswith(('Time History', 'FRF'))]
    if run_log:
        basis['members'] += ['Sine Specification', 'Sine Levels']
    histories = [name for name, held in project.items() if isinstance(held, TimeHistory)]
    for k, name in enumerate(histories):
        project.set_run_identity(name, axis='Z', run=str(k + 1), level_db=0,
                                 start=f'2026-11-02T09:{k:02d}:00')
    return project, run


def blocks(project, run):
    """Every kind of block on what this project holds, in each mode a plot has."""
    history, psds, srs, frf, coherence, octave = run[:6]
    plot = [(history, {'mode': 'curves'}), (history, {'mode': 'stage'}),
            (history, {'mode': 'scalogram'}), (history, {'mode': 'curves', 'select':
                                                         'dim:acceleration'}),
            (psds, {'mode': 'curves'}), (psds, {'mode': 'curves', 'record_caption': True}),
            (psds, {'mode': 'curves', 'specification': 'Random Specification'}),
            (psds, {'mode': 'curves', 'specification': 'Random Specification', 'grid': True}),
            (psds, {'mode': 'curves', 'specification': 'Random Specification',
                    'channel': '2Z+'}),
            (psds, {'mode': 'curves', 'specification': 'Random Specification', 'octave': 6}),
            (psds, {'mode': 'pair', 'floor': psds}), (psds, {'mode': 'ratio', 'floor': psds}),
            (octave, {'mode': 'curves'}), (coherence, {'mode': 'curves'}),
            (coherence, {'mode': 'map'}), (frf, {'mode': 'curves', 'component': 'phase'}),
            (frf, {'mode': 'curves', 'component': 'real'}),
            ('FRF', {'mode': 'curves', 'select': 'drive'}),
            (frf, {'mode': 'cmif'}), (frf, {'mode': 'stage'}),
            (srs, {'mode': 'curves', 'specification': 'Shock Specification'}),
            ('Random Specification', {'mode': 'curves'}),
            ('Shock Specification', {'mode': 'curves'}),
            ('Transient Specification', {'mode': 'curves'}),
            (history, {'mode': 'overlay', 'specification': 'Transient Specification'}),
            ('Sine Levels', {'mode': 'curves', 'specification': 'Sine Specification'}),
            ('Shapes', {'mode': 'mac'}), ('FRF', {'mode': 'curves', 'shapes': 'Shapes'})]
    out = [{'kind': 'plot', 'source': source, 'caption': f'Plot {k}', **more}
           for k, (source, more) in enumerate(plot, 1)]
    out += [{'kind': 'table', 'source': source, 'caption': f'Table of {source}'}
            for source in ('Channel Table', 'Shapes', 'Sine Levels', psds)]
    out += [{'kind': 'scene', 'geometry': 'Geometry', 'shapes': 'Shapes', 'caption': 'Modes'},
            {'kind': 'scene', 'geometry': 'Brick', 'shapes': '', 'caption': 'The brick'},
            {'kind': 'scene', 'geometry': 'Geometry', 'shapes': '', 'dofs': 'acceleration',
             'dofs_source': 'Time History', 'caption': 'The DOFs'},
            {'kind': 'photo', 'source': 'Photos', 'photo': 'setup', 'caption': 'The setup'},
            {'kind': 'pairs', 'source': 'Matches', 'caption': 'The pairs'},
            {'kind': 'verdict', 'source': 'Random Specification', 'measured': psds}]
    out += [{'kind': 'bars', 'source': source, 'measured': measured, 'mode': mode,
             'caption': f'Bars, {mode}'} for source, measured, mode in (
                 ('Random Specification', psds, 'error'), ('Random Specification', psds, 'lines'),
                 ('Shock Specification', srs, 'srs'),
                 ('Transient Specification', history, 'waveform'), (history, '', 'kurtosis'),
                 ('Sine Specification', '', 'sine'))]
    out += [{'kind': 'bars', 'source': psds, 'floor': psds, 'mode': 'snr', 'caption': 'SNR'}]
    return [{'kind': 'text', 'text': '# Every Kind\n\nLevel **0.02** and {{figure:Plot 1}}.\n\n'
             '- one\n- two'}, *out]


def add_sections(project, name):
    """The author's own words in each section a report owes."""
    for section in skeleton.SECTIONS:
        if section.key != 'identification':
            project.report_section(name, section.key,
                                   WORDS.get(section.key, f'Words of the {section.title}.'),
                                   by='A. Contact' if section.key == 'discussion' else None)


def issue(project, name):
    """Issue `name` as the shell does, with one line in place of the printed PDF."""
    if not project[name].identity.get('amends'):
        project.report_identity(name, **{**IDENTITY, 'number': f'R-{name}'})
    reports.issue(project, {'name': name, 'step': 'begin', 'anyway': True})
    path = os.path.join(sys.argv[1], 'printed.pdf')
    with open(path, 'wb') as handle:
        handle.write(b'%PDF-1.4\n')
    try:
        reports.issue(project, {'name': name, 'step': 'record', 'path': path})
    finally:
        os.remove(path)


def reports_of(project, run):
    """(name, make) of each report, `make` adding it under that name."""
    psds, srs = run[1], run[2]

    def templated(template):
        def make(name):
            project.generate_report(template, name=name)
        return make

    for template in (*TEMPLATE_BUILDERS, 'empty'):
        yield template, templated(template)

    def every(name):
        project.add(name, Report(name, blocks(project, run)))

    yield 'blocks', every

    def featured(*features, sections=False, prepare=None):
        def make(name):
            project.add(name, Report(name, [
                {'kind': 'text', 'text': '## Results\n\nThe level is 0.02.'},
                {'kind': 'plot', 'source': psds, 'caption': 'The run',
                 'specification': 'Random Specification'},
                {'kind': 'plot', 'source': srs, 'caption': 'Its response spectrum'},
                {'kind': 'table', 'source': 'Channel Table', 'caption': 'Channels'}]))
            project.report_features(name, enable=['report_identity', *features])
            if prepare:
                prepare(name)
            if sections:
                add_sections(project, name)
        return make

    def requirement(name):
        project.report_requirement(name, 'Random Specification', psds, 'Test plan TP-12',
                                   [(None, None, -3, 3)], channels=CONTROLS[:1],
                                   revision='C', grms_percent=10)

    def register(name):
        project.report_finding(name, kind='deviation', fact='A band was high.',
                               cause='A bracket.', effect='None.', approval='B. Signer',
                               status='closed')
        project.report_section(name, 'deviations', WORDS['deviations'])

    def flash(name, found=True):
        requirement(name)
        if found:
            register(name)
        else:
            project.report_section(name, 'deviations', none=True)
        project.report_flash(name, condition='No damage seen.', next_steps='A full review.',
                             report_date='within 30 days',
                             opinions=[('analyst', 'The peak looks like the bracket.')])

    def predicted(name):
        project.report_prediction(name, 'Time History PSDs', 'Predictions', level=-3.0)

    def everything(name):
        requirement(name)
        register(name)
        predicted(name)
        project.report_test_date(name, '2026-11-02')

    def runs(name):
        project.report_chronology(name)
        project.accept_chronology(name)

    base = ('skeleton_sections', 'test_requirement', 'findings')
    yield 'skeleton', featured('skeleton_sections', sections=True)
    yield 'run_sections', featured('skeleton_sections', 'run_sections', sections=True,
                                   prepare=runs)
    yield 'findings', featured('skeleton_sections', 'findings', sections=True, prepare=register)
    yield 'requirement', featured('test_requirement', prepare=requirement)
    yield 'uncertainty', featured('test_requirement', 'cross_axis', 'control_uncertainty',
                                  prepare=requirement)
    yield 'checks', featured('check_blocks')
    yield 'prediction', featured('prediction', prepare=predicted)
    yield 'index', featured('data_index')
    yield 'calibration', featured('calibration_in_date',
                                  prepare=lambda n: project.report_test_date(n, '2026-11-02'))
    yield 'captions', featured('record_captions')
    yield 'conventions', featured('plot_conventions', 'shared_decades')
    yield 'flash', featured(*base, 'flash_report', prepare=flash)
    yield 'flash_none', featured(*base, 'flash_report',
                                 prepare=lambda n: flash(n, found=False))
    yield 'all', featured(*base, 'run_sections', 'check_blocks', 'prediction', 'cross_axis',
                          'control_uncertainty', 'data_index', 'calibration_in_date',
                          'record_captions', 'plot_conventions', 'shared_decades',
                          sections=True, prepare=everything)

    def amended(name):
        every(name)
        project.report_features(name, enable=['report_identity'])
        issue(project, name)
        project.amend_report(name, [{'where': 'Page 1', 'was': '0.01', 'now': '0.02',
                                     'reason': 'A typing error.'}], revision='B')
        project.report_identity(name, issued='2026-11-04')

    yield 'amended', amended


def main():
    marks = {'default': {}, 'typed': {'marking': 'Handle with care', 'marking_color': 'red'},
             'blank': {'marking': ''}}
    for file, run_log in (('reports_issued_on_main', True),
                          ('reports_issued_on_main_plain', False)):
        project, run = build(run_log)
        wanted = [kind for kind, _make in reports_of(project, run)
                  if (kind not in PLAIN if run_log else
                                                             kind in (*PLAIN, 'flash', 'flash_none'))]
        # every generated report first: the data index lists each
        for kind, make in reports_of(project, run):
            for mark, given in marks.items() if kind in wanted else ():
                name = f'{kind} {mark}'
                make(name)
                for key, value in given.items():
                    setattr(project[name], key, value)
                project.report_features(name, enable=['report_identity'])
                issue(project, name)
        path = os.path.join(sys.argv[1], file + '.hforge')
        project.save(path)
        issued = {name: len(held.identity['record']) for name, held in project.items()
                  if isinstance(held, Report) and held.identity.get('record')}
        print(json.dumps(issued), os.path.getsize(path))


if __name__ == '__main__':
    main()
