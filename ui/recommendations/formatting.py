"""Pure presentation formatting shared by Recommendations modes."""

import html
from datetime import UTC, datetime


def friendly_score(score):
    try:
        value = float(score)
    except (TypeError, ValueError):
        return "Unknown"
    if 0.0 <= value <= 1.0:
        return f"{value * 100:.0f}%"
    return f"{value:.3f}"


def recommendation_match_label(record):
    return "Top Pick" if record.get("match_tier") == "top_pick" else "Recommended"


def similarity_match_label(_score):
    return "Similarity"


def format_hours(value):
    return "-" if value is None else f"{value:.1f} h"


def empty_hltb_text():
    return "Main Story: -\nMain + Extra: -\nCompletionist: -\nAll Styles: -"


def hltb_text(game):
    return (
        f"Main Story: {format_hours(game.hltb_main)}\n"
        f"Main + Extra: {format_hours(game.hltb_main_extra)}\n"
        f"Completionist: {format_hours(game.hltb_completionist)}\n"
        f"All Styles: {format_hours(game.hltb_all_styles)}"
    )


def last_played_text(game):
    timestamp = game.last_played_timestamp or 0
    if timestamp <= 0:
        return "Never"
    return datetime.fromtimestamp(timestamp, tz=UTC).astimezone().strftime("%b %d, %Y")


def achievement_text(game):
    if game.achievement_total is None or game.achievements_unlocked is None:
        return "Unknown"
    if game.achievement_total == 0:
        return "None"
    return f"{game.achievements_unlocked}/{game.achievement_total}"


def recommendation_explanation_html(game, explanation):
    parts = ["<h3>Why it fits</h3>"]
    if explanation:
        taste_names = [
            html.escape(feature.get("name", "Unknown"))
            for feature in explanation.get("taste_features", [])
        ]
        if taste_names:
            parts.append("<p><b>" + " • ".join(taste_names) + "</b></p>")
        else:
            parts.append("<p>No strong taste traits were identified.</p>")

        supporting_games = explanation.get("supporting_games", [])
        if supporting_games:
            parts.append("<h3>Based on games you've played</h3>")
            for supporting_game in supporting_games:
                name = html.escape(supporting_game.get("name", "Unknown"))
                similarity = supporting_game.get("adjusted_similarity", 0.0)
                shared_names = [
                    html.escape(feature.get("name", "Unknown"))
                    for feature in supporting_game.get("shared_features", [])
                ]
                parts.append(f"<p><b>{name}</b><br>Similarity: {friendly_score(similarity)}")
                if shared_names:
                    parts.append("<br>Shared traits: " + " • ".join(shared_names))
                parts.append("</p>")
    else:
        parts.append("<p>No explanation data is available for this recommendation.</p>")

    genres = [html.escape(genre) for genre in (game.genres or [])]
    sorted_tags = sorted((game.tags or {}).items(), key=lambda item: item[1], reverse=True)
    tag_names = [html.escape(tag) for tag, _weight in sorted_tags[:10]]
    parts.append("<h3>Game metadata</h3>")
    parts.append("<p><b>Genres:</b> " + (" • ".join(genres) if genres else "Unknown") + "</p>")
    parts.append("<p><b>Top tags:</b> " + (" • ".join(tag_names) if tag_names else "Unknown") + "</p>")
    return "".join(parts)


def similarity_explanation_html(game, score):
    shared_traits = [html.escape(name) for name in score.shared_traits]
    genres = [html.escape(genre) for genre in (game.genres or [])]
    sorted_tags = sorted((game.tags or {}).items(), key=lambda item: item[1], reverse=True)
    tag_names = [html.escape(tag) for tag, _weight in sorted_tags[:10]]
    parts = [
        "<h3>Why it's similar</h3>",
        f"<p><b>Shared feature count:</b> {score.shared_feature_count}</p>",
    ]
    if shared_traits:
        parts.extend(["<h3>Shared traits</h3>", "<p>" + " • ".join(shared_traits) + "</p>"])
    parts.append("<h3>Game metadata</h3>")
    parts.append("<p><b>Genres:</b> " + (" • ".join(genres) if genres else "Unknown") + "</p>")
    parts.append("<p><b>Top tags:</b> " + (" • ".join(tag_names) if tag_names else "Unknown") + "</p>")
    parts.append(
        "<p>This similarity result is based on genre/tag content features. "
        "It does not use your overall personalized taste profile.</p>"
    )
    return "".join(parts)
