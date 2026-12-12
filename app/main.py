import sqlite3
from typing import Optional
import numpy as np
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from app.db.database import (
    DB_PATH,
    check_user_exists,
    create_post,
    get_post_by_id,
    init_db,
    update_post_content,
)
from app.adapters.encoder import encoder
from app.adapters.llm_client import (
    ChatCompletionFn,
    LLMInvalidResponseError,
    LLMUnavailableError,
    call_chat_completions,
)
from app.services.search_service import semantic_search
from app.services.feed_service import build_feed
from app.services.funnyfy_service import generate_funny_rewrite
from app.services.moderation_service import (
    ClassifierSpamFilter,
    LLMSpamFilter,
    SpamFilter,
    get_active_spam_filter,
    run_both_moderation_filters,
)

app_state = {
    "posts": [],
    "corpus_embeddings": np.array([]),
}


def get_seeded_posts_from_db():
    """Fetches all existing posts directly from the SQLite database."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT id AS post_id, user_id AS user_id, content FROM post")
        return [dict(row) for row in cursor.fetchall()]


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    posts = get_seeded_posts_from_db()
    if posts:
        texts = [p["content"] for p in posts]
        app_state["corpus_embeddings"] = encoder.encode(texts)
        app_state["posts"] = posts

    yield
    app_state.clear()


app = FastAPI(title="InstaKill", lifespan=lifespan)


# --- Dependency providers (easily overridable in pytest) ---

def get_chat_fn() -> ChatCompletionFn:
    return call_chat_completions


def get_spam_filter(chat_fn: ChatCompletionFn = Depends(get_chat_fn)) -> SpamFilter:
    return get_active_spam_filter(chat_fn=chat_fn)


def get_classifier_filter() -> SpamFilter:
    return ClassifierSpamFilter()


def get_llm_filter(chat_fn: ChatCompletionFn = Depends(get_chat_fn)) -> SpamFilter:
    return LLMSpamFilter(chat_fn=chat_fn)


# --- Request schemas ---

class FunnyfyRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


class CreatePostRequest(BaseModel):
    user_id: int
    content: str = Field(..., min_length=1, max_length=2000)


class PatchPostRequest(BaseModel):
    content: Optional[str] = Field(default=None, min_length=1, max_length=2000)


class ModerationCheckRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


# --- Existing endpoints (Weeks 1-7) ---

@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/search")
def search_posts(q: str = Query(..., min_length=1), limit: int = Query(5, ge=1, le=20)):
    """Semantic search endpoint returning ordered top results."""
    if not app_state["posts"]:
        return {"query": q, "results": []}

    query_vector = encoder.encode([q])[0]
    results = semantic_search(
        query_vector=query_vector,
        posts=app_state["posts"],
        corpus_vectors=app_state["corpus_embeddings"],
        limit=limit,
    )

    return {
        "query": q,
        "results": results,
    }


@app.get("/feed")
def get_feed(
    user_id: int,
    limit: int = Query(20, ge=1, le=50),
    strategy: str = Query("for_you", pattern="^(for_you|chronological|learned)$"),
):
    """Generates the feed for a specific user."""
    feed_response = build_feed(user_id, limit, strategy)

    if feed_response is None:
        raise HTTPException(status_code=404, detail="User not found")

    return feed_response


# --- New endpoints (Week 9) ---

@app.post("/funnyfy")
def funnyfy_post(
    payload: FunnyfyRequest,
    chat_fn: ChatCompletionFn = Depends(get_chat_fn),
):
    """Returns a funnier rewrite suggestion via LLM tool calling; persists nothing."""
    try:
        return generate_funny_rewrite(payload.text, chat_fn=chat_fn)
    except LLMUnavailableError:
        raise HTTPException(status_code=503, detail="LLM server is unreachable or timed out")
    except LLMInvalidResponseError:
        raise HTTPException(status_code=502, detail="LLM failed to return a valid tool call")


@app.post("/posts", status_code=201)
def create_new_post_endpoint(
    payload: CreatePostRequest,
    spam_filter: SpamFilter = Depends(get_spam_filter),
):
    """Creates a post and flags spam_status (ok, spam, or unchecked). Never rejects spam."""
    if not check_user_exists(payload.user_id):
        raise HTTPException(status_code=404, detail="User not found")

    verdict = spam_filter.check(payload.content)
    return create_post(
        user_id=payload.user_id,
        content=payload.content,
        spam_status=verdict.status,
    )


@app.patch("/posts/{post_id}")
def patch_post_endpoint(
    post_id: int,
    payload: PatchPostRequest,
    spam_filter: SpamFilter = Depends(get_spam_filter),
):
    """Updates post content and re-evaluates spam_status."""
    existing = get_post_by_id(post_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Post not found")

    if payload.content is None:
        return existing

    verdict = spam_filter.check(payload.content)
    updated = update_post_content(
        post_id=post_id,
        content=payload.content,
        spam_status=verdict.status,
    )
    return updated


@app.post("/moderation/check")
def moderation_check_endpoint(
    payload: ModerationCheckRequest,
    classifier_filter: SpamFilter = Depends(get_classifier_filter),
    llm_filter: SpamFilter = Depends(get_llm_filter),
):
    """Runs both spam filters on text without saving anything."""
    return run_both_moderation_filters(
        text=payload.text,
        classifier_filter=classifier_filter,
        llm_filter=llm_filter,
    )