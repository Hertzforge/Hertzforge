"""Which bands of a banded spectrum its data fills.

`Psd.to_octave` keeps whole bands of one fixed grid, so a band the data only partly covers holds
what it has over its whole width and reads low: the last 1/6 octave band of a flat spectrum that
stops at 2,000 Hz reads 15.6 dB low. As a picture that is right. As a level somebody tests to it
is an under-test, so every operation of the Specify workspace that reads a level from a banded
spectrum reads it here first, and leaves out the end bands the data does not fill.

What the data covered is read off the spectrum the bands were made from, while the project holds
it (`Project.provenance`), and in a replay, whose copies may lack that spectrum, off the finding
the step recorded. Bands that came from elsewhere say nothing of it: they are used, and a
finding asks for a look.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core.derivation import DerivationRecord, being_replayed
from hertzforge.core.environment import content_hash
from hertzforge.core.ranges import hertz
from hertzforge.core.specify_findings import SpecifyFinding, first_few

#: how far under the level of its data a band may read for being partly covered, dB. This
#: project's own: under what a level is written to
SHORT_DB = 0.1
_LEFT_OUT = 'end_bands_left_out'

#: the spectra each step of a replay asked about, by step; None where nobody asked
_ASKED: ContextVar[dict[int, dict[str, None]] | None] = ContextVar('ends_asked', default=None)


@dataclass
class Ends:
    """The bands of one spectrum that count."""

    #: which of its lines are kept
    keep: np.ndarray
    #: the first and the last line kept, Hz; None where every line is
    band: tuple[float, float] | None = None
    found: list[SpecifyFinding] = field(default_factory=list)


def _covered(project: Any, name: str, seen: frozenset[str] = frozenset()
             ) -> tuple[float, float] | None:
    """The frequencies the data behind a spectrum covers, Hz; None where it cannot be told."""
    data = project[name]
    if getattr(data, 'bandwidth', None) is None:
        return data.extent()
    made = project.provenance.get(name) or {}
    source = made.get('source')
    if made.get('verb') != 'compute_octave' or source not in project or source in seen \
            or not hasattr(project[source], 'extent'):
        return None
    return _covered(project, source, seen | {name})


def _recorded(step: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    """What the data behind each spectrum covered, Hz, as the findings of a recorded step say it:
    only the spectra it left bands of out."""
    found = [each for entry in step.get('quality') or () for each in entry.get('findings', ())
             if each['kind'] == _LEFT_OUT]
    return {name: tuple(each['details']['covered']) for each in found
            for name in each['details'].get('records') or [each['record_name']]}


@contextmanager
def asked() -> Iterator[dict[int, dict[str, None]]]:
    """Which spectra each step of the replay run inside asked about, {step: names}."""
    names: dict[int, dict[str, None]] = {}
    held = _ASKED.set(names)
    try:
        yield names
    finally:
        _ASKED.reset(held)


def before_the_rule(project: Any, record: DerivationRecord, k: int, names: Sequence[str]) -> str:
    """In words, the bands step `k` used that are now left out, of the spectra it asked about;
    blank for a step that left them out itself, or whose spectra are not as it read them."""
    step = record.steps[k]
    if _recorded(step):
        return ''
    out = []
    for entry in step['reads']:
        name = record.aliases.get(entry['name'], entry['name'])
        if entry['name'] not in names or name not in project \
                or content_hash(project[name]) != entry['sha256']:
            continue
        out += [f'{" and ".join(f"{hertz(*band)}" for band in finding.bands)} '
                f'of {name}' for finding in ends_of(project, name).found
                if finding.kind == _LEFT_OUT]
    return '' if not out else (
        f'It used the end bands {first_few(out)}, which the data only partly fills, so they read '
        'low. The rule changed after this step was recorded, and a step taken now leaves them out')


def _runs(project: Any, name: str, covered: tuple[float, float]) -> str:
    """What the data behind a spectrum covers, in words. A line stands for half a line spacing
    either side of itself, which at the ends is no data: nothing is under 0 Hz or over half the
    rate it was sampled at."""
    low, high = max(covered[0], 0.0), covered[1]
    at, seen = name, set()
    while at in project and at not in seen:
        seen.add(at)
        if type(project[at]).__name__ == 'TimeHistory':
            high = min(high, float(project[at].sample_rate) / 2.0)
            break
        at = (project.provenance.get(at) or {}).get('source')
    return hertz(low, high)


def _by_a_step(project: Any, name: str) -> bool:
    """Whether an operation of a derivation made it, which read its own sources here. A step
    added by hand read nothing here."""
    records = [project[held] for held in project if isinstance(project[held], DerivationRecord)]
    return any(name == made['name'] for record in records for step in record.steps
               if not step.get('by_hand') for made in step['produced'])


def ends_of(project: Any, name: str) -> Ends:
    """The bands of `name` its data fills, and a finding for those left out or not known."""
    data = project[name]
    lines = np.asarray(data.abscissa, dtype=float)
    keep = np.ones(len(lines), dtype=bool)
    if getattr(data, 'bandwidth', None) is None or len(lines) < 2:
        return Ends(keep)
    covered = _covered(project, name)
    replayed = being_replayed()
    if replayed is not None:
        asked_of = _ASKED.get()
        if asked_of is not None:
            asked_of.setdefault(replayed.step, {})[name] = None
        covered = covered or _recorded(replayed.record.steps[replayed.step]).get(name)
    if covered is None:
        if _by_a_step(project, name):
            return Ends(keep)
        return Ends(keep, found=[SpecifyFinding.of(
            'end_bands_not_known', record_name=name,
            bands=((float(lines[0]), float(lines[0])), (float(lines[-1]), float(lines[-1]))),
            effect='Its lines are bands, and what they were made from is not in the project. A '
                   'band its data only partly covered reads low, and a test over it would be '
                   'low there. Compare the first and the last band with the spectrum they came '
                   'from, or give a band that leaves them out.')])
    left, right = data.bin_bounds()
    share = (np.minimum(right, covered[1]) - np.maximum(left, covered[0])) / (right - left)
    keep = share >= 10.0 ** (-SHORT_DB / 10.0)
    if keep.all() or not keep.any():
        return Ends(np.ones(len(lines), dtype=bool) if keep.all() else keep)
    out = np.flatnonzero(~keep)
    said = ', '.join(f'{hertz(left[k], right[k])} ({100.0 * max(share[k], 0.0):.3g} % '
                     'covered)' for k in out)
    return Ends(keep, (float(lines[keep][0]), float(lines[keep][-1])), [SpecifyFinding.of(
        _LEFT_OUT, record_name=name,
        bands=tuple((float(left[k]), float(right[k])) for k in out),
        effect=f'The data runs from {_runs(project, name, covered)} and only '
               'partly fills '
               f'{said}. Such a band holds what it has over its whole width and reads low, so '
               'it was not used.',
        details={'left_out': [[float(left[k]), float(right[k]), float(max(share[k], 0.0))]
                              for k in out], 'covered': list(covered)},
        facts={'covered': list(covered)})])


def shared(project: Any, names: Sequence[str]) -> tuple[tuple[float, float] | None,
                                                        list[SpecifyFinding]]:
    """(the band every one of these spectra fills, None where none loses a line; the findings,
    one for all the spectra it is true of alike)."""
    each = [ends_of(project, name) for name in names]
    held = [ends.band for ends in each if ends.band]
    alike: dict[tuple[str, str], list[SpecifyFinding]] = {}
    for finding in (finding for ends in each for finding in ends.found):
        alike.setdefault((finding.kind, finding.effect), []).append(finding)
    found = [first if not rest else replace(
        first, effect=f'{first.effect} So for {first_few([one.record_name for one in (first, *rest)])}.',
        details={**first.details, 'records': [one.record_name for one in (first, *rest)]})
        for first, *rest in alike.values()]
    if not held:
        return None, found
    return (max(low for low, _high in held), min(high for _low, high in held)), found


def within(band: tuple[float, float] | None, full: tuple[float, float] | None
           ) -> tuple[float, float] | None:
    """The band asked for, held inside the one that is filled."""
    if band is None or full is None:
        return band or full
    return max(band[0], full[0]), min(band[1], full[1])


def filled(project: Any, name: str) -> tuple[Any, list[SpecifyFinding]]:
    """(a PSD without the bands its data does not fill, the findings). The object itself where
    every band is filled."""
    from hertzforge.core.data import Psd

    data, ends = project[name], ends_of(project, name)
    if ends.band is None or type(data) is not Psd:
        return data, ends.found
    made = Psd(np.asarray(data.abscissa)[ends.keep], np.asarray(data.ordinate)[:, ends.keep],
               **data.record_fields(), bandwidth=np.asarray(data.bandwidth)[ends.keep])
    made.scale_db = data.scale_db
    return made, ends.found
