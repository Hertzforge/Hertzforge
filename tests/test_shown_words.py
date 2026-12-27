"""No text a user reads calls the test article a plant.

The word is the control engineer's, and stays in identifiers, wire members, comments and
developers' programs (`examples/`). A string is taken as text by its form, so no identifier is
listed here: it holds white space, or is the word alone with a capital, as a label is. Passed over
are a member's name set in quotes or backticks inside a sentence, the message of a Rust `expect`
or `panic!` (a fault of the program, not an answer), and a string the shell compares with `===`.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORD = re.compile(r'(?<![\w\-./{])plants?(?![\w\-/}]|\.\w)', re.IGNORECASE)
MEMBER = re.compile(r'''(["'`])plants?\1''')
#: A Rust comment, raw string, string, character or lifetime.
RUST = re.compile(r'''//[^\n]*|/\*.*?\*/|\bb?r(#*)"(?P<raw>.*?)"\1|b?"(?P<text>(?:\\.|[^"\\])*)"'''
                  r"""|'(?:\\.|[^'\\])'|'\w+""", re.DOTALL)
RUST_TESTS = re.compile(r'\n#\[cfg\(test\)\]\s*\n(?:#\[[^\n]*\]\n)*\s*(?:pub(?:\([^)]*\))? )?'
                        r'mod \w+ \{')
RUST_FAULT = re.compile(r'(?:expect|panic!|unreachable!)\(\s*$')
#: A script's comment or string; a template literal is read with its expressions.
SCRIPT = re.compile(r'''//[^\n]*|/\*.*?\*/|'(?P<one>(?:\\.|[^'\\\n])*)'|"(?P<two>(?:\\.|[^"\\\n])*)"'''
                    r'''|`(?P<template>(?:\\.|[^`\\])*)`''', re.DOTALL)
BLOCK = re.compile(r'<(script|style)\b[^>]*>(.*?)</\1>', re.DOTALL)
#: Attributes that name a thing to the program and not to its user.
NAMING = re.compile(r'''\b(?:class|id|for|href|src|data-[\w-]+|aria-labelledby)=(?:"[^"]*"|\{[^}]*\})''')


def _is_text(text: str) -> bool:
    text = text.strip()
    if re.fullmatch('Plants?', text):
        return True
    return bool(re.search(r'\s', text) and WORD.search(MEMBER.sub('', text)))


def _python(source: str) -> list[str]:
    tree = ast.parse(source)
    passed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            passed.add(id(node.value))
        if isinstance(node, ast.JoinedStr):
            passed.update(id(value) for value in node.values)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            found.append(''.join(str(v.value) if isinstance(v, ast.Constant) else '{}'
                                 for v in node.values))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in passed:
            found.append(node.value)
    return [text for text in found if _is_text(text)]


def _rust(source: str) -> list[str]:
    tests = RUST_TESTS.search(source)
    source = source[:tests.start()] if tests else source
    found = []
    for match in RUST.finditer(source):
        text = match['raw'] if match['raw'] is not None else match['text']
        if text is not None and not RUST_FAULT.search(source[:match.start()][-80:]):
            found.append(re.sub(r'\\\n\s*', '', text).replace('\\"', '"'))
    return [text for text in found if _is_text(text)]


def _script(source: str) -> list[str]:
    found = []
    for match in SCRIPT.finditer(source):
        text = next((t for t in match.group('one', 'two', 'template') if t is not None), None)
        if text is not None and not re.search(r'[!=]==\s*$', source[:match.start()][-8:]):
            found.append(re.sub(r'\$\{[^{}]*\}', '{}', text))
    return [text for text in found if _is_text(text)]


def _svelte(source: str) -> list[str]:
    found = [text for block in BLOCK.finditer(source) if block[1] == 'script'
             for text in _script(block[2])]
    markup = NAMING.sub('', re.sub(r'<!--.*?-->', '', BLOCK.sub('', source), flags=re.DOTALL))
    found += re.findall(r'"([^"]*)"', markup) + re.findall(r"'([^'\n]*)'", markup)
    found += re.findall(r'>([^<>{}]+)(?=[<{])', markup) + re.findall(r'\}([^<>{}]+)(?=[<{])', markup)
    return [text for text in found if _is_text(text)]


READERS = {
    'python': (_python, ['src/hertzforge/**/*.py']),
    'rust': (_rust, ['crates/*/src/**/*.rs', 'crates/*/template/*/src/**/*.rs', 'laws/*/src/**/*.rs']),
    'script': (_script, ['ui/src/**/*.ts']),
    'svelte': (_svelte, ['ui/src/**/*.svelte']),
}


@pytest.mark.parametrize('kind', READERS)
def test_no_text_a_user_reads_says_plant(kind):
    read, places = READERS[kind]
    paths = [path for place in places for path in sorted(ROOT.glob(place))
             if not re.search(r'(^|/)tests(\.rs$|/)|\.test\.ts$', path.relative_to(ROOT).as_posix())]
    assert len(paths) > 20
    said = [f'{path.relative_to(ROOT)}: {" ".join(text.split())[:120]}'
            for path in paths for text in read(path.read_text(encoding='utf-8'))]
    assert not said, 'say test article, structure or system:\n' + '\n'.join(said)


@pytest.mark.parametrize(('kind', 'source', 'caught'), [
    ('python', "raise ValueError(f'the plant of {name} is zero')", True),
    ('python', "label = 'Plant'", True),
    ('python', "def f():\n    '''Builds the plant it names.'''\n    return d['plant']  # the plant", False),
    ('python', "why = 'the member `plant` is missing, and {plant} too'", False),
    ('rust', 'let e = format!("no plant \\"{}\\" here", n);', True),
    ('rust', 'let e = "the inverse of the \\\n    plant";', True),
    ('rust', 'let e = "the plant\'s inverse";', True),
    ('rust', '// the plant is held\nlet p = o.get("plant").expect("the plant is held");', False),
    ('rust', 'let e = "";\n#[cfg(test)]\nmod tests {\n const A: &str = "a plant";\n}', False),
    ('script', 'const a = `the plant ${name}`;', True),
    ('script', "const a = it's; // the plant\nconst b = { plant: 'plant' };", False),
    ('script', "const old = said === 'Drive and Plant';", False),
    ('svelte', '<h2 id="x">Plant from the Project</h2>', True),
    ('svelte', '<p title="The plant held">{x}</p>', True),
    ('svelte', '<p>{name} is the plant</p>', True),
    ('svelte', '<!-- the plant --><p class="plant held" data-testid="a plant">{f.plant}</p>', False),
])
def test_the_reader_tells_text_from_a_name(kind, source, caught):
    assert bool(READERS[kind][0](source)) is caught
