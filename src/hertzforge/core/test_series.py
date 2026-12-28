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
- `source`, `SIM` where the specification rests on simulated data
  (`core.derivation.rests_on_simulated`), else its label, or None;
- `note`;
- `module`, the test module that runs it, and `setup`, the part of that
  module's setup its untailored specification fills: the `object` it is made
  from and the `sha256` of the setup (`core.series_setup`), None where there is
  none. Tailoring changes neither;
- `start_mode`, how it is started, a text kept as it is and not read here;
- `recipes`, what judges the run by code: each a recipe by `name`, `version`
  and `digest`.

**The terms** (`TERMS`) are of the series: `on_drifted` and `on_compared`, what
a runner does after a check of the article that reads Drifted, or Compared
Only: go on in `step`, or stop for a `person`; and `run_by`, a `person` or a
`runner`. Nobody is taken to have said what a file does not: one with no term
reads `person`.

**Signing.** A series is signed twice (`TestSeries.sign`): `before_measuring`,
on the tests, the terms, the policy tailoring is held to and the envelope when
it has one, before the article is measured; and `tailored_setups`, on the exact
specification, derivation, article model, level and controls of each test
once they are tailored. The second needs the first to stand: tailoring
changes none of what a person said of a test, its control law least of all.
A signature names by hash what it covered, so a revision tailored after it is
not covered, and neither is a test edited after it (`TestSeries.covered`).
Only a person signs. Unless the policy says that one person may give both, a
series with both under one name, as a file may have it, is not signed
(`TestSeries.one_name`): whatever asks whether a signature stands asks
`TestSeries.not_standing`.

**Who chose.** Each change made through the service is kept in order in
`TestSeries.chosen` (`TestSeries.record_choice`): what was done, to which
test, and who chose each value, a person or an agent by name. A signature
covers what is said, not who said it.

**The file.** `TestSeries.as_dict` is what a project keeps. `write` puts beside
each setup's `sha256` its whole `content`, so the file stands alone; the hash
of a series (`TestSeries.sha256`) leaves `content` out, since `sha256` names
it. Both, and all a signature covers, are in the canonical form of an article
model's header, for a runner to work out for itself. A series that has no
policy, no signature, no envelope (`core.series_envelope`) and no list of who
chose is written without them.

A series of the earlier form, `/1`, is still read. It said nothing of a
module, a setup, a start mode, recipes or terms. Its signatures named other
hashes, so they are kept apart, as `earlier_signatures`, and cover nothing:
the phase is signed again (`TestSeries.signed_earlier`).
"""

from __future__ import annotations

import copy
import json
import math
import os
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .article_model import ArticleModel, refresh_words, refreshed_as
from .brought_in import WAITS, standing, waits
from .canonical import checked_choice, now, plain, shared_digest, text
from .data import SIM, Psd
from .derivation import (
    DerivationRecord,
    refuse_stale,
    rests_on_simulated,
    since_issue,
    software,
)
from .environment import Environment, content_hash
from .person_name import named, same_name
from .ranges import lasting
from .series_setup import MODULES, modules_for, setup_of
from .tailoring_policy import TailoringPolicy
from .wording import Needs, count_of

FORMAT = 'hertzforge-test-series/2'
#: the form before it, which is still read
OLDER_FORMAT = 'hertzforge-test-series/1'

#: what a test of the older form says, and every key of a test now, in the
#: order a file lists them
OLDER_KEYS = ('name', 'event', 'kind', 'specification', 'derivation', 'controls', 'axis',
              'control_law', 'levels', 'required_s', 'article_model', 'pass_conditions', 'source',
              'note')
KEYS = (*OLDER_KEYS, 'module', 'start_mode', 'setup', 'recipes')
#: the terms of a series and what each may be. `person` is what a file that
#: says nothing is read as, and what a series made by a script starts from
TERMS = {'on_drifted': ('step', 'person'), 'on_compared': ('step', 'person'),
         'run_by': ('person', 'runner')}
#: the operations after which who chose a field of a test is read otherwise
#: (`TestSeries.who_chose`)
MADE, ADDED, REMOVED, BROUGHT = (
    'project.new_test_series', 'project.add_series_test', 'project.remove_series_test',
    'project.read_test_series')
#: what a test is given where nobody says it
FILLED = ('name', 'article_model', 'module')
#: the two signatures, in order, and what each is on
PHASES = {'before_measuring': 'the series and its policy, before the article is measured',
          'tailored_setups': 'the exact tailored setups'}
#: what a person says of a test, which `TestSeries.edit` changes
SAID = ('axis', 'control_law', 'levels', 'pass_conditions', 'note', 'start_mode', 'recipes')
#: what of a test a signature covers beside its specification
COVERED = ('event', 'kind', 'axis', 'control_law', 'levels', 'required_s', 'pass_conditions',
           'module', 'start_mode', 'recipes')


class TestSeries:
    """A series of tests of one environment; the module text gives the form
    of a test.

    Parameters
    ----------
    environment : str
        The service life it is for, by its name in the project.
    title, notes : str, optional
    **terms
        `on_drifted`, `on_compared` and `run_by`, as `set_terms` takes them;
        `person` for each when omitted.
    """

    __test__ = False                                     # not a test of pytest's

    def __init__(self, environment: str = '', title: str = '', notes: str = '',
                 **terms: str) -> None:
        self.environment: str = text(environment)
        self.title: str = text(title)
        self.notes: str = text(notes)
        self.created: str = now()
        self.software: str = software()
        self.tests: list[dict[str, Any]] = []
        #: the policy it is tailored by, `name` and `sha256`, and the envelope of
        #: `core.series_envelope`; None for none
        self.policy: dict[str, str] | None = None
        self.envelope: dict[str, Any] | None = None
        self.signatures: list[dict[str, Any]] = []
        #: the signatures it had in an earlier form, which cover nothing now
        self.earlier_signatures: list[dict[str, Any]] = []
        #: what a runner does by itself, each one of `TERMS`
        self.terms: dict[str, str] = dict.fromkeys(TERMS, 'person')
        self.set_terms(**terms)
        #: how it came by import (`core.brought_in`), not part of what it says; None for one made here
        self.brought: dict[str, Any] | None = None
        #: every change the service made, `operation`, `test`, `at` and `chosen`, who
        #: chose each value of it by name
        self.chosen: list[dict[str, Any]] = []

    def record_choice(self, operation: str, test: str, chosen: Mapping[str, Any], was: str = ''
                      ) -> None:
        """Keep who chose each value of a change to the series.

        Parameters
        ----------
        operation : str
            What was run, by its id.
        test : str
            The test changed, by the name it has after; '' for the series.
        chosen : mapping
            Who chose each value (`core.canonical.choice`), by its name.
        was : str, optional
            The name the test had before, where this renamed it. What was
            chosen of it so far goes with it.
        """
        for each in self.chosen if was and was != test else ():
            if each['test'] == text(was):
                each['test'] = text(test)
        self.chosen.append(plain({
            'operation': text(operation), 'test': text(test), 'at': now(),
            'chosen': {text(key): checked_choice(by) for key, by in chosen.items()}}))

    def who_chose(self, field: str, test: str = '') -> dict[str, Any] | None:
        """Who chose a term, or a field of a test, as it is now.

        Parameters
        ----------
        field : str
            One of `TERMS`, or a key of a test.
        test : str, optional
            The test, by the name it has now; '' for a term.

        Returns
        -------
        dict or None
            As `core.canonical.choice` gives it, `by` 'default' for what a
            test was given with nobody saying it, and `brought_by`, the agent
            that brought the file which says so, where one did. None where
            nothing was recorded, as of a series made by a script.
        """
        brought: dict[str, Any] = {}
        given = {'by': 'default'} if test and field in FILLED else None
        for each in reversed(self.chosen):
            if each['operation'] == BROUGHT:
                brought = {'brought_by': each['chosen']['path'].get('name', '')}
            if each['operation'] == MADE and test:
                return None if given is None else {**given, **brought}
            if each['test'] != test:
                continue
            if each['operation'] == REMOVED and test:
                return None
            who = each['chosen'].get('new_name' if field == 'name' and 'new_name' in each['chosen']
                                     else field)
            if who is None and each['operation'] == ADDED:
                who = given
                if who is None:
                    return None
            if who is not None:
                return {**copy.deepcopy(who), **brought}
        return None

    def set_terms(self, **terms: str) -> None:
        """Set `on_drifted`, `on_compared` or `run_by`, each to one of what
        `TERMS` gives for it. The terms are signed with the series."""
        for name, value in terms.items():
            if name not in TERMS:
                raise ValueError(f'a series has no term {name!r}')
            if value not in TERMS[name]:
                raise ValueError(f'{name} is one of {" or ".join(TERMS[name])}, not {value!r}')
        self.terms.update(terms)

    def test(self, name: str) -> dict[str, Any]:
        """A test by its name."""
        for each in self.tests:
            if each['name'] == name:
                return each
        raise Needs(f'the series has no test {name!r}', 'test')

    def add(self, objects: Mapping[str, Any], specification: str, name: str = '',
            article_model: str = '', level: int | None = None, module: str = '',
            **said: Any) -> str:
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
        module : str, optional
            The module that runs it, as `set_module` takes it. When omitted,
            the only one that can take the specification, and none where
            there are several.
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
        test = self._of_last_revision(objects, life, specification)
        test['name'] = self._unique(text(name).strip() or test['specification']['name'])
        if article_model:
            test['article_model'] = _model_of(objects, article_model, level)
        test.update(_said(said))
        if module:
            _take_module(objects, test, module)
        self.tests.append(plain(test))
        return test['name']

    @staticmethod
    def _of_last_revision(objects: Mapping[str, Any], life: Environment, specification: str
                          ) -> dict[str, Any]:
        """A test of the last revision issued of a specification, with
        nothing said of it. The controls and the model are the ones it was
        tailored to, where it was; the setup is of the untailored one."""
        from .tailoring_classes import carried

        entry = next((each for each in life.specifications
                      if specification == each['name'] or specification in
                      [revision['specification'] for revision in each['revisions']]), None)
        if entry is None:
            refuse_stale(objects, specification)
            raise Needs(f'{specification!r} is not issued from the environment, and a '
                        'test runs an issued specification', 'specification')
        revision = entry['revisions'][-1]
        apart = life.issued_state(revision, objects)
        if apart:
            raise ValueError(f'{entry["name"]} revision {revision["revision"]} is not as it was '
                             f'issued: {"; ".join(apart).lower()}')
        made = objects[revision['specification']]
        event = life.event(entry['event'])
        record = objects.get(revision['record'])
        chosen = carried(record, 'controls') if isinstance(record, DerivationRecord) else None
        base = untailored(entry, revision, record)
        test = {
            'name': entry['name'], 'event': event['name'],
            'kind': event['kind'],
            'specification': {'name': entry['name'], 'object': revision['specification'],
                              'revision': revision['revision'], 'sha256': revision['sha256']},
            'derivation': {'name': revision['record'], 'sha256': revision['record_sha256']},
            'controls': list(chosen or dict.fromkeys(
                str(d) for d in getattr(made, 'response_dof', ()))),
            'axis': '', 'control_law': '', 'levels': [],
            'required_s': float(event['duration_s'] * event['occurrences']),
            'article_model': tailored_to(objects, record), 'pass_conditions': [],
            'source': (SIM if rests_on_simulated(objects, revision['specification'])
                       else getattr(made, 'source', None)), 'note': '', 'module': '',
            'start_mode': '',
            'setup': None if base is None else {'object': base['specification'], 'sha256': ''},
            'recipes': []}
        only = modules_of(objects, test)
        _take_module(objects, test, only[0] if len(only) == 1 else '')
        return test

    def renew(self, objects: Mapping[str, Any], name: str) -> None:
        """Put the last revision issued of its specification in a test, with
        the controls and the article model that revision was tailored to.
        What a person said of the test, its control law too, stays. So does
        its module, and its setup where the revision is a tailored one; a
        new untailored revision is another specification and has its own."""
        test, life = self.test(name), objects.get(self.environment)
        if not isinstance(life, Environment):
            raise ValueError(f'the project has no environment {self.environment!r}')  # noqa: TRY004
        now_is = self._of_last_revision(objects, life, test['specification']['name'])
        test.update(plain({key: now_is[key] for key in (
            'specification', 'derivation', 'controls', 'article_model', 'source')}))
        module, test['module'], test['setup'] = test['module'], now_is['module'], now_is['setup']
        if module and module in modules_of(objects, test):
            _take_module(objects, test, module)

    def edit(self, name: str, *, new_name: str = '', before: str = '', **said: Any) -> None:
        """Change what is said of a test, its name, or its place.

        Parameters
        ----------
        name : str
        new_name : str, optional
        before : str, optional
            The test it is to come before.
        **said
            `axis`, `control_law`, `start_mode` and `note`, texts; `levels`, a
            sequence of (dB, seconds) in order; `pass_conditions`, a sequence
            of texts; `recipes`, a sequence of `name`, `version` and `digest`.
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

    def set_module(self, objects: Mapping[str, Any], name: str, module: str) -> None:
        """Choose the module that runs a test, one of those that can
        (`modules_of`), and take its setup from the untailored
        specification."""
        test = copy.deepcopy(self.test(name))
        _take_module(objects, test, module)
        self.test(name).update(plain(test))

    def remove(self, name: str) -> None:
        """Take a test out."""
        self.tests.remove(self.test(name))

    def _unique(self, name: str) -> str:
        taken, unique, n = {each['name'] for each in self.tests}, name, 1
        while unique in taken:
            n += 1
            unique = f'{name} ({n})'
        return unique

    # ---- signing -----------------------------------------------------------

    def set_policy(self, objects: Mapping[str, Any], name: str) -> None:
        """Hold the series to a policy of the project. An envelope built from
        another one is dropped."""
        policy = objects.get(name)
        if not isinstance(policy, TailoringPolicy):
            raise ValueError(f'the project has no tailoring policy {name!r}')  # noqa: TRY004
        self.policy = {'name': name, 'sha256': policy.sha256}
        if self.envelope is not None and self.envelope['policy'] != policy.sha256:
            self.envelope = None

    def policy_in(self, objects: Mapping[str, Any]) -> TailoringPolicy | None:
        """The policy it is held to, from the project; None when it has none.

        Raises
        ------
        ValueError
            When the project no longer has it as it was.
        """
        if self.policy is None:
            return None
        policy = objects.get(self.policy['name'])
        if not isinstance(policy, TailoringPolicy) or policy.sha256 != self.policy['sha256']:
            raise ValueError(f'{self.policy["name"]} is not the policy the series was given')
        return policy

    def set_envelope(self, objects: Mapping[str, Any]) -> None:
        """Build its envelope (`core.series_envelope.build`)."""
        from .series_envelope import build

        policy = self.policy_in(objects)
        if policy is None:
            raise Needs('an envelope is raised by what a policy allows; give the series its '
                        'policy first', 'policy')
        self.envelope = plain(build(self, objects, policy))

    def _covers(self, phase: str, only: str | None = None) -> dict[str, Any]:
        """What a signature of the phase would cover now, by hash, but for the
        tailored setups, which `sign` works out: each follows from the
        specification and the module covered beside it. Of the one test when
        `only` names it."""
        tests = []
        for test in self.tests if only is None else [self.test(only)]:
            setup = test['setup']
            held = {'name': test['name'], 'said': shared_digest({
                **{key: test[key] for key in COVERED},
                'setup': None if setup is None else setup['sha256']}),
                'specification': test['specification']['sha256'],
                'derivation': test['derivation']['sha256']}
            if phase == 'tailored_setups':
                model = test['article_model']
                held.update(controls=list(test['controls']),
                            article_model=None if model is None else model['model_hash'],
                            level=None if model is None else model['level'])
            tests.append(held)
        return {'policy': None if self.policy is None else self.policy['sha256'],
                'envelope': None if self.envelope is None else shared_digest(self.envelope),
                'terms': dict(self.terms), 'tests': tests}

    def signed(self, phase: str) -> dict[str, Any] | None:
        """The last signature of a phase, None for none."""
        return next((copy.deepcopy(each) for each in reversed(standing(self, self.signatures))
                     if each['phase'] == phase), None)

    def signed_earlier(self, phase: str) -> dict[str, Any] | None:
        """The last signature of a phase in an earlier form of the file, None
        for none or where it was signed again since. It covers nothing: what
        is said of it is `core.tailoring_policy.SIGN_AGAIN`."""
        if self.signed(phase) is not None:
            return None
        return next((copy.deepcopy(each) for each in reversed(self.earlier_signatures)
                     if each['phase'] == phase), None)

    def changed_since(self, phase: str = 'before_measuring') -> list[str]:
        """What is not as the last signature of a phase covered it, in words;
        empty when it stands. A test that was signed and is gone, or tests in
        another order, are among them. A revision tailored since the first signature
        is not among them: that one is on what tailoring leaves alone."""
        held, now_is = self.signed(phase), self._covers(phase)
        if held is None:
            if waits(self) and any(each['phase'] == phase for each in self.signatures):
                return [f'its signature was {WAITS}']
            return ['it was not signed before measuring' if phase == 'before_measuring'
                    else 'its tailored setups were not signed']
        when = 'before measuring' if phase == 'before_measuring' else 'on the tailored setups'
        out = [f'its {what} {"are" if what == "terms" else "is"} not the '
               f'{"ones" if what == "terms" else "one"} signed {when}'
               for what in ('policy', 'envelope', 'terms') if held[what] != now_is[what]]
        # the tests signed, all of them and in the order signed: one that is gone is as much a
        # change as one that says something else
        names, there = ([each['name'] for each in given['tests']] for given in (held, now_is))
        out += [f'{name} was signed {when} and is not in the series now'
                for name in names if name not in there]
        if [each for each in names if each in there] != [each for each in there if each in names]:
            out.append(f'its tests are not in the order signed {when}')
        if phase == 'tailored_setups':
            return out + [f'{test["name"]} is not as it was signed {when}'
                          for test in self.tests if not self._listed(test['name'], held, now_is)]
        then = {each['name']: each['said'] for each in held['tests']}
        return out + [(f'{each["name"]} was not in the series signed before measuring'
                       if each['name'] not in then else
                       f'what was said of {each["name"]} changed since the series was signed '
                       'before measuring, and tailoring does not change it')
                      for each in now_is['tests'] if then.get(each['name']) != each['said']]

    def policy_apart(self, objects: Mapping[str, Any]) -> str:
        """In words, how the policy its signatures cover is no longer the one
        the project has under that name; '' where it is, or nothing is signed.
        The signatures keep the hash and so still say what was signed: this
        stops nothing."""
        held = next((each for each in map(self.signed, reversed(PHASES)) if each is not None), None)
        if held is None or held['policy'] is None:
            return ''
        if self.policy is None or self.policy['sha256'] != held['policy']:
            return 'the series no longer names the policy its signature covers'
        name = self.policy['name']
        now_there = objects.get(name)
        if isinstance(now_there, TailoringPolicy) and now_there.sha256 == held['policy']:
            return ''
        other = next((called for called, each in objects.items()
                      if isinstance(each, TailoringPolicy) and each.sha256 == held['policy']), None)
        return (f'{name} in the project is not the policy signed, its content is different'
                if isinstance(now_there, TailoringPolicy) else
                f'the policy signed, {name}, is no longer in the project') + (
                    f'; the one signed is there as {other}' if other else '')

    @staticmethod
    def _listed(name: str, held: Mapping[str, Any], now_is: Mapping[str, Any]) -> bool:
        """Whether a signature on the tailored setups lists a test as it is."""
        return next(each for each in now_is['tests'] if each['name'] == name) in [
            {key: value for key, value in each.items() if key != 'setup'}
            for each in held['tests']]

    def _in_the_way(self, objects: Mapping[str, Any], phase: str) -> list[str]:
        if not self.tests:
            return ['it has no test: add one with Add Test to Series']
        out = []
        if self.policy is None:
            out.append('it has no tailoring policy: name one here, or make one with Sign '
                       'Tailoring Policy')
        else:
            try:
                policy = self.policy_in(objects)
                if policy is not None and policy.not_standing:
                    out.append(f'{self.policy["name"]} was {policy.not_standing}')
            except ValueError as error:
                out.append(f'{error}: name the one to sign under')
        states = self.states(objects)
        for test in self.tests:
            out += [f'{test["name"]}: {each}: {_to_do(each)}' for each in states[test['name']]]
            if len(test['controls']) > 1 and not test['control_law'] \
                    or phase == 'tailored_setups' and self.missing(test['name']):
                out.append(f'{test["name"]} does not say {", ".join(self.missing(test["name"]))}: '
                           'say it with Edit Test of Series')
        if phase == 'before_measuring':
            if self.envelope is not None and self.envelope['revisions'] != self._revisions():
                out.append('its envelope was built from other revisions: build it again with '
                           'Build Series Envelope')
            return out
        out += [f'{each}: sign it before measuring first'
                for each in self.changed_since('before_measuring')]
        if self.signed('before_measuring') is None:
            return out
        out += [f'{name}: {each}' for name, said in self.outside_envelope(objects).items()
                for each in said]
        return out

    def _revisions(self) -> list[dict[str, str]]:
        assert self.envelope is not None
        left = {each['test'] for each in self.envelope['left_out']}
        return [{'test': test['name'], 'specification': test['specification']['sha256'],
                 'derivation': test['derivation']['sha256']} for test in self.tests
                if test['name'] not in left]

    def outside_envelope(self, objects: Mapping[str, Any]) -> dict[str, list[str]]:
        """What of each test's revision is over the envelope, by the test's
        name; nothing for a series with none, nor for a test the envelope
        left out."""
        from .series_envelope import outside
        from .tailoring_classes import carried

        if self.envelope is None:
            return {}
        left = {each['test'] for each in self.envelope['left_out']}
        out = {}
        for test in self.tests:
            if test['name'] in left:
                continue
            record = objects.get(test['derivation']['name'])
            out[test['name']] = outside(
                self.envelope, objects.get(test['specification']['object']),
                (carried(record, 'limit_channels') or [])
                if isinstance(record, DerivationRecord) else [])
        return out

    def sign(self, objects: Mapping[str, Any], phase: str, by: str, said: str = '',
             at_station: str = '') -> None:
        """Record that the person `by` signs what a phase is on (`PHASES`), and `at_station`, the
        person at the station, where that is another.

        Raises
        ------
        ValueError
            Without a name, and listing everything in the way: a series with
            no policy; a test whose specification or model is not as it was,
            or that a runner still needs something said of; and for the
            tailored setups, anything that is not as it was signed before
            measuring, or a revision over the envelope; and the name on the
            other signature, where the policy requires two people.
        """
        if phase not in PHASES:
            raise ValueError(f'a series is signed {" or ".join(PHASES)}, not {phase!r}')
        by = named(by, 'a signature names the person who gives it')
        wrong = self._in_the_way(objects, phase)
        if wrong:
            raise Needs('the series is not signed: ' + '; '.join(wrong),
                        *(['policy'] if self.policy_in(objects) is None else []))
        policy = self.policy_in(objects)
        if policy is not None and policy.signers == 'required' and self._gave_other(phase, by):
            raise Needs(f'the series is not signed: {by} gave its other signature, and its policy '
                        f'{self.policy["name"]} asks for two people: another '
                        'person signs this one', 'by')
        covers = self._covers(phase)
        if phase == 'tailored_setups':
            for held in covers['tests']:
                setup, why = self.tailored_setup(objects, held['name'])
                if setup is None and self.terms['run_by'] == 'runner':
                    raise ValueError(f'the series is not signed: {held["name"]} has no setup for '
                                     f'the runner: {why}')
                held['setup'] = None if setup is None else shared_digest(setup)
        self.signatures.append(plain({'phase': phase, 'by': by, 'at': now(),
                                      'text': text(said or '').strip(), **covers,
                                      **({'at_station': text(at_station).strip()}
                                         if at_station.strip() and not same_name(at_station, by)
                                         else {})}))

    def _gave_other(self, phase: str, by: str) -> bool:
        """Whether the signature of the other phase that stands is under the
        name `by`. One that no longer stands is given again, and is held to
        this one then."""
        other = next(each for each in PHASES if each != phase)
        held = self.signed(other)
        return held is not None and not self.changed_since(other) and same_name(held['by'], by)

    def one_signer(self) -> bool:
        """Whether both signatures that stand are under one name."""
        held = self.signed('before_measuring')
        return (held is not None and not self.changed_since('before_measuring')
                and self._gave_other('before_measuring', held['by']))

    def one_name(self, objects: Mapping[str, Any]) -> str:
        """Why both signatures under one name do not count, in words; ''
        where they are under two, or the policy it was signed with says that
        one person may give both. `sign` gives none such: a file may hold one."""
        if not self.one_signer():
            return ''
        held = self.signed('before_measuring')
        assert held is not None
        policy = next((each for each in objects.values() if isinstance(each, TailoringPolicy)
                       and each.sha256 == held['policy']), None)
        if policy is not None and policy.signers == 'not_required' and not policy.not_standing:
            return ''
        why = ('its policy asks for two people' if policy is not None
               and policy.signers == 'required' else
               'the policy that would say one person may give both is not in the project'
               if policy is None else
               f'the policy that says one person may give both was {policy.not_standing}')
        return (f'its second signature is under the name of its first, {held["by"]}, and {why}: '
                'another person gives the second')

    def not_standing(self, objects: Mapping[str, Any], phase: str = 'before_measuring'
                     ) -> list[str]:
        """Why the signature of a phase does not stand, in words; empty where
        it does: what is not as it covered it (`changed_since`), and both
        signatures under one name (`one_name`)."""
        return [*self.changed_since(phase), *filter(None, [self.one_name(objects)])]

    def covered(self, objects: Mapping[str, Any], name: str) -> bool:
        """Whether the last signature on the tailored setups covers a test as
        it is: its specification and derivation, the model and level, the
        controls, and what is said of it, under the same policy, envelope and
        terms. Never where both signatures are under one name and may not be
        (`one_name`)."""
        if self.one_name(objects):
            return False
        now_is = self._covers('tailored_setups', name)
        held = self.signed('tailored_setups')
        if held is None or any(held[key] != now_is[key]
                               for key in ('policy', 'envelope', 'terms')):
            return False
        return self._listed(name, held, now_is)

    def tailored_setup(self, objects: Mapping[str, Any], name: str
                       ) -> tuple[dict[str, Any] | None, str]:
        """The setup of a test as its revision is now, tailored or not, at
        its controls (`core.series_setup.setup_of`), and why there is none."""
        test = self.test(name)
        if not test['module']:
            return None, 'nobody has said which module runs it'
        try:
            return setup_of(objects, test['specification']['object'], test['module'],
                            test['controls']), ''
        except ValueError as error:
            return None, str(error)

    def untailored_setup(self, objects: Mapping[str, Any], name: str) -> dict[str, Any]:
        """The setup a test names by its hash, whole.

        Raises
        ------
        ValueError
            When it has none, with why, and when its specification no longer
            gives the one it names."""
        test = self.test(name)
        held = test['setup']
        if held is None:
            raise ValueError(f'{name} has no setup: {no_setup(objects, test)}')
        made = setup_of(objects, held['object'], test['module'])
        if shared_digest(made) != held['sha256']:
            raise ValueError(f'the setup of {name} is not what {held["object"]} fills now')
        return made

    def missing(self, name: str) -> list[str]:
        """What a runner needs of a test that nobody has said, in words. A
        recipe, a start mode and a setup are needed only of a series a runner
        runs: a person runs one by its pass conditions."""
        test = self.test(name)
        out = [words for key, words in (('axis', 'the axis or configuration'),
                                        ('levels', 'the levels and how long at each'),
                                        ('pass_conditions', 'the pass conditions'))
               if not test[key]]
        if len(test['controls']) > 1 and not test['control_law']:
            out.append('how its controls are made one level')
        if not test['controls']:
            out.append('the controls')
        if not test['module']:
            out.append('the module that runs it')
        if self.terms['run_by'] == 'runner':
            out += [words for key, words in (('recipes', 'the recipes that judge it'),
                                             ('start_mode', 'how it is started'),
                                             ('setup', 'the setup its specification fills'))
                    if not test[key]]
        return out

    def states(self, objects: Mapping[str, Any]) -> dict[str, list[str]]:
        """What is not as it was when each test was put in the series, by the
        test's name, in words: a specification or a model that is gone or
        changed, or one with a later revision; a setup its specification no
        longer fills; and a recipe the project has no such one of."""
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
                later = refreshed_as(objects, model['model_hash'])
                if later:
                    said.append(f'its article model is superseded by {", ".join(later)}')
            if test['setup'] is not None:
                try:
                    self.untailored_setup(objects, test['name'])
                except ValueError as error:
                    said.append(str(error))
            out[test['name']] = said + unresolved(test['recipes'])
        return out

    def inputs_changed(self, objects: Mapping[str, Any]) -> dict[str, list[str]]:
        """What the revision each test runs rests on that changed since it
        was issued, by the test's name, in words (`since_issue`). The
        revision is what it was, so this stops no signature."""
        out = {}
        for test in self.tests:
            record = objects.get(test['derivation']['name'])
            out[test['name']] = (since_issue(record, objects)
                                 if isinstance(record, DerivationRecord) else [])
        return out

    # ---- the project's part ------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`)."""
        if self.environment == old:
            self.environment = new
        if self.policy is not None and self.policy['name'] == old:
            self.policy['name'] = new
        for test in self.tests:
            for key, inner in (('specification', 'name'), ('specification', 'object'),
                               ('derivation', 'name'), ('article_model', 'name'),
                               ('setup', 'object')):
                if test[key] is not None and test[key][inner] == old:
                    test[key][inner] = new

    def describe(self) -> str:
        """A few words on it."""
        n = len(self.tests)
        short = sum(bool(self.missing(each['name'])) for each in self.tests)
        return f'{count_of(n, "test")}' + (f', {short} not complete' if short else '')

    def as_dict(self) -> dict[str, Any]:
        """The series as plain data."""
        return copy.deepcopy({'format': FORMAT, 'title': self.title, 'notes': self.notes,
                              'environment': self.environment, 'created': self.created,
                              'software': self.software, **self.terms, 'tests': self.tests,
                              **({'policy': self.policy} if self.policy else {}),
                              **({'envelope': self.envelope} if self.envelope else {}),
                              **({'signatures': self.signatures} if self.signatures else {}),
                              **({'earlier_signatures': self.earlier_signatures}
                                 if self.earlier_signatures else {}),
                              **({'chosen': self.chosen} if self.chosen else {})})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> TestSeries:
        """The series `as_dict` wrote, or one of the older form; one that
        lacks a part of a test is refused. A term it does not say is
        `person`."""
        said = held.get('format') if isinstance(held, Mapping) else None
        if said not in (FORMAT, OLDER_FORMAT):
            raise ValueError(f'this is not a {FORMAT} test series')
        older = said == OLDER_FORMAT
        what = 'the test series'
        from ..io.strict_json import SHARED, holdable, of_form

        try:
            holdable(held, SHARED)
            of_form(held, _form(older))
            out = cls(held['environment'], held['title'], held['notes'])
            out.created, out.software = held['created'], held['software']
            out.policy = copy.deepcopy(held.get('policy'))
            out.envelope = copy.deepcopy(held.get('envelope'))
            out.signatures = copy.deepcopy(list(held.get('signatures') or ()))
            out.earlier_signatures = copy.deepcopy(list(held.get('earlier_signatures') or ()))
            if older:
                out.earlier_signatures = [{'format': said, **{
                    key: each[key] for key in ('phase', 'by', 'at', 'text')}}
                    for each in out.signatures]
                out.signatures = []
            else:
                out.set_terms(**{key: held[key] for key in TERMS if key in held})
            for each in out.earlier_signatures:
                if each['phase'] not in PHASES or not each['by'] or set(each) != {
                        'format', 'phase', 'by', 'at', 'text'}:
                    raise ValueError('a signature of an earlier form lacks who gave it, when or '
                                     'for what')
            for k, each in enumerate(held.get('chosen') or (), 1):
                what = f'change {k} of the test series'
                if set(each) != {'operation', 'test', 'at', 'chosen'}:
                    raise ValueError('a change to a series lacks what was done, to what, when, or '
                                     'who chose it')
                out.chosen.append({**copy.deepcopy(dict(each)), 'chosen': {
                    key: checked_choice(by) for key, by in each['chosen'].items()}})
            what = 'the policy of the test series'
            if out.policy is not None and set(out.policy) != {'name', 'sha256'}:
                raise ValueError('the policy of a series is its name and its hash')
            for k, each in enumerate(out.signatures, 1):
                what = f'signature {k} of the test series'
                if each['phase'] not in PHASES or not each['by'] or set(each) - {'at_station'} != {
                        'phase', 'by', 'at', 'text', 'policy', 'envelope', 'terms', 'tests'}:
                    raise ValueError('a signature lacks who gave it, when, for what, or what it '
                                     'covered')
            what = 'the test series'
            for each in (out.envelope or {}).get('gauges', ()):
                if len(each['density']) != len(out.envelope['frequency']):
                    raise ValueError(f'the envelope has {count_of(len(each["density"]), "level")} '
                                     f'at '
                                     f'{each["dof"]} and {len(out.envelope["frequency"])} '
                                     'frequencies')
            keys = OLDER_KEYS if older else KEYS
            for k, test in enumerate(held['tests'], 1):
                what = f'test {k} of the test series'
                if set(test) != set(keys):
                    raise ValueError(f'the test {test.get("name")!r} lacks or adds '
                                     f'{", ".join(sorted(set(test) ^ set(keys)))}')
                test = {'module': '', 'start_mode': '', 'setup': None, 'recipes': [], **test}
                if test['module'] and test['module'] not in MODULES:
                    raise ValueError(f'the test {test["name"]!r} is run by {test["module"]!r}, '
                                     'which is no module')
                if test['setup'] is not None and set(test['setup']) != {'object', 'sha256'}:
                    raise ValueError(f'the setup of the test {test["name"]!r} is the object it is '
                                     'made from and its hash')
                out.tests.append({**copy.deepcopy(dict(test)), 'levels': _levels(
                    [(each['db'], each['duration_s']) for each in test['levels']]),
                    'recipes': _recipes(test['recipes'])})
            names = [test['name'] for test in out.tests]
            what = 'the name of a test'
            if len(set(names)) != len(names):
                raise ValueError('two tests of the series have one name')
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
            from ..io.refusals import form_words

            words = form_words(error, what)
            if words.startswith('the file '):
                words = 'the test series ' + words.removeprefix('the file ')
            raise ValueError(words) from None
        return out

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says, each setup by its own."""
        return shared_digest(self.as_dict())

    def __repr__(self) -> str:
        return f'TestSeries({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TestSeries):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    __hash__ = None                                      # type: ignore[assignment]


def _to_do(state: str) -> str:
    """What puts right one of the states of a test (`TestSeries.states`), as a refused signature
    says it."""
    if 'article model' in state:
        return ('take a check that reads current with Update Model Checks' if ' was ' in state else
                'tailor to the model there is, and take the last revision with Edit Test of Series')
    if 'recipe' in state:
        return 'name a recipe there is with Edit Test of Series'
    return 'take the last revision issued with Edit Test of Series'


def _form(older: bool) -> dict[str, Any]:
    """The form of a series in a file (`io.strict_json.of_form`)."""
    from ..io.strict_json import ABOVE_ZERO, ANY, FROM_ZERO, NUMBER, TEXT, Maybe, Number

    from_one = Number(least=1.0, whole=True)
    named = {'name': TEXT, 'sha256': TEXT}
    test = {'name': TEXT, 'event': TEXT, 'kind': TEXT,
            'specification': {**named, 'object': TEXT, 'revision': TEXT},
            'derivation': named, 'controls': [TEXT], 'axis': TEXT, 'control_law': TEXT,
            'levels': [{'db': NUMBER, 'duration_s': ABOVE_ZERO}], 'required_s': FROM_ZERO,
            'article_model': Maybe({'name': TEXT, 'model_hash': TEXT,
                                    'level': Number(least=0.0, whole=True)}),
            'pass_conditions': [TEXT], 'source': Maybe(TEXT), 'note': TEXT}
    if not older:
        test |= {'module': TEXT, 'start_mode': TEXT,
                 'setup': Maybe({'object': TEXT, 'sha256': TEXT}),
                 'recipes': [{'name': TEXT, 'version': from_one, 'digest': TEXT}]}
    given = {'phase': TEXT, 'by': TEXT, 'at': TEXT, 'text': TEXT}
    revision = {'test': TEXT, 'specification': TEXT, 'derivation': TEXT}
    envelope = {'policy': TEXT, 'frequency': [ABOVE_ZERO], 'revisions': [revision],
                'left_out': [{'test': TEXT, 'why': TEXT}],
                'gauges': [{'dof': TEXT, 'role': TEXT, 'density': [Maybe(FROM_ZERO)]}]}
    return {'format': TEXT, 'title': TEXT, 'notes': TEXT, 'environment': TEXT, 'created': TEXT,
            'software': TEXT, **{f'{name}?': TEXT for name in TERMS}, 'tests': [test],
            'policy?': Maybe(named), 'envelope?': Maybe(envelope),
            'signatures?': Maybe([given if older else {
                **given, 'at_station?': TEXT, 'policy': ANY, 'envelope': ANY, 'terms': {'*': TEXT},
                'tests': [{'name': TEXT, 'said': TEXT, '*': ANY}]}]),
            'earlier_signatures?': Maybe([given]),
            'chosen?': Maybe([{'operation': TEXT, 'test': TEXT, 'at': TEXT,
                               'chosen': {'*': ANY}}])}


def untailored(entry: Mapping[str, Any], revision: Mapping[str, Any], record: Any
               ) -> Mapping[str, Any] | None:
    """The issued revision of a specification that this one was tailored from,
    which is itself where it was not tailored. None for one tailored before
    anything was issued."""
    if not isinstance(record, DerivationRecord):
        return revision
    steps = record.steps
    at = next((k for k, step in enumerate(steps)
               if step['operation'] == 'project.attach_article_model'), None)
    if at is None:
        return revision
    made = {each['sha256'] for step in steps[:at] for each in step['produced']}
    return next((each for each in reversed(entry['revisions'])
                 if each is not revision and each['sha256'] in made), None)


def _tones_with(objects: Mapping[str, Any], name: str) -> bool:
    from ..io.seeds import issue_of

    issue = issue_of(objects, name)
    return issue is not None and issue['tones'] is not None


def modules_of(objects: Mapping[str, Any], test: Mapping[str, Any]) -> tuple[str, ...]:
    """The modules that can run a test, by its untailored specification
    (`core.series_setup.modules_for`)."""
    from .tailoring_classes import controls_of

    name = (test['setup'] or test['specification'])['object']
    made = objects.get(name)
    controls = controls_of(made) if isinstance(made, Psd) else list(dict.fromkeys(
        str(each) for each in getattr(made, 'response_dof', ())))
    return modules_for(made, controls, _tones_with(objects, name))


def _take_module(objects: Mapping[str, Any], test: dict[str, Any], module: str) -> None:
    """Put a module, '' for none yet, and the setup that goes with it in a
    test."""
    can = modules_of(objects, test)
    if module and module not in can:
        raise ValueError(f'{test["specification"]["name"]} is run by '
                         f'{" or ".join(MODULES[each] for each in can) or "no module"}, not '
                         f'{MODULES.get(module, repr(module))}')
    test['module'] = module
    test['setup'], made = None, _setup_from(objects, test)
    if module and made is not None:
        try:
            test['setup'] = {'object': made, 'sha256': shared_digest(
                setup_of(objects, made, module))}
        except ValueError:
            pass                                         # `no_setup` says why


def _setup_from(objects: Mapping[str, Any], test: Mapping[str, Any]) -> str | None:
    """The untailored specification a test's setup is made from, by name."""
    record = objects.get(test['derivation']['name'])
    held = test['specification']
    for life in objects.values():
        if isinstance(life, Environment):
            for entry in life.specifications:
                for revision in entry['revisions']:
                    if revision['specification'] == held['object']:
                        base = untailored(entry, revision, record)
                        return None if base is None else base['specification']
    return None


def no_setup(objects: Mapping[str, Any], test: Mapping[str, Any]) -> str:
    """Why a test has no setup; '' for one that has."""
    if test['setup'] is not None:
        return ''
    if not test['module']:
        return 'nobody has said which module runs it'
    made = _setup_from(objects, test)
    if made is None:
        return 'the specification it was tailored from was not issued'
    try:
        setup_of(objects, made, test['module'])
    except ValueError as error:
        return str(error)
    return 'its module was not chosen again since its specification could fill one'


def _recipes(held: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for each in held:
        if set(each) != {'name', 'version', 'digest'}:
            raise ValueError('a recipe is named by its name, version and digest')
        version = each['version']
        if isinstance(version, bool) or int(version) != version or version < 1:
            raise ValueError(f'the version of a recipe is a whole number from 1, not {version!r}')
        name = text(each['name']).strip()
        if not name:
            raise ValueError('a recipe has a name')
        out.append({'name': name, 'version': int(version), 'digest': text(each['digest']).strip()})
    if len({each['name'] for each in out}) != len(out):
        raise ValueError('a test names a recipe once')
    return out


def unresolved(recipes: Iterable[Mapping[str, Any]]) -> list[str]:
    """What of these recipes is not among those there are to judge with
    (`recipes.recipe.every`), in words."""
    from ..recipes.recipe import every

    recipes, out = list(recipes), []
    there = {(each.id, each.version): each.digest for each in every()} if recipes else {}
    for each in recipes:
        said = f'recipe {each["name"]} version {each["version"]}'
        digest = there.get((each['name'], each['version']))
        if digest is None:
            out.append(f'there is no {said}')
        elif digest != each['digest']:
            out.append(f'{said} is not the one the test names: its digest is another')
    return out


def tailored_to(objects: Mapping[str, Any], record: Any) -> dict[str, Any] | None:
    """The article model a derivation is tailored to, None for one that is not
    or whose model the project no longer has."""
    if not isinstance(record, DerivationRecord):
        return None
    for step in reversed(record.steps):
        if step['operation'] == 'project.attach_article_model':
            held = step['quality'][0]
            return next(({'name': name, 'model_hash': held['model_hash'], 'level': held['level']}
                         for name, model in objects.items() if isinstance(model, ArticleModel)
                         and model.model_hash == held['model_hash']), None)
    return None


def _model_of(objects: Mapping[str, Any], name: str, level: int | None) -> dict[str, Any]:
    model = objects.get(name)
    if not isinstance(model, ArticleModel):
        raise ValueError(f'the project has no article model {name!r}')  # noqa: TRY004
    if why := refresh_words(objects, name):
        raise ValueError(why)
    return {'name': name, 'model_hash': model.model_hash, 'level': model.level(level)}


def _levels(levels: Iterable[Sequence[float]]) -> list[dict[str, float]]:
    out = []
    for db, seconds in levels:
        db, seconds = float(db), float(seconds)
        if not (math.isfinite(db) and db <= 0.0):
            raise ValueError(f'a level is at or under the specification, 0 dB, not {db:g} dB')
        if not (math.isfinite(seconds) and seconds > 0.0):
            raise ValueError(f'the time at {db:g} dB is above zero, not {lasting(seconds)}')
        out.append({'db': db, 'duration_s': seconds})
    return out


def _said(said: Mapping[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(said) - set(SAID))
    if unknown:
        raise ValueError(f'a test does not take {", ".join(unknown)}')
    out: dict[str, Any] = {key: text(said[key]).strip()
                           for key in ('axis', 'control_law', 'note', 'start_mode') if key in said}
    if 'recipes' in said:
        out['recipes'] = _recipes(said['recipes'])
    if 'levels' in said:
        out['levels'] = _levels(said['levels'])
    if 'pass_conditions' in said:
        out['pass_conditions'] = [text(each).strip() for each in said['pass_conditions']
                                  if text(each).strip()]
    return out


def write(series: TestSeries, path: str | os.PathLike,
          objects: Mapping[str, Any] | None = None) -> str:
    """Write a series as JSON, and return where. Each setup is written whole,
    made again from `objects`, the project, which a series that names any
    needs.

    Raises
    ------
    ValueError
        When a setup cannot be made as the series names it."""
    from ..io.atomic import replacing

    held = series.as_dict()
    for test in held['tests']:
        if test['setup'] is not None:
            if objects is None:
                raise ValueError(f'{test["name"]} names its setup by hash; give the project to '
                                 'write it whole')
            test['setup']['content'] = series.untailored_setup(objects, test['name'])
    path = os.path.abspath(os.path.expanduser(os.fspath(path)))
    with replacing(path) as partial, open(partial, 'w', encoding='utf-8') as f:
        json.dump(held, f, ensure_ascii=False, indent=1, allow_nan=False)
        f.write('\n')
    return path


def read(path: str | os.PathLike) -> TestSeries:
    """Read a series `write` wrote. A setup that is not the one its hash names
    is refused; the series keeps the hash."""
    from ..io.refusals import form_words
    from ..io.strict_json import read as strictly

    held = strictly(path, kind='a test series')
    try:
        tests = held.get('tests') if isinstance(held, dict) else None
        for test in tests if isinstance(tests, list) else ():
            setup = test.get('setup') if isinstance(test, dict) else None
            if isinstance(setup, dict) and shared_digest(setup.pop('content', None)) \
                    != setup.get('sha256'):
                raise ValueError(f'the setup of {test.get("name")!r} is not whole, or not the one '
                                 'its hash names')
        return TestSeries.from_dict(held)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f'{os.path.basename(os.fspath(path))}: '
                         + form_words(error, 'a setup of the test series')) from None
