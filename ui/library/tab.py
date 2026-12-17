
import random
import time

from PySide6.QtCore import QItemSelectionModel, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QInputDialog, QMenu, QMessageBox,
    QSplitter, QVBoxLayout, QWidget,
)

from game_classification import GameClassifier
from game_updates import (
    accept_hltb_candidate,
    allow_automatic_hltb_matching,
    protect_existing_hltb_match,
)
from storage.database import (
    clear_game_rating, get_game_rating, load_game_ratings,
    save_manual_status, set_game_rating,
)
from storage.settings import get_library_view_settings, set_library_view_settings
from ui.library_filtering import filter_library_games
from ui.deck_compatibility import matches_steam_deck_filter
from ui.library.constants import (
    DEFAULT_LIBRARY_COLUMN_WIDTHS,
    DEFAULT_LIBRARY_DISPLAY_SIZE,
    LIBRARY_DISPLAY_PRESETS,
    STEAM_FEATURE_GROUPS,
)
from ui.library.details_panel import LibraryDetailsPanel
from ui.library.filter_panel import LibraryFilterPanel
from ui.library.hltb_dialogs import review_single_hltb_game
from ui.library.reception import matches_reception, sort_games_by_reception
from ui.library.refresh_controller import (
    ManualHltbLookupWorker, SelectedGameRefreshController,
)
from ui.library.sorting import sort_library_games
from ui.library.table import LibraryGameTable

class LibraryTab(QWidget):
    data_changed = Signal()
    help_faq_requested = Signal()
    operation_busy_changed = Signal(bool)

    def __init__(self, games, parent=None):
        super().__init__(parent)

        self.games = games
        self.filtered_games = games
        self.game_classifier = GameClassifier(games)
        self.selected_game = None
        self.header_sort_column = None
        self.header_sort_order = Qt.SortOrder.AscendingOrder

        self._selected_refresh_controller = SelectedGameRefreshController(self)
        self._selected_refresh_busy = False
        self._global_update_busy = False
        self._manual_hltb_busy = False
        self._manual_hltb_worker = None
        self._external_operation_busy = False

        self.filters = LibraryFilterPanel(
            games, LIBRARY_DISPLAY_PRESETS, STEAM_FEATURE_GROUPS, self
        )

        self._create_table()

        self.details = LibraryDetailsPanel(self)
        self.details.set_games(games)

        self._create_layout()
        self._restore_library_view()
        self._connect_signals()
        self.apply_filters()

        QTimer.singleShot(0, self._apply_library_display_size)

    def _create_table(self):
        self.table = LibraryGameTable(
            self.filtered_games,
            steam_type_resolver=self._display_steam_type,
            default_widths=DEFAULT_LIBRARY_COLUMN_WIDTHS,
            parent=self,
        )

        self.game_table_model = self.table.game_table_model
        self.table.sort_column_requested.connect(self.sort_by_column)
        self.table.columns.changed.connect(self._save_library_view)

    def _create_layout(self):
        layout = QVBoxLayout(self)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.table)
        self.splitter.addWidget(self.details)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([650, 450])

        layout.addWidget(self.filters)
        layout.addWidget(self.splitter, 1)


    def _connect_signals(self):
        self.filters.changed.connect(self._library_filter_changed)
        self.filters.metric_changed.connect(self._hltb_metric_changed)
        self.filters.size_changed.connect(self._library_display_size_changed)
        self.filters.reception_order_changed.connect(self._reception_sort_changed)
        self.filters.pick_requested.connect(self.pick_random_game)
        self.filters.reset_columns_requested.connect(self.table.columns.reset)
        self.filters.help_requested.connect(self.help_faq_requested.emit)

        self.details.status_changed.connect(self.change_manual_status)
        self.details.rating_changed.connect(self.change_game_rating)
        self.details.refresh_requested.connect(self._refresh_selected_game)
        self.details.action_requested.connect(self._details_action_requested)

        self.table.selectionModel().selectionChanged.connect(
            self._table_selection_changed
        )
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        self.splitter.splitterMoved.connect(self._splitter_moved)

        self._selected_refresh_controller.busy_changed.connect(
            self._selected_refresh_busy_changed
        )
        self._selected_refresh_controller.succeeded.connect(
            self._selected_refresh_succeeded
        )
        self._selected_refresh_controller.failed.connect(
            self._selected_refresh_failed
        )

        main_window = self.window()
        update_controller = getattr(main_window, "update_controller", None)

        if update_controller is not None:
            update_controller.busy_changed.connect(self._global_update_busy_changed)
            update_controller.progress_changed.connect(self._update_progress_changed)

        self.find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.find_shortcut.activated.connect(self.filters.focus_search)
        self._update_selected_refresh_enabled()


    def set_games(self, games):
        self.games = games
        self.game_classifier = GameClassifier(games)

        self.filters.set_games(games)
        self.details.set_games(games)

        self.refresh_data()

    def refresh_data(self):
        scroll_state = self._capture_table_scroll_state()
        self.game_classifier = GameClassifier(self.games)

        selected_app_id = (
            self.selected_game.app_id if self.selected_game is not None else None
        )

        try:
            self.filters.set_games(self.games)
            self.apply_filters()

            if selected_app_id is None:
                return

            for row, game in enumerate(self.filtered_games):
                if game.app_id == selected_app_id:
                    self.table.selectRow(row)
                    self.details.set_deck_compatibility(game)
                    return

            self.clear_game_details()
        finally:
            self._restore_table_scroll_state(scroll_state)

    def _capture_table_scroll_state(self):
        return (
            self.table.horizontalScrollBar().value(),
            self.table.verticalScrollBar().value(),
        )

    def _restore_table_scroll_state(self, state):
        horizontal_value, vertical_value = state

        def restore():
            horizontal_scroll = self.table.horizontalScrollBar()
            vertical_scroll = self.table.verticalScrollBar()

            horizontal_scroll.setValue(
                min(horizontal_value, horizontal_scroll.maximum())
            )
            vertical_scroll.setValue(min(vertical_value, vertical_scroll.maximum()))

        # A model reset can update scrollbar ranges on the next Qt event-loop
        # turn. Restore immediately and once more after that geometry settles.
        restore()
        QTimer.singleShot(0, restore)

    def _selected_games(self):
        selection_model = self.table.selectionModel()

        if selection_model is None:
            return []

        rows = sorted(
            {index.row() for index in selection_model.selectedRows() if index.isValid()}
        )

        games = []

        for row in rows:
            game = self.game_table_model.game_at(row)

            if game is not None:
                games.append(game)

        return games

    def _table_selection_changed(self, *_):
        if not self._selected_games():
            self.clear_game_details()
        else:
            self.show_selected_game()

        self._update_filter_summary()

    def _display_steam_type(self, game):
        return self.game_classifier.display_steam_type(game)

    def set_external_operation_busy(self, busy):
        """Block selected-game operations during rebuilds and database tasks."""
        self._external_operation_busy = bool(busy)
        self._update_selected_refresh_enabled()

    def _selected_batch_games(self, source, games):
        games = list(games)

        if source in {"hltb", "achievements"}:
            games = [
                game for game in games if self.game_classifier.is_backlog_eligible(game)
            ]

        return games

    def _selected_batch_unavailable_reason(self, source, games):
        if self._external_operation_busy:
            return "Finish the current recommendation build or database operation first."

        if self._global_update_busy:
            return "Finish or cancel the current Maintenance update first."

        if self._selected_refresh_busy:
            return "Another selected-game refresh is already running."

        if self._manual_hltb_busy:
            return "Finish the manual HLTB lookup first."

        eligible_games = self._selected_batch_games(source, games)

        if not eligible_games:
            return "None of the selected entries are eligible for this refresh."

        if source == "hltb" and any(game.hltb_match_locked for game in eligible_games):
            return (
                "One or more selected games have protected HLTB matches. "
                "Use Set HLTB Match to change them, or allow automatic "
                "matching first."
            )

        if source == "achievements":
            main_window = self._main_window()
            steam_id = getattr(main_window, "steam_id", None)
            steam_api_key = getattr(main_window, "steam_api_key", None)

            if not steam_id:
                return "A SteamID64 is required to refresh achievements."

            if not steam_api_key:
                return "A Steam Web API key is required to refresh achievements."

        return None

    def _refresh_selected_games(self, source, games):
        games = self._selected_batch_games(source, games)
        reason = self._selected_batch_unavailable_reason(source, games)

        if reason is not None:
            QMessageBox.information(
                self,
                "Refresh Unavailable",
                reason,
            )
            return

        main_window = self._main_window()
        update_controller = getattr(
            main_window,
            "update_controller",
            None,
        )

        if update_controller is None:
            QMessageBox.warning(
                self,
                "Refresh Unavailable",
                "The update controller is not available.",
            )
            return

        steam_id = getattr(
            main_window,
            "steam_id",
            None,
        )

        source_labels = {
            "hltb": "HLTB",
            "metadata": "Genre / Tags",
            "achievements": "Achievements",
        }

        count = len(games)

        result = update_controller.start_selected_refresh(
            source,
            games,
            steam_id=steam_id,
        )

        if result == "started":
            self.details.set_refresh_status(
                f"Refreshing {source_labels[source]} for {count} selected "
                f"{'game' if count == 1 else 'games'}...",
                "accent",
            )
            return

        messages = {
            "busy": "Another update is already running.",
            "nothing": "None of the selected entries are eligible for this refresh.",
            "steam_id_required": "A SteamID64 is required to refresh achievements.",
            "unknown_source": "That refresh source is not supported.",
            "protected": "One or more selected HLTB matches are manually protected.",
        }

        QMessageBox.information(
            self,
            "Refresh Unavailable",
            messages.get(result, f"Could not start the refresh ({result})."),
        )

    @staticmethod
    def _launch_game_in_steam(game):
        QDesktopServices.openUrl(QUrl(f"steam://run/{game.app_id}"))

    @staticmethod
    def _open_game_steam_page(game):
        QDesktopServices.openUrl(
            QUrl(f"https://store.steampowered.com/app/{game.app_id}/")
        )

    @staticmethod
    def _copy_text(text):
        clipboard = QApplication.clipboard()

        if clipboard is not None:
            clipboard.setText(str(text))

    @staticmethod
    def _open_game_hltb_page(game):
        web_link = getattr(game, "hltb_web_link", None)

        if web_link:
            QDesktopServices.openUrl(QUrl(web_link))

    def _restore_visible_selection(self, app_ids, preferred_app_id=None):
        app_ids = set(app_ids)
        selection_model = self.table.selectionModel()

        if selection_model is None:
            return

        selection_model.clearSelection()
        current_index = None

        for row, game in enumerate(self.filtered_games):
            if game.app_id not in app_ids:
                continue

            index = self.game_table_model.index(row, 0)
            selection_model.select(
                index,
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )

            if current_index is None or game.app_id == preferred_app_id:
                current_index = index

        if current_index is None:
            self.clear_game_details()
            self._update_filter_summary()
            return

        selection_model.setCurrentIndex(
            current_index,
            QItemSelectionModel.SelectionFlag.NoUpdate,
        )
        self.table.scrollTo(
            current_index,
            QAbstractItemView.ScrollHint.EnsureVisible,
        )
        self.show_selected_game()
        self._update_filter_summary()

    def _set_manual_status_for_games(self, games, selected_status):
        games = list(games)

        if not games:
            return

        selected_ids = [game.app_id for game in games]
        preferred_app_id = (
            self.selected_game.app_id
            if self.selected_game is not None
            else selected_ids[0]
        )

        for game in games:
            game.manual_status = (
                None if selected_status == "Automatic" else selected_status
            )
            save_manual_status(game)

        self.apply_filters()
        self._restore_visible_selection(selected_ids, preferred_app_id)
        self.data_changed.emit()

    def _set_rating_for_games(self, games, rating):
        games = list(games)

        if not games:
            return

        selected_ids = [game.app_id for game in games]
        preferred_app_id = (
            self.selected_game.app_id
            if self.selected_game is not None
            else selected_ids[0]
        )

        for game in games:
            if rating is None:
                clear_game_rating(game.app_id)
            else:
                set_game_rating(game.app_id, rating)

        self.refresh_ratings()
        self.apply_filters()
        self._restore_visible_selection(selected_ids, preferred_app_id)
        self.data_changed.emit()

    def _show_table_context_menu(self, position):
        index = self.table.indexAt(position)

        if not index.isValid():
            return

        selected_rows = {
            selected_index.row()
            for selected_index in self.table.selectionModel().selectedRows()
        }

        # Normal desktop behavior: right-clicking inside the existing selection
        # preserves it; right-clicking elsewhere makes that row the selection.
        if index.row() not in selected_rows:
            self.table.clearSelection()
            self.table.selectRow(index.row())

        game = self.game_table_model.game_at(index.row())

        if game is None:
            return

        selected_games = self._selected_games()

        if not selected_games:
            selected_games = [game]

        menu = QMenu(self)
        launch_action = menu.addAction("Launch in Steam")
        open_action = menu.addAction("Open Steam Page")
        open_hltb_action = menu.addAction("Open HLTB Page")
        open_hltb_action.setEnabled(bool(getattr(game, "hltb_web_link", None)))

        copy_menu = menu.addMenu("Copy")
        copy_name_action = copy_menu.addAction("Game Name")
        copy_app_id_action = copy_menu.addAction("Steam AppID")
        copy_steam_url_action = copy_menu.addAction("Steam URL")
        copy_hltb_url_action = copy_menu.addAction("HLTB URL")
        copy_hltb_url_action.setEnabled(bool(getattr(game, "hltb_web_link", None)))

        set_hltb_match_action = menu.addAction("Set HLTB Match...")
        set_hltb_match_action.setEnabled(
            not self._external_operation_busy
            and not self._global_update_busy
            and not self._selected_refresh_busy
            and not self._manual_hltb_busy
        )

        # One checkable action makes protection state visible on both paths.
        # It also lets legacy manual matches be protected without rematching.
        protection_action = menu.addAction(
            "Protect HLTB Match (ON)"
            if game.hltb_match_locked else "Protect HLTB Match (OFF)"
        )
        protection_action.setCheckable(True)
        protection_action.setChecked(game.hltb_match_locked)
        protection_action.setEnabled(
            (
                game.hltb_match_locked
                or (
                    game.hltb_match_status == "matched"
                    and game.hltb_game_id is not None)
            )
            and not self._external_operation_busy
            and not self._global_update_busy
            and not self._selected_refresh_busy
            and not self._manual_hltb_busy
        )

        menu.addSeparator()

        status_menu = menu.addMenu(f"Set Status for Selected ({len(selected_games)})")
        status_actions = {
            status_menu.addAction("Automatic"): "Automatic",
            status_menu.addAction("Completed"): "Completed",
            status_menu.addAction("On Hold"): "On Hold",
            status_menu.addAction("Dropped"): "Dropped",
            status_menu.addAction("Not Interested"): "Not Interested",
        }

        rating_menu = menu.addMenu(f"Set Rating for Selected ({len(selected_games)})")
        rating_actions = {
            rating_menu.addAction("Unrated"): None,
            rating_menu.addAction("★"): 1,
            rating_menu.addAction("★★"): 2,
            rating_menu.addAction("★★★"): 3,
            rating_menu.addAction("★★★★"): 4,
            rating_menu.addAction("★★★★★"): 5,
        }

        menu.addSeparator()

        refresh_menu = menu.addMenu(f"Refresh Selected ({len(selected_games)})")
        any_locked = any(
            game.hltb_match_locked
            for game in self._selected_batch_games("hltb", selected_games)
        )
        refresh_hltb_action = refresh_menu.addAction(
            "HLTB (manual match protected)" if any_locked else "HLTB"
        )
        refresh_metadata_action = refresh_menu.addAction("Genre / Tags")
        refresh_achievements_action = refresh_menu.addAction("Achievements")

        refresh_hltb_action.setEnabled(
            self._selected_batch_unavailable_reason(
                "hltb",
                selected_games,
            )
            is None
        )
        refresh_metadata_action.setEnabled(
            self._selected_batch_unavailable_reason(
                "metadata",
                selected_games,
            )
            is None
        )
        refresh_achievements_action.setEnabled(
            self._selected_batch_unavailable_reason(
                "achievements",
                selected_games,
            )
            is None
        )

        action = menu.exec(self.table.viewport().mapToGlobal(position))

        if action == launch_action:
            self._launch_game_in_steam(game)
        elif action == open_action:
            self._open_game_steam_page(game)
        elif action == open_hltb_action:
            self._open_game_hltb_page(game)
        elif action == copy_name_action:
            self._copy_text(game.name)
        elif action == copy_app_id_action:
            self._copy_text(game.app_id)
        elif action == copy_steam_url_action:
            self._copy_text(f"https://store.steampowered.com/app/{game.app_id}/")
        elif action == copy_hltb_url_action:
            self._copy_text(getattr(game, "hltb_web_link", "") or "")
        elif action == set_hltb_match_action:
            self._set_hltb_match_for_game(game)
        elif action == protection_action:
            self._set_hltb_protection_for_game(game, protection_action.isChecked())
        elif action in status_actions:
            self._set_manual_status_for_games(
                selected_games,
                status_actions[action],
            )
        elif action in rating_actions:
            self._set_rating_for_games(
                selected_games,
                rating_actions[action],
            )
        elif action == refresh_hltb_action:
            self._refresh_selected_games("hltb", selected_games)
        elif action == refresh_metadata_action:
            self._refresh_selected_games("metadata", selected_games)
        elif action == refresh_achievements_action:
            self._refresh_selected_games("achievements", selected_games)

    def current_hltb_time(self, game):
        return game.hltb_time(self.filters.hltb_metric())


    def _restore_library_view(self):
        settings = get_library_view_settings()
        self.filters.restore(settings)
        self._apply_library_display_size()

        sort_column = settings.get("sort_column")

        if (
            self.filters.reception_order() == "Table order"
            and type(sort_column) is int
            and 0 <= sort_column < self.game_table_model.columnCount()
        ):
            self.header_sort_column = sort_column
            self.header_sort_order = (
                Qt.SortOrder.DescendingOrder
                if settings.get("sort_order") == "descending"
                else Qt.SortOrder.AscendingOrder
            )

            header = self.table.horizontalHeader()
            header.setSortIndicatorShown(True)
            header.setSortIndicator(self.header_sort_column, self.header_sort_order)
            self.game_table_model.set_sort_column(self.header_sort_column)

        self.table.columns.restore(settings)

        sizes = settings.get("splitter_sizes")
        if (
            isinstance(sizes, list)
            and len(sizes) == 2
            and all(type(size) is int and size > 0 for size in sizes)
        ):
            self.splitter.setSizes(sizes)

    def _save_library_view(self):
        set_library_view_settings({
            **self.filters.view_settings(),
            "sort_column": self.header_sort_column,
            "sort_order": (
                "descending"
                if self.header_sort_order == Qt.SortOrder.DescendingOrder
                else "ascending"
            ),
            "splitter_sizes": self.splitter.sizes(),
            **self.table.columns.view_settings(),
        })

    def _library_display_size_changed(self, *_):
        self._apply_library_display_size()
        self._save_library_view()

    def _apply_library_display_size(self):
        preset = LIBRARY_DISPLAY_PRESETS.get(
            self.filters.display_size(),
            LIBRARY_DISPLAY_PRESETS[DEFAULT_LIBRARY_DISPLAY_SIZE],
        )

        library_font = self.font()
        library_font.setPointSize(preset["detail_font"])
        self.setFont(library_font)

        table_font = self.table.font()
        table_font.setPointSize(preset["table_font"])
        self.table.setFont(table_font)

        header = self.table.horizontalHeader()
        header_font = header.font()
        header_font.setPointSize(preset["header_font"])
        header.setFont(header_font)
        self.game_table_model.set_header_font_point_size(preset["header_font"])

        vertical_header = self.table.verticalHeader()
        vertical_header.setMinimumSectionSize(preset["row_height"])
        vertical_header.setDefaultSectionSize(preset["row_height"])

        self.details.set_display_preset(preset)

    def _splitter_moved(self, *_):
        self.details.update_media_sizes()
        self.table.columns.fit()
        self._save_library_view()

    def _reception_sort_changed(self, *_):
        if self.filters.reception_order() != "Table order":
            self.header_sort_column = None
            self.table.horizontalHeader().setSortIndicatorShown(False)
            self.game_table_model.set_sort_column(None)

        self._library_filter_changed()

    def _library_filter_changed(self, *_):
        self.apply_filters()
        self._save_library_view()

    def _hltb_metric_changed(self, *_):
        if self.selected_game is not None:
            self._update_game_details_text(self.selected_game)

    def _update_filter_summary(self):
        self.filters.update_summary(
            self.games,
            self.filtered_games,
            self.game_classifier,
            len(self._selected_games()),
        )


    def apply_filters(self):
        selected_id = self.selected_game.app_id if self.selected_game is not None else None
        state = self.filters.state()

        self.game_table_model.set_hltb_metric(state.hltb_metric)

        ratings = load_game_ratings() if state.rating != "All Ratings" else None
        filtered = filter_library_games(
            self.games,
            state,
            self.game_classifier,
            self.filters.genre_tag_filter.matches_game,
            ratings=ratings,
            now=time.time(),
        )

        # Deck compatibility is an independent filter applied to Library results.
        deck_mode = self.filters.steam_deck_filter.currentText()
        if deck_mode != "Any":
            filtered = [game for game in filtered if matches_steam_deck_filter(game, deck_mode)]

        reception_mode = self.filters.reception_mode()

        if reception_mode != "All Reception":
            filtered = [
                game for game in filtered
                if matches_reception(game, reception_mode)
            ]

        reception_order = self.filters.reception_order()

        if reception_order == "Highest reception":
            filtered = sort_games_by_reception(filtered, highest=True)
        elif reception_order == "Lowest reception":
            filtered = sort_games_by_reception(filtered, highest=False)
        elif self.header_sort_column is not None:
            filtered = self.sort_games_by_column(filtered)
        else:
            filtered = sorted(filtered, key=lambda game: game.name.lower())

        self.filtered_games = filtered
        self.game_table_model.set_games(filtered)
        self._update_filter_summary()

        if selected_id is None:
            return

        for row, game in enumerate(filtered):
            if game.app_id == selected_id:
                self.table.selectRow(row)
                return

        self.table.clearSelection()
        self.clear_game_details()

    def _update_game_details_text(self, game):
        metric = self.filters.hltb_metric()
        hltb_text = self.game_table_model.hltb_display_text(
            game, metric=metric, long_unit=True
        )

        self.details.update_text(game, metric, hltb_text, self._display_steam_type(game))


    def show_selected_game(self):
        selection_model = self.table.selectionModel()

        if selection_model is None:
            return

        rows = sorted(
            index.row() for index in selection_model.selectedRows() if index.isValid()
        )

        if not rows:
            return

        row = self.table.currentIndex().row()
        if row not in rows:
            row = rows[-1]

        game = self.game_table_model.game_at(row)
        if game is None:
            return

        self.selected_game = game
        metric = self.filters.hltb_metric()
        hltb_text = self.game_table_model.hltb_display_text(
            game, metric=metric, long_unit=True
        )

        self.details.show_game(
            game,
            steam_type=self._display_steam_type(game),
            rating=get_game_rating(game.app_id),
            hltb_metric=metric,
            hltb_text=hltb_text,
        )
        self._update_selected_refresh_enabled()

    def pick_random_game(self):
        if not self.filtered_games:
            QMessageBox.information(
                self,
                "No Games",
                "No games match the current filters.",
            )

            return

        game = random.choice(self.filtered_games)

        for row, filtered_game in enumerate(self.filtered_games):
            if filtered_game.app_id != game.app_id:
                continue

            index = self.game_table_model.index(
                row,
                0,
            )

            self.table.selectRow(row)

            self.table.scrollTo(
                index,
                QAbstractItemView.ScrollHint.PositionAtCenter,
            )

            self.table.setFocus()

            return

    def change_manual_status(self, selected_status):
        if self.selected_game is None:
            return

        game = self.selected_game

        if selected_status == "Automatic":
            game.manual_status = None
        else:
            game.manual_status = selected_status

        save_manual_status(game)
        status = game.effective_status()
        self.details.set_status(status)
        self.refresh_data()

        self.data_changed.emit()

    def change_game_rating(self, rating_index):
        if self.selected_game is None:
            return

        if rating_index == 0:
            clear_game_rating(self.selected_game.app_id)
        else:
            set_game_rating(
                self.selected_game.app_id,
                rating_index,
            )

        self.refresh_ratings()
        self.refresh_data()
        self.data_changed.emit()

    def review_hltb_matches(self):
        review_games = [
            game for game in self.games if game.hltb_match_status == "review"
        ]

        if not review_games:
            QMessageBox.information(
                self, "HLTB Review", "There are no HLTB matches waiting for review."
            )

            return

        changed = False

        for game in review_games:
            action = self._review_single_hltb_game(game)

            if action in {"accept", "no_match"}:
                changed = True

            if action == "close":
                break

        if changed:
            self.refresh_data()
            self.data_changed.emit()

    def _review_single_hltb_game(self, game):
        return review_single_hltb_game(game, self)

    def _main_window(self):
        return self.window()

    def _selected_refresh_unavailable_reason(self, source):
        if self.selected_game is None:
            return "Select a game first."

        if self._external_operation_busy:
            return "Finish the current recommendation build or database operation first."

        if self._global_update_busy:
            return "Finish or cancel the current Maintenance update first."

        if self._selected_refresh_busy:
            return "Another selected-game refresh is already running."

        if self._manual_hltb_busy:
            return "Finish the manual HLTB lookup first."

        if (
            source == "hltb"
            and self.selected_game.hltb_match_locked
        ):
            return (
                "This HLTB match is manually protected. "
                "Use Set HLTB Match to change it, or right-click "
                "and select Allow Automatic HLTB Matching."
            )

        if source == "achievements":
            main_window = self._main_window()
            steam_id = getattr(main_window, "steam_id", None)
            steam_api_key = getattr(main_window, "steam_api_key", None)

            if not steam_id:
                return "A SteamID64 is required to refresh achievements."

            if not steam_api_key:
                return "A Steam Web API key is required to refresh achievements."

        return None

    def _refresh_selected_game(self, source):
        reason = self._selected_refresh_unavailable_reason(source)

        if reason is not None:
            QMessageBox.information(
                self,
                "Refresh Unavailable",
                reason,
            )
            return

        game = self.selected_game
        main_window = self._main_window()

        steam_id = getattr(
            main_window,
            "steam_id",
            None,
        )

        steam_api_key = getattr(
            main_window,
            "steam_api_key",
            None,
        )

        source_labels = {
            "hltb": "HLTB",
            "metadata": "Genre / Tags",
            "achievements": "Achievements",
        }

        self.details.set_refresh_status(
            f"Refreshing {source_labels[source]} for {game.name}...",
            "accent",
        )

        started = self._selected_refresh_controller.start(
            source,
            game,
            steam_id=steam_id,
            steam_api_key=steam_api_key,
        )

        if not started:
            self.details.set_refresh_status(
                "Another selected-game refresh is already running.",
                "warning",
            )

    def _selected_refresh_busy_changed(self, busy):
        self._selected_refresh_busy = busy
        self._update_selected_refresh_enabled()
        self.operation_busy_changed.emit(self.has_active_operations())

    def _global_update_busy_changed(self, busy):
        self._global_update_busy = busy
        self._update_selected_refresh_enabled()

    def _update_progress_changed(self, source, completed, total, active):
        if not active or completed <= 0:
            return

        if source == "hltb":
            self._refresh_live_table_column(5)
        elif source == "achievements":
            self._refresh_live_table_column(6)
        else:
            return

        if self.selected_game is not None:
            self._update_game_details_text(self.selected_game)

    def _refresh_live_table_column(self, column):
        if not self.game_table_model.games:
            return

        self.game_table_model.dataChanged.emit(
            self.game_table_model.index(0, column),
            self.game_table_model.index(
                len(self.game_table_model.games) - 1,
                column,
            ),
        )

    def _update_selected_refresh_enabled(self):
        controls = {
            "hltb": "Run a fresh HowLongToBeat lookup for the selected game.",
            "metadata": "Refresh genre and tag data for the selected game.",
            "achievements": "Refresh Steam achievement progress for the selected game.",
        }

        for source, tooltip in controls.items():
            reason = self._selected_refresh_unavailable_reason(source)
            self.details.set_refresh_enabled(source, reason is None, reason or tooltip)

        manual_enabled = (
            self.selected_game is not None
            and not self._external_operation_busy
            and not self._global_update_busy
            and not self._selected_refresh_busy
            and not self._manual_hltb_busy
        )
        self.details.set_manual_match_enabled(manual_enabled)

    def _selected_refresh_succeeded(
        self,
        source,
        game,
    ):
        source_labels = {
            "hltb": "HLTB",
            "metadata": "Genre / Tags",
            "achievements": "Achievements",
        }

        self.filters.set_games(self.games)
        self.refresh_data()

        if self.selected_game is not None:
            self.show_selected_game()

        self.data_changed.emit()

        if source == "hltb" and getattr(game, "hltb_match_status", None) == "review":
            self.details.set_refresh_status(
                f"{source_labels[source]} refreshed for {game.name}; "
                "the match needs review.",
                "warning",
            )
            return

        self.details.set_refresh_status(
            f"{source_labels[source]} refreshed for {game.name}.",
            "positive",
        )

    def _selected_refresh_failed(
        self,
        source,
        game,
        error_message,
    ):
        source_labels = {
            "hltb": "HLTB",
            "metadata": "Genre / Tags",
            "achievements": "Achievements",
        }

        label = source_labels.get(source, source)

        self.details.set_refresh_status(
            f"{label} refresh failed for {game.name}.",
            "danger",
        )

        QMessageBox.warning(
            self,
            f"{label} Refresh Failed",
            f"Could not refresh {label} for {game.name}:\n\n{error_message}",
        )

    def stop_trailer(self):
        self.details.stop_trailer()

    def clear_game_details(self):
        self.selected_game = None
        self.details.clear_game()
        self._update_selected_refresh_enabled()

    def _details_action_requested(self, action):
        handlers = {
            "launch": self.launch_selected_game,
            "install": self.open_selected_install_folder,
            "steam": self.open_selected_steam_page,
            "hltb": self.open_selected_hltb_page,
            "manual_hltb": self.set_selected_hltb_match,
        }

        handler = handlers.get(action)
        if handler is not None:
            handler()

    def launch_selected_game(self):
        if self.selected_game is None:
            return

        self._launch_game_in_steam(self.selected_game)

    def open_selected_install_folder(self):
        if self.selected_game is None or not self.selected_game.install_path:
            return

        QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.selected_game.install_path)
        )

    def open_selected_steam_page(self):
        if self.selected_game is None:
            return

        url = QUrl(f"https://store.steampowered.com/app/{self.selected_game.app_id}/")

        QDesktopServices.openUrl(url)

    def open_selected_hltb_page(self):
        if self.selected_game is None:
            return

        web_link = getattr(self.selected_game, "hltb_web_link", None)

        if not web_link:
            return

        QDesktopServices.openUrl(QUrl(web_link))

    @staticmethod
    def _format_hltb_candidate_time(value):
        if value is None:
            return "N/A"

        return f"{value:.1f} h"

    def set_selected_hltb_match(self):
        if self.selected_game is None:
            return

        self._set_hltb_match_for_game(self.selected_game)

    def _set_hltb_match_for_game(self, game):
        if self._external_operation_busy:
            QMessageBox.information(
                self,
                "HLTB Match Unavailable",
                "Finish the current recommendation build or database operation first.",
            )
            return

        if self._global_update_busy:
            QMessageBox.information(
                self,
                "HLTB Match Unavailable",
                "Finish or cancel the current Maintenance update first.",
            )
            return

        if self._selected_refresh_busy or self._manual_hltb_busy:
            QMessageBox.information(
                self,
                "HLTB Match Unavailable",
                "Another selected-game HLTB operation is already running.",
            )
            return

        reference, accepted = QInputDialog.getText(
            self,
            "Set HLTB Match",
            (
                f"Steam game: {game.name}\n\n"
                "Enter a HowLongToBeat game URL or numeric HLTB game ID:"
            ),
        )

        if not accepted:
            return

        reference = reference.strip()

        if not reference:
            return

        self._manual_hltb_busy = True
        self._update_selected_refresh_enabled()
        self.operation_busy_changed.emit(True)

        if self.selected_game is not None and self.selected_game.app_id == game.app_id:
            self.details.set_refresh_status(
                f"Loading HLTB entry for {game.name}...",
                "accent",
            )

        worker = ManualHltbLookupWorker(game, reference)
        self._manual_hltb_worker = worker
        worker.signals.result_ready.connect(self._manual_hltb_lookup_succeeded)
        worker.signals.failed.connect(self._manual_hltb_lookup_failed)
        worker.signals.finished.connect(self._manual_hltb_lookup_finished)
        QThreadPool.globalInstance().start(worker)

    def _manual_hltb_lookup_succeeded(self, game, candidate):
        steam_app_ids = set(candidate.get("steam_app_ids") or [])

        if game.app_id in steam_app_ids:
            verification_text = f"Steam AppID matches: {game.app_id}."
        elif steam_app_ids:
            listed_ids = ", ".join(str(app_id) for app_id in sorted(steam_app_ids))
            verification_text = (
                "WARNING: This HLTB entry is associated with a different "
                f"Steam AppID ({listed_ids}).\n"
                f"This library game is Steam AppID {game.app_id}.\n"
                "Only continue if you intentionally want to override the automatic match."
            )
        else:
            verification_text = (
                "WARNING: This HLTB entry does not provide a Steam AppID, so the "
                "match cannot be automatically verified.\n"
                "Only continue if you have checked the HLTB page yourself."
            )

        message = (
            f"Steam game: {game.name}\n"
            f"Steam AppID: {game.app_id}\n\n"
            f"HLTB title: {candidate['game_name']}\n"
            f"HLTB game ID: {candidate['game_id']}\n"
            f"Main Story: {self._format_hltb_candidate_time(candidate.get('main_story'))}\n"
            f"Main + Extra: {self._format_hltb_candidate_time(candidate.get('main_extra'))}\n"
            f"Completionist: {self._format_hltb_candidate_time(candidate.get('completionist'))}\n"
            f"All Styles: {self._format_hltb_candidate_time(candidate.get('all_styles'))}\n\n"
            f"{verification_text}\n\n"
            "Use this HLTB entry for the Steam game?"
        )

        result = QMessageBox.question(
            self,
            "Confirm HLTB Match",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )

        if result != QMessageBox.StandardButton.Yes:
            if (
                self.selected_game is not None
                and self.selected_game.app_id == game.app_id
            ):
                self.details.set_refresh_status("Manual HLTB match cancelled.")
            return

        try:
            accept_hltb_candidate(game, candidate)
        except Exception as error:  # noqa: BLE001
            QMessageBox.warning(
                self,
                "Could Not Save HLTB Match",
                f"The HLTB match could not be saved:\n\n{error}",
            )
            return

        self.refresh_data()

        if self.selected_game is not None and self.selected_game.app_id == game.app_id:
            self.show_selected_game()
            self.details.set_refresh_status(
                f"Manual HLTB match set to {candidate['game_name']}.",
                "positive",
            )

        self.data_changed.emit()

    def _set_hltb_protection_for_game(self, game, protected):
        protected = bool(protected)
        if game.hltb_match_locked == protected:
            return

        if (
            self._external_operation_busy
            or self._global_update_busy
            or self._selected_refresh_busy
            or self._manual_hltb_busy
        ):
            return

        if not protected:
            result = QMessageBox.question(
                self,
                "Allow Automatic HLTB Matching",
                (
                    f"Remove manual-match protection for {game.name}?\n\n"
                    "The current HLTB match will remain, but future "
                    "HLTB refreshes may replace it."
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if result != QMessageBox.StandardButton.Yes:
                return

        try:
            if protected:
                protect_existing_hltb_match(game)
            else:
                allow_automatic_hltb_matching(game)
        except Exception as error:
            QMessageBox.warning(self, "HLTB Match Protection", str(error))
            return

        self.refresh_data()

        if self.selected_game is not None and self.selected_game.app_id == game.app_id:
            self.show_selected_game()
            self.details.set_refresh_status(
                "HLTB match is protected from automatic refreshes."
                if protected else "Automatic HLTB matching is enabled.",
                "positive",
            )

        self.data_changed.emit()

    def _manual_hltb_lookup_failed(self, game, error_message):
        if self.selected_game is not None and self.selected_game.app_id == game.app_id:
            self.details.set_refresh_status(
                f"Could not load the manual HLTB match for {game.name}.",
                "danger",
            )

        QMessageBox.warning(
            self,
            "Could Not Load HLTB Match",
            f"Could not load that HowLongToBeat entry:\n\n{error_message}",
        )

    def _manual_hltb_lookup_finished(self):
        self._manual_hltb_worker = None
        self._manual_hltb_busy = False
        self._update_selected_refresh_enabled()
        self.operation_busy_changed.emit(self.has_active_operations())

    def hideEvent(self, event):
        self.details.pause_trailer()
        super().hideEvent(event)

    def sort_by_column(self, column):
        if self.filters.reception_order() != "Table order":
            self.filters.reset_reception_order()

        descending_first_columns = {2, 3, 4, 5, 6}
        default_order = (
            Qt.SortOrder.DescendingOrder
            if column in descending_first_columns
            else Qt.SortOrder.AscendingOrder
        )
        reverse_order = (
            Qt.SortOrder.AscendingOrder
            if default_order == Qt.SortOrder.DescendingOrder
            else Qt.SortOrder.DescendingOrder
        )

        if self.header_sort_column != column:
            self.header_sort_column = column
            self.header_sort_order = default_order
        elif self.header_sort_order == default_order:
            self.header_sort_order = reverse_order
        else:
            self.header_sort_column = None
            self.header_sort_order = default_order

        header = self.table.horizontalHeader()

        if self.header_sort_column is None:
            header.setSortIndicatorShown(False)
            self.game_table_model.set_sort_column(None)
        else:
            header.setSortIndicatorShown(True)
            header.setSortIndicator(
                self.header_sort_column,
                self.header_sort_order,
            )
            self.game_table_model.set_sort_column(
                self.header_sort_column,
            )

        self.apply_filters()
        self._save_library_view()

    def sort_filter_changed(self):
        self.filters.reset_reception_order()
        self.header_sort_column = None

        self.table.horizontalHeader().setSortIndicatorShown(False)
        self.game_table_model.set_sort_column(None)

        self.apply_filters()

    def sort_games_by_column(self, games):
        column = self.header_sort_column
        return sort_library_games(
            games,
            column,
            reverse=self.header_sort_order == Qt.SortOrder.DescendingOrder,
            ratings=load_game_ratings() if column == 4 else None,
            hltb_time=self.current_hltb_time,
            display_steam_type=self._display_steam_type,
        )

    def refresh_ratings(self):
        self.game_table_model.set_ratings(load_game_ratings())

    def has_active_operations(self):
        return (
            self._selected_refresh_busy
            or self._selected_refresh_controller.is_running()
            or self._manual_hltb_busy
        )