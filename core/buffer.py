"""Session-scoped temporary photo buffer pool and TTL lifecycle manager."""

from __future__ import annotations

import asyncio
import base64
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from astrbot.api import logger

try:
    from astrbot.api.message_components import Image as AstrImage
    from astrbot.api.message_components import Reply as AstrReply
except ImportError:  # pragma: no cover - unit test fallback without astrbot runtime
    AstrImage = None  # type: ignore[assignment]
    AstrReply = None  # type: ignore[assignment]

from .db import AlbumDB
from .image_ops import ImageRejectedError, inspect_and_stage_image, safe_unlink


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    """Format a datetime as UTC ISO-8601 ending in Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_image_component(comp: Any) -> bool:
    if AstrImage is not None and isinstance(comp, AstrImage):
        return True
    cls_name = type(comp).__name__
    if cls_name == "Image":
        return True
    comp_type = getattr(comp, "type", None)
    return str(comp_type).lower() == "image"


def _is_reply_component(comp: Any) -> bool:
    if AstrReply is not None and isinstance(comp, AstrReply):
        return True
    cls_name = type(comp).__name__
    if cls_name == "Reply":
        return True
    comp_type = getattr(comp, "type", None)
    return str(comp_type).lower() == "reply"


def _collect_image_components(chain: Any) -> list[Any]:
    """Collect Image components from top-level chain and quoted Reply chains."""
    collected: list[Any] = []
    seen_ids: set[int] = set()

    def _walk(nodes: Any, depth: int = 0) -> None:
        if not nodes or depth > 3:
            return
        for comp in nodes:
            if _is_image_component(comp):
                cid = id(comp)
                if cid not in seen_ids:
                    seen_ids.add(cid)
                    collected.append(comp)
            elif _is_reply_component(comp):
                reply_chain = getattr(comp, "chain", None)
                if reply_chain:
                    _walk(reply_chain, depth + 1)

    _walk(chain, 0)
    return collected


def _decode_base64_payload(raw: str) -> bytes:
    payload = raw.strip()
    if payload.startswith("base64://"):
        payload = payload[len("base64://") :]
    elif payload.startswith("data:") and ";base64," in payload:
        payload = payload.split(";base64,", 1)[1]
    return base64.b64decode(payload)


def _extract_event_key(event: Any) -> str:
    session_id = str(getattr(event, "unified_msg_origin", "") or "default")
    msg_obj = getattr(event, "message_obj", None)
    msg_id = getattr(msg_obj, "message_id", None) if msg_obj is not None else None
    if msg_id:
        return f"{session_id}::msg::{msg_id}"
    return f"{session_id}::obj::{id(event)}"


def _extract_sender_id(event: Any) -> str:
    get_sender = getattr(event, "get_sender_id", None)
    if callable(get_sender):
        try:
            val = get_sender()
            if val is not None:
                return str(val)
        except Exception:
            pass
    msg_obj = getattr(event, "message_obj", None)
    sender = getattr(msg_obj, "sender", None) if msg_obj is not None else None
    uid = getattr(sender, "user_id", None) if sender is not None else None
    return str(uid or "")


class SessionBufferManager:
    """Manages short slot numbering, event deduplication, and TTL expiration."""

    def __init__(
        self,
        *,
        db: AlbumDB,
        data_dir: Path,
        config_getter: Callable[[], dict[str, Any]],
    ) -> None:
        self.db = db
        self.data_dir = Path(data_dir)
        self._get_config = config_getter
        self._session_slots: dict[str, int] = {}
        self._processed_events: OrderedDict[str, tuple[float, list[int]]] = OrderedDict()
        self._inflight_events: dict[str, asyncio.Future[list[int]]] = {}
        self._slot_lock = asyncio.Lock()
        self.state_lock = asyncio.Lock()
        self._cleanup_task: asyncio.Task[None] | None = None

    def _cfg_int(self, key: str, default: int) -> int:
        try:
            return int(self._get_config().get(key, default))
        except (TypeError, ValueError):
            return default

    async def _next_slot(self, session_id: str) -> int:
        async with self._slot_lock:
            if session_id not in self._session_slots:
                self._session_slots[session_id] = await self.db.get_max_slot(session_id)
            nxt = (self._session_slots[session_id] % 999) + 1
            self._session_slots[session_id] = nxt
            return nxt

    async def _extract_component_source(self, comp: Any) -> tuple[Path | bytes | None, str]:
        orig_name = str(getattr(comp, "file", "") or getattr(comp, "url", "") or "")
        convert_path = getattr(comp, "convert_to_file_path", None)
        if callable(convert_path):
            try:
                resolved = await convert_path()
                if resolved:
                    p = Path(str(resolved))
                    if p.is_file():
                        return p, orig_name or p.name
            except Exception as exc:
                logger.debug("convert_to_file_path failed, trying base64 fallback: %s", exc)

        for attr in ("file", "path", "url"):
            val = getattr(comp, attr, None)
            if isinstance(val, str) and val and not val.startswith(("http://", "https://", "base64://")):
                p = Path(val)
                if await asyncio.to_thread(p.is_file):
                    return p, orig_name or p.name

        convert_b64 = getattr(comp, "convert_to_base64", None)
        if callable(convert_b64):
            try:
                b64_str = await convert_b64()
                if isinstance(b64_str, str) and b64_str.strip():
                    raw = await asyncio.to_thread(_decode_base64_payload, b64_str)
                    return raw, orig_name
            except Exception as exc:
                logger.debug("convert_to_base64 failed: %s", exc)

        return None, orig_name

    async def ensure_event_photos_buffered(self, event: Any) -> list[int]:
        """Stage any valid static photos in an incoming message event exactly once."""
        event_key = _extract_event_key(event)
        cached = self._processed_events.get(event_key)
        if cached is not None:
            ts, slots = cached
            if time.monotonic() - ts < 600:
                self._processed_events.move_to_end(event_key)
                return list(slots)

        existing_future = self._inflight_events.get(event_key)
        if existing_future is not None:
            return list(await existing_future)

        loop = asyncio.get_running_loop()
        future: asyncio.Future[list[int]] = loop.create_future()
        self._inflight_events[event_key] = future

        try:
            slots = await self._buffer_event_impl(event)
            self._processed_events[event_key] = (time.monotonic(), list(slots))
            self._processed_events.move_to_end(event_key)
            while len(self._processed_events) > 512:
                self._processed_events.popitem(last=False)
            if not future.done():
                future.set_result(slots)
            return slots
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            self._inflight_events.pop(event_key, None)

    async def _buffer_event_impl(self, event: Any) -> list[int]:
        msg_obj = getattr(event, "message_obj", None)
        chain = getattr(msg_obj, "message", None) if msg_obj is not None else None
        if not chain:
            return []

        image_comps = _collect_image_components(chain)
        if not image_comps:
            return []

        session_id = str(getattr(event, "unified_msg_origin", "") or "default")
        user_id = _extract_sender_id(event)
        min_kb = max(0, self._cfg_int("min_image_kb", 10))
        max_mb = max(0, self._cfg_int("max_image_mb", 20))
        ttl_minutes = max(1, self._cfg_int("temp_ttl_minutes", 30))

        assigned_slots: list[int] = []
        for comp in image_comps:
            source, orig_name = await self._extract_component_source(comp)
            if source is None:
                continue
            try:
                staged = await inspect_and_stage_image(
                    source=source,
                    data_dir=self.data_dir,
                    min_image_kb=min_kb,
                    orig_name=orig_name,
                    max_image_mb=max_mb,
                )
            except ImageRejectedError as exc:
                logger.debug("Skipped media in session %s: %s", session_id, exc)
                continue
            except Exception as exc:
                logger.warning("Unexpected error staging media in session %s: %s", session_id, exc)
                continue

            slot_num = await self._next_slot(session_id)
            now = utc_now()
            expires = now + timedelta(minutes=ttl_minutes)
            await self.db.insert_buffered(
                session_id=session_id,
                user_id=user_id,
                slot_num=slot_num,
                sha256=staged.sha256,
                file_path=staged.file_path,
                thumb_path=staged.thumb_path,
                width=staged.width,
                height=staged.height,
                file_size=staged.file_size,
                created_at=to_iso(now),
                expires_at=to_iso(expires),
            )
            assigned_slots.append(slot_num)

        return assigned_slots

    async def cleanup_expired_once(self, now_dt: datetime | None = None) -> dict[str, int]:
        """Expire buffered photos -> ignored (or purge) and purge expired ignored records."""
        now = now_dt or utc_now()
        now_iso = to_iso(now)
        retention_days = max(0, self._cfg_int("ignored_retention_days", 7))

        expired_buffered = await self.db.get_expired_buffered(now_iso)
        ignored_count = 0
        purged_ids: list[int] = []

        for row in expired_buffered:
            pid = int(row["id"])
            async with self.state_lock:
                current = await self.db.get_photo(pid)
                if not current or current.get("status") != "buffered":
                    continue
                if retention_days <= 0:
                    await self.db.delete_photos([pid])
                    await safe_unlink(self.data_dir, current.get("file_path"))
                    await safe_unlink(self.data_dir, current.get("thumb_path"))
                    purged_ids.append(pid)
                else:
                    ignore_exp = to_iso(now + timedelta(days=retention_days))
                    changed = await self.db.mark_ignored(pid, ignore_exp)
                    if changed:
                        await safe_unlink(self.data_dir, current.get("file_path"))
                        ignored_count += 1

        expired_ignored = await self.db.get_expired_ignored(now_iso)
        expired_ignored_ids: list[int] = []
        for row in expired_ignored:
            pid = int(row["id"])
            async with self.state_lock:
                current = await self.db.get_photo(pid)
                if not current or current.get("status") != "ignored":
                    continue
                await safe_unlink(self.data_dir, current.get("file_path"))
                await safe_unlink(self.data_dir, current.get("thumb_path"))
                expired_ignored_ids.append(pid)

        if expired_ignored_ids:
            await self.db.delete_photos(expired_ignored_ids)

        return {"ignored": ignored_count, "purged": len(purged_ids) + len(expired_ignored_ids)}

    def start_cleanup_loop(self, interval_seconds: float = 60.0) -> None:
        """Start the periodic background cleanup loop if not already running."""
        if self._cleanup_task is not None and not self._cleanup_task.done():
            return

        async def _loop() -> None:
            while True:
                try:
                    await asyncio.sleep(interval_seconds)
                    await self.cleanup_expired_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Cleanup loop iteration failed: %s", exc)

        self._cleanup_task = asyncio.create_task(_loop(), name="personal_album_cleanup")

    async def stop(self) -> None:
        """Cancel and await the periodic cleanup task."""
        task = self._cleanup_task
        self._cleanup_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
