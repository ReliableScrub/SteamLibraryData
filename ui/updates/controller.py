
from PySide6.QtCore import QObject, QThread, QTimer, Signal

from ui.updates.selection import SECONDS_PER_DAY, UpdateSelectionMixin
from ui.updates.batch import METADATA_UI_REFRESH_INTERVAL, BatchExecutionMixin
from ui.updates.steam_refresh import (
    SteamClassificationController as _SteamClassificationController,
    SteamLibraryRefreshController as _SteamLibraryRefreshController,
)

from game_classification import GameClassifier
from game_updates import (
    update_hltb,
    update_metadata,
)
from storage.database import (
    save_steam_classifications,
    sync_steam_library,
)
from workers import (
    AchievementUpdateWorker,
    BatchUpdateWorker,
    SteamClassificationWorker,
    SteamLibraryRefreshWorker,
    SteamFeatureUpdateWorker,
)

BATCH_SIZE = 5


class SteamClassificationController(_SteamClassificationController):
    """Backwards-compatible public controller and persistence override hook."""

    def _persist_classifications(self, classifications):
        return save_steam_classifications(classifications)


class SteamLibraryRefreshController(_SteamLibraryRefreshController):
    """Backwards-compatible public controller and persistence override hook."""

    def _persist_library(self, steam_games):
        return sync_steam_library(steam_games)


class UpdateController(QObject, UpdateSelectionMixin, BatchExecutionMixin):
    status_changed = Signal(str, str)
    progress_changed = Signal(str, int, int, bool)
    busy_changed = Signal(bool)
    review_available_changed = Signal(bool)
    games_changed = Signal(object)
    data_changed = Signal()
    error = Signal(str, str)
    item_failed = Signal(str)
    failures_changed = Signal(object)

    def __init__(self, games, steam_api_key, parent=None):
        super().__init__(parent)

        self.games = games
        self.steam_api_key = steam_api_key
        self._library = SteamLibraryRefreshController(steam_api_key, self)
        self._classification = SteamClassificationController(steam_api_key, self)
        self._batch_thread = None
        self._batch_worker = None
        self._batch_source = None
        self._batch_games = []
        self._combined_threads = {}
        self._combined_workers = {}
        self._combined_progress = {}
        self._combined_total = 0
        self._combined_games = {}
        self._combined_context = "missing"
        self._classification_followup = None
        self._classification_followup_steam_id = None
        self._classification_followup_succeeded = False
        self._cancel_requested = False
        self._failures = []
        self._batch_completed = 0
        self._batch_total = 0

        self._startup_refresh_active = False
        self._startup_steam_id = None
        self._startup_update_missing = True
        self._startup_recent_steam_id = None
        self._startup_recent_achievements_active = False
        self._library_refresh_succeeded = False
        self._external_start_blocker = None

        self._library.succeeded.connect(self._library_succeeded)
        self._library.failed.connect(self._library_failed)
        self._library.finished.connect(self._library_finished)

        self._classification.status_changed.connect(
            lambda text: self.status_changed.emit("classification", text)
        )
        self._classification.succeeded.connect(self._classification_succeeded)
        self._classification.failed.connect(self._classification_failed)
        self._classification.finished.connect(self._classification_finished)

    def set_external_start_blocker(self, blocker):
        """Block new updates while Library, Recommendations, or database work is active.

        The callback runs on the Qt GUI thread. It must not include this
        controller's own is_running() result; that is checked separately.
        """
        if blocker is not None and not callable(blocker):
            raise TypeError("The external start blocker must be callable or None.")
        self._external_start_blocker = blocker

    def _start_blocked(self):
        # A QThread may be allocated and started before isRunning() becomes true.
        # Its presence also reserves the slot until its completion handler cleans up.
        if (self.is_running() or self._library.thread is not None
                or self._classification.thread is not None
                or self._batch_thread is not None or self._combined_threads):
            return True
        return bool(self._external_start_blocker and self._external_start_blocker())

    def set_games(self, games):
        self.games = games

        self.refresh_statuses()

    def _classifier(self):
        return GameClassifier(self.games)

    def failures(self):
        return list(self._failures)

    def _reset_failures(self):
        self._failures = []
        self.failures_changed.emit([])

    def _record_item_failure(self, source, message, game=None):
        self._failures.append(
            {
                "source": source,
                "app_id": getattr(game, "app_id", None),
                "game_name": getattr(game, "name", None),
                "message": message,
            }
        )

        self.failures_changed.emit(self.failures())
        self.item_failed.emit(message)

    def _record_worker_failure(self, source, app_id, message, games_by_id):
        """Use the worker's explicit AppID; never infer it from status text.

        A ``None`` AppID represents a source-level failure (for example, the
        initial Steam achievement totals request), not a game-level failure.
        """
        game = games_by_id.get(app_id) if app_id is not None else None
        self._record_item_failure(source, message, game)

    def _record_feature_failure(self, app_id, message):
        game = next((g for g in self._batch_games if g.app_id == app_id), None)
        self._record_item_failure("steam_features", message, game)


    def is_running(self):
        if self._library.is_running() or self._classification.is_running():
            return True

        if self._batch_thread is not None and self._batch_thread.isRunning():
            return True

        return any(thread.isRunning() for thread in self._combined_threads.values())


    def start_missing_steam_features(self, limit=25):
        if self._start_blocked():
            return "busy"
        games = self.missing_steam_feature_games()
        if not games:
            return "nothing"
        if limit is not None:
            games = games[:max(0, int(limit))]
        if not games:
            return "nothing"
        return self._start_batch(games, None, "steam_features", "Steam Features", "Checking features for")

    def start_all_remaining_steam_features(self):
        return self.start_missing_steam_features(limit=None)

    def start_oldest_steam_features(self, limit=25):
        if self._start_blocked():
            return "busy"

        if limit is None:
            # Full refresh: checked and previously unchecked games.
            # Existing selection methods exclude unavailable Store
            # listings and games that aren't backlog-eligible.
            games = self._oldest_first(
                self.steam_feature_refreshable_games()
                + self.missing_steam_feature_games(),
                "steam_features_updated_at",
            )
        else:
            # Rolling refresh: prefer the oldest checked entries.
            games = self.oldest_steam_feature_games(limit)

            # Retain our earlier fallback for libraries without
            # checked entries.
            if not games:
                games = self.missing_steam_feature_games()[
                    :max(0, int(limit))
                ]

        if not games:
            return "nothing"

        return self._start_batch(
            games,
            None,
            "steam_features",
            "Steam Features",
            "Refreshing features for",
        )

    def start_oldest_metadata_refresh(self, limit=100):
        if self._start_blocked():
            return "busy"

        games = self.oldest_metadata_games(limit)

        if not games:
            return "nothing"

        return self._start_batch(
            games=games,
            updater=update_metadata,
            source="metadata",
            task_name="Metadata refresh",
            action_text="Refreshing metadata for",
        )

    def start_oldest_hltb_refresh(self, limit=25):
        if self._start_blocked():
            return "busy"

        games = self.oldest_hltb_games(limit)

        if not games:
            return "nothing"

        return self._start_batch(
            games=games,
            updater=update_hltb,
            source="hltb",
            task_name="HLTB refresh",
            action_text="Refreshing HLTB for",
        )

    def start_changed_achievement_refresh(self, steam_id):
        if self._start_blocked():
            return "busy"

        games = self.changed_achievement_games()

        if not games:
            return "nothing"

        if steam_id is None:
            return "steam_id_required"

        return self._start_batch(
            games=games,
            updater=None,
            source="achievements",
            task_name="Changed achievements",
            action_text="Refreshing changed achievements for",
            steam_id=steam_id,
        )

    def _start_classification_followup(self, mode, steam_id):
        self._classification_followup = mode
        self._classification_followup_steam_id = steam_id
        self._classification_followup_succeeded = False

        self.status_changed.emit(
            "all",
            "Missing Data: Refreshing Steam classification...",
        )
        self.progress_changed.emit("all", 0, 0, True)
        self.status_changed.emit(
            "classification",
            "Steam Classification: Starting...",
        )
        self.progress_changed.emit("classification", 0, 0, True)

        if not self._classification.start(self.games):
            self._classification_followup = None
            self._classification_followup_steam_id = None
            self.progress_changed.emit("classification", 0, 0, False)
            self.progress_changed.emit("all", 0, 0, False)
            return "failed_to_start"

        self.busy_changed.emit(True)
        return "started"

    def refresh_statuses(self):
        self.status_changed.emit("library", f"Steam Library: {len(self.games)} games")

        classifier = self._classifier()
        eligible_games = [
            game for game in self.games if classifier.is_backlog_eligible(game)
        ]

        matched = sum(
            1 for game in eligible_games if game.hltb_match_status == "matched"
        )
        review = sum(1 for game in eligible_games if game.hltb_match_status == "review")
        no_match = sum(
            1 for game in eligible_games if game.hltb_match_status == "no_match"
        )
        hltb_pending = sum(1 for game in eligible_games if not game.hltb_checked)
        hltb_oldest = self._oldest_age_text(
            self.hltb_refreshable_games(),
            "hltb_updated_at",
        )

        self.status_changed.emit(
            "hltb",
            f"HLTB: {matched} matched | {review} review | {no_match} no match | "
            f"{hltb_pending} pending | oldest: {hltb_oldest}",
        )

        metadata_checked = sum(1 for game in self.games if game.metadata_checked)
        metadata_oldest = self._oldest_age_text(
            self.metadata_refreshable_games(),
            "metadata_updated_at",
        )

        self.status_changed.emit(
            "metadata",
            f"Genre / Tag Data: {metadata_checked} / {len(self.games)} checked | "
            f"oldest: {metadata_oldest}",
        )

        feature_games = [game for game in eligible_games]
        feature_checked = sum(game.steam_features_checked for game in feature_games)
        feature_unavailable = sum(game.steam_features_unavailable for game in feature_games)
        self.status_changed.emit(
            "steam_features",
            f"Steam Features: {feature_checked} / {len(feature_games)} checked | "
            f"{feature_unavailable} unavailable",
        )

        achievement_checked = sum(
            1 for game in eligible_games if game.achievements_checked
        )
        changed_achievements = self.changed_achievement_count()

        deck_checked = sum(game.steam_deck_checked for game in eligible_games)
        self.status_changed.emit(
            "steam_deck",
            f"Steam Deck: {deck_checked} / {len(eligible_games)} checked",
        )

        self.status_changed.emit(
            "achievements",
            f"Achievements: {achievement_checked} / {len(eligible_games)} checked | "
            f"{changed_achievements} changed since last check",
        )

        self.status_changed.emit("classification", self._classification_status_text())
        self.review_available_changed.emit(review > 0)

    def _classification_status_text(self):
        classified_games = [
            game for game in self.games if game.classification_updated_at is not None
        ]

        if not classified_games:
            return "Steam Classification: Not checked"

        counts = {}

        for game in classified_games:
            counts[game.steam_type] = counts.get(game.steam_type, 0) + 1

        parts = [
            f"{counts.get('game', 0)} game",
            f"{counts.get('software', 0)} software",
            f"{counts.get('dlc', 0)} DLC",
        ]

        if counts.get("video", 0):
            parts.append(f"{counts['video']} video")

        if counts.get("hardware", 0):
            parts.append(f"{counts['hardware']} hardware")

        if counts.get("test", 0):
            parts.append(f"{counts['test']} test")

        parts.append(f"{counts.get('unknown', 0)} unknown")

        pending = len(self.games) - len(classified_games)

        if pending:
            parts.append(f"{pending} pending")

        return "Steam Classification: " + " | ".join(parts)

    def start_library_refresh(self, steam_id):
        if self._start_blocked():
            return "busy"

        self._reset_failures()
        self._cancel_requested = False
        self._library_refresh_succeeded = False

        self.status_changed.emit("library", "Steam Library: Refreshing...")
        self.progress_changed.emit("library", 0, 0, True)

        if not self._library.start(steam_id, self.games):
            self.progress_changed.emit("library", 0, 0, False)

            return "failed_to_start"

        self.busy_changed.emit(True)

        return "started"

    def _queue_startup_recent_achievements(self):
        steam_id = self._startup_recent_steam_id
        self._startup_recent_steam_id = None

        if steam_id is not None:
            QTimer.singleShot(0, lambda: self._run_startup_recent_achievements(steam_id))

    def _run_startup_recent_achievements(self, steam_id, attempt=0):
        if self.is_running():
            if attempt < 8:
                QTimer.singleShot(
                    250,
                    lambda: self._run_startup_recent_achievements(steam_id, attempt + 1),
                )
            else:
                self.status_changed.emit(
                    "all", "Startup recent achievements skipped: update still busy"
                )
            return

        result = self.start_recent_achievement_refresh(steam_id)

        if result == "started":
            self._startup_recent_achievements_active = True
            self.status_changed.emit(
                "all", f"Startup: Refreshing recent achievements (0 / {self._batch_total})..."
            )
            self.progress_changed.emit("all", 0, self._batch_total, True)
        elif result == "nothing":
            self.status_changed.emit(
                "all", "Startup: No recent achievement changes need refreshing"
            )
        else:
            self.status_changed.emit("all", f"Recent achievements did not start: {result}")
    def start_startup_refresh(self, steam_id, update_missing=True):
        if self._start_blocked():
            return "busy"

        self._startup_refresh_active = True
        self._startup_steam_id = steam_id
        self._startup_update_missing = bool(update_missing)

        result = self.start_library_refresh(steam_id)

        if result != "started":
            self._startup_refresh_active = False
            self._startup_steam_id = None
            self._startup_update_missing = True

        return result

    def start_startup_missing_data(self, steam_id):
        if self._start_blocked():
            return "busy"

        result = self.start_all_missing(steam_id)

        if result == "started":
            self._startup_recent_steam_id = steam_id
        elif result == "nothing":
            self.status_changed.emit("all", "Startup: All eligible records already checked")
            self._startup_recent_steam_id = steam_id
            self._queue_startup_recent_achievements()
        else:
            self.status_changed.emit("all", f"Startup missing data did not start: {result}")

        return result

    def _continue_startup_updates(self, steam_id, attempt=0):
        if self.is_running():
            if attempt < 8:
                QTimer.singleShot(
                    250,
                    lambda: self._continue_startup_updates(steam_id, attempt + 1),
                )
            else:
                self.status_changed.emit(
                    "all", "Startup missing data skipped: another update is running"
                )
            return

        self.status_changed.emit("all", "Startup: Checking for missing data...")
        result = self.start_all_missing(steam_id)

        if result == "started":
            self._startup_recent_steam_id = steam_id
            return

        if result == "busy" and attempt < 8:
            QTimer.singleShot(
                250,
                lambda: self._continue_startup_updates(steam_id, attempt + 1),
            )
            return

        if result == "nothing":
            self.status_changed.emit("all", "Startup: All eligible records already checked")
            self._startup_recent_steam_id = steam_id
            self._queue_startup_recent_achievements()
            return

        self.status_changed.emit("all", f"Startup missing data did not start: {result}")

    def _library_succeeded(self, merged_games):
        self._library_refresh_succeeded = True
        self.games = merged_games

        self.games_changed.emit(merged_games)

        if self._library.last_data_changed:
            self.data_changed.emit()

        self.refresh_statuses()

    def _library_failed(self, message):
        self._library_refresh_succeeded = False
        self.status_changed.emit("library", "Steam Library: Refresh failed")

        failure_message = f"Steam library refresh failed: {message}"
        self._record_item_failure("library", failure_message)

        if self._startup_refresh_active:
            return

        self.error.emit("Steam Library", f"Library refresh failed:\n{message}")

    def _library_finished(self, was_cancelled):
        self.progress_changed.emit("library", 0, 0, False)

        if was_cancelled:
            self.status_changed.emit("library", "Steam Library: Refresh cancelled")

        startup_refresh = self._startup_refresh_active
        startup_steam_id = self._startup_steam_id
        startup_update_missing = self._startup_update_missing
        library_succeeded = self._library_refresh_succeeded

        self._startup_refresh_active = False
        self._startup_steam_id = None
        self._startup_update_missing = True
        self._library_refresh_succeeded = False
        self._cancel_requested = False

        if (
            startup_refresh
            and startup_update_missing
            and not was_cancelled
            and library_succeeded
        ):
            self.status_changed.emit("all", "Startup: Library refreshed; checking missing data next...")
            QTimer.singleShot(0, lambda: self._continue_startup_updates(startup_steam_id))

        self.busy_changed.emit(self.is_running())

    def start_classification(self):
        if self._start_blocked():
            return "busy"

        if not self.games:
            return "nothing"

        self._reset_failures()
        self._cancel_requested = False

        self.status_changed.emit("classification", "Steam Classification: Starting...")
        self.progress_changed.emit("classification", 0, 0, True)

        if not self._classification.start(self.games):
            self.progress_changed.emit("classification", 0, 0, False)

            return "failed_to_start"

        self.busy_changed.emit(True)

        return "started"

    def _classification_succeeded(self):
        if self._classification_followup is not None:
            self._classification_followup_succeeded = True

        self.data_changed.emit()
        self.refresh_statuses()

    def _classification_failed(self, message):
        self.status_changed.emit(
            "classification", "Steam Classification: Refresh failed"
        )
        self._record_item_failure(
            "classification",
            f"Steam classification failed: {message}",
        )
        self.error.emit(
            "Steam Classification", f"Steam classification failed:\n{message}"
        )

    def _classification_finished(self, was_cancelled):
        self.progress_changed.emit("classification", 0, 0, False)

        followup = self._classification_followup
        steam_id = self._classification_followup_steam_id
        succeeded = self._classification_followup_succeeded

        self._classification_followup = None
        self._classification_followup_steam_id = None
        self._classification_followup_succeeded = False

        if followup is not None:
            if was_cancelled:
                self._startup_recent_steam_id = None
                self.progress_changed.emit("all", 0, 0, False)
                self.status_changed.emit("all", "Missing Data: Cancelled")
                self._cancel_requested = False
                self.busy_changed.emit(self.is_running())
                return

            if not succeeded:
                self._startup_recent_steam_id = None
                self.progress_changed.emit("all", 0, 0, False)
                self.status_changed.emit(
                    "all",
                    "Missing Data: Steam classification failed",
                )
                self._cancel_requested = False
                self.busy_changed.emit(self.is_running())
                return

            self._cancel_requested = False
            result = self._start_missing_sources(steam_id, reset_failures=False)

            if result == "nothing":
                self._queue_startup_recent_achievements()
            elif result != "started":
                self._startup_recent_steam_id = None

            return

        if was_cancelled:
            self.status_changed.emit(
                "classification",
                "Steam Classification: Cancelled",
            )

        self._cancel_requested = False
        self.busy_changed.emit(self.is_running())

    def start_hltb_batch(self):
        classifier = self._classifier()
        games = [
            game
            for game in self.games
            if not game.hltb_checked
                and not game.hltb_match_locked
                and classifier.is_backlog_eligible(game)
        ]

        if not games:
            return "nothing"

        return self._start_batch(
            games=games[:BATCH_SIZE],
            updater=update_hltb,
            source="hltb",
            task_name="HLTB",
            action_text="Searching HLTB for",
        )

    def start_metadata_batch(self):
        games = [game for game in self.games if not game.metadata_checked]

        if not games:
            return "nothing"

        return self._start_batch(
            games=games[:BATCH_SIZE],
            updater=update_metadata,
            source="metadata",
            task_name="Metadata",
            action_text="Getting metadata for",
        )


    def start_recent_achievement_refresh(self, steam_id):
        games = self.recent_achievement_games()

        if not games:
            return "nothing"

        if steam_id is None:
            return "steam_id_required"

        return self._start_batch(
            games=games,
            updater=None,
            source="achievements",
            task_name="Recent achievements",
            action_text="Refreshing recent achievements for",
            steam_id=steam_id,
        )

    def start_achievement_batch(self, steam_id):
        classifier = self._classifier()
        games = [
            game
            for game in self.games
            if not game.achievements_checked and classifier.is_backlog_eligible(game)
        ]

        if not games:
            return "nothing"

        if steam_id is None:
            return "steam_id_required"

        games = games[:BATCH_SIZE]

        return self._start_batch(
            games=games,
            updater=None,
            source="achievements",
            task_name="Achievements",
            action_text="Checking achievements for",
            steam_id=steam_id,
        )


    def start_all_missing(self, steam_id=None):
        if self._start_blocked():
            return "busy"

        if not self.has_missing_data():
            return "nothing"

        if self.missing_data_needs_steam_id() and steam_id is None:
            return "steam_id_required"

        self._reset_failures()
        self._cancel_requested = False

        needs_classification = any(
            game.classification_updated_at is None for game in self.games
        )

        if needs_classification:
            return self._start_classification_followup(
                "missing",
                steam_id,
            )

        return self._start_missing_sources(
            steam_id,
            reset_failures=False,
        )


    def cancel(self):
        if not self.is_running():
            return

        self._cancel_requested = True

        if self._library.is_running():
            self.status_changed.emit(
                "library",
                "Steam Library: Stopping...",
            )

            self._library.cancel()

        if self._classification.is_running():
            self.status_changed.emit(
                "classification",
                "Steam Classification: Stopping...",
            )

            self._classification.cancel()

        if self._batch_worker is not None:
            if self._batch_source is not None:
                self.status_changed.emit(
                    self._batch_source,
                    f"{self._source_title(self._batch_source)}: Stopping...",
                )

            self._batch_worker.cancel()

        if self._combined_workers:
            label = (
                "Retry Failed" if self._combined_context == "retry" else "Missing Data"
            )
            self.status_changed.emit(
                "all",
                f"{label}: Stopping...",
            )

            for worker in self._combined_workers.values():
                worker.cancel()

    @staticmethod
    def _source_title(source):
        return {
            "hltb": "HLTB",
            "metadata": "Metadata",
            "achievements": "Achievements",
            "steam_features": "Steam Features",
            "steam_deck": "Steam Deck",
        }.get(source, source.title())
