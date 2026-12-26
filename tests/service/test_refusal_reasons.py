"""Every reason the control service can give for a refusal, a hold or the end
of a Model Finder run is in the protocol's closed lists.

The reasons are read out of the service's Rust source, so one that is added
there and not to `schema/protocol.schema.json` fails here by name. A reason
that is worked out and not written at the refusal has its own row in
`WORKED_OUT`, which says where its names are; a new one without a row fails.
"""

import functools
import json
import re
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT / 'crates/sds-control/src'
SCHEMA = json.loads((ROOT / 'schema/protocol.schema.json').read_text(encoding='utf-8'))
#: a reason's name as a Rust literal
NAME = re.compile(r'"([a-z][a-z0-9_]*)"')

#: a refusal whose reason is worked out: the file under `crates/sds-control/src`
#: and the expression, and where its names are written: a file under `crates/`,
#: and what they lie between
HOLD = 'hertzforge-article-model/src/hold.rs'
HELD = [(HOLD, ' refusal(', ','), (HOLD, '(refusal(', ',')]
WORKED_OUT = {
    ('server_instruments.rs', 'reason'): [
        ('sds-control/src/server_instruments.rs', 'let reason = match e {', '};')],
    ('server_mimo_mixed.rs', 'why'): [
        ('sds-control/src/mimo_mixed/config.rs', 'pub fn floor_law(', '\n}\n'),
        ('sds-control/src/mimo_mixed/config.rs', 'pub fn tone_law(', '\n}\n')],
    ('server_approvals.rs', 'reason'): [
        ('sds-control/src/server_seat.rs', 'fn series_hold(', '\n    }\n')],
    ('server_series.rs', 'r.reason'): [
        ('sds-control/src/series/runner.rs', 'Refused::new(', ','),
        ('sds-control/src/series/signing.rs', 'Refused::new(', ',')],
    ('server_series.rs', 'e.reason'): [
        ('sds-control/src/series_record.rs', 'reason: "', ',')],
    ('station.rs', 'self.reason'): [
        ('sds-control/src/station.rs', 'reason: "', ','),
        ('sds-control/src/server.rs', 'reason: "', ',')],
    ('server_seat.rs', 'reason'): [
        ('sds-control/src/seat_setting.rs', 'pub fn walk_away_refusal(', '\n    }\n')],
    ('stored_model.rs', 'reason'): [
        ('sds-control/src/stored_model.rs', 'let reason = match e {', '};'),
        ('sds-control/src/stored_model.rs', 'let not_measured = if', '};')],
    ('stored_model.rs', 'e.name()'): [
        ('hertzforge-article-model/src/adapt.rs', "pub fn name(&self) -> &'static str {", '\n    }\n')],
    ('stored_model.rs', 'r.name'): HELD,
    ('stored_model/seat.rs', 'r.name'): HELD,
    ('server_mimo_twr.rs', 'named'): [
        ('sds-control/src/server_mimo_twr.rs', 'return vec![(', ','),
        ('sds-control/src/server_mimo_twr.rs', 'reasons.push((', ','),
        ('sds-control/src/server_mimo_twr.rs', 'let named = ', ';')],
    ('mimo_twr/reference.rs', 'e.rule.as_str()'): [
        ('hertzforge-mimo-twr/src/reference.rs', 'impl ReferenceRule {', '\n}\n')],
    ('mimo_mixed/run.rs', 'name'): [
        ('hertzforge-mimo-mixed/src/service/ident.rs', ' name: "', ','),
        ('hertzforge-mimo-mixed/src/service/mod.rs', ' name: "', ',')],
    ('mimo_mixed/mod.rs', '*reason'): [
        ('sds-control/src/mimo_mixed/mod.rs', 'pub const NOT_BUILT', '];')],
    ('mimo_mixed/mod.rs', 'reason'): [
        ('sds-control/src/mimo_mixed/mod.rs', 'pub const NOT_BUILT', '];')],
    ('mimo_sine/run.rs', 's.rule.as_str()'): [
        ('hertzforge-mimo-sine/src/setup.rs', 'impl SetupRule {', '\n}\n')],
    ('modal_test/run.rs', 'e.reason'): [
        ('hertzforge-modal-test/src/session.rs', ' refused(', ','),
        ('hertzforge-modal-test/src/session.rs', '(refused(', ',')]}


#: what the rules of a series answer the service itself with, when it hands them the
#: outcome of another step: no client is told of it
NOT_SENT = {'wrong_outcome'}


@functools.cache
def _source(path: Path) -> str:
    """A Rust file without its comments and its own tests, every line in place."""
    text = path.read_text(encoding='utf-8')
    text = re.split(r'\n#\[cfg\(test\)\]\nmod \w+ \{', text)[0]
    return re.sub(r'(?m)^[ \t]*//.*$', '', text)


def _between(path: str, start: str, end: str) -> str:
    """Every stretch of a file from `start` to the next `end`."""
    text = _source(ROOT / 'crates' / path)
    found = [part.split(end, 1)[0] for part in text.split(start)[1:]]
    assert found, f'{path} has no "{start}" any more: say where its reasons are now'
    # A start that ends in a quote begins a name.
    return '\n'.join('"' * start.endswith('"') + part for part in found)


def _arguments(text: str, at: int) -> list[str]:
    """The arguments of the call whose bracket opens just before `at`."""
    out, depth, quoted, start, i = [], 0, False, at, at
    while i < len(text):
        c = text[i]
        if quoted:
            i += c == '\\'
            quoted = c != '"'
        elif c == '"':
            quoted = True
        elif c in '([{':
            depth += 1
        elif c in ')]}':
            if depth == 0:
                break
            depth -= 1
        elif c == ',' and depth == 0:
            out.append(text[start:i].strip())
            start = i + 1
        i += 1
    return [*out, text[start:i].strip()]


#: a function that makes a refusal of the reason it is given first
MAKER = re.compile(r"(pub(?:\([^)]*\))? )?fn (\w+)\s*\(\s*(\w+): &'static str,[^{;]*?\)\s*->\s*MethodError\b")


def _hands_on(text: str, at: int, reason: str) -> bool:
    """Whether the call at `at` is in a function that makes a refusal of the
    reason it is given, and hands that reason on."""
    for m in MAKER.finditer(text):
        if m[3] == reason and m.start() < at:
            indent = text[text.rfind('\n', 0, m.start()) + 1:m.start()]
            if at < text.find(f'\n{indent}}}', m.end()):
                return True
    return False


def refusals() -> list[tuple[str, int, str]]:
    """Each refusal in the control service's source: its file, its line and
    the expression of its reason."""
    files = {str(path.relative_to(CONTROL).as_posix()): _source(path)
             for path in sorted(CONTROL.rglob('*.rs')) if not path.stem.endswith('tests')}
    makers = {name: [m[2] for m in MAKER.finditer(text)] for name, text in files.items()}
    every = {made for names in makers.values() for made in names}
    shared = {m[2] for text in files.values() for m in MAKER.finditer(text) if m[1]}
    out = []
    for name, text in files.items():
        for made in every:
            # A file's own function of that name that takes no reason is another thing.
            own = re.search(rf'\b(?:fn {made}\s*[(<]|let {made} = )', text)
            if made not in makers[name] and (own or made not in shared):
                continue
            for m in re.finditer(rf'(?<!fn )(?<!MethodError::)\b{made}\(', text):
                reason = _arguments(text, m.end())[0]
                if not _hands_on(text, m.start(), reason):
                    out.append((name, text[:m.start()].count('\n') + 1, reason))
        for m in re.finditer(r'\bMethodError::named\(', text):
            reason = _arguments(text, m.end())[1]
            if not _hands_on(text, m.start(), reason):
                out.append((name, text[:m.start()].count('\n') + 1, reason))
    return out


def _names() -> dict[str, list[str]]:
    """Every reason, with where it is given."""
    out: dict[str, list[str]] = {}
    unknown = []
    for name, line, reason in refusals():
        places = WORKED_OUT.get((name, reason))
        names = NAME.findall(reason) if places is None else [
            found for place in places for found in NAME.findall(_between(*place))]
        if not names:
            unknown.append(f'{name}:{line} {reason}')
        for found in names:
            out.setdefault(found, []).append(f'{name}:{line}')
    assert not unknown, f'no name can be read for the reason of {unknown}'
    return out


def test_every_refusal_reason_is_in_the_protocol():
    names = _names()
    assert len(names) > 150
    # The walk reaches what it is meant to: one of each kind.
    assert {'no_such_level', 'protected_setting', 'person_only', 'controller_held',
            'scan_failed', 'ends_not_at_rest', 'adjust_not_built'} <= set(names)
    listed = set(SCHEMA['$defs']['reason']['enum'])
    missing = {name: where[0] for name, where in sorted(names.items())
               if name not in listed | NOT_SENT}
    assert not missing, f'not in the schema\'s list of reasons: {missing}'


@pytest.mark.parametrize('reason', ['no_such_level', 'protected_setting', 'person_only'])
def test_a_refusal_with_the_reason_is_a_valid_frame(reason):
    frame = {'type': 'response', 'id': 1,
             'error': {'code': 'refused', 'reason': reason, 'message': 'Words.'}}
    assert jsonschema.Draft202012Validator(SCHEMA).is_valid(frame)


def _model_finder(start: str, end: str, file: str = 'run.rs') -> set[str]:
    return set(NAME.findall(_between(f'sds-control/src/model_finder/{file}', start, end)))


def test_every_hold_and_every_end_of_a_model_finder_run_is_in_the_protocol():
    words = _between('sds-control/src/model_finder/view.rs', 'pub fn hold_words(', '\n}\n')
    arms = re.findall(r'Hold::\w+[^=]*=> \(\s*"([a-z_]+)",', words)
    assert len(arms) == words.count('=> (')
    holds = {*arms, *_model_finder('pub const EARLIER_HOLD', ';')}
    listed = set(SCHEMA['$defs']['modelFinderHold']['properties']['what']['enum'])
    # One nobody is waited for at is never the state's hold, only what an end leaves open.
    left = SCHEMA['$defs']['modelFinderEnd']['properties']['hold']['oneOf'][0]
    assert holds == set(left['properties']['what']['enum'])
    assert holds - listed == {'burst_over_limit'} and listed <= holds
    ends = _model_finder('fn failure_name(', '\n}\n')
    ends |= _model_finder('fn burst_refusal_name(', '\n}\n')
    ends |= _model_finder('const RECORD_INCOMPLETE', ';')
    done = _between('sds-control/src/model_finder/run.rs', '    fn done(', '\n    }\n')
    ends |= set(re.findall(r'climb\(\s*"[a-z_]+",\s*"([a-z_]+)"', done))
    known = SCHEMA['$defs']['modelFinderEnd']['properties']['reason']['enum']
    assert ends <= set(known), ends - set(known)
