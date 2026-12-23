"""Tailoring a derivation to a measured model of the test article, and the series of tests that
comes of it: the operations over `core.article_model`, `core.tailoring` and `core.test_series`.

An issued specification is never edited: tailoring starts the next revision of its derivation,
keeps the steps up to where the model comes in, and records its own after them. Attaching the
model, notching, holding the drives to the station and predicting the gauges are each a step, so
each can be read, questioned and replayed. The steps kept are not run again, and what a tailoring
works out through a model is held (`CACHE`) by the content of what it was worked out from, so only
what a changed model touches is worked out again. A replay works everything out afresh.

An agent notches only inside a policy a person signed, and its choices are then recorded as its
own, approved by that person through the policy. Outside it, it is refused; a person may go on, and
what is outside is a finding to accept before an issue."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import numpy as np

from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl
from hertzforge.core.article_model import ArticleModel
from hertzforge.core.canonical import choice, plain
from hertzforge.core.data import Psd
from hertzforge.core.derivation import DerivationRecord, StageCache, being_replayed
from hertzforge.core.drive_prediction import DURATION
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_check import from_drives
from hertzforge.core.tailoring import TailoringPolicy
from hertzforge.core.test_series import TestSeries

from . import acting
from . import views as v
from .descriptors import Operation, Param, Resolved
from .ops_environment import INSIDE, Step, _edited, _operation, chosen_by, label_words, step_of
from .protocol import ProtocolError, bad_request, core_refusals, refused
from .waterfalls import unit_text

ATTACH = 'project.attach_article_model'
NOTCHES = 'project.tailor_notches'
FEASIBILITY = 'project.tailor_feasibility'
RESPONSE = 'project.tailor_response'
#: what maps a field to the control points (`ops_specify_mimo`)
MAPPING = 'project.expand_field'
#: the steps of a tailoring, in order
STEPS = (ATTACH, NOTCHES, FEASIBILITY, RESPONSE)

#: what was worked out through a model, by the content of what it was worked out from
CACHE = StageCache()

MODEL = Param('article_model', 'Article model', 'enum', options_from='objects:article_model')
SPECIFICATION = Param('specification', 'Specification', 'enum',
                      options_from='objects:specification|psd')
LEVEL = Param('level', 'Level of the model (-1: its highest)', 'integer', default=-1, min=-1,
              step=1)
POLICY = Param('policy', 'Tailoring policy', 'enum', options_from='objects:tailoring_policy',
               default='')
LIMITS = Param('limits', 'Response limits', 'string', default='')
TIME = Param('duration_s', 'Time the peaks are read over', 'number', unit='s', default=DURATION,
             min=1.0)
NAME = Param('name', 'Name', 'string', default='')
SERIES = Param('series', 'Test series', 'enum', options_from='objects:test_series')
TEST = Param('test', 'Test', 'string')
#: what a person says of a test
SAID = (Param('axis', 'Axis or configuration', 'string', default=''),
        Param('levels', 'Levels, in order (dB: seconds, ...)', 'string', default=''),
        Param('control_law', 'How the controls are made one level', 'string', default=''),
        Param('pass_conditions', 'Pass conditions, one a line', 'string', default=''),
        Param('note', 'Note', 'string', default=''))

LIMITS_HELP = ('A response limit is typed as a gauge and its density, "102Z+: 0.2", several '
               'apart by commas, in the gauge\'s own unit squared per hertz.')


# ---- reading what was sent ------------------------------------------------------------------


def _pairs(text: str, what: str) -> list[tuple[str, float]]:
    """'a: 1, b: 2' as pairs."""
    out = []
    for each in text.replace('\n', ',').replace(';', ',').split(','):
        if not each.strip():
            continue
        left, _colon, right = each.rpartition(':')
        try:
            out.append((left.strip(), float(right)))
        except ValueError:
            left = ''
        if not left.strip():
            raise bad_request(f'{what} are pairs with a colon, apart by commas; {each.strip()!r} '
                              'is not one')
    return out


def _limits(text: str) -> dict[str, float]:
    pairs = _pairs(text, 'response limits')
    out = dict(pairs)
    if len(out) != len(pairs):
        raise bad_request('a gauge has two response limits')
    return out


def _bands(text: str) -> list[tuple[float, float]]:
    out = []
    for each in text.replace('\n', ',').split(','):
        if each.strip():
            try:
                low, high = (float(part) for part in each.split('-'))
            except ValueError:
                raise bad_request('bands are typed as "20-50, 300-320", in Hz') from None
            out.append((low, high))
    return out


def _levels(text: str) -> list[tuple[float, float]]:
    try:
        return [(float(db), seconds) for db, seconds in _pairs(text, 'levels')]
    except ValueError:
        raise bad_request('levels are typed as "-12: 60, -6: 60, 0: 600", dB and seconds') \
            from None


def _level(params: Mapping[str, Any]) -> int | None:
    return None if params['level'] < 0 else int(params['level'])


# ---- a step of a tailoring ------------------------------------------------------------------


def _policy_of(project: Any, params: Mapping[str, Any]) -> TailoringPolicy | None:
    return project[params['policy']] if params['policy'] else None


@contextmanager
def _step(project: Any, op_id: str, params: Mapping[str, Any],
          reads: Mapping[str, Sequence[str]]) -> Iterator[Step]:
    """`step_of`, and for an agent working by a policy, its choices approved by who signed it."""
    policy, agent = _policy_of(project, params), acting.agent()
    reads = {**reads, **({'policy': [params['policy']]} if policy is not None else {})}
    if policy is None or agent is None or not params['derivation']:
        with step_of(project, op_id, params, 'check_issue', reads) as step:
            yield step
        return
    assert isinstance(params, Resolved)
    name = params['derivation']
    if project[name].frozen:
        raise refused(f'{name} was issued as revision {project[name].revision} and takes no more '
                      'steps; start the next revision from it')
    read = [{'name': each, 'sha256': content_hash(project[each]), 'param': param,
             'label': getattr(project[each], 'source', None)}
            for param, names in reads.items() for each in names]
    step = Step()
    yield step
    held = {key: value for key, value in params.items() if key != 'derivation'}
    by = choice('agent', agent, f'{policy.by}, by the policy {params["policy"]} signed {policy.at}')
    chosen = {key: by if who['by'] == 'agent' else who
              for key, who in chosen_by(held, params.given).items()}
    with core_refusals():
        project.append_step(name, 'check_issue', op_id, held, chosen, read, step.produced,
                            step.note, step.references, quality=plain(step.quality))


def _first_attach(steps: Sequence[Mapping[str, Any]]) -> int:
    """How many steps came before the first model was attached: the untailored ones."""
    return next((k for k, step in enumerate(steps) if step['operation'] == ATTACH), len(steps))


def _base(project: Any, name: str, steps: Sequence[Mapping[str, Any]] | None = None) -> str:
    """The specification a derivation gave before it was tailored: the last spectral density its
    untailored steps made, as it was made. `steps` are the record's own, which copies them each
    time it is asked."""
    record = project[name]
    steps = record.steps if steps is None else steps
    for step in reversed(steps[:_first_attach(steps)]):
        for entry in reversed(step['produced']):
            held = record.aliases.get(entry['name'], entry['name'])
            if held not in project:
                raise refused(f'{held}, which {name} made, is not in the project')
            if not isinstance(project[held], Psd):
                continue
            if content_hash(project[held]) != entry['sha256']:
                raise refused(f'{held} is not as {name} made it; replay the derivation, or do '
                              'its step again')
            return held
    raise refused(f'{name} has made no spectral density to tailor')


def _attached(project: Any, params: Mapping[str, Any]) -> None:
    """Refuse a step of a derivation that is not a tailoring of what it derived, to the model
    attached to it, with everything in the way accepted."""
    name = params['derivation']
    if not name:
        return
    record = project[name]
    if record.frozen:
        return                                           # refused by the step itself
    model, level, steps = project[params['article_model']], _level(params), record.steps
    at = next((step for step in reversed(steps) if step['operation'] == ATTACH), None)
    if at is None or content_hash(model) not in [entry['sha256'] for entry in at['reads']]:
        raise refused(f'{params["article_model"]} is not the model attached to {name}; attach it '
                      'first')
    if model.level(level) != at['quality'][0]['level']:
        raise refused(f'{name} is attached to level {at["quality"][0]["level"]} of '
                      f'{params["article_model"]}; attach the level to be read')
    base = _base(project, name, steps)
    made = {entry['name'] for step in steps[_first_attach(steps):]
            for entry in step['produced']}
    if params['specification'] != base and params['specification'] not in made:
        raise refused(f'{params["specification"]} is not what {name} derived, which is {base}')
    waiting = _waiting(record, tl.model_findings(model, params['article_model'], project[base],
                                                 level))
    if waiting:
        raise refused(f'{name} is not tailored while this waits for a person: '
                      + '; '.join(waiting) + '. Check the model again, or a person accepts it by '
                      'that name (project.accept_derivation_finding)', 'finding')


def _waiting(record: DerivationRecord | None, findings: Sequence[Any]) -> list[str]:
    """The names of these findings nobody has accepted in the record."""
    accepted = set() if record is None else {each['finding'] for each in record.acceptances}
    return [name for name in (each.name for each in findings) if name not in accepted]


def _said(findings: Sequence[Any]) -> list[dict]:
    return [v.row('Finding', each.name, None, 'warn') for each in findings]


# ---- what is worked out ---------------------------------------------------------------------


def _held(params: Mapping[str, Any], what: str, reads: Mapping[str, str], more: Any,
          make: Callable[[], Any]) -> Any:
    """What `make` works out from objects of these hashes, from `CACHE` when it holds it. A step
    run outside a derivation, as a replay runs one, never reads it."""
    if not params.get('derivation'):
        return make()
    key = StageCache.key({'operation': what, 'params': more, 'produced': [],
                          'reads': [{'name': name} for name in reads]}, reads)
    found = CACHE.get(key)
    if found is None:
        found = [(what, make())]
        CACHE.put(key, found)
    return found[0][1]


def _prediction(project: Any, params: Mapping[str, Any]) -> Any:
    model, spec = project[params['article_model']], project[params['specification']]
    level = model.level(_level(params))
    return _held(params, 'predict', {'specification': content_hash(spec),
                                     'article_model': content_hash(model)}, {'level': level},
                 lambda: tl.predict(model, spec, level))


def _worked_notches(project: Any, params: Mapping[str, Any]
                    ) -> tuple[Any, dict, list[tl.Notch], list[tl.Excess]]:
    model, spec = project[params['article_model']], project[params['specification']]
    predicted = _prediction(project, params)
    limits = tl.response_limits(model, predicted, _limits(params['limits']))
    notches, elsewhere = tl.propose(predicted, limits, model.resonances(_level(params)), spec)
    return predicted, limits, notches, elsewhere


def _outside(project: Any, params: Mapping[str, Any], notches: Sequence[tl.Notch]) -> list[str]:
    """What of these notches the policy does not allow. An agent is refused, and refused too
    where nobody signed one; a replay changes nothing and is not asked."""
    policy, agent = _policy_of(project, params), acting.agent()
    outside = [] if policy is None else policy.refuses(notches)
    if agent is not None and being_replayed() is None:
        if policy is None:
            raise refused(f'agent "{agent}" notches only inside a tailoring policy a person signed; '
                          'name one', 'person_only')
        if outside:
            raise refused(f'outside {params["policy"]}, which a person signed: '
                          f'{"; ".join(outside)}. A person may tailor it so; agent "{agent}" may '
                          'not', 'person_only')
    return outside


# ---- the model ------------------------------------------------------------------------------


def _model_reading(name: str, model: ArticleModel) -> dict[str, Any]:
    low, high = model.valid_band
    rows = [v.row('Article', model.header['identity']['design']['name'], None, 'info'),
            v.row('Model', model.model_hash, None, 'info'),
            v.row('Values', label_words(model.source), None, 'info'),
            v.row('Last check', model.last_check.describe(), None,
                  'pass' if model.last_check.current else 'warn'),
            v.row('Valid', f'{low:.4g} to {high:.4g}', 'Hz', 'info')]
    if model.parent:
        rows.append(v.row('Refreshes', model.parent, None, 'info'))
    rows += [v.row(f'Level {k}', (f'{db:.2f} dB' if db is not None else 'not stated')
                   + f', {seconds:.4g} s on the article'
                   + (', the one read' if k == model.highest_level else ''), None, 'info')
             for k, seconds, db in model.exposure()]
    rows.append(v.row('Level means', model.header['level_reference']['description'], None, 'info'))
    return v.reading(name, rows)


def _model_views(name: str, model: ArticleModel) -> list[dict]:
    limited = {row['channel']: row for row in model.station_limits}
    return [_model_reading(name, model),
            v.table('Channels', ('Channel', 'Label', 'Role', 'At', 'Unit', 'Station limits'),
                    [[str(row['channel']), row['label'], row['role'],
                      am.dof_of(row) if 'node' in row else '', row['units'],
                      ', '.join(f'{key} {limited[row["channel"]][key]:g}'
                                for key in am.STATION_FIGURES
                                if key in limited.get(row['channel'], {}))]
                     for row in model.channels]),
            v.table('Resonances', ('Mode', 'Frequency [Hz]', 'Damping'),
                    [[str(each.mode), f'{each.frequency:.4g}', f'{each.damping:.4g}']
                     for each in model.resonances()])]


def _checks_from_a_person() -> None:
    """Refuse an agent's ledger: its last verdict is what a tailoring goes ahead on, so taking one
    is as good as accepting that the model is current."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'the checks of a model are taken by a person; agent "{agent}" may not, '
                      'since they say whether it is still to be tailored to', 'person_only')


def import_article_model(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.import_article_model`: a model's folder, and its check ledger, into the project."""
    if not params['path'].strip():
        raise bad_request('an article model is read from its folder')
    if params['ledger_path'].strip():
        _checks_from_a_person()
    with core_refusals():
        model = am.read(params['path'].strip(), params['ledger_path'].strip() or None)
    name = project.add(project._unique(params['name'].strip()
                                       or model.header['identity']['design']['name']), model)
    return _model_views(name, model)


def set_model_ledger(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_model_ledger`: a longer check ledger of a model the project holds, and the
    open derivations that rested on an earlier check."""
    _checks_from_a_person()
    name = params['article_model']
    with core_refusals():
        ledger = am.read_ledger(params['path'].strip())
    _edited(project, name, 'set_ledger', ledger)
    model = project[name]
    rows = []
    for held, record in project.items():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            said = next((each for each in step.get('quality', ())
                         if each.get('model_hash') == model.model_hash), None)
            if step['operation'] == ATTACH and said and said['check'] != model.last_check.seq:
                rows.append([held, record.revision or 'Open', str(said['check'] or 'None'),
                             model.last_check.describe()])
    return [_model_reading(name, model),
            v.table('Derivations that rest on another check',
                    ('Derivation', 'Revision', 'Check read', 'Last check'), rows)]


def attach_article_model(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.attach_article_model`: name the model a derivation is tailored to, by its hash,
    the level read and the last check, and say what stands in the way."""
    name, spec, level = params['article_model'], params['specification'], _level(params)
    model = project[name]
    if params['derivation'] and not project[params['derivation']].frozen:
        base = _base(project, params['derivation'])
        if spec != base:
            raise refused(f'{spec} is not what {params["derivation"]} derived, which is {base}')
    with _step(project, ATTACH, params, {'article_model': [name], 'specification': [spec]}) as step, \
            core_refusals():
        level = model.level(level)
        findings = tl.model_findings(model, name, project[spec], level)
        low = '' if [f for f in findings if f.kind == 'model_band'] else tl.low_coherence(
            model, level, project[spec])
        check = model.last_check
        (held,) = tl.as_quality(name, findings, [low] if low else []) or [{'record': name}]
        step.quality = [{**held, 'model_hash': model.model_hash, 'level': level,
                         'check': check.seq, 'verdict': check.verdict}]
        step.note = (f'{model.header["identity"]["design"]["name"]}, {model.model_hash}, level '
                     f'{level}, {check.describe()}')
    view = _model_reading(name, model)
    view['rows'] += [*_said(findings), *v.notes([low])]
    return [view]


# ---- what tailoring does --------------------------------------------------------------------


def tailor_notches(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_notches`: a copy of the specification, lowered at the article's resonances
    where a gauge would be over its limit."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params)
    record = params['derivation']
    if record and not project[record].frozen and name != (base := _base(project, record)):
        raise refused(f'notches are made in what was derived, {base}, and never in one already '
                      'notched')
    with _step(project, NOTCHES, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        spec, model = project[name], project[model_name]
        _predicted, limits, notches, elsewhere = _worked_notches(project, params)
        outside = _outside(project, params, notches)
        out = tl.notched(spec, notches)
        tl.check_not_raised(spec, out)
        tailored = (f'Tailored to {model.header["identity"]["design"]["name"]}, '
                    f'{model.model_hash}, level {model.level(_level(params))}')
        out.comment = ['; '.join(each for each in (said, tailored) if each)
                       for said in out.comment]
        added = project._derive(name, out, project._unique(params['name'].strip()
                                                           or f'{name} Tailored'),
                                others=[model_name])
        step.produced = [added]
        findings = tl.elsewhere_findings(elsewhere, model_name)
        if outside:
            findings.append(tl.policy_finding(outside, params['policy']))
        step.quality = [entry for record_name in (model_name, params['policy'])
                        for entry in tl.as_quality(record_name, [
                            each for each in findings if each.record_name == record_name])]
        why = ([each.describe() for each in notches] or
               ['no gauge is over its limit at a resonance, so nothing was lowered'] if limits
               else ['no gauge has a spectral limit, so no notch was looked for'])
        step.note = '; '.join(why)
    rows = [v.row('Made', added, None, 'info'), *v.notes(why), *_said(findings)]
    lines = [v.series(label, role, np.asarray(data.abscissa),
                      np.abs(np.asarray(data.ordinate)[0]))
             for label, role, data in ((name, 'other', spec), (added, 'reference', out))]
    unit = unit_text(str(spec.ordinate_dim[0]))
    return [v.spectrum(f'{spec.response_dof[0]}, before and after',
                       v.axis('Frequency', 'Hz', 'log'), v.axis('PSD', unit, 'log'), lines,
                       regions=[v.region(each.start, each.stop, 'cut',
                                         f'{each.depth_db:.1f} dB') for each in notches]),
            v.reading('Notches', rows),
            v.table('Notches', ('From [Hz]', 'To [Hz]', 'Depth [dB]', 'Width [octaves]', 'Modes',
                                'Set by'),
                    [[f'{each.start:.4g}', f'{each.stop:.4g}', f'{each.depth_db:.2f}',
                      f'{each.octaves:.3f}', ', '.join(map(str, each.modes)), each.gauge]
                     for each in notches])]


def _asked_table(title: str, asked: Sequence[tl.Asked]) -> dict[str, Any]:
    return v.table(title, ('Quantity', 'Channel', 'Predicted', 'Limit', 'Unit', 'Share'),
                   [[each.what, each.channel, f'{each.asked:.4g}',
                     'Not known' if each.limit is None else f'{each.limit:.4g}', each.unit,
                     '' if each.share is None else f'{each.share:.0%}'] for each in asked])


def _station(model: ArticleModel, name: str, predicted: Any
             ) -> tuple[list[tl.Asked], list[Any], list[str]]:
    """What is asked of the station by the limits the model holds, the findings, and the notes.
    The peaks are read as `project.check_feasibility` reads them; the rms limits, which
    `from_drives` does not read, are held here."""
    asked, notes, rated = tl.station_asks(model, predicted)
    rms = [each for each in asked if each.what.endswith('rms')]
    judged = replace(rated, demands=[each for each in rated.demands if each.kind != 'force'])
    return asked, [*tl.over_findings(rms, name), *from_drives(judged)], notes


def tailor_feasibility(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_feasibility`: the drives a specification takes on the article against what
    the station can give."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params)
    with _step(project, FEASIBILITY, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        predicted = _prediction(project, params).with_ratings(duration=params['duration_s'])
        asked, findings, notes = _station(project[model_name], model_name, predicted)
        step.quality = tl.as_quality(model_name, findings, notes)
        shares = [each for each in asked if each.share is not None]
        most = max(shares, key=lambda each: each.share or 0.0, default=None)
        step.note = ('no station limit could be held against it' if most is None else
                     f'the most asked for is {most.what.lower()} at {most.channel}, '
                     f'{most.share:.0%} of its limit')
    return [v.reading('Station', [v.row('Result', step.note, None, 'warn' if findings else 'info'),
                                  *_said(findings), *v.notes(notes)]),
            _asked_table(f'Asked of the station, peaks over {params["duration_s"]:g} s', asked)]


def tailor_response(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_response`: the response predicted at every gauge, as spectral densities
    marked as a prediction."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params)
    with _step(project, RESPONSE, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        model = project[model_name]
        predicted = _prediction(project, params)
        out = tl.predicted_response(predicted, f'{project[name].num_records} records of a '
                                    f'specification through {model.model_hash}')
        added = project._derive(name, out, project._unique(
            params['name'].strip() or f'{name} Predicted Response'), others=[model_name])
        gauges = tl.gauge_rms(model, predicted)
        findings = tl.over_findings(gauges, model_name)
        step.produced = [added]
        step.quality = tl.as_quality(model_name, findings, predicted.notes)
        step.note = 'the response predicted at every gauge'
    return [v.reading('Predicted Response', [v.row('Made', added, None, 'info'), *_said(findings),
                                             *v.notes(predicted.notes)]),
            _asked_table('At the gauges', gauges)]


# ---- the whole of it ------------------------------------------------------------------------


def mapping_gap(model: ArticleModel) -> str:
    """What is not done for an article on several shakers whose derivation mapped no field; '' for
    one shaker. A mapping reads the field, its mode shapes and the points wanted, which a
    specification does not hold."""
    if len(model.drives) < 2:
        return ''
    return (f'the article has {len(model.drives)} drives and its control points were not mapped '
            'again: this derivation mapped no field to them')


def _mapped_again(project: Any, name: str, model: ArticleModel) -> tuple[list[dict], list[dict]]:
    """For an article on several shakers, the field its derivation mapped to the control points
    mapped again where the field, the mode shapes or the zone changed since, as a step: rows and
    views. The specification is not made again from it, which its own steps do."""
    gap, record = mapping_gap(model), project[name]
    steps = record.steps
    step = next((each for each in reversed(steps) if each['operation'] == MAPPING), None)
    if not gap or step is None:
        return v.notes([gap] if gap else [], 'warn'), []
    now = {each['param']: record.aliases.get(each['name'], each['name']) for each in step['reads']}
    gone = [each for each in now.values() if each not in project]
    if gone:
        return v.notes([(f'its control points were not mapped again: {", ".join(gone)} is not in '
                        'the project')], 'warn'), []
    changed = [now[each['param']] for each in step['reads']
               if content_hash(project[now[each['param']]]) != each['sha256']]
    if not changed:
        return v.notes([('its control points are mapped from what the field and the mode shapes '
                        'are now')]), []
    try:
        views = _ran(project, MAPPING, {**step['params'], **now, 'derivation': name})
    except ProtocolError as error:
        return v.notes([(f'{", ".join(changed)} changed since its control points were mapped, and '
                        f'they were not mapped again: {error}')], 'warn'), []
    made = project[name].steps[-1]['produced'][-1]['name']
    return v.notes([(f'{", ".join(changed)} changed since its control points were mapped; they '
                    f'are mapped again in {made}, and the specification was not made from it: '
                    'make it again from there, then tailor it')], 'warn'), views


def _ran(project: Any, op_id: str, given: Mapping[str, Any]) -> list[dict]:
    """Run one of the steps as a request would, its params the ones given here."""
    from . import projects

    op = _operation(op_id)
    return op.run(project, op.resolve(given, objects={name: projects.kind_of(obj)
                                                      for name, obj in project.items()}))


def tailor_specification(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_specification`: the four steps in one go. An issued derivation gets its next
    revision, its untailored steps kept and not run again; an open one goes on."""
    name, model_name, sent = params['derivation'], params['article_model'], params.given
    record, model = project[name], project[model_name]
    steps = record.steps
    base, keep = _base(project, name, steps), _first_attach(steps)
    kept = steps[keep:]
    with core_refusals():
        level = model.level(_level(params))
        findings = tl.model_findings(model, model_name, project[base], level)
    waiting = _waiting(None if record.frozen else record, findings)
    each = {'article_model': model_name, 'specification': base,
            **{key: params[key] for key in ('level', 'policy') if key in sent}}
    notching = {**each, **{key: params[key] for key in ('limits', 'name') if key in sent}}
    if not waiting:
        # everything that can be refused is, before a revision is started
        with core_refusals():
            tried = {**params, 'specification': base}
            _outside(project, tried, _worked_notches(project, tried)[2])
    rows = []
    if record.frozen:
        agent = acting.agent()
        by = params['by'].strip() or None if agent is None else choice('agent', agent)
        with core_refusals():
            name = project.start_derivation(
                record.aliases.get(record.environment, record.environment), record.event,
                revises=name, keep=keep, by=by)
        rows += [v.row('Started', f'{name}, the revision after {record.revision}', None, 'info'),
                 v.row('Kept', f'{keep} step{"s" * (keep != 1)}, not run again', None, 'info')]
        rows += [v.row('Not kept', f'step {keep + k + 1}, {step["operation"]}, made after the '
                       'last tailoring', None, 'warn')
                 for k, step in enumerate(kept) if step['operation'] not in STEPS]
        kept = []
    each['derivation'] = notching['derivation'] = name
    attached = next((step for step in reversed(kept) if step['operation'] == ATTACH), None)
    views = []
    if attached is None or attached['quality'][0]['level'] != level or content_hash(model) not in [
            entry['sha256'] for entry in attached['reads']]:
        views += _ran(project, ATTACH, each)
    if waiting:
        rows += [v.row('Waits for a person', said, None, 'warn') for said in waiting]
        rows.append(v.row('Next', 'Check the model again, or accept each by that name in '
                          f'{name}, then tailor {name}', None, 'info'))
        return [v.reading('Not tailored yet', rows), *views]
    views += _ran(project, NOTCHES, notching)
    made = project[name].steps[-1]['produced'][-1]['name']
    after = {**each, 'specification': made}
    views += _ran(project, FEASIBILITY, {**after, **(
        {'duration_s': params['duration_s']} if 'duration_s' in sent else {})})
    views += _ran(project, RESPONSE, after)
    mapping, shown = _mapped_again(project, name, model)
    views += shown
    rows += [v.row('Tailored', made, None, 'info'), *mapping,
             v.row('Next', f'A person issues {name}', None, 'info')]
    return [v.reading('Tailored', rows), *views]


# ---- the policy -----------------------------------------------------------------------------


def new_tailoring_policy(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.new_tailoring_policy`: what an agent may change without asking, signed. A person's
    act: an agent is refused here as well as by its level."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'a tailoring policy is a person\'s to sign; agent "{agent}" may not',
                      'person_only')
    with core_refusals():
        policy = TailoringPolicy(params['by'], params['deepest_db'], params['widest_octaves'],
                                 params['most'], _bands(params['never']), params['basis'])
    name = project.add(project._unique(params['name'].strip() or 'Tailoring Policy'), policy)
    return [v.reading(name, [
        v.row('Signed by', f'{policy.by}, {policy.at}', None, 'info'),
        v.row('Allows', policy.describe(), None, 'info'),
        v.row('Basis', policy.basis or 'Not stated', None, 'info')])]


# ---- the test series ------------------------------------------------------------------------


def _series_views(project: Any, name: str) -> list[dict]:
    series = project[name]
    states = series.states(project)
    rows = []
    for k, test in enumerate(series.tests, 1):
        spec, model = test['specification'], test['article_model']
        rows.append([str(k), test['name'], test['event'],
                     f'{spec["object"]}, revision {spec["revision"]}', test['axis'],
                     ', '.join(f'{each["db"]:g} dB {each["duration_s"]:g} s'
                               for each in test['levels']),
                     f'{test["required_s"]:g}', ', '.join(test['controls']), test['control_law'],
                     '' if model is None else f'{model["name"]}, level {model["level"]}',
                     '; '.join(test['pass_conditions']), label_words(test['source']),
                     '; '.join(series.missing(test['name'])), '; '.join(states[test['name']]),
                     test['note']])
    return [v.table(f'{name}, for {series.environment}', (
        'Order', 'Test', 'Event', 'Specification', 'Axis or configuration', 'Levels, in order',
        'Event lasts [s]', 'Controls', 'Control law', 'Article model', 'Pass conditions', 'Values',
        'Not said yet', 'Since added', 'Note'), rows)]


def _said_of_test(params: Mapping[str, Any]) -> dict[str, Any]:
    out = {key: params[key] for key in ('axis', 'control_law', 'note') if params[key].strip()}
    if params['levels'].strip():
        out['levels'] = _levels(params['levels'])
    if params['pass_conditions'].strip():
        out['pass_conditions'] = params['pass_conditions'].split('\n')
    return out


def new_test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.new_test_series`: a test for each specification issued from a service life, in the
    order of its events."""
    name = params['environment']
    life = project[name]
    order = [event['name'] for event in life.events]
    issued = sorted(life.specifications, key=lambda each: order.index(each['event']))
    if not issued:
        raise refused(f'{name} has issued no specification, and a test runs an issued one')
    series = TestSeries(name, params['title'], params['notes'])
    with core_refusals():
        for each in issued:
            series.add(project, each['name'])
    return _series_views(project, project.add(
        project._unique(params['name'].strip() or f'{name} Test Series'), series))


def add_series_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_series_test`: one more test at the end, of the last revision issued."""
    name = params['series']
    said = _said_of_test(params)
    with core_refusals():
        project[name].add(project, params['specification'], params['name'],
                          params['article_model'], _level(params), **said)
    return _series_views(project, name)


def edit_series_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.edit_series_test`: what is left blank stays as it is."""
    change = _said_of_test(params)
    for key in ('new_name', 'before'):
        if params[key].strip():
            change[key] = params[key].strip()
    if not change:
        raise refused('nothing was given to change')
    _edited(project, params['series'], 'edit', params['test'], **change)
    return _series_views(project, params['series'])


def remove_series_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_series_test`."""
    _edited(project, params['series'], 'remove', params['test'])
    return _series_views(project, params['series'])


def test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.test_series`: the tests in order, what each still needs, and what changed since."""
    return _series_views(project, params['series'])


OPERATIONS = (
    Operation(
        id='project.import_article_model', title='Import Article Model', workspace='specify',
        summary='Read a measured model of a test article from its folder, and the ledger of its '
                'checks from a file when there is one. A model with no check on its own setup is '
                'not taken as current.',
        params=(Param('path', 'Model folder', 'string'),
                Param('ledger_path', 'Check ledger', 'string', default=''), NAME),
        outputs=('reading', 'table'), run=import_article_model),
    Operation(
        id='project.set_model_ledger', title='Update Model Checks', workspace='specify',
        summary='Take a longer check ledger for an article model, and list the derivations that '
                'rest on another check. What was measured does not change.',
        params=(MODEL, Param('path', 'Check ledger', 'string')),
        outputs=('reading', 'table'), run=set_model_ledger, edits=True),
    Operation(
        id='project.new_tailoring_policy', title='Sign Tailoring Policy', workspace='specify',
        summary='What an agent may lower without asking: the deepest notch, the widest, how many '
                'and the bands where none may be. It is signed by name. No value has a published '
                'source, so none is filled in.',
        params=(Param('by', 'Signed by', 'string'),
                Param('deepest_db', 'Deepest notch', 'number', unit='dB', min=0.0),
                Param('widest_octaves', 'Widest notch', 'number', unit='octaves', min=0.0),
                Param('most', 'Most notches', 'integer', min=0, step=1),
                Param('never', 'No notch in (Hz, "20-50, 300-320")', 'string', default=''),
                Param('basis', 'What the limits rest on', 'string', default=''), NAME),
        outputs=('reading',), run=new_tailoring_policy),
    Operation(
        id='project.tailor_specification', title='Tailor to Article', workspace='specify',
        summary='Attach an article model to a derivation, notch its specification at the '
                'article\'s resonances where a gauge would be over its limit, hold the drives to '
                'the station and predict the gauges, each as a step. An issued derivation gets its '
                'next revision; what was issued stays. No level is raised. ' + LIMITS_HELP,
        params=(Param('derivation', 'Derivation', 'enum',
                      options_from='objects:derivation_record'), MODEL, LEVEL, LIMITS, POLICY,
                TIME, NAME, Param('by', 'Started by', 'string', default='')),
        outputs=('reading', 'spectrum', 'table'), run=tailor_specification, edits=True),
    Operation(
        id=ATTACH, title='Attach Article Model', workspace='specify',
        summary='Name the article model a derivation is tailored to, by its hash, the level read '
                'and its last check. A model that is not current, or does not hold the '
                'specification\'s band, waits for a person.',
        params=(SPECIFICATION, MODEL, LEVEL, POLICY, INSIDE),
        outputs=('reading',), run=attach_article_model),
    Operation(
        id=NOTCHES, title='Notch at Resonances', workspace='specify',
        summary='A copy of the specification lowered at the article\'s resonances just enough to '
                'hold each limited gauge at its limit. A response over its limit elsewhere is '
                'said, and no notch is made for it. ' + LIMITS_HELP,
        params=(SPECIFICATION, MODEL, LEVEL, LIMITS, POLICY, NAME, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=tailor_notches, previews=True),
    Operation(
        id=FEASIBILITY, title='Check Station', workspace='specify',
        summary='The drives a specification takes on the article, through its model, against the '
                'station limits the model holds.',
        params=(SPECIFICATION, MODEL, LEVEL, TIME, POLICY, INSIDE),
        outputs=('reading', 'table'), run=tailor_feasibility, previews=True),
    Operation(
        id=RESPONSE, title='Predict Gauges', workspace='specify',
        summary='The response a specification gives at every gauge of the article, through its '
                'model, as densities marked as a prediction.',
        params=(SPECIFICATION, MODEL, LEVEL, NAME, POLICY, INSIDE),
        outputs=('reading', 'table'), run=tailor_response, previews=True),
    Operation(
        id='project.new_test_series', title='Make Test Series', workspace='specify',
        summary='The tests to run for a service life, one for each specification issued from it, '
                'in the order of its events. What nobody has said is left blank and listed.',
        params=(Param('environment', 'Environment', 'enum', options_from='objects:environment'),
                NAME, Param('title', 'Title', 'string', default=''),
                Param('notes', 'Notes', 'string', default='')),
        outputs=('table',), run=new_test_series),
    Operation(
        id='project.add_series_test', title='Add Test to Series', workspace='specify',
        summary='Add a test of the last revision issued of a specification to a series: on which '
                'axis, at which levels in order, against which article model, and what passes. A '
                'level is in dB from the specification, "-12: 60, -6: 60, 0: 600" with its '
                'seconds, and never above 0.',
        params=(SERIES, Param('specification', 'Issued specification', 'enum',
                              options_from='objects:specification|shock_specification|'
                                           'transient_specification|sine_sweep_specification|psd'),
                NAME, Param('article_model', 'Article model', 'enum', default='',
                            options_from='objects:article_model'), LEVEL, *SAID),
        outputs=('table',), run=add_series_test, edits=True),
    Operation(
        id='project.edit_series_test', title='Edit Test of Series', workspace='specify',
        summary='Change what is said of a test, its name or its place. What is blank stays as it '
                'is.',
        params=(SERIES, TEST, *SAID, Param('new_name', 'New name', 'string', default=''),
                Param('before', 'Place before', 'string', default='')),
        outputs=('table',), run=edit_series_test, edits=True),
    Operation(
        id='project.remove_series_test', title='Remove Test of Series', workspace='specify',
        summary='Take a test out of a series. Its specification stays.',
        params=(SERIES, TEST), outputs=('table',), run=remove_series_test, edits=True),
    Operation(
        id='project.test_series', title='Test Series', workspace='specify',
        summary='The tests of a series in order, what nobody has said of each yet, and what '
                'changed since it was added.',
        params=(SERIES,), outputs=('table',), run=test_series),
)
