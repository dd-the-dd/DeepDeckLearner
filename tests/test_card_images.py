from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from deepdeck_learner import card_images, scryfall
from deepdeck_learner.card_images import CardImageCache, CardImageError


@pytest.fixture(autouse=True)
def no_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scryfall, "MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)


def image_response(
    url: str, content: bytes = b"jpeg", status: int = 200, headers: dict[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(
        status,
        request=httpx.Request("GET", url),
        headers={"content-type": "image/jpeg", **(headers or {})},
        content=content,
    )


def test_fetch_uses_scryfall_etiquette_and_later_hits_disk_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def get(url: str, *, headers: dict[str, str], **kwargs: Any) -> httpx.Response:
        calls.append((url, headers))
        return image_response(url, b"art")

    monkeypatch.setattr(httpx, "get", get)
    directory = tmp_path / "images"
    assert CardImageCache(directory).get("normal/front/a/b/x.jpg") == (b"art", "image/jpeg")
    assert calls[0][0] == "https://cards.scryfall.io/normal/front/a/b/x.jpg"
    assert calls[0][1]["User-Agent"].startswith("DeepDeckLearner/")
    assert calls[0][1]["Accept"] == "image/*"
    assert (directory / "normal" / "front" / "a" / "b" / "x.jpg").read_bytes() == b"art"
    assert not list(directory.rglob("*.tmp"))

    def offline(*args: Any, **kwargs: Any) -> httpx.Response:
        raise AssertionError("no network on a disk hit")

    monkeypatch.setattr(httpx, "get", offline)
    fresh = CardImageCache(directory, memory_budget=0)  # A restarted Learner.
    assert fresh.get("normal/front/a/b/x.jpg") == (b"art", "image/jpeg")


def test_concurrent_requests_for_one_image_share_a_single_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    calls = []

    def get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        release.wait(5)
        return image_response(url, b"one")

    monkeypatch.setattr(httpx, "get", get)
    cache = CardImageCache(tmp_path)
    results: list[tuple[bytes, str]] = []
    threads = [
        threading.Thread(target=lambda: results.append(cache.get("png/front/c.jpg")))
        for _ in range(6)
    ]
    for thread in threads:
        thread.start()
    while not calls:
        threading.Event().wait(0.01)
    threading.Event().wait(0.05)
    release.set()
    for thread in threads:
        thread.join(5)
    assert len(calls) == 1
    assert results == [(b"one", "image/jpeg")] * 6


def test_429_honours_retry_after_then_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    responses = iter([429, 200])

    def get(url: str, **kwargs: Any) -> httpx.Response:
        status = next(responses)
        return image_response(
            url, status=status, headers={"Retry-After": "3"} if status == 429 else {}
        )

    monkeypatch.setattr(httpx, "get", get)
    assert CardImageCache(tmp_path).get("a.jpg")[0] == b"jpeg"
    assert sleeps == [3.0]


def test_non_image_upstream_is_refused_and_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200, request=httpx.Request("GET", url), headers={"content-type": "text/html"}
        ),
    )
    with pytest.raises(CardImageError):
        CardImageCache(tmp_path).get("a.jpg")
    assert not list(tmp_path.rglob("*.jpg"))


def test_disk_cache_evicts_least_recently_used_files_by_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: image_response(url, b"x" * 40))
    cache = CardImageCache(tmp_path, disk_budget=100, memory_budget=0)
    cache.get("old.jpg")
    cache.get("used.jpg")
    os.utime(tmp_path / "old.jpg", (1, 1))
    os.utime(tmp_path / "used.jpg", (2, 2))
    cache.get("used.jpg")  # A disk hit refreshes recency.
    cache.get("new.jpg")  # 120 bytes > 100: evict down to 90.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["new.jpg", "used.jpg"]


@pytest.mark.parametrize(
    "bad", ["", "../a.jpg", "a/../b.jpg", "a.jpg?x=1", "a b.jpg", "noext", "a\\b.jpg", "c:/a.jpg"]
)
def test_path_validation_is_unchanged(tmp_path: Path, bad: str) -> None:
    with pytest.raises(CardImageError):
        CardImageCache(tmp_path).get(bad)


def test_leading_slash_stays_inside_the_cache_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: image_response(url))
    directory = tmp_path / "images"
    CardImageCache(directory).get("/front/a.jpg")
    assert (directory / "front" / "a.jpg").is_file()


def test_card_image_paths_cover_main_sideboard_and_faces_only_on_scryfall() -> None:
    decks = [
        {
            "cards": [
                {"imageUri": "https://cards.scryfall.io/normal/front/a.jpg?123"},
                {"imageBackUri": "https://cards.scryfall.io/normal/back/a.jpg"},
                {"imageUri": "https://evil.example/x.jpg"},
            ],
            "sideboard": [{"imageUri": "https://cards.scryfall.io/normal/front/s.jpg"}],
        },
        {"cards": [{"imageUri": "https://cards.scryfall.io/normal/front/a.jpg?456"}]},
    ]
    assert sorted(card_images.card_image_paths(decks)) == [
        "normal/back/a.jpg",
        "normal/front/a.jpg",
        "normal/front/s.jpg",
    ]


def test_prefetch_never_raises_and_warms_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def get(url: str, **kwargs: Any) -> httpx.Response:
        if "broken" in url:
            raise RuntimeError("unexpected failure")
        return image_response(url)

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(card_images, "_caches", {})
    decks = [
        {"cards": [{"imageUri": "https://cards.scryfall.io/f/ok.jpg"}]},
        {"sideboard": [{"imageUri": "https://cards.scryfall.io/f/broken.jpg"}]},
    ]
    thread = card_images.prefetch_in_background(tmp_path, decks)
    assert thread is not None
    thread.join(5)
    assert (tmp_path / ".deepdeck" / "cache" / "images" / "f" / "ok.jpg").is_file()
    assert card_images.prefetch_in_background(tmp_path, decks) is None  # Already tried.
    assert card_images.prefetch_in_background(tmp_path, object()) is None
    monkeypatch.setattr(card_images, "image_cache", lambda root: 1 / 0)
    assert card_images.prefetch_in_background(tmp_path, decks) is None


def test_prefetch_warms_a_cold_deck_in_parallel_within_the_upstream_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = 0
    peak = 0
    lock = threading.Lock()
    paced: list[bool] = []

    def get_paced(url: str, *, cdn: bool = False, **kwargs: Any) -> httpx.Response:
        nonlocal active, peak
        paced.append(cdn)
        with lock:
            active += 1
            peak = max(peak, active)
        threading.Event().wait(0.05)  # Scryfall's round trip.
        with lock:
            active -= 1
        return image_response(url)

    monkeypatch.setattr(scryfall, "get_paced", get_paced)
    cache = CardImageCache(tmp_path)
    paths = [f"normal/front/a/card{index}.jpg" for index in range(20)]
    started = time.perf_counter()
    assert cache.prefetch(paths) == 20
    elapsed = time.perf_counter() - started
    assert all((tmp_path / path).is_file() for path in paths)
    # One after the other would take 20 round trips; in parallel, a handful.
    assert 1 < peak <= card_images.UPSTREAM_CONCURRENCY
    assert elapsed < 20 * 0.05 / 2
    # Image files are spaced by the CDN pacer, never queued behind card-data calls.
    assert paced == [True] * 20
    assert cache.prefetch(paths) == 0  # Tried once per process.


def test_cdn_pacing_is_separate_from_the_api_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scryfall, "MIN_INTERVAL_SECONDS", 0.1)
    monkeypatch.setattr(scryfall, "CDN_MIN_INTERVAL_SECONDS", 0.02)
    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", slept.append)
    monkeypatch.setattr(time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(scryfall, "_last_request_at", 1000.0)
    monkeypatch.setattr(scryfall, "_cdn_last_request_at", 1000.0)
    scryfall._wait_for_cdn_turn()
    scryfall._wait_for_turn()
    assert slept == [pytest.approx(0.02), pytest.approx(0.1)]
