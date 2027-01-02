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
              'protection': 'aborted', 'fault': 'aborted', 'safe_stop': 'stopped_by_service',
              'not_started': 'did_not_start'}
#: and by its end's own word, for a run that kept no summary: as the control service reads them
_BY_OUTCOME = {
    'completed': 'complete', 'operator_stop': 'stopped', 'stopped': 'stopped',
    'safe_stop': 'stopped_by_service',
    **dict.fromkeys(('operator_abort', 'aborted', 'not_converged', 'held', 'limit_stop',
                     'sysid_level_unreachable', 'response_abort', 'drive_ceiling',
                     'input_overload', 'fault', 'law_fault', 'faulted', 'run_panicked',
                     'write_failed', 'write_behind', 'drive_underrun', 'loop_panicked',
                     'loop_faulted', 'reader_failed', 'source_failed'), 'aborted'),
    **dict.fromkeys(('reset', 'cleared', 'start_withdrawn', 'not_started', 'arm_refused',
                     'run_not_started'), 'did_not_start')}

#: each state a run ends in, as a person reads it
STATES = {'complete': 'Complete', 'stopped': 'Stopped', 'aborted': 'Aborted',
          'stopped_by_service': 'Stopped by the Service', 'did_not_end': 'Did Not End',
          'did_not_start': 'Did Not Start', 'other': 'Ended'}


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
    reason = _reason(record)
    if reason and reason != 'other':
        return _BY_REASON.get(reason, 'other')
    return _BY_OUTCOME.get(record.outcome, 'other')


def _reason(record: RunRecord) -> str:
    reason = (record.outcome_summary or {}).get('reason')
    return reason if isinstance(reason, str) else ''


def label_of(record: RunRecord) -> str:
    """How a run ended, as a person reads it: its state's words, or for an end this build has none
    for, the record's own."""
    state, reason = state_of(record), _reason(record)
    own = reason if reason != 'other' and reason else record.outcome
    return own.replace('_', ' ').title() if state == 'other' and own else STATES[state]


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
        if 'own' in test:
            test['own'] = [key for key in test['own'] if test[key]]
        kept = []
        for run in test['runs']:
            record = of(run['record'])
            if record:
                kept.append({**run, 'record': record,
                             'objects': [new for new in map(of, run['objects']) if new],
                             **({'origins': {
                                 key: {**each, 'name': of(each['name']) if each['name'] else None}
                                 for key, each in run['origins'].items()}}
                                if 'origins' in run else {})})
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


def ran(project: Mapping[str, Any], test: Mapping[str, Any], record: str) -> bool:
    """Whether a run ran the setup its test has now. One whose record keeps no configuration does not
    say, and counts as having."""
    setup, run = project[test['setup']], project[record]
    return not run.config or not isinstance(setup, TestSetup) or _ran(run, setup.module, setup.config)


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
    from ..io.run_folder import recorded_in

    records, listed = set(records_in(project)), []
    for entry in project.data_index:
        if entry.path and recorded_in(entry.path):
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
    time order, each run with what was computed from its data and what was `left` in its folder.
    `kept` is whether the project keeps the test, or it was gathered now from a file saved
    before."""
    kept = {test['id'] for test in project._tests}
    tests, loose = to_keep(project)
    for test in tests:
        test['kept'] = test['id'] in kept
        test.pop('own', None)                   # how it is kept, and nothing to read
        for key in ('setup', 'table'):
            test[key] = test[key] if test[key] in project else None
        test['runs'] = sorted((
            {**run, 'objects': [name for name in run['objects'] if name in project]}
            for run in test['runs'] if run['record'] in project),
            key=lambda run: _start(project, run['record']))
    runs = [run for test in tests for run in test['runs']] + loose
    for run in runs:
        run['objects'] = list(dict.fromkeys([*run['objects'], run['record']]))
        run.setdefault('left', [])
        for key in ('origins', 'state'):        # how it is kept, and nothing to read
            run.pop(key, None)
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


def its_own(project: Any, test: Mapping[str, Any]) -> list[str]:
    """Which of a test's 'setup' and 'table' are changed in place and go with it: those Apply Setup
    made for it, that no other test uses. One it was started from is someone else's, and a run's
    says what the run was made with."""
    tests, loose = to_keep(project)
    of_runs = {name for run in (*loose, *(run for each in tests for run in each['runs']))
               for name in run['objects']}
    return [key for key in ('setup', 'table') if key in test.get('own', ())
            and test[key] in project and test[key] not in of_runs
            and users(tests, test[key]) == [test['id']]]


def holds(project: Any, test: str) -> tuple[dict[str, Any], list[str], dict[str, str]]:
    """What goes with a test when it is removed, and what stays: the test, the objects that go, and
    those that stay, each with why: 'used', by another test, or 'started', what the test was only
    started from."""
    tests, _loose = to_keep(project)
    entry = find(tests, test)
    read = find(all_of(project)[0], entry['id'])
    own, stays = its_own(project, entry), {}
    goes = [entry[key] for key in own]
    for name in dict.fromkeys(
            [*(name for run in entry['runs'] for name in (*run['objects'], run['record'])),
             *(name for run in read['runs'] for name in run['objects'])]):
        if any(each != entry['id'] for each in users(tests, name)):
            stays[name] = 'used'
        elif name in project or name in project.unresolved:
            goes.append(name)
    for key in ('setup', 'table'):
        if entry[key] and entry[key] in project and entry[key] not in goes:
            stays[entry[key]] = 'used' if users(tests, entry[key]) != [entry['id']] else 'started'
    return entry, goes, stays


def removal_said(entry: Mapping[str, Any], goes: Sequence[str], stays: Mapping[str, str]) -> str:
    """What removing a test does, in the words to ask it with."""
    runs = len(entry['runs'])
    said = [f'{entry["name"]} holds {count_of(runs, "run")}.',
            f'Removing it removes {count_of(len(goes), "object")} from the project.' if goes
            else 'Removing it removes no object from the project.']
    for why, words in (('used', 'another test uses {}'),
                       ('started', 'the test was started from {}, and did not make {}')):
        names = [name for name, reason in stays.items() if reason == why]
        if names:
            them = 'it' if len(names) == 1 else 'them'
            said.append(f'{" and ".join(names)} {"stays" if len(names) == 1 else "stay"}: '
                        f'{words.format(them, them)}.')
    if runs:
        said.append('The run\'s folder on the disk stays.' if runs == 1
                    else 'The runs\' folders on the disk stay.')
    return ' '.join(said)


def content(obj: Any) -> str:
    """A digest of what an object holds, the same before and after a save. A run's record is told
    without its log, which is given notes long after the run ended."""
    from .environment import content_hash

    if isinstance(obj, RunRecord):
        obj = copy.copy(obj)
        obj.log = []
    return content_hash(obj)


def mark(project: Mapping[str, Any], test: Mapping[str, Any]) -> str:
    """One word for the setup and the channel table a test has now, the same before and after a
    save and another once either is changed."""
    return '-'.join(content(project[test[key]])[:16] if test[key] else 'none'
                    for key in ('setup', 'table'))


def origins_of(project: Any, run: Mapping[str, Any], brought: Mapping[str, Any],
               waiting: Mapping[str, Any], same: bool) -> dict[str, dict[str, Any]]:
    """What each object of a run is in the run, by its name there: `name`, what the project calls
    it, None for one a person removed or merged, and `is`, the digest of what came, None where that
    is not known. As the run kept it, else told by what the objects hold, by what the index says the
    file called them, by the records of a history (`waiting`, the run's by name), and then by their
    names: nothing is told by its kind. `same` is whether the project's objects were read from the
    very file `brought` was. One not found in the project was taken out of it where that file had
    it, or where the run's record in the project says that the run had it then (`_had`)."""
    if 'origins' in run:
        return copy.deepcopy(dict(run['origins']))
    if not run.get('record'):
        return {}                               # the project has nothing of the run
    mine = {name: project[name] for name in run['objects']
            if name in project and name not in project.provenance}
    digests = {name: content(obj) for name, obj in brought.items()}
    holds = {content(obj): name for name, obj in reversed(mine.items())} if brought else {}
    in_file = {name: called for entry in project.data_index
               for name, called in entry.in_file.items()}
    out: dict[str, dict[str, Any]] = {}

    def found(name: str, there: str | None, known: str | None) -> None:
        if name not in out and there in mine and type(mine[there]) is (
                type(brought[name]) if name in brought else TimeHistory):
            out[name] = {'name': there, 'is': known}
            del mine[there]

    for name, digest in digests.items():
        found(name, holds.get(digest), digest)
    for name in (*brought, *waiting):
        known = digests.get(name) if same else None
        found(name, next((each for each in mine if in_file.get(each) == name), None), known)
        found(name, name if in_file.get(name, name) == name else None, known)
    for name, history in waiting.items():
        alike = [each for each, obj in mine.items() if isinstance(obj, TimeHistory)
                 and obj.stored.shape[-1] == history.samples and history.records
                 and tuple(zip(map(str, obj.response_dof), map(str, obj.ordinate_dim),
                               strict=True)) == history.records]
        found(name, alike[0] if len(alike) == 1 else None, None)
    record = next((project[name] for name in run['objects']
                   if isinstance(project.get(name), RunRecord)), None)
    now = next((obj for obj in brought.values() if isinstance(obj, RunRecord)), None)
    for name in (*brought, *waiting):
        if name not in out and (same or record is not None and _had(
                record, now, name, brought.get(name), waiting.get(name))):
            out[name] = {'name': None, 'is': digests.get(name)}
    return out


def _had(record: RunRecord, now: RunRecord | None, name: str, obj: Any, history: Any) -> bool:
    """Whether a run had an object when its `record` was taken: all it has `now`, where the record
    is the same now, and else what the record of then names. One it says something was wrong with
    may not have been made then."""
    if now is not None and content(record) == content(now):
        return True
    if isinstance(obj, ChannelTable):
        return True
    of = history.streams if history is not None else (name,)
    held = record.streams if history is not None else record.results
    return all(each in held and not any(repr(each) in said for said in record.missing)
               for each in of)


def paired(project: Mapping[str, Any], names: Sequence[str], added: Sequence[str],
           in_file: Mapping[str, str]) -> Iterator[tuple[str | None, str]]:
    """Each object a file gave now, with the one that came from the file before that is the same
    in it, in the order the file has them; None for one that came from none. `in_file` is what each
    was called in the file, where the index says. One of another name is the one before only where
    the file gave a single object both times: its kind alone tells nothing."""
    def called(name: str) -> str:
        return in_file.get(name) or re.sub(r' \(\d+\)$', '', name)

    left = list(names)
    for new in added:
        same = [name for name in left if type(project[name]) is type(project[new])]
        old = next((name for name in same if called(name) == called(new)), None)
        if old is None and len(names) == len(added) == 1:
            old = next(iter(same), None)
        if old is not None:
            left.remove(old)
        yield old, new
