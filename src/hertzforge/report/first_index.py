"""What the data index of a report issued before the record held it listed.

An index lists every file, run log and derived object of its project, so whatever the project gained
after the issue is on the page drawn now and was not on the page issued. A record made now holds what
was listed (`identity.issued_index`). One of the first form (`report.first_form`) holds the hash of
the whole page alone, so what was listed is found by trying: the project as it stood before the last
object was added, before the one before it, and so on, until the page has the hash recorded. When
none has, the index as issued cannot be told, and `identity.guard` says so."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any


def _earlier(objects: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """What the index would have listed (`data_index.as_printed`) before each object was added,
    the last first. A file read into objects came with the first of them. One added by hand
    came at no known object, so those too are taken away one by one, the last first."""
    from ..core.run_log_extract import held as extracts
    from .data_index import log_row, recipe

    provenance = getattr(objects, 'provenance', None) or {}
    files = list(getattr(objects, 'data_index', None) or ())
    names = list(objects)
    logs = [(name, log_row(extract)) for name, extract in extracts(objects)]
    unplaced = [at for at, entry in enumerate(files) if not set(entry.objects) & set(names)]
    for count in range(len(names), -1, -1):
        there = dict.fromkeys(names[:count])
        made = recipe(provenance, there)
        for kept in range(len(unplaced), -1, -1):
            yield {'files': [[entry.name, entry.sha256] for at, entry in enumerate(files)
                             if at in unplaced[:kept] or set(entry.objects) & set(there)],
                   'logs': [row for name, row in logs if name in there],
                   'recipe': made['rows'] if made else []}


def as_issued(report: Any, objects: Mapping[str, Any], unit_system: Any = None,
              object_groups: Any = None) -> tuple[str, dict[str, Any] | None]:
    """The first form's hash of a report issued with one, and what its data index listed when that
    is not what it would list now: the listing whose page has the hash recorded. The hash of the
    page as it would be drawn now, and None, when that is the one recorded or none is."""
    from . import first_form
    from .data_index import FEATURE, RECIPE_CAPTION
    from .features import enabled
    from .identity import _identity, _issued_entry

    recorded = (_issued_entry(_identity(report)) or {}).get('content')
    page = first_form.drawn(report, objects, unit_system, object_groups)
    now = first_form.digest(page)
    if now == recorded or FEATURE not in enabled(report):
        return now, None
    pages: dict[str, tuple[dict[str, Any], Any]] = {}
    tried = set()
    for listed in _earlier(objects):
        if repr(listed) in tried:
            continue
        tried.add(repr(listed))
        # pages that differ in the recipe's rows alone are drawn once
        alike = repr((listed['files'], listed['logs'], bool(listed['recipe'])))
        if alike not in pages:
            page = first_form.drawn(report, objects, unit_system, object_groups, listed)
            pages[alike] = page, next(
                (block['views'][0] for block in page['blocks'] if block['block'] is None
                 and block['caption'] == RECIPE_CAPTION), None)
        page, table = pages[alike]
        if table is not None:
            table['rows'] = listed['recipe']
        if first_form.digest(page) == recorded:
            return recorded, listed
    return now, None
