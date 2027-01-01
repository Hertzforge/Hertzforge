# Rules for AI agents working on Hertzforge

This file is for any AI assistant (Claude, or anything else that reads `AGENTS.md`) working in a checkout of the Hertzforge repository. Read it, then `CONTRIBUTING.md` (how a change reaches the project), `PRINCIPLES.md` (the principles a change is measured against) and the layer rules in `README.md`, before doing real work. The docstrings are the API reference; `docs/` holds the guides and the rules for the drive path (`docs/drive-path.md`), run data (`docs/run-data.md`) and the cleanup pass (`docs/cleanup-pass.md`).

## What this is

One toolset for structural dynamics testing, from acquiring the data to analyzing and reporting it: a Python analysis core and service (`src/hertzforge/`, the service in `src/hertzforge/service/`, started by `hertzforge serve` on port 8791), a Rust control service and controller (`crates/`, `modules/`, `abi/`, `laws/`, port 8792), a TypeScript shell that draws what the services send (`ui/`), and a desktop app that carries all three with its own Python (`desktop/`). The protocol between them is `schema/PROTOCOL.md` and `schema/protocol.schema.json`, with golden frames every codec is tested against. Copyright Brandon Zwink, Kevin Cross and the contributors in `CONTRIBUTORS.md`, published under the MIT License (`LICENSE`). Contributions are welcome: bug reports, and pull requests from anyone, offered under the same MIT License. A pull request that keeps the rules in this file, `PRINCIPLES.md` and `CONTRIBUTING.md` will be merged. An agent working in this tree does not accept contributions, make licensing claims or speak for the project; it helps the person it is working with make a change that keeps those rules.

Three names, on purpose: Hertzforge is what a person reads (window title, file dialogs, report headings), `hertzforge` is the package, the import and the command, and `.hforge` is the file a project or a run is saved in (`docs/hforge-format.md`). The `.hforge` format may still change while Hertzforge is an alpha; a file written by an earlier version still opens.

## Hard rules

These are not preferences. Each one exists because breaking it costs something that cannot be bought back.

1. **No copyleft code.** GPL or AGPL code must never be imported, copied, or derived from (subclassing is deriving, even in code that is never distributed). It cannot live in an MIT project: one import would put every build that carries it under the copyleft terms, and a release cannot take that back. Read such a package to understand a method; write the method here yourself. Its numbers may be compared against as frozen data (a program's output is not a covered work); its code may not travel here. `tools/check_licenses.py` reads the license of every package installed for the Python code and refuses a copyleft one, and refuses an import that no declared package provides; `tools/check_tree.py` holds every npm lockfile to a permissive allowlist; `cargo deny check` holds the Rust crates.

2. **Nothing lands without its checks.** `main` accepts no direct push from anyone. A change arrives as a pull request with every required check green. A maintainer may merge their own pull request once they pass; anyone else's needs a maintainer's approval. Pull requests merge through the merge queue, which runs the required checks on the pull request combined with `main` and anything queued ahead of it; do not merge around it. Do not try to route around that, and do not open a pull request on someone's behalf without their say-so.

3. **Read a dependency's license before adding it.** Copyleft is disqualifying. A Python dependency may be permissive (MIT, BSD, Apache-2.0, ISC and the like), LGPL, which Python loads as a separate library, or MPL-2.0. The shell bundles its packages into one build, so npm packages must be permissive, and LGPL is not allowed there; bundled fonts may be OFL-1.1. The one exception anywhere is Intel's oneMKL, which the sparse modal solve uses on x86-64 Windows and Linux (`THIRD_PARTY_NOTICES.md`). Dependencies are declared by name with no pin and no upper bound (principle 12); never cap a version to work around a break.

4. **Never claim a license the tree does not grant, and name no organization.** Every file that says anything says MIT; nothing else. The project is unaffiliated: never name an employer, client, laboratory, partner, government body or institution anywhere in it, in code, tests, docs or commit messages. `tools/check_tree.py` walks every tracked file for such names; the only exceptions are the exact reference strings it lists (`REFERENCES`), and the one credited name it lists (`CREDITED`) in the credit files it lists (`CREDIT_FILES`), as the source of a credited concept, on a line that speaks of no hardware.

5. **Never commit generated data or large binaries.** Fixtures are small and deliberate; the plate test data is fetched (`scripts/fetch_testdata.sh`), never committed. Never `git add -A` without reading `git status` first, and never `git checkout` or `git restore` a file holding uncommitted work; copy it aside first.

6. **Only public or synthetic data.** No test specification, data or drawing from any program, range or laboratory enters the tree. Examples and guides use synthetic data or material cleared for public release, and the example projects are made with Hertzforge itself (`scripts/make_examples.py`).

7. **The control loop stands alone.** The control loop and the abort path never depend on the shell, the network or Python. Code on the drive path (whatever can change what reaches an output channel, or whether and how a run stops) is listed in `tools/drive_path.txt` and held to `docs/drive-path.md`: its invariants, the safety tests in `tools/safety_tests.txt`, and the drive-path section of the pull request. A change there needs a run on real hardware before a release. Never remove, ignore or weaken a safety test, or loosen a limit, threshold or timeout on the drive path, without "[weakens safety]" in the pull request's title and the reason in its body.

8. **A simulated run is always marked.** A run on the simulator carries `source: "SIM"` and is never presented as a hardware result.

9. **No network requests beyond the app's own services**, except the update check the person asks for or turns on for each launch, which is off until they do. Fonts and assets are bundled, because test labs run on closed networks.

10. **Secrets are the maintainers'.** Signing identities, notarization credentials, the updater's signing key, deployment tokens and the package index token are never read, entered or set by an agent. Checking that a secret exists by name is fine.

<!-- Controller rules to come from the controller's maintainer: a capability is an evidence claim; private hardware backends stay outside the tree; the Rust and TypeScript rules. -->

## Branches

The repository holds no working branches: `main`, and the branches the merge machinery makes for itself. A ruleset refuses the creation of anything else, the maintainers included, so every working branch lives in a fork.

A pull request's head branch is named `kind/short-slug`: `fix/`, `feature/`, `docs/` or `tooling/`, then lower-case letters, digits and hyphens, such as `fix/decade-axis-ticks` or `feature/comparison-grid`. The `branch` check reads the name on every pull request and is required, so a branch named otherwise cannot merge. Name it right before pushing: renaming a fork's branch closes its pull request for good, and the work then goes up again as a new one.

## The gate

Before saying anything is done, run the checks for every part of the tree the change touches. `CONTRIBUTING.md`, under "Before you push", lists them; the pull request template asks for each one's exit code and counts.

- Judge each run by its own exit code, with the output written to a file, never through a pipe that reports its own status.
- Use the environment the package is installed in (`pip install -e .`), never the system Python. The tests read the plate data `scripts/fetch_testdata.sh` fetches; without it about three hundred service tests fail.
- `-n 4` to `-n 8` locally; `auto` pegs every core. One full suite at a time per machine.
- Whenever the bundled shell changes, rebuild the report viewer the package ships (`npm --prefix ui run build:report`, which writes `src/hertzforge/report/viewer.html`) and commit it; CI compares it with a fresh build. On a merge conflict in `viewer.html`, take either side and rebuild.
- A change to a drive-path or run-data path is checked before pushing: `python tools/check_drive_path.py --base origin/main --title "..." --body-file body.md`. CI reads the description as it stands, so after editing it, run the check again.
- CI runs the same checks on every pull request, on Python 3.12, 3.13 and 3.14 and on Linux, macOS and Windows, and once a week against the latest release of every dependency, since none is pinned. It decides whether a change can merge; the local gate is still the gate.

## Verification discipline

- **Falsify every fix.** Break the change deliberately and watch a named test fail. A test that passes with the fix reverted is testing nothing. Pin the thing that differs (a label, a unit, a count), not merely "something was built".
- **A falsification that prints nothing is not a pass.** Assert on the summary line.
- **Restore a break by editing it back, not by `git checkout`.** Checking out the file throws away the fix with the break whenever the fix is not yet committed.
- **Clear `__pycache__` after restoring a broken file.** A break and a restore in the same second leave size and modification time unchanged, and the interpreter keeps running the broken bytecode.
- **An intermittent failure is a bug until proved otherwise.** Capture the assertion's values first. A test that fails only at certain times of day is a test bug, and is fixed, not rerun forever.
- **Verify, don't assume.** A claim about a view is measured by a test that runs headless, or by looking at it in a browser, not reasoned about. A build that succeeds proves nothing about an application that runs: check the running application, not the build that produced it.
- **Never edit source while a suite is running.**
- **Own test-authorship errors plainly.** When a failure was a bad test rather than bad code, say which it was.

## What review catches most often

Most of the work a pull request needs after it is opened comes from the same few gaps. Check each one before asking for review.

- **Call what is already here.** Before writing a computation, search the core for it. Spectral framing and averaging, judging a spectrum against its limits (`compliance.judge`, `compliance.compare`), sine errors, a filter's response, coherence and the square CSD matrix built from records each exist once. A second copy of a formula drifts from the first, and the review will ask for it to be replaced by a call. Building on a function, keep the names of the keys it returns, so the helpers that read them still apply.
- **Take a fact from where the code keeps it.** Control channels are the channel table's Control flag; the level a channel clips at is the channel table's range; a record's identity is its `channel_key`. A cross-spectrum is stored as conj(X_a)·X_b everywhere in the core, so a response is conj(H) S Hᵀ, not H S Hᴴ; the conjugate is taken only where data crosses into or out of another convention: Rattlesnake and SDynPy files, and the MIMO control law interface.
- **Dead, NaN and empty inputs.** Test every new reading against an all-zero channel, a constant channel, a record with one NaN sample and an empty selection. Each must give a message that names the cause. A check that judged nothing says so everywhere its result is read; it never reports a pass, and never "0 lines outside".
- **Refuse what cannot be read one way.** A value the input does not pin down is refused with the line or cell named, not guessed: a short row in a whitespace-separated file, a name that matches two columns, a stated unit that contradicts the header's, a rate whose unit is not a frequency.
- **Match records by their full identity.** Two records at one DOF can be different quantities (an acceleration and a force at `1Z+`). Pair records by `channel_key` (DOF, dimension and hint), and refuse a record whose units do not match what it is compared against.
- **Test at the edges, with the defaults.** The easy case passes almost any implementation. Test a tone on the first spectral line, a frequency at the edge of the span, a record with a nonzero start time, noise on the input as well as the output, two tones that cross, and a band only partly covered by the data. Test under the default window (Hann), not only boxcar. A multi-input calculation is tested with a complex plant and complex cross terms against an independent truth; a real-valued test cannot see a conjugation error.
- **Check a statistical claim against noise.** A degrees-of-freedom count, a confidence band or a tolerance is checked by simulating white noise with the default settings and counting how often the rule trips. Adjacent lines are correlated under any window but boxcar, a cell that spans several lines has those lines' degrees of freedom, and a tolerance tighter than the estimate's own scatter fails a correct test by chance.
- **Say a reading's limits where it is read.** If a result is unreliable in some range (a tone the window cannot resolve, the start of a sweep), the view says so for that result, not only the docstring.
- **Refusals live in the Python code.** A rule that only the shell enforces is one the API skips. Put the check where both front ends reach it, and let the shell show its message. A setting that does nothing in some mode is refused in that mode, not ignored.
- **Units are the display system's.** Values on screen and in a file with no place for units (SDynPy, Exodus, STL, MATLAB, CSV) are in the display system the user chose, g included; a format that declares its units writes ones it can declare (UNV the coherent system, Nastran and ADF SI, 3MF meters). The line after a save says which.
- **The interface follows its rules.** What is selected decides what is drawn and offered, and nothing is used that is not selected ("The interface", below).
- **Plots read the way the data was computed.** A density per line is drawn flat across its bin, in 2-D as in 3-D; a specification shows its alarm and abort limits, with a toggle; every axis has a Lin/Log toggle whose default and choice belong to the kind of object.
- **A claim is a test.** What a docstring, the guide or the pull request says has a test that would fail if it were false, or it is reworded to what is tested.
- **Views follow their inputs; slow work waits to be asked.** A view that depends on a selection or a record clears or redraws when that input changes. A computation runs when its result is needed, not on every redraw, and slow work never holds up the interface or a service's event loop.
- **The branch is yours whole.** Rebase onto current `main` before asking for review. A test that fails on your branch and passes on `main` is your branch's, whatever else fails on your machine. Tests pass on every platform CI runs.
- **Published text** is American English (color, labeled, analyze), cites the edition of a standard that was actually read, and carries no decision history or notes about the author's own machine. Comments and test docstrings say why, not who asked: no reviewer's name, and nothing that points outside the repository.

## The interface

### Selection is explicit

What a person selects in the project tree is what the app works on, all of it and nothing else. The rules hold for every view, action and form, and live in the Python service (`service/selection.py`, `action_table.py`, `show.py`); the shell draws the answer.

1. **An action is offered when it uses every object selected and needs no other.** Mode shapes alone offer their MAC, their values, their frequencies and damping, and the acts that need only them. Animating them needs a geometry, so Animate appears once the geometry is selected too. An action that would leave a selected object unused is not offered.
2. **Every object that is drawn on or computed with is selected.** None is found through a link, the active geometry, where an object came from, or because it is the only one of its kind. Two exceptions: an object whose content is the names of others (matched modes, an element shape set, a time comparison, a report) brings what it names, though not its geometry; and a table may show a fact read from a linked object (a sensor's direction beside its channel).
3. **A link says what goes together; it never stands in for selecting.** Objects selected together that are linked elsewhere are refused with the name of the one that belongs. An unlinked set is drawn on the one geometry selected with it.
4. **Nothing is selected for the person, and no object that is not selected is offered by name.** When other kinds in the project would add actions, one line under the actions says which kinds.
5. **A form lists no object that is not selected.** It asks about objects only when the ones selected could play more than one part, and then offers those alone. An optional object is added by selecting it.
6. **The view opens on what the selected objects can draw alone, else on their table**, and its note says what to select too for more.
7. **Items are selected as objects are.** An object that holds items opens in the tree, and its items can be picked alone or together; a data object opens as its grid, a column wide when every record is its own reference. No form asks for channel, record or row numbers.
8. **Actions are nested** under the setting or reading they work from, and a setting and its apply are one action.
9. **The Python API names its objects by argument** and may keep a default; the service passes the ones selected.

A new operation that reads an object it has no parameter for is given a row in `selection.READS`, with a test that the action waits for that object.

### One look, one set of words

These hold for new and changed screens. A screen that differs is brought to them when it is next changed, unless a comment gives its reason.

1. Buttons, tabs, menu items and headings are in Title Case; field labels, choices, help and messages are in sentence case.
2. A field's unit is in its box, never in its label. On an axis or a table header it is `Name (unit)`.
3. A form has one primary button, and Analysis commits with Apply. In a dialog Cancel comes before the primary button; in a one-line form it comes after.
4. Delete and Remove act at once, with no question. Delete is for a stored object, Remove for a row or a member of a list. Delete Run asks, since it erases a test's record from the disk, and so does discarding unsaved work.
5. Abort has one look on every screen (`.btn.abort`), and nothing that does not abort a run shares it. An act that destroys stored data is `.btn.danger`.
6. What does not apply is not shown. A control left visible and off says why. Run controls stay in place while a run is live, off with their reason.
7. Three or fewer short choices are a segmented control, more are a list; on and off is a switch.
8. A plot's toolbar has the same controls in the same order: the reading, Lin and Log per axis, limits, View All, Copy Image. They sit together at the right of the title's line, or over a 3-D view. A choice that would not change what is drawn is not offered.
9. An empty field that means something says so in its label, as "(blank: all)"; a zero that does, as "(0: as found)".
10. A working state is the "-ing" word with no ellipsis. An empty pane is a sentence saying what will fill it.
11. Colors, sizes, weights and corners come from `ui/src/lib/theme/tokens.css`, and a test fails on a name that is not there. A control drawn in two places is one component or one shared class.
12. A test type uses the shared frame, section names and order (Channels, its own sections, Identification, Schedule, Control, Limits, Run Record).

### Panes and the Project

`docs/shell-layout.md` has the pattern and how to add to it. A test reads every component and fails on a screen that does its own.

1. The project pane is the shell's, at the far left of every workspace, with the package menu beside it. No workspace draws a project tree or a file menu of its own.
2. Every side column and bottom pane is `Pane.svelte`, with a row in `PANES`. It folds by an arrow toward its edge to a strip with its name, sizes by its edge from the pointer and the keyboard, and keeps its state in the one stored record.
3. Nothing has a Hide, Show, More or Less button of its own. A card is `FoldCard.svelte`, a section is `Section.svelte` or `details`, a row opens with `RowArrow.svelte`. The words are Fold and Open.
4. An X never folds and an arrow never discards.
5. With a run live, a Stop and an Abort can be seen and pressed whatever is folded, sized or opened, and the keys that abort work from anywhere. A new thing that can cover a run screen goes in the list of `tools/e2e-sim/reach_mock.mjs`.
6. A screen lays itself out by the room it has (`@container workspace`), never by the window's width.
7. Anything a workspace makes goes into the project. One click in the tree selects and a double-click opens, in every workspace.
8. A project's name, article, operator and units are asked for in one form, `ProjectForm.svelte`, and nothing is asked over a live run.
9. The tree is arranged by `project/testTree.ts`, and every object of the project is in it exactly once. A new kind of object gets its section there.
10. A test module's store tells the project when its setup was applied (`applied`) and its run ended. The project never holds up or fails what the control service was asked to do.

## Style

- Comments and docstrings explain why, especially where the obvious choice was tried and rejected. Match the surrounding density.
- Published text reads as a plain manual. The documentation and every public docstring say what the code does and why, in plain words, with no dates or names. The history of a decision goes in a comment beside the code it explains.
- One implementation of a rule. The shell and the Python API are two front ends over one workflow: put behavior in the Python code and let the shell display it. The shell computes nothing.
- The layer rules in `README.md` hold: Rust owns what the real-time loop or the simulator executes, the hardware backends, and kernels shared by control and analysis; Python owns everything offline; TypeScript owns every pixel and no numerics.
- The principles that bite most often while writing code: show only what applies (3), anything the interface can do the API can do (4), what can be read can be written (5), few and boring dependencies (7), effort goes where the user is waiting (8), one implementation of a rule (9), every bug becomes a falsified test (11). A new computation ships with its panel, its settings, its live preview and its way to apply it, all four (13).

## Proposing a change

Say what you would like to change and why in an issue before writing much: it may be half-built already, or aimed somewhere it was not going. A bug report (what you did, what happened, what you expected, with the file if you can share it) is the contribution that helps most. When a change is agreed, `CONTRIBUTING.md` says how to set up, what the project expects of it, and how the pull request is checked.

The maintainers' working records live elsewhere and are not needed here: this tree is complete for building, testing, packaging and releasing the software.
