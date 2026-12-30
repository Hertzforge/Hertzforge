"""What a file brings into a project, however it is brought.

A file can say that a person signed, accepted, approved or issued something. Whoever names the
file, and by whatever request, is recorded with what came in, and what an agent brings holds none
of it until a person confirms it (`core.brought_in`). Every request that takes objects from a file
takes them here: `into` adds a file's objects to a project, `opened` reads a whole project, and
`marked` is for one read in another way (a test series from its own file).
`tests/service/test_bring_in.py` asks every request that takes a text for a file, and refuses a
module of the service that reads a project file by itself."""

from __future__ import annotations

import math
import os
import warnings
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from hertzforge.core.brought_in import WAITS, mark, waits
from hertzforge.core.canonical import choice

from . import acting
from .protocol import of_param, refused


def marked(project: Mapping[str, Any], names: Iterable[str], path: str) -> list[str]:
    """Record who brought the objects `names` in from the file at `path`; the names."""
    agent, names = acting.agent(), list(names)
    for name in names:
        mark(project[name], choice('person' if agent is None else 'agent', agent),
             os.path.basename(path))
    return names


def said(project: Mapping[str, Any], names: Iterable[str]) -> list[str]:
    """What is said of those of `names` that wait for a person, for an answer; [] for none."""
    held = [name for name in names if waits(project[name])]
    return [(f'{", ".join(held)}: {WAITS}. The file is not one a person saved at this station, so '
             'nothing it says a person did holds until a person confirms it with Confirm Import')
            ] if held else []


def into(project: Any, path: str, notes: list[str] | None = None, **options: Any) -> list[str]:
    """`Project.import_file`, with who brought it recorded; the names added. What the file's
    reader said of it (`io.ImportNote`) goes in `notes` where one is given."""
    if notes is None:
        return marked(project, project.import_file(path, **options), path)
    return marked(project, _noted(notes, lambda: project.import_file(path, **options)), path)


def run_into(project: Any, path: str, test: str | None, notes: list[str],
             progress: Callable[[int, int], None] | None = None,
             histories: Any = 'auto') -> dict[str, Any]:
    """`Project.add_run`, with who brought what came in recorded, and `notes` as `into` has them."""
    out = _noted(notes, lambda: project.add_run(
        path, test=test, histories=histories, progress=progress))
    marked(project, out['added'], path)
    return out


def _noted(notes: list[str], read: Callable[[], Any]) -> Any:
    """What `read` gives, with what a file's reader says of the file put in `notes`."""
    from hertzforge.io.notes import ImportNote, Routine, RoutineNote

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        out = read()
    for each in caught:
        if issubclass(each.category, ImportNote):
            routine = issubclass(each.category, RoutineNote)
            notes.append((Routine if routine else str)(each.message))
        else:
            warnings.warn_explicit(each.message, each.category, each.filename, each.lineno)
    return out


def options_for(path: str, full_scale: Any = None) -> dict[str, Any]:
    """How the app reads the file at `path` where a script would have to say: rows missing from
    delimited text are kept as missing samples, and a WAV's `full_scale` is its scale and units."""
    from hertzforge.io import _takes, importers, wav

    out: dict[str, Any] = {}
    if full_scale not in (None, ''):
        if not wav.sniff(path):
            raise refused(f'{os.path.basename(path)} is not a WAV file, and only a WAV holds shares '
                          'of a full scale', detail=of_param('full_scale'))
        out.update(scale_and_units(full_scale))
    taken_by = next((one.name for one in importers() if _takes(one, path)), None) \
        if os.path.isfile(path) else None
    if taken_by == 'delimited':
        out['uneven'] = 'missing'
    return out


def number_and_unit(typed: str) -> tuple[float, str] | None:
    """What stands before a unit and the unit: (50.0, 'g') of '50 g', (1.0, 'g') of 'g'. None
    where a number comes first that is no size, 0 or one past any."""
    head, _, tail = typed.strip().partition(' ')
    try:
        size = float(head)
    except ValueError:
        # '50g', and not the unit '1/s' or 'g^2/Hz', whose numbers are the unit's own
        digits = typed.strip().rstrip('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ')
        try:
            size, tail = float(digits), typed.strip()[len(digits):]
        except ValueError:
            return 1.0, typed.strip()
    return (size, tail.strip()) if math.isfinite(size) and size != 0.0 else None


def scale_and_units(given: Any) -> dict[str, Any]:
    """A WAV's full scale as its reader takes it: '50 g' for every channel, or one each,
    '50 g, 50 g, 10 V'. A number alone is refused: a level in no unit reads as one in any."""
    from hertzforge.io.stated_units import unit_problem

    parts = [str(given)] if not isinstance(given, str) else given.split(',')
    read = []
    for part in parts:
        each = number_and_unit(part)
        if each is None or each == (1.0, part.strip()):
            raise refused(f'full scale is a number and its unit, such as 50 g, not {part.strip()!r}',
                          detail=of_param('full_scale'))
        if not each[1]:
            raise refused(f'full scale needs its unit, and {part.strip()} is a number alone: give '
                          f'both, such as {part.strip()} g, or leave it blank for shares of full '
                          'scale with no unit', detail=of_param('full_scale'))
        if (reason := unit_problem(each[1], None)) is not None:
            raise refused(f'full scale is given in {each[1]!r}, which {reason}',
                          detail=of_param('full_scale'))
        read.append(each)
    alone = len(read) == 1
    sizes, units = [size for size, _ in read], [unit for _, unit in read]
    return {'scale': sizes[0] if alone else sizes, 'units': units[0] if alone else units}


def has_units(full_scale: str) -> bool:
    """Whether every part of a full scale held in words, '50 g, 10 V', has its unit."""
    read = [number_and_unit(part) for part in full_scale.split(',')]
    return all(each is not None and each[1] for each in read)


def opened(path: str) -> Any:
    """`Project.open`. For an agent, what a person did in the file holds only where a person saved
    that very file at this station (`station_saves.hold`), and `file_notes` says so."""
    from hertzforge import Project

    from . import station_saves  # it reads modules that read this one

    read = station_saves.when(path)
    project = Project.open(path)
    project.file_notes += station_saves.hold(project, path, read)
    return project
