"""What a check of data or of a derived test found, in one shape.

Deriving a specification runs many checks: on field records
(`core.screening`), on measured shocks (`core.shock_environment`), on a
shortened test (`core.mission`) and on a record to be replicated
(`core.replication_condition`). Each returns a `SpecifyFinding`, so one
list, one screen and one record of what was decided can hold them all.

These are not the findings of a test report, which are deviations,
anomalies and nonconformances written in four parts (`core.findings`).
A `SpecifyFinding` is something to settle before a specification is made.

**Where.** Any combination of a record, a channel of it, spans of time in
seconds on the record's clock (`times`) and spans of frequency in Hz
(`bands`). An instant or a single frequency is a span whose ends are
equal. What is not said is not known or does not apply.

**How much.** One number, `measured`, in `unit`, with `measure` saying of
what, and `limit` in the same unit where it was held against one.
Anything further is in `details` by name.

**What to do.** `default_action` and `actions`, the others allowed, come
from one vocabulary (`ACTIONS`). `person_only` is True when no default
action settles the finding and a person must choose. The default is then
what stands until they do (a channel left out, a record looked at and not
used), and not an answer. A default of `'review'` is always such a
finding.

**How much it matters.** `severity` is one of `SEVERITIES`: it blocks an
issue until it is settled, it needs a look, or it is a note. One not given
follows from the rest (`severity_of`): a finding only a person can settle
blocks. The operation that records findings in a derivation puts them in its
step's quality (`core.derivation.DerivationRecord.append_step`), and
`core.derivation.open_findings` lists those still open. A person accepts one
by its `name`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from typing import Any, NamedTuple

import numpy as np

#: how many times or bands one finding lists; the count is in its
#: details and the mask holds them all. This project's own.
MOST_LISTED = 200

#: every action a finding can offer, and what it means
ACTIONS: dict[str, str] = {
    'mask': 'Leave out every frame the marked samples touch.',
    'keep': 'Use it as it is.',
    'review': 'Nothing is done until a person has looked.',
    'interpolate': 'Put a straight line in place of the marked samples.',
    'reject_channel': 'Leave the channel out for this record.',
    'reject_record': 'Leave the record out.',
    'state_interval': 'State the sample interval and read the times again.',
    'remove_mean': 'Take the mean out of the channel.',
    'detrend': 'Take a low-order polynomial out of the channel.',
    'high_pass': 'High-pass the channel, near ten over its length or at a '
                 'stated corner.',
    'split': 'Split the record into events of steady level.',
    'maximax': 'Take the highest short-time spectrum at each frequency.',
    'limit_band': 'Mark the bands near the noise floor not valid.',
    'overlap': 'Overlap the frames by half.',
    'shorten_frames': 'Use shorter frames, and coarser lines.',
    'drop_channel': 'Leave out the channel that costs the most frames.',
    'align': 'Shift the later channels back by the measured skew.',
    'drop_cross_terms': 'Keep the levels and drop the cross terms.',
    'state_velocity_change': 'State the velocity change the event had and '
                             'check again.',
    'lengthen_test': 'Give the test more time, which lowers its level.',
    'accept_excess': 'Accept the excess, with a reason and a name.',
    'choose_another_segment': 'Take another part of the record.',
    'scale': 'Play the record at a lower level.',
    'use_another_station': 'Run it on a station with more reach.',
    # combining, shaping and margins for a random event
    'add_records': 'Add records to the set.',
    'state_scatter': 'State a standard deviation in place of the one estimated.',
    'add_breakpoints': 'Allow more breakpoints.',
    # mission and damage
    'replicate': 'Specify the event by itself, by replication.',
    'fold_in': 'Fold the event into the Gaussian test, with a reason and a '
               'name.',
    'carry_on': 'Carry the spectrum on past both ends of its band.',
    'read_closer': 'Read the life at closer natural frequencies.',
    'shorten_test': 'Give the test less time, which raises its level.',
    # several shakers: a reference matrix, table coordinates, and mapping gauges to controls
    'none_there': 'Leave the cross terms there at none.',
    'accept_approximate': 'Take the nearest independent drives\' cross terms, by name.',
    'change_levels': 'Change the levels.',
    'change_setup': 'Change the setup the drives act through.',
    'hold_cap': 'Hold the levels at the cap.',
    'accept_unchecked': 'Accept, by name, that nothing checks it.',
    'add_gauges': 'Add gauges.',
    'specify_at_gauges': 'Specify at the gauges and not in table coordinates.',
    'leave_gauge_out': 'Leave the gauge out.',
    'accept_fit': 'Accept the fit, by name.',
    'leave_free': 'Leave the motion free.',
    'accept_by_name': 'Accept it by name.',
    'specify_resolved': 'Specify the motions that are resolved.',
    'accept_side_file': 'Accept that nothing enforces the ceiling, by name.',
    'use_random_module': 'Run it in the random module for several shakers.',
    'stop_model': 'Stop using the model there.',
    'map_first': 'Map each measured matrix to the control points, then derive the '
                 'reference there.',
}

#: how much a finding matters, worst first, and what each means
SEVERITIES: dict[str, str] = {
    'blocks': 'Blocks issue',
    'look': 'Needs a look',
    'note': 'Note',
}

#: the kinds whose severity does not follow from who can settle them. A
#: station that cannot run a specification does not make it wrong
SEVERITY_OF: dict[str, str] = {
    'pseudo_velocity': 'note',
    # a check before issue against one station (`core.specify_check`)
    'peak_force': 'look', 'peak_drive': 'look', 'target_missed': 'look',
    'notched': 'look', 'not_synthesized': 'look', 'cannot_check': 'look',
    # several shakers: what a reference rests on, said and not asked
    'rests_on_mapping': 'note', 'averages_inherited': 'note',
}

#: every kind of finding: its title, its default action, the others
#: allowed, and whether no default settles it. A check may narrow these
#: for one finding, as a gap too long to fill offers no fill.
KINDS: dict[str, tuple[str, str, tuple[str, ...], bool]] = {
    'gap': ('Lost samples', 'mask', ('interpolate',), False),
    'time_order': ('Times that cannot be read', 'reject_record',
                   ('state_interval',), True),
    'missing': ('Missing values', 'mask', ('interpolate',), False),
    'flat': ('Flat run', 'mask', ('keep',), False),
    'empty': ('No values', 'reject_channel', (), False),
    'dead': ('Dead channel', 'reject_channel', ('keep',), False),
    'level_outlier': ('Level unlike its neighbors', 'review',
                      ('keep', 'reject_channel'), True),
    'clipped': ('Clipping', 'mask', ('reject_channel',), False),
    'near_range': ('Peak near the range', 'review',
                   ('keep', 'reject_channel'), True),
    'beyond_range': ('Samples beyond the range', 'review',
                     ('keep', 'reject_channel'), True),
    'spike': ('Spikes', 'review', ('mask', 'interpolate', 'keep'), True),
    'offset': ('Offset', 'remove_mean', ('high_pass', 'keep'), False),
    'trend': ('Trend', 'detrend', ('high_pass', 'keep'), False),
    'kurtosis': ('High kurtosis', 'review',
                 ('mask', 'reject_channel', 'keep'), True),
    'unsteady': ('Level not steady', 'split', ('maximax', 'keep'), True),
    'noise_floor': ('Near the noise floor', 'limit_band',
                    ('reject_channel', 'keep'), False),
    'few_averages': ('Few averages', 'overlap',
                     ('shorten_frames', 'drop_channel', 'keep'), False),
    'skew': ('Skew between channels', 'align',
             ('drop_cross_terms', 'keep'), False),
    # a check failed on the record, so nothing about it is known
    'not_screened': ('Record not screened', 'review',
                     ('reject_record', 'keep'), True),
    'not_checked': ('Check not made', 'review',
                    ('keep', 'reject_channel'), True),
    # a measured shock
    'gap_in_pulse': ('Samples missing inside the event', 'reject_channel',
                     ('interpolate',), False),
    'flat_top': ('Flat top at the peak', 'reject_channel', ('keep',), True),
    'zero_shift': ('Zero shift', 'reject_channel', (), False),
    'net_velocity': ('Velocity that does not come back', 'reject_channel',
                     ('state_velocity_change',), True),
    'polarity': ('Positive and negative spectra apart', 'review',
                 ('keep', 'reject_channel'), True),
    'no_noise_reference': ('No quiet stretch to read noise from', 'review',
                           ('keep', 'reject_channel'), True),
    'pseudo_velocity': ('Pseudo-velocity over the severity line', 'keep',
                        (), False),
    # tones on a random floor, and a replication reference
    # (`service.ops_specify_tones`)
    'tones_undecided': ('Tones without a class', 'review', ('keep',), True),
    'floor_unbalanced': ('Floor and tones do not add up', 'review',
                         ('keep',), True),
    'reference_scaled': ('Reference not at its measured level', 'review',
                         ('keep', 'choose_another_segment',
                          'use_another_station'), True),
    # a shortened test
    'extreme_response_over_service': (
        'Extreme response over service', 'lengthen_test',
        ('accept_excess',), True),
    # a record against a station's limits; nothing is edited for the
    # user, since every way out changes what the article sees, or which
    # station it is run on
    'peak_acceleration': (
        'Peak acceleration over the limit', 'review',
        ('choose_another_segment', 'scale', 'use_another_station'), True),
    'peak_velocity': (
        'Peak velocity over the limit', 'review',
        ('choose_another_segment', 'high_pass', 'scale',
         'use_another_station'), True),
    'peak_displacement': (
        'Peak displacement over the limit', 'review',
        ('choose_another_segment', 'high_pass', 'scale',
         'use_another_station'), True),
    # a check before issue against one station (`core.specify_check`)
    'peak_force': ('Force over the rating', 'review',
                   ('scale', 'use_another_station'), True),
    'peak_drive': ('Drive over the limit', 'review',
                   ('scale', 'use_another_station'), True),
    'target_missed': ('Drives that do not reach the target', 'review',
                      ('use_another_station',), True),
    'notched': ('Limit channel over its profile', 'review', ('keep',), True),
    'not_synthesized': ('No pulse meets it', 'review',
                        ('use_another_station',), True),
    'cannot_check': ('Cannot check', 'review', ('keep',), True),
    # combining, shaping and margins for a random event
    'few_records': ('Fewer records than the limit needs', 'keep',
                    ('add_records', 'state_scatter'), False),
    'profile_overshoot': ('Profile higher over its limit than wanted', 'keep',
                          ('add_breakpoints',), False),
    'profile_under_limit': ('Profile below its limit', 'keep', (), False),
    # mission and damage (`core.mission`)
    'event_held_out': ('Event held out of the Gaussian test', 'replicate',
                       ('fold_in',), False),
    'test_over_caps': ('Level over the caps', 'lengthen_test',
                       ('accept_excess',), True),
    'damage_under_target': ('Less damage than asked for', 'carry_on',
                            ('read_closer', 'keep'), False),
    'level_below_service': ('Level below service', 'keep',
                            ('shorten_test',), False),
    'margins_stacked': ('Margins from more than one preset', 'review',
                        ('keep',), True),
    # any margin operation
    'margin_below_zero': ('Margin below zero', 'review', ('accept_excess',),
                          True),
    # several shakers: a reference matrix, table coordinates, and mapping gauges to controls
    'cross_terms_repaired': ('Cross terms repaired', 'keep', ('drop_cross_terms',), False),
    'pair_zeroed': ('Pair set to zero', 'keep', ('drop_cross_terms',), False),
    'cap_held': ('Held to the 3 dB cap', 'hold_cap', ('accept_excess',), False),
    'cap_lifted': ('Above the 3 dB cap, accepted', 'accept_excess', ('hold_cap',), False),
    'levels_out_of_reach': ('Levels independent drives cannot give', 'none_there',
                            ('accept_approximate', 'change_levels', 'change_setup'), True),
    'rigid_fit': ('Part not rigid', 'limit_band',
                  ('leave_gauge_out', 'specify_at_gauges', 'accept_fit'), True),
    'rigid_fit_unchecked': ('Rigid fit nothing checks', 'accept_unchecked',
                            ('add_gauges', 'specify_at_gauges'), True),
    'gauge_unchecked': ('Gauge nothing checks', 'accept_unchecked',
                        ('add_gauges', 'specify_at_gauges'), True),
    'motions_poorly_resolved': ('Motions poorly resolved', 'leave_free',
                                ('add_gauges', 'accept_by_name'), True),
    'motions_unresolved': ('Motions not resolved', 'specify_resolved', ('add_gauges',), False),
    'limit_in_side_file': ('Limited motion nothing enforces', 'accept_side_file',
                           ('leave_free',), True),
    'limits_refused_by_controller': ('Limited motions the controller will refuse', 'add_gauges',
                                     ('leave_free',), True),
    'transformation_reader': ('Transformation only the random module reads',
                              'use_random_module', ('specify_at_gauges',), False),
    'model_band_failed': ('Model fails its check', 'stop_model', ('add_gauges',), False),
    'model_band_in_part': ('Model checked in part', 'stop_model',
                           ('accept_by_name', 'add_gauges'), False),
    'model_band_unchecked': ('Model not checked', 'stop_model', ('add_gauges',), False),
    'model_limit': ('Model used up to a limit', 'stop_model', ('add_gauges',), False),
    'derived_before_mapping': ('Reference derived before its mapping', 'map_first',
                               ('accept_by_name',), False),
    'rests_on_mapping': ('Rests on a mapping through a model', 'keep', ('add_gauges',), False),
    'averages_inherited': ('Averages inherited through a mapping', 'keep', (), False),
    # tailoring to a measured model of the article (`core.tailoring`)
    'model_not_current': ('Article model not current', 'review', ('keep',), True),
    'model_band': ('Lines the article model does not hold', 'review', ('keep',), True),
    'outside_policy': ('Tailored outside the policy', 'review', ('keep',), True),
    'over_station': ('Over a station limit', 'use_another_station', ('keep',), False),
    'over_response': ('Response over its limit', 'keep', (), False),
}


def severity_of(kind: str, person_only: bool) -> str:
    """How much a finding matters when its check does not say: what
    `SEVERITY_OF` has for its kind, else that it blocks an issue when only a
    person can settle it, and needs a look when a default action does."""
    return SEVERITY_OF.get(kind, 'blocks' if person_only else 'look')


def plain(value: Any) -> Any:
    """`value` as JSON holds it: no numpy, no tuple, and None for a
    number that is not finite."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [plain(v) for v in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


@dataclass(frozen=True)
class SpecifyFinding:
    """One thing a check found, as plain data. The module text says what
    each part means.

    Attributes
    ----------
    kind : str
        One of `KINDS`.
    record : int
        Which record of those checked, counting from 0.
    record_name : str
        What the record is called.
    channel : int or None
        Which channel of the record; None for the record as a whole.
    channel_name : str
        What the channel is called.
    times : tuple of (float, float)
        Where in time, (start, stop) in seconds on the record's clock.
        At most `MOST_LISTED`; `details` then holds the count.
    bands : tuple of (float, float)
        Where in frequency, (low, high) in Hz.
    measured : float or None
        The size of it.
    unit : str
        Its unit, '' for a number without one.
    measure : str
        What `measured` is, in words that follow the unit.
    limit : float or None
        What it was held against, in `unit`.
    effect : str
        What it would do to the result, in a sentence.
    default_action : str
        What to do unless told otherwise, one of `ACTIONS`.
    actions : tuple of str
        The others allowed.
    person_only : bool
        Whether no default action settles it, so a person must choose.
    details : dict
        Further numbers, by name.
    severity : str
        One of `SEVERITIES`; `severity_of` when not given.
    """

    kind: str
    record: int = 0
    record_name: str = ''
    channel: int | None = None
    channel_name: str = ''
    times: tuple[tuple[float, float], ...] = ()
    bands: tuple[tuple[float, float], ...] = ()
    measured: float | None = None
    unit: str = ''
    measure: str = ''
    limit: float | None = None
    effect: str = ''
    default_action: str = ''
    actions: tuple[str, ...] = ()
    person_only: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    severity: str = ''

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f'unknown kind of finding {self.kind!r}')
        for action in (self.default_action, *self.actions):
            if action not in ACTIONS:
                raise ValueError(f'unknown action {action!r}')
        if self.default_action in self.actions:
            raise ValueError(f'{self.default_action!r} is the default and '
                             'is listed again among the other actions')
        if self.default_action == 'review' and not self.person_only:
            raise ValueError('a finding left for review is one only a '
                             'person can settle')
        if not self.severity:
            object.__setattr__(self, 'severity', severity_of(self.kind, self.person_only))
        if self.severity not in SEVERITIES:
            raise ValueError(f'a finding is one of {", ".join(SEVERITIES)}, '
                             f'not {self.severity!r}')

    @classmethod
    def of(cls, kind: str, **given: Any) -> SpecifyFinding:
        """A finding with its kind's own actions, unless `given`. A default
        given alone leaves the kind's other actions on offer."""
        if kind not in KINDS:
            raise ValueError(f'unknown kind of finding {kind!r}')
        _title, default, others, person = KINDS[kind]
        chosen = given.setdefault('default_action', default)
        given.setdefault('actions', tuple(
            a for a in (default, *others) if a != chosen))
        given.setdefault('person_only', person)
        given['details'] = plain(given.get('details', {}))
        return cls(kind, **given)

    @property
    def title(self) -> str:
        """The kind, in words."""
        return KINDS[self.kind][0]

    @property
    def _amount(self) -> str:
        """The finding without its effect: what, on what, and how much."""
        where = ', '.join(x for x in (self.record_name, self.channel_name) if x)
        said = f'{self.title}{f" ({where})" if where else ""}'
        if self.measured is not None:
            said += ': ' + ' '.join(x for x in (
                f'{self.measured:.4g}', self.unit, self.measure) if x)
            if self.limit is not None:
                said += f', against {self.limit:.4g}'
        return said

    @property
    def name(self) -> str:
        """What it is accepted by, on one line: what, where, how much to
        four figures, and its effect when nothing was measured. The same
        check on the same data gives the same name."""
        said = self._amount
        for spans, unit in ((self.times, 's'), (self.bands, 'Hz')):
            if spans:
                low, high = spans[0]
                more = len(spans) - 1
                said += (f', at {low:.6g}' + (f' to {high:.6g}' if high != low else '')
                         + f' {unit}' + (f' and {more} more' if more else ''))
        if self.measured is None and self.effect:
            said += f': {self.effect.rstrip(".")}'
        return ' '.join(said.split())

    def describe(self) -> str:
        """The finding in a line or two: what, where, how much, and what
        it would do."""
        return f'{self._amount}. {self.effect}'

    def as_dict(self) -> dict[str, Any]:
        """The finding as JSON holds it."""
        return {f.name: plain(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> SpecifyFinding:
        """The finding `as_dict` wrote."""
        values = dict(held)
        for name in ('times', 'bands'):
            values[name] = tuple((float(a), float(b))
                                 for a, b in values.get(name, ()))
        values['actions'] = tuple(values.get('actions', ()))
        return cls(**values)


class Suggestion(NamedTuple):
    """What to do about a list of findings.

    `actions` is the default action of each, in order. `person` holds the
    findings that no default settles.
    """

    actions: tuple[str, ...]
    person: tuple[SpecifyFinding, ...]


def suggest(findings: Sequence[SpecifyFinding]) -> Suggestion:
    """The default action for each finding, and the findings a person
    must choose for."""
    return Suggestion(tuple(f.default_action for f in findings),
                      tuple(f for f in findings if f.person_only))
