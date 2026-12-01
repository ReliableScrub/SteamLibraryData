"""Regression checks for Maintenance's public signals and panel ownership."""

import pytest

from ui.maintenance.tab import MaintenanceTab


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


def test_failure_controls_reenable_when_tab_hidden(maintenance_tab):
    tab = maintenance_tab
    tab.set_failures([{"source": "hltb", "app_id": 10, "message": "lookup failed"}])
    assert not tab.updates.view_failures_button.isHidden()
    assert not tab.updates.retry_failures_button.isHidden()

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
