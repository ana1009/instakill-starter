"""Deterministically seeds instakill.db with MovieLens (ml-latest-small)."""
import csv
import io
import re
import sqlite3
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
import ssl

from app.db.database import DB_PATH, get_connection, init_db

MOVIELENS_URL = "https://files.grouplens.org/datasets/movielens/ml-latest-small.zip"
CACHE_ZIP = Path(__file__).resolve().parent.parent / ".cache" / "ml-latest-small.zip"
YEAR_RE = re.compile(r"\((\d{4})\)\s*$")


def _ts_to_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _ensure_movielens_zip() -> Path:
    if not CACHE_ZIP.exists():
        CACHE_ZIP.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading MovieLens dataset to {CACHE_ZIP}...")
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(MOVIELENS_URL, context=ctx) as resp:
                CACHE_ZIP.write_bytes(resp.read())
        except Exception:
            unverified_ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(MOVIELENS_URL, context=unverified_ctx) as resp:
                CACHE_ZIP.write_bytes(resp.read())
    return CACHE_ZIP


def seed() -> None:
    zip_path = _ensure_movielens_zip()
    init_db()

    with zipfile.ZipFile(zip_path, "r") as zf:
        movies_raw = zf.read("ml-latest-small/movies.csv").decode("utf-8")
        ratings_raw = zf.read("ml-latest-small/ratings.csv").decode("utf-8")

    movies: dict[int, tuple[str, str]] = {}
    for row in csv.DictReader(io.StringIO(movies_raw)):
        mid = int(row["movieId"])
        movies[mid] = (row["title"].strip(), row["genres"].strip())

    likes: list[tuple[int, int, int]] = []  # (timestamp, user_id, movie_id)
    user_min_ts: dict[int, int] = {}
    movie_min_ts: dict[int, int] = {}

    for row in csv.DictReader(io.StringIO(ratings_raw)):
        uid = int(row["userId"])
        mid = int(row["movieId"])
        rating = float(row["rating"])
        ts = int(row["timestamp"])

        if uid not in user_min_ts or ts < user_min_ts[uid]:
            user_min_ts[uid] = ts
        if mid not in movie_min_ts or ts < movie_min_ts[mid]:
            movie_min_ts[mid] = ts

        if rating >= 4.0 and mid in movies:
            likes.append((ts, uid, mid))

    likes.sort()  # Sortare cronologică deterministă
    n_users = max(user_min_ts.keys())
    default_ts = min(user_min_ts.values())

    users_rows = [
        (uid, f"user_{uid}", _ts_to_str(user_min_ts.get(uid, default_ts)))
        for uid in range(1, n_users + 1)
    ]

    posts_rows = []
    post_author: dict[int, int] = {}
    for mid in sorted(movies.keys()):
        title, genres = movies[mid]
        author_id = (mid % n_users) + 1
        post_author[mid] = author_id

        m = YEAR_RE.search(title)
        if m:
            year = max(1970, min(2025, int(m.group(1))))
            rel_ts = int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp())
            created_ts = min(rel_ts, movie_min_ts.get(mid, rel_ts))
        else:
            created_ts = movie_min_ts.get(mid, default_ts)

        posts_rows.append((mid, author_id, f"{title} [{genres}]", _ts_to_str(created_ts)))

    likes_rows = [(uid, mid, _ts_to_str(ts)) for ts, uid, mid in likes]

    # Derivăm follow-urile strict din istoricul trecut de like-uri (al 2-lea like la același autor)
    author_like_counts: dict[tuple[int, int], int] = {}
    follows_rows = []
    for ts, uid, mid in likes:
        author_id = post_author[mid]
        if author_id == uid:
            continue
        key = (uid, author_id)
        cnt = author_like_counts.get(key, 0) + 1
        author_like_counts[key] = cnt
        if cnt == 2:
            follows_rows.append((uid, author_id, _ts_to_str(ts)))

    with get_connection() as conn:
        conn.execute("DELETE FROM user_like")
        conn.execute("DELETE FROM user_follow")
        conn.execute("DELETE FROM post")
        conn.execute("DELETE FROM user")
        conn.executemany("INSERT INTO user (id, username, created_at) VALUES (?, ?, ?)", users_rows)
        conn.executemany("INSERT INTO post (id, user_id, content, created_at) VALUES (?, ?, ?, ?)", posts_rows)
        conn.executemany("INSERT INTO user_like (user_id, post_id, created_at) VALUES (?, ?, ?)", likes_rows)
        conn.executemany(
            "INSERT INTO user_follow (follower_id, followed_id, created_at) VALUES (?, ?, ?)", follows_rows
        )
        conn.commit()

    print(
        f"Seeded {DB_PATH.name}: {len(users_rows)} users, {len(posts_rows)} posts, "
        f"{len(follows_rows)} follows, {len(likes_rows)} likes."
    )


if __name__ == "__main__":
    seed()