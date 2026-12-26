"""The table file of a specification with more points than a report prints.

A derivation report lists every point of its specification up to `PRINTED`. Past that it says how
many there are, and the points go to a CSV file saved beside the report, under the report's own file
name in full and the start of the file's own SHA-256 (`Lift.html.points 3f2a90c1b7de.csv`), whenever it is exported, printed to a PDF by `Project.export_report_pdf`, or issued. The report
gives the file's SHA-256, which is of the points as the specification was written and so is the same
wherever the report goes: an issued page seals it with the rest of what it says. A name that has the
SHA-256 in it is only ever of those points, so no report, and no later copy of the same one, writes over
a file that another names, and what each states of its file stays so.

The file is UTF-8, a row to each point of each control: the control, the frequency, the level and each
limit, with the unit in the heading, or in a column of its own where the controls have several.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import math
import os
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.environment import content_hash
from ..core.report import Report
from ..core.wording import count_of

#: the most points a report prints, over all of its channels
PRINTED = 20_000
#: the lines its plots draw between them where the points are in a file, and the fewest of one plot:
#: with these a report of 64 controls and their limits stays a file a browser can print
DRAWN = 24_000
DRAWN_EACH = 100
#: the figures of its SHA-256 a file's name has, and the longest name a disk takes, in bytes
_NAMED_BY, _LONGEST = 12, 255


def text_of(spec: Any, breakpoints: Sequence[Mapping[str, Any]] = ()) -> str:
    """The points of a specification as the file has them: whole numbers, in the unit the levels
    were written in."""
    from .derivation import LIMIT_WORDS, own_points

    curves = list(own_points(spec, breakpoints))
    limits = [name for name in LIMIT_WORDS if any(name in bounds for *_rest, bounds in curves)]
    units = {unit for _channel, unit, *_rest in curves}
    beside = f' [{units.pop()}]' if len(units) == 1 else ''
    out = io.StringIO()
    rows = csv.writer(out, lineterminator='\n')
    rows.writerow(['Control', 'Frequency [Hz]', f'Level{beside}',
                   *(f'{LIMIT_WORDS[name]}{beside}' for name in limits),
                   *([] if beside else ['Unit'])])
    for channel, unit, frequency, level, bounds in curves:
        columns = [frequency, level, *(bounds.get(name) for name in limits)]
        held = [[''] * len(frequency) if each is None else
                [repr(value) if math.isfinite(value) else '' for value in each.tolist()]
                for each in columns]
        rows.writerows([channel, *point, *([] if beside else [unit])]
                       for point in zip(*held, strict=True))
    return out.getvalue()


def block(spec: Any, breakpoints: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """The block of a report that says where the points are, in place of their table."""
    text = text_of(spec, breakpoints)
    held = {'specification_sha256': content_hash(spec), 'breakpoints': list(breakpoints),
            'points': text.count('\n') - 1,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}
    return {'kind': 'text', 'exact': True, 'entry': 3, 'points_file': held, 'text': _said(held)}


def _said(held: Mapping[str, Any], name: str = '') -> str:
    file = f'the table file `{name}`, saved beside this report' if name else (
        'a table file (CSV), written beside this report when it is saved as a web page or issued')
    return ('### Points of the Specification\n\n'
            f'It has {count_of(held["points"], "point")}, more than the {PRINTED} a report prints. '
            f'They are in {file}: a row to each point of each control, with its limits and '
            f'its units.{"" if name else " Printing this report writes no table file."}'
            f'\n\nSHA-256 of the file: `{held["sha256"]}`')


def _names(report: Report, path: str) -> list[tuple[int, str]]:
    """(block, file name) of each such block of a report written to `path`."""
    return [(k, f'{os.path.basename(path)}.points {each["points_file"]["sha256"][:_NAMED_BY]}.csv')
            for k, each in enumerate(report.blocks) if 'points_file' in each]


def _there(path: str, text: str) -> bool:
    """Whether a file with these points is at `path` already. ValueError where another one is, which
    is never written over."""
    try:
        with open(path, 'rb') as there:
            if there.read() == text.encode('utf-8'):
                return True
    except FileNotFoundError:
        return False
    except OSError as error:
        raise ValueError(f'{os.path.basename(path)} is there already and cannot be read '
                         f'({error.strerror or error}). The points of this report go to a file of '
                         'that name: move that one, or save the report under another') from None
    raise ValueError(f'{os.path.basename(path)} is there already and is not the points of this '
                     'report, which go to a file of that name. Nothing was written: move that '
                     'file, or save the report under another name')


def named(report: Report, path: str) -> Report:
    """The report as it is written to `path`, naming its files; itself where it has none."""
    names = _names(report, path)
    if not names:
        return report
    out = copy.copy(report)
    out.blocks = list(report.blocks)
    for k, name in names:
        out.blocks[k] = {**out.blocks[k], 'text': _said(out.blocks[k]['points_file'], name)}
    return out


def files(report: Report, objects: Mapping[str, Any], path: str) -> dict[str, str]:
    """{path: text} of the table files that go beside a report written to `path`.

    ValueError, before anything is written, where the specification is no longer in the project with
    the content the report is of, or where a file of that name is something else."""
    out = {}
    for k, name in _names(report, path):
        held = report.blocks[k]['points_file']
        spec = next((each for each in objects.values() if hasattr(each, 'ordinate') or hasattr(
            each, 'tones') if content_hash(each) == held['specification_sha256']), None)
        text = '' if spec is None else text_of(spec, held['breakpoints'])
        if hashlib.sha256(text.encode('utf-8')).hexdigest() != held['sha256']:
            raise ValueError('the points of a specification in this report go to a table file beside '
                             'it, and the specification is not in the project as the report has '
                             'it. Generate the report again')
        beside = os.path.join(os.path.dirname(path), name)
        if len(name.encode('utf-8')) > _LONGEST:
            raise ValueError('the points of this report go to a file beside it under its name and '
                             f'some more, and {name} is longer than a disk takes: save the report '
                             'under a shorter name')
        _there(beside, text)
        out[beside] = text
    return out


def write(held: Mapping[str, str]) -> list[str]:
    """Write what `files` gave, but for one that is there already as it would be written; their
    paths. Before the report itself, so that no page names a file that is not there."""
    from ..io.atomic import replacing

    for path, text in held.items():
        if _there(path, text):
            continue
        with replacing(path) as partial, open(partial, 'w', encoding='utf-8', newline='') as out:
            out.write(text)
    return list(held)
