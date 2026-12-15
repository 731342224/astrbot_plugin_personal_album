"""Backend Web API endpoints for the AstrBot Plugin Views control panel."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from astrbot.api import logger

try:
    from astrbot.api.web import error_response, file_response, json_response, request
except ImportError:  # pragma: no cover - fallback for standalone unit tests
    request = None  # type: ignore[assignment]

    def json_response(data: Any, status_code: int = 200) -> dict[str, Any]:
        return {"status": status_code, "data": data}

    def error_response(message: str, status_code: int = 400, **extra: Any) -> dict[str, Any]:
        return {"status": status_code, "error": message, **extra}

    def file_response(path: str | Path, filename: str | None = None, content_type: str | None = None) -> dict[str, Any]:
        return {
            "status": 200,
            "file_path": str(path),
            "filename": filename,
            "content_type": content_type,
        }

from .buffer import SessionBufferManager, to_iso, utc_now
from .db import AlbumDB, format_photo_id, normalize_tags, parse_photo_id
from .image_ops import (
    ImageRejectedError,
    compute_disk_usage_mb,
    file_exists,
    guess_image_mime,
    inspect_and_stage_image,
    move_temp_to_saved,
    read_file_data_url,
    safe_resolve,
    safe_unlink,
)
from .retrieval import AlbumRetrievalEngine


def _safe_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


class AlbumWebAPI:
    """Registers and handles REST/Bridge endpoints for the Personal Album UI."""

    def __init__(
        self,
        *,
        plugin_name: str,
        context: Any,
        db: AlbumDB,
        buffer: SessionBufferManager,
        retrieval: AlbumRetrievalEngine,
        data_dir: Path,
        config_getter: Callable[[], dict[str, Any]],
        ensure_ready_fn: Callable[[], Any],
        web_runtime: Any | None = None,
    ) -> None:
        self.plugin_name = plugin_name
        self.context = context
        self.db = db
        self.buffer = buffer
        self.retrieval = retrieval
        self.data_dir = Path(data_dir)
        self._get_config = config_getter
        self._ensure_ready = ensure_ready_fn
        self._web = web_runtime

    def _req(self) -> Any:
        if self._web is not None and hasattr(self._web, "request"):
            return self._web.request
        return request

    def _json(self, data: Any, status_code: int = 200) -> Any:
        if self._web is not None and hasattr(self._web, "json_response"):
            return self._web.json_response(data, status_code=status_code)
        try:
            return json_response(data, status_code=status_code)
        except TypeError:
            return json_response(data)

    def _error(self, message: str, status_code: int = 400) -> Any:
        if self._web is not None and hasattr(self._web, "error_response"):
            return self._web.error_response(message, status_code=status_code)
        return error_response(message, status_code=status_code)

    def _file(
        self,
        path: Path,
        filename: str | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        if self._web is not None and hasattr(self._web, "file_response"):
            try:
                return self._web.file_response(
                    path,
                    filename=filename,
                    content_type=content_type,
                    headers=headers,
                )
            except TypeError:
                return self._web.file_response(path, filename=filename, content_type=content_type)
        try:
            return file_response(path, filename=filename, content_type=content_type, headers=headers)
        except TypeError:
            return file_response(path, filename=filename, content_type=content_type)

    def _check_write_auth(self) -> Any | None:
        req = self._req()
        if req is not None and hasattr(req, "username"):
            if not str(req.username or "").strip():
                return self._error("Unauthorized", status_code=401)
        return None

    def register_routes(self) -> None:
        """Mount all plugin web endpoints onto AstrBot's WebUI API router."""
        register = getattr(self.context, "register_web_api", None)
        if not callable(register):
            logger.warning("context.register_web_api unavailable; skipping Web API registration")
            return

        prefix = f"/{self.plugin_name}"
        routes: list[tuple[str, Any, list[str], str]] = [
            (f"{prefix}/stats", self.get_stats, ["GET"], "Get personal album stats"),
            (f"{prefix}/photos", self.list_photos, ["GET"], "List personal album photos"),
            (f"{prefix}/photos/search_debug", self.search_debug, ["POST"], "Debug hybrid photo retrieval"),
            (f"{prefix}/photos/upload", self.upload_photo, ["POST"], "Manually upload photo into album"),
            (f"{prefix}/photos/<photo_id>/promote", self.promote_photo, ["POST"], "Promote buffered photo to saved"),
            (f"{prefix}/photos/<photo_id>/restore", self.restore_photo, ["POST"], "Restore soft-deleted photo"),
            (f"{prefix}/photos/<photo_id>/update", self.update_photo, ["POST"], "Update photo description/context/tags"),
            (f"{prefix}/photos/batch_delete", self.batch_delete, ["POST"], "Batch delete photos"),
            (f"{prefix}/reindex", self.reindex, ["GET", "POST"], "Rebuild missing embeddings or poll status"),
            (f"{prefix}/cleanup", self.trigger_cleanup, ["POST"], "Run expired buffer cleanup immediately"),
            (f"{prefix}/media/thumb/<photo_id>", self.get_thumb_media, ["GET"], "Fetch thumbnail media"),
            (f"{prefix}/media/original/<photo_id>", self.get_original_media, ["GET"], "Fetch original photo media"),
        ]
        for route, handler, methods, desc in routes:
            register(route, handler, methods, desc)

    async def get_stats(self) -> Any:
        await self._ensure_ready()
        active_model = self.retrieval.get_active_embedding_model()
        stats = await self.db.get_stats(current_embedding_model=active_model)
        disk = await compute_disk_usage_mb(self.data_dir)
        cfg = self._get_config() or {}
        stats["disk"] = disk
        stats["config"] = {
            "private_chat_only": bool(cfg.get("private_chat_only", True)),
            "auto_inject_guide": bool(cfg.get("auto_inject_guide", True)),
            "temp_ttl_minutes": _safe_int(cfg.get("temp_ttl_minutes", 30), 30),
            "ignored_retention_days": _safe_int(cfg.get("ignored_retention_days", 7), 7),
            "max_image_mb": _safe_int(cfg.get("max_image_mb", 20), 20),
            "enable_embedding": bool(cfg.get("enable_embedding", True)),
            "rerank_enabled": bool(str(cfg.get("rerank_provider_id") or "").strip()),
            "rerank_provider_id": str(cfg.get("rerank_provider_id") or "").strip(),
        }
        stats["reindex"] = self.retrieval.get_reindex_state()
        return self._json(stats)

    async def list_photos(self) -> Any:
        await self._ensure_ready()
        req = self._req()
        qobj = getattr(req, "query", {}) or {}
        status = str(qobj.get("status", "saved") or "saved")
        if status not in ("saved", "buffered", "ignored", "deleted", "all"):
            return self._error("Invalid status filter", status_code=400)

        session_id = str(qobj.get("session_id", "") or "").strip() or None
        tag = str(qobj.get("tag", "") or "").strip() or None
        date_from = str(qobj.get("date_from", "") or "").strip() or None
        date_to = str(qobj.get("date_to", "") or "").strip() or None
        q = str(qobj.get("q", "") or "").strip() or None
        page = max(1, _safe_int(qobj.get("page", 1), 1))
        page_size = max(1, min(200, _safe_int(qobj.get("page_size", 60), 60)))

        items, total = await self.db.query_photos(
            status=status,
            session_id=session_id,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
            q=q,
            page=page,
            page_size=page_size,
        )
        return self._json(
            {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "has_more": page * page_size < total,
            }
        )

    async def search_debug(self) -> Any:
        await self._ensure_ready()
        req = self._req()
        payload = await req.json(default={})
        if not isinstance(payload, dict):
            return self._error("Invalid JSON payload", status_code=400)

        query = str(payload.get("query") or "").strip()
        session_id = str(payload.get("session_id") or "").strip() or None
        limit = max(1, min(30, _safe_int(payload.get("limit", 12), 12)))
        enable_rerank = payload.get("enable_rerank", None)
        if enable_rerank is not None:
            enable_rerank = bool(enable_rerank)

        res = await self.retrieval.search_photos(
            session_id=session_id,
            query=query,
            limit=limit,
            enable_rerank=enable_rerank,
        )
        return self._json(res)

    async def promote_photo(self, photo_id: str) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        pid = parse_photo_id(photo_id)
        if pid is None:
            return self._error("Invalid photo_id", status_code=400)

        req = self._req()
        payload = await req.json(default={})
        if not isinstance(payload, dict):
            payload = {}

        async with self.buffer.state_lock:
            row = await self.db.get_photo(pid)
            if not row:
                return self._error("Photo not found", status_code=404)
            if row.get("status") == "saved":
                return self._json({"item": row, "deduplicated": False})

            rel_file = row.get("file_path")
            if not rel_file or not await file_exists(self.data_dir, rel_file):
                return self._error("Original photo file is no longer available", status_code=400)

            desc = str(payload.get("description") or row.get("description") or "手动收入私人相册的照片").strip()
            ctx = str(payload.get("context") or row.get("context") or "由用户在相册面板手动转正收藏").strip()
            tags = normalize_tags(payload.get("tags") if "tags" in payload else row.get("tags", ""))

            existing = await self.db.find_saved_by_sha256(str(row["session_id"]), str(row["sha256"]))
            if existing and int(existing["id"]) != pid:
                await safe_unlink(self.data_dir, rel_file)
                await safe_unlink(self.data_dir, row.get("thumb_path"))
                await self.db.delete_photos([pid])
                return self._json({"item": existing, "deduplicated": True})

            now = utc_now()
            try:
                saved_rel = await move_temp_to_saved(
                    self.data_dir,
                    str(rel_file),
                    str(row["sha256"]),
                    saved_dt=now,
                )
            except FileNotFoundError:
                return self._error("Original photo file is missing on disk", status_code=404)

            cfg = self._get_config() or {}
            emb_status = "pending" if bool(cfg.get("enable_embedding", True)) else "none"
            updated = await self.db.mark_saved(
                photo_id=pid,
                file_path=saved_rel,
                description=desc,
                context=ctx,
                tags=tags,
                source="manual",
                saved_at=to_iso(now),
                embedding_status=emb_status,
            )
        if emb_status == "pending":
            self.retrieval.schedule_embedding(pid)
        return self._json({"item": updated, "deduplicated": False})

    async def restore_photo(self, photo_id: str) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        pid = parse_photo_id(photo_id)
        if pid is None:
            return self._error("Invalid photo_id", status_code=400)

        async with self.buffer.state_lock:
            row = await self.db.get_photo(pid)
            if not row:
                return self._error("Photo not found", status_code=404)
            if row.get("status") == "saved":
                return self._json({"item": row})
            if row.get("status") != "deleted":
                return self._error("Only deleted photos can be restored", status_code=400)

            rel_file = row.get("file_path")
            if not rel_file or not await file_exists(self.data_dir, str(rel_file)):
                return self._error("Original photo file is missing on disk", status_code=404)

            cfg = self._get_config() or {}
            emb_status = "pending" if bool(cfg.get("enable_embedding", True)) else "none"
            restored = await self.db.restore_photo(photo_id=pid, embedding_status=emb_status)
            if not restored:
                return self._error("Photo could not be restored", status_code=409)

        if restored.get("embedding_status") == "pending":
            self.retrieval.schedule_embedding(pid)
        return self._json({"item": restored})

    async def update_photo(self, photo_id: str) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        pid = parse_photo_id(photo_id)
        if pid is None:
            return self._error("Invalid photo_id", status_code=400)

        row = await self.db.get_photo(pid)
        if not row:
            return self._error("Photo not found", status_code=404)

        req = self._req()
        payload = await req.json(default={})
        if not isinstance(payload, dict):
            return self._error("Invalid JSON payload", status_code=400)

        desc = str(
            payload["description"] if "description" in payload else row.get("description", "")
        ).strip()
        ctx = str(
            payload["context"] if "context" in payload else row.get("context", "")
        ).strip()
        tags = str(payload["tags"] if "tags" in payload else row.get("tags", "")).strip()

        cfg = self._get_config() or {}
        should_embed = row.get("status") == "saved" and bool(cfg.get("enable_embedding", True))
        emb_status = "pending" if should_embed else str(row.get("embedding_status") or "none")

        updated = await self.db.update_photo_metadata(
            photo_id=pid,
            description=desc,
            context=ctx,
            tags=tags,
            embedding_status=emb_status,
        )
        if should_embed:
            self.retrieval.schedule_embedding(pid)
        return self._json({"item": updated})

    async def batch_delete(self) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        req = self._req()
        payload = await req.json(default={})
        if not isinstance(payload, dict):
            return self._error("Invalid JSON payload", status_code=400)

        raw_ids = payload.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return self._error("Missing 'ids' list", status_code=400)

        seen_ids: set[int] = set()
        parsed_ids: list[int] = []
        for item in raw_ids:
            pid = parse_photo_id(item)
            if pid is not None and pid not in seen_ids:
                seen_ids.add(pid)
                parsed_ids.append(pid)
        if not parsed_ids:
            return self._error("No valid photo IDs provided", status_code=400)
        if len(parsed_ids) > 500:
            return self._error("Too many IDs in one batch (max 500)", status_code=400)

        deleted_rows = await self.db.delete_photos(parsed_ids)
        for row in deleted_rows:
            await safe_unlink(self.data_dir, row.get("file_path"))
            await safe_unlink(self.data_dir, row.get("thumb_path"))

        return self._json(
            {
                "deleted_count": len(deleted_rows),
                "deleted_ids": [format_photo_id(int(r["id"])) for r in deleted_rows],
            }
        )

    async def upload_photo(self) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        req = self._req()
        files_obj = await req.files()
        upload_file = None
        if files_obj:
            upload_file = files_obj.get("file") if hasattr(files_obj, "get") else None
            if upload_file is None and hasattr(files_obj, "values"):
                vals = list(files_obj.values())
                if vals:
                    upload_file = vals[0]
        if upload_file is None:
            return self._error("Missing uploaded file", status_code=400)

        form_obj = {}
        if hasattr(req, "form"):
            try:
                form_obj = await req.form() or {}
            except Exception:
                form_obj = {}

        session_id = str(form_obj.get("session_id", "") or "").strip() or "manual:webui"
        desc = str(form_obj.get("description", "") or "").strip() or "手动上传至私人相册的照片"
        ctx = str(form_obj.get("context", "") or "").strip() or "通过控制面板手动上传"
        tags = normalize_tags(str(form_obj.get("tags", "") or ""))
        orig_name = str(getattr(upload_file, "filename", "") or "upload.jpg")
        user_id = str(getattr(req, "username", "") or "webui")

        raw_bytes = await upload_file.read()
        if not raw_bytes:
            return self._error("Uploaded file is empty", status_code=400)

        cfg = self._get_config() or {}
        max_mb = max(0, _safe_int(cfg.get("max_image_mb", 20), 20))
        try:
            staged = await inspect_and_stage_image(
                source=raw_bytes,
                data_dir=self.data_dir,
                min_image_kb=0,
                orig_name=orig_name,
                max_image_mb=max_mb,
            )
        except ImageRejectedError as exc:
            return self._error(f"Unsupported or oversized image: {exc}", status_code=400)

        existing = await self.db.find_saved_by_sha256(session_id, staged.sha256)
        if existing:
            await safe_unlink(self.data_dir, staged.file_path)
            await safe_unlink(self.data_dir, staged.thumb_path)
            return self._json({"item": existing, "deduplicated": True})

        now = utc_now()
        saved_rel = await move_temp_to_saved(
            self.data_dir,
            staged.file_path,
            staged.sha256,
            saved_dt=now,
        )
        emb_status = "pending" if bool(cfg.get("enable_embedding", True)) else "none"
        item = await self.db.insert_manual_saved(
            session_id=session_id,
            user_id=user_id,
            sha256=staged.sha256,
            file_path=saved_rel,
            thumb_path=staged.thumb_path,
            width=staged.width,
            height=staged.height,
            file_size=staged.file_size,
            description=desc,
            context=ctx,
            tags=tags,
            created_at=to_iso(now),
            embedding_status=emb_status,
        )
        if emb_status == "pending":
            self.retrieval.schedule_embedding(int(item["id"]))
        return self._json({"item": item, "deduplicated": False})

    async def trigger_cleanup(self) -> Any:
        await self._ensure_ready()
        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err
        res = await self.buffer.cleanup_expired_once()
        return self._json(res)

    async def reindex(self) -> Any:
        await self._ensure_ready()
        req = self._req()
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if method == "GET":
            return self._json({"state": self.retrieval.get_reindex_state()})

        auth_err = self._check_write_auth()
        if auth_err is not None:
            return auth_err

        payload = await req.json(default={})
        if not isinstance(payload, dict):
            payload = {}

        force = bool(payload.get("force", False))
        raw_pid = payload.get("photo_id")
        pid = parse_photo_id(raw_pid) if raw_pid is not None else None
        if raw_pid is not None and pid is None:
            return self._error("Invalid photo_id", status_code=400)

        res = await self.retrieval.start_reindex(force=force, photo_id=pid)
        return self._json(res)

    async def _serve_media(self, photo_id: str, *, prefer_thumb: bool) -> Any:
        await self._ensure_ready()
        pid = parse_photo_id(photo_id)
        if pid is None:
            return self._error("Invalid photo_id", status_code=400)

        row = await self.db.get_photo(pid)
        if not row:
            return self._error("Photo not found", status_code=404)

        req = self._req()
        qobj = getattr(req, "query", {}) or {}
        encoding = str(qobj.get("encoding", "") or "").strip().lower()
        fallback_thumb = str(qobj.get("fallback_thumb", "") or "").strip() in ("1", "true")

        rel_path: str | None = None
        if prefer_thumb:
            cand_thumb = row.get("thumb_path")
            cand_file = row.get("file_path")
            if cand_thumb and await file_exists(self.data_dir, cand_thumb):
                rel_path = str(cand_thumb)
            elif cand_file and await file_exists(self.data_dir, cand_file):
                rel_path = str(cand_file)
        else:
            cand_file = row.get("file_path")
            cand_thumb = row.get("thumb_path")
            if cand_file and await file_exists(self.data_dir, cand_file):
                rel_path = str(cand_file)
            elif fallback_thumb and cand_thumb and await file_exists(self.data_dir, cand_thumb):
                rel_path = str(cand_thumb)

        if not rel_path:
            return self._error("Media file not found", status_code=404)

        mime = guess_image_mime(rel_path)
        if encoding == "data_url":
            data_url = await read_file_data_url(self.data_dir, rel_path, default_mime=mime)
            if not data_url:
                return self._error("Media file unreadable", status_code=404)
            return self._json(
                {
                    "photo_id": format_photo_id(pid),
                    "mime": mime,
                    "data_url": data_url,
                }
            )

        abs_path = safe_resolve(self.data_dir, rel_path)
        ext = abs_path.suffix or (".webp" if prefer_thumb else ".jpg")
        dl_name = f"{format_photo_id(pid)}{'_thumb' if prefer_thumb else ''}{ext}"
        headers = None
        if prefer_thumb:
            sha = str(row.get("sha256") or "")
            headers = {"Cache-Control": "public, max-age=31536000, immutable"}
            if sha:
                headers["ETag"] = f'"{sha[:16]}"'
        return self._file(abs_path, filename=dl_name, content_type=mime, headers=headers)

    async def get_thumb_media(self, photo_id: str) -> Any:
        return await self._serve_media(photo_id, prefer_thumb=True)

    async def get_original_media(self, photo_id: str) -> Any:
        return await self._serve_media(photo_id, prefer_thumb=False)
