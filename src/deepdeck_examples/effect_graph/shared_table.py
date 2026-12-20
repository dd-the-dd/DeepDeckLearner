"""A table of solved positions shared by the workers of a parallel proof search (`parallel.py`).

One block of shared memory holds `slots` fixed-size slots. A slot is four numbers: two hashes of
the position's key (`AndOrSearch.shared_key`), a payload (the result, its flags, the worker that
found it and the search's generation) and a checksum of the three. Writes take no lock: two
workers writing one slot at once may leave it torn, and a torn slot fails its checksum and reads
as empty. A slot of an earlier search (another generation) also reads as empty, so the table is
never cleared between searches.

Only final results are written (proven, or disproven with no path-dependent cut, see
`AndOrSearch._publish`); numbers still in progress never are. A position is found again by both
hashes (128 bits); a false match would still be caught when the parent grafts the publisher's
proof subtree, which compares markings.

The hashes are Python's `hash`, which is salted per process for strings: the workers must share
`PYTHONHASHSEED` (`ParallelProver` sets it when it starts them, and checks that they agree).
"""

from __future__ import annotations

import struct
from multiprocessing import shared_memory
from typing import Any

SLOT = struct.Struct("<qqII")
"""h1, h2, payload, checksum."""
PROBE = 4
"""Slots tried from a key's home slot (linear probing)."""
SLOTS = 1 << 21
"""The default size: 2M slots of 24 bytes (48 MiB)."""
_MASK32 = 0xFFFFFFFF


def _check(h1: int, h2: int, payload: int) -> int:
    # an all-zero slot does not check (the constant), so a fresh table reads as empty
    return ((h1 ^ (h2 * 0x9E3779B1) ^ (payload * 0x85EBCA6B)) & _MASK32) ^ 0xA5A5A5A5


def key_hashes(key: Any) -> tuple[int, int]:
    """Two hashes of a key (tuples of strings, numbers and bools; no None: its hash is its address)."""
    return hash(key), hash((0x5BD1E995, key))


class SharedTable:
    """A view of the shared block: `publish` a solved position, `lookup` one (see the module)."""

    def __init__(self, name: str | None = None, slots: int = SLOTS, worker: int = 0) -> None:
        if slots & (slots - 1):
            raise ValueError("slots must be a power of two")
        self.owner = name is None
        self.memory = shared_memory.SharedMemory(name=name, create=self.owner, size=slots * SLOT.size)
        buf = self.memory.buf
        assert buf is not None
        self.buf: memoryview = buf
        if self.owner:
            buf[:] = bytes(len(buf))  # zeroed: every slot reads as empty
        self.name = self.memory.name
        self.slots = slots
        self.mask = slots - 1
        self.worker = worker
        self.generation = 0
        """Set per search (16 bits): entries of another generation read as empty."""
        self.lookups = 0
        self.hits = 0
        self.published = 0

    def _payload(self, status: int, flags: int, worker: int) -> int:
        return (status & 0x3) | (flags & 0x3F) << 2 | (worker & 0xFF) << 8 | (self.generation & 0xFFFF) << 16

    def publish(self, key: Any, status: int, flags: int) -> None:
        """Write a solved position: `status` 1 proven or 2 disproven, `flags` its proof's approximations."""
        h1, h2 = key_hashes(key)
        buf = self.buf
        home = h1 & self.mask
        target = -1
        for i in range(PROBE):
            offset = ((home + i) & self.mask) * SLOT.size
            s1, s2, payload, check = SLOT.unpack_from(buf, offset)
            live = check == _check(s1, s2, payload) and payload >> 16 == self.generation & 0xFFFF
            if live and s1 == h1 and s2 == h2:
                if payload & 0x3 == status:
                    return  # already there
                target = offset
                break
            if not live and target < 0:
                target = offset
        if target < 0:
            target = home * SLOT.size  # every slot tried is live: the home one is replaced
        payload = self._payload(status, flags, self.worker)
        SLOT.pack_into(buf, target, h1, h2, payload, _check(h1, h2, payload))
        self.published += 1

    def lookup(self, key: Any) -> tuple[int, int, int] | None:
        """(status, flags, worker) of a solved position, None when the table does not hold it."""
        self.lookups += 1
        h1, h2 = key_hashes(key)
        buf = self.buf
        home = h1 & self.mask
        generation = self.generation & 0xFFFF
        for i in range(PROBE):
            s1, s2, payload, check = SLOT.unpack_from(buf, ((home + i) & self.mask) * SLOT.size)
            if s1 == h1 and s2 == h2 and check == _check(s1, s2, payload) and payload >> 16 == generation:
                self.hits += 1
                return payload & 0x3, (payload >> 2) & 0x3F, (payload >> 8) & 0xFF
        return None

    def stats(self) -> dict[str, int]:
        return {"lookups": self.lookups, "hits": self.hits, "published": self.published}

    def reset_stats(self) -> None:
        self.lookups = self.hits = self.published = 0

    def close(self) -> None:
        self.memory.close()
        if self.owner:
            self.memory.unlink()
