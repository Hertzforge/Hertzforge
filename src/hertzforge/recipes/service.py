"""`recipe.*`: the analysis service's requests for recipes, verdicts and report templates.

- `recipe.list`: every recipe (id, version, title, status, digest, inputs);
- `recipe.get` `{id, version?}`: one recipe whole (the highest version when none is named);
- `recipe.run` `{id, version, run, inputs?, parameters?, digest?, max_checks?}`: the recipe run
  on the run folder `run` (and the other run folders `inputs` names), read-only; the verdict
  with its evidence (`verdict.run_recipe`). A recipe that judges a project takes its file as
  `run`, or no `run` for the project open on the connection. The call a sequence's confirm step makes;
- `recipe.save` `{recipe}`: a new recipe, or a new version of one, kept in the data folder;
- `recipe.templates`: the report templates;
- `recipe.report` `{verdict, template?, narrative?}`: a verdict this service judged, laid out by
  a template as Markdown; the narrative is the caller's words, marked as such;
- `recipe.verify` `{verdict}`: whether the verdict is one this service judged, unchanged (its
  seal is genuine): `{"genuine"}`. The control service asks it of every confirm step's verdict.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..service.protocol import bad_request, not_found, refused
from . import data, templates, verdict
from . import recipe as recipes

RECIPE_METHODS = ('recipe.list', 'recipe.get', 'recipe.run', 'recipe.save', 'recipe.templates',
                  'recipe.report', 'recipe.verify')

PARAMS = {'recipe.list': (), 'recipe.get': ('id', 'version'),
          'recipe.run': ('id', 'version', 'run', 'inputs', 'parameters', 'digest',
                         'max_checks'),
          'recipe.save': ('recipe',), 'recipe.templates': (),
          'recipe.report': ('verdict', 'template', 'narrative'),
          'recipe.verify': ('verdict',)}


def _only(params: Any, method: str) -> Mapping[str, Any]:
    if not isinstance(params, Mapping):
        raise bad_request(f'{method} params must be an object')
    allowed: Sequence[str] = PARAMS[method]
    extra = sorted(set(params) - set(allowed))
    if extra:
        raise bad_request(f'{method} takes {", ".join(map(repr, allowed)) or "no params"}; it '
                          f'has no {", ".join(map(repr, extra))}')
    return params


def request(method: str, params: Any, project: Any = None) -> dict[str, Any]:
    """Answer one `recipe.*` request; `project` is the one open on the connection."""
    params = _only(params, method)
    try:
        if method == 'recipe.list':
            return {'recipes': [r.entry() for r in recipes.every()],
                    'problems': recipes.problems()}
        if method == 'recipe.get':
            return {'recipe': recipes.find(params.get('id'), params.get('version')).to_json()}
        if method == 'recipe.run':
            if 'version' not in params:
                raise bad_request('recipe.run names the recipe\'s version')
            max_checks = params.get('max_checks', verdict.MAX_CHECKS)
            if isinstance(max_checks, bool) or not isinstance(max_checks, int) \
                    or max_checks < 0:
                raise bad_request('recipe.run "max_checks" is a whole number')
            inputs = params.get('inputs') or {}
            if not isinstance(inputs, Mapping) or not all(isinstance(v, str)
                                                          for v in inputs.values()):
                raise bad_request('recipe.run "inputs" maps an input\'s name to a run folder')
            return verdict.run_recipe(params.get('id'), params.get('version'), params.get('run'),
                                      params.get('parameters'), inputs,
                                      digest=params.get('digest'), max_checks=max_checks,
                                      project=project)
        if method == 'recipe.save':
            kept = recipes.save(params.get('recipe'))
            return {'id': kept.id, 'version': kept.version, 'digest': kept.digest}
        if method == 'recipe.templates':
            return {'templates': [{'id': t['id'], 'version': t['version'], 'title': t['title'],
                                   'institution': t['institution']['name']}
                                  for t in templates.every()]}
        given = params.get('verdict')
        if method == 'recipe.verify':
            if 'verdict' not in params:
                raise bad_request('recipe.verify takes the verdict to verify')
            return {'genuine': verdict.sealed(given)}
        if not verdict.sealed(given):
            raise refused('recipe.report takes a verdict as this service gave it; this one is '
                          'not, or was changed')
        narrative = params.get('narrative')
        if narrative is not None and not isinstance(narrative, str):
            raise bad_request('recipe.report "narrative" is text')
        template = templates.find(params.get('template'))
        return {'template': {'id': template['id'], 'version': template['version']},
                'format': 'markdown', 'text': templates.render(template, given, narrative)}
    except LookupError as error:
        raise not_found(str(error.args[0] if error.args else error)) from None
    except (recipes.RecipeError, data.RunDataError, templates.TemplateError) as error:
        raise refused(str(error)) from None
    except FileExistsError:
        raise refused('that recipe version was kept by another request at the same moment; a '
                      'changed recipe is a new version') from None
