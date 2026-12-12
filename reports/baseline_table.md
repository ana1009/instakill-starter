# Offline Evaluation — Baseline Table

- **Cut-off (`T`):** `2016-02-04T21:34:53Z` (`1454621693`)
- **Seed:** `42`
- **Evaluated users:** `26`
- **Post-cutoff likes (total / on snapshot posts):** `9716` / `9417`
- **Database fingerprint:** `c1a9fc9e5ddcdc6c`
- **Git commit:** `78612f2`

## Overall NDCG@10

| Strategy | Mean NDCG@10 | 95% CI | Users |
|---|---:|---|---:|
| `chronological` | 0.0606 | [0.0224, 0.1117] | 26 |
| `popularity` | 0.1056 | [0.0326, 0.1959] | 26 |
| `for_you` | 0.0970 | [0.0252, 0.1870] | 26 |
| `learned` | 0.1211 | [0.0451, 0.2180] | 26 |

## Learned vs. Best Baseline (Overall & Slices)

| Slice | n | Best Baseline | Diff | 95% CI | Verdict |
|---|---:|---|---:|---|---|
| **overall** | 26 | `popularity` | +0.0155 | [-0.0052, +0.0369] | **unclear** |
| new (<10 likes) | 2 | `popularity` | +0.0086 | [-0.1260, +0.1433] | **unclear** |
| casual (10-49) | 10 | `for_you` | +0.0392 | [+0.0032, +0.0807] | **wins** |
| regular (50-199) | 7 | `popularity` | +0.0000 | [+0.0000, +0.0000] | **unclear** |
| power (200+) | 7 | `chronological` | -0.1280 | [-0.2407, -0.0459] | **loses** |
