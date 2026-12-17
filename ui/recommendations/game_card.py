"""Reusable presentation widget for both Recommendations result modes."""

from PySide6.QtCore import Qt, QTimer, Signal

from PySide6.QtGui import QPalette, QPixmap

from PySide6.QtWidgets import (

    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSplitter, QTextBrowser, QVBoxLayout, QWidget,

)

from ui.game_display import description_text, public_reception_text, reception_badge, status_badge_tone

from ui.recommendations.formatting import achievement_text, format_hours, last_played_text

from ui.semantic_widgets import BadgeLabel, SectionHeading, StatTile

from ui.trailer_player import TrailerPlayer

CARD_IMAGE_WIDTH = 400

CARD_IMAGE_HEIGHT = 187

class RecommendationGameCard(QWidget):

    """Owns layout, presentation, image scaling and trailers not result selection."""
    steam_requested = Signal()
    not_interested_requested = Signal()
    previous_requested = Signal()
    next_requested = Signal()

    def __init__(self, mode, parent=None):

        if mode not in {"for_you", "similar"}:
            raise ValueError(f"Unknown recommendation card mode: {mode}")
        super().__init__(parent)
        self.mode = mode
        self.current_app_id = None
        self._image_pixmap = None
        self._responsive_width = 0
        self._image_timer = QTimer(self)
        self._image_timer.setSingleShot(True)
        self._image_timer.timeout.connect(self.update_media_size)
        self.media_panel = QScrollArea()
        self.media_panel.setFrameShape(QFrame.Shape.StyledPanel)
        self.media_panel.setObjectName("recommendationMediaPanel")
        self.media_panel.setProperty("card", True)
        self.media_panel.setWidgetResizable(True)
        self.media_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.media_panel.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.media_panel.setMinimumWidth(500)
        self.media_panel.setMaximumWidth(860)
        self.media_content = QWidget()
        left = QVBoxLayout(self.media_content)
        left.setContentsMargins(14, 14, 14, 14)
        left.setSpacing(10)
        self.image = QLabel("No recommendation selected" if mode == "for_you" else "Choose a reference game")
        self.image.setFixedSize(CARD_IMAGE_WIDTH, CARD_IMAGE_HEIGHT)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.trailer = TrailerPlayer(self)
        self.steam_button = QPushButton("Steam Page")
        self.steam_button.setEnabled(False)
        self.steam_button.clicked.connect(lambda *_: self.steam_requested.emit())
        self.not_interested_button = QPushButton("Not Interested...")
        self.not_interested_button.setEnabled(False)
        self.not_interested_button.setToolTip(
            "Hide this suggestion for 30 days or mark it permanently Not Interested."
        )
        self.not_interested_button.clicked.connect(
            lambda *_: self.not_interested_requested.emit()
        )
        left.addStretch(1)
        left.addWidget(self.image, alignment=Qt.AlignmentFlag.AlignHCenter)
        left.addSpacing(8)
        left.addWidget(self.trailer)
        steam_row = QHBoxLayout()
        steam_row.addWidget(self.steam_button)
        steam_row.addWidget(self.not_interested_button)
        steam_row.addStretch()
        left.addLayout(steam_row)
        left.addStretch(1)
        if mode == "for_you":
            self.previous_button = QPushButton("Previous")
            self.position_label = QLabel("0 of 0")
            self.position_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.next_button = QPushButton("Next")
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.previous_button.clicked.connect(lambda *_: self.previous_requested.emit())
            self.next_button.clicked.connect(lambda *_: self.next_requested.emit())
            navigation = QHBoxLayout()
            navigation.addWidget(self.previous_button)
            navigation.addWidget(self.position_label, 1)
            navigation.addWidget(self.next_button)
            left.addLayout(navigation)
        self.media_panel.setWidget(self.media_content)
        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        self.title = QLabel("No recommendation selected" if mode == "for_you" else "No similar game selected")
        self.title.setWordWrap(True)
        right.addWidget(self.title)
        self.match_badge = BadgeLabel("TOP PICK" if mode == "for_you" else "SIMILARITY", tone="accent")
        self.score_badge = BadgeLabel("- MATCH", tone="accent")
        self.status_badge = BadgeLabel("", tone="neutral")
        self.type_badge = BadgeLabel("", tone="neutral")
        self.reception_badge = BadgeLabel("", tone="neutral")
        primary = QHBoxLayout()
        primary.addWidget(self.match_badge)
        primary.addWidget(self.score_badge)
        primary.addStretch()
        right.addLayout(primary)
        secondary = QHBoxLayout()
        for badge in (self.status_badge, self.type_badge, self.reception_badge):
            secondary.addWidget(badge)
        secondary.addStretch()
        right.addLayout(secondary)
        if mode == "similar":
            self.context_label = QLabel("")
            self.context_label.setProperty("context", "muted")
            self.context_label.setWordWrap(True)
            right.addWidget(self.context_label)
        self.about_heading = SectionHeading("ABOUT")
        self.description = QLabel("")
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.description.setWordWrap(True)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.glance_heading = SectionHeading("AT A GLANCE")
        right.addWidget(self.about_heading)
        right.addWidget(self.description)
        right.addWidget(self.glance_heading)
        self.stats = {
            "playtime": StatTile("Steam Playtime"),
            "main": StatTile("Main Story"),
            "main_extra": StatTile("Main + Extra"),
            "completionist": StatTile("Completionist"),
            "achievements": StatTile("Achievements"),
            "last_played": StatTile("Last Played"),
        }
        stat_grid = QGridLayout()
        stat_grid.setHorizontalSpacing(8)
        stat_grid.setVerticalSpacing(8)
        for index, stat_name in enumerate(self.stats):
            stat_grid.addWidget(self.stats[stat_name], index // 3, index % 3)
        right.addLayout(stat_grid)
        self.details = QTextBrowser()
        self.details.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.details.setFont(self._font_at_size(self.details.font(), 11))
        self._refresh_details_style()
        right.addWidget(self.details, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.media_panel)
        self.splitter.addWidget(right_widget)
        self.splitter.setStretchFactor(0, 6)
        self.splitter.setStretchFactor(1, 7)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([760, 840])
        self.splitter.splitterMoved.connect(lambda *_: self._image_timer.start(0))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)
        self.update_responsive_typography(self.width())
        self._image_timer.start(0)

    @staticmethod

    def _font_at_size(font, points):

        font.setPointSize(points)
        return font

    def show_game(self, game):

        """Change the media's game identity; caller subsequently supplies image and details."""
        self.current_app_id = game.app_id
        self.trailer.set_game(game.app_id)
        self.steam_button.setEnabled(True)
        self.not_interested_button.setEnabled(True)
        self.image.setPixmap(QPixmap())
        self.image.setText("Loading image…")
        self._image_pixmap = None

    def show_details(self, game, *, match_label, score_text, score_tooltip,

                     steam_type, details_html, context=""):
        self.title.setText(game.name)
        self.match_badge.set_badge(match_label.upper(), "accent")
        self.score_badge.set_badge(f"{score_text} MATCH", "accent", score_tooltip)
        status = game.effective_status()
        self.status_badge.set_badge(status.upper(), status_badge_tone(status))
        self.type_badge.set_badge(steam_type.upper(), "neutral")
        reception_label, tone = reception_badge(game)
        self.reception_badge.set_badge(reception_label, tone, public_reception_text(game))
        self.description.setText(description_text(game))
        self.details.setHtml(details_html)
        if self.mode == "similar":
            self.context_label.setText(context)
        values = {
            "playtime": f"{(game.playtime_minutes or 0) / 60:.1f} h",
            "main": format_hours(game.hltb_main),
            "main_extra": format_hours(game.hltb_main_extra),
            "completionist": format_hours(game.hltb_completionist),
            "achievements": achievement_text(game),
            "last_played": last_played_text(game),
        }
        for name, value in values.items():
            self.stats[name].set_value(value)

    def set_navigation(self, index, total):

        if self.mode != "for_you":
            return
        self.position_label.setText(f"{index + 1} of {total}")
        self.previous_button.setEnabled(total > 1)
        self.next_button.setEnabled(total > 1)

    def clear(self, message, title):

        self.current_app_id = None
        self._image_pixmap = None
        self.image.setPixmap(QPixmap())
        self.image.setText(title)
        self.trailer.clear_game()
        self.steam_button.setEnabled(False)
        self.not_interested_button.setEnabled(False)
        self.title.setText(title)
        self.match_badge.set_badge("TOP PICK" if self.mode == "for_you" else "SIMILARITY", "neutral")
        self.score_badge.set_badge("- MATCH", "neutral")
        self.status_badge.set_badge("NO SELECTION", "neutral")
        self.type_badge.set_badge("-", "neutral")
        self.reception_badge.set_badge("-", "neutral")
        self.description.setText(message)
        self.details.clear()
        if self.mode == "for_you":
            self.position_label.setText("0 of 0")
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
        else:
            self.context_label.setText("")
        for tile in self.stats.values():
            tile.set_value("-")

    def set_image(self, app_id, path):

        """Ignore images from a previously selected game."""
        if app_id != self.current_app_id:
            return
        pixmap = QPixmap(path) if path else QPixmap()
        if pixmap.isNull():
            self._image_pixmap = None
            self.image.setPixmap(QPixmap())
            self.image.setText("Image unavailable")
            return
        self._image_pixmap = pixmap
        self.update_media_size()

    def update_media_size(self):

        layout = self.media_content.layout()
        margins = layout.contentsMargins()
        available = self.media_panel.viewport().contentsRect().width() - margins.left() - margins.right()
        width = max(320, min(available, 720))
        self.image.setFixedSize(width, int(width * CARD_IMAGE_HEIGHT / CARD_IMAGE_WIDTH))
        if self._image_pixmap is not None:
            scaled = self._image_pixmap.scaled(
                self.image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.image.setText("")
            self.image.setPixmap(scaled)

    def update_responsive_typography(self, width):

        if width >= 1700:
            title_size, detail_size = 21, 13
        elif width >= 1350:
            title_size, detail_size = 19, 12
        else:
            title_size, detail_size = 17, 11
        if width == self._responsive_width:
            return
        self._responsive_width = width
        self.title.setStyleSheet(f"font-size: {title_size}pt; font-weight: bold;")
        self.details.setFont(self._font_at_size(self.details.font(), detail_size))

    def _refresh_details_style(self):

        accent = self.details.palette().color(QPalette.ColorRole.Highlight).name()
        muted = self.details.palette().color(QPalette.ColorRole.PlaceholderText).name()
        self.details.document().setDefaultStyleSheet(
            f"h3 {{ color: {accent}; margin-top: 14px; margin-bottom: 5px; }}"
            "p { margin-top: 3px; margin-bottom: 10px; }"
            f".muted {{ color: {muted}; }}"
        )

    def refresh_theme(self):

        self._refresh_details_style()
        style = self.media_panel.style()
        style.unpolish(self.media_panel)
        style.polish(self.media_panel)
        self.media_panel.update()
        self.update()

    def resizeEvent(self, event):

        super().resizeEvent(event)
        self._image_timer.start(0)
