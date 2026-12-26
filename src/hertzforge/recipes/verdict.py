"""Running a recipe and judging it: the verdict and its evidence, decided by code alone.

`run_recipe` reads the run folders a recipe names (read-only, `data.read`), runs its operations
(`checks`) and applies each criterion to each row it applies to. A check passes or fails on the
numbers; a check that cannot be made (the row lacks the measure, or the operation could not
measure the run) is not judged, with the reason. The verdict is:

- `fail` when any check failed;
- `not_judged` when none failed but one could not be judged, none was made, or the recipe waits;
- `pass` when every check was made and passed.

The result is compact, for an agent to read whole: the verdict, the counts, the recipe and the
data it judged, then each check as one small object (failures and unjudged checks first),
numbers rounded to `DIGITS` significant digits, at most `max_checks` of them with the count of
the rest. No arrays, no samples.

The parameters it was judged with are in it whole, and `departures` names each that departs
from the recipe's default (`recipes.judged_parameters`). `limits` says how the pass criteria
stand against the recipe's: `as_recipe`, `tightened`, or `loosened` (a run may loosen a limit
only within the range the recipe declares for it), and a loosened limit is named in `reasons`
as well, so a pass on looser limits says so in the verdict itself.

A verdict carries a seal: an HMAC the service that judged it makes with a key of its own, so a
report (`templates.render`) is made only from a verdict as the service gave it, not one an
agent wrote or changed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import checks, data
from . import recipe as recipes

#: significant digits a number keeps in a verdict
DIGITS = 5
#: the most checks a verdict lists by default
MAX_CHECKS = 64
#: the most checks whose reason is among a verdict's `reasons`
MAX_REASONS = 6
#: who judges: code, by this package
JUDGED_BY = 'hertzforge.recipes (code)'

#: this process's key for sealing verdicts
_KEY = secrets.token_bytes(32)


def _round(value: Any) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float(f'{value:.{DIGITS}g}')
    if isinstance(value, list):
        return [_round(v) for v in value]
    if isinstance(value, dict):
        return {k: _round(v) for k, v in value.items()}
    return value


def _limit(limit: Any, parameters: Mapping[str, Any]) -> Any:
    if isinstance(limit, str) and limit.startswith('$'):
        return parameters[limit[1:]]
    return limit


def _passes(test: str, value: float, limit: Any) -> bool:
    if test == 'at_least':
        return value >= float(limit)
    if test == 'at_most':
        return value <= float(limit)
    if test == 'within':
        return float(limit[0]) <= value <= float(limit[1])
    return value == float(limit)


def _op_params(params: Mapping[str, Any], parameters: Mapping[str, Any]) -> dict[str, Any]:
    return {k: parameters[v[1:]] if isinstance(v, str) and v.startswith('$') else v
            for k, v in params.items()}


def seal(verdict: Mapping[str, Any]) -> str:
    """The verdict's seal: an HMAC of its members but `seal`, keyed for this process."""
    body = json.dumps({k: v for k, v in verdict.items() if k != 'seal'}, sort_keys=True,
                      separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return hmac.new(_KEY, body, hashlib.sha256).hexdigest()


def sealed(verdict: Any) -> bool:
    """Whether `verdict` is one this service judged, unchanged."""
    return (isinstance(verdict, Mapping) and isinstance(verdict.get('seal'), str)
            and hmac.compare_digest(verdict['seal'], seal(verdict)))


def run_recipe(recipe_id: Any, version: Any, run: Any, parameters: Any = None,
               inputs: Any = None, *, digest: Any = None, max_checks: int = MAX_CHECKS,
               saved: Path | None = None, project: Any = None) -> dict[str, Any]:
    """Run recipe `recipe_id` at `version` on the run folder `run`, with `parameters` and the
    other run folders `inputs` names; the verdict with its evidence. `digest`, when given, must
    be the recipe's. A recipe that judges a project takes its file as `run`, or with none
    `project`, the one open. RecipeError, LookupError or data.RunDataError for a request that cannot be
    run as asked (no verdict is made)."""
    if isinstance(version, bool) or not isinstance(version, int):
        raise recipes.RecipeError('a recipe is run at a version, a whole number')
    recipe = recipes.find(recipe_id, version, saved)
    if digest is not None and digest != recipe.digest:
        raise recipes.RecipeError(f'{recipe.id} version {recipe.version} has the digest '
                                  f'{recipe.digest}, not {digest}')
    merged, departures = recipes.judged_parameters(recipe, parameters)
    kinds = {d['kind'] for d in departures}
    inputs = dict(inputs or {})
    declared = {i['name']: i for i in recipe.body['inputs']}
    unknown = sorted(set(inputs) - set(declared) - {'run'})
    if unknown:
        raise recipes.RecipeError(f'{recipe.id} reads no input {", ".join(map(repr, unknown))}')
    inputs['run'] = run
    for name, one in declared.items():
        if one.get('required', True) and not inputs.get(name) \
                and not (one['kind'] == 'project_file' and project is not None):
            what = 'run folder' if one['kind'] == 'run_folder' else 'project file'
            raise recipes.RecipeError(f'{recipe.id} needs the {what} {name!r}')
    out: dict[str, Any] = {
        'recipe': {'id': recipe.id, 'version': recipe.version, 'digest': recipe.digest,
                   'title': recipe.body['title']},
        'judged_by': JUDGED_BY,
        'parameters': _round(merged),
        'departures': _round(departures),
        'limits': ('loosened' if 'loosened' in kinds else 'tightened' if 'tightened' in kinds
                   else 'as_recipe'),
    }
    loosened = [f'{d["name"]} {d["default"]} -> {d["given"]}' for d in departures
                if d['kind'] == 'loosened']
    if not recipe.ready:
        out.update({'verdict': 'not_judged', 'counts': {'passed': 0, 'failed': 0,
                                                       'not_judged': 0},
                    'reasons': [f'the recipe waits on {recipe.body["waits_on"]}'],
                    'data': None, 'facts': [], 'checks': []})
        out['seal'] = seal(out)
        return out
    max_seconds = merged.get('max_seconds', 120.0)
    read: dict[str, Any] = {}
    for name, path in inputs.items():
        if declared.get(name, {}).get('kind') == 'project_file':
            read[name] = data.read_project(str(path) if path else None, project)
        elif path:
            read[name] = data.read(str(path), max_seconds=float(max_seconds))
    main = read.pop('run')
    out['data'] = main.reference()
    found: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    reasons: list[str] = []
    rows: list[checks.Row] = []
    for step in recipe.body['operations']:
        try:
            measured = checks.OPERATIONS[step['op']](main, _op_params(step.get('params', {}),
                                                                      merged), read)
        except checks.CheckError as error:
            reasons.append(f'{step["op"]}: {error}')
            continue
        facts.append({'op': step['op'], **_round(measured.facts)})
        rows.extend(measured.rows)
    for criterion in recipe.body['criteria']:
        limit = _limit(criterion['limit'], merged)
        for row in rows:
            if row.group not in criterion['applies_to']:
                continue
            check: dict[str, Any] = {
                'criterion': criterion['id'], 'channel': row.channel, 'label': row.label,
                'measure': criterion['measure'], 'test': criterion['test'],
                'limit': _round(limit if not isinstance(limit, int) else float(limit))}
            value = row.measures.get(criterion['measure'])
            if value is None and criterion.get('optional'):
                # a row the measure is not for is left out; one that says why it has none is
                # listed as not checked, which neither passes nor holds the verdict back
                why = row.why.get(criterion['measure'])
                if why is None:
                    continue
                check.update({'result': 'not_checked', 'why': why})
                if row.data:
                    check['context'] = _round(row.data)
                found.append(check)
                continue
            if value is None:
                check['result'] = criterion.get('undetermined', 'not_judged')
                check['why'] = row.why.get(criterion['measure'],
                                           f'{criterion["measure"]} was not measured')
            else:
                check['measured'] = _round(float(value))
                check['result'] = 'pass' if _passes(criterion['test'], float(value),
                                                    limit) else 'fail'
                if check['result'] == 'fail' and criterion['measure'] in row.why:
                    check['why'] = row.why[criterion['measure']]
            if row.data:
                check['context'] = _round(row.data)
            found.append(check)
    counts = {k: sum(1 for c in found if c['result'] == k)
              for k in ('pass', 'fail', 'not_judged', 'not_checked')}
    if counts['fail']:
        verdict = 'fail'
    elif counts['not_judged'] or reasons or not counts['pass']:
        verdict = 'not_judged'
        if not counts['pass'] and not reasons:
            reasons.append('no criterion applied to any channel of this run')
    else:
        verdict = 'pass'
    # after the verdict is decided: these say why it is what it is, and decide nothing
    texts = {c['id']: c['text'] for c in recipe.body['criteria']}
    held = [each for wanted in ('fail', 'not_judged') for each in found
            if each['result'] == wanted and each.get('why')]
    said = list(dict.fromkeys(
        f'{"Not met" if each["result"] == "fail" else "Not judged"}: {texts[each["criterion"]]} '
        f'{each["label"]}: {each["why"]}' for each in held))
    reasons += said[:MAX_REASONS]
    if len(said) > MAX_REASONS:
        reasons.append(f'and {len(said) - MAX_REASONS} more, among the checks')
    if loosened:
        reasons.insert(0, 'judged against pass criteria loosened from the recipe\'s (or '
                          'parameters given the way that weakens it), within what it allows: '
                          f'{"; ".join(loosened)}')
    order = {'fail': 0, 'not_judged': 1, 'not_checked': 2, 'pass': 3}
    found.sort(key=lambda c: order[c['result']])
    out.update({'verdict': verdict,
                'counts': {'passed': counts['pass'], 'failed': counts['fail'],
                           'not_judged': counts['not_judged'],
                           'not_checked': counts['not_checked']},
                'reasons': reasons,
                'criteria': [{'id': c['id'], 'text': c['text']}
                             for c in recipe.body['criteria']],
                'facts': facts,
                'checks': found[:max(0, int(max_checks))]})
    if len(found) > len(out['checks']):
        out['more_checks'] = len(found) - len(out['checks'])
    out['seal'] = seal(out)
    return out
