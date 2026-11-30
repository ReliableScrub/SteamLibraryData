"""SteamLibraryData regression tests: ui workflows.

All external requests are mocked and all data-changing tests use temporary paths.
Run: python -m pytest -q
"""

import inspect
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from game import Game
from storage import database, settings
import ui.recommendations_tab as recommendations_module
from ui.gui import MainWindow
from ui.maintenance_tab import MaintenanceTab
from ui.recommendations_tab import RecommendationsTab
from ui.update_controller import UpdateController



def make_game(
    app_id,
    name,
    *,
    steam_type="game",
    metadata_checked=True,
    genres=None,
    tags=None,
    hltb_checked=False,
    achievements_checked=False,
):
    return Game(
        app_id=app_id,
        name=name,
        playtime_minutes=0,
        steam_type=steam_type,
        classification_updated_at=1,
        metadata_checked=metadata_checked,
        genres=list(genres or []),
        tags=dict(tags or {}),
        hltb_checked=hltb_checked,
        achievements_checked=achievements_checked,
    )


@pytest.fixture
def make_controller(qapp):
    controllers = []

    def factory(games):
        controller = UpdateController(
            games,
            "fake_api_key",
        )
        controllers.append(controller)

        return controller

    yield factory

    for controller in controllers:
        controller.deleteLater()

    qapp.processEvents()


def capture_batch(
    monkeypatch,
    controller,
):
    captured = {}

    def fake_start_batch(**kwargs):
        captured.update(kwargs)

        return "started"

    monkeypatch.setattr(
        controller,
        "_start_batch",
        fake_start_batch,
    )

    return captured


def mixed_library():
    return [
        make_game(
            1,
            "Eligible Game",
            steam_type="game",
        ),
        make_game(
            2,
            "Known Software",
            steam_type="software",
            genres=["Utilities"],
        ),
        make_game(
            3,
            "Unknown Tool",
            steam_type="unknown",
            genres=["Utilities"],
        ),
        make_game(
            4,
            "Some Game Test Server",
            steam_type="game",
        ),
        make_game(
            5,
            "Already Checked",
            steam_type="game",
            hltb_checked=True,
            achievements_checked=True,
        ),
    ]


def test_hltb_batch_only_selects_effective_backlog_games(
    make_controller,
    monkeypatch,
):
    controller = make_controller(mixed_library())
    captured = capture_batch(
        monkeypatch,
        controller,
    )

    assert controller.start_hltb_batch() == "started"
    assert captured["source"] == "hltb"
    assert [game.app_id for game in captured["games"]] == [1]


def test_achievement_batch_only_selects_effective_backlog_games(
    make_controller,
    monkeypatch,
):
    controller = make_controller(mixed_library())
    captured = capture_batch(
        monkeypatch,
        controller,
    )

    assert controller.start_achievement_batch("fake_steam_id") == "started"

    assert captured["source"] == "achievements"
    assert [game.app_id for game in captured["games"]] == [1]


def test_achievement_pending_count_uses_effective_backlog_eligibility(
    make_controller,
):
    controller = make_controller(mixed_library())

    assert controller.achievement_pending_count() == 1


def test_metadata_batch_remains_unrestricted_by_backlog_eligibility(
    make_controller,
    monkeypatch,
):
    games = [
        make_game(
            1,
            "Game",
            steam_type="game",
            metadata_checked=False,
        ),
        make_game(
            2,
            "Software",
            steam_type="software",
            metadata_checked=False,
        ),
        make_game(
            3,
            "DLC",
            steam_type="dlc",
            metadata_checked=False,
        ),
        make_game(
            4,
            "Some Game Public Beta",
            steam_type="game",
            metadata_checked=False,
        ),
    ]

    controller = make_controller(games)
    captured = capture_batch(
        monkeypatch,
        controller,
    )

    assert controller.start_metadata_batch() == "started"
    assert captured["source"] == "metadata"

    assert [game.app_id for game in captured["games"]] == [
        1,
        2,
        3,
        4,
    ]


def test_noneligible_missing_hltb_and_achievements_do_not_count_as_missing_data(
    make_controller,
):
    games = [
        make_game(
            1,
            "Known Software",
            steam_type="software",
            genres=["Utilities"],
        ),
        make_game(
            2,
            "Unknown Tool",
            steam_type="unknown",
            genres=["Utilities"],
        ),
        make_game(
            3,
            "Some Game Test Server",
            steam_type="game",
        ),
    ]

    controller = make_controller(games)

    assert not controller.has_missing_data()
    assert not controller.missing_data_needs_steam_id()


def test_eligible_missing_sources_still_count_as_missing_data(
    make_controller,
):
    game = make_game(
        1,
        "Eligible Game",
        steam_type="game",
    )

    controller = make_controller([game])

    assert controller.has_missing_data()
    assert controller.missing_data_needs_steam_id()


@pytest.fixture
def maintenance_tab(qapp):
    tab = MaintenanceTab(
        steam_id="0",
        api_key_configured=True,
        appearance="System",
    )

    yield tab

    tab.close()
    tab.deleteLater()
    qapp.processEvents()


@pytest.fixture
def recommendations_tab(qapp, monkeypatch):
    monkeypatch.setattr(
        recommendations_module,
        "load_recommendation_state",
        lambda: None,
    )
    monkeypatch.setattr(
        recommendations_module,
        "load_saved_recommendations",
        list,
    )

    tab = RecommendationsTab([])

    yield tab

    tab.close()
    tab.deleteLater()
    qapp.processEvents()


def test_maintenance_uses_refresh_workflow_not_old_next_five_buttons(maintenance_tab):
    assert not hasattr(maintenance_tab, "hltb_button")
    assert not hasattr(maintenance_tab, "metadata_button")
    assert not hasattr(maintenance_tab, "achievement_button")

    assert maintenance_tab.hltb_refresh_button.text() == "Refresh Oldest"
    assert maintenance_tab.metadata_refresh_button.text() == "Refresh Oldest"
    assert maintenance_tab.achievement_refresh_button.text() == "Refresh Changed"


@pytest.mark.parametrize(
    ("control", "value", "expected"),
    [
        ("hltb", "10", 10),
        ("hltb", "25", 25),
        ("hltb", "All", None),
        ("metadata", "25", 25),
        ("metadata", "100", 100),
        ("metadata", "250", 250),
        ("metadata", "All", None),
    ],
)
def test_maintenance_refresh_limits(maintenance_tab, control, value, expected):
    if control == "hltb":
        maintenance_tab.hltb_refresh_count.setCurrentText(value)
        assert maintenance_tab.hltb_refresh_limit() == expected
    else:
        maintenance_tab.metadata_refresh_count.setCurrentText(value)
        assert maintenance_tab.metadata_refresh_limit() == expected


def test_maintenance_busy_state_toggles_actions(maintenance_tab):
    maintenance_tab.set_review_available(True)
    maintenance_tab.set_busy(True)

    disabled = [
        maintenance_tab.update_all_button,
        maintenance_tab.library_button,
        maintenance_tab.steam_classification_button,
        maintenance_tab.hltb_refresh_button,
        maintenance_tab.hltb_refresh_count,
        maintenance_tab.metadata_refresh_button,
        maintenance_tab.metadata_refresh_count,
        maintenance_tab.achievement_refresh_button,
        maintenance_tab.hltb_review_button,
    ]

    assert all(not widget.isEnabled() for widget in disabled)
    assert maintenance_tab.cancel_updates_button.isEnabled()

    maintenance_tab.set_busy(False)

    assert all(widget.isEnabled() for widget in disabled)
    assert not maintenance_tab.cancel_updates_button.isEnabled()


def test_failure_button_tracks_failure_availability(maintenance_tab):
    maintenance_tab.set_failures([])

    assert maintenance_tab.view_failures_button.isHidden()
    assert not maintenance_tab.view_failures_button.isEnabled()
    assert maintenance_tab.retry_failures_button.isHidden()
    assert not maintenance_tab.retry_failures_button.isEnabled()

    maintenance_tab.set_failures(
        [
            {
                "source": "hltb",
                "app_id": 10,
                "message": "one",
            },
            {
                "source": "library",
                "app_id": None,
                "message": "two",
            },
        ]
    )

    assert not maintenance_tab.view_failures_button.isHidden()
    assert maintenance_tab.view_failures_button.isEnabled()
    assert maintenance_tab.view_failures_button.text() == "View Failures (2)"

    assert not maintenance_tab.retry_failures_button.isHidden()
    assert maintenance_tab.retry_failures_button.isEnabled()
    assert maintenance_tab.retry_failures_button.text() == "Retry Failed (1)"


def test_main_window_bindings_do_not_reference_removed_buttons():
    source = inspect.getsource(MainWindow._bind_tabs)

    assert ".hltb_button" not in source
    assert ".metadata_button" not in source
    assert ".achievement_button" not in source


@pytest.mark.parametrize(
    ("panel_name", "content_name"),
    [
        ("for_you_left_panel", "for_you_left_content"),
        ("similar_left_panel", "similar_left_content"),
    ],
)
def test_recommendation_media_panels_are_vertical_scroll_areas(
    recommendations_tab,
    panel_name,
    content_name,
):
    panel = getattr(recommendations_tab, panel_name)
    content = getattr(recommendations_tab, content_name)

    assert panel.widget() is content
    assert panel.widgetResizable()
    assert panel.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert panel.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOn


def test_recommendation_scroll_content_keeps_media_and_actions(recommendations_tab):
    assert (
        recommendations_tab.for_you_image.parent()
        is recommendations_tab.for_you_left_content
    )
    assert (
        recommendations_tab.for_you_trailer_player.parent()
        is recommendations_tab.for_you_left_content
    )
    assert recommendations_tab.for_you_previous_button is not None
    assert recommendations_tab.for_you_next_button is not None

    assert (
        recommendations_tab.similar_image.parent()
        is recommendations_tab.similar_left_content
    )
    assert (
        recommendations_tab.similar_trailer_player.parent()
        is recommendations_tab.similar_left_content
    )
    assert recommendations_tab.similar_steam_button is not None


@pytest.mark.parametrize(
    ("panel_name", "page_name"),
    [
        ("for_you_left_panel", "for_you_page"),
        ("similar_left_panel", "similar_page"),
    ],
)
def test_recommendation_panels_scroll_when_height_is_small(
    qapp,
    recommendations_tab,
    panel_name,
    page_name,
):
    recommendations_tab.resize(1100, 520)
    recommendations_tab.show()
    recommendations_tab.mode_tabs.setCurrentWidget(
        getattr(recommendations_tab, page_name)
    )
    qapp.processEvents()

    panel = getattr(recommendations_tab, panel_name)
    original_minimum = panel.minimumHeight()
    original_maximum = panel.maximumHeight()

    panel.setFixedHeight(170)
    qapp.processEvents()

    assert panel.verticalScrollBar().maximum() > 0

    panel.setMinimumHeight(original_minimum)
    panel.setMaximumHeight(original_maximum)


def _require_ui():
    pytest.importorskip("PySide6")
    from ui import gui
    return gui


def test_gui_and_library_tab_import_with_steam_features():
    _require_ui()  # Fails if a public API was removed from any imported module.
    from ui.library.tab import LibraryTab
    from ui.update_controller import SteamLibraryRefreshController
    assert LibraryTab is not None
    assert SteamLibraryRefreshController is not None


@pytest.mark.parametrize("refresh,missing,expected", [
    (True, True, ("refresh", True)),
    (True, False, ("refresh", False)),
    (False, True, ("missing", None)),
    (False, False, None),
])
def test_startup_preferences_control_workflow(refresh, missing, expected):
    gui = _require_ui()
    calls = []
    controller = SimpleNamespace(
        start_startup_refresh=lambda steam_id, update_missing=True: (
            calls.append(("refresh", update_missing)) or "started"),
        start_startup_missing_data=lambda steam_id: (
            calls.append(("missing", None)) or "started"),
    )
    host = SimpleNamespace(steam_id="123", startup_refresh_library=refresh,
                           startup_update_missing_data=missing, update_controller=controller)
    gui.MainWindow.start_startup_refresh(host)
    assert calls == ([] if expected is None else [expected])


def test_library_refresh_failure_does_not_modify_live_game(monkeypatch):
    _require_ui()
    import ui.update_controller as module
    existing = Game(101, "Original", 5)
    incoming = Game(101, "Changed", 100)
    controller = module.SteamLibraryRefreshController("dummy")
    controller._existing_games = [existing]
    failures = []
    controller.failed.connect(failures.append)

    def fail_sync(games):
        raise sqlite3.DatabaseError("simulated transaction failure")

    monkeypatch.setattr(module, "sync_steam_library", fail_sync)
    controller._process_results([incoming])
    assert failures
    assert (existing.name, existing.playtime_minutes) == ("Original", 5)


def test_reset_worker_will_not_delete_if_backup_fails(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker - not real database")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)

    def fail_backup(**kwargs):
        calls.append("backup")
        raise OSError("simulated backup failure")

    monkeypatch.setattr(gui, "create_database_backup", fail_backup)
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))
    monkeypatch.setattr(gui, "clear_image_cache", lambda: calls.append("clear_cache"))
    worker = gui.DatabaseOperationWorker("reset", None, "old")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()  # Synchronous; does not launch QThreadPool or open a dialog.
    assert calls == ["backup"]
    assert failures
    assert fake_db.read_bytes().startswith(b"test marker")


def test_account_switch_worker_backs_up_before_deletion(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)
    monkeypatch.setattr(gui, "get_database_steam_id", lambda: "old")
    monkeypatch.setattr(gui, "create_database_backup", lambda **kw: (
        calls.append("backup") or tmp_path / "backup.db"))
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))
    monkeypatch.setattr(gui, "save_steam_id", lambda steam_id: calls.append(("settings", steam_id)))
    worker = gui.DatabaseOperationWorker("switch_account", None, "old", "new")
    failures, successes = [], []
    worker.signals.failed.connect(failures.append)
    worker.signals.succeeded.connect(successes.append)
    worker.run()
    assert calls == ["backup", "delete", ("settings", "new")]
    assert successes and not failures


def test_account_switch_recovers_db_when_saving_settings_fails(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)
    monkeypatch.setattr(gui, "get_database_steam_id", lambda: "old")
    monkeypatch.setattr(gui, "create_database_backup", lambda **kw: (
        calls.append("backup") or tmp_path / "backup.db"))
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))

    def fail_save(_steam_id):
        calls.append("settings")
        raise OSError("simulated settings failure")

    monkeypatch.setattr(gui, "save_steam_id", fail_save)
    monkeypatch.setattr(gui, "restore_database_backup", lambda *a, **kw: calls.append("restore"))
    worker = gui.DatabaseOperationWorker("switch_account", None, "old", "new")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert calls == ["backup", "delete", "settings", "restore"]
    assert failures


def _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch):
    """Redirect *all* real operation paths to pytest's temporary directory."""
    monkeypatch.setattr(gui, "DB_FILE", temporary_database)
    monkeypatch.setattr(database, "BACKUP_DIRECTORY", tmp_path / "backups")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(gui, "save_steam_id", settings.set_steam_id)
    database.set_database_steam_id("11111111111111111")
    database.sync_steam_library([Game(101, "Protected Game", 50)])


def test_real_account_switch_creates_backup_before_deleting_temp_db(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    worker = gui.DatabaseOperationWorker("switch_account", None, "11111111111111111", "22222222222222222")
    successes, failures = [], []
    worker.signals.succeeded.connect(successes.append)
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert len(successes) == 1
    assert Path(successes[0]).is_file()
    assert database.inspect_database_file(successes[0])["steam_id"] == "11111111111111111"
    assert not temporary_database.exists()
    assert settings.get_steam_id() == "22222222222222222"


def test_real_account_switch_recovers_temp_db_on_settings_error(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    settings.set_steam_id("11111111111111111")

    def fail_save(_steam_id):
        raise OSError("simulated settings failure")

    monkeypatch.setattr(gui, "save_steam_id", fail_save)
    worker = gui.DatabaseOperationWorker("switch_account", None, "11111111111111111", "22222222222222222")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert failures
    assert temporary_database.is_file()
    assert database.get_database_steam_id() == "11111111111111111"
    assert settings.get_steam_id() == "11111111111111111"
    with database.get_connection() as connection:
        assert connection.execute("SELECT name FROM games WHERE app_id=101").fetchone() == ("Protected Game",)


def test_real_reset_creates_backup_before_deleting_temp_db(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    cache_cleared = []
    monkeypatch.setattr(gui, "clear_image_cache", lambda: cache_cleared.append(True))
    worker = gui.DatabaseOperationWorker("reset", None, "11111111111111111")
    successes, failures = [], []
    worker.signals.succeeded.connect(successes.append)
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert len(successes) == 1
    assert Path(successes[0]).is_file()
    assert database.inspect_database_file(successes[0])["steam_id"] == "11111111111111111"
    assert not temporary_database.exists()
    assert cache_cleared == [True]


# Extra UI contract tests: these do not launch a real account-switch or reset.


def test_account_switch_respects_database_operation_busy_guard():
    gui = _require_ui()
    # No steam_id attribute: reaching the prompt path would raise an error.
    host = SimpleNamespace(_database_operation_blocked=lambda: True)
    assert gui.MainWindow.change_steam_id(host) is None


def test_reset_respects_database_operation_busy_guard():
    gui = _require_ui()
    # This host has no dialog/workflow methods; a missing guard fails the test.
    host = SimpleNamespace(_database_operation_blocked=lambda: True)
    assert gui.MainWindow.reset_database(host) is None


def test_cancelled_reset_confirmation_does_not_start_operation(monkeypatch):
    gui = _require_ui()
    from PySide6.QtWidgets import QMessageBox
    mock_messages = SimpleNamespace(
        StandardButton=QMessageBox.StandardButton,
        question=lambda *a, **kw: QMessageBox.StandardButton.No,
    )
    monkeypatch.setattr(gui, "QMessageBox", mock_messages)
    calls = []
    host = SimpleNamespace(
        _database_operation_blocked=lambda: False,
        _start_database_operation=lambda *a, **kw: calls.append((a, kw)),
    )
    gui.MainWindow.reset_database(host)
    assert calls == []


@pytest.mark.parametrize("action", ["start_missing_steam_features", "start_oldest_steam_features"])
def test_main_window_keeps_steam_feature_actions(action):
    gui = _require_ui()
    assert callable(getattr(gui.MainWindow, action))


def test_maintenance_tab_has_steam_feature_buttons(maintenance_tab):
    assert maintenance_tab.steam_features_missing_button is not None
    assert maintenance_tab.steam_features_refresh_button is not None


def test_successful_library_refresh_preserves_local_fields(monkeypatch):
    _require_ui()
    import ui.update_controller as module
    old = Game(101, "Original", 5, manual_status="On Hold", genres=["RPG"])
    incoming = Game(101, "Updated Steam Name", 100)
    controller = module.SteamLibraryRefreshController("dummy")
    controller._existing_games = [old]
    synced = []
    received = []
    monkeypatch.setattr(module, "sync_steam_library", lambda games: synced.extend(games))
    controller.succeeded.connect(received.append)
    controller._process_results([incoming])
    assert len(synced) == 1
    assert received and received[0][0] is old
    assert (old.name, old.playtime_minutes) == ("Updated Steam Name", 100)
    assert old.manual_status == "On Hold"
    assert old.genres == ["RPG"]


def test_batch_worker_cancellation_is_not_reported_as_item_failure(qapp):
    from api.hltb_api import HLTBCancelled
    from workers import BatchUpdateWorker
    calls = []
    errors = []
    completed = []

    def updater(game, cancel_requested=None):
        calls.append(game.app_id)
        worker.cancel()
        raise HLTBCancelled("Stopped")

    worker = BatchUpdateWorker(
        [Game(101, "First", 0), Game(102, "Second", 0)],
        updater, "HLTB", "Updating", cancel_aware=True,
    )
    worker.item_failed.connect(errors.append)
    worker.finished.connect(lambda: completed.append(True))
    worker.run()
    assert calls == [101]
    assert errors == []
    assert completed == [True]


def test_startup_preference_changes_are_persisted(monkeypatch):
    gui = _require_ui()
    calls = []
    monkeypatch.setattr(gui, "set_startup_refresh_library", lambda value: calls.append(("refresh", value)))
    monkeypatch.setattr(gui, "set_startup_update_missing_data", lambda value: calls.append(("missing", value)))
    host = SimpleNamespace(startup_refresh_library=True, startup_update_missing_data=True)
    gui.MainWindow.change_startup_refresh_library(host, False)
    gui.MainWindow.change_startup_update_missing_data(host, False)
    assert calls == [("refresh", False), ("missing", False)]
    assert host.startup_refresh_library is False
    assert host.startup_update_missing_data is False
