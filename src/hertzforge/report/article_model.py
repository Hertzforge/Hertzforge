"""An article model in a report: what it is of, its response at every level,
its resonances against level, and the checks made of it.

An `article_model` block names one of the project's article models
(`core.article_model`), and the gauge and the drive whose response it draws.
It is drawn as a table of the model's identity; the magnitude, the phase and
the coherence of that one path with every level over the others, each level
with its own line pattern and named in the legend; a table of each resonance
at each level with its change from the level before; and a table of the
checks, each verdict given by its word and its mark. A model with no resonance
table says so, and so does one that was never checked.

A model whose hashes do not match is refused: the block says why and shows
nothing else, since nothing the model holds can be trusted.

What is said comes from `core.article_model_reading`, which the shell's page
is made from too, so the two agree. The response is in the units the model
was measured in, a gauge's own over volts, whatever the report's units are.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from ..drawing.plot import LINE_PATTERNS

if TYPE_CHECKING:
    from ..io.article_model import ArticleModel as ReadModel

#: the identity table's caption when the block gives none
CAPTION = 'Article model'

#: `plot.LINE_PATTERNS` in words, for a legend. A figure draws no more levels
#: than there are patterns, so no two of its curves share one.
PATTERN_NAMES = ('solid', 'dashed', 'dotted', 'dash-dot', 'long dash', 'dash-dot-dot',
                 'short dash', 'long dash-dot')

#: the marks of a survey compared with the opening one
SURVEY_MARKS = {'pass': '✓', 'returning': '↺', 'warn': '△', 'fail': '✕'}
#: the mark beside each verdict's word
MARKS = {'current': '✓', 'drifted': '△', 'changed': '✕', 'compared_only': '○'}


def build(block: Mapping[str, Any], objects: Mapping[str, Any],
          object_groups: Sequence[Mapping[str, Any]] | None = None
          ) -> list[dict[str, Any]] | None:
    """The page blocks for one `article_model` block.

    Parameters
    ----------
    block : mapping
        The block: its `source`, and `gauge` and `drive`, channel numbers or
        empty for the first control gauge and the first drive.
    objects : mapping
        The project's objects by name.
    object_groups : sequence of mapping, optional
        The project's groups, for a symbolic source.

    Returns
    -------
    list of dict or None
        Tables, figures and paragraphs in reading order; one paragraph for a
        model that is refused; None while the source names no article model.
    """
    from ..core import article_model_reading as reading
    from ..io.article_model import ArticleModelError

    held = _held(block, objects, object_groups)
    if held is None:
        return None
    caption = str(block.get('caption') or CAPTION)
    try:
        model = held.read()
    except ArticleModelError as refusal:
        return [_text(f'**{caption}: refused.** This model cannot be trusted as it stands, so '
                      f'nothing it holds is shown. {_sentence(str(refusal))}')]
    out = [_identity(model, caption), *_climb(model, held.later_surveys), *_responses(model, block)]
    tracks = reading.resonance_tracks(model)
    out.append(_resonances(tracks) if tracks['tracks'] else _text(
        '**Resonances against level:** '
        + ('none was found at any level.' if tracks['made'] else
           'this model has no resonance table. Its maker did not write one.')))
    try:
        said = reading.timeline(held.checks())
    except ArticleModelError as refusal:
        out.append(_text(f'**Checks:** the record of the checks cannot be shown. '
                         f'{_sentence(str(refusal))}'))
    else:
        out += (_checks(said) if said['checks'] else
                [_text('**Checks:** this copy of the model has not been checked.')])
    return out


def channel_options(field: str, block: Mapping[str, Any], objects: Mapping[str, Any],
                    object_groups: Sequence[Mapping[str, Any]] | None = None
                    ) -> list[tuple[str, str]]:
    """The gauges or the drives a block may draw, for the report editor.

    Parameters
    ----------
    field : str
        `gauge` or `drive`.
    block, objects, object_groups
        As `build` takes them.

    Returns
    -------
    list of tuple of str
        A (channel number, words) pair for each; none for a refused model.
    """
    held = _held(block, objects, object_groups)
    if held is None or held.refusal is not None:
        return []
    model = held.read()
    return [(str(row['channel']), f'{row["channel"]}, {row["label"]}')
            for row in (model.gauges if field == 'gauge' else model.drives)]


def _held(block: Mapping[str, Any], objects: Mapping[str, Any],
          object_groups: Sequence[Mapping[str, Any]] | None) -> Any:
    from ..core.article_model import ArticleModel
    from ..core.report import resolve_binding

    held = objects.get(resolve_binding(block.get('source'), objects, object_groups) or '')
    return held if isinstance(held, ArticleModel) else None


def _text(words: str) -> dict[str, Any]:
    return {'kind': 'text', 'text': words}


def _sentence(words: str) -> str:
    return words[:1].upper() + words[1:].rstrip('.') + '.'


def _listed(*words: Any) -> str:
    return ', '.join(str(word) for word in words if word)


def _identity(model: ReadModel, caption: str) -> dict[str, Any]:
    """What the model is of, and how and when it was made."""
    from ..core import article_model_reading as reading

    identity, provenance = model.header['identity'], model.header['provenance']
    design, unit = identity['design'], identity.get('unit', {})
    declared = identity['setup'].get('declared', {})
    fixture, mounting = declared.get('fixture', {}), declared.get('mounting', {})
    station = identity['setup']['station']
    revision, run = design.get('revision'), provenance.get('run')
    cost = reading.exposure(model)
    df = model.header['grid']['df_hz']
    x = model.frequency
    rows = [
        ('Design', _listed(design['name'], design.get('part_number'),
                           revision and f'revision {revision}')),
        ('Unit', unit.get('serial') and f'Serial {unit["serial"]}'),
        ('Fixture', _listed(*(fixture.get(key) for key in ('name', 'part_number', 'serial')))),
        ('Mounting', _listed(*(mounting.get(key) for key in
                               ('fasteners', 'torque', 'orientation', 'notes')))),
        ('Amplifiers', _listed(*(f'channel {gain["channel"]} at {gain["setting"]}'
                                 for gain in declared.get('amplifier_gains', ())))),
        ('Station', _listed('Simulator' if station['kind'] == 'sim' else station['kind'],
                            *(' '.join(filter(None, (device.get('model'), device.get('serial'))))
                              for device in station['devices']))),
        ('Channels', _listed(_count(len(model.gauges), 'gauge'), _count(len(model.drives), 'drive'))),
        ('Made', reading.made_words(model)),
        ('Measured', reading.moment(provenance['measured'])),
        *([('Run', run['run_uid'])] if run else []),
        ('Band', f'{x[0]:.5g} to {x[-1]:.5g} Hz, a line every {df:.4g} Hz'),
        ('Levels Against', model.header['level_reference']['description']),
        ('Levels', _count(len(model.levels), 'level')),
        ('Time Driven', f'{"at least " * cost["lower_bound"]}{cost["total_s"]:.1f} s'),
        ('Content Hash', model.content_hash)]
    return {'kind': 'table', 'caption': caption, 'headers': ['Item', 'Value'],
            'rows': [[item, str(value or 'Not stated')] for item, value in rows]}


def _climb(model: ReadModel, later: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """How the climb went, when there is more to say than that it completed, the
    ceiling a person typed for it, what its levels do not certify, and how the article read at its end and in each survey since."""
    from ..core import article_model_reading as reading

    said = reading.climb(model, later)
    if said is None:
        return []
    lines = [said['ended_words']] if said['ended'] != 'completed' else []
    for row in said['abrupt']:
        at = f'level {row["level"]}' if row['level'] is not None else 'a burst no level holds'
        lines.append(f'Abrupt change at {at}, asked {row["asked_db"]:+.1f} dB. '
                     + ' '.join(map(_sentence, row['reasons'])))
    lines += [said['abrupt_words']] if said['abrupt'] else []
    lines += [f'△ {_sentence(words)}' for words in said['left_out']]
    lines += [_sentence(note) for note in said['notes']]
    if said['closing']:
        lines.append(_survey('At the end of the run', said['closing']))
    lines += [_survey(f'Surveyed again {row["when"]}{" by " * bool(row["by"])}{row["by"]}', row)
              for row in said['again']]
    lines += [said['typed_words']] if said['typed_words'] else []
    lines.append(said['means'])
    return [_text('**How the climb went:**\n\n' + '\n'.join(f'- {line.strip()}' for line in lines))]


def _survey(when: str, row: Mapping[str, Any]) -> str:
    """One reading against the opening survey, by mark and word."""
    return f'{when}: {SURVEY_MARKS.get(row["mark"], "–")} {row["label"]}. {row["message"]}'


def _count(n: int, what: str) -> str:
    return f'{n} {what}{"s" * (n != 1)}'


def _place(rows: Sequence[Mapping[str, Any]], asked: Any, first: int) -> int | None:
    """Where the channel asked for is among `rows`; None when it is not."""
    channels = [str(row['channel']) for row in rows]
    asked = str(asked or first)
    return channels.index(asked) if asked in channels else None


def _responses(model: ReadModel, block: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The figures of one path with its levels over each other."""
    from ..core import article_model_reading as reading

    first = reading.path_channels(model)
    g = _place(model.gauges, block.get('gauge'), first[0])
    d = _place(model.drives, block.get('drive'), first[1])
    if g is None or d is None:
        what = 'gauge' if g is None else 'drive'
        return [_text(f'**Response at every level:** this model has no {what} on channel '
                      f'{block[what]}.')]
    at, by = model.gauges[g], model.drives[d]
    path = f'{at["label"]} / {by["label"]}'
    levels = reading.path_at_levels(model, g, d)
    out = []
    size = len(PATTERN_NAMES)
    for start in range(0, len(levels), size):
        shown = levels[start:start + size]
        more = f' (levels {start + 1} to {start + len(shown)} of {len(levels)})' * (
            len(levels) > size)
        out += [
            _figure(model, shown, f'Frequency response, {path}{more}',
                    f'Magnitude ({at["units"]}/V)', lambda row: np.abs(row['frf']), logy=True),
            _figure(model, shown, f'Phase, {path}{more}', 'Phase (deg)',
                    lambda row: np.degrees(np.angle(row['frf'])))]
        if any(np.isfinite(row['coherence']).any() for row in shown):
            out.append(_figure(model, shown, f'Multiple coherence, {at["label"]}{more}',
                               'Coherence', lambda row: row['coherence']))
    others = len(model.levels) - len(levels)
    said = [f'{row["name"]}: {row["carried"]} of {row["lines"]} lines take a direction from '
            'another level.' for row in levels if row['carried']]
    said += [f'{row["name"]}: {row["not_formed"]} of {row["lines"]} lines have no response.'
             for row in levels if row['not_formed']]
    if others:
        said.append(f'{_count(others, "level")} not measured with random '
                    f'{"is" if others == 1 else "are"} not drawn.')
    return out + ([_text('\n'.join(f'- {line}' for line in said))] if said else [])


def _figure(model: ReadModel, levels: Sequence[Mapping[str, Any]], caption: str, ylabel: str,
            values: Any, logy: bool = False) -> dict[str, Any]:
    from . import _compact, _decades, _finite

    keep = model.frequency > 0
    x = _decades(model.frequency[keep], True)
    curves = []
    for i, row in enumerate(levels):
        y = np.asarray(values(row), dtype=float)[keep]
        if logy:
            y = np.log10(np.where(y > 0, y, np.nan))
        if not np.isfinite(y).any():
            continue
        curves.append({'label': row['name'], 'y': _finite(y), 'color': i,
                       'pattern': list(LINE_PATTERNS[i]), 'style': PATTERN_NAMES[i]})
    return {'kind': 'plot', 'logx': True, 'logy': logy, 'x': [_compact(value) for value in x],
            'xlabel': 'Frequency (Hz)', 'ylabel': ylabel, 'curves': curves, 'caption': caption}


# A model has no error for a damping, so no difference of two is called a change.
DAMPING_AS_READ = ('Damping is as read at each level. How finely it is read is not worked out, so a '
                   'difference between levels is not stated as a change.')


def _resonances(tracks: Mapping[str, Any]) -> dict[str, Any]:
    """Each resonance at each level, with its change from the level before."""
    from ..core import article_model_reading as reading

    rows = []
    for track in tracks['tracks']:
        for i, point in enumerate(track['points']):
            change, reached = point['change'], point['reached_db']
            rows.append([
                '' if i else str(track['mode']), str(point['level']),
                'Not stated' if reached is None else f'{reached:+.1f}',
                f'{point["f_hz"]:.5g}',
                'First' if change is None else
                'None told' if change['changed'] is False else
                f'{change["f_hz"]:+.2f} Hz ({change["f_percent"]:+.2f}%)',
                '' if change is None else
                'Not stated' if change['told_percent'] is None else
                f'{change["told_percent"]:.2g}%',
                f'{100 * point["damping_ratio"]:.2f}'])
        rows += [['', str(row['level']),
                  'Not stated' if row['reached_db'] is None else f'{row["reached_db"]:+.1f}',
                  'Not found at this level', '', '', '']
                 for row in tracks['levels'] if row['level'] in track['missing']]
    without = [f'level {row["level"]}' for row in tracks['levels'] if row['state'] == 'not_made']
    return {'kind': 'table',
            'caption': 'Resonances against level, each change from the level before.'
                       + (f' {whole}' if (whole := reading.whole_words(tracks)) else '')
                       + f' {DAMPING_AS_READ}'
                       + (f' No resonance table at {", ".join(without)}' if without else ''),
            'headers': ['Resonance', 'Level', 'Reached (dB)', 'Frequency (Hz)', 'Change',
                        'Smallest Change Told', 'Damping (%)'], 'rows': rows}


def _checks(said: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The checks, oldest first, and under them what each found, which is too
    long for a cell. The model's own verdict is named in the caption, since a
    check of another unit does not speak for it."""
    rows, found = [], []
    for check in said['checks']:
        on = ', on the simulator' if check['source'] == 'SIM' else ''
        serial = f' ({check["unit_serial"]})' if check['unit_serial'] else ''
        found.append(f'- {check["when"]}, {check["verdict_words"]}: ' + ' '.join(check['found']))
        rows.append([check['when'], check['kind_words'] + on, check['setup_words'] + serial,
                     f'{MARKS.get(check["verdict"], "–")} {check["verdict_words"]}',
                     check['action_words'] + (f': {check["person"]}' if check['person'] else '')])
    verdict = said['verdict_words']
    table = {'kind': 'table',
             'caption': 'Checks of the model. ' + (
                 f'Its verdict is {verdict}, from its last check on its own unit and setup'
                 if verdict else 'None was on its own unit and setup, so it has no verdict'),
             'headers': ['When', 'Check', 'Unit and Setup', 'Verdict', 'What Was Done'],
             'rows': rows}
    return [table, _text('**What each check found:**\n\n' + '\n'.join(found))]
