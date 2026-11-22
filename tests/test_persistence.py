"""SteamLibraryData regression tests: persistence.

All external requests are mocked and all data-changing tests use temporary paths.
Run: python -m pytest -q
"""

import sqlite3
from pathlib import Path

import pytest

from game import Game
from recommendations.data import load_recommendation_games
from storage import database, settings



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


# Additional release-safety coverage beyond the original 141 cases.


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
