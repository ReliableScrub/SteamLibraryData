
"""Selected-game details and media for the Library tab."""

from datetime import datetime

from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from storage.image_cache import get_game_image
from recommendations.dismissals import get_snooze_expires_at
from ui.game_display import description_text, public_reception_text, reception_badge, status_badge_tone
from ui.library.detail_formatting import game_details_text
from ui.deck_compatibility import steam_deck_status
from ui.semantic_widgets import BadgeLabel, SectionHeading
from ui.store_description_loader import StoreDescriptionWorker
from ui.trailer_player import TrailerPlayer


class LibraryDetailsPanel(QScrollArea):
    status_changed = Signal(str)
    rating_changed = Signal(int)
    refresh_requested = Signal(str)
    action_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.game = None
        self.games = []
        self._pixmap = None
        self._pending_descriptions = set()
        self._preset = {"detail_font": 12, "title_narrow": 16, "title_wide": 18}

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self.update_media_sizes)

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setMinimumWidth(320)

        self.content = QWidget()
        self.content.setProperty("accentCard", True)
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.empty_label = QLabel("Select a game to view details")
        self.empty_label.setProperty("emptyState", True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_label, 1)

        self.image = QLabel("Select a game")
        self.image.setMinimumSize(0, 0)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.image, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.title = QLabel("No game selected")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)

        self.status_label = QLabel("Status:")
        self.status_value = BadgeLabel("NO GAME", tone="neutral")
        self.type_badge = BadgeLabel("", tone="neutral")
        self.reception_badge = BadgeLabel("", tone="neutral")
        self.deck_label = QLabel("Steam Deck:")
        self.deck_value = BadgeLabel("NOT CHECKED", tone="neutral")
        self.manual_status_combo = QComboBox()
        self.manual_status_combo.addItems(["Automatic", "Completed", "On Hold", "Dropped", "Not Interested"])

        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label)
        status_row.addWidget(self.status_value)
        status_row.addStretch()
        layout.addLayout(status_row)

        badges_row = QHBoxLayout()
        badges_row.addWidget(self.type_badge)
        badges_row.addWidget(self.reception_badge)
        badges_row.addStretch()
        layout.addLayout(badges_row)

        deck_row = QHBoxLayout()
        deck_row.addWidget(self.deck_label)
        deck_row.addWidget(self.deck_value)
        deck_row.addStretch()
        layout.addLayout(deck_row)

        self.manual_status_label = QLabel("Set status:")
        manual_status_row = QHBoxLayout()
        manual_status_row.addWidget(self.manual_status_label)
        manual_status_row.addWidget(self.manual_status_combo, 1)
        layout.addLayout(manual_status_row)

        self.snooze_label = QLabel("")
        self.snooze_label.setWordWrap(True)
        self.snooze_label.setProperty("context", "muted")
        layout.addWidget(self.snooze_label)

        self.rating_label = QLabel("Your Rating:")
        self.rating_combo = QComboBox()
        self.rating_combo.addItems(["Unrated", "★", "★★", "★★★", "★★★★", "★★★★★"])
        self.rating_combo.setToolTip("How much you personally enjoyed this game.")

        rating_row = QHBoxLayout()
        rating_row.addWidget(self.rating_label)
        rating_row.addWidget(self.rating_combo)
        rating_row.addStretch()
        layout.addLayout(rating_row)

        self.about_heading = SectionHeading("ABOUT")
        self.description = QLabel("")
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.description.setWordWrap(True)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.details_heading = SectionHeading("DETAILS")
        self.detail_text = QLabel("")
        self.detail_text.setWordWrap(True)
        self.detail_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        for widget in (
            self.about_heading, self.description, self.details_heading, self.detail_text,
        ):
            layout.addWidget(widget)

        self.refresh_label = QLabel("Refresh current game:")
        layout.addWidget(self.refresh_label)

        refresh_row = QHBoxLayout()
        self.refresh_buttons = {
            "hltb": QPushButton("HLTB"),
            "metadata": QPushButton("Genre / Tags"),
            "achievements": QPushButton("Achievements"),
        }
        refresh_tips = {
            "hltb": "Run a fresh HowLongToBeat lookup for the selected game.",
            "metadata": "Refresh genre and tag data for the selected game.",
            "achievements": "Refresh Steam achievement progress for the selected game.",
        }

        for source, button in self.refresh_buttons.items():
            button.setToolTip(refresh_tips[source])
            button.clicked.connect(
                lambda checked=False, key=source: self.refresh_requested.emit(key)
            )
            refresh_row.addWidget(button)

        refresh_row.addStretch()
        layout.addLayout(refresh_row)

        self.refresh_status = QLabel("")
        self.refresh_status.setWordWrap(True)
        layout.addWidget(self.refresh_status)

        self.trailer = TrailerPlayer(self)
        layout.addWidget(self.trailer)

        self.action_buttons = {
            "launch": QPushButton("Launch Game"),
            "install": QPushButton("Open Install Folder"),
            "steam": QPushButton("Steam Page"),
            "hltb": QPushButton("HLTB Page"),
            "manual_hltb": QPushButton("Set HLTB Match..."),
        }

        self.action_buttons["install"].setToolTip("Open the selected game's installation folder.")
        self.action_buttons["manual_hltb"].setToolTip("Assign a HowLongToBeat URL or game ID.")

        action_row = QHBoxLayout()
        for action, button in self.action_buttons.items():
            button.clicked.connect(
                lambda checked=False, key=action: self.action_requested.emit(key)
            )
            action_row.addWidget(button)

        action_row.addStretch()
        layout.addLayout(action_row)
        layout.addStretch()

        self._game_widgets = [
            self.image, self.title, self.status_label, self.status_value, self.type_badge,
            self.reception_badge, self.deck_label, self.deck_value,
            self.manual_status_label, self.manual_status_combo,
            self.snooze_label, self.rating_label, self.rating_combo,
            self.about_heading, self.description, self.details_heading, self.detail_text,
            self.refresh_label, *self.refresh_buttons.values(), self.refresh_status,
            self.trailer, *self.action_buttons.values(),
        ]

        self.setWidget(self.content)
        self.manual_status_combo.currentTextChanged.connect(self.status_changed.emit)
        self.rating_combo.currentIndexChanged.connect(self.rating_changed.emit)
        self.clear_game()

    def set_games(self, games):
        self.games = games

    def show_game(self, game, *, steam_type, rating, hltb_metric, hltb_text):
        self.game = game
        self.title.setText(game.name)
        self.title.setToolTip(game.name)
        self.trailer.set_game(game.app_id)
        self.set_status(game.effective_status())
        self.type_badge.set_badge(steam_type.upper(), "neutral")

        label, tone = reception_badge(game)
        self.reception_badge.set_badge(label, tone, public_reception_text(game))
        self.set_deck_compatibility(game)

        self.manual_status_combo.blockSignals(True)
        self.manual_status_combo.setCurrentText(game.manual_status or "Automatic")
        self.manual_status_combo.setEnabled(True)
        self.manual_status_combo.blockSignals(False)

        self.rating_combo.blockSignals(True)
        self.rating_combo.setCurrentIndex(rating if rating is not None else 0)
        self.rating_combo.setEnabled(True)
        self.rating_combo.blockSignals(False)

        self.update_text(game, hltb_metric, hltb_text, steam_type)
        self.set_refresh_status("")
        self.action_buttons["launch"].setEnabled(True)
        self.action_buttons["install"].setEnabled(
            game.installed is True and bool(game.install_path)
        )
        self.action_buttons["steam"].setEnabled(True)
        self.action_buttons["hltb"].setEnabled(bool(getattr(game, "hltb_web_link", None)))
        self.action_buttons["manual_hltb"].setEnabled(True)
        self._show_content(True)
        self._update_snooze_label(game)
        self._load_image(game)
        self._request_description(game)

    def set_deck_compatibility(self, game):
        deck = steam_deck_status(game)
        deck_tone = {"Verified": "positive", "Playable": "warning", "Unsupported": "danger"}.get(deck, "neutral")
        self.deck_value.set_badge(deck.upper(), deck_tone)
        self.deck_value.setToolTip("Steam Deck compatibility rating reported by Steam; ratings may change.")

    def _update_snooze_label(self, game):
        expires_at = get_snooze_expires_at(game.app_id)
        if expires_at is None:
            self.snooze_label.clear()
            self.snooze_label.setVisible(False)
            return

        expiration_date = datetime.fromtimestamp(expires_at).strftime("%B %d, %Y")
        self.snooze_label.setText(
            f"Temporarily Not Interested: hidden from recommendations until "
            f"{expiration_date}. The Library status and rating are unchanged."
        )
        self.snooze_label.setVisible(True)

    def update_text(self, game, hltb_metric, hltb_text, steam_type):
        self.description.setText(description_text(game))
        self.detail_text.setText(
            game_details_text(
                game, hltb_metric, hltb_text, steam_type, public_reception_text(game)
            )
        )

    def set_status(self, status):
        self.status_value.set_badge(status.upper(), status_badge_tone(status))

    def set_refresh_enabled(self, source, enabled, tooltip):
        button = self.refresh_buttons[source]
        button.setEnabled(enabled)
        button.setToolTip(tooltip)

    def set_manual_match_enabled(self, enabled):
        self.action_buttons["manual_hltb"].setEnabled(enabled)

    def set_refresh_status(self, message, tone=None):
        self.refresh_status.setText(message)
        self.refresh_status.setProperty("status", tone or "")

        style = self.refresh_status.style()
        if style is not None:
            style.unpolish(self.refresh_status)
            style.polish(self.refresh_status)

        self.refresh_status.update()

    def clear_game(self):
        self.game = None
        self._pixmap = None
        self.trailer.clear_game()
        self.title.setText("No game selected")
        self.image.setPixmap(QPixmap())
        self.image.setText("Select a game")
        self.description.clear()
        self.detail_text.clear()
        self.status_value.set_badge("NO GAME", "neutral")
        self.deck_value.set_badge("NOT CHECKED", "neutral")
        self.snooze_label.clear()
        self.set_refresh_status("")

        for combo, default in (
            (self.manual_status_combo, "Automatic"),
            (self.rating_combo, 0),
        ):
            was_blocked = combo.blockSignals(True)

            if isinstance(default, str):
                combo.setCurrentText(default)
            else:
                combo.setCurrentIndex(default)

            combo.setEnabled(False)
            combo.blockSignals(was_blocked)

        for button in (*self.refresh_buttons.values(), *self.action_buttons.values()):
            button.setEnabled(False)

        self._show_content(False)

    def _show_content(self, visible):
        self.empty_label.setVisible(not visible)

        for widget in self._game_widgets:
            widget.setVisible(visible)

    def _load_image(self, game):
        try:
            pixmap = QPixmap(str(get_game_image(game.app_id)))

            if pixmap.isNull():
                raise ValueError("Image could not be loaded.")

            self._pixmap = pixmap
            self.image.setText("")
            self.update_media_sizes()
        except Exception as error:  # noqa: BLE001
            self._pixmap = None
            self.image.setPixmap(QPixmap())
            self.image.setText("Image unavailable")
            print(f"Image failed for {game.name}: {error}")

    def _request_description(self, game):
        if game.steam_short_description is not None or game.app_id in self._pending_descriptions:
            return

        self._pending_descriptions.add(game.app_id)
        worker = StoreDescriptionWorker(game.app_id)
        worker.signals.loaded.connect(self._description_loaded)
        worker.signals.failed.connect(self._description_failed)
        QThreadPool.globalInstance().start(worker)

    def _description_loaded(self, app_id, text):
        self._pending_descriptions.discard(app_id)
        game = next((g for g in self.games if g.app_id == app_id), None)

        if game is not None:
            game.steam_short_description = text

            if self.game is not None and self.game.app_id == app_id:
                self.description.setText(description_text(game))

    def _description_failed(self, app_id, _error):
        self._pending_descriptions.discard(app_id)

    def set_display_preset(self, preset):
        self._preset = preset
        self.update_media_sizes()

    def update_media_sizes(self):
        margins = self.content.layout().contentsMargins()
        available = self.viewport().width() - margins.left() - margins.right()
        width = min(max(available, 1), 520)
        self.image.setFixedSize(width, int(width * 215 / 460))

        if self._pixmap is not None:
            self.image.setPixmap(
                self._pixmap.scaled(
                    self.image.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

        self._update_typography()

    def _update_typography(self):
        preset = self._preset
        width = self.viewport().width()
        title_size = preset["title_wide"] if width >= 560 else preset["title_narrow"]
        self.title.setStyleSheet(f"font-size: {title_size}pt; font-weight: bold;")

        heading_size = max(preset["detail_font"], 11)
        self.about_heading.setStyleSheet(f"font-size: {heading_size}pt;")
        self.details_heading.setStyleSheet(f"font-size: {heading_size}pt;")

        for widget in (
            self.description, self.detail_text, self.status_label, self.status_value,
            self.rating_label, self.deck_label, self.deck_value,
            self.refresh_label, self.refresh_status,
        ):
            font = widget.font()
            font.setPointSize(preset["detail_font"])
            widget.setFont(font)

        for widget in (
            self.manual_status_combo, self.rating_combo, *self.refresh_buttons.values(),
            *self.action_buttons.values(),
        ):
            font = widget.font()
            font.setPointSize(preset["detail_font"])
            widget.setFont(font)

    def stop_trailer(self):
        self.trailer.stop()

    def pause_trailer(self):
        self.trailer.pause()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start(0)

    def hideEvent(self, event):
        self.trailer.pause()
        super().hideEvent(event)
