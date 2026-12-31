"""What rests on something its derivation has made again leaves the project by no route: no seed of
any test module, no operation that issues to one, no report, no entry of a test series."""

from __future__ import annotations

import copy
import functools

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import made_from
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import Specification, TimeHistory, TransientSpecification
from hertzforge.core.derivation import DerivationRecord, stale_in
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.report import Report
from hertzforge.core.test_series import TestSeries
from hertzforge.core.wording import unmarked
from hertzforge.io import seeds
from hertzforge.service import agent_levels, exports, projects, reports
from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import specify_projects as specify
from . import specify_states as st
from .specify_clients import Client
from .specify_states import RECORD, ask, done, flat, life_of
from .test_seeds import SOURCES, TONES_OF

MODULES = tuple(seeds.FILLS)


def made(module, tones_apart=False):
    """A derivation that makes what `module` is seeded from out of a limit, and its tones."""
    name, make = SOURCES[module]
    project, spec = life_of(flat(1.0)), make()
    if type(spec) is TimeHistory:
        spec = TransientSpecification(spec.abscissa, spec.ordinate, response_dof=spec.response_dof,
                                      ordinate_dim=spec.ordinate_dim,
                                      ordinate_unit=spec.ordinate_unit)
    tones = ['Tones'] if module in TONES_OF else []
    if tones:
        project.add('Tones', TONES_OF[module]())
    project.add(name, spec)
    limited(project, 2.0, 'Limit')
    if tones_apart:
        limited(project, 3.0, 'Tones Limit', 'other')
        step(project, 'project.lift_tones', ['Tones Limit'], tones)
        tones = []
    step(project, 'project.shape_profile', ['Limit'], [*tones, name])
    return project, name


def step(project, operation, reads, produced, stage='shape'):
    project.append_step('Record', stage, operation, {}, {}, reads, produced)


def limited(project, level, name, how='limit'):
    project[name] = flat(level)
    project.append_step('Record', 'combine', 'project.combine_sources', {'statistic': how},
                        {'statistic': 'person'},
                        ['S1'] if how == 'limit' else ['Limit'], [name])


def answered(run):
    """What a route said when it refused; None when it did not."""
    try:
        run()
    except (ProtocolError, ValueError) as error:
        return getattr(error, 'message', None) or str(error)
    return None


def routes(project, name, module):
    """Every way the product leaves the project, by name."""
    state = projects.OpenProject(project)
    asked = {'name': name, 'module': module,
             **({'tones': 'Tones'} if module in TONES_OF else {})}
    row = next(each for each in projects.seeds(state, {'module': module})['seeds']
               if each['name'] == name)

    def issue_to():
        said = ask(project, f'issue_to_{module}', specification=name)
        if said.kind != 'ok':
            raise ValueError(said.said)

    return {
        'seed': answered(lambda: seeds.discard(seeds.seed(project, name, module,
                                                          tones=asked.get('tones')))),
        'project.seed': answered(lambda: seeds.discard(projects.seed(state, asked))),
        'project.seeds': row.get('refused'),
        'issue_to': answered(issue_to),
        'series': answered(lambda: TestSeries('Life').add(project, name)),
        'report': answered(lambda: reports.generate(project, {
            'template': 'specify', 'specification': name})),
        'sheet': answered(lambda: reports.generate(project, {
            'template': 'specify_sheet', 'specification': name})),
    }


@pytest.mark.parametrize('module', MODULES)
def test_no_route_takes_a_product_whose_earlier_stage_was_done_again(module):
    project, name = made(module)
    assert not stale_in(project, name)
    fresh = routes(project, name, module)
    assert {key: fresh[key] for key in ('seed', 'project.seed', 'project.seeds', 'report')} == \
        dict.fromkeys(('seed', 'project.seed', 'project.seeds', 'report'))
    limited(project, 50.0, 'Limit Again')
    (found,) = stale_in(project, name)
    assert 'is stale: it rests on Limit' in found
    for route, said in routes(project, name, module).items():
        assert said is not None and found in unmarked(said), (route, said)
    said = ask(project, 'issue_derivation', with_open=True, specification=name, by='A. Person', **RECORD)
    assert said.kind == 'refused' and found in unmarked(said.said)
    # nobody can accept it, and an acceptance a record already holds opens no route
    said = ask(project, 'accept_derivation_finding', finding=found, by='A. Person', **RECORD)
    assert said.kind == 'refused' and 'nobody can accept' in said.said
    project['Record'].accept(found, 'A. Person', 'It does not matter')
    for route, said in routes(project, name, module).items():
        assert said is not None and found in unmarked(said), (route, said)
    said = ask(project, 'issue_derivation', with_open=True, specification=name, by='A. Person', **RECORD)
    assert said.kind == 'refused' and found in unmarked(said.said)
    # the step done again, on the limit as it is now, goes everywhere once issued
    made_with = next(each for each in project['Record'].steps
                     if any(entry['name'] == name for entry in each['produced']))
    step(project, made_with['operation'], ['Limit Again'],
         [entry['name'] for entry in made_with['produced']])
    assert not stale_in(project, name)
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=name, by='A. Person', **RECORD)
    assert set(routes(project, name, module).values()) == {None}


@pytest.mark.parametrize('module', MODULES)
def test_no_route_takes_a_product_whose_input_was_changed_in_place(module, tmp_path):
    """The limit changed where it stands, by nothing that did its step again."""
    project, name = made(module)
    project['Limit'].ordinate[:] *= 100.0
    (found,) = stale_in(project, name)
    assert found.startswith('Limit changed since step ')
    person = Client(project)
    for route, said in {
            **routes(project, name, module),
            'save_as': person.op('save_as', object=name, path=str(tmp_path / 'out.hforge')).said,
            'drag': person.ask('project.drag_out', names=[name]).said,
            'issue': ask(project, 'issue_derivation', with_open=True, specification=name,
                         by='A. Person', **RECORD).said}.items():
        assert said is not None and found in said and 'do the step again' in said, (route, said)
    # as it was, it is what the step made again
    project['Limit'].ordinate[:] /= 100.0
    assert not stale_in(project, name)


def test_a_product_changed_in_place_is_not_what_its_step_made():
    project, name = made('random')
    project[name].ordinate[:] *= 2.0
    assert name in stale_in(project, name)[0]
    # nothing else the record made rests on it
    assert not stale_in(project, 'Limit')


@pytest.mark.parametrize('module', sorted(TONES_OF))
def test_stale_tones_are_not_seeded_beside_a_floor_that_is_not_stale(module):
    project, name = made(module, tones_apart=True)
    assert seeds.seed(project, name, module, tones='Tones')
    limited(project, 70.0, 'Tones Limit Again', 'other')
    assert not stale_in(project, name)
    (found,) = stale_in(project, 'Tones')
    with pytest.raises(seeds.SeedRefused) as refused:
        seeds.seed(project, name, module, tones='Tones')
    assert found in str(refused.value)


def test_a_report_of_the_whole_project_says_why_a_stale_one_is_not_drawn():
    project, name = made('random')
    another = SOURCES['random'][1]()
    another.ordinate = another.ordinate * 2.0
    project.add('Another', another)
    limited(project, 50.0, 'Limit Again')
    (found,) = stale_in(project, name)
    report = project[reports.generate(project, {'template': 'specify'})]
    texts = ' '.join(block.get('text', '') for block in report.blocks)
    assert 'is not to be used' in texts and found.split(' (')[0] in texts
    drawn = [block['source'] for block in report.blocks if block['kind'] == 'plot']
    assert drawn == ['Another']


def test_another_product_of_an_issued_derivation_is_still_refused():
    """The issue asked about what it issued, and of nothing else the record made."""
    project, name = made('random')
    limited(project, 50.0, 'Limit Again')
    project.add('Second', SOURCES['random'][1]())
    step(project, 'project.shape_profile', ['Limit Again'], ['Second'])
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification='Second', by='A. Person', **RECORD)
    assert stale_in(project, name) and not stale_in(project, 'Second')
    with pytest.raises(seeds.SeedRefused, match='is stale'):
        seeds.seed(project, name, 'random')


def test_an_issued_one_stays_issued_while_the_next_revision_goes_on():
    project, name = made('random')
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=name, by='A. Person', **RECORD)
    done(project, 'start_derivation', environment='Life', event='E', name='Next',
         revises='Record', steps_kept='all')
    project['Limit B'] = flat(9.0)
    project.append_step('Next', 'combine', 'project.combine_sources', {'statistic': 'limit'},
                        {'statistic': 'person'}, ['S1'], ['Limit B'])
    assert not stale_in(project, name)
    assert seeds.seed(project, name, 'random')


def readings(project, module, row):
    """What `seed` says to each way of reading an offered object: None where it takes it."""
    ways = [{}, *({'record': k} for k in range(len(row['channels']))),
            *({'channel': channel} for channel in row['channels'])]
    return [answered(lambda way=way, unit=unit: seeds.discard(seeds.seed(
        project, row['name'], module, units=unit, tones=row.get('tones'), **way)))
        for way in ways for unit in (None, 'm/s', 'm', 'V')]


@pytest.mark.parametrize('module', MODULES)
def test_every_offer_is_taken_or_says_why_it_cannot_be(module):
    """Each object any module is seeded from, and some no module can play, offered to each."""
    project = life_of(flat(1.0))
    for each in MODULES:
        name, make = SOURCES[each]
        called = project.add(f'{each} {name}', make())
        if each in TONES_OF:
            project.link(called, project.add(f'{each} Tones', TONES_OF[each]()))
    offered = seeds.offers(project, module)
    assert [each for each in offered if 'refused' not in each], module
    for each in offered:
        said = readings(project, module, each)
        assert ('refused' in each) == (None not in said), each
        if 'refused' in each:
            assert each['refused'] in said


#: the requests that write a file and take no object of a project out in it: the project whole,
#: with the derivations that say what is stale, a setup, a log, a table of settings
NO_OBJECT = {
    'project.save', 'project.save_setup', 'project.apply_setup', 'project.put_channel_table',
    'runlog.new', 'runlog.open', 'runlog.close', 'runlog.write', 'runlog.export',
    'runlog.accept_event',
    'tables.save', 'drive.fix_ends', 'recipe.save',
    # from a plant file or a run's saved identification, both files
    'article_model.convert', 'article_model.simulate'}


def left(made_, name, tmp_path):
    """What each request that writes a file said when it refused `name`; None where it did
    not."""
    client = Client(made_)
    # a simulated test's article is made from modes, and reads a specification beside them
    if 'Modes' not in made_:
        made_.add('Modes', copy.deepcopy(st.state('field')[0]['Bar Modes']))
        made_.add('Table', ChannelTable({'channel': [1], 'node': [1], 'direction': ['Z+'], 'unit': ['g']}))
    report = client.ask('report.generate', template='specify', specification=name)
    out = {
        'project.drag_out': client.ask('project.drag_out', names=['S1', name]),
        'project.plant_file': client.ask('project.plant_file', params={'specification': name}),
        'drive.convert': client.ask('drive.convert', objects=[name], selections=['1'],
                                    out=str(tmp_path / 'drive')),
    }
    assert set(out) | NO_OBJECT | {'report.export'} == {
        method for method, level in agent_levels.METHODS.items()
        if level == agent_levels.PREPARE}
    for op in OPERATIONS:
        takes = [each for each in op.params if (each.options_from or '').startswith('objects:')]
        if agent_levels.writes(op.id) and takes:
            out[op.id] = client.op(op.id.partition('.')[2], **{each.name: name for each in takes},
                                   **({'path': str(tmp_path / 'a')} if any(
                                       each.name == 'path' for each in op.params) else {}))
    assert not report.ok
    return {key: None if answer.ok else answer.said for key, answer in out.items()}


def test_no_file_is_written_of_a_stale_product_or_of_a_copy_of_it(tmp_path):
    project, name = made('random')
    copied = Client(project).ask('project.duplicate', names=[name]).added[0]
    renamed = 'By Another Name'
    fresh = Client(project)
    assert fresh.ask('project.drag_out', names=[name, copied]).ok
    assert fresh.op('save_as', object=name, path=str(tmp_path / 'fresh')).ok
    limited(project, 50.0, 'Limit Again')
    for each in (name, copied):
        (found,) = stale_in(project, each)
        for route, said in left(project, each, tmp_path).items():
            # one that takes no specification at all says that
            assert said is not None and (found in said or 'not one of the choices' in said), \
                (route, said)
    project.rename(copied, renamed)
    assert stale_in(project, renamed) == stale_in(project, name)
    assert not list(tmp_path.glob('a*')) and not list(tmp_path.glob('drive*'))


def test_a_report_of_what_was_made_again_since_is_not_exported_printed_or_issued(tmp_path):
    project, name = made('random')
    client = Client(project)
    report = client.ask('report.generate', template='specify', specification=name).added[0]
    asked = {'report.export': {'path': str(tmp_path / 'r.html'), 'anyway': True},
             'report.print': {'anyway': True}, 'report.issue': {'step': 'begin'}}
    assert client.ask('report.export', name=report, **asked['report.export']).ok
    (tmp_path / 'r.html').unlink()
    limited(project, 50.0, 'Limit Again')
    (found,) = stale_in(project, name)
    for method, params in asked.items():
        answer = client.ask(method, name=report, **params)
        assert not answer.ok and found in answer.said, method
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('module, operation, asked', [
    ('random', 'generate_signal', {'source': '{}'}),
    ('srs', 'srs_synthesis', {'requirement': '{}'})])
def test_a_signal_generated_from_a_stale_specification_says_so_and_is_as_stale(
        module, operation, asked, tmp_path):
    project, name = made(module)
    asked = {key: value.format(name) for key, value in asked.items()}
    client = Client(project)
    before = client.op(operation, **asked)
    assert before.ok and 'stale' not in before.said and not stale_in(project, before.added[0])
    limited(project, 50.0, 'Limit Again')
    answer = client.op(operation, **asked)
    assert answer.ok and f'{name} is stale, and so is what is made or read from it here' in answer.said
    for signal in (before.added[0], answer.added[0]):
        assert any(f'generated from {name}' in each for each in stale_in(project, signal))
        client.ask('project.rename', name=signal, to=f'{signal} renamed')
        refused = client.op('save_as', object=f'{signal} renamed', path=str(tmp_path / 's.hforge'))
        assert not refused.ok and f'generated from {name}' in refused.said
        assert not (tmp_path / 's.hforge').exists()


def test_every_operation_that_takes_a_specification_says_when_it_is_stale():
    """All of them, or why it neither reads its levels nor makes anything of it."""
    takes = {op.id: op for op in OPERATIONS if any(
        param.verb or exports.SPECIFICATIONS & set(param.kinds) for param in op.params)}
    assert set(exports.MADE_NOTHING_OF) <= set(takes)
    for op_id, op in takes.items():
        assert getattr(op.run, 'says_stale', False) != (op_id in exports.MADE_NOTHING_OF), op_id


@pytest.mark.parametrize('module, operation, asked', [
    ('twr', 'rescale', {'source': '{}', 'factor': 2.0, 'keep': True}),
    ('random', 'spec_rms', {'specification': '{}'}),
    ('twr', 'compute_srs', {'source': '{}'}),
    ('twr', 'integrate', {'source': '{}'})])
def test_what_is_made_of_a_stale_specification_says_so_and_is_as_stale(
        module, operation, asked, tmp_path):
    project, name = made(module)
    asked = {key: value.format(name) if isinstance(value, str) else value
             for key, value in asked.items()}
    client = Client(project)
    before = client.op(operation, **asked)
    assert before.ok and 'is stale' not in before.said, before.said
    assert not any(stale_in(project, each) for each in before.added)
    limited(project, 50.0, 'Limit Again')
    answer = client.op(operation, **asked)
    assert answer.ok and f'{name} is stale, and so is' in answer.said, answer.said
    assert bool(answer.added) == (operation != 'spec_rms')
    for each in (*before.added, *answer.added):
        assert any(f'made from {name}' in words for words in stale_in(project, each))
        refused = client.op('save_as', object=each, path=str(tmp_path / 's.hforge'))
        assert not refused.ok and f'made from {name}' in refused.said


# ---- what is made of a stale one, by every operation ----------------------------------------

#: what a derivation makes and an operation can take
TAKEN = exports.SPECIFICATIONS | {'psd', 'srs', 'time_history', 'sine_level', 'sine_level_set'}
OPS = {op.id.removeprefix('project.'): op for op in OPERATIONS}


@functools.cache
def _shelf():
    """One object of each kind that a derivation makes, and what an operation reads beside it."""
    project = life_of(flat(1.0))
    project.add('Beside', flat(1.0, dof=['8X+']))
    project.add('Line', Specification(
        [20.0, 100.0, 2000.0], np.full((1, 3), 2.0), response_dof=['1Z+'], reference_dof=['1Z+'],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    for module, (name, make) in SOURCES.items():
        if name not in project:
            project.add(f'{name} {module}', make())
    field = st.state('field')[0]
    for name, obj in field.items():
        if name not in project and not isinstance(obj, (DerivationRecord, Environment)):
            project.add(name, copy.deepcopy(obj))
    return project


def shelf():
    return copy.deepcopy(_shelf())


def plain_request(op, project, param, name):
    """A request to `op` that gives it `name` for `param`, and any object of its kind for the
    others it needs."""
    held = {}
    for each in op.params:
        if each.name == param.name:
            held[each.name] = name
        elif each.kinds and each.default is REQUIRED:
            held[each.name] = next((other for other in project
                                    if projects.kind_of(project[other]) in each.kinds), '')
        elif each.name == 'derivation':
            held[each.name] = ''
        elif each.name == 'keep':
            held[each.name] = True
    return held


def requests_to(op_id):
    """(project, request, the object of it to make stale) for each object it takes."""
    op = OPS[op_id]
    if op_id in specify.OPERATIONS:
        project, params = specify.asked(op_id)
        for name in exports.named_in(project, params):
            if projects.kind_of(project[name]) in TAKEN:
                yield copy.deepcopy(project), dict(params), name
        return
    for param in op.params:
        if param.verb or TAKEN & set(param.kinds):
            of_kind = {}                                   # one of each it takes
            for name, obj in shelf().items():
                if projects.kind_of(obj) in (TAKEN & set(param.kinds) if param.kinds else TAKEN):
                    of_kind.setdefault(projects.kind_of(obj), name)
            for name in of_kind.values():
                project = shelf()
                yield project, plain_request(op, project, param, name), name


def made_stale(project, name):
    """A copy of the object, edited, whose original a derivation has made again since."""
    project.add('Made Before', flat(3.0))
    project.add('Earlier', DerivationRecord('Life', 'Earlier'))
    project.append_step('Earlier', 'combine', 'project.combine_sources', {}, {}, [],
                        ['Made Before'])
    (old,) = project.duplicate(name)
    project.made_from[old] = made_from.origins(project, 'Made Before')
    project['Made Before'].ordinate[:] *= 2.0
    assert stale_in(project, old)
    return old


#: edits that change nothing as they are by default, and that have to be taken here
EDITS = {
    'rename_dof': {'old': '1Z+', 'new': '9X+'}, 'rename_dofs': {'dofs': '9X+'},
    'set_breakpoint': {'value': '7'}, 'set_band_edge': {}, 'remove_breakpoint': {},
    'scale_specification': {'decibels': 1.0}, 'rescale': {'factor': 2.0}, 'merge': {'second': 'Beside'},
}


@pytest.mark.parametrize('agent', [None, 'Helper'], ids=['a_person', 'an_agent'])
@pytest.mark.parametrize('op_id', sorted(
    op_id for op_id, op in OPS.items()
    if any(param.verb or TAKEN & set(param.kinds) for param in op.params)))
def test_what_any_operation_makes_of_a_stale_one_is_stale(op_id, agent, tmp_path):
    changed = False
    for project, params, name in requests_to(op_id):
        params.update(EDITS.get(op_id, {}))
        if name not in exports.named_in(project, params):
            continue
        if not any(isinstance(obj, DerivationRecord) for obj in project.values()):
            continue
        old = made_stale(project, name)
        for derivation in dict.fromkeys((params.get('derivation', ''), '')):
            tried = copy.deepcopy(project)
            asked = {key: '\n'.join(old if line == name else line for line in value.split('\n'))
                     if isinstance(value, str) else value for key, value in params.items()}
            if 'derivation' in asked:
                asked['derivation'] = derivation
            before = {each: content_hash(obj) for each, obj in tried.items()}
            answer = Client(tried, agent).op(op_id, **asked)
            if not answer.ok:
                continue
            out = [each for each, obj in tried.items() if not isinstance(
                obj, (DerivationRecord, Environment, Report, TestSeries))
                and before.get(each) != content_hash(obj)]
            for each in out:
                assert stale_in(tried, each), (op_id, asked, each)
                changed = True
    assert changed or op_id not in EDITS, 'it was never taken'


@pytest.mark.parametrize('agent', [None, 'Helper'], ids=['a_person', 'an_agent'])
@pytest.mark.parametrize('operation, given', [
    ('scale_specification', {'decibels': 1.0}), ('set_band_edge', {'decibels': 5.0}),
    ('rename_dof', {'old': '1X+', 'new': '9X+'})])
def test_an_edited_copy_of_a_stale_specification_goes_out_by_no_route(
        operation, given, agent, tmp_path):
    """Edited where it stands or beside itself, with no derivation named, saved and opened again."""
    project, name = made('random')
    client = Client(project, agent)
    copied = client.ask('project.duplicate', names=[name]).added[0]
    limited(project, 50.0, 'Limit Again')
    source = 'source' if operation == 'rename_dof' else 'specification'
    answer = client.op(operation, **{source: copied}, **given)
    assert answer.ok, answer.said
    assert 'is stale' in answer.said
    path = project.save(str(tmp_path / 'kept.hforge')) or tmp_path / 'kept.hforge'
    for held in (project, Project.open(path)):
        for each in (copied, *answer.added):
            assert any(name in words for words in stale_in(held, each)), each
            for route, said in left(held, each, tmp_path).items():
                assert said is not None, route
            for route, said in routes(held, each, 'random').items():
                assert said is not None, route


def test_a_step_that_read_an_edited_copy_of_a_stale_one_is_as_stale():
    project, name = made('random')
    copied = project.duplicate(name)[0]
    limited(project, 50.0, 'Limit Again')
    done(project, 'scale_specification', specification=copied, decibels=1.0)
    project.add('Second', DerivationRecord('Life', 'E'))
    (made_of_it,) = done(project, 'add_margin', specification=copied,
                         preset='nasa_qualification', derivation='Second')
    (said, *_rest) = stale_in(project, made_of_it)
    assert copied in said and name in said


# ---- a derivation taken out of the project --------------------------------------------------


def test_what_a_removed_derivation_made_is_not_current_and_goes_nowhere(tmp_path):
    project, name = made('random')
    copied = project.duplicate(name)[0]
    assert not stale_in(project, name)
    project.remove('Record')
    client = Client(project)
    client.do('scale_specification', specification=copied, decibels=1.0)
    for each in (name, copied, 'Limit'):
        (said,) = stale_in(project, each)
        assert said == 'It was made by Record, a derivation that is no longer in the project'
    for each in (name, copied):
        for route, said in {**left(project, each, tmp_path),
                            **routes(project, each, 'random')}.items():
            assert said is not None and ('no longer in the project' in said
                                         or 'not one of the choices' in said), (route, said)
        assert 'Bring Up to Date' not in routes(project, each, 'random')['seed']
    assert not stale_in(project, 'S1'), 'a source was made by no derivation'


def test_what_a_removed_derivation_issued_stays_issued():
    project, name = made('random')
    other = done(project, 'add_margin', specification=name, preset='nasa_qualification', **RECORD)[0]
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=other, by='A. Person', **RECORD)
    issued = project['Life'].specifications[0]['revisions'][0]['specification']
    copied = project.duplicate(issued)[0]
    project.remove('Record')
    assert project.issued_as(issued) and not stale_in(project, issued)
    assert not stale_in(project, copied), 'it holds what was issued'
    assert not seeds.discard(seeds.seed(project, issued, 'random'))
    assert stale_in(project, name), 'what it did not issue is of no derivation now'


def test_a_link_follows_a_rename_and_an_import(tmp_path):
    project, name = made('random')
    copied = project.duplicate(name)[0]
    limited(project, 50.0, 'Limit Again')
    done(project, 'scale_specification', specification=copied, decibels=1.0)
    project.rename(copied, 'Lent')
    project.rename('Record', 'First Record')
    assert stale_in(project, 'Lent')
    project.save(str(tmp_path / 'one.hforge'))
    other = Project('Other')
    other.add('Lent', flat(1.0))
    names = other.import_file(str(tmp_path / 'one.hforge'))
    (lent,) = [each for each in names if each.startswith('Lent')]
    assert lent != 'Lent' and stale_in(other, lent) and not stale_in(other, 'Lent')


@pytest.mark.parametrize('spaced', ['{}', ' {}', '{} ', '\t{}  '])
def test_a_space_beside_a_name_loses_nothing_of_what_a_product_was_made_from(spaced, tmp_path):
    project = life_of(flat(1.0), flat(2.0))
    client = Client(project)
    first = {'source': 'S1', 'statistic': 'envelope', 'keep': True, **RECORD}
    limit = client.do('combine_sources', more='S2', **first).added[0]
    copied = client.ask('project.duplicate', names=[limit]).added[0]
    client.do('combine_sources', more='', **first)
    assert stale_in(project, copied)
    combined = client.do('combine_sources', source='S1', more=spaced.format(copied),
                         statistic='envelope', keep=True).added[0]
    assert stale_in(project, combined), project.made_from.get(combined)
    assert not client.op('save_as', object=combined, path=str(tmp_path / 'a.csv')).ok


def test_a_step_that_was_given_a_spaced_name_follows_its_rename():
    project = life_of(flat(1.0), flat(2.0))
    client = Client(project)
    client.do('combine_sources', source='S1', more=' S2 ', statistic='envelope', keep=True, **RECORD)
    (read,) = [each for each in project['Record'].steps[-1]['reads'] if each['name'] == 'S2']
    assert 'more' in read['param'].split('\n')
    project.rename('S2', 'Flight 7')
    assert project['Record'].steps[-1]['params']['more'].strip() == 'Flight 7'


def test_a_name_inside_other_words_is_not_taken_for_the_object():
    project = life_of(flat(1.0), flat(2.0))
    project.append_step('Record', 'combine', 'project.combine_sources',
                        {'source': 'S1', 'more': 'S2', 'note': 'as S1 was', 'other': ' S1'},
                        dict.fromkeys(('source', 'more', 'note', 'other'), 'person'),
                        ['S1', 'S2'], [])
    read = {each['name']: each['param'].split('\n') for each in project['Record'].steps[-1]['reads']}
    assert read == {'S1': ['source', 'other'], 'S2': ['more']}


@pytest.mark.parametrize('gone', ['removed', 'written over', 'removed after a rename'])
@pytest.mark.parametrize('by', ['library', 'service'])
def test_a_signal_of_a_stale_specification_stays_stale_whatever_becomes_of_that(by, gone):
    project, name = made('random')
    client = Client(project)
    copied = client.ask('project.duplicate', names=[name]).added[0]
    limited(project, 50.0, 'Limit Again')
    if by == 'library':
        signal = project.generate_signal(copied, duration=2.0, sample_rate=8192.0) or list(project)[-1]
    else:
        signal = client.do('generate_signal', source=copied, duration=2.0).added[0]
    signal = signal if isinstance(signal, str) else list(project)[-1]
    assert stale_in(project, signal)
    if gone == 'written over':
        project[copied] = flat(9.0)
    else:
        if gone != 'removed':
            copied = project.rename(copied, 'Lent')
        project.remove(copied)
    assert stale_in(project, signal), project.made_from.get(signal)
