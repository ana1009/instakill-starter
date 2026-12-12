import argparse
import base64
import hashlib
import heapq
import io
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Asigură importul pachetului `app` indiferent de directorul din care se rulează scriptul
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from app.db import database
from app.services.feed_service import build_feed

SYSTEMS = ["chronological", "popularity", "for_you", "learned"]
BASELINES = ["chronological", "popularity", "for_you"]
COLORS = {
    "chronological": "#9AA6BD",
    "popularity": "#F7A30F",
    "for_you": "#10ADB6",
    "learned": "#0B2F63",
}
USER_GROUPS = ["new (<10 likes)", "casual (10-49)", "regular (50-199)", "power (200+)"]


def compute_ndcg_at_10(ranked_post_ids: list[int], relevant_post_ids: set[int], k: int = 10) -> float:
    """Calculează NDCG@10 cu mai multe postări relevante."""
    if not relevant_post_ids:
        return 0.0
    top_k = ranked_post_ids[:k]
    dcg = sum(1.0 / np.log2(i + 2) for i, pid in enumerate(top_k) if pid in relevant_post_ids)
    n_ideal = min(len(relevant_post_ids), k)
    idcg = sum(1.0 / np.log2(i + 2) for i in range(n_ideal))
    return float(dcg / idcg) if idcg > 0 else 0.0


def paired_bootstrap(a: np.ndarray, b: np.ndarray, n_boot: int = 2000, seed: int = 42) -> dict:
    """Interval de încredere 95% prin paired bootstrap pentru mean(a - b)."""
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(d), size=(n_boot, len(d)))
    means = d[idx].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return {"diff": float(d.mean()), "low": float(low), "high": float(high)}


def verdict(r: dict) -> str:
    return "wins" if r["low"] > 0 else "loses" if r["high"] < 0 else "unclear"


def assign_user_group(prior_likes: int) -> str:
    if prior_likes < 10:
        return "new (<10 likes)"
    if prior_likes < 50:
        return "casual (10-49)"
    if prior_likes < 200:
        return "regular (50-199)"
    return "power (200+)"


def db_fingerprint(db_path: Path) -> str:
    h = hashlib.sha256()
    with open(db_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT_DIR, text=True
        ).strip()
    except Exception:
        return "unknown"


def _to_unix_ts(val) -> int:
    if isinstance(val, (int, float)):
        return int(val)
    dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _to_iso_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def determine_cutoff(conn: sqlite3.Connection, cutoff_arg: str | None) -> tuple[int, str]:
    """Returnează (cutoff_unix_ts, cutoff_iso_str). Implicit: momentul la care au avut loc 80% din like-uri."""
    if cutoff_arg:
        ts = _to_unix_ts(cutoff_arg)
        return ts, cutoff_arg

    rows = conn.execute("SELECT created_at FROM user_like ORDER BY created_at ASC").fetchall()
    if not rows:
        raise ValueError("Baza de date nu conține like-uri pentru a calcula cut-off-ul.")
    idx = min(int(len(rows) * 0.8), len(rows) - 1)
    ts = _to_unix_ts(rows[idx][0])
    return ts, _to_iso_str(ts)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def create_snapshot(src_db: Path, dst_db: Path, cutoff_ts: int, cutoff_iso: str) -> None:
    """Copiază baza de date și șterge orice înregistrare cu timestamp >= T (zero leakage)."""
    shutil.copy2(src_db, dst_db)
    conn = sqlite3.connect(dst_db)
    try:
        for table in ("user_like", "post", "user_follow"):
            cols = _table_columns(conn, table)
            if not cols or "created_at" not in cols:
                continue
            conn.execute(
                f"DELETE FROM {table} WHERE (CASE WHEN typeof(created_at) = 'text' THEN unixepoch(created_at) ELSE created_at END) >= ?",
                (cutoff_ts,),
            )
        conn.commit()
    finally:
        conn.close()


def score_popularity_for_user(
    all_posts: list[tuple[int, int]],
    post_like_counts: dict[int, int],
    user_id: int,
    prior_liked_ids: set[int],
    limit: int = 10,
) -> list[int]:
    """Scorer 'popularity' implementat exclusiv în scriptul de evaluare."""
    scored = []
    for post_id, author_id in all_posts:
        if author_id == user_id or post_id in prior_liked_ids:
            continue
        likes = post_like_counts.get(post_id, 0)
        scored.append((-likes, post_id))
    best = heapq.nsmallest(limit, scored)
    return [post_id for _, post_id in best]


def call_feed_service(snapshot_db: Path, user_id: int, strategy: str, now_ts: int, limit: int = 10) -> list[int]:
    """Apelează funcția de serviciu build_feed pe baza de date snapshot, cu now=T."""
    orig_connect = sqlite3.connect
    opened_conns = []
    saved_attrs = {}
    for attr in ("DB_PATH", "DATABASE_PATH", "DB_FILE"):
        if hasattr(database, attr):
            saved_attrs[attr] = getattr(database, attr)
            setattr(database, attr, snapshot_db if isinstance(saved_attrs[attr], Path) else str(snapshot_db))

    def _snap_connect(db, *args, **kwargs):
        target = snapshot_db if str(db) != ":memory:" else db
        conn = orig_connect(target, *args, **kwargs)
        opened_conns.append(conn)
        return conn

    sqlite3.connect = _snap_connect
    try:
        feed = build_feed(user_id=user_id, limit=limit, strategy=strategy, now=now_ts)
        if not feed or "results" not in feed:
            return []
        return [item["post_id"] for item in feed["results"]]
    finally:
        sqlite3.connect = orig_connect
        for conn in opened_conns:
            try:
                conn.close()
            except Exception:
                pass
        for attr, orig_val in saved_attrs.items():
            setattr(database, attr, orig_val)


def fig_to_base64(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def build_charts(df: pd.DataFrame, seed: int) -> list[str]:
    imgs = []

    # Grafic 1: Cine câștigă per total și cât de siguri suntem?
    fig1, ax = plt.subplots(figsize=(8.5, 4))
    for i, strat in enumerate(SYSTEMS):
        vals = df[df["strategy"] == strat]["ndcg_at_10"].to_numpy()
        r = paired_bootstrap(vals, np.zeros_like(vals), seed=seed)
        ax.errorbar(
            r["diff"], i,
            xerr=[[r["diff"] - r["low"]], [r["high"] - r["diff"]]],
            fmt="o", color=COLORS[strat], capsize=5, ms=8
        )
    ax.set_yticks(range(len(SYSTEMS)), SYSTEMS)
    ax.set_xlim(0, max(0.15, ax.get_xlim()[1] * 1.15))
    ax.set_xlabel("Mean NDCG@10 (95% paired bootstrap interval)")
    ax.set_title("1 · Which feed strategy puts more future likes in the top 10?")
    imgs.append(fig_to_base64(fig1))

    # Grafic 2: Unde câștigă sau pierde modelul antrenat față de cel mai bun baseline?
    fig2, ax = plt.subplots(figsize=(8.5, 4.5))
    pivot = df.pivot(index=["user_id", "user_group"], columns="strategy", values="ndcg_at_10").reset_index()
    labels, y_pos, y = [], [], 0
    for grp in USER_GROUPS:
        part = pivot[pivot["user_group"] == grp]
        if len(part) < 2:
            continue
        best_base = part[BASELINES].mean().idxmax()
        r = paired_bootstrap(part["learned"], part[best_base], seed=seed)
        v = verdict(r)
        color = {"wins": "#2e8a00", "loses": "#c4121e", "unclear": "#b26b00"}[v]
        ax.errorbar(
            r["diff"], y,
            xerr=[[r["diff"] - r["low"]], [r["high"] - r["diff"]]],
            fmt="o", color=color, capsize=4, ms=7
        )
        labels.append(f"{grp} vs {best_base} (n={len(part)})")
        y_pos.append(y)
        y += 1
    ax.set_yticks(y_pos, labels)
    ax.invert_yaxis()
    m = max(0.05, abs(ax.get_xlim()[0]), abs(ax.get_xlim()[1]))
    ax.set_xlim(-m, m)
    ax.axvline(0, color="black", lw=1)
    ax.set_xlabel("NDCG@10 difference: learned minus best baseline (left of 0 = loses)")
    ax.set_title("2 · Where does the learned model win or lose by user activity?")
    imgs.append(fig_to_base64(fig2))

    # Grafic 3: Cum variază calitatea în funcție de istoricul utilizatorului?
    fig3, ax = plt.subplots(figsize=(8.5, 4.5))
    present_groups = [g for g in USER_GROUPS if g in pivot["user_group"].values]
    x = np.arange(len(present_groups))
    for strat in SYSTEMS:
        means = [pivot[pivot["user_group"] == g][strat].mean() for g in present_groups]
        ax.plot(x, means, "o-", color=COLORS[strat], label=strat)
    ax.set_xticks(x, present_groups)
    ax.set_ylim(0, None)
    ax.set_ylabel("Mean NDCG@10")
    ax.set_xlabel("User activity group (likes before cut-off)")
    ax.legend()
    ax.set_title("3 · How does feed quality change with user history?")
    imgs.append(fig_to_base64(fig3))

    return imgs


def evaluate(db_path: Path, cutoff_arg: str | None, seed: int, out_dir: Path) -> None:
    if not db_path.exists():
        raise FileNotFoundError(f"Nu există baza de date: {db_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    orig_conn = sqlite3.connect(db_path)
    cutoff_ts, cutoff_iso = determine_cutoff(orig_conn, cutoff_arg)

    with tempfile.TemporaryDirectory() as tmpdir:
        snap_db = Path(tmpdir) / "snapshot.db"
        create_snapshot(db_path, snap_db, cutoff_ts, cutoff_iso)
        snap_conn = sqlite3.connect(snap_db)

        snap_posts_rows = snap_conn.execute("SELECT id, user_id FROM post ORDER BY id ASC").fetchall()
        snap_post_ids = {r[0] for r in snap_posts_rows}

        prior_likes_rows = snap_conn.execute("SELECT user_id, post_id FROM user_like").fetchall()
        prior_by_user: dict[int, set[int]] = {}
        snap_post_likes: dict[int, int] = {}
        for uid, pid in prior_likes_rows:
            prior_by_user.setdefault(uid, set()).add(pid)
            snap_post_likes[pid] = snap_post_likes.get(pid, 0) + 1

        all_orig_likes = orig_conn.execute("SELECT user_id, post_id, created_at FROM user_like").fetchall()
        future_by_user: dict[int, set[int]] = {}
        total_post_cutoff_likes = 0
        for uid, pid, created_at in all_orig_likes:
            if _to_unix_ts(created_at) >= cutoff_ts:
                total_post_cutoff_likes += 1
                if pid in snap_post_ids:
                    future_by_user.setdefault(uid, set()).add(pid)

        eligible_users = sorted(
            uid for uid, liked in prior_by_user.items()
            if len(liked) >= 3 and len(future_by_user.get(uid, set())) >= 1
        )

        results = []
        for uid in eligible_users:
            rel = future_by_user[uid]
            prior_liked = prior_by_user[uid]
            grp = assign_user_group(len(prior_liked))
            for strat in SYSTEMS:
                if strat == "popularity":
                    top10 = score_popularity_for_user(
                        snap_posts_rows, snap_post_likes, uid, prior_liked, limit=10
                    )
                else:
                    top10 = call_feed_service(snap_db, uid, strat, cutoff_ts, limit=10)
                score = compute_ndcg_at_10(top10, rel, k=10)
                results.append({
                    "user_id": uid,
                    "strategy": strat,
                    "ndcg_at_10": round(score, 6),
                    "n_relevant": len(rel),
                    "user_group": grp,
                })

        snap_conn.close()
    orig_conn.close()

    if not results:
        raise RuntimeError("Nu s-au găsit utilizatori eligibili (>=3 like-uri înainte de T și >=1 like după T).")

    df = pd.DataFrame(results).sort_values(["user_id", "strategy"]).reset_index(drop=True)
    df.to_csv(out_dir / "eval_results.csv", index=False, lineterminator="\n")

    pivot = df.pivot(index=["user_id", "user_group"], columns="strategy", values="ndcg_at_10").reset_index()
    md_lines = [
        "# Offline Evaluation — Baseline Table\n",
        f"- **Cut-off (`T`):** `{cutoff_iso}` (`{cutoff_ts}`)",
        f"- **Seed:** `{seed}`",
        f"- **Evaluated users:** `{len(eligible_users)}`",
        f"- **Post-cutoff likes (total / on snapshot posts):** `{total_post_cutoff_likes}` / `{sum(len(v) for v in future_by_user.values())}`",
        f"- **Database fingerprint:** `{db_fingerprint(db_path)}`",
        f"- **Git commit:** `{git_commit()}`\n",
        "## Overall NDCG@10\n",
        "| Strategy | Mean NDCG@10 | 95% CI | Users |",
        "|---|---:|---|---:|",
    ]
    for strat in SYSTEMS:
        vals = pivot[strat].to_numpy()
        r = paired_bootstrap(vals, np.zeros_like(vals), seed=seed)
        md_lines.append(f"| `{strat}` | {r['diff']:.4f} | [{r['low']:.4f}, {r['high']:.4f}] | {len(vals)} |")

    md_lines += [
        "\n## Learned vs. Best Baseline (Overall & Slices)\n",
        "| Slice | n | Best Baseline | Diff | 95% CI | Verdict |",
        "|---|---:|---|---:|---|---|",
    ]
    best_all = pivot[BASELINES].mean().idxmax()
    r_all = paired_bootstrap(pivot["learned"], pivot[best_all], seed=seed)
    md_lines.append(
        f"| **overall** | {len(pivot)} | `{best_all}` | {r_all['diff']:+.4f} | [{r_all['low']:+.4f}, {r_all['high']:+.4f}] | **{verdict(r_all)}** |"
    )
    for grp in USER_GROUPS:
        part = pivot[pivot["user_group"] == grp]
        if len(part) == 0:
            continue
        best_g = part[BASELINES].mean().idxmax()
        rg = paired_bootstrap(part["learned"], part[best_g], seed=seed)
        md_lines.append(
            f"| {grp} | {len(part)} | `{best_g}` | {rg['diff']:+.4f} | [{rg['low']:+.4f}, {rg['high']:+.4f}] | **{verdict(rg)}** |"
        )

    md_text = "\n".join(md_lines) + "\n"
    (out_dir / "baseline_table.md").write_text(md_text, encoding="utf-8")

    imgs = build_charts(df, seed=seed)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>InstaKill — Offline Evaluation Dashboard</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #1e293b; }}
  pre {{ background: #f8fafc; padding: 1rem; border: 1px solid #e2e8f0; border-radius: 6px; overflow-x: auto; }}
  img {{ max-width: 100%; border: 1px solid #e2e8f0; border-radius: 6px; margin: 1rem 0; display: block; }}
</style>
</head>
<body>
  <h1>InstaKill — Offline Evaluation Dashboard</h1>
  <pre>{md_text}</pre>
  <h2>Charts</h2>
  {"".join(f'<img src="data:image/png;base64,{b64}" alt="Evaluation Chart">' for b64 in imgs)}
</body>
</html>
"""
    (out_dir / "dashboard.html").write_text(html, encoding="utf-8")
    print(f"Evaluation complete. Reports written to {out_dir}/")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Offline time-split evaluation for InstaKill.")
    parser.add_argument("--db", type=Path, default=Path("instakill.db"))
    parser.add_argument("--cutoff", type=str, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("reports"))
    args = parser.parse_args()
    evaluate(args.db, args.cutoff, args.seed, args.out)