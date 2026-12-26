"""A request answered the way the server answers it, and a project of a few spectra: what the
tests of hostile inputs to the Specify operations share.

An operation's `run` called alone skips what the server does round it (the units read, the
project handed to a worker, a refusal told from a crash), and that is where some of the faults
were."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from types import SimpleNamespace

import numpy as np

from hertzforge import Project
from hertzforge.core.data import HARDWARE, Psd, TimeHistory
from hertzforge.core.environment import content_hash
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import Connection, Service

LINES = np.geomspace(20.0, 2000.0, 60)


def request(project, op, agent=None, preview=False, **params):
    """One request to `project.<op>`: its `kind` is 'ok', 'refused' or 'crash', with the words of
    a refusal in `said`, the views, and the names it `added`."""
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    connection.units = 'm-kg-N-s'
    connection.agent = None if agent is None else SimpleNamespace(name=agent)

    async def still(_):
        return None

    connection.heartbeat = still
    asked = {'op': f'project.{op}', 'params': params, **({'preview': True} if preview else {})}
    before = set(project)
    kind, said, views = 'ok', '', []
    try:
        views = asyncio.run(connection.project_op(asked))['views']
    except ProtocolError as error:
        kind, said = 'refused', error.message
    except Exception as error:  # noqa: BLE001 -- a crash is what is looked for
        kind, said = 'crash', f'{type(error).__name__}: {error}'
    return SimpleNamespace(kind=kind, said=said, views=views,
                           added=[name for name in project if name not in before])


def done(project, op, **params):
    """`request`, where anything but an answer fails the test."""
    answer = request(project, op, **params)
    assert answer.kind == 'ok', f'{op}: {answer.kind}: {answer.said}'
    return answer


def words(answer):
    """Every text of an answer's views."""
    out = []

    def walk(each):
        if isinstance(each, dict):
            for value in each.values():
                walk(value)
        elif isinstance(each, (list, tuple)):
            for value in each:
                walk(value)
        elif isinstance(each, str):
            out.append(each)
    walk(answer.views)
    return ' | '.join(out)


def state(project):
    """All a refusal has to leave as it was: every object's content, in order, with the steps and
    events it holds, and what the project keeps beside its objects."""
    held = {}
    for name, obj in project.items():
        more = {each: getattr(obj, each, None) for each in
                ('steps', 'acceptances', 'events', 'specifications', 'tests')}
        held[name] = (type(obj).__name__, content_hash(obj), getattr(obj, 'source', None),
                      hashlib.sha256(json.dumps(more, sort_keys=True, default=str).encode())
                      .hexdigest())
    return (list(held.items()), copy.deepcopy(project.provenance),
            copy.deepcopy(project.object_groups), list(project.journal), project.active_geometry)


def spectrum(levels, f=LINES, dofs=None, unit='(m/s**2)**2/Hz'):
    levels = np.atleast_2d(np.asarray(levels, dtype=float))
    made = Psd(f, levels, response_dof=dofs or ['1Z+'] * len(levels),
               ordinate_dim='acceleration**2/frequency', ordinate_unit=unit)
    made.source = HARDWARE
    return made


def flat(*levels, f=LINES, dofs=None):
    """One record at each level, the same at every line."""
    return spectrum(np.asarray(levels, float)[:, None] * np.ones((1, len(f))), f, dofs)


def recording(rows, rate=1000.0, dofs=None):
    rows = np.atleast_2d(np.asarray(rows, dtype=float))
    made = TimeHistory(np.arange(rows.shape[1]) / rate, rows,
                       response_dof=dofs or [f'{k + 1}Z+' for k in range(len(rows))],
                       ordinate_dim=['acceleration'] * len(rows),
                       ordinate_unit=['m/s**2'] * len(rows))
    made.source = HARDWARE
    return made


def lived(*objects, kind='random'):
    """A project of these, `S1` on, each a source of the one event of its environment, with the
    derivation `R` begun."""
    project = Project('Requests')
    for number, obj in enumerate(objects, 1):
        project.add(f'S{number}', obj)
    done(project, 'new_environment', name='Life')
    done(project, 'add_environment_event', environment='Life', event='E', kind=kind,
         duration_s=60.0)
    for number in range(1, len(objects) + 1):
        done(project, 'add_environment_source', environment='Life', event='E',
             source=f'S{number}', source_class='field')
    done(project, 'start_derivation', environment='Life', event='E', name='R')
    return project


def made(project, derivation='R'):
    """The name of the last thing a derivation's last step made."""
    return project[derivation].steps[-1]['produced'][-1]['name']


def made_since(project, before):
    """The names of what an operation made since `before`, a dict of the project then: what is
    new, or, where it did a step again, what now stands under a name there was."""
    return {name for name in project if name not in before} or {
        name for name, obj in project.items() if obj is not before[name]}
