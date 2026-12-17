from recommendations.baseline import PUBLIC_RECEPTION_MIN_REVIEWS
from html import unescape

def status_badge_tone(status):
    tones = {
        "Backlog": "accent",
        "Playing": "accent",
        "Completed": "positive",
        "On Hold": "warning",
        "Dropped": "danger",
        "Inactive": "neutral",
    }
    return tones.get(status, "neutral")


def reception_badge(game):
    positive = game.steamspy_positive
    negative = game.steamspy_negative

    if positive is None or negative is None:
        return "RECEPTION UNKNOWN", "neutral"

    total = positive + negative
    if total == 0:
        return "NO REVIEWS", "neutral"

    percent = positive / total * 100
    if total < PUBLIC_RECEPTION_MIN_REVIEWS:
        tone = "warning"
    elif percent >= 80:
        tone = "positive"
    elif percent >= 60:
        tone = "accent"
    elif percent >= 45:
        tone = "warning"
    else:
        tone = "danger"

    return f"{percent:.0f}% POSITIVE", tone


def public_reception_text(game):
    positive = game.steamspy_positive
    negative = game.steamspy_negative

    if positive is None or negative is None:
        return "Not fetched"

    total = positive + negative
    if total == 0:
        return "No reviews"

    percent = positive / total * 100
    text = f"{percent:.0f}% positive ({total:,} reviews)"

    if total < PUBLIC_RECEPTION_MIN_REVIEWS:
        text += " - Too few reviews to affect recommendations"

    return text


def description_text(game):
    description = game.steam_short_description

    if description is None:
        return "Loading Steam description..."

    if not description:
        return "No Steam description is available."

    return unescape(description)