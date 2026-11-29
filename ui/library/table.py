"""Library game table with selection, headers, and column management."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from storage.database import load_game_ratings
from ui.game_table_model import GameTableModel
from ui.library.column_manager import LibraryColumnManager


class LibraryGameTable(QTableView):
    sort_column_requested = Signal(int)

    def __init__(self, games, steam_type_resolver, default_widths, parent=None):
        super().__init__(parent)

        self.game_table_model = GameTableModel(games, self)
        self.game_table_model.set_steam_type_resolver(steam_type_resolver)
        self.game_table_model.set_ratings(load_game_ratings())

        self.setModel(self.game_table_model)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionsClickable(True)
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(False)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(70)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.setToolTip(
            "Drag headers to reorder columns. Drag dividers to resize. "
            "Double-click a divider to auto-fit, or right-click for column options."
        )

        for column, width in enumerate(default_widths):
            header.resizeSection(column, width)

        self.columns = LibraryColumnManager(
            self, self.game_table_model, default_widths, self
        )

        header.sectionClicked.connect(self.sort_column_requested.emit)

    def keyPressEvent(self, event):
        plain_navigation = event.modifiers() == Qt.KeyboardModifier.NoModifier
        navigation_keys = {
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_Home,
            Qt.Key.Key_End,
        }

        if plain_navigation and event.key() in navigation_keys:
            model = self.model()

            if model is not None and model.rowCount() > 0:
                current_row = self.currentIndex().row()

                if event.key() == Qt.Key.Key_Home:
                    target_row = 0
                elif event.key() == Qt.Key.Key_End:
                    target_row = model.rowCount() - 1
                elif current_row < 0:
                    target_row = 0
                elif event.key() == Qt.Key.Key_Up:
                    target_row = max(current_row - 1, 0)
                else:
                    target_row = min(current_row + 1, model.rowCount() - 1)

                index = model.index(target_row, 0)
                self.setCurrentIndex(index)
                self.selectRow(target_row)
                self.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
                event.accept()
                return

        super().keyPressEvent(event)