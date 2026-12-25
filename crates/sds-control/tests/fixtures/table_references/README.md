# Reference Folders in Table Coordinates

Two reference folders as the analysis side writes them, each with `table_coordinates.json` beside
the reference. They were written by commit `7766c65c` of the branch `feature/specify-wire-mimo`,
through its operations `project.derive_table_reference` and `project.write_reference_folder`, and
are read by `tests/mimo_virtual_limits.rs`.

| Folder | Specified | Limited | Rotations in |
|---|---|---|---|
| `yaw_limited` | X, Y, Z, RX, RY | RZ at 0.2 (rad/s**2)**2/Hz | rad/s**2 |
| `roll_and_pitch_limited` | X, Y, Z, RZ | RX at 3.2e-4 and RY at 1e-4 (g/m)**2/Hz | g/m |

The data is SIMULATED: six correlated motions of a rigid plate, the same on every line from 26 to
150 Hz, read by three-axis accelerometers at (+-0.5, +-0.35, 0) m, which is where the simulator's
standard rigid plate has its outputs. Nothing here is evidence about hardware.

The files are compared by their SHA-256: do not edit or reformat them.
