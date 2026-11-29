"""Library filtering and ordering by SteamSpy public reception."""

from recommendations.baseline import PUBLIC_RECEPTION_MIN_REVIEWS


RECEPTION_FILTER_OPTIONS = (
    "All Reception",
    "Positive (80%+)",
    "Mostly Positive (60–79%)",
    "Mixed (45–59%)",
    "Negative (<45%)",
    "Low Sample",
    "No Reviews",
    "Unknown",
)

RECEPTION_SORT_OPTIONS = (
    "Table order",
    "Highest reception",
    "Lowest reception",
)


def reception_summary(game):
    """Return (positive percentage, review count, category)."""
    positive = getattr(game, "steamspy_positive", None)
    negative = getattr(game, "steamspy_negative", None)

    if positive is None or negative is None:
        return None, 0, "Unknown"

    total = positive + negative

    if total <= 0:
        return None, 0, "No Reviews"

    percentage = positive / total * 100

    if total < PUBLIC_RECEPTION_MIN_REVIEWS:
        category = "Low Sample"
    elif percentage >= 80:
        category = "Positive (80%+)"
    elif percentage >= 60:
        category = "Mostly Positive (60–79%)"
    elif percentage >= 45:
        category = "Mixed (45–59%)"
    else:
        category = "Negative (<45%)"

    return percentage, total, category


def matches_reception(game, selected):
    if selected == "All Reception":
        return True

    return reception_summary(game)[2] == selected


def sort_games_by_reception(games, highest=True):
    """Sort scored games first; keep low-sample and missing results last."""

    def sort_key(game):
        percentage, total, category = reception_summary(game)

        if category == "Unknown":
            group = 3
        elif category == "No Reviews":
            group = 2
        elif category == "Low Sample":
            group = 1
        else:
            group = 0

        score = percentage if percentage is not None else 0
        ordered_score = -score if highest else score

        return group, ordered_score, -total, game.name.casefold()

    return sorted(games, key=sort_key)