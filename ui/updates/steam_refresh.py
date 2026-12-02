"""Steam classification and owned-library synchronization controllers.

Kept independent from UpdateController orchestration. Storage persistence hooks
allow the historical ``ui.updates.controller`` entrypoint to remain patchable.
"""

from PySide6.QtCore import QObject, QThread, Signal

from storage.database import save_steam_classifications, sync_steam_library
from workers import SteamClassificationWorker, SteamLibraryRefreshWorker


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

    def _persist_classifications(self, classifications):
        return save_steam_classifications(classifications)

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
            updated_at = self._persist_classifications(classifications)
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

    def _persist_library(self, steam_games):
        return sync_steam_library(steam_games)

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
            self._persist_library(steam_games)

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
