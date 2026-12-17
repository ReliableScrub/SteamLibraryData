"""Operation safety regression checks for Maintenance, Library and update orchestration.

These tests intentionally avoid launching network workers.
"""

import pytest

from ui.maintenance.tab import MaintenanceTab
from ui.library.tab import LibraryTab
from ui.updates.controller import UpdateController


@pytest.fixture
def controller(qapp):
    obj = UpdateController([], "test-api-key")
    yield obj
    obj.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize("entrypoint", [
    lambda c: c.start_library_refresh("123"),
    lambda c: c.start_startup_refresh("123"),
    lambda c: c.start_startup_missing_data("123"),
    lambda c: c.start_classification(),
    lambda c: c.start_all_missing("123"),
    lambda c: c.start_missing_steam_features(),
    lambda c: c.start_oldest_steam_features(),
    lambda c: c.start_oldest_hltb_refresh(),
    lambda c: c.start_oldest_metadata_refresh(),
    lambda c: c.start_changed_achievement_refresh("123"),
    lambda c: c.start_selected_refresh("metadata", []),
    lambda c: c.retry_failures("123"),
    lambda c: c._start_batch([], None, "metadata", "test", "test"),
])
def test_external_work_blocks_every_update_launch(controller, entrypoint):
    controller.set_external_start_blocker(lambda: True)
    assert not controller.is_running()  # Actual worker state is still independent.
    assert entrypoint(controller) == "busy"
    assert not controller.is_running()


def test_external_blocker_is_optional_and_validated(controller):
    controller.set_external_start_blocker(lambda: True)
    assert controller._start_blocked()
    controller.set_external_start_blocker(None)
    assert not controller._start_blocked()
    with pytest.raises(TypeError):
        controller.set_external_start_blocker(True)


def test_maintenance_nonupdate_busy_disables_refresh_but_not_cancel(qapp):
    tab = MaintenanceTab()
    try:
        tab.set_operation_states(other_operations_running=True)
        assert not tab.updates.update_all_button.isEnabled()
        assert not tab.updates.library_button.isEnabled()
        assert not tab.updates.cancel_updates_button.isEnabled()
        tab.set_operation_states(update_running=True, other_operations_running=True)
        assert tab.updates.cancel_updates_button.isEnabled()
        tab.set_operation_states()
        assert tab.updates.update_all_button.isEnabled()
        assert not tab.updates.cancel_updates_button.isEnabled()
    finally:
        tab.close()
        tab.deleteLater()
        qapp.processEvents()


def test_library_blocks_selected_refreshes_while_external_work_runs(qapp, temporary_database):
    tab = LibraryTab([])
    try:
        tab.set_external_operation_busy(True)
        assert "current recommendation build or database operation" in (
            tab._selected_batch_unavailable_reason("metadata", [])
        )
        events = []
        tab.operation_busy_changed.connect(events.append)
        tab._selected_refresh_busy_changed(True)
        tab._selected_refresh_busy_changed(False)
        assert events == [True, False]
        tab.set_external_operation_busy(False)
    finally:
        tab.close()
        tab.deleteLater()
        qapp.processEvents()
