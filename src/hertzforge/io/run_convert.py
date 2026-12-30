"""A run folder becomes an ordinary project file.

`convert` reads a run folder (`hertzforge.io.run_folder`) and writes a
`.hforge` project every analysis tool opens with `Project.open`, by
default `<run name>.hforge` inside the folder. Every control module of
the control service writes a run folder for every run: Random, MIMO
Random, Sine, Mixed Mode, MIMO Mixed Mode, Classical Shock, SRS shock,
MIMO Shock, TWR, Explorer, the Recorder and Playback. This is the
analysis side of that bridge.

The project holds, in this order:

- the channel table as armed, a `ChannelTable` with its controller
  columns (`channel_table_from_rows`, the one mapping between a control
  channel row and the analysis table, used both ways);
- a `TimeHistory` per stream, in SI with the declared unit kept, its
  roles (a drive is a reference), the run's source label, the averaging
  the setup names, and a run identity whose source is the controller.
  A recording's time is measured from its trigger, so its pre-trigger
  samples are at negative times; a pulse module's stream is one record
  per shot, timed from its firing, with a history for each kind of shot
  (a shock run's identification, its pulses; a TWR run's identification,
  its plays, each timed from its section's start, and a play cut short in
  a history of its own); a shot that holds no frames (a pulse withheld
  before it played) is no record. The samples are
  copied a block at a time, float32 as recorded
  (`native.StreamedHistory`);
- the `Specification` a Random run was controlled to, from the setup's
  resolved profile, with its alarm and abort bands as warning and abort
  limits; for a Sine sweep or dwell, the `SineSweepSpecification` it was
  controlled to, one tone over the control channels, from the profile
  as the service resolved it on the run's band (`results/reference`),
  with its alarm and abort bands as the tone's warning and abort limits;
  for a MIMO Random run, the reference spectral density matrix it was
  controlled to (`results/reference`, kind `sdm_reference`), a
  `Specification` with its cross terms, each controlled channel's
  alarm and abort lines as its warning and abort limits (a reference
  in virtual degrees of freedom, which are not channels, stays in the
  run record as arrays); a MIMO Mixed Mode run's floor reference the
  same way, its tones' and bands' histories, spectra and law calls
  (`control_trace`) kept in the run record as arrays;
- for a Sine sweep or step test, a `SineLevelSet` of the inputs' tracked
  levels (a result of kind `sine_levels`): the last one-way sweep at the
  highest level the run reached, as one `SineLevel` of that tone over
  every enabled input, complex (the tracked amplitude at the phase the
  run measured against the drive), with the time each line was read;
  every point of every pass stays in the run record as arrays;
- a `Psd`, `Frf`, `Coherence` or `MultipleCoherence` per result of kind
  `psd`, `cpsd`, `frf` or `coherence`, converted to SI, cross terms as
  written (the control service writes them in the file's convention,
  conj(X) Y, so nothing is conjugated here);
- an `Srs` per result of kind `srs` (a record per pulse, and for a MIMO
  Shock run per control), and a `ShockSpecification` per result of kind
  `srs_reference`, its band as the warning limits and its abort band
  (where it has one) as the abort limits, in SI at the result's Q;
- the `TransientSpecification` a TWR or MIMO Shock waveform run was
  controlled to, from its result of kind `transient_reference` (a TWR
  run's prepared section between its pads at full level, time from the
  section's start; a MIMO Shock run's reference at every control), in
  SI; it has no limits, so its tolerance stays in the result's
  description;
- the `RunRecord`: the manifest, the table and setup as written, the
  law, the log, the end, each stream's and result's description, the
  arrays of results no analysis class holds (an Explorer run's survey
  line and amplitude spectra among them: magnitudes with no phase, kept
  in the channels' units as written; a Playback run's check of its drive
  file, `playback_check`, and its outcome, `playback_outcome`, whose
  drive file is named in the setup with its SHA-256 and sidecar), and
  what the folder lacked, and each station instrument's samples
  (`instruments/<name>`, kind `instrument_stream`: `at_unix` on the
  station's clock and each reading, NaN where a sample gave none, its
  faults in the description). A Playback run has no specification: its
  inputs and its drives as played are its time histories.

A Modal Test run has no specification either, and its streams are not
copied whole: its measurements become each measurement's accepted
frames, its FRFs (turned round by reciprocity as well when the
excitation roved), its coherence and its reference autospectra
(`modal_run`, which says how); its frame lines and outcome stay in the
run record.

All of them are linked in one object group named for the run. A gap in
a stream is not padded: the samples after it follow on, and each record
of the history says where the gap was and how many frames it lost.

The file is written atomically (a failed conversion leaves no partial
file), with no timestamps and in a fixed order, so one folder converted
twice gives the same bytes.
"""

from __future__ import annotations

import datetime as _dt
import functools
import os
import shutil
import uuid
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import numpy as np

from . import modal_run, native, run_folder
from .atomic import bytes_said
from .notes import ImportNote
from .rattlesnake import _stream_offsets, _unit_scale

#: the project type each test is a run of; a test not here sets none
PROJECT_TYPES = {'random': 'Random Vibration', 'mimo_random': 'Random Vibration',
                 'sine': 'Sine Sweep', 'classical_shock': 'Shock', 'srs': 'Shock',
                 'mimo_shock': 'Shock', 'twr': 'Transient', 'mixed': 'Random and Sine',
                 'mimo_sine': 'Sine Sweep', 'modal_test': 'Modal Test',
                 'mimo_twr': 'Transient',
                 # a MIMO Mixed Mode run opens as a random run until it has an
                 # analysis of its own; its tone results are still converted
                 'mimo_mixed': 'Random Vibration',
                 # its bursts are random; its result is the model in the run folder
                 'model_finder': 'Random Vibration'}

#: the result kinds that become an analysis object; any other is kept in
#: the run record as named arrays
ANALYSIS_KINDS = ('psd', 'cpsd', 'frf', 'coherence', 'srs', 'srs_reference', 'sine_levels',
                  'sdm_reference', 'transient_reference')

#: the arrays of a result kind its analysis object holds (its abscissa
#: besides); the rest are kept in the run record
_HELD_ARRAYS = {'srs_reference': ('reference', 'band_low', 'band_high', 'abort_low',
                                   'abort_high'),
                'sdm_reference': ('alarm_upper', 'alarm_lower', 'abort_upper', 'abort_lower'),
                'transient_reference': ('reference',)}

#: a MIMO Random reference's limit arrays, by the limit each becomes
_SDM_LIMITS = {'warning_upper': 'alarm_upper', 'warning_lower': 'alarm_lower',
               'abort_upper': 'abort_upper', 'abort_lower': 'abort_lower'}

#: the name of the one tone a Sine run's specification and levels hold
SINE_TONE = 'Tone 1'

#: the record line (`why`) of the spectra a run kept at full level, before
#: its controlled stop ramps down; the record a report compares
FULL_LEVEL = 'full_level'


#: the most a run's time histories may take, in bytes written, for a run added to a project
#: (`Project.add_run`) to bring them in when nobody asked for them
HISTORIES_UP_TO_BYTES = 256 * 2**20

#: what a conversion leaves free on the disk it writes to, in bytes: the next run records there
KEEP_FREE_BYTES = 256 * 2**20


class NoRoomError(run_folder.RunFolderError):
    """A conversion that would leave less than `KEEP_FREE_BYTES` on the disk. Nothing is
    written."""


@dataclass
class Conversion:
    """What `convert` wrote: the file, the objects in it by name, and
    what the run lacked, in words."""

    path: str
    objects: list[str] = field(default_factory=list)
    lacked: list[str] = field(default_factory=list)


# ---- the channel table: one mapping, both ways -----------------------------

def _number(value: Any) -> Any:
    return '' if value is None else value


#: a row's optional text members that are the analysis table's columns of
#: the same name (`analysis_role` is its `role`)
_TEXT_MEMBERS = {'direction': 'direction', 'channel_type': 'channel_type',
                 'analysis_role': 'role', 'serial_number': 'serial_number', 'make': 'make',
                 'model': 'model', 'triax_dof': 'triax_dof', 'expiration': 'expiration'}

#: a row's optional number members, by the analysis table's column
_RANGE_MEMBERS = {'daq_range_v': 'daq_range', 'sensor_range_v': 'sensor_range'}

#: every optional member a control channel row may carry (schema/PROTOCOL.md,
#: "Channel Table"): the analysis side's columns, the analysis tier, the
#: limit mark and `extra`
ANALYSIS_MEMBERS = ('node', *_TEXT_MEMBERS, *_RANGE_MEMBERS, 'analysis_tier', 'limit', 'extra')


def channel_table_from_rows(rows: Sequence[Mapping[str, Any]],
                            environments: Mapping[str, Any] | None = None) -> Any:
    """The `ChannelTable` a control channel table's rows describe.

    Each row is in the protocol's spelling: the fields every row has
    (`index`, `enabled`, `description`, `role`, `physical`, `interface`,
    `iepe_bias_v`, `units`, `sensitivity_mv_per_eu`, `range_max`,
    `polarity`, `control_group`, `abort`) and the optional members
    (`ANALYSIS_MEMBERS`): `node`, `direction`, `channel_type`,
    `analysis_role`, `daq_range_v`, `sensor_range_v`, `serial_number`,
    `make`, `model`, `triax_dof`, `expiration`, `analysis_tier`, `limit`
    and `extra`. A member is the table's column of the same name, except
    `description` (its `comment`), `units` (`unit`),
    `sensitivity_mv_per_eu` (`sensitivity`), `analysis_role` (`role`) and
    the two ranges (`daq_range`, `sensor_range`). An `extra` entry whose
    name the table reads as one of its columns fills that column where
    the row's own member does not; the rest are kept together in the
    table's `extra` column. A channel's loop role is three columns: a
    drive is `drive`, a control channel `control`, and a reference a
    `role` of reference. Its analysis role is the one the row states
    (a monitor is never a reference), else reference for a drive or a
    reference and response for the rest. A channel with no node is given
    its channel number as its node, a node-only identity, so no two
    channels share a DOF.

    Parameters
    ----------
    rows : sequence of mapping
        The control table's rows.
    environments : mapping of str to Environment or mapping, optional
        The table's control loops by name, each an `Environment` or its
        JSON form (`environment_from_json`).

    Returns
    -------
    ChannelTable
        The table, with the controller's columns.
    """
    import json

    from ..core.channel_table import ChannelTable, canonical_name

    columns: dict[str, list[Any]] = {}
    count = len(rows)

    def put(name: str, k: int, value: Any) -> None:
        columns.setdefault(name, [''] * count)[k] = value

    for k, row in enumerate(rows):
        given = {canonical_name(str(key)): value
                 for key, value in (row.get('extra') or {}).items()}
        kept = {}
        for name, value in given.items():
            if name in ChannelTable.COLUMNS and name not in ('extra', 'channel'):
                put(name, k, '' if value is None else value)
            else:
                kept[name] = '' if value is None else str(value)
        stated = {column: str(row.get(member) or '')
                  for member, column in _TEXT_MEMBERS.items() if row.get(member)}
        for column, text in stated.items():
            put(column, k, text)
        for member, column in _RANGE_MEMBERS.items():
            if row.get(member) is not None:
                put(column, k, _number(row.get(member)))
        role = str(row.get('role', 'monitor'))
        said = str(stated.get('role', given.get('role', '')) or '').strip().lower()
        if role == 'reference':
            analysis = 'reference'
        elif said in ChannelTable.ROLES and not (role == 'monitor' and said == 'reference'):
            analysis = said
        else:
            analysis = 'reference' if role == 'drive' else 'response'
        physical = row.get('physical')
        abort = row.get('abort') or {}
        node = row.get('node')
        node = str(node) if node is not None else str(given.get('node', '') or '').strip()
        put('channel', k, int(row['index']))
        put('node', k, node or str(int(row['index'])))
        put('direction', k, stated.get('direction', str(given.get('direction', '') or '')))
        put('comment', k, str(row.get('description', '') or ''))
        put('role', k, analysis)
        put('control', k, role == 'control')
        put('drive', k, role == 'drive')
        put('enabled', k, bool(row.get('enabled', True)))
        put('physical', k, (f'{physical["device"]}/{physical["channel"]}'
                            if isinstance(physical, Mapping) else ''))
        put('iepe', k, row.get('interface') == 'iepe')
        put('iepe_bias', k, _number(row.get('iepe_bias_v')))
        put('unit', k, str(row.get('units', '') or ''))
        put('sensitivity', k, _number(row.get('sensitivity_mv_per_eu')))
        put('range_max', k, _number(row.get('range_max')))
        put('polarity', k, str(row.get('polarity', '') or ''))
        put('control_group', k, _number(row.get('control_group')))
        put('abort_accel_g', k, _number(abort.get('accel_g')))
        put('abort_velocity_ips', k, _number(abort.get('velocity_ips')))
        put('abort_displacement_mil', k, _number(abort.get('displacement_mil')))
        tier = str(row.get('analysis_tier') or '')
        put('analysis_tier', k, '' if tier == 'full' else tier)
        put('limit', k, bool(row.get('limit', False)))
        put('extra', k, json.dumps(kept, sort_keys=True) if kept else '')
    if not rows:
        columns = {name: [] for name in ('channel', 'node', 'direction', 'unit',
                                         *ChannelTable.CONTROLLER)}
    loops = {name: environment_from_json(value)
             for name, value in (environments or {}).items()}
    return ChannelTable(columns, loops)


def environment_from_json(value: Any) -> Any:
    """An `Environment` from its JSON form (`environment_to_json`), or the
    `Environment` itself."""
    from ..core.channel_table import TRANSFORMATION_FORMS, Environment

    if isinstance(value, Environment):
        return value
    if not isinstance(value, Mapping):
        raise TypeError('an environment is an object with "controls" and "drives"')
    matrices = {f'{form}_transformation': value.get(f'{form}_transformation')
                for form in TRANSFORMATION_FORMS}
    return Environment(controls=list(value.get('controls') or []),
                       drives=list(value.get('drives') or []),
                       kind=str(value.get('kind') or ''), **matrices)


def environment_to_json(environment: Any) -> dict[str, Any]:
    """An `Environment` as JSON: its control and drive channel numbers in
    the controller's order, each transformation as a list of rows, or
    None, and the kind of test it ran when it is known."""
    from ..core.channel_table import TRANSFORMATION_FORMS

    out: dict[str, Any] = {'controls': [int(n) for n in environment.controls],
                           'drives': [int(n) for n in environment.drives]}
    if environment.kind:
        # only when known, so a loop sent without one comes back as sent
        out['kind'] = environment.kind
    for form in TRANSFORMATION_FORMS:
        matrix = environment.matrix(form)
        out[f'{form}_transformation'] = None if matrix is None else matrix.tolist()
    return out


def rows_from_channel_table(table: Any) -> list[dict[str, Any]]:
    """The control channel rows a `ChannelTable` with controller columns
    describes: `channel_table_from_rows` the other way.

    A cell the table leaves blank takes a new row's value (a drive in V
    at 1000 mV/V and 10 V full scale, any other channel in g at 100 mV/g
    and 100 g). Each optional member is written only when its column
    holds something: the measurement's columns (node, direction, the
    sensor's identity and the rest), the analysis tier, the limit mark,
    and the `extra` column's entries under `extra`.

    Parameters
    ----------
    table : ChannelTable
        A table carrying the controller's columns.

    Returns
    -------
    list of dict
        One row per channel, in the protocol's spelling.

    Raises
    ------
    ValueError
        If the table has no controller columns.
    """
    import json

    if not table.has_controller_settings:
        raise ValueError('the table has no controller columns; convert it to carry them first')

    def cell(name: str, k: int) -> str:
        return str(table[name][k]).strip()

    def number(name: str, k: int, default: Any = None) -> Any:
        text = cell(name, k)
        return default if not text else (int(text) if name == 'control_group'
                                         else float(text))

    out = []
    for k in range(table.num_channels):
        if cell('drive', k) == 'True':
            role = 'drive'
        elif cell('control', k) == 'True':
            role = 'control'
        elif cell('role', k) == 'reference':
            role = 'reference'
        else:
            role = 'monitor'
        drive = role == 'drive'
        physical = cell('physical', k)
        device, slash, channel = physical.partition('/')
        row: dict[str, Any] = {
            'index': int(table['channel'][k]),
            'enabled': cell('enabled', k) != 'False',
            'description': cell('comment', k),
            'role': role,
            'physical': ({'device': device, 'channel': channel}
                         if slash and device and channel else None),
            'interface': 'iepe' if cell('iepe', k) == 'True' else 'single_ended',
            'iepe_bias_v': number('iepe_bias', k),
            'units': cell('unit', k) or ('V' if drive else 'g'),
            'sensitivity_mv_per_eu': number('sensitivity', k, 1000.0 if drive else 100.0),
            'range_max': number('range_max', k, 10.0 if drive else 100.0),
            'polarity': 'negative' if cell('polarity', k) == 'negative' else 'positive',
            'control_group': number('control_group', k),
            'abort': {'accel_g': number('abort_accel_g', k),
                      'velocity_ips': number('abort_velocity_ips', k),
                      'displacement_mil': number('abort_displacement_mil', k)},
        }
        if cell('node', k):
            row['node'] = int(cell('node', k))
        for member, column in _TEXT_MEMBERS.items():
            if cell(column, k):
                row[member] = cell(column, k)
        for member, column in _RANGE_MEMBERS.items():
            if cell(column, k):
                row[member] = float(cell(column, k))
        if cell('analysis_tier', k) not in ('', 'full'):
            row['analysis_tier'] = cell('analysis_tier', k)
        if cell('limit', k) == 'True':
            row['limit'] = True
        if cell('extra', k):
            row['extra'] = {str(name): str(value)
                            for name, value in json.loads(cell('extra', k)).items()}
        out.append(row)
    return out


# ---- streams -----------------------------------------------------------

def _start_text(manifest: Mapping[str, Any]) -> str:
    start = manifest.get('start') or {}
    unix = start.get('unix') if isinstance(start, Mapping) else None
    if not isinstance(unix, (int, float)):
        return ''
    zone = _dt.timezone(_dt.timedelta(seconds=float(start.get('utc_offset_s') or 0)))
    return _dt.datetime.fromtimestamp(float(unix), zone).isoformat()


def _identity(run: run_folder.RunFolder) -> Any:
    from ..core.runs import FROM_CONTROLLER, RunIdentity, entered

    values = entered(run.name, run=str(run.manifest.get('run_id', '') or '') or None,
                     start=_start_text(run.manifest) or None)
    known = {name: value for name, value in values.items() if value is not None}
    return RunIdentity(**known, sources=tuple((name, FROM_CONTROLLER) for name in known))


def _averaging(setup: Mapping[str, Any], samples: int, rate: float,
               lacked: list[str], stream: str, held: tuple[int, int] | None = None) -> Any:
    """The averaging the setup names: a continuous test's FFT length and
    averages per loop (`acquisition`), or the Recorder's analysis block
    (`analysis`), as many frames as the setup says and the record holds.

    `held` is the samples (first, one past the last) a continuous test held
    its level over (`_held_at_level`): its frames cover them, since a loop's
    few frames from the start of the recording are of the identification."""
    from ..core.averaging import Averaging

    config = setup.get('config') or {}
    acquisition = config.get('acquisition') or {}
    analysis = config.get('analysis') or {}
    derived = (setup.get('derived') or {}).get('analysis') or {}
    if 'n_pts' in acquisition:
        length, frames = int(acquisition['n_pts']), int(acquisition.get('n_avg') or 1)
        window = str(acquisition.get('window') or 'hann')
        overlap = float(acquisition.get('overlap_pct') or 0) / 100.0
    elif 'block' in analysis:
        length = int(analysis['block'])
        window = str(analysis.get('window') or 'hann')
        overlap = float(analysis.get('overlap_pct', derived.get('overlap_pct')) or 0) / 100.0
        span = derived.get('averages_s')
        hop = max(1, round(length * (1.0 - overlap)))
        frames = (1 + max(0, round(float(span) * rate) - length) // hop
                  if isinstance(span, (int, float)) else 1)
    else:
        return None
    try:
        averaging = Averaging(frame_length=length, overlap=overlap, window=window,
                              frames=max(1, frames))
    except ValueError as error:
        lacked.append(f'the averaging the setup names for {stream!r} is not one the '
                      f'analysis holds ({error}), so it is left unset')
        return None
    room = averaging.most_frames(samples, rate)
    if room == 0:
        return None
    from dataclasses import replace

    if held is not None and 'n_pts' in acquisition:
        first, last = max(held[0], 0), min(held[1], samples)
        fit = averaging.most_frames(last - first, rate) if last > first else 0
        if fit:
            return replace(averaging, frames=fit, start=first / rate, start_set=True)
    return replace(averaging, frames=min(averaging.frames, room))


def _held_at_level(run: run_folder.RunFolder, stream: run_folder.Stream) -> tuple[int, int] | None:
    """The samples of `stream` recorded at full level, by the run's log: from the state that
    begins it to the one that ends it. None for a run that did not come to it."""
    first = stream.description.get('first_station_frame')
    if not isinstance(first, int):
        return None
    start = end = None
    for entry in run.log:
        data = entry.get('data') if isinstance(entry.get('data'), Mapping) else {}
        frame = entry.get('frame')
        if entry.get('kind') != 'state' or not isinstance(frame, int):
            continue
        if data.get('to') == 'full_level' and start is None:
            start = frame
        elif data.get('from') == 'full_level' and start is not None:
            end = frame
            break
    return None if start is None or end is None else (start - first, end - first)


def _gap_note(stream: run_folder.Stream) -> str:
    gaps = [(int(g.get('at_frame', 0)), int(g.get('dropped_frames', 0)))
            for g in stream.description.get('gaps') or [] if isinstance(g, Mapping)]
    if not gaps:
        return ''
    said = ', '.join(f'{lost} frames at sample {at}' for at, lost in gaps)
    return (f'gaps in the recording, not padded (the samples after each follow on): '
            f'{said}')


class _Copy:
    """How one stream's samples are copied: read a block of frames, put
    them in records by channel, scale them to SI. Its methods are what a
    `native.StreamedHistory` calls for its blocks."""

    def __init__(self, stream: run_folder.Stream, scales: np.ndarray,
                 offsets: np.ndarray, frames_per_block: int,
                 tick: Callable[[int], None]) -> None:
        self.stream: run_folder.Stream = stream
        self.scales: np.ndarray = scales[:, np.newaxis]
        self.offsets: np.ndarray = offsets[:, np.newaxis]
        self.frames_per_block: int = frames_per_block
        self.tick: Callable[[int], None] = tick

    def _scaled(self, values: np.ndarray) -> np.ndarray:
        # in place after the one copy, so a block costs its float64 copy
        # and no temporaries beside it
        out = values.T.astype(np.float64)
        out *= self.scales
        out += self.offsets
        return out

    def continuous(self) -> Iterator[native.StreamBlock]:
        for first, values in self.stream.blocks(self.frames_per_block):
            yield slice(None), first, self._scaled(values)
            self.tick(len(values))

    def shots(self, spans: Sequence[tuple[int, int]]) -> Iterator[native.StreamBlock]:
        """Each shot's frames as a column of records: shot `s` of `count`
        is record `c * count + s` of channel `c`."""
        width, count = len(self.stream.channels), len(spans)
        with open(self.stream.path, 'rb') as f:
            for s, (at, frames) in enumerate(spans):
                for first in range(0, frames, self.frames_per_block):
                    n = min(self.frames_per_block, frames - first)
                    f.seek((at + first) * width * run_folder.SAMPLE_BYTES)
                    values = np.fromfile(f, dtype='<f4', count=n * width)
                    yield ([c * count + s for c in range(width)], first,
                           self._scaled(values.reshape(n, width)))
                    self.tick(n)


def _first_instant(run: run_folder.RunFolder, stream: run_folder.Stream) -> float:
    """Where a stream's first sample is, in seconds: a recording's from its
    trigger (negative before it), any other stream's from the run's start
    frame, or 0 when the frames are not stated."""
    side = stream.description
    first = side.get('first_station_frame')
    if stream.kind == 'recording':
        trigger = side.get('trigger_station_frame')
        if isinstance(first, int) and isinstance(trigger, int):
            return (first - trigger) / stream.rate
        if isinstance(side.get('pre_frames'), int):
            return -side['pre_frames'] / stream.rate
        return 0.0
    start = (run.manifest.get('start') or {}).get('station_frame')
    if isinstance(first, int) and isinstance(start, int):
        return (first - start) / stream.rate
    return 0.0


def _header(run: run_folder.RunFolder, dofs: Sequence[str], dims: Sequence[str],
            units: Sequence[str | None], roles: Mapping[tuple[str, str], str],
            identity: Any, comments: list[str], block: list[str] | None,
            repeat: int) -> Any:
    """A time history with every field a stream's carries and no samples
    yet: `repeat` records per channel, channel by channel."""
    from ..core.data import TimeHistory

    history = TimeHistory(
        abscissa=np.zeros(0), ordinate=np.zeros((len(dofs) * repeat, 0)),
        response_dof=[d for d in dofs for _ in range(repeat)],
        ordinate_dim=[d for d in dims for _ in range(repeat)],
        ordinate_unit=[u for u in units for _ in range(repeat)],
        comment=comments, block=block)
    history.roles = dict(roles)
    history.source = run.source
    history.run_identity = identity
    return history


def _shot_spans(stream: run_folder.Stream
                ) -> list[tuple[int, int, float, Any, Mapping[str, Any]]]:
    """Each shot of a pulse stream as (first frame, frames, time of its
    first sample from its firing, level, the shot as described). A shot's
    `pre_frames`, the frames kept before it fired, put its first sample
    at a negative time; without it the first sample is the firing."""
    spans = []
    for shot in stream.description.get('shots') or []:
        if not isinstance(shot, Mapping):
            continue
        at = int(shot.get('first_frame', 0))
        frames = max(0, min(int(shot.get('frames', 0)), stream.frames - at))
        if frames == 0:
            continue
        pre = shot.get('pre_frames')
        t0 = -pre / stream.rate if isinstance(pre, int) else 0.0
        spans.append((at, frames, t0, shot.get('level_db'), shot))
    return spans


def _shot_label(k: int, shot: Mapping[str, Any]) -> str:
    """A shot's record label: its pulse ('pulse 3') or its play ('play
    3') where it names one, counted from 1, the step it was where it names
    one (a MIMO Shock identification's 'probe' or 'estimate'), else its
    place in the stream ('shot 1')."""
    for name in ('pulse', 'play'):
        number = shot.get(name)
        if isinstance(number, int) and not isinstance(number, bool):
            return f'{name} {number + 1}'
    step = shot.get('step')
    if isinstance(step, str) and step:
        return step
    return f'shot {k + 1}'


def _shot_groups(spans: Sequence[tuple[int, int, float, Any, Mapping[str, Any]]]
                 ) -> list[list[int]]:
    """The shots that make one history: those that share a length, a
    place relative to their firing and what they were (an identification
    is not a pulse), in the order the first of each was fired."""
    groups: dict[tuple[int, float, str], list[int]] = {}
    for k, (_a, frames, t0, _l, shot) in enumerate(spans):
        groups.setdefault((frames, t0, str(shot.get('what') or '')), []).append(k)
    return list(groups.values())


def _histories(run: run_folder.RunFolder, table: Any, lacked: list[str],
               progress: Callable[[int, int], None] | None, sizes: list[dict[str, int]]
               ) -> list[tuple[str, native.StreamedHistory]]:
    """A `native.StreamedHistory` per stream, or per shot of a pulse
    stream whose shots differ in length or timing. No sample is read
    here; what each takes, saved, of which stream is put in `sizes`."""
    from ..core.runs import level_text

    rows = {int(i): k for k, i in enumerate(table['channel'])}
    dofs = table.dof_strings()
    table_roles = table.roles()
    identity = _identity(run)
    total = sum(s.frames for s in run.streams.values())
    done = [0]

    def tick(frames: int) -> None:
        done[0] += frames
        if progress is not None:
            progress(done[0], total)

    out = []
    for stream in run.streams.values():
        unknown = [i for i in stream.channels if i not in rows]
        if unknown:
            raise run_folder.RunFolderError(
                f'the stream {stream.name!r} names channels {unknown} the table does not')
        width = len(stream.channels)
        frames_per_block = max(1, native.STREAM_BLOCK_BYTES
                               // (run_folder.SAMPLE_BYTES * width))
        scale_dims = [_unit_scale(unit) for unit in stream.units]
        for i, unit, (_s, _d, read) in zip(stream.channels, stream.units, scale_dims):
            if read is None:
                lacked.append(f'channel {i} of {stream.name!r} is in {unit!r}, which '
                              'is not a unit the analysis reads, so it is unit-less')
        dofs_here = [dofs[rows[i]] for i in stream.channels]
        dims = [d for _s, d, _u in scale_dims]
        units = [u for _s, _d, u in scale_dims]
        roles = {(dof, dim): ('reference' if stream.kind == 'drives'
                              else table_roles[rows[i]] or 'response')
                 for i, dof, dim in zip(stream.channels, dofs_here, dims)}
        copy = _Copy(stream, np.array([s for s, _d, _u in scale_dims]),
                     _stream_offsets(units), frames_per_block, tick)
        note = _gap_note(stream)
        spans = _shot_spans(stream)
        if not spans:
            history = _header(run, dofs_here, dims, units, roles, identity,
                              [note] * width, None, 1)
            history.averaging = _averaging(run.setup, stream.frames, stream.rate, lacked,
                                           stream.name, _held_at_level(run, stream))
            out.append((stream.name, native.StreamedHistory(
                history, stream.frames, _first_instant(run, stream), stream.rate,
                copy.continuous)))
            sizes.append({stream.name: out[-1][1].stored_bytes})
            continue
        # a pulse module's stream: one record per shot for the shots that
        # share a length, a place relative to their firing and what they
        # were, one history for each such group
        groups = _shot_groups(spans)
        whats = [str(spans[g[0]][4].get('what') or '') for g in groups]
        for members, what in zip(groups, whats, strict=True):
            labels = [_shot_label(k, spans[k][4]) for k in members]
            said = [label + (f' ({what})' if what and what not in ('pulse', 'play') else '')
                    + (f' ({spans[k][4]["kind"]})' if isinstance(spans[k][4].get('kind'), str)
                       else '')
                    + (f' at {level_text(float(spans[k][3]))}'
                       if isinstance(spans[k][3], (int, float)) else '')
                    + (f', {spans[k][4]["outcome"]}'
                       if spans[k][4].get('outcome') not in (None, 'judged') else '')
                    for k, label in zip(members, labels, strict=True)]
            comments = ['; '.join(part for part in (shot, note) if part)
                        for _c in range(width) for shot in said]
            history = _header(run, dofs_here, dims, units, roles, identity, comments,
                              [label for _c in range(width) for label in labels],
                              len(members))
            if len(groups) == 1:
                name = stream.name
            elif what and whats.count(what) == 1:
                name = f'{stream.name} {what}'
            else:
                name = f'{stream.name} {labels[0]}'
            out.append((name, native.StreamedHistory(
                history, spans[members[0]][1], spans[members[0]][2], stream.rate,
                functools.partial(copy.shots, [spans[k][:2] for k in members]))))
            sizes.append({stream.name: out[-1][1].stored_bytes})
    return out


# ---- the specification -------------------------------------------------

def _specification(run: run_folder.RunFolder, table: Any, lacked: list[str]) -> Any:
    """The Random profile as resolved, as the analysis holds a target: a
    `Specification` on the control channels, in SI, its alarm band as the
    warning limits and its abort band as the abort limits. A row's bands
    hold from that row to the next (`SpecificationDraft` segments)."""
    from .setup_convert import specification_from_random_profile

    profile = run.setup.get('resolved', {}).get('profile') if isinstance(
        run.setup.get('resolved'), Mapping) else None
    if not isinstance(profile, Mapping) or not profile.get('breakpoints'):
        if run.test in ('random', 'mixed'):
            lacked.append('the setup has no resolved profile, so the run has no specification')
        return None
    points = [p for p in profile['breakpoints'] if isinstance(p, Mapping)]
    try:
        [(float(p['freq_hz']), float(p['psd_g2_hz'])) for p in points]
    except (KeyError, TypeError, ValueError):
        lacked.append('the resolved profile does not give every breakpoint as freq_hz and '
                      'psd_g2_hz, so the run has no specification')
        return None
    controls = [k for k in range(table.num_channels)
                if str(table['control'][k]) == 'True' and str(table['enabled'][k]) != 'False']
    if not controls:
        lacked.append('no enabled control channel holds the profile, so the run has no '
                      'specification')
        return None
    dofs = table.dof_strings()
    # the one mapping between a Random profile and a specification
    return specification_from_random_profile(
        profile, [dofs[k] for k in controls],
        'the Random profile as the control service resolved it')


def _mixed_rate(rate: Mapping[str, Any]) -> tuple[float, int]:
    """A sweep's rate and law as the analysis holds one: Hz/s LINEAR or
    octaves a minute LOG."""
    from ..core.sine import LINEAR, LOG

    if rate.get('law') == 'log':
        return float(rate['oct_per_min']), LOG
    return float(rate['hz_per_s']), LINEAR


def _mixed_span(schedule: Mapping[str, Any]) -> tuple[float, float | None]:
    """Where a part stands or starts, and where a sweep goes from there
    (None for a fixed part): one pass in the direction the run started."""
    if schedule.get('kind') == 'fixed':
        return float(schedule['freq_hz']), None
    lo, hi = (float(f) for f in schedule['band_hz'])
    start = schedule.get('start_hz')
    down = schedule.get('direction') == 'down'
    first = float(start) if start is not None else (hi if down else lo)
    return first, (lo if down else hi)


def _mixed_parts(run: run_folder.RunFolder, table: Any, floor: Any,
                 lacked: list[str]) -> Any:
    """A Mixed Mode run's tones and narrowbands as the analysis holds
    them: each narrowband a `Narrowband` on the floor (with the width the
    service leaves out around each tone, `Specification.tone_exclusion`),
    and the tones of a constant amplitude, fixed or swept one pass, a
    `SineSweepSpecification` (`MixedSpecification` puts the two back
    together). A tone that follows another, a tone whose amplitude is a
    profile, and a part of no kind the analysis knows have no analysis
    class: they stay in the setup, and the run says so."""
    from ..core.mixed_mode import Narrowband, Tone
    from ..core.sine import SineSweepSpecification
    from ..units import si_transform

    resolved = run.setup.get('resolved') if isinstance(run.setup.get('resolved'),
                                                       Mapping) else {}
    parts = [p for p in resolved.get('parts') or [] if isinstance(p, Mapping)]
    g = si_transform('g')[0]
    bands, tones = [], []
    derived = run.setup.get('derived') if isinstance(run.setup.get('derived'), Mapping) else {}
    for part in parts:
        kind, name = part.get('kind'), str(part.get('name') or part.get('id') or '')
        schedule = part.get('schedule') if isinstance(part.get('schedule'), Mapping) else {}
        if kind == 'floor':
            continue
        if kind not in ('tone', 'narrowband') or schedule.get('kind') not in ('fixed', 'sweep'):
            how = schedule.get('kind') or kind
            lacked.append(f'part {name} ({how}) has no analysis class; it stays in the setup')
            continue
        start, end = _mixed_span(schedule)
        rate, mode = _mixed_rate(schedule['rate']) if end is not None else (None, 0)
        if kind == 'narrowband':
            alarm = part.get('alarm_db')
            symmetric = isinstance(alarm, list) and len(alarm) == 2 and alarm[0] == alarm[1]
            bands.append(Narrowband(
                start, float(part['level_g2_hz']) * g * g,
                width=None if part.get('width_hz') is None else float(part['width_hz']),
                share=None if part.get('width_share') is None else float(part['width_share']),
                sweep_to=end, rate=rate, mode=mode,
                tolerance_db=float(alarm[0]) if symmetric else None, name=name))
            continue
        if part.get('amplitude_g_pk') is None:
            lacked.append(f'tone {name}\'s amplitude is a profile, which no tone row holds; it '
                          'stays in the setup')
            continue
        dwell = (schedule.get('end') or {}) if end is None else {}
        seconds = (float(dwell['seconds']) if 'seconds' in dwell
                   else float(dwell['cycles']) / start if 'cycles' in dwell
                   else derived.get('test_s'))
        if end is None and seconds is None:
            lacked.append(f'tone {name} holds for no stated time; it stays in the setup')
            continue
        tones.append((Tone(start, float(part['amplitude_g_pk']) * g, sweep_to=end, rate=rate,
                           mode=mode, name=name), seconds))
    floor.narrowbands = tuple(bands)
    exclusion = (resolved.get('control') or {}).get('exclusion_hz')
    if exclusion is not None:
        floor.tone_exclusion = float(exclusion)
    if not tones:
        return None
    channels = [str(dof) for dof in floor.response_dof]
    return SineSweepSpecification(
        [row.sine_tone(seconds, len(channels)) for row, seconds in tones], channels,
        ordinate_dim='acceleration', ordinate_unit='m/s**2',
        comment='the Mixed Mode tones as the control service resolved them')


def _sine_tone_arrays(run: run_folder.RunFolder, lacked: list[str]) -> Any:
    """The profile as the service resolved it on the run's band, in SI:
    (frequencies, the target, the alarm and abort bands as
    {limit name: values}, the ordinate's dimension), or None."""
    reference = run.results.get('reference')
    if reference is None or 'frequency' not in reference.arrays:
        lacked.append('the run has no resolved profile (results/reference), so it has no '
                      'sine specification')
        return None
    units = {a.get('name'): str(a.get('unit') or '') for a in
             reference.description.get('arrays') or []}
    scale, dim, _unit = _unit_scale(units.get('reference', ''))
    frequencies = np.asarray(reference.arrays['frequency'], dtype=np.float64)
    names = {'warning_lower': 'alarm_low', 'warning_upper': 'alarm_high',
             'abort_lower': 'abort_low', 'abort_upper': 'abort_high'}
    limits = {limit: np.asarray(reference.arrays[array], dtype=np.float64) * scale
              for limit, array in names.items() if array in reference.arrays}
    target = np.asarray(reference.arrays['reference'], dtype=np.float64) * scale
    return frequencies, target, limits, dim


def _sine_specification(run: run_folder.RunFolder, table: Any, lacked: list[str]) -> Any:
    """The Sine profile as the analysis holds a requirement: one tone,
    asked of every enabled control channel, in SI. A sweep's tone is one
    pass across the band in the direction the run started, at the rate
    and on the law it swept at; a dwell's holds its frequency for its
    dwell. The tone's breakpoints are the points the service resolved
    the profile at (`results/reference`), so the interpolation between
    them follows the profile the run followed."""
    from ..core.sine import SineSweepSpecification
    from .setup_convert import sine_tone

    resolved = run.setup.get('resolved') if isinstance(run.setup.get('resolved'),
                                                       Mapping) else {}
    test = resolved.get('test') if isinstance(resolved.get('test'), Mapping) else {}
    kind = test.get('kind')
    if kind not in ('sweep', 'dwell'):
        lacked.append(f'a {kind or "Sine"} test\'s profile is no tone the analysis holds, so '
                      'the run has no sine specification; the profile stays in the setup')
        return None
    held = _sine_tone_arrays(run, lacked)
    if held is None:
        return None
    frequencies, target, limits, dim = held
    controls = [k for k in range(table.num_channels)
                if str(table['control'][k]) == 'True' and str(table['enabled'][k]) != 'False']
    if not controls:
        lacked.append('no enabled control channel holds the profile, so the run has no sine '
                      'specification')
        return None
    if dim != 'acceleration':
        lacked.append(f'the profile is in a unit of {dim!r}, not acceleration, so the run has '
                      'no sine specification')
        return None
    # the one mapping between a Sine test and the tone it plays
    tone = sine_tone(test, frequencies, target, limits, len(controls), SINE_TONE)
    dofs = table.dof_strings()
    return SineSweepSpecification(
        [tone], [dofs[k] for k in controls], ordinate_dim='acceleration',
        ordinate_unit='m/s**2',
        comment='the Sine profile as the control service resolved it on the run\'s band')


def _mimo_sine_specification(run: run_folder.RunFolder, table: Any,
                             lacked: list[str]) -> Any:
    """A MIMO Sine run's references as the analysis holds a requirement:
    one tone, each control channel with its own amplitude, phase and
    bands, in SI. A sweep's tone is one pass across the band in the
    direction the run started, at the rate and on the law it swept at; a
    dwell's holds its frequency for its dwell. The breakpoints are the
    points the service resolved the references at (`results/reference`).
    A stepped sine plays no one tone; its references stay in the run
    record."""
    from ..core.sine import LINEAR, LOG, SineSweepSpecification, SineTone

    resolved = run.setup.get('resolved') if isinstance(run.setup.get('resolved'),
                                                       Mapping) else {}
    test = resolved.get('test') if isinstance(resolved.get('test'), Mapping) else {}
    kind = test.get('kind')
    reference = run.results.get('reference')
    if reference is None or 'frequency' not in reference.arrays:
        lacked.append('the run has no resolved references (results/reference), so it has no '
                      'sine specification')
        return None
    if kind not in ('sweep', 'dwell'):
        lacked.append(f'a {kind or "MIMO Sine"} test\'s references are no tone the analysis '
                      'holds, so the run has no sine specification; they stay in the run record')
        return None
    controls = [int(i) for i in (reference.description.get('channels') or {}).get(
        'controls') or []]
    row = {int(i): k for k, i in enumerate(table['channel'])}
    if not controls or any(c not in row for c in controls):
        lacked.append('the references do not name their control channels in the table, so '
                      'the run has no sine specification')
        return None
    units = {a.get('name'): str(a.get('unit') or '') for a in
             reference.description.get('arrays') or []}
    scale, dim, _unit = _unit_scale(units.get('reference', ''))
    if dim != 'acceleration':
        lacked.append(f'the references are in a unit of {dim!r}, not acceleration, so the run '
                      'has no sine specification')
        return None
    frequencies = np.asarray(reference.arrays['frequency'], dtype=np.float64)
    # every array is controls by points; the tone holds points by controls
    target = np.asarray(reference.arrays['reference'], dtype=np.float64).T * scale
    phase = np.deg2rad(np.nan_to_num(np.asarray(reference.arrays['phase'],
                                                dtype=np.float64).T))
    names = {'warning_lower': 'alarm_low', 'warning_upper': 'alarm_high',
             'abort_lower': 'abort_low', 'abort_upper': 'abort_high'}
    limits = {limit: np.asarray(reference.arrays[array], dtype=np.float64).T * scale
              for limit, array in names.items() if array in reference.arrays}
    if kind == 'dwell':
        dwell = test.get('dwell') or {}
        frequency = float(test['freq_hz'])
        seconds = (float(dwell['seconds']) if 'seconds' in dwell
                   else float(dwell.get('cycles', 0)) / frequency)

        def at(values: np.ndarray) -> np.ndarray:
            return np.array([np.interp(frequency, frequencies, values[:, c])
                             for c in range(values.shape[1])])

        tone = SineTone.dwell(SINE_TONE, frequency, at(target), seconds, phase=at(phase),
                              **{k: at(v) for k, v in limits.items()})
    else:
        rate = test.get('rate') or {}
        law = LOG if rate.get('law') == 'log' else LINEAR
        speed = float(rate['oct_per_min'] if law == LOG else rate['hz_per_s'])
        order = np.argsort(frequencies)
        if test.get('direction') == 'down':
            order, speed = order[::-1], -speed
        tone = SineTone(SINE_TONE, 0.0, frequencies[order], target[order],
                        [law] * (len(order) - 1), [speed] * (len(order) - 1),
                        phase=phase[order], **{k: v[order] for k, v in limits.items()})
    dofs = table.dof_strings()
    return SineSweepSpecification(
        [tone], [dofs[row[c]] for c in controls], ordinate_dim='acceleration',
        ordinate_unit='m/s**2',
        comment='the MIMO Sine references as the control service resolved them on the '
                'run\'s band, each control with its own amplitude, phase and bands')


def _sine_levels(result: run_folder.Result, table: Any, units: Mapping[int, str],
                 test: str | None) -> tuple[Any, str]:
    """The inputs' tracked levels as a `SineLevelSet`, or (None, why
    not): the last one-way sweep at the highest level the run reached,
    its lines where the tone moved (a hold and the stop's ramp, where it
    stood still, are left to the arrays)."""
    from ..core.sine import SineLevel, SineLevelSet

    if test not in ('sweep', 'step'):
        return None, (f'a {test or "Sine"} test\'s levels are against time, which no '
                      'analysis class holds')
    channels = [int(i) for i in (result.description.get('channels') or {}).get(
        'responses') or []]
    unknown = [i for i in channels if i not in units]
    if not channels or unknown:
        return None, 'it does not name its channels in the table'
    a = result.arrays
    flat = {name: np.asarray(a[name], dtype=np.float64).reshape(-1)
            for name in ('time', 'frequency', 'level_db', 'pass', 'direction') if name in a}
    if len(flat) < 5 or 'values' not in a or 'phase' not in a:
        return None, 'it does not hold the arrays a sine level is read from'
    # records first, then a channel's points: channels by points, in time order
    values = np.concatenate(list(np.asarray(a['values'], dtype=np.float64)), axis=-1)
    phase = np.concatenate(list(np.asarray(a['phase'], dtype=np.float64)), axis=-1)
    kept = np.isfinite(flat['time']) & np.isfinite(flat['frequency'])
    if test == 'sweep':
        # a sweep's lines are where the tone moved: not a hold, nor the stop's ramp
        kept &= flat['direction'] != 0
    if not kept.any():
        return None, 'it holds no point'
    level = np.where(kept, flat['level_db'], -np.inf)
    top = level.max()
    at_top = kept & (flat['level_db'] == top)
    last = flat['pass'][at_top].max()
    chosen = at_top & (flat['pass'] == last)
    order = np.argsort(flat['frequency'][chosen], kind='stable')
    scale_dims = [_unit_scale(units[i]) for i in channels]
    ordinate = np.array([values[c][chosen][order] * scale_dims[c][0]
                         * np.exp(1j * np.deg2rad(phase[c][chosen][order]))
                         for c in range(len(channels))])
    dofs = table.dof_strings()
    row = {int(i): k for k, i in enumerate(table['channel'])}
    seconds = flat['time'][chosen][order]
    said = f'pass {int(last) + 1} at {top:g} dB'
    level_object = SineLevel(
        abscissa=flat['frequency'][chosen][order], ordinate=ordinate,
        response_dof=[dofs[row[i]] for i in channels],
        ordinate_dim=[d for _s, d, _u in scale_dims],
        ordinate_unit=[u for _s, _d, u in scale_dims],
        comment=[f'{SINE_TONE} at channel {i}: the tracked level, {said}' for i in channels],
        tone=SINE_TONE, onset=float(seconds.min()), seconds=seconds)
    return SineLevelSet([level_object]), ''


# ---- results -----------------------------------------------------------

def record_label(line: Mapping[str, Any], k: int) -> str:
    """The label (`block`) the `k`th record a result kept carries in its
    analysis object: its index in the run folder, as its record line
    gives it."""
    return f'record {line.get("index", k)}'


def full_level_label(lines: Sequence[Mapping[str, Any]] | None) -> str | None:
    """The label of the record a result kept at full level (`FULL_LEVEL`),
    the last when there are several, or None when it kept none: a run
    written before the full-level record was kept, or one that stopped
    before it reached full level."""
    found = [record_label(line, k) for k, line in enumerate(lines or ())
             if isinstance(line, Mapping) and line.get('why') == FULL_LEVEL]
    return found[-1] if found else None


def _abscissa(result: run_folder.Result, lines: int) -> np.ndarray | None:
    from ..units import si_transform

    axis = result.description.get('abscissa') or {}
    unit = str(axis.get('unit') or 'Hz')
    if isinstance(axis.get('array'), str) and axis['array'] in result.arrays:
        values = np.asarray(result.arrays[axis['array']], dtype=np.float64)
        values = values[-1] if values.ndim > 1 else values
    elif 'start' in axis and 'step' in axis:
        values = float(axis['start']) + float(axis['step']) * np.arange(lines)
    else:
        return None
    return values * si_transform(unit)[0] if unit else values


def _analysis_object(result: run_folder.Result, table: Any,
                     units: Mapping[int, str]) -> tuple[Any, str]:
    """The analysis object a result is, or (None, why not)."""
    from ..core.data import Coherence, Frf, MultipleCoherence, Psd
    from ..units import UNKNOWN, si_transform

    channels = result.description.get('channels') or {}
    responses = [int(i) for i in channels.get('responses') or []]
    references = [int(i) for i in channels.get('references') or []] or None
    unknown = [i for i in responses + (references or []) if i not in units]
    if not responses or unknown:
        return None, ('it does not name its response channels in the table'
                      if not responses else f'it names channels {unknown} the table does not')
    values_name = 'values'
    if values_name not in result.arrays:
        return None, 'it holds no array named values'
    described = next((a for a in result.description.get('arrays') or []
                      if a.get('name') == values_name), {})
    values = np.asarray(result.arrays[values_name])
    repeated = result.records is not None
    stack = values if repeated else values[np.newaxis]
    lines = stack.shape[-1]
    abscissa = _abscissa(result, lines)
    if abscissa is None or len(abscissa) != lines:
        return None, 'its abscissa is not stated, or not as long as its values'
    dofs = table.dof_strings()
    row = {int(i): k for k, i in enumerate(table['channel'])}
    scale_dims = {i: _unit_scale(units[i]) for i in units}
    kind = result.kind
    pairs: list[tuple[int, int | None]]
    if kind == 'psd' and stack.ndim == 3:
        pairs = [(i, None) for i in responses]
        flat = stack
    elif kind in ('cpsd', 'frf') or (kind == 'coherence' and stack.ndim == 4):
        refs = references if references is not None else (responses if kind == 'cpsd'
                                                          else None)
        if refs is None:
            return None, 'it does not name its reference channels'
        if stack.shape[1:3] != (len(responses), len(refs)):
            return None, (f'its values are {stack.shape[1:]} and it names '
                          f'{len(responses)} responses by {len(refs)} references')
        pairs = [(i, j) for i in responses for j in refs]
        flat = stack.reshape(stack.shape[0], -1, lines)
    elif kind == 'coherence' and stack.ndim == 3:
        pairs = [(i, None) for i in responses]
        flat = stack
    else:
        return None, f'its values have {values.ndim} axes, which a {kind} result does not'
    if flat.shape[1] != len(pairs):
        return None, (f'its values hold {flat.shape[1]} curves and it names '
                      f'{len(pairs)} channels')
    expected = 1.0
    records, response_dof, reference_dof, dims, ordinate_units, reference_units = (
        [], [], [], [], [], [])
    known = all(scale_dims[i][1] != UNKNOWN for pair in pairs for i in pair if i is not None)
    for c, (i, j) in enumerate(pairs):
        si, di, ui = scale_dims[i]
        sj, dj, uj = scale_dims[j] if j is not None else (si, di, ui)
        if kind in ('psd', 'cpsd'):
            factor = si * sj
            dim = f'{di}**2/frequency' if (i == j or j is None) and di == dj else (
                f'{di}*{dj}/frequency')
            ref_unit = uj if j is not None and ui != uj else None
        elif kind == 'frf':
            factor, dim, ref_unit = si / sj, f'{di}/{dj}', uj
        else:
            factor, dim, ref_unit = 1.0, None, None
        if c == 0:
            expected = factor
        response_dof.append(dofs[row[i]])
        reference_dof.append(dofs[row[j]] if j is not None else None)
        dims.append(dim if known else UNKNOWN)
        ordinate_units.append(ui if known and kind != 'coherence' else None)
        reference_units.append(ref_unit if known else None)
        records.append(flat[:, c] * (factor if known else 1.0))
    if kind != 'coherence' and known:
        declared = str(described.get('unit') or '').replace('^', '**')
        try:
            stated = si_transform(declared)[0] if declared else None
        except Exception:  # noqa: BLE001 - an unreadable unit is reported, not raised
            stated = None
        first_i, first_j = pairs[0]
        if stated is None or not np.isclose(stated, expected, rtol=1e-9):
            return None, (f'its unit {described.get("unit")!r} is not the one channel '
                          f'{first_i}' + (f' against {first_j}' if first_j is not None
                                          else '') + ' gives')
    count = flat.shape[0]
    record_labels = [record_label(r, k) for k, r in enumerate(result.records)
                     ] if repeated else None
    # channel-major: each channel's records together, in record order
    ordinate = np.concatenate([np.asarray(r) for r in records], axis=0)
    expand = (lambda seq: [v for v in seq for _ in range(count)])
    kwargs: dict[str, Any] = {
        'abscissa': abscissa, 'ordinate': ordinate, 'response_dof': expand(response_dof),
        'comment': result.description.get('description', '') or result.name}
    if repeated:
        kwargs['block'] = [label for _ in pairs for label in record_labels]
    if kind == 'coherence':
        if pairs[0][1] is None:
            return MultipleCoherence(**kwargs), ''
        return Coherence(reference_dof=expand(reference_dof), **kwargs), ''
    kwargs.update(ordinate_dim=expand(dims), ordinate_unit=expand(ordinate_units),
                  reference_unit=expand(reference_units))
    if kind == 'frf':
        return Frf(reference_dof=expand(reference_dof), **kwargs), ''
    if pairs[0][1] is None:
        return Psd(**kwargs), ''
    return Psd(reference_dof=expand(reference_dof), **kwargs), ''


def _srs_object(result: run_folder.Result, table: Any,
                units: Mapping[int, str]) -> tuple[Any, str]:
    """An SRS result as the analysis holds it, or (None, why not): a
    result of kind `srs` an `Srs`, a record per pulse where it repeats; a
    result of kind `srs_reference` (a nominal SRS and its tolerance band)
    a `ShockSpecification` with the band as its warning limits and an
    abort band, where the result has one, as its abort limits. In SI, at
    the result's Q and type. A result over several channels (a MIMO Shock
    run's, one row per control) holds each channel's records together,
    in record order, every channel in the unit its arrays state."""
    from ..core.data import ShockSpecification, Srs
    from ..units import UNKNOWN, si_transform

    channels = result.description.get('channels') or {}
    responses = [int(i) for i in channels.get('responses') or []]
    if not responses or any(i not in units for i in responses):
        return None, 'it does not name its response channels in the table'
    spec = result.kind == 'srs_reference'
    name = 'reference' if spec else 'values'
    if name not in result.arrays:
        return None, f'it holds no array named {name}'
    width = len(responses)
    values = np.asarray(result.arrays[name], dtype=np.float64)
    repeated = result.records is not None and not spec
    if values.size % width:
        return None, f'its values do not hold {width} channels'
    stack = (values.reshape(values.shape[0], width, -1) if repeated
             else values.reshape(1, width, -1))
    lines = stack.shape[-1]
    abscissa = _abscissa(result, lines)
    if abscissa is None or len(abscissa) != lines:
        return None, 'its abscissa is not stated, or not as long as its values'
    scales = [_unit_scale(units[i]) for i in responses]
    known = all(dim != UNKNOWN for _s, dim, _u in scales)
    described = next((a for a in result.description.get('arrays') or []
                      if a.get('name') == name), {})
    if known:
        declared = str(described.get('unit') or '').replace('^', '**')
        try:
            stated = si_transform(declared)[0] if declared else None
        except Exception:  # noqa: BLE001 - an unreadable unit is reported, not raised
            stated = None
        for channel, (scale, _d, _u) in zip(responses, scales, strict=True):
            if stated is None or not np.isclose(stated, scale, rtol=1e-9):
                return None, (f'its unit {described.get("unit")!r} is not the one channel '
                              f'{channel} gives')
    factors = [scale if known else 1.0 for scale, _d, _u in scales]
    row = {int(i): k for k, i in enumerate(table['channel'])}
    dofs = [table.dof_strings()[row[i]] for i in responses]
    count = stack.shape[0]
    # channel-major: each channel's records together, in record order
    ordinate = np.concatenate([stack[:, c, :] * factors[c] for c in range(width)], axis=0)
    expand = (lambda seq: [v for v in seq for _ in range(count)])
    kwargs: dict[str, Any] = {
        'abscissa': abscissa, 'ordinate': ordinate, 'response_dof': expand(dofs),
        'ordinate_dim': expand([dim if known else UNKNOWN for _s, dim, _u in scales]),
        'ordinate_unit': expand([unit if known else None for _s, _d, unit in scales]),
        'comment': result.description.get('description', '') or result.name,
        'q': result.description.get('q'),
        'kind': str(result.description.get('srs_kind') or 'maximax')}
    if repeated:
        labels = [(f'pulse {r["pulse"] + 1}' if isinstance(r.get('pulse'), int)
                   else f'record {r.get("index", k)}')
                  for k, r in enumerate(result.records or [])]
        kwargs['block'] = [label for _c in range(width) for label in labels]
    if not spec:
        return Srs(**kwargs), ''
    limits = {}
    for array, limit in (('band_low', 'warning_lower'), ('band_high', 'warning_upper'),
                         ('abort_low', 'abort_lower'), ('abort_high', 'abort_upper')):
        if array in result.arrays:
            given = np.asarray(result.arrays[array], dtype=np.float64).reshape(width, -1)
            limits[limit] = given * np.asarray(factors)[:, np.newaxis]
    return ShockSpecification(**kwargs, **limits), ''


def _sdm_specification(result: run_folder.Result, table: Any,
                       units: Mapping[int, str]) -> tuple[Any, str]:
    """A MIMO Random reference (kind `sdm_reference`) as the analysis
    holds a target, or (None, why not): a `Specification` with a record
    per autospectrum and per cross term above the diagonal, in SI and in
    the file's convention as written, its controlled channels' alarm and
    abort lines (spectral densities) as the warning and abort limits of
    their autospectra; a cross term has no limit (NaN)."""
    from ..core.data import Specification
    from ..units import UNKNOWN

    channels = result.description.get('channels') or {}
    responses = [int(i) for i in channels.get('responses') or []]
    if not responses or any(i not in units for i in responses):
        return None, ('it names degrees of freedom, which are not channels of the table'
                      if channels.get('dofs') else
                      'it does not name its controlled channels in the table')
    values = np.asarray(result.arrays.get('values'))
    n = len(responses)
    if values.ndim != 3 or values.shape[:2] != (n, n):
        return None, f'its values are {values.shape}, not {n} by {n} by lines'
    lines = values.shape[-1]
    abscissa = _abscissa(result, lines)
    if abscissa is None or len(abscissa) != lines:
        return None, 'its abscissa is not stated, or not as long as its values'
    scales = [_unit_scale(units[i]) for i in responses]
    if any(s[1] == UNKNOWN for s in scales):
        return None, 'a controlled channel is in a unit the analysis does not read'
    dofs = table.dof_strings()
    row = {int(i): k for k, i in enumerate(table['channel'])}
    pairs = [(a, b) for a in range(n) for b in range(a, n)]
    ordinate = np.array([values[a, b] * scales[a][0] * scales[b][0] for a, b in pairs])
    limits = {}
    for limit, array in _SDM_LIMITS.items():
        if array not in result.arrays:
            continue
        given = np.asarray(result.arrays[array], dtype=np.float64)
        limits[limit] = np.array([given[a] * scales[a][0] ** 2 if a == b
                                  else np.full(lines, np.nan) for a, b in pairs])
    dims = [(f'{scales[a][1]}**2/frequency' if scales[a][1] == scales[b][1]
             else f'{scales[a][1]}*{scales[b][1]}/frequency') for a, b in pairs]
    spec = Specification(
        abscissa=abscissa, ordinate=ordinate,
        response_dof=[dofs[row[responses[a]]] for a, _b in pairs],
        reference_dof=[dofs[row[responses[b]]] for _a, b in pairs],
        ordinate_dim=dims, ordinate_unit=[scales[a][2] for a, _b in pairs],
        reference_unit=[scales[b][2] if scales[a][2] != scales[b][2] else None
                        for a, b in pairs],
        comment=result.description.get('description', '') or result.name, **limits)
    spec.interpolation = Specification.reading_of(abscissa)
    return spec, ''


def _transient_specification(result: run_folder.Result, table: Any,
                             units: Mapping[int, str]) -> tuple[Any, str]:
    """A required waveform as the analysis holds it, or (None, why not):
    a `TransientSpecification` of its control channels (a TWR run's one,
    a MIMO Shock run's every control, a record each), in SI, against time
    from the start the result states."""
    from ..core.data import TransientSpecification
    from ..units import UNKNOWN

    channels = result.description.get('channels') or {}
    responses = [int(i) for i in channels.get('responses') or []]
    if not responses or any(i not in units for i in responses):
        return None, 'it does not name its response channels in the table'
    if 'reference' not in result.arrays:
        return None, 'it holds no array named reference'
    values = np.asarray(result.arrays['reference'], dtype=np.float64)
    if values.size % len(responses):
        return None, f'its reference does not hold {len(responses)} channels'
    values = values.reshape(len(responses), -1)
    abscissa = _abscissa(result, values.shape[1])
    if abscissa is None or len(abscissa) != values.shape[1]:
        return None, 'its abscissa is not stated, or not as long as its values'
    scales = [_unit_scale(units[i]) for i in responses]
    row = {int(i): k for k, i in enumerate(table['channel'])}
    dofs = table.dof_strings()
    return TransientSpecification(
        abscissa, np.array([v * (scale if dim != UNKNOWN else 1.0)
                            for v, (scale, dim, _u) in zip(values, scales, strict=True)]),
        response_dof=[dofs[row[i]] for i in responses],
        ordinate_dim=[dim for _s, dim, _u in scales],
        ordinate_unit=[unit if dim != UNKNOWN else None for _s, dim, unit in scales],
        comment=result.description.get('description', '') or result.name), ''


# ---- the conversion ----------------------------------------------------

#: the run record's name for a station instrument's samples, before its name
INSTRUMENT_PREFIX = 'instruments/'


def _instrument_arrays(instrument: run_folder.Instrument
                       ) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """A station instrument's samples as run record arrays: `at_unix` (the
    station's clock) and each reading, NaN where a sample gave none, with
    its declaration, `kind` `instrument_stream`, and its faults (each
    `at_unix` and `fault`) in the description."""
    names = [str(r['name']) for r in instrument.description.get('readings') or []
             if isinstance(r, Mapping) and r.get('name')]
    for sample in instrument.samples:
        for n in sample.get('readings') or {}:
            if n not in names:
                names.append(str(n))
    at = np.array([float(s.get('at_unix', np.nan)) for s in instrument.samples])
    arrays: dict[str, np.ndarray] = {'at_unix': at}
    for n in names:
        values = []
        for s in instrument.samples:
            v = (s.get('readings') or {}).get(n)
            values.append(float(v) if isinstance(v, (int, float)) else np.nan)
        arrays[n] = np.array(values)
    faults = [{'at_unix': s.get('at_unix'), 'fault': s['fault']}
              for s in instrument.samples if s.get('fault') is not None]
    description = {**instrument.description, 'name': instrument.name,
                   'kind': 'instrument_stream', 'samples': len(instrument.samples),
                   'faults': faults}
    return description, arrays


def default_output(folder: str | os.PathLike) -> str:
    """Where a run folder's project file goes unless told otherwise:
    `<run name>.hforge` inside the folder.

    Parameters
    ----------
    folder : str or os.PathLike
        The run folder.

    Returns
    -------
    str
        The path.
    """
    folder = os.path.abspath(str(folder))
    return os.path.join(folder, os.path.basename(os.path.normpath(folder)) + native.SUFFIX)


def _unique(name: str, taken: Mapping[str, Any]) -> str:
    if name not in taken:
        return name
    # numbered as a project numbers a clash (`Project.add`)
    k = 2
    while f'{name} ({k})' in taken:
        k += 1
    return f'{name} ({k})'


def convert(path: str | os.PathLike, output: str | os.PathLike | None = None,
            progress: Callable[[int, int], None] | None = None) -> Conversion:
    """Convert a run folder into a project file.

    Parameters
    ----------
    path : str or os.PathLike
        The run folder, or its `run.json`.
    output : str or os.PathLike, optional
        The file to write; when omitted, `default_output`, or one
        numbered beside it where that is there (`free_output`). `.hforge`
        is added when it is not there. A file that is there is written
        over only where a conversion wrote it and nobody saved it since.
    progress : callable, optional
        Called as ``progress(frames copied, frames in every stream)``.

    Returns
    -------
    Conversion
        The file written, its objects, and what the run lacked.

    Raises
    ------
    RunFolderError
        For a folder `run_folder.read` refuses, or a stream naming a
        channel the table does not hold, and `NoRoomError` for a disk
        the file would leave less than `KEEP_FREE_BYTES` on, or an
        `output` that holds anything else. Nothing is written then.
    """
    folder = run_folder.folder_of(path)
    # taken before the folder is read: what the run writes meanwhile is more than this
    state = run_folder.state(folder) if folder is not None else ''
    run = run_folder.read(path)
    target = native.hforge_path(output if output is not None else free_output(run.path))
    if os.path.lexists(target) and may_hold_work(target):
        raise run_folder.RunFolderError(
            f'{target} is not a file a run was converted to, or was saved since, and is not '
            'written over. Convert the run to another file')
    built = _built(run, progress)
    _check_room(run.path, target, sum(map(_bytes_of, built.histories.values())))
    native.save_test(target, **_saved(run, built.objects), converted_from=state)
    return Conversion(target, list(built.objects), built.lacked)


def may_hold_work(path: str) -> bool:
    """Whether a project file in a run folder may hold work a person saved: any but one that says
    it is as it was converted. An earlier build's conversion does not say, nor does a damaged file."""
    try:
        return native.run_file_says(path)[0] is None
    except (OSError, ValueError, KeyError):
        return True


@dataclass
class _Built:
    """What a run folder holds as a project: its objects; its time histories by name, which say
    only their `samples` where they were not asked for, each with the bytes it takes on the disk of
    which stream; and what the run lacked."""

    objects: dict[str, Any]
    histories: dict[str, dict[str, int]]
    lacked: list[str]


def _saved(run: run_folder.RunFolder, objects: Mapping[str, Any]) -> dict[str, Any]:
    """What `native.save_test_into` takes for a run's objects."""
    return {'name': str(run.manifest.get('title') or '') or run.name, 'objects': objects,
            'project_type': PROJECT_TYPES.get(run.test),
            'object_groups': [{'members': list(objects), 'role': None, 'name': run.name}]}


def _check_room(folder: str, target: str, histories: int) -> None:
    """Refuse a conversion the disk has no room for, before anything is written: its time
    histories and, at most, what the folder's other files take."""
    where = os.path.dirname(os.path.abspath(target))
    try:
        free = shutil.disk_usage(where).free
    except OSError:
        return                                  # the write says what is wrong with the place
    needed = histories + 2**20
    for held, _folders, files in os.walk(folder):
        if os.path.basename(held) in ('streams', 'backups') or f'{os.sep}streams{os.sep}' in held:
            continue
        needed += sum(os.path.getsize(os.path.join(held, name)) for name in files
                      if not name.endswith((native.SUFFIX, '.partial')))
    if free - needed < KEEP_FREE_BYTES:
        raise NoRoomError(
            f'the project file of {os.path.basename(folder)} needs {bytes_said(needed)}, and '
            f'{where} has {bytes_said(free)} free, of which {bytes_said(KEEP_FREE_BYTES)} is '
            'kept for the next run. Nothing was written. Free some space on that disk and try '
            'again')


class HistoryOf(NamedTuple):
    """What tells a time history of a run with no sample read: how many samples it has, the
    streams it is of, and the DOF and quantity of each record (none for a Modal Test's frames)."""

    samples: int
    streams: tuple[str, ...]
    records: tuple[tuple[str, str], ...]


def without_histories(path: str | os.PathLike
                      ) -> tuple[Any, list[dict[str, Any]], dict[str, HistoryOf]]:
    """A run folder as the project it converts to, but for its time
    histories, which stay in the folder. Nothing is written.

    Parameters
    ----------
    path : str or os.PathLike
        The run folder, or its `run.json`.

    Returns
    -------
    tuple of (Project, list of dict, dict of str to HistoryOf)
        The project, as it would be read from the converted file; the
        streams that were left: each its `name`, how many `channels`, its
        `frames`, its `rate_hz`, its `seconds`, and `bytes`, what bringing
        it in writes; and each history by its name in the converted file.

    Raises
    ------
    RunFolderError
        For a folder `convert` refuses.
    """
    import h5py

    run = run_folder.read(path)
    built = _built(run, None, histories=False)
    objects = {name: obj for name, obj in built.objects.items() if name not in built.histories}
    # a file in memory, so what is read is what the converted file would give
    # of a name of its own, since HDF5 opens no second file of one name at a time
    with h5py.File(f'run-{uuid.uuid4().hex}', 'w', driver='core', backing_store=False) as f:
        native.save_test_into(f, **_saved(run, objects))
        project = native.load_from(f, path=run.path)
    sizes = {name: sum(held.get(name, 0) for held in built.histories.values())
             for name in run.streams}
    return project, [
        {'name': stream.name, 'channels': len(stream.channels), 'frames': stream.frames,
         'rate_hz': stream.rate, 'seconds': stream.frames / stream.rate, 'bytes': sizes[name]}
        for name, stream in run.streams.items() if sizes[name]], {
            name: HistoryOf(built.objects[name].samples, tuple(held), () if header is None else tuple(
                zip(map(str, header.response_dof), map(str, header.ordinate_dim), strict=True)))
            for name, held in built.histories.items()
            for header in (getattr(built.objects[name], 'header', None),)}


def _bytes_of(held: Mapping[str, int]) -> int:
    return sum(held.values())


def _built(run: run_folder.RunFolder, progress: Callable[[int, int], None] | None,
           histories: bool = True) -> _Built:
    """The objects of a run. Without `histories` no sample of a stream is read."""
    from ..core.run_record import RunRecord

    lacked = list(run.missing)
    sizes: list[dict[str, int]] = []
    table = channel_table_from_rows(run.rows)
    objects: dict[str, Any] = {'Channel Table': table}
    modal = run.test == modal_run.WIRE['test']
    if modal:
        # a Modal Test's force gauges are input rows its setup names as references
        rows = {int(i): k for k, i in enumerate(table['channel'])}
        for index in modal_run.reference_rows(run):
            if index in rows:
                table.set_cell('role', rows[index], 'reference')
    if not modal:
        measured = _histories(run, table, lacked, progress, sizes)
    else:
        measured = modal_run.frames(run, table, lacked, sizes)
        if histories:                           # the sizes said the same of what it lacks
            measured = modal_run.frames(run, table, [])
    named = {}
    for (name, history), size in zip(measured, sizes, strict=True):
        name = _unique(name, objects)
        named[name], objects[name] = size, history
    units = {int(row['index']): str(row.get('units', '') or '') for row in run.rows}
    handled: set[str] = set()
    unmapped: dict[str, dict[str, np.ndarray]] = {}
    if modal:
        spec = None
        held_objects, handled, unmapped = modal_run.results(run, table, lacked)
        for name, held in held_objects:
            objects[_unique(name, objects)] = held
    elif run.test == 'sine':
        spec = _sine_specification(run, table, lacked)
    elif run.test == 'mimo_sine':
        spec = _mimo_sine_specification(run, table, lacked)
    elif run.test in ('mimo_random', 'mimo_mixed'):
        # a MIMO Mixed Mode run's floor was controlled to MIMO Random's reference
        # form; its tones and bands, its spectra and its law calls stay as arrays
        spec = None
        reference = run.results.get('reference')
        if reference is None:
            lacked.append('the run has no reference (results/reference), so it has no '
                          'specification')
        elif reference.kind == 'sdm_reference':
            spec, why = _sdm_specification(reference, table, units)
            if spec is None:
                lacked.append(f'the reference is kept as arrays in the run record: {why}')
    else:
        spec = _specification(run, table, lacked)
    tones = (_mixed_parts(run, table, spec, lacked)
             if run.test == 'mixed' and spec is not None else None)
    if spec is not None:
        objects[_unique('Specification', objects)] = spec
    if tones is not None:
        objects[_unique('Tones', objects)] = tones
    descriptions: dict[str, dict[str, Any]] = {}
    for name, result in run.results.items():
        descriptions[name] = dict(result.description)
        if result.records is not None:
            descriptions[name]['records'] = result.records
        if name in handled:
            continue
        why = f'its kind {result.kind!r} has no analysis class'
        held = None
        if result.kind == 'sine_levels':
            test = ((run.setup.get('resolved') or {}).get('test') or {}).get('kind')
            # a MIMO Sine stepped sine is a step test against frequency
            test = 'step' if (run.test, test) == ('mimo_sine', 'stepped') else test
            held, why = _sine_levels(result, table, units, test)
            if held is not None:
                for level in held:
                    level.source = run.source
                # the set holds one pass; every point of every pass stays as arrays
                objects[_unique('Sine Levels', objects)] = held
                unmapped[name] = dict(result.arrays)
                continue
            unmapped[name] = dict(result.arrays)
            continue
        if result.kind == 'transient_reference':
            held, why = _transient_specification(result, table, units)
            if held is not None:
                # a target, not a measurement: it carries no source label
                objects[_unique('Specification', objects)] = held
                extra = {k: v for k, v in result.arrays.items()
                         if k not in ('reference', 'time')}
                if extra:
                    unmapped[name] = extra
                continue
            lacked.append(f'the result {name!r} is kept as arrays in the run record: {why}')
            unmapped[name] = dict(result.arrays)
            continue
        if result.kind == 'sdm_reference':
            # the run's own reference is the Specification above; another
            # (the reference after controls were excluded) is one of its own
            if name == 'reference' and spec is not None:
                extra = {k: v for k, v in result.arrays.items()
                         if k not in ('values', *_HELD_ARRAYS['sdm_reference'])}
                if extra:
                    unmapped[name] = extra
                continue
            if name == 'reference':
                unmapped[name] = dict(result.arrays)
                continue
            held, why = _sdm_specification(result, table, units)
        elif result.kind in ('srs', 'srs_reference'):
            held, why = _srs_object(result, table, units)
        elif result.kind in ANALYSIS_KINDS:
            held, why = _analysis_object(result, table, units)
        if held is None:
            if result.kind in ANALYSIS_KINDS:
                lacked.append(f'the result {name!r} is kept as arrays in the run record: {why}')
            unmapped[name] = dict(result.arrays)
            continue
        if result.kind != 'sdm_reference':
            # a reference is what the run was asked for, not a measurement
            held.source = run.source
        objects[_unique(name, objects)] = held
        abscissa = (result.description.get('abscissa') or {}).get('array')
        kept = ('values', abscissa, *_HELD_ARRAYS.get(result.kind, ()))
        extra = {k: v for k, v in result.arrays.items() if k not in kept}
        if extra:
            unmapped[name] = extra
    for name, instrument in run.instruments.items():
        key = f'{INSTRUMENT_PREFIX}{name}'
        descriptions[key], unmapped[key] = _instrument_arrays(instrument)
    record = RunRecord(run.manifest, run.table, run.setup, log=run.log, end=run.end,
                       law=run.law, law_file=run.law_file,
                       streams={name: s.description for name, s in run.streams.items()},
                       results=descriptions, arrays=unmapped, missing=lacked)
    objects[_unique('Run Record', objects)] = record
    return _Built(objects, named, lacked)


def current(folder: str, recorded: bool = False) -> str | None:
    """The project file beside a run that its folder opens as, None where none holds all the run
    wrote.

    A file a person saved, or an earlier build converted, comes first, the last saved of more: it
    does not say which state of the folder it is of, so it is taken where it holds the run, as ended
    as the folder says it is, and is no older than what the run last wrote. Else it is the newest
    conversion of the folder as it is, which says so. For what the run itself `recorded` it is
    only that one, since what a person changed in a file cannot be told."""
    state, conversion = '', None
    saved: list[str] = []
    manifest = run_folder.manifest_of(folder)
    uid, ended = str(manifest.get('run_uid') or ''), bool(manifest.get('complete'))
    for path in run_folder.project_files(folder):
        try:
            mark, runs = native.run_file_says(path)
        except (OSError, ValueError, KeyError):
            continue                            # a damaged file holds nothing of the run
        if mark is not None:
            state = state or run_folder.state(folder)
            if mark == state:
                conversion = conversion or path
        elif not recorded and (runs.get(uid) is ended or not runs) and \
                run_folder.last_written(folder) <= os.path.getmtime(path):
            saved.append(path)
    return max(saved, key=os.path.getmtime) if saved else conversion


def converted(path: str | os.PathLike,
              progress: Callable[[int, int], None] | None = None,
              notes: list[str] | None = None) -> str:
    """The project file a run folder opens as, converted now only when
    no file beside it holds what the run wrote (`current`). One a person
    saved comes before one that is as it was converted.

    A file that is there is never written over: a person may have saved it
    since, and other projects may hold its histories by reference. A run
    that has more than it is converted to a file numbered beside it, and
    a note says so. A note names any other file of the run that may hold
    saved work, each time.

    Parameters
    ----------
    path : str or os.PathLike
        The run folder, or its `run.json`.
    progress : callable, optional
        Called as ``progress(blocks written, blocks in all)`` while the
        run is converted; not called when the file is already there.
    notes : list of str, optional
        Where the notes go for a caller that says them; warnings when omitted.

    Returns
    -------
    str
        The project file (`run_folder.project_files`).

    Raises
    ------
    RunFolderError
        For a folder `run_folder.read` refuses, and `NoRoomError` for a
        disk with no room for the file.
    """
    folder = run_folder.folder_of(path)
    if folder is None:
        raise run_folder.RunFolderError(f'{path} is not a run folder')
    say = _say if notes is None else notes.append
    before = run_folder.project_files(folder)
    file = current(folder)
    others = [each for each in before if each != file and may_hold_work(each)]
    if file is None:
        file = convert(folder, None, progress).path
        if before:
            say(_not_whole(others or before[:1], file) + (
                f'. {_it(others).capitalize()} may also hold saved work, which is not in what was '
                f'opened. Open {_it(others, "that file", "those files")} to see it' if others else ''))
        return file
    if others:
        say(f'{_names(others)} in the same run folder may hold saved work, which is not in what '
            f'was opened ({os.path.basename(file)}). Open {_it(others, "that file", "those files")} to see it')
    if not run_folder.manifest_of(folder).get('complete') and may_hold_work(file) and (
            whole := current(folder, recorded=True)) is not None:
        # by its time alone, a file saved from an earlier conversion is no older than the run
        say(f'The run did not end cleanly, and {os.path.basename(file)}, which was opened, may hold '
            f'less of it than {os.path.basename(whole)}, which has all it recorded')
    return file


def converted_as_recorded(folder: str, progress: Callable[[int, int], None] | None = None) -> str:
    """The project file with what a run recorded, and nothing a person did to it: one that is as it
    was converted, or a new one beside those that are not, which a note names."""
    if (file := current(folder, recorded=True)) is not None:
        return file
    before = run_folder.project_files(folder)
    file = convert(folder, None, progress).path
    if saved := [each for each in before if may_hold_work(each)]:
        _say(f'{_names(saved)} may hold saved work, and {_it(saved, "is", "are")} kept as '
             f'{_it(saved, "it is", "they are")}: what the run recorded is in '
             f'{os.path.basename(file)}')
    elif before:
        _say(_not_whole(before[:1], file))
    return file


def _names(paths: Sequence[str]) -> str:
    """Files by name in a sentence, in the order they were made."""
    names = [os.path.basename(path) for path in reversed(paths)]
    return ' and '.join(filter(None, (', '.join(names[:-1]), names[-1])))


def _it(files: Sequence[str], one: str = 'it', more: str = 'they') -> str:
    return one if len(files) == 1 else more


def _not_whole(files: Sequence[str], whole: str) -> str:
    return (f'{_names(files)} {_it(files, "does", "do")} not hold all the run holds now, and '
            f'{_it(files, "is", "are")} kept as {_it(files, "it is", "they are")}: what the run '
            f'holds now is in {os.path.basename(whole)}')


def _say(note: str) -> None:
    warnings.warn(note, ImportNote, stacklevel=4)


def free_output(folder: str | os.PathLike) -> str:
    """Where a run folder is converted to now: `default_output`, numbered
    where a file is there."""
    first = default_output(folder)
    stem, path, k = first[:-len(native.SUFFIX)], first, 1
    while os.path.lexists(path):
        k += 1
        path = f'{stem} ({k}){native.SUFFIX}'
    return path
