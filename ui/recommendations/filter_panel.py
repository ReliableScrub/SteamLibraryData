"""Shared result filters for both Recommendations modes."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout,
    QLabel, QPushButton, QVBoxLayout, QWidget,
)

from ui.genre_tag_filter import GenreTagFilterWidget
from ui.library_filtering import matches_hltb_range, matches_install_state


class RecommendationsFilterPanel(QFrame):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("card", True)

        self.install_filter = QComboBox()
        self.install_filter.addItems(["Any Install State", "Installed", "Not Installed"])
        self.install_filter.setToolTip(
            "Narrow recommendations using this computer's current Steam installations."
        )

        self.genre_tag_filter = GenreTagFilterWidget(self)

        self.hltb_metric_filter = QComboBox()
        self.hltb_metric_filter.addItems([
            "Main Story", "Main + Extra", "Completionist", "All Styles",
        ])

        self.hltb_min_filter = self._hours_spin("Min")
        self.hltb_max_filter = self._hours_spin("Max")
        self.clear_filters_button = QPushButton("Clear Filters")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(7)

        row = QHBoxLayout()
        row.setSpacing(7)
        for widget in (
            QLabel("Install:"), self.install_filter,
            QLabel("HLTB Metric:"), self.hltb_metric_filter,
            QLabel("HLTB Hours:"), self.hltb_min_filter,
            QLabel("to"), self.hltb_max_filter, self.clear_filters_button,
        ):
            row.addWidget(widget)
        row.addStretch()

        layout.addLayout(row)
        layout.addWidget(self.genre_tag_filter)

        self.install_filter.currentTextChanged.connect(self._changed)
        self.hltb_metric_filter.currentTextChanged.connect(self._changed)
        self.hltb_min_filter.valueChanged.connect(self._min_changed)
        self.hltb_max_filter.valueChanged.connect(self._max_changed)
        self.genre_tag_filter.filters_changed.connect(self._changed)
        self.clear_filters_button.clicked.connect(self.clear_filters)

    @staticmethod
    def _hours_spin(placeholder):
        spin = QDoubleSpinBox()
        spin.setRange(0, 10000)
        spin.setDecimals(1)
        spin.setSingleStep(0.5)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        spin.setSpecialValueText(placeholder)
        spin.setSuffix(" h")
        return spin

    def _changed(self, *_):
        self.changed.emit()

    def _min_changed(self, minimum):
        maximum = self.hltb_max_filter.value()
        if minimum > 0 and maximum > 0 and minimum > maximum:
            blocked = self.hltb_max_filter.blockSignals(True)
            self.hltb_max_filter.setValue(minimum)
            self.hltb_max_filter.blockSignals(blocked)
        self.changed.emit()

    def _max_changed(self, maximum):
        minimum = self.hltb_min_filter.value()
        if maximum > 0 and minimum > 0 and maximum < minimum:
            blocked = self.hltb_min_filter.blockSignals(True)
            self.hltb_min_filter.setValue(maximum)
            self.hltb_min_filter.blockSignals(blocked)
        self.changed.emit()

    def set_games(self, games):
        self.genre_tag_filter.set_available_from_games(games)

    def is_backlog_eligible(self, game):
        return self.genre_tag_filter.is_backlog_eligible(game)

    def matches_game(self, game):
        # Both modes display backlog-eligible games only. The reference title
        # in Similar mode may be any owned title with metadata.
        if not self.is_backlog_eligible(game):
            return False
        if not matches_install_state(game, self.install_filter.currentText()):
            return False
        if self.genre_tag_filter.has_active_filters():
            if not self.genre_tag_filter.matches_game(game):
                return False
        return matches_hltb_range(
            game,
            self.hltb_metric_filter.currentText(),
            self.hltb_min_filter.value(), self.hltb_max_filter.value(),
        )

    def has_active_filters(self):
        return (
            self.install_filter.currentText() != "Any Install State"
            or self.genre_tag_filter.has_active_filters()
            or self.hltb_min_filter.value() > 0
            or self.hltb_max_filter.value() > 0
        )

    def clear_filters(self, *_):
        controls = (
            self.install_filter, self.hltb_metric_filter,
            self.hltb_min_filter, self.hltb_max_filter, self.genre_tag_filter,
        )
        previous = [(control, control.blockSignals(True)) for control in controls]
        try:
            self.install_filter.setCurrentText("Any Install State")
            self.hltb_metric_filter.setCurrentText("Main Story")
            self.hltb_min_filter.setValue(0)
            self.hltb_max_filter.setValue(0)
            self.genre_tag_filter.clear_filters()
        finally:
            for control, was_blocked in previous:
                control.blockSignals(was_blocked)
        self.changed.emit()
