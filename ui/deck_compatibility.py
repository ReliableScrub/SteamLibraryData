
"""Shared display and filtering for Steam Deck compatibility ratings."""

STEAM_DECK_FILTER_OPTIONS = (
    "Any", "Verified", "Playable", "Unsupported",
    "Unknown", "Rating Unavailable", "Not Checked",
)

STEAM_DECK_RATING_LABELS = {
    0: "Unknown",
    1: "Unsupported",
    2: "Playable",
    3: "Verified",
}


def steam_deck_status(game):
    if not getattr(game, "steam_deck_checked", False):
        return "Not Checked"

    category = getattr(game, "steam_deck_compat_category", None)

    if category is None:
        return "Rating Unavailable"

    if type(category) is not int:
        return "Not Checked"

    return STEAM_DECK_RATING_LABELS.get(category, "Not Checked")


def matches_steam_deck_filter(game, selected):
    if selected == "Any":
        return True
    if selected not in STEAM_DECK_FILTER_OPTIONS:
        return False
    return steam_deck_status(game) == selected
