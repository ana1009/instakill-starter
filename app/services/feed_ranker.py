import heapq
import numpy as np
from pathlib import Path
from typing import List, Dict, Any

# ==========================================
# ML Model Initialization
# ==========================================
MODEL_PATH = Path("like_model.npz")
if MODEL_PATH.exists():
    SAVED_MODEL = dict(np.load(MODEL_PATH))
else:
    SAVED_MODEL = None
    print("WARNING: like_model.npz not found. 'learned' strategy will fallback or fail.")


def predict(saved: dict, features: np.ndarray) -> np.ndarray:
    """Raw signals (n, 6) in the order saved['features'] -> P(like) for each row."""
    x = (features - saved["mu"]) / saved["sd"]
    hidden = np.tanh(x @ saved["W1"] + saved["b1"])
    # Folosim o funcție sigmoid inline pentru stabilitate numerică
    return 1.0 / (1.0 + np.exp(-np.clip((hidden @ saved["W2"] + saved["b2"])[:, 0], -60, 60)))


# ==========================================
# Ranking Strategies
# ==========================================

def rank_feed_learned(candidates: List[Dict[str, Any]], signals: Dict[str, Any], now: int, limit: int) -> List[
    Dict[str, Any]]:
    """Ranking function using the trained neural network."""
    if not candidates:
        return []

    # Dacă modelul nu e încărcat (lipsește fișierul), facem fallback la algoritmii de bază
    if not SAVED_MODEL:
        return rank_chronological(candidates, limit)

    n_candidates = len(candidates)
    features = np.zeros((n_candidates, 6))

    # Extragem semnalele din dicționar
    followed_authors = signals.get("followed_authors", set())
    post_likes = signals.get("post_likes", {})
    user_likes_count = signals.get("user_likes_count", 0)
    max_global_likes = signals.get("max_global_likes", max(post_likes.values()) if post_likes else 1)
    max_global_likes = max(1, max_global_likes)  # Evităm împărțirea la zero

    DAY_SECONDS = 86400.0
    HALF_LIFE_DAYS = 3 * 365
    ACTIVITY_CAP = 500
    AGE_CAP_DAYS = 25 * 365

    # 1. Construim matricea de features (N, 6)
    for i, post in enumerate(candidates):
        age_seconds = max(0, now - post["created_at"])
        age_days = age_seconds / DAY_SECONDS
        likes_count = post_likes.get(post["post_id"], 0)

        # Calculăm cele 6 semnale exact ca în Jupyter Notebook
        freshness = 0.5 ** (age_days / HALF_LIFE_DAYS)
        affinity = 1.0 if post["user_id"] in followed_authors else 0.0
        popularity = likes_count / max_global_likes
        activity = min(1.0, np.log1p(user_likes_count) / np.log1p(ACTIVITY_CAP))
        lifetime = np.log1p(likes_count) / np.log1p(max_global_likes)
        age = min(1.0, age_days / AGE_CAP_DAYS)

        features[i] = [freshness, affinity, popularity, activity, lifetime, age]

    # 2. Rulăm forward pass-ul (vectorizat) pentru toți candidații
    scores = predict(SAVED_MODEL, features)

    # 3. Folosim min-heap pentru top K (O(N log K))
    scored = []
    for i, post in enumerate(candidates):
        # Tuple-ul conține: (scor, id_postare, postare)
        scored.append((float(scores[i]), post["post_id"], post))

    # Sortăm descrescător după scor; în caz de egalitate, descrescător după post_id (id-uri mai noi)
    best = heapq.nsmallest(limit, scored, key=lambda x: (-x[0], x[1]))

    # 4. Formatăm rezultatul final
    results = []
    for score, _, post in best:
        result_post = post.copy()
        result_post["score"] = float(score)
        results.append(result_post)

    return results


def rank_feed(candidates: List[Dict[str, Any]], signals: Dict[str, Any], now: int, weights: Dict[str, float],
              limit: int) -> List[Dict[str, Any]]:
    """Pure ranking function using a heap-based top-k algorithm."""
    scored = []
    followed_authors = signals.get("followed_authors", set())
    post_likes = signals.get("post_likes", {})
    max_likes = max(post_likes.values()) if post_likes else 1

    for post in candidates:
        age_seconds = max(0, now - post["created_at"])
        freshness_score = 1.0 / (1.0 + (age_seconds / 3600.0))
        affinity_score = 1.0 if post["user_id"] in followed_authors else 0.0
        popularity_score = post_likes.get(post["post_id"], 0) / max_likes

        score = (weights.get("freshness", 1.0) * freshness_score +
                 weights.get("affinity", 1.0) * affinity_score +
                 weights.get("popularity", 1.0) * popularity_score)

        scored.append((score, post["post_id"], post))

    best = heapq.nsmallest(limit, scored, key=lambda x: (-x[0], x[1]))

    results = []
    for score, _, post in best:
        result_post = post.copy()
        result_post["score"] = float(score)
        results.append(result_post)
    return results


def rank_chronological(candidates: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Sorts candidates strictly by created_at descending."""
    best = heapq.nsmallest(limit, [(post["created_at"], post["post_id"], post) for post in candidates],
                           key=lambda x: (-x[0], x[1]))
    return [post.copy() for _, _, post in best]