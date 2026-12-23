"""An ordered list of the tests to run for a service life: what a person, or
a later run loop, is handed. Nothing here runs a test.

Each test (`TestSeries.tests`) says everything it takes, and what nobody has
said yet is blank and listed by `TestSeries.missing`; nothing is filled in
by guess. Its keys:

- `name`, unique in the series; `event` and `kind`, of the environment;
- `specification`, the issued one: its `name` in the environment, the
  `object` that holds it, its `revision` and its `sha256`; `derivation`, the
  record it was issued with, by `name` and `sha256`;
- `controls`, the degrees of freedom it is controlled at;
- `axis`, the axis or the configuration of the test, in words;
- `control_law`, how several controls are made one level, in words;
- `levels`, in the order they are run: `db`, relative to the specification
  and never above 0, and `duration_s`;
- `required_s`, how long the event lasts in all, for a reader to hold the
  time at 0 dB against;
- `article_model`, the measured model it was tailored to or is watched
  against (`name`, `model_hash` and the `level` read), or None for none;
- `pass_conditions`, each in words;
- `source`, `SIM` or `HARDWARE` as the specification is labelled, or None;
- `note`.
"""

from __future__ import annotations

import copy
import json
import math
import os
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .article_model import ArticleModel
from .canonical import digest, now, plain, text
from .derivation import software
from .environment import Environment, content_hash

FORMAT = 'hertzforge-test-series/1'

#: every key of a test, in the order a file lists them
KEYS = ('name', 'event', 'kind', 'specification', 'derivation', 'controls', 'axis',
        'control_law', 'levels', 'required_s', 'article_model', 'pass_conditions', 'source',
        'note')
#: the ones a person says, which `TestSeries.edit` changes
SAID = ('axis', 'control_law', 'levels', 'pass_conditions', 'note')


class TestSeries:
    """A series of tests of one environment; the module text gives the form
    of a test.

    Parameters
    ----------
    environment : str
        The service life it is for, by its name in the project.
    title, notes : str, optional
    """

    __test__ = False                                     # not a test of pytest's

    def __init__(self, environment: str = '', title: str = '', notes: str = '') -> None:
        self.environment: str = text(environment)
        self.title: str = text(title)
        self.notes: str = text(notes)
        self.created: str = now()
        self.software: str = software()
        self.tests: list[dict[str, Any]] = []

    def test(self, name: str) -> dict[str, Any]:
        """A test by its name."""
        for each in self.tests:
            if each['name'] == name:
                return each
        raise ValueError(f'the series has no test {name!r}')

    def add(self, objects: Mapping[str, Any], specification: str, name: str = '',
            article_model: str = '', level: int | None = None, **said: Any) -> str:
        """Add a test of the last revision issued of a specification.

        Parameters
        ----------
        objects : mapping
            The project's objects by name.
        specification : str
            The specification, by the name its environment lists it under or
            by the object's own.
        name : str, optional
            The test's; the specification's when omitted, numbered when a
            test has it.
        article_model : str, optional
            The model it goes with, by name.
        level : int, optional
            The level of the model read; its highest when omitted.
        **said
            As `edit` takes them.

        Returns
        -------
        str
            The test's name.

        Raises
        ------
        ValueError
            For a specification that is not issued from the environment, or
            is not as it was issued, and as `edit` does.
        """
        life = objects.get(self.environment)
        if not isinstance(life, Environment):
            raise ValueError(f'the project has no environment {self.environment!r}')  # noqa: TRY004
        entry = next((each for each in life.specifications
                      if specification == each['name'] or specification in
                      [revision['specification'] for revision in each['revisions']]), None)
        if entry is None:
            raise ValueError(f'{specification!r} is not issued from {self.environment!r}, and a '
                             'test runs an issued specification')
        revision = entry['revisions'][-1]
        apart = life.issued_state(revision, objects)
        if apart:
            raise ValueError(f'{entry["name"]} revision {revision["revision"]} is not as it was '
                             f'issued: {"; ".join(apart).lower()}')
        made = objects[revision['specification']]
        event = life.event(entry['event'])
        test = {
            'name': self._unique(text(name).strip() or entry['name']), 'event': event['name'],
            'kind': event['kind'],
            'specification': {'name': entry['name'], 'object': revision['specification'],
                              'revision': revision['revision'], 'sha256': revision['sha256']},
            'derivation': {'name': revision['record'], 'sha256': revision['record_sha256']},
            'controls': list(dict.fromkeys(str(d) for d in getattr(made, 'response_dof', ()))),
            'axis': '', 'control_law': '', 'levels': [],
            'required_s': float(event['duration_s'] * event['occurrences']),
            'article_model': None, 'pass_conditions': [],
            'source': getattr(made, 'source', None), 'note': ''}
        if article_model:
            test['article_model'] = _model_of(objects, article_model, level)
        test.update(_said(said))
        self.tests.append(plain(test))
        return test['name']

    def edit(self, name: str, *, new_name: str = '', before: str = '', **said: Any) -> None:
        """Change what is said of a test, its name, or its place.

        Parameters
        ----------
        name : str
        new_name : str, optional
        before : str, optional
            The test it is to come before.
        **said
            `axis`, `control_law` and `note`, texts; `levels`, a sequence of
            (dB, seconds) in order; `pass_conditions`, a sequence of texts.
        """
        test = self.test(name)
        change = _said(said)
        if new_name and new_name != name:
            if any(each['name'] == new_name for each in self.tests):
                raise ValueError(f'the series has a test {new_name!r} already')
            change['name'] = text(new_name)
        if before:
            self.test(before)
        test.update(change)
        if before and before != name:
            self.tests.remove(test)
            self.tests.insert(self.tests.index(self.test(before)), test)

    def remove(self, name: str) -> None:
        """Take a test out."""
        self.tests.remove(self.test(name))

    def _unique(self, name: str) -> str:
        taken, unique, n = {each['name'] for each in self.tests}, name, 1
        while unique in taken:
            n += 1
            unique = f'{name} ({n})'
        return unique

    def missing(self, name: str) -> list[str]:
        """What a runner needs of a test that nobody has said, in words."""
        test = self.test(name)
        out = [words for key, words in (('axis', 'the axis or configuration'),
                                        ('levels', 'the levels and how long at each'),
                                        ('pass_conditions', 'the pass conditions'))
               if not test[key]]
        if len(test['controls']) > 1 and not test['control_law']:
            out.append('how its controls are made one level')
        if not test['controls']:
            out.append('the controls')
        return out

    def states(self, objects: Mapping[str, Any]) -> dict[str, list[str]]:
        """What is not as it was when each test was put in the series, by the
        test's name, in words: a specification or a model that is gone or
        changed, or one with a later revision."""
        life = objects.get(self.environment)
        out: dict[str, list[str]] = {}
        for test in self.tests:
            said = []
            held = test['specification']
            made = objects.get(held['object'])
            if made is None:
                said.append('its specification is gone')
            elif content_hash(made) != held['sha256']:
                said.append('its specification changed')
            if isinstance(life, Environment):
                said += [f'revision {entry["revisions"][-1]["revision"]} is issued'
                         for entry in life.specifications if entry['name'] == held['name']
                         and entry['revisions'][-1]['revision'] != held['revision']]
            model = test['article_model']
            if model is not None:
                there = objects.get(model['name'])
                if not isinstance(there, ArticleModel):
                    said.append('its article model is gone')
                elif there.model_hash != model['model_hash']:
                    said.append('its article model is another one')
                elif not there.last_check.current:
                    said.append(f'its article model was {there.last_check.describe()}')
            out[test['name']] = said
        return out

    # ---- the project's part ------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`)."""
        if self.environment == old:
            self.environment = new
        for test in self.tests:
            for key, inner in (('specification', 'name'), ('specification', 'object'),
                               ('derivation', 'name'), ('article_model', 'name')):
                if test[key] is not None and test[key][inner] == old:
                    test[key][inner] = new

    def describe(self) -> str:
        """A few words on it."""
        n = len(self.tests)
        short = sum(bool(self.missing(each['name'])) for each in self.tests)
        return f'{n} test{"s" * (n != 1)}' + (f', {short} not complete' if short else '')

    def as_dict(self) -> dict[str, Any]:
        """The series as plain data."""
        return copy.deepcopy({'format': FORMAT, 'title': self.title, 'notes': self.notes,
                              'environment': self.environment, 'created': self.created,
                              'software': self.software, 'tests': self.tests})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> TestSeries:
        """The series `as_dict` wrote; one that lacks a part of a test is
        refused."""
        if not isinstance(held, Mapping) or held.get('format') != FORMAT:
            raise ValueError(f'this is not a {FORMAT} test series')
        try:
            out = cls(held['environment'], held['title'], held['notes'])
            out.created, out.software = held['created'], held['software']
            for test in held['tests']:
                if set(test) != set(KEYS):
                    raise ValueError(f'the test {test.get("name")!r} lacks or adds '
                                     f'{", ".join(sorted(set(test) ^ set(KEYS)))}')
                out.tests.append({**copy.deepcopy(dict(test)), 'levels': _levels(
                    [(each['db'], each['duration_s']) for each in test['levels']])})
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError(f'the test series lacks a part or has it in another form: '
                             f'{error!r}') from None
        names = [test['name'] for test in out.tests]
        if len(set(names)) != len(names):
            raise ValueError('two tests of the series have one name')
        return out

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says."""
        return digest(self.as_dict())

    def __repr__(self) -> str:
        return f'TestSeries({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TestSeries):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    __hash__ = None                                      # type: ignore[assignment]


def _model_of(objects: Mapping[str, Any], name: str, level: int | None) -> dict[str, Any]:
    model = objects.get(name)
    if not isinstance(model, ArticleModel):
        raise ValueError(f'the project has no article model {name!r}')  # noqa: TRY004
    return {'name': name, 'model_hash': model.model_hash, 'level': model.level(level)}


def _levels(levels: Iterable[Sequence[float]]) -> list[dict[str, float]]:
    out = []
    for db, seconds in levels:
        db, seconds = float(db), float(seconds)
        if not (math.isfinite(db) and db <= 0.0):
            raise ValueError(f'a level is at or under the specification, 0 dB, not {db:g} dB')
        if not (math.isfinite(seconds) and seconds > 0.0):
            raise ValueError(f'the time at {db:g} dB is above zero, not {seconds:g} s')
        out.append({'db': db, 'duration_s': seconds})
    return out


def _said(said: Mapping[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(said) - set(SAID))
    if unknown:
        raise ValueError(f'a test does not take {", ".join(unknown)}')
    out: dict[str, Any] = {key: text(said[key]).strip() for key in ('axis', 'control_law', 'note')
                           if key in said}
    if 'levels' in said:
        out['levels'] = _levels(said['levels'])
    if 'pass_conditions' in said:
        out['pass_conditions'] = [text(each).strip() for each in said['pass_conditions']
                                  if text(each).strip()]
    return out


def write(series: TestSeries, path: str | os.PathLike) -> str:
    """Write a series as JSON, and return where."""
    path = os.path.abspath(os.path.expanduser(os.fspath(path)))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(series.as_dict(), f, ensure_ascii=False, indent=1, allow_nan=False)
        f.write('\n')
    return path


def read(path: str | os.PathLike) -> TestSeries:
    """Read a series `write` wrote."""
    with open(os.path.expanduser(os.fspath(path)), encoding='utf-8') as f:
        try:
            held = json.load(f)
        except ValueError as error:
            raise ValueError(f'{path} is not a test series: {error}') from None
    return TestSeries.from_dict(held)
