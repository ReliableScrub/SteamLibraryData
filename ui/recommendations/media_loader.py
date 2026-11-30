"""Shared asynchronous artwork and Steam description loading for recommendation cards."""

import requests
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from shiboken6 import isValid

from storage.image_cache import get_cached_image_path, get_game_image
from ui.store_description_loader import StoreDescriptionWorker


class _ImageWorkerSignals(QObject):
    loaded = Signal(int, object)


class _ImageWorker(QRunnable):
    def __init__(self, app_id):
        super().__init__()
        self.app_id = app_id
        self.signals = _ImageWorkerSignals()

    def run(self):
        try:
            image_path = str(get_game_image(self.app_id))
        except (requests.RequestException, OSError, ValueError):
            image_path = None
        self.signals.loaded.emit(self.app_id, image_path)


class RecommendationMediaLoader(QObject):
    """Deduplicate async requests; deliver artwork only to still-current cards."""

    description_loaded = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._image_targets = {}
        self._images_in_flight = set()
        self._descriptions_in_flight = set()

    def request_image(self, app_id, card):
        cached_path = get_cached_image_path(app_id)
        if cached_path.exists():
            if isValid(card):
                card.set_image(app_id, str(cached_path))
            return

        targets = self._image_targets.setdefault(app_id, [])
        if card not in targets:
            targets.append(card)
        if app_id in self._images_in_flight:
            return

        self._images_in_flight.add(app_id)
        worker = _ImageWorker(app_id)
        worker.signals.loaded.connect(self._image_loaded)
        self._pool.start(worker)

    def _image_loaded(self, app_id, image_path):
        self._images_in_flight.discard(app_id)
        cards = self._image_targets.pop(app_id, [])
        for card in cards:
            if isValid(card):
                # RecommendationGameCard.set_image ignores stale AppIDs.
                card.set_image(app_id, image_path)

    def request_description(self, game):
        if game.steam_short_description is not None:
            return
        if game.app_id in self._descriptions_in_flight:
            return

        self._descriptions_in_flight.add(game.app_id)
        worker = StoreDescriptionWorker(game.app_id)
        worker.signals.loaded.connect(self._description_loaded)
        worker.signals.failed.connect(self._description_failed)
        self._pool.start(worker)

    def _description_loaded(self, app_id, description):
        self._descriptions_in_flight.discard(app_id)
        self.description_loaded.emit(app_id, description)

    def _description_failed(self, app_id, _message):
        self._descriptions_in_flight.discard(app_id)
