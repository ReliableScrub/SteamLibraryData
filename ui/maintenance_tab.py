"""Maintenance page coordinator.

Pass 1 keeps the existing public widget attributes while moving their ownership
to independent panels. The aliases can be retired when MainWindow switches to
actions and public state APIs in Pass 2.
"""

from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ui.maintenance.updates_panel import MaintenanceUpdatesPanel
from ui.maintenance.settings_panel import MaintenanceSettingsPanel


class MaintenanceTab(QWidget):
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

        # Temporary direct-widget compatibility for existing gui.py callers.
        # These are references to existing widgets, not replacement widgets.
        for name in (
            "achievement_progress",
            "achievement_refresh_button",
            "achievement_status",
            "cancel_updates_button",
            "hltb_progress",
            "hltb_refresh_button",
            "hltb_refresh_count",
            "hltb_review_button",
            "hltb_status",
            "library_button",
            "library_progress",
            "library_status",
            "metadata_progress",
            "metadata_refresh_button",
            "metadata_refresh_count",
            "metadata_status",
            "retry_failures_button",
            "steam_classification_button",
            "steam_classification_progress",
            "steam_classification_status",
            "steam_features_missing_button",
            "steam_features_progress",
            "steam_features_refresh_button",
            "steam_features_status",
            "update_all_button",
            "update_all_progress",
            "update_all_status",
            "view_failures_button",
        ):
            setattr(self, name, getattr(self.updates, name))
        for name in (
            "account_label",
            "api_key_label",
            "appearance_combo",
            "backup_database_button",
            "change_api_key_button",
            "change_steam_id_button",
            "clear_images_button",
            "copy_diagnostics_button",
            "open_data_folder_button",
            "remove_api_key_button",
            "reset_database_button",
            "restore_database_button",
            "startup_refresh_library_checkbox",
            "startup_update_missing_data_checkbox",
        ):
            setattr(self, name, getattr(self.settings, name))

        self._create_layout()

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

        page_header = QHBoxLayout()
        page_header.addWidget(QLabel("<h2>Maintenance</h2>"))
        page_header.addStretch()
        page_header.addWidget(self.help_faq_button)
        layout.addLayout(page_header)

        layout.addWidget(self.updates)
        layout.addWidget(self.settings)
        layout.addStretch()

        scroll.setWidget(content)
        outer_layout.addWidget(scroll)

    def metadata_refresh_limit(self):
        return self.updates.metadata_refresh_limit()

    def hltb_refresh_limit(self):
        return self.updates.hltb_refresh_limit()

    def set_steam_id(self, steam_id):
        self.settings.set_steam_id(steam_id)

    def set_api_key_configured(self, configured):
        self.settings.set_api_key_configured(configured)

    def set_status(self, source, text):
        self.updates.set_status(source, text)

    def set_progress(self, source, completed, total, visible):
        self.updates.set_progress(source, completed, total, visible)

    def set_failures(self, failures):
        self.updates.set_failures(failures)

    def set_review_available(self, available):
        self.updates.set_review_available(available)

    def set_busy(self, busy):
        self.updates.set_busy(busy)
        self.settings.set_busy(busy)

    def set_database_operation_busy(self, busy):
        self.settings.set_database_operation_busy(busy)
