# Content Moderation & Spam Filtering

## Default Filter Choice

InstaKill defaults to **`classifier`** (`mshenoda/roberta-spam`), selected over the local LLM filter (`gemma4:e2b-it-qat`) based on the Week 9 benchmark across 76 social posts:

| Metric | `classifier` (`mshenoda/roberta-spam`) | `llm` (`gemma4:e2b-it-qat`) |
|---|---:|---:|
| **Precision** | **1.00** | 0.93 |
| **Recall** | **0.83** | 0.72 |
| **F1 Score** | **0.91** | 0.81 |
| **Unknown verdicts** | 0 | 0 |
| **Median latency / post** | **113 ms** | 582 ms |
| **Model size / footprint** | **125 M parameters** (~500 MB) | ~2B-class quantized weights + LLM server |

**Why `classifier` is the default:**
1. **Higher accuracy on both precision and recall:** It caught 83% of spam with zero false positives (`F1 = 0.91` vs. `0.81`), avoiding accidental flagging of legitimate posts (`tricky_ham`).
2. **~5× lower latency:** At `113 ms` median per post on CPU, it runs synchronously during `POST /posts` and `PATCH /posts/{id}` without noticeable delay or requiring a separate local LLM server process.
3. **Immune to prompt injection:** As a binary sequence classifier without instruction-following capabilities, adversarial prompts embedded in post text cannot hijack its control flow.

The `llm` filter remains available via `SPAM_FILTER=llm` and runs side-by-side in `POST /moderation/check` when human-readable `category` and `reason` explanations are needed.

## Failure Handling (Fail-Open Design)

- Posts are **flagged, never rejected**.
- Both implementations sit behind a single `SpamFilter.check(text)` interface that catches all runtime exceptions (unreachable LLM server, request timeout, missing HuggingFace model files, or invalid JSON schema after one retry).
- When the active filter fails or `SPAM_FILTER=off`, the post is still created or updated with `spam_status = "unchecked"`, and `GET /feed` and `GET /search` continue operating normally.
- In `POST /moderation/check`, each filter executes independently: if one fails, its `verdict` is returned as `null` while the other still responds.

## Known Attack Weakness

**Conversational `soft_spam` & domain shift:** Because `mshenoda/roberta-spam` was fine-tuned primarily on SMS, Telegram, and email spam datasets, it misses subtle, polite self-promotion that lacks classic scam/promo keywords (e.g., *"My friend and I started a little page about plants, it would mean a lot if you checked the link in our profile"* — failed by both filters in the lab) as well as deliberate character obfuscation (e.g., leetspeak URLs or spaced-out keywords).