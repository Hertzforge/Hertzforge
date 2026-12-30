"""What every operation of Specify says, and what its record and its sheet then say, is worded one
way: a count with its noun's right form, a frequency to four figures, a duration in the largest
unit that fits, a unit said once, and no hash and no key of the program."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

import hertzforge
from hertzforge.core.derivation import DerivationRecord, open_findings
from hertzforge.core.environment import KINDS
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.report import derivation as told
from hertzforge.service import display_units, server, typed_units
from hertzforge.service.ops_environment import STAGE_LABELS

from .specify_clients import Client
from .specify_projects import OPERATIONS, asked
from .specify_states import ask
from .specify_states import request as asked_of

_NUMBER = r'(?<![\w.])\d[\d,]*(?:\.\d+)?(?:e[+-]?\d+)?'
BAD = {
    # 12800 Hz is a rate as it stands; 44.5449 Hz is five figures nobody reads
    'more than four figures of a frequency':
        re.compile(r'(?<![\w.])(?=[\d.]*\.\d)(?:0\.0*)?(?:\d\.?){5,}'
                   r'(?= Hz\b(?!/| a )| to [\d.]+ Hz\b)(?<!\.)'),
    'one of several': re.compile(
        r'(?<![\w.,-])1 (?:records|channels|events|sources|runs|lines|samples|frames|findings|'
        r'breakpoints|points|steps|tones|sines|shocks|sweeps|bands|controls|drives|segments|'
        r'octaves|places|others|are|were|have)\b'),
    'several of one': re.compile(
        r'(?<![\w.,/-])(?:[2-9]|[1-9]\d+) (?:record|channel|event|source|frame|finding|'
        r'breakpoint|step|tone|shock|segment|place)(?: (?:is|was|has|holds)\b|[.,;)]|$)'),
    'an exponent': re.compile(r'(?<![\w])\d+(?:\.\d+)?e[+-]?0?[0-4]\b'),
    'a duration in too small a unit': re.compile(r'(?<![\w.])(?:\d{4,}|\d{1,3}(?:,\d{3})+)'
                                                 r'(?:\.\d+)? (?:s|seconds)\b(?!/)'),
    'a unit said twice': re.compile(
        r'\b(kurtosis|local standard deviations|standard deviations|samples|lines|frames|octaves)\b'
        r'(?:[^.;|]{0,30})\bagainst [\d.]+ \1\b'),
    'a limit with no unit': re.compile(
        r'\b[\d.]+ (dB|g|m/s²?|in/s|in|mm|m|N|lbf|V|%|Hz)\b[^.;|]{0,60}, against [\d.]+(?=\.?$|[.,;)|] )'),
    'a frequency said twice': re.compile(r'at ([\d.]+ Hz)\b[^|;]{0,40}\bat \1'),
    'a hash': re.compile(r'\bsha256\b|\bhash\b|\((?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\)'),
    'a raw value': re.compile(r'\b\d+[XYZ][+-]: \d+\.0 |\(g\)²'),
    'a key of the program': re.compile(r'\b(?!t60\b)[a-z]{2,}_[a-z]+(?:_[a-z]+)*\b(?! Hz)'),
}
#: a view's words nobody reads: what the shell acts on, not what it shows
KEYS = {'view', 'role', 'status', 'link', 'operation', 'param', 'params', 'kind', 'op', 'scale',
        'shape', 'key', 'value', 'options_from', 'chosen', 'finding', 'group', 'object', 'opens',
        'color', 'dof', 'objects', 'records', 'geometry', 'workspace', 'stage'}


#: columns the shell acts on: a finding is shown in the words of `Shown`
ACTED_ON = {'Id', 'Again', 'Operation', 'Operations', 'Param', 'Opens with', 'Opens on',
            'Offers', 'Opens', 'Field'}

def said_in(value, within=''):
    """The words of an answer a person reads."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict) and {'columns', 'rows'} <= set(value) and all(
            isinstance(each, str) for each in value['columns']):
        kept = [k for k, each in enumerate(value['columns']) if each not in ACTED_ON
                and (each not in ('Finding', 'Value') or 'Shown' not in value['columns'])]
        yield from (value.get('title') or '', *value['columns'])
        for row in value['rows']:
            yield from said_in([row[k] for k in kept if k < len(row)])
    elif isinstance(value, dict):
        for key, each in value.items():
            if key not in KEYS:
                yield from said_in(each, key)
    elif isinstance(value, (list, tuple)) and len(value) < 400:
        for each in value:
            yield from said_in(each, within)


#: the start of a record's checksum, as a sheet prints it: `6019309744e0` is no number
DIGEST = re.compile(r'`[0-9a-f]{12}`')


def faults(words, names=()):
    """The bad patterns in the words, each with what it was found in."""
    found = []
    for text in words:
        read = DIGEST.sub('it', text)
        for name in sorted(names, key=len, reverse=True):
            read = read.replace(name, 'it')
        for fault, pattern in BAD.items():
            match = pattern.search(read)
            if match:
                found.append((fault, match.group(0), text[:240]))
    return found


def of_the_record(project):
    """What the project's records say: each step, each finding and the sheet."""
    for record in project.values():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            yield step['note']
        life = project.get(record.environment)
        event = None if life is None else next(
            (each for each in life.events if each['name'] == record.event), None)
        for each in open_findings(project, record, life, event):
            yield from (each.words, each.action, each.effect)
    for block in told.derivation_blocks(project):
        yield from said_in(str(block.get('text', '')).splitlines())


def test_the_start_of_a_checksum_is_not_read_as_a_number():
    """Some checksums are digits about one e, and those must not fail the wording by chance."""
    assert faults(['Its record begins `6019309744e0`.']) == []
    assert [fault for fault, *_ in faults(['It is `6e0` over 6019309744e0 cycles.'])] == ['an exponent']


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_what_an_operation_says_is_worded_one_way(op, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    names = [str(each) for each in (*project, *params.values()) if len(str(each)) > 3]
    answer = ask(project, op, **params)
    assert answer.kind == 'ok', answer.said
    words = [*said_in(answer.views), *of_the_record(project)]
    bad = faults(dict.fromkeys(words), [*names, *project])
    assert not bad, json.dumps(bad, indent=1)


@pytest.mark.parametrize(('text', 'fault'), [
    ('44.5449 to 897.97 Hz', 'more than four figures of a frequency'),
    ('over at 1902.73 Hz', 'more than four figures of a frequency'),
    ('1 of the 1 records of', 'one of several'),
    ('6e+04 samples', 'an exponent'),
    ('of 36000 s', 'a duration in too small a unit'),
    ('9.767 kurtosis, highest frame, against 5 kurtosis', 'a unit said twice'),
    ('4.632 m/s at the highest line, against 1.27. The line is', 'a limit with no unit'),
    ('Model sha256:4', 'a hash'),
    ('Spikes on 1Z+ (4f0a92be)', 'a hash'),
    ('102Z+: 1.0 (g)²/Hz', 'a raw value'),
    ('type it under leave_out', 'a key of the program')])
def test_each_pattern_finds_what_it_is_for(text, fault):
    assert fault in {each[0] for each in faults([text])}


@pytest.mark.parametrize('op', ['derive_specification', 'combine_sources'])
def test_a_tolerance_limit_records_its_factor(op, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    answer = ask(project, op, **{**params, 'statistic': 'tolerance'})
    assert answer.kind == 'ok', answer.said
    limits = [entry['limit'][-1] for each in project.values() if isinstance(each, DerivationRecord)
              for step in each.steps for entry in step['quality'] if 'limit' in entry]
    assert limits and all(each['k'] > 0.0 and each['records'] >= 2 for each in limits)


# --- every operation, in both systems --------------------------------------------------------

INCHES = 'in-slinch-lbf-s (g)'
SYSTEMS = ('m-kg-N-s', INCHES)
_DECIMAL = re.compile(r'(?<![\w.:/+-])-?\d[\d,]*\.\d+(?:e[+-]?\d+)?(?![\w:]|\.\d)')
#: where more than four figures are said for a reason
EXACT = {
    'a place on a record\'s clock, to a tenth of a millisecond': re.compile(
        r'Event \d+ at [\d.]+ s\b'),
    'the version of the program and of its record': re.compile(r'Hertzforge [\d.]+')}
#: and the columns: a time on the clock of a record, and a tone in a table that classes them,
#: told from the next record's by hundredths of a hertz
EXACT_COLUMNS = {'[s]': (), '[Hz]': ('Class',)}
#: a record's seal, which a sheet and a replay give for a person to compare
SEAL = re.compile(r'record `hertzforge-derivation|Its record begins `|^[0-9a-f]{64}$')
#: a tolerance is the same number either way, two fields may hold one time, and a list of
#: levels may hold one twice
SAID_TWICE = re.compile(r'\+([\d.]+) dB, −\1 dB|([\d.]+) dB below, \2 dB above|Values as understood'
                        r'|^[\d.]+ g peak(?:, [\d.]+ g peak)+$|of a record of|of service, at')
_TWICE = re.compile(r'(?<![\d.])(\d[\d.]* (?:Hz|dB|g|s|%))(?![\w/]).*(?<![\d.])\1(?![\w/])')
_HASH = re.compile(r'[\[(](?=[0-9a-f]*[a-f])[0-9a-f]{8}[\])]|'
                   r'\b(?=[a-f]*\d)(?=\d*[a-f])[0-9a-f]{12,}\b')
_SI = re.compile(r'(?<![(\d.])\d[\d.]* (?:\(m/s²\)²/Hz|m/s²|m/s|N|kg|m)(?![\w²^*/·])')
#: a unit of SI told in words with no number: 'a threshold in m/s² rms', '0.2 in SI'
_IN_SI = re.compile(r'\b(?:in|as) (?:an? )?(?:SI\b|(?:\(m/s²\)²/Hz|m/s²|m/s|N|kg)(?![\w²^*/·]))')
#: the modules of the core whose sentences Specify says
OF_SPECIFY = {
    'shock_environment', 'fatigue', 'screening', 'mission', 'derivation', 'specify_findings',
    'environment', 'reference_matrix', 'matrix_checks', 'channel_health', 'made_from',
    'wording', 'sine_environment', 'sine_tracking', 'sine_profile', 'sine_frequency',
    'sweep_rate', 'sweep_reach', 'dwell', 'tailoring', 'tailoring_policy', 'tailoring_classes',
    'tailored', 'snr', 'shock_check', 'shock_synthesis', 'shocks', 'shaker', 'replication',
    'replication_condition', 'replication_fit', 'overload', 'profile_shape', 'profile_damage',
    'article_model', 'field_to_lab', 'limit_words', 'specify_check', 'kurtosis', 'time_mask',
    'tones', 'tone_phase', 'stroke', 'requirement', 'rms_check', 'rigid_check',
    'transmissibility'}
_PARAMS = re.compile('`(?:' + '|'.join(sorted(
    {param.name for op in OPERATIONS.values() for param in op.params})) + ')`')


#: the package's classes, as a program names them: `ShockSpecification` for a shock spectrum
CLASSES = sorted({
    node.name for path in Path(hertzforge.__file__).parent.rglob('*.py')
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))) if isinstance(node, ast.ClassDef)
    and re.fullmatch(r'(?:[A-Z][a-z0-9]+){2,}', node.name)})
_CLASS = re.compile(r'\b(?:' + '|'.join(CLASSES) + r')\b')


def figures(number):
    """How many figures a number is written with."""
    return len(re.sub(r'e.*|[.,]', '', number).lstrip('-0'))


def cells(views):
    """The text of the tables that keeps its figures, by the columns it is in."""
    for view in views if isinstance(views, list) else ():
        if view.get('view') == 'table':
            for k, heading in enumerate(view['columns']):
                if any(heading.endswith(unit) and (not beside or set(beside) & set(view['columns']))
                       for unit, beside in EXACT_COLUMNS.items()):
                    yield from (row[k] for row in view['rows'] if k < len(row))


def more_faults(words, names, units, exact=()):
    """What `faults` does not look for, each with the text it is in."""
    out, names = [], sorted({str(each) for each in names if len(str(each)) > 3}, key=len,
                            reverse=True)
    for text in dict.fromkeys(words):
        if SEAL.search(text):
            continue
        read = DIGEST.sub('it', text)
        for name in names:
            read = read.replace(name, 'it')
        plain = read
        for why in EXACT.values():
            plain = why.sub('', plain)
        if text not in exact:
            out += [('more than four figures', each, text[:300])
                    for each in _DECIMAL.findall(plain) if figures(each) > 4]
        out += [('a hash', each, text[:300]) for each in _HASH.findall(read)]
        out += [('a class of the program', each, text[:300]) for each in _CLASS.findall(read)]
        out += [('a parameter by its code name', each, text[:300])
                for each in _PARAMS.findall(read) if not text.startswith(('|', '#', '-'))]
        if units == INCHES:
            out += [('a unit not shown', each, text[:300])
                    for each in (*_SI.findall(read), *_IN_SI.findall(read))]
        out += [('a value said twice', found.group(1), text[:300])
                for each in re.split(r'(?<=[.;|])\s', read) if not SAID_TWICE.search(each)
                and (found := _TWICE.search(each))]
    return out


#: the columns that say what a person does about a finding, a sentence each
CLEARS = {'What clears it': '', 'Default action': 'Waiting for a person'}


def not_one_sentence(views, names):
    """What the tables of an answer say clears a finding, where it is not one sentence in sentence
    case that offers accepting it once and as itself."""
    names = sorted({*names, *(op.title for op in OPERATIONS.values()), *STAGE_LABELS.values(),
                    'Margin and Duration'}, key=len, reverse=True)
    for view in views:
        if view.get('view') != 'table':
            continue
        for k in [k for k, each in enumerate(view['columns'])
                  if CLEARS.get(each) in ('', view['title'])]:
            for said in {row[k] for row in view['rows']}:
                read = re.sub(r'"[^"]*"', 'it', said)
                for name in names:
                    read = read.replace(name, 'it')
                if (re.search(r'(?<=[a-z;,(] )[A-Z][a-z]|(?<=[a-z])[.] ', read) or read.count('ccept') > 1
                        or 'again (' in read or 'Use it as it is' in said):
                    yield 'not one sentence', said, view['title']


_BARE = re.compile(r'-?\d[\d,]*(?:\.\d+)?(?:e[+-]?\d+)?')
_WITH_UNIT = re.compile(_BARE.pattern + r' [^\d\s].*')
#: a count and a ratio, which have no unit to say
UNITLESS = {'Frames', 'Peak over rms'}


def bad_columns(views):
    """The columns of a table a person reads that are blank in every row, and those of numbers with
    no unit beside a cell that says one."""
    for view in views:
        if view.get('view') != 'table' or not view['rows']:
            continue
        for k, heading in enumerate(view['columns']):
            held = [row[k] for row in view['rows']]
            if not any(held) and not view.get('edit') and not any(
                    each <= set(view['columns']) for each in display_units.READ_BY_HEADING):
                yield 'a column with nothing in it', heading, view['title']
            if '[' in heading or 'Unit' in view['columns'] or heading in UNITLESS:
                continue
            for row in view['rows']:
                if _BARE.fullmatch(row[k]) and any(
                        _WITH_UNIT.fullmatch(row[j]) for j in (k - 1, k + 1) if 0 <= j < len(row)):
                    yield 'a number with no unit', row[k], f'{view["title"]}, {heading}'


def answers(op, path, units):
    """The words of what an operation answers, run and as its preview, and then of what its
    derivation says of itself; with the names in them and the cells that keep their figures."""
    for preview in (False, True):
        operation = OPERATIONS[op]
        if preview and not operation.previews:
            continue
        project, params = asked(op, path.with_name(f'{preview}.hforge'))
        if preview and operation.commits:
            params = {**params, operation.commits: False}
        client = Client(project, units=units)
        yield from _said(client, op, params, preview and not operation.commits)
        for record in [name for name, obj in project.items() if isinstance(obj, DerivationRecord)]:
            for asks, given in (('open_findings', {}), ('derivation_stages', {}),
                                ('bring_up_to_date', {'keep': False})):
                yield from _said(client, asks, {'derivation': record, **given}, False,
                                 asks != 'bring_up_to_date')


def _said(client, op, params, preview, must=True):
    answer = client.ask('op.run', op=f'project.{op}', params=params,
                        **({'preview': True} if preview else {}))
    assert answer.ok or not must, (op, answer.error)
    if answer.ok:
        views = answer.result['views']
        names = [str(each) for each in (*client.project, *params.values()) if len(str(each)) > 3]
        yield list(said_in(views)), names, set(cells(views)), [
            *not_one_sentence(views, names), *bad_columns(views)]


@pytest.mark.parametrize('units', SYSTEMS, ids=['si', 'inches'])
@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_every_answer_and_preview_is_worded_in_the_units_shown(op, units, tmp_path):
    bad = []
    for words, names, exact, more in answers(op, tmp_path / 'spec.hforge', units):
        bad += more
        bad += [*faults(dict.fromkeys(words), names), *more_faults(words, names, units, exact)]
    assert not bad, json.dumps(list(dict.fromkeys(bad)), indent=1, ensure_ascii=False)


def test_the_operations_are_asked_of_an_event_of_every_kind(tmp_path):
    kinds = set()
    for op in OPERATIONS:
        project, _params = asked(op, tmp_path / f'{op}.hforge')
        kinds |= {event['kind'] for obj in project.values() for event in getattr(obj, 'events', ())
                  if isinstance(event, dict) and 'kind' in event}
    assert {'random', 'shock', 'sine', 'random_and_tones', 'replication'} <= kinds
    assert asked_of('derive_reference_matrix')[0] is not None      # several shakers
    assert 'life_damage' in OPERATIONS                             # a mission


@pytest.mark.parametrize('kind', KINDS)
def test_a_specification_of_another_kind_than_its_events_is_said_in_words(kind):
    bad, said = [], []
    for issued in ('issue_to_random', 'issue_to_sine', 'issue_to_srs', 'issue_to_twr'):
        project, _params = asked(issued)
        for event in project['Life'].events:
            event['kind'] = kind
        for words, names, exact, _more in _said(
                Client(project, units=INCHES), 'plan_specifications', {'environment': 'Life'}, False):
            said += [each for each in words if 'is not how' in each]
            bad += [*faults(words, names), *more_faults(words, names, INCHES, exact)]
    assert said and not bad, bad


#: requests beside the one of each operation, for what only they bring out
BESIDE = {
    'a profile far over its limit': ('shape_profile', {
        'shape': 'lines', 'max_breakpoints': 3, 'max_overshoot_db': 1.0}),
    'a limit over one record': ('limit_sines', {'more': '', 'statistic': 'envelope'}),
    'a shock range nobody stated': ('propose_shocks', {'accept': ''})}


@pytest.mark.parametrize('units', SYSTEMS, ids=['si', 'inches'])
@pytest.mark.parametrize('what', BESIDE)
def test_what_an_unusual_request_says(what, units, tmp_path):
    op, given = BESIDE[what]
    project, params = asked(op, tmp_path / 'spec.hforge')
    client = Client(project, units=units)
    bad = []
    for words, names, exact, more in (
            *_said(client, op, {**params, **given}, False),
            *_said(client, 'open_findings', {'derivation': 'Record'}, False)):
        bad += [*more, *faults(dict.fromkeys(words), names), *more_faults(words, names, units, exact)]
    assert not bad, json.dumps(list(dict.fromkeys(bad)), indent=1, ensure_ascii=False)


def test_one_of_a_thing_counted_in_a_finding_is_said_as_one():
    one = SpecifyFinding.of('few_records', record_name='Report', measured=1.0,
                            measure='records, the effective count of 4', limit=14.0)
    assert ': 1 record, the effective count of 4, against 14' in one.name
    assert not faults([one.name, one.describe()])
    assert 'against 14' in one.describe()


@pytest.mark.parametrize('units', SYSTEMS, ids=['si', 'inches'])
def test_what_suggest_says_is_worded_the_same(units):
    project, params = asked('expand_field')
    client = Client(project, units=units)
    said = client.ask('project.suggest_controls', **{**params, 'controls': '', 'count': 1})
    assert said.ok, said.error
    reason = said.result['reason']
    assert 'ask for more under "' in reason
    names = [str(each) for each in (*project, *params.values()) if len(str(each)) > 3]
    assert not [*faults([reason], names), *more_faults([reason], names, units)]


@pytest.mark.parametrize(('text', 'units', 'fault'), [
    ('386.472', INCHES, 'more than four figures'),
    ('-0.00219851', INCHES, 'more than four figures'),
    ('it rests on Run (cd9d7829), which', INCHES, 'a hash'),
    ('ask for more in `count` ("Points")', INCHES, 'a parameter by its code name'),
    ('over its background of 0.497 m/s² rms', INCHES, 'a unit not shown'),
    ('State a background or a threshold in m/s² rms', INCHES, 'a unit not shown'),
    ('the level the record rests at (60 in SI) was taken off', INCHES, 'a unit not shown'),
    ('Spec is a ShockSpecification, which random events', INCHES, 'a class of the program'),
    ('14.42 dB over the limit at 425 Hz, against 3 dB, at 425 Hz', INCHES, 'a value said twice')])
def test_each_of_these_is_found(text, units, fault):
    assert fault in {each[0] for each in more_faults([text], (), units)}


# --- a refusal ---------------------------------------------------------------------------------

#: a parameter in a sentence the way a program writes it: in backticks or as `param "name"`
_CODED = re.compile(r'`(\w+)`|param "(\w+)"')


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_a_form_asks_for_no_number_in_a_unit_other_than_the_one_displayed(op):
    bad = []
    for param in OPERATIONS[op].params:
        said = [param.label, param.required_when or '', typed_units.reads(param),
                *(f'{each.label} {each.help or ""}' for each in param.options or ())]
        bad += [(param.name, each) for each in said if _IN_SI.search(each)]
        # and what a bare number is in is said once
        bad += [(param.name, each) for each in said if each.count('unless `units.system`') > 1]
    assert not bad


def coded(text, op=None):
    """The code names in a sentence: any in backticks, and those of `op` with an underscore."""
    names = {param.name for param in OPERATIONS[op].params if '_' in param.name} if op else ()
    return [*(one or two for one, two in _CODED.findall(text)),
            *(name for name in names if re.search(rf'(?<!\w){name}(?!\w)', text))]


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_a_refusal_says_the_label_and_carries_the_code_name_as_data(op, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    client = Client(project, units=INCHES)
    for param in OPERATIONS[op].params:
        answer = client.ask('op.run', op=f'project.{op}', params={**params, param.name: ['x']})
        assert not answer.ok, param.name
        assert not coded(answer.error['message'], op), answer.error
        assert not _CLASS.search(answer.error['message']), answer.error
        assert answer.error['detail']['param'] == param.name, answer.error
    answer = client.ask('op.run', op=f'project.{op}', params={**params, 'no_such': 1})
    assert not coded(answer.error['message'], op), answer.error
    assert answer.error['detail']['param'] == 'no_such'
    assert {param.name for param in OPERATIONS[op].params} == set(answer.error['detail']['takes'])


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_a_refusal_of_an_object_of_another_kind_names_no_class(op, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    client, bad = Client(project, units=INCHES), []
    one_of_each = {type(obj).__name__: name for name, obj in project.items()}
    for param in OPERATIONS[op].params:
        if not params.get(param.name) or params[param.name] not in [*project]:
            continue
        for other in one_of_each.values():
            answer = client.ask('op.run', op=f'project.{op}', preview=OPERATIONS[op].previews,
                                params={**params, param.name: other})
            if not answer.ok:
                bad += more_faults([answer.error['message']], [*project], INCHES)
    assert not bad, bad


@pytest.mark.parametrize(('op', 'given', 'label', 'names'), [
    ('shape_profile', {'max_breakpoints': None, 'keep': True}, 'Breakpoints', 'max_breakpoints'),
    ('derive_specification', {'dof': '5W'}, 'DOF', 'dof'),
    ('screen_data', {'quiet_from_s': 1.0, 'quiet_to_s': 0.0}, 'Quiet to', 'quiet_to_s'),
    ('screen_data', {'quiet_from_s': 2.0, 'quiet_to_s': 1.0}, 'Quiet to', 'quiet_to_s'),
    ('shape_shock', {'slope': 'straight', 'points': None}, 'Points allowed', 'points')])
def test_what_an_operation_refuses_itself_does_too(op, given, label, names, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    answer = Client(project).ask('op.run', op=f'project.{op}', params={**params, **given})
    assert not answer.ok
    assert label.lower() in answer.error['message'].lower() and not coded(answer.error['message'])
    assert answer.error['detail']['param'] == names


def test_no_sentence_of_specify_is_written_with_a_code_name():
    names = {param.name for op in OPERATIONS.values() for param in op.params}
    found = []
    for path in sorted(Path(server.__file__).parent.glob('ops_specify*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        docs = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
                and isinstance(node.body[0], ast.Expr)}
        found += [(path.name, node.lineno, each) for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and id(node) not in docs for each in re.findall(r'`(\w+)`', node.value)
                  if each in names]
    assert not found


def test_no_sentence_of_the_core_says_a_number_is_in_si():
    """One with its unit is shown in the display unit (`display_units.quantities_in_words`); one
    that says a unit without a number is not."""
    folder, found = Path(hertzforge.__file__).parent, []
    for path in sorted([*folder.glob('core/*.py'), *folder.glob('service/ops_specify*.py')]):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        if path.parent.name == 'core' and path.stem not in OF_SPECIFY:
            continue
        docs = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
                and isinstance(node.body[0], ast.Expr)}
        found += [(path.name, node.lineno, node.value) for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and id(node) not in docs and _IN_SI.search(node.value)
                  # what two terms or two sides were each held in is the fault these say
                  and not re.search('in SI against terms|one side in g, the other', node.value)]
    assert not found


def test_what_a_finding_is_held_against_has_its_unit_and_no_column_is_blank():
    project, params = asked('shape_shock')
    client = Client(project, units=INCHES)
    answer = client.ask('op.run', op='project.shape_shock', params=params)
    assert answer.ok, answer.error
    tables = {view['title']: view for view in answer.result['views'] if view['view'] == 'table'}
    found = [dict(zip(tables['Findings']['columns'], row, strict=True))
             for row in tables['Findings']['rows']]
    (severe,) = (row for row in found if row['Size'].endswith('in/s at the highest line'))
    assert severe['Against'] == '50 in/s'
    assert 'Control' not in tables['Breakpoints']['columns']
    # the open findings say the same amounts, and the name it is accepted by is as it was
    listed = client.ask('op.run', op='project.open_findings', params={'derivation': 'Record'})
    said = [dict(zip(view['columns'], row, strict=True)) for view in listed.result['views']
            if view['view'] == 'table' for row in view['rows']]
    (one,) = (row for row in said if row['Finding'].startswith('Pseudo-velocity over'))
    assert f'{severe["Size"]}, against 50 in/s' in one['Shown']
