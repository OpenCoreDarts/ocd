"""The tests that look for a PIN in a file or an answer see a stored one, and no chance hit."""
import json

import pytest

from trainer.tests.stored_pin import holds_pin


@pytest.mark.parametrize("stored", [
    {"pin": "1357"}, {"1357": 1}, {"pin": 1357}, ["2580", "1357"], {"note": "PIN 1357 refused"}, {"url": "?pin=1357"}])
def test_a_stored_pin_is_seen(stored):
    assert holds_pin(json.dumps(stored), "0000", "1357")


@pytest.mark.parametrize("chance", [
    {"until": 1700135790.25}, {"until": 1700000000.1357}, {"hash": "a1357f"}, {"n": 21357}, {}])
def test_digits_inside_a_time_or_a_hash_are_no_pin(chance):
    assert not holds_pin(json.dumps(chance), "1357")
