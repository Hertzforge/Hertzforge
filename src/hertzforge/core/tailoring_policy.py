"""What a person allows a tailoring to change, signed by name.

A tailoring is of one of four classes, and a policy sets each to a state:

- `feasibility`: nothing in the specification. Which gauges it is controlled
  at, and whether the station and the gauges can take it.
- `notches`: the reference lowered in a band, or a limit channel added.
- `reference`: for several shakers, the cross terms a specification left open
  and a banded one written on lines.
- `reshape`: the level at the control points, from the measured response.

`not_allowed` is for nobody while the policy is worked by; `with_person` lets
an agent prepare it, and it waits for a person's approval; `without_person`
lets an agent do it inside the bounds the class states. A class that states no
bounds leaves nothing to do without a person, and a class a policy does not
state is not allowed. Reshaping takes a person always,
so a policy cannot say otherwise. The law that makes several controls one
level is named for each test in its series and no class changes it; nor does
any change the margin, the duration or the statistics.

**The file.** `{"format": "hertzforge-tailoring-policy/3", "by", "at",
"basis", "classes"}`, and in `classes`, beside each `state`:

- `feasibility`: `gauges`, those a control set may be chosen from;
  `response_share` and `drive_share`, the most of a gauge's limit and of the
  station's that may be predicted;
- `notches`: `bands`, each `{"low", "high", "owner", "limit_channel",
  "deepest_db", "widest_octaves", "basis"}`, `high` null for every frequency
  above and `limit_channel` null where no gauge enforces the notch; `most`,
  how many notches, null for any number; `never`, bands none may reach into;
- `reference`: `bands`, each `{"low", "high", "coherence", "phase_deg"}`, the
  lowest and highest ordinary coherence and phase a filled cross term may have;
- `reshape`: `gauges`, those to be matched, and `bands`, each `{"low", "high",
  "up_db", "down_db"}`.

`at_station`, beside `by`, is the person the station had when somebody signed under another name.

`two_people`, beside `classes`, says who may give the two signatures of a
series under the policy: `required`, two people, so a second signature under
the name of the first is refused (`TestSeries.sign`), and one in a file does
not count (`TestSeries.one_name`); or `not_required`, one person may give both.
A policy that leaves it out is read as `required` (`TailoringPolicy.signers`),
and is hashed and written without it, as it was signed.

A member not named here is refused and never dropped: what is signed is held to
whole, or not taken. Its hash (`TailoringPolicy.sha256`) is over all of it, in the canonical form
of an article model's header, so a program that holds a tailored setup to the
policy can work it out for itself.

Two earlier forms are still read. `/2` says the same as `/3` and was hashed
another way. `/1`, one set of bounds for a whole specification, is read as
class 2 bounds on every band, with nothing allowed of the other classes. Either
keeps its form and its hash when it is written again, so a derivation or a
series that names it finds it as it was; but who signed it signed another hash, so it is signed again before
a series is signed under it (`TailoringPolicy.signed_earlier`).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from .brought_in import WAITS, waits
from .canonical import digest, now, shared_digest, text
from .person_name import named, same_name
from .ranges import hertz, low_to_high
from .wording import Needs, count_of

POLICY_FORMAT = 'hertzforge-tailoring-policy/3'
#: the same members, hashed another way; and one set of bounds for the whole
#: specification. Both are still read
SECOND_FORMAT = 'hertzforge-tailoring-policy/2'
OLDER_FORMAT = 'hertzforge-tailoring-policy/1'
#: what is said of a signature given on an earlier form
SIGN_AGAIN = 'signed under an earlier format; sign again'

STATES = ('not_allowed', 'with_person', 'without_person')
SAID = {'not_allowed': 'not allowed', 'with_person': 'with a person',
        'without_person': 'without a person inside its bounds'}
#: the classes, each with its title and what it is until a policy says: nothing is allowed
CLASSES: dict[str, tuple[str, dict[str, Any]]] = {
    'feasibility': ('Feasibility and Drive', {
        'state': 'not_allowed', 'gauges': [], 'response_share': 1.0, 'drive_share': 1.0}),
    'notches': ('Notches and Response Limits', {
        'state': 'not_allowed', 'bands': [], 'most': None, 'never': []}),
    'reference': ('Multi-Shaker Reference', {'state': 'not_allowed', 'bands': []}),
    'reshape': ('Reshaping the Levels', {'state': 'not_allowed', 'gauges': [], 'bands': []})}

#: what each class changes, in a sentence, for whoever signs
CLASS_SAID = {
    'feasibility': 'Choosing which gauges the test is controlled at, and checking that the station '
                   'can drive it; no level changes.',
    'notches': 'Lowering the levels in a narrow band where a resonance of the test article would '
               'take a gauge over its limit; no level rises.',
    'reference': 'Filling in how the shakers of a multi-shaker test move together, their coherence '
                 'and phase, where the specification leaves it open; no level changes.',
    'reshape': 'Raising or lowering the levels at the controls so that the gauges named have the '
               'response measured in the field.'}

#: who gives the two signatures of a series, as a policy says it, and in the words it is signed in,
#: which are agreed with the runner of a series and are the same there
TWO_PEOPLE = {
    'required': 'The two signatures are given by two people. A second signature under the name of '
                'the first is refused. Names are compared as they are typed, without regard to '
                'capitals or spaces around them; a typed name is a person\'s statement and no '
                'proof of who typed it.',
    'not_required': 'One person may give both signatures. When the names are the same, the record, '
                    'the board and the report say that both signatures are by the same person.'}
#: what a policy that does not say is read as
UNSAID = 'required'
#: what a policy holds in each form of the file; `two_people` came with no form of its own, so a
#: file may lack it
_MEMBERS = ('format', 'by', 'at', 'basis', 'classes', 'two_people', 'at_station')
_OLDEST_MEMBERS = ('format', 'by', 'at', 'basis', 'deepest_db', 'widest_octaves', 'most', 'never')

#: what is over a bound by no more than this, as a ratio, is rounding
ROUNDING = 1e-6
#: a level changed by no more than this, in dB, is not changed. This project's
#: own
UNCHANGED_DB = 0.01


def _number(value: Any, what: str) -> float:
    value = float(value)
    if not (math.isfinite(value) and value >= 0.0):
        raise ValueError(f'the {what} is a number not under zero, not {value:g}')
    return value


def _band(low: Any, high: Any, open_above: bool = False) -> tuple[float, float | None]:
    low = float(low)
    if high is None and open_above and low >= 0.0:
        return low, None
    high = float(high)
    if not (math.isfinite(high) and 0.0 <= low < high):
        raise ValueError(f'{hertz(low, high)} is not a band')
    return low, high


def _span(value: Sequence[float], what: str, least: float, most: float) -> list[float]:
    low, high = (float(each) for each in value)
    if not least <= low <= high <= most:
        raise ValueError(f'the {what} is from {least:g} to {most:g}, the lower first, not '
                         f'{low:g} to {high:g}')
    return [low, high]


def _only(held: Mapping[str, Any], keys: Iterable[str], what: str) -> None:
    if set(held) != set(keys):
        raise ValueError(f'{what} lacks or adds {", ".join(sorted(set(held) ^ set(keys)))}')


def _known(held: Mapping[str, Any], keys: Iterable[str]) -> None:
    """Refuse a policy with a member this reader has no meaning for."""
    unknown = sorted(set(held) - set(keys))
    if unknown:
        raise ValueError(
            f'the policy also states {", ".join(map(repr, unknown))}, which this version of '
            'Hertzforge does not know and so cannot hold a tailoring to: open it in the version '
            'that wrote it, or have a person sign one without it with Sign Tailoring Policy')


def _gauges(names: Any) -> list[str]:
    if isinstance(names, str):
        raise ValueError(f'the gauges are a list, not {names!r}')  # noqa: TRY004
    return list(dict.fromkeys(text(name).strip() for name in names))


def _notches(held: Mapping[str, Any]) -> dict[str, Any]:
    bands = []
    for each in held['bands']:
        _only(each, ('low', 'high', 'owner', 'limit_channel', 'deepest_db', 'widest_octaves',
                     'basis'), 'a band notches are agreed in')
        low, high = _band(each['low'], each['high'], open_above=True)
        owner = text(each['owner'] or '').strip()
        if not owner:
            raise ValueError(f'the band notches are agreed in from {hertz(low)} names no owner')
        bands.append({'low': low, 'high': high, 'owner': owner,
                      'limit_channel': text(each['limit_channel'] or '').strip() or None,
                      'deepest_db': _number(each['deepest_db'], 'deepest notch'),
                      'widest_octaves': _number(each['widest_octaves'], 'widest notch'),
                      'basis': text(each['basis'] or '').strip()})
    most = held['most']
    if most is not None and (isinstance(most, bool) or int(most) != most or most < 0):
        raise ValueError(f'the most notches is a whole number not under zero, not {most}')
    return {'bands': sorted(bands, key=lambda each: each['low']),
            'most': None if most is None else int(most),
            'never': sorted(list(_band(low, high)) for low, high in held['never'])}


def _class(name: str, held: Mapping[str, Any]) -> dict[str, Any]:
    """`_checked`, with a part that is missing or in another form refused in
    words that name the class."""
    try:
        return _checked(name, held)
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
        from ..io.refusals import form_words

        raise ValueError(form_words(error, CLASSES[name][0])) from None


def _checked(name: str, held: Mapping[str, Any]) -> dict[str, Any]:
    """One class, checked, whole."""
    title, default = CLASSES[name]
    unknown = set(held) - set(default)
    if unknown:
        raise ValueError(f'{title} does not state {", ".join(sorted(unknown))}')
    if held and 'state' not in held:
        raise ValueError(f'{title} has bounds and does not say whether it is allowed: state one of '
                         f'{", ".join(STATES)}')
    held = {**copy.deepcopy(default), **held}
    if held['state'] not in STATES:
        raise ValueError(f'{title} is one of {", ".join(STATES)}, not {held["state"]!r}')
    out: dict[str, Any] = {'state': held['state']}
    if name == 'notches':
        return {**out, **_notches(held)}
    if 'gauges' in held:
        out['gauges'] = _gauges(held['gauges'])
    if name == 'feasibility':
        return {**out, **{key: _number(held[key], f'{key.split("_")[0]} share')
                          for key in ('response_share', 'drive_share')}}
    out['bands'] = []
    for each in held['bands']:
        keys = ('coherence', 'phase_deg') if name == 'reference' else ('up_db', 'down_db')
        _only(each, ('low', 'high', *keys), f'a band of {title}')
        low, high = _band(each['low'], each['high'])
        out['bands'].append({'low': low, 'high': high, **(
            {'coherence': _span(each['coherence'], 'coherence', 0.0, 1.0),
             'phase_deg': _span(each['phase_deg'], 'phase in degrees', -180.0, 180.0)}
            if name == 'reference' else
            {'up_db': _number(each['up_db'], 'greatest change up'),
             'down_db': _number(each['down_db'], 'greatest change down')})})
    out['bands'].sort(key=lambda each: each['low'])
    if name == 'reshape' and out['state'] == 'without_person':
        raise ValueError('the levels are reshaped only with a person, so a policy does not allow '
                         'it without one')
    return out


def _form(oldest: bool) -> dict[str, Any]:
    """The form of a policy in a file (`io.strict_json.of_form`); what a class
    states, and which class states it, is `_class`'s to say."""
    from ..io.strict_json import NUMBER, TEXT, Maybe

    signed = {'by': TEXT, 'at': TEXT, 'basis': TEXT, 'two_people?': TEXT, 'at_station?': TEXT}
    if oldest:
        return {**signed, 'deepest_db': Maybe(NUMBER), 'widest_octaves': Maybe(NUMBER),
                'most': Maybe(NUMBER), 'never': [[NUMBER]]}
    band = {'low?': NUMBER, 'high?': Maybe(NUMBER), 'owner?': TEXT, 'basis?': TEXT,
            'limit_channel?': Maybe(TEXT),
            **{f'{name}?': NUMBER for name in ('deepest_db', 'widest_octaves', 'up_db',
                                               'down_db')},
            'coherence?': [NUMBER], 'phase_deg?': [NUMBER]}
    return {**signed, 'classes': {'*': {
        'state?': TEXT, 'gauges?': [TEXT], 'bands?': [band], 'never?': [[NUMBER]],
        'most?': Maybe(NUMBER), 'response_share?': NUMBER, 'drive_share?': NUMBER}}}


class TailoringPolicy:
    """What a person allows a tailoring to change; the module text gives the
    classes and the file.

    Parameters
    ----------
    by : str
        The person who signs it.
    deepest_db, widest_octaves : float, optional
        The deepest notch, in dB of spectral density, and the widest, in
        octaves between its outer edges, at every frequency: one band of
        class 2, whose owner is who signs. Both or neither. They state that
        class: a notch inside them is allowed without a person unless
        `classes` says otherwise.
    most : int, optional
        How many notches in one specification; any number when omitted.
    never : iterable of (float, float), optional
        The bands, in Hz, no notch may reach into.
    basis : str, optional
        What the limits rest on, in the person's words.
    at : str, optional
        When it was signed; now when omitted.
    classes : mapping, optional
        What it says of each class, as the file holds it. A class left out is
        not allowed; one with any bound says its `state`.
    two_people : str, optional
        Who may give the two signatures of a series: one of `TWO_PEOPLE`.
        Not stated when omitted, which is read as `required`.
    at_station : str, optional
        The person at the station when it was signed, where that is not `by`.
    """

    def __init__(self, by: str, deepest_db: float | None = None,
                 widest_octaves: float | None = None, most: int | None = None,
                 never: Iterable[Sequence[float]] = (), basis: str = '',
                 at: str | None = None, *,
                 classes: Mapping[str, Mapping[str, Any]] | None = None,
                 two_people: str | None = None, at_station: str = '') -> None:
        self.by: str = named(by, 'a tailoring policy names the person who signs it')
        self.basis: str = text(basis or '').strip()
        self.at: str = now() if at is None else text(at)
        if two_people is not None and two_people not in TWO_PEOPLE:
            raise ValueError('whether two people give the two signatures of a series is one of '
                             f'{", ".join(TWO_PEOPLE)}, not {two_people!r}')
        self.at_station: str = '' if same_name(at_station, self.by) else text(at_station).strip()
        #: as it was stated, None where it was not; what it is held to is `signers`
        self.two_people: str | None = two_people
        given = {name: dict(held) for name, held in (classes or {}).items()}
        unknown = set(given) - set(CLASSES)
        if unknown:
            raise ValueError(f'there is no class of tailoring {", ".join(sorted(unknown))}')
        for name, held in given.items():
            if 'state' not in held:
                raise ValueError(f'{CLASSES[name][0]} does not say whether it is allowed: state '
                                 f'one of {", ".join(STATES)}, or leave the class out')
        notches = given.setdefault('notches', {})
        if (deepest_db is None) != (widest_octaves is None):
            raise Needs('a notch is bounded in depth and in width',
                        'deepest_db' if deepest_db is None else 'widest_octaves')
        if deepest_db is not None:
            notches['bands'] = [*notches.get('bands', ()), {
                'low': 0.0, 'high': None, 'owner': self.by, 'limit_channel': None,
                'deepest_db': deepest_db, 'widest_octaves': widest_octaves, 'basis': self.basis}]
            notches.setdefault('state', 'without_person')
        if most is not None:
            notches['most'] = most
        never = list(never)
        if never:
            notches['never'] = never
        self.classes: dict[str, dict[str, Any]] = {
            name: _class(name, given.get(name, {})) for name in CLASSES}
        self._older: dict[str, Any] | None = None
        #: how it came by import (`core.brought_in`), not part of what it says; None for one made here
        self.brought: dict[str, Any] | None = None
        from ..io.strict_json import SHARED, holdable

        # what no file could give back is refused before anything is signed
        holdable(self.as_dict(), SHARED)

    # ---- what it allows ----------------------------------------------------

    @property
    def signers(self) -> str:
        """Who may give the two signatures of a series, one of `TWO_PEOPLE`."""
        return UNSAID if self.two_people is None else self.two_people

    def state(self, name: str) -> str:
        """The state of a class, one of `STATES`."""
        return self.classes[name]['state']

    @property
    def never(self) -> list[tuple[float, float]]:
        """The bands no notch may reach into."""
        return [(low, high) for low, high in self.classes['notches']['never']]

    def refuses(self, notches: Sequence[Any]) -> list[str]:
        """What of these notches (`core.tailoring.Notch`) is outside the
        policy, in words; empty when all of them are inside it. A notch is
        inside when one agreed band holds all of it, at its depth and
        width."""
        held, out = self.classes['notches'], []
        if held['most'] is not None and len(notches) > held['most']:
            out.append(f'{count_of(len(notches), "notch", "notches")}, and the policy allows '
                       f'{held["most"]}')
        for notch in notches:
            said = f'the notch at {hertz(notch.start, notch.stop)}'
            why = [self._too_much(each, notch, said) for each in held['bands']
                   if each['low'] <= notch.start and (each['high'] is None
                                                      or notch.stop <= each['high'])]
            if not why:
                out.append(f'{said} is not inside a band the policy agrees notches in')
            else:
                out += min(why, key=len)
            out += [f'{said} reaches into {hertz(low, high)}, where the policy '
                    'allows none'
                    for low, high in held['never'] if notch.start < high and notch.stop > low]
        return out

    @staticmethod
    def _too_much(band: Mapping[str, Any], notch: Any, said: str) -> list[str]:
        out = []
        if notch.depth_db > band['deepest_db'] * (1.0 + ROUNDING):
            out.append(f'{said} is {notch.depth_db:.2f} dB deep, and the policy allows '
                       f'{band["deepest_db"]:g} dB')
        if notch.octaves > band['widest_octaves'] * (1.0 + ROUNDING):
            out.append(f'{said} is {notch.octaves:.3f} octaves wide, and the policy allows '
                       f'{band["widest_octaves"]:g}')
        return out

    def refuses_cross_terms(self, frequency: np.ndarray, coherence: np.ndarray,
                            phase_deg: np.ndarray) -> list[str]:
        """What of these cross terms, lines by pairs, is outside the bounds of
        class 3, in words."""
        inside = np.zeros(len(frequency), dtype=bool)
        within = np.zeros(len(frequency), dtype=bool)
        for band in self.classes['reference']['bands']:
            here = (frequency >= band['low']) & (frequency <= band['high'])
            (least, most), (first, last) = band['coherence'], band['phase_deg']
            good = ((coherence >= least - ROUNDING) & (coherence <= most + ROUNDING)
                    & (((phase_deg >= first - ROUNDING) & (phase_deg <= last + ROUNDING))
                       | (coherence <= ROUNDING))).all(axis=1)
            inside |= here
            within |= here & good
        return _lines_outside(frequency, inside, within, 'the cross terms',
                              'states no bounds for them', 'coherence or phase is outside its bounds')

    def refuses_change(self, frequency: np.ndarray, change_db: np.ndarray) -> list[str]:
        """What of this change in level, lines by records in dB, is outside
        the bounds of class 4, in words. A line not changed is inside."""
        still = (np.abs(change_db) <= UNCHANGED_DB).all(axis=1)
        inside, within = still.copy(), still.copy()
        for band in self.classes['reshape']['bands']:
            here = (frequency >= band['low']) & (frequency <= band['high'])
            inside |= here
            within |= here & ((change_db <= band['up_db'] + ROUNDING)
                              & (change_db >= -band['down_db'] - ROUNDING)).all(axis=1)
        out = _lines_outside(frequency, inside, within, 'the level', 'allows no change',
                             'change is over its bound')
        if out:
            line, record = np.unravel_index(int(np.argmax(np.abs(change_db))), change_db.shape)
            out[-1] += f'; the largest is {change_db[line, record]:+.2f} dB at {hertz(frequency[line])}'
        return out

    def raised_db(self, frequency: np.ndarray) -> np.ndarray:
        """The most the policy lets a level rise at each frequency, in dB:
        class 4's bound up, and nothing where that class is not allowed. No
        other class raises a level."""
        out = np.zeros(len(frequency))
        if self.state('reshape') != 'not_allowed':
            for band in self.classes['reshape']['bands']:
                here = (frequency >= band['low']) & (frequency <= band['high'])
                out[here] = np.maximum(out[here], band['up_db'])
        return out

    # ---- as a file ---------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """The policy as JSON holds it, in the form it was read in."""
        if self._older is not None:
            return copy.deepcopy(self._older)
        return copy.deepcopy({'format': POLICY_FORMAT, 'by': self.by, 'at': self.at,
                              'basis': self.basis, 'classes': self.classes,
                              **({} if self.two_people is None else
                                 {'two_people': self.two_people}),
                              **({'at_station': self.at_station} if self.at_station else {})})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> TailoringPolicy:
        """The policy `as_dict` wrote, or one of an earlier form."""
        said = held.get('format') if isinstance(held, Mapping) else None
        if said not in (POLICY_FORMAT, SECOND_FORMAT, OLDER_FORMAT):
            raise ValueError(f'this is not a {POLICY_FORMAT} policy'
                             + (f'; it says {said!r}' if said else ''))
        from ..io.strict_json import SHARED, holdable, of_form

        try:
            holdable(held, SHARED)
            _known(held, _OLDEST_MEMBERS if said == OLDER_FORMAT else _MEMBERS)
            of_form(held, _form(said == OLDER_FORMAT))
            if said == OLDER_FORMAT:
                out = cls(held['by'], held['deepest_db'], held['widest_octaves'], held['most'],
                          held['never'], held['basis'], held['at'])
                out.by = held['by']
                out._older = copy.deepcopy(dict(held))
                return out
            _only(held['classes'], CLASSES, 'the policy')
            out = cls(held['by'], basis=held['basis'], at=held['at'], classes=held['classes'],
                      **{key: held[key] for key in ('two_people', 'at_station') if key in held})
            out.by = held['by']                  # as it was hashed, however it is spelled
            if said == SECOND_FORMAT:
                out._older = copy.deepcopy(dict(held))
            return out
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
            from ..io.refusals import form_words

            raise ValueError(form_words(error, 'the policy')) from None

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says and who signed it. One held in an
        earlier form keeps the hash that form had."""
        return shared_digest(self.as_dict()) if self._older is None else digest(self._older)

    @property
    def signed_earlier(self) -> bool:
        """Whether it was signed under an earlier form of the file, which its
        signature does not carry over from."""
        return self._older is not None

    @property
    def not_standing(self) -> str:
        """Why its signature does not stand, in words; '' where it does. A
        policy whose signature does not stand holds nothing: it allows an
        agent nothing, and nothing is judged by it. One nobody signed cannot
        be made."""
        return SIGN_AGAIN if self.signed_earlier else WAITS if waits(self) else ''

    def says(self, name: str) -> str:
        """What it says of one class, in words."""
        held = self.classes[name]
        out = [SAID[held['state']]]
        if held['state'] == 'not_allowed':
            return out[0]
        if 'gauges' in held:
            out.append(('gauges ' if name == 'reshape' else 'controls from ')
                       + (', '.join(held['gauges']) or 'none named'))
        if name == 'feasibility':
            out.append(f'up to {held["response_share"]:.0%} of a gauge\'s limit and '
                       f'{held["drive_share"]:.0%} of the station\'s')
            return '; '.join(out)
        if name == 'notches' and held['most'] is not None:
            out.append(f'up to {held["most"]} notch{"es" * (held["most"] != 1)}')
        # a notch is inside where any one band holds it, so one that allows none is said last, of
        # what the others leave
        bands = held['bands'] if name != 'notches' else sorted(
            held['bands'], key=lambda each: not (each['deepest_db'] and each['widest_octaves']))
        for each in bands:
            band = ('at every frequency' if each['low'] == 0.0 and each['high'] is None else
                    f'{hertz(each["low"])} and up' if each['high'] is None else
                    f'{hertz(each["low"], each["high"])}')
            if name == 'notches':
                gauge, wide = each['limit_channel'], each['widest_octaves']
                if not (each['deepest_db'] and wide):
                    out.append(f'{"elsewhere" if len(bands) > 1 else band}: no notch')
                    continue
                out.append(f'{band}: up to {each["deepest_db"]:g} dB deep, up to {wide:g} '
                           f'octave{"s" * (wide != 1)} wide, owner {each["owner"]}, '
                           + (f'limit channel {gauge}' if gauge else 'no limit channel'))
            elif name == 'reference':
                (least, most), (first, last) = each['coherence'], each['phase_deg']
                out.append(f'{band}: coherence {low_to_high(least, most):g}, phase '
                           f'{low_to_high(first, last):g} '
                           'degrees')
            else:
                out.append(f'{band}: up {each["up_db"]:g} dB, down {each["down_db"]:g} dB')
        if name == 'notches' and bands and out[-1] != 'elsewhere: no notch' and not any(
                each['low'] == 0.0 and each['high'] is None for each in bands):
            out.append('elsewhere: no notch')
        if not held['bands']:
            out.append('no band stated, so every change waits for a person')
        if name == 'notches' and held['never']:
            out.append('none at ' + ', '.join(f'{hertz(low, high)}'
                                              for low, high in held['never']))
        return '; '.join(out)

    def permits(self) -> str:
        """Who may do each class of tailoring, in one or two sentences; the bounds
        of each are `says`."""
        def bounded(name: str) -> bool:
            return 'bands' not in self.classes[name] or bool(self.classes[name]['bands'])

        of = {state: [title for name, (title, _default) in CLASSES.items()
                      if self.state(name) == state and (state == 'not_allowed' or bounded(name))]
              for state in STATES}
        unbounded = [title for name, (title, _default) in CLASSES.items()
                     if self.state(name) != 'not_allowed' and not bounded(name)]
        out = [f'{said}: {", ".join(of[state])}' for state, said in (
            ('without_person', 'What an agent may do alone, inside the bounds below'),
            ('with_person', 'What an agent may prepare and a person approves'),
            ('not_allowed', 'What nobody may do under this policy')) if of[state]]
        if unbounded:
            out.append('Allowed, but with no bounds stated, so every change waits for a person: '
                       + ', '.join(unbounded))
        return '. '.join(out)

    def describe(self) -> str:
        """The policy in words."""
        return ('. '.join(f'{title}: {self.says(name)}' for name, (title, _default) in
                          CLASSES.items()) + f'. {TWO_PEOPLE[self.signers]} Signed by {self.by}')

    def __repr__(self) -> str:
        return f'TailoringPolicy({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TailoringPolicy):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    __hash__ = None                                      # type: ignore[assignment]


def _lines_outside(frequency: np.ndarray, inside: np.ndarray, within: np.ndarray, what: str,
                   unstated: str, over: str) -> list[str]:
    """Where lines are in no band, and where they are in one and outside its
    bounds, in words."""
    out = []
    for lines, said in ((~inside, f'the policy {unstated}'), (inside & ~within, over)):
        if lines.any():
            there = frequency[lines]
            out.append(f'{what} at {int(lines.sum())} of {count_of(len(frequency), "line")}, '
                       f'{hertz(there[0], there[-1])}: {said}')
    return out
