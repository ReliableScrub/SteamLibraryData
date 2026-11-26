"""Dialogs for reviewing potential HowLongToBeat matches."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from game_updates import accept_hltb_candidate, set_hltb_no_match
from storage.database import load_hltb_candidates


class HltbReviewDialog(QDialog):
    def __init__(self, game, candidates, parent=None):
        super().__init__(parent)
        self.game = game
        self.candidates = candidates
        self.action = "close"
        self.setWindowTitle("Review HLTB Match")
        self.resize(600, 350)

        layout = QVBoxLayout(self)
        title_label = QLabel(f"Steam game:\n{game.name}")
        title_label.setWordWrap(True)
        layout.addWidget(title_label)

        self.candidate_combo = QComboBox()
        for candidate in candidates:
            similarity = candidate.get("similarity") or 0
            self.candidate_combo.addItem(f"{candidate['game_name']} ({similarity:.2f})")
        layout.addWidget(self.candidate_combo)

        self.details_label = QLabel()
        self.details_label.setWordWrap(True)
        layout.addWidget(self.details_label)

        self.open_button = QPushButton("Open HLTB Page")
        layout.addWidget(self.open_button)

        button_row = QHBoxLayout()
        accept_button = QPushButton("Accept Match")
        accept_button.setProperty("role", "primary")
        accept_button.setToolTip("Use the selected HLTB entry for this Steam game.")

        skip_button = QPushButton("Skip")
        skip_button.setToolTip("Leave this game pending and continue to the next review item.")

        no_match_button = QPushButton("No Match")
        no_match_button.setProperty("role", "warning")
        no_match_button.setToolTip("Mark this game as checked with no usable HLTB match.")

        close_button = QPushButton("Close Review")
        close_button.setToolTip("Stop reviewing. Remaining games stay pending for later.")

        for button in (accept_button, skip_button, no_match_button, close_button):
            button_row.addWidget(button)
        layout.addLayout(button_row)

        self.candidate_combo.currentIndexChanged.connect(self._update_candidate_details)
        self.open_button.clicked.connect(self._open_candidate_page)
        accept_button.clicked.connect(self._accept_candidate)
        no_match_button.clicked.connect(self._mark_no_match)
        skip_button.clicked.connect(self._skip_game)
        close_button.clicked.connect(self.reject)
        self._update_candidate_details()

    def _selected_candidate(self):
        index = self.candidate_combo.currentIndex()
        return self.candidates[index] if index >= 0 else None

    @staticmethod
    def _format_time(value):
        return "Unknown" if value is None else f"{value:.1f} h"

    def _update_candidate_details(self, *_):
        candidate = self._selected_candidate()
        if candidate is None:
            self.details_label.setText("No candidate selected.")
            self.open_button.setEnabled(False)
            return

        similarity = candidate.get("similarity") or 0
        self.details_label.setText(
            f"HLTB title: {candidate['game_name']}\n\n"
            f"Similarity: {similarity:.2f}\n\n"
            f"Main Story: {self._format_time(candidate.get('main_story'))}\n"
            f"Main + Extra: {self._format_time(candidate.get('main_extra'))}\n"
            f"Completionist: {self._format_time(candidate.get('completionist'))}\n"
            f"All Styles: {self._format_time(candidate.get('all_styles'))}\n\n"
            f"Search query: {candidate.get('search_query') or 'Unknown'}"
        )
        self.open_button.setEnabled(bool(candidate.get("game_web_link")))

    def _open_candidate_page(self):
        candidate = self._selected_candidate()
        url = candidate.get("game_web_link") if candidate is not None else None
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _accept_candidate(self):
        candidate = self._selected_candidate()
        if candidate is None:
            return
        accept_hltb_candidate(self.game, candidate)
        self.action = "accept"
        self.accept()

    def _mark_no_match(self):
        set_hltb_no_match(self.game)
        self.action = "no_match"
        self.accept()

    def _skip_game(self):
        self.action = "skip"
        self.accept()


def review_single_hltb_game(game, parent=None):
    candidates = load_hltb_candidates(game.app_id)
    if not candidates:
        return "skip"

    dialog = HltbReviewDialog(game, candidates, parent)
    dialog.exec()
    return dialog.action