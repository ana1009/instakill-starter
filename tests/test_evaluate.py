import math
import sqlite3
from pathlib import Path

from scripts.evaluate import compute_ndcg_at_10, create_snapshot, evaluate


def test_ndcg_at_10_handmade():
    # Nicio postare relevantă
    assert compute_ndcg_at_10([1, 2, 3], {99}) == 0.0
    # Toate relevantele primele
    assert compute_ndcg_at_10([10, 20, 30], {10, 20}) == 1.0
    # O singură postare relevantă pe poziția 3 (index 2)
    expected = (1.0 / math.log2(2 + 2)) / 1.0
    assert abs(compute_ndcg_at_10([1, 2, 10, 3], {10}) - expected) < 1e-9


def _make_fixture_db(path: Path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE user (id INTEGER PRIMARY KEY, username TEXT, created_at INTEGER);
        CREATE TABLE post (id INTEGER PRIMARY KEY, user_id INTEGER, content TEXT, created_at INTEGER);
        CREATE TABLE user_like (user_id INTEGER, post_id INTEGER, created_at INTEGER);
        CREATE TABLE user_follow (follower_id INTEGER, followee_id INTEGER, created_at INTEGER);

        INSERT INTO user VALUES (1, 'u1', 100), (2, 'u2', 100);
        INSERT INTO post VALUES
            (1, 2, 'p1', 1000),
            (2, 2, 'p2', 1100),
            (3, 2, 'p3', 1200),
            (4, 2, 'p4', 1300),
            (5, 2, 'p5_future', 2500);

        INSERT INTO user_like VALUES
            (1, 1, 1400),
            (1, 2, 1500),
            (1, 3, 1600),
            (1, 4, 2200);

        INSERT INTO user_follow VALUES
            (1, 2, 1400),
            (2, 1, 2300);
    """)
    conn.commit()
    conn.close()


def test_snapshot_no_leakage(tmp_path: Path):
    src = tmp_path / "src.db"
    snap = tmp_path / "snap.db"
    _make_fixture_db(src)

    cutoff_ts = 2000
    create_snapshot(src, snap, cutoff_ts, "1970-01-01T00:33:20Z")

    conn = sqlite3.connect(snap)
    assert conn.execute("SELECT COUNT(*) FROM post WHERE created_at >= ?", (cutoff_ts,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM user_like WHERE created_at >= ?", (cutoff_ts,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM user_follow WHERE created_at >= ?", (cutoff_ts,)).fetchone()[0] == 0
    conn.close()


def test_determinism_and_service_call(tmp_path: Path, monkeypatch):
    db = tmp_path / "fixture.db"
    _make_fixture_db(db)

    calls = []

    def fake_build_feed(user_id: int, limit: int, strategy: str, now: int | None = None):
        calls.append((user_id, strategy, now))
        return {
            "user_id": user_id,
            "strategy": strategy,
            "results": [{"post_id": 4}, {"post_id": 1}, {"post_id": 2}, {"post_id": 3}],
        }

    monkeypatch.setattr("scripts.evaluate.build_feed", fake_build_feed)

    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    evaluate(db, "1970-01-01T00:33:20Z", seed=42, out_dir=out1)
    evaluate(db, "1970-01-01T00:33:20Z", seed=42, out_dir=out2)

    assert len(calls) > 0
    assert all(now == 2000 for _, _, now in calls)
    assert (out1 / "eval_results.csv").read_bytes() == (out2 / "eval_results.csv").read_bytes()