"""
fastdb - transparent connection pooling for aiosqlite
=====================================================

Why this exists
---------------
Every cog in this bot does ``async with aiosqlite.connect("db/x.db") as db:``.
Stock aiosqlite spawns a brand-new OS thread and opens a brand-new SQLite
connection for each of those calls, then tears both down again. Prefix lookup,
blacklist check, ignore check, automod listeners, etc. all run that on every
single message / command, which is very slow (especially on slow disks).

What it does
------------
``apply()`` replaces ``aiosqlite.connect`` with a pooled version:

* ``connect()`` still returns something you can ``await`` or use with
  ``async with`` - no cog code has to change.
* On exit/``close()`` the real connection is *not* closed; it is reset
  (rollback of anything uncommitted, ``row_factory`` etc. restored) and kept
  idle for the next caller.
* A connection is only ever used by ONE caller at a time, so behaviour is
  identical to a fresh connection (no shared transactions, no leaked
  ``row_factory``).
* New connections get sane PRAGMAs (busy_timeout, synchronous=NORMAL and,
  optionally, WAL).

Environment switches (all optional)
-----------------------------------
SQLITE_POOL=false   disable pooling completely (stock aiosqlite behaviour)
SQLITE_WAL=false    do not switch databases to WAL journal mode
SQLITE_POOL_IDLE=N  max idle connections kept per database file (default 4)
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Tuple

import aiosqlite

_ENABLED = os.getenv("SQLITE_POOL", "true").strip().lower() != "false"
_USE_WAL = os.getenv("SQLITE_WAL", "true").strip().lower() != "false"
try:
    _MAX_IDLE = max(1, int(os.getenv("SQLITE_POOL_IDLE", "4")))
except ValueError:
    _MAX_IDLE = 4

_orig_connect = aiosqlite.connect
_applied = False

# (loop id, absolute path, kwargs repr) -> idle real connections
_pool: Dict[Tuple[int, str, str], List[Any]] = {}


def _make_key(database: Any, kwargs: dict) -> Tuple[str, str] | None:
    """Return (path, kwargs-repr) or None if this DB must not be pooled."""
    try:
        path = os.fspath(database)
    except TypeError:
        return None
    if isinstance(path, bytes):
        path = path.decode("utf-8", "ignore")
    # In-memory / temp / URI databases are private per connection -> never pool.
    if not path or path == ":memory:" or path.startswith("file:") or kwargs.get("uri"):
        return None
    return os.path.abspath(path), repr(sorted(kwargs.items()))


async def _tune(real: Any) -> None:
    """Apply performance PRAGMAs to a freshly opened connection."""
    pragmas = ["PRAGMA busy_timeout=10000", "PRAGMA synchronous=NORMAL", "PRAGMA temp_store=MEMORY"]
    if _USE_WAL:
        pragmas.insert(0, "PRAGMA journal_mode=WAL")
    for sql in pragmas:
        try:
            cur = await real.execute(sql)
            await cur.close()
        except Exception:
            # e.g. WAL not supported on this filesystem - just carry on.
            pass


async def _open_real(database: Any, kwargs: dict) -> Any:
    real = _orig_connect(database, **kwargs)
    # Make worker threads daemons so idle pooled connections can never keep
    # the process alive on shutdown. (Must happen before the thread starts.)
    for obj in (getattr(real, "_thread", None), real):
        try:
            if obj is not None and hasattr(obj, "daemon"):
                obj.daemon = True
                break
        except Exception:
            pass
    await real
    await _tune(real)
    return real


def _alive(real: Any) -> bool:
    try:
        return getattr(real, "_running", True) and getattr(real, "_connection", True) is not None
    except Exception:
        return False


async def _checkout(database: Any, kwargs: dict, key: Tuple[str, str] | None) -> Tuple[Any, Any]:
    if key is None:
        return await _open_real(database, kwargs), None
    pool_key = (id(asyncio.get_running_loop()), key[0], key[1])
    idle = _pool.get(pool_key)
    while idle:
        real = idle.pop()
        if _alive(real):
            return real, pool_key
        try:
            await real.close()
        except Exception:
            pass
    return await _open_real(database, kwargs), pool_key


async def _checkin(real: Any, pool_key: Any) -> None:
    if pool_key is None:
        try:
            await real.close()
        except Exception:
            pass
        return
    try:
        if getattr(real, "in_transaction", False):
            await real.rollback()
        # restore defaults a caller may have changed
        if real.row_factory is not None:
            real.row_factory = None
        if real.text_factory is not str:
            real.text_factory = str
    except Exception:
        try:
            await real.close()
        except Exception:
            pass
        return
    idle = _pool.setdefault(pool_key, [])
    if len(idle) >= _MAX_IDLE:
        try:
            await real.close()
        except Exception:
            pass
    else:
        idle.append(real)


class _PooledConnection:
    """Drop-in stand-in for ``aiosqlite.Connection`` handed out by the pool."""

    __slots__ = ("_database", "_kwargs", "_key", "_real", "_pool_key")

    def __init__(self, database: Any, kwargs: dict, key: Any) -> None:
        object.__setattr__(self, "_database", database)
        object.__setattr__(self, "_kwargs", kwargs)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_real", None)
        object.__setattr__(self, "_pool_key", None)

    # --- acquire / release -------------------------------------------------
    async def _acquire(self) -> "_PooledConnection":
        if self._real is None:
            real, pool_key = await _checkout(self._database, self._kwargs, self._key)
            object.__setattr__(self, "_real", real)
            object.__setattr__(self, "_pool_key", pool_key)
        return self

    def __await__(self):
        return self._acquire().__await__()

    async def __aenter__(self) -> "_PooledConnection":
        return await self._acquire()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def close(self) -> None:
        real = self._real
        if real is None:
            return
        pool_key = self._pool_key
        object.__setattr__(self, "_real", None)
        object.__setattr__(self, "_pool_key", None)
        await _checkin(real, pool_key)

    def stop(self):  # aiosqlite API compatibility
        real = self._real
        object.__setattr__(self, "_real", None)
        if real is not None:
            return real.stop()
        return None

    # --- attribute forwarding ---------------------------------------------
    def _need_real(self) -> Any:
        real = self._real
        if real is None:
            raise ValueError("no active connection")
        return real

    def __getattr__(self, name: str) -> Any:
        # only called for attributes not found on the proxy itself
        return getattr(self._need_real(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _PooledConnection.__slots__:
            object.__setattr__(self, name, value)
        else:
            setattr(self._need_real(), name, value)


def _pooled_connect(database: Any, *args: Any, **kwargs: Any):
    if args:  # unusual positional usage - fall back to stock behaviour
        return _orig_connect(database, *args, **kwargs)
    key = _make_key(database, kwargs)
    return _PooledConnection(database, kwargs, key)


async def close_all() -> None:
    """Close every idle pooled connection (call on shutdown)."""
    for pool_key in list(_pool):
        idle = _pool.pop(pool_key, [])
        for real in idle:
            try:
                await real.close()
            except Exception:
                pass


def apply() -> None:
    """Install the pooled ``aiosqlite.connect``. Safe to call more than once."""
    global _applied
    if _applied or not _ENABLED:
        return
    aiosqlite.connect = _pooled_connect  # type: ignore[assignment]
    _applied = True
