"""Readings as the service words them."""

from hertzforge.service import views as v


def test_a_note_is_a_sentence_and_the_name_of_an_object_stays_as_it_is():
    said = [row['value'] for row in v.notes(['no cross terms', '', 'landing_run Screened: short'])]
    assert said == ['No cross terms', 'landing_run Screened: short']
