"""Library table column sizes, order, visibility, and header interactions."""

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QMenu
from shiboken6 import isValid

MAX_AUTO_NAME_WIDTH = 400


class LibraryColumnManager(QObject):
    changed = Signal()

    def __init__(self, table, model, default_widths, parent=None):
        super().__init__(parent)
        self.table = table
        self.model = model
        self._viewport = table.viewport()
        self.default_widths = tuple(default_widths)
        self.preferred_widths = list(self.default_widths)
        self._name_width_manual = False
        self._adjusting = False

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self.changed.emit)

        header = table.horizontalHeader()
        header.sectionResized.connect(self._resized)
        header.sectionMoved.connect(self._moved)
        header.sectionHandleDoubleClicked.connect(self.auto_fit)
        header.customContextMenuRequested.connect(self.show_menu)
        table.viewport().installEventFilter(self)

    def view_settings(self):
        header = self.table.horizontalHeader()
        count = self.model.columnCount()
        return {
            "column_widths": list(self.preferred_widths),
            "name_width_manual": self._name_width_manual,
            "column_order": [header.logicalIndex(i) for i in range(count)],
            "hidden_columns": [i for i in range(count) if self.table.isColumnHidden(i)],
        }

    def restore(self, settings):
        header = self.table.horizontalHeader()
        count = self.model.columnCount()
        widths = settings.get("column_widths")

        if (isinstance(widths, list) and len(widths) == count
                and all(isinstance(w, int) and w >= 70 for w in widths)):
            self.preferred_widths = list(widths)
        else:
            self.preferred_widths = list(self.default_widths)

        self._name_width_manual = settings.get("name_width_manual") is True

        if self.preferred_widths and not self._name_width_manual:
            # Discard previously saved oversized automatic widths.
            self.preferred_widths[0] = min(
                self.preferred_widths[0], MAX_AUTO_NAME_WIDTH
            )

        order = settings.get("column_order")
        hidden = settings.get("hidden_columns", [])
        self._adjusting = True
        was_blocked = header.blockSignals(True)

        try:
            for column, width in enumerate(self.preferred_widths):
                header.resizeSection(column, width)

            if (isinstance(order, list) and len(order) == count
                    and all(type(i) is int for i in order) and sorted(order) == list(range(count))):
                for target, logical in enumerate(order):
                    current = header.visualIndex(logical)
                    if current != target:
                        header.moveSection(current, target)

            hidden_set = {i for i in hidden if type(i) is int and 0 < i < count}
            for column in range(count):
                self.table.setColumnHidden(column, column in hidden_set)
        finally:
            header.blockSignals(was_blocked)
            self._adjusting = False

        QTimer.singleShot(0, self.fit)

    def fit(self):
        if self._adjusting:
            return

        if not all(isValid(obj) for obj in (self.table, self.model, self._viewport)):
            return

        visible = [i for i in range(self.model.columnCount()) if not self.table.isColumnHidden(i)]
        available = self.table.viewport().width()

        if not visible or available <= 0:
            return

        target = {i: max(self.preferred_widths[i], 70) for i in visible}

        if 0 in target:
            # Automatic Name sizing is capped, but manual sizing is respected.
            if not self._name_width_manual:
                target[0] = min(target[0], MAX_AUTO_NAME_WIDTH)

            # Shrink the Name column before the other columns.
            other_width = sum(
                width for i, width in target.items() if i != 0
            )

            target[0] = max(
                70,
                min(target[0], available - other_width)
            )

        header = self.table.horizontalHeader()
        self._adjusting = True

        try:
            for column, width in target.items():
                if header.sectionSize(column) != width:
                    header.resizeSection(column, width)
        finally:
            self._adjusting = False

    def eventFilter(self, watched, event):
        if watched is self._viewport and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self.fit)

        return super().eventFilter(watched, event)

    def _resized(self, logical, _old, new):
        if self._adjusting:
            return

        if 0 <= logical < len(self.preferred_widths):
            self.preferred_widths[logical] = max(int(new), 70)

            if logical == 0:
                self._name_width_manual = True

        self._save_timer.start()

    def _moved(self, *_):
        if self._adjusting:
            return

        self._save_timer.start()
        QTimer.singleShot(0, self.fit)

    def auto_fit(self, column):
        if not 0 <= column < self.model.columnCount():
            return

        self.table.resizeColumnToContents(column)
        width = max(self.table.horizontalHeader().sectionSize(column), 70)

        if column == 0:
            width = min(width, MAX_AUTO_NAME_WIDTH)
            self._name_width_manual = False

        self.preferred_widths[column] = width
        self.changed.emit()
        self.fit()

    def show_menu(self, position):
        header = self.table.horizontalHeader()
        logical = header.logicalIndexAt(position)
        menu = QMenu(self.table)
        auto_action = None

        if logical >= 0:
            label = self.model.headerData(logical, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
            auto_action = menu.addAction(f"Auto-fit {label}")
            menu.addSeparator()

        actions = {}

        for column in range(self.model.columnCount()):
            label = self.model.headerData(column, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
            action = menu.addAction(str(label))
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(column))

            if column == 0:
                action.setEnabled(False)
                action.setToolTip("The Game column is always shown.")

            actions[action] = column

        menu.addSeparator()
        reset_action = menu.addAction("Reset Columns")
        selected = menu.exec(header.viewport().mapToGlobal(position))

        if selected is None:
            return

        if selected == auto_action and logical >= 0:
            self.auto_fit(logical)
        elif selected == reset_action:
            self.reset()
        elif selected in actions and actions[selected] != 0:
            self.table.setColumnHidden(actions[selected], not selected.isChecked())
            self.changed.emit()
            self.fit()

    def reset(self):
        header = self.table.horizontalHeader()
        self.preferred_widths = list(self.default_widths)
        self._name_width_manual = False

        if self.preferred_widths:
            self.preferred_widths[0] = min(
                self.preferred_widths[0], MAX_AUTO_NAME_WIDTH
            )

        self._adjusting = True
        was_blocked = header.blockSignals(True)

        try:
            for column in range(self.model.columnCount()):
                self.table.setColumnHidden(column, False)

            for logical in range(self.model.columnCount()):
                current = header.visualIndex(logical)
                if current != logical:
                    header.moveSection(current, logical)

            for column, width in enumerate(self.preferred_widths):
                header.resizeSection(column, width)
        finally:
            header.blockSignals(was_blocked)
            self._adjusting = False

        self.fit()
        self.changed.emit()