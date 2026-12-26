"""A run's raw data as a recipe reads it: read-only, through the run-folder reader, with the
references a verdict's evidence names.

Nothing here writes: the folder is read with `hertzforge.io.run_folder.read`, which opens every
file for reading, and the samples come from the stream files the same way. A stream file's
SHA-256 is part of the evidence, so a verdict says exactly which bytes it judged.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from hertzforge.io import run_folder

#: the stream kinds a recipe reads inputs from
INPUT_KINDS = ('inputs', 'recording')
#: the roles of a table row that is a measured input, not a drive
INPUT_ROLES = ('control', 'monitor', 'response', 'reference', 'input')


class RunDataError(ValueError):
    """A run folder a recipe cannot read, with the reason."""


@dataclass
class Channel:
    """One measured input of the run: its table row and its column in the samples."""
    index: int
    column: int
    label: str
    role: str
    unit: str
    direction: str | None
    node: str | None
    range_max: float | None


@dataclass
class RunData:
    """The run folder as read, the stream a recipe measures and its samples."""
    folder: str
    run: run_folder.RunFolder
    stream: str
    rate: float
    first_frame: int
    samples: np.ndarray
    channels: list[Channel]
    sha256: str

    def channel(self, index: int) -> Channel | None:
        """The channel with this table index, None when the run has none."""
        return next((c for c in self.channels if c.index == index), None)

    def reference(self) -> dict[str, Any]:
        """What the evidence names as the data judged."""
        return {'run_folder': self.folder, 'run_uid': self.run.manifest.get('run_uid'),
                'source': self.run.source, 'test': self.run.test, 'stream': self.stream,
                'frames': [self.first_frame, self.first_frame + int(self.samples.shape[0])],
                'fs_hz': self.rate, 'stream_sha256': self.sha256}

    def level_db(self) -> float | None:
        """The run's last level, in dB of full level, as its log says it (a `level` entry's
        `data.level_db`); None when the log says none."""
        level = None
        for entry in self.run.log:
            data = entry.get('data') if isinstance(entry, dict) else None
            if entry.get('kind') == 'level' and isinstance(data, dict) and isinstance(
                    data.get('level_db'), (int, float)) and not isinstance(
                    data.get('level_db'), bool):
                level = float(data['level_db'])
        return level


@dataclass
class ProjectData:
    """A project a recipe judges: a saved file, opened and never saved, or the project open on
    the connection that asked."""
    file: str | None
    project: Any
    sha256: str

    def reference(self) -> dict[str, Any]:
        """What the evidence names as the data judged."""
        return {'project_file': self.file, 'project_sha256': self.sha256,
                'objects': len(self.project)}


def read_project(path: str | None, held: Any = None) -> ProjectData:
    """The project file at `path`, held for an agent as when it opens it, or with none the project `held`, whose SHA-256 is then of its
    objects' names and contents."""
    from hertzforge.core.canonical import digest
    from hertzforge.core.environment import content_hash
    from hertzforge.service import bring_in

    if not path:
        if held is None:
            raise RunDataError('name a saved project, or open one first')
        return ProjectData(None, held, digest({name: content_hash(obj)
                                               for name, obj in held.items()}))
    if not path.lower().endswith('.hforge'):
        raise RunDataError(f'{os.path.basename(path)} is not a project file (.hforge)')
    if not os.path.isfile(path):
        raise RunDataError(f'no project file at {path}')
    sha256 = file_sha256(path)
    try:
        return ProjectData(os.path.abspath(path), bring_in.opened(path), sha256)
    except (ValueError, KeyError, OSError) as error:
        raise RunDataError(f'{os.path.basename(path)} does not open: {error}') from error


def file_sha256(path: str) -> str:
    """The SHA-256 of a file's bytes, read in blocks."""
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _extra(row: dict[str, Any], key: str) -> str | None:
    """An analysis column of a table row: a member of the row itself, as the control service
    writes `direction` and `node`, else the same name under the row's `extra`."""
    value = row.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'{value:g}'
    if isinstance(value, str) and value.strip():
        return value
    extra = row.get('extra')
    value = extra.get(key) if isinstance(extra, dict) else None
    return str(value) if isinstance(value, str) and value.strip() else None


def read(folder: str, *, max_seconds: float = 120.0, stream: str | None = None) -> RunData:
    """The run folder `folder`, its input stream (`stream`, or the first stream of an input
    kind) and at most `max_seconds` of its samples from the start. RunDataError for a folder
    that is not a run, or a run with no input stream."""
    if not isinstance(folder, str) or not folder:
        raise RunDataError('a run folder is named by its path')
    try:
        run = run_folder.read(folder)
    except (run_folder.RunFolderError, OSError) as error:
        raise RunDataError(str(error)) from None
    candidates = [s for s in run.streams.values() if s.kind in INPUT_KINDS]
    if stream is not None:
        chosen = run.streams.get(stream)
        if chosen is None:
            raise RunDataError(f'{run.path}: the run has no stream {stream!r}')
    elif candidates:
        chosen = candidates[0]
    else:
        raise RunDataError(f'{run.path}: the run has no input stream to measure')
    frames = min(chosen.frames, int(max_seconds * chosen.rate)) if max_seconds > 0 else 0
    if frames <= 0:
        raise RunDataError(f'{run.path}: the stream {chosen.name} holds no samples')
    parts = []
    for _first, block in chosen.blocks(1 << 16):
        parts.append(block)
        if sum(p.shape[0] for p in parts) >= frames:
            break
    samples = np.concatenate(parts)[:frames].astype(np.float64)
    rows = {int(r['index']): r for r in run.rows if isinstance(r, dict) and 'index' in r}
    channels = []
    for column, index in enumerate(chosen.channels):
        row = rows.get(int(index), {})
        if row.get('enabled') is False:
            continue
        role = str(row.get('role') or '')
        if role and role not in INPUT_ROLES:
            continue
        range_max = row.get('range_max')
        channels.append(Channel(
            index=int(index), column=column, label=str(row.get('description') or f'ch{index}'),
            role=role, unit=chosen.units[column] if column < len(chosen.units) else '',
            direction=_extra(row, 'direction'), node=_extra(row, 'node'),
            range_max=float(range_max) if isinstance(range_max, (int, float))
            and not isinstance(range_max, bool) else None))
    description = chosen.description if isinstance(chosen.description, dict) else {}
    first = description.get('first_station_frame')
    return RunData(folder=os.path.abspath(run.path), run=run, stream=chosen.name,
                   rate=float(chosen.rate), first_frame=int(first) if isinstance(first, int)
                   else 0, samples=samples, channels=channels,
                   sha256=file_sha256(chosen.path))
