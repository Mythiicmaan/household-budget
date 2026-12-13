"""Guess an entry's category from how similar descriptions were filed before.

Descriptions are reduced to their words: digits, dates and punctuation are dropped, so
"Sam Parking 1-12-27" and "Alex Parking 1-05-27" both come down to words that
include "parking". A description whose words exactly match past entries takes the
category used most for them. Otherwise each known word votes for the categories it was
filed under (split by how often), so a word used everywhere, such as a name, carries
little weight and a telling word, such as "parking", decides.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from budget.models import Category, Txn

_WORD = re.compile(r"[a-z]+(?:'[a-z]+)*")
MIN_WORD = 3  # shorter words ("t", "cc", "of") say too little
MIN_SEEN = 2  # a word seen once doesn't vote on its own
TELLING_SHARE = 0.75  # a word filed this often under one category points at it
HISTORY_LIMIT = 5000


def desc_words(description: str) -> tuple[str, ...]:
    """The description's words, lower-cased, with numbers and short words dropped."""
    words = (w.replace("'", "") for w in _WORD.findall(description.casefold()))
    return tuple(dict.fromkeys(w for w in words if len(w) >= MIN_WORD))


class CategoryGuesser:
    """Learns from ``(description, category_id)`` pairs, newest first.

    An exact match that was filed several ways goes to the most used, then the newest.
    A word vote that ends in a tie guesses nothing.
    """

    def __init__(self, history: Iterable[tuple[str, int]]):
        self._exact: dict[tuple[str, ...], Counter[int]] = defaultdict(Counter)
        self._word: dict[str, Counter[int]] = defaultdict(Counter)
        for description, category_id in history:
            words = desc_words(description)
            if not words:
                continue
            self._exact[tuple(sorted(words))][category_id] += 1
            for w in words:
                self._word[w][category_id] += 1

    def guess(self, description: str) -> int | None:
        words = desc_words(description)
        if not words:
            return None
        exact = self._exact.get(tuple(sorted(words)))
        if exact:
            return exact.most_common(1)[0][0]
        scores: Counter[int] = Counter()
        best_share: dict[int, float] = {}
        for w in words:
            counts = self._word.get(w)
            total = sum(counts.values()) if counts else 0
            if total < MIN_SEEN:
                continue
            for cat, n in counts.items():
                scores[cat] += n / total
                best_share[cat] = max(best_share.get(cat, 0.0), n / total)
        ranked = scores.most_common(2)
        if not ranked or (len(ranked) == 2 and ranked[1][1] == ranked[0][1]):
            return None
        winner = ranked[0][0]
        # At least one word must point clearly at the winner: "Alex bike repair" is not a
        # Gas entry just because most "alex" entries were gas.
        return winner if best_share[winner] >= TELLING_SHARE else None


def guesser_for(s: Session) -> CategoryGuesser:
    """A guesser trained on every filed entry whose category is still shown."""
    rows = s.execute(
        select(Txn.description, Txn.category_id)
        .join(Category, Category.id == Txn.category_id)
        .where(Txn.deleted_at.is_(None), Category.hidden.is_(False), Txn.description != "")
        .order_by(Txn.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    return CategoryGuesser((d, c) for d, c in rows)


def needs_category(txn: Txn) -> bool:
    """Everyday spending typed in by hand that hasn't been given a category.

    Paychecks, bills, imported history and card payments are left out on purpose.
    """
    return (
        txn.category_id is None
        and txn.source == "manual"
        and txn.amount_cents < 0
        and txn.card_id is None
    )
