"""Library-specific table ordering, independent of Qt widgets."""

STATUS_ORDER = {
    name: index for index, name in enumerate((
        "Backlog", "Playing", "On Hold", "Inactive", "Completed", "Dropped"
    ))
}

TYPE_ORDER = {
    name: index for index, name in enumerate((
        "Game", "Bonus Content", "Test / Beta", "Unknown (Test / Beta)",
        "Unknown (Game)", "Unknown", "Software", "Unknown (Software)",
        "DLC", "Video", "Hardware"
    ))
}


def sort_library_games(games, column, reverse=False, ratings=None, hltb_time=None, display_steam_type=None):
    """Preserve the Library's ordering, including special handling for unknown values."""
    if column is None:
        return games

    simple_keys = {
        0: lambda game: game.name.lower(),
        1: lambda game: STATUS_ORDER.get(game.effective_status(), 99),
        2: lambda game: game.playtime_minutes,
        3: lambda game: game.last_played_timestamp or 0,
        4: lambda game: (ratings or {}).get(game.app_id, 0),
    }
    if column in simple_keys:
        return sorted(games, key=simple_keys[column], reverse=reverse)

    if column == 5:
        def hltb_key(game):
            value = hltb_time(game)
            if value is None:
                return float("-inf") if reverse else float("inf")
            return value

        return sorted(games, key=hltb_key, reverse=reverse)

    if column == 6:
        numeric, none, unknown = [], [], []
        for game in games:
            if game.achievement_total is None or game.achievements_unlocked is None:
                unknown.append(game)
            elif game.achievement_total == 0:
                none.append(game)
            else:
                numeric.append(game)

        numeric.sort(key=lambda game: (game.achievement_percent() or 0, game.name.lower()), reverse=reverse)
        none.sort(key=lambda game: game.name.lower())
        unknown.sort(key=lambda game: game.name.lower())
        return numeric + none + unknown

    if column == 7:
        return sorted(
            games,
            key=lambda game: (TYPE_ORDER.get(display_steam_type(game), 99), game.name.lower()),
            reverse=reverse,
        )

    return games