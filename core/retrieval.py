"""Two-stage hybrid retrieval engine: Keyword + Text Embedding (coarse) & Rerank (fine)."""

from __future__ import annotations

import asyncio
import calendar
import math
import re
import time
from array import array
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from astrbot.api import logger

try:
    import numpy as np
except ImportError:  # pragma: no cover - pure-Python array('f') fallback
    np = None  # type: ignore[assignment]

from .db import AlbumDB, format_photo_id

_RECENT_QUERIES = {"", "最近", "最新", "刚存的", "近期", "recent", "latest", "newest"}
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")
_DEFAULT_TZ_NAME = "Asia/Shanghai"
_YEAR_MONTH_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月")
_MONTH_ONLY_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月")
_TIME_FILLER_RE = re.compile(
    r"(今天|今日|昨天|昨日|前天|最近三天|近三天|这几天|本周|这周|这星期|上周|上星期|本月|这个月|上个月|上月|今年|去年|"
    r"\d{4}\s*年\s*\d{1,2}\s*月|\d{1,2}\s*月|发的那张|发的照片|发的图|那张图|那张照片|照片|图片|找一下|发我|给我|看看|的)"
)


def resolve_timezone(context: Any = None, umo: str | None = None) -> tzinfo:
    """Resolve AstrBot's configured timezone (defaults to Asia/Shanghai)."""
    tz_name = ""
    if context is not None and hasattr(context, "get_config"):
        cfg = None
        if umo:
            try:
                cfg = context.get_config(umo=umo)
            except TypeError:
                cfg = None
            except Exception:
                cfg = None
        if cfg is None:
            try:
                cfg = context.get_config()
            except Exception:
                cfg = None
        if isinstance(cfg, dict):
            tz_name = str(cfg.get("timezone") or "").strip()

    for candidate in (tz_name, _DEFAULT_TZ_NAME):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except ZoneInfoNotFoundError:
            continue
        except Exception:
            continue
    return timezone(timedelta(hours=8))


def _parse_iso_to_local(iso_str: str | None, tz: tzinfo | None = None) -> datetime | None:
    if not iso_str:
        return None
    text = str(iso_str).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    target_tz = tz or resolve_timezone()
    return dt.astimezone(target_tz)


def pack_embedding(vec: list[float] | tuple[float, ...]) -> bytes:
    """Serialize a float vector into compact IEEE-754 float32 bytes."""
    arr = array("f", (float(x) for x in vec))
    return arr.tobytes()


def unpack_embedding(blob: bytes) -> list[float]:
    """Deserialize float32 bytes back into a Python list of floats."""
    if not blob:
        return []
    arr = array("f")
    arr.frombytes(blob)
    return list(arr)


def _format_display_time(iso_str: str | None, tz: tzinfo | None = None) -> str:
    dt = _parse_iso_to_local(iso_str, tz=tz)
    if dt is not None:
        return dt.strftime("%Y-%m-%d %H:%M")
    return str(iso_str or "")[:16].replace("T", " ")


def _parse_relative_time_range(
    query: str,
    now_local: datetime,
) -> tuple[tuple[datetime, datetime] | None, str]:
    """Extract an optional local-timezone date window and remaining semantic query."""
    q = (query or "").strip()
    if not q:
        return None, ""

    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = now_local.replace(hour=23, minute=59, second=59, microsecond=999999)
    time_range: tuple[datetime, datetime] | None = None

    if "今天" in q or "今日" in q:
        time_range = (day_start, day_end)
    elif "昨天" in q or "昨日" in q:
        s = day_start - timedelta(days=1)
        time_range = (s, s + timedelta(days=1) - timedelta(microseconds=1))
    elif "前天" in q:
        s = day_start - timedelta(days=2)
        time_range = (s, s + timedelta(days=1) - timedelta(microseconds=1))
    elif "近三天" in q or "最近三天" in q or "这几天" in q:
        s = day_start - timedelta(days=2)
        time_range = (s, day_end)
    elif "本周" in q or "这周" in q or "这星期" in q:
        s = day_start - timedelta(days=day_start.weekday())
        time_range = (s, day_end)
    elif "上周" in q or "上星期" in q:
        this_mon = day_start - timedelta(days=day_start.weekday())
        s = this_mon - timedelta(days=7)
        time_range = (s, this_mon - timedelta(microseconds=1))
    elif "本月" in q or "这个月" in q:
        s = day_start.replace(day=1)
        time_range = (s, day_end)
    elif "上个月" in q or "上月" in q:
        first_this = day_start.replace(day=1)
        last_prev_end = first_this - timedelta(microseconds=1)
        s = last_prev_end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        time_range = (s, last_prev_end)
    elif "去年" in q:
        y = now_local.year - 1
        s = day_start.replace(year=y, month=1, day=1)
        e = day_end.replace(year=y, month=12, day=31)
        time_range = (s, e)
    elif "今年" in q:
        s = day_start.replace(month=1, day=1)
        time_range = (s, day_end)
    else:
        ym = _YEAR_MONTH_RE.search(q)
        if ym:
            y, m = int(ym.group(1)), int(ym.group(2))
            if 1 <= m <= 12:
                last_day = calendar.monthrange(y, m)[1]
                s = day_start.replace(year=y, month=m, day=1)
                e = day_end.replace(year=y, month=m, day=last_day)
                time_range = (s, e)
        else:
            mo = _MONTH_ONLY_RE.search(q)
            if mo:
                m = int(mo.group(1))
                if 1 <= m <= 12:
                    y = now_local.year if m <= now_local.month else now_local.year - 1
                    last_day = calendar.monthrange(y, m)[1]
                    s = day_start.replace(year=y, month=m, day=1)
                    e = day_end.replace(year=y, month=m, day=last_day)
                    time_range = (s, e)

    if time_range is None:
        return None, q

    stripped = _TIME_FILLER_RE.sub("", q).strip()
    return time_range, stripped


def build_memory_card(row: dict[str, Any], tz: tzinfo | None = None) -> str:
    """Build a compact text memory card for embedding and reranking."""
    ts = _format_display_time(row.get("saved_at") or row.get("created_at"), tz=tz)
    desc = str(row.get("description") or "").strip()
    ctx = str(row.get("context") or "").strip()
    tags = str(row.get("tags") or "").strip()
    parts = [
        f"时间: {ts}" if ts else "",
        f"画面: {desc}" if desc else "",
        f"语境: {ctx}" if ctx else "",
        f"标签: {tags}" if tags else "",
    ]
    return " | ".join(p for p in parts if p)


def _extract_terms(text: str) -> tuple[set[str], set[str]]:
    """Extract primary terms (ASCII words + CJK bigrams/phrases) and single CJK chars."""
    primary: set[str] = set()
    cjk_chars: set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        if match.isascii():
            primary.add(match)
        else:
            if len(match) == 1:
                cjk_chars.add(match)
                primary.add(match)
            else:
                primary.add(match)
                for i in range(len(match) - 1):
                    primary.add(match[i : i + 2])
                for ch in match:
                    cjk_chars.add(ch)
    return primary, cjk_chars


def _keyword_score(query: str, row: dict[str, Any], tz: tzinfo | None = None) -> float:
    q = query.strip().lower()
    if not q:
        return 0.0
    desc = str(row.get("description") or "")
    ctx = str(row.get("context") or "")
    tags = str(row.get("tags") or "")
    ts = _format_display_time(row.get("saved_at") or row.get("created_at"), tz=tz)
    pid = str(row.get("photo_id") or format_photo_id(int(row["id"])))
    haystack = f"{pid} {ts} {desc} {ctx} {tags}".lower()

    if q in haystack:
        bonus = 0.25 if q in desc.lower() or q in tags.lower() else 0.1
        return min(1.0, 0.75 + bonus)

    q_primary, q_chars = _extract_terms(q)
    if not q_primary and not q_chars:
        return 0.0

    primary_hits = sum(1 for tok in q_primary if tok in haystack)
    primary_ratio = primary_hits / len(q_primary) if q_primary else 0.0

    char_hits = sum(1 for ch in q_chars if ch in haystack)
    char_ratio = char_hits / len(q_chars) if q_chars else 0.0

    tag_list = [t.strip().lower() for t in tags.split(",") if t.strip()]
    tag_bonus = 0.15 if any(t in q or q in t for t in tag_list) else 0.0

    score = 0.7 * primary_ratio + 0.3 * char_ratio + tag_bonus
    return max(0.0, min(1.0, score))


def _batch_cosine_scores_sync(
    query_vec: list[float],
    blobs: list[bytes | None],
) -> list[float]:
    """Compute normalized [0, 1] cosine similarity scores off the event loop."""
    if not query_vec or not blobs:
        return [0.0] * len(blobs)

    if np is not None:
        q_arr = np.asarray(query_vec, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_arr))
        if q_norm <= 1e-12:
            return [0.0] * len(blobs)
        q_dim = q_arr.shape[0]
        scores: list[float] = []
        for blob in blobs:
            if not blob:
                scores.append(0.0)
                continue
            vec = np.frombuffer(blob, dtype=np.float32)
            if vec.shape[0] != q_dim:
                scores.append(0.0)
                continue
            v_norm = float(np.linalg.norm(vec))
            if v_norm <= 1e-12:
                scores.append(0.0)
                continue
            cos = float(np.dot(q_arr, vec) / (q_norm * v_norm))
            scores.append(max(0.0, min(1.0, cos)))
        return scores

    q_dim = len(query_vec)
    q_norm = math.sqrt(sum(x * x for x in query_vec))
    if q_norm <= 1e-12:
        return [0.0] * len(blobs)

    scores = []
    for blob in blobs:
        if not blob:
            scores.append(0.0)
            continue
        arr = array("f")
        arr.frombytes(blob)
        if len(arr) != q_dim:
            scores.append(0.0)
            continue
        dot = sum(a * b for a, b in zip(query_vec, arr))
        v_norm = math.sqrt(sum(b * b for b in arr))
        if v_norm <= 1e-12:
            scores.append(0.0)
            continue
        cos = dot / (q_norm * v_norm)
        scores.append(max(0.0, min(1.0, cos)))
    return scores


class AlbumRetrievalEngine:
    """Manages async embedding generation, background reindexing, and two-stage search."""

    def __init__(
        self,
        *,
        db: AlbumDB,
        context: Any,
        config_getter: Callable[[], dict[str, Any]],
    ) -> None:
        self.db = db
        self.context = context
        self._get_config = config_getter
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._reindex_task: asyncio.Task[None] | None = None
        self._reindex_state: dict[str, Any] = {
            "running": False,
            "total": 0,
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "started_at": None,
            "finished_at": None,
            "last_error": "",
        }

    def _track_task(self, coro: Any, *, name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _cfg(self) -> dict[str, Any]:
        return self._get_config() or {}

    def get_timezone(self, umo: str | None = None) -> tzinfo:
        """Resolve AstrBot's configured timezone for display and time queries."""
        return resolve_timezone(self.context, umo=umo)

    def get_active_embedding_model(self) -> str:
        """Return currently active embedding model identifier (or empty if disabled)."""
        _, model_name = self._resolve_embedding_provider()
        return model_name

    def _resolve_embedding_provider(self) -> tuple[Any | None, str]:
        cfg = self._cfg()
        if not bool(cfg.get("enable_embedding", True)):
            return None, ""
        wanted_id = str(cfg.get("embedding_provider_id") or "").strip()

        provider = None
        if wanted_id and hasattr(self.context, "get_provider_by_id"):
            try:
                provider = self.context.get_provider_by_id(wanted_id)
            except Exception:
                provider = None

        if provider is None and hasattr(self.context, "get_all_embedding_providers"):
            try:
                providers = self.context.get_all_embedding_providers() or []
            except Exception:
                providers = []
            if wanted_id:
                for p in providers:
                    pid = str(getattr(p, "id", "") or getattr(p, "provider_id", "") or "")
                    if pid == wanted_id:
                        provider = p
                        break
            if provider is None and providers:
                provider = providers[0]

        if provider is None:
            return None, ""
        model_name = str(
            getattr(provider, "model_name", "")
            or getattr(provider, "id", "")
            or wanted_id
            or "embedding"
        )
        return provider, model_name

    def _resolve_rerank_provider(self) -> tuple[Any | None, str]:
        cfg = self._cfg()
        wanted_id = str(cfg.get("rerank_provider_id") or "").strip()
        if not wanted_id:
            return None, ""

        provider = None
        if hasattr(self.context, "get_provider_by_id"):
            try:
                provider = self.context.get_provider_by_id(wanted_id)
            except Exception:
                provider = None

        if provider is None and hasattr(self.context, "get_all_rerank_providers"):
            try:
                providers = self.context.get_all_rerank_providers() or []
            except Exception:
                providers = []
            for p in providers:
                pid = str(getattr(p, "id", "") or getattr(p, "provider_id", "") or "")
                if pid == wanted_id:
                    provider = p
                    break

        if provider is None:
            return None, wanted_id
        return provider, wanted_id

    async def _embed_text(self, provider: Any, text: str) -> list[float]:
        if hasattr(provider, "get_embedding"):
            vec = await asyncio.wait_for(provider.get_embedding(text), timeout=8.0)
            return [float(x) for x in vec]
        if hasattr(provider, "get_embeddings"):
            vecs = await asyncio.wait_for(provider.get_embeddings([text]), timeout=8.0)
            if vecs and vecs[0]:
                return [float(x) for x in vecs[0]]
        raise RuntimeError("Embedding provider has neither get_embedding nor get_embeddings")

    async def embed_photo_now(self, photo_id: int) -> bool:
        """Compute and persist embedding for one saved photo."""
        row = await self.db.get_photo(photo_id)
        if not row or row.get("status") != "saved":
            return False

        provider, model_name = self._resolve_embedding_provider()
        if provider is None:
            await self.db.update_embedding(
                photo_id=photo_id,
                embedding_blob=None,
                embedding_model="",
                embedding_status="none",
            )
            return False

        tz = self.get_timezone(umo=row.get("session_id"))
        card = build_memory_card(row, tz=tz)
        if not card:
            await self.db.update_embedding(
                photo_id=photo_id,
                embedding_blob=None,
                embedding_model=model_name,
                embedding_status="none",
            )
            return False

        try:
            vec = await self._embed_text(provider, card)
            blob = pack_embedding(vec)
            await self.db.update_embedding(
                photo_id=photo_id,
                embedding_blob=blob,
                embedding_model=model_name,
                embedding_status="ready",
            )
            return True
        except Exception as exc:
            logger.warning("Embedding failed for p_%s: %s", photo_id, exc)
            await self.db.update_embedding(
                photo_id=photo_id,
                embedding_blob=None,
                embedding_model=model_name,
                embedding_status="failed",
            )
            return False

    def schedule_embedding(self, photo_id: int) -> None:
        """Schedule background embedding generation without blocking caller."""
        provider, _ = self._resolve_embedding_provider()
        if provider is None:
            return

        async def _worker() -> None:
            try:
                await self.embed_photo_now(photo_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background embedding task failed for p_%s: %s", photo_id, exc)

        self._track_task(_worker(), name=f"album_embed_{photo_id}")

    def get_reindex_state(self) -> dict[str, Any]:
        """Return a snapshot of background reindex progress."""
        return dict(self._reindex_state)

    async def start_reindex(self, *, force: bool = False, photo_id: int | None = None) -> dict[str, Any]:
        """Start background reindexing for one photo or all missing/failed photos."""
        if photo_id is not None:
            ok = await self.embed_photo_now(photo_id)
            return {"mode": "single", "photo_id": format_photo_id(photo_id), "ok": ok}

        if self._reindex_task is not None and not self._reindex_task.done():
            return {"started": False, "state": self.get_reindex_state()}

        targets = await self.db.list_pending_embeddings(force=force)
        provider, _ = self._resolve_embedding_provider()
        if provider is None:
            return {
                "started": False,
                "reason": "no_embedding_provider",
                "state": self.get_reindex_state(),
            }

        self._reindex_state = {
            "running": True,
            "total": len(targets),
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "finished_at": None,
            "last_error": "",
        }

        async def _runner() -> None:
            try:
                for row in targets:
                    pid = int(row["id"])
                    ok = await self.embed_photo_now(pid)
                    self._reindex_state["processed"] += 1
                    if ok:
                        self._reindex_state["succeeded"] += 1
                    else:
                        self._reindex_state["failed"] += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background reindex failed: %s", exc)
                self._reindex_state["last_error"] = str(exc)
            finally:
                self._reindex_state["running"] = False
                self._reindex_state["finished_at"] = datetime.now(timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )

        self._reindex_task = self._track_task(_runner(), name="album_reindex_all")
        return {"started": True, "state": self.get_reindex_state()}

    async def search_photos(
        self,
        *,
        session_id: str | None,
        query: str,
        limit: int = 5,
        enable_rerank: bool | None = None,
        filter_irrelevant: bool = True,
    ) -> dict[str, Any]:
        """Run two-stage hybrid search (keyword + vector + time boost -> optional rerank)."""
        t0 = time.perf_counter()
        safe_limit = max(1, min(30, int(limit)))
        clean_query = (query or "").strip()
        tz = self.get_timezone(umo=session_id)
        now_local = datetime.now(tz)

        rows = await self.db.list_saved_for_search(session_id=session_id)
        if not rows:
            return {
                "items": [],
                "query": clean_query,
                "embedding_used": False,
                "rerank_used": False,
                "degraded_reason": "",
                "filtered_out_count": 0,
                "coarse_ms": 0.0,
                "rerank_ms": 0.0,
                "total_ms": 0.0,
            }

        if clean_query.lower() in _RECENT_QUERIES:
            top_rows = rows[:safe_limit]
            items = []
            for r in top_rows:
                item = {k: v for k, v in r.items() if k != "embedding"}
                item["scores"] = {
                    "keyword_score": 1.0,
                    "vector_score": None,
                    "coarse_score": 1.0,
                    "rerank_score": None,
                    "final_score": 1.0,
                }
                items.append(item)
            total_ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "items": items,
                "query": clean_query,
                "embedding_used": False,
                "rerank_used": False,
                "degraded_reason": "",
                "filtered_out_count": 0,
                "coarse_ms": total_ms,
                "rerank_ms": 0.0,
                "total_ms": total_ms,
            }

        time_range, semantic_q = _parse_relative_time_range(clean_query, now_local)
        if time_range is not None and not semantic_q:
            t_start, t_end = time_range
            matched: list[dict[str, Any]] = []
            for r in rows:
                local_dt = _parse_iso_to_local(r.get("saved_at") or r.get("created_at"), tz=tz)
                if local_dt is not None and t_start <= local_dt <= t_end:
                    item = {k: v for k, v in r.items() if k != "embedding"}
                    item["scores"] = {
                        "keyword_score": 1.0,
                        "vector_score": None,
                        "coarse_score": 1.0,
                        "rerank_score": None,
                        "final_score": 1.0,
                    }
                    matched.append(item)
            total_ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "items": matched[:safe_limit],
                "query": clean_query,
                "embedding_used": False,
                "rerank_used": False,
                "degraded_reason": "",
                "filtered_out_count": max(0, len(rows) - len(matched)),
                "coarse_ms": total_ms,
                "rerank_ms": 0.0,
                "total_ms": total_ms,
            }

        # Stage 1: Coarse ranking (Keyword + optional Embedding cosine similarity + Time boost)
        emb_provider, _ = self._resolve_embedding_provider()
        query_vec: list[float] | None = None
        embedding_used = False
        degraded_reason = ""
        search_text = semantic_q or clean_query

        has_any_blob = any(bool(r.get("embedding")) for r in rows)
        if emb_provider is not None and has_any_blob:
            try:
                query_vec = await self._embed_text(emb_provider, clean_query)
                embedding_used = True
            except Exception as exc:
                logger.warning("Query embedding failed, degrading to keyword search: %s", exc)
                degraded_reason = f"embedding_fallback: {exc}"

        vec_scores: list[float]
        if embedding_used and query_vec is not None:
            blobs = [r.get("embedding") for r in rows]
            vec_scores = await asyncio.to_thread(_batch_cosine_scores_sync, query_vec, blobs)
        else:
            vec_scores = [0.0] * len(rows)

        scored: list[tuple[float, dict[str, Any]]] = []
        filtered_out_count = 0
        for idx, row in enumerate(rows):
            kw = _keyword_score(search_text, row, tz=tz)
            time_boost = 0.0
            if time_range is not None:
                local_dt = _parse_iso_to_local(row.get("saved_at") or row.get("created_at"), tz=tz)
                if local_dt is not None and time_range[0] <= local_dt <= time_range[1]:
                    time_boost = 0.28

            has_blob = bool(row.get("embedding"))
            if embedding_used and has_blob:
                vec = vec_scores[idx]
                coarse = min(1.0, (0.72 * vec + 0.28 * kw) + time_boost)
            else:
                vec = None  # type: ignore[assignment]
                coarse = min(1.0, kw + time_boost)

            if filter_irrelevant:
                if embedding_used and has_blob:
                    if kw <= 0.0 and time_boost <= 0.0 and (vec is None or vec < 0.28):
                        filtered_out_count += 1
                        continue
                else:
                    if kw <= 0.0 and time_boost <= 0.0:
                        filtered_out_count += 1
                        continue

            item = {k: v for k, v in row.items() if k != "embedding"}
            item["scores"] = {
                "keyword_score": round(kw, 4),
                "vector_score": round(vec, 4) if vec is not None else None,
                "coarse_score": round(coarse, 4),
                "rerank_score": None,
                "final_score": round(coarse, 4),
            }
            item["_time_boost"] = time_boost
            scored.append((coarse, item))

        scored.sort(
            key=lambda pair: (
                pair[0],
                str(pair[1].get("saved_at") or pair[1].get("created_at") or ""),
                int(pair[1].get("id") or 0),
            ),
            reverse=True,
        )

        try:
            top_k = max(safe_limit, int(self._cfg().get("rerank_top_k", 15)))
        except (TypeError, ValueError):
            top_k = max(safe_limit, 15)
        candidates = [pair[1] for pair in scored[:top_k]]
        coarse_ms = round((time.perf_counter() - t0) * 1000, 2)

        # Stage 2: Optional Rerank
        rerank_used = False
        rerank_ms = 0.0
        rerank_provider, rerank_id = self._resolve_rerank_provider()
        should_rerank = (
            enable_rerank is not False
            and rerank_provider is not None
            and len(candidates) > 1
        )

        if should_rerank:
            t_rr = time.perf_counter()
            docs = [build_memory_card(c, tz=tz) for c in candidates]
            try:
                rr_results = await asyncio.wait_for(
                    rerank_provider.rerank(query=clean_query, documents=docs, top_n=safe_limit),
                    timeout=6.0,
                )
                rerank_ms = round((time.perf_counter() - t_rr) * 1000, 2)
                if rr_results:
                    reranked_items: list[dict[str, Any]] = []
                    used_indices: set[int] = set()
                    for res in rr_results:
                        if isinstance(res, dict):
                            r_idx = res.get("index")
                            r_score = res.get("relevance_score", res.get("score", 0.0))
                        else:
                            r_idx = getattr(res, "index", None)
                            r_score = getattr(res, "relevance_score", getattr(res, "score", 0.0))
                        if r_idx is None:
                            continue
                        r_idx_int = int(r_idx)
                        if 0 <= r_idx_int < len(candidates) and r_idx_int not in used_indices:
                            used_indices.add(r_idx_int)
                            cand = candidates[r_idx_int]
                            score_val = round(float(r_score), 4)
                            cand["scores"]["rerank_score"] = score_val
                            cand["scores"]["final_score"] = score_val
                            if filter_irrelevant:
                                kw_val = cand["scores"]["keyword_score"]
                                vec_val = cand["scores"]["vector_score"] or 0.0
                                t_boost = float(cand.get("_time_boost") or 0.0)
                                if score_val < 0.08 and kw_val <= 0.0 and t_boost <= 0.0 and vec_val < 0.35:
                                    filtered_out_count += 1
                                    continue
                            reranked_items.append(cand)
                    if reranked_items:
                        for idx, cand in enumerate(candidates):
                            if idx not in used_indices and len(reranked_items) < safe_limit:
                                reranked_items.append(cand)
                    candidates = reranked_items
                    rerank_used = True
                    logger.debug(
                        "Rerank (%s) applied on %d candidates in %.1fms",
                        rerank_id,
                        len(docs),
                        rerank_ms,
                    )
            except Exception as exc:
                rerank_ms = round((time.perf_counter() - t_rr) * 1000, 2)
                logger.warning("Rerank (%s) failed or timed out, falling back to coarse order: %s", rerank_id, exc)
                degraded_reason = (
                    f"{degraded_reason}; rerank_fallback: {exc}".strip("; ")
                    if degraded_reason
                    else f"rerank_fallback: {exc}"
                )

        final_items = candidates[:safe_limit]
        for item in final_items:
            item.pop("_time_boost", None)
        total_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "items": final_items,
            "query": clean_query,
            "embedding_used": embedding_used,
            "rerank_used": rerank_used,
            "degraded_reason": degraded_reason,
            "filtered_out_count": filtered_out_count,
            "coarse_ms": coarse_ms,
            "rerank_ms": rerank_ms,
            "total_ms": total_ms,
        }

    async def cancel_all(self) -> None:
        """Cancel and await all tracked background embedding/reindex tasks."""
        tasks = list(self._bg_tasks)
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._bg_tasks.clear()
        self._reindex_state["running"] = False
