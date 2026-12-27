"""How a profile is held to a limit of bands is one choice, on every form that fits one: said
before it is made, kept on the step, printed, and in what an acceptance is of. And a profile past
the overshoot wanted says so, with the count that would hold it."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.field_limit import field_limit, gather
from hertzforge.core.profile_shape import breakpoint_trade, overshoot
from hertzforge.report import derivation as told
from hertzforge.service import ops_specify, ops_specify_random, ops_spectra

from .test_specify_banded_area import banded  # noqa: F401 (a fixture)
from .test_specify_random import DERIVE, SHAPE, combine, last, make, run
from .test_specify_random import project as at_lines  # noqa: F401 (a fixture)
from .test_specify_trade import TRADE, rows_of, table

RULES = ('mean_square', 'steps')
FIELD = 'project.field_limit'
PRINTED = {'mean_square': "each band's mean square", 'steps': 'covers the steps'}


def findings(step):
    return [each for entry in step['quality'] for each in entry.get('findings', ())]


def under(project, spec, limit, rule):
    """How far a specification is under a limit read one way, in dB."""
    data = project[spec]
    return -overshoot((data.abscissa, np.abs(data.ordinate[0])), 0.0,
                      field_limit(gather(project[limit]), 'envelope'), band_rule=rule).lowest


@pytest.mark.parametrize('operation', [SHAPE, DERIVE, FIELD])
def test_the_form_says_what_each_reading_holds_and_costs(operation):
    every = {each.id: each for module in (ops_specify, ops_specify_random, ops_spectra)
             for each in module.OPERATIONS}
    (param,) = [each for each in every[operation].params if each.name == 'band_rule']
    assert param.default == 'mean_square'
    first, second = param.options
    assert (first.value, second.value) == RULES
    assert "program's default" in first.help and 'would add' in first.help
    assert 'never holds less area' in first.help
    assert 'more area' in second.help and 'breakpoints' in second.help
    assert not first.compared and not second.compared


@pytest.mark.parametrize('rule', [None, *RULES])
def test_shape_profile_keeps_the_reading_it_was_fitted_by(banded, rule):  # noqa: F811
    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    given = {} if rule is None else {'band_rule': rule}
    held = rule or 'mean_square'
    preview = run(banded, SHAPE, limit=limit, shape='lines', derivation='Record', **given)
    trade = breakpoint_trade(field_limit(gather(banded[limit]), 'envelope'), 3.0, 20,
                             band_rule=held)
    # the list ends at the count that holds the overshoot wanted
    rows = trade.rows[:trade.fewest - 1]
    # a row a count, one for a range of counts that are given the same profile
    listed = [row[2] for row in rows_of(table(preview, TRADE))
              for _count in range(int(row[0].split(' to ')[0]), int(row[0].split(' to ')[-1]) + 1)]
    assert listed == [f'{row.overshoot_db:.2f}' for row in rows]
    spec, _ = make(banded, SHAPE, limit=limit, shape='lines', derivation='Record',
                   max_breakpoints=12, **given)
    step = last(banded)
    assert under(banded, spec, limit, held) < 1e-5
    assert (under(banded, spec, limit, 'steps') < 1e-5) == (held == 'steps')
    assert [e['band_rule'] for e in step['quality'] if 'band_rule' in e] == [held]
    assert any(each['sets'].get('band_rule') == held for each in step['presets'])
    assert PRINTED[held] in step['note']
    accept_no_check(banded)
    banded.issue_derivation('Record', 'A. Person', specification=spec)
    said = dict(told.sheet(banded['Record'], banded['Life'], banded)['facts'])['Area added']
    assert PRINTED[held] in said


@pytest.mark.parametrize('rule', RULES)
def test_a_specification_derived_in_one_step_keeps_it_too(banded, rule):  # noqa: F811
    added, _ = make(banded, DERIVE, source='Bands', statistic='envelope', derivation='Record',
                    max_breakpoints=12, band_rule=rule)
    limit = field_limit(gather(banded['Bands']), 'envelope')
    data = banded[added]
    strip = overshoot((data.abscissa, np.abs(data.ordinate[0])), 0.0, limit, band_rule=rule)
    assert strip.lowest > -1e-5
    assert banded.provenance[added]['params']['band_rule'] == rule
    assert [e['band_rule'] for e in last(banded)['quality'] if 'band_rule' in e] == [rule]
    # worked out again from its recipe, it is the same
    before = np.array(data.ordinate)
    banded.refresh(added)
    np.testing.assert_allclose(banded[added].ordinate, before, rtol=1e-12)


@pytest.mark.parametrize('rule', RULES)
def test_field_limit_says_and_keeps_it(banded, rule):  # noqa: F811
    views = run(banded, FIELD, source='Bands', derivation='Record', band_rule=rule)
    rows = {row['label']: row['value'] for row in views[-1]['rows']}
    assert rows['Held by'] == {'mean_square': "Each band's mean square",
                               'steps': 'Cover the steps'}[rule]
    assert any(each['sets'].get('band_rule') == rule for each in last(banded)['presets'])


def test_over_a_limit_at_lines_there_is_nothing_to_say(at_lines):  # noqa: F811
    limit, _ = combine(at_lines)
    made = [make(at_lines, SHAPE, limit=limit, derivation='Record', shape='lines',
                 max_breakpoints=8, band_rule=rule)[0] for rule in RULES]
    np.testing.assert_array_equal(at_lines[made[0]].ordinate, at_lines[made[1]].ordinate)
    assert not any('band_rule' in each for each in last(at_lines)['quality'])
    assert 'mean square' not in last(at_lines)['note']


@pytest.mark.parametrize('operation', [SHAPE, DERIVE, FIELD])
def test_what_is_past_the_overshoot_says_how_far_and_what_would_hold_it(
        banded, operation):  # noqa: F811
    """Accepting it under one reading is not accepting it under the other."""
    from hertzforge.core.specify_findings import SpecifyFinding

    source = 'Bands'
    if operation == SHAPE:
        source, _ = make(banded, 'project.combine_sources', source='Bands',
                         statistic='envelope', derivation='Record')
    names = {}
    for rule in RULES:
        given = {'derivation': 'Record', 'max_breakpoints': 3, 'band_rule': rule}
        if operation == SHAPE:
            make(banded, SHAPE, limit=source, shape='lines', **given)
        else:
            run(banded, operation, source='Bands', statistic='envelope', **given)
        (found,) = [each for each in findings(last(banded)) if each['kind'] == 'profile_overshoot']
        limit = field_limit(gather(banded['Bands']), 'envelope')
        trade = breakpoint_trade(limit, 3.0, 40, band_rule=rule)
        assert found['measured'] == pytest.approx(trade.rows[1].overshoot_db, abs=1e-6)
        assert found['details']['needed'] == trade.fewest > 3
        assert f'{trade.fewest} keep within 3 dB' in found['effect']
        assert found['details']['band_rule'] == rule
        names[rule] = SpecifyFinding.from_dict(found).name
    assert 'mean square' in names['mean_square'] and 'steps' in names['steps']


def test_a_specification_that_holds_the_overshoot_has_no_such_finding(banded):  # noqa: F811
    make(banded, DERIVE, source='Bands', derivation='Record', max_breakpoints=12)
    assert not [each for each in findings(last(banded)) if each['kind'] == 'profile_overshoot']


DIP, BEST = 'may dip up to 3 dB under the quieter of the bands', 'not proven'
SKIPPED, SPLIT = 'were not moved one at a time', 'split halfway'


def words_of(step):
    return ' '.join([str(step['note']), *(str(note) for entry in step['quality']
                                          for note in entry.get('notes', ()))])


@pytest.mark.parametrize('rule', RULES)
@pytest.mark.parametrize('operation', [SHAPE, DERIVE, FIELD])
def test_the_step_says_the_dip_and_that_the_fit_is_not_proven_the_best(
        banded, operation, rule):  # noqa: F811
    given = {'band_rule': rule, 'max_breakpoints': 12, 'derivation': 'Record'}
    if operation == SHAPE:
        limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
        given |= {'limit': limit, 'shape': 'lines'}
    elif operation == DERIVE:
        given |= {'source': 'Bands', 'statistic': 'envelope'}
    else:
        given |= {'source': 'Bands', 'statistic': 'envelope'}
    make(banded, operation, **given)
    said = words_of(last(banded))
    assert (DIP in said) == (BEST in said) == (rule == 'mean_square')
    assert SKIPPED not in said and SPLIT not in said


def test_the_step_says_when_the_breakpoints_were_too_many_to_be_moved(
        banded, monkeypatch):  # noqa: F811
    from hertzforge.core import band_cover

    monkeypatch.setattr(band_cover, '_MOST_MOVED', 50)
    band_cover._fits_of.cache_clear()
    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    make(banded, SHAPE, limit=limit, shape='lines', derivation='Record', max_breakpoints=12)
    assert SKIPPED in words_of(last(banded))
    make(banded, DERIVE, source='Bands', statistic='envelope', derivation='Record',
         max_breakpoints=12)
    assert SKIPPED in words_of(last(banded))
    # those that cover the steps are found another way
    make(banded, SHAPE, limit=limit, shape='lines', derivation='Record', max_breakpoints=12,
         band_rule='steps')
    # shaped again, the step is made again in its place
    (shaped,) = [each for each in banded['Record'].steps if each['operation'] == SHAPE]
    assert shaped['params']['band_rule'] == 'steps' and SKIPPED not in words_of(shaped)
    band_cover._fits_of.cache_clear()


def test_the_step_says_which_band_was_split_halfway(banded):  # noqa: F811
    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    centers = banded[limit].abscissa
    k = int(np.argmin(np.abs(centers - 100.0)))
    low = float(centers[k] * 0.98)
    make(banded, SHAPE, limit=limit, shape='lines', derivation='Record', max_breakpoints=12,
         low=low, high=900.0)
    said = words_of(last(banded))
    assert SPLIT in said and f'{np.sqrt(low * centers[k]):.4g} Hz' in said
