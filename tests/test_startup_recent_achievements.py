"""Regression tests for startup recent-achievement progress and completion messages.

Tests do not start network workers or make Steam API requests.
"""

import pytest

from ui.updates.controller import UpdateController


@pytest.fixture
def controller(qapp):
    result = UpdateController([], "test-api-key")
    yield result
    result.deleteLater()
    qapp.processEvents()


def test_startup_recent_no_work_reports_result(controller):
    statuses = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))

    controller._run_startup_recent_achievements("123")

    assert ("all", "Startup: No recent achievement changes need refreshing") in statuses
    assert not controller._startup_recent_achievements_active


def test_startup_recent_shows_work_count_and_loading_phase(controller, monkeypatch):
    statuses = []
    progress = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))
    controller.progress_changed.connect(
        lambda source, done, total, visible: progress.append((source, done, total, visible))
    )

    def pretend_to_start(_steam_id):
        controller._batch_source = "achievements"
        controller._batch_total = 3
        return "started"

    monkeypatch.setattr(controller, "start_recent_achievement_refresh", pretend_to_start)
    controller._run_startup_recent_achievements("123")

    assert controller._startup_recent_achievements_active
    assert ("all", "Startup: Refreshing recent achievements (0 / 3)...") in statuses
    assert ("all", 0, 3, True) in progress

    controller._batch_status_changed("Recent achievements: Loading Steam achievement totals...")
    assert ("all", 0, 0, True) in progress
    assert ("achievements", 0, 0, True) in progress
    assert any("Checking Steam achievement totals for 3 games" in text for source, text in statuses if source == "all")

    controller._batch_progress(1, 3)
    assert ("all", 1, 3, True) in progress
    assert ("all", "Startup: Refreshing recent achievements (1 / 3)...") in statuses


@pytest.mark.parametrize(
    ("cancelled", "failures", "expected"),
    [
        (False, 0, "refresh failed to finish (2 / 3 processed)"),
        (False, 1, "finished with 1 failed update(s) (2 / 3 processed)"),
        (True, 0, "refresh cancelled (2 / 3 processed)"),
    ],
)
def test_startup_recent_finishes_and_clears_progress(controller, cancelled, failures, expected):
    statuses = []
    progress = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))
    controller.progress_changed.connect(
        lambda source, done, total, visible: progress.append((source, done, total, visible))
    )
    controller._startup_recent_achievements_active = True
    controller._batch_source = "achievements"
    controller._batch_completed = 2
    controller._batch_total = 3
    controller._cancel_requested = cancelled
    controller._failures = [{"source": "achievements", "message": "failed"}] * failures

    controller._batch_finished()

    assert any(source == "all" and expected in text for source, text in statuses)
    assert ("all", 0, 0, False) in progress
    assert not controller._startup_recent_achievements_active


def test_manual_achievement_refresh_does_not_modify_startup_status(controller):
    statuses = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))
    controller._batch_source = "achievements"
    controller._batch_completed = 1
    controller._batch_total = 1

    controller._batch_finished()

    assert not any(source == "all" for source, _text in statuses)


def test_completed_startup_achievement_batch_is_not_left_running(controller):
    statuses = []
    controller.status_changed.connect(lambda source, text: statuses.append((source, text)))
    controller._startup_recent_achievements_active = True
    controller._batch_source = "achievements"
    controller._batch_completed = 3
    controller._batch_total = 3

    controller._batch_finished()

    assert ("all", "Startup: Recent achievements refresh complete (3 / 3)") in statuses
    assert not controller._startup_recent_achievements_active
