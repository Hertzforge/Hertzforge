"""Reports on the connection's project: the report, built from
a starter template bound to the project's objects, shown as the page the
core writes, and saved as a file (`report.*`).

The page is the core's own (`report.render_html`): one HTML document with
its stylesheet, data and viewers inline and nothing loaded from a
network, so the shell shows it in a sandboxed frame exactly as a reader
of the exported file sees it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from hertzforge.io.atomic import replacing
from hertzforge.report import points_file

from .exports import refuse_stale_report
from .protocol import bad_request, core_refusals, not_found, refused

REPORT_METHODS = ('report.templates', 'report.generate', 'report.render', 'report.views', 'report.export',
                  'report.editor', 'report.operate', 'report.print', 'report.issue')

#: the steps of an issue: the page that says issued is printed by the shell
#: between `begin` and `record`
ISSUE_STEPS = ('begin', 'record', 'cancel')

#: a report waiting for its PDF, by the report object: the status it will
#: carry and the page the shell prints. The report stays as it was until
#: `record`, so a save in between writes nothing that was not recorded.
_PENDING: dict[int, tuple[str, str, dict[str, Any]]] = {}

#: run first by the page printed: it draws its figures at print
#: resolution (the page's `#print`), then asks for the print dialog once
#: they are drawn
_PRINTS = ("<script>history.replaceState(null, '', '#print');</script>",
           "<script>addEventListener('load', () => setTimeout(() => print(), 600));</script>")
#: what makes the shell's viewer page a page to print: it asks for the print
#: dialog once its figures are drawn (`ReportViewer`)
PRINT_FLAG = '<meta name="hertzforge-print" content="1" />'

#: the starter templates and their labels, in the order the Report module
#: lists them; 'run' is the template of the test the project's run record is
#: a run of (`core.report.TEST_TEMPLATES`), and 'empty' starts blank
TEMPLATE_LABELS = (('modal', 'Modal test'), ('random', 'Random vibration'), ('shock', 'Shock'),
                   ('transient', 'Transient and TWR'),
                   ('sine', 'Sine sweep'),
                   ('sysid', 'System identification'), ('mimo', 'MIMO random'),
                   ('model', 'Model'), ('specify', 'Specification'),
                   ('specify_sheet', 'Specification sheet'), ('signals', 'Signals'),
                   ('mixed_mode', 'Mixed Mode'), ('explorer', 'Explorer run'),
                   ('recorder', 'Recording'), ('mimo_shock', 'MIMO shock'),
                   ('article_model', 'Article model'),
                   ('run', "The recorded run's test"), ('empty', 'Empty'))
TEMPLATES = tuple(template for template, _label in TEMPLATE_LABELS)

#: each analysis module's own template, by its workspace; a module not here
#: (Acquire & Control, which goes by its test, and Report) starts from 'modal'
MODULE_TEMPLATES = {'modal': 'modal', 'random': 'random', 'shock': 'shock',
                    'transient': 'transient', 'sine': 'sine', 'sysid': 'sysid',
                    'geometry': 'model', 'specify': 'specify', 'signals': 'signals',
                    'simulate': 'random'}

#: the modules whose report is not a test's (a model, a specification): a project
#: holding a run record keeps their own template. Signals is not one: a run opens there
NOT_A_TEST = ('geometry', 'specify')

THEMES = ('light', 'dark')


def _report(project: Any, params: Mapping[str, Any], method: str) -> str:
    from hertzforge.core.report import Report

    name = params.get('name')
    if not isinstance(name, str) or not name:
        raise bad_request(f'{method} needs "name", a report\'s name')
    if name not in project:
        raise not_found(f'the project has no object named {name!r}')
    if not isinstance(project[name], Report):
        raise refused(f'{name} is not a report')
    return name


def default_template(project: Any, module: str | None, test: str | None = None) -> str:
    """The template the Report module starts from, after `module` (the
    workspace the person came from) and, from Acquire & Control, `test`
    (its test, by the name a run's manifest gives it). A project holding a
    run record starts from 'run', except from a module whose report is not
    a test's. One that holds article models and nothing else starts from
    theirs. A test or a module with no template of its own starts from
    'modal'."""
    from typing import get_args

    from hertzforge.core.article_model import ArticleModel
    from hertzforge.core.report import TEST_TEMPLATES, Report
    from hertzforge.core.run_record import RunRecord
    from hertzforge.core.test_setup import MODULES

    from .descriptors import Workspace

    if module is not None and module not in get_args(Workspace):
        raise bad_request(f'report.templates "module" is one of {", ".join(get_args(Workspace))}')
    if test is not None and test not in MODULES:
        raise bad_request(f'report.templates "test" is one of {", ".join(MODULES)}')
    if module not in NOT_A_TEST and any(isinstance(obj, RunRecord) for obj in project.values()):
        return 'run'
    measured = [obj for obj in project.values() if not isinstance(obj, Report)]
    if measured and all(isinstance(obj, ArticleModel) for obj in measured):
        return 'article_model'
    if module == 'acquire':
        return TEST_TEMPLATES.get(test or '', 'modal')
    return MODULE_TEMPLATES.get(module or '', 'modal')


def templates(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`report.templates`: the starter templates as `[template, label]`
    pairs, the one Generate Report starts from (`default_template`), and
    the project's runs, any of which the 'run' template can be of."""
    return {'templates': [list(pair) for pair in TEMPLATE_LABELS],
            'default': default_template(project, params.get('module'), params.get('test')),
            'runs': runs(project)}


def runs(project: Any) -> list[dict[str, str]]:
    """The runs the project holds, by run record, each with its test, its title and the name of
    its group (the run's folder): the most recent last, which is the one offered until another
    is chosen."""
    from hertzforge.core.run_record import RunRecord
    from hertzforge.report.run_records import field_value, newest_first

    held = {name: obj for name, obj in project.items() if isinstance(obj, RunRecord)}
    out = []
    for name in reversed(newest_first(held)):
        group = next((each['name'] for each in project.object_groups if name in each['members']), name)
        title = str(held[name].manifest.get('title') or '').strip()
        out.append({'name': name, 'label': ', '.join(dict.fromkeys(
            filter(None, (field_value(held[name], 'test_type'), title, group))))})
    return out


def generate(project: Any, params: Mapping[str, Any]) -> str:
    """`report.generate`: a report built from `template`, bound by type to
    the project's objects (`Project.generate_report`); its name. `specification`
    names the one a Specification report is of, every issued one when it is not given, or a
    Specification sheet, the only issued one when it is not. `revision` is the letter of the
    revision of it wanted. A Specification report or sheet given no name is called what it is, and the report of a
    `run` is called by that run."""
    template = params.get('template', 'modal')
    if template not in TEMPLATES:
        raise bad_request(f'report.generate "template" is one of {", ".join(TEMPLATES)}')
    name = params.get('name', 'Report')
    if not isinstance(name, str) or not name.strip():
        raise bad_request('report.generate "name" is a name')
    specification = params.get('specification')
    if specification is not None and not isinstance(specification, str):
        raise bad_request('report.generate "specification" is the name of one')
    revision = params.get('revision')
    if revision is not None and not isinstance(revision, str):
        raise bad_request('report.generate "revision" is the letter of one')
    run = params.get('run')
    if run is not None and (not isinstance(run, str) or template != 'run'):
        raise bad_request('report.generate "run" is the name of a run record, for the "run" template')
    if template == 'run':
        template = run_template(project, run)
        if run is not None and name.strip() == 'Report':
            # several runs' reports are told apart by the run each is of
            name = 'Report of ' + next((each['name'] for each in project.object_groups
                                        if run in each['members']), run)
    with core_refusals():
        return project.generate_report(template, name=name.strip(),
                                       specification=specification or None,
                                       revision=(revision or '').strip().upper() or None,
                                       run=run)


def run_template(project: Any, run: str | None = None) -> str:
    """The template of the test the run record `run` is a run of, or the
    project's run record; refused when no run has the name, when the project holds no run record, or records of runs of
    different tests, or a test with no template of its own."""
    from hertzforge.core.report import TEST_TEMPLATES
    from hertzforge.core.run_record import RunRecord
    from hertzforge.report.run_records import TEST_TYPES

    held = {name: obj.test for name, obj in project.items() if isinstance(obj, RunRecord)}
    if run is not None and run not in held:
        raise refused(f'the project holds no run named {run}; choose one of its runs')
    tests = sorted(set(held.values()) if run is None else {held[run]})
    if not tests:
        raise refused('the project holds no run record, so no test names its template; '
                      'choose a template')
    if len(tests) > 1:
        said = ', '.join(TEST_TYPES.get(test, test or 'an unnamed test') for test in tests)
        raise refused(f'the project holds runs of {said}; choose the run the report is of')
    if tests[0] not in TEST_TEMPLATES:
        raise refused(f'a {tests[0] or "unnamed"} run has no template of its own; '
                      'choose a template')
    return TEST_TEMPLATES[tests[0]]


def render(project: Any, params: Mapping[str, Any], method: str = 'report.render',
           units: Any = None) -> str:
    """The report `name` as the HTML page the core writes, in `theme` and
    the unit system `units` (the core's default when None)."""
    from hertzforge.report import render_html
    from hertzforge.report.standing import marked

    name = _report(project, params, method)
    theme = params.get('theme')
    if theme is not None and theme not in THEMES:
        raise bad_request(f'{method} "theme" is light or dark')
    return render_html(marked(project[name], project), project, units, object_groups=project.object_groups,
                       theme=theme)


def page_views(project: Any, params: Mapping[str, Any], units: Any = None) -> dict[str, Any]:
    """The report `name` as the shell's own page draws it
    (`report.views.page_blocks`): its title and marking, each drawn
    block as text, an unbound slot, or a figure's protocol views, in the
    unit system `units`, and the `[label, caption]` of every numbered
    figure and table, which a text block may reference
    (`{{figure:...}}`)."""
    from hertzforge.report.standing import marked
    from hertzforge.report.views import page_blocks, page_style

    name = _report(project, params, 'report.views')
    report = marked(project[name], project)
    labels: list[tuple[str, str]] = []
    blocks = page_blocks(report, project, units, object_groups=project.object_groups,
                         labels=labels)
    return {'name': name, 'title': report.title, 'marking': report.marking,
            'css': page_style(report, project), 'blocks': blocks,
            'references': [[label, caption] for label, caption in labels]}


def _anyway(params: Mapping[str, Any], method: str) -> bool:
    anyway = params.get('anyway', False)
    if not isinstance(anyway, bool):
        raise bad_request(f'{method} "anyway" is true or false')
    return anyway


def export_checks(project: Any, name: str) -> dict[str, Any]:
    """What is asked about before a report leaves the project: with
    skeleton sections on, the sections (a flash report's parts) the report
    still owes; with the data index on, every indexed file hashed again and
    those that do not match the checksum indexed, each with what the check
    found. `{'owed': [...], 'index': [{'name', 'status'}]}`, both empty
    when nothing is asked."""
    from hertzforge.core.data_index import MATCHES
    from hertzforge.report.data_index import CHECK_WORDS
    from hertzforge.report.data_index import FEATURE as INDEX
    from hertzforge.report.features import enabled
    from hertzforge.report.skeleton import FEATURE as SKELETON

    report = project[name]
    features = enabled(report)
    owed = list(project.report_check(name)) if SKELETON in features else []
    astray: list[dict[str, str]] = []
    if INDEX in features:
        try:
            project.verify_data_index()
        except OSError as error:
            raise refused(f'the data index could not be checked: {error}') from None
        astray = [{'name': entry.name, 'status': CHECK_WORDS[entry.status]}
                  for entry in project.data_index if entry.status != MATCHES]
    return {'owed': owed, 'index': astray}


def _written_note(project: Any, name: str) -> str:
    """What a page just written does not say on its face: the blocks left
    out as unbound, and what the check of the data index found."""
    from hertzforge.report.data_index import FEATURE as INDEX
    from hertzforge.report.data_index import checked
    from hertzforge.report.features import enabled

    report = project[name]
    count = len(report.unbound(project, project.object_groups))
    said = [f'{count} unbound block{"s" * (count != 1)} left out.'] if count else []
    if INDEX in enabled(report) and len(project.data_index):
        said.append(checked(project.data_index))
    return ' '.join(said)


def export(project: Any, params: Mapping[str, Any], units: Any = None) -> dict[str, Any]:
    """`report.export`: the page written to `path` (`.html` added when it
    has another suffix); `{'path'}`, the path written. Written beside the
    target and renamed over it, so a failed write leaves an earlier file
    whole. First the checks (`export_checks`): a report that still owes
    sections or whose indexed files do not all match is not written unless
    `anyway`; the answer then carries `owed` and `index` and no `path`, for
    the shell to ask "Export anyway?". The page is the one printed and
    issued, and refused when the report was issued and has changed since.
    Written, the answer's `note` says what the page leaves out and what the
    check found (`_written_note`), and `files` has the table files of a
    specification of more points than a report prints (`report.points_file`)."""
    from hertzforge.report.standing import now

    name = _report(project, params, 'report.export')
    refuse_stale_report(project, name)
    path = params.get('path')
    if not isinstance(path, str) or not path.strip():
        raise bad_request('report.export needs "path", where to write the page')
    path = os.path.expanduser(path.strip())
    if not path.lower().endswith(('.html', '.htm')):
        path += '.html'
    checks = export_checks(project, name)
    if (checks['owed'] or checks['index']) and not _anyway(params, 'report.export'):
        return {'path': None, **checks}
    with core_refusals():
        beside = points_file.files(project[name], project, path)
        html = project._viewer_export(name, units, path=path)
    try:
        with core_refusals():
            beside = points_file.write(beside)
        with replacing(path) as partial, open(partial, 'w', encoding='utf-8') as handle:
            handle.write(html)
    except OSError as error:
        raise refused(f'could not write {path}: {error.strerror or error}') from None
    note = [_written_note(project, name), *(f'{each}: it says so on every page.' for each in now(
        project[name], project)), *(
        f'Its points are in {os.path.basename(each)}, beside it.' for each in beside)]
    return {'path': path, 'owed': [], 'index': [], 'note': ' '.join(filter(None, note)),
            **({'files': beside} if beside else {})}


def _selected(params: Mapping[str, Any], method: str) -> int | None:
    selected = params.get('selected')
    if selected is not None and (isinstance(selected, bool) or not isinstance(selected, int)):
        raise bad_request(f'{method} "selected" is a block index, or null')
    return selected


def edit_page(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`report.editor`: the report editor's pane for the selection
    (`report_editor.editor`)."""
    from . import report_editor

    name = _report(project, params, 'report.editor')
    return report_editor.editor(project, name, _selected(params, 'report.editor'))


def operate(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`report.operate`: one of the editor's operations, kept with who asked
    for it (`report.identity.record_edit`) and said in the journal, then the
    pane again with the block it leaves selected."""
    from . import report_editor

    name = _report(project, params, 'report.operate')
    _selected(params, 'report.operate')
    selected = report_editor.operate(project, name, params)
    report_editor.record(project, name, params, selected)
    return report_editor.editor(project, name, selected)


def _printable(page: str) -> str:
    """`page` asking for the print dialog once its figures are drawn."""
    if '<script id="report-data"' in page:
        return page.replace('<head>', '<head>\n\t\t' + PRINT_FLAG, 1)
    head, body = _PRINTS
    page = page.replace('<head>', '<head>' + head, 1)
    return page.replace('</body>', body + '</body>', 1)


def _in_browser(page: str, name: str) -> str:
    """`page` written to the temporary folder as `<name>.html` and opened in this
    machine's default browser, which prints it (the page asks for the dialog
    itself). Returns the file's path.

    The desktop app's web view does not print a page that asks to be (WebKit
    leaves `window.print()` to the app embedding it), so the app's Issue, which
    needs the page printed to a PDF, has its own analysis service, on the same
    machine, open the page where printing works. The app offers no Print for a
    plain report: its saved HTML file, opened in a browser, does the same."""
    import re
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.gettempdir()) / 'Hertzforge print'
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[^\w ().-]', '_', name).strip().strip('.') or 'Report'
    path = folder / f'{stem}.html'
    path.write_text(page, encoding='utf-8')
    _open_file(str(path), sys.platform, subprocess)
    return str(path)


def _open_file(path: str, platform: str, subprocess: Any) -> None:
    """Open `path` with the system's handler for it, without waiting."""
    if platform == 'darwin':
        subprocess.Popen(['open', path])
    elif platform.startswith('win'):
        os.startfile(path)  # the system's own handler for an .html file (Windows only)
    else:
        subprocess.Popen(['xdg-open', path])


def _delivered(page: str, name: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """The printable page as the answer carries it: `html`, and with `browser`
    true the page opened in the browser too and its `opened` path."""
    printable = _printable(page)
    if params.get('browser') is True:
        return {'html': printable, 'opened': _in_browser(printable, name)}
    return {'html': printable}


def print_page(project: Any, params: Mapping[str, Any], units: Any = None) -> dict[str, Any]:
    """`report.print`: the reader's page, light, as it is printed: drawn at
    print resolution and asking for the print dialog once its figures are
    drawn, where the reader saves a PDF. Its print stylesheet carries the
    margins the identity rides in (`report.identity.MARGINS`). `{'html',
    'owed', 'index'}`. First the checks an export makes (`export_checks`):
    unless `anyway`, a report that owes sections or whose indexed files do
    not all match answers with them and `html` null, for the shell to ask.
    With `browser` true the page is also opened in the default browser, which
    prints it, and its path is `opened` (`_in_browser`). `note`, where there
    is one, is what a person is told: that the specification is superseded,
    or that its points are in a file only a save writes. Refused when the
    report was issued and has changed since."""
    from hertzforge.report.standing import now

    name = _report(project, params, 'report.print')
    refuse_stale_report(project, name)
    checks = export_checks(project, name)
    if (checks['owed'] or checks['index']) and not _anyway(params, 'report.print'):
        return {'html': None, **checks}
    with core_refusals():
        page = project._viewer_export(name, units)
    note = [f'{each}: it says so on every page.' for each in now(project[name], project)]
    if any('points_file' in each for each in project[name].blocks):
        note.append('Printing writes no table file of its points: Save as Web Page does.')
    return {**_delivered(page, name, params), 'owed': [], 'index': [],
            **({'note': ' '.join(note)} if note else {})}


def issue(project: Any, params: Mapping[str, Any], units: Any = None) -> dict[str, Any]:
    """`report.issue`, in three steps around the print the shell makes.
    `begin` checks the report can be issued (`issue_ready`) and gives the
    page to print, which says issued, opened in the browser as well with
    `browser` true; the report itself is unchanged.
    `record` reads the PDF printed from it at `path`, records the issue
    with the SHA-256 of the PDF and of the page (`record_issue`), which is
    what makes the report issued, and gives the record's entry. `cancel`
    forgets the page."""
    from hertzforge.report.identity import issue_ready, mark_issued, record_issue, unmark

    name = _report(project, params, 'report.issue')
    report = project[name]
    step = params.get('step')
    if step not in ISSUE_STEPS:
        raise bad_request(f'report.issue "step" is one of {", ".join(ISSUE_STEPS)}')
    if step == 'begin':
        refuse_stale_report(project, name)
        _PENDING.pop(id(report), None)
        with core_refusals():
            status = issue_ready(report, project, project.object_groups)
        # the files hashed again, and an issue of a report whose files do
        # not all match is asked about
        checks = export_checks(project, name)
        if checks['index'] and not _anyway(params, 'report.issue'):
            return {'index': checks['index']}
        from hertzforge.report.standing import marked
        from hertzforge.report.viewer import viewer_html

        before = mark_issued(report, status, project)
        try:
            page = viewer_html(report, project, units, object_groups=project.object_groups,
                               theme='light')
        finally:
            unmark(report, before)
        # the details the page was written with: a word changed before it is printed is not in it
        _PENDING[id(report)] = (status, page, dict(project.details))
        shown = marked(report, project)
        if shown is not report:
            # the record is of the report as it is; what is handed on says how it stands
            before = mark_issued(shown, status, project)
            try:
                page = viewer_html(shown, project, units, object_groups=project.object_groups,
                                   theme='light')
            finally:
                unmark(shown, before)
        return {**_delivered(page, name, params), 'status': status}
    pending = _PENDING.get(id(report))
    if pending is None:
        raise refused(f'{name} is not waiting to be issued; begin the issue first')
    if step == 'cancel':
        _PENDING.pop(id(report))
        return {}
    path = params.get('path')
    if not isinstance(path, str) or not path.strip():
        raise bad_request('report.issue record needs "path", the PDF printed from the page')
    path = os.path.expanduser(path.strip())
    try:
        with open(path, 'rb') as handle:
            pdf = handle.read()
    except OSError as error:
        raise refused(f'could not read {path}: {error.strerror or error}') from None
    if not pdf.startswith(b'%PDF'):
        raise refused(f'{path} is not a PDF; save the printed page as PDF')
    with core_refusals():
        beside = points_file.files(report, project, path)
        written = points_file.write(beside)
    status, page, details = _PENDING.pop(id(report))
    mark_issued(report, status, project, details)
    return {'entry': record_issue(report, page, pdf, os.path.basename(path)),
            **({'files': written} if written else {})}
