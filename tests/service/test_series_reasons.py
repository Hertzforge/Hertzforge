"""What the control service refuses a series' method with is in its row of the protocol's table, and
the words of a refusal are a person's.

The reasons are walked out of the source: from the function that answers each method, through every
function of the two files that carry a series out. A refusal added there and not to
`schema/PROTOCOL.md` fails here by name.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT / 'crates/sds-control/src'
PROTOCOL = (ROOT / 'schema/PROTOCOL.md').read_text(encoding='utf-8')
SCHEMA = json.loads((ROOT / 'schema/protocol.schema.json').read_text(encoding='utf-8'))
INTERFACE = json.loads((ROOT / 'schema/interface.json').read_text(encoding='utf-8'))
MADE = re.compile(r'\b(?:refused|refuse|Refused::new|MethodError::named)\(\s*(?:ErrorCode::\w+,\s*)?"(\w+)",')


def _text(name: str) -> str:
    """A Rust file without its comments and its tests."""
    text = (CONTROL / name).read_text(encoding='utf-8')
    text = re.split(r'\n#\[cfg\(test\)\]\nmod \w+ \{', text)[0]
    return re.sub(r'(?m)^[ \t]*//.*$', '', text)


def _functions(name: str) -> dict[str, str]:
    """Each function of a Rust file with its body."""
    text = _text(name)
    out: dict[str, str] = {}
    for m in re.finditer(r'(?m)^( *)(?:pub(?:\([^)]*\))? )?(?:async )?fn (\w+)', text):
        end = text.find(f'\n{m[1]}}}\n', m.end())
        out[m[2]] = out.get(m[2], '') + text[m.end():end]
    return out


SERVICE = _functions('server_series.rs')
RULES = {**_functions('series/signing.rs'), **_functions('series/runner.rs')}


def _reasons(verb: str) -> set[str]:
    """Every reason `series.<verb>` can be refused with, whoever sends it."""
    found: set[str] = set()
    seen: set[tuple[str, str]] = set()
    ahead = [('service', f'series_{verb}')]
    # The task that carries the steps out runs after the answer, and the status refuses nothing.
    seen |= {('service', 'series_work'), ('service', 'series_status')}
    while ahead:
        where, name = ahead.pop()
        if (where, name) in seen:
            continue
        seen.add((where, name))
        body = (SERVICE if where == 'service' else RULES)[name]
        found |= set(MADE.findall(body))
        # A function handed on by its name is one that may be called.
        called = set(re.findall(r'(?<![\w"])(\w+)(?=\s*[(,)])', body))
        if where == 'service':
            ahead += [('service', c) for c in called if c in SERVICE]
            ahead += [('rules', c) for c in re.findall(r'\b(?:runner|r|after)\s*\.(\w+)\(', body) if c in RULES]
        else:
            ahead += [('rules', c) for c in called if c in RULES]
    if verb == 'load':  # the saved record's own, handed on as they are
        found |= set(re.findall(r'reason: "(\w+)"', _text('series_record.rs')))
    return found


ROWS = dict(re.findall(r'(?m)^\| `((?:series|run)\.\w+)` \|[^\n]*\| ([^|\n]*?) ?\|$',
                       PROTOCOL[PROTOCOL.index('### Series Run by Rules'):].split('\n### ')[0]))
#: a parameter that is missing or of the wrong shape, which every method can answer
ANY = {'bad_params'}


def test_each_method_of_a_series_has_its_row():
    served = {m['name'] for m in INTERFACE['control']['methods'] if m['name'].startswith('series.')}
    assert set(ROWS) == served | {'run.judge'}


@pytest.mark.parametrize('method', [m for m in ROWS if m != 'run.judge'])
def test_what_a_method_is_refused_with_is_in_its_row(method):
    made = _reasons(method.split('.')[1]) - ANY
    assert made == set(re.findall(r'`(\w+)`', ROWS[method])) - {'problems'}


def test_every_reason_of_a_series_is_in_the_schema_and_has_its_row():
    made = set().union(*(_reasons(m.split('.')[1]) for m in ROWS if m != 'run.judge')) | {'no_run'}
    assert {'series_in_use', 'would_stop', 'stopped_meanwhile', 'person_only', 'not_offered'} <= made
    assert not made - set(SCHEMA['$defs']['reason']['enum'])
    table = PROTOCOL[PROTOCOL.index('### Refusals'):].split('\n### ')[0]
    assert not made - ANY - set(re.findall(r'(?m)^\| `(\w+)` \|', table))


def test_no_words_of_a_series_name_a_method():
    """A person reads them on the board, where nothing is called by a method's name."""
    methods = {m['name'] for m in INTERFACE['control']['methods']}
    files = ['server_series.rs', 'series_build.rs', 'series_record.rs',
             *(f'series/{path.name}' for path in (CONTROL / 'series').glob('*.rs'))]
    said = {name: [text for text in re.findall(r'"((?:[^"\\]|\\.)*)"', _text(name))
                   if ' ' in text and any(f in methods for f in re.findall(r'\w+\.\w+', text))]
            for name in files}
    assert not {name: texts for name, texts in said.items() if texts}
