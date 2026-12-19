"""Polite access to Scryfall's ``/cards/collection`` endpoint.

Scryfall asks clients to wait 50-100 ms between requests and answers bursts
with ``429 Too Many Requests``. Every Learner call goes through here so calls
are spaced out and a 429 is retried after the delay Scryfall asks for.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx

COLLECTION_URL = "https://api.scryfall.com/cards/collection"
MIN_INTERVAL_SECONDS = 0.1
CDN_MIN_INTERVAL_SECONDS = 0.02
"""Image files on ``cards.scryfall.io`` are a CDN, not the API: they get their own, lighter
spacing, so a table's images never wait behind (or delay) card-data lookups."""
MAX_ATTEMPTS = 4
MAX_RETRY_DELAY_SECONDS = 30.0

_lock = threading.Lock()
_last_request_at = 0.0
_cdn_lock = threading.Lock()
_cdn_last_request_at = 0.0


def _wait_for_turn() -> None:
    global _last_request_at
    with _lock:
        delay = _last_request_at + MIN_INTERVAL_SECONDS - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _last_request_at = time.monotonic()


def _wait_for_cdn_turn() -> None:
    global _cdn_last_request_at
    with _cdn_lock:
        delay = _cdn_last_request_at + min(CDN_MIN_INTERVAL_SECONDS, MIN_INTERVAL_SECONDS) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _cdn_last_request_at = time.monotonic()


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("Retry-After", "")
    try:
        delay = float(header)
    except ValueError:
        delay = float(2**attempt)
    return min(max(delay, MIN_INTERVAL_SECONDS), MAX_RETRY_DELAY_SECONDS)


def get_paced(
    url: str, *, headers: dict[str, str], timeout: float, cdn: bool = False
) -> httpx.Response:
    """GET one Scryfall resource with the shared pacing and 429 ``Retry-After`` handling.

    ``cdn``: an image file, spaced by the CDN pacer instead of the API one.
    """
    for attempt in range(MAX_ATTEMPTS):
        if cdn:
            _wait_for_cdn_turn()
        else:
            _wait_for_turn()
        response = httpx.get(url, headers=headers, follow_redirects=True, timeout=timeout)
        if response.status_code == 429 and attempt + 1 < MAX_ATTEMPTS:
            time.sleep(_retry_delay(response, attempt))
            continue
        response.raise_for_status()
        return response
    raise AssertionError("unreachable")  # pragma: no cover


def post_collection(
    identifiers: list[dict[str, str]], *, user_agent: str, timeout: float
) -> dict[str, Any]:
    """POST one batch (at most 75 identifiers); raise ``httpx.HTTPError`` on failure."""
    for attempt in range(MAX_ATTEMPTS):
        _wait_for_turn()
        response = httpx.post(
            COLLECTION_URL,
            json={"identifiers": identifiers},
            headers={"Accept": "application/json;q=0.9,*/*;q=0.8", "User-Agent": user_agent},
            timeout=timeout,
        )
        if response.status_code == 429 and attempt + 1 < MAX_ATTEMPTS:
            time.sleep(_retry_delay(response, attempt))
            continue
        response.raise_for_status()
        body = response.json()
        return body if isinstance(body, dict) else {}
    raise AssertionError("unreachable")  # pragma: no cover
