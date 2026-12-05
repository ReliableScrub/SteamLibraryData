
"""Steam Deck compatibility data-collection regressions (no network requests)."""

import pytest

from api import steam_api
from game import Game
from storage import database
from ui.updates.selection import UpdateSelectionMixin


@pytest.fixture
def deck_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", tmp_path / "deck_test.db")
    database.initialize_database()
    return database


def test_api_parser_preserves_explicit_unknown_and_skips_omitted():
    payload = {
        "response": {
            "store_items": [
                {"appid": 620, "platforms": {"steam_deck_compat_category": 3}},
                {"appid": 440, "platforms": {"steam_deck_compat_category": 0}},
                {"appid": 730, "platforms": {}},
            ]
        }
    }
    assert steam_api.parse_steam_deck_compatibilities(
        payload, [620, 440, 730, 999]
    ) == {620: 3, 440: 0}


@pytest.mark.parametrize("bad_rating", [None, False, True, -1, 4, "3"])
def test_api_parser_rejects_unsupported_or_ambiguous_values(bad_rating):
    payload = {
        "response": {
            "store_items": [
                {"appid": 620, "platforms": {"steam_deck_compat_category": bad_rating}}
            ]
        }
    }
    if bad_rating is None:
        assert steam_api.parse_steam_deck_compatibilities(payload, [620]) == {}
    else:
        with pytest.raises(steam_api.SteamResponseError):
            steam_api.parse_steam_deck_compatibilities(payload, [620])


def test_api_uses_multi_app_store_browse_request_without_api_key():
    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "response": {
                    "store_items": [
                        {"appid": 620, "platforms": {"steam_deck_compat_category": 2}}
                    ]
                }
            }

    class FakeSession:
        def get(self, url, *, params, timeout):
            import json

            request = json.loads(params["input_json"])
            assert url == steam_api.STEAM_STORE_BROWSE_ITEMS_URL
            assert request["ids"] == [{"appid": 620}, {"appid": 730}]
            assert request["data_request"]["include_platforms"] is True
            assert timeout > 0
            return FakeResponse()

    assert steam_api.get_steam_deck_compatibilities(
        [620, 730], session=FakeSession()
    ) == {620: 2}


def test_database_preserves_unknown_and_prior_local_data(deck_database):
    game = Game(620, "Portal 2", 10, steam_features_checked=True)
    deck_database.save_game(game)
    deck_database.save_steam_feature_data(game)

    game.steam_deck_compat_category = 0
    game.steam_deck_checked = True
    deck_database.save_steam_deck_compatibility(game)

    # Steam library sync must not overwrite enrichment columns.
    deck_database.sync_steam_library([Game(620, "Portal 2 (updated)", 20)])

    saved = deck_database.load_games()[0]
    assert saved.steam_deck_checked is True
    assert saved.steam_deck_compat_category == 0
    assert saved.steam_deck_updated_at is not None
    assert saved.steam_features_checked is True
    assert saved.name == "Portal 2 (updated)"


def test_database_accepts_checked_without_rating_as_unavailable(deck_database):
    game = Game(100, "Missing", 0)
    deck_database.save_game(game)

    game.steam_deck_checked = True
    game.steam_deck_compat_category = None
    deck_database.save_steam_deck_compatibility(game)

    saved = deck_database.load_games()[0]

    assert saved.steam_deck_checked is True
    assert saved.steam_deck_compat_category is None
    assert saved.steam_deck_updated_at is not None


def test_worker_persists_ratings_and_marks_missing_unavailable(
    deck_database, monkeypatch
):
    import workers

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(workers.requests, "Session", FakeSession)
    monkeypatch.setattr(
        workers,
        "get_steam_deck_compatibilities",
        lambda app_ids, session=None: {620: 0},
    )

    games = [
        Game(620, "Has rating", 0),
        Game(730, "Omitted", 0),
    ]

    for game in games:
        deck_database.save_game(game)

    worker = workers.SteamDeckCompatibilityWorker(
        games,
        batch_size=2,
        request_interval=0,
        rate_limit_delays=(),
    )

    failures = []
    progress = []

    worker.item_failed_detail.connect(
        lambda app_id, message: failures.append(app_id)
    )
    worker.progress_changed.connect(
        lambda done, total: progress.append((done, total))
    )

    worker.run()

    saved = {
        game.app_id: game
        for game in deck_database.load_games()
    }

    # Steam explicitly returned Unknown (0).
    assert saved[620].steam_deck_checked is True
    assert saved[620].steam_deck_compat_category == 0
    assert saved[620].steam_deck_updated_at is not None

    # Steam omitted the rating, but the lookup completed successfully.
    assert saved[730].steam_deck_checked is True
    assert saved[730].steam_deck_compat_category is None
    assert saved[730].steam_deck_updated_at is not None

    # Missing ratings should not be reported as failures.
    assert failures == []
    assert progress == [(1, 2), (2, 2)]


def test_missing_selection_includes_new_deck_data_only():
    from game_classification import GameClassifier

    class Selector(UpdateSelectionMixin):
        def __init__(self, games):
            self.games = games

        def _classifier(self):
            return GameClassifier(self.games)

    games = [
        Game(
            1, "Pending", 0,
            steam_type="game",
            classification_updated_at=1,
            metadata_checked=True,
            steam_features_checked=True,
            hltb_checked=True,
            achievements_checked=True,
        ),
        Game(
            2, "Done", 0,
            steam_type="game",
            classification_updated_at=1,
            metadata_checked=True,
            steam_features_checked=True,
            hltb_checked=True,
            achievements_checked=True,
            steam_deck_checked=True,
            steam_deck_compat_category=0,
        ),
        Game(
            3, "Tool", 0,
            steam_type="software",
            classification_updated_at=1,
        ),
    ]

    selection = Selector(games)

    assert selection.has_missing_data()
    assert [game.app_id for game in selection.missing_steam_deck_games()] == [1]
    assert selection.missing_data_needs_steam_id() is False


def test_missing_data_dispatches_only_deck_when_other_sources_complete(
    qapp, monkeypatch
):
    from ui.updates.controller import UpdateController

    game = Game(
        620, "Portal 2", 0,
        steam_type="game",
        classification_updated_at=1,
        metadata_checked=True,
        steam_features_checked=True,
        hltb_checked=True,
        achievements_checked=True,
    )

    controller = UpdateController([game], "test_key")
    dispatched = []

    monkeypatch.setattr(
        controller,
        "_start_combined_source",
        lambda **kwargs: dispatched.append(kwargs["source"]),
    )

    assert controller.start_all_missing(steam_id=None) == "started"
    assert dispatched == ["steam_deck"]

    controller.deleteLater()
