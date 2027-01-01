"""Every clause a Specify preset, finding or reference names is one that was read.

A document and a clause of it are printed as fact on an issued page, where a reader can look them
up. `SUPPORTED` holds the pairs that notes taken from the documents themselves bear out. A new one
fails here until somebody has read the clause and added it; a document whose clause was not read is
cited alone, "as described in" it.
"""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest

import hertzforge

ROOT = Path(hertzforge.__file__).resolve().parent
GUIDE = ROOT.parents[1] / 'docs' / 'specify.md'

#: document: its clauses, each read in the document
SUPPORTED = {
    # C.1.3, flat above 200 kg
    'NASA-STD-7001C': {'4.5.2', 'C.1.3', 'Table 1'},
    'SMC-S-016': {'3.26', '3.27', '3.28', '3.29', '3.51', '6.3.5.3', '6.3.6.1', 'B.1.1', 'B.2.1', 'Table 6.3-3', 'Table 4.7-1', 'Figure 6.3.5-1'},
    'GSFC-STD-7000B': {'1.13', 'Table 2.2-2', 'Table 2.4-4', 'Appendix A'},
    # 6.1.1, slopes of 0, 3 and 6 dB/octave
    'NASA-HDBK-7005': {'6.1.1', 'Table 8.8'},
    'NASA-STD-7003A': {'4.8'},
    # Table 514.8-II, page 514.8-14: the motion across the tested axis of a random test, less than
    # 50 % of the density below 500 Hz and less than 100 % above. Its Roman numeral is not parsed
    'Method 514.8': {'Annex A', '2.2', 'Annex F', 'Appendix B', 'Appendix C', 'Table 514.8'},
    'Method 516.8': {'4.2.2.2'},
    'Method 527.2': {'Annex E', 'VSD Method I', '4.5.3', '4.5.5.1', '4.7', '5.2'},
    'IES-RP 012.1': {'4.3.1', '4.3.3', '4.5.2', '4.6.3', '4.6.4', '4.8', 'Appendix A'},
}
#: the modules of the package that print a preset, a finding or a reference of the workspace
MODULES = tuple(sorted(
    [f'core.{name}' for name in (
        'environment', 'field_limit', 'field_to_lab', 'mission', 'profile_shape',
        'reference_matrix', 'replication_condition', 'screening', 'series_envelope',
        'shock_environment', 'shock_synthesis', 'specify_check', 'specify_findings',
        'table_coordinates', 'tailoring', 'tailoring_classes', 'tailoring_policy', 'test_series',
        'time_mask', 'tones')]
    + [f'service.{path.stem}' for path in (ROOT / 'service').glob('ops_specify*.py')]
    + ['service.ops_environment', 'report.derivation']))

DOCUMENT = re.compile(r'NASA-STD-7001C?|SMC-S-016|GSFC-STD-7000B?|NASA-HDBK-7005|NASA-STD-7003A?'
                      r'|IES-RP 012\.1|MIL-STD-[0-9]+[A-Z]?|Method \d{3}\.\d')
#: 516.8 and its like are methods, not clauses
NUMBER = r'(?!5\d\d\.\d)(?:[A-Z]\.)?\d+(?:\.\d+)+(?![\d%]|\.\d| (?:dB|Hz|s|ms|g|kg|octave|of|to)\b)'
#: a clause: a part of a document by its word, or a number where a clause is written, after a
#: comma, a bracket, "and", "paragraph" or the annex it is in
CLAUSE = re.compile(r'(?P<word>(?:Table|Figure) (?:[A-Z]\.)?\d+(?:[.-]\d+)*|(?:Annex|Appendix) [A-Z]\b'
                    rf'|VSD Method I)|(?:[,(;:] |\(|\band |[Pp]aragraphs? |Annex [A-Z] )'
                    rf'(?P<number>{NUMBER})')


def citations(text):
    """(document, clause) of each clause a text gives after naming a document."""
    text = re.sub(r'\s+', ' ', text)
    names = [(found.start(), found.end(), found.group()) for found in DOCUMENT.finditer(text)]
    out = set()
    for k, (_start, end, name) in enumerate(names):
        until = names[k + 1][0] if k + 1 < len(names) else len(text)
        # a clause is said in the sentence or the list entry that names its document
        part = re.split(r'(?<=[a-z)])[.;] (?=[A-Z][a-z])|(?<=\d)\. (?=[A-Z])|\|', text[end:until])[0] \
            if name[:3] != 'IES' and 'Method' not in name else text[end:until]
        for found in CLAUSE.finditer(part):
            out.add((name, found['word'] or found['number']))
        # an annex and the paragraph right after it are both clauses
        out |= {(name, each) for each in re.findall(rf'Annex [A-Z],? ({NUMBER})', part)}
    return out


def strings(module):
    """Every text a module holds, its docstrings too, with the names in an f-string that are the
    module's own put in."""
    held = importlib.import_module(f'hertzforge.{module}')
    tree = ast.parse(Path(held.__file__).read_text(encoding='utf-8'))
    inside = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            inside.update(map(id, ast.walk(node)))
            yield ''.join(
                part.value if isinstance(part, ast.Constant) else
                str(getattr(held, part.value.id, '')) if isinstance(part.value, ast.Name) else ''
                for part in node.values)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in inside:
            yield node.value


def unsupported(texts):
    return sorted({pair for text in texts for pair in citations(text)
                   if pair[1] not in SUPPORTED.get(pair[0], ())})


@pytest.mark.parametrize('module', MODULES)
def test_every_clause_a_module_prints_is_one_that_was_read(module):
    assert not unsupported(strings(module)), 'read the clause, or cite the document alone'


def test_every_clause_of_the_guide_is_one_that_was_read():
    lines = GUIDE.read_text(encoding='utf-8')
    assert not unsupported(re.split(r'\n\n|\n(?=[|-])', lines))


def test_the_check_finds_the_citations_there_are():
    """So that it cannot pass by reading nothing."""
    found = {pair for module in MODULES for text in strings(module) for pair in citations(text)}
    for document, clause in (
            ('NASA-STD-7001C', '4.5.2'), ('NASA-STD-7001C', 'Table 1'), ('SMC-S-016', '3.51'),
            ('SMC-S-016', 'B.1.1'), ('SMC-S-016', '3.28'), ('SMC-S-016', 'Table 6.3-3'),
            ('GSFC-STD-7000B', 'Table 2.2-2'), ('Method 514.8', '2.2'),
            ('Method 516.8', '4.2.2.2'), ('Method 527.2', 'VSD Method I'),
            ('Method 527.2', '4.5.5.1'), ('IES-RP 012.1', '4.6.4')):
        assert (document, clause) in found, (document, clause)


@pytest.mark.parametrize('text', [
    'MIL-STD-810H with Change 1 (2022), Method 527.2, Annex E, paragraph 6.1.1',
    'MIL-STD-810H (2019), Method 516.8, Shock. Paragraph 2.3.3.1: no synthesized transient',
    'MIL-STD-810H, Method 516.8, Annex A, paragraph 1.1',
    'NASA-STD-7001C (2026), Table 9', 'SMC-S-016 (2014), 9.9', 'NASA-STD-7001C, 4.5.2; 4.5.9'])
def test_a_clause_nobody_read_is_found(text):
    assert unsupported([text]), text
