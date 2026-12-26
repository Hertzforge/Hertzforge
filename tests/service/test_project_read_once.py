"""What a screen asks for after a project change reads the project once for all of it, and never
keeps what was read past the next change."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.client import SyncClient
from hertzforge.core import derivation, environment, remembered
from hertzforge.core.data import TimeHistory
from hertzforge.io import seeds

from . import test_specify_random as rnd
from .test_specify_end_to_end import Served
from .test_specify_issue import floor


@pytest.fixture
def client(tmp_path):
    served = Served()
    project = rnd.project.__wrapped__()
    project.add('Spec', floor(20.0, 2000.0, 1.0))
    path = str(tmp_path / 'project.hforge')
    project.save(path)
    client = SyncClient(served.url)
    client.call('project.open', {'path': path})
    yield client
    client.close()
    served.close()


@pytest.fixture
def digests(monkeypatch):
    """The objects whose content was read, in order."""
    read = []
    kept = remembered.held_digest
    monkeypatch.setattr(remembered, 'held_digest', lambda obj: read.append(obj) or kept(obj))
    return read


def lists(client):
    for module in seeds.FILLS:
        client.call('project.seeds', {'module': module})
    client.call('project.checksums', {'names': ['Flight 1', 'Flight 2', 'Spec']})
    client.call('project.derivation_status', {'derivation': 'Record'})
    client.call('project.seed', {'name': 'Spec', 'module': 'random'})
    for op, given in (('derivation_stages', {'derivation': 'Record'}),
                      ('open_findings', {'derivation': 'Record'}),
                      ('plan_specifications', {'environment': 'Life'})):
        client.call('op.run', {'op': f'project.{op}', 'params': given})


def test_the_lists_after_a_change_read_each_object_once(client, digests):
    lists(client)
    first = [id(obj) for obj in digests]
    assert first and len(first) == len(set(first))
    digests.clear()
    lists(client)
    assert digests == [], 'nothing changed, so nothing is read again'


def test_a_change_by_a_request_is_seen_by_the_next_list(client):
    def held():
        return client.call('project.checksums', {'names': ['Spec']})['checksums']['Spec']

    before = held()
    client.call('op.run', {'op': 'project.scale_specification',
                           'params': {'specification': 'Spec', 'decibels': 3.0}})
    after = held()
    assert after != before
    # a preview changes copies
    client.call('op.run', {'op': 'project.scale_specification', 'preview': True,
                           'params': {'specification': 'Spec', 'decibels': 3.0}})
    assert held() == after


def test_a_seed_hashes_its_object_no_second_time(monkeypatch):
    project = rnd.project.__wrapped__()
    project.add('Spec', floor(20.0, 2000.0, 1.0))
    written = []
    kept = seeds.checksum
    monkeypatch.setattr(seeds, 'checksum', lambda obj: written.append(obj) or kept(obj))
    environment.HASHES._held.clear()
    first = seeds.seed(project, 'Spec', 'random')['origin']['checksum']
    count = len(written)
    assert seeds.seed(project, 'Spec', 'random')['origin']['checksum'] == first == kept(
        project['Spec'])
    assert len(written) == count, 'a seed taken again writes nothing out to hash it'


def test_a_long_array_is_digested_in_pieces_and_every_value_counts():
    obj = floor(20.0, 2000.0, 1.0)
    obj.long = np.arange(3 * remembered.PIECE // 8 + 5, dtype=float)
    whole = remembered.held_digest(obj)
    assert whole == remembered.held_digest(copy.deepcopy(obj))
    for at in (0, remembered.PIECE // 8, len(obj.long) - 1):
        other = copy.deepcopy(obj)
        other.long[at] += 1.0
        assert remembered.held_digest(other) != whole
    first = remembered.PIECE // 8
    other = copy.deepcopy(obj)
    other.long[:2 * first] = np.concatenate([obj.long[first:2 * first], obj.long[:first]])
    assert remembered.held_digest(other) != whole, 'pieces in another order are another array'


def test_a_listing_asks_once_of_each_object_whether_it_is_stale(monkeypatch):
    """Each channel and each record of a recording is tried, and each module asks: what a
    derivation holds of the object is the same for all of them."""
    project = rnd.project.__wrapped__()
    rnd.combine(project)
    for name in ('Recording', 'Other'):
        project.add(name, TimeHistory(
            np.arange(64) / 256.0, np.random.default_rng(4).normal(size=(5, 64)),
            response_dof=[f'{k}X+' for k in range(1, 6)], ordinate_dim='acceleration',
            ordinate_unit='m/s**2'))
    asked, copied = [], []
    kept, copy_of = derivation.refuse_stale, copy.deepcopy
    monkeypatch.setattr(derivation, 'refuse_stale',
                        lambda objects, name: asked.append(name) or kept(objects, name))
    monkeypatch.setattr(derivation.copy, 'deepcopy',
                        lambda *given: copied.append(given) or copy_of(*given))
    with environment.nothing_changes():
        for module in ('classical_shock', 'twr', 'playback'):
            assert {'Recording', 'Other'} <= {
                each['name'] for each in seeds.offers(project, module)}
    assert len(asked) == len(set(asked))
    project['Record'].sines_with('Recording')
    assert not [each for each in copied if 'fields' in str(each)[:200]], (
        'a fingerprint that is only read is not copied')
