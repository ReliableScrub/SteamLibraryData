
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LibraryFilterState:
    search: str = ""
    status: str = "All"
    hide_completed: bool = False
    steam_type: str = "All Types"
    install_state: str = "Any Install State"
    hltb_metric: str = "Main Story"
    hltb_min: float = 0.0
    hltb_max: float = 0.0
    genre_active: bool = False
    rating: str = "All Ratings"
    achievement_mode: str = "Any"
    achievement_percent: int = 75
    achievement_remaining: int = 5
    playtime_hltb_mode: str = "Any"
    playtime_hltb_percent: int = 80
    last_played_mode: str = "Any"
    completeness_mode: str = "Any"
    steam_features: frozenset[int] = frozenset()

    def matches_achievement(self, game):
        mode = self.achievement_mode
        if mode == "Any":
            return True
        if not game.achievements_checked:
            return False

        total = game.achievement_total
        unlocked = game.achievements_unlocked
        if total is None or unlocked is None:
            return False

        if mode == "Has achievements":
            return total > 0
        if mode == "No achievements":
            return total == 0
        if mode == "100% unlocked":
            return total > 0 and unlocked >= total
        if mode == "At least % unlocked":
            return total > 0 and unlocked / total * 100 >= self.achievement_percent
        if mode == "Remaining at most":
            return total > 0 and unlocked < total and total - unlocked <= self.achievement_remaining
        return True

    def matches_playtime_hltb(self, game):
        mode = self.playtime_hltb_mode
        if mode == "Any":
            return True

        playtime_hours = (game.playtime_minutes or 0) / 60

        if mode == "At least Main Story":
            target = game.hltb_main
        elif mode == "At least Main + Extra":
            target = game.hltb_main_extra
        elif mode == "At least Completionist":
            target = game.hltb_completionist
        elif mode == "Custom % of Completionist":
            completionist = game.hltb_completionist
            if completionist is None or completionist <= 0:
                return False
            target = completionist * (self.playtime_hltb_percent / 100)
        else:
            return True

        return target is not None and target > 0 and playtime_hours >= target

    def matches_last_played(self, game, now):
        mode = self.last_played_mode
        if mode == "Any":
            return True

        timestamp = game.last_played_timestamp or 0
        if mode == "Never":
            return timestamp <= 0
        if timestamp <= 0:
            return False

        day = 24 * 60 * 60
        if mode == "Within 30 days":
            return timestamp >= now - 30 * day
        if mode == "Within 90 days":
            return timestamp >= now - 90 * day
        if mode == "Within 1 year":
            return timestamp >= now - 365 * day
        if mode == "More than 1 year ago":
            return timestamp < now - 365 * day
        return True

    def matches_completeness(self, game):
        mode = self.completeness_mode
        if mode == "Any":
            return True

        # Preserve the existing aggregate filter semantics.
        # Steam Features still has its own explicit filter options.
        all_checked = game.hltb_checked and game.metadata_checked and game.achievements_checked

        if mode == "All enrichment checked":
            return all_checked
        if mode == "Missing any enrichment":
            return not all_checked
        if mode == "Missing HLTB":
            return not game.hltb_checked
        if mode == "Missing Genre / Tags":
            return not game.metadata_checked
        if mode == "Missing Achievements":
            return not game.achievements_checked
        if mode == "Missing Steam Features":
            return not game.steam_features_checked and not game.steam_features_unavailable
        if mode == "Steam Features Unavailable":
            return game.steam_features_unavailable
        return True

    def matches_advanced(self, game, now):
        return (
            self.matches_achievement(game)
            and self.matches_playtime_hltb(game)
            and self.matches_last_played(game, now)
            and self.matches_completeness(game)
            and (not self.steam_features or (
                game.steam_features_checked
                and self.steam_features.issubset(game.steam_feature_ids)
            ))
        )

    def matches_game(self, game, classifier, matches_genre, ratings, now):
        if self.status == "Backlog":
            if game.effective_status() != "Backlog" or not classifier.is_backlog_eligible(game):
                return False
        elif self.status != "All" and game.effective_status() != self.status:
            return False

        if self.hide_completed and self.status != "Completed" and game.effective_status() == "Completed":
            return False

        if not matches_install_state(game, self.install_state):
            return False

        if self.steam_type == "Backlog Eligible":
            if not classifier.is_backlog_eligible(game):
                return False
        elif self.steam_type != "All Types" and not matches_library_type(game, self.steam_type, classifier):
            return False

        if not matches_hltb_range(game, self.hltb_metric, self.hltb_min, self.hltb_max):
            return False

        if self.genre_active and not matches_genre(game):
            return False

        if self.rating != "All Ratings":
            if self.rating == "Unrated":
                if game.app_id in ratings:
                    return False
            elif ratings.get(game.app_id) != len(self.rating):
                return False

        if not self.matches_advanced(game, now):
            return False

        return not self.search or self.search in game.name.lower()


def matches_install_state(game, selected_state):
    if selected_state == "Installed":
        return game.installed is True
    if selected_state == "Not Installed":
        return game.installed is False
    return True


def matches_hltb_range(game, metric, minimum, maximum):
    if minimum <= 0 and maximum <= 0:
        return True

    hours = game.hltb_time(metric)
    return (
        hours is not None
        and (minimum <= 0 or hours >= minimum)
        and (maximum <= 0 or hours <= maximum)
    )


def matches_library_type(game, selected_type, classifier):
    if selected_type == "All Types":
        return True

    raw_type = getattr(game, "steam_type", "unknown") or "unknown"
    inferred_type = classifier.inferred_steam_type(game)

    if selected_type == "Game":
        return inferred_type == "game"
    if selected_type == "Bonus Content":
        return inferred_type == "bonus"
    if selected_type == "Test / Beta":
        return raw_type != "unknown" and inferred_type == "test"
    if selected_type == "Unknown (Test / Beta)":
        return raw_type == "unknown" and inferred_type == "test"
    if selected_type == "Unknown (Game)":
        return raw_type == "unknown" and inferred_type == "game"
    if selected_type == "Software":
        return inferred_type == "software"
    if selected_type == "Unknown (Software)":
        return raw_type == "unknown" and inferred_type == "software"
    if selected_type == "Unknown":
        return raw_type == "unknown" and inferred_type == "unknown"

    type_values = {"DLC": "dlc", "Video": "video", "Hardware": "hardware"}
    wanted = type_values.get(selected_type)
    return wanted is not None and raw_type == wanted


def filter_library_games(games, state, classifier, matches_genre, ratings=None, now=0):
    if ratings is None:
        ratings = {}

    return [
        game for game in games
        if state.matches_game(game, classifier, matches_genre, ratings, now)
    ]
