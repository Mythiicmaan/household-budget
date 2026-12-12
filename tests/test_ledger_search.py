"""Ledger search: a name (or note) as text, or an exact amount, sign ignored."""

from __future__ import annotations

from datetime import date

from budget.models import Txn
from budget.services.ledger import search_txns


def txn(description: str, cents: int, note: str = "") -> Txn:
    return Txn(date=date(2027, 1, 4), amount_cents=cents, description=description, note=note)


ENTRIES = [
    txn("Streaming Service", -1549),
    txn("Corner Market", -4510, note="weekly shop"),
    txn("Alex paycheck", 200000),
    txn("Streaming refund", 1549),
    txn("Gas Station", -1500),
    txn("Hardware 15.49 aisle", -2200),
]


def names(found):
    return [t.description for t in found]


def test_empty_search_returns_everything():
    assert search_txns(ENTRIES, "") == ENTRIES
    assert search_txns(ENTRIES, "   ") == ENTRIES


def test_name_matches_any_part_ignoring_case():
    assert names(search_txns(ENTRIES, "streaming")) == ["Streaming Service", "Streaming refund"]
    assert names(search_txns(ENTRIES, "MARKET")) == ["Corner Market"]


def test_note_matches_too():
    assert names(search_txns(ENTRIES, "weekly")) == ["Corner Market"]


def test_amount_matches_exactly_either_sign():
    # Money out and money in of the same size both match; the text "15.49" in a name does too.
    assert names(search_txns(ENTRIES, "15.49")) == [
        "Streaming Service",
        "Streaming refund",
        "Hardware 15.49 aisle",
    ]
    assert names(search_txns(ENTRIES, "$15.49")) == ["Streaming Service", "Streaming refund"]
    assert names(search_txns(ENTRIES, "-15.49")) == ["Streaming Service", "Streaming refund"]


def test_amount_is_exact_not_close_or_prefix():
    assert names(search_txns(ENTRIES, "15")) == ["Gas Station", "Hardware 15.49 aisle"]
    assert search_txns(ENTRIES, "15.48") == []
    assert names(search_txns(ENTRIES, "2,000")) == ["Alex paycheck"]
    assert names(search_txns(ENTRIES, "2000.00")) == ["Alex paycheck"]


def test_no_match():
    assert search_txns(ENTRIES, "nothing like this") == []
