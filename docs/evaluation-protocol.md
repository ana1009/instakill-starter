# Offline Evaluation Protocol

## Question
On our own seeded database, which feed strategy (`chronological`, `popularity`, `for_you`, `learned`) places the posts a user will like next into their top 10, by how much, for which user groups, and with what statistical certainty?

## Cut-off and Snapshot
We perform a temporal split at cut-off time `T` (default: the timestamp at which 80% of all likes in the database occurred). The evaluation script copies the SQLite database into a temporary directory and deletes all likes, posts, and follows with `created_at >= T` so that no future information leaks into the snapshot.

## Users
We evaluate every user who has at least 3 likes strictly before `T` (ensuring minimal historical context) and at least 1 like at or after `T` on a post that already existed in the snapshot before `T`.

## Candidates
For each eligible user and strategy, the script invokes the exact same `build_feed` service function used by `GET /feed` against the snapshot database with `now = T`, scoring all candidate posts in the snapshot (excluding the user's own posts and posts already liked before `T`). The `popularity` baseline is implemented exclusively inside `scripts/evaluate.py` and is not exposed in the API.

## Relevance
A snapshot post is considered relevant for an evaluated user if that user liked it at or after the cut-off time `T`.

## Metric
We compute multi-relevant **NDCG@10** per user: `DCG@10 = sum(rel_i / log2(i + 2))` over positions `i = 0..9` (`rel_i = 1` if relevant, else `0`), divided by the ideal DCG of placing all relevant posts first. **Note:** These numbers are not directly comparable to the Lab 07 scores, where each moment ranked 1 liked item among 99 random candidates; here each strategy ranks the entire snapshot catalog and all future likes count.

## Intervals
We compute 95% **paired bootstrap confidence intervals** (2,000 resamples over evaluated users with fixed seed `42`) for each strategy's mean NDCG@10 and for `learned` minus the best baseline. A strategy `wins` if the lower bound exceeds `0`, `loses` if the upper bound is below `0`, and is `unclear` if the interval contains `0`.

## Slices
Evaluated users are segmented into four activity groups based on their pre-cutoff like count: `new (<10 likes)`, `casual (10-49)`, `regular (50-199)`, and `power (200+)`.

## Known Limitations
1. **The model may have seen the future:** `like_model.npz` was trained in Week 5 on MovieLens ratings up to the lab's validation cut-off (~90% of the dataset, early 2017). Because our seeded database is built from the same MovieLens dataset and cut at `2016-02-04` (80% of likes), roughly half of the `9,417` post-cutoff evaluation likes on snapshot posts (out of `9,716` total post-cutoff likes) fall inside the lab's `train`/`val` window, which can partially inflate `learned`'s offline NDCG@10 (`0.1211`).
2. **The population is not InstaKill's:** MovieLens consists mostly of older movies rated years after release, whereas a real social feed is dominated by posts from the last few days. In our slices, `learned` wins on `casual (10-49)` users (`+0.0392` over `for_you`), is `unclear` overall (`+0.0155` vs `popularity`), and actually `loses` on `power (200+)` users (`-0.1280` vs `chronological`), suggesting that on a real social feed dominated by fresh posts with near-zero lifetime likes, freshness-aware strategies (`for_you` or `chronological`) would perform much stronger.