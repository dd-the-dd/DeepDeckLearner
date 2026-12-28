"""The nets already made, kept on disk: a deck met again is ready in a second or two instead of a minute.

An entry holds a net and its tables as they were when made (`pickle`), under a key that names all they came from
(`NetStore.key`): the cards with their rules, as the Engine gave them, and the code that turns cards into nets
(`code_version`). A card whose rules changed, or a new version of that code, is another key: an entry is never wrong,
only no longer asked for. The entries least lately used go when the folder is over its size (`MOST`).

The folder is `DEEPDECK_NET_STORE` ("0": nothing is kept), else `.deepdeck/nets` under the Learner's own folder when
the process runs there. Only this module writes in it, and only its own files are ever removed. An entry that cannot
be read (cut short, altered) is removed and the net is made again.
"""

from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
import pickle
import sys
import tempfile
import zlib
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from .effect_graph.pace import breathe

SETTING = "DEEPDECK_NET_STORE"
MOST = 512 * 2**20
"""The bytes the folder holds at most; a net and its tables take one to five million."""
SUFFIX = ".net"
MARK = b"DDNET1\n"
UNREAD = {"id", "instanceId", "cardInstanceId"}
"""What names one copy of a card in one game: no net reads it."""


@lru_cache(maxsize=1)
def code_version() -> str:
    """The code nets are made by: every source file it could come from, and Python's version."""
    here = Path(__file__).parent
    found = hashlib.sha256(sys.version.encode())
    for path in sorted([*here.glob("*.py"), *(p for p in (here / "effect_graph").iterdir()
                                              if p.suffix in (".py", ".pyx", ".json"))]):
        found.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return found.hexdigest()


def store_here() -> NetStore | None:
    """The store of this process's folder; None when there is none to use."""
    asked = os.environ.get(SETTING, "").strip()
    if asked.casefold() in {"0", "off", "no", "false"}:
        return None
    if asked:
        return NetStore(Path(asked))
    home = Path.cwd() / ".deepdeck"
    return NetStore(home / "nets") if home.is_dir() else None


class NetStore:
    def __init__(self, folder: Path, most: int = MOST) -> None:
        self.folder = folder
        self.most = most

    @staticmethod
    def key(cards: Iterable[Iterable[Mapping[str, Any]]], *settings: Any) -> str:
        """The name of what is made from these lists of cards, in their order, with these settings."""
        def plain(value: Any) -> Any:
            if isinstance(value, Mapping):
                return {str(k): v for k, v in value.items()}
            if isinstance(value, (set, frozenset)):
                return sorted(value, key=repr)
            raise TypeError(type(value).__name__)

        lists = [[{k: v for k, v in card.items() if k not in UNREAD} for card in cards_] for cards_ in cards]
        text = json.dumps([lists, settings], sort_keys=True, default=plain, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(f"{code_version()}\n{text}".encode()).hexdigest()

    def _path(self, key: str) -> Path:
        return self.folder / f"{key}{SUFFIX}"

    def load(self, key: str) -> Any:
        """What was saved under `key`; None when nothing (readable) was."""
        path = self._path(key)
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        head = len(MARK) + 32
        try:
            if raw[:len(MARK)] != MARK or hashlib.sha256(raw[head:]).digest() != raw[len(MARK):head]:
                raise ValueError("altered")
            data = zlib.decompress(raw[head:])
            found = _Reader(data).load()
        except Exception:  # noqa: BLE001 - whatever it is, the net is made again
            with contextlib.suppress(OSError):
                path.unlink()
            return None
        with contextlib.suppress(OSError):
            os.utime(path)  # (used now: the last to go)
        return found

    def save(self, key: str, value: Any) -> bool:
        """Keep `value`; whether it was. A disk that is full or read-only changes nothing else."""
        try:
            packed = _Writer()
            pickle.Pickler(packed, protocol=5).dump(value)
            body = packed.close()
            if len(body) > self.most:
                return False
            self.folder.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(suffix=".tmp", dir=self.folder)
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(MARK + hashlib.sha256(body).digest() + body)
                os.replace(name, self._path(key))  # (another process reads a whole entry or none)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(name)
                raise
        except (OSError, pickle.PicklingError, TypeError, AttributeError, RecursionError):
            return False
        self._trim()
        return True

    def _trim(self) -> None:
        """Remove the entries least lately used until the rest fits."""
        entries = []
        for path in self.folder.glob(f"*{SUFFIX}"):
            with contextlib.suppress(OSError):
                stat = path.stat()
                entries.append((stat.st_mtime, stat.st_size, path))
        size = sum(n for _, n, _ in entries)
        for _, n, path in sorted(entries, key=lambda e: e[0]):
            if size <= self.most:
                break
            with contextlib.suppress(OSError):  # (being read by another process: next time)
                path.unlink()
                size -= n


class _Reader:
    """Unpickles, letting a decision go first between two pieces (`pace.breathe`), as the build it replaces does."""

    def __init__(self, data: bytes) -> None:
        self.data = memoryview(data)
        self.at = 0

    def read(self, n: int = -1) -> bytes:
        breathe()
        end = len(self.data) if n < 0 else min(len(self.data), self.at + n)
        found = bytes(self.data[self.at:end])
        self.at = end
        return found

    def readinto(self, into: Any) -> int:
        found = self.read(len(into))
        into[:len(found)] = found
        return len(found)

    def readline(self) -> bytes:
        cut = bytes(self.data[self.at:]).find(b"\n")
        return self.read(len(self.data) - self.at if cut < 0 else cut + 1)

    def load(self) -> Any:
        # hundreds of thousands of objects, none of them garbage: collections would only slow it
        on = gc.isenabled()
        gc.disable()
        try:
            return pickle.Unpickler(self).load()
        finally:
            if on:
                gc.enable()


class _Writer:
    """Packs what a pickler writes, piece by piece."""

    def __init__(self) -> None:
        self.packer = zlib.compressobj(1)
        self.parts: list[bytes] = []

    def write(self, data: Any) -> int:
        breathe()
        self.parts.append(self.packer.compress(data))
        return len(data)

    def close(self) -> bytes:
        return b"".join([*self.parts, self.packer.flush()])
