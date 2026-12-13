"""Category guessing from past descriptions (invented sample entries only)."""

from __future__ import annotations

from types import SimpleNamespace

from budget.services.categorize import CategoryGuesser, desc_words, needs_category

GROCERIES, GAS, EATING_OUT, PARKING, OTHER = 1, 2, 3, 4, 5

# Newest first, the way the app feeds them in.
HISTORY = [
    ("Alex Parking 1-20-27", PARKING),
    ("Sam Parking 1-13-27", PARKING),
    ("Alex Car Gas 1-12-27", GAS),
    ("Alex Car Gas 1-05-27", GAS),
    ("Sam Car Gas 1-04-27", GAS),
    ("Alex Gas 12-28-26", GAS),
    ("Alex lunch", EATING_OUT),
    ("Burger Barn", EATING_OUT),
    ("Burger Barn", EATING_OUT),
    ("Corner Market", GROCERIES),
    ("Corner Market", OTHER),
    ("Corner Market", GROCERIES),
    ("Groceries 1-08-27", GROCERIES),
    ("Pet groomer", OTHER),
]


def guesser():
    return CategoryGuesser(HISTORY)


def test_words_drop_dates_numbers_and_short_words():
    assert desc_words("Alex Parking 1-20-27") == ("alex", "parking")
    assert desc_words("Sam's Lunch @ Q Deli, 2 of 4") == ("sams", "lunch", "deli")
    assert desc_words("12/04/2027 $45.10") == ()


def test_dates_do_not_stop_a_match():
    assert guesser().guess("Sam Parking 2-03-27") == PARKING
    assert guesser().guess("Groceries 2-05-27") == GROCERIES


def test_exact_words_take_the_most_used_category():
    assert guesser().guess("corner market") == GROCERIES  # 2 groceries vs 1 other


def test_a_telling_word_beats_a_name():
    # "alex" shows up under gas, parking and eating out; "parking" only under parking.
    assert guesser().guess("Alex parking garage") == PARKING
    assert guesser().guess("Sam car gas") == GAS
    assert guesser().guess("Burger Barn drive thru") == EATING_OUT


def test_unknown_or_thin_evidence_guesses_nothing():
    g = guesser()
    assert g.guess("Bike repair") is None
    assert g.guess("Alex bike repair") is None  # most "alex" entries are gas, but that's not enough
    assert g.guess("groomer") is None  # seen once: one entry is not a pattern
    assert g.guess("") is None
    assert g.guess("45.10") is None


def test_newer_filing_wins_a_tie():
    g = CategoryGuesser([("Toy Shop", OTHER), ("Toy Shop", GROCERIES)])
    assert g.guess("toy shop") == OTHER


def entry(**kw):
    base = {"category_id": None, "source": "manual", "amount_cents": -1000, "card_id": None}
    return SimpleNamespace(**(base | kw))


def test_needs_category_is_hand_typed_spending_only():
    assert needs_category(entry())
    assert not needs_category(entry(category_id=GAS))
    assert not needs_category(entry(amount_cents=5000))  # money in
    assert not needs_category(entry(card_id=7))  # card payment
    for source in ("paycheck", "bill", "import"):
        assert not needs_category(entry(source=source))
