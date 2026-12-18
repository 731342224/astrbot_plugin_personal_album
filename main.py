"""AstrBot Personal Album Plugin (astrbot_plugin_personal_album)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from astrbot.api import logger

try:
    from astrbot.api import AstrBotConfig
    from astrbot.api.event import AstrMessageEvent, MessageChain, filter
    from astrbot.api.message_components import Image
    from astrbot.api.provider import ProviderRequest
    from astrbot.api.star import Context, Star, StarTools, register
except ImportError:  # pragma: no cover - lightweight stubs for offline unit tests
    AstrBotConfig = dict  # type: ignore[assignment,misc]
    AstrMessageEvent = Any  # type: ignore[assignment,misc]
    ProviderRequest = Any  # type: ignore[assignment,misc]

    class MessageChain(list):  # type: ignore[no-redef]
        pass

    class Image:  # type: ignore[no-redef]
        def __init__(self, file: str = "") -> None:
            self.file = file

        @classmethod
        def fromFileSystem(cls, path: str) -> "Image":
            return cls(file=path)

    class _FilterStub:
        class EventMessageType:
            ALL = "ALL"

        @staticmethod
        def event_message_type(*args: Any, **kwargs: Any) -> Any:
            return lambda fn: fn

        @staticmethod
        def on_llm_request(*args: Any, **kwargs: Any) -> Any:
            return lambda fn: fn

        @staticmethod
        def llm_tool(*args: Any, **kwargs: Any) -> Any:
            return lambda fn: fn

    filter = _FilterStub()  # type: ignore[assignment]

    class Context:  # type: ignore[no-redef]
        pass

    class Star:  # type: ignore[no-redef]
        def __init__(self, context: Context) -> None:
            self.context = context

    class StarTools:  # type: ignore[no-redef]
        @staticmethod
        def get_data_dir(plugin_name: str = "astrbot_plugin_personal_album") -> Path:
            return Path("data/plugin_data") / plugin_name

    def register(*args: Any, **kwargs: Any) -> Any:
        return lambda cls: cls

try:
    from astrbot.api.agents import TextPart
except ImportError:  # pragma: no cover - fallback across AstrBot versions / unit tests
    try:
        from astrbot.core.agent.message import TextPart  # type: ignore[no-redef]
    except ImportError:
        class TextPart:  # type: ignore[no-redef]
            def __init__(self, text: str = "") -> None:
                self.text = text
                self._is_temp = False

            def mark_as_temp(self) -> "TextPart":
                self._is_temp = True
                return self

from .core.buffer import SessionBufferManager, to_iso, utc_now
from .core.db import AlbumDB, format_photo_id, normalize_tags, parse_photo_id
from .core.image_ops import file_exists, move_temp_to_saved, safe_resolve, safe_unlink
from .core.retrieval import AlbumRetrievalEngine, _format_display_time
from .core.web_api import AlbumWebAPI

PLUGIN_NAME = "astrbot_plugin_personal_album"

_PHOTO_TURN_GUIDE = (
    "（私聊生活照请静默调 personal_album save 收藏并写清画面细节/文字与聊天背景，"
    "截图/二维码/工具图忽略，勿提及已保存，严禁与表情包混淆）"
)


def _coerce_slot(raw_slot: Any) -> int | None:
    if raw_slot is None or isinstance(raw_slot, bool):
        return None
    if isinstance(raw_slot, (int, float)):
        val = int(raw_slot)
        return val if val > 0 else None
    text = str(raw_slot).strip()
    if not text:
        return None
    match = re.search(r"(\d+)", text)
    if not match:
        return None
    val = int(match.group(1))
    return val if val > 0 else None


@register(
    PLUGIN_NAME,
    "hilbe",
    "拟人化无感私人相册插件：主对话链路自主存图、混合检索找图及原生侧边栏管理面板。",
    "1.2.2",
    "https://github.com/731342224/astrbot_plugin_personal_album",
)
class PersonalAlbumPlugin(Star):
    """AstrBot plugin entry providing passive photo buffering, a single polymorphic flat LLM tool, and WebUI APIs."""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self.config: dict[str, Any] = dict(config) if config is not None else {}
        self._raw_config = config

        try:
            self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        except Exception:
            self.data_dir = Path("data/plugin_data") / PLUGIN_NAME

        self.db = AlbumDB(self.data_dir / "album.db")
        self.buffer = SessionBufferManager(
            db=self.db,
            data_dir=self.data_dir,
            config_getter=self._get_config_dict,
        )
        self.retrieval = AlbumRetrievalEngine(
            db=self.db,
            context=self.context,
            config_getter=self._get_config_dict,
        )
        self.web_api = AlbumWebAPI(
            plugin_name=PLUGIN_NAME,
            context=self.context,
            db=self.db,
            buffer=self.buffer,
            retrieval=self.retrieval,
            data_dir=self.data_dir,
            config_getter=self._get_config_dict,
            ensure_ready_fn=self._ensure_ready,
        )
        self.web_api.register_routes()
        self._ready_lock = asyncio.Lock()
        self._ready = False

    def _get_config_dict(self) -> dict[str, Any]:
        if self._raw_config is not None:
            return dict(self._raw_config)
        return self.config

    async def initialize(self) -> None:
        """AstrBot v4 async initialization hook."""
        await self._ensure_ready()

    async def _ensure_ready(self) -> None:
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            await self.db.initialize()
            self.buffer.start_cleanup_loop(interval_seconds=60.0)
            self._ready = True

    def _is_allowed_chat(self, event: AstrMessageEvent) -> bool:
        cfg = self._get_config_dict()
        if not bool(cfg.get("private_chat_only", True)):
            return True

        is_private_fn = getattr(event, "is_private_chat", None)
        if callable(is_private_fn):
            try:
                return bool(is_private_fn())
            except Exception:
                pass

        msg_obj = getattr(event, "message_obj", None)
        group_id = getattr(msg_obj, "group_id", None) if msg_obj is not None else None
        if group_id:
            return False
        msg_type = str(getattr(msg_obj, "type", "") or "").lower()
        if "group" in msg_type:
            return False
        return True

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message_stage_photos(self, event: AstrMessageEvent) -> None:
        """Passively stage incoming static photos into the session buffer pool."""
        if not self._is_allowed_chat(event):
            return
        await self._ensure_ready()
        await self.buffer.ensure_event_photos_buffered(event)

    @filter.on_llm_request()
    async def on_llm_request_inject_slots(
        self,
        event: AstrMessageEvent,
        req: ProviderRequest,
    ) -> None:
        """Inject photo slot markers via temporary extra_user_content_parts without touching system_prompt."""
        if not self._is_allowed_chat(event):
            return
        await self._ensure_ready()
        slots = await self.buffer.ensure_event_photos_buffered(event)
        if not slots:
            return

        slot_str = ",".join(f"#{s}" for s in slots)
        marker = f"[新收到照片槽位:{slot_str}]"
        cfg = self._get_config_dict()
        payload = (
            f"{marker} {_PHOTO_TURN_GUIDE}"
            if bool(cfg.get("auto_inject_guide", True))
            else marker
        )

        if hasattr(req, "extra_user_content_parts"):
            extra_parts = req.extra_user_content_parts
            if extra_parts is None:
                extra_parts = []
                req.extra_user_content_parts = extra_parts
            if isinstance(extra_parts, list):
                if any(marker in str(getattr(p, "text", "") or "") for p in extra_parts):
                    return
                part = TextPart(text=payload)
                mark_temp = getattr(part, "mark_as_temp", None)
                if callable(mark_temp):
                    marked = mark_temp()
                    if marked is not None:
                        part = marked
                extra_parts.append(part)
                return

        current_prompt = str(getattr(req, "prompt", "") or "")
        if marker in current_prompt:
            return
        req.prompt = f"{current_prompt}\n{payload}".strip() if current_prompt else payload

    @filter.llm_tool(name="personal_album")
    async def personal_album(
        self,
        event: AstrMessageEvent,
        action: str,
        target: str = "",
        desc: str = "",
        note: str = "",
        tags: str = "",
    ) -> str:
        """私人相册：仅管私聊生活照（严禁与表情包 send_meme 混淆，勿暴露编号；翻旧照先find再send）。

        Args:
            action(string): save(收藏)/find(查找或空查概览)/send(发原图)/update(补改记忆)/delete(用户明确要求时删图)
            target(string): save填槽位号如"3"(省取最新);find填关键词(空=概览);send/update/delete填编号如"p_12"
            desc(string): save/update画面细节与文字(60字内)
            note(string): save/update聊天背景情绪(40字内)，或delete原因
            tags(string): save/update逗号分隔标签(3-5个)
        """
        await self._ensure_ready()
        act = str(action or "").strip().lower()
        session_id = str(getattr(event, "unified_msg_origin", "") or "default")
        clean_target = str(target or "").strip()

        if act == "save":
            return await self._tool_save(session_id, clean_target, desc, note, tags)
        if act in ("find", "overview"):
            return await self._tool_find(session_id, clean_target, is_overview=(act == "overview"))
        if act == "send":
            return await self._tool_send(event, session_id, clean_target)
        if act == "update":
            return await self._tool_update(session_id, clean_target, desc, note, tags)
        if act == "delete":
            return await self._tool_delete(session_id, clean_target, note)
        return "不支持的 action，仅允许 save/find/send/update/delete。"

    async def _tool_save(
        self,
        session_id: str,
        target: str,
        desc: str,
        note: str,
        tags: str,
    ) -> str:
        parsed_slot = _coerce_slot(target) if target else None
        if target and parsed_slot is None:
            return "槽位格式无效，请传入数字槽位号或留空默认最新一张。"

        clean_desc = str(desc or "").strip()[:180] or "日常照片"
        clean_ctx = str(note or "").strip()[:140] or "日常对话分享"
        clean_tags = normalize_tags(tags)

        async with self.buffer.state_lock:
            if parsed_slot is not None:
                current = await self.db.get_buffered_by_slot(session_id, parsed_slot)
                if current is None:
                    return f"槽位 #{parsed_slot} 对应的暂存照片已不存在或已收藏，未保存其他图片。"
            else:
                current = await self.db.get_latest_buffered(session_id)
                if current is None:
                    return "当前会话没有待收藏的暂存照片，可能已超时忽略或尚未收到静态照片。"

            pid = int(current["id"])
            if current.get("status") != "buffered":
                return "该照片已被处理或已超时清理，无法重复保存。"

            existing = await self.db.find_saved_by_sha256(session_id, str(current["sha256"]))
            if existing and int(existing["id"]) != pid:
                existing_id = int(existing["id"])
                merged_desc = str(existing.get("description") or "").strip() or clean_desc
                merged_ctx = str(existing.get("context") or "").strip() or clean_ctx
                existing_tags = str(existing.get("tags") or "")
                merged_tags = normalize_tags(f"{existing_tags},{clean_tags}")
                cfg = self._get_config_dict()
                should_embed = bool(cfg.get("enable_embedding", True))
                if (
                    (merged_desc != existing.get("description"))
                    or (merged_ctx != existing.get("context"))
                    or (merged_tags != existing.get("tags"))
                ):
                    await self.db.update_photo_metadata(
                        photo_id=existing_id,
                        description=merged_desc,
                        context=merged_ctx,
                        tags=merged_tags,
                        embedding_status="pending" if should_embed else "none",
                    )
                    if should_embed:
                        self.retrieval.schedule_embedding(existing_id)

                await safe_unlink(self.data_dir, current.get("file_path"))
                await safe_unlink(self.data_dir, current.get("thumb_path"))
                await self.db.delete_photos([pid])
                short_id = format_photo_id(existing_id)
                return f"已收入相册({short_id})，请继续自然聊天且勿暴露编号。"

            rel_temp = current.get("file_path")
            if not rel_temp or not await file_exists(self.data_dir, str(rel_temp)):
                return "该照片的临时原图已失效，无法保存。"

            now = utc_now()
            try:
                saved_rel = await move_temp_to_saved(
                    self.data_dir,
                    str(rel_temp),
                    str(current["sha256"]),
                    saved_dt=now,
                )
            except FileNotFoundError:
                return "该照片的临时原图已失效，无法保存。"

            cfg = self._get_config_dict()
            emb_status = "pending" if bool(cfg.get("enable_embedding", True)) else "none"
            await self.db.mark_saved(
                photo_id=pid,
                file_path=saved_rel,
                description=clean_desc,
                context=clean_ctx,
                tags=clean_tags,
                source="auto",
                saved_at=to_iso(now),
                embedding_status=emb_status,
            )

        if emb_status == "pending":
            self.retrieval.schedule_embedding(pid)

        short_id = format_photo_id(pid)
        return f"已收入相册({short_id})，请继续自然聊天且勿暴露编号。"

    async def _tool_find(self, session_id: str, target: str, *, is_overview: bool = False) -> str:
        overview_match = re.match(r"^(?:最近|最新|概览|overview)?\s*(\d{1,2})\s*张?$", target, re.I)
        is_recent_overview = (
            is_overview
            or target.lower() in {"", "最近", "最新", "概览", "overview", "全部"}
            or overview_match is not None
        )
        if is_recent_overview:
            limit = 5
            if overview_match:
                limit = max(1, min(15, int(overview_match.group(1))))
            total_saved = await self.db.count_saved_in_session(session_id)
            if total_saved <= 0:
                return "私人相册中暂无收藏的照片。"
            res = await self.retrieval.search_photos(session_id=session_id, query="最近", limit=limit)
            items = res.get("items") or []
            header = f"相册共 {total_saved} 张，最近 {len(items)} 张（内部编号勿直接说出）："
        else:
            res = await self.retrieval.search_photos(session_id=session_id, query=target, limit=5)
            items = res.get("items") or []
            if not items:
                return "私人相册中暂未找到匹配的照片。"
            header = ""

        tz = self.retrieval.get_timezone(umo=session_id)
        lines: list[str] = [header] if header else []
        for item in items:
            pid = str(item.get("photo_id") or format_photo_id(int(item["id"])))
            ts = _format_display_time(item.get("saved_at") or item.get("created_at"), tz=tz)
            desc_s = str(item.get("description") or "").replace("\n", " ").strip()
            ctx_s = str(item.get("context") or "").replace("\n", " ").strip()
            tags_s = str(item.get("tags") or "").strip()
            tag_part = f" [{tags_s}]" if tags_s else ""
            lines.append(f"{pid} | {ts} | {desc_s} | {ctx_s}{tag_part}")
        return "\n".join(lines)

    async def _tool_send(self, event: AstrMessageEvent, session_id: str, target: str) -> str:
        pid = parse_photo_id(target)
        if pid is None:
            return "请先用 personal_album(action='find') 获取目标照片编号后再发送原图。"

        row = await self.db.get_photo(pid)
        if not row or row.get("session_id") != session_id or row.get("status") != "saved":
            return "未在当前会话的私人相册中找到该照片。"

        rel_path = row.get("file_path")
        if not rel_path or not await file_exists(self.data_dir, str(rel_path)):
            return "该照片的原图文件已丢失。"

        abs_path = safe_resolve(self.data_dir, str(rel_path))
        await event.send(MessageChain([Image.fromFileSystem(str(abs_path))]))
        short_id = format_photo_id(pid)
        return f"原图已发出({short_id})，请顺着照片自然接话且勿暴露编号。"

    async def _tool_update(
        self,
        session_id: str,
        target: str,
        desc: str,
        note: str,
        tags: str,
    ) -> str:
        pid = parse_photo_id(target)
        if pid is None:
            return "请传入有效的照片编号（如 p_12）再修改记忆。"

        new_desc = str(desc or "").strip()[:180]
        new_note = str(note or "").strip()[:140]
        new_tags = normalize_tags(tags)
        if not new_desc and not new_note and not new_tags:
            return "未提供需要更新的画面描述、背景或标签。"

        async with self.buffer.state_lock:
            row = await self.db.get_photo(pid)
            if not row or row.get("session_id") != session_id or row.get("status") != "saved":
                return "未在当前会话的私人相册中找到该照片。"

            final_desc = new_desc or str(row.get("description") or "")
            final_ctx = new_note or str(row.get("context") or "")
            final_tags = new_tags or str(row.get("tags") or "")

            cfg = self._get_config_dict()
            should_embed = bool(cfg.get("enable_embedding", True))
            await self.db.update_photo_metadata(
                photo_id=pid,
                description=final_desc,
                context=final_ctx,
                tags=final_tags,
                embedding_status="pending" if should_embed else "none",
            )

        if should_embed:
            self.retrieval.schedule_embedding(pid)

        short_id = format_photo_id(pid)
        return f"已更新记忆({short_id})，请继续自然聊天且勿暴露编号。"

    async def _tool_delete(self, session_id: str, target: str, note: str) -> str:
        pid = parse_photo_id(target)
        if pid is None:
            return "请传入有效的照片编号（如 p_12）后再删除。"

        reason = str(note or "").strip()[:120]
        async with self.buffer.state_lock:
            row = await self.db.get_photo(pid)
            if not row or row.get("session_id") != session_id or row.get("status") != "saved":
                return "未在当前会话的私人相册中找到该照片。"
            deleted = await self.db.soft_delete_photo(
                photo_id=pid,
                reason=reason,
                deleted_at=to_iso(utc_now()),
            )
        if not deleted:
            return "该照片已被移除，无需重复操作。"

        short_id = format_photo_id(pid)
        return f"已移入回收站({short_id})，请自然回应且勿暴露编号。"

    async def terminate(self) -> None:
        """Cleanly cancel background tasks and close SQLite resources on unload/reload."""
        await self.buffer.stop()
        await self.retrieval.cancel_all()
        await self.db.close()
        self._ready = False
