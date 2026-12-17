from threading import Event

import requests

from PySide6.QtCore import QObject, Signal, Slot

from api.achievements_api import (
    SteamAchievementCancelled,
    get_achievement_totals,
)
from api.hltb_api import HLTBError, HLTBUnavailableError
from api.steam_api import (
    SteamApiError,
    SteamRateLimitError,
    SteamStoreDetailsUnavailable,
    get_store_feature_ids,
    get_steam_deck_compatibilities,
    STEAM_DECK_BATCH_SIZE,
    SteamApiKeyRejected,
    SteamClassificationCancelled,
    classify_owned_apps,
    get_owned_games,
)
from api.steamspy_api import SteamSpyError
from game_updates import update_achievement_from_sources
from local_steam import (
    find_steam_directory,
    get_private_app_ids,
)


def _format_worker_error(error):
    if isinstance(
        error,
        (
            SteamApiError,
            SteamApiKeyRejected,
            HLTBError,
            SteamSpyError,
        ),
    ):
        return str(error)

    return f"{type(error).__name__}: {error}"


class RecommendationBuildWorker(QObject):
    succeeded = Signal()
    failed = Signal(str)
    finished = Signal()

    @Slot()
    def run(self):
        try:
            from recommendations.engine import generate_and_save_recommendations

            generate_and_save_recommendations()
            self.succeeded.emit()

        except Exception as error:  # noqa: BLE001
            self.failed.emit(
                f"Recommendation rebuild failed. {type(error).__name__}: {error}"
            )

        finally:
            self.finished.emit()


class SteamLibraryRefreshWorker(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, steam_id, steam_api_key):
        super().__init__()

        self.steam_id = steam_id
        self.steam_api_key = steam_api_key
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    @Slot()
    def run(self):
        try:
            if self._cancel_requested.is_set():
                return

            games = get_owned_games(
                self.steam_id,
                self.steam_api_key,
            )

            if not self._cancel_requested.is_set():
                self.succeeded.emit(games)

        except SteamApiError as error:
            if not self._cancel_requested.is_set():
                self.failed.emit(str(error))

        except Exception as error:  # noqa: BLE001
            if not self._cancel_requested.is_set():
                self.failed.emit(
                    "An unexpected error occurred while refreshing the "
                    "Steam library. "
                    f"{type(error).__name__}: {error}"
                )

        finally:
            self.finished.emit()


class SteamClassificationWorker(QObject):
    status_changed = Signal(str)

    # app_type, page_number, owned_matches
    progress_changed = Signal(str, int, int)

    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        owned_app_ids,
        steam_api_key,
    ):
        super().__init__()

        self.owned_app_ids = set(owned_app_ids)
        self.steam_api_key = steam_api_key
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    def _report_progress(
        self,
        app_type,
        page_number,
        owned_matches,
    ):
        self.status_changed.emit(
            f"Steam Classification: "
            f"Scanning {app_type} "
            f"(page {page_number}, "
            f"{owned_matches} owned matches)..."
        )

        self.progress_changed.emit(
            app_type,
            page_number,
            owned_matches,
        )

    @Slot()
    def run(self):
        try:
            if self._cancel_requested.is_set():
                return

            classifications = classify_owned_apps(
                owned_app_ids=self.owned_app_ids,
                steam_api_key=self.steam_api_key,
                cancel_requested=self._cancel_requested.is_set,
                progress_callback=self._report_progress,
            )

            if not self._cancel_requested.is_set():
                self.succeeded.emit(classifications)

        except SteamClassificationCancelled:
            # Cancellation is an expected control path,
            # not an update failure.
            pass

        except SteamApiError as error:
            if not self._cancel_requested.is_set():
                self.failed.emit(str(error))

        except Exception as error:  # noqa: BLE001
            if not self._cancel_requested.is_set():
                self.failed.emit(
                    "An unexpected error occurred during Steam classification. "
                    f"{type(error).__name__}: {error}"
                )

        finally:
            self.finished.emit()


class AchievementUpdateWorker(QObject):
    status_changed = Signal(str)
    progress_changed = Signal(int, int)
    item_failed = Signal(str)
    item_failed_detail = Signal(object, str)  # app_id (or None for global errors), message
    finished = Signal()

    def __init__(
        self,
        games,
        steam_id,
        steam_api_key,
        task_name,
        action_text,
    ):
        super().__init__()

        self.games = list(games)
        self.steam_id = steam_id
        self.steam_api_key = steam_api_key
        self.task_name = task_name
        self.action_text = action_text
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    @Slot()
    def run(self):
        total = len(self.games)

        try:
            if self._cancel_requested.is_set():
                return

            self.status_changed.emit(
                f"{self.task_name}: Loading Steam achievement totals..."
            )

            try:
                bulk_totals = get_achievement_totals(
                    self.steam_id,
                    self.steam_api_key,
                    (game.app_id for game in self.games),
                    cancel_requested=self._cancel_requested.is_set,
                )

            except SteamAchievementCancelled:
                return

            except (
                SteamApiKeyRejected,
                SteamApiError,
            ) as error:
                if not self._cancel_requested.is_set():
                    message = (
                        f"{self.task_name} could not load Steam "
                        f"achievement totals: {_format_worker_error(error)}"
                    )
                    self.item_failed.emit(message)
                    self.item_failed_detail.emit(None, message)

                return

            except Exception as error:  # noqa: BLE001
                if not self._cancel_requested.is_set():
                    message = (
                        f"{self.task_name} could not prepare achievement updates: "
                        f"{_format_worker_error(error)}"
                    )
                    self.item_failed.emit(message)
                    self.item_failed_detail.emit(None, message)

                return

            if self._cancel_requested.is_set():
                return

            steam_dir = find_steam_directory()
            private_app_ids = None

            if steam_dir is not None:
                private_app_ids = get_private_app_ids(
                    self.steam_id,
                    steam_dir=steam_dir,
                )

            for index, game in enumerate(
                self.games,
                start=1,
            ):
                if self._cancel_requested.is_set():
                    break

                self.status_changed.emit(f"{self.action_text} {game.name}...")

                try:
                    update_achievement_from_sources(
                        game=game,
                        steam_id=self.steam_id,
                        steam_api_key=self.steam_api_key,
                        bulk_totals=bulk_totals,
                        steam_dir=steam_dir,
                        private_app_ids=private_app_ids,
                    )

                except Exception as error:  # noqa: BLE001
                    if self._cancel_requested.is_set():
                        break

                    message = (
                        f"{self.task_name} failed for "
                        f"{game.name}: "
                        f"{_format_worker_error(error)}"
                    )
                    self.item_failed.emit(message)
                    self.item_failed_detail.emit(game.app_id, message)

                self.progress_changed.emit(
                    index,
                    total,
                )

                if self._cancel_requested.is_set():
                    break

        finally:
            self.finished.emit()


class BatchUpdateWorker(QObject):
    status_changed = Signal(str)
    progress_changed = Signal(int, int)
    item_failed = Signal(str)
    item_failed_detail = Signal(object, str)  # app_id (or None for global errors), message
    finished = Signal()

    def __init__(
        self,
        games,
        updater,
        task_name,
        action_text,
        cancel_aware=False,
    ):
        super().__init__()

        self.games = games
        self.updater = updater
        self.task_name = task_name
        self.action_text = action_text
        self.cancel_aware = cancel_aware
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    @Slot()
    def run(self):
        total = len(self.games)

        try:
            for index, game in enumerate(self.games, start=1):
                if self._cancel_requested.is_set():
                    break

                self.status_changed.emit(f"{self.action_text} {game.name}...")

                try:
                    if self.cancel_aware:
                        self.updater(
                            game,
                            cancel_requested=self._cancel_requested.is_set,
                        )
                    else:
                        self.updater(game)

                except HLTBUnavailableError as error:
                    if self._cancel_requested.is_set():
                        break

                    # The lookup service is down: do not fail hundreds of games
                    # individually. Other combined-update sources can continue.
                    remaining = total - index + 1
                    message = (
                        f"HLTB is unavailable: {_format_worker_error(error)} "
                        f"Stopped with {remaining} game(s) unprocessed. "
                        "Their existing data was preserved."
                    )
                    self.status_changed.emit(message)
                    self.item_failed.emit(message)
                    self.item_failed_detail.emit(None, message)
                    break

                except Exception as error:  # noqa: BLE001
                    if self._cancel_requested.is_set():
                        break

                    message = (
                        f"{self.task_name} failed for "
                        f"{game.name}: "
                        f"{_format_worker_error(error)}"
                    )
                    self.item_failed.emit(message)
                    self.item_failed_detail.emit(game.app_id, message)

                self.progress_changed.emit(index, total)

                if self._cancel_requested.is_set():
                    break

        finally:
            self.finished.emit()


class SteamFeatureUpdateWorker(QObject):
    """Paced Steam Store lookups with cancellable rate-limit cooldowns."""

    status_changed = Signal(str)
    progress_changed = Signal(int, int)
    item_failed = Signal(int, str)
    finished = Signal()

    def __init__(self, games, request_interval=1.5, rate_limit_delays=(30, 60, 120)):
        super().__init__()
        self.games = list(games)
        self.request_interval = request_interval
        self.rate_limit_delays = tuple(rate_limit_delays)
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    @Slot()
    def run(self):
        from storage.database import mark_steam_feature_unavailable, save_steam_feature_data
        import time

        try:
            with requests.Session() as session:
                total = len(self.games)
                self.status_changed.emit(f"Steam Features: Starting {total:,} game checks...")
                for index, game in enumerate(self.games, 1):
                    if self._cancel_requested.is_set():
                        break

                    self.status_changed.emit(f"Steam Features: Checking {index:,}/{total:,} - {game.name}...")
                    started = time.monotonic()
                    stop_for_rate_limit = False
                    try:
                        category_ids = None
                        for retry, delay in enumerate((*self.rate_limit_delays, None)):
                            if self._cancel_requested.is_set():
                                break
                            try:
                                category_ids = get_store_feature_ids(game.app_id, session=session)
                                break
                            except SteamRateLimitError:
                                if delay is None:
                                    raise
                                self.status_changed.emit(
                                    f"Steam Features: Steam rate limited at {index:,}/{total:,}; "
                                    f"cooling down {delay}s (retry {retry + 1}/{len(self.rate_limit_delays)})..."
                                )
                                if self._cancel_requested.wait(delay):
                                    break

                        if self._cancel_requested.is_set():
                            break
                        if category_ids is None:
                            raise SteamApiError("Steam Store returned no feature result.")

                        old_ids = game.steam_feature_ids
                        old_checked = game.steam_features_checked
                        old_updated = game.steam_features_updated_at
                        old_unavailable = game.steam_features_unavailable
                        game.steam_feature_ids = category_ids
                        game.steam_features_checked = True
                        game.steam_features_updated_at = None
                        try:
                            save_steam_feature_data(game)
                        except Exception:
                            game.steam_feature_ids = old_ids
                            game.steam_features_checked = old_checked
                            game.steam_features_updated_at = old_updated
                            game.steam_features_unavailable = old_unavailable
                            raise
                    except SteamStoreDetailsUnavailable:
                        if self._cancel_requested.is_set():
                            break
                        try:
                            mark_steam_feature_unavailable(game)
                        except Exception as error:  # noqa: BLE001
                            self.item_failed.emit(game.app_id, f"Steam Features failed for {game.name}: {_format_worker_error(error)}")
                    except SteamRateLimitError as error:
                        self.item_failed.emit(game.app_id, f"Steam Features failed for {game.name}: {_format_worker_error(error)}")
                        stop_for_rate_limit = True
                    except Exception as error:  # noqa: BLE001
                        if self._cancel_requested.is_set():
                            break
                        self.item_failed.emit(game.app_id, f"Steam Features failed for {game.name}: {_format_worker_error(error)}")

                    self.progress_changed.emit(index, len(self.games))
                    if stop_for_rate_limit:
                        self.status_changed.emit(
                            f"Steam Features: Rate limit persisted after retries; "
                            f"stopped at {index:,}/{total:,}. Remaining games stay unchecked."
                        )
                        break
                    if index < len(self.games):
                        remaining = max(0.0, self.request_interval - (time.monotonic() - started))
                        if self._cancel_requested.wait(remaining):
                            break
        finally:
            self.finished.emit()


class SteamDeckCompatibilityWorker(QObject):
    """Batch-fetch Steam Deck ratings without blocking the UI.

    Commits each explicit rating independently. Missing items and failed requests
    stay unchecked, and cancellation preserves completed results.
    """

    status_changed = Signal(str)
    progress_changed = Signal(int, int)
    item_failed = Signal(str)
    item_failed_detail = Signal(object, str)
    finished = Signal()

    def __init__(self, games, batch_size=STEAM_DECK_BATCH_SIZE,
                 request_interval=1.5, rate_limit_delays=(30, 60, 120)):
        super().__init__()
        if type(batch_size) is not int or not (1 <= batch_size <= STEAM_DECK_BATCH_SIZE):
            raise ValueError("Invalid Steam Deck request batch size.")
        self.games = list(games)
        self.batch_size = batch_size
        self.request_interval = request_interval
        self.rate_limit_delays = tuple(rate_limit_delays)
        self._cancel_requested = Event()

    def cancel(self):
        self._cancel_requested.set()

    def _fail(self, app_id, message):
        self.item_failed.emit(message)
        self.item_failed_detail.emit(app_id, message)

    @Slot()
    def run(self):
        from storage.database import save_steam_deck_compatibility
        import time

        total = len(self.games)
        completed = 0
        try:
            with requests.Session() as session:
                for offset in range(0, total, self.batch_size):
                    if self._cancel_requested.is_set():
                        break

                    games = self.games[offset:offset + self.batch_size]
                    first = offset + 1
                    last = offset + len(games)
                    started = time.monotonic()
                    self.status_changed.emit(
                        f"Steam Deck: Checking {first:,}-{last:,} / {total:,}..."
                    )
                    try:
                        categories = None
                        for retry, delay in enumerate((*self.rate_limit_delays, None)):
                            if self._cancel_requested.is_set():
                                break
                            try:
                                categories = get_steam_deck_compatibilities(
                                    (game.app_id for game in games), session=session
                                )
                                break
                            except SteamRateLimitError:
                                if delay is None:
                                    raise
                                self.status_changed.emit(
                                    f"Steam Deck: Rate limited; cooling down {delay}s "
                                    f"(retry {retry + 1}/{len(self.rate_limit_delays)})..."
                                )
                                if self._cancel_requested.wait(delay):
                                    break

                        if self._cancel_requested.is_set():
                            break
                        if categories is None:
                            raise SteamApiError("Steam Deck lookup returned no batch result.")
                    except SteamRateLimitError as error:
                        self._fail(None, f"Steam Deck stopped after persistent rate limiting: {_format_worker_error(error)}")
                        break  # Don't hammer Steam; remaining games stay unchecked.
                    except Exception as error:  # noqa: BLE001
                        if not self._cancel_requested.is_set():
                            self._fail(None, f"Steam Deck batch {first}-{last} failed: {_format_worker_error(error)}")
                        break

                    for game in games:
                        if self._cancel_requested.is_set():
                            break

                        previous = (
                            game.steam_deck_compat_category,
                            game.steam_deck_checked,
                            game.steam_deck_updated_at,
                        )

                        # A successful request may return no rating for a particular game. Cache that as
                        # unavailable, not as a failed request or Steam's Unknown (0).
                        game.steam_deck_compat_category = categories.get(game.app_id)
                        game.steam_deck_checked = True

                        try:
                            save_steam_deck_compatibility(game)
                        except Exception as error:
                            (
                                game.steam_deck_compat_category,
                                game.steam_deck_checked,
                                game.steam_deck_updated_at,
                            ) = previous
                            self._fail(
                                game.app_id,
                                f"Steam Deck save failed for {game.name}: "
                                f"{_format_worker_error(error)}",
                            )

                        completed += 1
                        self.progress_changed.emit(completed, total)

                    if self._cancel_requested.is_set():
                        break
                    if offset + len(games) < total:
                        delay = max(0.0, self.request_interval - (time.monotonic() - started))
                        if self._cancel_requested.wait(delay):
                            break
        finally:
            self.finished.emit()
