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

from .core.buffer import SessionBufferManager, to_iso, utc_now
from .core.db import AlbumDB, format_photo_id, normalize_tags, parse_photo_id
from .core.image_ops import file_exists, move_temp_to_saved, safe_resolve, safe_unlink
from .core.retrieval import AlbumRetrievalEngine, _format_display_time
from .core.web_api import AlbumWebAPI

PLUGIN_NAME = "astrbot_plugin_personal_album"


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
    "1.1.0",
    "https://github.com/731342224/astrbot_plugin_personal_album",
)
class PersonalAlbumPlugin(Star):
    """AstrBot plugin entry providing passive photo buffering, 3 flat LLM tools, and WebUI APIs."""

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
        """Append ultra-short slot markers to user prompt only, preserving system prompt cache."""
        if not self._is_allowed_chat(event):
            return
        await self._ensure_ready()
        slots = await self.buffer.ensure_event_photos_buffered(event)
        if not slots:
            return

        slot_str = ",".join(f"#{s}" for s in slots)
        marker = f"[新收到照片槽位:{slot_str}]"
        current_prompt = str(getattr(req, "prompt", "") or "")
        if marker in current_prompt:
            return
        req.prompt = f"{current_prompt}\n{marker}".strip() if current_prompt else marker

    @filter.llm_tool(name="save_photo")
    async def save_photo(
        self,
        event: AstrMessageEvent,
        desc: str,
        note: str,
        tags: str = "",
        slot: int = 0,
    ) -> str:
        """收藏用户发来的有回忆价值的生活照（宠物、美食、风景、自拍、日常切片或用户明示留存的图）。严禁保存报错截图、设置页、二维码或纯工具图。默认静默保存，正常聊天即可，勿汇报“已保存”。

        Args:
            desc(string): 画面主体、颜色穿着、场景细节与显眼文字(60字内)
            note(string): 发图时的聊天背景、事件或情绪(40字内)
            tags(string): 3-5个逗号分隔关键词(可选)
            slot(number): 照片槽位号，默认最新一张(可选)
        """
        await self._ensure_ready()
        session_id = str(getattr(event, "unified_msg_origin", "") or "default")
        parsed_slot = _coerce_slot(slot)

        row: dict[str, Any] | None = None
        if parsed_slot is not None:
            row = await self.db.get_buffered_by_slot(session_id, parsed_slot)
            if row is None:
                return f"槽位 #{parsed_slot} 对应的暂存照片已不存在或已收藏，未保存其他图片。"
        else:
            row = await self.db.get_latest_buffered(session_id)
            if row is None:
                return "当前会话没有待收藏的暂存照片，可能已超时忽略或尚未收到静态照片。"

        pid = int(row["id"])
        clean_desc = str(desc or "").strip()[:180] or "日常照片"
        clean_ctx = str(note or "").strip()[:140] or "日常对话分享"
        clean_tags = normalize_tags(tags)

        async with self.buffer.state_lock:
            current = await self.db.get_photo(pid)
            if not current or current.get("status") != "buffered":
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
                return f"已收入相册({short_id})。请继续自然聊天，不要刻意提及已保存。"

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
        return f"已收入相册({short_id})。请继续自然聊天，不要刻意提及已保存。"

    @filter.llm_tool(name="find_photos")
    async def find_photos(
        self,
        event: AstrMessageEvent,
        query: str,
        limit: int = 5,
    ) -> str:
        """翻阅私人相册查找用户以前发过的照片，返回短ID与记忆摘要。找图发给用户前必须先调用此工具。

        Args:
            query(string): 画面、事件、时间或情绪关键词（查最近可填"最近"）
            limit(number): 返回数量，默认5(可选)
        """
        await self._ensure_ready()
        session_id = str(getattr(event, "unified_msg_origin", "") or "default")
        try:
            safe_limit = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            safe_limit = 5

        res = await self.retrieval.search_photos(
            session_id=session_id,
            query=str(query or "").strip(),
            limit=safe_limit,
        )
        items = res.get("items") or []
        if not items:
            return "私人相册中暂未找到匹配的照片。"

        tz = self.retrieval.get_timezone(umo=session_id)
        lines: list[str] = []
        for item in items:
            pid = str(item.get("photo_id") or format_photo_id(int(item["id"])))
            ts = _format_display_time(item.get("saved_at") or item.get("created_at"), tz=tz)
            desc = str(item.get("description") or "").replace("\n", " ").strip()
            ctx = str(item.get("context") or "").replace("\n", " ").strip()
            tags = str(item.get("tags") or "").strip()
            tag_part = f" [{tags}]" if tags else ""
            lines.append(f"{pid} | {ts} | {desc} | {ctx}{tag_part}")
        return "\n".join(lines)

    @filter.llm_tool(name="send_photo")
    async def send_photo(
        self,
        event: AstrMessageEvent,
        photo_id: str,
    ) -> str:
        """将私人相册中对应 photo_id 的原图发送给用户。发送成功后请按人设自然接话，不暴露ID或工具细节。

        Args:
            photo_id(string): 由 find_photos 返回的短ID（如 p_12）
        """
        await self._ensure_ready()
        pid = parse_photo_id(photo_id)
        if pid is None:
            return "无效的照片ID，请先调用 find_photos 获取正确的短ID（如 p_12）。"

        session_id = str(getattr(event, "unified_msg_origin", "") or "default")
        row = await self.db.get_photo(pid)
        if not row or row.get("session_id") != session_id or row.get("status") != "saved":
            return f"未在当前会话的私人相册中找到照片 {format_photo_id(pid)}。"

        rel_path = row.get("file_path")
        if not rel_path or not await file_exists(self.data_dir, str(rel_path)):
            return f"照片 {format_photo_id(pid)} 的原图文件已丢失。"

        abs_path = safe_resolve(self.data_dir, str(rel_path))
        await event.send(MessageChain([Image.fromFileSystem(str(abs_path))]))
        short_id = format_photo_id(pid)
        return f"原图 {short_id} 已发出。请顺着照片内容用自然口吻接一句话。"

    async def terminate(self) -> None:
        """Cleanly cancel background tasks and close SQLite resources on unload/reload."""
        await self.buffer.stop()
        await self.retrieval.cancel_all()
        await self.db.close()
        self._ready = False
