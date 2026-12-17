"""SteamLibraryData consolidated tests: ui workflows.

All tests use controlled responses or temporary paths; no live Steam account required.
"""

from types import SimpleNamespace
import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPushButton
from ui.gui import MainWindow
import sqlite3
from game import Game
from ui.updates.controller import UpdateController
from ui.maintenance.tab import MaintenanceTab
from PySide6.QtCore import Qt
import ui.recommendations.tab as recommendations_module
from ui.recommendations.tab import RecommendationsTab



# ========================================================================
# Main window integration and startup preferences
# ========================================================================

def _require_ui():
    pytest.importorskip("PySide6")
    from ui import gui
    return gui


def test_gui_and_library_tab_import_with_steam_features():
    _require_ui()
    from ui.library.tab import LibraryTab
    from ui.recommendations.tab import RecommendationsTab
    from ui.updates.controller import SteamLibraryRefreshController

    assert LibraryTab is not None
    assert RecommendationsTab is not None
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


@pytest.mark.parametrize("action", ["start_missing_steam_features", "start_oldest_steam_features"])
def test_main_window_keeps_steam_feature_actions(action):
    gui = _require_ui()
    assert callable(getattr(gui.MainWindow, action))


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


class _BindingSignals(QObject):
    """Minimal Qt signals for testing MainWindow bindings without launching workers."""

    currentChanged = Signal(int)
    data_changed = Signal()
    operation_busy_changed = Signal(bool)
    build_busy_changed = Signal(bool)
    manual_status_changed = Signal()
    snooze_changed = Signal()
    help_faq_requested = Signal()


def test_main_window_connects_real_maintenance_actions(qapp):
    """Emit actual Maintenance actions and verify MainWindow dispatches them."""
    from ui.maintenance.tab import MaintenanceTab

    maintenance = MaintenanceTab(steam_id="123", api_key_configured=True)
    tab_signals = _BindingSignals()
    library_signals = _BindingSignals()
    recommendation_signals = _BindingSignals()
    update_signals = _BindingSignals()
    calls = []

    handler_names = (
        "_main_tab_changed", "_library_data_changed", "_library_operation_busy_changed",
        "_mark_recommendations_dirty", "_recommendation_busy_changed",
        "_recommendation_dismissal_changed",
        "start_library_refresh", "start_steam_classification", "start_oldest_hltb_refresh",
        "start_oldest_metadata_refresh", "start_changed_achievement_refresh",
        "start_missing_steam_features", "start_oldest_steam_features",
        "start_missing_data_update", "cancel_updates", "show_update_failures",
        "retry_failed_updates", "change_steam_id", "change_api_key", "remove_api_key",
        "show_help_faq", "open_data_folder", "backup_database", "restore_database",
        "copy_diagnostic_info", "clear_cached_images", "reset_database",
        "change_appearance", "change_startup_refresh_library",
        "change_startup_update_missing_data",
    )

    handlers = {
        name: (lambda *args, _name=name: calls.append((_name, args)))
        for name in handler_names
    }
    host = SimpleNamespace(
        tabs=SimpleNamespace(currentChanged=tab_signals.currentChanged),
        library_tab=SimpleNamespace(
            data_changed=library_signals.data_changed,
            operation_busy_changed=library_signals.operation_busy_changed,
            help_faq_requested=library_signals.help_faq_requested,
            review_hltb_matches=lambda: calls.append(
                ("review_hltb_matches", ())
            ),
            refresh_data=lambda: calls.append(
                ("refresh_data", ())
            ),
            show_selected_game=lambda: calls.append(
                ("show_selected_game", ())
            ),
        ),
        recommendations_tab=SimpleNamespace(
            manual_status_changed=recommendation_signals.manual_status_changed,
            snooze_changed=recommendation_signals.snooze_changed,
            build_busy_changed=recommendation_signals.build_busy_changed,
            help_faq_button=QPushButton(),
        ),
        update_controller=SimpleNamespace(data_changed=update_signals.data_changed),
        maintenance_tab=maintenance,
        **handlers,
    )

    try:
        MainWindow._bind_tabs(host)
        maintenance.updates.library_button.click()
        maintenance.updates.update_all_button.click()
        maintenance.settings.backup_database_button.click()
        maintenance.set_review_available(True)
        maintenance.updates.hltb_review_button.click()
        maintenance.settings.startup_refresh_library_checkbox.setChecked(False)

        assert [name for name, _args in calls] == [
            "start_library_refresh", "start_missing_data_update",
            "backup_database", "review_hltb_matches", "change_startup_refresh_library",
        ]
        assert calls[-1][1] == (False,)
    finally:
        maintenance.close()
        maintenance.deleteLater()
        qapp.processEvents()


# ========================================================================
# Update target selection and workers
# ========================================================================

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


def test_library_refresh_failure_does_not_modify_live_game(monkeypatch):
    _require_ui()
    import ui.updates.controller as module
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


def test_successful_library_refresh_preserves_local_fields(monkeypatch):
    _require_ui()
    import ui.updates.controller as module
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


# ========================================================================
# Maintenance component and signal behaviors
# ========================================================================

@pytest.fixture
def maintenance_tab(qapp):
    tab = MaintenanceTab(steam_id="123", api_key_configured=True)
    yield tab
    tab.close()
    tab.deleteLater()
    qapp.processEvents()


def test_maintenance_widgets_live_in_panels(maintenance_tab):
    tab = maintenance_tab
    assert not hasattr(tab, "update_all_button")
    assert tab.updates.hltb_refresh_limit() == 25
    assert tab.updates.metadata_refresh_limit() == 100
    assert tab.hltb_refresh_limit() == 25
    assert tab.metadata_refresh_limit() == 100
    assert tab.updates.update_all_button.property("role") == "primary"
    assert tab.settings.reset_database_button.property("role") == "danger"
    assert tab.settings.remove_api_key_button.property("role") == "danger"


def test_maintenance_action_signals(maintenance_tab):
    tab = maintenance_tab
    actions = []
    tab.library_refresh_requested.connect(lambda: actions.append("library"))
    tab.missing_data_update_requested.connect(lambda: actions.append("missing"))
    tab.backup_database_requested.connect(lambda: actions.append("backup"))
    tab.hltb_review_requested.connect(lambda: actions.append("review"))

    tab.updates.library_button.click()
    tab.updates.update_all_button.click()
    tab.settings.backup_database_button.click()
    tab.set_review_available(True)
    tab.updates.hltb_review_button.click()
    assert actions == ["library", "missing", "backup", "review"]


def test_busy_state_distinguishes_updates_from_recommendations(maintenance_tab):
    tab = maintenance_tab
    tab.set_operation_states(recommendations_running=True)
    assert not tab.updates.update_all_button.isEnabled()
    assert not tab.updates.cancel_updates_button.isEnabled()
    assert not tab.settings.change_api_key_button.isEnabled()

    tab.set_operation_states(update_running=True, recommendations_running=True)
    assert not tab.updates.update_all_button.isEnabled()
    assert tab.updates.cancel_updates_button.isEnabled()

    tab.set_operation_states(update_running=True)
    assert tab.updates.cancel_updates_button.isEnabled()

    tab.set_operation_states()
    assert tab.updates.update_all_button.isEnabled()
    assert not tab.updates.cancel_updates_button.isEnabled()
    assert tab.settings.change_api_key_button.isEnabled()


def test_cancel_action_disables_itself_until_update_finishes(maintenance_tab):
    tab = maintenance_tab
    requests = []
    tab.cancel_updates_requested.connect(lambda: requests.append("cancel"))
    tab.set_operation_states(update_running=True)
    tab.updates.cancel_updates_button.click()
    assert requests == ["cancel"]
    assert not tab.updates.cancel_updates_button.isEnabled()
    tab.set_operation_states(update_running=True)
    assert not tab.updates.cancel_updates_button.isEnabled()
    tab.set_operation_states()
    tab.set_operation_states(update_running=True)
    assert tab.updates.cancel_updates_button.isEnabled()


def test_failure_controls_reenable_when_tab_hidden(maintenance_tab, qapp):
    tab = maintenance_tab
    tab.show()
    qapp.processEvents()
    tab.set_failures([{"source": "hltb", "app_id": 10, "message": "lookup failed"}])
    assert not tab.updates.view_failures_button.isHidden()
    assert not tab.updates.retry_failures_button.isHidden()

    tab.hide()
    qapp.processEvents()
    tab.set_operation_states(recommendations_running=True)
    assert not tab.updates.view_failures_button.isEnabled()
    assert not tab.updates.retry_failures_button.isEnabled()

    tab.set_operation_states()
    assert tab.updates.view_failures_button.isEnabled()
    assert tab.updates.retry_failures_button.isEnabled()


def test_settings_rollback_does_not_emit_signals(maintenance_tab):
    tab = maintenance_tab
    changes = []
    tab.startup_refresh_library_changed.connect(changes.append)
    tab.startup_update_missing_data_changed.connect(changes.append)
    tab.set_startup_refresh_library(False)
    tab.set_startup_update_missing_data(False)
    assert changes == []
    assert not tab.settings.startup_refresh_library_checkbox.isChecked()
    assert not tab.settings.startup_update_missing_data_checkbox.isChecked()
    tab.settings.startup_refresh_library_checkbox.setChecked(True)
    assert changes == [True]


def test_database_and_general_busy_states_remain_independent(maintenance_tab):
    tab = maintenance_tab
    tab.set_database_operation_busy(True)
    tab.set_operation_states(update_running=True)
    tab.set_operation_states()
    assert not tab.settings.backup_database_button.isEnabled()
    assert not tab.settings.restore_database_button.isEnabled()
    assert not tab.settings.reset_database_button.isEnabled()
    tab.set_database_operation_busy(False)
    assert tab.settings.backup_database_button.isEnabled()
    assert tab.settings.restore_database_button.isEnabled()
    assert tab.settings.reset_database_button.isEnabled()


def test_status_colors_remain_consistent(maintenance_tab):
    tab = maintenance_tab
    tab.set_status("metadata", "Genre / Tag Data: 3 / 10 checked")
    assert tab.updates.metadata_status.property("status") == "warning"
    tab.set_status("metadata", "Genre / Tag Data: 10 / 10 checked")
    assert tab.updates.metadata_status.property("status") == "positive"
    tab.set_status("hltb", "HLTB: failed")
    assert tab.updates.hltb_status.property("status") == "danger"


def test_maintenance_uses_refresh_workflow_not_old_next_five_buttons(maintenance_tab):
    assert not hasattr(maintenance_tab, "hltb_button")
    assert not hasattr(maintenance_tab, "metadata_button")
    assert not hasattr(maintenance_tab, "achievement_button")

    assert maintenance_tab.updates.hltb_refresh_button.text() == "Refresh Oldest"
    assert maintenance_tab.updates.metadata_refresh_button.text() == "Refresh Oldest"
    assert maintenance_tab.updates.achievement_refresh_button.text() == "Refresh Changed"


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
        maintenance_tab.updates.hltb_refresh_count.setCurrentText(value)
        assert maintenance_tab.hltb_refresh_limit() == expected
    else:
        maintenance_tab.updates.metadata_refresh_count.setCurrentText(value)
        assert maintenance_tab.metadata_refresh_limit() == expected


def test_failure_button_tracks_failure_availability(maintenance_tab):
    maintenance_tab.set_failures([])

    assert maintenance_tab.updates.view_failures_button.isHidden()
    assert not maintenance_tab.updates.view_failures_button.isEnabled()
    assert maintenance_tab.updates.retry_failures_button.isHidden()
    assert not maintenance_tab.updates.retry_failures_button.isEnabled()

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

    assert not maintenance_tab.updates.view_failures_button.isHidden()
    assert maintenance_tab.updates.view_failures_button.isEnabled()
    assert maintenance_tab.updates.view_failures_button.text() == "View Failures (2)"

    assert not maintenance_tab.updates.retry_failures_button.isHidden()
    assert maintenance_tab.updates.retry_failures_button.isEnabled()
    assert maintenance_tab.updates.retry_failures_button.text() == "Retry Failed (1)"


def test_maintenance_tab_has_steam_feature_buttons(maintenance_tab):
    assert maintenance_tab.updates.steam_features_missing_button is not None
    assert maintenance_tab.updates.steam_features_refresh_button is not None


# ========================================================================
# Recommendation panel interactions and layout
# ========================================================================

@pytest.fixture
def recommendations_tab(qapp, monkeypatch, temporary_database):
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


@pytest.mark.parametrize("card_name", ["for_you_card", "similar_card"])
def test_recommendation_media_panels_are_vertical_scroll_areas(
    recommendations_tab, card_name
):
    card = getattr(recommendations_tab, card_name)
    panel = card.media_panel

    assert panel.widget() is card.media_content
    assert panel.widgetResizable()
    assert panel.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert panel.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOn


def test_recommendation_scroll_content_keeps_media_and_actions(recommendations_tab):
    for_you = recommendations_tab.for_you_card
    similar = recommendations_tab.similar_card

    assert for_you.image.parent() is for_you.media_content
    assert for_you.trailer.parent() is for_you.media_content
    assert for_you.previous_button is not None
    assert for_you.next_button is not None
    assert for_you.steam_button is not None

    assert similar.image.parent() is similar.media_content
    assert similar.trailer.parent() is similar.media_content
    assert similar.steam_button is not None


@pytest.mark.parametrize(
    ("card_name", "page_name"),
    [
        ("for_you_card", "for_you_page"),
        ("similar_card", "similar_page"),
    ],
)
def test_recommendation_panels_scroll_when_height_is_small(
    qapp, recommendations_tab, card_name, page_name
):
    recommendations_tab.resize(1100, 520)
    recommendations_tab.show()
    recommendations_tab.mode_tabs.setCurrentWidget(
        getattr(recommendations_tab, page_name)
    )
    qapp.processEvents()

    card = getattr(recommendations_tab, card_name)
    panel = card.media_panel

    original_minimum = panel.minimumHeight()
    original_maximum = panel.maximumHeight()

    panel.setFixedHeight(170)
    qapp.processEvents()

    assert panel.verticalScrollBar().maximum() > 0

    panel.setMinimumHeight(original_minimum)
    panel.setMaximumHeight(original_maximum)
