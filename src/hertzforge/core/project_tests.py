"""The tests a project holds: each a name a person can change, the module it is run with, its setup,
its channel table, and its runs in time order.

A test holds objects by name, as an object group and the data index do, and a project keeps its tests
as a list of its own beside them (`Project.tests`). A group cannot be one: an object is in one group,
linking merges two, a group of one goes, and its reader knows one role. What a run is, how it ended
and when, is read from its record and kept nowhere else.

A file saved before projects held tests says which setup its runs came from where a run ran a saved
setup's own configuration, or a saved setup was made from the run. Those are gathered into tests as
the project is read (`all_of`), and nothing is written until the project's tests are changed.
"""

from __future__ import annotations

import copy
import hashlib
import re
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any

from .article_model import ArticleModel
from .channel_table import ChannelTable
from .data import ShockSpecification, Specification, TimeHistory, TransientSpecification
from .derivation import DerivationRecord
from .environment import Environment
from .geometry import Geometry
from .photos import Photos
from .report import Report
from .run_record import RunRecord
from .sine import SineSweepSpecification
from .tailoring_policy import TailoringPolicy
from .test_series import TestSeries
from .test_setup import MODULES, TestSetup
from .validate import NotFound
from .wording import count_of

#: the module of a test that is a series: it takes runs of any module and has no setup of its own
SERIES = 'series'

#: what a configuration says of the run and not of the test: two runs of one setup differ in them
_OF_THE_RUN = ('title', 'operator', 'article', 'notes')

#: kinds no run gives, so one linked with a run's objects is not the run's
_NO_RUNS = (Geometry, Photos, Report, TestSetup, Environment, DerivationRecord, TailoringPolicy,
            ArticleModel, TestSeries)

#: kinds that stand by themselves once they are made from a run's data: what a test is run to
_STANDS = (Specification, ShockSpecification, TransientSpecification, SineSweepSpecification)

#: how a run ended, by its outcome summary's reason
_BY_REASON = {'completed': 'complete', 'stop': 'stopped', 'abort': 'aborted',
              'protection': 'aborted', 'safe_stop': 'aborted', 'fault': 'aborted',
              'not_started': 'did_not_start'}
#: and by its end's own word, for a run that kept no summary
_BY_OUTCOME = {'completed': 'complete', 'operator_stop': 'stopped', 'stopped': 'stopped',
               'held': 'stopped', 'aborted': 'aborted', 'law_fault': 'aborted',
               'run_panicked': 'aborted', 'source_failed': 'aborted', 'reset': 'did_not_start',
               'cleared': 'did_not_start', 'run_not_started': 'did_not_start'}

#: each state a run ends in, as a person reads it
STATES = {'complete': 'Complete', 'stopped': 'Stopped', 'aborted': 'Aborted',
          'did_not_end': 'Did Not End', 'did_not_start': 'Did Not Start', 'other': 'Ended'}


def module_name(module: str) -> str:
    """What a test's module is called: 'MIMO Random', 'Test Series'."""
    from ..report.run_records import TEST_TYPES

    return 'Test Series' if module == SERIES else TEST_TYPES.get(
        module, module.replace('_', ' ').title())


def state_of(record: RunRecord) -> str:
    """How a run ended, one of `STATES`, from its record alone. An end this build has no word for is
    'other', and its own words say it."""
    if record.end is None:
        return 'did_not_end'
    reason = (record.outcome_summary or {}).get('reason')
    return _BY_REASON.get(reason) or _BY_OUTCOME.get(record.outcome, 'other')


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def times_of(record: RunRecord) -> tuple[float | None, float | None, float | None]:
    """When a run started and ended (unix seconds) and its station's offset from UTC, each None
    where its record does not say."""
    start = record.manifest.get('start')
    start = start if isinstance(start, Mapping) else {}
    return (_number(start.get('unix')), _number((record.end or {}).get('at_unix')),
            _number(start.get('utc_offset_s')))


def held(given: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Tests as a project keeps them, from a file's. A member a later build wrote stays."""
    return [{**copy.deepcopy(dict(test)),
             'id': str(test['id']), 'name': str(test['name']), 'module': str(test['module']),
             'setup': test.get('setup') or None, 'table': test.get('table') or None,
             'runs': [{**dict(run), 'record': str(run['record']),
                       'objects': [str(name) for name in run.get('objects') or ()]}
                      for run in test.get('runs') or ()]} for test in given or ()]


def _each_name(tests: Iterable[dict[str, Any]], of: Callable[[str], str | None]) -> None:
    """Give every object the tests name what `of` says it is called now, None for gone. A run goes
    with its record."""
    for test in tests:
        for key in ('setup', 'table'):
            test[key] = of(test[key]) if test[key] else None
        kept = []
        for run in test['runs']:
            record = of(run['record'])
            if record:
                kept.append({**run, 'record': record,
                             'objects': [new for new in map(of, run['objects']) if new]})
        test['runs'] = kept


def renamed(tests: list[dict[str, Any]], old: str, new: str) -> None:
    """Follow an object renamed."""
    _each_name(tests, lambda name: new if name == old else name)


def forget(tests: list[dict[str, Any]], names: Collection[str]) -> None:
    """Follow objects removed. A test stays, with no setup, no table or fewer runs."""
    _each_name(tests, lambda name: None if name in names else name)


def homes(tests: Iterable[Mapping[str, Any]], names: Collection[str]) -> list[tuple[str, str]]:
    """Where objects about to be merged into one all are: each (a test's id, 'table' or the run's
    record)."""
    return [*((test['id'], 'table') for test in tests if test['table'] in names),
            *((test['id'], run['record']) for test in tests for run in test['runs']
              if set(names) <= set(run['objects']))]


def stands_in(tests: Iterable[dict[str, Any]], places: Collection[tuple[str, str]], name: str
              ) -> None:
    """Put the object made of those where they were (`homes`)."""
    for test in tests:
        if (test['id'], 'table') in places:
            test['table'] = name
        for run in test['runs']:
            if (test['id'], run['record']) in places:
                run['objects'].append(name)


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def free_name(tests: Iterable[Mapping[str, Any]], wanted: str) -> str:
    """`wanted`, numbered where a test has it."""
    taken, name, n = {test['name'] for test in tests}, wanted, 1
    while name in taken:
        n += 1
        name = f'{wanted} ({n})'
    return name


def made(tests: Iterable[Mapping[str, Any]], module: str, name: str | None = None
         ) -> dict[str, Any]:
    """A new test of `module` beside `tests`."""
    return {'id': _new_id(), 'name': free_name(tests, name or module_name(module)),
            'module': module, 'setup': None, 'table': None, 'runs': []}


def adopted(tests: list[dict[str, Any]], brought: Iterable[Mapping[str, Any]],
            mapping: Mapping[str, str], missing: Collection[str] = ()) -> None:
    """Take in the tests of a project brought into this one, whose objects are called by `mapping`
    here, or are `missing` in both. One whose id is taken gets one of its own, and one whose name
    is taken is numbered."""
    for test in held(brought):
        _each_name([test], lambda name: mapping.get(name, name if name in missing else None))
        if any(each['id'] == test['id'] for each in tests):
            test['id'] = _new_id()
        test['name'] = free_name(tests, test['name'])
        tests.append(test)


def _of_the_test(config: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in config.items() if key not in _OF_THE_RUN}


def _ran(record: RunRecord, module: str, config: Mapping[str, Any]) -> bool:
    """Whether a run ran this configuration, whatever it was titled and whoever ran it."""
    return record.test == module and bool(config) and _of_the_test(record.config) == _of_the_test(
        config)


def _made_from(setup: Any, record: RunRecord) -> bool:
    return (isinstance(setup, TestSetup) and setup.module == record.test
            and setup.origin['kind'] == 'run' and bool(record.run_uid)
            and setup.origin.get('run_uid') == record.run_uid)


def place_for(project: Mapping[str, Any], tests: Sequence[Mapping[str, Any]], record: RunRecord
              ) -> tuple[Mapping[str, Any] | str, str] | None:
    """Where a run goes that nobody placed, and by what: the test, or the name of a saved setup no
    test has yet, whose configuration it ran ('setup') or which was made from it ('origin'). None
    where no setup says."""
    of_tests = {test['setup'] for test in tests if test['setup']}
    places: list[tuple[Any, Any]] = [
        *((test, project.get(test['setup'] or '')) for test in tests),
        *((name, obj) for name, obj in project.items()
          if isinstance(obj, TestSetup) and name not in of_tests)]
    for by, fits in (('setup', lambda setup: isinstance(setup, TestSetup)
                      and _ran(record, setup.module, setup.config)),
                     ('origin', lambda setup: _made_from(setup, record))):
        for place, setup in places:
            if fits(setup):
                return place, by
    return None


def why_in(project: Mapping[str, Any], test: Mapping[str, Any], record: RunRecord) -> str:
    """What put a run in the test `place_for` gave it."""
    setup = project.get(test['setup'] or '')
    return 'setup' if isinstance(setup, TestSetup) and _ran(record, setup.module, setup.config) \
        else 'origin'


def ran_before(project: Mapping[str, Any], tests: Iterable[Mapping[str, Any]], record: RunRecord
               ) -> Mapping[str, Any] | None:
    """The test that holds another run of the configuration this one ran."""
    for test in tests:
        for run in test['runs']:
            other = project.get(run['record'])
            if isinstance(other, RunRecord) and _ran(record, other.test, other.config):
                return test
    return None


def records_in(project: Mapping[str, Any]) -> list[str]:
    """The project's run records, by name."""
    return [name for name, obj in project.items() if isinstance(obj, RunRecord)]


def given_by(project: Any, record: str) -> list[str]:
    """What came into the project with a run, where no test says: what its file is listed to hold,
    else what it is grouped with, where that is this run and no other."""
    from ..io.native import is_run_file

    records, listed = set(records_in(project)), []
    for entry in project.data_index:
        if entry.path and is_run_file(entry.path):
            listed.append(entry.objects)
    groups = [group['members'] for group in project.object_groups]
    others = {name for entry in project.data_index if record not in entry.objects
              for name in entry.objects}
    for members in (*listed, *groups):
        if record in members and len(records.intersection(members)) == 1:
            return [name for name in members if name in project and name not in others
                    and not isinstance(project[name], _NO_RUNS)]
    return [record]


def _start(project: Mapping[str, Any], record: str) -> float:
    held_record = project.get(record)
    at = times_of(held_record)[0] if isinstance(held_record, RunRecord) else None
    return float('inf') if at is None else at


def to_keep(project: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The project's tests as they would be kept if one were changed now, and the runs in none:
    those it keeps, and those a file saved before says. The id of one gathered is made from its
    first run, so it is the same each time the file is read."""
    tests = copy.deepcopy(project._tests)
    placed = {run['record'] for test in tests for run in test['runs']}
    gathered: dict[str, dict[str, Any]] = {}
    loose = []
    for name in sorted((name for name in records_in(project) if name not in placed),
                       key=lambda name: _start(project, name)):
        run = {'record': name, 'objects': given_by(project, name)}
        found = place_for(project, tests, project[name])
        if found is None:
            loose.append(run)
        elif isinstance(found[0], str):
            if found[0] not in gathered:
                uid = project[name].run_uid or name
                gathered[found[0]] = {
                    'id': hashlib.sha256(uid.encode()).hexdigest()[:12],
                    'name': free_name([*tests, *gathered.values()], found[0]),
                    'module': project[name].test, 'setup': found[0], 'table': None, 'runs': []}
            gathered[found[0]]['runs'].append(run)
        else:
            found[0]['runs'].append(run)
    return [*tests, *gathered.values()], loose


def _computed(project: Any, runs: Sequence[dict[str, Any]], others: Collection[str]) -> None:
    """Add to each run what was computed from its objects, and is not in a test already."""
    of = {name: run for run in runs for name in run['objects']}
    for name in project:
        chain, at = [], name
        while at not in of and at not in chain and at in project.provenance:
            chain.append(at)
            at = project.provenance[at].get('source')
        if chain and at in of and not any(
                each in others or isinstance(project.get(each), _STANDS) for each in chain):
            of[at]['objects'].append(name)
            of[name] = of[at]


def all_of(project: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The project's tests, and its runs in none, as they are read: only what the project holds, in
    time order, each run with what was computed from its data. `kept` is whether the project keeps
    the test, or it was gathered now from a file saved before."""
    kept = {test['id'] for test in project._tests}
    tests, loose = to_keep(project)
    for test in tests:
        test['kept'] = test['id'] in kept
        for key in ('setup', 'table'):
            test[key] = test[key] if test[key] in project else None
        test['runs'] = sorted((
            {**run, 'objects': [name for name in run['objects'] if name in project]}
            for run in test['runs'] if run['record'] in project),
            key=lambda run: _start(project, run['record']))
    runs = [run for test in tests for run in test['runs']] + loose
    for run in runs:
        run['objects'] = list(dict.fromkeys([*run['objects'], run['record']]))
    _computed(project, runs, {test[key] for test in tests for key in ('setup', 'table')
                              if test[key]})
    return tests, loose


def find(tests: Iterable[dict[str, Any]], test: str) -> dict[str, Any]:
    """The test with this id, or this name.

    Raises
    ------
    NotFound
        When there is none.
    """
    tests = list(tests)
    for key in ('id', 'name'):
        for each in tests:
            if each[key] == test:
                return each
    raise NotFound(f'the project has no test {test!r}')


def check_module(module: str) -> str:
    """`module`, where a test can be of it."""
    if module not in (*MODULES, SERIES):
        raise ValueError(f'a test is of one of {", ".join((*MODULES, SERIES))}, not {module!r}')
    return module


def check_setup(test: Mapping[str, Any], setup: TestSetup) -> None:
    """Refuse a setup that is not for this test's module."""
    if test['module'] == SERIES:
        raise ValueError(f'{test["name"]} is a test series, which has no setup of its own: each '
                         'of its tests has one')
    if setup.module != test['module']:
        raise ValueError(f'{test["name"]} is a {module_name(test["module"])} test, and the setup '
                         f'is for {module_name(setup.module)}')


def check_run(test: Mapping[str, Any], module: str) -> None:
    """Refuse a run of another module than this test's."""
    if test['module'] not in (SERIES, module):
        raise ValueError(f'{test["name"]} is a {module_name(test["module"])} test, and the run is '
                         f'a {module_name(module)} run')


def check_table(project: Mapping[str, Any], name: str) -> str:
    """The name of a channel table the project holds."""
    if not isinstance(project.get(name), ChannelTable):
        raise NotFound(f'the project has no channel table named {name!r}')
    return name


def users(tests: Iterable[Mapping[str, Any]], name: str) -> list[str]:
    """The ids of the tests whose setup or channel table `name` is."""
    return [test['id'] for test in tests if name in (test['setup'], test['table'])]


def holds(project: Any, test: str) -> tuple[dict[str, Any], list[str], list[str]]:
    """What goes with a test when it is removed, and what stays since another test uses it: the
    test, the objects that go, and those that stay."""
    tests, _loose = to_keep(project)
    entry = find(tests, test)
    read = find(all_of(project)[0], entry['id'])
    names = [*filter(None, (entry['setup'], entry['table'])),
             *(name for run in entry['runs'] for name in (*run['objects'], run['record'])),
             *(name for run in read['runs'] for name in run['objects'])]
    stays, goes = [], []
    for name in dict.fromkeys(names):
        if name in project or name in project.unresolved:
            (stays if any(each != entry['id'] for each in users(tests, name)) else goes).append(name)
    return entry, goes, stays


def removal_said(entry: Mapping[str, Any], goes: Sequence[str], stays: Sequence[str]) -> str:
    """What removing a test does, in the words to ask it with."""
    runs = len(entry['runs'])
    said = [f'{entry["name"]} holds {count_of(runs, "run")}.',
            f'Removing it removes {count_of(len(goes), "object")} from the project.' if goes
            else 'Removing it removes no object from the project.']
    if stays:
        said.append(f'{" and ".join(stays)} {"stays" if len(stays) == 1 else "stay"}: another test '
                    f'uses {"it" if len(stays) == 1 else "them"}.')
    if runs:
        said.append('The run\'s folder on the disk stays.' if runs == 1
                    else 'The runs\' folders on the disk stay.')
    return ' '.join(said)


def has_more(now: Iterable[Any], then: Iterable[Any], record: RunRecord) -> bool:
    """Whether a run's file holds something the objects it gave before do not: another record, its
    log apart, or longer histories. One a person removed is not something more."""
    def samples(objects: Iterable[Any]) -> list[int]:
        return [obj.stored.shape[-1] for obj in objects if isinstance(obj, TimeHistory)]

    now = list(now)
    theirs = copy.copy(next(obj for obj in now if isinstance(obj, RunRecord)))
    theirs.log = record.log
    new, old = samples(now), samples(then)
    return theirs != record or len(new) == len(old) and sum(new) > sum(old)


def paired(project: Mapping[str, Any], names: Iterable[str], added: Iterable[str]
           ) -> Iterator[tuple[str | None, str]]:
    """Each object a file gave now, with the one of its kind that came from the file before, in the
    order the file has them; None for one that came from none. One of the same name, but for the
    number that tells the two apart, is the one before any other."""
    left = list(names)
    for new in added:
        same = [name for name in left if type(project[name]) is type(project[new])]
        called = re.sub(r' \(\d+\)$', '', new)
        old = next((name for name in same if name == called), same[0] if same else None)
        if old is not None:
            left.remove(old)
        yield old, new
