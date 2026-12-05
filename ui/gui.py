import logging
import platform
import sys
from datetime import datetime
from pathlib import Path

import PySide6

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal, qVersion
from PySide6.QtGui import QDesktopServices, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from api.steam_api import (
    SteamApiError,
    SteamApiKeyRejected,
    validate_steam_account,
)
from local_install import apply_local_install_state, scan_installed_apps
from storage.credentials import delete_steam_api_key, set_steam_api_key
from storage.database import (
    create_database_backup,
    delete_database,
    get_database_steam_id,
    inspect_database_file,
    restore_database_backup,
    set_database_steam_id,
)
from storage.paths import DB_FILE
from storage.image_cache import clear_image_cache
from storage.settings import (
    get_active_main_tab,
    get_appearance,
    get_startup_refresh_library,
    get_startup_update_missing_data,
    set_active_main_tab,
    set_appearance,
    set_startup_refresh_library,
    set_startup_update_missing_data,
)
from storage.settings import (
    get_steam_id as get_saved_steam_id,
)
from storage.settings import (
    set_steam_id as save_steam_id,
)
from ui.maintenance.tab import MaintenanceTab
from ui.recommendations.tab import RecommendationsTab
from ui.theme import apply_theme
from ui.updates.controller import UpdateController
from ui.window_state import restore_window_state, save_window_state
from ui.library.tab import LibraryTab

OFFICIAL_REPOSITORY_URL = "https://github.com/ReliableScrub/SteamLibraryData"
DISCUSSIONS_URL = f"{OFFICIAL_REPOSITORY_URL}/discussions"
ISSUES_URL = f"{OFFICIAL_REPOSITORY_URL}/issues/new"
BUY_ME_A_COFFEE_URL = "https://www.buymeacoffee.com/ReliableScrub"
LOGGER = logging.getLogger(__name__)


def open_external_url(url):
    QDesktopServices.openUrl(QUrl(url))


def apply_application_theme(app, appearance, system_style_name, system_palette):
    apply_theme(
        app,
        appearance,
        system_style_name,
        system_palette,
    )


class LocalInstallScanSignals(QObject):
    loaded = Signal(object)
    finished = Signal()


class LocalInstallScanWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = LocalInstallScanSignals()

    def run(self):
        try:
            scan_result = scan_installed_apps()
        except Exception:  # noqa: BLE001
            LOGGER.exception("Local installation scan failed")
            scan_result = None

        try:
            self.signals.loaded.emit(scan_result)
        finally:
            self.signals.finished.emit()


class DatabaseOperationSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()


class DatabaseOperationWorker(QRunnable):
    def __init__(self, operation, path, expected_steam_id, new_steam_id=None):
        super().__init__()
        self.operation = operation
        self.path = Path(path) if path is not None else None
        self.expected_steam_id = expected_steam_id
        self.new_steam_id = new_steam_id
        self.signals = DatabaseOperationSignals()

    def run(self):
        try:
            if self.operation == "backup":
                result = create_database_backup(destination=self.path)
            elif self.operation == "restore":
                result = restore_database_backup(
                    self.path,
                    expected_steam_id=self.expected_steam_id,
                )
            elif self.operation == "reset":
                # Never delete the database before the safety backup succeeds.
                result = create_database_backup(prefix="pre_reset") if DB_FILE.is_file() else None
                delete_database()
                try:
                    clear_image_cache()
                except OSError:
                    LOGGER.exception("Database reset completed, but clearing the image cache failed")
            elif self.operation == "switch_account":
                if not self.new_steam_id:
                    raise ValueError("The replacement SteamID64 is missing.")
                if not DB_FILE.is_file() or str(get_database_steam_id()) != str(self.expected_steam_id):
                    raise ValueError("The database no longer matches the current Steam account.")

                result = create_database_backup(prefix="pre_account_switch")
                try:
                    delete_database()
                    save_steam_id(self.new_steam_id)
                except Exception as error:
                    # Attempt recovery; always retain the safety backup.
                    try:
                        restore_database_backup(result, expected_steam_id=self.expected_steam_id)
                    except Exception as recovery_error:
                        raise RuntimeError(
                            "Account switching failed, and database recovery also failed. "
                            f"Preserved backup: {result}. Recovery error: {recovery_error}"
                        ) from error
                    raise
            else:
                raise ValueError(f"Unknown database operation: {self.operation}")
            self.signals.succeeded.emit(result)
        except Exception as error:  # noqa: BLE001
            LOGGER.exception("Database %s operation failed", self.operation)
            self.signals.failed.emit(f"{type(error).__name__}: {error}")
        finally:
            self.signals.finished.emit()


class MainWindow(QMainWindow):
    def __init__(
        self,
        games,
        steam_api_key,
        steam_id,
        system_style_name,
        system_palette,
    ):
        super().__init__()

        self.setObjectName("mainWindow")

        self.games = games
        self.steam_api_key = steam_api_key
        self.steam_id = steam_id
        self.system_style_name = system_style_name
        self.system_palette = system_palette
        self.appearance = get_appearance()
        self.startup_refresh_library = get_startup_refresh_library()
        self.startup_update_missing_data = get_startup_update_missing_data()
        self.close_after_updates_stop = False
        self.local_install_state = None
        self.local_install_scan_complete = False
        self.local_install_scan_worker = None
        self._database_worker = None
        self._database_progress = None
        self._database_result = None
        self._database_error = None
        self._database_operation_kind = None
        self._pending_steam_id = None
        self.update_controller = UpdateController(
            self.games,
            self.steam_api_key,
            self,
        )

        self.setWindowTitle("SteamLibraryData")
        self.setMinimumSize(1000, 650)
        self.start_maximized = restore_window_state(self)
        self._create_tabs()
        self._recommendations_dirty = self.recommendations_tab.recommendation_state is None
        self._auto_rebuild_timer = QTimer(self)
        self._auto_rebuild_timer.setSingleShot(True)
        self._auto_rebuild_timer.setInterval(900)
        self._auto_rebuild_timer.timeout.connect(self._try_auto_rebuild_recommendations)
        self._restore_main_tab()
        self._apply_interaction_cursors()
        self._create_shortcuts()

        self._bind_tabs()
        self._bind_update_controller()
        self.update_controller.set_external_start_blocker(
            self._other_operations_block_updates
        )
        self.update_controller.refresh_statuses()
        QTimer.singleShot(0, self._start_local_install_scan)

        if not self.games:
            QTimer.singleShot(0, self.first_run_setup)
        else:
            QTimer.singleShot(0, self.start_startup_refresh)
        QTimer.singleShot(0, self._queue_auto_rebuild_recommendations)

    def _apply_interaction_cursors(self):
        for button in self.findChildren(QPushButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)

    def _create_shortcuts(self):
        self.help_shortcut = QShortcut(QKeySequence("F1"), self)
        self.help_shortcut.activated.connect(self.show_help_faq)

        self.refresh_library_shortcut = QShortcut(QKeySequence("F5"), self)
        self.refresh_library_shortcut.activated.connect(
            self._refresh_library_from_shortcut
        )

    def _refresh_library_from_shortcut(self):
        if self.update_controller.is_running():
            return

        if self.recommendations_tab.recommendation_build_running():
            return

        self.start_library_refresh()

    def _restore_main_tab(self):
        active_tab = get_active_main_tab()

        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == active_tab:
                self.tabs.setCurrentIndex(index)
                return

    def _main_tab_changed(self, index):
        if not 0 <= index < self.tabs.count():
            return

        set_active_main_tab(self.tabs.tabText(index))
        if self.tabs.widget(index) is self.recommendations_tab:
            # Drop expired temporary hides without rebuilding the scoring model.
            self.recommendations_tab.refresh_snoozes()
            self._queue_auto_rebuild_recommendations()
        else:
            # A pending timer is not useful once Recommendations is hidden.
            self._auto_rebuild_timer.stop()

    def _mark_recommendations_dirty(self):
        self._recommendations_dirty = True
        self._queue_auto_rebuild_recommendations()

    def _queue_auto_rebuild_recommendations(self):
        if self.close_after_updates_stop:
            return
        if (self._recommendations_dirty
                and self.tabs.currentWidget() is self.recommendations_tab):
            self._auto_rebuild_timer.start()

    def _try_auto_rebuild_recommendations(self):
        if self.close_after_updates_stop:
            return
        if not self._recommendations_dirty or self.tabs.currentWidget() is not self.recommendations_tab:
            return
        if (self.update_controller.is_running()
                or self.recommendations_tab.recommendation_build_running()
                or self._database_worker is not None):
            return
        if not any(
            self.recommendations_tab.is_backlog_eligible(game)
            and game.effective_status() == "Backlog"
            and (game.genres or game.tags)
            for game in self.games
        ):
            return
        self.recommendations_tab.rebuild_recommendations()

    def _create_contact_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        title = QLabel("<h2>Contact</h2>")
        layout.addWidget(title)

        description = QLabel(
            "Steam Backlog DB is an open-source desktop application for "
            "organizing and enriching your Steam library."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        repository_heading = QLabel("<b>Official Project</b>")
        layout.addWidget(repository_heading)

        repository_text = QLabel(
            "Source code, documentation, and official project information "
            "are available on GitHub."
        )
        repository_text.setWordWrap(True)
        layout.addWidget(repository_text)

        repository_link = QLabel(
            f'<a href="{OFFICIAL_REPOSITORY_URL}">{OFFICIAL_REPOSITORY_URL}</a>'
        )
        repository_link.setOpenExternalLinks(True)
        repository_link.setWordWrap(True)
        layout.addWidget(repository_link)

        repository_button = QPushButton("Open GitHub Repository")
        repository_button.clicked.connect(
            lambda checked=False: open_external_url(OFFICIAL_REPOSITORY_URL)
        )
        layout.addWidget(repository_button)

        feedback_heading = QLabel("<b>Feedback & Suggestions</b>")
        layout.addWidget(feedback_heading)

        feedback_text = QLabel(
            "Have an idea, suggestion, or general feedback about the "
            "application? Use GitHub Discussions."
        )
        feedback_text.setWordWrap(True)
        layout.addWidget(feedback_text)

        feedback_button = QPushButton("Open GitHub Discussions")
        feedback_button.clicked.connect(
            lambda checked=False: open_external_url(DISCUSSIONS_URL)
        )
        layout.addWidget(feedback_button)

        issues_heading = QLabel("<b>Bug Reports</b>")
        layout.addWidget(issues_heading)

        issues_text = QLabel(
            "If something is not working correctly, open a GitHub Issue so "
            "the problem can be tracked."
        )
        issues_text.setWordWrap(True)
        layout.addWidget(issues_text)

        issues_button = QPushButton("Report an Issue")
        issues_button.clicked.connect(
            lambda checked=False: open_external_url(ISSUES_URL)
        )
        layout.addWidget(issues_button)

        support_heading = QLabel("<b>Support Development</b>")
        layout.addWidget(support_heading)

        support_text = QLabel(
            "If you like using this and want to support me in general, "
            "you can buy me a coffee. We run on it. Sadly."
        )
        support_text.setWordWrap(True)
        layout.addWidget(support_text)

        support_button = QPushButton("Buy Me a Coffee")
        support_button.clicked.connect(
            lambda checked=False: open_external_url(BUY_ME_A_COFFEE_URL)
        )
        layout.addWidget(support_button)

        layout.addStretch()

        return tab

    def _create_tabs(self):
        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")
        self.library_tab = LibraryTab(self.games, self)
        self.recommendations_tab = RecommendationsTab(self.games, self)
        self.maintenance_tab = MaintenanceTab(
            self.steam_id,
            bool(self.steam_api_key),
            self.appearance,
            self,
            startup_refresh_library=self.startup_refresh_library,
            startup_update_missing_data=self.startup_update_missing_data,
        )

        self.contact_tab = self._create_contact_tab()

        self.tabs.addTab(self.library_tab, "Library")
        self.tabs.addTab(self.recommendations_tab, "Recommendations")
        self.tabs.addTab(self.maintenance_tab, "Maintenance")
        self.tabs.addTab(self.contact_tab, "Contact")

        self.setCentralWidget(self.tabs)

    def _bind_tabs(self):
        self.tabs.currentChanged.connect(self._main_tab_changed)
        self.library_tab.data_changed.connect(self._library_data_changed)
        self.recommendations_tab.manual_status_changed.connect(
            self.library_tab.refresh_data
        )
        self.recommendations_tab.manual_status_changed.connect(
            self._recommendation_dismissal_changed
        )
        self.recommendations_tab.manual_status_changed.connect(
            self.library_tab.show_selected_game
        )
        self.recommendations_tab.snooze_changed.connect(
            self.library_tab.refresh_data
        )
        self.recommendations_tab.snooze_changed.connect(
            self.library_tab.show_selected_game
        )
        self.update_controller.data_changed.connect(self._mark_recommendations_dirty)
        self.recommendations_tab.build_busy_changed.connect(
            self._recommendation_busy_changed
        )

        # Maintenance owns its widgets; the main window handles its public actions.
        self.maintenance_tab.library_refresh_requested.connect(self.start_library_refresh)
        self.maintenance_tab.classification_refresh_requested.connect(self.start_steam_classification)
        self.maintenance_tab.hltb_refresh_requested.connect(self.start_oldest_hltb_refresh)
        self.maintenance_tab.hltb_review_requested.connect(self.library_tab.review_hltb_matches)
        self.maintenance_tab.metadata_refresh_requested.connect(self.start_oldest_metadata_refresh)
        self.maintenance_tab.achievements_refresh_requested.connect(self.start_changed_achievement_refresh)
        self.maintenance_tab.steam_features_missing_requested.connect(self.start_missing_steam_features)
        self.maintenance_tab.steam_features_refresh_requested.connect(self.start_oldest_steam_features)
        self.maintenance_tab.missing_data_update_requested.connect(self.start_missing_data_update)
        self.maintenance_tab.cancel_updates_requested.connect(self.cancel_updates)
        self.maintenance_tab.view_failures_requested.connect(self.show_update_failures)
        self.maintenance_tab.retry_failures_requested.connect(self.retry_failed_updates)

        self.maintenance_tab.change_steam_id_requested.connect(self.change_steam_id)
        self.maintenance_tab.change_api_key_requested.connect(self.change_api_key)
        self.maintenance_tab.remove_api_key_requested.connect(self.remove_api_key)
        self.library_tab.help_faq_requested.connect(self.show_help_faq)
        self.recommendations_tab.help_faq_button.clicked.connect(self.show_help_faq)
        self.maintenance_tab.help_requested.connect(self.show_help_faq)

        self.maintenance_tab.open_data_folder_requested.connect(self.open_data_folder)
        self.maintenance_tab.backup_database_requested.connect(self.backup_database)
        self.maintenance_tab.restore_database_requested.connect(self.restore_database)
        self.maintenance_tab.copy_diagnostics_requested.connect(self.copy_diagnostic_info)
        self.maintenance_tab.clear_images_requested.connect(self.clear_cached_images)
        self.maintenance_tab.reset_database_requested.connect(self.reset_database)
        self.maintenance_tab.appearance_changed.connect(self.change_appearance)
        self.maintenance_tab.startup_refresh_library_changed.connect(self.change_startup_refresh_library)
        self.maintenance_tab.startup_update_missing_data_changed.connect(self.change_startup_update_missing_data)

    def _bind_update_controller(self):
        self.update_controller.status_changed.connect(self.maintenance_tab.set_status)

        self.update_controller.progress_changed.connect(
            self.maintenance_tab.set_progress
        )

        self.update_controller.busy_changed.connect(self._update_busy_state)

        self.update_controller.review_available_changed.connect(
            self.maintenance_tab.set_review_available
        )

        self.update_controller.games_changed.connect(self._games_changed)

        self.update_controller.data_changed.connect(self.library_tab.refresh_data)

        self.update_controller.error.connect(self._show_update_error)

        self.update_controller.failures_changed.connect(
            self.maintenance_tab.set_failures
        )

        self.update_controller.item_failed.connect(LOGGER.warning)

    def _other_operations_block_updates(self):
        # Do not include the startup local-install scan here. It only collects
        # local install state and normally overlaps the initial Steam refresh.
        return (
            self.close_after_updates_stop
            or self._database_worker is not None
            or self.library_tab.has_active_operations()
            or self.recommendations_tab.recommendation_build_running()
        )

    def _sync_maintenance_operation_states(self, update_running=None, recommendations_running=None):
        if update_running is None:
            update_running = self.update_controller.is_running()
        if recommendations_running is None:
            recommendations_running = self.recommendations_tab.recommendation_build_running()
        self.maintenance_tab.set_operation_states(
            update_running=update_running,
            recommendations_running=recommendations_running,
        )

    def _update_busy_state(self, busy):
        self.recommendations_tab.set_update_busy(busy)
        self._sync_maintenance_operation_states(update_running=busy)
        if not busy:
            self._queue_auto_rebuild_recommendations()

    def _recommendation_busy_changed(self, busy):
        self._sync_maintenance_operation_states(recommendations_running=busy)
        if busy:
            # A manual or automatic build consumes the pending changes.
            # Changes made during that build mark the state dirty again.
            self._auto_rebuild_timer.stop()
            self._recommendations_dirty = False
        else:
            self._queue_auto_rebuild_recommendations()

    def _start_local_install_scan(self):
        if self.close_after_updates_stop or self.local_install_scan_worker is not None:
            return

        worker = LocalInstallScanWorker()
        self.local_install_scan_worker = worker
        worker.signals.loaded.connect(self._local_install_scan_loaded)
        worker.signals.finished.connect(self._local_install_scan_finished)
        QThreadPool.globalInstance().start(worker)

    def _local_install_scan_loaded(self, scan_result):
        self.local_install_state = scan_result
        self.local_install_scan_complete = True
        apply_local_install_state(self.games, scan_result)
        self.library_tab.refresh_data()
        self.recommendations_tab.refresh()

    def _local_install_scan_finished(self):
        self.local_install_scan_worker = None

    def _games_changed(self, games):
        self.games = games

        if self.local_install_scan_complete:
            apply_local_install_state(self.games, self.local_install_state)

        self.library_tab.set_games(games)
        self.recommendations_tab.set_games(games)
        self._start_local_install_scan()

    def _show_update_error(self, title, message):
        QMessageBox.warning(
            self,
            title,
            message,
        )

    def show_help_faq(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("SteamLibraryData Help / FAQ")
        dialog.resize(780, 600)

        layout = QVBoxLayout(dialog)
        heading = QLabel("<h2>Help / FAQ</h2>")
        layout.addWidget(heading)

        faq = QPlainTextEdit()
        faq.setReadOnly(True)
        faq.setPlainText(
            "STEAM ACHIEVEMENTS AND PRIVACY\n"
            "\n"
            "Why does Steam say 'Profile is not public'?\n"
            "Before updating achievements, set both My Profile and Game details to "
            "Public in Steam under Profile > Edit Profile > Privacy Settings. Steam "
            "may take some time to reflect a privacy change in the Web API.\n"
            "\n"
            "After the achievement update finishes, you can restore your preferred "
            "privacy settings. A later achievement refresh may require making them "
            "Public again.\n"
            "\n"
            "If only one game repeatedly fails while the rest work, check whether "
            "that specific game is individually marked Private in Steam. Steam does "
            "not provide SteamLibraryData a distinct error that proves this case.\n"
            "\n"
            "STEAM WEB API KEY\n"
            "\n"
            "SteamLibraryData requires your own Steam Web API key. The key can be "
            "changed or removed from Maintenance. The key is stored using the "
            "operating system credential manager.\n"
            "\n"
            "STARTUP UPDATES\n"
            "\n"
            "Choose whether to refresh the Steam library and/or check missing "
            "classification, HLTB, Genre / Tags, achievements, and Steam Features "
            "automatically on startup in Maintenance > Application. Both options "
            "can be disabled. Completed data is not re-downloaded simply because "
            "the app started. Long updates can be cancelled from Maintenance.\n"
            "\n"
            "HOWLONGTOBEAT\n"
            "\n"
            "Some HLTB matches need manual review when the title match is uncertain. "
            "Use Review HLTB Matches in Maintenance. When a selected game has an "
            "accepted HLTB match, the HLTB Page button opens that match directly.\n"
            "\n"
            "LOCAL DATA\n"
            "\n"
            "Library enrichment, ratings, statuses, and recommendation data are stored "
            "locally. Reset Local Database removes collected local data for the current "
            "SteamLibraryData database."
        )
        layout.addWidget(faq, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        dialog.exec()

    def show_update_failures(self):
        failures = self.update_controller.failures()

        if not failures:
            QMessageBox.information(
                self,
                "Update Failures",
                "There are no failures from the most recent update.",
            )
            return

        source_names = {
            "library": "Steam Library",
            "classification": "Steam Classification",
            "hltb": "HLTB",
            "metadata": "Genre / Tags",
            "achievements": "Achievements",
            "steam_features": "Steam Features",
        }

        grouped = {}

        for failure in failures:
            if isinstance(failure, dict):
                source = str(failure.get("source") or "update")
                message = str(failure.get("message") or "No error details provided.")
            else:
                source = "update"
                message = str(failure) if failure is not None else "Unknown update failure."
            grouped.setdefault(source, []).append(message)

        lines = []

        for source in (
            "library",
            "classification",
            "hltb",
            "metadata",
            "achievements",
            "steam_features",
            "update",
        ):
            messages = grouped.pop(source, [])

            if not messages:
                continue

            lines.append(source_names.get(source, source.title()))
            lines.append("-" * len(lines[-1]))

            lines.extend(messages)

            lines.append("")

        for source, messages in grouped.items():
            lines.append(source_names.get(source, source.title()))
            lines.append("-" * len(lines[-1]))

            lines.extend(messages)

            lines.append("")

        dialog = QDialog(self)
        dialog.setWindowTitle("Update Failures")
        dialog.resize(760, 480)

        layout = QVBoxLayout(dialog)

        heading = QLabel(
            f"<b>{len(failures)} failure"
            f"{'' if len(failures) == 1 else 's'} from the most recent update</b>"
        )
        layout.addWidget(heading)

        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText("\n".join(lines).rstrip())
        layout.addWidget(details, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        dialog.exec()

    def _recommendation_dismissal_changed(self):
        # The recommendation tab already refreshes its saved result pool after
        # a dismissal. Keep the model dirty for a future visit to that tab,
        # rather than rebuilding it after every dismissal made within the tab.
        # Cancel a timer queued by an earlier change as well.
        self._auto_rebuild_timer.stop()
        self.update_controller.refresh_statuses()
        self._recommendations_dirty = True

    def _library_data_changed(self):
        self.update_controller.refresh_statuses()
        self.recommendations_tab.refresh()
        self._mark_recommendations_dirty()

    def start_library_refresh(self):
        self.update_controller.start_library_refresh(self.steam_id)

    def start_startup_refresh(self):
        LOGGER.info(
            "Startup preferences: refresh_library=%s, update_missing_data=%s",
            self.startup_refresh_library, self.startup_update_missing_data,
        )
        if self.startup_refresh_library:
            result = self.update_controller.start_startup_refresh(
                self.steam_id, update_missing=self.startup_update_missing_data
            )
        elif self.startup_update_missing_data:
            result = self.update_controller.start_startup_missing_data(self.steam_id)
        else:
            return

        if result not in {"started", "nothing"}:
            LOGGER.warning("Startup updates did not start: %s", result)

    def start_steam_classification(self):
        result = self.update_controller.start_classification()

        if result == "nothing":
            QMessageBox.information(
                self,
                "Steam Classification",
                "There are no Steam library entries to classify.",
            )

    def start_hltb_update(self):
        result = self.update_controller.start_hltb_batch()

        if result == "nothing":
            QMessageBox.information(
                self,
                "HLTB",
                "All games have already been checked.",
            )

    def start_metadata_update(self):
        result = self.update_controller.start_metadata_batch()

        if result == "nothing":
            QMessageBox.information(
                self,
                "Metadata",
                "All games already have genre/tag data.",
            )

    def start_achievement_update(self):
        if self.update_controller.achievement_pending_count() == 0:
            QMessageBox.information(
                self,
                "Achievements",
                "There are no games that need achievement data.",
            )
            return

        self.update_controller.start_achievement_batch(self.steam_id)

    def start_missing_data_update(self):
        if not self.update_controller.has_missing_data():
            QMessageBox.information(
                self,
                "Missing Data",
                "No missing Steam classification or source data remains.",
            )
            return

        steam_id = None

        if self.update_controller.missing_data_needs_steam_id():
            steam_id = self.steam_id

        self.update_controller.start_all_missing(steam_id)

    def start_oldest_metadata_refresh(self):
        available = self.update_controller.metadata_refresh_count()

        if available == 0:
            QMessageBox.information(
                self,
                "Metadata Refresh",
                "There are no checked metadata entries to refresh yet.",
            )
            return

        limit = self.maintenance_tab.metadata_refresh_limit()
        selected = available if limit is None else min(limit, available)

        if limit is None and selected >= 500:
            result = QMessageBox.question(
                self,
                "Refresh All Metadata",
                f"Refresh all {selected:,} checked metadata entries?\n\n"
                "This can take a long time and may encounter SteamSpy rate limits.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if result != QMessageBox.StandardButton.Yes:
                return

        self.update_controller.start_oldest_metadata_refresh(limit)

    def start_oldest_hltb_refresh(self):
        available = self.update_controller.hltb_refresh_count()

        if available == 0:
            QMessageBox.information(
                self,
                "HLTB Refresh",
                "There are no checked HLTB entries available for rolling refresh.",
            )
            return

        limit = self.maintenance_tab.hltb_refresh_limit()
        selected = available if limit is None else min(limit, available)

        if selected >= 100:
            result = QMessageBox.question(
                self,
                "Refresh HLTB",
                f"Refresh the {selected:,} oldest checked HLTB entries?\n\n"
                "HLTB is comparatively slow and may rate limit large refreshes.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if result != QMessageBox.StandardButton.Yes:
                return

        self.update_controller.start_oldest_hltb_refresh(limit)

    def start_changed_achievement_refresh(self):
        count = self.update_controller.changed_achievement_count()

        if count == 0:
            QMessageBox.information(
                self,
                "Achievement Refresh",
                "No checked games have gained Steam playtime since their last achievement check.",
            )
            return

        self.update_controller.start_changed_achievement_refresh(self.steam_id)

    def start_missing_steam_features(self):
        result = self.update_controller.start_missing_steam_features()
        if result == "nothing":
            QMessageBox.information(self, "Steam Features", "No unchecked eligible games remain.")

    def start_oldest_steam_features(self):
        limit = self.maintenance_tab.steam_features_refresh_limit()

        if limit is None:
            available = (
                len(self.update_controller.steam_feature_refreshable_games())
                + self.update_controller.missing_steam_feature_count()
            )

            if available == 0:
                QMessageBox.information(
                    self,
                    "Steam Features",
                    "No eligible Steam feature entries are available.",
                )
                return

            confirmation = QMessageBox.question(
                self,
                "Refresh All Steam Features",
                f"Refresh Steam Features for all {available:,} "
                "eligible games?\n\n"
                "This rechecks previously collected data and fills "
                "missing entries.\n\n"
                "Steam requests are paced to reduce rate limiting. "
                "The operation may take a long time, but it can "
                "be cancelled.",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if confirmation != QMessageBox.StandardButton.Yes:
                return

        result = self.update_controller.start_oldest_steam_features(limit)

        if result == "nothing":
            QMessageBox.information(
                self,
                "Steam Features",
                "No eligible Steam feature entries are available to refresh.",
            )

    def retry_failed_updates(self):
        result = self.update_controller.retry_failures(self.steam_id)
        if result == "nothing":
            QMessageBox.information(self, "Retry Failed", "No retryable failures remain.")

    def cancel_updates(self):
        self.maintenance_tab.mark_cancel_pending()
        self.update_controller.cancel()

    def get_steam_id(self):
        return self.steam_id

    def change_steam_id(self):
        if self._database_operation_blocked():
            return
        current_steam_id = self.steam_id

        steam_id, accepted = QInputDialog.getText(
            self,
            "Change SteamID64",
            "Enter the SteamID64 you want to use:",
            text=current_steam_id or "",
        )

        if not accepted:
            return

        steam_id = steam_id.strip()

        if not steam_id:
            QMessageBox.warning(
                self,
                "Invalid Steam ID",
                "SteamID64 cannot be empty.",
            )
            return

        if not steam_id.isdigit():
            QMessageBox.warning(
                self,
                "Invalid Steam ID",
                "SteamID64 must contain only numbers.",
            )
            return

        if steam_id == current_steam_id:
            QMessageBox.information(
                self,
                "Steam Account",
                "That SteamID64 is already configured.",
            )
            return

        try:
            valid_account = validate_steam_account(
                steam_id,
                self.steam_api_key,
            )

        except SteamApiKeyRejected as error:
            QMessageBox.warning(
                self,
                "Steam Rejected API Key",
                str(error),
            )
            return

        except SteamApiError as error:
            QMessageBox.warning(
                self,
                "Could Not Verify SteamID64",
                f"{error}\n\nThe Steam account has not been changed.",
            )
            return

        if not valid_account:
            QMessageBox.warning(
                self,
                "Steam Account Not Found",
                "Steam could not find an account with that SteamID64.\n\n"
                "Check the number and try again.",
            )
            return

        database_steam_id = get_database_steam_id()

        if database_steam_id is not None and database_steam_id != steam_id:
            result = QMessageBox.question(
                self,
                "Switch Steam Account",
                "The current local database belongs to a different Steam "
                "account.\n\n"
                "Switching accounts requires deleting the current local "
                "database so library data from the two accounts is not "
                "mixed.\n\n"
                "Your image cache will be kept, and the old account's database "
                "will be backed up before removal.\n\n"
                "Back up the current database and switch accounts?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if result != QMessageBox.StandardButton.Yes:
                return

            self._start_database_operation("switch_account", None, new_steam_id=steam_id)
            return

        try:
            set_database_steam_id(steam_id)
            save_steam_id(steam_id)

        except ValueError as error:
            QMessageBox.warning(
                self,
                "Steam Account",
                str(error),
            )
            return

        self.steam_id = steam_id
        self.maintenance_tab.set_steam_id(steam_id)

        QMessageBox.information(
            self,
            "Steam Account",
            "SteamID64 updated.",
        )

    def change_api_key(self):
        new_api_key = prompt_for_api_key_change(self.steam_id)

        if new_api_key is None:
            return

        try:
            set_steam_api_key(new_api_key)

        except RuntimeError as error:
            QMessageBox.critical(
                self,
                "Credential Storage Error",
                str(error),
            )
            return

        self.steam_api_key = new_api_key
        self.maintenance_tab.set_api_key_configured(True)

        QMessageBox.information(
            self,
            "Steam Web API Key Changed",
            "The new Steam Web API key has been saved securely.\n\n"
            "The application will now close so all Steam services use "
            "the new key when it is reopened.",
        )

        QApplication.quit()

    def remove_api_key(self):
        result = QMessageBox.question(
            self,
            "Remove Stored API Key",
            "Remove the Steam Web API key from your operating system's "
            "credential manager?\n\n"
            "Your SteamID64, library database, ratings, recommendations, "
            "settings, and other local data will not be deleted.\n\n"
            "Steam API features will require a key again the next time "
            "the application starts.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if result != QMessageBox.StandardButton.Yes:
            return

        try:
            delete_steam_api_key()

        except RuntimeError as error:
            QMessageBox.critical(
                self,
                "Credential Storage Error",
                str(error),
            )
            return

        self.steam_api_key = None
        self.maintenance_tab.set_api_key_configured(False)

        QMessageBox.information(
            self,
            "Steam Web API Key Removed",
            "The stored Steam Web API key has been removed from the "
            "operating system's credential manager.\n\n"
            "The application will now close. You will be asked for an "
            "API key again when it is reopened.",
        )

        QApplication.quit()

    def change_startup_refresh_library(self, enabled):
        try:
            set_startup_refresh_library(enabled)
        except OSError as error:
            self.maintenance_tab.set_startup_refresh_library(self.startup_refresh_library)
            QMessageBox.warning(self, "Startup Preferences", f"Could not save preference: {error}")
            return
        self.startup_refresh_library = bool(enabled)

    def change_startup_update_missing_data(self, enabled):
        try:
            set_startup_update_missing_data(enabled)
        except OSError as error:
            self.maintenance_tab.set_startup_update_missing_data(self.startup_update_missing_data)
            QMessageBox.warning(self, "Startup Preferences", f"Could not save preference: {error}")
            return
        self.startup_update_missing_data = bool(enabled)

    def change_appearance(self, appearance):
        self.appearance = appearance
        set_appearance(appearance)

        app = QApplication.instance()

        if app is None:
            return

        apply_application_theme(
            app,
            appearance,
            self.system_style_name,
            self.system_palette,
        )

        self.recommendations_tab.refresh_theme()

    def open_data_folder(self):
        folder = DB_FILE.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError("The system file manager could not open the data folder.")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Open Data Folder", str(error))

    def copy_diagnostic_info(self):
        try:
            db_exists = DB_FILE.is_file()
            db_size = f"{DB_FILE.stat().st_size / (1024 * 1024):.1f} MiB" if db_exists else "N/A"
            checked_features = sum(bool(getattr(game, "steam_features_checked", False)) for game in self.games)
            lines = [
                "SteamLibraryData diagnostics",
                f"OS: {platform.platform()}",
                f"Python: {platform.python_version()}",
                f"PySide6: {PySide6.__version__}",
                f"Qt: {qVersion()}",
                f"Loaded library entries: {len(self.games)}",
                f"Steam Features checked: {checked_features}",
                f"Local database exists: {db_exists}",
                f"Local database size: {db_size}",
                f"Data update running: {self.update_controller.is_running()}",
                f"Recommendation rebuild running: {self.recommendations_tab.recommendation_build_running()}",
                "SteamID64, API keys, and filesystem paths are intentionally omitted.",
            ]
            clipboard = QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError("The system clipboard is unavailable.")
            clipboard.setText("\n".join(lines))
            QMessageBox.information(self, "Copy Diagnostic Info", "Non-secret diagnostic information copied to the clipboard.")
        except (OSError, RuntimeError) as error:
            QMessageBox.warning(self, "Copy Diagnostic Info", str(error))

    def _database_operation_blocked(self):
        if self._database_worker is not None:
            reason = "A backup or restore operation is already running."
        elif self.update_controller.is_running() or self.recommendations_tab.recommendation_build_running():
            reason = "Finish or cancel the current update or recommendation build first."
        elif self.local_install_scan_worker is not None:
            reason = "The local installation scan is still running."
        elif self.library_tab.has_active_operations():
            reason = "A selected-game data operation is still running."
        elif QThreadPool.globalInstance().activeThreadCount() > 0:
            reason = "Other background tasks are still active. Try again after they finish."
        else:
            return False
        QMessageBox.information(self, "Database Operation Unavailable", reason)
        return True

    def backup_database(self):
        if self._database_operation_blocked():
            return
        if not DB_FILE.is_file():
            QMessageBox.information(self, "Back Up Database", "No local database exists yet.")
            return

        backup_dir = DB_FILE.parent / "backups"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(self, "Back Up Database", str(error))
            return

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        suggested = backup_dir / f"steam_backlog_backup_{timestamp}.db"
        filename, _filter = QFileDialog.getSaveFileName(
            self, "Back Up SteamLibraryData", str(suggested), "SQLite databases (*.db)"
        )
        if not filename:
            return
        destination = Path(filename)
        if not destination.suffix:
            destination = destination.with_suffix(".db")
        self._start_database_operation("backup", destination)

    def restore_database(self):
        if self._database_operation_blocked():
            return
        source_name, _filter = QFileDialog.getOpenFileName(
            self,
            "Restore SteamLibraryData Database",
            str(DB_FILE.parent / "backups"),
            "SQLite databases (*.db);;All files (*)",
        )
        if not source_name:
            return

        source = Path(source_name)
        try:
            if source.resolve() == DB_FILE.resolve():
                raise ValueError("Select a database backup, not the active database.")
            info = inspect_database_file(source)
            if self.steam_id is None or str(info["steam_id"]) != str(self.steam_id):
                raise ValueError("The selected backup does not belong to the configured Steam account.")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Invalid Database Backup", str(error))
            return

        choice = QMessageBox.question(
            self,
            "Confirm Database Restore",
            f"Restore this backup ({info['game_count']:,} games)?\n\n"
            "This will replace the current database. A safety backup of your "
            "current database will be created automatically. The application "
            "will close after a successful restore; reopen it to load the restored data.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        self._start_database_operation("restore", source)

    def _start_database_operation(self, operation, path, new_steam_id=None):
        if self._database_operation_blocked():
            return
        self._pending_steam_id = new_steam_id if operation == "switch_account" else None
        self._database_operation_kind = operation
        self._database_result = None
        self._database_error = None
        self._database_worker = DatabaseOperationWorker(
            operation, path, self.steam_id, new_steam_id=new_steam_id
        )
        self._database_worker.signals.succeeded.connect(self._database_operation_succeeded)
        self._database_worker.signals.failed.connect(self._database_operation_failed)
        self._database_worker.signals.finished.connect(self._database_operation_finished)

        label = {
            "backup": "Backing up database...",
            "restore": "Restoring database...",
            "reset": "Backing up and resetting database...",
            "switch_account": "Backing up database and switching Steam accounts...",
        }[operation]
        self._database_progress = QProgressDialog(label, "", 0, 0, self)
        self._database_progress.setWindowTitle("SteamLibraryData")
        self._database_progress.setCancelButton(None)
        self._database_progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._database_progress.setMinimumDuration(0)
        self._database_progress.setAutoClose(False)
        self.maintenance_tab.set_database_operation_busy(True)
        self._database_progress.show()
        QThreadPool.globalInstance().start(self._database_worker)

    def _database_operation_succeeded(self, result):
        self._database_result = result

    def _database_operation_failed(self, message):
        self._database_error = message

    def _database_operation_finished(self):
        operation = self._database_operation_kind
        result = self._database_result
        error = self._database_error
        pending_steam_id = self._pending_steam_id
        self._pending_steam_id = None
        self._database_worker = None
        self._database_operation_kind = None
        self._database_result = None
        self._database_error = None
        if self._database_progress is not None:
            self._database_progress.close()
            self._database_progress.deleteLater()
            self._database_progress = None
        self.maintenance_tab.set_database_operation_busy(False)

        if error:
            QMessageBox.warning(self, "Database Operation Failed", error)
        elif operation == "backup":
            QMessageBox.information(self, "Database Backup Created", f"Database backed up to:\n{result}")
        elif operation == "restore":
            location = f"\nSafety backup: {result}" if result is not None else ""
            QMessageBox.information(
                self, "Database Restored", "Restore completed successfully. The application will now close." + location
            )
            QApplication.quit()
        elif operation == "reset":
            location = f"\nSafety backup: {result}" if result is not None else ""
            QMessageBox.information(
                self, "Database Reset", "Local database reset successfully. The application will now close." + location
            )
            QApplication.quit()
        elif operation == "switch_account":
            self.steam_id = pending_steam_id
            location = f"\nSafety backup: {result}" if result is not None else ""
            QMessageBox.information(
                self,
                "Steam Account Changed",
                "The former Steam account's database was backed up before removal. "
                "The application will now close; reopen it to import the new account's library."
                + location,
            )
            QApplication.quit()

    def clear_cached_images(self):
        clear_image_cache()

        QMessageBox.information(
            self,
            "Image Cache",
            "Cached game images have been deleted.",
        )

    def reset_database(self):
        if self._database_operation_blocked():
            return

        result = QMessageBox.question(
            self,
            "Reset Local Database",
            "Reset the local SteamLibraryData database and clear cached images?\n\n"
            "A safety backup of the current database will be created before "
            "anything is deleted. If backup creation fails, the reset will be aborted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if result != QMessageBox.StandardButton.Yes:
            return

        self._start_database_operation("reset", None)

    def first_run_setup(self):
        result = QMessageBox.question(
            self,
            "Steam Library",
            "Your local library is empty. Import your Steam library now?",
        )

        if result == QMessageBox.StandardButton.Yes:
            # Explicit first-run import is independent of the automatic refresh preference.
            self.update_controller.start_startup_refresh(
                self.steam_id, update_missing=self.startup_update_missing_data
            )

    def closeEvent(self, event):
        # Database backup/restore/reset operations must finish before closing.
        if self._database_worker is not None:
            event.ignore()
            return

        if self.update_controller.is_running():
            if not self.close_after_updates_stop:
                self.close_after_updates_stop = True
                self._auto_rebuild_timer.stop()
                self.update_controller.cancel()

            event.ignore()
            QTimer.singleShot(100, self.close)
            return

        if (
            self.recommendations_tab.recommendation_build_running()
            or self.library_tab.has_active_operations()
            or self.local_install_scan_worker is not None
        ):
            # These jobs have no common cancellation API. Keep the Qt event
            # loop alive until they finish, without launching new rebuilds.
            self.close_after_updates_stop = True
            self._auto_rebuild_timer.stop()
            event.ignore()
            QTimer.singleShot(100, self.close)
            return

        save_window_state(self)
        self.library_tab.stop_trailer()
        event.accept()


def prompt_for_steam_setup(
    existing_steam_id=None,
    existing_api_key=None,
):
    dialog = QDialog()
    dialog.setWindowTitle("Steam Setup")
    dialog.setMinimumWidth(600)

    layout = QVBoxLayout(dialog)
    layout.setSpacing(14)

    heading = QLabel("<h2>Connect your Steam account</h2>")
    heading.setWordWrap(True)
    layout.addWidget(heading)

    explanation = QLabel(
        "Steam Backlog DB needs your <b>SteamID64</b> and a "
        "<b>Steam Web API key</b> to access your Steam library data."
        "<br><br>"
        "Both will be checked with Steam before anything is saved."
        "<br><br>"
        "<b>This is not your Steam password.</b> Steam Backlog DB "
        "will never ask for or store your Steam password."
    )
    explanation.setWordWrap(True)
    layout.addWidget(explanation)

    steam_id_label = QLabel("<b>SteamID64</b>")
    layout.addWidget(steam_id_label)

    steam_id_input = QLineEdit()
    steam_id_input.setPlaceholderText("Enter your SteamID64")

    if existing_steam_id:
        steam_id_input.setText(existing_steam_id)

    layout.addWidget(steam_id_input)

    api_key_label = QLabel("<b>Steam Web API Key</b>")
    layout.addWidget(api_key_label)

    api_key_input = QLineEdit()
    api_key_input.setPlaceholderText("Enter your Steam Web API key")
    api_key_input.setEchoMode(QLineEdit.EchoMode.Password)

    if existing_api_key:
        api_key_input.setText(existing_api_key)

    layout.addWidget(api_key_input)

    api_help = QLabel(
        "Use a <b>standard Steam Web API user key</b>. "
        "You can create or view one at "
        '<a href="https://steamcommunity.com/dev/apikey">'
        "Steam Web API Key Registration</a>."
    )
    api_help.setWordWrap(True)
    api_help.setOpenExternalLinks(True)
    layout.addWidget(api_help)

    storage_note = QLabel(
        "Your SteamID64 is stored as a normal application setting. "
        "Your API key is stored separately using your operating "
        "system's credential manager."
    )
    storage_note.setWordWrap(True)
    layout.addWidget(storage_note)

    security_note = QLabel(
        "<b>Security note:</b> Only enter an API key into a copy of "
        "Steam Backlog DB that you trust.<br><br>"
        "The official source code for this project is available at:<br>"
        f'<a href="{OFFICIAL_REPOSITORY_URL}">'
        f"{OFFICIAL_REPOSITORY_URL}</a>"
    )
    security_note.setWordWrap(True)
    security_note.setOpenExternalLinks(True)
    layout.addWidget(security_note)

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
    )

    verify_button = buttons.button(QDialogButtonBox.StandardButton.Save)
    verify_button.setText("Verify and Continue")

    layout.addWidget(buttons)

    verified_data = {}

    def verify_setup():
        steam_id = steam_id_input.text().strip()
        api_key = api_key_input.text().strip()

        if not steam_id:
            QMessageBox.warning(
                dialog,
                "Steam Setup",
                "SteamID64 cannot be empty.",
            )
            return

        if not steam_id.isdigit():
            QMessageBox.warning(
                dialog,
                "Steam Setup",
                "SteamID64 must contain only numbers.",
            )
            return

        if not api_key:
            QMessageBox.warning(
                dialog,
                "Steam Setup",
                "Steam Web API key cannot be empty.",
            )
            return

        try:
            valid_account = validate_steam_account(
                steam_id,
                api_key,
            )

        except SteamApiKeyRejected as error:
            QMessageBox.warning(
                dialog,
                "Steam Rejected API Key",
                str(error),
            )
            return

        except SteamApiError as error:
            QMessageBox.warning(
                dialog,
                "Could Not Verify Steam Setup",
                f"{error}\n\n"
                "Nothing has been saved. Check your connection and "
                "try again.",
            )
            return

        if not valid_account:
            QMessageBox.warning(
                dialog,
                "Steam Account Not Found",
                "Steam accepted the API key, but could not find an "
                "account with that SteamID64.\n\n"
                "Check the SteamID64 and try again.",
            )
            return

        verified_data["steam_id"] = steam_id
        verified_data["api_key"] = api_key

        dialog.accept()

    buttons.accepted.connect(verify_setup)

    buttons.rejected.connect(dialog.reject)

    result = dialog.exec()

    if result != QDialog.DialogCode.Accepted:
        return None

    return (
        verified_data["steam_id"],
        verified_data["api_key"],
    )


def prompt_for_api_key_change(steam_id):
    dialog = QDialog()
    dialog.setWindowTitle("Change Steam Web API Key")
    dialog.setMinimumWidth(550)

    layout = QVBoxLayout(dialog)
    layout.setSpacing(14)

    heading = QLabel("<h2>Change Steam Web API Key</h2>")
    heading.setWordWrap(True)
    layout.addWidget(heading)

    explanation = QLabel(
        "Enter the new Steam Web API key. It will be checked against "
        "your configured Steam account before it is saved."
        "<br><br>"
        "<b>This is not your Steam password.</b>"
    )
    explanation.setWordWrap(True)
    layout.addWidget(explanation)

    api_help = QLabel(
        "You can create or view a standard Steam Web API key at "
        '<a href="https://steamcommunity.com/dev/apikey">'
        "Steam Web API Key Registration</a>."
    )
    api_help.setWordWrap(True)
    api_help.setOpenExternalLinks(True)
    layout.addWidget(api_help)

    api_key_input = QLineEdit()
    api_key_input.setPlaceholderText("Enter your new Steam Web API key")
    api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
    layout.addWidget(api_key_input)

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
    )

    verify_button = buttons.button(QDialogButtonBox.StandardButton.Save)
    verify_button.setText("Verify and Save")

    layout.addWidget(buttons)

    verified_key = {}

    def verify_key():
        api_key = api_key_input.text().strip()

        if not api_key:
            QMessageBox.warning(
                dialog,
                "Steam API Key",
                "Steam API key cannot be empty.",
            )
            return

        try:
            valid_account = validate_steam_account(
                steam_id,
                api_key,
            )

        except SteamApiKeyRejected as error:
            QMessageBox.warning(
                dialog,
                "Steam Rejected API Key",
                str(error),
            )
            return

        except SteamApiError as error:
            QMessageBox.warning(
                dialog,
                "Could Not Verify API Key",
                f"{error}\n\nThe API key has not been changed.",
            )
            return

        if not valid_account:
            QMessageBox.warning(
                dialog,
                "Steam Account Verification Failed",
                "Steam accepted the API key, but it could not verify "
                "the configured Steam account with that key.",
            )
            return

        verified_key["api_key"] = api_key
        dialog.accept()

    buttons.accepted.connect(verify_key)

    buttons.rejected.connect(dialog.reject)

    result = dialog.exec()

    if result != QDialog.DialogCode.Accepted:
        return None

    return verified_key["api_key"]


def run_gui(games, steam_api_key):
    app = QApplication(sys.argv)

    system_style_name = app.style().objectName()
    system_palette = QPalette(app.palette())

    appearance = get_appearance()

    apply_application_theme(
        app,
        appearance,
        system_style_name,
        system_palette,
    )

    saved_steam_id = get_saved_steam_id()
    database_steam_id = get_database_steam_id()

    if saved_steam_id is None and database_steam_id is not None:
        saved_steam_id = database_steam_id
        save_steam_id(saved_steam_id)

    if (
        saved_steam_id is not None
        and database_steam_id is not None
        and saved_steam_id != database_steam_id
    ):
        QMessageBox.critical(
            None,
            "Steam Account Mismatch",
            "The configured SteamID64 does not match the Steam account "
            "associated with the local database.\n\n"
            "SteamLibraryData will not open this database because doing "
            "so could mix data from two Steam accounts.",
        )
        return

    steam_id = saved_steam_id or database_steam_id

    if not steam_api_key or not steam_id:
        setup = prompt_for_steam_setup(
            existing_steam_id=steam_id,
            existing_api_key=steam_api_key,
        )

        if setup is None:
            return

        steam_id, steam_api_key = setup

        try:
            set_database_steam_id(steam_id)
            save_steam_id(steam_id)
            set_steam_api_key(steam_api_key)

        except (RuntimeError, ValueError, OSError) as error:
            QMessageBox.critical(
                None,
                "Steam Setup",
                "Steam Backlog DB could not save the verified "
                f"configuration:\n\n{error}",
            )
            return

    else:
        try:
            set_database_steam_id(steam_id)

        except ValueError as error:
            QMessageBox.critical(
                None,
                "Steam Account",
                str(error),
            )
            return

    window = MainWindow(
        games,
        steam_api_key,
        steam_id,
        system_style_name,
        system_palette,
    )

    if window.start_maximized:
        window.showMaximized()
    else:
        window.show()

    app.exec()
