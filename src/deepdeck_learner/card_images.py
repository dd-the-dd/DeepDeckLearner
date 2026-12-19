"""Card art for the Pixi board: memory, then disk, then one paced upstream fetch.

Scryfall asks clients to cache images rather than re-fetch them. Images are
kept under ``<root>/.deepdeck/cache/images/`` keyed by their validated
``cards.scryfall.io`` path; the folder is bounded and the least recently used
files (by mtime) are evicted first. Concurrent requests for one image share a
single fetch and at most ``UPSTREAM_CONCURRENCY`` fetches run at once. A table's
prefetch uses that same bound, so a cold deck warms in parallel rather than one
image after the other, and its requests are spaced by Scryfall's CDN pacer.

The DeepDeck site serves card data (``/cards/cheapest-printings``) but no image
endpoint, and its ``imageUri`` values point at ``cards.scryfall.io`` too, so
Scryfall stays the only upstream for the bytes.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import scryfall

LOGGER = logging.getLogger(__name__)

SCRYFALL_IMAGE_ORIGIN = "https://cards.scryfall.io/"
SCRYFALL_BACK_ORIGIN = "https://backs.scryfall.io/"
"""Card backs. The usual Magic back as a 488x680 JPEG (about 80 KB), where the
``cards.scryfall.io/back.png`` the table used before weighs 1.1 MB."""
MAGIC_CARD_BACK_PATH = "normal/0/a/0aeebaf5-8c7d-4636-9e82-8c27447861f7.jpg"
SCRYFALL_SYMBOL_ORIGIN = "https://svgs.scryfall.io/"
"""Mana symbols (`card-symbols/R.svg`), cached like card images in their own folder."""
IMAGE_HEADERS = {"Accept": "image/*", "User-Agent": "DeepDeckLearner/0.2"}
DEFAULT_DISK_BUDGET = 2 * 1024 * 1024 * 1024
DEFAULT_MEMORY_BUDGET = 32 * 1024 * 1024
MEMORY_MAX_ENTRIES = 128
MAX_IMAGE_BYTES = 20 * 1024 * 1024
UPSTREAM_CONCURRENCY = 6
PREFETCH_LIMIT = 400
EVICT_TARGET_RATIO = 0.9

_PATH_PATTERN = re.compile(r"[A-Za-z0-9/_-]+\.[A-Za-z0-9]+")


class CardImageError(RuntimeError):
    pass


def validate_image_path(image_path: str) -> str:
    if not image_path or ".." in image_path or not _PATH_PATTERN.fullmatch(image_path):
        raise CardImageError("Invalid Scryfall image path.")
    return image_path


def etag(content: bytes) -> str:
    return '"' + hashlib.blake2b(content, digest_size=8).hexdigest() + '"'


_MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "svg": "image/svg+xml",
}


def _media_type(image_path: str) -> str | None:
    # Fixed table: Windows registry overrides make ``mimetypes`` unreliable.
    return _MEDIA_TYPES.get(image_path.rsplit(".", 1)[-1].casefold())


class CardImageCache:
    def __init__(
        self,
        directory: Path | None,
        *,
        disk_budget: int = DEFAULT_DISK_BUDGET,
        memory_budget: int = DEFAULT_MEMORY_BUDGET,
        origin: str = SCRYFALL_IMAGE_ORIGIN,
    ) -> None:
        self.directory = directory
        self.origin = origin
        self.disk_budget = disk_budget
        self.memory_budget = memory_budget
        self._memory: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._memory_bytes = 0
        self._memory_lock = threading.Lock()
        self._inflight: dict[str, Future[tuple[bytes, str]]] = {}
        self._inflight_lock = threading.Lock()
        self._upstream = threading.BoundedSemaphore(UPSTREAM_CONCURRENCY)
        self._disk_lock = threading.Lock()
        self._disk_bytes: int | None = None
        self._warmed: set[str] = set()
        self._resolve_lock = threading.Lock()
        self._resolved: Path | None = None

    # -- public -------------------------------------------------------------

    def get(self, image_path: str) -> tuple[bytes, str]:
        image_path = validate_image_path(image_path)
        cached = self._memory_get(image_path) or self._disk_get(image_path)
        if cached is not None:
            return cached
        with self._inflight_lock:
            future = self._inflight.get(image_path)
            leader = future is None
            if future is None:
                future = Future()
                self._inflight[image_path] = future
        if not leader:
            return future.result(timeout=120)
        try:
            # A previous leader may have stored it between our check and now.
            result = self._disk_get(image_path) or self._fetch(image_path)
            future.set_result(result)
            return result
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._inflight_lock:
                self._inflight.pop(image_path, None)

    def prefetch(self, image_paths: Iterable[str]) -> int:
        """Warm the disk cache, ``UPSTREAM_CONCURRENCY`` images at a time; never raises."""
        pending = []
        for image_path in image_paths:
            if image_path in self._warmed:
                continue
            # Tried once per process: a failure is left to the on-demand path.
            self._warmed.add(image_path)
            pending.append(image_path)
        if not pending:
            return 0
        workers = min(UPSTREAM_CONCURRENCY, len(pending))
        with ThreadPoolExecutor(workers, thread_name_prefix="card-image-prefetch") as pool:
            return sum(pool.map(self._prefetch_one, pending))

    def _prefetch_one(self, image_path: str) -> bool:
        try:
            if self._disk_file(image_path).is_file():
                return False
            self.get(image_path)
            return True
        except Exception as error:  # noqa: BLE001 - a warm-up must never fail a match.
            LOGGER.debug("Card image prefetch skipped %s: %s", image_path, error)
            return False

    # -- memory -------------------------------------------------------------

    def _memory_get(self, image_path: str) -> tuple[bytes, str] | None:
        if self.memory_budget <= 0:
            return None
        with self._memory_lock:
            cached = self._memory.get(image_path)
            if cached is not None:
                self._memory.move_to_end(image_path)
            return cached

    def _memory_put(self, image_path: str, result: tuple[bytes, str]) -> None:
        size = len(result[0])
        if size > self.memory_budget:
            return
        with self._memory_lock:
            previous = self._memory.pop(image_path, None)
            if previous is not None:
                self._memory_bytes -= len(previous[0])
            while self._memory and (
                self._memory_bytes + size > self.memory_budget
                or len(self._memory) >= MEMORY_MAX_ENTRIES
            ):
                _, oldest = self._memory.popitem(last=False)
                self._memory_bytes -= len(oldest[0])
            self._memory[image_path] = result
            self._memory_bytes += size

    # -- disk ---------------------------------------------------------------

    def _disk_file(self, image_path: str) -> Path:
        if self.directory is None:
            raise CardImageError("No disk cache.")
        parts = [part for part in validate_image_path(image_path).split("/") if part]
        base = self._resolved_directory()
        target = base.joinpath(*parts)
        if not parts or base not in target.parents:
            raise CardImageError("Invalid Scryfall image path.")
        return target

    def _resolved_directory(self) -> Path:
        # Resolved once, never per image: resolving a path while another prefetch
        # thread creates its folders can fail on Windows.
        assert self.directory is not None
        with self._resolve_lock:
            if self._resolved is None:
                with contextlib.suppress(OSError):
                    self.directory.mkdir(parents=True, exist_ok=True)
                self._resolved = self.directory.resolve()
            return self._resolved

    def _disk_get(self, image_path: str) -> tuple[bytes, str] | None:
        if self.directory is None:
            return None
        media_type = _media_type(image_path)
        if media_type is None or not media_type.startswith("image/"):
            return None
        target = self._disk_file(image_path)
        try:
            content = target.read_bytes()
        except OSError:
            return None
        with contextlib.suppress(OSError):
            os.utime(target)  # Recency for the mtime-based LRU eviction.
        result = (content, media_type)
        self._memory_put(image_path, result)
        return result

    def _disk_put(self, image_path: str, content: bytes) -> None:
        if self.directory is None:
            return
        target = self._disk_file(image_path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_bytes(content)
            os.replace(temporary, target)
        except OSError as error:
            LOGGER.debug("Card image cache write failed for %s: %s", image_path, error)
            return
        with self._disk_lock:
            if self._disk_bytes is None:
                self._disk_bytes = sum(size for _, _, size in self._disk_files())
            else:
                self._disk_bytes += len(content)
            if self._disk_bytes > self.disk_budget:
                self._evict()

    def _disk_files(self) -> list[tuple[float, Path, int]]:
        assert self.directory is not None
        files = []
        for path in self.directory.rglob("*"):
            if path.name.endswith(".tmp"):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if path.is_file():
                files.append((stat.st_mtime, path, stat.st_size))
        return files

    def _evict(self) -> None:
        files = sorted(self._disk_files(), key=lambda item: item[0])
        total = sum(size for _, _, size in files)
        target = int(self.disk_budget * EVICT_TARGET_RATIO)
        for _, path, size in files:
            if total <= target:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                continue
        self._disk_bytes = total

    # -- upstream -----------------------------------------------------------

    def _fetch(self, image_path: str) -> tuple[bytes, str]:
        with self._upstream:
            try:
                response = scryfall.get_paced(
                    self.origin + image_path, headers=IMAGE_HEADERS, timeout=20.0, cdn=True
                )
            except httpx.HTTPError as error:
                raise CardImageError(f"The Scryfall image request failed: {error}") from error
        content_type = response.headers.get("content-type", "application/octet-stream")
        content = response.content
        if not content_type.casefold().startswith("image/") or len(content) > MAX_IMAGE_BYTES:
            raise CardImageError("Scryfall returned an unsupported image response.")
        result = (content, content_type)
        self._memory_put(image_path, result)
        # Persist only when the extension tells the same type back on a disk hit.
        if _media_type(image_path) == content_type.split(";")[0].strip().casefold():
            self._disk_put(image_path, content)
        return result


_caches: dict[str, CardImageCache] = {}
_caches_lock = threading.Lock()


def image_cache(root: Path | None) -> CardImageCache:
    key = str(root.resolve()) if root is not None else ""
    with _caches_lock:
        cache = _caches.get(key)
        if cache is None:
            directory = root / ".deepdeck" / "cache" / "images" if root is not None else None
            cache = CardImageCache(directory)
            _caches[key] = cache
        return cache


_symbol_caches: dict[str, CardImageCache] = {}


def symbol_cache(root: Path | None) -> CardImageCache:
    """Mana symbol SVGs from `svgs.scryfall.io`: memory, then `.deepdeck/cache/mana-symbols`, then Scryfall."""
    key = str(root.resolve()) if root is not None else ""
    with _caches_lock:
        cache = _symbol_caches.get(key)
        if cache is None:
            directory = root / ".deepdeck" / "cache" / "mana-symbols" if root is not None else None
            cache = CardImageCache(directory, origin=SCRYFALL_SYMBOL_ORIGIN)
            _symbol_caches[key] = cache
        return cache


_back_caches: dict[str, CardImageCache] = {}


def back_cache(root: Path | None) -> CardImageCache:
    """Card backs from `backs.scryfall.io`: memory, then `.deepdeck/cache/card-backs`, then Scryfall."""
    key = str(root.resolve()) if root is not None else ""
    with _caches_lock:
        cache = _back_caches.get(key)
        if cache is None:
            directory = root / ".deepdeck" / "cache" / "card-backs" if root is not None else None
            cache = CardImageCache(directory, origin=SCRYFALL_BACK_ORIGIN)
            _back_caches[key] = cache
        return cache


def card_image_paths(value: Any, limit: int = PREFETCH_LIMIT) -> list[str]:
    """Every ``cards.scryfall.io`` image path in deck data (main, sideboard, faces)."""
    found: dict[str, None] = {}
    stack = [value]
    while stack and len(found) < limit:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list | tuple):
            stack.extend(item)
        elif isinstance(item, str) and item.startswith(SCRYFALL_IMAGE_ORIGIN):
            path = urlsplit(item).path.lstrip("/")
            try:
                found[validate_image_path(path)] = None
            except CardImageError:
                continue
    return list(found)


def prefetch_in_background(root: Path, decks: Any) -> threading.Thread | None:
    """Warm the image cache for a starting table without ever blocking or failing it."""
    try:
        cache = image_cache(root)
        paths = [path for path in card_image_paths(decks) if path not in cache._warmed]
        if not paths:
            return None
        thread = threading.Thread(
            target=cache.prefetch, args=(paths,), name="card-image-prefetch", daemon=True
        )
        thread.start()
        return thread
    except Exception as error:  # noqa: BLE001 - a warm-up must never fail a match.
        LOGGER.debug("Card image prefetch not started: %s", error)
        return None
