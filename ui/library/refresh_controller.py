"""Background workers used by the Library's selected-game actions."""

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from api.hltb_api import get_hltb_candidate_by_reference
from game_updates import update_achievements, update_hltb, update_metadata


class SelectedGameRefreshSignals(QObject):
    result_ready = Signal(str, object, object)
    failed = Signal(str, object, str)
    finished = Signal()


class SelectedGameRefreshWorker(QRunnable):
    def __init__(self, source, game, steam_id=None, steam_api_key=None):
        super().__init__()
        self.source = source
        self.game = game
        self.steam_id = steam_id
        self.steam_api_key = steam_api_key
        self.signals = SelectedGameRefreshSignals()

    def run(self):
        try:
            if self.source == "hltb":
                update_hltb(self.game)
            elif self.source == "metadata":
                update_metadata(self.game)
            elif self.source == "achievements":
                if not self.steam_id:
                    raise ValueError("A SteamID64 is required to refresh achievements.")
                if not self.steam_api_key:
                    raise ValueError("A Steam Web API key is required to refresh achievements.")
                update_achievements(self.game, self.steam_id, self.steam_api_key)
            else:
                raise ValueError(f"Unknown selected-game refresh source: {self.source}")

            self.signals.result_ready.emit(self.source, self.game, None)
        except Exception as error:  # noqa: BLE001
            self.signals.failed.emit(self.source, self.game, f"{type(error).__name__}: {error}")
        finally:
            self.signals.finished.emit()


class SelectedGameRefreshController(QObject):
    busy_changed = Signal(bool)
    succeeded = Signal(str, object)
    failed = Signal(str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread_pool = QThreadPool.globalInstance()
        self._busy = False
        self._active_worker = None

    def is_running(self):
        return self._busy

    def start(self, source, game, steam_id=None, steam_api_key=None):
        if self._busy or game is None:
            return False

        self._busy = True
        self.busy_changed.emit(True)
        worker = SelectedGameRefreshWorker(source, game, steam_id=steam_id, steam_api_key=steam_api_key)
        self._active_worker = worker
        worker.signals.result_ready.connect(self._apply_result)
        worker.signals.failed.connect(self.failed.emit)
        worker.signals.finished.connect(self._finished)
        self.thread_pool.start(worker)
        return True

    def _apply_result(self, source, game, _result):
        self.succeeded.emit(source, game)

    def _finished(self):
        self._active_worker = None
        self._busy = False
        self.busy_changed.emit(False)


class ManualHltbLookupSignals(QObject):
    result_ready = Signal(object, object)
    failed = Signal(object, str)
    finished = Signal()


class ManualHltbLookupWorker(QRunnable):
    def __init__(self, game, reference):
        super().__init__()
        self.game = game
        self.reference = reference
        self.signals = ManualHltbLookupSignals()

    def run(self):
        try:
            candidate = get_hltb_candidate_by_reference(self.reference)
            self.signals.result_ready.emit(self.game, candidate)
        except Exception as error:  # noqa: BLE001
            self.signals.failed.emit(self.game, f"{type(error).__name__}: {error}")
        finally:
            self.signals.finished.emit()