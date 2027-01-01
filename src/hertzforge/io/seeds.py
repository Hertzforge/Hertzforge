"""Seeds: an analysis object in the open project fills part of a test's
setup.

A seed is a conversion (`io.setup_convert`) from an object the project
holds to the part of a test's configuration that object describes,
with where it came from. It fills a draft and nothing else: the shell
applies its `sets` to the draft's configuration (each `path` a dotted
member of the configure request, its `value` put there whole), shows
the operator every member that changes before the draft takes it, and
the draft then goes through the same `configure` checks as one typed in.

A protective number (an abort band, a ceiling) taken from an object is
never among the `sets`: it is listed under `protective`, and the shell
fills it only when the operator has typed it. A seed whose module needs
a file stored on the control service first (a TWR reference) names the
request under `imports`; the control service checks what it stores as
it checks a file the operator picks.

Each seed's origin names the object and its SHA-256 (`checksum`), and
what it filled, so a saved setup says which version of which object it
took and the Arm line says so.

The seeds, in the order a person meets them:

========================  ==================================  =====================
module                    object                              fills
========================  ==================================  =====================
random                    Specification (autospectra)         the profile
sine                      SineSweepSpecification (one tone)   the profile and test
srs                       ShockSpecification                  the target and bands
classical_shock           TransientSpecification or           the pulse
                          TimeHistory that is a classical
                          pulse
twr                       TimeHistory or                      the reference
                          TransientSpecification
mimo_random               Specification with cross terms      the reference and its
                          (through `reference_convert`)       control bands
mixed                     Specification (a floor, with its    the parts
                          narrowbands), and the tones a
                          SineSweepSpecification beside it
                          in an object group holds
mimo_sine                 SineSweepSpecification (one tone,   the reference of each
                          several channels)                   control and the test
playback                  TimeHistory in volts                the drive file
mimo_twr                  TimeHistory (several channels)      the reference set
mimo_shock                ShockSpecification (several         the target of each
                          channels)                           control
mimo_mixed                Specification (cross terms, its     the reference matrix
                          narrowbands), and the tones a       and the parts
                          SineSweepSpecification holds
========================  ==================================  =====================
"""

from __future__ import annotations

import copy
import math
import os
import shutil
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core.ranges import digits, hertz, lasting, low_to_high
from hertzforge.core.sweep_reach import frequency_said
from hertzforge.core.tone_phase import phases_told
from hertzforge.core.wording import at_revision, count_of, kind_said

from ..units import dimension_of
from . import seed_table
from . import setup_convert as sc
from .seed_fields import FIELDS

#: the modules a seed fills, and what each fills, in words
FILLS = {'random': 'the profile', 'sine': 'the profile and test',
         'srs': 'the target and bands', 'classical_shock': 'the pulse',
         'twr': 'the reference', 'mixed': 'the parts', 'mimo_random': 'the reference',
         # several shakers
         'mimo_sine': 'the references and test', 'mimo_shock': 'the targets',
         'mimo_mixed': 'the reference and parts', 'mimo_twr': 'the reference',
         # a drive file
         'playback': 'the drive'}

#: the modules whose reference is a matrix, which a person may put on the module's lines
ON_LINES = ('mimo_random', 'mimo_mixed')

#: the modules that control to a reference of several channels together
REFERENCES = ('mimo_random', 'mimo_mixed')

#: the modules that play tones over a random floor
WITH_TONES = ('mixed', 'mimo_mixed')


class SeedRefused(ValueError):
    """An object that cannot seed a module, with the reason."""


def checksum(obj: Any) -> str:
    """The object's SHA-256: of everything saving it writes, in a fixed
    order, so the same object gives the same digest in any session."""
    from . import native

    with native.as_saved(obj) as (f, beside):
        return native._tree_digest(f, beside)


def _kinds(module: str) -> tuple[type, ...]:
    from ..core.data import ShockSpecification, Specification, TimeHistory
    from ..core.sine import SineSweepSpecification

    return {'random': (Specification,), 'mixed': (Specification,),
            'mimo_random': (Specification,),
            'sine': (SineSweepSpecification,), 'srs': (ShockSpecification,),
            'classical_shock': (TimeHistory,), 'twr': (TimeHistory,),
            'mimo_sine': (SineSweepSpecification,), 'mimo_shock': (ShockSpecification,),
            'mimo_mixed': (Specification,), 'mimo_twr': (TimeHistory,),
            'playback': (TimeHistory,)}.get(module, ())


def _offered(obj: Any, module: str) -> bool:
    """Whether the object is of a kind the module takes."""
    from ..core.data import ShockSpecification, Specification

    if not isinstance(obj, _kinds(module)):
        return False
    if module in ('random', 'mimo_random', *WITH_TONES):
        # a shock specification is a specification of another kind
        return isinstance(obj, Specification) and not isinstance(obj, ShockSpecification)
    return True


#: why a shock's response spectrum seeds no test that plays a waveform, and what does
NO_PULSE = ('it is a response spectrum, which many different pulses give, and this test plays one '
            'waveform. The SRS module takes it as it is; for a waveform, issue a measured pulse made '
            'with Replicate Shock and seed that')


def _spectrum_for_a_pulse(obj: Any, module: str) -> bool:
    """Whether it is a shock specification, listed for a test of a waveform with why it is none."""
    from ..core.data import ShockSpecification

    return module in ('classical_shock', 'twr') and isinstance(obj, ShockSpecification)


def _crossed(obj: Any) -> bool:
    """Whether it holds cross terms between channels: a matrix, for several shakers."""
    from ..core.data import autospectrum

    return any(not autospectrum(obj, k) for k in range(obj.num_records))


def _tones_beside(project: Any, name: str) -> str | None:
    """The sine specification an object group holds with `name`, the
    tones of a mixed specification as the run converter writes one."""
    from ..core.sine import SineSweepSpecification

    for group in project.object_groups:
        members = group.get('members') or []
        if name in members:
            for other in members:
                if other != name and isinstance(project.get(other), SineSweepSpecification):
                    return other
    return None


def issued_names(project: Any) -> set[str]:
    """The specifications the project's environments list as issued, by name."""
    from ..core.environment import Environment

    return {each['specification'] for life in project.values() if isinstance(life, Environment)
            for entry in life.specifications for each in entry['revisions']}


def issue_of(project: Any, name: str) -> dict[str, Any] | None:
    """Which issue an object is of, with what is not as it was then.

    Parameters
    ----------
    project : Project
        The open project.
    name : str
        The object.

    Returns
    -------
    dict or None
        `environment`, `event`, `name`, `revision`, `record`, `record_sha256`
        and `by`, its `name` the one given at issue, of the last revision that issued it; `simulated`, `predicted`
        and `inherited`, whether it or anything its derivation read is
        simulated, a model's prediction or an inherited table's; `latest`, the last
        revision of the same specification; `tones`, the sines issued with
        it, by name and hash, or None; `state`, what changed since in
        words (`Environment.issued_state`); and `inputs_changed`, what it
        rests on that changed since (`core.derivation.since_issue`), which
        leaves the revision what it is. None for one no environment lists.
    """
    from ..core.derivation import DerivationRecord, rests_on_simulated, since_issue
    from ..core.environment import Environment, marks_of

    for life, held in project.items():
        if not isinstance(held, Environment):
            continue
        for entry in held.specifications:
            of = [each for each in entry['revisions'] if each['specification'] == name]
            if of:
                last = of[-1]
                record = project.get(last['record'])
                reads = [each for step in getattr(record, 'steps', []) for each in step['reads']]
                own = marks_of(project[name])
                return {'environment': life, 'event': entry['event'], 'name': entry['name'],
                        **{key: last[key] for key in ('revision', 'record', 'record_sha256',
                                                      'by')},
                        'simulated': rests_on_simulated(project, name),
                        'predicted': own['predicted'] or any(
                            each.get('predicted') or 'model' in str(each.get('class')).split(', ')
                            for each in reads),
                        'inherited': own['inherited'] or any(
                            each.get('inherited') or 'table' in str(each.get('class')).split(', ')
                            for each in reads),
                        'latest': entry['revisions'][-1]['revision'],
                        'tones': held.issued_tones(last, project),
                        'test_seconds': _time_on_test(record, name),
                        'state': held.issued_state(last, project),
                        'inputs_changed': since_issue(record, project)
                        if isinstance(record, DerivationRecord) else []}
    return None


def standing_of(project: Any, name: str, issue: Mapping[str, Any] | None) -> dict[str, Any]:
    """What a setup seeded from `name` says of where it came from: `state`, one of `issued`,
    `not_issued`, `superseded`, `changed` (since it was issued, itself or what it rests on), and
    `words`, a sentence naming the object and its revision.

    An object in any of them may seed a test, on the simulator and on hardware. One that is not
    `issued` is marked with the sentence wherever its setup goes: before it is taken, on the
    setup, in the setup's file and in the run's record (`SEEDED_FROM`)."""
    if issue is None:
        what = type(project[name]).__name__
        kind = ('a specification' if 'Specification' in what else
                'a time history' if 'History' in what else 'an object')
        return {'state': 'not_issued',
                'words': f'{SEEDED_FROM}"{name}", {kind} that is not issued.'}
    at = f'{SEEDED_FROM}{called_at_issue(issue)}'
    faults = []
    if issue['latest'] != issue['revision']:
        faults.append(f'is superseded by revision {issue["latest"]}')
    if issue['state']:
        # that the object itself changed is what the sentence says already
        more = [each for each in issue['state'] if each != 'Changed since']
        faults.append('was changed since it was issued' + (f' ({"; ".join(more)})' if more else ''))
    elif issue['inputs_changed']:
        faults.append(f'rests on what changed since it was issued '
                      f'({"; ".join(issue["inputs_changed"])})')
    if not faults:
        return {'state': 'issued', 'words': f'{at}, as issued.'}
    return {'state': 'superseded' if issue['latest'] != issue['revision'] else 'changed',
            'words': f'{at}, which {" and ".join(faults)}.'}


def origin_now(project: Any, origin: Mapping[str, Any]) -> dict[str, Any]:
    """A saved setup's `origin` with the `standing` of what it was seeded from as `project` holds
    it now: one issued then may be superseded, or changed, today. An origin that names no such
    object, or one the project no longer holds, is as it was saved."""
    from ..core.environment import content_hash

    out, name = dict(origin), origin.get('object')
    if not out.get('standing') or not out.get('checksum') or name not in project:
        return out
    issue = issue_of(project, name)
    now = standing_of(project, name, issue)
    if content_hash(project[name]) != out['checksum'] and now['state'] in ('issued', 'not_issued'):
        now = {'state': 'changed', 'words': f'{now["words"].rstrip(".").removesuffix(", as issued")}, '
               'which was changed since this setup took it.'}
    return {**out, 'standing': now}


def called_at_issue(issue: Mapping[str, Any]) -> str:
    """An issued specification by the name it was given at issue and its revision: its object may be
    called something else, here or in the next project, and the setup is the same one."""
    return f'"{issue["name"]}", revision {issue["revision"]}'


#: how the sentence of `standing_of` starts. A run's record holds what its test was configured
#: with, so the sentence goes there as a line of the setup's notes
SEEDED_FROM = 'Setup seeded from '


def standing_in(notes: Any) -> str | None:
    """The sentence of `standing_of` in a setup's or a run's `notes`, None where there is none."""
    return next((line.strip() for line in str(notes or '').splitlines()
                 if line.strip().startswith(SEEDED_FROM)), None)


#: the marks a specification carries into a seed (`origin.marks`), and what the notes say of each
MARKS = {'simulated': ('simulated data', 'it rests on simulated data'),
         'predicted': ('model prediction', 'it rests on a model prediction, not a measurement'),
         'inherited': ('inherited table', 'it rests on an inherited table, not a measurement')}


def _marks(project: Any, names: list[str], issue: Mapping[str, Any] | None) -> list[str]:
    """The `MARKS` that hold for the objects a seed read: whether they rest
    on simulated data (`core.derivation.rests_on_simulated`), their own, and,
    for an issued one, those of what its derivation read."""
    from ..core.derivation import rests_on_simulated
    from ..core.environment import marks_of

    own = {**marks_of(*(project[name] for name in names)),
           'simulated': rests_on_simulated(project, *names)}
    return [key for key in MARKS if own[key] or (issue is not None and issue[key])]


def _time_on_test(record: Any, name: str) -> float | None:
    """The seconds on test the last of the steps `name` was made by set; None where none did."""
    from ..core.derivation import DerivationRecord, time_on_test

    return time_on_test(record, name) if isinstance(record, DerivationRecord) else None


#: what Set Number of Shocks counted, as a shape states its shocks to run
_DIRECTIONS = {'each_axis_and_direction': 'both', 'each_axis': 'one', 'in_all': 'in_all'}


def _run_stated(project: Any, name: str) -> dict[str, Any] | None:
    """What the derivation of a specification states of running it, from the last step it was made
    by that says each: `prepared`, what was done to its waveform (`_prepared`), `seconds` on test, `shocks` (`count` and `directions`), `sweep`
    (`sweeps`, and `passes` in one of them) and `frequency_tolerance`, None for each no step says. None for an object no
    derivation made as it is now."""
    from ..core.derivation import NUMBER_OF_SHOCKS, DerivationRecord, _rests_on
    from ..core.environment import content_hash

    now = content_hash(project[name])
    for record in reversed([obj for obj in project.values() if isinstance(obj, DerivationRecord)]):
        was = next((then for then, called in record.aliases.items() if called == name), name)
        made = [entry['sha256'] for step in record.steps for entry in step['produced']
                if entry['name'] == was]
        if not made or made[-1] != now:
            continue
        out: dict[str, Any] = {'seconds': _time_on_test(record, name), 'shocks': None,
                               'sweep': None, 'frequency_tolerance': None,
                               'prepared': [], 'operations': [], 'cross_terms': None}
        for k in sorted(_rests_on(record.steps, was), reverse=True):
            given = record.steps[k]['params']
            out['operations'].append(record.steps[k]['operation'])
            if record.steps[k]['operation'] == NUMBER_OF_SHOCKS and out['shocks'] is None:
                out['shocks'] = {'count': given['number_of_shocks'],
                                 'directions': _DIRECTIONS[given['each']]}
            for entry in record.steps[k].get('quality') or ():
                out['shocks'] = out['shocks'] or entry.get('shocks_to_run')
                out['prepared'] = _prepared(entry) + out['prepared']
                out['cross_terms'] = out['cross_terms'] or entry.get('cross_terms')
                out['sweep'] = out['sweep'] or entry.get('sweep')
                out['frequency_tolerance'] = (out['frequency_tolerance']
                                              or entry.get('frequency_tolerance'))
        return out
    return None


def _prepared(entry: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What a step did to a waveform that a replication module may do too, from the step's
    `quality`: each its kind, `mean`, `high_pass` or `ends`, and a past participle."""
    if 'taper_s' not in entry:
        return []
    done = [each['step'] for each in entry.get('conditioning') or ()]
    out = []
    if 'conditioning' not in entry:
        # a replicated shock (`core.shock_environment.replicate`)
        out.append(('mean', 'its offset ahead of the pulse removed'))
    elif 'remove_mean' in done:
        out.append(('mean', 'its mean removed'))
    if corner := entry['filters']['high_pass_hz']:
        out.append(('high_pass', f'high-pass filtered at {hertz(corner)}'))
    if entry['taper_s']:
        out.append(('ends', f'tapered over {lasting(entry["taper_s"])} at each end'))
    if 'at_rest' in done:
        out.append(('ends', 'its velocity and displacement returned to zero'))
    return out


#: what each replication module does to a waveform itself, and the value that turns it off
_PREPARES = {
    'twr': {'mean': ('prep.detrend', 'none'), 'high_pass': ('prep.highpass_hz', None),
            'ends': ('prep.taper_frac', None)},
    'mimo_twr': {'mean': ('conditioning.remove_mean', False),
                 'high_pass': ('conditioning.highpass_hz', None),
                 'ends': ('conditioning.fix_ends', False)}}


def _not_twice(obj: Any, module: str, prepared: list[tuple[str, str]], sets) -> list[str]:
    """Turn off what the module would do again to a waveform the specification prepared; what was
    done, in words. The ends are left to the module where they are still not at rest, and where it
    removes the mean, which moves them."""
    from ..core.replication_condition import unrested

    kinds = {kind for kind, _said in prepared}
    if 'ends' in kinds and ('mean' not in kinds or unrested(obj.ordinate).any()):
        kinds.discard('ends')
    for kind, (path, off) in _PREPARES[module].items():
        if kind in kinds:
            _put(sets, path, off)
    return [said for _kind, said in prepared]


def _reference_from(stated: Mapping[str, Any] | None, marks: Sequence[str]) -> str | None:
    """Where a reference that was not measured is from, a sentence; None for one that was."""
    if stated is not None and 'project.reference_from_levels' in stated['operations']:
        return ('The reference was made from levels, not from a measured spectral matrix; its '
                f'cross terms: {stated["cross_terms"]}.')
    if 'predicted' in marks:
        return 'The reference is from a model prediction, not a measurement.'
    if 'inherited' in marks:
        return 'The reference is from an inherited table, not a measurement.'
    return None


def _one_band(sets: list[dict[str, Any]], protective: list[dict[str, Any]]) -> bool:
    """Whether every abort band a seed asks for is the alarm band it filled: the specification
    states one."""
    def filled(path: str) -> Any:
        for each in sets:
            if path == each['path']:
                return each['value']
            if path.startswith(each['path'] + '.'):
                held = each['value']
                for key in path[len(each['path']) + 1:].split('.'):
                    held = held[int(key)] if isinstance(held, list) else (held or {}).get(key)
                return held
        return None

    pairs = [(filled(each['path'].removesuffix('abort_db') + 'alarm_db'), each['value'])
             for each in protective if each['path'].endswith('abort_db')]
    return bool(pairs) and all(alarm is not None and np.array_equal(alarm, abort)
                               for alarm, abort in pairs)


def _to_type(module: str, tones: str | None, sets: list[dict[str, Any]]) -> list[str]:
    """What a person has to type before the module takes the setup, a sentence each."""
    if module != 'mimo_mixed' or tones is None or any(
            each['path'] == 'estimation.n_pts' for each in sets):
        return []
    sent = {each['path']: each['value'] for each in sets}
    clear, lines = sent.get('exclusion_hz', KEPT_CLEAR_HZ), sent['reference']['freqs_hz']
    return [(f'The specification\'s lines are {lines[1] - lines[0]:g} Hz apart, which no frame of this '
             'test gives. Take the lines offered, or type a sample rate and a frame whose lines '
             f'are no more than {clear / 2.0:g} Hz apart, half of what is kept clear about a tone.')]


#: the levels a shock test and a sine test go up through where the seed states the count at full
#: level: the modules' own first draft. A count is one for each level, so the levels go with it
RUN_UP_DB = (-12, -6, 0)
#: the modules whose schedule has the time at full level, and those that fire a count of shocks
TIMED, FIRED = ('random', 'mixed', 'mimo_random'), ('srs', 'classical_shock', 'mimo_shock')
#: the seconds a dwell holds each level below full: the control service's own
PER_LEVEL_S = 10.0
#: an SRS identification's block, in points: the module's own at the least, and at the most what its
#: pulses fill; and the sample rate of its first draft, which a seed leaves
SRS_BLOCK, SRS_RATE_HZ = (1024, 8192), 51200.0
#: how far a number read from a record may move to be written in fewer digits, as a share of it
PLAIN_WITHIN = 2e-4
#: what a waveform test plays: the record, whose length is its time on test
PLAYED = ('twr', 'mimo_twr', 'playback')


def _plain(value: float) -> float:
    """A number read from a record as a person types it: 2 for 2.000265, 410 for 409.995. It is the
    one of the fewest digits, three or more, no further from the value than `PLAIN_WITHIN` of it."""
    for figures in range(3, 8):
        plain = float(f'{value:.{figures}g}')
        if abs(plain - value) <= PLAIN_WITHIN * abs(value):
            return plain
    return float(f'{value:.7g}')


def _pass_s(schedule: Mapping[str, Any]) -> float:
    """How long one pass of a swept part takes, in seconds."""
    lo, hi = schedule['band_hz']
    rate = schedule['rate']
    if 'oct_per_min' in rate:
        return 60.0 * math.log2(hi / lo) / rate['oct_per_min']
    return (hi - lo) / rate['hz_per_s']


def _pass_beside(held: float, full: float) -> str:
    """One pass of a sweep beside the time at full level, a time both are being said once."""
    one, whole = f'{held:.4g} s', f'{full:g} s'
    return (f'One pass takes {one}, as long as full level lasts' if one == whole
            else f'One pass takes {one}, and full level lasts {whole}')


def _tones_to_the_end(sets: list[dict[str, Any]], seconds: float | None
                      ) -> tuple[list[str], list[dict[str, Any]]]:
    """Have every tone of a Mixed Mode seed play to the end of the test, and fill the time at full
    level where the specification states none: its longest tone's. The notes of it, and an entry
    as `_fill_run` gives for a sweep full level may not see the whole of.

    A tone's own end counts from its first sample, the levels before full among it: a tone ended by
    the seconds its specification holds it for is over before the test has come to full level, and
    a run whose tones have all ended is over."""
    parts = next((each['value'] for each in sets if each['path'] == 'parts'), ())
    asked: dict[str, float] = {}
    swept: dict[str, float] = {}
    for part in parts:
        if part['kind'] != 'tone' or not (end := part['schedule'].pop('end', None)):
            continue
        name = part.get('name') or part['id']
        if part['schedule']['kind'] == 'fixed':
            asked[name] = float(end['seconds'])
        else:
            swept[name] = _pass_s(part['schedule'])
            asked[name] = swept[name] * end.get('sweeps', 1)
    if not asked:
        return [], []
    full = seconds or float(f'{max(asked.values()):.4g}')
    out = []
    if not seconds:
        _put(sets, 'schedule.full_level_s', full)
        out.append(f'the specification states no time on test: the time at full level is set to '
                   f'{full:g} s, its longest tone\'s')
    short = [f'{name} {held:.4g} s' for name, held in asked.items() if held < 0.999 * full]
    if short:
        out.append(f'every tone plays to the end of the test, {full:g} s at full level and the '
                   f'levels before it; the specification holds {", ".join(short)}')
    # it is moving from the first level on, so full level finds it part of the way along; two passes
    # cross the whole band from anywhere in it
    left = [{'label': f'Sweep of {name} at full level',
             'lines': [_pass_beside(held, full)],
             'why': ('It is part of the way along when full level starts, so full level may not see '
                     'all of its band: make the levels before full last whole passes together, or '
                     'full level two passes')}
            for name, held in swept.items() if full < 1.999 * held]
    return out, left


def _fill_run(module: str, name: str, stated: Mapping[str, Any], sets: list[dict[str, Any]],
              protective: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """Fill the title and how long or how often the test runs at full level, as the specification
    states them; what of it is not filled, an entry each of `label`, `lines` and `why`."""
    _put(sets, 'title', name)
    left = []

    def leave(label: str, line: str, why: str) -> None:
        left.append({'label': label, 'lines': [line], 'why': why})

    silent = 'The specification does not state it'
    if module in TIMED:
        if stated['seconds']:
            _put(sets, 'schedule.full_level_s', stated['seconds'])
        elif not any(each['path'] == 'schedule.full_level_s' for each in sets):
            leave('Time at full level', silent, 'The draft keeps its own; set it there')
        leave('Levels before full and their times', silent, 'The draft keeps its own')
        parts = next((each['value'] for each in sets if each['path'] == 'parts'), ())
        typed = {each['path'] for each in protective}
        open_: dict[tuple[tuple[str, str], ...], list[str]] = {}
        for k, part in enumerate(parts if module == 'mixed' else ()):
            band = tuple((each, new) for each, new, held in (
                ('alarm', '1.5 dB', 'alarm_db' in part),
                ('abort', '3 dB', f'parts.{k}.abort_db' in typed)) if not held)
            if part['kind'] == 'tone' and band:
                open_.setdefault(band, []).append(part.get('name') or part['id'])
        for band, tones in open_.items():
            leave(f'Tolerance on {", ".join(tones)}', silent if len(band) == 2
                  else f'The specification states no {band[0][0]} band',
                  'The draft keeps its own, ' + ' and '.join(
                      f'{new} {each} each way' for each, new in band)
                  + ' in a new one; set it under Tones & Bands')
    elif module in FIRED:
        shocks = stated['shocks']
        if shocks is None:
            leave('Shocks at full level', silent, 'The draft keeps its own; set it there')
        elif shocks['directions'] == 'in_all':
            leave('Shocks at full level', f'{shocks["count"]} in all, over every axis and direction',
                  'The draft keeps its own; set there how many of them this setup fires')
        else:
            count = int(shocks['count'])
            if module == 'mimo_shock':
                _put(sets, 'schedule.full_level_pulses', count)
            else:
                _put(sets, 'schedule.levels_db', list(RUN_UP_DB))
                _put(sets, 'schedule.pulses', [1] * (len(RUN_UP_DB) - 1) + [count])
                # the most a level may take counts those that do not pass too
                _put(sets, 'schedule.max_pulses_per_level', max(5, 2 * count))
            if shocks['directions'] == 'both':
                leave('Direction', f'{count} shocks each way',
                      'The test fires one way: run it again with the pulse the other way up')
    elif module == 'mimo_mixed':
        if stated['seconds']:
            _put(sets, 'full_level_duration_s', stated['seconds'])
        elif not any(each['path'] == 'full_level_duration_s' for each in sets):
            leave('Time at full level', silent, 'The draft keeps its own; set it there')
        leave('Levels before full and their times', silent, 'The draft keeps its own')
    elif module in ('sine', 'mimo_sine') and stated['sweep']:
        sweep = stated['sweep']
        count = sweep['sweeps']
        if not count:
            leave('Sweeps at full level', silent, 'The draft keeps its own; set it there')
        else:
            _put(sets, 'schedule.levels_db', list(RUN_UP_DB))
            if module == 'sine':
                _put(sets, 'schedule.holds',
                     [{'sweeps': 1}] * (len(RUN_UP_DB) - 1) + [{'sweeps': count}])
            else:
                _put(sets, 'schedule.per_level', {'sweeps': 1})
                _put(sets, 'schedule.full_level', {'sweeps': count})
                # the end of the run counts the sweeps on the way up too
                _put(sets, 'test.end', {'sweeps': len(RUN_UP_DB) - 1 + count})
        way = next((each['value'] for each in sets if each['path'] == 'test.direction'), None)
        if module == 'sine' and sweep['direction'] in ('both', way):
            _put(sets, 'test.path',
                 'up_down' if sweep['direction'] == 'both' else f'every_{way}')
        elif sweep['direction'] != 'both' and count != 1:
            leave('Direction', f'Sweep {sweep["direction"]} each time',
                  'The test turns back at each end, so every second sweep goes the other way')
        if held := stated.get('frequency_tolerance'):
            leave('Tolerance on frequency', frequency_said(held['percent'], held['hertz']),
                  'The test has no limit on its frequency. It moves once a control tick, and a tick '
                  f'of {1000.0 * held["longest_tick_s"]:.3g} ms or less holds this')
    elif stated['seconds'] and module not in PLAYED and not any(
            each['path'].startswith(('test.end', 'schedule.holds')) for each in sets):
        leave('Time on test', f'{stated["seconds"]:g} s',
              'The seed does not fill it here: set how the test ends')
    return left


def _issue_notes(issue: Mapping[str, Any]) -> list[str]:
    """What a seed says of the issue its object is of."""
    out = [(f'issued as "{issue["name"]}" from {issue["environment"]}, event {issue["event"]}, as '
            f'revision {issue["revision"]} by {issue["by"]}; the record of its derivation is '
            f'{issue["record"]}, SHA-256 {issue["record_sha256"]}')]
    if issue['latest'] != issue['revision']:
        out.append(f'superseded by revision {issue["latest"]}')
    out += [f'not as issued: {each[0].lower()}{each[1:]}' for each in issue['state']]
    if issue['inputs_changed']:
        out.append(f'inputs changed since issue: {"; ".join(issue["inputs_changed"])}')
    return out


def tones_of(objects: Mapping[str, Any], record: Any) -> str | None:
    """The sines of the specification a derivation issued
    (`DerivationRecord.sines_with`), by the name they have now; None when
    it has none, or when they are not in `objects` as they were made."""
    from ..core.environment import content_hash

    made = getattr(record, 'specification', None)
    found = [] if made is None else record.sines_with(made['name'])
    now = [record.aliases.get(each['name'], each['name']) for each in found]
    return now[0] if len(found) == 1 and now[0] in objects \
        and content_hash(objects[now[0]]) == found[0]['sha256'] else None


def tones_with(project: Any, name: str) -> str | None:
    """The sine specification a floor's tones are in, by the name it has
    now: for an issued one, the one its revision names
    (`Environment.issued_tones`); for any other, its own (`sines_of`). None
    for a floor with none, or whose own are gone or changed, which
    `tones_as_made` refuses."""
    try:
        return tones_as_made(project, name)
    except SeedRefused:
        return None


def tones_as_made(project: Any, name: str) -> str | None:
    """`tones_with`, refusing (`SeedRefused`) where a floor's own tones are
    gone or not as they were, so that nothing is read as if it had none."""
    issue = issue_of(project, name)
    if issue is None:
        return sines_of(project, name)
    return None if issue['tones'] is None else _as_made(project, name, [issue['tones']], {})


def sines_of(project: Any, name: str) -> str | None:
    """The sine specification that is a mixed specification's own, by the
    name it has now: the one the derivation that made the floor holds for it
    (`DerivationRecord.sines_with`), or, for a floor no derivation made, the
    one an object group holds beside it. None for a floor with none.

    Raises
    ------
    SeedRefused
        When its own are gone or not as they were made, or when what it was
        made from has different ones, so that no other is taken for them.
    """
    from ..core.derivation import DerivationRecord
    from ..core.environment import content_hash

    now = content_hash(project[name])
    for record in reversed([obj for obj in project.values() if isinstance(obj, DerivationRecord)]):
        was = next((then for then, called in record.aliases.items() if called == name), name)
        made = [entry['sha256'] for step in record.steps for entry in step['produced']
                if entry['name'] == was]
        if made and made[-1] == now:
            return _as_made(project, name, record.sines_with(was), record.aliases)
    return _tones_beside(project, name)


def _as_made(project: Any, name: str, sines: list[dict[str, str]],
             aliases: Mapping[str, str]) -> str | None:
    """The one sine specification of these entries, still as it was made."""
    from ..core.environment import content_hash

    if len(sines) > 1:
        raise SeedRefused(f'{name} was made from what has different sines ('
                          + ', '.join(each['name'] for each in sines) + '): name its sines')
    for each in sines:
        called = aliases.get(each['name'], each['name'])
        if called not in project:
            raise SeedRefused(f'the sines of {name}, {called}, are not in the project')
        if content_hash(project[called]) != each['sha256']:
            raise SeedRefused(f'the sines of {name}, {called}, changed since they were made')
        return called
    return None


def _tones_to_seed(project: Any, name: str, tones: str | None) -> tuple[str | None, list[str]]:
    """The sines a Mixed Mode seed reads, and what to say of them. An issued
    floor goes with those it was issued with and no others, as they were
    then; for any other floor, its own that were not named are said."""
    issue = issue_of(project, name)
    if issue is None:
        if tones is not None:
            return tones, []
        try:
            own = sines_of(project, name)
        except SeedRefused as error:
            return None, [f'this is the random alone: {error}']
        return None, [] if own is None else [(f'this is the random alone: its sines, {own}, '
                                              'were not named')]
    if issue['tones'] is None:
        if tones is not None:
            raise SeedRefused(f'{name} was issued with no tones, so {tones} do not go with it')
        return None, []
    own = _as_made(project, name, [issue['tones']], {})
    if tones not in (None, own):
        raise SeedRefused(f'{name} was issued with the tones {own}, and goes with no other')
    return own, []


def offers(project: Any, module: str) -> list[dict[str, Any]]:
    """What the open project offers `module` as seeds: each object of a
    kind the module takes, with its kind, what it would fill, the
    channels it could be read at, each once (a time history's records, in
    order), and, for Mixed Mode, the tones beside it. A matrix with cross
    terms is offered to MIMO Random alone, the one that controls them.
    One that `seed` would refuse however it is read has the reason, as
    `refused`; it is there so that a person who looks for it is told. What is
    issued is first, taken or not: it is what a person comes for. Its `issued` says which
    `revision` of which `specification` it is, `at` what time, what it is `superseded_by`, and
    the `label` a list to choose from has. One that came with a run has the run, as `of_run`."""
    from ..core.environment import nothing_changes

    if module not in FILLS:
        return []
    # whether an object rests on what was made again is asked of its content, channel by channel:
    # a recording of minutes is read whole for each hash, so each is read once for the listing
    with nothing_changes():
        return _offers(project, module)


def kept_by_runs(project: Any) -> dict[str, str]:
    """{object: the run} of each object that came in with a run's record, linked to it as a run
    folder's objects are: a specification among them is the run's own copy of what it ran to."""
    from ..core.run_record import RunRecord

    out = {}
    for group in project.object_groups:
        held = [name for name in group['members'] if name in project]
        runs = [project[name] for name in held if isinstance(project[name], RunRecord)]
        if len(runs) == 1:
            out.update(dict.fromkeys(held, str(runs[0].run_id or runs[0].title or runs[0].run_uid)))
    return out


def _offers(project: Any, module: str) -> list[dict[str, Any]]:
    from .. import project as project_module
    from ..core.environment import issued_revisions

    out = []
    for name, obj in project.items():
        if _spectrum_for_a_pulse(obj, module):
            out.append({'name': name, 'kind': type(obj).__name__, 'fills': FILLS[module],
                        'holds': project_module.describe(obj),
                        'channels': list(dict.fromkeys(map(str, obj.response_dof))),
                        'refused': f'{name}: {NO_PULSE}'})
            continue
        if not _offered(obj, module) or (module in ('random', 'mixed') and _crossed(obj)):
            continue
        channels = [str(d) for d in obj.response_dof]
        if module not in ('classical_shock', 'twr'):
            channels = list(dict.fromkeys(channels))
        entry: dict[str, Any] = {'name': name, 'kind': type(obj).__name__,
                                 'fills': FILLS[module],
                                 'holds': project_module.describe(obj),
                                 'channels': channels}
        if module in WITH_TONES:
            tones = tones_with(project, name)
            if tones:
                entry['tones'] = tones
        refused = _why_refused(project, name, module, channels, entry.get('tones'))
        if refused is not None:
            entry['refused'] = refused
        out.append(entry)
    issued = issued_revisions(project)
    for entry in out:
        if entry['name'] in issued:
            entry['issued'] = {key: issued[entry['name']][key] for key in (
                'specification', 'revision', 'at', 'superseded_by', 'label')}
    names, kept = issued_names(project), kept_by_runs(project)
    for entry in out:
        if entry['name'] in kept and 'issued' not in entry:
            entry['of_run'] = kept[entry['name']]
    # the revision in force before those it took the place of
    return sorted(out, key=lambda entry: (entry['name'] not in names, entry.get(
        'issued', {}).get('superseded_by') is not None))


#: the control units a waveform is tried in: the one of its own quantity
_TRIED_IN = ('g', 'm/s', 'm', 'N', 'V')


def _why_refused(project: Any, name: str, module: str, channels: list[str],
                 tones: str | None) -> str | None:
    """Why no reading of an object seeds a module: each channel, or each
    record of a time history, is tried until one is taken. None when one is."""
    dim = str(project[name].ordinate_dim[0])
    units = next((each for each in _TRIED_IN if dimension_of(each) == dim), None)
    ways: list[tuple[str | None, int]] = [(None, 0)]
    if module in ('classical_shock', 'twr'):
        ways = [(None, k) for k in range(len(channels))]
    elif module in ('random', 'sine', 'srs', 'mixed') and len(channels) > 1:
        ways += [(channel, 0) for channel in channels]
    first = None
    for channel, record in ways:
        try:
            _seed(project, name, module, channel, record, units, tones, look=True)
        except SeedRefused as error:
            first = first or str(error)
        else:
            return None
    return first


def _put(sets: list[dict[str, Any]], path: str, value: Any) -> None:
    sets.append({'path': path, 'value': value})


def _guard(protective: list[dict[str, Any]], path: str, value: Any, words: str) -> None:
    protective.append({'path': path, 'value': value, 'words': words})


#: what each setting a seed fills is called on the module's screen, and its unit
LABELS = {
    'breakpoints': ('Breakpoints', ''), 'rows': ('Profile', ''), 'target': ('Target', ''),
    'reference': ('Reference', ''), 'parts': ('Parts', ''), 'alarm_db': ('Alarm band', 'dB'),
    'abort_db': ('Abort band', 'dB'), 'kind': ('Test', ''), 'band_hz': ('Band', 'Hz'),
    'rate': ('Sweep rate', ''), 'start_hz': ('Starts at', 'Hz'), 'direction': ('Direction', ''),
    'freq_hz': ('Frequency', 'Hz'), 'end': ('Ends after', ''),
    'f_lo_hz': ('Lowest frequency', 'Hz'), 'f_hi_hz': ('Highest frequency', 'Hz'), 'q': ('Q', ''),
    'per_octave': ('Lines per octave', ''), 'per_band': ('Bands of single lines', ''),
    'shape': ('Shape', ''), 'amplitude_g': ('Peak', 'g'), 'duration_ms': ('Duration', 'ms'),
    'polarity': ('Polarity', ''), 'rise_frac': ('Rise, share of the pulse', ''),
    'fall_frac': ('Fall, share of the pulse', ''), 'fs_hz': ('Sample rate', 'Hz'),
    'n_pts': ('Frame', 'points'), 'exclusion_hz': ('Kept clear about a tone', 'Hz'),
    'column': ('Reference column', ''), 'mode': ('Timing between the controls', ''),
    'composite': ('Control channels combine by', ''),
    'phase': ('Phase', 'degrees'), 'phase_specified': ('Phase is specified', ''),
    'drive': ('Drive file', ''), 'title': ('Title', ''),
    'document': ('Specification document', ''),
    'bands_per_octave': ('Bands per octave', ''), 'levels_db': ('Levels', 'dB'),
    'pulses': ('Shocks at each level', ''),
    'max_pulses_per_level': ('Most shocks at a level', ''),
    'full_level_s': ('Time at full level', 's'), 'full_level_pulses': ('Shocks at full level', ''),
    'full_level_duration_s': ('Time at full level', 's'), 'law': ('Control law', ''),
    'nfft': ('Identification block', 'points'),
    'path': ('Path', ''), 'holds': ('At each level', ''),
    'per_level': ('Each level before full', ''), 'full_level': ('At full level', '')}
#: and of a waveform's own band and rate, by the whole path: TWR has two bands
_TWR_LABELS = {'acquisition.fs_hz': ('Sample rate', 'Hz'),
               'correction.band_hz': ('Correction band', ''),
               'identification.band_hz': ('Identification band', ''),
               'identification.duration_s': ('Identification lasts', 's'),
               'identification.nfft': ('Identification block', 'samples'),
               'prep.highpass_hz': ('High-pass filter', 'Hz')}
#: the unit of a sine row's level, by its quantity on the wire
_LEVEL_UNITS = {'accel_g': 'g', 'velocity_ips': 'in/s', 'disp_pp_in': 'in peak to peak'}


def _with_unit(value: Any, unit: str) -> str:
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, (int, float)):
        return f'{value:.4g} {unit}'.rstrip()
    return str(value).replace('_', ' ').capitalize()


def _band_said(band: Any) -> str:
    if isinstance(band, (list, tuple)) and len(band) == 2:
        return f'{band[0]:.4g} dB below, {band[1]:.4g} dB above'
    return _with_unit(band, 'dB')


def _row_said(row: Mapping[str, Any]) -> str:
    """A breakpoint of a profile: its frequency, its level and a band of its own."""
    level = (f'{row["psd_g2_hz"]:.4g} g²/Hz' if 'psd_g2_hz' in row else
             _with_unit(row['value'], _LEVEL_UNITS.get(row['quantity'], '')))
    own = ''.join(f'; {LABELS[key][0].lower()} {_band_said(row[key])}'
                  for key in ('alarm_db', 'abort_db') if row.get(key) is not None)
    return f'{row["freq_hz"]:.4g} Hz: {level}{own}'


def _ends_said(end: Mapping[str, Any]) -> str:
    return ', '.join(f'{_with_unit(value, "s")}' if key == 'seconds' else
                     f'{value:g} {key if value != 1 else key.removesuffix("s")}'
                     for key, value in end.items())


def _run_said(schedule: Mapping[str, Any]) -> str:
    """Where a part of a Mixed Mode test plays and for how long, by either module's schedule."""
    if schedule['kind'] == 'fixed':
        held = schedule.get('end') or {'seconds': schedule.get('for_s')}
        said = f'at {hertz(schedule.get("freq_hz", schedule.get("hz")))}'
        if 'hz' in schedule and schedule.get('for_s') is None:
            said += ', for the whole test'
    else:
        rate = schedule['rate']
        held = schedule.get('end') or {}
        if 'lo_hz' in schedule:
            rate = {'oct_per_min' if schedule['law'] == 'log_oct_per_min' else 'hz_per_s': rate}
        band = schedule.get('band_hz') or (schedule['lo_hz'], schedule['hi_hz'])
        down = ' downward' if schedule['direction'] == 'down' else ''
        said = f'{hertz(*band)}{down} at {value_said("rate", rate)[0]}'
        if 'lo_hz' in schedule:
            said += ', for the whole test'
    held = {key: value for key, value in held.items() if value is not None}
    if not held and ('freq_hz' in schedule or 'band_hz' in schedule):
        # a Mixed Mode part with no end of its own
        return f'{said}, for the whole test'
    return f'{said}, for {_ends_said(held)}' if held else said


def _bands_said(part: Mapping[str, Any]) -> list[str]:
    """The bands of a part, with a pair for each control where they differ."""
    out = []
    for key in ('alarm_db', 'abort_db'):
        band = part.get(key)
        if band is not None:
            bands = band if isinstance(band[0], (list, tuple)) else [band]
            out.append(f'{LABELS[key][0].lower()} ' + '; '.join(map(_band_said, bands)))
    return out


def _part_said(part: Mapping[str, Any], phase: str) -> str:
    """A tone or a narrowband of a Mixed Mode test in one line. `phase` is where a tone's phase
    between the controls came from."""
    body = part.get('body', part)
    if body['kind'] == 'tone':
        levels = body.get('amplitude')
        if isinstance(levels, list):
            said = (f'{", ".join(digits(each["g_pk"]) for each in levels)} g at controls 1 to '
                    f'{len(levels)},')
        else:
            said = f'{digits(body["amplitude_g"] if levels is None else levels["g_pk"])} g'
            said += '' if levels is None else ' at each control,'
        if body['schedule']['kind'] != 'fixed' and not said.endswith(','):
            said += ','
        lines = [f'{said} {_run_said(body["schedule"])}', *_bands_said(body)]
        if 'phase_deg' in body:
            angles = [digits(each) for each in body['phase_deg']]
            lines.append(f'phase {angles[0]} degrees at each, {phase}' if len(set(angles)) == 1
                         else f'phase {", ".join(angles)} degrees, {phase}')
    else:
        stated = body.get('statement', body)
        width = body.get('width') or {'hz': body.get('width_hz'), 'share': body.get('width_share')}
        lines = [f'{digits(stated["level_g2_hz"])} g²/Hz {_run_said(body["schedule"])}, ' + (
            f'{hertz(width["hz"])} wide' if width.get('hz') is not None else
            f'{digits(100.0 * width["share"])} % of its center wide'), *_bands_said(body)]
        if 'coherence' in stated:
            lines.append(f'coherence {digits(stated["coherence"])} between the controls')
    return f'{part.get("name") or part["id"]}: {"; ".join(lines)}'


def _parts_shown(parts: Any, told: Mapping[str, str | None]) -> list[tuple[str, list[str]]]:
    """The parts of a Mixed Mode test as entries: the floor with its points beneath it, then its
    tones and its narrowbands, a line each."""
    out: dict[str, list[str]] = {}
    for part in parts:
        body = part.get('body', part)
        if body['kind'] == 'floor':
            # its bands are entries of their own: under the points they would be counted among them
            out['Floor'] = [_row_said(row) for row in body.get('breakpoints') or ()
                            ] or ['The reference']
            for key in ('alarm_db', 'abort_db'):
                if body.get(key) is not None:
                    out[f'Floor {LABELS[key][0].lower()}'] = [
                        each.split(' ', 2)[2] for each in _bands_said({key: body[key]})]
            continue
        name = part.get('name')
        if name in told:
            phase = f'measured in {told[name]}' if told[name] else 'assumed'
        else:
            phase = 'as specified' if any(body.get('phase_deg') or ()) else (
                'not in the specification')
        out.setdefault('Tones' if body['kind'] == 'tone' else 'Narrowbands', []).append(
            _part_said(part, phase))
    return list(out.items())


def value_said(key: str, value: Any) -> list[str]:
    """A value a seed fills, for a person: a line, or one for each item of a list, its numbers at
    display precision with their units. `key` is the last member of its path."""
    unit = LABELS.get(key, ('', ''))[1]
    if value is None:
        return ['Not used']
    if key in ('alarm_db', 'abort_db'):
        return [_band_said(value)]
    if key == 'band_hz':
        return [f'{low_to_high(value[0], value[1]):.4g} Hz']
    if key == 'rate':
        return [f'{value["oct_per_min"]:.4g} octaves a minute' if 'oct_per_min' in value else
                f'{value["hz_per_s"]:.4g} Hz a second']
    if key in ('end', 'per_level', 'full_level'):
        return [_ends_said({each: held for each, held in value.items() if held is not None})]
    if key == 'holds':
        return [', '.join(_ends_said(held) for held in value)]
    if key == 'path':
        return [{'up_down': 'Up and down', 'every_up': 'Every sweep up',
                 'every_down': 'Every sweep down'}[value]]
    if key in ('levels_db', 'pulses'):
        return [f'{", ".join(f"{each:g}" for each in value)} {unit}'.rstrip()]
    if key == 'law':
        return [f'{value["id"].capitalize()}, its options as the module sets them']
    if key in ('title', 'column', 'document'):
        return [str(value)]
    if key == 'composite':
        # the words of the test's own setup
        return [{'weighted_avg': 'Weighted average', 'min': 'Lowest channel', 'max': 'Highest channel'}[value]]
    if key in ('breakpoints', 'rows'):
        return [_row_said(row) for row in value]
    if key == 'parts':
        return [line for _label, lines in _parts_shown(value, {}) for line in lines]
    if key == 'target' and 'points' in value:
        return [f'{f:.4g} Hz: {level:.4g} g' for f, level in value['points']]
    if key == 'phase':
        return [f'{row["freq_hz"]:.4g} Hz: {row["phase_deg"]:.4g} degrees' for row in value]
    if key == 'reference' and value.get('freqs_hz'):
        lines = value['freqs_hz']
        return [(f'{count_of(len(lines), "line")} from {low_to_high(lines[0], lines[-1]):.4g} Hz '
                 f'over '
                 f'{value["n"]} '
                 'channels, with their cross terms')]
    return [_with_unit(value, unit)]


def shown(part: Mapping[str, Any], project: Any = None) -> list[dict[str, Any]]:
    """What `seed` fills, for a person to read, in the order of its `sets` and `imports`: `path`,
    the `label` the setting goes by, and `lines`, its value in words. One that holds several things
    has an entry for each: a Mixed Mode test's floor, tones and narrowbands, and a target for each
    control. A control goes by its DOF where the seed names it. `project` is what the seed was read
    from, whose tones say where their phases are from."""
    out, name, controls = [], part['origin']['object'], part.get('controls') or []
    also = part['origin'].get('also')

    def control(k: int) -> str:
        return controls[k] if k < len(controls) else f'control {k + 1}'

    filled = {each['path']: each['value'] for each in part['sets']}
    run_up = ''
    if 'sweeps' in (filled.get('schedule.full_level') or {}) and 'schedule.levels_db' in filled:
        before = len(filled['schedule.levels_db']) - 1
        run_up = (f'{filled["schedule.per_level"]["sweeps"]} at each of the {before} levels before '
                  f'full, then {filled["schedule.full_level"]["sweeps"]} at full level')
    for each in part['sets']:
        keys = each['path'].split('.')
        label = LABELS.get(keys[-1], (keys[-1].replace('_', ' ').capitalize(), ''))[0]
        if keys[:2] == ['channels', 'controls']:
            label = f'{label}, {control(int(keys[2]))}'
        held = each['value']
        if part['module'] == 'twr' and each['path'] in _TWR_LABELS:
            label, unit = _TWR_LABELS[each['path']]
            out.append({'path': each['path'], 'label': label, 'lines': (
                ['The waveform\'s own'] if held is None and keys[-1] == 'fs_hz' else
                [f'{held:g} {unit}'] if unit and held is not None else value_said(keys[-1], held))})
            continue
        if keys == ['reference', 'columns']:
            out.append({'path': each['path'], 'label': 'What feeds each control', 'lines': [
                f'Column {column["column"]} feeds channel {column["channel"]}' for column in held]})
            continue
        if each['path'] == 'test.end' and run_up:
            out.append({'path': each['path'], 'label': label, 'lines': [
                f'{value_said("end", held)[0]}: {run_up}']})
            continue
        if keys == ['parts']:
            told = phases_told(project[also[0]['object']]) if also and project is not None else {}
            out += [{'path': each['path'], 'label': label, 'lines': lines}
                    for label, lines in _parts_shown(held, told)]
            continue
        if keys == ['target'] and 'controls' in held:
            out += [{'path': each['path'], 'label': f'{label}, {control(k)}',
                     'lines': value_said('target', own['target'])}
                    for k, own in enumerate(held['controls'])]
            continue
        out.append({'path': each['path'], 'label': label,
                    'lines': value_said(keys[-1], each['value'])})
    return out + [{'path': each['set'], 'label': LABELS[each['set'].split('.')[0]][0],
                   'lines': [f'{each["params"].get("name", name)}, ' + (
                       'written to a file on this computer when the seed is taken'
                       if each.get('service') == 'analysis' else 'stored by the control service')]}
                  for each in part['imports']]


def _unheld(found: Mapping[str, Any], findings: list[dict[str, Any]]) -> list[str]:
    """Say, as findings, which of a specification's limits the test does not hold and the seed
    left out; the notes that say the same."""
    return [_open(findings, 'limit_not_held', each['dofs'], each['said'], **each['facts'])
            for each in found['not_held']]


def _sides(band: Any) -> list[Any]:
    """The bands of a value: itself, or one for each control."""
    return list(band) if isinstance(band[0], (list, tuple)) else [band]


def _no_warning(sets: list[dict[str, Any]], protective: list[dict[str, Any]],
                controls: list[str]) -> dict[tuple[str, bool], list[str]]:
    """Where a seed's alarm is no narrower than its abort: the bands in words, and whether the
    alarm is the wider, with the places that have them ('' for the whole test)."""
    from ..core.ranges import hertz

    filled = {each['path']: each['value'] for each in sets}
    typed = {each['path']: each['value'] for each in protective}
    out: dict[tuple[str, bool], list[str]] = {}

    def look(place: str, alarm: Any, abort: Any) -> None:
        if alarm is None or abort is None:
            return
        for below, above in zip(_sides(alarm), _sides(abort), strict=False):
            at = [k for k in (0, 1) if 0.0 < above[k] <= below[k] + sc.DB_TOLERANCE]
            if at:
                said = ' and '.join(f'{digits(above[k])} dB {("below", "above")[k]}' for k in at)
                wider = any(below[k] > above[k] + sc.DB_TOLERANCE for k in at)
                places = out.setdefault((said, wider), [])
                if place not in places:
                    places.append(place)

    def rows(place: str, path: str, held: Any, alarm: Any, abort: Any) -> None:
        for k, row in enumerate(held or ()):
            own = typed.get(f'{path}.{k}.abort_db', row.get('abort_db'))
            if own is not None or row.get('alarm_db') is not None:
                look(f'{place}{", " if place else ""}the row at {hertz(row["freq_hz"])}',
                     row.get('alarm_db') or alarm, own or abort)

    for path, value in filled.items():
        keys = path.split('.')
        base = path[:-len(keys[-1])]
        place = (controls[int(keys[2])] if keys[:2] == ['channels', 'controls']
                 and int(keys[2]) < len(controls) else '')
        if keys[-1] == 'alarm_db':
            look(place, value, typed.get(f'{base}abort_db'))
        elif keys[-1] in ('rows', 'breakpoints'):
            rows(place, path, value, filled.get(f'{base}alarm_db'), typed.get(f'{base}abort_db'))
        elif path == 'parts':
            for k, part in enumerate(value):
                body, at = part.get('body', part), f'parts.{k}{".body" if "body" in part else ""}'
                name, abort = part.get('name') or 'the floor', typed.get(f'{at}.abort_db')
                look(name, body.get('alarm_db'), abort)
                rows(name, f'{at}.breakpoints', body.get('breakpoints'), body.get('alarm_db'),
                     abort)
    return out


def _say_no_warning(sets: list[dict[str, Any]], protective: list[dict[str, Any]],
                    controls: list[str], dofs: list[str], findings: list[dict[str, Any]]
                    ) -> list[str]:
    """Say, as findings, where an alarm cannot come before its abort; the notes that say it."""
    notes = []
    for (bands, wider), places in _no_warning(sets, protective, controls).items():
        where = f' for {", ".join(places)}' if any(places) else ''
        states = (f'an alarm wider than its abort{where}: the abort is {bands}' if wider else
                  f'one band for the alarm and the abort{where}: {bands}')
        notes.append(_open(findings, 'alarm_at_abort', controls or dofs, (
            f'The specification states {states}. The alarm cannot come before the abort, and '
            'the seed makes none up: type a narrower Alarm band in the setup to be warned first.'),
            bands=bands, places=places))
    return notes


def _at_noise(obj: Any, findings: list[dict[str, Any]]) -> list[str]:
    """Say, as a finding, that a reference has lines no several-shaker random test holds."""
    from ..core.reference_range import under_the_range

    found = under_the_range(obj)
    findings += [each.as_dict() for each in found]
    return [each.describe() for each in found]


def _record_at(obj: Any, channel: str | None, record: int, said: list[str] | None) -> int:
    """The record of a time history a test of one waveform reads: the one numbered, or the one
    at the channel named. What to say where the others differ is added to `said`; with None they
    are not compared, which reads every record."""
    import numpy as np

    if not 0 <= record < obj.num_records:
        raise sc.ConversionRefused(f'it has no record {record + 1}')
    dofs = [str(dof) for dof in obj.response_dof]
    if channel is not None:
        at = [k for k, dof in enumerate(dofs) if dof == channel]
        if not at:
            raise sc.ConversionRefused(f'it asks for nothing at {channel}; its channels are '
                                       f'{", ".join(dict.fromkeys(dofs))}')
        if record not in at:
            if record or len(at) > 1:
                raise sc.ConversionRefused(
                    f'record {record + 1} is at {dofs[record]}, not {channel}, which is record '
                    f'{" and ".join(str(k + 1) for k in at)}: name one of the two')
            record = at[0]
        return record
    if said is None:
        return record
    values = np.asarray(obj.ordinate)
    if any(not np.array_equal(values[k], values[record]) for k in range(obj.num_records)):
        said.append(f'read at {dofs[record]}, record {record + 1} of {obj.num_records}, which '
                    'are not alike')
    return record


def _every_control(channel: str | None) -> None:
    """Refuse a channel named for a test that is filled at every control."""
    if channel is not None:
        raise sc.ConversionRefused(f'this test is filled at every channel it has, in their order, '
                                   f'and not at {channel} alone: name no channel')


def _random(obj: Any, channel: str | None, sets, protective, findings) -> list[str]:
    profile = sc.random_profile(obj, channel)
    rows = copy.deepcopy(profile['breakpoints'])
    for k, row in enumerate(rows):
        own = row.pop('abort_db', None)
        if own is not None:
            _guard(protective, f'profile.breakpoints.{k}.abort_db', own,
                   f'The abort band of the row at {row["freq_hz"]:g} Hz, dB below and above')
    _put(sets, 'profile.breakpoints', rows)
    if profile['alarm_db'] is not None:
        _put(sets, 'profile.alarm_db', profile['alarm_db'])
    if profile['abort_db'] is not None:
        _guard(protective, 'profile.abort_db', profile['abort_db'],
               'The abort band, dB below and above the profile')
    return [*profile['notes'], *_unheld(profile, findings)]


def _control_of_axis(project: Any, name: str, sets) -> list[str]:
    """The control that goes with the way an axis of a component was taken: how the control channels
    combine, where they do; in words, with what a person still has to see to."""
    from ..core.component_configuration import COMPOSITES, ways_of
    from ..core.single_axis import WAYS

    ways = ways_of(project, name)
    if not ways:
        return []
    said = '; '.join(dict.fromkeys(WAYS[each].control for each in ways))
    modes = {COMPOSITES.get(each) for each in ways}
    if len(modes) > 1:
        return [(f'its records were taken along the axis in ways that go with different controls ({said}): '
                 'choose how the control channels combine')]
    (mode,) = modes
    if mode is None:
        return [f'its axis goes with {said}: name that channel alone as the control']
    _put(sets, 'control.composite', mode)
    return [f'its axis goes with {said}: name those channels as the controls, each of one weight']


def _sine(obj: Any, channel: str | None, sets, protective, findings) -> list[str]:
    profile = sc.sine_profile(obj, channel)
    rows = sc.motion_rows(profile['rows'])
    for k, row in enumerate(rows):
        own = row.pop('abort_db', None)
        if own is not None:
            _guard(protective, f'profile.rows.{k}.abort_db', own,
                   f'The abort band of the row at {row["freq_hz"]:g} Hz, dB below and above')
    _put(sets, 'profile.rows', rows)
    if profile['alarm_db'] is not None:
        _put(sets, 'profile.alarm_db', profile['alarm_db'])
    if profile['abort_db'] is not None:
        _guard(protective, 'profile.abort_db', profile['abort_db'],
               'The abort band, dB below and above the profile')
    _test(profile['test'], sets, 'sine')
    return [*profile['notes'], *_dwells(profile['test']), *_unheld(profile, findings)]


def _dwells(test: Mapping[str, Any]) -> list[str]:
    """Where a dwell's time at full level came from, which may not be the event's."""
    if test['kind'] != 'dwell':
        return []
    return [f'The time at full level, {test["end"]["seconds"]:g} s, is how long the specified tone lasts.']


def _test(test: Mapping[str, Any], sets, module: str = 'mimo_sine') -> None:
    """A Sine test's members, one by one: the draft keeps how its run ends, which a
    specification's one pass at full level does not say, but for a dwell, whose time it states."""
    for key in ('kind', 'band_hz', 'rate', 'start_hz', 'direction', 'freq_hz'):
        if key in test:
            _put(sets, f'test.{key}', test[key])
    if test['kind'] == 'dwell':
        # its time is at full level, and a level of a dwell is held for seconds and not for sweeps
        full = test['end']['seconds']
        _put(sets, 'schedule.levels_db', list(RUN_UP_DB))
        if module == 'sine':
            _put(sets, 'schedule.holds',
                 [{'seconds': PER_LEVEL_S}] * (len(RUN_UP_DB) - 1) + [{'seconds': full}])
            return
        _put(sets, 'schedule.per_level', {'seconds': PER_LEVEL_S})
        _put(sets, 'schedule.full_level', {'seconds': full})
        _put(sets, 'test.end', {'seconds': (len(RUN_UP_DB) - 1) * PER_LEVEL_S + full})


def _open(findings: list[dict[str, Any]], kind: str, dofs: list[str], effect: str, **facts: Any
          ) -> str:
    """Say what a specification leaves open and the seed wrote in its place,
    as a finding with the `facts` it says; the note that says the same."""
    from ..core.specify_findings import SpecifyFinding

    found = SpecifyFinding.of(kind, channel_name=', '.join(dofs), effect=effect, facts=facts)
    findings.append(found.as_dict())
    return found.describe()


def _in_order(dofs: list[str]) -> str:
    return (f'the test\'s {count_of(len(dofs), "control")}, in the order of the channel table: '
            f'{", ".join(dofs)}')


def _mimo_twr(obj: Any, units: str, sets, imports, look: bool = False,
              order: list[str] | None = None, station: Mapping[str, Any] | None = None
              ) -> tuple[list[str], list[str]]:
    ref = sc.mimo_twr_reference(obj, units, write=not look, order=order)
    dofs = ref['channels']
    _put(sets, 'fs_hz', ref['fs_hz'])
    if station is not None:
        # each column with the channel it feeds, the whole list at once: the draft lists the columns
        # in the stored set's order, so one put by its place would land on another control
        at = {each['control']: each['channel'] for each in station['controls']}
        _put(sets, 'reference.columns', [
            {'column': dof, 'channel': None if at[dof] is None else str(at[dof])} for dof in dofs])
    imports.append({'method': 'mimo_twr.reference.import', 'set': 'reference.sha256',
                    'params': {'path': ref['folder']}})
    return dofs, [
        _in_order(dofs),
        (f'{count_of(ref["samples"], "sample")} a channel at {ref["fs_hz"]:g} Hz, converted '
         f'exactly to '
         f'{units} from the SI the specification is kept in'),
        ('a waveform has no tolerance band and no abort line: the draft\'s gates, limits and '
         'conditioning stay as they are')]


#: TWR's own first draft and rules (`twr/config.rs`), which a seed's setup has to stand by: the
#: rates it runs at, Hz, the identification's seconds and its least and longest block, its drift high-pass, Hz, and
#: the error a play is judged by, percent
TWR_RATES, TWR_IDENTIFIES_S, TWR_BLOCKS = (1000.0, 204_800.0), 4.0, (2048, 16384)
TWR_DRIFT_HZ, TWR_GATE_PCT = 5.0, 10.0
#: the share of a waveform's energy left out at each end of the band it is corrected in, and the
#: margin past those ends: this project's own. Both ends together leave an error of 3.2 % at most
TWR_LEFT_OUT, TWR_PAST = 5e-4, 1.1
#: the highest frequency corrected, as a share of the rate; the service takes one under half
TWR_HIGHEST = 0.49


def _twr_rate(rate: float) -> float | None:
    """The rate TWR is to run a waveform at: None for the waveform's own, and the first whole
    multiple it takes for a slower one, which it resamples upward."""
    low, high = TWR_RATES
    if rate > high:
        raise sc.ConversionRefused(
            f'it is sampled at {hertz(rate)}, and TWR runs at {hertz(high)} at most. Make the '
            'reference again at a lower controller\'s sample rate, in Replication Reference')
    return None if rate >= low else rate * math.ceil(low / rate)


def _twr_bands(obj: Any, record: int, rate: float, drifts: bool, sets, findings) -> list[str]:
    """The band a waveform is identified and corrected in, from where its own energy is, with the
    identification's block and the rate to go with it: set together, so that no one of them is
    outside another. `rate` is the waveform's own and `drifts` whether the draft's own high-pass is
    left as it stands: the band then starts no lower than TWR's usual one, and the filter itself
    is never set here, since it would change the waveform that was issued."""
    runs_at = _twr_rate(rate)
    fs = runs_at or rate
    x = np.real(np.asarray(obj.ordinate[record], dtype=float))
    power = np.abs(np.fft.rfft(x - x.mean())) ** 2
    lines = np.fft.rfftfreq(len(x), 1.0 / rate)
    total = float(power.sum())
    if not total > 0.0:
        raise sc.ConversionRefused('its waveform holds nothing but zeros')
    held = np.cumsum(power) / total
    low = float(lines[np.searchsorted(held, TWR_LEFT_OUT)]) / TWR_PAST
    high = float(lines[min(np.searchsorted(held, 1.0 - TWR_LEFT_OUT), len(lines) - 1)]) * TWR_PAST

    def rounded(value: float, way: Any) -> float:
        size = 10.0 ** (math.floor(math.log10(value)) - 1)
        return float(f'{way(value / size) * size:.6g}')

    top = float(f'{math.floor(TWR_HIGHEST * rate * 10.0) / 10.0:.6g}')
    low = rounded(max(low, float(lines[1])), math.floor)
    if drifts:
        low = max(low, TWR_DRIFT_HZ)
    band = [low, min(rounded(high, math.ceil), top)]
    if not band[1] > band[0]:
        raise sc.ConversionRefused(
            f'its waveform is under the {hertz(TWR_DRIFT_HZ)} high-pass TWR takes drift out with, '
            'so there is nothing to correct')
    # enough lines under the lowest frequency to measure it, and blocks enough to average
    most = min(TWR_BLOCKS[1], 2 ** int(math.log2(TWR_IDENTIFIES_S * fs / 4.0)))
    block = min(max(TWR_BLOCKS[0], 2 ** math.ceil(math.log2(2.0 * fs / band[0]))), most)
    for path, value in (('acquisition.fs_hz', runs_at), ('identification.band_hz', band),
                        ('identification.duration_s', TWR_IDENTIFIES_S),
                        ('identification.nfft', block), ('correction.band_hz', band)):
        _put(sets, path, value)
    inside = (lines >= band[0]) & (lines <= band[1])
    left = max(0.0, 1.0 - float(power[inside].sum()) / total)
    error = 100.0 * math.sqrt(left)
    notes = [(f'the drive is identified and corrected from {band[0]:g} to {band[1]:g} Hz, where '
              f'{100.0 * (1.0 - left):.4g} % of the waveform\'s energy is')]
    if runs_at is not None:
        notes.append(f'it runs at {hertz(runs_at)}, {round(runs_at / rate)} times the waveform\'s '
                     f'own rate, since TWR runs at {hertz(TWR_RATES[0])} or more')
    if drifts:
        notes.append(f'TWR\'s own drift high-pass, {hertz(TWR_DRIFT_HZ)} unless the draft has '
                     'another or none, is applied to this waveform: the setup says under Reference '
                     'what it changes, and clearing it there plays the waveform without it')
    if error > TWR_GATE_PCT:
        notes.append(_open(findings, 'waveform_outside_band', [str(obj.response_dof[record])], (
            f'{100.0 * left:.3g} % of the waveform\'s energy is outside {band[0]:g} to '
            f'{band[1]:g} Hz, the widest band TWR corrects at {hertz(rate)}. That is an error of '
            f'{error:.3g} % no play can take out, and the draft\'s gate is {TWR_GATE_PCT:g} %. Make '
            'the reference again with a high-pass at '
            f'{band[0]:g} Hz and a low-pass under {band[1]:g} Hz, in Replication Reference.'),
            error_pct=float(f'{error:.3g}'), gate_pct=TWR_GATE_PCT, band_hz=band))
    return notes


def _playback(obj: Any, name: str, imports) -> list[str]:
    found = sc.playback_drives(obj, name)
    # the analysis service writes the drive file, once the draft takes the seed
    imports.append({'service': 'analysis', 'method': 'drive.convert', 'set': 'drive',
                    'params': found['params']})
    notes = [(f'{count_of(len(found["drives"]), "drive")} in order, {", ".join(found["drives"])}: '
              f'{count_of(found["samples"], "sample")} each at {found["fs_hz"]:g} Hz, in volts as '
              f'they are'),
             ('the drives are played as they are, with nothing controlled to: the output each '
              'goes to, the level and the ceiling in volts are yours to give'),
             'a drive has no tolerance band and no abort line']
    if not found['at_rest']:
        notes.append('a drive\'s ends are not at rest, and the control service refuses it until '
                     'they are fixed')
    return notes


#: the control law MIMO Shock opens a target given as a response spectrum with
SPECTRUM_LAW = 'shape'


def _mimo_shock(obj: Any, sets, findings, order: list[str] | None = None
                ) -> tuple[list[str], list[str]]:
    from ..core.shock_environment import timing_open
    from . import shock_record

    found = sc.mimo_shock_target(obj, order)
    dofs = found['channels']
    _put(sets, 'target', found['target'])
    _put(sets, 'timing.mode', 'free')
    _put(sets, 'control.law', {'id': SPECTRUM_LAW})
    notes = [_in_order(dofs), *found['notes'], *_unheld(found, findings),
             ('each control is judged after its own best-fit delay is removed, and every '
              'polarity is positive'),
             (f'the control law is set to "{SPECTRUM_LAW}", the module\'s own for a response '
              'spectrum')]
    bands = {'bands_per_octave': 3, **found['target']['bands']}
    rate, _enough = shock_record.rate_for(bands)
    if rate is not None and rate != shock_record.DEFAULT_RATE:
        _put(sets, 'acquisition.fs_hz', rate)
        notes.append(f'the sample rate is set to {rate:g} Hz: at a higher one the module\'s longest '
                     f'record, {shock_record.LONGEST_RECORD} samples, does not hold the pulse')
    usual = shock_record.usual_half_cycles(float(bands['bands_per_octave']))
    if rate is not None and (took := shock_record.half_cycles(bands, rate)) < usual:
        notes.append(f'the target pulses are made of wavelets of {took} half cycles and not the '
                     f'{usual} usual for this band spacing: with {usual} they would run past the '
                     'module\'s longest record at this rate')
    for each in (*timing_open(obj), *shock_record.too_long(obj)):
        findings.append(each.as_dict())
        notes.append(each.describe())
    if found['abort_db']:
        said = '; '.join(f'-{low:g}/+{high:g} dB at {dof}'
                         for dof, (low, high) in found['abort_db'].items())
        notes.append(_open(findings, 'limit_not_held', list(found['abort_db']), (
            f'The specification\'s abort band ({said}) is a band on the spectrum. MIMO Shock '
            'aborts on a margin over the target waveform\'s peak, which is not the same number: '
            'the draft keeps its own margin, and you check it.'), abort_db=found['abort_db']))
    return dofs, notes


def _phases_measured(told: Mapping[str, str | None], names: list[str]) -> list[str]:
    """Which of the tones' phases between the controls were measured, and in what records."""
    known = [f'{name}, measured in {told[name]}' for name in names if told.get(name)]
    said = (f'The phase between the controls is the records\' own for {"; ".join(known)}. The seed '
            'writes it at each control.')
    return [said] if known else []


def _phases_assumed(told: Mapping[str, str | None], names: list[str]) -> str:
    """What to add where the derivation says that it assumed some of these."""
    assumed = [name for name in names if name in told]
    return '' if not assumed else (
        f' For {", ".join(assumed)} the derivation assumed it: its records gave no phase between '
        'these controls, or disagreed on it.')


def _mimo_sine(obj: Any, sets, protective, findings, order: list[str] | None = None
               ) -> tuple[list[str], list[str]]:
    found = sc.mimo_sine_references(obj, order)
    dofs = found['channels']
    for k, control in enumerate(found['controls']):
        at, words = f'channels.controls.{k}', f'control {k + 1} ({dofs[k]})'
        rows = sc.motion_rows(control['rows'])
        for i, row in enumerate(rows):
            own = row.pop('abort_db', None)
            if own is not None:
                _guard(protective, f'{at}.profile.rows.{i}.abort_db', own,
                       f'The abort band of {words} from {row["freq_hz"]:g} Hz, dB below and above')
        _put(sets, f'{at}.profile.rows', rows)
        if control['alarm_db'] is not None:
            _put(sets, f'{at}.profile.alarm_db', control['alarm_db'])
        if control['abort_db'] is not None:
            _guard(protective, f'{at}.profile.abort_db', control['abort_db'],
                   f'The abort band of {words}, dB below and above')
        _put(sets, f'{at}.phase', control['phase'])
    _put(sets, 'phase_specified', True)
    _test(found['test'], sets)
    notes = [_in_order(dofs), *found['notes'], *_dwells(found['test']), *_unheld(found, findings)]
    told, name = phases_told(obj), obj.tones[0].name
    notes += _phases_measured(told, [name])
    if found['in_phase'] and not told.get(name):
        notes.append(_open(findings, 'phase_open', dofs, (
            'The specification states no phase between the channels: it asks for the tone in '
            'phase at every one. The seed writes 0 degrees at each control.'
            + _phases_assumed(told, [name]))))
    return dofs, notes


def _srs(obj: Any, channel: str | None, sets, protective, findings) -> list[str]:
    from ..core.shock_environment import timing_open

    target = sc.srs_target(obj, channel, corners=True, tightest=True)
    _put(sets, 'target', target['target'])
    for key, value in target['bands'].items():
        _put(sets, f'bands.{key}', value)
    # a block has to reach the lowest band with a line under it, or the drive for the band is
    # worked out from the lines above it
    low, block = float(target['bands']['f_lo_hz']), SRS_BLOCK[0]
    while block < SRS_BLOCK[1] and SRS_RATE_HZ / block > 0.51 * low:
        block *= 2
    _put(sets, 'identification.nfft', block)
    if target['limits']:
        # bands from the specification replace any per-band bands
        _put(sets, 'envelope.per_band', None)
    if target['alarm_db'] is not None:
        _put(sets, 'envelope.alarm_db', target['alarm_db'])
    if target['abort_db'] is not None:
        _guard(protective, 'envelope.abort_db', target['abort_db'],
               'The abort band, dB under and over the target')
    return [*target['notes'], *_unheld(target, findings), *(each.describe() for each in timing_open(obj))]


def _pulse(obj: Any, record: int, sets) -> list[str]:
    import numpy as np

    if obj.ordinate_dim[record] != 'acceleration':
        raise sc.ConversionRefused(f'{obj.response_dof[record]} is of '
                                   f'{obj.ordinate_dim[record]}, and a classical pulse is of '
                                   'acceleration')
    pulse, off = sc.pulse_of_waveform(np.asarray(obj.abscissa), obj.ordinate[record])
    for key, value in sc.shock_pulse(pulse).items():
        # a reading of a waveform, as a person types it: the fit's last bits differ
        # between platforms' math libraries, and a setup should not
        if isinstance(value, float):
            value = _plain(value)
        _put(sets, f'pulse.{key}', value)
    return [(f'read as a {pulse.describe("g", 1.0 / sc.G)}, within {100 * off:.2g}% of its '
            'peak at every sample')]


def _mixed(obj: Any, tones: Any, channel: str | None, sets, protective, findings) -> list[str]:
    found = sc.mixed_parts(obj, tones, channel)
    parts = copy.deepcopy(found['parts'])
    for part in parts:
        if part['kind'] == 'tone':
            part['amplitude_g'] = _plain(part['amplitude_g'])
            if part['schedule']['kind'] == 'fixed':
                part['schedule']['freq_hz'] = _plain(part['schedule']['freq_hz'])
    for k, part in enumerate(parts):
        own = part.pop('abort_db', None)
        if own is not None:
            _guard(protective, f'parts.{k}.abort_db', own,
                   f'The abort band of {part.get("name") or part["id"]}, dB below and above')
    for k, part in enumerate(parts):
        limits = found['tone_limits'].get(part['id']) or {}
        if 'alarm_db' in limits:
            part['alarm_db'] = limits['alarm_db']
        if 'abort_db' in limits:
            _guard(protective, f'parts.{k}.abort_db', limits['abort_db'],
                   f'The abort band of {part.get("name") or part["id"]}, dB below and above')
    _put(sets, 'parts', parts)
    if found['exclusion_hz'] is not None:
        _put(sets, 'exclusion_hz', found['exclusion_hz'])
    return [*found['notes'], *_unheld(found, findings)]


def _lined(obj: Any, lines: Mapping[str, Any] | None, origin: dict[str, Any]) -> Any:
    """The matrix a several-shaker seed reads: the object as it is, or on the module's `lines`,
    with what that changed recorded in the seed's origin."""
    from . import module_lines

    if lines is None:
        return obj
    out, change = module_lines.on_lines(obj, lines['fs_hz'], lines['n_pts'])
    # neither is played as it is by a matrix, and the seed reads them off the object
    for held in ('narrowbands',):
        if getattr(obj, held, None):
            setattr(out, held, getattr(obj, held))
    origin['on_lines'] = change
    return out


def _mimo(obj: Any, name: str, sets, protective, findings, change=None,
          order: list[str] | None = None) -> tuple[list[str], list[str]]:
    if getattr(obj, 'narrowbands', None):
        raise sc.ConversionRefused('it holds narrowbands, which a MIMO Random test does not play; '
                                   'it seeds MIMO Mixed Mode')
    found = sc.mimo_reference(obj, 'g', name, order)
    notes = [*_matrix(found, sets, change), *_unheld(found, findings), *_at_noise(obj, findings)]
    for k, dof in enumerate(found['channels']):
        if found['alarm_db'] is not None:
            _put(sets, f'channels.controls.{k}.alarm_db', found['alarm_db'][k])
        if found['abort_db'] is not None:
            _guard(protective, f'channels.controls.{k}.abort_db', found['abort_db'][k],
                   f'The abort band of control {k + 1} ({dof}), dB below and above')
    return found['channels'], notes


#: how long a swept tone of several shakers goes on past the time at full level, in seconds: its
#: sweep has to be given an end, and the levels before full, which the draft keeps, are not known here
LEVELS_BEFORE_S = 3600.0


def _mimo_tones_to_the_end(sets: list[dict[str, Any]], seconds: float | None
                           ) -> tuple[list[str], list[dict[str, Any]]]:
    """Have every tone of a MIMO Mixed Mode seed play to the end of the test, and fill the time at
    full level where the specification states none: its longest tone's. The notes of it, and what
    of its sweeps full level may not see.

    A tone's own end counts the levels before full, so one ended by the seconds its specification
    holds it for is over before full level, which then runs without it. The run ends by its time at
    full level, never by its tones."""
    asked, swept = {}, {}
    for part in next(each['value'] for each in sets if each['path'] == 'parts'):
        body = part['body']
        if body['kind'] != 'tone':
            continue
        plan = body['schedule']
        if plan['kind'] == 'fixed':
            asked[part['name']] = float(plan.pop('for_s'))
        else:
            lo, hi, rate = plan['lo_hz'], plan['hi_hz'], plan['rate']
            asked[part['name']] = (60.0 * float(np.log2(hi / lo)) / rate
                                   if plan['law'] == 'log_oct_per_min' else (hi - lo) / rate)
            swept[part['name']] = plan
    if not asked:
        return [], []
    full = seconds or float(f'{max(asked.values()):.4g}')
    notes = []
    if not seconds:
        _put(sets, 'full_level_duration_s', full)
        notes.append(f'the specification states no time on test: the time at full level is set to '
                     f'{full:g} s, its longest tone\'s')
    for plan in swept.values():
        plan['target'] = {'kind': 'duration', 's': full + LEVELS_BEFORE_S}
    short = [f'{name} {held:.4g} s' for name, held in asked.items() if held < 0.999 * full]
    if short:
        notes.append(f'every tone plays to the end of the test, {full:g} s at full level and the '
                     f'levels before it; the specification holds {", ".join(short)}')
    part_way = [{'label': f'Sweep of {name} at full level',
                 'lines': [_pass_beside(asked[name], full)],
                 'why': ('The tone sweeps back and forth from the first level on, so full level '
                         'starts part of the way along a pass. To have the whole band at full '
                         'level, make the levels before it last whole passes together, or full '
                         'level two passes')}
                for name in swept if full < 1.999 * asked[name]]
    return notes, part_way


def _mimo_mixed(obj: Any, tones: Any, name: str, sets, protective, findings, change=None,
                order: list[str] | None = None) -> tuple[list[str], list[str]]:
    found = sc.mimo_mixed_parts(obj, tones, name, order)
    dofs = found['channels']
    notes = [_in_order(dofs), *_matrix(found, sets, change), *_unheld(found, findings),
             *_at_noise(obj, findings)]
    parts = found['parts']
    for k, part in enumerate(parts):
        own = part['body'].pop('abort_db', None)
        if own is not None:
            each = f', for {", ".join(dofs)} in turn' if isinstance(own[0], (list, tuple)) else ''
            _guard(protective, f'parts.{k}.body.abort_db', own,
                   f'The abort band of {part["name"]}, dB below and above{each}')
    _put(sets, 'parts', parts)
    notes += _kept_clear(found['exclusion_hz'], tones is not None, sets)
    told = phases_told(tones)
    notes += _phases_measured(told, [part['name'] for part in parts])
    if in_phase := [part for part in found['in_phase'] if not told.get(part)]:
        notes.append(_open(findings, 'phase_open', dofs, (
            f'The specification states no phase between the channels for '
            f'{", ".join(in_phase)}: it asks for each tone in phase at every one. The '
            'seed writes 0 degrees at each control.' + _phases_assumed(told, in_phase)),
            parts=in_phase))
    if found['bands']:
        notes.append(_open(findings, 'coherence_open', dofs, (
            f'The specification states no coherence between the channels for '
            f'{", ".join(found["bands"])}. The seed writes 0, the module\'s own value: what the '
            'band adds is independent at each control.'), parts=found['bands']))
    return dofs, notes


#: what the module keeps clear about a tone where a draft does not say, Hz each side
KEPT_CLEAR_HZ = 2.0


def _kept_clear(stated: float | None, tones: bool, sets) -> list[str]:
    """Fill what is kept clear about a tone: the specification's, and no less than two of the
    test's lines, which is the least the module takes; the note of one that is widened."""
    sent = {each['path']: each['value'] for each in sets}
    least = (2.0 * sent['estimation.fs_hz'] / sent['estimation.n_pts']
             if tones and 'estimation.n_pts' in sent else 0.0)
    width = KEPT_CLEAR_HZ if stated is None else stated
    if width * (1 + 1e-9) >= least:
        if stated is not None:
            _put(sets, 'exclusion_hz', stated)
        return []
    _put(sets, 'exclusion_hz', least)
    return [(f'what is kept clear about a tone is set to {least:g} Hz each side, and not '
             + (f'the module\'s own {width:g}' if stated is None else
                f'the {width:g} Hz the specification has')
             + f': the test\'s lines are {least / 2.0:g} Hz apart, and the module asks for two '
               'of them')]


def _matrix(found: Mapping[str, Any], sets, change: Mapping[str, Any] | None = None) -> list[str]:
    """Fill a reference matrix and the sample rate and frame that put the
    test's lines on its own; what the notes say of it. `change` is what
    putting it on the module's lines did, where a person chose them."""
    from . import module_lines

    _put(sets, 'reference', found['reference'])
    notes = list(found['notes'])
    if change is not None:
        _put(sets, 'estimation.fs_hz', change['fs_hz'])
        _put(sets, 'estimation.n_pts', change['n_pts'])
        return [*notes, module_lines.said(change)]
    # the test estimates on the specification's own lines: a frame of the points that
    # put its lines where the specification's are, at a sample rate with room above
    # the band (`setup_convert.frame_points`)
    df, lines = float(found['df_hz']), int(found['lines'])
    points, rate = 2 * (lines - 1), 2.0 * (lines - 1) * df
    if points & (points - 1) == 0 and module_lines.why_not(rate, points) is None:
        _put(sets, 'estimation.fs_hz', rate)
        _put(sets, 'estimation.n_pts', points)
        notes.append(f'the sample rate is set to {rate:g} Hz and the frame to '
                     f'{count_of(points, "point")}, '
                     f'so the test\'s lines are the specification\'s, {df:g} Hz apart, and the '
                     f'band reaches no more than {sc.BAND_SHARE_OF_RATE:g} of the sample rate')
    else:
        notes.append(f'the specification\'s lines are {df:g} Hz apart up to {(lines - 1) * df:g} Hz, '
                     'which no frame of a power of two points gives: the sample rate and the '
                     'frame are left as they were, and the module reads the reference at its own '
                     'lines. The seed can put it on lines the module runs instead, and says what '
                     'that changes')
    return notes


def _lines_offered(obj: Any, sets: list[dict[str, Any]], lines: Mapping[str, Any] | None
                   ) -> dict[str, Any]:
    """What a several-shaker seed says of the module's lines: whether the frame it sets gives the
    specification's own, and the lines it offers with what they would change."""
    from . import module_lines

    entry: dict[str, Any] = {
        'as_specified': lines is None and any(each['path'] == 'estimation.n_pts' for each in sets)}
    grid = module_lines.offered(obj)
    try:
        _out, change = module_lines.on_lines(obj, grid['fs_hz'], grid['n_pts'])
    except sc.ConversionRefused as error:
        return {**entry, 'offer': None, 'why': str(error)}
    return {**entry, 'offer': {**change, 'words': module_lines.said(change)}}


def seed(project: Any, name: str, module: str, *, channel: str | None = None,
         record: int = 0, units: str | None = None, tones: str | None = None,
         lines: Mapping[str, Any] | None = None, table: list[Mapping[str, Any]] | None = None
         ) -> dict[str, Any]:
    """The part of `module`'s configuration the object `name` fills.

    Parameters
    ----------
    project : Project
        The open project.
    name : str
        The object.
    module : str
        The test module, as a run's manifest names it.
    channel : str, optional
        The channel to read a specification at, where its channels
        differ (Random, Sine, SRS, Mixed Mode), or a time history, in
        place of `record`. A test of several controls is filled at every
        channel, and takes none.
    record : int, default 0
        The record of a time history (Classical Shock, TWR).
    units : str, optional
        The unit of the control channels (TWR, MIMO TWR); 'g' when not given.
    tones : str, optional
        A Mixed Mode or MIMO Mixed Mode floor's tones, a sine specification in the project. An
        issued floor's are those it was issued with: they are read when
        none are named, and no others are taken.
    lines : mapping, optional
        `fs_hz` and `n_pts`: the lines of the module a matrix is put on by interpolation
        (`io.module_lines`; MIMO Random and MIMO Mixed Mode). What that changed is in
        `origin.on_lines` and the notes.
    table : list of mapping, optional
        The station's channel table, the control service's rows: the seed of a module with
        several controls matches its controls to them (`io.seed_table`).

    Returns
    -------
    dict
        `module`; `sets`, each `{path, value}` to put into the draft's
        configuration in order; `protective`, each `{path, value, words}`
        filled only once the operator types it; `imports`, each
        `{method, params, set}` (a request to the control service whose
        stored reference is then put at `set`: its SHA-256 alone where
        `set` ends in `sha256`; with `service` `analysis`, a request to
        the analysis service, whose drive's `folder` and `sha256` are); `notes`; and `origin`,
        `{kind: 'seed', object, checksum, fills, standing}` (`standing` as `standing_of` gives
        it, with `also` naming a
        second object a mixed seed read, `issued` the environment,
        revision and derivation record of an issued one, and `marks` the
        words of `MARKS` that hold for it, all of which the notes say
        too). Where the module has several controls, `controls` names the
        channels its controls are filled as, in the order of the station's rows (the
        specification's where no `table` was given): a draft whose controls are not
        those, in that order, does not take the seed. `not_filled` names each
        thing about running the test that the draft keeps its own of, with what the
        specification says of it and why. `findings` holds what
        the specification leaves open and the seed wrote in its place
        (`SpecifyFinding.as_dict`), when anything is. `channel_table`, for several
        controls, is the table with a row for each (`io.seed_table.filled`); `mapping`, for each
        control in the specification's order, `{number, control, channel, name, matched, puts}`:
        the station's row it is and what is put there, in words; and `stopped`, each control the
        station has no one input for, `{control, why, how}`. While there is one, `sets`,
        `protective` and `imports` are empty: nothing is filled by its place. `lines`, for a
        matrix, whether the module runs its lines and the lines offered.

    Raises
    ------
    SeedRefused
        For a module no seed fills, an object the module does not take,
        or one it cannot control to, with the reason.
    """
    from ..core.environment import nothing_changes

    with nothing_changes():
        return _seed(project, name, module, channel, record, units, tones, lines=lines,
                     table=table)


def _refuse_stale(project: Any, name: str) -> None:
    """Refuse what rests on something its derivation has made again
    (`core.derivation.refuse_stale`). A listing asks once of each object, not for each channel and
    each module it is tried at."""
    from ..core.derivation import refuse_stale
    from ..core.environment import read_once

    def why() -> str:
        try:
            refuse_stale(project, name)
        except ValueError as error:
            return str(error)
        return ''

    stale = read_once(f'stale {name}', project[name], why)
    if stale:
        raise SeedRefused(stale)


def _folder_instead(obj: Any, module: str) -> str:
    """Where a reference in the motions of a table goes, its rotations with
    them, since a setup seeded from it has no response transformation; ''
    for any other."""
    if module not in ON_LINES or 'angular' not in str(getattr(obj, 'ordinate_dim', '')):
        return ''
    return ('. It is in the motions of the table: write it with Write Reference Folder, whose '
            'folder carries the response transformation, and open that folder in MIMO Random')


def _seed(project: Any, name: str, module: str, channel: str | None, record: int,
          units: str | None, tones: str | None, look: bool = False, *,
          lines: Mapping[str, Any] | None = None, table: list[Mapping[str, Any]] | None = None
          ) -> dict[str, Any]:
    """`seed`. With `look`, only whether it would be refused: nothing is
    hashed or written, and the answer is empty."""
    from ..core.environment import content_hash

    if module not in FILLS:
        raise SeedRefused(f'nothing seeds a {module} setup')
    if name not in project:
        raise KeyError(name)
    obj = project[name]
    if _spectrum_for_a_pulse(obj, module):
        raise SeedRefused(f'{name}: {NO_PULSE}')
    if not _offered(obj, module):
        raise SeedRefused(f'{name} is {kind_said(obj)}, which does not seed a '
                          f'{module} setup')
    _refuse_stale(project, name)
    if lines is not None and module not in ON_LINES:
        raise SeedRefused(f'a {module} setup takes no lines to put a reference on')
    sets: list[dict[str, Any]] = []
    protective: list[dict[str, Any]] = []
    imports: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    controls: list[str] = []
    origin: dict[str, Any] = {'kind': 'seed', 'object': name,
                              'checksum': '' if look else content_hash(obj), 'fills': FILLS[module]}
    read: list[str] = []
    # the station's rows are matched first, by DOF: their order is the order every value of a
    # control is written in, so what the match finds is what the draft is filled by
    station, order, stopped = None, None, []
    if module in seed_table.MODULES:
        try:
            asked = seed_table.controls_of(obj)
        except ValueError as error:
            raise SeedRefused(f'{name}: {error}') from None
    if module in seed_table.MODULES and not look:
        station = seed_table.filled(project, asked, units or 'g', table)
        order = seed_table.in_table_order(station)
        if station['compared']:
            stopped = [{key: each[key] for key in ('control', 'why', 'how')}
                       for each in station['unmatched']]
    try:
        if module in ('classical_shock', 'twr'):
            record = _record_at(obj, channel, int(record), None if look else read)
        elif module.startswith('mimo') or module == 'playback':
            _every_control(channel)
        if module == 'random':
            notes = [*_random(obj, channel, sets, protective, findings),
                     *_control_of_axis(project, name, sets)]
        elif module == 'sine':
            notes = _sine(obj, channel, sets, protective, findings)
        elif module == 'srs':
            notes = _srs(obj, channel, sets, protective, findings)
        elif module == 'classical_shock':
            notes = [*_pulse(obj, record, sets), *read]
        elif module == 'mimo_random':
            lined = _lined(obj, lines, origin)
            controls, notes = _mimo(lined, name, sets, protective, findings,
                                    origin.get('on_lines'), order)
        elif module == 'mimo_sine':
            controls, notes = _mimo_sine(obj, sets, protective, findings, order)
        elif module == 'mimo_shock':
            controls, notes = _mimo_shock(obj, sets, findings, order)
        elif module == 'mimo_twr':
            controls, notes = _mimo_twr(obj, units or 'g', sets, imports,
                                        look or bool(stopped), order, station)
        elif module == 'playback':
            notes = _playback(obj, name, imports)
        elif module == 'twr':
            ref = sc.twr_reference(obj, record, units or 'g', write=not look)
            imports.append({'method': 'twr.reference.import', 'set': 'reference',
                            'params': {'text': ref['text'], 'fs_hz': ref['fs_hz'],
                                       'units': ref['units'], 'name': name}})
            notes = [(f'{count_of(ref["samples"], "sample")} of {ref["channel"]} at '
                      f'{ref["fs_hz"]:g} Hz, in {ref["units"]}'), *read]
            if look:
                _twr_rate(ref['fs_hz'])
            else:
                ran = _run_stated(project, name)
                drifts = ran is None or 'high_pass' not in {kind for kind, _ in ran['prepared']}
                notes += _twr_bands(obj, record, ref['fs_hz'], drifts, sets, findings)
        else:
            tones, own = _tones_to_seed(project, name, tones)
            other = None
            if tones is not None:
                if tones not in project:
                    raise KeyError(tones)
                _refuse_stale(project, tones)
                other = project[tones]
                origin['also'] = [{'object': tones, 'checksum': '' if look else content_hash(other)}]
            if module == 'mimo_mixed':
                lined = _lined(obj, lines, origin)
                controls, notes = _mimo_mixed(lined, other, name, sets, protective, findings,
                                              origin.get('on_lines'), order)
            else:
                notes = _mixed(obj, other, channel, sets, protective, findings)
            notes = [*notes, *own]
    except sc.ConversionRefused as error:
        raise SeedRefused(f'{name}: {error}{_folder_instead(obj, module)}') from error
    if look:
        return {}
    notes = [*notes, *_say_no_warning(sets, protective, controls, [
        str(each) for each in ([channel] if channel else dict.fromkeys(obj.response_dof))],
        findings)]
    issue = issue_of(project, name)
    if issue is not None and issue['tones'] is not None and module in ('random', 'mimo_random'):
        notes = [*notes, (f'this is the random alone: the tones it was issued with, '
                          f'{issue["tones"]["name"]}, are not played by this test')]
    stated = _run_stated(project, name)
    # a run's title and document say so too, over what an earlier seed wrote, and the shell knows by
    # it that a seed wrote them
    called = f'{name}, not issued' if issue is None else at_revision(issue['name'], issue['revision'])
    origin['standing'] = standing_of(project, name, issue)
    title = called + {'superseded': ', superseded',
                      'changed': ', changed since'}.get(origin['standing']['state'], '')
    if stated is None:
        _put(sets, 'title', title)
    part_way: list[dict[str, Any]] = []
    if module in ('mixed', 'mimo_mixed'):
        to_the_end = _tones_to_the_end if module == 'mixed' else _mimo_tones_to_the_end
        held, part_way = to_the_end(sets, (stated or {}).get('seconds'))
        notes = [*notes, *held]
    left = _fill_run(module, title, stated, sets, protective) if stated is not None else [
        {'label': 'How the test is run', 'lines': [
            ('No derivation made this object as it is now, so it states no levels, times, '
             'number of shocks or sweeps of its own')],
         'why': 'The draft keeps its own schedule, and a title you typed'}]
    left += part_way
    if module in ('srs', 'classical_shock'):
        left.append({'label': 'Drive in volts', 'lines': [
            'Not known until the test article is identified'],
            'why': ('The run says at its review how many volts full level needs, against your '
                    'drive abort, before the first pulse')})
    # the run's record then names the revision the test was run to
    _put(sets, 'specification.document', called)
    if issue is not None:
        origin['issued'] = {'specification': issue['name'], **{key: issue[key] for key in (
            'environment', 'revision', 'record', 'record_sha256')}}
        notes = [*notes, *_issue_notes(issue)]
    prepared: list[str] = []
    if stated is not None and module in _PREPARES:
        prepared = _not_twice(obj, module, stated['prepared'], sets)
    marks = _marks(project, [name, *(each['object'] for each in origin.get('also', []))], issue)
    if marks:
        origin['marks'] = [MARKS[key][0] for key in marks]
        notes = [*notes, *(MARKS[key][1] for key in marks)]
    needs = _to_type(module, tones, sets)
    if module in REFERENCES and (made_from := _reference_from(stated, marks)):
        origin['reference_from'] = made_from
    on_lines = {'lines': _lines_offered(obj, sets, lines)} if module in ON_LINES else {}
    placed: dict[str, Any] = {}
    if station is not None:
        placed = {'channel_table': station, 'stopped': stopped,
                  'mapping': _mapping(module, station, controls, sets, protective)}
    if stopped:
        # no value is placed while one control has no row of its own: a reference is one whole
        sets, protective, imports = [], [], []
    return {'module': module, 'sets': sets, 'protective': protective, 'imports': imports,
            'notes': list(notes), 'origin': origin, 'not_filled': left,
            'fields': {kind: list(names) for kind, names in FIELDS[module].items()},
            **({'controls': controls} if controls else {}),
            **({'prepared': prepared} if prepared else {}), **({'needs': needs} if needs else {}),
            **({'single_band': True} if _one_band(sets, protective) else {}),
            **({'findings': findings} if findings else {}), **placed, **on_lines}


def _mapping(module: str, station: Mapping[str, Any], order: list[str],
             sets: list[dict[str, Any]], protective: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which station channel each control of a specification is, in the specification's order, and
    in words what is put there. `order` is the order the values in `sets` are written in."""
    draft = apply({'channels': {'controls': []}, 'reference': {'columns': []}, 'parts': []}, sets)
    typed = {each['path']: each['value'] for each in protective}
    rows = {row['index']: row for row in station['rows']}
    return [{'number': k, **each,
             'name': str(rows[each['channel']].get('description') or '')
             if each['channel'] is not None else '',
             'puts': _puts(module, draft, typed, order.index(each['control']), each['channel'])}
            for k, each in enumerate(station['controls'], 1)]


def _puts(module: str, draft: Mapping[str, Any], typed: Mapping[str, Any], k: int,
          channel: int | None) -> list[str]:
    """What a seeded draft holds for its control `k`, counted from 0, on `channel`, in words."""
    held = draft['channels']['controls']
    out: list[str] = []

    def band(words: str, value: Any, to_type: bool = False) -> None:
        if value is not None:
            each = value[k] if isinstance(value[0], (list, tuple)) else value
            out.append(f'{words} {_band_said(each)}' + (', which you type' if to_type else ''))

    if module in ON_LINES:
        reference, words = draft['reference'], f'row and column {k + 1} of the reference matrix'
        if reference.get('kind') == 'inline':
            n, lines = reference['n'], reference['freqs_hz']
            # the matrix is held as its upper triangle, row by row, at each line
            at = sum(n - row for row in range(k))
            power = sum(reference['re'][at::n * (n + 1) // 2]) * (lines[1] - lines[0])
            words += f', {power ** 0.5:.4g} g rms'
        out.append(words)
    if module == 'mimo_random':
        band('alarm band', held[k].get('alarm_db') if k < len(held) else None)
        band('abort band', typed.get(f'channels.controls.{k}.abort_db'), True)
    if module == 'mimo_mixed':
        for i, part in enumerate(draft['parts']):
            body, name = part['body'], part['name'].lower() if part['id'] == 'floor' else part['name']
            if body['kind'] == 'tone':
                level, phase = body['amplitude'], body['phase_deg']
                level = level[k] if isinstance(level, list) else level
                out.append(f'{name}: {level["g_pk"]:.4g} g peak at {phase[k]:.4g} degrees')
            if body['kind'] != 'narrowband':
                band(f'{name}: alarm band', body.get('alarm_db'))
                band(f'{name}: abort band', typed.get(f'parts.{i}.body.abort_db'), True)
    if module == 'mimo_sine':
        profile = held[k]['profile']
        rows = profile['rows']
        out.append(f'profile of {count_of(len(rows), "row")}, from {_row_said(rows[0])}')
        band('alarm band', profile.get('alarm_db'))
        band('abort band', typed.get(f'channels.controls.{k}.profile.abort_db'), True)
        phase = [row['phase_deg'] for row in held[k]['phase']]
        out.append(f'phase {phase[0]:.4g} degrees' + (
            '' if len(set(phase)) == 1 else f' to {phase[-1]:.4g} degrees'))
    if module == 'mimo_shock':
        points = draft['target']['controls'][k]['target']['points']
        out.append(f'target of {count_of(len(points), "point")}, {points[0][1]:.4g} g at '
                   f'{points[0][0]:.4g} Hz to {points[-1][1]:.4g} g at {points[-1][0]:.4g} Hz')
        tolerance = draft['target'].get('tolerance_db')
        band('alarm band', None if tolerance is None else [-tolerance[0], tolerance[1]])
    if module == 'mimo_twr':
        out += [f'waveform {each["column"]}' for each in draft['reference']['columns']
                if each['channel'] == str(channel)]
    return out


def discard(part: Mapping[str, Any]) -> None:
    """Remove the reference set a seed wrote among the computer's temporary
    files, when nothing is to take it: a seed that was only looked at."""
    for each in part['imports']:
        parent = os.path.dirname(str(each['params'].get('path') or ''))
        if os.path.basename(parent).startswith(sc.REFERENCE_PREFIX):
            shutil.rmtree(parent, ignore_errors=True)


def apply(config: Mapping[str, Any], sets: list[Mapping[str, Any]]) -> dict[str, Any]:
    """`config` with each of `sets` put in, in order: a dotted `path`
    walks objects by member and lists by index, making an object where
    a member is missing, and its `value` replaces what was there whole.
    The shell does the same to its draft (`setupFiles/seed.ts`)."""
    out = copy.deepcopy(dict(config))
    for item in sets:
        keys = str(item['path']).split('.')
        at: Any = out
        for key in keys[:-1]:
            if isinstance(at, list):
                k = int(key)
                while len(at) <= k:
                    at.append({})
                if not isinstance(at[k], (dict, list)):
                    at[k] = {}
                at = at[k]
                continue
            if not isinstance(at.get(key), (dict, list)):
                at[key] = {}
            at = at[key]
        last = keys[-1]
        value = copy.deepcopy(item['value'])
        if isinstance(at, list):
            at[int(last)] = value
        else:
            at[last] = value
    return out


def fingerprint_matches(project: Any, origin: Mapping[str, Any]) -> bool:
    """Whether the object a seed's origin names is still in `project`
    with the same SHA-256."""
    name = origin.get('object')
    return bool(name in project and checksum(project[name]) == origin.get('checksum'))


__all__ = [
    'FILLS',
    'WITH_TONES',
    'SeedRefused',
    'apply',
    'checksum',
    'discard',
    'fingerprint_matches',
    'issue_of',
    'offers',
    'seed',
    'sines_of',
    'standing_in',
    'standing_of',
    'tones_as_made',
    'tones_of',
    'tones_with',
]
