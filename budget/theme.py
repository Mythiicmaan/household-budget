"""Small seasonal touches: an icon on each side of the home page heading, by month."""

from __future__ import annotations

from datetime import date

# Month number -> (left icon, right icon). A month left out gets none.
_VS = "\N{VARIATION SELECTOR-16}"  # asks for the colour emoji form of older symbols

MONTH_ICONS: dict[int, tuple[str, str]] = {
    1: ("\N{FIREWORKS}", "\N{CLINKING GLASSES}"),  # New Year's
    2: ("\N{HEAVY BLACK HEART}" + _VS, "\N{HEART WITH ARROW}"),  # Valentine's
    3: ("\N{SHAMROCK}" + _VS, "\N{FOUR LEAF CLOVER}"),  # St. Patrick's
    4: ("\N{HATCHING CHICK}", "\N{TULIP}"),  # Easter and spring
    5: ("\N{SUNFLOWER}", "\N{BUTTERFLY}"),
    6: ("\N{BLACK SUN WITH RAYS}" + _VS, "\N{SMILING FACE WITH SUNGLASSES}"),
    7: (
        "\N{FIREWORKS}",
        "\N{REGIONAL INDICATOR SYMBOL LETTER U}\N{REGIONAL INDICATOR SYMBOL LETTER S}",
    ),  # Fourth of July
    8: ("\N{WATERMELON}", "\N{SUNFLOWER}"),
    9: ("\N{FALLEN LEAF}", "\N{SCHOOL SATCHEL}"),  # fall, back to school
    10: ("\N{JACK-O-LANTERN}", "\N{GHOST}"),  # Halloween
    11: ("\N{TURKEY}", "\N{PIE}"),  # Thanksgiving
    12: ("\N{CHRISTMAS TREE}", "\N{SNOWFLAKE}" + _VS),
}


def title_icons(today: date | None = None) -> tuple[str, str] | None:
    """The icons for the heading this month, or None."""
    return MONTH_ICONS.get((today or date.today()).month)
