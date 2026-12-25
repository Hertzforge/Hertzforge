"""Every reason that Random, Mixed Mode, TWR, MIMO Random and Model Finder can
give for a refusal, and for a hold on a stored model, is in the protocol.

The reasons are read out of the source of these five modules and of what every
request to them goes through (the seat, the approvals, the table, the station),
so one that is added there and not to `schema/protocol.schema.json` fails here
by name. A reason that is worked out and not written at the refusal has its own
row in `WORKED_OUT`, which says where its names are; a new one without a row fails.
"""

import functools
import json
import re
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT / 'crates/sds-control/src'
HOLD = 'hertzforge-article-model/src/hold.rs'
SCHEMA = json.loads((ROOT / 'schema/protocol.schema.json').read_text(encoding='utf-8'))
PROTOCOL = (ROOT / 'schema/PROTOCOL.md').read_text(encoding='utf-8')
#: a reason's name as a Rust literal
NAME = re.compile(r'"([a-z][a-z0-9_]*)"')

#: the control service's files that belong to another module alone
OTHERS = re.compile(
    r'(?:server_)?(?:mimo_shock|mimo_sine|mimo_twr|mimo_mixed|shock|srs|sine|explorer|recorder|'
    r'playback|modal_test|calibrate|prerun|sequence|series|notes|pulse)\w*(?:/|\.rs$)')

#: a refusal whose reason is worked out: the file under `crates/sds-control/src`
#: and the expression, and where its names are written: a file under `crates/`,
#: and what they lie between
HELD = [(HOLD, ' refusal(', ','), (HOLD, '(refusal(', ',')]
WORKED_OUT = {
    ('server_approvals.rs', 'reason'): [
        ('sds-control/src/server_seat.rs', 'fn series_hold(', '\n    }\n')],
    ('server_seat.rs', 'reason'): [
        ('sds-control/src/seat_setting.rs', 'pub fn walk_away_refusal(', '\n    }\n')],
    ('station.rs', 'self.reason'): [
        ('sds-control/src/station.rs', 'reason: "', ','),
        ('sds-control/src/server.rs', 'reason: "', ',')],
    ('stored_model.rs', 'reason'): [
        ('sds-control/src/stored_model.rs', 'let reason = match e {', '};'),
        ('sds-control/src/stored_model.rs', 'let not_measured = if', '};')],
    ('stored_model.rs', 'e.name()'): [
        ('hertzforge-article-model/src/adapt.rs', "pub fn name(&self) -> &'static str {", '\n    }\n')],
    ('stored_model.rs', 'r.name'): HELD,
    ('stored_model/seat.rs', 'r.name'): HELD}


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


def refusals() -> list[tuple[str, int, str]]:
    """Each refusal in the source: its file, its line and
    the expression of its reason."""
    files = {str(path.relative_to(CONTROL).as_posix()): _source(path)
             for path in sorted(CONTROL.rglob('*.rs')) if not path.stem.endswith('tests')
             and not OTHERS.match(path.relative_to(CONTROL).as_posix())}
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
                out.append((name, text[:m.start()].count('\n') + 1,
                            _arguments(text, m.end())[0]))
        for m in re.finditer(r'\bMethodError::named\(', text):
            out.append((name, text[:m.start()].count('\n') + 1, _arguments(text, m.end())[1]))
    return out


def _names() -> dict[str, list[str]]:
    """Every reason, with where it is given."""
    out: dict[str, list[str]] = {}
    unknown = []
    for name, line, reason in refusals():
        if reason == 'reason' and any(
                m[3] == 'reason' for m in MAKER.finditer(_source(CONTROL / name))) and (
                (name, reason) not in WORKED_OUT):
            continue  # the function that makes the refusal, handing its reason on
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
    assert len(names) > 90
    # The walk reaches what it is meant to: one of each kind.
    assert {'no_name', 'no_check_left', 'model_simulated', 'model_resolution', 'person_only',
            'not_approved', 'controller_held', 'scan_failed', 'model_hold_not_recorded'} <= set(names)
    listed = set(SCHEMA['$defs']['reason']['enum'])
    missing = {name: where[0] for name, where in sorted(names.items()) if name not in listed}
    assert not missing, f"not in the schema's list of reasons: {missing}"


def test_every_refusal_of_a_stored_model_and_of_model_finder_has_its_row():
    table = PROTOCOL[PROTOCOL.index('### Refusals'):]
    rows = set(re.findall(r'(?m)^\| `(\w+)` \|', table))
    said = {name: where[0] for name, where in _names().items()
            if any('model' in at or 'mimo/holds' in at for at in where)}
    assert {'no_name', 'simulator_only', 'nothing_to_survey', 'model_hold_not_recorded'} <= set(said)
    assert not {name: at for name, at in said.items() if name not in rows}


@pytest.mark.parametrize('reason', ['no_name', 'no_check_left', 'person_only', 'not_approved'])
def test_a_refusal_with_the_reason_is_a_valid_frame(reason):
    frame = {'type': 'response', 'id': 1,
             'error': {'code': 'refused', 'reason': reason, 'message': 'Words.'}}
    assert jsonschema.Draft202012Validator(SCHEMA).is_valid(frame)


def test_every_hold_reason_is_in_the_protocol():
    text = _source(ROOT / 'crates' / HOLD)
    found = set(re.findall(r'(?<!refusal)\(\s*"([a-z_]+)",', text))
    found |= set(re.findall(r'pub const NO_LEDGER: &str = "(\w+)"', text))
    found |= set(re.findall(r'reasons\.push\(\(\s*"([a-z_]+)"', _source(CONTROL / 'mimo/model.rs')))
    because = SCHEMA['$defs']['mimoModel']['properties']['hold']['properties']['because']
    assert found == set(because['items']['enum'])
    assert not [name for name in found if f'`{name}`' not in PROTOCOL]
