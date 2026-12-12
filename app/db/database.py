"""SQLite bootstrap and persistence helpers for InstaKill."""
import sqlite3
from pathlib import Path
from typing import Any, Optional

DB_PATH = Path(__file__).resolve().parent.parent.parent / "instakill.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS post (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES user(id),
    content TEXT NOT NULL,
    spam_status TEXT NOT NULL DEFAULT 'unchecked',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def check_user_exists(user_id: int) -> bool:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM user WHERE id = ?", (user_id,))
        return cursor.fetchone() is not None


def get_user_liked_post_ids(user_id: int) -> set[int]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT post_id FROM user_like WHERE user_id = ?", (user_id,))
        return {row[0] for row in cursor.fetchall()}


def get_user_followed_authors(user_id: int) -> set[int]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT followed_id FROM user_follow WHERE follower_id = ?", (user_id,))
        return {row[0] for row in cursor.fetchall()}


def get_feed_candidates() -> list[dict]:
    with get_connection() as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id as post_id, user_id, content,
            COALESCE(unixepoch(created_at), 1700000000) as created_at
            FROM post
        """)
        return [dict(row) for row in cursor.fetchall()]


def get_global_post_likes() -> dict[int, int]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT post_id, COUNT(*) FROM user_like GROUP BY post_id")
        return {row[0]: row[1] for row in cursor.fetchall()}


def create_post(user_id: int, content: str, spam_status: str = "unchecked") -> dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO post (user_id, content, spam_status) VALUES (?, ?, ?)",
            (user_id, content, spam_status),
        )
        post_id = cursor.lastrowid
        conn.commit()
        cursor.execute(
            "SELECT id, user_id, content, spam_status, created_at FROM post WHERE id = ?",
            (post_id,),
        )
        return dict(cursor.fetchone())


def get_post_by_id(post_id: int) -> Optional[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, content, spam_status, created_at FROM post WHERE id = ?",
            (post_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row is not None else None


def update_post_content(post_id: int, content: str, spam_status: str) -> Optional[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE post SET content = ?, spam_status = ? WHERE id = ?",
            (content, spam_status, post_id),
        )
        if cursor.rowcount == 0:
            return None
        conn.commit()
        cursor.execute(
            "SELECT id, user_id, content, spam_status, created_at FROM post WHERE id = ?",
            (post_id,),
        )
        return dict(cursor.fetchone())


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(SCHEMA)

        # Migrare sigură pentru baze de date existente create înainte de Week 9
        cols = {row[1] for row in conn.execute("PRAGMA table_info(post)").fetchall()}
        if "spam_status" not in cols:
            conn.execute("ALTER TABLE post ADD COLUMN spam_status TEXT NOT NULL DEFAULT 'unchecked'")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_follow (
                follower_id INTEGER NOT NULL,
                followed_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (follower_id, followed_id),
                FOREIGN KEY (follower_id) REFERENCES user(id),
                FOREIGN KEY (followed_id) REFERENCES user(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_like (
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, post_id),
                FOREIGN KEY (user_id) REFERENCES user(id),
                FOREIGN KEY (post_id) REFERENCES post(id)
            )
        """)
        conn.commit()


if __name__ == "__main__":
    init_db()
    print(f"Initialized database at {DB_PATH}")