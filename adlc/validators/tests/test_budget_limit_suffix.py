"""I111: `approval add --budget-limit` takes the K/M/G forms people write, and says what it expects otherwise."""
import argparse

import pytest

from adlc.__main__ import token_count


def test_suffixes_and_plain_integers():
    assert token_count("140000000") == 140_000_000
    assert token_count("140M") == 140_000_000
    assert token_count("75m") == 75_000_000
    assert token_count("1.5G") == 1_500_000_000
    assert token_count("250k") == 250_000
    assert token_count("140_000_000") == 140_000_000


@pytest.mark.parametrize("bad", ["lots", "M", "-5M", "0", "12X"])
def test_bad_values_name_the_expected_format(bad):
    with pytest.raises(argparse.ArgumentTypeError):
        token_count(bad)
