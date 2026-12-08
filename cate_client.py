"""Client for the EHRI-CATE subject indexing API (GET /models, POST /suggest)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import streamlit as st
import yaml

CONFIG_PATH = "config.yaml"
DEFAULT_API_URL = "http://127.0.0.1:8000"
DEFAULT_MAX_WORKERS = 4
# Reasoning models on the LLM4SSH proxy can take minutes on the 550-term menu.
SUGGEST_TIMEOUT = 300
MODELS_TIMEOUT = 30


def load_config() -> dict:
    """Loads configuration from config.yaml if it exists."""
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    return {}


config = load_config()
API_URL = (config.get("cate_api_url") or DEFAULT_API_URL).rstrip("/")
MAX_WORKERS = int(config.get("max_workers") or DEFAULT_MAX_WORKERS)
_AUTH = (
    (config["cate_username"], config.get("cate_password") or "")
    if config.get("cate_username")
    else None
)


class CateAPIError(Exception):
    """A failed CATE call; `status` is None for network errors."""

    def __init__(self, status: int | None, detail: str):
        super().__init__(f"{status}: {detail}" if status else detail)
        self.status = status
        self.detail = detail


def _request(method: str, path: str, timeout: float, **kwargs) -> dict:
    try:
        resp = requests.request(method, f"{API_URL}{path}", auth=_AUTH, timeout=timeout, **kwargs)
    except requests.RequestException as e:
        raise CateAPIError(None, f"Could not reach EHRI-CATE at {API_URL}: {e}") from e
    if not resp.ok:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text or resp.reason
        raise CateAPIError(resp.status_code, str(detail))
    return resp.json()


@st.cache_data(ttl=600, show_spinner=False)
def get_models() -> tuple[list[str], str | None]:
    """Model ids the CATE proxy serves, and the server's default (if flagged)."""
    models = _request("GET", "/models", MODELS_TIMEOUT)["models"]
    ids = [m["id"] for m in models]
    default = next((m["id"] for m in models if m.get("default")), None)
    return ids, default


def suggest(text: str, model: str, top_k: int, candidates: str, thinking: bool) -> list[dict]:
    """Ranked EHRI Terms suggestions `{rank, uri, label, score}` for one text."""
    body = {
        "text": text,
        "model": model,
        "top_k": top_k,
        "candidates": candidates,
        "thinking": thinking,
    }
    return _request("POST", "/suggest", SUGGEST_TIMEOUT, json=body)["suggestions"]


def term_id(uri: str) -> str:
    """Trailing id of an EHRI Terms URI, so LOD and data.ehri URIs can be compared."""
    return uri.rstrip("/").rsplit("/", 1)[-1]


def suggest_records(
    records: list[dict],
    *,
    model: str,
    top_k: int,
    candidates: str,
    thinking: bool,
    cache: dict | None = None,
) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Calls /suggest for every record in parallel.

    Returns `(suggestions, errors)`, both keyed by record URI. Successful
    responses are stored in `cache` (keyed by text and options) so a rerun of
    the same query does not pay for the LLM again; failures are not cached.
    """
    cache = {} if cache is None else cache
    opts = (model, top_k, candidates, thinking)
    results: dict[str, list[dict]] = {}
    errors: dict[str, str] = {}

    todo = []
    for record in records:
        key = (record["input"], *opts)
        if key in cache:
            results[record["uri"]] = cache[key]
        else:
            todo.append(record)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(suggest, r["input"], *opts): r for r in todo}
        for future in as_completed(futures):
            record = futures[future]
            try:
                suggestions = future.result()
            except CateAPIError as e:
                errors[record["uri"]] = str(e)
                continue
            cache[(record["input"], *opts)] = suggestions
            results[record["uri"]] = suggestions

    return results, errors
