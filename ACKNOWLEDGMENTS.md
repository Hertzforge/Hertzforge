# Acknowledgments

**Thanks, not authorship.** Nothing on this page confers a copyright interest, an authorship
claim, or any right in Hertzforge. It is a record of help gratefully received and of the work
Hertzforge is built on: advice, review, test data, papers, and the projects that showed what these
tools should do.

Where the rights actually live is written down elsewhere, and the records are kept apart on
purpose:

| Record | What it means | Where |
| --- | --- | --- |
| This page | Thanks and provenance, freely given, at the authors' discretion | Here, and on hertzforge.com/credits.html |
| The terms of the work itself, and of every contribution to it | MIT | [`LICENSE`](LICENSE) |
| Who wrote it | Authorship, and the copyright that goes with it | [`CONTRIBUTORS.md`](CONTRIBUTORS.md) |
| Third-party licenses | Attribution the dependencies require | [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) |

Being named here is not a claim on anything, authorship, ownership or otherwise, and it is not an
affiliation: no one named here endorses Hertzforge or is responsible for it.

---

## Authors

Hertzforge is written by Brandon Zwink, Kevin Cross and the contributors listed in
[`CONTRIBUTORS.md`](CONTRIBUTORS.md), each of whom holds the copyright in what they wrote; see
[`LICENSE`](LICENSE).


## With Thanks To

<!-- Add entries here. A name and one line of what it was for; the specific
     thing is worth more than the adjective. Keep it in alphabetical order by
     surname so nobody has to read a ranking into the order. -->

- **Steven Carter**, for the idea of the L-curve law of MIMO Random. His force identification
  software, Forcefinder, selects its Tikhonov parameter by the L-curve in a MIMO random control
  law, and showed that it was worth trying. The law here was written for Hertzforge and holds no
  code of Forcefinder's.
- **N. Hunter**, for the optimal diagonal law of MIMO Random: fitting the control autospectra by least
  squares over the drives that keep a limit on their coherence, and handing what is left to the
  Broyden congruence law. The law here was written for Hertzforge from a statement of the problem and
  holds none of N. Hunter's code.
- **Matt McDowell**, for the idea behind the project tree.
- **David Soine**, for reading a structure's true deflection under a force, down to its static
  deflection at 0 Hz with the residual flexibility of the modes left out: the idea was his, and
  he asked for it, reviewed it and tested it. He also tests Hertzforge on Windows.


## Organizations

<!-- The same, for groups. Naming a group rather than its individual members
     is often the better choice: some organizations have policies about staff
     being named in outside products, and a collective acknowledgment carries
     the thanks without asking anyone to clear it. -->

*Nothing yet.*


## Standing On

Not people, but worth naming: Hertzforge is written against a body of work it does not include
and could not replace. The dependencies it ships with, and what their licenses ask in return, are
in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md); this is the shorter list of what shaped it.
Papers are cited by author, title and venue. The control laws and the reference tools of MIMO
Random and MIMO Shock were written from these papers, and their code comments cite them the same
way.

- **Bendat and Piersol**, *Random Data: Analysis and Measurement Procedures*. The spectral
  conventions follow it. Where the controller holds the complex conjugate of its cross-spectral
  definition, as the multiple-shaker control literature does, the documentation says so at every
  boundary.
- **Visual Dynamics**, Brandon Zwink's structural dynamics toolset, from which Hertzforge's
  analysis core comes. Its own acknowledgments carry over with it.
- The **UFF dataset 58** convention, for a fifty-year-old format that still says what a channel is
  and what it measures.
- **P. D. Welch**, "The Use of Fast Fourier Transform for the Estimation of Power Spectra", IEEE
  Transactions on Audio and Electroacoustics, 1967: the averaged spectral estimates every loop is
  built on.
- **IEC 60068-2-80**, *Environmental testing, Part 2-80: Tests, Test Fi: Vibration, Mixed mode*:
  the test type Mixed Mode controls, a random floor with sine tones or narrow bands of random laid
  over it. The control method is Hertzforge's own composition of published building blocks, each
  held to a closed-form case in its tests.
- **S. O. Rice**, "Mathematical Analysis of Random Noise", Bell System Technical Journal, 1944 and
  1945: the statistics of a sine wave in random noise, behind how far a tone must stand over the
  floor to be read and the predicted peak of the two together.
- **F. J. Harris**, "On the Use of Windows for Harmonic Analysis with the Discrete Fourier
  Transform", Proceedings of the IEEE, 1978: how far a tone leaks into the lines beside it, which
  sets the width Mixed Mode leaves out of the floor's average around each tone.
- **Zhang Buyun, Wang Ruochen and Zeng Falin**, "MIMO random plus sine vibration test J-impedance
  composite control algorithm" (in Chinese), Journal of Vibration, Measurement and Diagnosis
  37(6), 2017, pages 1089 to 1094: the one published control scheme with equations found for sine
  tones on random with several shakers, for two shakers and dwelling tones. MIMO Mixed Mode does
  not implement it; it is the published point the module's own composition was read against. That
  composition runs a multiple-shaker random law on the floor and a multiple-shaker sine law on
  each tone, with one drive budget per shaker shared between them, and is offered as a place to
  try laws on an open problem, each piece held to a closed-form case in its tests.
- **D. O. Smallwood**, the multiple-shaker random control papers: "Multiple Shaker Random Vibration
  Control: An Update", Proceedings of the IEST, 1999, the source of the default law's closed-loop
  correction of a factor of the reference and its per-loop limits; "Random Vibration Testing of
  a Single Test Item with a Multiple Input Control System", Proceedings of the IES, 1982, where the
  lineage starts; and "Multiple-Input Multiple-Output (MIMO) Linear Systems Extreme Inputs/Outputs",
  Shock and Vibration, 2007, with "Minimum Input Trace for Multiple Input Multiple Output Linear
  Systems", Journal of the IEST, 2013: the minimum drive principle, the exact-control end of the
  minimum-drive law.
- **K. Coletti, R. B. Davis and R. Schultz**, "Pareto-optimal target definition for multi-axis
  random vibration testing", 2026: the minimum-drive law's problem, the drive power traded against
  the autospectrum residuals over the positive semi-definite cone, and the automatic choice of the
  trade-off at the knee of the curve.
- **D. O. Smallwood and T. L. Paez**, "A Frequency Domain Method for the Generation of Partially
  Coherent Normal Stationary Time Domain Signals", Shock and Vibration, 1993: drive synthesis from
  a drive spectral density matrix.
- **R. Schultz and P. Avitabile**, "Shape-Constrained Input Estimation for Multi-Shaker Vibration
  Testing", IMAC proceedings, and "Shape-Constrained Input Estimation for Efficient Multi-shaker
  Vibration Testing", Experimental Techniques, 2020: the shape-constrained law.
- **R. Schultz**, "A Demonstration of Force Estimation and Regularization Methods for Multi-Shaker
  Testing", IMAC proceedings: the regularization choices and the condition-number limit of the
  identification gate; and, in IMAC XXXVII, 2019, the independent-drive solve with a negative level
  set to zero and the rescale of the target from the estimated responses, both independent-drive
  laws.
- **R. L. Mayes and D. P. Rohe**, "Physical Vibration Simulation of an Acoustic Environment with
  Six Shakers on an Industrial Structure", IMAC XXXIV, 2016: the independent-drives law, its real
  system of squared magnitudes, the Tikhonov pseudo-inverse and its constant, the feedback
  iteration and its limit of +100 and -67 percent per loop.
- **J. S. Cap, S. Norman and D. O. Smallwood**, "The Derivation of Multiple-Input-Multiple Output
  (MIMO) Acoustic Test Specifications to Simulate a Missile Flight", 86th Shock and Vibration
  Symposium, 2015, Appendix A: the nearly-independent-drives law, the response of independent
  drives rescaled to the specified autospectra, keeping its coherence and phase, which they credit
  to D. O. Smallwood, "A Revised Algorithm for Minimum Input Trace to a Multiple-Input /
  Multiple-Output System (MIMO) to Match the Output Autospectral Densities", 85th Shock and
  Vibration Symposium, 2014.
- **P. M. Daborn, C. Roberts, D. J. Ewins and P. R. Ind**, "Next-Generation Random Vibration
  Tests", IMAC XXXII, 2014: the buzz-test method, matching the structure's own coherence and
  phase, as described by Schultz.
- **N. Hunter, K. Cross and G. Nelson**, "The Cross Spectrum in Multiple Input Multiple Response
  Vibration Testing", IMAC proceedings: which references a signal can have, entering one as
  autospectra, coherence and phase, and the eigenvalue clamp that repairs one that cannot be had;
  and the nearly independent drive algorithm, its name, its diagonal solve and the rule that a
  negative drive level is set to zero, for both independent-drive laws.
- **N. Hunter**, "The Independent Drive Law, Step by Step", an unpublished note, 18 November 2026,
  private communication, 2026, used with his permission: four refinements of the independent
  drive law, the defaults of the independent-drives and nearly-independent-drives laws: the solve
  weighted by each control's target, and non-negative least squares in place of setting a negative
  level to zero (both laws); the exactness test that keeps independent drives on a line they meet
  exactly, and the level set that scales the first drive to the total specified power (nearly
  independent drives); and the open loop form of the nearly-independent-drives law, his law as his
  note runs it.
- **N. Hunter**, "The Broyden Congruence Law, Step by Step", an unpublished note, 17 November 2026,
  private communication, 2026, used with his permission: the Broyden congruence law, his law: the
  first drive from the inverse of the reference, each later drive the last one multiplied by a gain
  and turned by a phase per drive, the sensitivity of the log response to those gains from the
  frequency response and corrected each loop by a damped secant update, the model anchor, the
  common level split, the ridge solve, the step limit and the ceiling.
- **C. G. Broyden**, "A Class of Methods for Solving Nonlinear Simultaneous Equations",
  Mathematics of Computation 19, 1965: the secant update the Broyden congruence law corrects its
  sensitivity with.
- **P. C. Hansen**, "Analysis of Discrete Ill-Posed Problems by Means of the L-Curve", SIAM Review
  34(4), 1992, pages 561 to 580: the L-curve law, which regularizes each spectral line with the
  parameter at the corner of the curve.
- **L. Jacobs, M. Ross, G. Tipton, G. Nelson, K. Cross, N. Hunter and J. Harvie**, "6-DOF Shaker
  Test Input Derivation from Field Test" and "Experimental Execution of 6DOF Tests Derived from
  Field Tests", IMAC XXXV, 2017: six degree-of-freedom references from field data.
- **J. Paripovic and R. L. Mayes**, "Reproducing a Component Field Environment on a Six
  Degree-of-Freedom Shaker", IMAC proceedings: six degree-of-freedom control in practice,
  identification with uncorrelated inputs, and the conditioning a working test can tolerate.
- **N. J. Higham**, "Computing a Nearest Symmetric Positive Semidefinite Matrix", Linear Algebra and
  its Applications, 1988: the nearest realizable matrix, the mathematics under the reference
  repair.
- **Fisher**, "Computer-Controlled Multiple-Actuator Shaker Offers Versatile Test Capabilities",
  report, 1977, OSTI 7328357, and **Rader and Berry**, "Experimental Investigation
  of Launch Vehicle Transient Input Simulation in Payload Tests", NASA CR-145349, 1979: open-loop
  transient control with several exciters, a measured system inverted to reproduce a waveform at
  several points at once, where MIMO Shock's classical method starts.
- **R. Schultz**, "Explorations in Multiple-Input Shaker Shock Testing", 2019, and **R. Schultz and
  S. Carter**, "A MIMO Time Waveform Replication Control Implementation", 2022, both conference
  papers of Sandia National Laboratories: the regularized inverse of the identified system on each
  spectral line, the zero padding that keeps a pulse from wrapping around its record, and filtering
  the target into the band the identification can be trusted in.
- **Coleman, Smallwood and Skousen**, "Response Limited Shaker Shock Testing", 2016, a conference
  paper of Sandia National Laboratories: the published one-exciter SRS correction, which updates
  only the magnitude of the estimated system from the ratio of the measured SRS to the target,
  leaves its phase alone, keeps the weight under one and rises in 3 dB steps. The default SRS law,
  `shape`, is its form for several exciters.
- **Owens, Hatonen and Daley**, "Robust Gradient-Based Discrete-Time Iterative Learning Control
  Algorithms", University of Sheffield research report, 2006: the convergence condition of iterative
  learning control under model error, behind the convergence checks the laws are held to and the
  correction gain kept under one.
- **B. Gustavsen and A. Semlyen**, "Rational Approximation of Frequency Domain Responses by Vector
  Fitting", IEEE Transactions on Power Delivery, 1999, with Gustavsen's relaxed form, and **G. H.
  Golub and V. Pereyra**, "The Differentiation of Pseudo-Inverses and Nonlinear Least Squares
  Problems Whose Variables Separate", SIAM Journal on Numerical Analysis, 1973: the modal fit of the
  identified system that the laws' tracked model option starts from.
- **B. Peeters, H. Van der Auweraer, P. Guillaume and J. Leuridan**, "The PolyMAX
  Frequency-Domain Method: A New Standard for Modal Parameter Estimation?", Shock and Vibration 11,
  2004, and **P. Guillaume, P. Verboven, S. Vanlanduit, H. Van der Auweraer and B. Peeters**, "A
  Poly-Reference Implementation of the Least-Squares Complex Frequency-Domain Estimator", IMAC
  XXI, 2003: the poly-reference least-squares complex frequency-domain estimate of the poles
  (pLSCF) that the `followed_poles` law's modal fit starts from; and **D. J. Ewins**, *Modal
  Testing: Theory, Practice and Application*, 2000: the least-squares frequency-domain fit of the
  mode shapes to those poles (LSFD).
- **M. W. Trethewey and J. A. Cafeo**, "Tutorial: Signal Processing Aspects of Structural Impact
  Testing", International Journal of Analytical and Experimental Modal Analysis, 1992, **W. A.
  Fladung**, "Windows Used for Impact Testing", Proceedings of IMAC XV, 1997, and **P. Avitabile**,
  "Modal Space" column, Experimental Techniques, February 2002: the force window and the exponential
  window of the Modal Test, the damping the exponential window adds and its correction, the rule
  that a force window never cures a double impact, and burst random as the Modal Test plays it.
- **MIL-STD-810H**, Method 516.8 (Shock) and Method 527.2 (Multi-Exciter Test), and **IEC
  60068-2-27**, *Environmental testing, Part 2-27: Tests, Test Ea and guidance: Shock*: the
  classical pulses and their tolerances, the SRS tolerance and the effective duration window each
  control point is judged by, and the energy-weighted global SRS error MIMO Shock shows beside its
  verdict.
- **Rattlesnake**, the open-source MIMO vibration controller by Sandia National Laboratories (its
  packaging names Daniel P. Rohe as author), for showing what an open MIMO controller should do.
  Credited as a source, not an affiliation. Nothing of its code is in Hertzforge: Rattlesnake is
  GPL-3.0 and Hertzforge is an MIT project, so its code could not have been taken. Its features,
  workflow and file layouts were read from its public documentation only, and the methods were
  written here from the published literature listed above.
- **sdynpy**, for showing what a structural dynamics toolset in Python should do. Hertzforge reads
  its data files; nothing of its code is in Hertzforge, since it is GPL-3.0 and its code could not
  have been taken into an MIT project.
