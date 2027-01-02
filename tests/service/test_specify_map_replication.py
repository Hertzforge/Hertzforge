"""A replication at a component from a history mapped to it: the reference one shaker follows, and the
reference folder of several. Every record here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE
from hertzforge.io import drive_convert

from .specify_states import ask, done
from .test_specify_frf_map import held  # noqa: F401 (a fixture)
from .test_specify_map_history import RATE, bar, moved, pushes, record  # noqa: F401 (a fixture)
from .test_specify_mimo import CONTROLS, GAUGES

OWN = 'Box in Service'


@pytest.fixture
def service(bar):  # noqa: F811
    """A replication event with one record at the gauges, and its true motion at the component."""
    bar.add('Haul', record(moved(bar, GAUGES, pushes(seed=11)), GAUGES, HARDWARE, shocks=()))
    broken = record(moved(bar, GAUGES, pushes(seed=11)), GAUGES, HARDWARE, shocks=())
    broken.ordinate[2, 400:420] = np.nan
    bar.add('Broken', broken)
    done(bar, 'new_environment', name='Service')
    done(bar, 'add_environment_event', environment='Service', event='Transport', kind='replication',
         duration_s=1.0, occurrences=3)
    for name in ('Haul', 'Broken'):
        done(bar, 'add_environment_source', environment='Service', event='Transport', source=name,
             source_class='field')
    done(bar, 'derive_for_component', environment='Service', map='Fine', keep=True)
    bar.haul = moved(bar, CONTROLS, pushes(seed=11))
    return bar


def mapped(p, name):
    (found,) = [each['object'] for each in p[OWN].event('Transport')['sources']
                if each['mapped']['record'] == name]
    return found


def derivation(p):
    return next(name for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == OWN)


def off(made, want):
    """How far a reference is from the true motion, rms over rms by channel, clear of its tapers."""
    at = [[str(each) for each in made.response_dof].index(dof) for dof in CONTROLS]
    t = np.asarray(made.abscissa)
    inside = (t > t[0] + 0.15) & (t < t[-1] - 0.15)
    true = want[:, np.rint(t[inside] * RATE).astype(int)]
    wrong = np.real(np.asarray(made.ordinate))[at][:, inside] - true
    return np.sqrt(np.mean(wrong ** 2, axis=1) / np.mean(true ** 2, axis=1))


def test_a_mapped_history_is_the_reference_of_one_shaker_and_of_several(service, tmp_path):
    source, name = mapped(service, 'Haul'), derivation(service)
    (reference,) = done(service, 'replication_reference', source=source, taper_s=0.05, derivation=name)
    made = service[reference]
    assert sorted(map(str, made.response_dof)) == sorted(CONTROLS)
    wrong = off(made, service.haul)
    print('simulated: replication error, rms over rms', wrong.max())
    assert wrong.max() < 0.01
    # the folder the test on several shakers is run from, one column a control
    folder = tmp_path / 'reference'
    drive_convert.convert_reference(
        {reference: made}, [{'signal': f'object:{reference}:record:{k + 1}', 'name': str(dof)}
                            for k, dof in enumerate(made.response_dof)],
        remove_mean=False, fix_ends=False, out=folder)
    kept = drive_convert.read_reference(folder)
    assert kept.sidecar['rate_hz'] == pytest.approx(RATE)
    assert [each['name'] for each in kept.sidecar['columns']] == [str(each) for each in made.response_dof]
    np.testing.assert_allclose(kept.values.T, made.ordinate, rtol=1e-5,
                               atol=1e-5 * np.abs(made.ordinate).max())
    # and one control of it alone, for a single shaker
    k = [str(each) for each in service[source].response_dof].index('6Z+')
    (single,) = done(service, 'replication_reference', source=source, records=str(k + 1), taper_s=0.05,
                     derivation=name)
    assert [str(each) for each in service[single].response_dof] == ['6Z+']


def test_a_gap_in_the_record_is_still_a_gap_in_the_mapped_one_and_is_not_played_across(service):
    source, name = mapped(service, 'Broken'), derivation(service)
    assert np.isnan(service[source].ordinate[:, 400:420]).all()
    said = ask(service, 'replication_reference', source=source, taper_s=0.05, derivation=name)
    assert said.kind == 'refused' and 'never bridged' in said.said
    (reference,) = done(service, 'replication_reference', source=source, trim='0.06-0.99', taper_s=0.03,
                        derivation=name)
    t = np.asarray(service[reference].abscissa)
    assert t[0] >= 420 / RATE
    assert off(service[reference], service.haul).max() < 0.02
