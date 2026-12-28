# Sensor positions from the data

A test is sometimes left with its data and no record of where the accelerometers were, or with a
geometry that holds only some of them. Infer Geometry places the sensors from the time histories
themselves. It finds where each sensor is and how it is turned from the way the structure moves at
low frequency, and makes a geometry with a node and a coordinate system for each sensor.

This guide is written for the test engineer doing that. It covers what the data must hold, the
preview and its settings, reading several tests together, tests on a table that only translates,
what the data cannot give, and an example on the BARC whose answer is known.

## How it works

Below its first elastic mode a structure moves as a rigid body: three translations and three
rotations. A channel at position r that measures along the unit vector d reads

```
a(t) = d . a0(t) + (r x d) . alpha(t)
```

where a0 is the translation and alpha the rotation. Each channel therefore reads the six motions
through six numbers of its own, the three of d and the three of r x d, which depend only on where
the sensor is and which way it points. The channels' low-frequency data gives those numbers up to an
unknown mix of the six motions. The mix is found from what must hold for every sensor: d is a unit
vector, the axes of one sensor are at right angles, and the axes of one sensor pass through one
point.

The channels of one node are taken as one sensor. A record at `12X+`, one at `12Y+` and one at
`12Z+` are a tri-axial sensor at node 12, and the directions are the sensor's own axes, not the
global ones.

## What the data must hold

- Time histories of accelerations, velocities or displacements with their units declared, all of
  one quantity. Forces and other quantities in the same history are left out, as are rotations and
  records with no node; the preview says what was left out.
- At least seven channels of translation. Three tri-axial sensors are the least that can be placed.
- All six rigid motions, to place the sensors well. A free structure driven by several shakers
  that push different ways has them. A test that shakes along one axis usually does not; several
  such tests can be read together (see Several tests). Where six motions do not stand clear the
  sensors are placed all the same, and the reading says how far to rely on it (see Where six
  motions do not stand clear).
- A band below the first elastic mode in which the structure is excited.

A channel that does not move in the band is refused by name, and so is a record that holds a sample
that is not a number. Pick the records without it and run again.

## Infer Geometry

With a time history selected in the Analysis module, **Infer Geometry** is in the action table. It opens on its preview, which changes nothing; **Preview** draws it again after a setting is
changed. The preview has four parts.

The 3-D view draws each sensor as a point where it was placed, colored by how much of its motion
the fit leaves unexplained (green when all of it is explained, amber at 2.5 %, red at 5 % and
beyond), with an arrow along each channel: X red, Y green and Z blue. A gray line runs through each sensor that has
one axis.

The plot under it shows the eight largest singular values of the channels' spectra against
frequency, relative to the largest. It is the mode indicator function of the response data. Each
value is read over a narrow band: the fewest spectral lines that hold 160 spectra, counting every
frame of the history's averaging, which is the fewest a count of motions is steady on. With 46
frames a band is four lines, with 160 frames or more it is one line, and a record read as one
frame has bands of 160 lines. The width follows from the frames and not from the sample rate; only
past 2048 bands are they made wider. Where the structure moves as a rigid body, six of them
stand above the other two, and the first elastic mode shows where they rise together. The band
that was read is marked on the plot. Drag an edge of it, or the whole of it, to read another band:
Band from and Band to take the new edges and the preview is drawn again.

A band reads the spectral lines whose frequencies lie in it, from Band from up to, but not
including, Band to. Any edge between the same two lines reads the same lines, so each edge is
taken midway between two lines, and the reading says so: with lines 1 Hz apart, a band typed as
20.3 to 60 Hz is read as 20.5 to 59.5 Hz, the 39 lines from 21 to 59 Hz. A dragged edge stops only
at those points. When the histories have lines at different spacings, the points are those of the
history whose lines are farthest apart, the same lines the bands of the plot are made of.

The table lists each sensor: its node, the axes it measures, its position, the percentage of its
motion that is not explained, and a note where it has one axis or its DOFs look wrong. The reading beside it gives the band, the number of lines in it,
the motion not explained over all channels, and what was and was not settled about the size and the
mirror image.

| Setting | What it does |
|---|---|
| Band from, Band to | The band the rigid motion is read in, in Hz, each edge taken midway between two lines. Left at 0 and 0, the band is chosen |
| Geometry holding some of the nodes | A geometry whose nodes, by number, are sensors already placed |
| Span of the two farthest sensors | The distance between the two sensors the reading names, when no node is known |
| The other mirror image | Takes the mirror image of the layout |
| Model drawn behind the sensors | A geometry in the same coordinates as the known one, such as the finite element model, drawn behind the sensors |

### The band

When no band is set, it is chosen on those singular values: the lowest run of bands in which the
sixth is at least five times the seventh. The run has to start within three bands of
the lowest one in which anything stands clear of the noise. A band higher up in which six motions happen to
stand clear among the elastic modes is not taken.

Type the band's ends to set it, and press **Preview** to draw the result again. A band that is given
is read as it is. It is checked at its low end, and the reading says so if six motions do not stand
clear there.

Bending adds a part to the low-frequency response that grows as the square of the frequency. To
remove it, the band is cut into as many as six parts, the six directions found in each part are
fitted against the square of its frequency, and the fit is read at zero frequency. This needs four
lines in each of at least three parts. With fewer lines the band is read whole, and the reading says
so: lengthen the frames or widen the band.

The frames are the history's own averaging. A history of one capture with no averaging set is cut
into the frames the PSD computation would detect for it.

## Several tests

Tests that each shake the structure a different way can be read together. Pick the time histories
together in the tree and run **Infer Geometry**. Every history must hold the same channels. Their
co-spectra are summed, so each test adds the rigid motions it excited.

A set of three single-axis tests, one along each axis, is the common case. On the free BARC of the
example below each such test alone, and two together, are placed only as a guess, which the reading
says. The three together place the sensors as accurately as one test with every drive running.

Three single-axis tests place the sensors only if the rotations are in the data as well as the
translations. A free structure driven off its center of mass rotates. A structure on a slip table
that only translates gives three motions, and no number of such tests gives six. Those three
still say how every sensor is turned.

## Where six motions do not stand clear

Six motions that each stand five times above the seventh are what makes a placement sure. Where
they do not, Infer Geometry places the sensors on the six strongest motions all the same. Each
motion counts by its amplitude, so the strong motions settle how the sensors are turned and the
weak ones settle where they are. The reading has a row, Six motions, that says how far the sixth is
from standing clear, and a row, Positions, that says what the positions rest on.

What the positions rest on is read from the three weaker motions themselves. A sensor's position
shows only in the body's rotation, and in a test that mostly translates the structure the rotation
is in those three. Where the layout fitted gives at least 98 % of them back as rigid motion, they
are the body turning, and the positions rest on them. In a synthetic case of three table tests on
a layout 0.6 m across, with rocking of its own at 0.3 % of the translation, the sixth motion stood
3.3 times above the seventh, the weaker motions were more than 99.9 % rigid, and the sensors of two
and three axes were placed to 10 mm at the median. The six motions are read in the lowest bands the
data moves in, where the bending is least.

Where the weaker motions are less than that, they are mostly what the structure does besides:
bending in the band, or noise. A layout fitted to that is a guess. The reading says the positions
are not to be relied on, and the directions are the ones the three strongest motions give as
translations. The same is said when the weaker motions hold fewer than twice as many numbers as
positions fitted to them, since a layout then fits them whatever they are; nine channels are too
few to tell.

Three tests of one drive each, whose rotation is in step with their translation, are such a case
however long they run. To first order that data gives the positions only up to a stretch of the
whole layout, whatever is fitted to it. Rotation that is not in step with the translation is what
places the sensors. Rigid Check scores any geometry, this one included, against the data
([`rigid-body-check.md`](rigid-body-check.md)).

## Tests on a table

A table that moves the structure along one axis gives every channel the same motion, scaled by how
far the channel's direction is from that axis. Where the sensor sits makes no difference. Three
such tests, one along each axis, hold the three translations and no rotation. A channel then reads
d . a0(t) and nothing of r, so the data says how each sensor is turned and not where it is.

With a geometry that holds the nodes, Infer Geometry reads the data this way when six motions do
not stand clear and three do. Where the geometry holds every sensor, the preview says the sensors
are turned and not placed. Its table gives the direction each channel reads along in place of a
position, and the 3-D view draws each sensor's arrows at its node. Where it holds only some of
them, the others are placed as well (see The sensors the geometry does not hold). With no such
geometry the sensors are placed on the six strongest motions as above, their directions the same
ones. One such test is one motion, and two tests are two; both are placed as a guess.

The band is the lowest run of bands in which the third strongest motion is at least five times the
fourth. Tests with one drive each hold three motions at every frequency, the bending
they drive included, so counting motions does not end the band below the first elastic mode. The
band ends at the first band whose three motions are no longer the three it started with.

A channel that does not read at right angles to the other channels of its node is not an axis of
that sensor, whatever its DOF says. Left in, it spoils the fit of every sensor, so a fit that leaves
more than 5 % unexplained is looked into as it is for sensors that are placed: the sensor that fits
worst is released, and the channel that is not square to the others is left out and named. A
channel labeled at another node that happens to be square to that node's axes is not found this
way, since translations do not say where a channel is.

The data leaves two things open. One turn of all the directions together reads the same, so with
nothing else given the axes of the first tri-axial sensor are taken as the global ones. The mirror
image of all the directions reads the same too. It is settled by taking the tri-axial sensors as
right-handed sets, and stays open when there is none.

### With a geometry that holds the nodes

A geometry that holds some of the nodes gives what the data does not. The sensors at its nodes are
drawn at their positions there. The directions are set in its frame: of all the turns, the one is
taken under which the most channels read within 15 degrees of the direction the geometry gives
them, through the coordinate system it measures each node in. The table then has a column for how
far each sensor's channels read from those directions, and each channel further off than 15 degrees
is named:

| What is found | What is said |
|---|---|
| A channel reads against its direction | Its polarity is reversed |
| A channel reads along another axis of its node | The axis it reads along, such as `30Z+` |
| Anything else | How many degrees it is from its direction |

This shows the mistakes that six rigid motions cannot (see Mistakes in the DOFs): the axes of a
tri-axial sensor renamed in a cycle, two axes reversed, and the polarity of a one-axis sensor. A
sensor mounted at an angle to its coordinate system shows as two or three channels the same number
of degrees off.

When fewer than half of the channels agree under any one turn, the reading says so, and the frame
is not to be relied on. A geometry whose nodes are all measured in the global system, with sensors
that are in fact turned every way, reads like this.

**Apply** then makes a geometry of the sensors, those the known geometry holds each at its node's
position and in the coordinate system the geometry measures that node in where that system is
turned from the global axes, and the others with the axes the data gives. A channel that reads more than 15 degrees from its direction in the
geometry is said, and the geometry made keeps the known coordinate system all the same. The span and the other mirror image have nothing to act on
here, since the geometry gives the layout, and are refused. Without a geometry that holds the
nodes, Apply makes the geometry of the sensors as the data placed them.

### The sensors the geometry does not hold

A geometry that holds some of the sensors, such as the few whose places were measured, leaves the
others to be found. Three translations do not place them. What does is the rotation the tests have
under their translations, which is in the motions below the three strongest. So the six strongest
motions are read as they are with no geometry, in the lowest bands the data moves in, and the
sensors are fitted to them with the known ones kept at their nodes. The known nodes give the frame
and the size, and the fit looks only for where the other sensors are. A known sensor is fitted
with the axes the three translations gave it, and is then given the coordinate system the
geometry measures its node in.

This takes three known nodes that are not in a line. With fewer, the others are turned and left
without a place, the reading says what is needed, and Apply makes a geometry of the known nodes
alone.

The reading says what the positions found rest on, as it does without a geometry. Where the layout
gives at least 98 % of the three weaker motions back as rigid motion, they are the body turning,
and the positions rest on them. In the synthetic case above, three table tests with rocking of
their own at 0.3 % of the translation, with four of the tri-axial sensors known, the other sensors
of two and three axes were placed within 30 mm in the known geometry's frame, and every axis was
within 0.2 degrees.

Where the weaker motions are less than that, the positions of the other sensors are a guess. The
reading and the table say so, each such sensor is put where it fits best no further along any
axis than twice the spread of the known nodes from their middle, and its axes are the ones the
three translations gave, which do not depend on where it is. A table that only translates, or that rocks only in step with its
drive, is such a case: the positions are not in that data, and a geometry made from it has the
right coordinate systems at places that are still to be measured.

The table has a row for every sensor, with its position, how far its channels read from the
geometry's directions where it holds the node, and whether it is at its node, placed from the
data, or a guess. The reading has the band the directions were read in beside the band the
positions were.

### A table that rocks

A table usually turns the structure a little as it moves it, in step with the translation. That
rotation is not a fourth motion: it is read as part of the translation, and it tilts the directions
read. The tilt is about the rotation's share of the motion across the sensors. Rocking that adds
3 % to the motion 0.3 m from the middle tilts the axes by one or two degrees, and leaves about 2 %
of the motion unexplained. The reading gives the motion not explained and the tilt that goes with
it. Above 5 % it warns. Above 15 % the three motions are not taken as translations, and the
sensors are placed on the six strongest motions instead, which is also what happens to one free
test that shakes along one axis and turns the structure about the other two.

Rocking that is not in step with the translation is a motion of its own. When it stands clear on
all three axes, the six motions are there and the sensors are placed as well.

## What the data cannot give

Three things are left open whatever the data, and the reading says which were settled.

The size. Every position scaled up, with the rotations scaled down by the same factor, gives the
same data. With nothing else given, the geometry has no length unit and the two sensors farthest
apart are one apart.

The mirror image. Every position reflected through a point, with the sensors' axes kept, gives the
same data. One of the two images is drawn, and **The other mirror image** takes the other.

The place of a one-axis sensor along its axis. Sliding it along the line it measures on changes
nothing it reads. It is placed on that line at the point nearest the middle of the other sensors,
and the table says it may be anywhere along the axis.

A geometry that holds some of the nodes settles these. The nodes are matched by number to the
sensors with two or three axes.

| Known nodes | What they give |
|---|---|
| Two, or more in a line | The size |
| Three not in a line | The size and the frame, and the sensors it holds stay as it has them |
| Four not in a plane | The mirror image as well |

With three known nodes that are not in a line, the sensors are first turned and moved onto them,
the one move that brings them nearest. Then every sensor the geometry holds is put at its node and
given the coordinate system the geometry measures that node in, and the other sensors are fitted
to the motion again with those fixed, so they are placed against the known nodes where the
geometry has them. A node measured along the global axes keeps the axes the data gives it, since a
geometry that gives positions alone measures every node that way and says nothing of how a sensor
there is turned. A node measured in a cylindrical or spherical system is held to that system's
directions at the node: radial, tangential and axial in a cylinder. To hold a sensor's
axes, measure its node in a coordinate system of its own. The held sensors are fitted with the directions the data gives their channels,
so a channel that the geometry has turned the wrong way does not move the other sensors; it is
said in the notes and in the Off column of the table, as for tests on a table, and the reading
counts how many of the held channels read within 15 degrees of their directions in the geometry.

A one-axis sensor whose node is in that geometry is slid along its axis to the point nearest the
node, or put at the node where the sensors were turned by three translations. When no node is known, type the span between the two sensors the reading names to give the
size. Select the geometry with the time histories in the tree; the form then asks whether it is the known
geometry, the shape, or both.

## Sliding a sensor of one axis

A sensor with one axis reads the same wherever it sits along that axis, so the data gives the line
it is on and never its place on the line. The 3-D view draws that line through it. With its node
in the known geometry it is put at the point of the line nearest that node.

Otherwise, in the frame of a known geometry, click in the 3-D view where the sensor sits: on the
surface of a model drawn behind the sensors, or beside it. The one-axis sensor whose line passes
nearest the place slides along its axis to the point of the line nearest it. Its row in the table
then says it was slid, the reading lists the sensors slid, and **Apply** makes the geometry with
them there. Click again to move it again. The sensor last clicked, or the first one-axis sensor
before any click, also has an arrow along its axis: drag the arrow to slide the sensor by hand,
which is the way to bring it onto a surface seen in the model. Without a known geometry the sensors
are in a frame of their own, where a place means nothing, and there is no click or arrow.

From a script, `slides` gives the distance along each sensor's axis:

```python
project.geometry_from_motion('Run 1', known='Some Nodes', slides={90: 0.05, 100: -0.02})
```

## A model behind the sensors

When there is a model of the structure, select it with the histories, name it as **Model drawn behind the sensors** and the
preview draws it with the sensors, see-through, so each sensor can be seen against the surface it
should sit on. The model is only drawn: it takes no part in the fit, and nothing of it goes into
the geometry that Apply makes.

The two can be drawn together only when the sensors are in the model's coordinates. That is so
once a geometry holding some of the nodes, in those coordinates, has set the sensors in its frame:
three known nodes that are not in a line for sensors placed by six motions, or the geometry that
holds the nodes for tests on a table. With no such geometry, with a span, or with two known nodes
that give the size alone, the sensors are in a frame of their own and the model is refused. It is
refused as well when one of the model and the known geometry has a length unit and the other has
none.

## Apply

**Apply** adds the geometry, named for the first history with "Sensors" added. Each sensor is one
node, numbered as its DOFs name it, placed in the global system and measured in a coordinate system
of its own whose axes are the sensor's. The geometry is linked with the histories when their group
has no geometry yet, so the data animates on it.

From a script:

```python
import hertzforge

project = hertzforge.Project.open('test.hforge')
found = project.motion_sensors('Run 1', 'Run 2', 'Run 3')      # the reading; adds nothing
print(found.motion.band, found.misfit, found.notes)
made = project.geometry_from_motion('Run 1', 'Run 2', 'Run 3', known='Some Nodes')

# three tests on a table: turned, not placed, and compared with the geometry's coordinate systems
turned = project.motion_sensors('Table X', 'Table Y', 'Table Z', known='Layout')
print(turned.turned_only, turned.agree, turned.off['12Z+'], turned.notes)
```

## An example with a known answer

`hertzforge.demo.sensor_motion` puts fourteen accelerometers on the BARC of bricks: five tri-axial,
four with two axes and five with one, each flat on an outer face with its Z+ along the outward
normal and turned its own way about it. The BARC hangs free and is driven by random forces at the
four bottom corners of its box. The responses are computed with the package's own tools (the modes,
their response to the forces in time, and the expansion to the sensors' axes), and white noise of
0.0001 g/√Hz is added. Its first elastic mode is at 191 Hz.

```python
from hertzforge.demo import sensor_motion

project = sensor_motion.project()
found = project.motion_sensors('BARC Random', known='BARC Sensors (true)')
project.geometry_from_motion('BARC Random', known='BARC Sensors (true)', name='Found')
```

With four of the tri-axial sensors known, the other sensors of two and three axes are placed within
0.25 mm on a structure 0.2 m tall, the line of every one-axis sensor passes within 0.25 mm of its
true place, and every measured axis is within 0.25 degrees of the true one.
`sensor_motion.project(sensor_motion.AXIS_TESTS)` makes the three single-axis tests of Several
tests instead.

## Mistakes in the DOFs

A DOF labeled wrong makes a layout that no rigid sensors fit. When the first fit leaves more than
5 % of the motion unexplained, it is looked into: the sensor that fits worst is released, each of
its channels fitted on its own with nothing assumed from its node, and then the next worst, up to
three. When the other sensors then fit, leaving under 1 % unexplained, the released channels' own
lines say what is wrong, and the sensors that were labeled right are placed as if nothing were
wrong. A fit that leaves more says nothing reliable about the released channels. When releasing up
to three sensors does not make the rest fit, it is done again with each release also fitted from a
few random starts, and a random start is kept only when it fits.

| Mistake | What is said |
|---|---|
| Two axes of a tri-axial sensor exchanged, or one reversed | The sensor is named as a left-handed set. It is placed, and its row says "left-handed as labeled" |
| A channel labeled at another sensor's node | The channel is named and left out of that node, with the sensor its line passes through |
| A one-axis sensor labeled as an axis of another node | The channel is named and left out, as measuring somewhere else |

A left-handed sensor has one axis reversed or two exchanged, and the data cannot say which, since
every such correction gives a sensor that fits. Its arrows are drawn the way its channels read, so
the three do not make a right-handed set in the view. The coordinate system it is given on Apply
keeps its X and Y and has its Z reversed, which is one of the corrections and may not be the right
one: correct the DOF with **Rename DOF** and run again.

Channels relabeled among themselves, such as two axes exchanged or a set of channels wired one
off, cannot be corrected one rename at a time, since each rename would put two channels at one
DOF on the way. Correct them together: copy the right labels, either with Cmd-C on the channels of
a history that has them or as a column of DOFs from a spreadsheet, then pick the channels under the
history to correct and paste with Cmd-V. The labels go to the channels in the order the project
tree lists them, all at once, on every history picked and on everything computed from it, and a
paste that would put two channels of one quantity at one DOF is refused whole. **Paste Labels**,
under Rename DOF, does the same from a form.

Some mistakes leave a layout that fits as well as the right one, and are not found:

- the axes of a tri-axial sensor renamed in a cycle (X to Y, Y to Z, Z to X);
- two axes of a tri-axial sensor both reversed;
- the two axes of a two-axis sensor exchanged;
- the polarity of a one-axis sensor.

Each is the same sensor turned another way. A geometry that holds the node does not show these
when the sensors are placed by six motions, since only its position is compared. Tests that hold
the three translations alone are compared with the coordinate systems of such a geometry, and do
show them (see Tests on a table).

Releasing a sensor needs twenty independent conditions left among the others (see Reading the
result), which five tri-axial sensors give once one of them is released. With fewer the mistake is
not named, and the reading says only that the motion is not explained by rigid sensors.

## Reading the result

The motion not explained is what is left of the six measured directions after the best layout of
rigid sensors is fitted to them. It is a fraction of a percent on the example. When it stays above
5 % after the DOFs were looked into, the reading warns. The cause is then something other than a
label: a sensor on a part that moves on its own in the band, or a band that reaches into the
bending.

A direct solution needs twenty independent conditions among the sensors. Tri-axial sensors give 6,
11, 15, 18 and 20 for one to five of them, a sensor of two axes three more and a sensor of one axis
one more. A set with fewer (four tri-axial sensors alone, or three and one of two axes) is fitted
from random starting layouts instead. When those starts do not reach a close fit, the reading says
the layout may not be the right one. Sets with no tri-axial sensor at all are the hardest to place,
and more sensors with two or three axes settle it.
