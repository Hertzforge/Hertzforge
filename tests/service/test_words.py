"""The words of the action table and its forms: one name for an action, one form for a hint."""

from __future__ import annotations

import re

import pytest

from hertzforge.service import verbs
from hertzforge.service.server import Service

OPERATIONS = Service().operations


def _words(text: str) -> set[str]:
    # the row says Spec where its column is narrow, and the form spells it out
    return {'specification' if word == 'spec' else word
            for word in re.findall(r'[a-z]+', text.lower())}


@pytest.mark.parametrize('op_id', sorted(set(verbs.VERBS) & set(OPERATIONS)))
def test_a_form_opens_under_the_name_of_its_row(op_id):
    row, title = verbs.VERBS[op_id], OPERATIONS[op_id].title
    assert _words(row) <= _words(title), f'the row {row!r} opens {title!r}'


def _labels():
    return sorted({(op.id, param.label) for op in OPERATIONS.values() for param in op.params})


def test_an_empty_or_zero_field_says_what_it_means_one_way():
    """"(blank: all)" and "(0: as found)", so a reader knows the form of one from the next."""
    said = [(op_id, label) for op_id, label in _labels()
            if re.search(r'(blank|\b0) for |[(](blank|0) (?!of both|with from)', label)]
    assert said == []
    # the check read the labels it is about
    assert any('(blank: ' in label for _id, label in _labels())
    assert any('(0: ' in label for _id, label in _labels())


# units, symbols, and names written with a small letter wherever they are written
SMALL = ('dB', 'sTRAC', 'sdynpy', 'ν', 'ρ')


def test_a_choice_is_in_sentence_case():
    """Every choice of a form starts with a capital. A material keeps its catalog's name, and
    a length its unit."""
    small = sorted({(op.id, option.label) for op in OPERATIONS.values() for param in op.params
                    for option in param.options
                    if param.name not in ('material', 'unit')
                    and option.label[:1].islower() and not option.label.startswith(SMALL)})
    assert small == []


def test_a_field_shown_with_a_choice_names_a_choice_of_its_form():
    governed = 0
    for op in OPERATIONS.values():
        params = {param.name: param for param in op.params}
        for param in op.params:
            if param.shown_with is None:
                continue
            governor, *values = param.shown_with
            assert governor in params, f'{op.id}: {param.name} waits on {governor!r}'
            offered = [option.value for option in params[governor].options]
            if offered:
                assert set(values) <= set(offered), f'{op.id}: {param.name}'
                # shown with every choice, it would not need to say so
                assert set(values) != set(offered), f'{op.id}: {param.name}'
            governed += 1
    assert governed > 40


@pytest.mark.parametrize(('op_id', 'choice', 'value', 'shown', 'hidden'), [
    ('project.set_filter', 'kind', 'low-pass', {'high'}, {'low'}),
    ('project.set_filter', 'kind', 'high-pass', {'low'}, {'high'}),
    ('project.set_filter', 'kind', 'band-pass', {'low', 'high'}, set()),
    ('project.generate_signal', 'kind', 'random', {'duration', 'seed', 'low'},
     {'bursts', 'periods', 'peak', 'width', 'pulse_duration', 'tone'}),
    ('project.generate_signal', 'kind', 'pulse', {'peak', 'shape', 'pulse_duration'},
     {'width', 'seed', 'bursts', 'tone', 'level'}),
    ('project.derive_specification', 'statistic', 'mean_k', {'k', 'sigma_db'},
     {'coverage', 'confidence'}),
    ('project.drive_prediction', 'method', 'truncated', {'tolerance'}, {'weight'}),
])
def test_a_form_leaves_out_what_the_choice_made_does_not_read(op_id, choice, value, shown, hidden):
    asked = {param.name for param in OPERATIONS[op_id].params
             if param.shown_with is None
             or param.shown_with[0] != choice or value in param.shown_with[1:]}
    assert shown <= asked
    assert not hidden & asked
