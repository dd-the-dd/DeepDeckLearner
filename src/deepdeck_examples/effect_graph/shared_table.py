"""A table of solved positions shared by the workers of a parallel proof search (`parallel.py`).

One block of shared memory holds `slots` fixed-size slots. A slot is five numbers: the two halves
of the position's 128-bit hash (`AndOrSearch.shared_key`, `adversarial.position_hash`), its proof's
flags (64 bits: `Node.flags`), a payload (the result, the worker that found it and the search's
generation) and a checksum of the four. Writes take no lock: two
workers writing one slot at once may leave it torn, and a torn slot fails its checksum and reads
as empty. A slot of an earlier search (another generation) also reads as empty, so the table is
never cleared between searches.

Only final results are written (proven, or disproven with no path-dependent cut, see
`AndOrSearch._publish`); numbers still in progress never are. A position is found again by both
halves of its hash; a false match would still be caught when the parent grafts the publisher's
proof subtree, which compares markings.

The position hash is built from Python's `hash`, which is salted per process for strings: the workers must share
`PYTHONHASHSEED` (`ParallelProver` sets it when it starts them, and checks that they agree).
"""

from __future__ import annotations

import struct
from multiprocessing import shared_memory

SLOT = struct.Struct("<QQQII")
"""h1, h2, flags, payload, checksum."""
PROBE = 4
"""Slots tried from a key's home slot (linear probing)."""
SLOTS = 1 << 21
"""The default size: 2M slots of 32 bytes (64 MiB)."""
_MASK32 = 0xFFFFFFFF
_MASK64 = (1 << 64) - 1


def _check(h1: int, h2: int, flags: int, payload: int) -> int:
    # an all-zero slot does not check (the constant), so a fresh table reads as empty
    mixed = h1 ^ (h2 * 0x9E3779B1) ^ (flags * 0xC2B2AE35) ^ (flags >> 32) ^ (payload * 0x85EBCA6B)
    return ((mixed ^ (mixed >> 32)) & _MASK32) ^ 0xA5A5A5A5


def key_hashes(key: int) -> tuple[int, int]:
    """The two 64-bit halves of a position's 128-bit hash."""
    return (key >> 64) & _MASK64, key & _MASK64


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

    def _payload(self, status: int, worker: int) -> int:
        return (status & 0x3) | (worker & 0xFF) << 8 | (self.generation & 0xFFFF) << 16

    def publish(self, key: int, status: int, flags: int) -> None:
        """Write a solved position: `status` 1 proven or 2 disproven, `flags` its proof's approximations."""
        h1, h2 = key_hashes(key)
        buf = self.buf
        home = h1 & self.mask
        target = -1
        for i in range(PROBE):
            offset = ((home + i) & self.mask) * SLOT.size
            s1, s2, f, payload, check = SLOT.unpack_from(buf, offset)
            live = check == _check(s1, s2, f, payload) and payload >> 16 == self.generation & 0xFFFF
            if live and s1 == h1 and s2 == h2:
                if payload & 0x3 == status and f == flags:
                    return  # already there
                target = offset
                break
            if not live and target < 0:
                target = offset
        if target < 0:
            target = home * SLOT.size  # every slot tried is live: the home one is replaced
        flags &= 0xFFFFFFFFFFFFFFFF
        payload = self._payload(status, self.worker)
        SLOT.pack_into(buf, target, h1, h2, flags, payload, _check(h1, h2, flags, payload))
        self.published += 1

    def lookup(self, key: int) -> tuple[int, int, int] | None:
        """(status, flags, worker) of a solved position, None when the table does not hold it."""
        self.lookups += 1
        h1, h2 = key_hashes(key)
        buf = self.buf
        home = h1 & self.mask
        generation = self.generation & 0xFFFF
        for i in range(PROBE):
            s1, s2, flags, payload, check = SLOT.unpack_from(buf, ((home + i) & self.mask) * SLOT.size)
            if s1 == h1 and s2 == h2 and check == _check(s1, s2, flags, payload) and payload >> 16 == generation:
                self.hits += 1
                return payload & 0x3, flags, (payload >> 8) & 0xFF
        return None

    def stats(self) -> dict[str, int]:
        return {"lookups": self.lookups, "hits": self.hits, "published": self.published}

    def reset_stats(self) -> None:
        self.lookups = self.hits = self.published = 0

    def close(self) -> None:
        self.memory.close()
        if self.owner:
            self.memory.unlink()
