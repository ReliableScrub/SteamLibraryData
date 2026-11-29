"""Pure presentation formatting for the selected game's detail text."""

import time
from datetime import UTC, datetime

from api.steam_api import STEAM_FEATURE_CATEGORIES


def refresh_age_text(timestamp, now=None):
    if not timestamp:
        return "Never"

    age = max(int(time.time() if now is None else now) - int(timestamp), 0)

    if age < 60:
        return "Just now"
    if age < 3600:
        return f"{age // 60}m ago"
    if age < 86400:
        return f"{age // 3600}h ago"
    if age < 604800:
        return f"{age // 86400}d ago"

    return datetime.fromtimestamp(timestamp, tz=UTC).astimezone().strftime("%b %d, %Y")


def format_local_install(game):
    if game.installed is None:
        return "Unknown"
    if not game.installed:
        return "Not installed"

    parts = ["Installed"]
    size = game.installed_size_bytes

    if size is not None and size > 0:
        gib = size / (1024 ** 3)
        parts.append(f"{gib:.1f} GB" if gib >= 1 else f"{size / (1024 ** 2):.0f} MB")

    if game.install_drive:
        parts.append(game.install_drive)

    return " - ".join(parts)


def game_details_text(game, hltb_metric, hltb_text, steam_type_text, reception_text):
    """Render the same details text as the original Library panel."""
    if game.achievement_total is None or game.achievements_unlocked is None:
        achievement_text = "Unknown"
    elif game.achievement_total == 0:
        achievement_text = "None"
    else:
        achievement_text = f"{game.achievements_unlocked}/{game.achievement_total}"

    genres = ", ".join(game.genres) if game.genres else "Unknown"
    sorted_tags = sorted(game.tags.items(), key=lambda item: item[1], reverse=True)
    tags = ", ".join(tag for tag, _ in sorted_tags[:8]) or "Unknown"

    timestamp = game.last_played_timestamp or 0
    last_played = (datetime.fromtimestamp(timestamp, tz=UTC).astimezone().strftime("%b %d, %Y")
                   if timestamp > 0 else "Never")

    recent = game.playtime_2weeks_minutes or 0
    if recent == 0:
        recent_text = "No recorded playtime"
    elif recent >= 60:
        recent_text = f"{recent / 60:.1f} hours"
    else:
        recent_text = f"{recent} minutes"

    if game.steam_features_unavailable:
        features_text = "Store listing unavailable"
    elif not game.steam_features_checked:
        features_text = "Not checked"
    else:
        names = [STEAM_FEATURE_CATEGORIES[id_] for id_ in sorted(game.steam_feature_ids)
                 if id_ in STEAM_FEATURE_CATEGORIES]
        features_text = ", ".join(names) if names else "None listed"

    refresh_text = (
        f"HLTB {refresh_age_text(game.hltb_updated_at)}"
        f" • Genre / Tags {refresh_age_text(game.metadata_updated_at)}"
        f" • Achievements {refresh_age_text(game.achievements_updated_at)}"
        f" • Features {refresh_age_text(game.steam_features_updated_at)}"
    )

    return (
        f"Last played: {last_played}\n"
        f"Last 2 weeks: {recent_text}\n\n"
        f"Steam Playtime: {game.playtime_minutes / 60:.1f} hours\n"
        f"Local Install: {format_local_install(game)}\n"
        f"Steam Type: {steam_type_text}\n"
        f"Public Reception: {reception_text}\n"
        f"HLTB ({hltb_metric}): {hltb_text}\n"
        f"Achievements: {achievement_text}\n"
        f"Data refreshed: {refresh_text}\n\n"
        f"Steam Features: {features_text}\n\n"
        f"Genres: {genres}\n\n"
        f"Tags: {tags}"
    )