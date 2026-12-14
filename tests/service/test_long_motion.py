"""A long record played on a geometry is sent as a page can hold it: the plot under the
animation thinned with its peaks kept, the animation at most `show.MOTION_VALUES` values,
and a zoomed plot's request answered with the plot alone. Sent whole, a 20-minute record of
12 channels was a 940 MB message, and the page that received it died."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from hertzforge.core.data import TimeHistory
from hertzforge.core.geometry import Geometry
from hertzforge.core.shapes import ShapeSet
from hertzforge.service import display_units, frames, projects, show
from hertzforge.service.server import Connection, Service

from .conftest import wire_views

RATE = 1000.0
SAMPLES = 60_000
#: where one sample stands far above the rest, on a sample the animation's stride leaves out
SPIKE = 30_001
DOFS = ['2Z+', '9Z+', '3Z+']


def _rows(nan_at: int | None = None) -> np.ndarray:
    rng = np.random.default_rng(4)
    rows = rng.standard_normal((len(DOFS), SAMPLES))
    rows[1, SPIKE] = 50.0
    if nan_at is not None:
        rows[0, nan_at] = np.nan
    return rows


def _connection(rows: np.ndarray, modal: bool = False):
    service = Service()
    connection = Connection(service, None)
    connection.project = projects.new({'title': 't'})
    # values as computed; the display system's inches would scale every length
    connection.units = display_units.DEFAULT
    project = connection.project.project
    geometry = Geometry(node_id=[7, 1, 2, 3, 4, 5, 6, 8, 9, 10],
                        node_xyz=[[float(k), 0, k % 3] for k in range(10)], length_unit='m')
    geometry.add_beams([1, 2, 3, 4])
    project.add('Measured', geometry)
    time = np.arange(rows.shape[1]) / RATE + 2.0       # a record that does not start at zero
    if modal:
        project.add('Modes', ShapeSet([5.0, 9.0, 14.0], [0.0, 0.0, 0.0], DOFS,
                                      [[1.0, 2.0, 0.5], [2.0, -1.0, 0.3], [0.2, 0.4, -1.0]]))
        project.add('Run', TimeHistory(time, rows, ['M1', 'M2', 'M3'], ordinate_dim='modal_length'))
    else:
        project.add('Run', TimeHistory(time, rows, DOFS, ordinate_dim='length'))
    return service, connection


def _shown(connection, modal: bool = False, span: dict | None = None) -> dict:
    params = {'objects': ['Measured', 'Run'] + (['Modes'] if modal else [])}
    if span is not None:
        params['span'] = span
    return asyncio.run(connection.project_request('project.show', params))


@pytest.fixture(params=[False, True], ids=['measured', 'modal'])
def modal(request):
    return request.param


def test_the_plot_under_an_animation_is_an_outline_that_keeps_its_peak(modal, validate):
    rows = _rows()
    service, connection = _connection(rows, modal)
    try:
        out = _shown(connection, modal)
    finally:
        service.close()
    plot = out['views'][1]
    wire_views(out['views'], validate)
    assert len(plot['series']) == len(DOFS)
    for series, row in zip(plot['series'], rows, strict=True):
        assert 64 <= len(series['x']) <= show.MOTION_TRACE_POINTS
        assert np.all(np.diff(series['x']) > 0)
        assert series['y'].max() == row.max() and series['y'].min() == row.min()
    spiked = plot['series'][1]
    assert spiked['x'][int(np.argmax(spiked['y']))] == pytest.approx(2.0 + SPIKE / RATE)
    # thinned, so the plot says how to ask for its samples again
    assert plot['span']['method'] == 'project.show' and plot['span']['view'] == 1


def test_an_animation_of_more_values_than_it_is_sent_plays_one_sample_in_a_few(
        modal, monkeypatch):
    monkeypatch.setattr(show, 'MOTION_VALUES', 40_000)
    rows = _rows()
    service, connection = _connection(rows, modal)
    try:
        out = _shown(connection, modal)
    finally:
        service.close()
    motion = out['views'][0]['motion']
    every = 5                                  # 180,000 values into 40,000
    assert SPIKE % every, 'the spike is on a sample left out, or the peak below checks nothing'
    assert motion['values'].shape == (len(DOFS), SAMPLES // every)
    assert motion['values'].size <= show.MOTION_VALUES
    np.testing.assert_array_equal(motion['values'], rows[:, ::every].astype(np.float32))
    assert motion['start'] == pytest.approx(2.0)
    assert motion['step'] == pytest.approx(every / RATE)
    assert f'the animation plays 1 sample in {every}: Run has 60,000 samples of 3 records' \
        in out['note']
    # the scale the motion is drawn to is the whole record's, the spike it skips included
    whole_service, whole = _connection(rows, modal)
    try:
        monkeypatch.setattr(show, 'MOTION_VALUES', rows.size)
        every_sample = _shown(whole, modal)
    finally:
        whole_service.close()
    assert motion['peak'] == every_sample['views'][0]['motion']['peak'] > 0
    assert 'the animation plays' not in every_sample['note']
    assert every_sample['views'][0]['motion']['values'].shape == rows.shape
    assert every_sample['views'][0]['motion']['step'] == pytest.approx(1 / RATE)


def test_a_record_at_the_limit_is_sent_whole_and_one_value_over_is_not(monkeypatch):
    rows = _rows()[:, :1000]
    for most, every in ((rows.size, 1), (rows.size - 1, 2)):
        monkeypatch.setattr(show, 'MOTION_VALUES', most)
        service, connection = _connection(rows)
        try:
            out = _shown(connection)
        finally:
            service.close()
        assert out['views'][0]['motion']['values'].shape[1] == -(-1000 // every)
        assert ('the animation plays' in out['note']) is (every > 1)


def test_a_zoomed_plot_gets_its_samples_and_no_animation(modal):
    rows = _rows()
    service, connection = _connection(rows, modal)
    low, high = 2.0 + (SPIKE - 40) / RATE, 2.0 + (SPIKE + 40) / RATE
    try:
        out = _shown(connection, modal, span={'low': low, 'high': high, 'points': 2000})
    finally:
        service.close()
    stage, plot = out['views']
    # the shell takes the plot from this answer and keeps the stage it has
    assert stage['view'] == 'shape3d' and 'motion' not in stage and 'link' not in stage
    time = np.arange(SAMPLES) / RATE + 2.0
    inside = (time >= low) & (time <= high)
    for series, row in zip(plot['series'], rows, strict=True):
        x, y = np.asarray(series['x']), np.asarray(series['y'])
        kept = (x >= low) & (x <= high)
        np.testing.assert_array_equal(x[kept], time[inside])
        np.testing.assert_array_equal(y[kept], row[inside])
    sent = len(frames.pack({'type': 'response', 'id': 1, 'result': {'views': out['views']}}))
    assert sent < 0.2 * rows.size * 8, 'the answer is a fraction of the record'


def test_a_short_record_is_drawn_and_played_sample_for_sample(modal):
    rows = _rows()[:, :500]
    service, connection = _connection(rows, modal)
    try:
        out = _shown(connection, modal)
    finally:
        service.close()
    stage, plot = out['views']
    np.testing.assert_array_equal(stage['motion']['values'], rows.astype(np.float32))
    for series, row in zip(plot['series'], rows, strict=True):
        np.testing.assert_array_equal(series['y'], row)
    assert 'span' not in plot and 'the animation plays' not in out['note']


def test_a_record_with_a_gap_or_a_dead_channel_still_plays():
    rows = _rows(nan_at=12_345)
    rows[2] = 0.0
    service, connection = _connection(rows)
    try:
        out = _shown(connection)
    finally:
        service.close()
    stage, plot = out['views']
    assert stage['motion']['values'].shape[0] == len(DOFS)
    assert not np.any(plot['series'][2]['y'])
    assert plot['series'][1]['y'].max() == 50.0
    assert np.isfinite(plot['series'][0]['y']).sum() >= len(plot['series'][0]['y']) - 1
