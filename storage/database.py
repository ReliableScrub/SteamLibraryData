import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from game import Game
from storage.paths import BACKUP_DIRECTORY, DB_FILE


@contextmanager
def get_connection():
    connection = sqlite3.connect(DB_FILE)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")

    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database():
    with get_connection() as connection:
        connection.executescript("""
            --sql
            CREATE TABLE IF NOT EXISTS database_info (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                steam_id TEXT NOT NULL
            );

            --sql
            CREATE TABLE IF NOT EXISTS games (
                app_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                playtime_minutes INTEGER NOT NULL DEFAULT 0,
                playtime_2weeks_minutes INTEGER NOT NULL DEFAULT 0,
                last_played_timestamp INTEGER NOT NULL DEFAULT 0,

                steam_type TEXT NOT NULL DEFAULT 'unknown',
                classification_updated_at INTEGER,

                metadata_checked INTEGER NOT NULL DEFAULT 0,
                metadata_updated_at INTEGER,
                steamspy_positive INTEGER,
                steamspy_negative INTEGER,
                steam_short_description TEXT,
                steam_features_checked INTEGER NOT NULL DEFAULT 0,
                steam_features_unavailable INTEGER NOT NULL DEFAULT 0,
                steam_features_updated_at INTEGER,
                steam_deck_compat_category INTEGER,
                steam_deck_checked INTEGER NOT NULL DEFAULT 0,
                steam_deck_updated_at INTEGER,

                hltb_main REAL,
                hltb_main_extra REAL,
                hltb_completionist REAL,
                hltb_all_styles REAL,
                hltb_match_name TEXT,
                hltb_similarity REAL,
                hltb_game_id INTEGER,
                hltb_web_link TEXT,
                hltb_match_status TEXT,
                hltb_checked INTEGER NOT NULL DEFAULT 0,
                hltb_updated_at INTEGER,
                hltb_match_locked INTEGER NOT NULL DEFAULT 0,

                achievement_total INTEGER,
                achievements_unlocked INTEGER,
                achievements_checked INTEGER NOT NULL DEFAULT 0,
                achievements_updated_at INTEGER,
                achievements_playtime_minutes INTEGER,

                manual_status TEXT DEFAULT NULL
            );

            --sql
            CREATE TABLE IF NOT EXISTS game_steam_features (
                app_id INTEGER NOT NULL,
                category_id INTEGER NOT NULL,
                PRIMARY KEY (app_id, category_id),
                FOREIGN KEY (app_id) REFERENCES games(app_id) ON DELETE CASCADE
            );

            --sql
            CREATE TABLE IF NOT EXISTS genres (
                genre_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );

            --sql
            CREATE TABLE IF NOT EXISTS game_genres (
                app_id INTEGER NOT NULL,
                genre_id INTEGER NOT NULL,

                PRIMARY KEY (app_id, genre_id),

                FOREIGN KEY (app_id)
                    REFERENCES games(app_id)
                    ON DELETE CASCADE,

                FOREIGN KEY (genre_id)
                    REFERENCES genres(genre_id)
                    ON DELETE CASCADE
            );

            --sql
            CREATE TABLE IF NOT EXISTS tags (
                tag_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
            
            --sql
            CREATE TABLE IF NOT EXISTS game_tags (
                app_id INTEGER NOT NULL,
                tag_id INTEGER NOT NULL,
                weight INTEGER NOT NULL DEFAULT 0,

                PRIMARY KEY (app_id, tag_id),

                FOREIGN KEY (app_id)
                    REFERENCES games(app_id)
                    ON DELETE CASCADE,

                FOREIGN KEY (tag_id)
                    REFERENCES tags(tag_id)
                    ON DELETE CASCADE
            );

            --sql
            CREATE TABLE IF NOT EXISTS hltb_candidates (
                app_id INTEGER NOT NULL,
                hltb_game_id INTEGER NOT NULL,
                game_name TEXT NOT NULL,
                game_web_link TEXT,
                main_story REAL,
                main_extra REAL,
                completionist REAL,
                all_styles REAL,
                similarity REAL,
                search_query TEXT,

                PRIMARY KEY (app_id, hltb_game_id),

                FOREIGN KEY (app_id)
                    REFERENCES games(app_id)
                    ON DELETE CASCADE
            );
        """)

        ensure_game_columns(connection)
        ensure_recommendation_tables(connection)
        reset_empty_hltb_checks()


def sync_steam_library(steam_games):
    """Atomically reconcile Steam-owned fields without overwriting local enrichment.

    Validates the incoming list before starting any database writes. A nonempty
    existing library will not be erased by a suspiciously empty API response.
    """
    steam_games = list(steam_games)
    incoming_ids = set()
    rows = []

    for game in steam_games:
        app_id = game.app_id
        if isinstance(app_id, bool) or not isinstance(app_id, int) or app_id <= 0:
            raise ValueError(f"Invalid Steam AppID: {app_id!r}")
        if app_id in incoming_ids:
            raise ValueError(f"Duplicate Steam AppID in refresh: {app_id}")
        if not isinstance(game.name, str) or not game.name.strip():
            raise ValueError(f"Invalid Steam game name for AppID {app_id}")
        for field in ("playtime_minutes", "playtime_2weeks_minutes", "last_played_timestamp"):
            value = getattr(game, field)
            if type(value) is not int or value < 0:
                raise ValueError(f"Invalid {field} for Steam AppID {app_id}: {value!r}")
        incoming_ids.add(app_id)
        rows.append((
            app_id, game.name, game.playtime_minutes,
            game.playtime_2weeks_minutes, game.last_played_timestamp,
        ))

    with get_connection() as connection:
        existing_ids = {row[0] for row in connection.execute("SELECT app_id FROM games")}
        if existing_ids and not incoming_ids:
            raise ValueError(
                "Steam returned an empty library. The existing local library was preserved "
                "to prevent accidental deletion; verify Steam account/privacy settings."
            )

        connection.executemany(
            """
            INSERT INTO games (
                app_id, name, playtime_minutes, playtime_2weeks_minutes, last_played_timestamp
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET
                name = excluded.name,
                playtime_minutes = excluded.playtime_minutes,
                playtime_2weeks_minutes = excluded.playtime_2weeks_minutes,
                last_played_timestamp = excluded.last_played_timestamp
            WHERE
                games.name IS NOT excluded.name
                OR games.playtime_minutes IS NOT excluded.playtime_minutes
                OR games.playtime_2weeks_minutes IS NOT excluded.playtime_2weeks_minutes
                OR games.last_played_timestamp IS NOT excluded.last_played_timestamp
            """,
            rows,
        )
        removed_ids = existing_ids - incoming_ids
        connection.executemany(
            "DELETE FROM games WHERE app_id = ?",
            ((app_id,) for app_id in removed_ids),
        )


def save_game(game):
    with get_connection() as connection:
        connection.execute(
            """
            --sql
            INSERT INTO games (
                app_id,
                name,
                playtime_minutes,
                playtime_2weeks_minutes,
                last_played_timestamp,
                steam_type,
                classification_updated_at,
                metadata_checked,
                steamspy_positive,
                steamspy_negative,
                hltb_main,
                hltb_main_extra,
                hltb_completionist,
                hltb_all_styles,
                hltb_match_name,
                hltb_similarity,
                hltb_game_id,
                hltb_web_link,
                hltb_match_status,
                hltb_checked,
                achievement_total,
                achievements_unlocked,
                achievements_checked,
                achievements_updated_at,
                achievements_playtime_minutes,
                manual_status,
                metadata_updated_at,
                hltb_updated_at,
                steam_short_description,
                hltb_match_locked
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET
                name = excluded.name,
                playtime_minutes = excluded.playtime_minutes,
                playtime_2weeks_minutes = excluded.playtime_2weeks_minutes,
                last_played_timestamp = excluded.last_played_timestamp,
                steam_type = excluded.steam_type,
                classification_updated_at = excluded.classification_updated_at,
                metadata_checked = excluded.metadata_checked,
                steamspy_positive = excluded.steamspy_positive,
                steamspy_negative = excluded.steamspy_negative,
                hltb_main = excluded.hltb_main,
                hltb_main_extra = excluded.hltb_main_extra,
                hltb_completionist = excluded.hltb_completionist,
                hltb_all_styles = excluded.hltb_all_styles,
                hltb_match_name = excluded.hltb_match_name,
                hltb_similarity = excluded.hltb_similarity,
                hltb_game_id = excluded.hltb_game_id,
                hltb_web_link = excluded.hltb_web_link,
                hltb_match_status = excluded.hltb_match_status,
                hltb_checked = excluded.hltb_checked,
                achievement_total = excluded.achievement_total,
                achievements_unlocked = excluded.achievements_unlocked,
                achievements_checked = excluded.achievements_checked,
                achievements_updated_at = excluded.achievements_updated_at,
                achievements_playtime_minutes = excluded.achievements_playtime_minutes,
                manual_status = excluded.manual_status,
                metadata_updated_at = excluded.metadata_updated_at,
                hltb_updated_at = excluded.hltb_updated_at,
                steam_short_description = excluded.steam_short_description,
                hltb_match_locked = excluded.hltb_match_locked
        """,
            (
                game.app_id,
                game.name,
                game.playtime_minutes,
                game.playtime_2weeks_minutes,
                game.last_played_timestamp,
                game.steam_type,
                game.classification_updated_at,
                int(game.metadata_checked),
                game.steamspy_positive,
                game.steamspy_negative,
                game.hltb_main,
                game.hltb_main_extra,
                game.hltb_completionist,
                game.hltb_all_styles,
                game.hltb_match_name,
                game.hltb_similarity,
                game.hltb_game_id,
                game.hltb_web_link,
                game.hltb_match_status,
                int(game.hltb_checked),
                game.achievement_total,
                game.achievements_unlocked,
                int(game.achievements_checked),
                game.achievements_updated_at,
                game.achievements_playtime_minutes,
                game.manual_status,
                game.metadata_updated_at,
                game.hltb_updated_at,
                game.steam_short_description,
                int(game.hltb_match_locked),
            ),
        )

        connection.execute("DELETE FROM game_genres WHERE app_id = ?", (game.app_id,))

        for genre in game.genres:
            connection.execute(
                "INSERT OR IGNORE INTO genres (name) VALUES (?)", (genre,)
            )

            genre_id = connection.execute(
                "SELECT genre_id FROM genres WHERE name = ?", (genre,)
            ).fetchone()[0]

            connection.execute(
                "INSERT OR IGNORE INTO game_genres (app_id, genre_id) VALUES (?, ?)",
                (game.app_id, genre_id),
            )

        connection.execute("DELETE FROM game_tags WHERE app_id = ?", (game.app_id,))

        for tag, weight in game.tags.items():
            connection.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))

            tag_id = connection.execute(
                "SELECT tag_id FROM tags WHERE name = ?", (tag,)
            ).fetchone()[0]

            connection.execute(
                "INSERT OR REPLACE INTO game_tags (app_id, tag_id, weight) VALUES (?, ?, ?)",
                (game.app_id, tag_id, weight),
            )


def _require_game_row(cursor, game):
    if cursor.rowcount != 1:
        raise RuntimeError(f"Could not save AppID {game.app_id}: game not found.")


def save_library_fields(game):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET
                name = ?,
                playtime_minutes = ?,
                playtime_2weeks_minutes = ?,
                last_played_timestamp = ?
            WHERE app_id = ?
            """,
            (
                game.name,
                game.playtime_minutes,
                game.playtime_2weeks_minutes,
                game.last_played_timestamp,
                game.app_id,
            ),
        )

        _require_game_row(cursor, game)


def save_hltb_data(game, candidates=None):
    if candidates is None:
        candidates = []

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET
                hltb_main = ?,
                hltb_main_extra = ?,
                hltb_completionist = ?,
                hltb_all_styles = ?,
                hltb_match_name = ?,
                hltb_similarity = ?,
                hltb_game_id = ?,
                hltb_web_link = ?,
                hltb_match_status = ?,
                hltb_checked = ?,
                hltb_updated_at = ?,
                hltb_match_locked = ?
            WHERE app_id = ?
            """,
            (
                game.hltb_main,
                game.hltb_main_extra,
                game.hltb_completionist,
                game.hltb_all_styles,
                game.hltb_match_name,
                game.hltb_similarity,
                game.hltb_game_id,
                game.hltb_web_link,
                game.hltb_match_status,
                int(game.hltb_checked),
                game.hltb_updated_at,
                int(game.hltb_match_locked),
                game.app_id,
            ),
        )

        _require_game_row(cursor, game)

        connection.execute(
            "DELETE FROM hltb_candidates WHERE app_id = ?",
            (game.app_id,),
        )

        if game.hltb_match_status != "review":
            return

        for candidate in candidates:
            game_id = candidate.get("game_id")

            if game_id is None:
                continue

            connection.execute(
                """
                INSERT INTO hltb_candidates (
                    app_id,
                    hltb_game_id,
                    game_name,
                    game_web_link,
                    main_story,
                    main_extra,
                    completionist,
                    all_styles,
                    similarity,
                    search_query
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    game.app_id,
                    game_id,
                    candidate["game_name"],
                    candidate.get("game_web_link"),
                    candidate.get("main_story"),
                    candidate.get("main_extra"),
                    candidate.get("completionist"),
                    candidate.get("all_styles"),
                    candidate.get("similarity"),
                    candidate.get("search_query"),
                ),
            )


def save_steam_short_description(app_id, description):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            --sql
            UPDATE games
            SET steam_short_description = ?
            WHERE app_id = ?
            """,
            (description, app_id),
        )

        if cursor.rowcount != 1:
            raise RuntimeError(
                f"Could not save Steam description for AppID {app_id}: game not found."
            )


def save_metadata_data(game):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET
                metadata_checked = ?,
                metadata_updated_at = ?,
                steamspy_positive = ?,
                steamspy_negative = ?
            WHERE app_id = ?
            """,
            (
                int(game.metadata_checked),
                game.metadata_updated_at,
                game.steamspy_positive,
                game.steamspy_negative,
                game.app_id,
            ),
        )

        _require_game_row(cursor, game)

        connection.execute(
            "DELETE FROM game_genres WHERE app_id = ?",
            (game.app_id,),
        )

        for genre in game.genres:
            connection.execute(
                "INSERT OR IGNORE INTO genres (name) VALUES (?)",
                (genre,),
            )

            genre_id = connection.execute(
                "SELECT genre_id FROM genres WHERE name = ?",
                (genre,),
            ).fetchone()[0]

            connection.execute(
                "INSERT OR IGNORE INTO game_genres (app_id, genre_id) VALUES (?, ?)",
                (
                    game.app_id,
                    genre_id,
                ),
            )

        connection.execute(
            "DELETE FROM game_tags WHERE app_id = ?",
            (game.app_id,),
        )

        for tag, weight in game.tags.items():
            connection.execute(
                "INSERT OR IGNORE INTO tags (name) VALUES (?)",
                (tag,),
            )

            tag_id = connection.execute(
                "SELECT tag_id FROM tags WHERE name = ?",
                (tag,),
            ).fetchone()[0]

            connection.execute(
                "INSERT OR REPLACE INTO game_tags (app_id, tag_id, weight) VALUES (?, ?, ?)",
                (
                    game.app_id,
                    tag_id,
                    weight,
                ),
            )


def save_steam_feature_data(game):
    """Replace feature IDs after a successful Store lookup only.

    An empty set is valid when the Store returned a categories list with no
    tracked features. Failed/unavailable lookups must not call this function.
    """
    if not game.steam_features_checked:
        raise ValueError("Cannot persist unchecked Steam feature metadata.")

    feature_ids = game.steam_feature_ids
    if not isinstance(feature_ids, (set, frozenset)) or any(
        isinstance(value, bool) or not isinstance(value, int) or value <= 0
        for value in feature_ids
    ):
        raise ValueError("Steam feature IDs must be a set of positive integers.")

    updated_at = game.steam_features_updated_at or int(time.time())
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE games SET steam_features_checked = 1, steam_features_unavailable = 0, steam_features_updated_at = ? WHERE app_id = ?",
            (updated_at, game.app_id),
        )
        _require_game_row(cursor, game)
        connection.execute("DELETE FROM game_steam_features WHERE app_id = ?", (game.app_id,))
        connection.executemany(
            "INSERT INTO game_steam_features (app_id, category_id) VALUES (?, ?)",
            ((game.app_id, category_id) for category_id in sorted(feature_ids)),
        )
    game.steam_features_updated_at = updated_at
    game.steam_features_unavailable = False


def save_steam_deck_compatibility(game):
    """Persist a completed Steam Deck lookup.

    Category 0 is Steam's explicit Unknown rating.
    None with checked=True means no rating was returned.
    """
    category = game.steam_deck_compat_category
    
    if not game.steam_deck_checked or (
        category is not None
        and (type(category) is not int 
        or category not in (0, 1, 2, 3))
    ):
        raise ValueError("Steam Deck compatibility must be checked with a category from 0 to 3.")

    updated_at = int(time.time())
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE games
               SET steam_deck_compat_category = ?, steam_deck_checked = 1,
                   steam_deck_updated_at = ?
               WHERE app_id = ?""",
            (category, updated_at, game.app_id),
        )
        _require_game_row(cursor, game)
    game.steam_deck_updated_at = updated_at


def mark_steam_feature_unavailable(game):
    """Mark an explicit Store success=false as unavailable, without claiming features are absent."""
    if game.steam_features_checked:
        # Preserve previously verified features when a Store listing disappears.
        return
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE games SET steam_features_unavailable = 1 WHERE app_id = ?",
            (game.app_id,),
        )
        _require_game_row(cursor, game)
    game.steam_features_unavailable = True


def save_achievement_data(game):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET
                achievement_total = ?,
                achievements_unlocked = ?,
                achievements_checked = ?,
                achievements_updated_at = ?,
                achievements_playtime_minutes = ?
            WHERE app_id = ?
            """,
            (
                game.achievement_total,
                game.achievements_unlocked,
                int(game.achievements_checked),
                game.achievements_updated_at,
                game.achievements_playtime_minutes,
                game.app_id,
            ),
        )

        _require_game_row(cursor, game)


def save_manual_status(game):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET manual_status = ?
            WHERE app_id = ?
            """,
            (
                game.manual_status,
                game.app_id,
            ),
        )

        _require_game_row(cursor, game)


def save_steam_classifications(classifications):
    if not classifications:
        return None

    valid_types = {
        "game",
        "software",
        "dlc",
        "video",
        "hardware",
        "test",
        "unknown",
    }

    for app_id, steam_type in classifications.items():
        if not isinstance(app_id, int) or app_id <= 0:
            raise ValueError(
                f"Invalid Steam App ID in classification results: {app_id!r}"
            )

        if steam_type not in valid_types:
            raise ValueError(
                f"Invalid Steam classification for AppID {app_id}: {steam_type!r}"
            )

    updated_at = int(time.time())

    with get_connection() as connection:
        for app_id, steam_type in classifications.items():
            cursor = connection.execute(
                """
                UPDATE games
                SET
                    steam_type = ?,
                    classification_updated_at = ?
                WHERE app_id = ?
                """,
                (
                    steam_type,
                    updated_at,
                    app_id,
                ),
            )

            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"Could not save Steam classification "
                    f"for AppID {app_id}: game not found."
                )

    return updated_at


def load_games():
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT
                app_id,
                name,
                playtime_minutes,
                playtime_2weeks_minutes,
                last_played_timestamp,
                steam_type,
                classification_updated_at,
                metadata_checked,
                steamspy_positive,
                steamspy_negative,
                hltb_main,
                hltb_main_extra,
                hltb_completionist,
                hltb_all_styles,
                hltb_match_name,
                hltb_similarity,
                hltb_game_id,
                hltb_web_link,
                hltb_match_status,
                hltb_checked,
                achievement_total,
                achievements_unlocked,
                achievements_checked,
                achievements_updated_at,
                achievements_playtime_minutes,
                manual_status,
                metadata_updated_at,
                hltb_updated_at,
                steam_short_description,
                steam_features_checked,
                steam_features_updated_at,
                steam_features_unavailable,
                steam_deck_compat_category,
                steam_deck_checked,
                steam_deck_updated_at,
                hltb_match_locked
            FROM games
        """).fetchall()

        genres_by_app_id = {}

        for app_id, genre_name in connection.execute(
            """
            SELECT game_genres.app_id, genres.name
            FROM game_genres
            JOIN genres ON genres.genre_id = game_genres.genre_id
            """
        ).fetchall():
            genres_by_app_id.setdefault(app_id, []).append(genre_name)

        tags_by_app_id = {}

        for app_id, tag_name, weight in connection.execute(
            """
            SELECT game_tags.app_id, tags.name, game_tags.weight
            FROM game_tags
            JOIN tags ON tags.tag_id = game_tags.tag_id
            """
        ).fetchall():
            tags_by_app_id.setdefault(app_id, {})[tag_name] = weight

        features_by_app_id = {}
        for app_id, category_id in connection.execute(
            "SELECT app_id, category_id FROM game_steam_features"
        ).fetchall():
            features_by_app_id.setdefault(app_id, set()).add(category_id)

        games = []

        for row in rows:
            app_id = row[0]
            game = Game(
                app_id=app_id,
                name=row[1],
                playtime_minutes=row[2],
                playtime_2weeks_minutes=row[3],
                last_played_timestamp=row[4],
                steam_type=row[5],
                classification_updated_at=row[6],
                metadata_checked=bool(row[7]),
                steamspy_positive=row[8],
                steamspy_negative=row[9],
                hltb_main=row[10],
                hltb_main_extra=row[11],
                hltb_completionist=row[12],
                hltb_all_styles=row[13],
                hltb_match_name=row[14],
                hltb_similarity=row[15],
                hltb_game_id=row[16],
                hltb_web_link=row[17],
                hltb_match_status=row[18],
                hltb_checked=bool(row[19]),
                achievement_total=row[20],
                achievements_unlocked=row[21],
                achievements_checked=bool(row[22]),
                achievements_updated_at=row[23],
                achievements_playtime_minutes=row[24],
                genres=genres_by_app_id.get(app_id, []),
                tags=tags_by_app_id.get(app_id, {}),
                manual_status=row[25],
                metadata_updated_at=row[26],
                hltb_updated_at=row[27],
                steam_short_description=row[28],
                steam_features_checked=bool(row[29]),
                steam_features_updated_at=row[30],
                steam_features_unavailable=bool(row[31]),
                steam_feature_ids=features_by_app_id.get(app_id, set()),
                steam_deck_compat_category=row[32],
                steam_deck_checked=bool(row[33]),
                steam_deck_updated_at=row[34],
                hltb_match_locked=bool(row[35]),
            )
            games.append(game)

        return games


def get_database_steam_id():
    with get_connection() as connection:
        row = connection.execute(
            "SELECT steam_id FROM database_info WHERE id = 1"
        ).fetchone()

    if row is None:
        return None

    return row[0]


def set_database_steam_id(steam_id):
    with get_connection() as connection:
        existing_steam_id = connection.execute(
            "SELECT steam_id FROM database_info WHERE id = 1"
        ).fetchone()

        if existing_steam_id is not None and existing_steam_id[0] != steam_id:
            raise ValueError(
                "This database already belongs to a different Steam account."
            )

        connection.execute(
            "INSERT OR IGNORE INTO database_info (id, steam_id) VALUES (1, ?)",
            (steam_id,),
        )


def _database_sidecar_files(database_path):
    database_path = Path(database_path)
    return [
        Path(f"{database_path}-journal"),
        Path(f"{database_path}-wal"),
        Path(f"{database_path}-shm"),
    ]


def inspect_database_file(database_path):
    database_path = Path(database_path)

    if not database_path.exists() or not database_path.is_file():
        raise ValueError("The selected database file does not exist.")

    try:
        uri = database_path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
    except (OSError, sqlite3.Error) as error:
        raise ValueError(f"Could not open the selected database: {error}") from error

    try:
        connection.execute("PRAGMA busy_timeout = 3000")
        quick_check = connection.execute("PRAGMA quick_check").fetchone()

        if quick_check is None or quick_check[0] != "ok":
            detail = quick_check[0] if quick_check else "unknown integrity error"
            raise ValueError(f"SQLite integrity check failed: {detail}")

        table_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        required_tables = {"database_info", "games"}
        missing_tables = required_tables - table_names

        if missing_tables:
            missing = ", ".join(sorted(missing_tables))
            raise ValueError(
                "The selected file is a SQLite database, but it does not look like "
                f"a SteamLibraryData database. Missing: {missing}."
            )

        required_database_info_columns = {"id", "steam_id"}
        database_info_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(database_info)").fetchall()
        }
        missing_database_info_columns = (
            required_database_info_columns - database_info_columns
        )

        if missing_database_info_columns:
            missing = ", ".join(sorted(missing_database_info_columns))
            raise ValueError(
                "The selected database is missing required database-info fields: "
                f"{missing}."
            )

        required_game_columns = {
            "app_id",
            "name",
            "playtime_minutes",
            "metadata_checked",
            "hltb_main",
            "hltb_main_extra",
            "hltb_completionist",
            "hltb_all_styles",
            "hltb_match_name",
            "hltb_similarity",
            "hltb_checked",
            "achievement_total",
            "achievements_unlocked",
            "achievements_checked",
        }
        game_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(games)").fetchall()
        }
        missing_game_columns = required_game_columns - game_columns

        if missing_game_columns:
            missing = ", ".join(sorted(missing_game_columns))
            raise ValueError(
                "The selected database has an incomplete games schema and cannot be "
                f"safely restored. Missing: {missing}."
            )

        steam_id_row = connection.execute(
            "SELECT steam_id FROM database_info WHERE id = 1"
        ).fetchone()
        game_count = connection.execute("SELECT COUNT(*) FROM games").fetchone()[0]

        return {
            "path": database_path,
            "steam_id": steam_id_row[0] if steam_id_row is not None else None,
            "game_count": game_count,
            "integrity": "ok",
            "size_bytes": database_path.stat().st_size,
        }
    except sqlite3.Error as error:
        raise ValueError(
            f"Could not validate the selected database: {error}"
        ) from error
    finally:
        connection.close()


def _default_backup_path(prefix="steam_backlog_backup"):
    BACKUP_DIRECTORY.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = f"{time.time_ns() % 1_000_000_000:09d}"
    candidate = BACKUP_DIRECTORY / f"{prefix}_{timestamp}-{suffix}.db"
    counter = 2

    while candidate.exists():
        candidate = BACKUP_DIRECTORY / f"{prefix}_{timestamp}-{suffix}-{counter}.db"
        counter += 1

    return candidate


def create_database_backup(destination=None, prefix="steam_backlog_backup"):
    if not DB_FILE.exists():
        raise FileNotFoundError("There is no local database to back up.")

    destination = (
        Path(destination) if destination is not None else _default_backup_path(prefix)
    )
    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.resolve() == DB_FILE.resolve():
        raise ValueError("A backup cannot overwrite the active database.")

    temporary = destination.with_name(f".{destination.name}.{time.time_ns()}.tmp")

    try:
        with (
            closing(sqlite3.connect(DB_FILE)) as source,
            closing(sqlite3.connect(temporary)) as target,
        ):
            source.execute("PRAGMA busy_timeout = 30000")
            source.backup(target)
            target.commit()

        inspect_database_file(temporary)
        os.replace(temporary, destination)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise

    return destination


def restore_database_backup(source_path, expected_steam_id=None):
    source_path = Path(source_path)
    source_info = inspect_database_file(source_path)
    backup_steam_id = source_info["steam_id"]

    if expected_steam_id is not None:
        if backup_steam_id is None:
            raise ValueError(
                "The selected backup does not identify a Steam account, so it cannot "
                "be restored over the currently configured account."
            )

        if str(backup_steam_id) != str(expected_steam_id):
            raise ValueError(
                "The selected backup belongs to a different Steam account."
            )

    safety_backup = None

    if DB_FILE.exists():
        safety_backup = create_database_backup(prefix="pre_restore")

    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = DB_FILE.with_name(f".{DB_FILE.name}.{time.time_ns()}.restore.tmp")

    try:
        with (
            closing(sqlite3.connect(source_path)) as source,
            closing(sqlite3.connect(temporary)) as target,
        ):
            source.execute("PRAGMA busy_timeout = 30000")
            source.backup(target)
            target.commit()

        inspect_database_file(temporary)

        for sidecar in _database_sidecar_files(DB_FILE):
            if sidecar.exists():
                sidecar.unlink()

        os.replace(temporary, DB_FILE)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise

    return safety_backup


def delete_database():
    files = [DB_FILE, *_database_sidecar_files(DB_FILE)]

    for file in files:
        if file.exists():
            file.unlink()


def delete_games_not_in(app_ids):
    app_ids = set(app_ids)

    with get_connection() as connection:
        rows = connection.execute("SELECT app_id FROM games").fetchall()

        for row in rows:
            app_id = row[0]

            if app_id not in app_ids:
                connection.execute("DELETE FROM games WHERE app_id = ?", (app_id,))


def ensure_recommendation_tables(connection):
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS game_ratings (
            app_id INTEGER PRIMARY KEY,
            rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            updated_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS recommendation_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            method TEXT NOT NULL,
            model_version INTEGER NOT NULL,
            feature_version INTEGER NOT NULL,
            generated_at INTEGER NOT NULL,
            training_game_count INTEGER NOT NULL,
            rated_game_count INTEGER NOT NULL,
            implicit_game_count INTEGER NOT NULL,
            candidate_game_count INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS game_recommendations (
            app_id INTEGER PRIMARY KEY,
            score REAL NOT NULL,
            match_tier TEXT,
            explanation_json TEXT,
            generated_at INTEGER NOT NULL,

            FOREIGN KEY (app_id)
                REFERENCES games(app_id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_game_recommendations_score
        ON game_recommendations(score DESC);
        """
    )


def ensure_game_columns(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(games)").fetchall()}

    if "playtime_2weeks_minutes" not in columns:
        conn.execute(
            "ALTER TABLE games ADD COLUMN playtime_2weeks_minutes INTEGER NOT NULL DEFAULT 0"
        )

    if "last_played_timestamp" not in columns:
        conn.execute(
            "ALTER TABLE games ADD COLUMN last_played_timestamp INTEGER NOT NULL DEFAULT 0"
        )

    if "manual_status" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN manual_status TEXT DEFAULT NULL")

    if "hltb_game_id" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN hltb_game_id INTEGER")

    if "hltb_web_link" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN hltb_web_link TEXT")

    if "hltb_match_status" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN hltb_match_status TEXT")

    if "steam_type" not in columns:
        conn.execute(
            "ALTER TABLE games ADD COLUMN steam_type TEXT NOT NULL DEFAULT 'unknown'"
        )

    if "classification_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN classification_updated_at INTEGER")

    if "steamspy_positive" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steamspy_positive INTEGER")

    if "steamspy_negative" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steamspy_negative INTEGER")

    if "achievements_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN achievements_updated_at INTEGER")

    if "achievements_playtime_minutes" not in columns:
        conn.execute(
            "ALTER TABLE games ADD COLUMN achievements_playtime_minutes INTEGER"
        )

    if "metadata_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN metadata_updated_at INTEGER")

    if "hltb_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN hltb_updated_at INTEGER")

    if "hltb_match_locked" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN hltb_match_locked INTEGER NOT NULL DEFAULT 0")

    if "steam_short_description" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_short_description TEXT")

    if "steam_features_checked" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_features_checked INTEGER NOT NULL DEFAULT 0")

    if "steam_features_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_features_updated_at INTEGER")

    if "steam_features_unavailable" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_features_unavailable INTEGER NOT NULL DEFAULT 0")

    if "steam_deck_compat_category" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_deck_compat_category INTEGER")

    if "steam_deck_checked" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_deck_checked INTEGER NOT NULL DEFAULT 0")

    if "steam_deck_updated_at" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN steam_deck_updated_at INTEGER")


def reset_empty_hltb_checks():
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE games
            SET hltb_checked = 0
            WHERE hltb_checked = 1
              AND hltb_match_status IS NULL
              AND hltb_match_name IS NULL
              AND hltb_main IS NULL
              AND hltb_main_extra IS NULL
              AND hltb_completionist IS NULL
              AND hltb_all_styles IS NULL
            """
        )

        return cursor.rowcount


def load_hltb_candidates(app_id):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                hltb_game_id,
                game_name,
                game_web_link,
                main_story,
                main_extra,
                completionist,
                all_styles,
                similarity,
                search_query
            FROM hltb_candidates
            WHERE app_id = ?
            ORDER BY similarity DESC
            """,
            (app_id,),
        ).fetchall()

    return [
        {
            "game_id": row[0],
            "game_name": row[1],
            "game_web_link": row[2],
            "main_story": row[3],
            "main_extra": row[4],
            "completionist": row[5],
            "all_styles": row[6],
            "similarity": row[7],
            "search_query": row[8],
        }
        for row in rows
    ]


def get_game_rating(app_id):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT rating
            FROM game_ratings
            WHERE app_id = ?
            """,
            (app_id,),
        ).fetchone()

    if row is None:
        return None

    return row[0]


def set_game_rating(app_id, rating):
    rating = int(rating)

    if rating < 1 or rating > 5:
        raise ValueError("Rating must be between 1 and 5.")

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO game_ratings (
                app_id,
                rating,
                updated_at
            )
            VALUES (?, ?, CAST(strftime('%s', 'now') AS INTEGER))
            ON CONFLICT(app_id) DO UPDATE SET
                rating = excluded.rating,
                updated_at = excluded.updated_at
            """,
            (app_id, rating),
        )

        invalidate_recommendations(connection)


def clear_game_rating(app_id):
    with get_connection() as connection:
        connection.execute(
            """
            DELETE FROM game_ratings
            WHERE app_id = ?
            """,
            (app_id,),
        )

        invalidate_recommendations(connection)


def invalidate_recommendations(connection):
    connection.execute("DELETE FROM game_recommendations")
    connection.execute("DELETE FROM recommendation_state")


def load_game_ratings():
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                app_id,
                rating
            FROM game_ratings
            """
        ).fetchall()

    return {app_id: rating for app_id, rating in rows}
