"""Regression checks for Maintenance's extracted presentation components."""

import pytest

from ui.maintenance_tab import MaintenanceTab


@pytest.fixture
def maintenance_tab(qapp):
    tab = MaintenanceTab(steam_id="123", api_key_configured=True)
    yield tab
    tab.close()
    tab.deleteLater()
    qapp.processEvents()


def test_maintenance_controls_belong_to_their_panels(maintenance_tab):
    tab = maintenance_tab
    assert tab.update_all_button is tab.updates.update_all_button
    assert tab.hltb_refresh_count is tab.updates.hltb_refresh_count
    assert tab.achievement_progress is tab.updates.achievement_progress
    assert tab.change_api_key_button is tab.settings.change_api_key_button
    assert tab.backup_database_button is tab.settings.backup_database_button
    assert tab.appearance_combo is tab.settings.appearance_combo
    assert tab.hltb_refresh_limit() == 25
    assert tab.metadata_refresh_limit() == 100


def test_failure_controls_reenable_without_showing_tab(maintenance_tab):
    tab = maintenance_tab
    tab.set_failures([{"source": "hltb", "app_id": 10, "message": "lookup failed"}])
    assert not tab.view_failures_button.isHidden()
    assert not tab.retry_failures_button.isHidden()
    tab.set_busy(True)
    assert not tab.view_failures_button.isEnabled()
    assert not tab.retry_failures_button.isEnabled()
    tab.set_busy(False)
    assert tab.view_failures_button.isEnabled()
    assert tab.retry_failures_button.isEnabled()


def test_settings_and_database_busy_states_are_independent(maintenance_tab):
    tab = maintenance_tab
    tab.set_database_operation_busy(True)
    tab.set_busy(True)
    tab.set_busy(False)
    assert not tab.backup_database_button.isEnabled()
    assert not tab.restore_database_button.isEnabled()
    assert not tab.reset_database_button.isEnabled()
    assert tab.change_steam_id_button.isEnabled()
    tab.set_database_operation_busy(False)
    assert tab.backup_database_button.isEnabled()
    assert tab.restore_database_button.isEnabled()
    assert tab.reset_database_button.isEnabled()


def test_status_tones_remain_consistent(maintenance_tab):
    tab = maintenance_tab
    tab.set_status("metadata", "Genre / Tag Data: 3 / 10 checked")
    assert tab.metadata_status.property("status") == "warning"
    tab.set_status("metadata", "Genre / Tag Data: 10 / 10 checked")
    assert tab.metadata_status.property("status") == "positive"
    tab.set_status("hltb", "HLTB: failed")
    assert tab.hltb_status.property("status") == "danger"
