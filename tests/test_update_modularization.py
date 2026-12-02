"""Regression checks for the UpdateController selection/batch extraction.

No network workers are started. Keep the older ui.updates.controller import usable.
"""

import pytest

from game import Game
from ui.updates.controller import (
    SteamClassificationController,
    SteamLibraryRefreshController,
    UpdateController,
)
from ui.updates.batch import BatchExecutionMixin
from ui.updates.selection import UpdateSelectionMixin


@pytest.fixture
def controller(qapp):
    current = UpdateController([], "test-api-key")
    yield current
    current.deleteLater()
    qapp.processEvents()


def game(app_id, **changes):
    obj = Game(app_id=app_id, name=f"Game {app_id}", playtime_minutes=20)
    obj.steam_type = "game"
    obj.classification_updated_at = 1
    obj.metadata_checked = True
    obj.metadata_updated_at = 10
    obj.hltb_checked = True
    obj.hltb_match_status = "matched"
    obj.hltb_updated_at = 10
    obj.steam_features_checked = True
    obj.steam_features_unavailable = False
    obj.steam_features_updated_at = 10
    obj.achievements_checked = True
    obj.achievements_playtime_minutes = 10
    obj.playtime_2weeks_minutes = 4
    obj.last_played_timestamp = 100
    for key, value in changes.items():
        setattr(obj, key, value)
    return obj


def test_original_public_module_and_extracted_methods_are_available(controller):
    assert SteamLibraryRefreshController is not None
    assert SteamClassificationController is not None
    assert isinstance(controller, UpdateSelectionMixin)
    assert isinstance(controller, BatchExecutionMixin)
    assert UpdateController.__dict__.get("_run_startup_recent_achievements")
    assert "recent_achievement_games" in UpdateSelectionMixin.__dict__
    assert "_batch_finished" in BatchExecutionMixin.__dict__
    assert "start_selected_refresh" in BatchExecutionMixin.__dict__


def test_oldest_and_recent_selection_rules(controller):
    first = game(1, hltb_updated_at=5, playtime_2weeks_minutes=3)
    second = game(2, hltb_updated_at=1, playtime_2weeks_minutes=8)
    review = game(3, hltb_match_status="review", playtime_2weeks_minutes=0)
    controller.set_games([first, second, review])
    assert [g.app_id for g in controller.oldest_hltb_games(2)] == [2, 1]
    assert [g.app_id for g in controller.recent_achievement_games()] == [2, 1]
    assert controller.review_available()


def test_selected_hltb_refresh_preserves_requested_game_identity(controller, monkeypatch):
    canonical = game(12)
    selected = game(12)
    controller.set_games([canonical])
    captured = {}

    def fake_start_batch(**kwargs):
        captured.update(kwargs)
        return "started"

    monkeypatch.setattr(controller, "_start_batch", fake_start_batch)
    assert controller.start_selected_refresh("hltb", [selected, selected]) == "started"
    assert captured["games"] == [selected]
    assert captured["source"] == "hltb"
    # A distinct game object from the UI must be passed to the fresh lookup
    # updater, and afterward its HLTB fields must be reflected in the model.
    selected.hltb_main = 29
    from ui.updates import batch
    monkeypatch.setattr(batch, "update_hltb", lambda g: setattr(g, "hltb_main", 33))
    captured["updater"](selected)
    assert canonical.hltb_main == 33


def test_achievement_startup_completion_still_reports_final_state(controller):
    statuses = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))
    controller._startup_recent_achievements_active = True
    controller._batch_source = "achievements"
    controller._batch_completed = 3
    controller._batch_total = 3
    controller._batch_finished()
    assert ("all", "Startup: Recent achievements refresh complete (3 / 3)") in statuses
    assert not controller._startup_recent_achievements_active


def test_external_operation_guard_still_applies_to_extracted_batch(controller):
    controller.set_external_start_blocker(lambda: True)
    assert controller.start_selected_refresh("metadata", [game(1)]) == "busy"
    assert controller._start_batch([], None, "metadata", "test", "test") == "busy"
