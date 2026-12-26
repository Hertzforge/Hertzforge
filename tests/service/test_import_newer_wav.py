"""A changed WAV put in place of one read at 50 g full scale, with full scale left blank: its shares
of full scale are not to be labeled g."""

from __future__ import annotations

import os
import time
from dataclasses import replace

import numpy as np
import pytest
from scipy.io import wavfile

from hertzforge import Project
from hertzforge.service import projects

from .specify_clients import Client


def test_shares_of_full_scale_are_not_given_the_unit_of_the_file_before(tmp_path):
    path = str(tmp_path / 'Run.wav')

    def written(peak):
        wavfile.write(path, 2048, np.full(2048, int(peak * 32767), dtype='int16'))
    written(0.5)
    client = Client(Project('P'))
    assert client.ask('project.import', path=path, full_scale='50 g').ok
    assert np.isclose(np.max(client.project['Run'].ordinate) / 9.80665, 25.0, rtol=1e-3)
    written(0.9)
    os.utime(path, (time.time() + 60, time.time() + 60))
    answer = client.ask('project.import', path=path, replaces=1, full_scale='')
    if answer.ok:                       # it may ask, or refuse, instead
        held = client.project['Run']
        assert held.ordinate_unit[0] is None or np.isclose(
            np.max(held.ordinate) / 9.80665, 45.0, rtol=1e-3), (
            f'{np.max(held.ordinate) / 9.80665:.3g} g, and the file holds 0.9 of full scale')


G = 9.80665


def written(path, *peaks):
    """A WAV of a constant share of full scale on each channel, newer than what was read of it."""
    wavfile.write(path, 2048, np.array([[round(peak * 32768) for peak in peaks]] * 64,
                                       dtype='int16'))
    later = time.time() + 60 * (1 + peaks[0])
    os.utime(path, (later, later))
    return str(path)


def sent(client, path, **more):
    answer = client.ask('project.import', path=path, **more)
    assert answer.ok, answer.said
    return answer.result


@pytest.mark.parametrize(('before', 'typed', 'levels', 'units'), [
    ('50 g', '', (45.0, 10.0), ('g', 'g')), ('50 g, 10 V', '', (45.0, 2.0), ('g', 'V')),
    ('50 g', '100 g', (90.0, 20.0), ('g', 'g')),
    ('', '', (0.9, 0.2), (None, None))])
def test_a_newer_wav_is_read_at_the_full_scale_it_had_or_the_one_typed(
        tmp_path, before, typed, levels, units):
    client = Client(Project('P'))
    path = written(tmp_path / 'Run.wav', 0.5, 0.5)
    sent(client, path, full_scale=before)
    if not before:                              # stated by hand, of numbers in no unit
        client.project['Run'].define_units('g')
    client = Client(Project.open(client.project.save(tmp_path / 'Kept.hforge')))
    written(path, 0.9, 0.2)
    ask = sent(client, path, replaces=projects.REPLACE)['ask']
    assert (ask['param'], ask['value']) == ('full_scale', before)
    assert (f'read at {before} full scale, as before' in ask['question']) == bool(before)
    held = sent(client, path, replaces=projects.REPLACE, full_scale=typed)
    run = client.project['Run']
    assert [unit or None for unit in run.ordinate_unit] == list(units)
    assert run.ordinate[:, 0] == pytest.approx(
        [level * (G if unit == 'g' else 1.0) for level, unit in zip(levels, units, strict=True)],
        rel=1e-4)
    said = f'Run.wav: read at {before} full scale, as before' in held.get('notes', ())
    assert said == (bool(before) and not typed)


def test_an_import_says_the_full_scale_a_wav_was_read_at(tmp_path):
    client = Client(Project('P'))
    path = written(tmp_path / 'Run.wav', 0.8, 0.8)
    assert 'Run.wav: read as 100 g full scale' in sent(client, path, full_scale='100 g')['notes']
    two = written(tmp_path / 'Two.wav', 0.8, 0.8)
    assert 'Two.wav: read as 100 g, 10 V full scale' in sent(
        client, two, full_scale='100 g, 10 V')['notes']
    bare = written(tmp_path / 'Bare.wav', 0.8, 0.8)
    assert not any('full scale' in note for note in sent(client, bare).get('notes', ()))


def test_a_wav_read_at_a_full_scale_the_project_does_not_hold_is_asked_for_it(tmp_path):
    """As a project saved before the index had it."""
    client = Client(Project('P'))
    path = written(tmp_path / 'Run.wav', 0.5)
    sent(client, path, full_scale='50 g')
    index = client.project.data_index
    index.entries = [replace(each, read_as='') for each in index.entries]
    before = client.project['Run']
    written(path, 0.9)
    answer = client.ask('project.import', path=path, replaces=projects.REPLACE, full_scale='')
    assert not answer.ok and 'give it again' in answer.said and client.project['Run'] is before


def test_a_full_scale_held_with_no_unit_is_asked_for_with_one(tmp_path):
    """As a project saved when a number alone was taken."""
    client = Client(Project('P'))
    path = written(tmp_path / 'Run.wav', 0.5)
    sent(client, path, full_scale='50 g')
    index = client.project.data_index
    index.entries = [replace(each, read_as='50') for each in index.entries]
    before = client.project['Run']
    written(path, 0.9)
    ask = sent(client, path, replaces=projects.REPLACE)['ask']
    assert ask['value'] == '' and 'read at 50 before, with no unit' in ask['question']
    answer = client.ask('project.import', path=path, replaces=projects.REPLACE, full_scale='')
    assert not answer.ok and 'its unit' in answer.said and client.project['Run'] is before
