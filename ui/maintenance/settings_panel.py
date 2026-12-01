"""Account, application, local data and danger-zone controls for Maintenance."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout, QWidget,
)


class MaintenanceSettingsPanel(QWidget):
    def __init__(self, steam_id=None, api_key_configured=False, appearance="System",
                 startup_refresh_library=True, startup_update_missing_data=True, parent=None):
        super().__init__(parent)
        self._busy = False
        self._database_operation_busy = False
        self._create_settings_controls(
            steam_id, api_key_configured, appearance,
            startup_refresh_library, startup_update_missing_data,
        )
        self._create_layout()

    def _create_settings_controls(
        self,
        steam_id,
        api_key_configured,
        appearance,
        startup_refresh_library,
        startup_update_missing_data,
    ):
        self.account_label = QLabel()
        self.set_steam_id(steam_id)

        self.change_steam_id_button = QPushButton("Change SteamID64")

        self.api_key_label = QLabel()

        self.change_api_key_button = QPushButton("Change Steam Web API Key")
        self.remove_api_key_button = QPushButton("Remove Stored API Key")
        self.remove_api_key_button.setProperty("role", "danger")

        self.set_api_key_configured(api_key_configured)

        self.appearance_combo = QComboBox()
        self.appearance_combo.addItems(
            [
                "System",
                "Light",
                "Dark",
            ]
        )

        if appearance in {
            "System",
            "Light",
            "Dark",
        }:
            self.appearance_combo.setCurrentText(appearance)

        self.startup_refresh_library_checkbox = QCheckBox(
            "Refresh Steam library on startup"
        )
        self.startup_refresh_library_checkbox.setChecked(bool(startup_refresh_library))

        self.startup_update_missing_data_checkbox = QCheckBox(
            "Update missing data on startup"
        )
        self.startup_update_missing_data_checkbox.setChecked(
            bool(startup_update_missing_data)
        )

        self.open_data_folder_button = QPushButton("Open Data Folder")
        self.open_data_folder_button.setToolTip(
            "Open the SteamLibraryData application-data folder in the system file manager."
        )

        self.backup_database_button = QPushButton("Back Up Database...")
        self.backup_database_button.setToolTip(
            "Save a validated SQLite backup of the current local database."
        )

        self.restore_database_button = QPushButton("Restore Database...")
        self.restore_database_button.setToolTip(
            "Replace the current local database with a validated SteamLibraryData backup."
        )

        self.copy_diagnostics_button = QPushButton("Copy Diagnostic Info")
        self.copy_diagnostics_button.setToolTip(
            "Copy non-secret application, platform, and local-data information for troubleshooting."
        )

        self.clear_images_button = QPushButton("Clear Image Cache")
        self.clear_images_button.setToolTip(
            "Delete cached game images. Images will be downloaded again as needed."
        )

        self.reset_database_button = QPushButton("Reset Local Database")
        self.reset_database_button.setProperty("role", "danger")

    def _create_layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        account_card = QFrame()
        account_card.setProperty("card", True)
        account_layout = QVBoxLayout(account_card)
        account_layout.setContentsMargins(18, 16, 18, 18)
        account_layout.setSpacing(10)

        account_layout.addWidget(QLabel("<h2>Steam Account</h2>"))
        account_layout.addWidget(self.account_label)
        account_layout.addWidget(self.change_steam_id_button)
        account_layout.addSpacing(4)
        account_layout.addWidget(QLabel("<b>Steam Web API</b>"))
        account_layout.addWidget(self.api_key_label)
        account_layout.addWidget(self.change_api_key_button)
        account_layout.addWidget(self.remove_api_key_button)
        layout.addWidget(account_card)

        application_card = QFrame()
        application_card.setProperty("card", True)
        application_layout = QVBoxLayout(application_card)
        application_layout.setContentsMargins(18, 16, 18, 18)
        application_layout.setSpacing(10)

        application_layout.addWidget(QLabel("<h2>Application</h2>"))

        appearance_row = QHBoxLayout()
        appearance_row.addWidget(QLabel("Appearance:"))
        appearance_row.addWidget(self.appearance_combo)
        appearance_row.addStretch()
        application_layout.addLayout(appearance_row)
        application_layout.addSpacing(4)
        application_layout.addWidget(QLabel("<b>Startup Updates</b>"))
        application_layout.addWidget(self.startup_refresh_library_checkbox)
        application_layout.addWidget(self.startup_update_missing_data_checkbox)
        layout.addWidget(application_card)

        local_data_card = QFrame()
        local_data_card.setProperty("card", True)
        local_data_layout = QVBoxLayout(local_data_card)
        local_data_layout.setContentsMargins(18, 16, 18, 18)
        local_data_layout.setSpacing(10)

        local_data_layout.addWidget(QLabel("<h2>Local Data & Diagnostics</h2>"))
        local_data_description = QLabel(
            "Back up or restore the local database, open the application-data folder, "
            "or copy troubleshooting information. Database backups include library "
            "enrichment, statuses, ratings, and saved recommendations."
        )
        local_data_description.setWordWrap(True)
        local_data_layout.addWidget(local_data_description)

        database_row = QHBoxLayout()
        database_row.addWidget(self.backup_database_button)
        database_row.addWidget(self.restore_database_button)
        database_row.addStretch()
        local_data_layout.addLayout(database_row)

        support_row = QHBoxLayout()
        support_row.addWidget(self.open_data_folder_button)
        support_row.addWidget(self.copy_diagnostics_button)
        support_row.addWidget(self.clear_images_button)
        support_row.addStretch()
        local_data_layout.addLayout(support_row)
        layout.addWidget(local_data_card)

        danger_card = QFrame()
        danger_card.setProperty("card", True)
        danger_card.setProperty("dangerCard", True)
        danger_layout = QVBoxLayout(danger_card)
        danger_layout.setContentsMargins(18, 16, 18, 18)
        danger_layout.setSpacing(10)

        danger_layout.addWidget(QLabel("<h2>Danger Zone</h2>"))

        danger_description = QLabel(
            "Resetting the local database deletes collected Steam, HLTB, SteamSpy, "
            "achievement, status, rating, recommendation, and cached image data. "
            "SteamLibraryData creates a safety backup of the database before reset. "
            "Application settings and the stored Steam Web API key are not removed."
        )
        danger_description.setWordWrap(True)

        danger_layout.addWidget(danger_description)
        danger_layout.addWidget(self.reset_database_button)
        layout.addWidget(danger_card)

    def set_steam_id(
        self,
        steam_id,
    ):
        if steam_id is None:
            self.account_label.setText("SteamID64: Not set")
        else:
            self.account_label.setText(f"SteamID64: {steam_id}")

    def set_api_key_configured(
        self,
        configured,
    ):
        self._api_key_configured = bool(configured)

        if self._api_key_configured:
            self.api_key_label.setText("Steam Web API key: Configured")
        else:
            self.api_key_label.setText("Steam Web API key: Not configured")

        if hasattr(self, "remove_api_key_button"):
            self.remove_api_key_button.setEnabled(
                self._api_key_configured and not self._busy
            )

    @staticmethod
    def _set_checked_without_signal(checkbox, enabled):
        previous = checkbox.blockSignals(True)
        try:
            checkbox.setChecked(bool(enabled))
        finally:
            checkbox.blockSignals(previous)

    def set_startup_refresh_library(self, enabled):
        self._set_checked_without_signal(self.startup_refresh_library_checkbox, enabled)

    def set_startup_update_missing_data(self, enabled):
        self._set_checked_without_signal(self.startup_update_missing_data_checkbox, enabled)

    def set_database_operation_busy(self, busy):
        self._database_operation_busy = bool(busy)
        self._update_database_operation_controls()

    def _update_database_operation_controls(self):
        enabled = not self._busy and not self._database_operation_busy
        self.backup_database_button.setEnabled(enabled)
        self.restore_database_button.setEnabled(enabled)
        self.reset_database_button.setEnabled(enabled)

    def set_busy(self, busy):
        self._busy = bool(busy)
        enabled = not self._busy
        self.change_steam_id_button.setEnabled(enabled)
        self.change_api_key_button.setEnabled(enabled)
        self.remove_api_key_button.setEnabled(enabled and self._api_key_configured)
        self.clear_images_button.setEnabled(enabled)
        self._update_database_operation_controls()
