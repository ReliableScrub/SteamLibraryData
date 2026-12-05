"""Shared result filters for both Recommendations modes."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from api.steam_api import STEAM_FEATURE_CATEGORIES
from ui.library.constants import STEAM_FEATURE_GROUPS
from ui.genre_tag_filter import GenreTagFilterWidget
from ui.library_filtering import matches_hltb_range, matches_install_state
from ui.deck_compatibility import STEAM_DECK_FILTER_OPTIONS, matches_steam_deck_filter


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

        self.steam_deck_filter = QComboBox()
        self.steam_deck_filter.addItems(STEAM_DECK_FILTER_OPTIONS)
        self.steam_deck_filter.setToolTip("Filter recommendations by saved Steam Deck compatibility rating.")

        self.genre_tag_filter = GenreTagFilterWidget(self)

        self.hltb_metric_filter = QComboBox()
        self.hltb_metric_filter.addItems([
            "Main Story", "Main + Extra", "Completionist", "All Styles",
        ])

        self.hltb_min_filter = self._hours_spin("Min")
        self.hltb_max_filter = self._hours_spin("Max")

        self.clear_filters_button = QPushButton("Clear Filters")

        self._selected_steam_features = set()
        self._steam_feature_checkboxes = {}

        self.steam_features_toggle_button = QPushButton("Steam Features ▸")
        self.steam_features_toggle_button.setCheckable(True)
        self.steam_features_toggle_button.setToolTip(
            "Show Steam feature filters. A game must have every selected "
            "feature. Games without checked feature data will not match."
        )

        self.clear_steam_features_button = QPushButton("Clear Steam Features")
        self.clear_steam_features_button.setEnabled(False)

        self.steam_features_panel = QScrollArea()
        self.steam_features_panel.setWidgetResizable(True)
        self.steam_features_panel.setFrameShape(QFrame.Shape.NoFrame)
        self.steam_features_panel.setMaximumHeight(300)

        features_content = QWidget()
        features_grid = QGridLayout(features_content)
        features_grid.setContentsMargins(12, 6, 12, 8)
        features_grid.setHorizontalSpacing(12)
        features_grid.setVerticalSpacing(8)

        groups = list(STEAM_FEATURE_GROUPS)
        grouped_ids = {
            feature_id
            for _, ids in groups
            for feature_id in ids
        }
        remaining = tuple(
            sorted(set(STEAM_FEATURE_CATEGORIES) - grouped_ids)
        )

        if remaining:
            groups.append(("Other Features", remaining))

        for group_index, (title, category_ids) in enumerate(groups):
            group_box = QGroupBox(title.replace("&", "&&"))
            group_grid = QGridLayout(group_box)

            visible_ids = sorted(
                (
                    fid for fid in category_ids
                    if fid in STEAM_FEATURE_CATEGORIES
                ),
                key=lambda fid: STEAM_FEATURE_CATEGORIES[fid].casefold(),
            )

            for index, feature_id in enumerate(visible_ids):
                checkbox = QCheckBox(
                    STEAM_FEATURE_CATEGORIES[feature_id]
                )
                checkbox.toggled.connect(
                    lambda checked, fid=feature_id:
                    self._feature_toggled(fid, checked)
                )

                group_grid.addWidget(
                    checkbox,
                    index // 2,
                    index % 2,
                )
                self._steam_feature_checkboxes[feature_id] = checkbox

            features_grid.addWidget(
                group_box,
                group_index // 2,
                group_index % 2,
            )

        features_grid.setColumnStretch(0, 1)
        features_grid.setColumnStretch(1, 1)

        self.steam_features_panel.setWidget(features_content)
        self.steam_features_panel.hide()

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

        features_row = QHBoxLayout()
        features_row.addWidget(QLabel("Steam Deck:"))
        features_row.addWidget(self.steam_deck_filter)
        features_row.addSpacing(12)
        features_row.addWidget(self.steam_features_toggle_button)
        features_row.addWidget(self.clear_steam_features_button)
        features_row.addStretch()

        layout.addLayout(features_row)
        layout.addWidget(self.steam_features_panel)

        self.install_filter.currentTextChanged.connect(self._changed)
        self.steam_deck_filter.currentTextChanged.connect(self._changed)
        self.hltb_metric_filter.currentTextChanged.connect(self._changed)
        self.hltb_min_filter.valueChanged.connect(self._min_changed)
        self.hltb_max_filter.valueChanged.connect(self._max_changed)
        self.genre_tag_filter.filters_changed.connect(self._changed)
        self.clear_filters_button.clicked.connect(self.clear_filters)
        self.steam_features_toggle_button.toggled.connect(
            self._features_expanded
        )
        self.clear_steam_features_button.clicked.connect(
            lambda *_: self._clear_steam_features()
        )
        for button in (
            self.genre_tag_filter.filter_button,
            self.steam_features_toggle_button,
        ):
            button.toggled.connect(
                lambda expanded, b=button:
                    self._highlight_expanded_button(b, expanded)
            )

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

    @staticmethod
    def _highlight_expanded_button(button, expanded):
        """Highlight a filter button only while its panel is open."""
        button.setProperty("filterChip", bool(expanded))
        style = button.style()
        style.unpolish(button)
        style.polish(button)
        button.update()


    def _changed(self, *_):
        self.changed.emit()

    def _features_expanded(self, expanded):
        self.steam_features_panel.setVisible(expanded)
        self._update_features_button()

    def _update_features_button(self):
        count = len(self._selected_steam_features)
        suffix = f" ({count})" if count else ""
        arrow = (
            "▾" if self.steam_features_toggle_button.isChecked()
            else "▸"
        )

        self.steam_features_toggle_button.setText(
            f"Steam Features{suffix} {arrow}"
        )
        self.clear_steam_features_button.setEnabled(bool(count))

    def _feature_toggled(self, feature_id, checked):
        if checked:
            self._selected_steam_features.add(feature_id)
        else:
            self._selected_steam_features.discard(feature_id)

        self._update_features_button()
        self.changed.emit()

    def _clear_steam_features(self, *, emit_change=True):
        if not self._selected_steam_features:
            return

        self._selected_steam_features.clear()

        for checkbox in self._steam_feature_checkboxes.values():
            previous = checkbox.blockSignals(True)
            checkbox.setChecked(False)
            checkbox.blockSignals(previous)

        self._update_features_button()

        if emit_change:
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
        if not matches_steam_deck_filter(game, self.steam_deck_filter.currentText()):
            return False
        if self.genre_tag_filter.has_active_filters():
            if not self.genre_tag_filter.matches_game(game):
                return False

        if self._selected_steam_features:
            if not game.steam_features_checked:
                return False

            if not self._selected_steam_features.issubset(
                game.steam_feature_ids
            ):
                return False

        return matches_hltb_range(
            game,
            self.hltb_metric_filter.currentText(),
            self.hltb_min_filter.value(), self.hltb_max_filter.value(),
        )

    def has_active_filters(self):
        return (
            self.install_filter.currentText() != "Any Install State"
            or self.steam_deck_filter.currentText() != "Any"
            or self.genre_tag_filter.has_active_filters()
            or bool(self._selected_steam_features)
            or self.hltb_min_filter.value() > 0
            or self.hltb_max_filter.value() > 0
        )

    def clear_filters(self, *_):
        controls = (
            self.install_filter, self.steam_deck_filter, self.hltb_metric_filter,
            self.hltb_min_filter, self.hltb_max_filter, self.genre_tag_filter,
        )
        previous = [(control, control.blockSignals(True)) for control in controls]
        try:
            self.install_filter.setCurrentText("Any Install State")
            self.steam_deck_filter.setCurrentText("Any")
            self.hltb_metric_filter.setCurrentText("Main Story")
            self.hltb_min_filter.setValue(0)
            self.hltb_max_filter.setValue(0)
            self.genre_tag_filter.clear_filters()
            self._clear_steam_features(emit_change=False)
        finally:
            for control, was_blocked in previous:
                control.blockSignals(was_blocked)
        self.changed.emit()
