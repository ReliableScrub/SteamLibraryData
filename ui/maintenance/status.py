"""Status label and tone helpers for Maintenance."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy


class ElidedStatusLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__("", parent)
        self._full_text = ""
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.setText(text)

    def setText(self, text):
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self._update_elided_text()

    def _update_elided_text(self):
        width = max(self.contentsRect().width(), 1)
        text = self.fontMetrics().elidedText(
            self._full_text,
            Qt.TextElideMode.ElideRight,
            width,
        )
        QLabel.setText(self, text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elided_text()


def status_tone(source, text):
    lowered = text.lower()

    if "failed" in lowered or "error" in lowered:
        return "danger"

    if any(
        word in lowered
        for word in (
            "refreshing",
            "starting",
            "checking",
            "getting",
            "searching",
            "updating",
        )
    ):
        return "accent"

    if "cancelled" in lowered or "canceled" in lowered:
        return "warning"

    if source in {"metadata", "achievements", "steam_features"}:
        match = re.search(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)", text)

        if match is not None:
            checked = int(match.group(1).replace(",", ""))
            total = int(match.group(2).replace(",", ""))

            return "positive" if total > 0 and checked >= total else "warning"

    if source == "hltb":
        review_match = re.search(r"(\d[\d,]*) review", lowered)
        pending_match = re.search(r"(\d[\d,]*) pending", lowered)
        review = (
            int(review_match.group(1).replace(",", ""))
            if review_match is not None
            else 0
        )
        pending = (
            int(pending_match.group(1).replace(",", ""))
            if pending_match is not None
            else 0
        )

        return "warning" if review > 0 or pending > 0 else "positive"

    if source == "classification":
        pending_match = re.search(r"(\d[\d,]*) pending", lowered)

        if "not checked" in lowered:
            return "warning"

        if pending_match is not None:
            pending = int(pending_match.group(1).replace(",", ""))

            if pending > 0:
                return "warning"

        return "positive"

    if source == "all" and any(
        word in lowered for word in ("missing", "pending", "stale")
    ):
        return "warning"

    return "positive"
