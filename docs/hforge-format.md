# The .hforge File, Laid Out

A `.hforge` file is a standard HDF5 file with a documented layout inside;
the extension does not mean a new container. Rename one to `.h5` and
HDFView browses it, `h5py` walks it, and MATLAB's `h5read` reads every
dataset. This page writes the layout down so that a file can be read
without reading the source. In the code the layout is defined in
`hertzforge.io.native` (the breakpoint table files in
`hertzforge.io.tables`), and
`tests/test_hforge_corpus.py` holds the code to it with the frozen files
in `testdata/hforge_corpus/`.

The layout started as the `.vdyn` schema 3, and every
object is stored the way `.vdyn` stores it. Three things differ: the
root stamp, the root attribute that holds the object groups, and the
names of a geometry's element-group fields. Hertzforge also opens every
`.vdyn` file and saves it as `.hforge`, so an older project
moves across by opening it and saving it.

## The Version Number

Every file stamps one root attribute:

    hertzforge_schema = 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 or 12   (integer)

Schema 1 holds everything `.vdyn` schema 3 held. Schema 2 adds objects
held by reference to another file (below), and only a file with such an
object is stamped 2. Schema 3 adds the run record (`run_record/`,
below), and only a file holding one, or referring to one, is stamped 3.
Schema 4 adds the test setup (`test_setup/`, below), and only a file
holding one, or referring to one, is stamped 4. Schema 5 adds measured
points, an element type of a geometry (203), and only a file with a geometry
holding them is stamped 5, so a build from before them says to update
where it would otherwise stop at an element type it does not know. For a
few days in November 2026 schema 5 held measured points as a group of their
own (`scan/`, below). It is read and no longer written. Schema 6 adds the
element shape set (`element_shapes/`, below) with its stress stored, which
is read and no longer written. Schema 7 adds the time comparison (`time_comparison/`, below),
and only a file holding one is stamped 7. Schema 8 stores an element shape
set's elasticity in place of its stress, and only a file holding a set is
stamped 8. Schema 9 adds the article model (`article_model/`, below), and only
a file holding one is stamped 9. Schema 10 adds the service life (`environment/`,
below), the record of a derivation from one (`derivation/`, below), the
tailoring policy (`tailoring_policy/`) and the test series (`test_series/`),
and only a file holding one of them is stamped 10. Schema 11 adds the element
stress (`element_stress/`, below) and the comparison of two
(`stress_comparison/`, below), and only a file holding one of them is stamped 11.
Schema 12 adds the component (`component/`, below), the region (`region/`) and the
map to a component (`component_map/`), and only a file holding one of them is
stamped 12.

The schema changes by addition. New datasets and attributes are
optional, with a default when they are absent, and existing ones are
never renamed or given a new meaning. A file is stamped with the
earliest version that holds everything in it, so an older reader still
opens it. The reader follows three rules:

- a stamp newer than the reader knows is refused with a message saying
  the file was written by a newer Hertzforge and to update to open it;
  the file is never half loaded;
- a file with neither this stamp nor the `.vdyn` stamp
  is refused as not a Hertzforge file, since every writer stamps;
- an object of a kind the reader does not know is refused by its name
  and kind, saying the file was written by a newer Hertzforge;
- a geometry with an element type the reader does not know is refused
  the same way, by the type's number;
- an older stamp always loads.

While Hertzforge is an alpha this is a practice, not a promise: the
format may still change, and the promise that a later version opens
every earlier file starts with the first release that is not an alpha.

## Two Kinds of File

A single object saved on its own is one group at the root, named for
its kind: `geometry/`, `data/`, `shapes/`, `report/`, `photos/`,
`matches/`, `channel_table/`, `sine_specification/`, `sine_levels/`,
`predictions/`, `run_log_extract/`, `run_record/`, `test_setup/`, `environment/`, `derivation/`,
`article_model/`, `tailoring_policy/`, `test_series/`, `element_shapes/`, `element_stress/`,
`stress_comparison/`, `component/`, `region/`, `component_map/` or
`scan/`. The loader recognizes the file by
the group it finds.

A breakpoint table file is a single-object file too, holding one of a
test's tables rather than an object a project holds: `breakpoint_table/`
(below). It is opened from the table it belongs to; opening or importing
one as a project is refused, saying so. A test's channel table is the
`channel_table/` object, saved on its own like any other.

A whole project is an `objects/` container of numbered groups (`0000`,
`0001`, and so on, which keep the order). Each group has two
attributes, `name` (the object's name, which may contain anything HDF5
would otherwise read as a path) and `kind` (one of the group names
above), and holds the object's own layout. The project's identity is in
root attributes:

    test_name         the project's name
    project_type      '' or e.g. 'Modal Test', 'Random Vibration'
    active_geometry   '' or the name unlinked objects are read against
    object_groups     JSON, the project's object groups: [{"members":
                      [names...], "role": null, "Basis" or "FEM",
                      "name": ...}, ...]; "name" is present only for a
                      named group
    provenance        JSON: {name: {"verb", "source", "params",
                      "state"}, ...}, how each derived object was
                      computed, with the settings fingerprint the
                      staleness check compares against. Optional key
                      "source_print", the digest of the source's values
                      when the fingerprint holds settings only; absent,
                      only the settings are compared. Optional key
                      "others_print", the digest of the values of every
                      source of a derived specification but the first;
                      absent, only the first is compared
    display_units     optional, the name of the unit system the project
                      was shown in when it was saved; the values are in
                      SI whatever it says
    projections       optional JSON, how the DOFs of pairs of shape
                      sets on two geometries, or of a shape set and a
                      geometry it is not on, are mapped onto each
                      other, as DOF Mapping sets them: [{"first",
                      "second", "source", "distance"}, ...], "source"
                      the set whose nodes are matched to the other's
                      DOFs and "distance" the node match distance
                      (meters, or the geometries' own units when theirs
                      are not defined), or null for 2 % of the size of
                      the geometry matched to. Absent when none is set;
                      a pair with none is mapped the way the sets'
                      measured directions decide. A "method" a file
                      written by an earlier version holds is not read

A project that holds an object made outside a derivation from what a
derivation made has one dataset at the root (absent otherwise):

    made_from         JSON, one string: {name: [{"name", "sha256",
                      "derivation"}, ...], ...}, for each such object the
                      products it was made from, the hash of what each
                      held and the derivation that made it, by which it
                      is stale when they are. Optional key "removed",
                      true where that derivation was taken out of the
                      project

A project that says what it is of has one dataset at the root (absent
otherwise):

    details           JSON, one string: {"article", "part_number",
                      "serial_number", "operator", "notes"}, each a
                      string and only where one was given. The form of
                      a new test starts from the article and the
                      operator. A report of a run gives the article from
                      here where the run's own record names none, and
                      says so, and never the operator. A key a reader
                      does not know is kept with the project and written
                      again. One more key, "id", is no detail: it names
                      the project itself

The `id` is made with the project. A save, and a rename or a move of the
file, keep it. A save under another name writes a new id to the new file
where the old file stays behind: people start a job from the last one, and
the two are two projects. The first save of a project that was in no file
keeps its id. A copy of the file made on the disk holds the same id, so an
id alone does not say which file is meant: a run or a setup that waits goes
in by itself only where the id and the path both match. The same id in a file
of another name is that project renamed, or a copy of it, and a person says
which. A file without one, from before there were ids or written by a script, reads
and saves as before. The analysis service gives it one when it opens the
file, which is no change of the project, and its next save writes it.

A reader older than the dataset opens the file and shows no details, and
drops them, with the id, when it saves. A reader that knows the dataset and
not the id keeps it.

A project of more than 200 objects has one more attribute at the root:

    counts            JSON: {"runs", "tests"}, how many run records and
                      tests it holds, "tests" null where it keeps none.
                      A list of recent files reads it, since asking each
                      object takes seconds. A smaller file is counted,
                      and a larger one without it is said not to say

A file a run folder was converted to has one more attribute at the root:

    converted_from    the digest of the files the run had written then,
                      its log apart. Saving the project leaves it out,
                      so a file that has it holds what the conversion
                      wrote and nobody has saved it since. One without it
                      may hold a person's work, and is never written over

A project that holds tests has one dataset at the root (absent
otherwise):

    tests             JSON, one string: [{"id", "name", "module",
                      "setup", "table", "runs": [{"record", "objects"},
                      ...]}, ...], in the order the tests were made.
                      "id" stays through a rename; "module" is a
                      control module's name, or "series"; "setup" and
                      "table" are names of a test setup and a channel
                      table under objects/, or null; "record" is the
                      name of a run's record and "objects" the names
                      that came in with it, the record among them. How
                      a run ended, its source and its times are in its
                      record and are not copied here. Every name is of
                      an object of the file, held whole or by
                      reference. A key a reader does not know is kept
                      and written again. Optional, of a test: "own",
                      which of "setup" and "table" Apply Setup made for
                      it, which are changed in place and removed with
                      it; another is someone else's. Optional, of a run:
                      "origins", {name in the run: {"name", "is"}}, what
                      each object that came with it is called here, null
                      for one removed or merged, and the SHA-256 of what
                      came, null where it is not known; "state", the
                      digest of the run's files when it was added;
                      "left", [{"name", "channels", "frames", "rate_hz",
                      "seconds", "bytes"}, ...], the streams whose time
                      histories were left in the run's folder; and
                      "left_in", that folder's path

The list is of its own, and not of object_groups, because a group's
members are drawn and computed together, an object is in one group, and
linking two groups makes them one. A reader older than this one opens
the file with every object and no tests, and drops the list when it
saves. A file with no list is not rewritten to have one: its runs are
gathered as it is read, those that ran the configuration of a test setup
saved in the project under that setup, by its name, and the list is
written once the project's tests are changed and it is saved.

A project whose data index holds anything also has one dataset at the
root (absent otherwise):

    data_index        JSON, one string: [{"name", "path", "size",
                      "sha256", "holds", ...}, ...], every file the
                      project rests on, in the order indexed. Optional
                      keys: "format", "role" ("referenced" or
                      "attached"), "source" (what added the entry),
                      "objects" (the names read from the file),
                      "indexed", "status" ("matches", "changed" or
                      "not found"), "checked" and "found" (the last
                      check), "read_as" (what full scale was taken
                      to read, "50 g", of a file of shares of it),
                      and "text" (an attached text file's
                      contents). A dataset rather than an attribute
                      because an attached file's text can pass the
                      64 KiB an HDF5 attribute holds

## Objects Held by Reference

A project can hold an object by reference to a `.hforge` file instead
of a copy, so a project that analyzes a long run does not store the run
a second time. Hertzforge does this for every object of 64 MiB or more
imported from another `.hforge` file, as long as the object has not
been edited since it was read. An edited object is saved whole.

A referenced object is a numbered group under `objects/` with its
`name` and `kind` like any other, no datasets, and these attributes:

    reference_path         the file, relative to the folder the project
                           file is in, with '/' between folders; the
                           absolute path when there is no relative one
                           (another drive, on Windows)
    reference_absolute     the file's absolute path when it was saved
    reference_object       the object's name in that file; '' when the
                           file holds a single object (the root group
                           named for `kind`)
    reference_size         the file's size in bytes
    reference_sha256       the file's SHA-256, 64 lower-case hex digits
    reference_modified_ns  the file's modification time, in nanoseconds

The reader looks for the file by its relative path, then its absolute
path, then by its name in the project's folder. A file with the recorded
size and modification time is taken as it is; one with another time is
hashed, and taken when the SHA-256 matches, since a copied or moved file
keeps its bytes. The object is then read from that file, its large
arrays mapped as they would be from the project itself. When the file
is not found, or every candidate's checksum differs, the project opens
without the object, and saving it keeps the reference unchanged, so the
object comes back once the file is in place again. A referenced file
that holds the object by reference in turn is followed, up to eight
files deep.

HDF5's external links are not used, because they break with no error
when a file moves and carry no checksum. The file is also recorded in
the project's `data_index`, as every imported file is.

## Conventions

- Strings are UTF-8 (`h5py.string_dtype('utf-8')`), one dataset
  per field and one element per record. `''` means undefined: an
  ordinate unit of `''` is a channel whose units were never declared,
  and it reloads as undefined, not as dimensionless.
- Ragged arrays (element connectivity) are two datasets:
  `<name>_flat`, the values run together, and `<name>_offsets`, one
  longer than the count, so entry *i* is
  `flat[offsets[i]:offsets[i+1]]`.
- An optional field is left out when it is not set, with no
  placeholder value. A time history with no averaging has no
  `averaging_*` attributes, and a shape set that never carried complex
  modal damping has no `modal_damping` dataset.
- Numeric datasets are whatever numpy held (float64, complex128,
  int64) at full precision. Nothing is narrowed.
- Arrays are stored uncompressed unless the save asked for compression
  (`Project.save(path, compress=True)`). Then each numeric array of 64 KB
  or more is chunked along its last axis (time, for a time history) and
  stored with gzip at level 1 and the shuffle filter. Every HDF5 build
  reads both, so nothing about reading the file changes.
- A cross term is stored as conj(X)·Y, as Bendat and Piersol write it.
  The controller and sdynpy hold X·conj(Y), its elementwise conjugate,
  so the phase of one is the reverse of the other. The Rattlesnake
  specification file, the controller's `.nc4` and the sdynpy data array
  file are converted on the way in and on the way out. Every other
  format that can hold a cross term (the universal file, MATLAB, ADF,
  ESCDF) has the values as they are stored here, because none of them
  says which form it holds. A project saved before this conversion was
  added (2026-11-04) keeps a CPSD or specification imported from those
  files in the controller's form, and nothing in the file marks it, so
  import it again to correct it. A specification `.npz` exported before
  that date reads back conjugated, for the same reason.

## `geometry/`

    attrs   dimension, length_unit ('' = undeclared)
            from_deck and mass_unit, for a geometry read from a
              Nastran deck (only when set)
            mass_point, and mass and inertia when the rigid-body modes
              are to be mass normalized (only when set)
            view_eye, view_up      the view it opens on (only when set)
            solids                 JSON, the solids as their numbers
                                   were typed (only when there are any)
            mates                  JSON, the mated surfaces (only when
                                   there are any)
            sensor_choices         JSON, {sensor: {node, model, size,
                                   length}}: what was chosen for each
                                   accelerometer its measured points
                                   locate, sizes in the coordinates'
                                   unit (only when there are any)
            group_solids           JSON, {element group id: the solids it
                                   was meshed from} (only when there are
                                   any); a group absent is found by its name
            group_family           JSON, {element group id: the element
                                   family it was made for, 'quads'}, where
                                   an empty group is listed (only when
                                   there are any)
            blank_xyz              JSON, {node id: its blank coordinates,
                                   letters of 'xyz'}: a node with one has
                                   no known position, and node_xyz is only
                                   where it is drawn (only when there are
                                   any)
    dsets   inferred               JSON text, what the signals gave of a
                                   layout Infer Geometry made, before it
                                   was aligned to anything: {sensors:
                                   {node id: {axes, reversed, frame, xyz,
                                   error, misfit}}, sized, image_open,
                                   sense_open, clear, relied}, positions
                                   and errors in the layout's own length
                                   (only when Infer Geometry made it)
            node_id, node_xyz, node_def_cs, node_disp_cs, node_color,
            cs_id, cs_name, cs_type, cs_matrix,
            elem_id, elem_type, elem_color, elem_conn_flat / _offsets,
            elem_group         the element group of each element
            group_id, group_name   the element groups
    group_properties/<group id>/   (only element groups given properties)
            attrs   material_name, youngs_modulus, density, poissons_ratio,
                    modulus_of_rigidity (when set), thickness (plates) or
                    section_name + section [area, iy, iz, j] (beams),
                    and section_shape + section_dimensions when the
                    section was built from a shape (meters, in the
                    constructor's order),
                    orientation (beams, when set);
                    mass alone, kg, for a group of point masses;
                    stiffness, six values with NaN where a direction is
                    free, for a group of springs;
                    ground, the directions held ('X Y Z RX RY RZ'), for
                    a group of ground points

A `.vdyn` file writes `elem_group`, `group_id`, `group_name` and
`group_properties` as `elem_block`, `block_id`, `block_name` and
`block_properties`, and the object groups as `links`. The `.vdyn` reader
takes care of those, and of the tracelines in the oldest of those files; none of them appear in a `.hforge` file.

## `data/`, Every Measurement Class

One layout serves TimeHistory, Spectrum, Frf, Psd, Srs, Coherence,
MultipleCoherence, Specification, ShockSpecification,
TransientSpecification, SineLevel and SineTarget. The concrete class is
stored by name, because a Specification has the PSD function type and
the function type alone cannot say which class to rebuild:

    attrs   function_type        UFF dataset 58 code
            data_class           the class name, e.g. 'Psd'
    dsets   abscissa             one shared axis
            ordinate             records × points, real or complex;
                                 float64, or float32 for a time
                                 history converted from a control run,
                                 the precision it was recorded at
            response_dof         strings, one per record: a DOF
                                 ('101X+'), or a channel's name where
                                 it has no node and direction
                                 ('Current'), or '' when it has neither
            ordinate_dim, comment, ordinate_unit, reference_unit,
            dimension_hint       strings, '' = undefined / not stated

Present only where they mean something:

    dsets   reference_dof     records that have a reference (FRF, coherence)
            block             which repeat a record is, for stacked captures
            limit_<name>      a specification's alarm (`warning_*`) and
                              abort lines
            bandwidth         band widths, where the bins are not the
                              midpoints between lines (octave bands)
            statistical_dof   a PSD's statistical degrees of freedom,
                              one per record, where it was computed
                              from a time history
            line_correlation  where it was computed from a time history,
                              how its window ties neighboring lines:
                              the correlation at 0, 1, 2, ... lines
                              apart, starting at 1, one for every record
            shocks            (start, duration) rows, where events were marked
            segments, segment_kinds, segment_names   (start, end) rows,
                              where segments were marked, with each
                              mark's kind and name (strings, '' = unnamed)
            roles             strings, DOF, quantity and role in threes,
                              flat: each channel's role (reference,
                              response or monitor) where something has
                              set one. A channel not listed, or a file
                              without the dataset, takes the default for
                              its quantity (a force is a reference, a
                              motion a response, anything else a monitor)
            sine_seconds      a sine level's clock
            sine_floor, sine_below_floor   the noise floor beside each
                              sine reading, and where the tone was under it
    attrs   srs_q, srs_kind          what an SRS was computed with
            interpolation            how a specification reads between
                                     its lines
            band_constraints         JSON, how a specification's bands
                                     move together when edited
            sine_tone, sine_onset, sine_drift_hz   which tone a sine
                                     level belongs to, and where its
                                     sweep began
            sine_cycles (when set), sine_target_db, sine_refine,
            sine_chosen (when set)   the sine extraction setting
            source                   'SIM' for values from a simulated
                                     structure, 'HARDWARE' for values measured
                                     on real hardware; absent when not
                                     known. A Rattlesnake run sets it from
                                     its hardware, and what a project
                                     derives from it carries the same
            scale_db                 a comparison scale set by hand only;
                                     automatic scaling is never saved
            narrowbands              JSON, the narrow bands of random a
                                     mixed test lays over this floor
                                     (each a center, a width, a level and
                                     a sweep), when it has any
            tone_exclusion           the width, Hz, left out of this
                                     floor either side of a mixed test's
                                     tones, when set
            run_identity             JSON, a time history's run: axis,
                                     run, level_db, start and comment
                                     where known, "sources" (where each
                                     came from) and "refused" (what was
                                     not read, and why); absent when
                                     nothing has said. The level the
                                     comparison detects is never saved
            averaging_frame_length, _overlap, _window, _frames, _start,
            _detrend, _start_set, and _window_parameter when the window
            takes one
            filtering_low, _high (each when set), _order   the filter
                                     reading
            truncation_start, _stop  the truncate reading, when set

## `time_comparison/`

Two sets of time responses paired station by station on one clock
(`core.time_compare`). The group is laid out as `data/` is, with
`data_class` 'TimeComparison', and its kind is its own so a reader that
knows only schema 6 refuses the file by name instead of opening it as a
time history. Records 2k and 2k + 1 are pair k's first trace (the test)
and its second (the model), on the shared clock; `block` names the source
each record came from. One more attribute:

    attrs   time_comparison   JSON: "pairs" ([first name, record, second
                              name, record], records from 0), "sources"
                              (the time histories compared) and "start"
                              and "stop" (the scoring window, seconds)

A `.vdyn` stored a comparison as a `data/` group of class TimeHistory with
this same attribute, and it is read as a time comparison.

## `shapes/`

    attrs   mass_unit ('' = undeclared), unscaled (no drive point, so
            the modal masses are a convention, not a measurement),
            source ('SIM' or 'HARDWARE' as in `data/`; absent when not
            known)
    dsets   frequency, damping, shape_matrix (modes × DOFs, complex
            where a source carried complex modes), modal_mass
            (complex where measured), coordinate, comment, description
            modal_damping        only where a source carried one
            reference_only       only where a fit measured some DOFs
                                 as references alone
            scale_reference      only where a fit scaled a mode from
                                 one reference: per mode, that
                                 reference's DOF, '' where every
                                 record set the scale

## `element_shapes/`

A solved model's modes read as strain element by element, with the
elasticity that makes it stress
(`core.element_shapes`): one row per stress point, an element at its
centroid (point 0) or at one of the points of the volume rule its
stiffness was integrated with (points 1 on).

    attrs   mass_unit and length_unit ('' = undeclared), comment,
            source (as in `shapes/`)
    dsets   frequency, damping          one per mode
            element, point              int64, one per stress point
            xyz                         stress points × 3, global, m
            weight                      each point's share of its
                                        element's volume, m³; 0 at the
                                        centroid
            strain                      modes × stress points × 6, in
                                        the order xx yy zz xy yz xz,
                                        global axes, engineering
                                        shears, per unit modal
                                        coordinate
            lame, shear                 one per stress point: Lamé's first
                                        parameter and the shear modulus
                                        of its element's material when
                                        the modes were solved, Pa
            stress                      in place of lame and shear, only
                                        for a set from an earlier file
                                        whose stress no isotropic
                                        material gives: as strain, Pa,
                                        the tensor's own shears

The stress is worked out when it is asked for: lame times the sum of the
three normal strains, plus twice shear times each normal strain; shear
times each shear strain. A schema 6 or 7 file stores `strain` and `stress`
and no elasticity. Its elasticity is found from the two when it is opened.

## `element_stress/`

Each element's rms von Mises stress under a random response, summed over a
band.

    attributes
      band        float64 (2,), the band summed over, Hz
      comment     one line, what it was read from
      source      'SIM' or 'HARDWARE' as in `data/`; absent when not known
    datasets
      element     (elements,) integer, the element ids
      xyz         float64 (elements, 3), each element's centroid
      volume      float64 (elements,), each element's volume
      rms         float64 (elements,), the rms von Mises stress, Pa

The centroid and the volume say which element each value belongs to, so two
stresses read on two models that hold one component can be compared though
their elements are numbered otherwise.

## `stress_comparison/`

One element stress over another, the test over the field, on the elements
both hold.

    attributes
      tolerance_db   the ratio, up or down, that counts as agreement
      error_db       the RMS of the ratio weighted by volume, dB
      mean_db        its mean weighted by volume, dB
      within         the share of the volume within the tolerance, 0 to 1
      judged         how many elements the scores cover
      unmatched      integer (2,), how many of the test's elements, and of
                     the field's, the other does not hold
      source         'SIM' when either stress is, 'HARDWARE' when both are;
                     absent otherwise
    datasets
      element        (matched,) integer, the test's element ids
      field_element  (matched,) integer, the field's
      xyz            float64 (matched, 3), the elements' centroids
      volume         float64 (matched,), the elements' volumes
      test, field    float64 (matched,), the two rms stresses, Pa
      ratio_db       float64 (matched,), 20 log10(test / field), NaN where
                     the element was not judged

## `channel_table/`

One table for a test and its analysis: what the analysis reads (each
channel's DOF, role, sensor and calibration) and, when the table has
been converted to carry them, the settings a controller runs each
channel at.

    attrs   column_order         every column, in the file's order
    dsets   channel              integers (the schema's one 'int' column)
            <every other column> strings, verbatim (node included: a
                                 node nobody recorded is blank, since 0
                                 cannot stand for "not stated")
    environments/<k>/            the control loops, when there are any,
                                 numbered because an environment's name
                                 is free text and may hold a slash
            attrs   name, kind (the kind of test the loop ran:
                    random, sine, transient, modal or time; absent
                    when unknown)
            dsets   controls, drives   channel numbers
                    response_transformation, reference_transformation
                                       matrices, when set

Columns are read by the type they were stored as, so a column the
schema has since dropped still reads.

The columns are `channel`, `node`, `direction`, `role`, `control`,
`channel_type`, `unit`, `sensitivity` (mV per unit), `daq_range`,
`sensor_range` (volts), `serial_number`, `make`, `model`, `triax_dof`,
`expiration` and `comment`.

The controller's settings are an optional group of columns after them,
all present or none: `enabled` ('True' or 'False'), `drive` ('True' for
an output to a shaker amplifier), `physical` (the hardware channel,
'<device>/<channel>', blank when unbound), `iepe` ('True' for an IEPE
input) and `iepe_bias` (volts), `polarity` ('positive' or 'negative',
blank for positive), `range_max` (the input's full scale in the
channel's unit), `control_group`, and the abort limits `abort_accel_g`,
`abort_velocity_ips` and `abort_displacement_mil`, blank where none is
set, then `limit` ('True' for a limit channel, a mark only; each test's
limits stay in its setup), `analysis_tier` ('full', 'rotating' or
'decimated:N', blank for full) and `extra` (any other column the control
service carries for the row, a JSON object of text by column name, blank
for none). A file written before the last three existed reads them
blank. Their presence in `column_order` is the record that the table was
converted to carry them; a table that never was has none of them and
reads exactly as before. A channel's role in a control loop is read
from three columns: a drive is `drive`, a control channel is `control`,
a reference is a `role` of reference, and any other input is a monitor.
Converting a table adds the group at its defaults: every channel on,
none a drive, each full scale its clip level in volts over its
sensitivity where both are stated, and the rest blank.

## `breakpoint_table/`

One breakpoint table behind a test's profile, target or limits.

    attrs   column_order         the columns, in the file's order
            table_kind           which table it is: 'random_profile',
                                 'sine_profile', 'sine_limit',
                                 'srs_target', 'limit' or 'drive_gain'
            x_unit, y_unit       the units of the x column and of the
                                 levels ('' where the rows say, as a
                                 Sine profile's quantity does)
    dsets   <every column>       float64, NaN where the row has none;
                                 a text column (a Sine profile's
                                 quantity) as strings

The x column is `freq_hz`. The other columns are the table kind's: a
Random profile's `psd_g2_hz` and `slope_db_oct` (one of the two on each
row), a Sine profile's `quantity` (`accel_g`, `velocity_ips` or
`disp_pp_in`) and `value`, a Sine limit's `quantity` and `bound`, an
SRS target's `accel_g`, a limit's `ceiling`, a drive gain's `gain`
(g/V, from the drive to a limit channel), and on a profile's rows the
bands `alarm_below_db`, `alarm_above_db`, `abort_below_db` and
`abort_above_db`, in dB.

## `report/`, `photos/`, `matches/`

    report/   attrs: title, marking, marking_color ('ink' | 'red';
              marking '' = no strips), and when set: features (JSON
              list) and identity (JSON, the identification fields and
              the issue record);  dsets: blocks (one JSON string)
    photos/   dsets: names, formats, image_0000, ... (each photograph
              file's own bytes, verbatim, never re-encoded)
    matches/  attrs: first, second, first_geometry, second_geometry
              dsets: pairs (n × 2 mode indices), macs

## `sine_specification/`, `sine_levels/`

    sine_specification/  attrs: ordinate_dim, ordinate_unit, comment,
                         source (as in `shapes/`)
                         dsets: response_dof, tone_order
                         tones/<k>/: attrs name, start_time; dsets
                         frequency, amplitude, phase, segment_type,
                         segment_rate, and any alarm or abort limits
                         (the file's own breakpoints, per tone)
    sine_levels/         attrs: sine_cycles (when set), source (as in
                         `shapes/`)
                         dsets: tone_order; tones/<k>/ each an
                         ordinary data/ layout (the set only groups
                         them)

## `predictions/`

    predictions/  attrs: comment, count
                  <k>/: attrs record (one JSON string: channel,
                  quantity, unit, level_db, reference, source, customer,
                  frequency_uncertainty, level_uncertainty, and peaks,
                  each [frequency, level, Q, band] with null where not
                  stated); dsets curve_frequency, curve_values (a
                  predicted curve, when there is one)

A report's block for the chronology, and each finding in its findings register,
may hold `acts`: a list of `{"act", "by", "name", "level", "at", "of"}` saying
who accepted, discarded or wrote it (`by` is `person` or `agent`; `name`, and
an agent's `level`, where known), when, and the SHA-256 of the canonical JSON of the
words as they then stood. `log_discards`, beside the register, holds the
findings a run log offered that were discarded, each with its `acts`, and
`finding_removals` who removed a finding. A report's identity may hold acts of the same form:
`named` (each person authorizing it), `acts` in `amends` and in `flash`, and `edits` (in the report
editor). A file
without `acts` was saved before they were kept, or changed by a script that did
not say: who did it is not recorded, and is not to be read as a person. A `person` without a `name`
is whoever used the station's own listener, and is written "at the station, not named".

A report's blocks may include one of kind `prediction`, naming the
predictions (`source`) and the measurement (`measured`) with the level
it was run at (`level`, dB relative to full level, or null).

## `scan/`

    scan/  attrs: length_unit ('' while not declared)
           dsets:
             points      float64 [3, N]: a row each for x, y and z
             features    UTF-8 strings [F]: each feature's name   (optional)
             feature_of  int32 [N]: the row in `features` a point
                         belongs to, -1 for none                   (optional)
             deviation   float64 [N]: how far the measuring software
                         found each point from the surface it fit  (optional)
             properties  one UTF-8 string, JSON: the header rows of
                         the file it was read from                 (optional)

Read only. Points measured on the part with a coordinate measuring arm
were stored this way by builds between pull requests 309 and its
successor; no release wrote it. A reader opens the group as a geometry:
each point a node, numbered from 1, and each feature an element group
of its name holding a one-node `measured_point` element (type 203) at
each of its points. `deviation` and `properties` are not carried over.
`points` is in meters when `length_unit` is set and as the file gave
them when it is ''.

## `run_log_extract/`

    run_log_extract/  attrs: path, test, upto, taken, log_size, after,
                      after_in_test, problems (a JSON list of strings)
                      dset log (one UTF-8 string: the snapshot, the
                      run log's own JSON Lines)

A run log's entry may hold `entered_by`, `{"by", "name", "level", "at"}` as in a report's `acts`: who made the entry,
beside `author`, the initials typed. It is inside the entry's hash. Without it, who entered it is not
recorded.

One test of a run log (`.hflog`, or an older `.vdlog`), frozen at
entry `upto`: `log` holds the log's header line and the lines of the
entries kept, exactly as the log file had them, so it reads with the run
log's own reader for its version and its chains verify. `path` is where
the log was, relative to the project file (with forward slashes) when
the log was in the project file's folder or one beneath it, absolute
otherwise. `taken` is when the snapshot was taken (ISO 8601 with its
offset), `log_size` the log file's size in bytes then, `after` and
`after_in_test` how many entries the file held after `upto` then, in all
and of the test, and `problems` the lines before `upto` skipped as not
entries.

## `run_record/`

    run_record/  attrs: test, run_uid, run_id, title, complete, outcome,
                 source ('SIM' or 'HARDWARE', when the run said)
                 dsets (each one UTF-8 string of JSON):
                   manifest   the run folder's run.json, whole
                   table      its table.json, whole: every channel row in
                              the control service's spelling, with any
                              column the channel table has none for
                   setup      its setup.json: config as accepted,
                              resolved, derived, feasibility, seeded_from,
                              and model where a stored model was loaded
                   streams    {stream: its stream.json}, gaps and shots
                              included
                   results    {result: its <name>.json}, with a repeating
                              result's records under "records"
                   missing    [what the folder lacked, in words]
                   log        the run's log, JSON Lines, in order
                   end        its end.json (absent for a run that did not
                              end cleanly), with the run's outcome
                              summary under "outcome"
                   law        its law/law.json (absent when no law ran)
                 law_file     the law file's bytes, uint8; attr name
                              (absent unless the law is a file)
                 arrays/<k>/  one group per result no analysis class
                              holds (and a mapped result's other arrays);
                              attr result (its name); dsets <j>, each with
                              attr name, the array as written, a
                              repeating result's records first

In a `.mat`, which has no field called `0000`, the arrays of a result are a
cell array `datasets` of structs (`name`, `values`, `shape`), and the law
file's name is in `law_file_attributes`. A `.mat` saved before 2026-12-30 was
written without them; the record it gives says under `missing` which arrays it
does not have.

The control service's own record of one run, kept whole beside the
objects the run converts to (below), so nothing in the run folder is
lost. `complete` is true for a run whose manifest says so and that has
an end; `outcome` is the end's own (`completed`, `aborted`,
`operator_stop`, and so on), '' when it has none. The run's outcome
summary (the end's reason, who sent it, what was met against the setup's
tolerances on each control and limit channel with the worst, the time at
full level and where the full-level spectra are; its shape is in
`docs/run-folder.md`, "The Outcome") is read as the record's
`outcome_summary`, from `end` `outcome`: None for a run that did not end
cleanly or one written before the summary was kept. It is not an
attribute of its own, so a file written before it reads the same.

## `test_setup/`

    test_setup/  attrs: module, protocol, title, origin_kind
                 dsets (each one UTF-8 string):
                   config   JSON: the configuration exactly as the
                            module's configure request takes it
                   table    JSON: the channel table it was made with,
                            {"rows", "revision", "sha256"}, each when
                            known; {} when not recorded
                   origin   JSON: where it came from (below)
                   notes    the operator's notes, plain text
                   reference_name  optional: what the reference `config`
                            gives by SHA-256 is called, plain text;
                            left out when not known

One test module's setup, saved so it can be opened again. `module` is
the test it is for, by the name a run's manifest gives its test:
`random`, `sine`, `mixed`, `classical_shock`, `srs`, `twr`, `explorer`,
`recorder`, `mimo_random` or `mimo_shock`. `config` is what that
module's configure request carries (`params.config`, or `params.setup`
for `mimo_random.setup`), kept whole, members this reader does not know
included. `protocol` is the protocol it was written under (`sds/1`).
`table.rows` are channel rows in the control service's spelling, as a
run folder's `table.json` holds them.

`origin` says where the setup came from, by `kind`:

- `typed`: typed on a test's screen;
- `setup`: opened from a saved setup, with its `name`;
- `run`: taken from a run's record, with the run's `run_uid` and
  `run_id`, and the record's `name` in the project when it had one;
- `seed`: a part of it filled from an analysis object in the project,
  with the object's `name` as `object`, its SHA-256 as `checksum`, and
  what it filled as `fills`; `also` lists any second object it read
  (`object` and `checksum`), as a Mixed Mode floor's tones;
  for an issued specification, `issued` names its environment, its
  revision and its derivation record, and `marks` lists what it carries:
  simulated data, a model's prediction or an inherited table.

`origin_kind` repeats `origin.kind` so a browser of the file sees it.
A run record's `setup.config` has the same form, so a setup opened from
a run and a saved one are read the same way. Opening either fills a
test's draft only: the draft is checked by the control service as one
typed in, and nothing is armed by opening it.

## `environment/`

    environment/  attrs: title
                  dsets (each one UTF-8 string):
                    events           JSON, a list (below)
                    specifications   JSON, a list (below)
                    rests_on         JSON, in a component's environment alone (below)
                    notes            plain text

A service life: the events an article sees and what was issued from
them. Each event is `{"name", "kind", "duration_s", "occurrences",
"location", "sources", "chosen"}`. `kind` is `random`, `random_and_tones`, `shock`
or `replication`; `duration_s` is one occurrence. Each source is
`{"object", "class", "label", "inherited", "predicted", "sha256",
"weight", "uncertainty_db", "unit", "chosen"}`: the object's name in the
project, its class (`field`, `lab`, `model` or `table`), its
measured-or-simulated label (null when not known), whether it said when
it was added that it holds inherited or predicted levels, and the SHA-256
of its content then. `unit` is the article or vehicle it was measured
on, absent where that is not stated. `chosen` says who gave each value and when: `{value:
{"by", "name", "approved_by", "at"}}`, for an event its `kind`,
`duration_s`, `occurrences` and `location`, for a source its `class`,
`weight`, `uncertainty_db` and `unit`; `by` is `person`, `agent` or `default`,
and `name` and `approved_by` are there when there are any. `inherited`,
`predicted` and `chosen` are absent from an entry written before they
were kept, and a reader then says they are not known.

Each specification issued is `{"name", "event", "revisions"}`, each
revision `{"revision", "specification", "sha256", "record",
"record_sha256", "by", "at"}`, the specification and its derivation
record by name in the project and by hash. `record_sha256` is the
record's own `sha256` when it was issued, so a record changed and hashed
again no longer agrees with its environment.

A component's environment, made from a system's and a map, says so in
`rests_on`: `{"environment", "component": {"name", "sha256"}, "map":
{"name", "sha256"}}`. Each of its events then has `original`, `{"event",
"sha256"}`, the system's event by name and by the hash of its kind,
duration, occurrences and location, and each source that came through the
map has `mapped`, `{"record", "sha256", "matrix", "map", "reached",
"taken"}`: the system's source it is of and the content that had, the
matrix or time history the map read, the map, the route that reached each band, and the
`weight`, `uncertainty_db` and `unit` the system's event gave the record
when it was taken. All three are absent from any other environment.

An environment of one axis of a component's interface rests on the
component's environment in the same way, and its `rests_on` also has
`axis`: `{"axis", "way", "cross_axis", "chosen"}`. `axis` is `X`, `Y` or
`Z`; `way` is `reference_point`, `envelope`, `average` or `zone`;
`cross_axis` is `limited` or `free`; and `chosen` says who chose the last
two. Where the component's environment has a time history or tones, `axis`
also has `history_way`, the way those are taken (`reference_point`, `point`
or `every_point`), and `point`, the interface point named for `point` and
empty for the others, with who chose each in `chosen`. Both are absent
where there are only spectra. The `original` and `mapped` of its events and sources name the
component's event and sources, and `mapped` also has `of`, the system's
source that record was mapped from, where there is one.

An object's SHA-256, here and in `derivation/`, is that of everything
saving it writes, in a fixed order, its name left out: the digest a test
setup's `origin` keeps.

## `derivation/`

    derivation/  attrs: schema ("hertzforge-derivation/1"), sha256 (only
                        when issued)
                 dsets (each one UTF-8 string):
                   record    canonical JSON: keys sorted, no spaces
                   aliases   JSON: {name recorded: name now}, for objects
                             renamed since the record was issued

`record` holds `schema`, `environment`, `event`, `event_held` (the event as
the environment held it when issued), `revision` (null until issued),
`supersedes`, `specification`, `issued`, `created`, `software`, `steps`
and `acceptances`. `issued` has `by` and `at`, who issued it and when, and
`at_station`, the name the person at the station gave, only where that is
another than `by`. It has `assumptions` only where a finding has a sentence for
the specification sheet: a list, each with `sheet` (the sentence),
`known_difference`, `kind`, `severity`, `finding`, `steps`, `derivation` (the
one it is of, "" for this record), `records` and `accepted` (null, or `by`,
`at` and `text`), and `added` (`by` and `at`) for a line somebody added. Those
lines are in the record as `sheet_lines`, only where there are any, each
`{"text", "known_difference", "by", "at"}` with `carried_from` for one of an
earlier revision; one taken back is in `history` as its `line`. `issued` has
`system_data` only for a specification that rests on a map to a component: a
list, each with `derivation` ("" for this record), the system's `environment`
and `event`, the `component`, `records` (each field record with `name`,
`sha256`, `label`, what `stood` in the component's place and `through`, the
objects made of it on the way, with their hashes), `maps` (each with
its `gauges`, `channels`, `routes`, what it was `made_from`, `modes`, `checks`,
`basis`, `not_checked` and `shares`, in Hz and dB) and `allowances`, and, for a test along
one axis, `axis` (which it is, each way it was `taken`, `cross_axis`, the
environments `beside` it, what is `known` from simulation and what its response
was `compared` with). `supersedes` is `{"specification", "revision",
"sha256"}` of the record a revision was started from, and, where that
record was not as issued, also `intact` (false), `found` (its hash as it
was) and `revised_by`. Each step is `{"stage", "operation",
"params", "chosen", "reads", "produced", "note", "references", "at",
"software"}`:
`chosen` says for every parameter who chose it, `{"by": "person",
"default" or "agent"}` with a `name` and, for an agent, `approved_by`
(who approved the value) and `policy` (the signed policy it was made inside, by
name and hash, which is nobody's approval of it) when there are any. A step may also have `quality`, a list of what the
records it read were worth to it, each `{"record"}`, an object read, with
any of `channels`, `share_used` and `share_valid` (0 to 1), `frames`,
`frames_unmasked`, `equivalent_frames`, `repairs` (each with `kind`,
`channel` and `samples`), `bands_not_valid` (`{channel: [[low, high],
...]}`, Hz), `notes` and `findings` (what a check found of the record, each
with `kind`, `severity`, `blocks`, `look` or `note`, where, how much and what
is done about it; one that blocks holds an issue until a person accepts it).
A tailoring's step may say there `controls`, the control set chosen with its
largest `condition` number; `matched`, the gauges whose response the levels
were taken from, with the most they moved, `up_db` and `down_db`; and
`limit_channels`, for a test module to enforce, each `{"dof", "low", "high",
"unit", "limit", "whose", "owner", "basis", "predicted"}`, with `limit` as
`[[Hz, density], ...]` in the unit, a straight line between points and null
where no density is known, and `predicted` the programmed notches it is
expected to make, each `{"low", "high", "depth_db"}`. A step may also have
`presets`, the named presets it used, each
`{"name", "reference", "sets"}`, the reference blank for one with no
published source. `reads` and `produced` list objects by `name` and
`sha256`, with `label`, `SIM` or `HARDWARE`, when it has one, a read also
with `param`, the parameter that names it (several on lines of their own),
and, for a source of the event, the `class`, `inherited` and `predicted`
its environment gave then. A read in a role of its own has `role`, in words
(`laboratory low-level run, used for cross terms only`), and is no source of
the event. An object renamed in the project since the step ran has `then`,
the name it had when the step ran, which the comment of what the step made
may hold; undoing a later step runs this one again under it. A step may have `environment`, `{"event",
"sources"}`: the SHA-256, each of canonical JSON, of the event's `kind`,
`duration_s`, `occurrences` and `location`, and of what the event said of
each source it read, by name, without the name and `chosen`. It may have
`linked`, the objects it could look up from those it read (a linked
geometry, channel table or shape set), by `name` and `sha256`. A step
without either does not say. An acceptance is `{"finding", "by", "text",
"at"}`, and has `of`, the SHA-256 of what the finding was found in, where the
finding's words name an object: it holds for that content only. One with `of`
is taken along to the next revision, where `carried_from` is the revision it was
given in. The first entry of each name and
hash also has a `fingerprint`, `{"seed", "weights", "fields"}`, for a comparison within
a tolerance when the hash differs: per place in the object as it would be
saved (`path` for a dataset, `path@attribute` for an attribute), numbers as
`shape` and `dtype` with every one of their `values` up to 32 of them, and
beyond that `sampled` (the values at places the seed fixes), `not_finite` (a
count), `min`, `max`, `sum` and `sum_abs` (of magnitudes for complex
numbers, whose values are `[real, imaginary]`); a text as `text`, or its
`text_sha256` past 200 characters. A number that is not finite is written as
text. A longer array of whole numbers also has `values_sha256`, and one of
real or complex numbers `not_finite_sha256`, where its values are not
finite, and `projections`, one for each group of its rows: `values`,
`sizes` and `logs`, four sums each of every value, of its magnitude and of
its magnitude on a logarithmic scale times weights its position fixes
(`weights` names how they are drawn, `hertzforge.core.fingerprint` how),
and `rss` and `log_rss`, the root sum squares they are read against. A
fingerprint without `projections` is a sample: a comparison that agrees by
it confirms nothing. Times are ISO 8601, in UTC. A reader does not refuse
an operation it does not know.

`sha256` is that of `record`'s bytes when it was issued. A record that no
longer has it opens, and says it was changed. It is a hash and not a
signature: it shows accidental or casual change, and whoever can write
the file can write another. It does not prove who issued a record, or that
the approvals in it were given.

## `article_model/`

    article_model/  dsets:
                      header       JSON: the model's header, as `model.json`
                                   holds it
                      block        uint8: the model's arrays, the bytes of
                                   `model.bin`
                      ledger       JSON: the ledger of its checks
                      imported_by  optional JSON: who brought it into the
                                   project, {"by", "name"}
                      later_surveys
                                   optional JSON: the surveys taken of the
                                   article after the climb that made it
                      brought      optional JSON: how it came by import

A test article's measured response at rising levels, laid out in
`docs/article-model.md`. Its header, arrays and ledger are kept as they
were read, so the model's content hash is checked in the project as it is
in a folder. A model whose hash does not match still loads with the
project, and is refused wherever it is read. A model never checked has a
ledger with no entries.

The SHA-256 a derivation or a test series records an object by leaves out the
ledger, `imported_by`, `later_surveys` and `brought`: none of them changes
what was measured.

## `tailoring_policy/`

    tailoring_policy/  dsets: held  UTF-8 string, JSON

`{"format": "hertzforge-tailoring-policy/3", "by", "at", "basis",
"classes"}`: who signed it and when, what it rests on, and what it says of
each class of tailoring. Each class has a `state`, `not_allowed`,
`with_person` or `without_person`, and its bounds, frequencies in Hz:

- `feasibility`: `gauges`, those a control set may be chosen from, and
  `response_share` and `drive_share`, the most of a gauge's limit and of the
  station's that may be predicted.
- `notches`: `bands`, each `{"low", "high", "owner", "limit_channel",
  "deepest_db", "widest_octaves", "basis"}` (`high` null for every frequency
  above, `limit_channel` null where no gauge enforces the notch, the depth in
  dB of spectral density and the width between a notch's outer edges);
  `most`, how many notches, or null; `never`, the bands no notch may reach
  into, `[[low, high], ...]`.
- `reference`: `bands`, each `{"low", "high", "coherence": [least, most],
  "phase_deg": [first, last]}`.
- `reshape`: `gauges`, those to be matched, and `bands`, each `{"low",
  "high", "up_db", "down_db"}`. It is never `without_person`.

The form `hertzforge-tailoring-policy/2` has the same members and was hashed
another way. The older form, `hertzforge-tailoring-policy/1`, has `deepest_db`,
`widest_octaves`, `most` and `never` for the whole specification in place of
`classes`. It is read as one band of `notches` at every frequency, owned by
who signed it, with the other classes at their defaults. Either is written
again as it was, so its hash holds, and is signed again before a series is
signed under it. [`series-files.md`](series-files.md) says how the hash is
made.

## `test_series/`

    test_series/  dsets: held  UTF-8 string, JSON

`{"format": "hertzforge-test-series/2", "title", "notes", "environment",
"created", "software", "on_drifted", "on_compared", "run_by", "tests"}`.
[`series-files.md`](series-files.md) gives every member, who writes it and
which signature covers it. A test series saved on its own as JSON holds the
same, with each setup whole. `tests` is in the order they are run, each with every one of `name`,
`event`, `kind`, `specification` (`{"name", "object", "revision", "sha256"}`),
`derivation` (`{"name", "sha256"}`), `controls`, `axis`, `control_law`,
`levels` (`[{"db", "duration_s"}, ...]` in order, dB relative to the
specification and never above 0), `required_s`, `article_model` (null, or
`{"name", "model_hash", "level"}`), `pass_conditions` (texts), `source`,
`note`, `module`, `start_mode`, `setup` (null, or `{"object", "sha256"}`) and
`recipes` (each `{"name", "version", "digest"}`). What nobody has said is blank: a reader does not fill it in.

Five more members are there only when the series has them.
`earlier_signatures` are those a series of the form `/1` had, which cover
nothing. `policy` is the
tailoring policy it is held to, `{"name", "sha256"}`. `signatures` is a list,
oldest first, each `phase` (`before_measuring` or `tailored_setups`), `by`,
`at`, `text` and what it covered: `policy` and `envelope` by hash (null for
none), `terms`, and `tests`, each `name`, `said` (the hash of the event, axis,
control law, levels, duration, pass conditions, module, start mode, setup and
recipes), `specification` and `derivation`, and for the tailored setups
`controls`, `article_model` (the model's hash), `level` and `setup` (the hash
of the tailored one). A setup with other hashes is not covered. `envelope` is the highest
reference any revision may have: `policy` (the hash of the one it was raised
by), `frequency`, `gauges` (each `dof`, `role`, `unit` and `density`, null where
nothing is asked for), `revisions` (the hashes it was built from) and
`left_out` (each `test` and `why`). It is read between two frequencies along a
power law. `chosen` is every change made to the series, oldest first, each
`operation`, `test` ('' for the series), `at` and `chosen`, `{name: who chose
it}` as a derivation's step says it.

## `component/`, `region/`

    component/  dsets: held  UTF-8 string, JSON
    region/     dsets: held  UTF-8 string, JSON

A component, `{"format": "hertzforge-component/1", "title", "notes",
"interface", "reference", "responses", "mass_kg", "stood"}`, is what a
specification is written for. `interface` holds the points it is mounted at and
`responses` those its own response is read at, each with a `label` and either
`geometry` and `node`, or `xyz` in meters. `reference` is the point its motions are referred
to, `[x, y, z]`, or null where nobody typed one: it is then the center of the
interface points. `mass_kg` is null where the mass is not known. `stood` says
what stood in its place when each data set was taken: `environment`, `event` and
`source` name the data set, `sha256` is the content the environment held it by
('' where that was not at hand), `stood` is `component`, `same_design`,
`mass_simulator` or `nothing`, and `chosen` is who said so (`by`, `name`,
`approved_by`, `at`). An entry of a mass simulator can hold `mass_kg`, its mass
in kilograms, where that is known. A data set with no entry is not stated, and no reader
fills it in.

A region, `{"format": "hertzforge-region/1", "channels", "notes"}`, is a named
set of channels, each as a matrix names it ("12X+").

A member this version does not know is refused by its name in either. `brought`
is as in `test_series/`.

## `component_map/`

    component_map/  dsets: held      UTF-8 string, JSON
                           matrix_0  float64 or complex128, one for each band that has one
                           matrix_1  ...
                           lines_0, directions_0, at_gauges_0
                                     what a band with a matrix to a line holds beside it

How a component's motions are reached from the gauges of a region:
`{"format": "hertzforge-component-map/1", "notes", "made_from", "kind",
"reference_point", "inputs", "targets", "left_out", "elastic", "bands",
"checks", "chosen", "made_with"}`. `made_from` names each object read, with `as`
(`component`, `region`, `geometry`, `shapes`, `check` for the matrix a modal
band was checked with, `frfs`, `lab` for a lab test's matrix, or `record` for a field matrix its split was suggested by), `name` and `sha256`. `inputs` are the channels read, in
the order of a matrix's columns, and `targets` what is given, in the order of
its rows: where `kind` is `interface`, motions of
`X`, `Y`, `Z`, `RX`, `RY` and `RZ` about `reference_point` (meters), and where
it is `points`, channels. `left_out` says why each other target is not given.
`elastic` is the first elastic mode, `hz` and `source` (`measured`,
`test` for a test's shapes, `estimate` or `model`), or null where it is not known.

A band is `low` and `high` in Hz (`high` null for no upper end), its `route`
(`direct`, `rigid`, `modal`, `measured`, `predicted`, `lab`, `nearest`, `zone` or `stated`), `matrix`, the name of its dataset, with
`matrix_sha256`, the `conditions` measured when it was made, and `chosen`, who
chose the route (`{"by": "default"}` for a band the package suggested, whose
`why` says the reason; `why` is empty or absent otherwise). `made_with`, of a map
and of each check, holds the params it was made with, from which it is made again
when what it was made from changes; it is absent where nothing says. A matrix is targets by inputs, or lines by targets by inputs,
in SI: accelerations in, m/s^2 or rad/s^2 out. Its hash is of the text of its
shape followed by its values, little-endian in row order. In a `zone` band a
row of an acceleration is not zero at each input whose highest density is the
target's, and the band has no cross terms. A stated band has no
matrix: `stated` holds each `level` with its `unit`, or `factor` on the density
of an input `channel`, and `basis` is why, in the person's words. A `measured` or `predicted` band is by FRFs, a lab test's or a
model's. Its matrix is one to a line, and `beside` names its other datasets,
each `{"array", "sha256"}`: `lines`, the frequencies in Hz, and `directions`,
lines by inputs by forces, the motions its forces can make at the inputs as
orthonormal columns, zero for one that was dropped. Between two lines the real
and imaginary parts go along a straight line. Its `conditions` hold what the
FRFs were `read` from, the `gauges` and `forces`, the `inverse` with its
`amount`, and the `condition` and `rank` of each octave. With `from` as
`responses` it was estimated from a run's matrix, no force is named, and there is
a direction for each gauge. A `lab` band holds a
lab test's own matrix, lines by targets by targets, (m/s^2)^2/Hz or its like, with
its `lines` and, in `at_gauges`, the lab test's matrix at the inputs, by which it
is scaled to a field record. The `conditions` of a modal band say whose shapes it was made with in
`shapes_from` (`model`, `test`, or empty where nothing says), and how it was
checked in `left_out_check`. Each of `checks` holds the map against a lab test:
`{"with", "fitted_on", "allowed_db", "status", "verdict", "rests_on",
"own_data", "chosen_on_it", "points", "bands", "levels", "rigid", "chosen", "made_with"}`.
`with` and `fitted_on` (null where it was not said) are a `name` and `sha256`,
`status` is `passed`, `failed`, `in part` or `not judged`, `points` are the
targets compared, and a band has its `low`, `high` and `route`, whether it
`holds`, its `worst_db` at `worst_point`, and the errors of each point.
A member this version does not know is refused by
its name. `brought` is as in `test_series/`.

## Run Folders and Their Conversion

A run folder (`hertzforge.io.run_folder`) is the layout a control run is
recorded in, one folder per run: `run.json` (the manifest, `schema`
`hertzforge-run/1`), `table.json`, `setup.json`, `law/`, `log.jsonl`,
`streams/<name>/` (`telemetry.f32`, little-endian float32,
frame-interleaved, in engineering units, and `stream.json`),
`results/<name>.json`, `.bin` and `.jsonl`, and `end.json`. Every control
module of the control service writes one for every run, as
`docs/run-folder.md` describes.

`hertzforge.io.run_convert.convert` (and `hertzforge convert-run
FOLDER [-o OUTPUT]`) writes it as an ordinary project file, by default
`<run name>.hforge` inside the folder, or `<run name> (2).hforge` and on where
that is there. An OUTPUT that a person may have saved is refused, and nothing is
written: name another file. Opening or importing the folder,
or its `run.json`, opens or imports the one a person saved last, or else the newest, converting first when
there is none that holds what the run wrote (`docs/run-folder.md`). The project holds,
in this order, all in one object group named for the run:

- `Channel Table`, a `channel_table/` with the controller's columns.
  Each row maps so: `index` is `channel`, `description` is `comment`,
  `units` is `unit`, `sensitivity_mv_per_eu` is `sensitivity`,
  `physical` is `"<device>/<channel>"`, `interface` `iepe` sets `iepe`,
  `iepe_bias_v` is `iepe_bias`, the three `abort` limits are the abort
  columns, a `drive` row sets `drive` and a `control` row `control`; a
  row's `extra` columns fill the table's columns by name. A channel with
  no node has its channel number as its node.
- One time history per stream, named for the stream: values in SI,
  float32, each channel's declared unit kept, the run's source, its
  roles (a drive is a reference), the averaging the setup names, and a
  run identity whose run and start come from the controller. Time is
  from the run's start frame, or for a recording from its trigger, so
  its pre-trigger samples are at negative times. A gap is not padded:
  the samples after it follow on, and every record's comment says where
  it was and how many frames it lost. A stream of shots is one record
  per shot (`block` 'shot k'), each shot's first sample at minus its
  `pre_frames`, or one history per shot when the shots differ in
  length or timing.
- `Specification`, from a Random setup's resolved profile (each
  breakpoint's `freq_hz` and `psd_g2_hz`, with `alarm_db` and `abort_db`
  as `[below, above]` held from that breakpoint to the next) on the
  enabled control channels, its bands as warning and abort limits. For a
  Sine sweep or dwell, a `SineSweepSpecification` of one tone (`Tone 1`)
  on the enabled control channels in m/s**2, its breakpoints the points
  of `results/reference` (the profile as the service resolved it on the
  run's band) and its alarm and abort bands as the tone's warning and
  abort limits; a sweep's tone is one pass across the band in the
  direction the run started, at its rate and law (`resolved.test`), a
  dwell's holds its frequency for its dwell.
- `Sine Levels`, a `SineLevelSet`, for a Sine sweep's or step test's
  result of kind `sine_levels`: one `SineLevel` of `Tone 1` over the
  result's channels, complex (`values` at `phase`), in SI, its lines the
  points of the last pass at the highest level the run reached where
  the tone moved, ascending in frequency, with the time each was read.
  The result's arrays stay in the run record whole.
- A `Psd` for a result of kind `psd` or `cpsd`, an `Frf` for `frf`, a
  `Coherence` or `MultipleCoherence` for `coherence`, from the array
  named `values` (records last on the frequency axis), in SI by the
  channels' units. Cross terms are taken as written, already in this
  format's convention. A result whose stated unit is not the one its
  channels give, or of any other kind, is kept in the run record as
  arrays. A repeating result is one record per line of its `.jsonl`
  (`block` 'record k').
- `Run Record`, the `run_record/` above.

The file is written to a temporary name and renamed into place, with no
timestamps and in a fixed order: a failed conversion leaves no file, and
one folder converted twice gives the same bytes. A stream is copied a
block of at most 16 MiB at a time, so a run larger than memory
converts; opening the file reads a float32 stream into a float64 array,
twice its size on disk.

## MIMO Random Runs

A MIMO Random run is a run folder and converts as one ("Run Folders and Their
Conversion"): its reference becomes a `Specification` with its cross terms, its
identification an `Frf`, a `MultipleCoherence` and spectral matrices, its loops `Psd`
records, and the rest stays in the run record (`docs/run-folder.md`, "What a MIMO
Random Run Saves"). The separate `run/` group a MIMO run was once converted into is
retired, with its converter.

## MIMO Shock Runs

A MIMO Shock run is a run folder and converts as one ("Run Folders and Their
Conversion"): its streams are time histories of one record per shot (the
identification's `probe` and `estimate`, and each pulse), each control's target SRS
a `ShockSpecification` and each pulse's SRS an `Srs` with a record per control and
pulse, a waveform target a `TransientSpecification` of every control, its
identification an `Frf` and a `MultipleCoherence`, and the rest stays in the run
record (`docs/run-folder.md`, "What a MIMO Shock Run Saves").

## MIMO Sine Runs

A MIMO Sine run is a run folder and converts as one ("Run Folders and Their
Conversion"), its project's type `Sine Sweep`. Its references
(`results/reference`, kind `mimo_sine_reference`, every array controls by points)
become a `Specification`: a `SineSweepSpecification` of one tone, `Tone 1`, with a
column for each control, each with its own amplitude, phase and alarm and abort
bands, in m/s**2, for a sweep or a dwell (a stepped sine's references stay in the
run record). Its `channel_levels` (kind `sine_levels`) become a `SineLevelSet` of
every control, limit channel and drive, its lines the last one-way pass at the
highest level the run reached (a stepped sine read as a step test; a dwell's levels
are against time and stay in the run record). Its identification is an `Frf` of
every control's and limit channel's response to every drive and a
`MultipleCoherence`; the trust mask, the law's calls (`control_trace`) and every
other array stay in the run record (`docs/run-folder.md`, "What a MIMO Sine Run
Saves").

## MIMO TWR Runs

A MIMO TWR run is a run folder and converts as one ("Run Folders and Their
Conversion"), its project's type `Transient`. Its streams are time histories of one
record per channel and shot, a history for each kind of shot: `inputs identification`
and `drives identification` (blocks `probe`, `check 1` and on, `estimate`) and
`inputs play` and `drives play` (blocks `play 1` and on, each comment naming the
play's kind and rung), each shot timed from its section's start, and a play cut short
in a history of its own. Its reference (`results/reference`, kind
`transient_reference`) becomes a `TransientSpecification` with a record for each
control and each monitor that has a reference, conditioned and at full level, time
from the record's start; it has no limits, so the gates and envelope bands stay in the
setup. Its identification is an `Frf` of every control's response to every drive and a
`MultipleCoherence` of every control. The identification's facts, the prediction with
the hold's answers, the plays, the law's calls and the drives stay in the run record
as named arrays (`docs/run-folder.md`, "What a MIMO TWR Run Saves").

## Reading One Without Hertzforge

Because the layout is documented HDF5, this works:

```python
import h5py

with h5py.File('modal.hforge') as f:
    for key in sorted(f['objects']):
        group = f['objects'][key]
        print(group.attrs['name'], group.attrs['kind'])
    frf = f['objects/0003']                    # say it's the FRF
    H = frf['ordinate'][()]                    # records x frequencies
    freq = frf['abscissa'][()]
```

MATLAB reads the same file with `h5info('modal.hforge')` and `h5read`.
Nothing in a `.hforge` file needs Hertzforge to get it back out.
