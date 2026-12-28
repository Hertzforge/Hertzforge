# Sensor positions from the data

A test is sometimes left with its data and no record of where the accelerometers were or how they
were turned, or with a geometry that holds only some of them. Two actions read this from the time
histories, from the way the structure moves at low frequency, and make a geometry with a node and a
coordinate system for each sensor. A third sets that geometry at the size and in the frame of one
that holds some of the nodes.

| Action | Data it needs | What it gives |
|---|---|---|
| **Infer Geometry** | Tests that turn the structure as well as move it, such as a free structure driven by several shakers | Where each sensor is and how it is turned |
| **Infer Orientations** | Tests that move the structure along three axes and hardly turn it, such as three tests on a vibration table | How each sensor is turned. The positions come from a geometry that holds the nodes, and a sensor in no geometry is put at the origin |
| **Align Layout** | A geometry Infer Geometry made and one that holds some of its nodes. No time history | The layout at the right size, in the known geometry's frame, and the known nodes that do not agree with it |

This guide is written for the test engineer doing that. It covers what the data must hold, the
preview and its settings, reading several tests together, tests on a table, what the data cannot
give, and an example on the BARC whose answer is known.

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

The positions and turns of all the sensors are fitted to that together, from random starting
layouts. A start that ends in a close fit has found the layout; with few channels for the number of
sensors a second must end in the same one. Where none does, the search goes on until at least 24
have been tried and three have ended in the same best fit, or until 96 have been tried, and the
reading says when they did not agree. Infer Geometry takes no position as known: it reads the
signals and nothing else. Find the layout first, then align it to what is known (see Align Layout).
Thirty tri-axial sensors take a second or two.

The channels of one node are taken as one sensor. A record at `12X+`, one at `12Y+` and one at
`12Z+` are a tri-axial sensor at node 12, and the directions are the sensor's own axes, not the
global ones.

## What the data must hold

- Time histories of accelerations, velocities or displacements with their units declared, all of
  one quantity. Forces and other quantities in the same history are left out, as are rotations and
  records with no node; the preview says what was left out.
- At least seven channels of translation. Three tri-axial sensors are the least that can be placed.
- All six rigid motions, for Infer Geometry to place the sensors well. A free structure driven by several shakers
  that push different ways has them. A test that shakes along one axis usually does not; several
  such tests can be read together (see Several tests). Where six motions do not stand clear the
  sensors are placed all the same, and the reading says how far to rely on it (see Where six
  motions do not stand clear). Infer Orientations needs the three translations and no rotation.
- A band below the first elastic mode in which the structure is excited.
- Small rotations, a few degrees at most, for Infer Geometry. The fit leaves out the centripetal
  acceleration, which grows with the square of the turning rate. On simulated tests of a 0.6 m
  structure moved at 1 to 4 Hz, rotations of 5 degrees RMS left the positions within 3 mm.
  Rotations of 8 degrees or more gave a wrong layout, and the reading said that about a third of
  the motion was not explained.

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

The table lists each sensor: its node, the axes it measures, its position, how far that position is
expected to be off (see How far off the positions are), the percentage of its motion that is not
explained, and a note where it has one axis or its DOFs look wrong. The reading beside it gives the band, the number of lines in it,
the motion not explained over all channels, and what was and was not settled about the size and the
mirror image.

| Setting | What it does |
|---|---|
| Band from, Band to | The band the rigid motion is read in, in Hz, each edge taken midway between two lines. Left at 0 and 0, the band is chosen |
| Span of the two farthest sensors | The distance between the two sensors the reading names, which gives the layout its size |
| The other mirror image | Takes the mirror image of the layout |

### The band

When no band is set, it is chosen on those singular values: the lowest run of bands in which the
sixth is at least five times the seventh. The run has to start within three bands of
the lowest one in which anything stands clear of the noise. A band higher up in which six motions happen to
stand clear among the elastic modes is not taken.

The run also ends where the six motions stop being the ones it started with. Near a mode the
bending can grow past the weakest rigid motion and take its place, with six still standing clear, so
the count alone could let the band run up close to the first elastic mode. A band ends the run when
a direction of its six is more than 0.2, as a sine, outside the six of the first band, which is
about what noise at a fifth of a motion does to it.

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
example below each such test alone is placed only as a guess, which the reading says. The tests along
X and Y together hold five of the six motions, and place the sensors of two and three axes. The three
together place the sensors as accurately as one test with every drive running.

Three single-axis tests place the sensors only if the rotations are in the data as well as the
translations. A free structure driven off its center of mass rotates. A structure on a slip table
that only translates gives three motions, and no number of such tests gives six. Those three
still say how every sensor is turned, which Infer Orientations reads.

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

The directions do not need the rotation, so they are also read from the three strongest motions
alone, as Infer Orientations reads them. Where the two readings differ by more than the three
motions leave unexplained, the difference is the error of the layout, and the sensors are given the
directions of the three motions. A note says so and how good they are. No position changes.

Where the weaker motions are less than 98 % rigid, they are mostly what the structure does besides:
bending in the band, or noise. A layout fitted to that is a guess, and the reading says that its
positions are not to be relied on. The directions are still those of the three strongest motions
where those can be read, and the note says when they are a guess too. A DOF
labeled wrong can also be why, and is not named where the rotation is this weak; Infer Orientations
names it. The same is said when the weaker motions hold fewer than twice as many numbers as
positions fitted to them, since a layout then fits them whatever they are; nine channels are too
few to tell.

Three tests of one drive each, whose rotation is in step with their translation, are such a case
however long they run. To first order that data gives the positions only up to a stretch of the
whole layout, whatever is fitted to it. Rotation that is not in step with the translation is what
places the sensors. Rigid Check scores any geometry, this one included, against the data
([`rigid-body-check.md`](rigid-body-check.md)).

## Infer Orientations

A table that moves the structure along one axis gives every channel the same motion, scaled by how
far the channel's direction is from that axis. Where the sensor sits makes no difference. Three
such tests, one along each axis, hold the three translations and no rotation. A channel then reads
d . a0(t) and nothing of r, so the data says how each sensor is turned and not where it is.

Pick the histories of the three tests together and run **Infer Orientations**. Its table gives the
direction each channel reads along in place of a position. The 3-D view draws each sensor's arrows
at its node in the geometry selected with the histories, and a sensor that geometry does not hold at
the origin. With no geometry selected every sensor would be at the origin, so the view sets them out
on a grid to be read. **Apply** makes a geometry of every sensor, named for the first history with
"Orientations" added: at its node where the geometry selected holds it, and at the origin where it
does not, or where there is none. A sensor's directions do not depend on where it is, so they are as
good at the origin as at its node.

A sensor with no known position has blank coordinates in that geometry, and is only drawn at the
origin. A node with a blank coordinate is not a known one to Align Layout, and one really at the
origin is. To keep any other node from being taken as known, clear one of its coordinates in the node table: open the cell, empty it and
press Return. The node is still drawn where it was. To clear several cells, select them, press Return, empty the cell that opens and press
Return again. The Delete key removes the selected nodes and does not clear their cells. Typing the
blank ones gives the node a position again. Blank coordinates are kept in an `.hforge` file; other
formats have no place for them, and hold where the node is drawn. Rigid Check leaves out the
channels of a node with a blank coordinate, and Merge Nodes leaves such a node alone.

One such test is one motion, and two tests are two. Both are refused with the singular values drawn,
as is a test that turns the structure as much as it moves it, which Infer Geometry reads.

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

### Against a geometry that holds the nodes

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

The sensors it holds are given its coordinate system at the node where that system is turned from the
global axes, and the others the axes the data gives. A channel that reads more than 15 degrees from
its direction in the geometry is said, and the geometry made keeps the known coordinate system all
the same.

### A table that rocks

A table usually turns the structure a little as it moves it, in step with the translation. That
rotation is not a fourth motion: it is read as part of the translation, and it tilts the directions
read. The tilt is about the rotation's share of the motion across the sensors. Rocking that adds
3 % to the motion 0.3 m from the middle tilts the axes by one or two degrees, and leaves about 2 %
of the motion unexplained. The reading gives the motion not explained and the tilt that goes with
it. Above 5 % it warns. Above 15 % the three motions are not taken as translations and the reading
is refused, as it is for one free test that shakes along one axis and turns the structure about the
other two.

One kind of rocking tilts the directions and does not show in the motion not explained: each test
turning the structure, in step, about the axis it moves it along. Every sensor then reads as if it
were mounted turned by that much. In synthetic tests with 3 % of it 0.3 m from the middle, the
directions were 1.3 degrees off at the median and less than 0.1 % of the motion was unexplained. A
geometry with measured directions shows it, as sensors that all read a degree or two off.

Rocking that is not in step with the translation is a motion of its own. When it stands clear on
all three axes, the six motions are there and Infer Geometry places the sensors as well. When it is
weaker than that, Infer Geometry can still place them (see Where six motions do not stand clear).

## What the data cannot give

Three things are left open whatever the data, and a fourth where no sensor has three axes. The
reading says which were settled.

The size. Every position scaled up, with the rotations scaled down by the same factor, gives the
same data. With nothing else given, the geometry has no length unit and the two sensors farthest
apart are one apart.

The mirror image. Every position reflected through a point, with the sensors' axes kept, gives the
same data. One of the two images is drawn, and **The other mirror image** takes the other.

The place of a one-axis sensor along its axis. Sliding it along the line it measures on changes
nothing it reads. It is placed on that line at the point nearest the middle of the other sensors,
and the table says it may be anywhere along the axis.

The direction of the axes, with no tri-axial sensor. Every axis of every sensor reversed at once,
with the whole motion reversed, gives the same data. A tri-axial sensor settles it, since its X, Y
and Z are a right-handed set. With none, the layout comes out one way or the other by chance, and
the reading warns with a row, Direction of the axes. The positions are the same either way. With
only one tri-axial sensor its labels are what settles it: if one of its axes is reversed, or two
are exchanged, every other sensor comes out reversed, the layout fits, and nothing is said.

A geometry that holds some of the nodes settles these, with Align Layout.

## Align Layout

Select the geometry Infer Geometry made and a geometry that holds some of its nodes, and run **Align
Layout**. It moves the layout as a whole, by one turn, one shift and one size, to where the known
nodes set it. It reads the two geometries and no time history, so the shape of the layout is what
the data gave and does not depend on what was known. The nodes are matched by number, and a sensor
of one axis has no part in the move, since its place along the axis is open.

| Known nodes | What they settle |
|---|---|
| Three not in a line | The size and the frame |
| Four not in a plane | The mirror image as well |
| Two, measured in their sensors' own coordinate systems | The size and the frame |
| Three not in a line, measured in their sensors' own coordinate systems | The size, the frame, the mirror image and the direction of the axes |

The known geometry is not taken to be right. The move is fitted to the known nodes that agree with
each other, and a node that does not is named, is left out of the move, and has a line drawn from
the sensor to it. **Known nodes agree within** says how close is agreement, as a part of the distance
between the two farthest sensors. It is 2 % unless it is changed, or three times the error the data
expects of the sensor where that is more.

In twenty synthetic layouts 0.6 m across with four nodes measured to 2 mm, one of them 50 mm wrong,
the wrong node was named every time and the sensors that were not known came out within 4 mm at the
median. One move fitted to all four nodes put them more than 10 mm off.

The more nodes are known, the smaller the mistake that is found. Among four nodes one that is 20 mm
wrong on such a layout is seldom found, and the other sensors are then several millimeters off.
Among six, one 30 mm wrong is nearly always found.

A known sensor is where the data puts it when that is further from its known position than three
times the error the data expects of it. Nearer than that the data does not tell the two apart, and
the sensor is given at its known position. The table says which was done for each, and how far the
data puts it from its known position. Its directions are the data's either way.

Where the known geometry measures nodes in coordinate systems of their own, those turn the layout
too, if at least half of the channels read within 15 degrees of them under one turn. In a layout
whose six motions do not stand clear they set the turn alone, since the positions are then the less
certain. A channel that reads further than 15 degrees from its known direction is named, with the
axis it does read along, and keeps the direction the data gives. A node measured along the global
axes says nothing of how its sensor is turned, since a geometry that gives positions alone measures
every node that way. A node in a cylindrical or spherical system is compared with that system's
directions at the node: radial, tangential and axial in a cylinder.

A layout that is a guess cannot show that a known position is wrong. The known sensors are then given at
their known positions, the others are no better than the guess, and the reading says so.

A layout given a span keeps its size, and the reading says what size the known nodes would make it.

**Apply** moves the layout in place, so it stays linked with its histories. What the data gave is
kept with the geometry and in its `.hforge` file, and Align Layout always starts from that: it can be
run again with another geometry, and the result is the same as if the first had not been used.

### Sliding a sensor of one axis

A sensor with one axis reads the same wherever it sits along that axis, so the data gives the line
it is on and never its place on the line. The 3-D view draws that line through it. One that is a
known node is put at the point of the line nearest that node.

For the others, click in the 3-D view where the sensor sits: on the
surface of a model drawn behind the sensors, or beside it. The one-axis sensor whose line passes
nearest the place slides along its axis to the point of the line nearest it. Its row in the table
then says it was slid, the reading lists the sensors slid, and **Apply** moves the layout with
them there. Click again to move it again. The sensor last clicked, or the first one-axis sensor
before any click, also has an arrow along its axis: drag the arrow to slide the sensor by hand,
which is the way to bring it onto a surface seen in the model.

### A model behind the sensors

When there is a model of the structure in the known geometry's coordinates, select it as well. The form
asks which geometry holds the nodes and which is the **Model drawn behind the sensors**. The
preview draws it with the sensors, see-through, so each sensor can be seen against the surface it
should sit on. The model is only drawn: it takes no part in the move, and nothing of it goes into
the layout. It is refused when one of the model and the known geometry has a length unit and the
other has none.

### From a script

```python
aligned = project.geometry_alignment('Run 1 Sensors', 'Some Nodes')    # the reading; moves nothing
print(aligned.used, aligned.left_out, aligned.gap, aligned.notes)
project.align_layout('Run 1 Sensors', 'Some Nodes', slides={90: 0.05, 100: -0.02})
```

`slides` is how far each one-axis sensor goes along its axis.

## The geometry Infer Geometry makes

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
made = project.geometry_from_motion('Run 1', 'Run 2', 'Run 3')

# three tests on a table: turned, not placed, and compared with the geometry's coordinate systems
turned = project.motion_orientations('Table X', 'Table Y', 'Table Z', known='Layout')
print(turned.agree, turned.off['12Z+'], turned.notes)
made = project.orientations_from_motion('Table X', 'Table Y', 'Table Z', known='Layout')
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
found = project.geometry_from_motion('BARC Random', name='Found')
project.align_layout(found, 'BARC Sensors (true)')
```

Aligned to four of the tri-axial sensors, the other sensors of two and three axes are placed within
0.25 mm on a structure 0.2 m tall, the line of every one-axis sensor passes within 0.25 mm of its
true place, and every measured axis is within 0.25 degrees of the true one.
`sensor_motion.project(sensor_motion.AXIS_TESTS)` makes the three single-axis tests of Several
tests instead.

## Mistakes in the DOFs

A DOF labeled wrong makes a layout that no rigid sensors fit. When the first fit leaves more than
5 % of the motion unexplained, it is looked into. With 18 channels or more, a layout is fitted in
which every channel is a sensor of its own and nothing is assumed from its node. The lines it finds
say which nodes hold channels that are not the axes of one right-handed sensor, and those sensors
are released into their channels. With fewer channels, or where that does not settle it, the sensor
that fits worst is released, and then the next worst, up to three. When the other sensors then fit,
leaving under 1 % unexplained, the released channels' own lines say what is wrong, and the sensors
that were labeled right are placed as if nothing were wrong. A fit that leaves more says nothing
reliable about the released channels.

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

Each is the same sensor turned another way. A geometry that measures the node in its sensor's own
coordinate system shows them, with either action.

A released channel has four numbers to fit where a sensor has six, so releasing needs data to spare.
Three tri-axial sensors do not have it, and four have it for two of them. With fewer the mistake is
not named, and the reading says only that the motion is not explained by rigid sensors.

## Reading the result

The motion not explained is what is left of the six measured directions after the best layout of
rigid sensors is fitted to them. It is a fraction of a percent on the example. When it stays above
5 % after the DOFs were looked into, the reading warns. The cause is then something other than a
label: a sensor on a part that moves on its own in the band, a band that reaches into the bending,
or a structure that turned more than a few degrees.

### How far off the positions are

The reading has a row, Position error, and the table a column, Expected error. Both come from the
fit: what it leaves unexplained is taken as noise on every channel, and the error is how far noise
of that size moves each sensor. It is one standard error. For a one-axis sensor it is the error
across the axis, since the place along it is not in the data. The reading gives it as a part of the
distance between the two sensors farthest apart, for a typical sensor and for the worst one, and
warns when it is over 2 % for the typical one.

It is the error of the sensors against each other. Once a layout is aligned its frame has an error of its
own, from the known nodes it was set on, and a sensor far from them can be off by more: with four known nodes
and weak rocking, up to about four times the error given. Align Layout says how far the known nodes are from
where the data puts them.

In synthetic layouts from 0.1 to 3 m across, with one, two and three axes and with six clear
motions or weak rocking, the true error of a typical sensor was mostly within a factor of two of
the expected one, from 0.1 mm to more than 100 mm. The estimate has three limits:

- It counts what looks like noise. A sensor with a wrong gain, or a known node that is not where the
  geometry has it, adds an error it may not show.
- With fewer than twelve channels, such as three tri-axial sensors, too little is left over to read
  the noise from. The true error is then about three times the expected one, sometimes more, and
  the reading says so.
- Positions that are a guess have none, and neither has a sensor kept at its node in a known
  geometry.

Positions that rest on weak rocking can have a large expected error. That the weaker motions are the
body turning says the positions are in the data, and the expected error says how well.

### Sensors that are hard to place

Sets with no tri-axial sensor, or one alone, are the hardest to place: about one start in twenty finds
the layout of one tri-axial sensor and six of two axes, where one in three finds that of three tri-axial
sensors. When the starts neither reach a close fit nor agree, the reading says the layout may not be
the right one. More sensors with two or three axes settle it.
