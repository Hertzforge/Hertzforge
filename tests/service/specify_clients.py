"""A person or an agent at a level, asking the service as a client does: every request goes through
`Connection.answer`, so it is admitted, its paths are checked and its refusal is worded."""

from __future__ import annotations

import asyncio
import functools
from typing import Any, NamedTuple

from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.service import frames, projects
from hertzforge.service.server import Connection, Service

from . import specify_states as st

RECORD = {'derivation': 'Record'}


class Agent:
    """An installed agent client, at one level, that nothing holds."""

    def __init__(self, name: str, level: int) -> None:
        self.name, self.level = name, level

    async def standing(self, _method: str, _params: Any) -> tuple[int, bool]:
        return self.level, True

    def guard(self, _params: Any) -> None:
        return None


class Sent:
    """A socket that keeps what is sent on it."""

    def __init__(self) -> None:
        self.frames: list[Any] = []

    async def send(self, frame: Any) -> None:
        self.frames.append(frame)


class Answer(NamedTuple):
    """An answer: whether it was taken, its result or its error, all its words, and the names of
    the objects it added."""

    ok: bool
    result: Any
    error: Any
    said: str
    added: list[str]


@functools.cache
def _service() -> Service:
    return Service(workers=1)


@functools.cache
def _loop() -> asyncio.AbstractEventLoop:
    return asyncio.new_event_loop()


class Client:
    """A connection on `project`, a person's or an agent's."""

    def __init__(self, project: Project, agent: str | None = None, level: int = 3,
                 units: str = 'm-kg-N-s') -> None:
        self.socket = Sent()
        self.connection = Connection(_service(), self.socket,
                                     None if agent is None else Agent(agent, level))
        self.connection.units = units
        self.connection.project = projects.OpenProject(project)
        self.asked = 0

    @property
    def project(self) -> Project:
        return self.connection.project.project

    def ask(self, method: str, **params: Any) -> Answer:
        """One request, taken or refused."""
        self.asked += 1
        self.socket.frames.clear()
        before = set(self.project)
        _loop().run_until_complete(self.connection.answer(
            {'type': 'request', 'id': self.asked, 'method': method, 'params': params}))
        answers = [each for each in map(frames.decode, self.socket.frames)
                   if each.get('id') == self.asked]
        assert len(answers) == 1, answers
        result, error = answers[0].get('result'), answers[0].get('error')
        return Answer(error is None, result, error,
                      ' | '.join(st._words(result)) if error is None else error['message'],
                      [name for name in self.project if name not in before])

    def op(self, op: str, preview: bool = False, **params: Any) -> Answer:
        """One operation, taken or refused."""
        return self.ask('op.run', op=f'project.{op}', params=params,
                        **({'preview': True} if preview else {}))

    def do(self, op: str, **params: Any) -> Answer:
        """One operation, which has to be taken."""
        answer = self.op(op, **params)
        assert answer.ok, (op, params, answer.said)
        return answer


def field_issued() -> tuple[Project, Client, str]:
    """A reference matrix a person issued that rests on a field expanded with the modes 'Bar
    Modes'; the person's connection and the specification."""
    project, _ = st.state('field')
    person = Client(project)
    person.do('expand_field', source='Field', controls='6, 23', allowed_db=3.0,
              shapes='Bar Modes', bands=st.mimo.BANDS, rule='nearest', nearest=10, **RECORD)
    made = person.do('derive_reference_matrix', source='Field at Control Points', exponent=7.0,
                     service_seconds=60.0, test_seconds=60.0, margin_db=0.0, **RECORD).added[0]
    accept_no_check(project)
    person.do('issue_derivation', by='A. Person', specification=made, with_open=True, **RECORD)
    return project, person, made


def changed_since_issue(client: Client, derivation: str = 'Record') -> list[str]:
    """What the issued revision of a derivation rests on that is not as it was."""
    answer = client.ask('project.derivation_status', derivation=derivation)
    assert answer.ok, answer.said
    return answer.result['issued']['inputs_changed']


def environment(levels: tuple[float, ...], statistic: str, *margins: tuple[str, dict[str, Any]],
                agent: str | None = None) -> tuple[Project, Client, str]:
    """Flat spectra combined, shaped and given margins in order, by an agent or a person; the
    person's connection and the specification."""
    project = st.life_of(*[st.flat(each) for each in levels])
    person = Client(project)
    maker = person if agent is None else Client(project, agent)
    made = maker.do('combine_sources', source='S1', keep=True, statistic=statistic,
                    more='\n'.join(f'S{k}' for k in range(2, len(levels) + 1)), **RECORD).added[0]
    made = maker.do('shape_profile', max_breakpoints=12, limit=made, keep=True, **RECORD).added[0]
    for op, params in margins:
        made = (maker.do(op, specification=made, **params, **RECORD).added or [made])[0]
    return project, person, made


def issue(person: Client, made: str) -> None:
    """Issue it, whoever's choices it holds."""
    params = {'specification': made, 'by': 'A. Person', 'with_open': True, **RECORD}
    accept_no_check(person.project)
    if not person.op('issue_derivation', approve_agent=True, **params).ok:
        person.do('issue_derivation', **params)


def sheet(person: Client, made: str) -> list[str]:
    """The lines of the sheet's text."""
    answer = person.ask('report.generate', template='specify_sheet', name=f'Sheet {made}',
                        specification=made)
    assert answer.ok, answer.said
    return [line for block in person.project[answer.result['name']].blocks
            if block['kind'] == 'text' for line in block['text'].split('\n')]
