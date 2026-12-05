import json

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    Qt,
    QThread,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from recommendations.persistence import (
    load_recommendation_state,
    load_saved_recommendations,
)
from recommendations.dismissals import clear_snooze, load_active_snoozes, snooze_game
from storage.database import save_manual_status
from recommendations.similar import SimilarGameIndex
from ui.recommendations.filter_panel import RecommendationsFilterPanel
from ui.recommendations.game_card import RecommendationGameCard
from ui.recommendations.media_loader import RecommendationMediaLoader
from ui.recommendations.selection import select_for_you_records
from ui.recommendations.formatting import (
    friendly_score, recommendation_explanation_html, recommendation_match_label,
    similarity_explanation_html, similarity_match_label,
)
from workers import RecommendationBuildWorker

FOR_YOU_LIMIT = 10
SIMILAR_SEARCH_LIMIT = 250
SIMILAR_RESULT_LIMIT = 50


class RecommendationsTab(QWidget):
    build_busy_changed = Signal(bool)
    manual_status_changed = Signal()
    snooze_changed = Signal()

    def __init__(self, games, parent=None):
        super().__init__(parent)

        self.games = list(games)
        self.games_by_id = {game.app_id: game for game in self.games}

        self.recommendation_records = []
        self.recommendations_by_id = {}

        self.for_you_records = []
        self.current_for_you_index = -1
        self._for_you_animation = None
        self._for_you_effect = None

        self.similar_index = None
        self.similar_reference_app_id = None
        self.similar_all_scores = []
        self.similar_scores = []
        self.similar_scores_by_id = {}
        self._snoozed_app_ids = set()

        self.media_loader = RecommendationMediaLoader(self)
        self.media_loader.description_loaded.connect(self._short_description_loaded)

        self.recommendation_state = None
        self.recommendation_thread = None
        self.recommendation_worker = None
        self._update_busy = False

        self._create_controls()
        self._create_layout()
        self._connect_signals()

        self.filters.set_games(self.games)

        self._populate_reference_games()
        self.refresh()

    def _create_controls(self):
        self.filters = RecommendationsFilterPanel(self)

        self.help_faq_button = QPushButton("Help / FAQ")
        self.help_faq_button.setToolTip(
            "Open setup help and answers for common SteamLibraryData issues."
        )

        self.mode_tabs = QTabWidget()

        self.for_you_page = QWidget()
        self.similar_page = QWidget()

        self.mode_tabs.addTab(
            self.for_you_page,
            "For You",
        )

        self.mode_tabs.addTab(
            self.similar_page,
            "Similar to a Game",
        )

        self.saved_status_label = QLabel("No saved recommendations.")
        self.saved_status_label.setWordWrap(True)

        self.rebuild_button = QPushButton("Build Recommendations")

        self.rebuild_progress = QProgressBar()
        self.rebuild_progress.setRange(0, 0)
        self.rebuild_progress.setTextVisible(False)
        self.rebuild_progress.setVisible(False)

        self.for_you_card = RecommendationGameCard("for_you", self)

        self.reference_combo = QComboBox()
        self.reference_combo.setEditable(True)
        self.reference_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.reference_combo.setMinimumWidth(350)

        reference_completer = self.reference_combo.completer()

        if reference_completer is not None:
            reference_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            reference_completer.setFilterMode(Qt.MatchFlag.MatchContains)
            reference_completer.setCompletionMode(
                QCompleter.CompletionMode.PopupCompletion
            )

        self.find_similar_button = QPushButton("Find Similar Backlog Games")

        self.similar_status_label = QLabel("Choose any owned game with genre/tag data.")
        self.similar_status_label.setWordWrap(True)

        self.similar_result_combo = QComboBox()
        self.similar_result_combo.setEditable(True)
        self.similar_result_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.similar_result_combo.setEnabled(False)

        result_completer = self.similar_result_combo.completer()

        if result_completer is not None:
            result_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            result_completer.setFilterMode(Qt.MatchFlag.MatchContains)
            result_completer.setCompletionMode(
                QCompleter.CompletionMode.PopupCompletion
            )

        self.similar_card = RecommendationGameCard("similar", self)

    def _create_layout(self):
        root_layout = QVBoxLayout(self)

        root_layout.setContentsMargins(
            10,
            10,
            10,
            10,
        )

        title_row = QHBoxLayout()
        title_row.addWidget(QLabel("<h2>Recommendations</h2>"))
        title_row.addStretch()
        title_row.addWidget(self.help_faq_button)
        root_layout.addLayout(title_row)

        root_layout.addWidget(self.filters)

        root_layout.addWidget(
            self.mode_tabs,
            1,
        )

        self._create_for_you_layout()
        self._create_similar_layout()

    def _create_for_you_layout(self):
        layout = QVBoxLayout(self.for_you_page)
        status_row = QHBoxLayout()
        status_row.addWidget(self.saved_status_label, 1)
        status_row.addWidget(self.rebuild_button)
        layout.addLayout(status_row)
        layout.addWidget(self.rebuild_progress)
        help_label = QLabel(
            "Browse up to ten personalized picks. "
            "Filters narrow the saved recommendation pool "
            "without rebuilding the recommendation model."
        )
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        layout.addWidget(self.for_you_card, 1)

    def _create_similar_layout(self):
        layout = QVBoxLayout(self.similar_page)
        reference_row = QHBoxLayout()
        reference_row.addWidget(QLabel("Reference game:"))
        reference_row.addWidget(self.reference_combo, 1)
        reference_row.addWidget(self.find_similar_button)
        layout.addLayout(reference_row)
        result_row = QHBoxLayout()
        result_row.addWidget(QLabel("Similar result:"))
        result_row.addWidget(self.similar_result_combo, 1)
        layout.addLayout(result_row)
        layout.addWidget(self.similar_status_label)
        layout.addWidget(self.similar_card, 1)

    def is_backlog_eligible(self, game):
        return self.filters.is_backlog_eligible(game)

    def _connect_signals(self):
        self.filters.changed.connect(self._filters_changed)

        self.rebuild_button.clicked.connect(self.rebuild_recommendations)
        self.for_you_card.not_interested_requested.connect(
            lambda: self._dismiss_recommendation("for_you")
        )
        self.similar_card.not_interested_requested.connect(
            lambda: self._dismiss_recommendation("similar")
        )

        self.for_you_card.steam_requested.connect(self._open_selected_for_you_steam)
        self.for_you_card.previous_requested.connect(self.previous_for_you)
        self.for_you_card.next_requested.connect(self.next_for_you)

        self.find_similar_button.clicked.connect(self.find_similar_games)

        reference_line_edit = self.reference_combo.lineEdit()

        if reference_line_edit is not None:
            reference_line_edit.returnPressed.connect(self._reference_return_pressed)

        self.similar_result_combo.currentIndexChanged.connect(
            self._similar_result_changed
        )

        self.similar_card.steam_requested.connect(self._open_selected_similar_steam)

        self.mode_tabs.currentChanged.connect(self._mode_changed)

        self.for_you_card.trailer.volume_changed.connect(
            self.similar_card.trailer.set_volume
        )

        self.similar_card.trailer.volume_changed.connect(
            self.for_you_card.trailer.set_volume
        )

    def set_games(self, games):
        self.games = list(games)

        self.games_by_id = {game.app_id: game for game in self.games}

        self.similar_index = None
        self.similar_all_scores = []
        self.similar_scores = []
        self.similar_scores_by_id = {}

        self._clear_similar_card()

        self.filters.set_games(self.games)

        self._populate_reference_games()

        self.refresh()

    def refresh(self):
        self.filters.set_games(self.games)
        self._snoozed_app_ids = load_active_snoozes()

        state = load_recommendation_state()
        rows = load_saved_recommendations()

        self.recommendation_state = state

        self.recommendation_records = []
        self.recommendations_by_id = {}

        for row in rows:
            (
                app_id,
                score,
                match_tier,
                explanation_json,
                row_generated_at,
            ) = row

            record = {
                "app_id": app_id,
                "score": score,
                "match_tier": match_tier,
                "explanation_json": explanation_json,
                "explanation": None,
                "explanation_loaded": False,
                "generated_at": row_generated_at,
            }

            self.recommendation_records.append(record)

            self.recommendations_by_id[app_id] = record

        self.recommendation_records.sort(
            key=lambda record: record["score"],
            reverse=True,
        )

        self._rebuild_for_you()
        self._apply_similar_filters()
        self._update_rebuild_controls()

    def refresh_snoozes(self):
        """Expire temporary hides on tab entry without loading or rescoring the model."""
        active = load_active_snoozes()
        if active != self._snoozed_app_ids:
            self._snoozed_app_ids = active
            self._filters_changed()

    def recommendation_build_running(self):
        return (
            self.recommendation_thread is not None
            and self.recommendation_thread.isRunning()
        )

    def set_update_busy(self, busy):
        self._update_busy = bool(busy)

        if self._update_busy:
            self.saved_status_label.setText(
                "Library data is currently being updated. "
                "Recommendations can be built after the update finishes or is cancelled."
            )
        else:
            self.refresh()

        self._update_rebuild_controls()

    def _update_rebuild_controls(self):
        building = self.recommendation_build_running()

        self.rebuild_progress.setVisible(building)

        if self._update_busy:
            self.rebuild_button.setEnabled(False)
            self.rebuild_button.setText("Data Update In Progress")
            self.rebuild_button.setToolTip(
                "Recommendations cannot be built while library data is being updated."
            )

            return

        self.rebuild_button.setToolTip("")

        if building:
            self.rebuild_button.setEnabled(False)
            self.rebuild_button.setText("Rebuilding Recommendations...")

        elif self.recommendation_state is None:
            self.rebuild_button.setEnabled(True)
            self.rebuild_button.setText("Build Recommendations")

        else:
            self.rebuild_button.setEnabled(True)
            self.rebuild_button.setText("Rebuild Recommendations")

    def rebuild_recommendations(self):
        if self._update_busy or self.recommendation_build_running():
            return

        self.saved_status_label.setText("Building personalized recommendations...")

        self.recommendation_thread = QThread(self)
        self.recommendation_worker = RecommendationBuildWorker()
        self.recommendation_worker.moveToThread(self.recommendation_thread)

        self.recommendation_thread.started.connect(self.recommendation_worker.run)
        self.recommendation_worker.succeeded.connect(self._recommendations_rebuilt)
        self.recommendation_worker.failed.connect(self._recommendations_rebuild_failed)
        self.recommendation_worker.finished.connect(self.recommendation_thread.quit)
        self.recommendation_worker.finished.connect(
            self.recommendation_worker.deleteLater
        )
        self.recommendation_thread.finished.connect(
            self._recommendation_thread_finished
        )
        self.recommendation_thread.finished.connect(
            self.recommendation_thread.deleteLater
        )

        self.build_busy_changed.emit(True)
        self.recommendation_thread.start()
        self._update_rebuild_controls()

    def _recommendations_rebuilt(self):
        self.refresh()

    def _recommendations_rebuild_failed(self, message):
        self.saved_status_label.setText("Recommendation rebuild failed.")
        detail = str(message)

        if "eligible backlog" in detail.casefold():
            detail = f"{detail}\n\n{self._recommendation_readiness_message()}"

        QMessageBox.warning(
            self,
            "Recommendations",
            detail,
        )

    def _recommendation_thread_finished(self):
        self.recommendation_worker = None
        self.recommendation_thread = None
        self._update_rebuild_controls()
        self.build_busy_changed.emit(False)

    def _filters_changed(self):
        self._rebuild_for_you()
        self._apply_similar_filters()

    def _recommendation_readiness_message(self):
        if not self.games:
            return (
                "The Steam library is empty. Use Maintenance > Refresh Steam Library "
                "before building recommendations."
            )

        eligible_games = [
            game
            for game in self.games
            if self.filters.is_backlog_eligible(game)
        ]
        unclassified = sum(
            1 for game in self.games if game.classification_updated_at is None
        )

        if not eligible_games:
            if unclassified:
                noun = "entry" if unclassified == 1 else "entries"
                verb = "needs" if unclassified == 1 else "need"

                return (
                    "No backlog-eligible games are classified yet. "
                    f"{unclassified:,} library {noun} still {verb} Steam "
                    "classification. Use Maintenance > Update Missing Data, then "
                    "build recommendations again."
                )

            return (
                "There are no backlog-eligible games in the current library. "
                "Check Steam classification and statuses in the Library."
            )

        backlog_games = [
            game for game in eligible_games if game.effective_status() == "Backlog"
        ]

        if not backlog_games:
            return (
                "There are currently no unplayed backlog games available for "
                "personalized recommendations."
            )

        content_ready = [game for game in backlog_games if game.genres or game.tags]

        if not content_ready:
            metadata_pending = sum(
                1 for game in backlog_games if not game.metadata_checked
            )

            if metadata_pending:
                return (
                    f"{metadata_pending:,} backlog game"
                    f"{'s' if metadata_pending != 1 else ''} still need Genre / Tag "
                    "data. Use Maintenance > Update Missing Data, then build "
                    "recommendations again."
                )

            return (
                "The eligible backlog currently has no usable Genre / Tag features "
                "for content-based recommendations."
            )

        return (
            "No eligible recommendation candidates were produced from the current "
            "library data. Try Update Missing Data, then rebuild recommendations."
        )

    def _rebuild_for_you(self):
        previous_app_id = None

        if 0 <= self.current_for_you_index < len(self.for_you_records):
            previous_app_id = self.for_you_records[self.current_for_you_index]["app_id"]

        self._cancel_for_you_animation()

        if self.recommendation_state is None:
            self.for_you_records = []
            self.saved_status_label.setText(
                "Recommendations have not been generated yet."
            )
            self._clear_for_you_card(
                "Use Build Recommendations above to create a personalized "
                "backlog shortlist from your current ratings and library data.",
                title="No recommendation build yet",
            )
            return

        if not self.recommendation_records:
            self.for_you_records = []
            self.saved_status_label.setText(
                "The current recommendation build has no eligible backlog candidates."
            )
            self._clear_for_you_card(
                self._recommendation_readiness_message(),
                title="No games to recommend",
            )
            return

        eligible = []

        for record in self.recommendation_records:
            game = self.games_by_id.get(record["app_id"])

            if game is None:
                continue

            if game.effective_status() != "Backlog":
                continue
            if game.app_id in self._snoozed_app_ids:
                continue
            if not self.filters.matches_game(game):
                continue

            eligible.append(record)

        self.for_you_records = select_for_you_records(eligible, self.games_by_id, FOR_YOU_LIMIT)

        if not self.for_you_records:
            self._update_saved_status(
                eligible_count=0,
                showing_count=0,
            )

            if self.filters.has_active_filters():
                message = (
                    "No saved recommendations match the current filters. "
                    "Use Clear Filters to return to the full recommendation pool."
                )
                title = "No recommendations match these filters"
            else:
                message = (
                    "The saved recommendation build does not contain any games "
                    "that are currently eligible in this library."
                )
                title = "No eligible recommendations"

            self._clear_for_you_card(
                message,
                title=title,
            )
            return

        selected_index = 0

        if previous_app_id is not None:
            for index, record in enumerate(self.for_you_records):
                if record["app_id"] == previous_app_id:
                    selected_index = index
                    break

        self.current_for_you_index = selected_index
        self._populate_for_you_card()

        self._update_saved_status(
            eligible_count=len(eligible),
            showing_count=len(self.for_you_records),
        )


    def _short_description_loaded(self, app_id, description):
        game = self.games_by_id.get(app_id)

        if game is None:
            return

        game.steam_short_description = description

        if 0 <= self.current_for_you_index < len(self.for_you_records):
            record = self.for_you_records[self.current_for_you_index]

            if record["app_id"] == app_id:
                self._render_for_you_text(game, record)

        selected_similar_app_id = self._selected_similar_app_id()

        if selected_similar_app_id == app_id:
            score = self.similar_scores_by_id.get(app_id)

            if score is not None:
                reference_game = self.games_by_id.get(self.similar_reference_app_id)
                reference_name = (
                    reference_game.name
                    if reference_game is not None
                    else "the selected game"
                )
                self._render_similar_text(game, score, reference_name)


    def _render_for_you_text(self, game, record):
        self.for_you_card.show_details(
            game,
            match_label=recommendation_match_label(record),
            score_text=friendly_score(record["score"]),
            score_tooltip=f"Exact recommendation score: {record['score']:.4f}",
            steam_type=self.filters.genre_tag_filter.display_steam_type(game),
            details_html=recommendation_explanation_html(game, self._explanation_for(record)),
        )

    def _render_similar_text(self, game, score, reference_name):
        self.similar_card.show_details(
            game,
            match_label=similarity_match_label(score.adjusted_similarity),
            score_text=friendly_score(score.adjusted_similarity),
            score_tooltip=f"Exact adjusted similarity: {score.adjusted_similarity:.4f}",
            steam_type=self.filters.genre_tag_filter.display_steam_type(game),
            details_html=similarity_explanation_html(game, score),
            context=f"Similar to {reference_name}",
        )

    def _populate_for_you_card(self):
        if not 0 <= self.current_for_you_index < len(self.for_you_records):
            self._clear_for_you_card("No recommendation selected.")
            return
        record = self.for_you_records[self.current_for_you_index]
        game = self.games_by_id.get(record["app_id"])
        if game is None:
            self._clear_for_you_card("The selected recommendation is unavailable.")
            return
        self.for_you_card.show_game(game)
        self.for_you_card.set_navigation(self.current_for_you_index, len(self.for_you_records))
        self._render_for_you_text(game, record)
        self.media_loader.request_image(game.app_id, self.for_you_card)
        self.media_loader.request_description(game)

    def _clear_for_you_card(self, message, title="No recommendation available"):
        self.current_for_you_index = -1
        self.for_you_card.clear(message, title)

    def previous_for_you(self):
        if len(self.for_you_records) <= 1:
            return

        if self._for_you_animation is not None:
            return

        new_index = (self.current_for_you_index - 1) % len(self.for_you_records)

        self._animate_to_for_you_index(new_index)

    def next_for_you(self):
        if len(self.for_you_records) <= 1:
            return

        if self._for_you_animation is not None:
            return

        new_index = (self.current_for_you_index + 1) % len(self.for_you_records)

        self._animate_to_for_you_index(new_index)

    def _animate_to_for_you_index(self, index):
        if not 0 <= index < len(self.for_you_records):
            return

        if index == self.current_for_you_index:
            return

        self.for_you_card.trailer.stop()

        effect = QGraphicsOpacityEffect(self.for_you_card.media_panel)

        effect.setOpacity(1.0)

        self.for_you_card.media_panel.setGraphicsEffect(effect)

        self._for_you_effect = effect

        animation = QPropertyAnimation(
            effect,
            b"opacity",
            self,
        )

        animation.setDuration(120)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._for_you_animation = animation

        animation.finished.connect(lambda: self._for_you_fade_out_finished(index))

        animation.start()

    def _for_you_fade_out_finished(self, index):
        if self._for_you_animation is not None:
            self._for_you_animation.deleteLater()
            self._for_you_animation = None

        if self._for_you_effect is None:
            return

        self.current_for_you_index = index
        self._populate_for_you_card()

        self._for_you_effect.setOpacity(0.0)

        animation = QPropertyAnimation(
            self._for_you_effect,
            b"opacity",
            self,
        )

        animation.setDuration(150)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._for_you_animation = animation

        animation.finished.connect(self._for_you_fade_in_finished)

        animation.start()

    def _for_you_fade_in_finished(self):
        if self._for_you_animation is not None:
            self._for_you_animation.deleteLater()
            self._for_you_animation = None

        if self._for_you_effect is None:
            return

        self.for_you_card.media_panel.setGraphicsEffect(None)

        self._for_you_effect = None

    def _cancel_for_you_animation(self):
        if self._for_you_animation is not None:
            self._for_you_animation.stop()
            self._for_you_animation.deleteLater()
            self._for_you_animation = None

        if self._for_you_effect is None:
            return

        self.for_you_card.media_panel.setGraphicsEffect(None)

        self._for_you_effect = None

    def _open_selected_for_you_steam(self):
        if not 0 <= self.current_for_you_index < len(self.for_you_records):
            return

        app_id = self.for_you_records[self.current_for_you_index]["app_id"]

        self._open_steam_page(app_id)

    def _update_saved_status(
        self,
        eligible_count,
        showing_count,
    ):
        state = self.recommendation_state

        if state is None:
            self.saved_status_label.setText("No saved recommendation build.")
            return

        (
            method,
            model_version,
            feature_version,
            _generated_at,
            training_game_count,
            rated_game_count,
            implicit_game_count,
            candidate_game_count,
        ) = state

        self.saved_status_label.setText(
            f"{len(self.recommendation_records)} saved recommendations"
            f" • {eligible_count} match filters"
            f" • showing {showing_count}"
            f" • {candidate_game_count} candidates scored"
            f" • {rated_game_count} rated games"
            f" • {implicit_game_count} implicit-only games"
            f" • {method}"
            f" • model {model_version}"
            f" • features {feature_version}"
            f" • {training_game_count} training games"
        )

    def _explanation_for(
        self,
        record,
    ):
        if record["explanation_loaded"]:
            return record["explanation"]

        record["explanation_loaded"] = True

        explanation_json = record["explanation_json"]

        if not explanation_json:
            record["explanation"] = None
            return None

        try:
            record["explanation"] = json.loads(explanation_json)
        except json.JSONDecodeError:
            record["explanation"] = None

        return record["explanation"]

    def _populate_reference_games(self):
        current_app_id = self.similar_reference_app_id

        self.reference_combo.blockSignals(True)

        self.reference_combo.clear()

        selectable_games = [game for game in self.games if game.genres or game.tags]

        selectable_games.sort(
            key=lambda game: (
                game.name.casefold(),
                game.app_id,
            )
        )

        selected_index = -1

        for index, game in enumerate(selectable_games):
            display_name = f"{game.name} ({game.app_id})"

            self.reference_combo.addItem(
                display_name,
                game.app_id,
            )

            if game.app_id == current_app_id:
                selected_index = index

        if selected_index >= 0:
            self.reference_combo.setCurrentIndex(selected_index)
        else:
            self.reference_combo.setCurrentIndex(-1)

            self.reference_combo.setEditText("")

        self.reference_combo.blockSignals(False)

    def _reference_return_pressed(self):
        reference_app_id = self._selected_reference_app_id()

        if reference_app_id is None:
            typed_name = self.reference_combo.currentText().strip().casefold()

            matches = [
                index
                for index in range(self.reference_combo.count())
                if self.reference_combo.itemText(index).rsplit(" (", 1)[0].casefold()
                == typed_name
            ]

            if len(matches) == 1:
                self.reference_combo.setCurrentIndex(matches[0])

        self.find_similar_games()

    def find_similar_games(self):
        reference_app_id = self._selected_reference_app_id()

        if reference_app_id is None:
            QMessageBox.information(
                self,
                "Similar Games",
                "Choose a game from the reference-game list first.",
            )

            return

        reference_game = self.games_by_id.get(reference_app_id)

        if reference_game is None:
            QMessageBox.warning(
                self,
                "Similar Games",
                "The selected reference game is no longer in the library.",
            )

            return

        if not reference_game.genres and not reference_game.tags:
            self.similar_reference_app_id = reference_app_id
            self.similar_all_scores = []
            self.similar_status_label.setText(
                f"{reference_game.name} does not have usable genre/tag metadata "
                "for similarity matching."
            )
            self._clear_similar_card(
                "Choose a reference game with Steam genres or SteamSpy tags.",
                title="Not enough metadata",
            )
            return

        self.similar_reference_app_id = reference_app_id

        if self.similar_index is None:
            self.similar_status_label.setText("Building the local similarity index…")

            self.similar_index = SimilarGameIndex(self.games)

        scores = self.similar_index.find_similar(
            reference_app_id,
            limit=SIMILAR_SEARCH_LIMIT,
            unplayed_only=True,
        )

        self.similar_all_scores = list(scores)

        # A fresh similarity search should start at its highest-scoring result.
        self._apply_similar_filters(preserve_selection=False)

    def _apply_similar_filters(self, *, preserve_selection=True):
        # Preserve navigation during filter changes, not a new reference search.
        previous_app_id = self._selected_similar_app_id() if preserve_selection else None
        previous_index = self.similar_result_combo.currentIndex() if preserve_selection else 0
        self.similar_result_combo.blockSignals(True)

        self.similar_result_combo.clear()

        self.similar_scores = []
        self.similar_scores_by_id = {}

        if self.similar_reference_app_id is None:
            self.similar_result_combo.setEnabled(False)
            self.similar_result_combo.blockSignals(False)
            self.similar_status_label.setText(
                "Choose any owned game with genre/tag data."
            )
            self._clear_similar_card(
                "Choose a reference game, then find similar unplayed backlog games.",
                title="Choose a reference game",
            )
            return

        if not self.similar_all_scores:
            self.similar_result_combo.setEnabled(False)
            self.similar_result_combo.blockSignals(False)

            reference_game = self.games_by_id.get(self.similar_reference_app_id)
            reference_name = (
                reference_game.name
                if reference_game is not None
                else "the selected game"
            )

            self.similar_status_label.setText(
                f"No similar unplayed backlog games were found for {reference_name}."
            )
            self._clear_similar_card(
                "No eligible unplayed games with sufficient content similarity "
                "were found for this reference game.",
                title="No similar games found",
            )
            return

        for score in self.similar_all_scores:
            game = self.games_by_id.get(score.app_id)

            if game is None:
                continue

            if game.effective_status() != "Backlog":
                continue
            if game.app_id in self._snoozed_app_ids:
                continue
            if not self.filters.matches_game(game):
                continue

            self.similar_scores.append(score)

            self.similar_scores_by_id[score.app_id] = score

            if len(self.similar_scores) >= SIMILAR_RESULT_LIMIT:
                break

        for score in self.similar_scores:
            game = self.games_by_id.get(score.app_id)

            if game is None:
                continue

            display_text = (
                f"{game.name} - {friendly_score(score.adjusted_similarity)}"
            )

            self.similar_result_combo.addItem(
                display_text,
                score.app_id,
            )

        has_results = bool(self.similar_scores)

        self.similar_result_combo.setEnabled(has_results)

        self.similar_result_combo.blockSignals(False)

        reference_game = self.games_by_id.get(self.similar_reference_app_id)

        reference_name = (
            reference_game.name if reference_game is not None else "the selected game"
        )

        if not has_results:
            if self.filters.has_active_filters():
                self.similar_status_label.setText(
                    f"Similar games were found for {reference_name}, but none match "
                    "the current filters."
                )
                message = (
                    "No Similar-to-a-Game results match the current filters. "
                    "Use Clear Filters to see the available matches."
                )
                title = "No similar games match these filters"
            else:
                self.similar_status_label.setText(
                    f"No eligible similar backlog games were found for {reference_name}."
                )
                message = (
                    "No eligible unplayed backlog games remain for this reference game."
                )
                title = "No similar games found"

            self._clear_similar_card(
                message,
                title=title,
            )

            return

        self.similar_status_label.setText(
            f"Showing {len(self.similar_scores)} "
            f"filtered results similar to "
            f"{reference_name}. "
            f"This view uses content similarity, "
            f"not your global taste profile."
        )

        selected_index = next(
            (index for index, score in enumerate(self.similar_scores)
             if score.app_id == previous_app_id),
            None,
        )
        if selected_index is None:
            # If the selected game was dismissed, advance to the next result.
            selected_index = min(max(previous_index, 0), len(self.similar_scores) - 1)

        self.similar_result_combo.setCurrentIndex(selected_index)
        self._show_similar_score(self.similar_scores[selected_index])

    def _dismiss_recommendation(self, mode):
        if self._update_busy or self.recommendation_build_running():
            QMessageBox.information(
                self,
                "Not Interested",
                "Finish the current update or recommendation build first.",
            )
            return

        if mode == "for_you":
            if not 0 <= self.current_for_you_index < len(self.for_you_records):
                return
            app_id = self.for_you_records[self.current_for_you_index]["app_id"]
            button = self.for_you_card.not_interested_button
        else:
            app_id = self._selected_similar_app_id()
            button = self.similar_card.not_interested_button

        game = self.games_by_id.get(app_id)
        if game is None:
            return

        menu = QMenu(self)
        temporary_action = menu.addAction("Hide for 30 days")
        permanent_action = menu.addAction("Not Interested (until I change it)")
        chosen = menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        if chosen is None:
            return

        try:
            if chosen == temporary_action:
                snooze_game(game.app_id, days=30)
                self._snoozed_app_ids.add(game.app_id)
            elif chosen == permanent_action:
                previous_status = game.manual_status
                game.manual_status = "Not Interested"
                try:
                    save_manual_status(game)
                    clear_snooze(game.app_id)
                except Exception:
                    game.manual_status = previous_status
                    raise
                self._snoozed_app_ids.discard(game.app_id)
            else:
                return
        except Exception as error:
            QMessageBox.warning(self, "Not Interested", f"Could not save your choice:\n\n{error}")
            return

        # Only filter cached scores; a full model rebuild is deferred until Recommendations is re-entered or explicitly rebuilt.
        self._filters_changed()
        if chosen == permanent_action:
            self.manual_status_changed.emit()
        else:
            self.snooze_changed.emit()

    def _selected_reference_app_id(self):
        current_index = self.reference_combo.currentIndex()

        current_text = self.reference_combo.currentText().strip()

        if current_index >= 0:
            item_text = self.reference_combo.itemText(current_index)

            if item_text == current_text:
                return self.reference_combo.itemData(current_index)

        for index in range(self.reference_combo.count()):
            if (
                self.reference_combo.itemText(index).casefold()
                == current_text.casefold()
            ):
                return self.reference_combo.itemData(index)

        return None

    def _similar_result_changed(
        self,
        index,
    ):
        if index < 0:
            return

        app_id = self.similar_result_combo.itemData(index)

        score = self.similar_scores_by_id.get(app_id)

        if score is None:
            return

        self._show_similar_score(score)

    def _show_similar_score(self, score):
        game = self.games_by_id.get(score.app_id)
        reference_game = self.games_by_id.get(self.similar_reference_app_id)
        if game is None:
            self._clear_similar_card()
            return
        reference_name = reference_game.name if reference_game is not None else "the selected game"
        self.similar_card.show_game(game)
        self._render_similar_text(game, score, reference_name)
        self.media_loader.request_image(game.app_id, self.similar_card)
        self.media_loader.request_description(game)

    def _clear_similar_card(self, message="Choose a reference game to find similar backlog games.",
                            title="No similar game selected"):
        self.similar_card.clear(message, title)

    def _open_selected_similar_steam(self):
        app_id = self._selected_similar_app_id()

        if app_id is None:
            return

        self._open_steam_page(app_id)

    def _selected_similar_app_id(self):
        index = self.similar_result_combo.currentIndex()

        if index < 0:
            return None

        return self.similar_result_combo.itemData(index)

    @staticmethod
    def _open_steam_page(app_id):
        QDesktopServices.openUrl(QUrl(f"https://store.steampowered.com/app/{app_id}/"))


    def refresh_theme(self):
        self.for_you_card.refresh_theme()
        self.similar_card.refresh_theme()

    def showEvent(self, event):
        super().showEvent(event)
        for card in (self.for_you_card, self.similar_card):
            card.update_responsive_typography(self.width())
            card.update_media_size()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for card in (self.for_you_card, self.similar_card):
            card.update_responsive_typography(self.width())

    def _mode_changed(self, index):
        if index == 0:
            self.similar_card.trailer.pause()
        else:
            self.for_you_card.trailer.pause()

    def hideEvent(self, event):
        self.for_you_card.trailer.pause()
        self.similar_card.trailer.pause()
        super().hideEvent(event)

