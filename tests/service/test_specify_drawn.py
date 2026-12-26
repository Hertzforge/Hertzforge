"""What Specify makes and reads is drawn: every view an operation answers with is one the schema
has, its curves in roles the program knows, and a sine level is shown as its curve."""

from __future__ import annotations

import pytest

from hertzforge.core.sine import SineLevel
from hertzforge.service.show import show

from .conftest import wire_views
from .specify_projects import OPERATIONS, _sine, asked
from .specify_states import ask


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_each_view_is_one_the_schema_has(op, tmp_path, validate):
    project, params = asked(op, tmp_path / 'spec.hforge')
    answer = ask(project, op, **params)
    assert answer.kind == 'ok', answer.said
    wire_views(answer.views, validate)


def test_a_sine_table_limit_and_profile_are_drawn_as_their_curves(validate):
    project, _names = _sine()
    levels = [name for name, obj in project.items() if isinstance(obj, SineLevel)]
    assert len(levels) >= 4
    for name in levels:
        (stage,) = show(project, [name], {}, None)['views']
        assert stage['view'] == 'waterfall' and len(stage['records']) == 1
        for picked in ({}, {name: [0]}):
            (plot,) = show(project, [name], picked, None, {'flat': True})['views']
            wire_views([plot], validate)
            (curve,) = plot['series']
            assert plot['x']['unit'] == 'Hz' and curve['role'] == 'measured'
            assert len(curve['x']) == project[name].abscissa.size
