"""What a source is when it joins an event: the names of its channels beside those the project has,
the unit of its values, and whether it is a file the project already has; and several files
imported at once, each object named for its file."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np

from hertzforge.core.data import DataArray, TimeHistory, channel_quantities
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import UNIT_NOT_STATED as NOT_STATED
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.person_name import named
from hertzforge.core.progress import Cancelled
from hertzforge.core.wording import count_of
from hertzforge.io import apart
from hertzforge.units import UNKNOWN, dimension_of, normalize_unit

from ..core.as_it_was import as_it_was
from . import acting, bring_in
from . import views as v
from .descriptors import Operation, Param, Resolved
from .ops_environment import ENVIRONMENT, EVENT, SOURCE, _edited
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

SAME = 'project.same_channels'


def alike(name: str) -> str:
    """What two spellings of one channel have in common: case, spaces, underscores, hyphens and
    the polarity it ends in are left out."""
    return re.sub(r'[\s_\-]+', '', str(name).strip().rstrip('+-')).casefold()


def _channels(obj: Any) -> dict[str, set[str]]:
    """The channels of an object by name, each with the quantities it measures."""
    out: dict[str, set[str]] = {}
    if isinstance(obj, DataArray):
        for k, dof in enumerate(obj.response_dof):
            if str(dof):
                out.setdefault(str(dof), set()).add(channel_quantities(obj.known_dim(k))[0])
    return out


def proposed(project: Any, name: str, others: Iterable[str]) -> list[tuple[str, str, str]]:
    """(this object's name for a channel, the other's, the other) of each channel two objects
    may have under two spellings. One the others spell alike already is not proposed."""
    theirs: dict[str, dict[str, str]] = {}
    for other in others:
        if other != name and other in project:
            for dof in _channels(project[other]):
                theirs.setdefault(alike(dof), {}).setdefault(dof, other)
    return [(dof, spelled, of) for dof in _channels(project.get(name))
            if dof not in theirs.get(alike(dof), {})
            for spelled, of in list(theirs.get(alike(dof), {}).items())[:1]]


def of_event(project: Any, environment: str, event: str) -> list[list[str]]:
    """The proposals of every source of an event against those listed before it, a row each."""
    listed = [each['object'] for each in project[environment].event(event)['sources']]
    return [[name, *row] for k, name in enumerate(listed)
            for row in proposed(project, name, listed[:k])]


COLUMNS = ('Source', 'Its name', 'The project\'s name', 'As in')
TITLE = 'Channels that may be the same'


def same_table(rows: list[list[str]]) -> list[dict]:
    """The table of channels that may be one under two spellings, where there are any."""
    return [v.table(TITLE, COLUMNS, rows)] if rows else []


def said_of_spellings(project: Any, names: list[str]) -> str:
    """The sentence a refusal of several channels ends with where two of them may be one."""
    rows = [(name, *row) for k, name in enumerate(names) for row in proposed(project, name,
                                                                             names[:k])]
    if not rows:
        return ''
    said = '; '.join(f'{mine} of {name} and {theirs} of {of}' for name, mine, theirs, of in rows)
    return (f'. These may be one channel under two spellings: {said}. If they are, say so with '
            'Same Channels')


def no_unit(obj: Any) -> list[int]:
    """The records, from 0, whose values are in no stated unit."""
    return ([k for k, dim in enumerate(obj.ordinate_dim) if dim == UNKNOWN]
            if isinstance(obj, DataArray) else [])


def unit_given(project: Any, name: str, typed: str) -> dict[str, Any]:
    """State the unit of an object's values as it becomes a source: what the environment is to
    hold of it. Refused where the object states none and nothing was typed, or states one."""
    typed, silent = typed.strip(), no_unit(project[name])
    if not silent:
        if typed:
            raise refused(f'{name} states its unit already; leave Unit of its values blank')
        return {}
    if not typed:
        of = f'{len(silent)} of its {count_of(project[name].num_records, "record")}' \
            if len(silent) < project[name].num_records else 'its values'
        raise bad_request(f'{name} states no unit for {of}: type it under Unit of its '
                          f'values, such as g or g^2/Hz, or "{NOT_STATED}" if nobody knows it, '
                          'and nothing made from it is issued until it is', of_param('data_unit'))
    if typed.casefold() == NOT_STATED:
        return {'data_unit': NOT_STATED}
    held = project[name]
    # '50 g' of a record that holds shares of full scale: its 1 is 50 g
    read = bring_in.number_and_unit(typed)
    if read is None:
        raise bad_request(f'{typed!r} is no unit and no full scale: a full scale of 0 leaves '
                          'nothing of the record', of_param('data_unit'))
    if read[0] != 1.0:
        if not isinstance(held, TimeHistory):
            raise refused(f'{name} is no time history: its unit is typed with no number before it',
                          detail=of_param('data_unit'))
        normal = normalize_unit(read[1])
        if not read[1] or dimension_of(normal) is None:
            raise bad_request(f'{typed!r} is not a full scale and its unit: type it such as 50 g',
                              of_param('data_unit'))
        with core_refusals():
            project[name] = held.rescale(read[0], silent)
        project.journal.append(f'project[{name!r}] = project[{name!r}].rescale({read[0]!r}, '
                               f'{silent!r})')
        held, typed = project[name], read[1]
    # a density is declared by its channels' unit: g for g^2/Hz
    density = re.fullmatch(r'\(?(.+?)\)?(?:\^2|\*\*2|\u00b2)\s*/\s*Hz', typed, re.IGNORECASE)
    if density and type(held).__name__ == 'Psd':
        typed = density[1].strip()
    units = {k: normalize_unit(typed) for k in silent}
    if held.reference_dof is not None:
        raise refused(f'{name} is between two channels and takes a unit for each; state them '
                      'under Units first')
    _edited(project, name, 'define_units', units)
    return {'data_unit': typed}


def questioned(project: Any, name: str, kind: str) -> list[dict]:
    """What is worth a second look at a source as it is added: a unit that is of no motion, and
    the same content under another name."""
    obj, said = project[name], []
    if isinstance(obj, DataArray) and kind in ('random', 'random_and_tones', 'shock', 'sine'):
        odd = sorted({str(obj.ordinate_unit[k]) for k in range(obj.num_records)
                      if obj.ordinate_dim[k] != UNKNOWN and channel_quantities(obj.known_dim(k))[0]
                      not in ('acceleration', 'velocity', 'displacement', 'force')})
        if odd:
            said.append(f'{name} is in {", ".join(odd)}, which is no motion or force. If it is '
                        'from an accelerometer, its unit is wrong')
    twin = twin_of(project, name)
    if twin:
        said.append(f'{name} holds exactly what {twin} holds: it may be one file imported twice')
    return [v.reading('Look at this', [v.row('Question', each, None, 'warn')
                                       for each in said])] if said else []


def twin_of(project: Any, name: str) -> str:
    """Another object of the project with the same content, by name; '' for none. Data with the
    same samples on the same channels is the same, whatever a reader wrote beside it of the file
    it came in."""
    obj = project[name]
    # what a step of a derivation made of it, unchanged, was brought in by nobody
    made = {each['name'] for record in project.values() if isinstance(record, DerivationRecord)
            for step in record.steps for each in step['produced']}
    if isinstance(obj, DataArray):
        return next((other for other, held in project.items() if other != name
                     and other not in made and type(held) is type(obj) and _same_samples(held, obj)), '')
    digest = content_hash(obj)
    return next((other for other, held in project.items() if other != name
                 and other not in made and type(held) is type(obj)
                 and getattr(held, 'num_records', 0) == getattr(obj, 'num_records', 0)
                 and content_hash(held) == digest), '')


def _same_samples(one: Any, other: Any) -> bool:
    return (one.ordinate.shape == other.ordinate.shape
            and list(map(str, one.response_dof)) == list(map(str, other.response_dof))
            and list(one.ordinate_dim) == list(other.ordinate_dim)
            and list(one.ordinate_unit) == list(other.ordinate_unit)
            and np.array_equal(one.abscissa, other.abscissa)
            and np.array_equal(one.ordinate, other.ordinate, equal_nan=True))


def _pairs(typed: str) -> list[tuple[str, str]]:
    out = []
    for line in filter(None, map(str.strip, typed.splitlines())):
        mine, mark, theirs = (part.strip() for part in line.partition('='))
        if not mark or not mine or not theirs:
            raise bad_request(f'{line!r} is not a pair: type this source\'s name = the project\'s '
                              'name, a pair to a line', of_param('pairs'))
        out.append((mine, theirs))
    return out


def same_channels(project: Any, params: Resolved) -> list[dict]:
    """`project.same_channels`: a person says which channels of a source are the project's under
    another spelling. The source and what was made from it take the project's names."""
    agent = acting.agent()
    if agent is not None:
        raise refused('that two names are one channel is a person\'s to say; agent '
                      f'"{agent}" may not', 'person_only')
    life, name = params['environment'], params['source']
    with core_refusals():
        by = named(params['by'], 'say who confirms them under Your name')
    held: Environment = project[life]
    with core_refusals():
        listed = held.event(params['event'])['sources']
    if name not in [each['object'] for each in listed]:
        raise refused(f'{name} is not a source of {params["event"]}', detail=of_param('source'))
    pairs = _pairs(params['pairs'])
    if not pairs:
        raise bad_request('type a pair to a line, this source\'s name = the project\'s name',
                          of_param('pairs'))
    known = {dof for each in listed if each['object'] != name
             for dof in _channels(project.get(each['object']))}
    for _mine, theirs in pairs:
        if theirs not in known:
            raise refused(f'no other source of {params["event"]} has a channel {theirs}; they '
                          f'have {", ".join(sorted(known)) or "none"}', detail=of_param('pairs', 'source'))
    with core_refusals():
        changed = project.rename_dofs(name, [(mine, theirs, None) for mine, theirs in pairs])
    _edited(project, life, 'channels_named', params['event'], name, dict(pairs),
            content_hash(project[name]), by)
    turned = [f'{mine} = {theirs}' for mine, theirs in pairs
              if mine[-1:] in '+-' and theirs[-1:] in '+-' and mine[-1] != theirs[-1]]
    return [v.reading('Channels named alike', [
        *(v.row(mine, theirs, None, 'info') for mine, theirs in pairs),
        v.row('Said by', by, None, 'info'), v.row('Changed', ', '.join(changed), None, 'info'),
        *([v.row('Polarity', f'{", ".join(turned)}: the names differ in polarity. The values '
                 'were not turned over', None, 'warn')] if turned else [])]),
        *same_table(of_event(project, life, params['event']))]


# ---- several files at once ------------------------------------------------------------------


def _files(typed: str) -> tuple[list[str], list[str]]:
    """The files a list of paths names, a folder standing for the files in it that can be read,
    and those of a folder left out."""
    from hertzforge.io import _takes, importers

    out, left = [], []
    for line in filter(None, (each.strip().strip('"\'') for each in typed.splitlines())):
        path = os.path.expanduser(line)
        if os.path.isdir(path):
            inside = sorted((each for each in os.listdir(path) if not each.startswith('.')
                             and os.path.isfile(os.path.join(path, each))),
                            key=lambda each: [int(part) if part.isdigit() else part.casefold()
                                              for part in re.split(r'(\d+)', each)])
            for each in inside:
                at = os.path.join(path, each)
                known = (each.lower().endswith(('.hforge', '.vdyn'))
                         or any(_takes(one, at) for one in importers())
                         # not known to be of no kind: its import says why it is not read
                         or apart.unfinished(at) is not None)
                (out if known else left).append(at)
        elif os.path.isfile(path):
            out.append(path)
        else:
            raise refused(f'there is no file or folder at {line}')
    if not out:
        raise refused('type the path of a file or a folder, one to a line' if not left else
                      'the folder has no file Hertzforge reads', detail=of_param('paths'))
    return list(dict.fromkeys(out)), left


@apart.one_try()
def import_files(project: Any, params: Mapping[str, Any]) -> list[dict]:
    """`project.import_files`: each file imported, and what it holds named for the file."""
    from hertzforge.io import wav

    from .projects import _unread, again_notes, first_to_look_at

    paths, left = _files(params['paths'])
    rows, notes, scales, bad = [], [], [], []
    for path in paths:
        name, read, put_back = os.path.basename(path), [], as_it_was(project)
        try:
            scale = params['full_scale'].strip() if wav.sniff(path) else ''
            options = bring_in.options_for(path, scale)
            added = bring_in.into(project, path, read, named_for_file='each', **options)
        except (Cancelled, MemoryError):
            raise
        except Exception as error:  # whatever a damaged file raises, in words
            put_back()
            error = error if isinstance(error, ProtocolError) else _unread(error, path)
            if (error.detail or {}).get('param') == 'full_scale':
                raise error from None
            said = error.message.removeprefix(f'{name}: ')
            bad.append([name, said[:1].upper() + said[1:]])
            continue
        notes += read
        read_as = wav.full_scale_of(options.get('scale'), options.get('units')) if scale else ''
        if read_as:
            scales.append(f'{name}: read as {read_as} full scale')
        rows += [[os.path.basename(path), each, 'No' if no_unit(project[each]) else 'Yes']
                 for each in added]
        notes += [*again_notes(project, added), *bring_in.said(project, added)]
    if left:
        notes.append('Not read, being of no kind Hertzforge imports: '
                     + ', '.join(os.path.basename(each) for each in left))
    if not rows:
        raise refused(' '.join(f'{name}: {why.rstrip(".")}.' for name, why in bad))
    good = len(paths) - len(bad)
    look, routine = first_to_look_at(notes)
    of = f' of {len(paths)}' if bad else ''
    return [v.table(f'{good}{of} file{"s" * (len(paths) != 1)} imported',
                    ('File', 'Object', 'States its unit'), rows),
            *([v.table(f'{count_of(len(bad), "file")} not imported', ('File', 'Why'), bad)]
              if bad else []),
            *([v.reading('Look at this', v.notes(look))] if look else []),
            *([v.reading('How the files were read', [
                *(v.row('Note', each, None, 'info') for each in scales), *v.notes(routine)])]
              if scales or routine else [])]


OPERATIONS = all_whole((
    Operation(
        id=SAME, title='Same Channels', workspace='specify',
        summary='Say which channels of a source are the project\'s under another spelling, such '
                'as VIB Z for Vib_Z. The source, and what was made from it, take the project\'s '
                'names, and the record says who confirmed it.',
        params=(ENVIRONMENT, EVENT, SOURCE,
                Param('pairs', 'This source\'s name = the project\'s name, one to a line', 'string',
                      multiline=True),
                Param('by', 'Your name', 'string')),
        outputs=('reading', 'table'), run=same_channels, edits=True),
    Operation(
        id='project.import_files', title='Import Files', workspace='specify',
        summary='Import several files at once, each path on a line of its own or a folder of '
                'them. What a file holds is named for the file. One that cannot be read is named '
                'with why, and the others come in. Rows missing from a text file are kept as '
                'missing samples.',
        params=(Param('paths', 'Files or folders, one to a line', 'string', multiline=True,
                      path=True),
                Param('full_scale', 'Full scale of a WAV, with its unit', 'string', default='',
                      reads='a number and its unit, such as 50 g, or one for each channel with '
                            'commas between; blank to leave shares of full scale')),
        outputs=('table',), run=import_files, edits=True),
))

