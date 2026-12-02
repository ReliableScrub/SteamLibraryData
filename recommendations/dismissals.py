"""Persist temporary recommendation hides in the current account's database."""

import time

from storage.database import get_connection


def _ensure_table(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS recommendation_snoozes (
            app_id INTEGER PRIMARY KEY
                REFERENCES games(app_id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL
        )
        """
    )


def load_active_snoozes():
    now = int(time.time())
    with get_connection() as connection:
        _ensure_table(connection)
        connection.execute(
            "DELETE FROM recommendation_snoozes WHERE expires_at <= ?",
            (now,),
        )
        rows = connection.execute(
            "SELECT app_id FROM recommendation_snoozes WHERE expires_at > ?",
            (now,),
        ).fetchall()
    return {app_id for (app_id,) in rows}


def snooze_game(app_id, days=30):
    expires_at = int(time.time()) + days * 24 * 60 * 60
    with get_connection() as connection:
        _ensure_table(connection)
        connection.execute(
            """
            INSERT INTO recommendation_snoozes (app_id, expires_at)
            VALUES (?, ?)
            ON CONFLICT(app_id) DO UPDATE SET expires_at = excluded.expires_at
            """,
            (app_id, expires_at),
        )


def clear_snooze(app_id):
    with get_connection() as connection:
        _ensure_table(connection)
        connection.execute(
            "DELETE FROM recommendation_snoozes WHERE app_id = ?",
            (app_id,),
        )


def get_snooze_expires_at(app_id):
    """Return the current hide expiration, or None if not hidden."""
    now = int(time.time())
    with get_connection() as connection:
        _ensure_table(connection)
        row = connection.execute(
            """SELECT expires_at FROM recommendation_snoozes
               WHERE app_id = ? AND expires_at > ?""",
            (app_id, now),
        ).fetchone()
    return row[0] if row is not None else None
