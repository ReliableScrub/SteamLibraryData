import time
from functools import partial

from PySide6.QtCore import QObject, QThread, QTimer, Signal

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
METADATA_UI_REFRESH_INTERVAL = 10
SECONDS_PER_DAY = 24 * 60 * 60


class SteamClassificationController(QObject):
    status_changed = Signal(str)
    succeeded = Signal()
    failed = Signal(str)
    finished = Signal(bool)

    def __init__(self, steam_api_key, parent=None):
        super().__init__(parent)

        self.steam_api_key = steam_api_key
        self.thread = None
        self.worker = None
        self._games = None
        self._cancel_requested = False

    def is_running(self):
        return self.thread is not None and self.thread.isRunning()

    def start(self, games):
        if self.is_running() or not games:
            return False

        self._games = games
        self._cancel_requested = False
        owned_app_ids = {game.app_id for game in games}
        self.thread = QThread()
        self.worker = SteamClassificationWorker(owned_app_ids, self.steam_api_key)

        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.status_changed.connect(self.status_changed.emit)

        self.worker.succeeded.connect(self._save_results)
        self.worker.failed.connect(self.failed.emit)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)

        self.thread.finished.connect(self._thread_finished)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

        return True

    def cancel(self):
        if not self.is_running():
            return

        self._cancel_requested = True

        if self.worker is not None:
            self.worker.cancel()

    def _save_results(self, classifications):
        if self._games is None:
            self.failed.emit("Classification completed without an active game list.")

            return

        expected_app_ids = {game.app_id for game in self._games}
        returned_app_ids = set(classifications)

        if returned_app_ids != expected_app_ids:
            missing = expected_app_ids - returned_app_ids
            unexpected = returned_app_ids - expected_app_ids

            self.failed.emit(
                f"Steam classification returned an incomplete or unexpected result. Missing IDs: {len(missing)}. Unexpected IDs: {len(unexpected)}."
            )

            return

        try:
            updated_at = save_steam_classifications(classifications)
        except Exception as error:  # noqa: BLE001
            self.failed.emit(
                f"Classification completed, but the results could not be saved. {type(error).__name__}: {error}"
            )

            return

        for game in self._games:
            game.steam_type = classifications[game.app_id]
            game.classification_updated_at = updated_at

        self.succeeded.emit()

    def _thread_finished(self):
        was_cancelled = self._cancel_requested
        self.worker = None
        self.thread = None
        self._games = None
        self._cancel_requested = False

        self.finished.emit(was_cancelled)


class SteamLibraryRefreshController(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal(bool)

    def __init__(self, steam_api_key, parent=None):
        super().__init__(parent)

        self.steam_api_key = steam_api_key
        self.thread = None
        self.worker = None
        self._existing_games = None
        self._cancel_requested = False
        self.last_data_changed = False

    def is_running(self):
        return self.thread is not None and self.thread.isRunning()

    def start(self, steam_id, existing_games):
        if self.is_running():
            return False

        self._existing_games = existing_games
        self._cancel_requested = False
        self.last_data_changed = False
        self.thread = QThread()
        self.worker = SteamLibraryRefreshWorker(steam_id, self.steam_api_key)

        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.succeeded.connect(self._process_results)

        self.worker.failed.connect(self.failed.emit)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._thread_finished)

        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

        return True

    def cancel(self):
        if not self.is_running():
            return

        self._cancel_requested = True

        if self.worker is not None:
            self.worker.cancel()

    def _process_results(self, steam_games):
        if self._existing_games is None:
            self.failed.emit("Steam library refresh completed without an active library.")
            return

        try:
            steam_games = list(steam_games)
            existing_by_app_id = {game.app_id: game for game in self._existing_games}
            incoming_app_ids = {game.app_id for game in steam_games}
            data_changed = incoming_app_ids != set(existing_by_app_id)
            merged_games = []
            pending_changes = []

            for steam_game in steam_games:
                existing_game = existing_by_app_id.get(steam_game.app_id)
                if existing_game is None:
                    merged_games.append(steam_game)
                    continue

                changed = (
                    existing_game.name != steam_game.name
                    or existing_game.playtime_minutes != steam_game.playtime_minutes
                    or existing_game.playtime_2weeks_minutes != steam_game.playtime_2weeks_minutes
                    or existing_game.last_played_timestamp != steam_game.last_played_timestamp
                )
                if changed:
                    data_changed = True
                    pending_changes.append((existing_game, steam_game))
                merged_games.append(existing_game)

            # No in-memory Game object changes until all SQLite writes commit.
            sync_steam_library(steam_games)

            for existing_game, steam_game in pending_changes:
                existing_game.name = steam_game.name
                existing_game.playtime_minutes = steam_game.playtime_minutes
                existing_game.playtime_2weeks_minutes = steam_game.playtime_2weeks_minutes
                existing_game.last_played_timestamp = steam_game.last_played_timestamp

            self.last_data_changed = data_changed

        except Exception as error:  # noqa: BLE001
            self.failed.emit(
                f"Could not save the refreshed Steam library. "
                f"{type(error).__name__}: {error}"
            )
            return

        self.succeeded.emit(merged_games)

    def _thread_finished(self):
        was_cancelled = self._cancel_requested
        self.worker = None
        self.thread = None
        self._existing_games = None
        self._cancel_requested = False

        self.finished.emit(was_cancelled)


class UpdateController(QObject):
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
        self._library_refresh_succeeded = False

        self._library.succeeded.connect(self._library_succeeded)
        self._library.failed.connect(self._library_failed)
        self._library.finished.connect(self._library_finished)

        self._classification.status_changed.connect(
            lambda text: self.status_changed.emit("classification", text)
        )
        self._classification.succeeded.connect(self._classification_succeeded)
        self._classification.failed.connect(self._classification_failed)
        self._classification.finished.connect(self._classification_finished)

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

    @staticmethod
    def _failure_game(message, games, completed):
        if " failed for " not in str(message):
            return None

        if not 0 <= completed < len(games):
            return None

        game = games[completed]
        return game if game.name in str(message) else None

    def _record_batch_failure(self, source, message):
        game = self._failure_game(message, self._batch_games, self._batch_completed)
        self._record_item_failure(source, message, game)

    def _record_combined_failure(self, source, message):
        games = self._combined_games.get(source, [])
        completed = self._combined_progress.get(source, 0)
        game = self._failure_game(message, games, completed)
        self._record_item_failure(source, message, game)

    def _record_feature_failure(self, app_id, message):
        game = next((g for g in self._batch_games if g.app_id == app_id), None)
        self._record_item_failure("steam_features", message, game)

    def _batch_status_changed(self, text):
        self.status_changed.emit(self._batch_source, text)

    def _combined_status_changed(self, source, text):
        self.status_changed.emit(source, text)

    def is_running(self):
        if self._library.is_running() or self._classification.is_running():
            return True

        if self._batch_thread is not None and self._batch_thread.isRunning():
            return True

        return any(thread.isRunning() for thread in self._combined_threads.values())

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

    def start_missing_steam_features(self, limit=25):
        if self.is_running():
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
        if self.is_running():
            return "busy"
        games = self.oldest_steam_feature_games(limit)
        return self._start_batch(games, None, "steam_features", "Steam Features", "Refreshing features for") if games else "nothing"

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

    def start_oldest_metadata_refresh(self, limit=100):
        if self.is_running():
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
        if self.is_running():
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
        if self.is_running():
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
        if self.is_running():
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
            self.status_changed.emit("all", "Startup: Refreshing recent achievements...")
        elif result not in {"nothing", "started"}:
            self.status_changed.emit("all", f"Recent achievements did not start: {result}")
            
    def start_startup_refresh(self, steam_id, update_missing=True):
        if self.is_running():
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
        if self.is_running():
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
        if self.is_running():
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
            if not game.hltb_checked and classifier.is_backlog_eligible(game)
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

    @staticmethod
    def _copy_hltb_state(source_game, target_game):
        for attribute in (
            "hltb_main",
            "hltb_main_extra",
            "hltb_completionist",
            "hltb_all_styles",
            "hltb_match_name",
            "hltb_similarity",
            "hltb_game_id",
            "hltb_web_link",
            "hltb_match_status",
            "hltb_checked",
            "hltb_updated_at",
        ):
            setattr(target_game, attribute, getattr(source_game, attribute, None))

    def start_selected_refresh(
        self,
        source,
        games,
        steam_id=None,
    ):
        if self.is_running():
            return "busy"

        controller_by_app_id = {game.app_id: game for game in self.games}

        selected_games = []
        requested_games = {}
        seen_app_ids = set()

        for requested_game in games:
            if requested_game is None:
                continue

            app_id = requested_game.app_id

            if app_id in seen_app_ids:
                continue

            controller_game = controller_by_app_id.get(app_id)

            if controller_game is None:
                continue

            seen_app_ids.add(app_id)
            selected_games.append(controller_game)
            requested_games[app_id] = requested_game

        if not selected_games:
            return "nothing"

        if source == "metadata":
            return self._start_batch(
                games=selected_games,
                updater=update_metadata,
                source="metadata",
                task_name="Selected metadata refresh",
                action_text="Refreshing metadata for",
            )

        classifier = self._classifier()
        eligible_games = [
            game for game in selected_games if classifier.is_backlog_eligible(game)
        ]

        if not eligible_games:
            return "nothing"

        if source == "hltb":
            # An explicit Refresh Selected action must behave like the single-game
            # HLTB refresh: perform a genuinely fresh lookup instead of reusing
            # process-local query results from an earlier bulk/stale-data run.
            # The batch worker may still request cancellation between games; we
            # intentionally do not pass that callback into update_hltb(), because
            # hltb_api treats a callback as a cache-aware bulk lookup.
            requested_eligible_games = []

            for controller_game in eligible_games:
                requested_game = requested_games.get(
                    controller_game.app_id,
                    controller_game,
                )
                requested_eligible_games.append(requested_game)

            def selected_hltb_updater(game, cancel_requested=None):
                update_hltb(game)

                controller_game = controller_by_app_id.get(game.app_id)

                if controller_game is not None and controller_game is not game:
                    self._copy_hltb_state(game, controller_game)

            return self._start_batch(
                games=requested_eligible_games,
                updater=selected_hltb_updater,
                source="hltb",
                task_name="Selected HLTB refresh",
                action_text="Refreshing HLTB for",
            )

        if source == "achievements":
            if steam_id is None:
                return "steam_id_required"

            return self._start_batch(
                games=eligible_games,
                updater=None,
                source="achievements",
                task_name="Selected achievement refresh",
                action_text="Refreshing achievements for",
                steam_id=steam_id,
            )

        return "unknown_source"

    def _start_batch(
        self,
        games,
        updater,
        source,
        task_name,
        action_text,
        steam_id=None,
    ):
        if self.is_running():
            return "busy"

        self._reset_failures()
        self._cancel_requested = False
        self._batch_source = source
        self._batch_games = list(games)
        self._batch_completed = 0
        self._batch_total = len(games)

        self.progress_changed.emit(source, 0, len(games), True)

        self._batch_thread = QThread()

        if source == "steam_features":
            self._batch_worker = SteamFeatureUpdateWorker(games)
        elif source == "achievements":
            self._batch_worker = AchievementUpdateWorker(
                games,
                steam_id,
                self.steam_api_key,
                task_name,
                action_text,
            )
        else:
            self._batch_worker = BatchUpdateWorker(
                games,
                updater,
                task_name,
                action_text,
                cancel_aware=(source == "hltb"),
            )

        self._batch_worker.moveToThread(self._batch_thread)
        self._batch_thread.started.connect(self._batch_worker.run)
        self._batch_worker.status_changed.connect(self._batch_status_changed)

        self._batch_worker.progress_changed.connect(self._batch_progress)
        if source == "steam_features":
            self._batch_worker.item_failed.connect(self._record_feature_failure)
        else:
            self._batch_worker.item_failed.connect(
                lambda message, source=source: self._record_batch_failure(source, message)
            )
        self._batch_worker.finished.connect(self._batch_thread.quit)
        self._batch_worker.finished.connect(self._batch_worker.deleteLater)

        self._batch_thread.finished.connect(self._batch_finished)
        self._batch_thread.finished.connect(self._batch_thread.deleteLater)
        self._batch_thread.start()
        self.busy_changed.emit(True)

        return "started"

    def _batch_progress(self, completed, total):
        self._batch_completed = completed

        self.progress_changed.emit(
            self._batch_source,
            completed,
            total,
            True,
        )

        if self._batch_source in {"metadata", "steam_features"}:
            self.data_changed.emit()

    def _batch_finished(self):
        source = self._batch_source
        was_cancelled = self._cancel_requested
        processed = self._batch_completed
        failure_count = len(self._failures)

        if source is not None:
            self.progress_changed.emit(source, 0, 0, False)

        self._batch_worker = None
        self._batch_thread = None
        self._batch_source = None
        self._batch_games = []
        self._batch_completed = 0
        self._batch_total = 0
        self._cancel_requested = False

        self.data_changed.emit()
        self.refresh_statuses()

        if source is not None and was_cancelled:
            self.status_changed.emit(
                source,
                f"{self._source_title(source)}: Cancelled - "
                f"{processed} processed, {failure_count} failed",
            )
        elif source is not None and failure_count:
            succeeded = max(processed - failure_count, 0)
            self.status_changed.emit(
                source,
                f"{self._source_title(source)}: Complete - "
                f"{succeeded} succeeded, {failure_count} failed",
            )

        self.busy_changed.emit(self.is_running())

    def start_all_missing(self, steam_id=None):
        if self.is_running():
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

    def _start_missing_sources(self, steam_id, reset_failures=True):
        if reset_failures:
            self._reset_failures()

        classifier = self._classifier()
        hltb_games = [
            game
            for game in self.games
            if not game.hltb_checked and classifier.is_backlog_eligible(game)
        ]
        metadata_games = [game for game in self.games if not game.metadata_checked]
        achievement_games = [
            game
            for game in self.games
            if not game.achievements_checked and classifier.is_backlog_eligible(game)
        ]

        feature_games = [
            game for game in self.games
            if classifier.is_backlog_eligible(game)
            and not game.steam_features_checked
            and not game.steam_features_unavailable
        ]

        if not hltb_games and not metadata_games and not achievement_games and not feature_games:
            self.progress_changed.emit("all", 0, 0, False)
            self.status_changed.emit("all", "Missing Data: Complete")
            self.busy_changed.emit(False)
            return "nothing"

        if achievement_games and steam_id is None:
            return "steam_id_required"

        self._combined_total = (
            len(hltb_games) + len(metadata_games) + len(achievement_games) + len(feature_games)
        )
        self._combined_progress = {}
        self._combined_games = {}
        self._combined_context = "missing"

        if hltb_games:
            self._combined_progress["hltb"] = 0
        if metadata_games:
            self._combined_progress["metadata"] = 0
        if achievement_games:
            self._combined_progress["achievements"] = 0
        if feature_games:
            self._combined_progress["steam_features"] = 0

        self.status_changed.emit("all", "Missing Data: Updating...")
        self.progress_changed.emit(
            "all",
            0,
            self._combined_total,
            True,
        )

        if hltb_games:
            self._start_combined_source(
                source="hltb",
                games=hltb_games,
                updater=update_hltb,
                action_text="Searching HLTB for",
            )

        if metadata_games:
            self._start_combined_source(
                source="metadata",
                games=metadata_games,
                updater=update_metadata,
                action_text="Getting metadata for",
            )

        if achievement_games:
            self._start_combined_source(
                source="achievements",
                games=achievement_games,
                updater=None,
                action_text="Checking achievements for",
                steam_id=steam_id,
            )

        if feature_games:
            self._start_combined_source(
                source="steam_features",
                games=feature_games,
                updater=None,
                action_text="Checking Steam features for",
            )

        self.busy_changed.emit(True)
        return "started"

    def _start_combined_source(
        self,
        source,
        games,
        updater,
        action_text,
        steam_id=None,
        cancel_aware=None,
    ):
        games = list(games)
        self._combined_games[source] = games
        self.progress_changed.emit(source, 0, len(games), True)

        thread = QThread()

        if source == "steam_features":
            worker = SteamFeatureUpdateWorker(games)
        elif source == "achievements":
            worker = AchievementUpdateWorker(
                games,
                steam_id,
                self.steam_api_key,
                self._source_title(source),
                action_text,
            )
        else:
            if cancel_aware is None:
                cancel_aware = source == "hltb"

            worker = BatchUpdateWorker(
                games,
                updater,
                self._source_title(source),
                action_text,
                cancel_aware=cancel_aware,
            )

        self._combined_threads[source] = thread
        self._combined_workers[source] = worker

        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.status_changed.connect(
            lambda text, source=source: self._combined_status_changed(source, text)
        )
        worker.progress_changed.connect(
            lambda completed, total, source=source: self._combined_source_progress(
                source,
                completed,
                total,
            )
        )
        if source == "steam_features":
            worker.item_failed.connect(
                lambda app_id, message: self._record_item_failure(
                    "steam_features", message, next((g for g in games if g.app_id == app_id), None)
                )
            )
        else:
            worker.item_failed.connect(
                lambda message, source=source: self._record_combined_failure(source, message)
            )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(
            partial(
                self._combined_thread_finished,
                source,
                thread,
            )
        )
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _combined_source_progress(self, source, completed, total):
        self._combined_progress[source] = completed

        self.progress_changed.emit(
            source,
            completed,
            total,
            True,
        )

        overall_completed = sum(self._combined_progress.values())

        self.progress_changed.emit(
            "all",
            overall_completed,
            self._combined_total,
            True,
        )

        if source in {"metadata", "steam_features"} and (
            completed == 1
            or completed % METADATA_UI_REFRESH_INTERVAL == 0
            or completed == total
        ):
            self.data_changed.emit()

    def _combined_thread_finished(self, source, thread):
        current_thread = self._combined_threads.get(source)

        if current_thread is not thread:
            return

        self._combined_workers.pop(source, None)
        self._combined_threads.pop(source, None)

        if not self._combined_threads:
            self._finish_combined()

    def _finish_combined(self):
        was_cancelled = self._cancel_requested
        completed_context = self._combined_context
        processed = sum(self._combined_progress.values())
        failure_count = len(self._failures)

        for source in ("hltb", "metadata", "achievements", "steam_features"):
            self.progress_changed.emit(source, 0, 0, False)

        self.progress_changed.emit("all", 0, 0, False)
        self.data_changed.emit()
        self.refresh_statuses()

        classifier = self._classifier()
        remaining = sum(
            1 for game in self.games if game.classification_updated_at is None
        )
        remaining += sum(
            1
            for game in self.games
            if not game.hltb_checked and classifier.is_backlog_eligible(game)
        )
        remaining += sum(1 for game in self.games if not game.metadata_checked)
        remaining += sum(
            1 for game in self.games
            if classifier.is_backlog_eligible(game)
            and not game.steam_features_checked
            and not game.steam_features_unavailable
        )
        remaining += sum(
            1
            for game in self.games
            if not game.achievements_checked and classifier.is_backlog_eligible(game)
        )

        if self._combined_context == "retry":
            if was_cancelled:
                text = f"Retry Failed: Cancelled - {processed} processed"
            elif failure_count:
                text = f"Retry Failed: Complete with {failure_count} failures"
            else:
                text = "Retry Failed: Complete"

            self.status_changed.emit("all", text)
        elif was_cancelled:
            self.status_changed.emit(
                "all",
                f"Missing Data: Cancelled - {processed} processed, "
                f"{failure_count} failed, {remaining} still unchecked",
            )
        elif failure_count:
            self.status_changed.emit(
                "all",
                f"Missing Data: Complete with {failure_count} failures "
                f"({remaining} still unchecked)",
            )
        elif remaining == 0:
            self.status_changed.emit("all", "Missing Data: Complete")
        else:
            self.status_changed.emit(
                "all",
                f"Missing Data: {remaining} still unchecked",
            )

        self._combined_progress = {}
        self._combined_total = 0
        self._combined_games = {}
        self._combined_context = "missing"
        self._cancel_requested = False
        self.busy_changed.emit(self.is_running())
        if completed_context == "missing" and not was_cancelled:
            self._queue_startup_recent_achievements()
        elif was_cancelled:
            self._startup_recent_steam_id = None

    def retry_failures(self, steam_id=None):
        if self.is_running():
            return "busy"

        games_by_id = {game.app_id: game for game in self.games}
        grouped = {"hltb": [], "metadata": [], "achievements": [], "steam_features": []}

        for failure in self._failures:
            if not isinstance(failure, dict):
                continue
            source = failure.get("source")
            app_id = failure.get("app_id")

            if source not in grouped or app_id is None:
                continue

            game = games_by_id.get(app_id)

            if game is not None and game not in grouped[source]:
                grouped[source].append(game)

        if not any(grouped.values()):
            return "nothing"

        if grouped["achievements"] and steam_id is None:
            return "steam_id_required"

        self._reset_failures()
        self._cancel_requested = False
        self._combined_context = "retry"
        self._combined_total = sum(len(games) for games in grouped.values())
        self._combined_progress = {
            source: 0 for source, games in grouped.items() if games
        }
        self._combined_games = {}

        self.status_changed.emit("all", "Retry Failed: Updating...")
        self.progress_changed.emit("all", 0, self._combined_total, True)

        if grouped["hltb"]:

            def fresh_hltb(game, cancel_requested=None):
                update_hltb(game)

            self._start_combined_source(
                source="hltb",
                games=grouped["hltb"],
                updater=fresh_hltb,
                action_text="Retrying HLTB for",
                cancel_aware=False,
            )

        if grouped["metadata"]:
            self._start_combined_source(
                source="metadata",
                games=grouped["metadata"],
                updater=update_metadata,
                action_text="Retrying metadata for",
            )

        if grouped["steam_features"]:
            self._start_combined_source(
                source="steam_features",
                games=grouped["steam_features"],
                updater=None,
                action_text="Retrying Steam Features for",
            )

        if grouped["achievements"]:
            self._start_combined_source(
                source="achievements",
                games=grouped["achievements"],
                updater=None,
                action_text="Retrying achievements for",
                steam_id=steam_id,
            )

        self.busy_changed.emit(True)
        return "started"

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
        }.get(source, source.title())
