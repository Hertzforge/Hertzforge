"""What a revision of a specification changed against the one before it: its controls, how many
shocks or sweeps it asks for, its level in decibels and its time on test. A level can fall where a
source was raised, and nobody signs that unseen."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..core.data import (
    DataArray,
    Psd,
    ShockSpecification,
    TransientSpecification,
    autospectrum,
)
from ..core.derivation import DerivationRecord
from ..core.ranges import lasting_whole
from ..core.sine import SineSweepSpecification
from ..core.specify_findings import NAMED, few_said
from ..core.wording import count_of
from . import derivation_kinds as kinds

#: under this a level is said not to have changed, dB: what the two figures after the point round to
SAME_DB = 0.005
#: the most controls whose change is given one by one: the six motions of a table
MOTIONS = 6
#: what the size of each kind is called
SIZES = {'rms': 'overall level', 'shock': 'largest level', 'sine': 'largest peak',
         'waveform': 'largest peak'}


def _sizes(spec: Any) -> tuple[str, dict[str, float]]:
    """How large a specification is at each of its channels, in SI, and what that size is: the rms
    of a spectrum over its band with the narrowbands on it, and the largest level of any other."""
    if isinstance(spec, SineSweepSpecification):
        return 'sine', {str(dof): max(float(np.max(tone.amplitude[:, k])) for tone in spec.tones)
                        for k, dof in enumerate(spec.response_dof)}
    if isinstance(spec, Psd):
        from ..core.compliance import specification_rms
        from .derivation import _tones_square

        return 'rms', {str(spec.response_dof[k]): math.sqrt(
            specification_rms(spec, k) ** 2 + _tones_square(spec, None, str(spec.response_dof[k])))
            for k in range(spec.num_records) if autospectrum(spec, k)}
    kind = 'shock' if isinstance(spec, ShockSpecification) else \
        'waveform' if isinstance(spec, TransientSpecification) else ''
    if not kind or not isinstance(spec, DataArray):
        return '', {}
    return kind, {str(dof): float(np.max(np.abs(spec.ordinate[k])))
                  for k, dof in enumerate(spec.response_dof)}


def _level_db(before: Any, now: Any) -> tuple[str, dict[str, float]] | None:
    """What each channel of both changed by, in dB of its own size and so whatever its unit, and
    the size it is of: infinite for one that was at zero, and minus that for one that now is. None
    for two kinds, or two with no channel in common above zero."""
    (was, old), (is_, new) = _sizes(before), _sizes(now)
    by = {dof: 20.0 * math.log10(new[dof] / old[dof]) if new[dof] and old[dof] else
          math.inf if new[dof] else -math.inf
          for dof in new if dof in old and (new[dof] or old[dof])}
    return (is_, by) if by and was == is_ else None


def _level_words(kind: str, by: Mapping[str, float]) -> str:
    """What changed, naming the controls where they did not all change alike."""
    said = SIZES[kind]
    apart = {dof: db for dof, db in by.items() if not abs(db) < SAME_DB}
    if not apart:
        return f'{said} unchanged'
    held = [db for db in apart.values() if math.isfinite(db)]
    if len(held) == len(by) and max(held) - min(held) < SAME_DB:
        return f'{said} {held[0]:+.2f} dB'
    parts, same = [], len(by) - len(apart)
    if len(held) > MOTIONS:
        parts.append(f'{min(held):+.2f} to {max(held):+.2f} dB, by control')
    else:
        alike: dict[str, list[str]] = {}
        for dof, db in apart.items():
            if math.isfinite(db):
                alike.setdefault(f'{db:+.2f} dB', []).append(dof)
        parts += [f'{db} at {", ".join(dofs)}' for db, dofs in alike.items()]
    for end, words in ((math.inf, 'up from zero'), (-math.inf, 'down to zero')):
        if dofs := [dof for dof, db in apart.items() if db == end]:
            parts.append(f'{words} at {", ".join(dofs)}')
    if same:
        parts.append(f'unchanged at the other {count_of(same, "control")}')
    return f'{said} {", ".join(parts)}'


def _time_words(before: float | None, now: float | None) -> str:
    if now is None:
        return 'no time on test in either' if before is None else \
            f'no time on test, was {lasting_whole(before)}'
    said = f'time on test {lasting_whole(now)}'
    if before is None:
        return f'{said}, none was set'
    return f'{said}, unchanged' if math.isclose(before, now, rel_tol=1e-6) else \
        f'{said}, was {lasting_whole(before)}'


def controls_apart(before: Any, now: Any) -> tuple[list[str], list[str]]:
    """The controls only the earlier of two specifications has, and those only the later has."""
    old, new = (dict.fromkeys(map(str, spec.response_dof)) for spec in (before, now))
    return [dof for dof in old if dof not in new], [dof for dof in new if dof not in old]


def _controls_words(before: Any, now: Any) -> list[str]:
    return [f'{"control" if len(dofs) == 1 else "controls"} {few_said(dofs, NAMED)} {what}' for dofs, what in
            zip(controls_apart(before, now), ('taken out', 'added'), strict=True) if dofs]


def _count_words(before: Mapping[str, tuple[int, str]], now: Mapping[str, tuple[int, str]]
                 ) -> list[str]:
    """What is run another number of times than before, with what it was."""
    def said(held: tuple[int, str], what: str) -> str:
        return f'{count_of(held[0], what)} {held[1]}'.rstrip()

    out = []
    for what in dict.fromkeys((*before, *now)):
        old, new = before.get(what), now.get(what)
        if old == new:
            continue
        if new is None:
            out.append(f'no number of {what}s, was {said(old, what)}')
        elif old is None:
            out.append(f'{said(new, what)}, no number was stated')
        else:
            out.append(f'{said(new, what)}, was '
                       + (str(old[0]) if old[1] == new[1] else said(old, what)))
    return out


def change_since(objects: Mapping[str, Any], record: DerivationRecord,
                 specification: str | None = None) -> dict[str, Any] | None:
    """What a revision changes against the one it takes the place of.

    Parameters
    ----------
    objects : mapping
        The project, by name.
    record : DerivationRecord
        The revision, issued or still open.
    specification : str, optional
        What an open one would issue; an issued one has its own.

    Returns
    -------
    dict or None
        `before`, the letter of the revision before; `level_db`, the least and the most change of
        any control, in dB (equal for one control), without one that was or is at zero, None where
        it cannot be read; `of`, what that
        level is ('overall level', 'largest level' of a shock spectrum, 'largest peak');
        `duration_s` and `duration_before_s`, the times on test, None where none was set; and
        `words`, all of it as a line, which begins with the controls taken out or added and each
        number of shocks or sweeps that changed. None for a first revision. Where the project does not hold
        the earlier revision as it was issued, `level_db` is None and `words` says so.
    """
    supersedes = record.supersedes
    if not supersedes:
        return None
    letter = supersedes['revision']
    earlier = next((each for each in objects.values() if isinstance(each, DerivationRecord)
                    and each.frozen and supersedes['sha256'] in (each.seal, each.sha256)), None)
    if earlier is None:
        return _not_held(letter)
    return change_between(objects, earlier, record, specification)


def _not_held(letter: Any) -> dict[str, Any]:
    return {'before': letter, 'of': '', 'level_db': None, 'duration_s': None,
            'duration_before_s': None,
            'words': (f'The project does not hold revision {letter} as it was issued, '
                      'so the change from it is not known')}


def change_between(objects: Mapping[str, Any], earlier: DerivationRecord,
                   record: DerivationRecord, specification: str | None = None) -> dict[str, Any]:
    """`change_since` of any two revisions: what `record` has against `earlier`, an issued one."""
    from .derivation import counts_on_test, time_on_test

    def issued(of: DerivationRecord) -> Any:
        held = of.specification or {}
        name = kinds.unchanged(objects, of, held['name'], held['sha256']) if held else None
        return None if name is None else objects[name]

    was = issued(earlier)
    if was is None:
        return _not_held(earlier.revision)
    out: dict[str, Any] = {'before': earlier.revision, 'of': '', 'level_db': None}
    now = issued(record) if record.frozen else objects.get(specification or '')
    name = str((record.specification or {}).get('name') or specification or '')
    out['duration_s'] = time_on_test(record, name)
    called = str((earlier.specification or {})['name'])
    out['duration_before_s'] = time_on_test(earlier, called)
    first = [*([] if now is None else _controls_words(was, now)),
             *_count_words(counts_on_test(earlier, called), counts_on_test(record, name))]
    level = None if now is None else _level_db(was, now)
    if level is not None:
        ends = [db for db in level[1].values() if math.isfinite(db)]
        out['of'], out['level_db'] = SIZES[level[0]], [min(ends), max(ends)] if ends else None
    said = 'its level cannot be compared: it is of another kind or of other controls' \
        if level is None else _level_words(*level)
    return {**out, 'words': '; '.join([
        *first, said, _time_words(out['duration_before_s'], out['duration_s'])])}


def change_said(change: Mapping[str, Any], revision: Any) -> str:
    """The line a sheet has of a change (`change_since`)."""
    return str(change['words']) if change['level_db'] is None and change['duration_s'] is None \
        and str(change['words']).startswith('The project') else \
        f'Revision {revision} against {change["before"]}: {change["words"]}'
