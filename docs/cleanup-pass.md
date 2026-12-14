# The Cleanup Pass

Features land one pull request at a time, and each one is reviewed for what it adds. What a review
does not see is what a change left behind elsewhere: a function nobody calls any more, a second
copy of a computation the core already had, a docstring that described the code two changes ago. A
cleanup pass goes back over the code to find and remove those. This guide says what a pass looks
for, what it leaves alone, and how its pull requests are made. It is written for anyone running
one, a person or a coding agent.

A cleanup pass changes no behavior. Every value the package computes, every file it writes, every
message the services send and every refusal a user can meet is the same after the pass as before
it. The one exception is a fault found along the way, which is fixed as a bug fix is (see below).

## When to run one

- After a run of feature work, over the pull requests merged since the last pass.
- Before a release that follows a lot of new code.
- Over the whole tree, one area at a time, when no pass has covered it.

Each pass names its scope at the start: the pull requests it covers, or the areas of the tree.

## Areas

The whole tree is too large for one pull request. A pass over it goes area by area, each area its
own pull request, so each can be reviewed in one sitting:

| Area | Paths |
|---|---|
| Core | `src/hertzforge/core/`, split further by subject when it is large (modal fitting, spectra and densities, geometry, compliance, shapes) |
| Files | `src/hertzforge/io/` |
| Project | `src/hertzforge/project.py`, `src/hertzforge/demo/`, `src/hertzforge/__main__.py` |
| Service | `src/hertzforge/service/` |
| Reports | `src/hertzforge/report/` |
| Shell | `ui/src/lib/`, split by folder (viz, workspaces, report, tables, app, protocol) |
| Controller | `crates/`, `modules/`, `laws/`, outside the drive path |
| Tooling | `tools/`, `scripts/`, `desktop/packaging/` |
| Documents | `docs/`, `schema/PROTOCOL.md`, `README.md` |

Tests are cleaned with the code they test, in the same area.

## What a pass looks for

### Code nothing uses

A function, class, constant, parameter, branch or file that no code path reaches any more. A
dead-code finder may list candidates (`vulture` for Python, `ruff check --select ARG` for unused
parameters, `knip` for the shell), run once and not added as a dependency; the Rust compiler and
clippy already refuse dead code in the controller. A candidate is confirmed by searching the
whole tree for it: `src/`, `tests/`, `ui/`, `schema/`, `crates/`, `scripts/`, `tools/` and
`docs/`. Some uses do not show up as a call, so the search also covers:

- operations reached by their string id (`project.drive_points`), from the operation registry,
  the shell, the protocol schema and the golden frames;
- names reached through `getattr`, a dispatch table or a protocol method name;
- names exported in `hertzforge.__all__` and the public methods of those classes, which are the
  scripting surface;
- names that older `.hforge` files and saved journals call when they are opened or replayed.

Code that only its own test calls is unused, and goes with its test. A branch that can never be
taken (a guard that cannot be false, a case the caller already refused) is removed with its
reason stated in the pull request.

### The same thing written twice

The same computation, rule or constant in two places, whether both in Python, both in the shell,
or one in each. `AGENTS.md`, under "What review catches most often", names the computations that
exist once in the core; a second copy of one of them is replaced by a call. Where the copies are
in Python and the shell, the shell's copy goes and the shell displays what the service sends,
since the shell computes nothing.

When two copies did not agree, the pass decides which one was right, says so in the pull request,
and adds a test that pins the shared behavior and fails with the wrong copy restored. A copy
replaced by a call keeps the names of the keys the call returns, so the code that reads them still
applies.

### Words that no longer say what the code does

Module docstrings, function docstrings, comments, guides in `docs/`, `schema/PROTOCOL.md`, the
tables in `README.md`, and the text of refusals and messages a user reads. Each is corrected to
what the code does now. A claim that has no test either gets one or is reworded to what is tested.
A comment that only restates the code is removed.

### Code that can be shorter or faster

Code that does the same thing in fewer lines or less time: a loop NumPy can do as one operation,
two passes over the data that can be one, a helper that wraps a single call, a result computed on
every redraw that can be computed once. Shorter is kept only when it reads at least as clearly.
Faster is kept only where a person waits on it (`PRINCIPLES.md`, 8), and the pull request gives
the time before and after, measured on the same data.

### Tests that test nothing

Tests of code that is gone, two tests that check the same thing, a skip whose reason no longer
holds, and a test that still passes when the code it names is broken on purpose. A test that
passes either way is rewritten so it fails, or removed.

## What a pass leaves alone

- Behavior: computed values, file formats, protocol frames, operation ids, journal lines and
  messages.
- Reading older files. A reader for an older format, or an alias an older journal calls, is kept
  even when no current code writes it.
- The scripting surface. A public name in `hertzforge.__all__`, or a public method of one of its
  classes, is removed only when the maintainers agree, and the pull request names it.
- The drive path and run data. A finding in a path listed in `tools/drive_path.txt` or
  `tools/run_data_paths.txt` is listed in the survey and goes up as its own pull request under the
  rules of `docs/drive-path.md` or `docs/run-data.md`, never inside a cleanup. A safety test is
  never removed.
- Files that another open pull request changes. They wait for it to merge, so the two do not
  conflict.
- Taste. No reformatting, reordering or renaming for its own sake; a rename is made only where the
  old name says something false.

## How a pass is run

1. Name the scope: the pull requests or the areas.
2. Survey before editing. For each area, list every finding with its file and line, its category,
   and the evidence: the search that shows a name unused, the two places a rule is written, the
   sentence that is wrong and what the code does instead. Findings in the drive path, in run data
   or in the scripting surface are marked as such.
3. A maintainer reads the survey and strikes anything that should stay. Nothing is edited before
   this.
4. Apply the approved findings one area at a time, on a branch named `tooling/cleanup-<area>`.
5. Run the checks in `CONTRIBUTING.md`, under "Before you push", for every part the area touches.
   The existing tests pass unchanged, apart from tests of removed code and the names of renamed
   things. Rebuild the report viewer when the shell changes.
6. Open the pull request with the survey as its body, grouped by category as above: removed,
   written twice and now once, words corrected, shorter or faster (with the measurements), tests,
   and faults found. Each item carries its evidence.

### Faults found along the way

A pass often finds a real bug: two copies that disagreed, a guard that let a bad input through, a
docstring that was right and code that was wrong. It is fixed as any bug is, with a test that fails
without the fix and passes with it, and listed on its own in the pull request. A fault whose fix is
more than a few lines, or that changes what a user sees, goes up as its own `fix/` pull request
instead.

## When a pass is done

Every area in scope has a merged pull request, or a note in the last one saying it was surveyed and
nothing was found. The scope and the last merged commit are recorded in the final pull request, so
the next pass starts from there.
