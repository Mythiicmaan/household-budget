"""Small seasonal touches: an icon on each side of the home page heading, by month."""

from __future__ import annotations

from datetime import date

# Month number -> (left icon, right icon). A month that isn't listed gets no icons.
MONTH_ICONS: dict[int, tuple[str, str]] = {
    12: ("\N{CHRISTMAS TREE}", "\N{SNOWFLAKE}\N{VARIATION SELECTOR-16}"),
}


def title_icons(today: date | None = None) -> tuple[str, str] | None:
    """The icons for the heading this month, or None."""
    return MONTH_ICONS.get((today or date.today()).month)
