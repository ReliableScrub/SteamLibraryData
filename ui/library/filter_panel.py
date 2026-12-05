
"""Library search, filters, filter chips, and view preferences."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)
from api.steam_api import STEAM_FEATURE_CATEGORIES
from ui.filter_chip_bar import FilterChipBar
from ui.genre_tag_filter import GenreTagFilterWidget
from ui.library.filter_specs import active_filter_specs
from ui.library.reception import RECEPTION_FILTER_OPTIONS, RECEPTION_SORT_OPTIONS
from ui.library_filtering import LibraryFilterState
from ui.deck_compatibility import STEAM_DECK_FILTER_OPTIONS
from ui.semantic_widgets import SelectAllDoubleSpinBox


class EscapeClearsLineEdit(QLineEdit):
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
            event.accept()
            return

        super().keyPressEvent(event)


class LibraryFilterPanel(QWidget):
    changed = Signal()
    metric_changed = Signal()
    size_changed = Signal()
    pick_requested = Signal()
    reset_columns_requested = Signal()
    help_requested = Signal()
    reception_order_changed = Signal()

    def __init__(self, games, display_presets, feature_groups, parent=None):
        super().__init__(parent)
        self._display_presets = display_presets
        self._selected_steam_features = set()
        self._steam_feature_checkboxes = {}

        self.search_box = EscapeClearsLineEdit()
        self.search_box.setPlaceholderText("Search games...")

        self.status_filter = self._combo([
            "All", "Backlog", "Playing", "On Hold", "Inactive", "Completed",
            "Dropped", "Not Interested",
        ])
        self.type_filter = self._combo([
            "All Types", "Backlog Eligible", "Game",
            "Bonus Content", "Test / Beta", "Software",
            "DLC", "Video", "Hardware",
        ])
        self.install_filter = self._combo(["Any Install State", "Installed", "Not Installed"])
        self.steam_deck_filter = self._combo(STEAM_DECK_FILTER_OPTIONS)
        self.steam_deck_filter.setToolTip("Filter using Steam Deck compatibility ratings saved from Steam.")

        self.hide_completed_button = QPushButton("Hide Completed")
        self.hide_completed_button.setCheckable(True)
        self.hide_completed_button.setToolTip("Hide completed games unless Status is Completed.")

        self.rating_filter = self._combo([
            "All Ratings", "Unrated", "★", "★★", "★★★", "★★★★", "★★★★★",
        ])
        self.reception_filter = self._combo(RECEPTION_FILTER_OPTIONS)
        self.reception_sort_combo = self._combo(RECEPTION_SORT_OPTIONS)
        self.hltb_metric_filter = self._combo([
            "Main Story", "Main + Extra", "Completionist", "All Styles",
        ])
        self.hltb_min_filter = self._hours_control("Min")
        self.hltb_max_filter = self._hours_control("Max")

        self.pick_button = QPushButton("Pick Something For Me")
        self.display_size_combo = self._combo(list(display_presets))
        self.display_size_combo.setCurrentText("Normal")
        self.reset_columns_button = QPushButton("Reset Columns")
        self.help_faq_button = QPushButton("Help / FAQ")
        self.clear_filters_button = QPushButton("Clear Filters")
        self.clear_filters_button.setEnabled(False)

        self.genre_tag_filter = GenreTagFilterWidget(self)
        self.genre_tag_filter.set_available_from_games(games)
        self.clear_genre_tag_button = QPushButton("Clear Genres / Tags")

        self.steam_features_toggle_button = QPushButton("Steam Features ▸")
        self.steam_features_toggle_button.setCheckable(True)
        self.clear_steam_features_button = QPushButton("Clear Steam Features")
        self.steam_features_panel = QScrollArea()
        self.steam_features_panel.setWidgetResizable(True)
        self.steam_features_panel.setFrameShape(QFrame.Shape.NoFrame)
        self.steam_features_panel.setMaximumHeight(320)

        features_content = QWidget()
        features_grid = QGridLayout(features_content)
        features_grid.setContentsMargins(12, 6, 12, 8)
        features_grid.setHorizontalSpacing(12)
        features_grid.setVerticalSpacing(8)

        groups = list(feature_groups)
        grouped_ids = {feature_id for _, ids in groups for feature_id in ids}
        remaining = tuple(sorted(set(STEAM_FEATURE_CATEGORIES) - grouped_ids))

        if remaining:
            groups.append(("Other Features", remaining))

        for group_index, (title, category_ids) in enumerate(groups):
            group_box = QGroupBox(title.replace("&", "&&"))
            grid = QGridLayout(group_box)
            grid.setSpacing(6)

            visible_ids = sorted(
                (feature_id for feature_id in category_ids if feature_id in STEAM_FEATURE_CATEGORIES),
                key=lambda feature_id: STEAM_FEATURE_CATEGORIES[feature_id].casefold(),
            )

            for index, feature_id in enumerate(visible_ids):
                checkbox = QCheckBox(STEAM_FEATURE_CATEGORIES[feature_id])
                checkbox.toggled.connect(
                    lambda checked, f=feature_id: self._feature_toggled(f, checked)
                )
                grid.addWidget(checkbox, index // 2, index % 2)
                self._steam_feature_checkboxes[feature_id] = checkbox

            features_grid.addWidget(group_box, group_index // 2, group_index % 2)

        features_grid.setColumnStretch(0, 1)
        features_grid.setColumnStretch(1, 1)
        self.steam_features_panel.setWidget(features_content)
        self.steam_features_panel.hide()

        self.advanced_toggle_button = QPushButton("More Filters ▸")
        self.advanced_toggle_button.setCheckable(True)
        self.advanced_clear_button = QPushButton("Clear More Filters")

        self.achievement_filter = self._combo([
            "Any", "Has achievements", "No achievements", "100% unlocked",
            "At least % unlocked", "Remaining at most",
        ])
        self.achievement_percent_label = QLabel("Percent:")
        self.achievement_percent_filter = self._spin(1, 100, 75, "%")
        self.achievement_remaining_label = QLabel("Remaining:")
        self.achievement_remaining_filter = self._spin(1, 9999, 5)

        self.playtime_hltb_filter = self._combo([
            "Any", "At least Main Story", "At least Main + Extra",
            "At least Completionist", "Custom % of Completionist",
        ])
        self.playtime_hltb_percent_label = QLabel("Completionist %:")
        self.playtime_hltb_percent_filter = self._spin(1, 500, 80, "%")

        self.last_played_filter = self._combo([
            "Any", "Never", "Within 30 days", "Within 90 days",
            "Within 1 year", "More than 1 year ago",
        ])
        self.data_completeness_filter = self._combo([
            "Any", "All enrichment checked", "Missing any enrichment", "Missing HLTB",
            "Missing Genre / Tags", "Missing Achievements", "Missing Steam Features",
            "Steam Features Unavailable",
        ])

        self.advanced_panel = QFrame()
        advanced_layout = QVBoxLayout(self.advanced_panel)
        advanced_layout.setContentsMargins(12, 4, 12, 8)

        achievements = QHBoxLayout()
        for widget in (
            QLabel("Achievements:"), self.achievement_filter,
            self.achievement_percent_label, self.achievement_percent_filter,
            self.achievement_remaining_label, self.achievement_remaining_filter,
        ):
            achievements.addWidget(widget)
        achievements.addStretch()

        playtime = QHBoxLayout()
        for widget in (
            QLabel("Playtime vs HLTB:"), self.playtime_hltb_filter,
            self.playtime_hltb_percent_label, self.playtime_hltb_percent_filter,
        ):
            playtime.addWidget(widget)
        playtime.addStretch()

        other = QHBoxLayout()
        for widget in (
            QLabel("Last played:"), self.last_played_filter,
            QLabel("Data completeness:"), self.data_completeness_filter,
            QLabel("Steam Deck:"), self.steam_deck_filter,
        ):
            other.addWidget(widget)
        other.addStretch()

        for row in (achievements, playtime, other):
            advanced_layout.addLayout(row)

        self.advanced_panel.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        search_row = QHBoxLayout()
        search_row.addWidget(self.search_box, 1)
        search_row.addWidget(self.pick_button)
        search_row.addSpacing(8)
        search_row.addWidget(QLabel("Display:"))
        search_row.addWidget(self.display_size_combo)
        search_row.addWidget(self.reset_columns_button)
        search_row.addWidget(self.help_faq_button)
        layout.addLayout(search_row)

        card = QFrame()
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(10, 9, 10, 9)
        card_layout.setSpacing(7)

        primary = QHBoxLayout()
        for label, control in (
            ("Status:", self.status_filter),
            ("Type:", self.type_filter),
            ("Install:", self.install_filter),
            ("Rating:", self.rating_filter),
            ("Reception:", self.reception_filter),
        ):
            primary.addWidget(QLabel(label))
            primary.addWidget(control)
        primary.addStretch()
        card_layout.addLayout(primary)

        secondary = QHBoxLayout()
        for widget in (
            QLabel("HLTB Metric:"), self.hltb_metric_filter,
            QLabel("HLTB Hours:"), self.hltb_min_filter, QLabel("to"),
            self.hltb_max_filter, QLabel("Order:"), self.reception_sort_combo,
        ):
            secondary.addWidget(widget)
        secondary.addStretch()
        card_layout.addLayout(secondary)

        filter_header = QHBoxLayout()
        genre_layout = self.genre_tag_filter.layout()
        genre_layout.removeWidget(self.genre_tag_filter.filter_button)

        for widget in (
            self.genre_tag_filter.filter_button, self.clear_genre_tag_button,
            self.steam_features_toggle_button, self.clear_steam_features_button,
            self.advanced_toggle_button, self.advanced_clear_button,
        ):
            filter_header.addWidget(widget)
        filter_header.addStretch()

        card_layout.addLayout(filter_header)
        card_layout.addWidget(self.genre_tag_filter)
        card_layout.addWidget(self.steam_features_panel)
        card_layout.addWidget(self.advanced_panel)
        layout.addWidget(card)

        self.chips = FilterChipBar(self)
        layout.addWidget(self.chips)

        summary = QFrame()
        summary.setProperty("summaryStrip", True)
        summary_layout = QHBoxLayout(summary)
        summary_layout.setContentsMargins(12, 7, 12, 7)

        self.summary_label = QLabel("")
        self.summary_label.setProperty("summaryText", True)
        summary_layout.addWidget(self.summary_label, 1)
        summary_layout.addWidget(self.hide_completed_button)
        summary_layout.addWidget(self.clear_filters_button)
        layout.addWidget(summary)

        self.no_results_frame = QFrame()
        self.no_results_frame.setProperty("noResults", True)
        no_results_row = QHBoxLayout(self.no_results_frame)
        no_results_row.setContentsMargins(12, 8, 12, 8)

        self.no_results_label = QLabel("No games match the current filters.")
        self.no_results_clear_button = QPushButton("Clear Filters")
        no_results_row.addWidget(self.no_results_label)
        no_results_row.addStretch()
        no_results_row.addWidget(self.no_results_clear_button)
        self.no_results_frame.hide()
        layout.addWidget(self.no_results_frame)

        self.search_box.textChanged.connect(self._changed)

        for control in (
            self.status_filter, self.type_filter, self.install_filter,
            self.rating_filter, self.reception_filter, self.achievement_filter,
            self.playtime_hltb_filter, self.last_played_filter,
            self.data_completeness_filter, self.steam_deck_filter,
        ):
            control.currentTextChanged.connect(self._changed)

        for control in (
            self.hltb_min_filter, self.hltb_max_filter,
            self.achievement_percent_filter, self.achievement_remaining_filter,
            self.playtime_hltb_percent_filter,
        ):
            control.valueChanged.connect(self._changed)

        self.hltb_min_filter.valueChanged.connect(self._minimum_changed)
        self.hltb_max_filter.valueChanged.connect(self._maximum_changed)
        self.hltb_metric_filter.currentTextChanged.connect(self._metric_changed)
        self.reception_sort_combo.currentTextChanged.connect(
            lambda *_: self.reception_order_changed.emit()
        )
        self.display_size_combo.currentTextChanged.connect(
            lambda *_: self.size_changed.emit()
        )
        self.hide_completed_button.toggled.connect(self._hide_completed_changed)
        self.genre_tag_filter.filters_changed.connect(self._genre_changed)
        self.clear_genre_tag_button.clicked.connect(self.genre_tag_filter.clear_filters)
        self.steam_features_toggle_button.toggled.connect(self._features_expanded)
        self.clear_steam_features_button.clicked.connect(lambda: self._set_steam_features(set()))
        self.advanced_toggle_button.toggled.connect(self._advanced_expanded)
        self.advanced_clear_button.clicked.connect(self.clear_advanced_filters)
        for button in (
            self.genre_tag_filter.filter_button,
            self.steam_features_toggle_button,
            self.advanced_toggle_button,
        ):
            button.toggled.connect(
                lambda expanded, b=button:
                    self._highlight_expanded_button(b, expanded)
            )
        self.clear_filters_button.clicked.connect(self.clear_filters)
        self.no_results_clear_button.clicked.connect(self.clear_filters)
        self.pick_button.clicked.connect(lambda *_: self.pick_requested.emit())
        self.reset_columns_button.clicked.connect(lambda *_: self.reset_columns_requested.emit())
        self.help_faq_button.clicked.connect(lambda *_: self.help_requested.emit())

        for combo in (self.achievement_filter, self.playtime_hltb_filter, self.steam_deck_filter):
            combo.currentTextChanged.connect(self._update_advanced_visibility)

        self._update_advanced_visibility()
        self._feature_button_text()
        self._genre_changed()

    @staticmethod
    def _combo(values):
        combo = QComboBox()
        combo.addItems(list(values))
        return combo

    @staticmethod
    def _spin(minimum, maximum, value, suffix=""):
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)

        if suffix:
            spin.setSuffix(suffix)

        return spin

    @staticmethod
    def _hours_control(label):
        spin = SelectAllDoubleSpinBox()
        spin.setRange(0, 10000)
        spin.setDecimals(1)
        spin.setSingleStep(0.5)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        spin.setSpecialValueText(label)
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

    def _metric_changed(self, *_):
        self.metric_changed.emit()
        self.changed.emit()

    def _hide_completed_changed(self, checked):
        self.hide_completed_button.setProperty("filterChip", bool(checked))
        style = self.hide_completed_button.style()
        style.unpolish(self.hide_completed_button)
        style.polish(self.hide_completed_button)
        self.changed.emit()

    def _genre_changed(self):
        self.clear_genre_tag_button.setEnabled(self.genre_tag_filter.has_active_filters())
        self.changed.emit()

    def _minimum_changed(self, value):
        maximum = self.hltb_max_filter.value()

        if value > 0 and maximum > 0 and value > maximum:
            self.hltb_max_filter.setValue(value)

    def _maximum_changed(self, value):
        minimum = self.hltb_min_filter.value()

        if value > 0 and minimum > 0 and value < minimum:
            self.hltb_min_filter.setValue(value)

    def _feature_toggled(self, feature_id, checked):
        if checked:
            self._selected_steam_features.add(feature_id)
        else:
            self._selected_steam_features.discard(feature_id)

        self._feature_button_text()
        self.changed.emit()

    def _set_steam_features(self, feature_ids, update=True):
        self._selected_steam_features = set(feature_ids) & set(STEAM_FEATURE_CATEGORIES)

        for feature_id, checkbox in self._steam_feature_checkboxes.items():
            old = checkbox.blockSignals(True)
            checkbox.setChecked(feature_id in self._selected_steam_features)
            checkbox.blockSignals(old)

        self._feature_button_text()

        if update:
            self.changed.emit()

    def _feature_button_text(self):
        count = len(self._selected_steam_features)
        arrow = "▾" if self.steam_features_toggle_button.isChecked() else "▸"
        suffix = f" ({count})" if count else ""
        self.steam_features_toggle_button.setText(f"Steam Features{suffix} {arrow}")
        self.clear_steam_features_button.setEnabled(bool(count))

    def _features_expanded(self, expanded):
        self.steam_features_panel.setVisible(expanded)
        self._feature_button_text()
        self.changed.emit()

    def _advanced_expanded(self, expanded):
        self.advanced_panel.setVisible(expanded)
        self.advanced_toggle_button.setText("More Filters ▾" if expanded else "More Filters ▸")
        self.changed.emit()

    def _update_advanced_visibility(self, *_):
        mode = self.achievement_filter.currentText()

        for widget in (self.achievement_percent_label, self.achievement_percent_filter):
            widget.setVisible(mode == "At least % unlocked")

        for widget in (self.achievement_remaining_label, self.achievement_remaining_filter):
            widget.setVisible(mode == "Remaining at most")

        custom = self.playtime_hltb_filter.currentText() == "Custom % of Completionist"
        self.playtime_hltb_percent_label.setVisible(custom)
        self.playtime_hltb_percent_filter.setVisible(custom)

        active = any(c.currentText() != "Any" for c in (
            self.achievement_filter, self.playtime_hltb_filter,
            self.last_played_filter, self.data_completeness_filter,
            self.steam_deck_filter,
        ))
        self.advanced_clear_button.setEnabled(active)

    def clear_advanced_filters(self):
        combos = (
            self.achievement_filter, self.playtime_hltb_filter,
            self.last_played_filter, self.data_completeness_filter,
            self.steam_deck_filter,
        )

        for combo in combos:
            old = combo.blockSignals(True)
            combo.setCurrentText("Any")
            combo.blockSignals(old)

        self.achievement_percent_filter.setValue(75)
        self.achievement_remaining_filter.setValue(5)
        self.playtime_hltb_percent_filter.setValue(80)
        self._update_advanced_visibility()
        self.changed.emit()

    def clear_filters(self):
        controls = (
            self.search_box, self.status_filter, self.type_filter, self.install_filter,
            self.hide_completed_button, self.rating_filter, self.reception_filter,
            self.hltb_metric_filter, self.hltb_min_filter, self.hltb_max_filter,
            self.genre_tag_filter, self.achievement_filter, self.achievement_percent_filter,
            self.achievement_remaining_filter, self.playtime_hltb_filter,
            self.playtime_hltb_percent_filter, self.last_played_filter,
            self.data_completeness_filter, self.steam_deck_filter,
        )

        for control in controls:
            control.blockSignals(True)

        try:
            self.search_box.clear()

            for combo in (
                self.status_filter, self.type_filter, self.install_filter,
                self.rating_filter, self.reception_filter, self.achievement_filter,
                self.playtime_hltb_filter, self.last_played_filter,
                self.data_completeness_filter, self.hltb_metric_filter,
                self.steam_deck_filter,
            ):
                combo.setCurrentIndex(0)

            self.hide_completed_button.setChecked(False)
            self.hltb_min_filter.setValue(0)
            self.hltb_max_filter.setValue(0)
            self.achievement_percent_filter.setValue(75)
            self.achievement_remaining_filter.setValue(5)
            self.playtime_hltb_percent_filter.setValue(80)
            self.genre_tag_filter.clear_filters()
            self._set_steam_features(set(), update=False)
        finally:
            for control in controls:
                control.blockSignals(False)

        self._update_advanced_visibility()
        self.hide_completed_button.setProperty("filterChip", False)
        self.clear_genre_tag_button.setEnabled(False)
        self.changed.emit()

    def _clear_hltb_range(self):
        self.hltb_min_filter.setValue(0)
        self.hltb_max_filter.setValue(0)

    @staticmethod
    def _clear_advanced_mode(combo):
        combo.setCurrentText("Any")

    def state(self):
        return LibraryFilterState(
            search=self.search_box.text().strip().lower(),
            status=self.status_filter.currentText(),
            hide_completed=self.hide_completed_button.isChecked(),
            steam_type=self.type_filter.currentText(),
            install_state=self.install_filter.currentText(),
            hltb_metric=self.hltb_metric_filter.currentText(),
            hltb_min=self.hltb_min_filter.value(),
            hltb_max=self.hltb_max_filter.value(),
            genre_active=self.genre_tag_filter.has_active_filters(),
            rating=self.rating_filter.currentText(),
            achievement_mode=self.achievement_filter.currentText(),
            achievement_percent=self.achievement_percent_filter.value(),
            achievement_remaining=self.achievement_remaining_filter.value(),
            playtime_hltb_mode=self.playtime_hltb_filter.currentText(),
            playtime_hltb_percent=self.playtime_hltb_percent_filter.value(),
            last_played_mode=self.last_played_filter.currentText(),
            completeness_mode=self.data_completeness_filter.currentText(),
            steam_features=frozenset(self._selected_steam_features),
        )

    def set_games(self, games):
        self.genre_tag_filter.set_available_from_games(games)

    def hltb_metric(self):
        return self.hltb_metric_filter.currentText()

    def reception_mode(self):
        return self.reception_filter.currentText()

    def reception_order(self):
        return self.reception_sort_combo.currentText()

    def reset_reception_order(self):
        old = self.reception_sort_combo.blockSignals(True)
        self.reception_sort_combo.setCurrentIndex(0)
        self.reception_sort_combo.blockSignals(old)

    def display_size(self):
        return self.display_size_combo.currentText()

    def focus_search(self):
        self.search_box.setFocus()
        self.search_box.selectAll()

    def update_summary(self, games, filtered, classifier, selected_count):
        specs = active_filter_specs(self)
        self.chips.set_filters(specs)
        self.clear_filters_button.setEnabled(bool(specs))

        total = len(games)
        backlog = sum(
            1 for g in games
            if g.effective_status() == "Backlog" and classifier.is_backlog_eligible(g)
        )
        completed = sum(1 for g in games if g.effective_status() == "Completed")
        installed = sum(1 for g in games if g.installed is True)
        known_install = any(g.installed is not None for g in games)
        shown = len(filtered)

        label = f"Showing {shown:,} of {total:,} games" if shown != total else f"{total:,} games"
        label += f"  •  {backlog:,} backlog  •  {completed:,} completed"

        if known_install:
            label += f"  •  {installed:,} installed"
        if selected_count > 1:
            label += f"  •  {selected_count} selected"

        self.summary_label.setText(label)
        self.no_results_frame.setVisible(not filtered)

        if not games:
            self.no_results_label.setText(
                "The library is empty. Use Maintenance > Refresh Steam Library to import your Steam games."
            )
            self.no_results_clear_button.hide()
        elif not filtered:
            message = (
                "No games match the current filters."
                if specs else "No games are available in the current library."
            )
            self.no_results_label.setText(message)
            self.no_results_clear_button.setVisible(bool(specs))
        else:
            self.no_results_clear_button.hide()

    def restore(self, settings):
        size = settings.get("display_size", "Normal")
        self.display_size_combo.setCurrentText(size if size in self._display_presets else "Normal")
        search = settings.get("search")
        self.search_box.setText(search if isinstance(search, str) else "")

        for combo, key in (
            (self.status_filter, "status"),
            (self.type_filter, "type"),
            (self.install_filter, "install_state"),
            (self.rating_filter, "rating"),
            (self.reception_filter, "reception_filter"),
            (self.reception_sort_combo, "reception_order"),
            (self.hltb_metric_filter, "hltb_metric"),
        ):
            value = settings.get(key)
            if isinstance(value, str) and combo.findText(value) >= 0:
                combo.setCurrentText(value)

        self.hide_completed_button.setChecked(settings.get("hide_completed") is True)
        self.genre_tag_filter.set_selected_filters(
            settings.get("game_genres", ()),
            settings.get("software_genres", ()),
            settings.get("tags", ()),
        )

        for spin, key in (
            (self.hltb_min_filter, "hltb_min"),
            (self.hltb_max_filter, "hltb_max"),
        ):
            value = settings.get(key)
            if isinstance(value, (int, float)):
                spin.setValue(value)

        advanced = settings.get("advanced_filters")
        if not isinstance(advanced, dict):
            advanced = {}

        for combo, key in (
            (self.achievement_filter, "achievement_mode"),
            (self.playtime_hltb_filter, "playtime_hltb_mode"),
            (self.last_played_filter, "last_played_mode"),
            (self.data_completeness_filter, "data_completeness_mode"),
            (self.steam_deck_filter, "steam_deck_mode"),
        ):
            value = advanced.get(key)
            if isinstance(value, str) and combo.findText(value) >= 0:
                combo.setCurrentText(value)

        for spin, key in (
            (self.achievement_percent_filter, "achievement_percent"),
            (self.achievement_remaining_filter, "achievement_remaining"),
            (self.playtime_hltb_percent_filter, "playtime_hltb_percent"),
        ):
            value = advanced.get(key)
            if type(value) is int:
                spin.setValue(value)

        ids = advanced.get("steam_features", ())
        if isinstance(ids, (list, tuple)):
            self._set_steam_features({i for i in ids if type(i) is int}, update=False)

        self.advanced_toggle_button.setChecked(advanced.get("expanded") is True)
        self.steam_features_toggle_button.setChecked(settings.get("steam_features_expanded") is True)
        self._advanced_expanded(self.advanced_toggle_button.isChecked())
        self._features_expanded(self.steam_features_toggle_button.isChecked())
        self._hide_completed_changed(self.hide_completed_button.isChecked())
        self._update_advanced_visibility()

    def view_settings(self):
        return {
            "display_size": self.display_size(),
            "search": self.search_box.text(),
            "status": self.status_filter.currentText(),
            "type": self.type_filter.currentText(),
            "install_state": self.install_filter.currentText(),
            "hide_completed": self.hide_completed_button.isChecked(),
            "rating": self.rating_filter.currentText(),
            "reception_filter": self.reception_mode(),
            "reception_order": self.reception_order(),
            "hltb_metric": self.hltb_metric(),
            "hltb_min": self.hltb_min_filter.value(),
            "hltb_max": self.hltb_max_filter.value(),
            "steam_features_expanded": self.steam_features_toggle_button.isChecked(),
            "game_genres": list(self.genre_tag_filter.selected_game_genres()),
            "software_genres": list(self.genre_tag_filter.selected_software_genres()),
            "tags": list(self.genre_tag_filter.selected_tags()),
            "advanced_filters": {
                "expanded": self.advanced_toggle_button.isChecked(),
                "achievement_mode": self.achievement_filter.currentText(),
                "achievement_percent": self.achievement_percent_filter.value(),
                "achievement_remaining": self.achievement_remaining_filter.value(),
                "playtime_hltb_mode": self.playtime_hltb_filter.currentText(),
                "playtime_hltb_percent": self.playtime_hltb_percent_filter.value(),
                "last_played_mode": self.last_played_filter.currentText(),
                "data_completeness_mode": self.data_completeness_filter.currentText(),
                "steam_deck_mode": self.steam_deck_filter.currentText(),
                "steam_features": sorted(self._selected_steam_features),
            },
        }
