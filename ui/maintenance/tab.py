"""Maintenance page: presentation and public action/state interface.

The panels own widgets. MainWindow interacts through this tab's signals and
public methods, rather than reaching into individual Qt controls.
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ui.maintenance.settings_panel import MaintenanceSettingsPanel
from ui.maintenance.updates_panel import MaintenanceUpdatesPanel


class MaintenanceTab(QWidget):
    # Data updates
    library_refresh_requested = Signal()
    classification_refresh_requested = Signal()
    hltb_refresh_requested = Signal()
    hltb_review_requested = Signal()
    metadata_refresh_requested = Signal()
    achievements_refresh_requested = Signal()
    steam_features_missing_requested = Signal()
    steam_features_refresh_requested = Signal()
    missing_data_update_requested = Signal()
    cancel_updates_requested = Signal()
    view_failures_requested = Signal()
    retry_failures_requested = Signal()

    # Account and application settings
    change_steam_id_requested = Signal()
    change_api_key_requested = Signal()
    remove_api_key_requested = Signal()
    appearance_changed = Signal(str)
    startup_refresh_library_changed = Signal(bool)
    startup_update_missing_data_changed = Signal(bool)
    help_requested = Signal()

    # Local data and diagnostics
    open_data_folder_requested = Signal()
    backup_database_requested = Signal()
    restore_database_requested = Signal()
    copy_diagnostics_requested = Signal()
    clear_images_requested = Signal()
    reset_database_requested = Signal()

    def __init__(self, steam_id=None, api_key_configured=False, appearance="System",
                 parent=None, startup_refresh_library=True,
                 startup_update_missing_data=True):
        super().__init__(parent)

        self.help_faq_button = QPushButton("Help / FAQ")
        self.help_faq_button.setToolTip(
            "Open setup help and answers for common SteamLibraryData issues."
        )
        self.updates = MaintenanceUpdatesPanel(self)
        self.settings = MaintenanceSettingsPanel(
            steam_id, api_key_configured, appearance,
            startup_refresh_library, startup_update_missing_data, self,
        )

        self._create_layout()
        self._connect_actions()

    def _create_layout(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.addWidget(QLabel("<h2>Maintenance</h2>"))
        header.addStretch()
        header.addWidget(self.help_faq_button)
        layout.addLayout(header)

        layout.addWidget(self.updates)
        layout.addWidget(self.settings)
        layout.addStretch()

        scroll.setWidget(content)
        outer_layout.addWidget(scroll)

    @staticmethod
    def _connect_button(button, requested):
        # QPushButton.clicked carries a bool; our public actions carry no data.
        button.clicked.connect(lambda checked=False: requested.emit())

    def _connect_actions(self):
        # Centralized mapping; no public widget aliases on MaintenanceTab.
        actions = (
            (self.updates.library_button, self.library_refresh_requested),
            (self.updates.steam_classification_button, self.classification_refresh_requested),
            (self.updates.hltb_refresh_button, self.hltb_refresh_requested),
            (self.updates.hltb_review_button, self.hltb_review_requested),
            (self.updates.metadata_refresh_button, self.metadata_refresh_requested),
            (self.updates.achievement_refresh_button, self.achievements_refresh_requested),
            (self.updates.steam_features_missing_button, self.steam_features_missing_requested),
            (self.updates.steam_features_refresh_button, self.steam_features_refresh_requested),
            (self.updates.update_all_button, self.missing_data_update_requested),
            (self.updates.view_failures_button, self.view_failures_requested),
            (self.updates.retry_failures_button, self.retry_failures_requested),
            (self.settings.change_steam_id_button, self.change_steam_id_requested),
            (self.settings.change_api_key_button, self.change_api_key_requested),
            (self.settings.remove_api_key_button, self.remove_api_key_requested),
            (self.settings.open_data_folder_button, self.open_data_folder_requested),
            (self.settings.backup_database_button, self.backup_database_requested),
            (self.settings.restore_database_button, self.restore_database_requested),
            (self.settings.copy_diagnostics_button, self.copy_diagnostics_requested),
            (self.settings.clear_images_button, self.clear_images_requested),
            (self.settings.reset_database_button, self.reset_database_requested),
            (self.help_faq_button, self.help_requested),
        )
        for button, signal in actions:
            self._connect_button(button, signal)

        self.updates.cancel_updates_button.clicked.connect(self._cancel_updates_clicked)
        self.settings.appearance_combo.currentTextChanged.connect(self.appearance_changed.emit)
        self.settings.startup_refresh_library_checkbox.toggled.connect(
            self.startup_refresh_library_changed.emit
        )
        self.settings.startup_update_missing_data_checkbox.toggled.connect(
            self.startup_update_missing_data_changed.emit
        )

    def _cancel_updates_clicked(self, _checked=False):
        if self.updates.mark_cancel_pending():
            self.cancel_updates_requested.emit()

    def mark_cancel_pending(self):
        """Disable Cancel immediately while the controller handles cancellation."""
        self.updates.mark_cancel_pending()

    def metadata_refresh_limit(self):
        return self.updates.metadata_refresh_limit()

    def hltb_refresh_limit(self):
        return self.updates.hltb_refresh_limit()

    def steam_features_refresh_limit(self):
        return self.updates.steam_features_refresh_limit()

    def set_steam_id(self, steam_id):
        self.settings.set_steam_id(steam_id)

    def set_api_key_configured(self, configured):
        self.settings.set_api_key_configured(configured)

    def set_startup_refresh_library(self, enabled):
        self.settings.set_startup_refresh_library(enabled)

    def set_startup_update_missing_data(self, enabled):
        self.settings.set_startup_update_missing_data(enabled)

    def set_status(self, source, text):
        self.updates.set_status(source, text)

    def set_progress(self, source, completed, total, visible):
        self.updates.set_progress(source, completed, total, visible)

    def set_failures(self, failures):
        self.updates.set_failures(failures)

    def set_review_available(self, available):
        self.updates.set_review_available(available)

    def set_operation_states(self, update_running=False, recommendations_running=False,
                             other_operations_running=False):
        """Cancel applies only to updates, while other work disables conflicting actions."""
        general_busy = bool(update_running or recommendations_running or other_operations_running)
        self.updates.set_busy(general_busy, update_running=bool(update_running))
        self.settings.set_busy(general_busy)

    def set_database_operation_busy(self, busy):
        self.settings.set_database_operation_busy(busy)
