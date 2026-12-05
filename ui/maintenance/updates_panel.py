"""Data-update controls and progress presentation for the Maintenance tab."""

from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QVBoxLayout,
)

from ui.semantic_widgets import set_dynamic_property
from ui.maintenance.status import ElidedStatusLabel, status_tone


class MaintenanceUpdatesPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("card", True)
        self.setProperty("accentCard", True)
        self._review_available = False
        self._busy = False
        self._update_running = False
        self._cancel_pending = False
        self._create_update_controls()
        self._create_layout()

    def _create_update_controls(self):
        self.update_all_status = ElidedStatusLabel("Missing Data")
        self.update_all_button = QPushButton("Update Missing Data")
        self.update_all_button.setProperty("role", "primary")
        self.cancel_updates_button = QPushButton("Cancel Updates")
        self.cancel_updates_button.setProperty("role", "warning")
        self.cancel_updates_button.setEnabled(False)

        self.view_failures_button = QPushButton("View Failures")
        self.view_failures_button.setVisible(False)
        self.view_failures_button.setEnabled(False)

        self.retry_failures_button = QPushButton("Retry Failed")
        self.retry_failures_button.setVisible(False)
        self.retry_failures_button.setEnabled(False)
        self.retry_failures_button.setToolTip(
            "Retry failed HLTB, Genre / Tag, and achievement items from the most recent update."
        )

        self.update_all_progress = QProgressBar()
        self.update_all_progress.setVisible(False)
        self.update_all_progress.setFormat("%v / %m")

        self.library_status = ElidedStatusLabel()
        self.library_button = QPushButton("Refresh Steam Library")

        self.library_progress = QProgressBar()
        self.library_progress.setRange(0, 0)
        self.library_progress.setTextVisible(False)
        self.library_progress.setVisible(False)

        self.steam_classification_status = ElidedStatusLabel()
        self.steam_classification_button = QPushButton("Refresh Steam Classification")

        self.steam_classification_progress = QProgressBar()
        self.steam_classification_progress.setRange(0, 0)
        self.steam_classification_progress.setTextVisible(False)
        self.steam_classification_progress.setVisible(False)

        self.hltb_status = ElidedStatusLabel()
        self.hltb_refresh_count = QComboBox()
        self.hltb_refresh_count.addItems(["10", "25", "50", "100", "All"])
        self.hltb_refresh_count.setCurrentText("25")
        self.hltb_refresh_count.setToolTip(
            "How many of the oldest checked HLTB entries to refresh."
        )
        self.hltb_refresh_button = QPushButton("Refresh Oldest")
        self.hltb_refresh_button.setToolTip(
            "Re-query the oldest checked HLTB entries. Pending review entries are skipped."
        )

        self.hltb_progress = QProgressBar()
        self.hltb_progress.setVisible(False)
        self.hltb_progress.setFormat("%v / %m")

        self.hltb_review_button = QPushButton("Review HLTB Matches")
        self.hltb_review_button.setProperty("role", "warning")
        self.hltb_review_button.setEnabled(False)

        self.metadata_status = ElidedStatusLabel()
        self.metadata_refresh_count = QComboBox()
        self.metadata_refresh_count.addItems(["25", "50", "100", "250", "All"])
        self.metadata_refresh_count.setCurrentText("100")
        self.metadata_refresh_count.setToolTip(
            "How many of the oldest checked SteamSpy metadata entries to refresh."
        )
        self.metadata_refresh_button = QPushButton("Refresh Oldest")
        self.metadata_refresh_button.setToolTip(
            "Refresh the oldest Genre / Tag / Public Reception entries first."
        )

        self.metadata_progress = QProgressBar()
        self.metadata_progress.setVisible(False)
        self.metadata_progress.setFormat("%v / %m")

        self.steam_features_status = ElidedStatusLabel()
        self.steam_features_missing_button = QPushButton("Check Next 25")
        self.steam_features_missing_button.setToolTip("Check up to 25 unchecked eligible games using the Steam Store.")
        self.steam_features_refresh_count = QComboBox()
        self.steam_features_refresh_count.addItems(["25", "50", "100", "All"])
        self.steam_features_refresh_count.setCurrentText("25")
        self.steam_features_refresh_count.setToolTip(
            "Choose how many Steam feature entries to refresh. "
            "All includes checked and unchecked eligible games."
        )

        self.steam_features_refresh_button = QPushButton("Refresh")
        self.steam_features_refresh_button.setToolTip(
            "Recheck existing Steam Features. All also includes "
            "previously unchecked eligible games."
        )

        self.steam_features_progress = QProgressBar()
        self.steam_features_progress.setVisible(False)
        self.steam_features_progress.setFormat("%v / %m")

        self.achievement_status = ElidedStatusLabel()
        self.achievement_refresh_button = QPushButton("Refresh Changed")
        self.achievement_refresh_button.setToolTip(
            "Refresh achievements only for games whose Steam playtime increased "
            "since their last achievement check."
        )

        self.achievement_progress = QProgressBar()
        self.achievement_progress.setVisible(False)
        self.achievement_progress.setFormat("%v / %m")

        progress_bars = (
            self.update_all_progress,
            self.library_progress,
            self.steam_classification_progress,
            self.hltb_progress,
            self.metadata_progress,
            self.steam_features_progress,
            self.achievement_progress,
        )
        progress_height = max(bar.sizeHint().height() for bar in progress_bars)

        for bar in progress_bars:
            bar.setFixedHeight(progress_height)
            bar.setMinimumWidth(220)

    def _create_layout(self):
        updates_layout = QVBoxLayout(self)
        updates_layout.setContentsMargins(18, 16, 18, 18)
        updates_layout.setSpacing(10)

        updates_heading = QLabel("<h2>Data Updates</h2>")
        updates_description = QLabel(
            "Refresh library data and maintain locally stored metadata."
        )
        updates_description.setWordWrap(True)

        updates_layout.addWidget(updates_heading)
        updates_layout.addWidget(updates_description)
        updates_layout.addSpacing(4)

        updates_grid = QGridLayout()
        updates_grid.setHorizontalSpacing(16)
        updates_grid.setVerticalSpacing(10)

        updates_grid.addWidget(self.update_all_status, 0, 0)
        updates_grid.addWidget(self.update_all_progress, 0, 1)

        update_all_buttons = QHBoxLayout()
        update_all_buttons.addWidget(self.update_all_button)
        update_all_buttons.addWidget(self.cancel_updates_button)
        update_all_buttons.addWidget(self.view_failures_button)
        update_all_buttons.addWidget(self.retry_failures_button)
        updates_grid.addLayout(update_all_buttons, 0, 2)

        updates_grid.addWidget(self.library_status, 1, 0)
        updates_grid.addWidget(self.library_progress, 1, 1)
        updates_grid.addWidget(self.library_button, 1, 2)

        updates_grid.addWidget(self.steam_classification_status, 2, 0)
        updates_grid.addWidget(self.steam_classification_progress, 2, 1)
        updates_grid.addWidget(self.steam_classification_button, 2, 2)

        updates_grid.addWidget(self.hltb_status, 3, 0)
        updates_grid.addWidget(self.hltb_progress, 3, 1)

        hltb_buttons = QHBoxLayout()
        hltb_buttons.addWidget(QLabel("Refresh oldest:"))
        hltb_buttons.addWidget(self.hltb_refresh_count)
        hltb_buttons.addWidget(self.hltb_refresh_button)
        hltb_buttons.addWidget(self.hltb_review_button)
        updates_grid.addLayout(hltb_buttons, 3, 2)

        updates_grid.addWidget(self.metadata_status, 4, 0)
        updates_grid.addWidget(self.metadata_progress, 4, 1)

        metadata_buttons = QHBoxLayout()
        metadata_buttons.addWidget(QLabel("Refresh oldest:"))
        metadata_buttons.addWidget(self.metadata_refresh_count)
        metadata_buttons.addWidget(self.metadata_refresh_button)
        updates_grid.addLayout(metadata_buttons, 4, 2)

        updates_grid.addWidget(self.steam_features_status, 5, 0)
        updates_grid.addWidget(self.steam_features_progress, 5, 1)
        features_buttons = QHBoxLayout()
        features_buttons.addWidget(self.steam_features_missing_button)
        features_buttons.addWidget(self.steam_features_refresh_count)
        features_buttons.addWidget(self.steam_features_refresh_button)
        updates_grid.addLayout(features_buttons, 5, 2)

        updates_grid.addWidget(self.achievement_status, 6, 0)
        updates_grid.addWidget(self.achievement_progress, 6, 1)

        achievement_buttons = QHBoxLayout()
        achievement_buttons.addWidget(self.achievement_refresh_button)
        updates_grid.addLayout(achievement_buttons, 6, 2)

        updates_grid.setColumnStretch(0, 1)
        updates_grid.setColumnStretch(1, 1)
        updates_grid.setColumnStretch(2, 0)
        updates_grid.setColumnMinimumWidth(1, 220)

        updates_layout.addLayout(updates_grid)

    @staticmethod
    def _refresh_limit(combo):
        value = combo.currentText().strip()

        if value == "All":
            return None

        return int(value)

    def metadata_refresh_limit(self):
        return self._refresh_limit(self.metadata_refresh_count)

    def hltb_refresh_limit(self):
        return self._refresh_limit(self.hltb_refresh_count)
    
    def steam_features_refresh_limit(self):
        return self._refresh_limit(self.steam_features_refresh_count)
    
    def set_status(
        self,
        source,
        text,
    ):
        labels = {
            "all": self.update_all_status,
            "library": self.library_status,
            "classification": self.steam_classification_status,
            "hltb": self.hltb_status,
            "metadata": self.metadata_status,
            "achievements": self.achievement_status,
            "steam_features": self.steam_features_status,
        }

        label = labels.get(source)

        if label is not None:
            label.setText(text)
            set_dynamic_property(
                label,
                "status",
                status_tone(source, text),
            )

    def set_progress(
        self,
        source,
        completed,
        total,
        visible,
    ):
        bars = {
            "all": self.update_all_progress,
            "library": self.library_progress,
            "classification": self.steam_classification_progress,
            "hltb": self.hltb_progress,
            "metadata": self.metadata_progress,
            "achievements": self.achievement_progress,
            "steam_features": self.steam_features_progress,
        }

        bar = bars.get(source)

        if bar is None:
            return

        bar.setVisible(visible)

        if not visible:
            return

        set_dynamic_property(bar, "tone", "accent")

        if source in {
            "library",
            "classification",
        }:
            bar.setRange(
                0,
                0,
            )
            return

        bar.setRange(
            0,
            total,
        )

        bar.setValue(completed)

    def set_failures(self, failures):
        failures = list(failures or ())
        count = len(failures)
        available = count > 0
        retryable_count = sum(
            1
            for failure in failures
            if isinstance(failure, dict)
            and failure.get("source") in {"hltb", "metadata", "achievements", "steam_features"}
            and failure.get("app_id") is not None
        )

        self.view_failures_button.setVisible(available)
        self.view_failures_button.setEnabled(available and not self._busy)
        set_dynamic_property(
            self.view_failures_button,
            "role",
            "danger" if available else "",
        )

        self.view_failures_button.setText(
            f"View Failures ({count})" if available else "View Failures"
        )

        retryable = retryable_count > 0
        self.retry_failures_button.setVisible(retryable)
        self.retry_failures_button.setEnabled(retryable and not self._busy)
        self.retry_failures_button.setText(
            f"Retry Failed ({retryable_count})" if retryable else "Retry Failed"
        )

    def set_review_available(
        self,
        available,
    ):
        self._review_available = available

        self.hltb_review_button.setEnabled(available and not self._busy)

    def mark_cancel_pending(self):
        """Prevent repeat cancellation while a running update winds down."""
        if not self._update_running or self._cancel_pending:
            return False
        self._cancel_pending = True
        self.cancel_updates_button.setEnabled(False)
        return True

    def set_busy(self, busy, *, update_running=False):
        self._busy = bool(busy)
        self._update_running = bool(update_running)
        if not self._update_running:
            self._cancel_pending = False
        enabled = not self._busy

        self.update_all_button.setEnabled(enabled)
        self.library_button.setEnabled(enabled)
        self.steam_classification_button.setEnabled(enabled)
        self.hltb_refresh_button.setEnabled(enabled)
        self.hltb_refresh_count.setEnabled(enabled)
        self.metadata_refresh_button.setEnabled(enabled)
        self.metadata_refresh_count.setEnabled(enabled)
        self.achievement_refresh_button.setEnabled(enabled)
        self.steam_features_missing_button.setEnabled(enabled)
        self.steam_features_refresh_count.setEnabled(enabled)
        self.steam_features_refresh_button.setEnabled(enabled)
        self.hltb_review_button.setEnabled(enabled and self._review_available)

        self.cancel_updates_button.setEnabled(self._update_running and not self._cancel_pending)
        self.view_failures_button.setEnabled(enabled and not self.view_failures_button.isHidden())
        self.retry_failures_button.setEnabled(enabled and not self.retry_failures_button.isHidden())
