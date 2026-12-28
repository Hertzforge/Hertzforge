# Strain and Stress Shapes

A mode shape is a displacement at every node. Its strain is the derivative of that displacement, and
in a finite element model the derivative is continuous inside an element and jumps from one element
to the next. So Hertzforge reads strain and stress element by element, the way an Exodus file holds
element variables, and keeps them as an element shape set beside the shape set they were read from.

## Reading a set

In the app, select a shape set solved on a model of solids (Solve Modes) and the model's geometry
together, and click Strain/Stress. It asks nothing: it reads what is picked in the project tree and adds the set to the shape set's group,
named RC Plate Modes Strain/Stress for a shape set named RC Plate Modes. That is every mode, unless
some are picked under the shape set, and every group of solids, unless element groups are picked
beside it. To pick groups, Cmd-click (Ctrl-click on Windows and Linux) each one under the model's
geometry with the shape set still picked. The reading beside the new set's drawing names the groups
and modes it was read at and says how large it is. Each click adds a set and replaces none.

Strain in a large model takes a lot of memory: the RC plate's 52,000 bricks at nine stress points
each, for 38 modes, are 0.8 GB. A set past 1 GB is refused with its size, how many modes would fit
and the groups that take the most, so pick the groups the question is about (the RC's channels and
beam are 800 bricks).

From Python:

```python
name = project.element_shapes('RC Plate Modes', groups=['right channel', 'left channel', 'beam'])
read = project[name]
read.values('stress', 'xx', 6)          # each element's xx stress at its centroid, mode 7
read.stress[6, read.rows_of(read.elements[0])]   # one brick's nine stress points, all six components
read.strain_energy()                    # per mode, half the weighted stress dot strain
```

## What a set holds

Every row is a stress point: one element at its centroid (point 0) or at one of the points of the
volume rule its stiffness was integrated with (points 1 on). A brick has nine rows, a wedge seven, a
ten-node tetrahedron 28 and a four-node tetrahedron two. For each mode and row the set holds the six
strain components, in the order xx, yy, zz, xy, yz, xz, in the global axes, per unit modal
coordinate. The shear strains are engineering shears (du/dy + dv/dx). Each row also has its position,
its weight, which is its share of the element's volume and zero at the centroid, and its element's
elasticity.

Stress is not stored. It is the strain times the elasticity, worked out when it is drawn or asked
for, so a set is half the size it would be with both. The elasticity is the one the modes were solved
with: a material changed on the model afterward does not change the stress of a set already read.
A project saved with the stress in it opens with the elasticity found from its strain and stress.

The components are what a response calculation needs. They are linear in the modal coordinates, so
a response's stress at a point is the sum over the modes of each mode's stress times its modal
coordinate. Von Mises and principal stresses are not linear in the modal coordinates, so they are
found from the summed components, not summed themselves.

The values come from the element's own strain matrix and elasticity, the ones its stiffness is
built from. For the brick, its internal strains (Wilson's incompatible modes and six more
shears, which let one flat brick bend as a thin plate) are recovered from the nodal displacements
before the strain is formed, through the same static condensation the stiffness used. Read at the
rule's points with their weights, a mass-normalized mode's strain energy over the whole model is
omega^2 / 2, which is a check a reader can make with `strain_energy`.

Solids are covered: bricks (element types 115 and 104), wedges (112 and 101) and tetrahedra (111
and 118). A group of plates, beams or any other element is refused by name; point masses, springs,
rigid links and grounds hold no strain field and are passed over when no groups are named.

## Strain at a gauge

A channel table's channel of type strain, with a node and a direction, is a strain gauge: it reads
the normal strain along its direction at its node, in the node's displacement frame. Each solid
meeting at the node is read there through its own strain matrix, the brick's internal strains
included, and the strain tensors are averaged over those solids. A gauge turned end for end reads
the same. The node has to be on the solid's surface, and the direction in the surface there, within
10 degrees of one of the outside faces at the node; an inside node, a node on no solid with a
material, and a direction out of the surface are refused by name. A gauge reads the strain at a
point, where a real gauge averages over its grid, so the mesh around a gauge wants to be finer than
the grid is long.

When the table is on a test geometry and the shape set on the model, each strain channel's node is
matched to the model's nearest node, as Project onto Basis DOFs matches it, and its direction is
taken on the test geometry. A channel with no model node in reach is dropped and named.

Expand to Physical Responses with modal FRFs and a channel table answers each strain channel with
its strain per unit force, each mode's gauge strain standing where a shape's row would, beside an
acceleration at the same node and direction if there is one. The reading says how many strain
channels it read as gauges. Project onto Basis DOFs onto a table leaves strain-only channels out,
since a shape set holds displacements, and its reading says which. From Python:

```python
values, dofs, report = project.gauge_strains('RC Plate Modes', 'RC Plate Channels')
# values is (modes, strain channels), strain per unit modal coordinate
```

## Reading it with care

- A truncated set of modes converges more slowly for stress than for displacement. A response built
  from the modes up to some frequency gets the displacement nearly right with few modes, but the
  local stress near supports, bolts and other stiff details needs the higher modes and the static
  correction they stand in for. Check the stress there against a set solved to a higher frequency.
- Stress from linear elements converges more slowly with the mesh than their displacement does. A
  stress that changes quickly from one element to the next needs a finer mesh there.
  The integration points read the strain better than the nodes would, which is why the set is kept
  at the points and not averaged to the nodes.
- A rigid-body mode at 0 Hz strains nothing. What it holds is round-off, and the view draws it at
  zero.

## The view

Select the set and its geometry. The model is animated in the modes picked, with each element read
drawn in its own flat color at its centroid; the rest of the model is drawn gray. The menu at the
top of the view chooses the color: von Mises, Tresca, a principal stress or one component of the
stress, or one component of the strain. It opens on von Mises, and remembers what was chosen for the
next set. The motion keeps going while the color changes. With element groups picked in the tree
beside the set, only theirs are colored, and the view's note names them.

The scale is in the display system's units (psi in the inch systems) and runs to each mode's own
largest value, so a mode's colors say where its stress is, and not how it compares with another
mode's. Type a maximum under the color bar to hold every mode to one scale; clear it to go back.
Each mode's scalar is formed from its tensor at each point of its cycle, so the colors swing with the
shape; a component runs from minus the mode's largest value to plus it, von Mises and Tresca from
zero. The view reads the displacement from the shape set the strain was read from; with that set
gone, the modes are drawn still, and the note says so.

## Stress as the model moves

Select the geometry, the set and a time history of modal displacements together, and the clip plays on
the model, colored the same way and with the same menu. The shape set does not need to be selected:
the element shape set names the one it was read from. At every frame each element's tensor is the sum over the played modes of its shape times the
mode's coordinate at that instant, and the color is the scalar of that sum: the service sends each
mode's tensors once, and the 3-D view sums them as it sums the displacement, so a long clip on a large
model is never stored element by element in time. The scale is the clip's largest value of the scalar
over every element and frame, or the maximum typed, so every frame, and every clip drawn to one
maximum, reads on the same colors. The clip has to be modal displacement of the shape set the strain
was read from, and the set has to hold every mode the clip plays.

A recording does the same with no window open, the legend drawn into each frame:

```python
from hertzforge.record import Recording, record

record(project, Recording(geometry='RC Plate', data='Pseudoinverse Deformation',
                          shapes='RC Plate Modes', strain_stress=name, color='von_mises',
                          frame=['right channel', 'left channel', 'beam'],
                          color_groups=['right channel', 'left channel', 'beam'],
                          color_max=25.0, units='mm-kg-N-s'), 'pinv.mp4')
```

`hertzforge record` takes the same settings as `--strain-stress`, `--quantity`, `--color`,
`--color-max`, `--color-groups` and `--units`, and `hertzforge still` with them draws one frame of
the clip at `--at` seconds, or of a mode at `--at` of its cycle, to a PNG.

## RMS stress under a random response

RMS Stress finds each element's RMS von Mises stress over a frequency band. In the app, select the
element shape set, the model's geometry and a CPSD together and click RMS Stress. It opens drawn,
over every line of the CPSD. Drag the band on the CPSD's plot, or type its ends, and it is drawn
again; Apply adds the stress to the project beside the element shape set.

The CPSD is one of two kinds. A force CPSD at DOFs on the model is the usual one: the forces are
applied to the modes the strain was read from, with those modes' frequencies, damping and modal
masses. Forces measured on a test geometry are applied at the model's nearest nodes, so in the app
that geometry is selected too, and a force with no node near it is refused by its DOF. The other
kind is the CPSD of the modal displacements, which Compute Modal Responses makes with its quantity
set to displacement. Both need every cross term, because stress depends on how the forces or the
modes move together. A drive that is uncorrelated with another has a cross term of zero, and the
zero has to be there. Modes at 0 Hz strain nothing and are left out.

The mean square of von Mises stress at a point comes from the covariance of the modal displacements
over the band and the modes' stress components at the point (Segalman, Fulcher, Reese and Field,
*Journal of Sound and Vibration* 230 (2), 2000). An element's mean square is the average over its
volume, from the values at its rule points, and its RMS stress is the square root of that, so the
stress at one point of the element can be higher. No stress spectrum is formed for any element, so
the size of the model costs little.

The model is drawn still, with the elements read in color and the rest gray, on a scale from zero to
the largest RMS stress. The reading beside it says which element that is and the RMS stress over the
whole volume. Select the stress and the model's geometry to see it this way again. The stress on its
own opens as a table of its elements, the highest first.

## Comparing two RMS stresses

Compare Stress divides one RMS stress by another on each element, in dB. It is made for a component
that is on its service structure in one model and on a test fixture in the other. Select the test's
stress first and the field's second, and click Compare Stress. The two stresses give the scatter
plot and the scores; select a geometry with them to see the ratio on that model too. From Python, a
stress read in another project can be added to this one first, as below.

The two models number their elements differently, so elements are matched by their place and volume:
the centroids within 1 % of the element's size, and the volumes within 1 %. The component has to
have the same mesh and be at the same place in both models. An element that only one stress has is
left out, and the reading says how many there were. Solving a model moves the nodes of a mated
surface onto the surface they are tied to, so an element beside a tie that only one of the models
has can differ in volume by more than 1 %, and is then left out too.

On the model, an element within the tolerance is gray, one where the test is higher is red and one
where it is lower is blue. The tolerance is 3 dB unless another is typed, and each step of color is
as wide as the tolerance. The scatter plot has a dot for each element, the test's
RMS stress against the field's, with a solid line where they are equal and a dashed line at each
side of the tolerance. Pointing at a dot gives its element, both stresses and the ratio. Both axes
have one range and one Lin/Log choice. A log axis has no place for an element with zero stress, and
the plot says how many it left out.

Three scores are given, each weighted by the elements' volumes, so that a finer mesh in one corner
does not make that corner count for more:

- the RMS error, the root mean square of the ratio in dB;
- the mean of the ratio in dB, above zero when the test is higher than the field;
- the share of the volume within the tolerance.

An element where the field has no stress has no ratio and is not scored. If the test has no stress
in an element that the field strains, the ratio there is minus infinity, and the reading says that
the error and the mean are not finite.

Both results are saved in the project. When the CPSD, the modes or either stress changes, the result
is marked as out of date and can be refreshed. A stress is labeled as simulated when its modes were
solved on a model or its response is simulated, and a comparison when either of its stresses is.

From Python, with the field in one project and the test in another:

```python
import hertzforge
from hertzforge.still import Still, write_still

component = ['right channel', 'left channel', 'beam']

service = hertzforge.Project.open('service.hforge')
strain = service.element_shapes('BARC Modes', groups=component)
field = service.compute_element_stress(strain, 'Field Forces', band=(20, 2000))

project = hertzforge.Project.open('plate test.hforge')
strain = project.element_shapes('RC Plate Modes', groups=component)
test = project.compute_element_stress(strain, 'Drive Forces', band=(20, 2000))
project.add('Field RMS Stress', service[field])

name = project.compare_element_stresses(test, 'Field RMS Stress', tolerance_db=3)
scores = project[name]
print(scores.error_db, scores.mean_db, scores.within)       # dB, dB, and a share from 0 to 1
```

Each result can be drawn to a PNG for a paper or a report. `write_still` draws a stress or a
comparison on its model, or on the component alone, and `save_figure` draws the scatter plot. Both
use Chrome, Chromium or Edge, which has to be installed.

```python
write_still(project, Still('RC Plate', stress=test, units='in-slinch-lbf-s', theme='light'),
            'stress.png')
write_still(project, Still('RC Plate', stress=name, alone=True, theme='light'), 'ratio.png')
hertzforge.save_figure('scatter.png', project[name], width=620, height=640)
```

The command line draws the same pictures from a saved project. `hertzforge still` takes `--stress`
with the name of a stress or a comparison, and `hertzforge figure` draws a comparison's scatter plot:

```bash
hertzforge still tests.hforge -o stress.png --geometry 'RC Plate' --stress 'Drive Forces RMS Stress' --units in-slinch-lbf-s --color-max 500
hertzforge still tests.hforge -o ratio.png --geometry 'RC Plate' --stress 'Drive Forces RMS Stress over Field RMS Stress' --alone
hertzforge figure tests.hforge -o scatter.png --data 'Drive Forces RMS Stress over Field RMS Stress'
```

`--color-max` is the top of a stress's color scale, in the pressure of `--units`, so that pictures of
several tests can have one scale. A comparison's scale is set by its tolerance and takes no maximum.
`--alone` draws the elements that have a value and leaves out the rest of the model.
A model that would run under the picture's legend is drawn smaller, above it.

What "Reading it with care" says applies here as well. The RMS stress also depends on the damping of
the modes. Where the force CPSD is about flat across a lightly damped resonance, the mean square
goes as one over the damping, so half the damping gives 1.4 times the RMS stress.
