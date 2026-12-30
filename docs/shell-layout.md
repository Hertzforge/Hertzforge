# How the shell is laid out

Every workspace has the same frame, and everything that hides, folds, sizes or goes away in it does so
one way. This page is for whoever adds a screen or changes one.

![Analysis with the project pane, the package menu, the actions and the work](screenshots/shell-panes-light.png)

## The frame

From left to right:

1. **The project pane.** The project's tree, its file menu and its acts. It is the shell's own, drawn
   once beside every workspace. No workspace draws a tree of its own.
2. **The package menu.** Acquire & Control, Simulate, Analysis, Specify and Report. It folds to its
   icons, by the arrow at its foot. The version is under the arrow.
3. **The workspace's own panes**, such as Actions in Analysis or Environment and Derivation in Specify.
4. **The work.**
5. **The panes at the right**, such as Summary beside a test's setup, the Run Log and the agent's
   activity. The Console is a pane along the bottom.

The frame of Simulate's test screens and a window opened from the shell draw neither the project pane
nor the menu.

## How a session starts

![The landing page](screenshots/landing-light.png)

With no project the window opens on the landing page (`shell/Landing.svelte`). It leads with New
Project, Open Project and the projects opened lately, each with its folder, when it was changed and how
many tests and runs it holds. A project whose file is not there says so and can be taken off the list.
Work kept from a session that ended without a save is offered there. Start Without a Name goes straight
to the workspaces. While the analysis service is not ready the page says so, and works once it is.

`app/landing.svelte.ts` decides when it is shown. It is not shown when a file was opened from the
desktop, when a run is live, when the address names a workspace, in Simulate's frame, or in a display
window. Once something is chosen the address names a workspace, so a reload comes back to the project.

`project/ProjectForm.svelte` is the one form of a project, in three kinds:

| Kind | Asks for | Where it opens |
|---|---|---|
| New Project | A name. The folder to save in, the display units, the test article with its part and serial numbers, the operator and notes may be left empty. With a folder the file is made at once | The landing page, File > New, the palette |
| Project Details | The same, but not the folder | The project pane's menu, the palette |
| Name the Project | A name and a folder | The first save of a project nobody has named |

A project nobody has named is also asked for its name once after its first run, in a notice that holds
nothing up. No form and no notice of this kind is ever shown over a live run, or before Arm or Abort. A
save asked for during a run waits for its end.

When the project names its operator, the frame does not ask who is at the station. The operator and the
article fill the run record of a test where it says nothing (`acquire/record/operator.ts`). What a
person typed there stays.

## What each kind of thing does

| What it is | How it hides and comes back | Its words | Drawn by |
|---|---|---|---|
| A pane at a side or the bottom | An arrow points to the edge it folds to. Folded, it is a strip with its name, and a click anywhere on the strip opens it. Its edge is dragged, or moved with the arrow keys (Shift for larger steps), and a double-click gives the default size | Fold Actions, Open Actions | `shell/pane/Pane.svelte` |
| A card in a pane, a result in the work | An arrow before its title, and the whole title is the button | Fold, Open | `shell/pane/FoldCard.svelte` |
| A section of a form or a notice | The browser's triangle. It opens itself while something in it needs attention | What is inside, such as Guard Settings | `shell/pane/Section.svelte`, or `details` |
| A row of a table | A small arrow, right while closed and down while open | Open Row 3, Close Row 3 | `shell/pane/RowArrow.svelte` |
| A plot that fills the page | The arrows in its header. Escape brings it back | Fill the Page, Restore | `use:escapeRestores` in `shell/enlarge.ts` |
| A notice | An X, last in the notice | Dismiss | `shell/Dismiss.svelte` |
| A dialog | Cancel or Escape | Cancel, or the safe choice by name | `use:trapFocus` in `shell/trapFocus.ts` |

**An X never folds and an arrow never discards.** What an arrow hides is still there and opens again
from the same place. What an X closes is gone, or is opened again from where it first came.

A button is never the bare word Hide, Show, Fold, More or Less: it says what it acts on. A button that
folds or opens carries `aria-expanded`, and after it is used the focus is on the button that undoes it.

## Add a pane

1. Give it a row in `PANES` in `ui/src/lib/shell/pane/panes.svelte.ts`: its title, the edge it folds
   to, its default size, and the smallest and largest it can be made. `fluid` is a CSS length for a
   default that follows the window or the workspace.
2. Draw it where it belongs in the workspace:

   ```svelte
   <Pane id="actions">
   	<ActionList />
   </Pane>
   ```

Its header, strip, edge and keys come with it, and so do its commands in the palette. What a person
folds or sizes is stored in one record, `hertzforge.panes`, shared with Simulate's test screens. Do not
store it anywhere else.

- `menu` adds rows to the pane's menu, above Default Width and Fold.
- `tools` puts a button or two in the header.
- `mark` is what the folded strip says besides the name: a number, and the words a screen reader says
  for it. The Summary's strip says how many things stand before a run.
- `fill` lets the pane take the room there is, and `fixed` lets what is in it scroll by itself.

What is in a pane stays drawn while the pane is folded, out of sight. A form half filled, a frame with a
simulation in it or a list scrolled to a place is as it was when the pane opens again. Nothing beside
the pane is drawn again either.

## Fold a pane for a while

A screen that needs the room folds a pane with `panes.tuck(id, why, on)`. The pane goes back to how the
person had it when the screen is left. A pane the person opens there stays open for that visit. Nothing
of this is stored. The project pane folds this way while a run screen is on show, and the Summary where
the channel table beside it would be cut short.

What a person must read before a run is never only in a pane that folds by itself. The Summary's strip
counts the errors, and anything else that keeps a test from running is said above the setup's sections,
as Model Finder says that it runs only on the simulator.

## The room a screen has

The panes take their width from the workspace, so the width of the window says little about the room a
screen has. A screen's width rules are container rules on the workspace:

```css
@container workspace (max-width: 1016px) {
	.cols { grid-template-columns: minmax(0, 1fr); }
}
```

A test fails on an `@media` width rule in the test screens. A table that can still be wider than its
room goes in `acquire/SideScroll.svelte`, which scrolls it and says so.

## The project tree in every workspace

One click selects, in every workspace, by the rules of selection in `AGENTS.md`. A selection computes
only what the workspace on show draws. A double-click opens in every workspace, Analysis included: a
setup in its test screen, a run or a data object in Analysis, a report in Report. While a run is live
nothing opened from the tree leaves the run screen, arms or applies, and a line under the tree says so. `AppState.openFromTree` decides it. An object is renamed
with F2 or from its row's menu, which the picked row has at its end and a right click opens.

Anything a workspace makes goes into the project, where the tree shows it.

`project/testTree.ts` arranges the tree. First comes a folder for each test: its setup, its channel
table, and its runs in time order, each with how it ended and SIM or HARDWARE in words, and with its
results under it. After the tests come the runs in no test, the specifications, the geometry and
models, the reports, and a named section for each other kind. Every object of the project is in the
tree exactly once, which `project/testTree.test.ts` holds it to. A new kind of object needs a section
there, or it lands in Other.

## Tests in the project

New Test at the top of the tree makes a test, and a test's menu renames or removes it. Remove asks
first, in the words `project.test_holds` gives.

- **Apply Setup** on any test type or series also saves the setup and the channel table into the test
  on screen, or into a new one when none is. The control service's own Apply never waits for this and
  never fails by it. When the save failed, a line on the screen says why.
- **Opening a setup** from the tree puts it on its test screen, where the changed rows of its channel
  table are reviewed as for any restored table. Nothing runs before that.
- **A run that ends** is added to the test it ran from, once, by the window that holds control. The
  person stays on the run screen, where a short line says it was added, or why not. A run is never
  opened in place of the project. The project is then Unsaved, and is not saved by itself.
- **When the analysis service is away** the run waits in a list kept in the browser's storage, which a
  reload does not lose, and it is added once the service and the project are back. The run is safe in
  its folder all the while.
- **Long time histories** stay in the run folder. They are listed under the run with their length and
  size, and Bring In puts them all into the project.

`app/projectTests.svelte.ts` holds all of this, and `acquire/runInProject.svelte.ts` tells it that a
run has ended. The control service says that a run ended a moment before it has written the last of the
folder, so the shell waits for the folder to be finished before it adds the run.

## What is not a pane

- **The Controls dock** of a run screen (`acquire/screen/Dock.svelte`). It holds Stop and Abort, docks on
  any side, and its cards can be placed on the page. It uses the same arrow and the same words.
- **The two sides of Modal Test's measurement**, which hold the reading and the acceptance of each
  average, and **the side of a series' board**, which holds the signature and the stop. They are fixed,
  because they must never be out of sight.
- **A menu, a popover or a dialog.** They close when they are done with.
- **A preference**, such as Show Explanations, and **a choice of what is drawn**, such as a trace of a
  plot shown or hidden.

Stop and Abort never move into a pane that folds. Command or Control with the period key aborts from
anywhere, whatever is folded.

## The test

`ui/src/lib/shell/pane/oneWay.test.ts` reads every component and fails when a file outside
`shell/pane/` draws a side column, a fold button or a stored fold of its own, when a button uses another
pair of words, and when an X folds or an arrow discards. A file that has to differ is listed there with
its reason.
