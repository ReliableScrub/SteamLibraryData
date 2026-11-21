import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

GENRE_CANONICAL_NAMES = {
    "free to play": "Free To Play",
}


def canonical_genre_name(name):
    if not isinstance(name, str):
        return ""

    cleaned = " ".join(name.split())

    if not cleaned:
        return ""

    return GENRE_CANONICAL_NAMES.get(
        cleaned.casefold(),
        cleaned,
    )


def canonical_feature_key(name):
    if not isinstance(name, str):
        return ""

    return " ".join(name.split()).casefold()


class _CheckListItemDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 26))
        return size


class _SearchableCheckList(QWidget):
    selection_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self._available = []
        self._selected = set()
        self._syncing = False
        self._last_check_change_text = None
        self._last_check_change_at = 0.0

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search...")

        self.list_widget = QListWidget()
        self.list_widget.setUniformItemSizes(False)
        self.list_widget.setItemDelegate(_CheckListItemDelegate(self.list_widget))
        self.list_widget.itemChanged.connect(self._item_changed)
        self.list_widget.itemDoubleClicked.connect(self._item_double_clicked)
        self.search_box.textChanged.connect(self._apply_search)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.search_box)
        layout.addWidget(self.list_widget)

    def selected(self):
        return set(self._selected)

    def set_selected(self, values):
        self._selected = set(values) & set(self._available)
        self._rebuild()

    def set_available(self, values):
        previous = set(self._selected)
        self._available = sorted(set(values), key=str.casefold)
        self._selected = previous & set(self._available)
        self._rebuild()

    def clear_selection(self):
        if not self._selected:
            return

        self._selected.clear()
        self._rebuild()
        self.selection_changed.emit()

    def _rebuild(self):
        search_text = self.search_box.text().strip().casefold()
        self._syncing = True

        try:
            self.list_widget.clear()

            for value in self._available:
                if search_text and search_text not in value.casefold():
                    continue

                item = QListWidgetItem(value)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked
                    if value in self._selected
                    else Qt.CheckState.Unchecked
                )
                self.list_widget.addItem(item)

            self.list_widget.doItemsLayout()

        finally:
            self._syncing = False

    def _apply_search(self, _text):
        self._rebuild()

    def _item_changed(self, item):
        if self._syncing:
            return

        if item.checkState() == Qt.CheckState.Checked:
            self._selected.add(item.text())
        else:
            self._selected.discard(item.text())

        self._last_check_change_text = item.text()
        self._last_check_change_at = time.monotonic()
        self.selection_changed.emit()

    def _item_double_clicked(self, item):
        recently_changed = (
            self._last_check_change_text == item.text()
            and time.monotonic() - self._last_check_change_at < 0.35
        )

        if recently_changed:
            return

        checked = item.checkState() == Qt.CheckState.Checked
        item.setCheckState(
            Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
        )


class GenreTagFilterWidget(QWidget):
    filters_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self._available_game_genres = []
        self._available_software_genres = []
        self._available_tags = []

        self._selected_game_genres = set()
        self._selected_software_genres = set()
        self._selected_tags = set()

        self._software_exclusive_genre_keys = set()
        self._software_exclusive_tag_keys = set()

        self.filter_button = QPushButton()
        self.filter_button.setCheckable(True)
        self.filter_button.setToolTip(
            "Show or hide the full Genres / Tags filter panel."
        )
        self.filter_button.toggled.connect(self._expanded_changed)

        self.game_genres_list = _SearchableCheckList(self)
        self.software_genres_list = _SearchableCheckList(self)
        self.tags_list = _SearchableCheckList(self)

        self.game_genres_list.selection_changed.connect(self._sync_from_controls)
        self.software_genres_list.selection_changed.connect(self._sync_from_controls)
        self.tags_list.selection_changed.connect(self._sync_from_controls)

        self.filter_panel = QFrame(self)
        self.filter_panel.setFrameShape(QFrame.Shape.StyledPanel)
        self.filter_panel.setMaximumHeight(300)

        panel_layout = QHBoxLayout(self.filter_panel)
        panel_layout.setContentsMargins(8, 8, 8, 8)
        panel_layout.setSpacing(10)

        panel_layout.addWidget(
            self._create_filter_column("Game Genres", self.game_genres_list),
            1,
        )
        panel_layout.addWidget(
            self._create_filter_column(
                "Software Genres",
                self.software_genres_list,
            ),
            1,
        )
        panel_layout.addWidget(
            self._create_filter_column("Tags", self.tags_list),
            2,
        )

        self.filter_panel.setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.filter_button)
        layout.addWidget(self.filter_panel)

        self._update_button_text()

    @staticmethod
    def _create_filter_column(title, checklist):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        heading = QLabel(title)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)

        layout.addWidget(heading)
        layout.addWidget(checklist, 1)
        return container

    def selected_game_genres(self):
        return tuple(sorted(self._selected_game_genres, key=str.casefold))

    def selected_software_genres(self):
        return tuple(sorted(self._selected_software_genres, key=str.casefold))

    def selected_genres(self):
        return tuple(
            sorted(
                self._selected_game_genres | self._selected_software_genres,
                key=str.casefold,
            )
        )

    def selected_tags(self):
        return tuple(sorted(self._selected_tags, key=str.casefold))

    def has_active_filters(self):
        return bool(
            self._selected_game_genres
            or self._selected_software_genres
            or self._selected_tags
        )

    def clear_filters(self):
        if not self.has_active_filters():
            return

        self._selected_game_genres.clear()
        self._selected_software_genres.clear()
        self._selected_tags.clear()
        self._sync_control_selection()
        self._update_button_text()
        self.filters_changed.emit()

    @staticmethod
    def _safe_saved_values(values):
        if not isinstance(values, (list, tuple, set, frozenset)):
            return set()

        return {value for value in values if isinstance(value, str)}

    def set_selected_filters(self, game_genres=(), software_genres=(), tags=()):
        game_genres = self._safe_saved_values(game_genres)
        software_genres = self._safe_saved_values(software_genres)
        tags = self._safe_saved_values(tags)

        self._selected_game_genres = game_genres & set(self._available_game_genres)
        self._selected_software_genres = software_genres & set(
            self._available_software_genres
        )
        self._selected_tags = tags & set(self._available_tags)
        self._sync_control_selection()
        self._update_button_text()

    def remove_filter(self, category, value):
        targets = {
            "game_genre": self._selected_game_genres,
            "software_genre": self._selected_software_genres,
            "tag": self._selected_tags,
        }
        target = targets.get(category)

        if target is None or value not in target:
            return

        target.remove(value)
        self._sync_control_selection()
        self._update_button_text()
        self.filters_changed.emit()

    def set_available_from_games(self, games):
        games = list(games)

        official_game_genres = {}
        official_software_genres = {}
        official_game_tags = {}
        official_software_tags = {}

        for game in games:
            raw_type = getattr(game, "steam_type", "unknown") or "unknown"

            if raw_type not in {"game", "software"}:
                continue

            genre_target = (
                official_game_genres if raw_type == "game" else official_software_genres
            )
            tag_target = (
                official_game_tags if raw_type == "game" else official_software_tags
            )

            for genre in getattr(game, "genres", []) or []:
                display = canonical_genre_name(genre)

                if display:
                    genre_target.setdefault(
                        canonical_feature_key(display),
                        display,
                    )

            for tag in getattr(game, "tags", {}) or {}:
                display = " ".join(tag.split())

                if display:
                    tag_target.setdefault(
                        canonical_feature_key(display),
                        display,
                    )

        game_genre_keys = set(official_game_genres)
        software_genre_keys = set(official_software_genres)
        game_tag_keys = set(official_game_tags)
        software_tag_keys = set(official_software_tags)

        self._software_exclusive_genre_keys = software_genre_keys - game_genre_keys
        self._software_exclusive_tag_keys = software_tag_keys - game_tag_keys

        game_genres = dict(official_game_genres)
        software_genres = {
            key: official_software_genres[key]
            for key in self._software_exclusive_genre_keys
        }
        all_tags = {
            **official_game_tags,
            **official_software_tags,
        }

        for game in games:
            inferred_type = self.inferred_steam_type(game)

            if inferred_type == "game":
                for genre in getattr(game, "genres", []) or []:
                    display = canonical_genre_name(genre)

                    if display:
                        game_genres.setdefault(
                            canonical_feature_key(display),
                            display,
                        )

            elif inferred_type == "software":
                for genre in getattr(game, "genres", []) or []:
                    display = canonical_genre_name(genre)
                    key = canonical_feature_key(display)

                    if key in self._software_exclusive_genre_keys:
                        software_genres.setdefault(key, display)

            for tag in getattr(game, "tags", {}) or {}:
                display = " ".join(tag.split())

                if display:
                    all_tags.setdefault(
                        canonical_feature_key(display),
                        display,
                    )

        self.set_available_options(
            game_genres.values(),
            software_genres.values(),
            all_tags.values(),
        )

    def set_available_options(self, game_genres, software_genres, tags):
        game_genres = {
            canonical_genre_name(value)
            for value in game_genres
            if canonical_genre_name(value)
        }
        software_genres = {
            canonical_genre_name(value)
            for value in software_genres
            if canonical_genre_name(value)
        }
        tags = {
            " ".join(value.split())
            for value in tags
            if isinstance(value, str) and value.strip()
        }

        self._selected_game_genres &= game_genres
        self._selected_software_genres &= software_genres
        self._selected_tags &= tags

        self._available_game_genres = sorted(game_genres, key=str.casefold)
        self._available_software_genres = sorted(
            software_genres,
            key=str.casefold,
        )
        self._available_tags = sorted(tags, key=str.casefold)

        self.game_genres_list.set_available(self._available_game_genres)
        self.software_genres_list.set_available(self._available_software_genres)
        self.tags_list.set_available(self._available_tags)
        self._sync_control_selection()
        self._update_button_text()

    def inferred_steam_type(self, game):
        is_test_build = getattr(game, "is_test_build", None)

        if callable(is_test_build) and is_test_build():
            return "test"

        raw_type = getattr(game, "steam_type", "unknown") or "unknown"

        if raw_type != "unknown":
            return raw_type

        if not getattr(game, "metadata_checked", False):
            return "unknown"

        genre_keys = {
            canonical_feature_key(canonical_genre_name(genre))
            for genre in getattr(game, "genres", []) or []
            if canonical_genre_name(genre)
        }
        tag_keys = {
            canonical_feature_key(tag)
            for tag in getattr(game, "tags", {}) or {}
            if canonical_feature_key(tag)
        }

        if (
            genre_keys & self._software_exclusive_genre_keys
            or tag_keys & self._software_exclusive_tag_keys
        ):
            return "software"

        return "game"

    def display_steam_type(self, game):
        raw_type = getattr(game, "steam_type", "unknown") or "unknown"
        inferred = self.inferred_steam_type(game)

        if inferred == "test":
            if raw_type == "unknown":
                return "Unknown (Test / Beta)"

            return "Test / Beta"

        if raw_type == "unknown":
            if inferred == "game":
                return "Unknown (Game)"

            if inferred == "software":
                return "Unknown (Software)"

            return "Unknown"

        names = {
            "game": "Game",
            "software": "Software",
            "dlc": "DLC",
            "video": "Video",
            "hardware": "Hardware",
        }

        return names.get(raw_type, raw_type.replace("_", " ").title())

    def matches_type_filter(self, game, selected_type):
        if selected_type == "All Types":
            return True

        raw_type = getattr(game, "steam_type", "unknown") or "unknown"
        inferred_type = self.inferred_steam_type(game)

        if selected_type == "Game":
            return inferred_type == "game"

        if selected_type == "Test / Beta":
            return raw_type != "unknown" and inferred_type == "test"

        if selected_type == "Unknown (Test / Beta)":
            return raw_type == "unknown" and inferred_type == "test"

        if selected_type == "Unknown (Game)":
            return raw_type == "unknown" and inferred_type == "game"

        if selected_type == "Software":
            return inferred_type == "software"

        if selected_type == "Unknown (Software)":
            return raw_type == "unknown" and inferred_type == "software"

        if selected_type == "Unknown":
            return raw_type == "unknown" and inferred_type == "unknown"

        type_values = {
            "DLC": "dlc",
            "Video": "video",
            "Hardware": "hardware",
        }

        wanted_type = type_values.get(selected_type)

        if wanted_type is None:
            return False

        return raw_type == wanted_type

    def is_backlog_eligible(self, game):
        return self.inferred_steam_type(game) not in {
            "test",
            "software",
            "dlc",
            "video",
            "hardware",
        }

    def matches_game(self, game):
        return self.matches(
            getattr(game, "genres", []) or [],
            getattr(game, "tags", {}) or {},
            self.inferred_steam_type(game),
        )

    def matches(self, genres, tags, steam_type):
        genre_keys = {
            canonical_feature_key(canonical_genre_name(genre))
            for genre in genres
            if canonical_genre_name(genre)
        }
        tag_keys = {
            canonical_feature_key(tag) for tag in tags if canonical_feature_key(tag)
        }

        selected_game_genre_keys = {
            canonical_feature_key(canonical_genre_name(genre))
            for genre in self._selected_game_genres
        }
        selected_software_genre_keys = {
            canonical_feature_key(canonical_genre_name(genre))
            for genre in self._selected_software_genres
        }
        selected_tag_keys = {canonical_feature_key(tag) for tag in self._selected_tags}

        if selected_game_genre_keys:
            if steam_type != "game":
                return False

            if not selected_game_genre_keys.issubset(genre_keys):
                return False

        if selected_software_genre_keys:
            if steam_type != "software":
                return False

            if not selected_software_genre_keys.issubset(genre_keys):
                return False

        return not (selected_tag_keys and not selected_tag_keys.issubset(tag_keys))

    def _expanded_changed(self, expanded):
        self.filter_panel.setVisible(expanded)
        self._update_button_text()

    def _sync_from_controls(self):
        self._selected_game_genres = self.game_genres_list.selected()
        self._selected_software_genres = self.software_genres_list.selected()
        self._selected_tags = self.tags_list.selected()
        self._update_button_text()
        self.filters_changed.emit()

    def _sync_control_selection(self):
        self.game_genres_list.set_selected(self._selected_game_genres)
        self.software_genres_list.set_selected(self._selected_software_genres)
        self.tags_list.set_selected(self._selected_tags)

    def _update_button_text(self):
        selected_count = (
            len(self._selected_game_genres)
            + len(self._selected_software_genres)
            + len(self._selected_tags)
        )
        arrow = "▾" if self.filter_button.isChecked() else "▸"

        if selected_count:
            self.filter_button.setText(f"Genres / Tags ({selected_count}) {arrow}")
        else:
            self.filter_button.setText(f"Genres / Tags {arrow}")
