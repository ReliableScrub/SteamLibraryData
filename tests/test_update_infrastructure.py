"""Regression tests for Steam controller extraction and structured failures.

These tests do not access Steam, HLTB, or the database. They use real Qt
signals but call worker run() synchronously, without creating a QThread.
"""

import pytest

from game import Game
from ui.updates.controller import (
    SteamClassificationController,
    SteamLibraryRefreshController,
    UpdateController,
)
from ui.updates.steam_refresh import (
    SteamClassificationController as ExtractedClassificationController,
    SteamLibraryRefreshController as ExtractedLibraryController,
)
from workers import AchievementUpdateWorker, BatchUpdateWorker


def test_steam_refresh_controllers_are_extracted_and_imports_still_work():
    assert issubclass(SteamClassificationController, ExtractedClassificationController)
    assert issubclass(SteamLibraryRefreshController, ExtractedLibraryController)


def test_batch_worker_reports_explicit_app_id_and_legacy_message(qapp):
    first = Game(101, "Repeated Name", 0)
    second = Game(202, "Repeated Name", 0)
    details = []
    legacy = []

    def update(game):
        if game.app_id == 202:
            raise ValueError("deliberately failed for Repeated Name")

    worker = BatchUpdateWorker([first, second], update, "Metadata", "Updating")
    worker.item_failed_detail.connect(lambda app_id, message: details.append((app_id, message)))
    worker.item_failed.connect(legacy.append)
    worker.run()

    assert len(details) == 1
    assert details[0][0] == 202
    assert "deliberately failed" in details[0][1]
    assert legacy == [details[0][1]]


def test_cancelled_batch_has_no_structured_failure(qapp):
    from api.hltb_api import HLTBCancelled

    game = Game(11, "Cancelled", 0)
    details = []

    def updater(game, cancel_requested=None):
        worker.cancel()
        raise HLTBCancelled("User cancelled")

    worker = BatchUpdateWorker([game], updater, "HLTB", "Updating", cancel_aware=True)
    worker.item_failed_detail.connect(lambda app_id, message: details.append((app_id, message)))
    worker.run()
    assert details == []


def test_achievement_worker_reports_failed_game_id(qapp, monkeypatch):
    import workers

    games = [Game(101, "Same Name", 0), Game(202, "Same Name", 0)]
    monkeypatch.setattr(workers, "get_achievement_totals", lambda *a, **kw: {})
    monkeypatch.setattr(workers, "find_steam_directory", lambda: None)

    def update_game(*, game, **kwargs):
        if game.app_id == 202:
            raise ValueError("achievement lookup unavailable")

    monkeypatch.setattr(workers, "update_achievement_from_sources", update_game)
    worker = AchievementUpdateWorker(games, "steam-id", "api-key", "Achievements", "Updating")
    details = []
    worker.item_failed_detail.connect(lambda app_id, message: details.append((app_id, message)))
    worker.run()

    assert len(details) == 1
    assert details[0][0] == 202
    assert "achievement lookup unavailable" in details[0][1]


def test_achievement_totals_failure_is_a_source_failure_not_a_game(qapp, monkeypatch):
    import workers

    def fail_totals(*_args, **_kwargs):
        raise RuntimeError("bulk totals down")

    monkeypatch.setattr(workers, "get_achievement_totals", fail_totals)
    worker = AchievementUpdateWorker([Game(55, "Example", 0)], "id", "key", "Achievements", "Updating")
    details = []
    worker.item_failed_detail.connect(lambda app_id, message: details.append((app_id, message)))
    worker.run()

    assert len(details) == 1
    assert details[0][0] is None
    assert "bulk totals down" in details[0][1]


def test_controller_records_exact_app_id_with_duplicate_names(qapp):
    games = [Game(101, "Same Name", 0), Game(202, "Same Name", 0)]
    controller = UpdateController(games, "unused-key")
    try:
        game_lookup = {game.app_id: game for game in games}
        controller._record_worker_failure(
            "metadata", 202, "The worker failed (without a game name)", game_lookup
        )
        assert controller.failures() == [{
            "source": "metadata",
            "app_id": 202,
            "game_name": "Same Name",
            "message": "The worker failed (without a game name)",
        }]

        controller._record_worker_failure(
            "achievements", None, "Achievement totals unavailable", game_lookup
        )
        failure = controller.failures()[-1]
        assert failure["source"] == "achievements"
        assert failure["app_id"] is None
        assert failure["game_name"] is None
    finally:
        controller.deleteLater()
        qapp.processEvents()


def test_legacy_library_sync_monkeypatch_compatibility(monkeypatch, qapp):
    import ui.updates.controller as old_module

    game = Game(101, "Before", 3)
    new_game = Game(101, "After", 7)
    controller = old_module.SteamLibraryRefreshController("unused-key")
    controller._existing_games = [game]
    saved = []
    monkeypatch.setattr(old_module, "sync_steam_library", lambda games: saved.extend(games))
    succeeded = []
    controller.succeeded.connect(succeeded.append)
    controller._process_results([new_game])
    assert saved == [new_game]
    assert succeeded and succeeded[0][0] is game
    assert game.name == "After"
    controller.deleteLater()
    qapp.processEvents()
