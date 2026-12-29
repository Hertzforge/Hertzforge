# Modal Test Analysis

A Modal Test run opens in the analysis side as every run does: open the run, or its project
file, and the run is converted (`hertzforge.io.run_convert`). This page says what the run
becomes, how a roving hammer survey reaches the modal fit, what the impact windows do to
the fitted damping, how a measurement is estimated again, and how FRFs built from a model's
modes carry the modes the solve did not reach.

## What A Run Becomes

Each result of the run folder becomes an object in the project, all in one object group
named for the run. Every name the converter reads from the folder is in one table,
`hertzforge.io.modal_run.WIRE`.

| In the run folder | In the project | How |
| --- | --- | --- |
| `table.json` | **Channel Table** | Each row's node, direction and analysis role, as for every run. The rows the setup's check names as references (the hammer, or each shaker's force gauge, which the station table keeps as monitor rows) are the references. |
| `results/modal_frf` | **modal_frf** (Frf) | A record per response against each reference of every measurement, at the DOFs the measurement named (node and direction, written `1Z+`), in SI from the channel rows' units. Points are numbered from 1, as the operator saw them (the run folder counts them from 0), and measurements from 1. A point measured again replaces the earlier measurement of it. Each record's comment says the estimator, the averages, the measurement and point, the decay check (how far the worst response had decayed by the block's end, and "response not decayed" over the warning), and the windows. |
| `results/modal_frf`, excitation roving | **modal_frf fixed reference** (Frf) | The same FRFs turned round by reciprocity, every record marked "transposed by reciprocity". Made when the setup's roving channels are reference rows, as a roving hammer survey's hammer is; for a run with no roving plan, when it has more reference DOFs than response DOFs. |
| `results/modal_coherence`, array `coherence` | **modal_coherence** (Coherence), and **modal_coherence fixed reference** | The ordinary coherence of each record (one reference), and turned round as well when the FRFs are. |
| `results/modal_coherence`, array `multiple_coherence` | **modal_coherence** (MultipleCoherence) | Each response's multiple coherence (several references). The kind is the one the array names. |
| `results/modal_reference_spectra` | **modal_reference_spectra** (Psd) | Each measurement's reference autospectra, in SI. With several references, the condition number of their spectral matrix stays in the run record as an array. |
| `streams/inputs`, `results/modal_frames` | **Measurement k frames** (TimeHistory) | Each measurement's accepted frames, a record per channel per frame, cut from the stream at each frame line's `span` (its first frame and length) and labeled `hit 1`, `hit 2` (or `frame 1` for a shaker). An impact frame is timed from the trigger, at the setup's pre-trigger sample, so the pre-trigger samples are at negative times; each record's comment carries the hammer's polarity and the hit's checks (the peak, the target's verdict, a tip warning, a force window that cuts the pulse, a double hit's second peak and ratio, the decay check). The frame lines name no measurement: a point's accepted hits are given to its measurements in the order taken, as many to each as it averaged. A measurement replaced by a later one of its point is kept, named "(replaced)". |
| `results/modal_frames`, `results/modal_outcome`, `end.json` | **Run Record** | Every frame line (accepted, rejected and undone, with the reason and the checks) and every measurement line with its decay check, and the outcome (the totals of hits or frames accepted and taken and of points measured and planned, how the test ended, and whether the emergency stop was issued). `hertzforge.io.modal_run.findings` reads from it, in words, each measurement whose response had not decayed and each double hit. |

The streams are not copied whole. One time history per measurement, rather than per frame,
keeps a survey of a hundred points at five hits to a hundred objects, and the frames of one
measurement share their DOFs and their length, which is what estimating them again needs.
Rejected and undone frames stay in the stream and in the frame lines.

The window record travels on the FRF: the run writes the windows once, on the FRF result
(and in the setup), and the converter writes them into each record's comment with the force
window, the exponential window's time constant, the estimator and the averages, all of which
survive a save. A fit reads the time constant back from there. What the run lacked is listed
in the run record: points planned but not measured, accepted hits in no finished measurement,
hits whose frames a stream cut short does not hold, values that are not finite numbers, a
result whose units do not match the channel table (kept as arrays, with the reason). A run
ended early, or killed, converts with what it has. A folder written before the decay check
and the hammer's polarity were recorded converts as before, with neither said.

## The Fixed-Reference Form

A modal fit needs every response against every reference. A roving hammer survey measures
the other way round: one or a few fixed accelerometers, each against a force at every point
the hammer visits. By reciprocity the motion at j for a force at k equals the motion at k
for a force at j, so the set can be turned round: the fixed accelerometer becomes the
reference and the hammered points become the responses
(`hertzforge.core.modal_test.fixed_reference`).

This is valid only when every record is a translational motion (acceleration, velocity or
displacement) per force, when both DOFs of every record name a direction, and when the
structure is linear and reciprocal (symmetric mass, stiffness and damping, as a passive
structure is; a spinning, actively controlled or aeroelastically loaded one need not be).
The records cannot show the last of these: it is the test's assumption, and each turned
record says it was turned. Anything else is refused, with the reason.

A survey taken as several runs merges into one set (Merge), before or after turning.

## The Impact Windows

The force window holds one over the pre-trigger and the pulse, from the frame's trigger
sample, then falls to zero by a steep half-cosine and stays zero for the rest of the frame.
Its width is the pulse allowance after the trigger, given as a fraction of the whole block
and counted from the trigger; the fall is a tenth of the width, at least one sample. A window that would run
past the block is refused rather than cut short, and a window that removes the pulse is
refused with that cause named. The exponential window, w(t) = exp(-t / tau) from the frame's
first sample, is applied to the force and every response alike; tau is set from the value
the window ends at, tau = -T / ln(end), with T the block's length in time (block / rate). Both are an impact capture's
windows: the averaging of a continuous record does not offer them.

## The Exponential Window's Damping

An impact response windowed by exp(-t / tau) decays faster by 1 / tau: each mode's pole
moves left by exactly 1 / tau, so a fit of the windowed FRF reads a damping ratio high by
1 / (tau omega_n) to first order, where omega_n is the mode's natural frequency in radians
per second. A fit published from an FRF estimated with an exponential window notes this on
each mode, in the mode's comment: the time constant, the damping it added, and the mode's
frequency and damping less it. The fitted values are left as the fit made them, so the shape
set still synthesizes the FRF it was fitted to.

The first-order correction, zeta less 1 / (tau omega_n), is for light damping. It can be
badly off when the damping is very small and poorly estimated, since the window's share is
then most of what was fitted. Capturing more of the decay (a longer frame, a finer line
spacing) is better than correcting for a short time constant.

## One Mode At A Time

Fit Modes fits a mode at a peak of the CMIF, subtracts it and shows the next one in what is
left. Refine then fits the poles again, together where their bands overlap. Fitting and
subtracting one mode at a time, and then going back over each mode with the others removed,
was published earlier as the algorithm of mode isolation (Ginsberg and Allen, 2004).
Hertzforge's fitting was developed separately and has its own computations.

The first mode fitted of a close pair is a little off, so subtracting it leaves a peak that can
look like another mode. Beside a fitted mode, Find Mode therefore counts the modes the
measurement shows. It puts the fitted modes back, fits one pole there with a residue free to
have any rank, and counts the singular values of the residue that are at least a tenth of the
largest. When the fitted modes are already that many, the peak is not offered. This count is
also from the algorithm of mode isolation (Allen and Ginsberg, 2005). It needs more
references than there are fitted modes at the peak.

Two modes much closer than a bandwidth, or one that the references barely excite beside one
they excite well, can count as one, and the second then has no peak of its own. Use Refine and
then Find Mode again. Once the fitted modes are refined, Find Mode also looks under each of
them for a second mode. It fits the modes at the peak again as well as they can be fitted,
with the second mode and without it, and offers the second mode when it takes out at least 0.8
of what the others leave above the noise. Refine again after confirming it.

A structure that changes a little during a test, from added mass or temperature, has one mode
at slightly different frequencies in different records, and that leaves something under the
mode too. It has the mode's own shape, or the same ratios between the references, and Find
Mode leaves out what has either. A shift can still occasionally give a false mode. A real
second mode that the references excite in the same ratios as the first is left out too. When
one is known to be there, put the cursor on it and confirm it by hand.

With one reference a close pair shows as one peak, and the count cannot tell a second mode
there from what the fit of the first one left. Find Mode does not offer a second mode inside a
peak that is already fitted, and its note says so once nothing else is left. Put the cursor on
the peak and confirm the second mode by hand, then use Refine to fit the two together. More than
one reference in the test is the better answer when close modes are expected.

## The Shapes A Fit Publishes

A shape set holds one value per DOF and mode, and a mode's residue between a response and a
reference is the product of its two shape values (over modal A for a complex mode). That
product is all the set says, here and wherever it is exported to. Measured FRFs are seldom
exactly reciprocal, so while fitting, each mode keeps a participation per reference apart
from its shape: a confirmed mode then leaves the residual as fully as the measurement
allows, and the next mode shows.

The set that is published is solved for the product alone. With the frequencies and
dampings the fit found held, the shapes are the least squares answer on every FRF at once,
each response at its coherence weight, over the lines about each mode, with a lower and an
upper residual term per FRF for the modes outside them. A mode a shaker barely excites then
takes its scale from the shakers that excite it, not from that drive point alone. Three
cases keep the fit's own shapes: a fit with no reference also measured as a response, a mode
outside the measured band, and a mode the solve would change in size by more than a factor
of three, which is the mark of a drive point whose residue is noise.

Mode Indicators, on an FRF picked with the set, draws the check. "From the set alone" is the
set's own resynthesis, what anyone who receives the set will get; "fitted to the FRFs" adds
the participation back. While fitting, the Saved Set toggle draws the first beside the fit, dotted,
so the check needs no leaving the fit. Where the two differ, the FRFs are not reciprocal by that much (a
force gauge's calibration, a shaker loading the structure, a structure that changed between
runs), and no shape set can close the difference. Edit Fit, opening a set, fits each mode's
shape and participation to the FRFs again with the poles held, so it opens on a residual no
larger than the one the set was published from.

## Real Or Complex Modes

A fit holds real normal modes, where every point moves in phase or in antiphase, or complex
modes, where each point has its own phase because the damping couples the modes. The kind is
chosen before the first mode is confirmed. The MPC column says which one the data asks for. It
is the modal phase collinearity of each mode's complex shape: 1 for a real mode, and lower as
the phases of its points spread.

Confirm reads the number from the residual at the mode's line. A close neighbor that is not
fitted yet turns the phases there, so a real mode can read well below 1. Refine reads it again
with the modes whose bands overlap fitted together, so with close modes the number is to be
read after Refine, once every mode is confirmed. A mode missed beside another still lowers
it, and so does noise on a weak mode. In a complex fit the refined number is that of the fitted
shape. In a real fit of close complex modes it is only near the true value, since the poles of
the real fit are not the true ones, but it still falls below 1.

## A Negative Drive Point

A mode adds the square of its shape to a drive point, so at resonance a drive point's
quadrature part (the imaginary part of accelerance or receptance, the real part of mobility)
has one sign in every mode. A force gauge or accelerometer mounted or wired backward, or a
direction written with the wrong sign, turns it. The shapes a fit draws can still look
right, because each reference keeps its own participation, but the set it publishes does
not: one such reference among several bends the shapes, and with all of them turned the set
resynthesizes every FRF 180 degrees out, which no CMIF shows.

The fitting screen says so in the line above the plot, counting the confirmed modes a drive
point is negative at, and Drive Points says so for the FRFs it picks, counting their clear
peaks. Negative at most of them is a reversed sensor. Negative at a few is a drive point near
a node, or noise. The warning stops nothing. A sensor and its force both reversed read
positive, and only Reciprocal Pairs, against another reference, can show that.

## Estimating A Measurement Again

Estimate Again (`project.reprocess_modal_test`) takes one measurement's frames and estimates
its FRFs and coherence again with the estimator (H1, H2 or Hv), the force window on the
references, the exponential window on every channel, or a shaker window, the block and the
frames chosen. The results are added beside the frames; the run's own FRFs are not changed.
A dead reference, a window that removes the pulse, a block longer than the frames, too few
frames for the references and frames that are not finite are refused.

## The Residual Of The Modes Not Solved

A shape set solved on a model (Solve Modes) holds only the modes up to where the solve
stopped. FRFs built from those modes leave out what every higher mode adds, and below those
modes that part is nearly a constant flexibility: the residual. In the tree the set ends its
list of modes with a Residual item. Synthesize Modal FRFs carries the residual when the set is
picked whole, or when its Residual is picked with the modes, and the reading says whether it
was carried. The residual is the model's static deflection under a unit force less the static
deflection of the set's elastic modes. A free model has no static answer to an unbalanced
force, so the force is balanced by the model's inertia, and the residual is then the sum over
the modes above the set's last.

Modal FRFs that carry the residual add it wherever they are read. Expand to Physical Responses
at a channel table adds it at every response channel for each force channel, as a
displacement, or turned into velocity or acceleration as the modal FRFs are, and its reading
has a Residual row that says whether it was added. The response view at 0 Hz in displacement
is then the static deflection of the whole model, and the note says so; without the residual
it is the static deflection of the modes kept, which is smaller at the force's own DOF. When
the table is on a test geometry, each force acts at the matched model node along the
channel's direction, and the residual is read at the test geometry through the same
projection as the modes. A strain channel does not read the residual, so a table with one is
refused for modal FRFs that carry it.

The first residual of a set takes as long as a static solve of its model: about 14 s and
5.5 GB on the RC plate. It is kept for each force DOF after that, so the next Expand or view
of the same force is quick. A set made by Project onto Basis DOFs has no Residual item yet,
since the residual is not followed back through the projection to the model.

From Python:

```python
residual = project.residual_flexibility('RC Plate Modes', ['3Z+'])   # one column per force
modal = project.synthesize_modal_frfs('RC Plate Modes', sample_rate=2048.0, frame_length=2048,
                                      residual=True)
expanded = project.expand(modal, 'RC Plate Channels')
```

## References

- Trethewey, M. W., and Cafeo, J. A. (1992). "Tutorial: Signal Processing Aspects of
  Structural Impact Testing." *International Journal of Analytical and Experimental Modal
  Analysis* 7(2), 129-149. The exponential window (equation 22) and the damping correction
  (equation 27), with its caution for very light damping.
- Fladung, W. A. (1997). "Windows Used for Impact Testing." *Proceedings of IMAC XV*. The
  force window, and the exponential window applied to the force and the response alike.
- Ginsberg, J. H., and Allen, M. (2004). "A linear least-squares version of the algorithm of
  mode isolation for identifying modal properties. Part I: Conceptual development." *The
  Journal of the Acoustical Society of America* 116(2), 900-907.
  [doi:10.1121/1.1765195](https://doi.org/10.1121/1.1765195). One mode fitted and subtracted
  at a time, then each one fitted again with the others removed.
- Allen, M. S., and Ginsberg, J. H. (2005). "Modal Identification of the Z24 Bridge Using
  MIMO-AMI." *Proceedings of IMAC XXIII*. The number of modes at a peak from the singular values
  of the residue fitted there.
