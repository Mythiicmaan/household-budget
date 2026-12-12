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


def test_every_month_has_icons_and_they_follow_the_date():
    assert sorted(MONTH_ICONS) == list(range(1, 13))
    assert title_icons(date(2027, 10, 31)) == ("\N{JACK-O-LANTERN}", "\N{GHOST}")
    assert title_icons(date(2027, 11, 1)) == ("\N{TURKEY}", "\N{PIE}")


def test_a_month_left_out_gets_none(monkeypatch):
    monkeypatch.delitem(MONTH_ICONS, 6)
    assert title_icons(date(2027, 6, 1)) is None
