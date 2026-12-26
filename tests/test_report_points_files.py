"""The table file beside a report of more points than a page lists: no report writes over the file
another one names. SIMULATED: made-up specifications."""

import hashlib
import os
import re

import numpy as np
import pytest
from issue_checks import accept_no_check
from tests import test_derivation_report as made
from tests.service.specify_clients import Client

from hertzforge.core.derivation import DerivationRecord
from hertzforge.report import derivation as told
from hertzforge.report.viewer import page_text


def spec(scale, count=20_100):
    return made.Specification(
        np.linspace(20.0, 2000.0, count),
        scale * np.linspace(0.001, 0.004, count)[None] * made.G ** 2,
        response_dof=['1Z+'], reference_dof=['1Z+'], **made.DENSITY)


def one(scale):
    return made.issued('random', spec(scale), made.MANY)


def two(first=1.0, second=3.0):
    """A project with a report "A" of two derivations, put together from the blocks of both."""
    p = one(first)
    p.add('Record 2', DerivationRecord('Life', 'Event'))
    p.add('Spec 2', spec(second))
    p.append_step('Record 2', 'combine', 'someone.elses_operation', made.MANY,
                  dict.fromkeys(made.MANY, 'person'), ['Flight'], ['Spec 2'])
    accept_no_check(p)
    p.issue_derivation('Record 2', 'A. Person', specification='Spec 2')
    p.add('A', made.Report('A', told.derivation_blocks(p)))
    return p


def written(project, path, name=None):
    """The table files of a report exported to `path` through the service."""
    client = Client(project)
    if name is None:
        answer = client.ask('report.generate', template='specify', specification='Spec')
        assert answer.ok, answer.said
        name = answer.result['name'] if 'name' in answer.result else answer.added[0]
    answer = client.ask('report.export', name=name, path=str(path), anyway=True)
    assert answer.ok, answer.said
    return [os.path.basename(each) for each in answer.result['files']]


def assert_every_report_is_true(folder, reports):
    """Each page names files that are there and gives the SHA-256 each has now."""
    for name, count in reports.items():
        page = page_text((folder / name).read_text(encoding='utf-8'))
        named = set(re.findall(rf'{re.escape(name)}\.points [0-9a-f]+\.csv', page))
        assert len(named) == count, (name, named)
        for each in named:
            assert hashlib.sha256((folder / each).read_bytes()).hexdigest() in page, (name, each)


def test_a_second_report_does_not_write_over_the_points_of_the_first(tmp_path):
    first = written(one(1.0), tmp_path / 'r.html')
    assert_every_report_is_true(tmp_path, {'r.html': 1})
    second = written(one(2.0), tmp_path / 'r.htm')
    assert not set(first) & set(second)
    assert_every_report_is_true(tmp_path, {'r.html': 1, 'r.htm': 1})


def test_reports_a_and_a_2_and_a_third_keep_their_own_points(tmp_path):
    written(two(), tmp_path / 'A.html', 'A')
    assert_every_report_is_true(tmp_path, {'A.html': 2})
    written(one(2.0), tmp_path / 'A 2.html')
    written(one(4.0), tmp_path / 'A.points 2.html')
    assert_every_report_is_true(tmp_path, {'A.html': 2, 'A 2.html': 1, 'A.points 2.html': 1})


def test_a_report_written_again_keeps_the_points_an_earlier_copy_names(tmp_path):
    """Of another revision, under the same name: the copy a person moved aside is still right."""
    first, = written(one(1.0), tmp_path / 'r.html')
    before = (tmp_path / first).stat().st_mtime_ns
    assert written(one(1.0), tmp_path / 'r.html') == [first]
    assert (tmp_path / first).stat().st_mtime_ns == before
    page = page_text((tmp_path / 'r.html').read_text(encoding='utf-8'))
    second, = written(one(2.0), tmp_path / 'r.html')
    assert second != first
    assert hashlib.sha256((tmp_path / first).read_bytes()).hexdigest() in page
    assert_every_report_is_true(tmp_path, {'r.html': 1})


def test_a_file_that_is_not_these_points_is_never_written_over(tmp_path):
    """Though it begins as a table of points does; and the page is not written either."""
    p = two()
    name, _other = written(p, tmp_path / 'A.html', 'A')
    edited = (tmp_path / name).read_text(encoding='utf-8') + '1Z+,1,1\n'
    (tmp_path / name).write_text(edited, encoding='utf-8')
    (tmp_path / 'A.html').unlink()
    answer = Client(p).ask('report.export', name='A', path=str(tmp_path / 'A.html'), anyway=True)
    assert not answer.ok and name in answer.said and 'Nothing was written' in answer.said
    with pytest.raises(ValueError, match='is not the points of this report'):
        p.export_report('A', tmp_path / 'A.html')
    assert (tmp_path / name).read_text(encoding='utf-8') == edited
    assert not (tmp_path / 'A.html').exists()


def test_a_name_too_long_for_the_points_is_refused_before_anything_is_written(tmp_path):
    p = two()
    with pytest.raises(ValueError, match='shorter name'):
        p.export_report('A', tmp_path / ('n' * 240 + '.html'))
    assert not list(tmp_path.iterdir())
