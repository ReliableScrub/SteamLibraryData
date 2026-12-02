"""SteamLibraryData consolidated tests: persistence.

All tests use controlled responses or temporary paths; no live Steam account required.
"""

import sqlite3
from pathlib import Path
import pytest
from game import Game
from recommendations.data import load_recommendation_games
from storage import database, settings
from types import SimpleNamespace
import json
import requests
from api import hltb_api, steam_api
from storage import image_cache



# ========================================================================
# Persistence, transactions and database invariants
# ========================================================================

def test_rating_crud(temporary_database):
    database.set_game_rating(
        123,
        5,
    )
    assert database.get_game_rating(123) == 5

    database.set_game_rating(
        123,
        4,
    )
    assert database.get_game_rating(123) == 4

    database.clear_game_rating(123)

    assert database.get_game_rating(123) is None


@pytest.mark.parametrize(
    "rating",
    [
        0,
        6,
        -1,
    ],
)
def test_rating_rejects_invalid_values(
    temporary_database,
    rating,
):
    with pytest.raises(ValueError):
        database.set_game_rating(
            123,
            rating,
        )


def test_rating_survives_library_game_deletion(
    temporary_database,
):
    with database.get_connection() as connection:
        connection.execute(
            "INSERT INTO games (app_id, name) VALUES (?, ?)",
            (
                123,
                "Test Game",
            ),
        )

    database.set_game_rating(
        123,
        5,
    )

    database.delete_games_not_in([])

    with database.get_connection() as connection:
        row = connection.execute(
            "SELECT app_id FROM games WHERE app_id = ?",
            (123,),
        ).fetchone()

    assert row is None
    assert database.get_game_rating(123) == 5


def test_recommendation_data_loads_metadata_and_rating(
    temporary_database,
):
    with database.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO games (
                app_id,
                name,
                steam_type,
                playtime_minutes,
                metadata_checked
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                123,
                "Test RPG",
                "game",
                600,
                1,
            ),
        )

        connection.execute(
            "INSERT INTO genres (name) VALUES (?)",
            ("RPG",),
        )

        genre_id = connection.execute(
            "SELECT genre_id FROM genres WHERE name = ?",
            ("RPG",),
        ).fetchone()[0]

        connection.execute(
            "INSERT INTO game_genres (app_id, genre_id) VALUES (?, ?)",
            (
                123,
                genre_id,
            ),
        )

        connection.execute(
            "INSERT INTO tags (name) VALUES (?)",
            ("Story Rich",),
        )

        tag_id = connection.execute(
            "SELECT tag_id FROM tags WHERE name = ?",
            ("Story Rich",),
        ).fetchone()[0]

        connection.execute(
            "INSERT INTO game_tags (app_id, tag_id, weight) VALUES (?, ?, ?)",
            (
                123,
                tag_id,
                250,
            ),
        )

    database.set_game_rating(
        123,
        5,
    )

    games = load_recommendation_games()

    assert len(games) == 1

    game = games[0]

    assert game.app_id == 123
    assert game.name == "Test RPG"
    assert game.playtime_minutes == 600
    assert game.rating == 5
    assert game.genres == ["RPG"]
    assert game.tags == {"Story Rich": 250}


def test_game_round_trip_preserves_persisted_fields(
    temporary_database,
):
    assert temporary_database.exists()

    original = Game(
        app_id=123,
        name="Round Trip Test",
        playtime_minutes=720,
        playtime_2weeks_minutes=45,
        last_played_timestamp=1_700_000_000,
        steam_type="game",
        classification_updated_at=1_700_000_001,
        genres=[
            "RPG",
            "Adventure",
        ],
        tags={
            "Story Rich": 250,
            "Fantasy": 180,
        },
        metadata_checked=True,
        metadata_updated_at=1_700_000_002,
        steamspy_positive=900,
        steamspy_negative=100,
        hltb_main=10.5,
        hltb_main_extra=15.0,
        hltb_completionist=24.0,
        hltb_all_styles=17.5,
        hltb_match_name="Round Trip Test",
        hltb_similarity=0.97,
        hltb_game_id=456,
        hltb_web_link="https://example.invalid/game/456",
        hltb_match_status="matched",
        hltb_checked=True,
        hltb_updated_at=1_700_000_003,
        achievement_total=50,
        achievements_unlocked=20,
        achievements_checked=True,
        achievements_updated_at=1_700_000_004,
        achievements_playtime_minutes=700,
        manual_status="On Hold",
    )

    database.save_game(original)

    loaded_games = database.load_games()

    assert len(loaded_games) == 1

    loaded = loaded_games[0]

    scalar_fields = [
        "app_id",
        "name",
        "playtime_minutes",
        "playtime_2weeks_minutes",
        "last_played_timestamp",
        "steam_type",
        "classification_updated_at",
        "metadata_checked",
        "metadata_updated_at",
        "steamspy_positive",
        "steamspy_negative",
        "hltb_main",
        "hltb_main_extra",
        "hltb_completionist",
        "hltb_all_styles",
        "hltb_match_name",
        "hltb_similarity",
        "hltb_game_id",
        "hltb_web_link",
        "hltb_match_status",
        "hltb_checked",
        "hltb_updated_at",
        "achievement_total",
        "achievements_unlocked",
        "achievements_checked",
        "achievements_updated_at",
        "achievements_playtime_minutes",
        "manual_status",
    ]

    for field_name in scalar_fields:
        assert getattr(loaded, field_name) == getattr(original, field_name)

    assert set(loaded.genres) == set(original.genres)
    assert loaded.tags == original.tags


def test_library_sync_preserves_enrichment_and_steam_features(temporary_database):
    database.sync_steam_library([Game(101, "Original", 5), Game(102, "Removed", 3)])
    with database.get_connection() as connection:
        connection.execute("UPDATE games SET manual_status='On Hold', metadata_checked=1, steam_type='game' WHERE app_id=101")
        connection.execute("INSERT INTO game_steam_features (app_id, category_id) VALUES (101, 22)")

    database.sync_steam_library([Game(101, "Renamed", 120), Game(103, "New Game", 0)])
    with database.get_connection() as connection:
        rows = connection.execute(
            "SELECT app_id, name, playtime_minutes, manual_status, metadata_checked, steam_type "
            "FROM games ORDER BY app_id").fetchall()
        features = connection.execute("SELECT category_id FROM game_steam_features WHERE app_id=101").fetchall()
    assert rows == [(101, "Renamed", 120, "On Hold", 1, "game"),
                    (103, "New Game", 0, None, 0, "unknown")]
    assert features == [(22,)]


def test_library_sync_rolls_back_all_changes_on_failure(temporary_database):
    database.sync_steam_library([Game(101, "Original", 5), Game(102, "Keep", 3)])
    with database.get_connection() as connection:
        connection.execute("""CREATE TRIGGER block_remove BEFORE DELETE ON games
            WHEN OLD.app_id=102 BEGIN SELECT RAISE(ABORT, 'test blocked delete'); END""")

    with pytest.raises(sqlite3.DatabaseError, match="test blocked delete"):
        database.sync_steam_library([Game(101, "Changed", 100), Game(103, "New", 0)])
    with database.get_connection() as connection:
        rows = connection.execute("SELECT app_id, name, playtime_minutes FROM games ORDER BY app_id").fetchall()
    assert rows == [(101, "Original", 5), (102, "Keep", 3)]


def test_library_sync_rejects_empty_response_if_existing_games(temporary_database):
    database.sync_steam_library([Game(101, "Keep", 5)])
    with pytest.raises(ValueError, match="empty library"):
        database.sync_steam_library([])
    with database.get_connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 1


@pytest.mark.parametrize("field,bad_value", [
    ("playtime_minutes", -1), ("playtime_minutes", "2"),
    ("playtime_2weeks_minutes", True), ("last_played_timestamp", 1.2),
])
def test_library_sync_rejects_invalid_numbers_without_writes(temporary_database, field, bad_value):
    database.sync_steam_library([Game(101, "Keep", 5)])
    invalid = Game(101, "Should Not Save", 5)
    setattr(invalid, field, bad_value)
    with pytest.raises(ValueError):
        database.sync_steam_library([invalid])
    with database.get_connection() as connection:
        assert connection.execute("SELECT name, playtime_minutes FROM games WHERE app_id=101").fetchone() == ("Keep", 5)


def test_database_backup_restores_actual_sqlite_data(temporary_database, tmp_path, monkeypatch):
    monkeypatch.setattr(database, "BACKUP_DIRECTORY", tmp_path / "backups")
    database.set_database_steam_id("12345678901234567")
    database.sync_steam_library([Game(101, "Before", 5)])
    backup = database.create_database_backup(prefix="pytest_safety")
    assert backup.is_file()

    database.sync_steam_library([Game(101, "After", 100)])
    database.restore_database_backup(backup, expected_steam_id="12345678901234567")
    with database.get_connection() as connection:
        row = connection.execute("SELECT name, playtime_minutes FROM games WHERE app_id=101").fetchone()
    assert row == ("Before", 5)


def test_settings_corruption_falls_back_when_preserving_file_fails(tmp_path, monkeypatch):
    file = tmp_path / "settings.json"
    file.write_text("{corrupt json", encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_FILE", file)

    def fail_rename(*args, **kwargs):
        raise PermissionError("simulated read-only folder")

    monkeypatch.setattr(settings.os, "replace", fail_rename)
    assert settings.load_settings() == {}
    assert file.read_text(encoding="utf-8") == "{corrupt json"


def test_library_sync_rejects_duplicate_appids_without_changes(temporary_database):
    database.sync_steam_library([Game(101, "Preserved", 12)])
    with pytest.raises(ValueError, match="Duplicate"):
        database.sync_steam_library([Game(101, "Modified", 70), Game(101, "Duplicate", 90)])
    with database.get_connection() as connection:
        assert connection.execute("SELECT name, playtime_minutes FROM games WHERE app_id=101").fetchone() == ("Preserved", 12)


@pytest.mark.parametrize("app_id", [0, -1, True, "123"])
def test_library_sync_rejects_invalid_appid_before_writes(temporary_database, app_id):
    database.sync_steam_library([Game(101, "Preserved", 12)])
    with pytest.raises(ValueError):
        database.sync_steam_library([Game(101, "Modified", 70), Game(app_id, "Invalid", 0)])
    with database.get_connection() as connection:
        assert connection.execute("SELECT app_id, name FROM games").fetchall() == [(101, "Preserved")]


def test_steam_features_save_and_load_round_trip(temporary_database):
    game = Game(101, "Feature Game", 0)
    database.save_game(game)
    game.steam_feature_ids = {22, 23}
    game.steam_features_checked = True
    database.save_steam_feature_data(game)
    loaded, = database.load_games()
    assert loaded.steam_feature_ids == {22, 23}
    assert loaded.steam_features_checked is True
    assert loaded.steam_features_updated_at is not None
    assert loaded.steam_features_unavailable is False


def test_steam_feature_refresh_replaces_old_categories(temporary_database):
    game = Game(101, "Feature Game", 0)
    database.save_game(game)
    game.steam_features_checked = True
    game.steam_feature_ids = {22, 23}
    database.save_steam_feature_data(game)
    game.steam_feature_ids = {18}
    database.save_steam_feature_data(game)
    with database.get_connection() as connection:
        ids = {row[0] for row in connection.execute("SELECT category_id FROM game_steam_features WHERE app_id=101")}
    assert ids == {18}


def test_unavailable_feature_listing_does_not_erase_verified_features(temporary_database):
    game = Game(101, "Feature Game", 0)
    database.save_game(game)
    game.steam_features_checked = True
    game.steam_feature_ids = {22}
    database.save_steam_feature_data(game)
    database.mark_steam_feature_unavailable(game)
    loaded, = database.load_games()
    assert loaded.steam_feature_ids == {22}
    assert loaded.steam_features_checked is True
    assert loaded.steam_features_unavailable is False


@pytest.mark.parametrize("bad_ids", [{22, True}, {0}, {-3}, {"22"}, [22]])
def test_invalid_steam_features_never_replace_saved_values(temporary_database, bad_ids):
    game = Game(101, "Feature Game", 0)
    database.save_game(game)
    game.steam_feature_ids = {22}
    game.steam_features_checked = True
    database.save_steam_feature_data(game)
    game.steam_feature_ids = bad_ids
    with pytest.raises(ValueError):
        database.save_steam_feature_data(game)
    with database.get_connection() as connection:
        assert connection.execute("SELECT category_id FROM game_steam_features WHERE app_id=101").fetchall() == [(22,)]


def test_restore_rejects_wrong_steam_account_without_overwriting_database(temporary_database, tmp_path, monkeypatch):
    monkeypatch.setattr(database, "BACKUP_DIRECTORY", tmp_path / "backups")
    database.set_database_steam_id("11111111111111111")
    database.sync_steam_library([Game(101, "Original", 5)])
    backup = database.create_database_backup(prefix="wrong_account_test")
    # Model a different account by creating its own fresh temporary database.
    database.delete_database()
    database.initialize_database()
    database.set_database_steam_id("22222222222222222")
    database.sync_steam_library([Game(101, "Keep Current", 200)])
    with pytest.raises(ValueError, match="different Steam account"):
        database.restore_database_backup(backup, expected_steam_id="22222222222222222")
    with database.get_connection() as connection:
        assert connection.execute("SELECT name FROM games WHERE app_id=101").fetchone() == ("Keep Current",)


def test_backup_does_not_overwrite_active_database(temporary_database):
    database.sync_steam_library([Game(101, "Keep", 5)])
    with pytest.raises(ValueError):
        database.create_database_backup(destination=temporary_database)
    with database.get_connection() as connection:
        assert connection.execute("SELECT name FROM games WHERE app_id=101").fetchone() == ("Keep",)


def test_database_inspection_rejects_unrelated_sqlite_file(tmp_path):
    unrelated = tmp_path / "other_app.db"
    with sqlite3.connect(unrelated) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER)")
    with pytest.raises(ValueError, match="SteamLibraryData"):
        database.inspect_database_file(unrelated)


# ========================================================================
# Database backup, reset and account-operation safeguards
# ========================================================================

def _require_ui():
    pytest.importorskip("PySide6")
    from ui import gui
    return gui


def test_reset_worker_will_not_delete_if_backup_fails(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker - not real database")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)

    def fail_backup(**kwargs):
        calls.append("backup")
        raise OSError("simulated backup failure")

    monkeypatch.setattr(gui, "create_database_backup", fail_backup)
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))
    monkeypatch.setattr(gui, "clear_image_cache", lambda: calls.append("clear_cache"))
    worker = gui.DatabaseOperationWorker("reset", None, "old")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()  # Synchronous; does not launch QThreadPool or open a dialog.
    assert calls == ["backup"]
    assert failures
    assert fake_db.read_bytes().startswith(b"test marker")


def test_account_switch_worker_backs_up_before_deletion(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)
    monkeypatch.setattr(gui, "get_database_steam_id", lambda: "old")
    monkeypatch.setattr(gui, "create_database_backup", lambda **kw: (
        calls.append("backup") or tmp_path / "backup.db"))
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))
    monkeypatch.setattr(gui, "save_steam_id", lambda steam_id: calls.append(("settings", steam_id)))
    worker = gui.DatabaseOperationWorker("switch_account", None, "old", "new")
    failures, successes = [], []
    worker.signals.failed.connect(failures.append)
    worker.signals.succeeded.connect(successes.append)
    worker.run()
    assert calls == ["backup", "delete", ("settings", "new")]
    assert successes and not failures


def test_account_switch_recovers_db_when_saving_settings_fails(tmp_path, monkeypatch):
    gui = _require_ui()
    fake_db = tmp_path / "database.db"
    fake_db.write_bytes(b"test marker")
    calls = []
    monkeypatch.setattr(gui, "DB_FILE", fake_db)
    monkeypatch.setattr(gui, "get_database_steam_id", lambda: "old")
    monkeypatch.setattr(gui, "create_database_backup", lambda **kw: (
        calls.append("backup") or tmp_path / "backup.db"))
    monkeypatch.setattr(gui, "delete_database", lambda: calls.append("delete"))

    def fail_save(_steam_id):
        calls.append("settings")
        raise OSError("simulated settings failure")

    monkeypatch.setattr(gui, "save_steam_id", fail_save)
    monkeypatch.setattr(gui, "restore_database_backup", lambda *a, **kw: calls.append("restore"))
    worker = gui.DatabaseOperationWorker("switch_account", None, "old", "new")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert calls == ["backup", "delete", "settings", "restore"]
    assert failures


def _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch):
    """Redirect *all* real operation paths to pytest's temporary directory."""
    monkeypatch.setattr(gui, "DB_FILE", temporary_database)
    monkeypatch.setattr(database, "BACKUP_DIRECTORY", tmp_path / "backups")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(gui, "save_steam_id", settings.set_steam_id)
    database.set_database_steam_id("11111111111111111")
    database.sync_steam_library([Game(101, "Protected Game", 50)])


def test_real_account_switch_creates_backup_before_deleting_temp_db(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    worker = gui.DatabaseOperationWorker("switch_account", None, "11111111111111111", "22222222222222222")
    successes, failures = [], []
    worker.signals.succeeded.connect(successes.append)
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert len(successes) == 1
    assert Path(successes[0]).is_file()
    assert database.inspect_database_file(successes[0])["steam_id"] == "11111111111111111"
    assert not temporary_database.exists()
    assert settings.get_steam_id() == "22222222222222222"


def test_real_account_switch_recovers_temp_db_on_settings_error(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    settings.set_steam_id("11111111111111111")

    def fail_save(_steam_id):
        raise OSError("simulated settings failure")

    monkeypatch.setattr(gui, "save_steam_id", fail_save)
    worker = gui.DatabaseOperationWorker("switch_account", None, "11111111111111111", "22222222222222222")
    failures = []
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert failures
    assert temporary_database.is_file()
    assert database.get_database_steam_id() == "11111111111111111"
    assert settings.get_steam_id() == "11111111111111111"
    with database.get_connection() as connection:
        assert connection.execute("SELECT name FROM games WHERE app_id=101").fetchone() == ("Protected Game",)


def test_real_reset_creates_backup_before_deleting_temp_db(
    temporary_database, tmp_path, monkeypatch
):
    gui = _require_ui()
    _prepare_real_gui_db(gui, temporary_database, tmp_path, monkeypatch)
    cache_cleared = []
    monkeypatch.setattr(gui, "clear_image_cache", lambda: cache_cleared.append(True))
    worker = gui.DatabaseOperationWorker("reset", None, "11111111111111111")
    successes, failures = [], []
    worker.signals.succeeded.connect(successes.append)
    worker.signals.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert len(successes) == 1
    assert Path(successes[0]).is_file()
    assert database.inspect_database_file(successes[0])["steam_id"] == "11111111111111111"
    assert not temporary_database.exists()
    assert cache_cleared == [True]


def test_account_switch_respects_database_operation_busy_guard():
    gui = _require_ui()
    # No steam_id attribute: reaching the prompt path would raise an error.
    host = SimpleNamespace(_database_operation_blocked=lambda: True)
    assert gui.MainWindow.change_steam_id(host) is None


def test_reset_respects_database_operation_busy_guard():
    gui = _require_ui()
    # This host has no dialog/workflow methods; a missing guard fails the test.
    host = SimpleNamespace(_database_operation_blocked=lambda: True)
    assert gui.MainWindow.reset_database(host) is None


def test_cancelled_reset_confirmation_does_not_start_operation(monkeypatch):
    gui = _require_ui()
    from PySide6.QtWidgets import QMessageBox
    mock_messages = SimpleNamespace(
        StandardButton=QMessageBox.StandardButton,
        question=lambda *a, **kw: QMessageBox.StandardButton.No,
    )
    monkeypatch.setattr(gui, "QMessageBox", mock_messages)
    calls = []
    host = SimpleNamespace(
        _database_operation_blocked=lambda: False,
        _start_database_operation=lambda *a, **kw: calls.append((a, kw)),
    )
    gui.MainWindow.reset_database(host)
    assert calls == []


# ========================================================================
# Steam, HLTB and image-cache service contracts
# ========================================================================

def _owned_games_response(games, game_count=None):
    return {"response": {"game_count": len(games) if game_count is None else game_count, "games": games}}


def _steam_game(**overrides):
    item = {"appid": 123, "name": "Example", "playtime_forever": 42,
            "playtime_2weeks": 10, "rtime_last_played": 1_700_000_000}
    item.update(overrides)
    return item


def test_steam_features_api_exports_are_preserved():
    assert steam_api.STEAM_FEATURE_CATEGORIES[22] == "Steam Achievements"
    assert steam_api.STEAM_FEATURE_CATEGORIES[23] == "Steam Cloud"
    assert issubclass(steam_api.SteamStoreDetailsUnavailable, steam_api.SteamApiError)
    assert callable(steam_api.get_store_feature_ids)
    assert callable(steam_api.parse_store_feature_ids)
    for field in ("steam_feature_ids", "steam_features_checked", "steam_features_updated_at"):
        assert field in Game.__dataclass_fields__


def test_store_features_parse_valid_and_unknown_categories():
    payload = {"123": {"success": True, "data": {"categories": [
        {"id": 22}, {"id": "23"}, {"id": 999999}, {"id": 22}
    ]}}}
    assert steam_api.parse_store_feature_ids(payload, 123) == {22, 23}


@pytest.mark.parametrize("payload,exception", [
    ({"123": {"success": False}}, steam_api.SteamStoreDetailsUnavailable),
    ({"123": {"success": True, "data": {}}}, steam_api.SteamResponseError),
    ({"123": {"success": True, "data": {"categories": [{"id": True}]}}}, steam_api.SteamResponseError),
    ({"123": {"data": {"categories": []}}}, steam_api.SteamResponseError),
])
def test_store_features_reject_unusable_responses(payload, exception):
    with pytest.raises(exception):
        steam_api.parse_store_feature_ids(payload, 123)


def test_store_feature_fetch_uses_public_store_endpoint_without_api_key(monkeypatch):
    seen = {}

    class Response:
        status_code = 200
        def raise_for_status(self):
            return None
        def json(self):
            return {"123": {"success": True, "data": {"categories": [{"id": 22}]}}}

    def fake_get(url, **kwargs):
        seen.update(url=url, **kwargs)
        return Response()

    session = SimpleNamespace(get=fake_get)
    assert steam_api.get_store_feature_ids(123, session=session) == {22}
    assert seen["params"]["appids"] == 123
    assert "x-webapi-key" not in seen.get("headers", {})


def test_owned_games_valid_response_preserves_playtime(monkeypatch):
    monkeypatch.setattr(steam_api, "_get_steam_json", lambda *a, **kw: _owned_games_response([_steam_game()]))
    game, = steam_api.get_owned_games("123", "dummy")
    assert (game.app_id, game.name, game.playtime_minutes,
            game.playtime_2weeks_minutes, game.last_played_timestamp) == (
                123, "Example", 42, 10, 1_700_000_000)


@pytest.mark.parametrize("payload", [
    {"response": {}},
    {"response": {"game_count": 1}},
    {"response": {"game_count": 2, "games": [_steam_game()]}},
    {"response": {"game_count": 0, "games": [_steam_game()]}},
    {"response": {"game_count": True, "games": []}},
])
def test_owned_games_rejects_incomplete_responses(monkeypatch, payload):
    monkeypatch.setattr(steam_api, "_get_steam_json", lambda *a, **kw: payload)
    with pytest.raises(steam_api.SteamResponseError):
        steam_api.get_owned_games("123", "dummy")


@pytest.mark.parametrize("field,bad_value", [
    ("playtime_forever", -1), ("playtime_forever", "42"),
    ("playtime_2weeks", 1.5), ("playtime_2weeks", True),
    ("rtime_last_played", -50), ("rtime_last_played", False),
])
def test_owned_games_rejects_invalid_numbers(monkeypatch, field, bad_value):
    monkeypatch.setattr(steam_api, "_get_steam_json",
                        lambda *a, **kw: _owned_games_response([_steam_game(**{field: bad_value})]))
    with pytest.raises(steam_api.SteamResponseError):
        steam_api.get_owned_games("123", "dummy")


def test_hltb_retry_delay_honors_cancellation(monkeypatch):
    checks = {"calls": 0}

    def cancel_requested():
        checks["calls"] += 1
        return checks["calls"] >= 5

    monkeypatch.setattr(hltb_api.HLTB_CLIENT, "search", lambda *a, **kw: None)
    monkeypatch.setattr(hltb_api.random, "uniform", lambda *a, **kw: 0)
    with pytest.raises(hltb_api.HLTBCancelled):
        hltb_api.search_hltb("Unavailable", "Unavailable", use_cache=False,
                             cancel_requested=cancel_requested)
    assert checks["calls"] >= 5


def test_hltb_exact_title_cannot_override_conflicting_steam_id():
    record = SimpleNamespace(game_name="Example", json_content={"profile_steam": 999})
    assert hltb_api.find_safe_match([record], "Example", steam_app_id=123) is None


def test_hltb_manual_game_reference_parser_kept():
    assert hltb_api.parse_hltb_game_reference("https://howlongtobeat.com/game/12345") == 12345
    with pytest.raises(ValueError):
        hltb_api.parse_hltb_game_reference("not a HLTB game")


def test_image_cache_uses_platform_path():
    from storage.paths import IMAGE_CACHE
    assert image_cache.IMAGE_CACHE == IMAGE_CACHE


def test_image_cache_falls_back_on_primary_404(tmp_path, monkeypatch):
    monkeypatch.setattr(image_cache, "IMAGE_CACHE", tmp_path / "images")
    monkeypatch.setattr(image_cache, "get_game_image_url", lambda app_id: "https://test.invalid/primary")
    monkeypatch.setattr(image_cache, "get_header_image_url", lambda app_id: "https://test.invalid/fallback")
    requested = []

    class Response:
        def __init__(self, url):
            self.content = b"image-bytes"
            self.url = url
        def raise_for_status(self):
            if self.url.endswith("/primary"):
                response = requests.Response()
                response.status_code = 404
                raise requests.HTTPError("404", response=response)

    def fake_get(url, **kwargs):
        requested.append(url)
        return Response(url)

    monkeypatch.setattr(image_cache.requests, "get", fake_get)
    image_path = image_cache.get_game_image(123)
    assert image_path.read_bytes() == b"image-bytes"
    assert requested == ["https://test.invalid/primary", "https://test.invalid/fallback"]
    assert image_cache.get_game_image(123) == image_path
    assert len(requested) == 2  # Cached second access: no repeat network call.


def test_hltb_public_matching_and_manual_lookup_interfaces_exist():
    for name in ("get_hltb_data", "build_hltb_queries", "build_review_queries",
                 "get_hltb_candidate_by_reference", "find_safe_match", "find_safe_match_for_queries"):
        assert callable(getattr(hltb_api, name))


def test_hltb_cancel_before_discovery_does_not_start_a_request(monkeypatch):
    def unexpected_search(*args, **kwargs):
        pytest.fail("HLTB network search started after cancellation")

    monkeypatch.setattr(hltb_api.HLTB_CLIENT, "search", unexpected_search)
    with pytest.raises(hltb_api.HLTBCancelled):
        hltb_api.get_hltb_data("Example", 123, cancel_requested=lambda: True, force_refresh=True)


def test_hltb_steam_id_matching_accepts_identical_record():
    record = SimpleNamespace(game_name="Example", json_content={"profile_steam": 123})
    assert hltb_api.find_safe_match([record], "Example", steam_app_id=123) is record


def make_response(
    data,
    status_code=200,
):
    response = requests.Response()
    response.status_code = status_code
    response._content = json.dumps(data).encode("utf-8")
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/json"
    response.url = "https://api.steampowered.com/test"

    return response


def request_contains_value(
    request,
    expected_value,
):
    params = request.get("params") or {}
    headers = request.get("headers") or {}
    values = list(params.values()) + list(headers.values())

    return any(expected_value in str(value) for value in values)


def test_get_owned_games_requests_and_parses_library(
    monkeypatch,
):
    request = {}

    def fake_get(
        url,
        params=None,
        headers=None,
        **kwargs,
    ):
        request["url"] = url
        request["params"] = params or {}
        request["headers"] = headers or {}
        request["kwargs"] = kwargs

        return make_response(
            {
                "response": {
                    "game_count": 2,
                    "games": [
                        {
                            "appid": 10,
                            "name": "Played Test Game",
                            "playtime_forever": 600,
                            "playtime_2weeks": 120,
                            "rtime_last_played": 1234567890,
                        },
                        {
                            "appid": 20,
                            "name": "Unplayed Test Game",
                            "playtime_forever": 0,
                        },
                    ],
                }
            }
        )

    monkeypatch.setattr(
        steam_api.requests,
        "get",
        fake_get,
    )

    games = steam_api.get_owned_games(
        "0",
        "fake_api_key",
    )

    assert request["url"] == (
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
    )

    assert request["params"]["steamid"] == "0"
    assert request_contains_value(
        request,
        "fake_api_key",
    )
    assert request["params"]["include_appinfo"] is True
    assert request["params"]["include_played_free_games"] is True

    assert len(games) == 2

    assert games[0].app_id == 10
    assert games[0].name == "Played Test Game"
    assert games[0].playtime_minutes == 600
    assert games[0].playtime_2weeks_minutes == 120
    assert games[0].last_played_timestamp == 1234567890

    assert games[1].app_id == 20
    assert games[1].name == "Unplayed Test Game"
    assert games[1].playtime_minutes == 0
    assert games[1].playtime_2weeks_minutes == 0
    assert games[1].last_played_timestamp == 0


def test_get_owned_games_handles_empty_library(
    monkeypatch,
):
    def fake_get(
        url,
        params=None,
        headers=None,
        **kwargs,
    ):
        return make_response(
            {
                "response": {
                    "game_count": 0,
                    "games": [],
                }
            }
        )

    monkeypatch.setattr(
        steam_api.requests,
        "get",
        fake_get,
    )

    assert (
        steam_api.get_owned_games(
            "0",
            "fake_api_key",
        )
        == []
    )
