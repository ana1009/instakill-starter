"""OpenAI-compatible local LLM client configured via environment variables."""
import os
from typing import Any, Callable
import requests


class LLMUnavailableError(Exception):
    """Raised when the local LLM server cannot be reached or times out."""


class LLMInvalidResponseError(Exception):
    """Raised when the LLM returns malformed JSON or an unexpected payload."""


def get_llm_url() -> str:
    return os.environ.get("LLM_URL", "http://localhost:1234/v1/chat/completions")


def get_llm_model() -> str:
    return os.environ.get("LLM_MODEL", "google/gemma-4-e2b")


def get_llm_timeout() -> float:
    raw = os.environ.get("LLM_TIMEOUT_SECONDS", "30")
    try:
        return float(raw)
    except ValueError:
        return 30.0


def get_spam_filter_mode() -> str:
    mode = os.environ.get("SPAM_FILTER", "classifier").strip().lower()
    return mode if mode in {"classifier", "llm", "off"} else "classifier"


ChatCompletionFn = Callable[[dict[str, Any]], dict[str, Any]]


def call_chat_completions(payload: dict[str, Any]) -> dict[str, Any]:
    """Sends a chat completion request to the configured local LLM endpoint."""
    url = get_llm_url()
    timeout = get_llm_timeout()
    request_payload = {"model": get_llm_model(), **payload}

    try:
        response = requests.post(url, json=request_payload, timeout=timeout)
    except (requests.Timeout, TimeoutError) as exc:
        raise LLMUnavailableError("LLM request timed out") from exc
    except (requests.RequestException, OSError) as exc:
        raise LLMUnavailableError("LLM server is unreachable") from exc

    if response.status_code >= 500:
        raise LLMUnavailableError(f"LLM server error ({response.status_code})")
    if response.status_code >= 400:
        raise LLMInvalidResponseError(f"LLM rejected request ({response.status_code})")

    try:
        return response.json()
    except ValueError as exc:
        raise LLMInvalidResponseError("LLM response is not valid JSON") from exc