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
to the workspaces.

A page that is loaded again may have a project, with work that is not saved, and the service gives it
back only once the work in progress on it is done. Until the service has said whether there is one,
`ProjectState.bringing` is set, from the page's start and again on each new connection. It is the one
state of this, and everything goes by it: the landing page does not come (`shell/Awaited.svelte` stands
in its place), New, Open and Import are off, nothing that starts, opens or fills a project is sent, and
the frame says it in one notice (`shell/FrameNotices.svelte`) with, after a while, Go On Without It. A
claim that gets no answer is not taken for an answer: it is sent again. Where the service does not
answer at all, the test screens can still be gone to.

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

A Save As to a path typed in the page asks before it takes the place of another file, with Save As, Save
Over It and Cancel. The system's own dialog asks that itself.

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
of this is stored. The project pane folds this way while a run screen is on show, in Simulate too, and
the Summary where the channel table beside it would be cut short.

What a person must read before a run is never only in a pane that folds by itself. The Summary's strip
counts what stands before a run, and the footer, which is always on show, names each thing that holds
Start. Two more things stand in the frame, over every workspace, while their own pane is folded or not
there: what a file act was refused for (`shell/FrameNotices.svelte`), and an agent's request that waits
for a person (`agent/RequestWaits.svelte`).

## Where the window has no room for its panes

A workspace is never narrower than `WORK_LEAST`, which holds Stop and Abort of every run screen. The
project pane, the agent's activity and the Run Log give way to it, in two steps:

1. Each is drawn narrower, down to its own least size. The one opened or sized last holds its size
   longest.
2. Then they fold for the time being, the project first, then the agent's activity, then the Run Log,
   and the one opened last after the others.

What a person folded and sized is not touched, and it is back when there is room. An edge that is dragged
or moved with the arrow keys stops where the workspace is at its least. `givesWay` in `panes.svelte.ts`
is the rule. A new pane beside every workspace goes in `GIVES_WAY`. A pane asked for that finds no room
even with the others folded stays a strip, and the frame says how much wider the window has to be
(`panes.noRoom`).

Two windows, or the Simulate frame and its window, hold one record: a pane folded or sized in one is so
in the other.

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
nothing opened from the tree leaves the run screen, arms or applies, and a line under the tree says so.
`AppState.openFromTree` decides it. An object is renamed with F2 or from its row's menu, which the
picked row has at its end and a right click opens.

Anything a workspace makes goes into the project, where the tree shows it.

`project/testTree.ts` arranges the tree. First comes a folder for each test: its setup, its channel
table, and its runs in time order, each with how it ended and SIM or HARDWARE in words, and with its
results under it. After the tests come the runs in no test, the specifications, the geometry and
models, the reports, and a named section for each other kind. Every object of the project is in the
tree exactly once, which `project/testTree.test.ts` holds it to. A run's results are shown without the
number that only keeps a name apart in the project (`Control PSD (5)`), unless two of the same run would
then read alike. The tooltip, the rename box and a screen reader have the whole name. A new kind of object needs a section
there, or it lands in Other.

## Tests in the project

New Test at the top of the tree makes a test, and a test's menu renames or removes it. Remove asks
first, in the words `project.test_holds` gives.

- **Apply Setup** on any test type or series also saves the setup and the channel table into the test
  on screen, or into a new one when none is. The control service's own Apply never waits for this and
  never fails by it. When the save failed, a line on the screen says why.
- **A setup belongs to the project** it was applied in, as a run does, and so does the test made for a
  series that was loaded. One applied while the analysis service is away waits in a list in the browser's
  storage, so a reload loses nothing, and goes to the test it was applied in. The project pane and the landing page
  say "1 setup applied in Alpha waits for it". A later one from the same test takes its place. Add to This Project
  gives it a new test, so nothing there is written over.
  `project.apply_setup` and `project.new_test` refuse what was meant for another project than the one open.
- **Opening a setup** from the tree puts it on its test screen, where the changed rows of its channel
  table are reviewed as for any restored table. Nothing runs before that.
- **The setup row** says "changed since Run 4" when the setup was changed after the test's last run. Each
  run's own record holds the setup it ran.
- **A run belongs to the project** that was open in the window that started it, for good. It is noted
  from its start in a list in the browser's storage, so a reload or a closed window loses nothing. Its
  project is known by `opened`, which opening of it is in hand, or by the `id` its file holds and the path
  together ([hforge-format.md](hforge-format.md)). Saved under another name the project is another one, with
  an id of its own: the live run and what was done in that window go with it, and the file that stays
  behind gets nothing of what is done after. A copy of the file made on the disk has the same id, so the
  id alone is never enough: a project of that id at another path is said to be "under another name, or a
  copy of it", and one button puts the run into its own test there. For a setup the button says that it
  replaces that test's setup. Elsewhere the run waits and Add to This Project is offered. A path is the
  same whatever its letter case or a link to it. `project.add_run` refuses by the same rule. A path says
  nothing of its own either: a new project made where the file was does not get the run. A file from
  before projects had an id is taken for the same one only where it holds the test the run was made in,
  and else the run waits and says so.
- **A run an agent started** is the window's that handed it the station, and goes into the project that
  was open there when it began; the line says which agent ran it. Where no window of this browser handed
  the station over, or the one that did had no project open, it waits in the list with Add to This
  Project, whoever is in control. An agent that works from a project of its own is not known to: what it
  runs on this window's hand-off comes here.
- **When a run has ended**, the window that started it adds it, whoever ended it, to the test it ran
  from. Where that window is gone, or has another project open, one that has the run's project open adds
  it. What waits is listed until it has gone in, with who is to add it. The person stays on the
  run screen, where a short line says which project it was added to, or why it was not. It says so in the
  window that ran it whichever window added it. The project is then Unsaved, and is not saved by itself.
- **A save whose answer never came**, as where the service ended during it, may have been written all the
  same. The frame says that it is not known, looks at the file once the service is back, and says
  whether it is another than it was just before the save, by its time and size and by no clock, with a
  button that opens it. A service that was only frozen may still be writing it: the frame says that it had
  not been written when it was looked at, and looks once more a little later. Where what it was before is
  not known, that is said.
- **Until that project is saved**, the run or setup stays noted as added and not saved, and is listed
  nowhere. The question before another project takes its place says "1 run added and not saved". Where
  the project goes away unsaved, by that or with its window, the run waits for it again and goes back in
  when it is opened. A `.mat` or ESCDF file that is not the project's own is an export: the project stays
  Unsaved, and the run noted. The project pane says when the file was written, and that the project itself
  is not saved only while it is not. The next save, or another project, takes that away.
- **A setup that waited goes in only over the setup and channel table it was applied over**, which the
  service checks in the request that writes it. A drive limit that waited does not take the place of a
  newer one. Where the test has another by then, or where it is not known what the setup was applied
  over, it waits, the line says that the test's setup has changed since, and Replace the Setup of the
  test puts it there.
- **When its project is not the one open**, or the analysis service is away, the run waits and is safe in
  its folder. The project pane and the landing page say "1 run made in Alpha waits for it", with Open
  Alpha, Add to This Project and Leave Out. Add to This Project makes the open project the run's own.
  Nothing else moves a run to another project. Three of a kind are listed, and the rest are folded.
  A project is named with its file where the two differ, or where another here has the same name. Open is
  not offered where the file is gone, holds another project now or is on a drive that is not connected,
  and the line says which. A save over a file that something waits for says so before it is done.
- **A run made with no project open** is on the landing page, and goes to the project that is opened or
  made there next in that window.
- **The list cannot be kept** where the browser's storage is full, and is made again where it was
  damaged. Both are said above it. Windows write it under one lock, so none loses another's change.
- **A folder that is not finished** 20 s after the run ended is added as it is, and the line says so. The
  run is added again once the folder is finished, within a day. It is in its project meanwhile, so no
  other one is offered it. The line drops that promise when the control service is gone.
- **While a run is live** nothing of the project asks a question or opens a box over Stop and Abort. Such
  an act is held, with the reason: New Test, Remove Test, a deletion that asks, the project's forms, and
  opening another project over unsaved changes.
- **Long time histories** stay in the run folder. They are listed under the run with their length and
  size, and Bring In puts them all into the project.

`app/projectTests.svelte.ts` holds all of this, and `acquire/runInProject.svelte.ts` tells it that a
run has ended. The control service says that a run ended a moment before it has written the last of the
folder, so the shell waits for the folder to be finished before it adds the run. Each page holds a lock of
the browser's (`navigator.locks`) while it is open, by which another page knows that it is gone, and one
that names the project it has open.

## What is not a pane

- **The Controls dock** of a run screen (`acquire/screen/Dock.svelte`). It holds Stop and Abort, docks on
  any side, and its cards can be placed on the page. It uses the same arrow and the same words.
- **The two sides of Modal Test's measurement**, which hold the reading and the acceptance of each
  average, and **the side of a series' board**, which holds the signature and the stop. They are fixed,
  because they must never be out of sight.
- **A menu, a popover or a dialog.** They close when they are done with.
- **A preference**, such as Show Explanations, and **a choice of what is drawn**, such as a trace of a
  plot shown or hidden.

## Stop and Abort

While a run is live, a Stop and an Abort can be seen and pressed, whatever is folded, widened, filled or
opened:

- A run screen draws them in its Run card or bar. Where those are not whole on the page (folded, scrolled
  past, cut off), the line at the top of the screen has them (`acquire/screen/endsSeen.svelte.ts`).
- Where the run screen is not on show, its pill in the top bar has them: in another workspace, in
  Configure, and while the Run Log fills the window.
- A menu opens beside whatever is marked `data-ends`, never over it (`acquire/screen/place.ts`). Mark
  what holds a new Stop or Abort so.
- A box that stays open beside a live run, as Hand Off does, stands clear of them too, and is made less
  high where no place on the window is (`standBeside` in `place.ts`).
- A dialog that asks for an answer covers the page until it is answered.

Command or Control with the period key aborts from anywhere, whatever is folded or open.
`tools/e2e-sim/reach_mock.mjs` presses at the middle of both, on every test type, in every state above and
at four widths. A new thing that can cover a run screen is added to its list.

## The test

`ui/src/lib/shell/pane/oneWay.test.ts` reads the source of every component outside `shell/pane/`. It
fails on:

- an `aside`, a `complementary` landmark, or a block whose class calls it a side, a sidebar, a drawer, or
  a left or right bar, pane, panel or column;
- `resize:` in a style, other than up and down on a box of text, and any sizing cursor;
- a button, or an element with `role="button"`, that says Fold, Hide, Toggle, Collapse, Minimize or
  another such word, or only Show, More or Less;
- a pressed state where the button opens something, an arrow that folds without `aria-expanded`, an X that
  folds and an arrow that discards;
- any name stored in the browser that is not in its list, whether it is written in place, through a
  constant of the same file, or begins with `hertzforge.` or `sds.`.

A file that has to differ is listed there with its reason, and a listed file that no longer needs it
fails too.

It reads text, and does not draw the page. It does not see:

- a column that is only a track of a grid, with a class of another name;
- a button of words that are not on the list, such as Show Filters by itself, or words that come from a
  variable;
- a drag made with pointer events and no sizing cursor;
- a stored name of another form given to a helper in another file.

A reviewer looks for those. `tools/e2e-sim/panes_mock.mjs` works every pane there is in a browser, and does
not find one that nobody told it of.
