"""The Specify guide (`docs/specify.md`) and its worked example
(`examples/specify_barc/derive_specification.py`): the example runs from end to end, the guide's
tables are its output, and the guide names every operation and finding the workspace has."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import SIM
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.specify_findings import KINDS, SEVERITIES, TITLE_OF, SpecifyFinding
from hertzforge.figure import FigureError, reading_views
from hertzforge.record import RecordError, find_chrome
from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.ops_environment import STAGE_OPERATIONS
from hertzforge.service.server import OPERATIONS

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / 'docs' / 'specify.md'
EXAMPLE = ROOT / 'examples' / 'specify_barc' / 'derive_specification.py'
#: how far a number may be from the one the guide prints, as a share of it, and the least that is
#: allowed: another platform's rounding, and one step of the last digit printed
SHARE = 0.02
NUMBER = re.compile(r'(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])')


def _example():
    spec = importlib.util.spec_from_file_location('derive_specification', EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


example = _example()


@pytest.fixture(scope='module')
def derived():
    return example.derive()


def same(printed: str, made: str) -> bool:
    """Whether two texts say the same, their numbers within rounding."""
    if NUMBER.sub('#', printed) != NUMBER.sub('#', made):
        return False
    for a, b in zip(NUMBER.findall(printed), NUMBER.findall(made), strict=True):
        step = 10.0 ** -max(len(x.partition('.')[2]) for x in (a, b)) if '.' in a + b else 0.0
        if abs(float(a) - float(b)) > max(SHARE * abs(float(a)), 1.01 * step):
            return False
    return True


def test_the_guides_tables_are_the_examples_output(derived):
    made = example.tables(*derived)
    printed = example.quoted(GUIDE.read_text(encoding='utf-8'))
    assert sorted(printed) == sorted(made)
    for name, table in made.items():
        assert same(printed[name], table), f'{name}: run the example with --guide\n{table}'


def test_a_number_that_moved_is_seen():
    assert same('| 2.26 dB at 113X+ |', '| 2.27 dB at 113X+ |')
    assert not same('| 2.26 dB at 113X+ |', '| 2.46 dB at 113X+ |')
    assert not same('| 2.26 dB at 113X+ |', '| 2.26 dB at 2303X+ |')


def test_the_specification_covers_its_limit_and_is_marked_simulated(derived):
    session, results = derived
    one, project = results['one'], session.project
    limit, final = project[one['limit']], project[one['final']]
    assert final.source == limit.source == SIM
    over, lines = [], []
    for low, high, level in zip(*limit.bin_bounds(), limit.ordinate[0].real, strict=True):
        low, high = max(low, example.BAND_HZ[0]), min(high, example.BAND_HZ[1])
        if high <= low:
            continue
        f = np.geomspace(low, high, 20001)
        held = np.exp(np.interp(np.log(f), np.log(final.abscissa),
                                np.log(final.ordinate[0].real)))
        over.append(10 * np.log10(np.trapezoid(held, f) / (high - low) / level))
        lines.append(10 * np.log10(held[10000] / level))
    # the margin is 3 dB, and over each band the profile's mean square is not under the limit's
    assert min(over) >= 3.0 - 1e-4
    assert max(lines) <= 3.0 + float(one['shape']['Most over the limit']) + 1e-6


def test_the_lost_samples_cost_frames_and_the_derivation_replays(derived):
    _session, results = derived
    reduced = {row[0]: row for row in results['one']['Descent']['reduced']
               if row[2] == results['one']['gauge']}
    # the frames there are, then those used
    assert reduced['Descent 1 Screened'][4] == reduced['Descent 1 Screened'][3]
    assert int(reduced['Descent 2 Screened'][4]) < int(reduced['Descent 2 Screened'][3])
    # the end band the records only partly fill, the level held flat past the last whole one and the
    # samples Descent 2 lost, which is a caution
    assert results['one']['after']['Open findings'] == '4'    # and no time on test
    assert results['one']['replay']['Result'].startswith('Every step gave what was recorded')


def test_the_mapping_stops_where_its_check_fails_and_is_near_the_truth_below(derived):
    several = derived[1]['several']
    for check, true in zip(several['checks'], several['true_db'], strict=True):
        assert [row[1] for row in check] == ['Pass', 'Pass', 'Pass', 'Fail']
        assert len(true) == 3
        assert all(worst < example.ALLOWED_DB for _band, worst, _mean in true)


def test_the_guide_names_every_operation_and_finding():
    guide = ' '.join(GUIDE.read_text(encoding='utf-8').split())
    titles = {op.id: op.title for op in OPERATIONS}
    offered = {titles[each.op]
               for stage in STAGE_OPERATIONS.values() for each in stage}
    assert not sorted(title for title in offered if title not in guide)
    named = {each[0] for each in KINDS.values()} | set(TITLE_OF.values())
    assert not sorted(title for title in named if title not in guide)


def test_shape_profile_is_said_to_be_never_under_only_a_limit_at_lines():
    """Held to each band's mean square, it may dip under a corner of a limit given in bands, so
    the flat claim is made of a limit at lines alone, wherever the operation is described."""
    (summary,) = [op.summary for op in OPERATIONS if op.id == 'project.shape_profile']
    (row,) = [line for line in GUIDE.read_text(encoding='utf-8').splitlines()
              if line.startswith('| Shape Profile |')]
    skill = ROOT / 'skills/hertzforge-specify/references/specify-operations.md'
    (listed,) = [line for line in skill.read_text(encoding='utf-8').splitlines()
                 if line.startswith('Shape Profile. ')]
    for text in (summary, row, listed):
        assert ('It is never under a limit given line by line; it meets a limit given in bands by '
                'the reading chosen, each band\'s mean square or its steps.') in text
        assert len(re.findall(r'\b(?:never|nowhere|not) under\b', text)) == 1


#: a name of the code: an operation's id, or a param's or a setting's key
CODE = re.compile(r'project\.[a-z_]+|(?<![\w./])[a-z]+(?:_[a-z0-9]+)+(?![\w./])')
#: the columns the shell reads and does not print, each beside one with the same in words
FOR_THE_SHELL = {('Stages', 'Operations'), ('Stages', 'Opens on'),
                 ('Who chose each value', 'Value'), ('Who chose each value', 'Param'),
                 ('Sources each operation opens with', 'Operation'),
                 ('What bringing it up to date runs', 'Operation'),
                 ('Values kept from earlier steps', 'Operation'),
                 ('What issuing asks', 'Param')}


def code_in(views) -> list[tuple[str, str, str]]:
    """(view, column, text) of every cell a person reads that holds a name of the code."""
    out = []
    for view in views:
        if view['view'] == 'reading':
            cells = [('', text) for row in view['rows']
                     for text in (row['label'], row['value'])]
        elif view['view'] == 'table':
            cells = [(column, text) for row in view['rows']
                     for column, text in zip(view['columns'], row, strict=True)
                     if (view['title'], column) not in FOR_THE_SHELL
                     # the id beside the operation's title, in Done, and the id of the form that
                     # does the step again, which the shell opens
                     and not (column in ('Operation', 'Again') and 'Done' in view['columns'])]
        else:
            cells = []
        out += [(view['title'], column, text) for column, text in cells
                # a number is written at display precision by the shell
                if isinstance(text, str) and (CODE.search(text) or re.search(r'\d\.\d{12}|^[\[{]', text))]
    return out


def test_no_name_of_the_code_and_no_raw_value_is_in_what_a_person_reads(derived, tmp_path):
    session, results = derived
    for op, views in session.views.items():
        assert not code_in(views), op
    saved = tmp_path / 'example.hforge'
    session.project.save(saved)
    final = results['one']['final']
    given = {'project.issue_to_random': {'specification': final},
             'project.issue_to_mixed': {'specification': final},
             'project.derivation_stages': {'derivation': example.ONE},
             'project.start_derivation': {'environment': example.LIFE, 'event': 'Cruise'},
             'project.replay_derivation': {'derivation': example.ONE},
             'project.run_all_stages': {'derivation': example.OTHER}}
    answered = set()
    for op in OPERATIONS:
        if op.workspace != 'specify':
            continue
        params = {param.name: 'Example' if param.type == 'string' else
                  param.options[0].value if param.options else 2 for param in op.params
                  if param.default is REQUIRED and not param.options_from}
        try:
            views = reading_views(op.id, Project.open(saved), **params | given.get(op.id, {}))
        except FigureError as refusal:
            # a refusal opens with the id of what was asked for; what follows is for a person
            assert 'project.' not in str(refusal).removeprefix(f'{op.id}: '), op.id
            continue
        assert not code_in(views), op.id
        answered.add(op.id)
    assert answered >= set(given)


def test_a_finding_of_the_example_gives_one_size_in_one_way(derived):
    read = 0
    for step in (step for obj in derived[0].project.values() if isinstance(obj, DerivationRecord)
                 for step in obj.steps):
        for held in (each for entry in step.get('quality', ()) for each in entry.get('findings') or ()):
            found = SpecifyFinding.from_dict(held)
            if found.unit != 'dB' or found.measured is None:
                continue
            read += 1
            near = [said for said in re.findall(r'(-?\d+(?:\.\d+)?) dB', found.describe())
                    if abs(abs(float(said)) - abs(found.measured)) < 0.05]
            assert len({f'{abs(float(said)):.4f}' for said in near}) == 1, found.describe()
            if found.limit is not None:
                assert f'against {found.limit:.4g} dB' in found.describe()
    assert read > 2


@pytest.mark.parametrize('changed', ['a channel', 'the size'])
def test_a_replay_that_differs_says_so_in_words(derived, tmp_path, changed):
    saved = tmp_path / 'example.hforge'
    derived[0].project.save(saved)
    project = Project.open(saved)
    source = project[next(iter(project[example.ONE].inputs()))]
    if changed == 'a channel':
        first, *others = map(str, source.response_dof)
        source.response_dof = ['4999X+', *others]
    else:
        source.ordinate = np.asarray(source.ordinate) * 1.001
    views = reading_views('project.replay_derivation', project, derivation=example.ONE)
    assert not code_in(views)
    steps = next(view for view in views if view['title'] == 'Steps')
    why = ' '.join(row[steps['columns'].index('Why')] for row in steps['rows'])
    assert '[' not in why.replace('at [', '') and not re.search(r'\d\.\d{8}|[a-z]/[a-z]', why), why
    assert (f'its channels: 1 of {len(others) + 1} changed: {first}, now 4999X+'
            if changed == 'a channel' else 'its values') in why


def test_the_guides_links_and_pictures_are_there():
    def heads(page):
        return {re.sub(r'[^\w\s-]', '', head).strip().lower().replace(' ', '-')
                for head in re.findall(r'^#+ (.+)$', page.read_text(encoding='utf-8'),
                                       re.MULTILINE)}

    text = GUIDE.read_text(encoding='utf-8')
    for target in re.findall(r'\]\(([^)]+)\)', text):
        page, _, head = target.partition('#')
        page = GUIDE.parent / page if page else GUIDE
        assert page.is_file(), target
        assert not head or head in heads(page), target
    for named in re.findall(r'`((?:docs|examples)/[\w./-]+)`', text):
        assert (ROOT / named).is_file(), named
    assert set(re.findall(r'screenshots/(specify-example-[\w-]+\.png)', text)) == set(
        example.FIGURES)


@pytest.mark.slow
def test_the_figures_are_drawn(derived, tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    example.write_figures(tmp_path, *derived)
    for name in example.FIGURES:
        assert (tmp_path / name).read_bytes().startswith(b'\x89PNG')


def test_the_steep_segments_are_a_look_that_a_person_accepts_with_a_reason(derived):
    session, results = derived
    (row,) = results['one']['steep']
    assert results['one']['before'] == {
        'Can be issued': 'No: 1 finding to settle first', 'Open findings': '6'}, 'no check yet'
    assert results['one']['after']['Can be issued'] == 'Nothing found stands in the way'
    assert row[1] == SEVERITIES['look'] and row[5] == 'Yes'      # it can be accepted
    record = session.project[example.ONE]
    shaped = next(step for step in record.steps if step['operation'] == 'project.shape_profile')
    kinds = {f['kind']: f for entry in shaped['quality'] for f in entry.get('findings', ())}
    # the level held past the data is said beside it, to be read
    assert set(kinds) == {'ends_held', 'profile_slope'}
    found = kinds['profile_slope']
    assert found['severity'] == 'look'
    assert found['measured'] == pytest.approx(49.2, abs=0.1)
    assert any(band == pytest.approx([211.3, 237.1], abs=0.1) for band in found['bands'])
    (accepted,) = record.acceptances
    assert (accepted['finding'], accepted['text']) == (row[2], example.STEEP_KEPT)
    # the guide names the segment's breakpoints and that a look does not block
    guide = ' '.join(GUIDE.read_text(encoding='utf-8').split())
    assert '49.2 dB per octave between the breakpoints at 211.3 and 237.1 Hz' in guide
    assert 'a look does not block the issue' in guide


@pytest.mark.parametrize(('rule', 'said', 'least'), [
    ('mean_square', '49.2', '35.2'), ('steps', '75.8', '41.1')])
def test_more_breakpoints_are_as_steep_and_a_wider_overshoot_is_gentler(
        derived, rule, said, least):
    session, results = derived
    limit = session.project[results['one']['limit']]
    band = {'low': example.BAND_HZ[0], 'high': example.BAND_HZ[1], 'hold_ends': True}
    scratch = example.Session()
    scratch.project.add('Limit', limit)
    scratch.run('new_environment', name='Life')
    scratch.run('add_environment_event', environment='Life', event='Descent', kind='random',
                duration_s=1.0)

    def shaped(name, **given):
        scratch.run('start_derivation', environment='Life', event='Descent', name=name)
        (made,) = scratch.run('shape_profile', derivation=name, limit='Limit', shape='lines',
                              keep=True, band_rule=rule, **band, **{'max_breakpoints': 12, **given})
        spec = scratch.project[made]
        return max((abs(slope) for _low, _high, slope in
                    example.steep_segments(spec.abscissa, spec.ordinate[0].real)), default=0.0)
    steepest = shaped('As it is')
    assert shaped('More', max_breakpoints=20, max_overshoot_db=1.0) > 0.99 * steepest
    wider = shaped('Wider', max_overshoot_db=8.0)
    assert (steepest, wider) == (pytest.approx(float(said), abs=0.1),
                                 pytest.approx(float(least), abs=0.1))
    # which the guide says
    guide = ' '.join(GUIDE.read_text(encoding='utf-8').split())
    assert said in guide and least in guide


def test_the_guide_says_where_the_workspace_is_and_how_to_take_it_out_before_anything_else():
    text = ' '.join(GUIDE.read_text(encoding='utf-8').split())
    opening = text[:text.index('## What It Is For')]
    for words in ('Show the Specify workspace', 'version number at the bottom left',
                  'To take it out of the list'):
        assert words in opening, words
