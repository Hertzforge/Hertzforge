# A MIMO TWR Control Law

This folder is a complete MIMO time waveform replication control law: `paired`, each drive
corrected between plays from one paired control through that pair's own response. It is the
controller's built-in `paired` law written out in full, and the law file
`laws/twr-mimo-paired` is built from this very source. Copy the folder, rename the package in
`Cargo.toml`, and change `src/law.rs`.

## What a MIMO TWR Law Does

The controller identifies the structure with random on every drive, plays the whole record on
every drive at each rung of a level ladder, measures every control, and between plays asks the
law for the next drive. The law is built once per run (`new`), asked for the first drive before
any play (`seed`), and asked for the next drive after each judged play (`iterate`). It returns
one record per drive, in volts, at full level.

Everything a law sees and returns is at full level. The controller scales the drive down to the
rung it plays at and refers each measured response back up by that rung's attenuation. On a
structure that changes with level the law therefore sees a linear extrapolation of the rung's
response, and a correction it makes at a low rung is a correction for the structure at that
rung.

A law sees, on every call, every control's reference over the span the call covers, the last
play's control and limit-channel responses, the drive that last played (after every guard; the
`limited` flag says whether a guard changed it), and the controller's verdict of the last play.

Whatever the law returns, the controller tapers every drive to 0 V at both ends before its guards
judge it: a raised cosine over the outer half of the quiet lead-in and of the quiet time after the
section, the section itself untouched when those margins are 2 frames or more (with no margin the
section's end frame is set to 0 V). The drive in force the law is handed back is that tapered
drive. A law need not taper its own drive and cannot turn the taper off. It costs a little error
just after the lead-in, and the taper spreads a little drive across the band's edges, which the
controller's unseen drive guard counts.
It is given once, at `new`, the identification's model on its own grid (`setup.model`), the
rate, the band, the control weights, the drive ceilings, the limit bounds, the gates and the
ladder.

## The Tools the SDK Gives

- `LineWalk` walks the record's lines. For each line in the band with a trusted control it
  interpolates the model to that line, hands your step the line's controls-by-drives matrix, the
  square roots of the control weights (zero where a control is not trusted) and the controls'
  spectra, and transforms the drives' spectra back to records. Its `iterate` adds your step to
  the drive in force and applies the growth limits. No law holds a matrix per record line.
- `line_inverse` is the regularized inverse of one line by shape: the inverse for a square line,
  weighted least squares for more controls than drives, least norm for more drives.
- `math` is the whole law math crate, including the built-in `matrix` and `gradient` laws.

## Long Records

When a record is too long for one call the controller splits it into half-overlapped segments
and calls the law once per segment, in index order; each call carries that segment only, and the
controller joins the drives with a window that sums to one, then sets every record line outside
the band, and DC, to zero, then tapers the joined drive to rest. `paired` works on whatever span it
is given, so its manifest says `segmented(true)`. A law that needs the whole record at once says
`segmented(false)` and is refused a record the controller would split.

## Check Your Law

Run `cargo test` on the law natively; the trait is plain Rust. Build the law file with
`cargo build --target wasm32-wasip2 --release`, import it, and run the law check on the
simulator. Hardware arms only with a law whose check passed.
