---
name: hertzforge-run-analysis
description: Judge a finished Hertzforge run with a recipe on the analysis service as an agent client. Find the run folder, pick a built-in or saved recipe, run it, check the verdict is genuine, and report it with its evidence. The verdict is judged by the service's code, never by you. Use after a run ends, or when a person asks whether a run met a check.
license: MIT
compatibility: A Hertzforge station with its agent seat turned on. The analysis service is reached on its own agent listener (the control listener's port plus one) with the hertzforge Python client, or the MCP adapter started with `--service analysis`.
---

# Analyse a Run

Read the `hertzforge-station-agent` skill first: its hard rules hold here. The recipes that
ship are in [references/recipes.md](references/recipes.md), and the level each analysis method
needs in [references/analysis-methods.md](references/analysis-methods.md).

## Hard Rules

1. Never write a verdict, and never change one. The analysis service judges; you report what
   it said, word for word for `verdict` and `reasons`.
2. Never loosen a recipe's limit. Give only the parameters the person gave you. A loosened
   limit is named in the verdict and at the top of every report.
3. Never call a run passed when the verdict is `fail` or `not_judged`.
4. Quote a verdict only after `recipe.verify` answers `genuine` true.
5. Recipes read run folders. Never edit, move or delete a run folder.

## 1. Reach the Analysis Service

1. Connect to the analysis service's agent listener with your own certificate:
   `SyncClient("wss://<station>:<port>/", service="analysis", cert=..., key=...,
   server_cert=...)`. The port is one above the control service's agent listener.
2. The analysis service follows your seat on the control service. `recipe.list` and
   `recipe.get` only read. `recipe.run` needs the seat at level 1 or more.
3. Refusals use the same reasons as the control service: see the `hertzforge-station-agent`
   skill.

## 2. Find the Run Folder

1. On the control service, call `run.outcome` with `{"module":"<module>"}`. Its `folder` is
   the run folder. Wait until `complete` is true.
2. The path must be inside the station's data folder (`runs.data_folder` names it).
   Otherwise it is refused `path_outside_data_root`.

## 3. Pick the Recipe

1. Call `recipe.list`. Use the recipe the person named, by `id` and `version`.
2. With no recipe named, do not choose one that judges something else. Ask the person.
3. `status` `waits` means it answers `not_judged` until what it waits on exists.
4. Read its inputs and parameters with `recipe.get` `{"id":"...","version":1}`. Keep its
   `digest`.

## 4. Run It

1. Call `recipe.run` with `{"id":"...","version":1,"digest":"...","run":"<folder>"}`, plus
   `inputs` (other run folders, such as the run before) and `parameters` only as the recipe
   needs and the person gave.
2. The answer is the verdict: `verdict` (`pass`, `fail` or `not_judged`), `counts`, `reasons`,
   `criteria`, `limits`, `departures`, `data` and `checks`.
3. Call `recipe.verify` with `{"verdict":{...}}`, the verdict as it came. Quote it only when
   `genuine` is true.

## 5. Report

1. Give `verdict`, `limits` (`as_recipe`, `tightened` or `loosened`) and `reasons` as they
   are. Name the recipe's `id`, `version` and the run `folder`.
2. For evidence, give the failing `checks` first: each one's channel, `measured`, `test`,
   `limit` and `result`. `more_checks` counts the checks not listed.
3. `departures` names each parameter given other than the recipe's default. Say each one.
4. For a written report call `recipe.report` with the verdict. Any narrative you add is marked
   as your words, not part of the verdict.
5. With the seat, record that you judged it with `run.note`
   (`{"action":"recipe_verdict","fields":{"id":"...","verdict":"..."}}`).

## The Run's Own Outcome

`run.outcome` also carries, in `end.outcome`, the controller's own summary of the run: its
`reason` and `all_within` against the run's tolerances. That is the run's end, not a recipe's
verdict. Report both when both are asked for, and never mix them.
