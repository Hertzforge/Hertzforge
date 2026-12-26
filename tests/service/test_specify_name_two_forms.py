"""Two people must sign; one name in its composed and decomposed form counts as two."""

from __future__ import annotations

import unicodedata

from .specify_clients import Client
from .test_specify_tailor import issued, series_of


def test_one_name_in_two_unicode_forms_is_one_person():
    project = issued()
    series_of(project)
    client, name = Client(project), 'José Díaz'
    client.do('sign_test_series', policy='Policy', series='Series', phase='before_measuring',
              by=name)
    answer = client.op('sign_test_series', series='Series', phase='tailored_setups',
                       by=unicodedata.normalize('NFD', name))
    assert not answer.ok, project['Series'].signatures
