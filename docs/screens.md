# Pictures of the app from a script

A guide, a course or a paper shows the app at work: a project open, its objects picked, a reading
run and its panel drawn. `hertzforge.screens` makes those pictures from a script. The analysis
service starts with the shell's built pages and headless Chrome opens the shell. Each step is a
click or some typing that a person would do, and each control is found by the shell's own
`data-testid`. The pictures are the app as it is, so running the script again after the app changes
makes them again.

```python
from hertzforge.screens import Screens

with Screens(width=1440, height=900, scale=2, theme='light') as screens:
    screens.open('plate.hforge')                      # File > Open, or a Project
    screens.select('Time History')                    # first alone, the rest added
    screens.shot('statistics-click.png', marks=['action-project.time_statistics'])
    screens.action('project.time_statistics')         # its form's values, then run
    screens.shot('statistics.png')
```

- `open` takes a `.hforge` path or a `Project`, which it saves to a temporary file first.
- `select` picks objects in the project tree. The first one is picked alone, and each one after it
  is added as Ctrl or Command would add it.
- `action` chooses an operation in the action table and sets its form's fields by parameter name.
  It then runs the operation, unless `run=False`. An operation inside a group (Detect Shocks under
  Shocks) has its group opened first, and a form left open by the step before is backed out of. A
  choice of a few, drawn as a row of buttons, is set by clicking the button for the value. On a
  form that applies each change as its field is left (Averaging), each field is left in turn and
  the service's answer waited for.
- `click` and `type` reach any other control by its `data-testid`. One use is to turn a view from 3D
  to 2D.
- `scroll` brings a control into its pane's view, at the top, middle or bottom: the lower part
  of a long reading.
- `wheel` turns the mouse wheel over a control, at a point given as fractions of its width and
  height. Over a plot's area (`spectrum-area`) it zooms both axes about that point; just below
  the area, at a height of 1.05, it zooms frequency or time alone. One notch takes the range to
  about 0.74 of what it was.
- `zoom` zooms a plot to a range, `zoom(x=(0, 2000), y=(0.015, 0.1))` in the plot's own units, as
  a person does with the wheel beside an axis and a drag along it. The plot's area says what range
  it shows (its `data-x` and `data-y`), so the zoom is read back and made again until it is within
  a part in a thousand. A log axis is zoomed in decades.
- `box` gives where a control is in the picture, and `testids` lists the controls on the page, for
  a script that draws its own markers or crops.
- `shot` writes the window to a PNG. Each control named in `marks` gets an orange outline inside its
  edge, the way a guide marks what to click, and the outline is drawn for that picture only. With
  `element`, only that element is pictured.

A mark has to name a control that is on the page at the time of the shot. A reading usually
replaces the action table, so the "click here" picture is taken before the `action`.

## A steps file

The same steps can be data. `hertzforge screens STEPS -o FOLDER` runs a JSON list with one step
per object. Each step names one of `workspace`, `open`, `select`, `action`, `click`, `type`,
`scroll`, `wheel`, `zoom`, `wait` or `shot`:

```json
[
  {"open": "plate.hforge"},
  {"select": ["Time History"]},
  {"shot": "statistics-click", "marks": ["action-project.time_statistics"]},
  {"action": "project.time_statistics"},
  {"shot": "statistics"}
]
```

A `scroll` step takes `where`, a `wheel` step `at` and `notches`, and a `zoom` step `x` and `y`.
Project paths are read against the steps file's folder. A shot's name is a file in the output
folder, and `.png` is added to it. `--size 1440x900`, `--scale 2` and `--theme light|dark` set the
window. A step that cannot be done stops the run, with an error that names the step and what it
waited for.

## What it needs

- Chrome, Chromium or Edge, found as `hertzforge record` finds it: the one `HERTZFORGE_CHROME` names,
  else the headless shell Playwright installs, else an installed browser.
- A built interface. The package from PyPI carries one. In a checkout, run `npm ci --prefix ui` and
  `npm --prefix ui run build`.

The control service is not started, so the workspaces that need it (Acquire, Simulate) are not
shown. Pictures of a running test come from the e2e simulator scripts in `tools/e2e-sim/`.
