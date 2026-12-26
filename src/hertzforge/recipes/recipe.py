"""The recipe file format (`hertzforge-recipe/1`), its digest, and where recipes are kept.

A recipe is a JSON object:

- `format`: "hertzforge-recipe/1"; `id`: a dotted name ("setup.in_axis_polarity"); `version`: a
  whole number from 1; `title` and `summary`: words for a person;
- `status`: "ready", or "waits" with `waits_on` saying what it waits for (it is listed and
  refused to run);
- `inputs`: the run folders it reads: `run` always, and any other by name (`reference_run`),
  each `{"name", "kind", "required"}`, the kind `run_folder`, or `project_file` for a recipe
  that judges a derivation in a project (its `run` is then the project file, or left out for the
  project open on the connection);
- `parameters`: each parameter's default; a run may give any of them, and no other;
- `ranges` (optional): `{name: [low, high]}`, the values a run may give a parameter. A run may
  tighten a criterion's limit freely; it may loosen one only within the limit's range, and a
  recipe that declares none for it refuses the looser value. A parameter that is not a limit
  may be given any value of its kind, within its range when it has one. Every value that departs
  from the default is named in the verdict (`departures`), and a loosened limit says so;
- `weakens` (optional): `{name: "up" | "down" | "either"}`, for a parameter that is not a limit,
  the direction in which a value other than the default weakens the check; and `neutral`
  (optional): the parameters a run may change without weakening it (a channel the lab names).
  A parameter that is not a limit, not neutral, departs from its default as `loosened` unless it
  moves against the direction `weakens` gives (then `tightened`); one that `weakens` does not
  name weakens in either direction. A loosened parameter counts as a loosened limit does;
- `operations`: what it measures, in order: `{"op", "params"}`, the op one of
  `checks.OPERATIONS`, a param value "$name" taking the recipe parameter `name`;
- `criteria`: how the numbers are judged: `{"id", "measure", "test", "limit", "applies_to",
  "text"}`, `test` one of at_least, at_most, within (limit [low, high]) and equals, the limit a
  number, a pair or "$name", `applies_to` the row groups it judges, and `optional` true for a
  measure some rows do not have (a row without it is listed as not checked, not as unjudged),
  and `undetermined` "fail" for a criterion whose check fails, not goes unjudged, when the
  measure cannot be read on a row (a sign that cannot be read is not a sign that passed).

The digest is the SHA-256 of the recipe's canonical JSON (keys sorted, no spaces, without a
`digest` member). Recipes are kept in two places: the ones Hertzforge ships (`builtin/`) and the
ones a station saves (`recipes/` in the data folder, `<id>/v<version>.json`). A version once
kept is never written again: a changed recipe is a new version. A shipped recipe's id is the
package's: a station saves its own recipes under ids of their own, and a saved file under a
shipped id is left out, so no saved version stands in for a shipped one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hertzforge.io.strict_json import NUMBER, holdable, read

from . import checks

FORMAT = 'hertzforge-recipe/1'
TESTS = ('at_least', 'at_most', 'within', 'equals')
STATUSES = ('ready', 'waits')
#: what an input is: a run's folder, or a project
INPUT_KINDS = ('run_folder', 'project_file')
KNOWN = ('format', 'id', 'version', 'title', 'summary', 'status', 'waits_on', 'inputs',
         'parameters', 'ranges', 'weakens', 'neutral', 'operations', 'criteria')
#: the directions in which a parameter that is not a limit weakens a check
DIRECTIONS = ('up', 'down', 'either')
#: what a criterion does with a row whose measure cannot be read
UNDETERMINED = ('not_judged', 'fail')
ID = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$')
BUILTIN = Path(__file__).resolve().parent / 'builtin'


class RecipeError(ValueError):
    """A recipe that is not the format, or one that cannot be found or kept, with the reason."""


def canonical(value: Mapping[str, Any]) -> bytes:
    """A recipe's canonical JSON: its members but `digest`, keys sorted, no spaces."""
    return json.dumps({k: v for k, v in value.items() if k != 'digest'}, sort_keys=True,
                      separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def digest(value: Mapping[str, Any]) -> str:
    """A recipe's digest: the SHA-256 of its canonical JSON, as hex."""
    return hashlib.sha256(canonical(value)).hexdigest()


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and not NUMBER.wrong(value))


@dataclass(frozen=True)
class Recipe:
    """A checked recipe: its body as kept, its digest, and whether it ships with the package."""
    body: dict[str, Any]
    digest: str
    builtin: bool

    @property
    def id(self) -> str:
        """The recipe's id."""
        return self.body['id']

    @property
    def version(self) -> int:
        """The recipe's version."""
        return self.body['version']

    @property
    def ready(self) -> bool:
        """Whether the recipe can be run (it does not wait on anything)."""
        return self.body['status'] == 'ready'

    def to_json(self) -> dict[str, Any]:
        """The recipe whole, as `recipe.get` answers it."""
        return {**self.body, 'digest': self.digest, 'builtin': self.builtin}

    def entry(self) -> dict[str, Any]:
        """The recipe as `recipe.list` names it."""
        out = {'id': self.id, 'version': self.version, 'title': self.body['title'],
               'status': self.body['status'], 'digest': self.digest, 'builtin': self.builtin,
               'inputs': [i['name'] for i in self.body['inputs']]}
        if self.body.get('waits_on'):
            out['waits_on'] = self.body['waits_on']
        return out


def _limit_ok(limit: Any, test: str, parameters: Mapping[str, Any]) -> bool:
    if isinstance(limit, str) and limit.startswith('$'):
        return limit[1:] in parameters
    if test == 'within':
        return (isinstance(limit, list) and len(limit) == 2 and all(map(_is_number, limit))
                and limit[0] <= limit[1])
    return _is_number(limit)


def check(body: Any) -> dict[str, Any]:
    """`body` as a recipe, every member checked; RecipeError names the first fault."""
    if not isinstance(body, dict):
        raise RecipeError('a recipe is a JSON object')
    try:
        holdable(body)
    except ValueError as error:
        raise RecipeError(f'the recipe cannot be taken: {error}') from None
    body = {k: v for k, v in body.items() if k not in ('digest', 'builtin')}
    extra = sorted(set(body) - set(KNOWN))
    if extra:
        raise RecipeError(f'a recipe has no member {", ".join(map(repr, extra))}')
    if body.get('format') != FORMAT:
        raise RecipeError(f'a recipe\'s format is {FORMAT!r}')
    if not isinstance(body.get('id'), str) or not ID.match(body['id']):
        raise RecipeError('a recipe\'s id is a dotted lowercase name, such as "setup.polarity"')
    version = body.get('version')
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise RecipeError('a recipe\'s version is a whole number from 1')
    for key in ('title', 'summary'):
        if not isinstance(body.get(key), str) or not body[key].strip():
            raise RecipeError(f'a recipe has a {key} in words')
    if body.get('status') not in STATUSES:
        raise RecipeError(f'a recipe\'s status is one of {", ".join(STATUSES)}')
    if body['status'] == 'waits' and not (isinstance(body.get('waits_on'), str)
                                          and body['waits_on'].strip()):
        raise RecipeError('a recipe that waits says what it waits on (waits_on)')
    inputs = body.get('inputs')
    if not isinstance(inputs, list) or not inputs:
        raise RecipeError('a recipe lists its inputs')
    names = []
    for one in inputs:
        if (not isinstance(one, dict) or set(one) - {'name', 'kind', 'required'}
                or not isinstance(one.get('name'), str) or one.get('kind') not in INPUT_KINDS
                or not isinstance(one.get('required', True), bool)):
            raise RecipeError('an input is {"name", "kind", "required"}, the kind one of '
                              + ', '.join(INPUT_KINDS))
        names.append(one['name'])
    if names[0] != 'run' or len(set(names)) != len(names):
        raise RecipeError('a recipe\'s first input is "run", and no input is named twice')
    parameters = body.get('parameters')
    if not isinstance(parameters, dict):
        raise RecipeError('a recipe\'s parameters are an object of defaults')
    ranges = body.get('ranges', {})
    if not isinstance(ranges, dict):
        raise RecipeError('a recipe\'s ranges are an object: {name: [low, high]}')
    for name, span in ranges.items():
        if name not in parameters:
            raise RecipeError(f'ranges names {name!r}, which is not a parameter')
        default = parameters[name]
        if not (isinstance(span, list) and len(span) == 2 and all(map(_is_number, span))
                and span[0] <= span[1]):
            raise RecipeError(f'the range of {name!r} is [low, high]')
        values = default if isinstance(default, list) else [default]
        if not all(_is_number(v) and span[0] <= v <= span[1] for v in values):
            raise RecipeError(f'the range of {name!r} holds its default')
    operations = body.get('operations')
    if not isinstance(operations, list):
        raise RecipeError('a recipe\'s operations are a list')
    if body['status'] == 'ready' and not operations:
        raise RecipeError('a ready recipe names at least one operation')
    for one in operations:
        if not isinstance(one, dict) or set(one) - {'op', 'params'}:
            raise RecipeError('an operation is {"op", "params"}')
        if not isinstance(one.get('op'), str) or one['op'] not in checks.OPERATIONS:
            raise RecipeError(f'no operation {one.get("op")!r}; the operations are '
                              f'{", ".join(checks.OPERATIONS)}')
        params = one.get('params', {})
        if not isinstance(params, dict):
            raise RecipeError(f'{one["op"]} params are an object')
        for value in params.values():
            if isinstance(value, str) and value.startswith('$') and value[1:] not in parameters:
                raise RecipeError(f'{one["op"]} takes {value}, which is not a parameter')
    criteria = body.get('criteria')
    if not isinstance(criteria, list) or (body['status'] == 'ready' and not criteria):
        raise RecipeError('a ready recipe lists its pass criteria')
    seen = set()
    for one in criteria:
        if not isinstance(one, dict) or set(one) - {'id', 'measure', 'test', 'limit',
                                                    'applies_to', 'text', 'optional',
                                                    'undetermined'}:
            raise RecipeError('a criterion is {"id", "measure", "test", "limit", '
                              '"applies_to", "text", "optional", "undetermined"}')
        if not isinstance(one.get('id'), str) or one['id'] in seen:
            raise RecipeError('each criterion has an id of its own')
        seen.add(one['id'])
        if not isinstance(one.get('measure'), str) or one.get('test') not in TESTS:
            raise RecipeError(f'criterion {one["id"]}: a measure and a test '
                              f'({", ".join(TESTS)})')
        if not _limit_ok(one.get('limit'), one['test'], parameters):
            raise RecipeError(f'criterion {one["id"]}: its limit does not suit "{one["test"]}"')
        groups = one.get('applies_to')
        if not isinstance(groups, list) or not groups or not all(isinstance(g, str)
                                                                  for g in groups):
            raise RecipeError(f'criterion {one["id"]}: applies_to lists row groups')
        if not isinstance(one.get('text'), str) or not one['text'].strip():
            raise RecipeError(f'criterion {one["id"]}: says in words what it asks')
        if not isinstance(one.get('optional', False), bool):
            raise RecipeError(f'criterion {one["id"]}: optional is true or false')
        if one.get('undetermined', 'not_judged') not in UNDETERMINED:
            raise RecipeError(f'criterion {one["id"]}: undetermined is one of '
                              f'{", ".join(UNDETERMINED)}')
    limits = _limit_names(criteria)
    weakens = body.get('weakens', {})
    neutral = body.get('neutral', [])
    if not isinstance(weakens, dict) or not all(isinstance(v, str) and v in DIRECTIONS for v in weakens.values()):
        raise RecipeError(f'a recipe\'s weakens is an object: {{name: one of '
                          f'{", ".join(DIRECTIONS)}}}')
    if not isinstance(neutral, list) or not all(isinstance(n, str) for n in neutral):
        raise RecipeError('a recipe\'s neutral lists parameter names')
    for name in [*weakens, *neutral]:
        if name not in parameters:
            raise RecipeError(f'weakens or neutral names {name!r}, which is not a parameter')
        if name in limits:
            raise RecipeError(f'{name!r} is a criterion\'s limit; how a limit weakens is its '
                              'test\'s')
    if set(weakens) & set(neutral):
        raise RecipeError('a parameter is in weakens or in neutral, not both')
    return body


def _limit_names(criteria: Any) -> set[str]:
    """The parameters a criterion takes as its limit."""
    return {c['limit'][1:] for c in criteria if isinstance(c, dict)
            and isinstance(c.get('limit'), str) and c['limit'].startswith('$')}


def _load(path: Path, builtin: bool) -> Recipe:
    try:
        raw = read(path, RecipeError)
    except OSError as error:
        raise RecipeError(f'{path} cannot be read as a recipe: '
                          f'{(error.strerror or "it does not open").lower()}') from None
    except RecipeError as error:
        raise RecipeError(f'{path} cannot be read as a recipe: {error}') from None
    try:
        body = check(raw)
    except RecipeError as error:
        raise RecipeError(f'{path}: {error}') from None
    return Recipe(body, digest(body), builtin)


def saved_folder() -> Path:
    """Where a station keeps its own recipes: `recipes` in the data folder."""
    from hertzforge.io.data_folder import data_root
    return Path(data_root()) / 'recipes'


def every(saved: Path | None = None) -> list[Recipe]:
    """Every recipe there is, the shipped ones first, by id and version. A saved file that is
    not a recipe is left out (`problems` says which)."""
    return _every(saved)[0]


def _every(saved: Path | None) -> tuple[list[Recipe], list[str]]:
    out = [_load(p, True) for p in sorted(BUILTIN.glob('*.json'))]
    shipped = {r.id for r in out}
    problems = []
    folder = saved if saved is not None else saved_folder()
    if folder.is_dir():
        for path in sorted(folder.glob('*/v*.json')):
            try:
                one = _load(path, False)
            except RecipeError as error:
                problems.append(str(error))
                continue
            if path.parent.name != one.id or path.name != f'v{one.version}.json':
                problems.append(f'{path} holds {one.id} version {one.version}, not what its '
                                'name says')
                continue
            if one.id in shipped:
                problems.append(f'{path} takes the id of a recipe Hertzforge ships '
                                f'({one.id}); a station\'s recipe has an id of its own')
                continue
            if any(r.id == one.id and r.version == one.version for r in out):
                problems.append(f'{path} is a second {one.id} version {one.version}')
                continue
            out.append(one)
    out.sort(key=lambda r: (r.id, r.version))
    return out, problems


def problems(saved: Path | None = None) -> list[str]:
    """Why each kept recipe file that could not be read was left out."""
    return _every(saved)[1]


def find(recipe_id: Any, version: Any = None, saved: Path | None = None) -> Recipe:
    """The recipe `recipe_id` at `version` (the highest when None)."""
    if not isinstance(recipe_id, str):
        raise RecipeError('a recipe is named by its id')
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)):
        raise RecipeError('a recipe version is a whole number')
    found = [r for r in every(saved) if r.id == recipe_id]
    if not found:
        raise LookupError(f'no recipe {recipe_id!r}; recipe.list names the ones there are')
    if version is None:
        return found[-1]
    one = next((r for r in found if r.version == version), None)
    if one is None:
        raise LookupError(f'recipe {recipe_id!r} has no version {version}; it has '
                          f'{", ".join(str(r.version) for r in found)}')
    return one


def shipped_ids() -> set[str]:
    """The ids of the recipes Hertzforge ships."""
    return {_load(p, True).id for p in BUILTIN.glob('*.json')}


def save(body: Any, saved: Path | None = None) -> Recipe:
    """Keep a new recipe, or a new version of one; refused for a version already kept."""
    body = check(body)
    folder = saved if saved is not None else saved_folder()
    if body['id'] in shipped_ids():
        raise RecipeError(f'{body["id"]} is a recipe Hertzforge ships; a station\'s recipe is '
                          'saved under an id of its own')
    if any(r.id == body['id'] and r.version == body['version'] for r in every(folder)):
        raise RecipeError(f'{body["id"]} version {body["version"]} is kept already; a changed '
                          'recipe is a new version')
    where = folder / body['id']
    where.mkdir(parents=True, exist_ok=True)
    path = where / f'v{body["version"]}.json'
    text = json.dumps(body, indent=1, ensure_ascii=False) + '\n'
    from ..io.atomic import asked_first

    asked_first()                       # in the station's own folder, by its id and version
    # exclusive: a version is never written twice, even by two savers at once
    try:
        with open(path, 'x', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        raise RecipeError(f'{body["id"]} version {body["version"]} is kept already; a changed '
                          'recipe is a new version') from None
    return Recipe(body, digest(body), False)


def merged_parameters(recipe: Recipe, given: Any) -> dict[str, Any]:
    """The recipe's parameters with those a run gives; RecipeError for one it has not, or one
    it may not give (`judged_parameters`)."""
    return judged_parameters(recipe, given)[0]


def judged_parameters(recipe: Recipe, given: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The recipe's parameters with those a run gives, and each departure from the recipe's
    defaults: `{"name", "default", "given", "kind"}`, `kind` `tightened` or `loosened` for a
    criterion's limit, and for any other parameter as the recipe's `weakens` says (`loosened`
    when it does not say), `changed` only for a parameter the recipe calls `neutral`. RecipeError for a parameter the recipe
    has not, a value of the wrong kind, one outside the parameter's range, or a limit loosened
    where the recipe declares no range for it."""
    if given is None:
        given = {}
    if not isinstance(given, Mapping):
        raise RecipeError('a run\'s parameters are an object')
    defaults = recipe.body['parameters']
    ranges = recipe.body.get('ranges', {})
    unknown = sorted(set(given) - set(defaults))
    if unknown:
        raise RecipeError(f'{recipe.id} has no parameter {", ".join(map(repr, unknown))}; it '
                          f'takes {", ".join(map(repr, defaults)) or "none"}')
    tests: dict[str, list[str]] = {}
    for criterion in recipe.body['criteria']:
        limit = criterion['limit']
        if isinstance(limit, str) and limit.startswith('$'):
            tests.setdefault(limit[1:], []).append(criterion['test'])
    out = dict(defaults)
    departures = []
    for name, value in given.items():
        default = defaults[name]
        if _is_number(default) and not _is_number(value):
            raise RecipeError(f'parameter {name!r} is a number')
        if isinstance(default, list) and not (
                isinstance(value, list) and len(value) == len(default)
                and all(map(_is_number, value))):
            raise RecipeError(f'parameter {name!r} is a list of {len(default)} numbers')
        if isinstance(default, dict) and not isinstance(value, Mapping):
            raise RecipeError(f'parameter {name!r} is an object')
        out[name] = value
        if value == default:
            continue
        span = ranges.get(name)
        if span is not None and not all(span[0] <= v <= span[1] for v in
                                        (value if isinstance(value, list) else [value])):
            raise RecipeError(f'{recipe.id} takes {name!r} from {span[0]:g} to {span[1]:g}; '
                              f'{value} is outside that')
        if name in tests:
            looser = any(_looser(test, default, value) for test in tests[name])
            if looser and span is None:
                raise RecipeError(
                    f'{value} for {name!r} loosens a pass criterion of {recipe.id} from its '
                    f'{default}, and the recipe gives that limit no range; a limit may be '
                    'tightened, or a recipe with a range for it saved')
            kind = 'loosened' if looser else 'tightened'
        else:
            kind = _parameter_kind(recipe.body, name, default, value)
        departures.append({'name': name, 'default': default, 'given': value, 'kind': kind})
    return out, departures


def _parameter_kind(body: Mapping[str, Any], name: str, default: Any, value: Any) -> str:
    """How a value other than the default of a parameter that is not a limit stands: `changed`
    for a neutral one, else `loosened`, or `tightened` when it moves against the direction in
    which the recipe says it weakens."""
    if name in body.get('neutral', []):
        return 'changed'
    way = body.get('weakens', {}).get(name, 'either')
    if way != 'either' and _is_number(default) and _is_number(value):
        return 'loosened' if (value > default if way == 'up' else value < default) \
            else 'tightened'
    return 'loosened'


def _looser(test: str, default: Any, value: Any) -> bool:
    """Whether `value` passes more than `default` does as a limit of `test`."""
    if test == 'at_least':
        return not (_is_number(default) and _is_number(value)) or value < default
    if test == 'at_most':
        return not (_is_number(default) and _is_number(value)) or value > default
    if test == 'within':
        if not (isinstance(default, list) and isinstance(value, list)):
            return True
        return value[0] < default[0] or value[1] > default[1]
    return value != default
