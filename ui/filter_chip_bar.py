"""Reusable filter chips for Library, Recommendations, and other tabs."""

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class FilterChipBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self.setVisible(False)

    def set_filters(self, specs, limit=4):
        """Display removable chips from (label, callback) pairs."""

        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        visible_specs = specs[:limit]

        for label, callback in visible_specs:
            display_label = label if len(label) <= 32 else f"{label[:29]}…"

            chip = QPushButton(f"{display_label}  ×")
            chip.setProperty("filterChip", True)
            chip.setToolTip(f"{label}\nClick to remove this filter.")
            chip.clicked.connect(callback)
            self._layout.addWidget(chip)

        hidden_count = len(specs) - len(visible_specs)

        if hidden_count > 0:
            more_label = QLabel(f"+{hidden_count} more")
            more_label.setProperty("context", "muted")
            self._layout.addWidget(more_label)

        if specs:
            self._layout.addStretch()

        self.setVisible(bool(specs))