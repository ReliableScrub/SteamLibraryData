"""Read-only selection rules used by :class:`ui.updates.controller.UpdateController`.

This mixin has no independent task state or Qt signals. The main controller owns
``games`` and provides ``_classifier()``. The existing selection semantics are
preserved unchanged.
"""

import time

SECONDS_PER_DAY = 24 * 60 * 60


class UpdateSelectionMixin:
    def review_available(self):
        return any(game.hltb_match_status == "review" for game in self.games)

    def achievement_pending_count(self):
        classifier = self._classifier()

        return sum(
            1
            for game in self.games
            if not game.achievements_checked and classifier.is_backlog_eligible(game)
        )

    def has_missing_data(self):
        classifier = self._classifier()

        return any(
            game.classification_updated_at is None
            or not game.metadata_checked
            or (classifier.is_backlog_eligible(game) and not game.steam_features_checked and not game.steam_features_unavailable)
            or (classifier.is_backlog_eligible(game) and not game.steam_deck_checked)
            or (
                classifier.is_backlog_eligible(game)
                and (not game.hltb_checked or not game.achievements_checked)
            )
            for game in self.games
        )

    def missing_data_needs_steam_id(self):
        classifier = self._classifier()

        return any(
            not game.achievements_checked and classifier.is_backlog_eligible(game)
            for game in self.games
        )

    @staticmethod
    def _oldest_first(games, timestamp_attr, limit=None):
        ordered = sorted(
            games,
            key=lambda game: (
                getattr(game, timestamp_attr, None) is not None,
                getattr(game, timestamp_attr, None) or 0,
                game.app_id,
            ),
        )

        if limit is None:
            return ordered

        return ordered[: max(int(limit), 0)]

    @staticmethod
    def _oldest_age_text(games, timestamp_attr):
        if not games:
            return "n/a"

        timestamps = [getattr(game, timestamp_attr, None) for game in games]

        if any(timestamp is None for timestamp in timestamps):
            return "pre-timestamp"

        oldest = min(timestamps)
        age_days = max(0, int(time.time() - oldest) // SECONDS_PER_DAY)

        if age_days == 0:
            return "today"

        if age_days == 1:
            return "1 day"

        return f"{age_days} days"

    def steam_feature_refreshable_games(self):
        classifier = self._classifier()
        return [game for game in self.games if game.steam_features_checked and classifier.is_backlog_eligible(game)]

    def oldest_steam_feature_games(self, limit=25):
        return self._oldest_first(self.steam_feature_refreshable_games(), "steam_features_updated_at", limit)

    def missing_steam_feature_games(self):
        classifier = self._classifier()
        return [
            game for game in self.games
            if not game.steam_features_checked
            and not game.steam_features_unavailable
            and classifier.is_backlog_eligible(game)
        ]

    def missing_steam_feature_count(self):
        return len(self.missing_steam_feature_games())

    def missing_steam_deck_games(self):
        classifier = self._classifier()
        return [
            game for game in self.games
            if not game.steam_deck_checked and classifier.is_backlog_eligible(game)
        ]

    def metadata_refreshable_games(self):
        return [game for game in self.games if game.metadata_checked]

    def hltb_refreshable_games(self):
        classifier = self._classifier()

        return [
            game
            for game in self.games
            if game.hltb_checked
            and classifier.is_backlog_eligible(game)
            and game.hltb_match_status != "review"
            and not game.hltb_match_locked
        ]

    def changed_achievement_games(self):
        classifier = self._classifier()
        games = []

        for game in self.games:
            if not game.achievements_checked:
                continue

            if not classifier.is_backlog_eligible(game):
                continue

            checked_playtime = game.achievements_playtime_minutes

            if checked_playtime is None or game.playtime_minutes > checked_playtime:
                games.append(game)

        return sorted(
            games,
            key=lambda game: (
                game.playtime_minutes - (game.achievements_playtime_minutes or 0),
                game.last_played_timestamp or 0,
            ),
            reverse=True,
        )

    def metadata_refresh_count(self):
        return len(self.metadata_refreshable_games())

    def hltb_refresh_count(self):
        return len(self.hltb_refreshable_games())

    def changed_achievement_count(self):
        return len(self.changed_achievement_games())

    def oldest_metadata_games(self, limit=100):
        return self._oldest_first(
            self.metadata_refreshable_games(),
            "metadata_updated_at",
            limit,
        )

    def oldest_hltb_games(self, limit=25):
        return self._oldest_first(
            self.hltb_refreshable_games(),
            "hltb_updated_at",
            limit,
        )

    def recent_achievement_games(self):
        classifier = self._classifier()
        games = []

        for game in self.games:
            if not classifier.is_backlog_eligible(game):
                continue

            recent_minutes = game.playtime_2weeks_minutes or 0

            if recent_minutes <= 0:
                continue

            checked_playtime = game.achievements_playtime_minutes

            if (
                checked_playtime is not None
                and game.playtime_minutes <= checked_playtime
            ):
                continue

            games.append(game)

        return sorted(
            games,
            key=lambda game: (
                game.playtime_2weeks_minutes or 0,
                game.last_played_timestamp or 0,
            ),
            reverse=True,
        )
