"""Batch update execution for :class:`ui.updates.controller.UpdateController`.

The main UpdateController remains the sole QObject and owns all mutable job state.
This mixin creates the same workers and QThreads, with their original progress,
completion, cancellation, fresh-HLTB, and retry behavior.
"""

from functools import partial

from PySide6.QtCore import QThread

from game_updates import update_hltb, update_metadata
from workers import (
    AchievementUpdateWorker, BatchUpdateWorker, SteamFeatureUpdateWorker,
    SteamDeckCompatibilityWorker,
)

METADATA_UI_REFRESH_INTERVAL = 10


class BatchExecutionMixin:
    def _batch_status_changed(self, text):
        self.status_changed.emit(self._batch_source, text)

        # Steam totals are fetched before individual games are processed. Show
        # an indeterminate progress bar during this initial network phase.
        if (self._startup_recent_achievements_active
                and self._batch_source == "achievements"
                and "Loading Steam achievement totals" in text):
            self.status_changed.emit(
                "all",
                f"Startup: Checking Steam achievement totals for {self._batch_total} games...",
            )
            self.progress_changed.emit("all", 0, 0, True)
            self.progress_changed.emit("achievements", 0, 0, True)

    def _combined_status_changed(self, source, text):
        self.status_changed.emit(source, text)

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
            "hltb_match_locked",
        ):
            setattr(target_game, attribute, getattr(source_game, attribute, None))

    def start_selected_refresh(
        self,
        source,
        games,
        steam_id=None,
    ):
        if self._start_blocked():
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
            if any(game.hltb_match_locked for game in eligible_games):
                return "protected"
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
        if self._start_blocked():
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
        elif source == "steam_deck":
            self._batch_worker = SteamDeckCompatibilityWorker(games)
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
            games_by_id = {game.app_id: game for game in self._batch_games}
            self._batch_worker.item_failed_detail.connect(
                lambda app_id, message, source=source, games_by_id=games_by_id:
                    self._record_worker_failure(source, app_id, message, games_by_id)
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

        if self._startup_recent_achievements_active and self._batch_source == "achievements":
            self.status_changed.emit(
                "all", f"Startup: Refreshing recent achievements ({completed} / {total})..."
            )
            self.progress_changed.emit("all", completed, total, True)

        if self._batch_source in {"metadata", "steam_features", "steam_deck"}:
            self.data_changed.emit()

    def _batch_finished(self):
        source = self._batch_source
        was_cancelled = self._cancel_requested
        processed = self._batch_completed
        total = self._batch_total
        failure_count = len(self._failures)
        startup_recent = self._startup_recent_achievements_active and source == "achievements"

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

        if startup_recent:
            self._startup_recent_achievements_active = False
            self.progress_changed.emit("all", 0, 0, False)
            if was_cancelled:
                summary = f"Startup: Recent achievements refresh cancelled ({processed} / {total} processed)"
            elif failure_count:
                summary = (
                    f"Startup: Recent achievements refresh finished with {failure_count} "
                    f"failed update(s) ({processed} / {total} processed)"
                )
            elif processed < total:
                summary = (
                    f"Startup: Recent achievements refresh failed to finish "
                    f"({processed} / {total} processed)"
                )
            else:
                summary = f"Startup: Recent achievements refresh complete ({processed} / {total})"
            self.status_changed.emit("all", summary)

        self.busy_changed.emit(self.is_running())

    def _start_missing_sources(self, steam_id, reset_failures=True):
        if reset_failures:
            self._reset_failures()

        classifier = self._classifier()
        hltb_games = [
            game
            for game in self.games
            if not game.hltb_checked
            and not game.hltb_match_locked
            and classifier.is_backlog_eligible(game)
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

        deck_games = self.missing_steam_deck_games()

        if not hltb_games and not metadata_games and not achievement_games and not feature_games and not deck_games:
            self.progress_changed.emit("all", 0, 0, False)
            self.status_changed.emit("all", "Missing Data: Complete")
            self.busy_changed.emit(False)
            return "nothing"

        if achievement_games and steam_id is None:
            return "steam_id_required"

        self._combined_total = (
            len(hltb_games) + len(metadata_games) + len(achievement_games)
            + len(feature_games) + len(deck_games)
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
        if deck_games:
            self._combined_progress["steam_deck"] = 0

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

        if deck_games:
            self._start_combined_source(
                source="steam_deck",
                games=deck_games,
                updater=None,
                action_text="Checking Steam Deck compatibility for",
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
        elif source == "steam_deck":
            worker = SteamDeckCompatibilityWorker(games)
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
        games_by_id = {game.app_id: game for game in games}
        if source == "steam_features":
            worker.item_failed.connect(
                lambda app_id, message, games_by_id=games_by_id:
                    self._record_worker_failure("steam_features", app_id, message, games_by_id)
            )
        else:
            worker.item_failed_detail.connect(
                lambda app_id, message, source=source, games_by_id=games_by_id:
                    self._record_worker_failure(source, app_id, message, games_by_id)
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

        if source in {"metadata", "steam_features", "steam_deck"} and (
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

        for source in ("hltb", "metadata", "achievements", "steam_features", "steam_deck"):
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
            if not game.hltb_checked
            and not game.hltb_match_locked
            and classifier.is_backlog_eligible(game)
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
            if not game.achievements_checked
            and classifier.is_backlog_eligible(game)
        )
        remaining += len(self.missing_steam_deck_games())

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
        if self._start_blocked():
            return "busy"

        games_by_id = {game.app_id: game for game in self.games}
        grouped = {"hltb": [], "metadata": [], "achievements": [], "steam_features": [], "steam_deck": []}

        for failure in self._failures:
            if not isinstance(failure, dict):
                continue
            source = failure.get("source")
            app_id = failure.get("app_id")

            if source not in grouped or app_id is None:
                continue

            game = games_by_id.get(app_id)

            if (
                game is not None
                and game not in grouped[source]
                and not (
                    source == "hltb"
                    and game.hltb_match_locked
                )
            ):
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

        if grouped["steam_deck"]:
            self._start_combined_source(
                source="steam_deck",
                games=grouped["steam_deck"],
                updater=None,
                action_text="Retrying Steam Deck compatibility for",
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
