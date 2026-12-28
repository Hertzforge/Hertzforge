"""A count agrees with its noun and its verb, and two statements never run together."""

from __future__ import annotations

import ast
import re
import time
from pathlib import Path

import pytest

import hertzforge
from hertzforge.core.wording import agreeing, count_of, day_said, few_said, joined, unmarked

ROOT = Path(hertzforge.__file__).parent


def test_one_is_one_and_others_are_several():
    assert count_of(1, 'input') == '1 input' and count_of(2, 'input') == '2 inputs'
    assert count_of(0, 'drive') == '0 drives'
    assert count_of(1, 'matrix', 'matrices') == '1 matrix'
    assert count_of(3, 'matrix', 'matrices') == '3 matrices'
    assert count_of(1, 'sample', verb='are') == '1 sample is'
    assert count_of(2, 'gauge', verb='do not') == '2 gauges do not'
    assert count_of(1, 'sensor', verb='resolve') == '1 sensor resolves'


def test_statements_are_parted_by_a_stop():
    assert joined(['12 breakpoints, the most used to 230 Hz', '', 'Values as understood: 3 dB.']) \
        == '12 breakpoints, the most used to 230 Hz. Values as understood: 3 dB.'
    assert joined(['One.', None, 'Two']) == 'One. Two' and joined(['Alone']) == 'Alone'
    assert joined([]) == ''


SPECIFY = sorted(path for path in ROOT.rglob('*.py') if re.search(
    r'ops_specify|core/specify|core/derivation|core/mission|core/tailoring|core/field_limit|'
    r'core/profile_shape|core/screening|core/reference_matrix|core/tones|io/seeds',
    path.as_posix()))
COUNTED = re.compile(r' (records|lines|channels|frames|samples|drives|controls|sources|events|'
                     r'points|sensors|gauges|steps|findings|tones)\b')


@pytest.mark.parametrize('path', SPECIFY, ids=lambda path: path.name)
def test_a_length_printed_with_its_noun_goes_through_the_one_helper(path):
    """`{len(x)} records` reads "1 records" for one."""
    wrong = []
    for text in ast.walk(ast.parse(path.read_text())):
        if isinstance(text, ast.JoinedStr):
            for value, after in zip(text.values, text.values[1:], strict=False):
                if isinstance(value, ast.FormattedValue) and isinstance(after, ast.Constant) \
                        and ast.unparse(value.value).startswith('len(') \
                        and COUNTED.match(str(after.value)):
                    wrong.append((text.lineno, ast.unparse(value.value), after.value[:30]))
    assert not wrong


def test_a_verb_agrees_with_a_count_said_before_it():
    assert [agreeing(n, 'are') for n in (0, 1, 2)] == ['are', 'is', 'are']


def test_a_finding_is_read_without_the_digests_it_is_accepted_of():
    assert unmarked('Step 1 rests on Drop A (14bc5b56), as of (1 of 2)') == (
        'Step 1 rests on Drop A, as of (1 of 2)')
    assert unmarked('Limit [3a0c5f48]: listed') == 'Limit: listed'


def test_one_name_left_is_named_and_not_counted():
    from hertzforge.core.specify_findings import first_few

    assert few_said(['1', '2', '3', '4'], 3) == '1, 2, 3, 4'
    assert few_said(['1', '2', '3', '4', '5'], 3) == '1, 2, 3 and 2 more'
    assert few_said(['a 1', 'b 2', 'c 3'], 1, '; ') == 'a 1; and 2 more'
    assert first_few(['1Z+', '2Z+', '3Z+', '4Z+']) == '1Z+, 2Z+, 3Z+, 4Z+'
    assert first_few(['1Z+', '2Z+', '3Z+', '4Z+', '5Z+']) == '5 channels: 1Z+, 2Z+, 3Z+ and 2 more'


@pytest.fixture
def evening_in_denver(monkeypatch):
    """The computer's clock is Mountain time, where the UTC day turns at 17:00 in winter."""
    if not hasattr(time, 'tzset'):
        pytest.skip('the zone can only be set for a test where time.tzset exists')
    monkeypatch.setenv('TZ', 'America/Denver')
    time.tzset()
    yield '2026-12-27T01:00:00+00:00'                    # 18:00 on the 26th
    monkeypatch.undo()
    time.tzset()


def test_a_day_is_the_readers_when_the_utc_day_has_turned(evening_in_denver):
    assert day_said(evening_in_denver) == '2026-12-26'
    assert day_said('2026-12-26T18:00:00-07:00') == '2026-12-26'
    assert day_said('last week') == 'last week'


def test_the_label_of_an_issued_revision_and_its_table_have_the_readers_day(evening_in_denver):
    from hertzforge.core.environment import Environment
    from hertzforge.service.ops_environment import _when

    life = Environment.__new__(Environment)
    revision = {'revision': 'A', 'specification': 'Spec', 'record': 'Record',
                'record_sha256': '0' * 64, 'specification_sha256': '0' * 64, 'at': evening_in_denver}
    life.specifications = [{'name': 'Ascent', 'event': 'Ascent', 'revisions': [revision]}]
    (issued,) = life.issues()
    assert issued['label'] == 'Ascent, revision A, 2026-12-26, in force'
    # what is stored, and what the shell reads, stays as it was
    assert issued['at'] == evening_in_denver
    assert _when(evening_in_denver).startswith('2026-12-26 18:00')
