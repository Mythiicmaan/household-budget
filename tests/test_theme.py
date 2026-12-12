"""Seasonal icons beside the home page heading."""

from __future__ import annotations

from datetime import date

from budget.theme import MONTH_ICONS, title_icons


def test_december_has_a_tree_and_snow():
    assert title_icons(date(2026, 12, 1)) == ("\N{CHRISTMAS TREE}", "\N{SNOWFLAKE}️")
    assert title_icons(date(2026, 12, 31)) == title_icons(date(2027, 12, 15))


def test_every_listed_month_is_real_and_has_two_icons():
    for month, icons in MONTH_ICONS.items():
        assert 1 <= month <= 12
        assert len(icons) == 2 and all(icons)


def test_unlisted_month_has_none():
    unlisted = [m for m in range(1, 13) if m not in MONTH_ICONS]
    for m in unlisted:
        assert title_icons(date(2027, m, 1)) is None
