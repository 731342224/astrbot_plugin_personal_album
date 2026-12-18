"""Comprehensive unit and integration tests for astrbot_plugin_personal_album."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import inspect
import re
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

# Load package without requiring AstrBot runtime
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_PARENT = PLUGIN_ROOT.parent
if str(PACKAGE_PARENT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_PARENT))

if "astrbot" not in sys.modules:
    class _StubLogger:
        def debug(self, *args, **kwargs):
            pass

        def info(self, *args, **kwargs):
            pass

        def warning(self, *args, **kwargs):
            pass

        def error(self, *args, **kwargs):
            pass

    _astrbot_mod = ModuleType("astrbot")
    _astrbot_mod.__path__ = []  # mark as package
    _astrbot_api_mod = ModuleType("astrbot.api")
    _astrbot_api_mod.__path__ = []
    _astrbot_api_mod.logger = _StubLogger()
    _astrbot_api_mod.AstrBotConfig = dict
    _astrbot_mod.api = _astrbot_api_mod
    sys.modules["astrbot"] = _astrbot_mod
    sys.modules["astrbot.api"] = _astrbot_api_mod

from astrbot_plugin_personal_album.core.buffer import SessionBufferManager, to_iso
from astrbot_plugin_personal_album.core.db import AlbumDB, format_photo_id, parse_photo_id
from astrbot_plugin_personal_album.core.image_ops import (
    ImageRejectedError,
    inspect_and_stage_image,
    move_temp_to_saved,
    safe_resolve,
)
from astrbot_plugin_personal_album.core.retrieval import (
    AlbumRetrievalEngine,
    _format_display_time,
    pack_embedding,
    resolve_timezone,
    unpack_embedding,
)
from astrbot_plugin_personal_album.core.web_api import AlbumWebAPI
from astrbot_plugin_personal_album.main import (
    _PHOTO_TURN_GUIDE,
    PersonalAlbumPlugin,
    _coerce_slot,
)


async def _inline_to_thread(fn, *args, **kwargs):
    return fn(*args, **kwargs)


async def _inline_wait_for(aw, timeout=None):
    return await aw


async def _inline_sleep(delay):
    return None


class _FakeFuture:
    def __init__(self) -> None:
        self._done = False
        self._result = None
        self._exc = None

    def done(self) -> bool:
        return self._done

    def set_result(self, value) -> None:
        self._result = value
        self._done = True

    def set_exception(self, exc) -> None:
        self._exc = exc
        self._done = True

    def __await__(self):
        if False:
            yield None
        if self._exc is not None:
            raise self._exc
        return self._result


class _FakeTask:
    def __init__(self, coro, *, name: str = "") -> None:
        self._coro = coro
        self._name = name
        self._done = False
        self._cancelled = False
        self._result = None
        self._exc = None
        self._callbacks = []
        if name != "personal_album_cleanup":
            self._drive()

    def _drive(self) -> None:
        try:
            self._coro.send(None)
        except StopIteration as e:
            self._result = e.value
            self._done = True
        except BaseException as e:
            self._exc = e
            self._done = True
        else:
            self._coro.close()
            self._exc = RuntimeError(f"Task {self._name!r} yielded unexpectedly")
            self._done = True

    def add_done_callback(self, fn) -> None:
        if self._done:
            fn(self)
        else:
            self._callbacks.append(fn)

    def done(self) -> bool:
        return self._done

    def cancel(self) -> bool:
        if self._done:
            return False
        self._cancelled = True
        self._done = True
        self._coro.close()
        for cb in list(self._callbacks):
            cb(self)
        return True

    def __await__(self):
        if False:
            yield None
        if self._cancelled:
            raise asyncio.CancelledError()
        if self._exc is not None:
            raise self._exc
        return self._result


class _FakeLoop:
    def create_future(self) -> _FakeFuture:
        return _FakeFuture()


def _inline_create_task(coro, *, name: str = ""):
    return _FakeTask(coro, name=name)


async def _inline_gather(*aws, return_exceptions: bool = False):
    results = []
    for aw in aws:
        try:
            results.append(await aw)
        except BaseException as exc:
            if return_exceptions:
                results.append(exc)
            else:
                raise
    return results


def _run_async(coro):
    """Drive an async test coroutine inline without starting ProactorEventLoop."""
    with (
        patch("asyncio.to_thread", side_effect=_inline_to_thread),
        patch("asyncio.wait_for", side_effect=_inline_wait_for),
        patch("asyncio.sleep", side_effect=_inline_sleep),
        patch("asyncio.create_task", side_effect=_inline_create_task),
        patch("asyncio.gather", side_effect=_inline_gather),
        patch("asyncio.get_running_loop", return_value=_FakeLoop()),
    ):
        try:
            coro.send(None)
        except StopIteration as e:
            return e.value
        raise RuntimeError("Test coroutine yielded unexpectedly")


def _make_valid_png(width: int = 800, height: int = 600, min_bytes: int = 14000) -> bytes:
    """Create a valid PNG byte stream exceeding min_image_kb without requiring Pillow."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00" + b"\xab\xcd\xef" * 16
    idat = zlib.compress(raw_scanline * 16, level=1)
    # Add harmless tEXt padding chunk so size > min_bytes
    pad_len = max(0, min_bytes - len(idat) - 100)
    chunks = [
        b"\x89PNG\r\n\x1a\n",
        _chunk(b"IHDR", ihdr),
        _chunk(b"IDAT", idat),
    ]
    if pad_len > 0:
        chunks.append(_chunk(b"tEXt", b"Comment\x00" + (b"x" * pad_len)))
    chunks.append(_chunk(b"IEND", b""))
    return b"".join(chunks)


def _make_webp(
    width: int = 1200,
    height: int = 900,
    *,
    animated: bool = False,
    has_alpha: bool = False,
    min_bytes: int = 15000,
) -> bytes:
    """Construct minimal RIFF WEBP binary with VP8X/VP8/ANIM/ALPH chunks."""
    flags = 0
    if animated:
        flags |= 0x02
    if has_alpha:
        flags |= 0x10

    vp8x_payload = struct.pack("<B3s", flags, b"\x00\x00\x00") + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    chunks = [b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload]
    if animated:
        anim_payload = b"\x00" * 6
        chunks.append(b"ANIM" + struct.pack("<I", len(anim_payload)) + anim_payload)
    if has_alpha:
        alph_payload = b"\x00" * 16
        chunks.append(b"ALPH" + struct.pack("<I", len(alph_payload)) + alph_payload)

    # Pad with JUNK chunk to reach desired size
    body = b"WEBP" + b"".join(chunks)
    if len(body) + 8 < min_bytes:
        pad = min_bytes - len(body) - 8
        if pad % 2 == 1:
            pad += 1
        body += b"JUNK" + struct.pack("<I", pad) + (b"\x00" * pad)
    return b"RIFF" + struct.pack("<I", len(body)) + body


class FakeImageComponent:
    type = "Image"

    def __init__(self, path: Path | None = None, b64: str | None = None, file_name: str = "") -> None:
        self._path = path
        self._b64 = b64
        self.file = file_name or (str(path) if path else "")

    async def convert_to_file_path(self) -> str:
        if self._path is None:
            raise RuntimeError("No path")
        return str(self._path)

    async def convert_to_base64(self) -> str:
        if self._b64 is None:
            raise RuntimeError("No base64")
        return self._b64


class FakeEvent:
    def __init__(
        self,
        *,
        session_id: str = "telegram:PrivateMessage:10086",
        user_id: str = "10086",
        message_id: str = "msg_1",
        chain: list | None = None,
        is_private: bool = True,
    ) -> None:
        self.unified_msg_origin = session_id
        self._is_private = is_private
        self.sent_chains: list = []
        self.message_obj = SimpleNamespace(
            message_id=message_id,
            message=chain or [],
            group_id=None if is_private else "group_999",
            sender=SimpleNamespace(user_id=user_id),
        )

    def get_sender_id(self) -> str:
        return self.message_obj.sender.user_id

    def is_private_chat(self) -> bool:
        return self._is_private

    async def send(self, chain) -> None:
        self.sent_chains.append(chain)


class FakeContext:
    def __init__(self, emb_provider=None, rerank_provider=None, timezone_name: str = "Asia/Shanghai") -> None:
        self._emb = emb_provider
        self._rerank = rerank_provider
        self._tz = timezone_name
        self.registered_routes: dict[str, tuple] = {}

    def get_config(self, umo: str | None = None):
        return {"timezone": self._tz}

    def get_provider_by_id(self, pid: str):
        if self._emb and getattr(self._emb, "id", "") == pid:
            return self._emb
        if self._rerank and getattr(self._rerank, "id", "") == pid:
            return self._rerank
        return None

    def get_all_embedding_providers(self):
        return [self._emb] if self._emb else []

    def get_all_rerank_providers(self):
        return [self._rerank] if self._rerank else []

    def register_web_api(self, route, handler, methods, desc):
        self.registered_routes[route] = (handler, methods, desc)


class FakeEmbeddingProvider:
    def __init__(self, pid: str = "openai_embedding") -> None:
        self.id = pid
        self.model_name = "text-embedding-test"

    async def get_embedding(self, text: str) -> list[float]:
        # Deterministic 4-dim semantic vector: [cat, ramen, sunset, code]
        t = text.lower()
        return [
            1.0 if ("猫" in t or "cat" in t or "宠物" in t) else 0.05,
            1.0 if ("拉面" in t or "面" in t or "ramen" in t or "晚饭" in t) else 0.05,
            1.0 if ("晚霞" in t or "日落" in t or "sunset" in t) else 0.05,
            1.0 if ("键盘" in t or "加班" in t or "代码" in t) else 0.05,
        ]


class FakeRerankProvider:
    def __init__(self, pid: str = "vllm_rerank", *, fail: bool = False, delay: float = 0.0) -> None:
        self.id = pid
        self.fail = fail
        self.delay = delay

    async def rerank(self, query: str, documents: list[str], top_n: int | None = None):
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("rerank service unavailable")
        scored = []
        for idx, doc in enumerate(documents):
            score = 0.99 if ("拉面" in query and "拉面" in doc) else (0.95 if "猫" in query and "猫" in doc else 0.2 - idx * 0.01)
            scored.append(SimpleNamespace(index=idx, relevance_score=score))
        scored.sort(key=lambda x: x.relevance_score, reverse=True)
        return scored[:top_n] if top_n else scored


class FakeUploadFile:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self._data = data

    async def read(self) -> bytes:
        return self._data


class FakeWebRuntime:
    def __init__(self) -> None:
        self.request = SimpleNamespace(
            method="GET",
            query={},
            username="admin",
            json=self._default_json,
            form=self._default_form,
            files=self._default_files,
        )

    async def _default_json(self, default=None):
        return default if default is not None else {}

    async def _default_form(self):
        return {}

    async def _default_files(self):
        return {}

    def set_request(
        self,
        *,
        method: str = "GET",
        query: dict | None = None,
        body=None,
        username: str | None = "admin",
        form: dict | None = None,
        files: dict | None = None,
    ) -> None:
        async def _json(default=None):
            return body if body is not None else (default if default is not None else {})

        async def _form():
            return form or {}

        async def _files():
            return files or {}

        self.request = SimpleNamespace(
            method=method,
            query=query or {},
            username=username,
            json=_json,
            form=_form,
            files=_files,
        )

    def json_response(self, data, status_code: int = 200):
        return {"status_code": status_code, "json": data}

    def error_response(self, message: str, status_code: int = 400):
        return {"status_code": status_code, "error": message}

    def file_response(self, path, filename=None, content_type=None):
        return {
            "status_code": 200,
            "file_path": str(path),
            "filename": filename,
            "content_type": content_type,
        }


class PersonalAlbumTestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="album_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_no_stdlib_logging_usage(self) -> None:
        targets = [
            PLUGIN_ROOT / "main.py",
            PLUGIN_ROOT / "core" / "buffer.py",
            PLUGIN_ROOT / "core" / "db.py",
            PLUGIN_ROOT / "core" / "image_ops.py",
            PLUGIN_ROOT / "core" / "retrieval.py",
            PLUGIN_ROOT / "core" / "web_api.py",
        ]
        for file_path in targets:
            src = file_path.read_text(encoding="utf-8")
            self.assertNotIn("import logging", src, f"{file_path.name} must not import logging")
            self.assertNotIn("logging.getLogger", src, f"{file_path.name} must not call logging.getLogger")
            self.assertIn("from astrbot.api import logger", src, f"{file_path.name} must import logger from astrbot.api")

    def test_llm_tool_docstring_types_and_slot_coercion(self) -> None:
        supported_types = {"string", "number", "boolean", "object", "array"}
        reserved_names = {"context", "handler", "method_name", "tool"}
        arg_line_re = re.compile(r"^\s*(\w+)\(([^)]+)\)\s*:")
        for removed in ("save_photo", "find_photos", "send_photo"):
            self.assertFalse(hasattr(PersonalAlbumPlugin, removed))
        method = getattr(PersonalAlbumPlugin, "personal_album")
        sig_params = set(inspect.signature(method).parameters.keys())
        self.assertEqual(sig_params, {"self", "event", "action", "target", "desc", "note", "tags"})
        self.assertFalse(
            sig_params & reserved_names,
            f"personal_album signature contains AstrBot reserved parameter(s): {sig_params & reserved_names}",
        )
        doc = method.__doc__ or ""
        in_args = False
        found_args = 0
        for line in doc.splitlines():
            if line.strip() == "Args:":
                in_args = True
                continue
            if in_args:
                m = arg_line_re.match(line)
                if m:
                    found_args += 1
                    arg_name = m.group(1).strip()
                    arg_type = m.group(2).strip()
                    self.assertNotIn(arg_name, reserved_names)
                    self.assertIn(arg_type, supported_types)
        self.assertEqual(found_args, 5)

        self.assertEqual(_coerce_slot(2.0), 2)
        self.assertEqual(_coerce_slot("#3"), 3)
        self.assertIsNone(_coerce_slot(0.0))
        self.assertIsNone(_coerce_slot(True))

    def test_db_wal_crud_ids_and_stats(self) -> None:
        async def _run():
            db = AlbumDB(self.tmp_dir / "album.db")
            await db.initialize()
            self.assertEqual(format_photo_id(12), "p_12")
            self.assertEqual(parse_photo_id("p_12"), 12)
            self.assertEqual(parse_photo_id("P_7"), 7)
            self.assertEqual(parse_photo_id("#3"), 3)
            self.assertIsNone(parse_photo_id("bad"))

            row = await db.insert_buffered(
                session_id="sess_1",
                user_id="u_1",
                slot_num=1,
                sha256="abc123",
                file_path="temp/a.png",
                thumb_path="thumbs/a.webp",
                width=800,
                height=600,
                file_size=20480,
                created_at="2026-12-12T10:00:00Z",
                expires_at="2026-12-12T10:30:00Z",
            )
            self.assertEqual(row["photo_id"], "p_1")
            self.assertEqual(row["status"], "buffered")

            saved = await db.mark_saved(
                photo_id=1,
                file_path="photos/2026-12/a.png",
                description="橘猫趴在键盘上",
                context="周末加班",
                tags="猫,加班,猫",
                source="auto",
                saved_at="2026-12-12T10:01:00Z",
                embedding_status="pending",
            )
            self.assertEqual(saved["status"], "saved")
            self.assertEqual(saved["tags"], "猫,加班")

            items, total = await db.query_photos(status="saved", q="橘猫")
            self.assertEqual(total, 1)
            self.assertEqual(items[0]["photo_id"], "p_1")

            stats = await db.get_stats()
            self.assertEqual(stats["counts"]["saved"], 1)
            self.assertEqual(stats["embedding"]["pending"], 1)
            await db.close()

        _run_async(_run())

    def test_image_ops_filtering_staging_and_traversal_guard(self) -> None:
        async def _run():
            # Reject small image (< 10KB)
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(b"\x89PNG\r\n\x1a\n" + b"0" * 500, self.tmp_dir, min_image_kb=10)

            # Reject GIF
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(b"GIF89a" + b"0" * 15000, self.tmp_dir, min_image_kb=10)

            # Reject TGS gzipped sticker
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(b"\x1f\x8b" + b"0" * 15000, self.tmp_dir, min_image_kb=10, orig_name="a.tgs")

            # Reject animated WebP & transparent WebP & small 512px sticker WebP
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(_make_webp(1000, 1000, animated=True), self.tmp_dir, min_image_kb=10)
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(_make_webp(1000, 1000, has_alpha=True), self.tmp_dir, min_image_kb=10)
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(_make_webp(512, 512), self.tmp_dir, min_image_kb=10)

            # Accept valid static PNG
            png_bytes = _make_valid_png(1280, 960, min_bytes=16000)
            staged = await inspect_and_stage_image(png_bytes, self.tmp_dir, min_image_kb=10, orig_name="cat.png")
            self.assertTrue(staged.file_path.startswith("temp/"))
            self.assertTrue(staged.thumb_path.startswith("thumbs/"))
            self.assertEqual(staged.width, 1280)
            self.assertEqual(staged.height, 960)
            self.assertTrue(safe_resolve(self.tmp_dir, staged.file_path).is_file())

            # Move to saved
            saved_rel = await move_temp_to_saved(
                self.tmp_dir,
                staged.file_path,
                staged.sha256,
                saved_dt=datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc),
            )
            self.assertTrue(saved_rel.startswith("photos/2026-12/"))
            self.assertFalse(safe_resolve(self.tmp_dir, staged.file_path).exists())
            self.assertTrue(safe_resolve(self.tmp_dir, saved_rel).is_file())

            # Path traversal must fail
            with self.assertRaises(ValueError):
                safe_resolve(self.tmp_dir, "../../etc/passwd")

        _run_async(_run())

    def test_buffer_idempotency_slots_and_ttl_lifecycle(self) -> None:
        async def _run():
            db = AlbumDB(self.tmp_dir / "album.db")
            await db.initialize()
            cfg = {"min_image_kb": 10, "temp_ttl_minutes": 30, "ignored_retention_days": 7}
            buf = SessionBufferManager(db=db, data_dir=self.tmp_dir, config_getter=lambda: cfg)

            img1 = self.tmp_dir / "src1.png"
            img2 = self.tmp_dir / "src2.png"
            img1.write_bytes(_make_valid_png(800, 600))
            img2.write_bytes(_make_valid_png(900, 700))

            ev = FakeEvent(
                message_id="m_100",
                chain=[FakeImageComponent(path=img1), FakeImageComponent(path=img2)],
            )
            slots_first = await buf.ensure_event_photos_buffered(ev)
            slots_second = await buf.ensure_event_photos_buffered(ev)
            self.assertEqual(slots_first, [1, 2])
            self.assertEqual(slots_second, [1, 2])  # Idempotent!

            # Fast-forward past buffered TTL
            future_1 = datetime.now(timezone.utc) + timedelta(minutes=45)
            res1 = await buf.cleanup_expired_once(now_dt=future_1)
            self.assertEqual(res1["ignored"], 2)
            self.assertEqual(res1["purged"], 0)

            p1 = await db.get_photo(1)
            self.assertEqual(p1["status"], "ignored")
            self.assertIsNone(p1["file_path"])
            self.assertTrue(safe_resolve(self.tmp_dir, p1["thumb_path"]).is_file())

            # Fast-forward past ignored retention days -> purged completely
            future_2 = future_1 + timedelta(days=8)
            res2 = await buf.cleanup_expired_once(now_dt=future_2)
            self.assertEqual(res2["purged"], 2)
            self.assertIsNone(await db.get_photo(1))
            self.assertFalse(safe_resolve(self.tmp_dir, p1["thumb_path"]).exists())

            # Test ignored_retention_days = 0 direct purge
            cfg["ignored_retention_days"] = 0
            ev2 = FakeEvent(message_id="m_101", chain=[FakeImageComponent(path=img1)])
            slots_2 = await buf.ensure_event_photos_buffered(ev2)
            self.assertEqual(slots_2, [3])
            res3 = await buf.cleanup_expired_once(now_dt=datetime.now(timezone.utc) + timedelta(minutes=45))
            self.assertEqual(res3["purged"], 1)

            await db.close()

        _run_async(_run())

    def test_retrieval_hybrid_rerank_and_fallback(self) -> None:
        async def _run():
            vec = [0.25, 0.5, 0.75, 1.0]
            blob = pack_embedding(vec)
            self.assertEqual([round(x, 2) for x in unpack_embedding(blob)], vec)

            db = AlbumDB(self.tmp_dir / "album.db")
            await db.initialize()

            # Insert 2 saved records
            await db.insert_buffered(
                session_id="s1",
                user_id="u1",
                slot_num=1,
                sha256="h1",
                file_path="temp/1.png",
                thumb_path="thumbs/1.webp",
                width=800,
                height=600,
                file_size=20000,
                created_at="2026-12-10T10:00:00Z",
                expires_at="2026-12-10T10:30:00Z",
            )
            await db.mark_saved(
                photo_id=1,
                file_path="photos/2026-12/1.png",
                description="橘猫蜷在机械键盘上睡觉",
                context="周末加班吐槽",
                tags="猫,加班",
                source="auto",
                saved_at="2026-12-10T10:01:00Z",
            )
            await db.insert_buffered(
                session_id="s1",
                user_id="u1",
                slot_num=2,
                sha256="h2",
                file_path="temp/2.png",
                thumb_path="thumbs/2.webp",
                width=800,
                height=600,
                file_size=20000,
                created_at="2026-12-11T10:00:00Z",
                expires_at="2026-12-11T10:30:00Z",
            )
            await db.mark_saved(
                photo_id=2,
                file_path="photos/2026-12/2.png",
                description="一碗浓汤豚骨拉面和半颗溏心蛋",
                context="下班探店吃晚饭",
                tags="拉面,晚饭",
                source="auto",
                saved_at="2026-12-11T10:01:00Z",
            )

            emb = FakeEmbeddingProvider()
            rerank = FakeRerankProvider()
            ctx = FakeContext(emb_provider=emb, rerank_provider=rerank)
            cfg = {
                "enable_embedding": True,
                "embedding_provider_id": "openai_embedding",
                "rerank_provider_id": "vllm_rerank",
                "rerank_top_k": 15,
            }
            engine = AlbumRetrievalEngine(db=db, context=ctx, config_getter=lambda: cfg)

            # Reindex all
            r_res = await engine.start_reindex(force=False)
            self.assertTrue(r_res["started"])
            await asyncio.sleep(0.05)
            self.assertEqual(engine.get_reindex_state()["succeeded"], 2)

            # Search ramen with rerank
            res = await engine.search_photos(session_id="s1", query="上次吃拉面那张", limit=5)
            self.assertTrue(res["embedding_used"])
            self.assertTrue(res["rerank_used"])
            self.assertEqual(res["items"][0]["photo_id"], "p_2")
            self.assertIsNotNone(res["items"][0]["scores"]["rerank_score"])

            # Recent fast-path
            recent = await engine.search_photos(session_id="s1", query="最近", limit=1)
            self.assertEqual(recent["items"][0]["photo_id"], "p_2")

            # Rerank failure degrades gracefully to coarse ranking (disable cutoff so >1 candidate enters rerank)
            rerank.fail = True
            degraded = await engine.search_photos(
                session_id="s1",
                query="橘猫",
                limit=5,
                filter_irrelevant=False,
            )
            self.assertFalse(degraded["rerank_used"])
            self.assertIn("rerank_fallback", degraded["degraded_reason"])
            self.assertEqual(degraded["items"][0]["photo_id"], "p_1")

            await engine.cancel_all()
            await db.close()

        _run_async(_run())

    def test_plugin_hooks_tools_and_lifecycle(self) -> None:
        async def _run():
            ctx = FakeContext(emb_provider=FakeEmbeddingProvider(), rerank_provider=FakeRerankProvider())
            cfg = {
                "private_chat_only": True,
                "temp_ttl_minutes": 30,
                "ignored_retention_days": 7,
                "min_image_kb": 10,
                "enable_embedding": True,
                "embedding_provider_id": "openai_embedding",
                "rerank_provider_id": "vllm_rerank",
                "rerank_top_k": 15,
            }
            with patch("astrbot_plugin_personal_album.main.StarTools.get_data_dir", return_value=self.tmp_dir):
                plugin = PersonalAlbumPlugin(ctx, cfg)
            await plugin.initialize()

            # Group chat should be ignored when private_chat_only=True
            img_path = self.tmp_dir / "sample.png"
            img_path.write_bytes(_make_valid_png(1000, 800))
            grp_ev = FakeEvent(
                session_id="grp_1",
                message_id="gm_1",
                chain=[FakeImageComponent(path=img_path)],
                is_private=False,
            )
            grp_req = SimpleNamespace(prompt="看看图", system_prompt="SYSTEM_CONST", extra_user_content_parts=[])
            await plugin.on_llm_request_inject_slots(grp_ev, grp_req)
            self.assertEqual(grp_req.prompt, "看看图")
            self.assertEqual(grp_req.system_prompt, "SYSTEM_CONST")
            self.assertEqual(grp_req.extra_user_content_parts, [])

            # Text-only private chat leaves system_prompt, prompt, and extra_user_content_parts untouched (0 cache break)
            text_ev = FakeEvent(session_id="priv_1", message_id="pm_0", chain=[], is_private=True)
            text_req = SimpleNamespace(prompt="晚安", system_prompt="SYSTEM_CONST", extra_user_content_parts=[])
            await plugin.on_llm_request_inject_slots(text_ev, text_req)
            await plugin.on_llm_request_inject_slots(text_ev, text_req)
            self.assertEqual(text_req.prompt, "晚安")
            self.assertEqual(text_req.system_prompt, "SYSTEM_CONST")
            self.assertEqual(text_req.extra_user_content_parts, [])

            # Photo private chat with default auto_inject_guide=True uses temporary extra_user_content_parts only
            priv_ev = FakeEvent(
                session_id="priv_1",
                message_id="pm_1",
                chain=[FakeImageComponent(path=img_path)],
                is_private=True,
            )
            await plugin.on_message_stage_photos(priv_ev)
            req = SimpleNamespace(prompt="今天拍的小猫", system_prompt="SYSTEM_CONST", extra_user_content_parts=[])
            await plugin.on_llm_request_inject_slots(priv_ev, req)
            await plugin.on_llm_request_inject_slots(priv_ev, req)
            self.assertEqual(req.system_prompt, "SYSTEM_CONST")
            self.assertEqual(req.prompt, "今天拍的小猫")
            self.assertEqual(len(req.extra_user_content_parts), 1)
            extra_part = req.extra_user_content_parts[0]
            self.assertIn("[新收到照片槽位:#1]", extra_part.text)
            self.assertIn(_PHOTO_TURN_GUIDE, extra_part.text)
            self.assertTrue(getattr(extra_part, "_is_temp", False))

            # When auto_inject_guide=False, extra_user_content_parts gets slot marker only (no guide, no system_prompt edit)
            cfg["auto_inject_guide"] = False
            req_disabled = SimpleNamespace(prompt="再发一张", system_prompt="SYSTEM_CONST", extra_user_content_parts=[])
            await plugin.on_llm_request_inject_slots(priv_ev, req_disabled)
            self.assertEqual(req_disabled.system_prompt, "SYSTEM_CONST")
            self.assertEqual(len(req_disabled.extra_user_content_parts), 1)
            self.assertIn("[新收到照片槽位:#1]", req_disabled.extra_user_content_parts[0].text)
            self.assertNotIn(_PHOTO_TURN_GUIDE, req_disabled.extra_user_content_parts[0].text)

            # Fallback when req lacks extra_user_content_parts: appends to prompt once without touching system_prompt
            cfg["auto_inject_guide"] = True
            req_legacy = SimpleNamespace(prompt="旧版请求", system_prompt="SYSTEM_CONST")
            await plugin.on_llm_request_inject_slots(priv_ev, req_legacy)
            await plugin.on_llm_request_inject_slots(priv_ev, req_legacy)
            self.assertEqual(req_legacy.system_prompt, "SYSTEM_CONST")
            self.assertEqual(req_legacy.prompt.count("[新收到照片槽位:#1]"), 1)
            self.assertEqual(req_legacy.prompt.count(_PHOTO_TURN_GUIDE), 1)

            # personal_album(action='save') with omitted target saves latest buffered photo
            save_msg = await plugin.personal_album(
                priv_ev,
                action="save",
                desc="一只小猫在晒太阳",
                note="午休闲聊",
                tags="猫,日常",
            )
            self.assertIn("p_1", save_msg)

            # Duplicate photo in same session deduplicates to p_1 (also supports '#2' format)
            priv_ev_dup = FakeEvent(
                session_id="priv_1",
                message_id="pm_2",
                chain=[FakeImageComponent(path=img_path)],
                is_private=True,
            )
            await plugin.on_message_stage_photos(priv_ev_dup)
            dup_msg = await plugin.personal_album(
                priv_ev_dup,
                action="save",
                target="#2",
                desc="还是那只小猫",
                note="又发了一次",
                tags="晒太阳",
            )
            self.assertIn("p_1", dup_msg)

            # Explicit invalid slot must NOT fall back to saving another photo
            img2_path = self.tmp_dir / "other.png"
            img2_path.write_bytes(_make_valid_png(1100, 820))
            priv_ev_other = FakeEvent(
                session_id="priv_1",
                message_id="pm_other",
                chain=[FakeImageComponent(path=img2_path)],
                is_private=True,
            )
            await plugin.on_message_stage_photos(priv_ev_other)
            bad_slot_msg = await plugin.personal_album(
                priv_ev_other,
                action="save",
                target="99",
                desc="错误槽位测试",
                note="测试",
            )
            self.assertIn("槽位 #99", bad_slot_msg)
            self.assertIsNotNone(await plugin.db.get_buffered_by_slot("priv_1", 3))

            # Save explicit slot "3"
            save3_msg = await plugin.personal_album(
                priv_ev_other,
                action="save",
                target="3",
                desc="傍晚阳台的日落",
                note="散步回家",
                tags="风景,日落",
            )
            self.assertIn("p_3", save3_msg)

            await asyncio.sleep(0.05)

            # personal_album(action='find') empty target / overview returns count + summary
            overview_text = await plugin.personal_album(priv_ev, action="find", target="")
            self.assertIn("相册共 2 张", overview_text)
            self.assertIn("p_1 |", overview_text)

            alias_text = await plugin.personal_album(priv_ev, action="overview", target="1")
            self.assertIn("最近 1 张", alias_text)

            # personal_album(action='find') semantic query
            found_text = await plugin.personal_album(priv_ev, action="find", target="小猫")
            self.assertIn("p_1 |", found_text)
            self.assertIn("一只小猫在晒太阳", found_text)

            # personal_album(action='update') updates only non-empty fields & triggers re-embedding
            upd_msg = await plugin.personal_album(priv_ev, action="update", target="p_1", note="周末阳台午休")
            self.assertIn("已更新记忆(p_1)", upd_msg)
            p1_after = await plugin.db.get_photo(1)
            self.assertEqual(p1_after["description"], "一只小猫在晒太阳")
            self.assertEqual(p1_after["context"], "周末阳台午休")

            # personal_album(action='send') verifies session isolation and sends Image.fromFileSystem
            other_ev = FakeEvent(session_id="priv_2", message_id="pm_3", is_private=True)
            denied = await plugin.personal_album(other_ev, action="send", target="p_1")
            self.assertIn("未在当前会话", denied)

            sent_msg = await plugin.personal_album(priv_ev, action="send", target="p_1")
            self.assertIn("原图已发出(p_1)", sent_msg)
            self.assertEqual(len(priv_ev.sent_chains), 1)

            # personal_album(action='delete') soft-deletes into Recycle Bin and excludes from find/send
            del_msg = await plugin.personal_album(priv_ev, action="delete", target="p_3", note="重复的风景照")
            self.assertIn("已移入回收站(p_3)", del_msg)
            p3_row = await plugin.db.get_photo(3)
            self.assertEqual(p3_row["status"], "deleted")
            self.assertEqual(p3_row["delete_reason"], "重复的风景照")
            self.assertIn("未在当前会话", await plugin.personal_album(priv_ev, action="send", target="p_3"))

            # Invalid action returns explicit guidance
            bad_act = await plugin.personal_album(priv_ev, action="drop_all")
            self.assertIn("save/find/send/update/delete", bad_act)

            await plugin.terminate()

        _run_async(_run())

    def test_web_api_endpoints_end_to_end(self) -> None:
        async def _run():
            db = AlbumDB(self.tmp_dir / "album.db")
            await db.initialize()
            cfg = {
                "private_chat_only": True,
                "temp_ttl_minutes": 30,
                "ignored_retention_days": 7,
                "min_image_kb": 10,
                "enable_embedding": True,
                "embedding_provider_id": "openai_embedding",
                "rerank_provider_id": "vllm_rerank",
                "rerank_top_k": 15,
            }
            ctx = FakeContext(emb_provider=FakeEmbeddingProvider(), rerank_provider=FakeRerankProvider())
            buf = SessionBufferManager(db=db, data_dir=self.tmp_dir, config_getter=lambda: cfg)
            ret = AlbumRetrievalEngine(db=db, context=ctx, config_getter=lambda: cfg)
            web_rt = FakeWebRuntime()
            api = AlbumWebAPI(
                plugin_name="astrbot_plugin_personal_album",
                context=ctx,
                db=db,
                buffer=buf,
                retrieval=ret,
                data_dir=self.tmp_dir,
                config_getter=lambda: cfg,
                ensure_ready_fn=db.initialize,
                web_runtime=web_rt,
            )
            api.register_routes()
            self.assertEqual(len(ctx.registered_routes), 12)

            # Stage a photo
            src_png = self.tmp_dir / "buf.png"
            src_png.write_bytes(_make_valid_png(1000, 750))
            ev = FakeEvent(message_id="w_1", chain=[FakeImageComponent(path=src_png)])
            await buf.ensure_event_photos_buffered(ev)

            # Unauthorized write returns 401
            web_rt.set_request(method="POST", username=None, body={"ids": ["p_1"]})
            unauth_res = await api.batch_delete()
            self.assertEqual(unauth_res["status_code"], 401)

            # GET stats & photos
            web_rt.set_request(method="GET")
            stats_res = await api.get_stats()
            self.assertEqual(stats_res["json"]["counts"]["buffered"], 1)

            web_rt.set_request(method="GET", query={"status": "buffered"})
            list_res = await api.list_photos()
            self.assertEqual(list_res["json"]["total"], 1)

            # POST promote
            web_rt.set_request(method="POST", body={"description": "海边日落", "tags": "风景,日落"})
            prom_res = await api.promote_photo("p_1")
            self.assertEqual(prom_res["json"]["item"]["status"], "saved")
            self.assertEqual(prom_res["json"]["item"]["source"], "manual")

            # POST upload manual photo
            up_png = _make_valid_png(1200, 800, min_bytes=16000)
            web_rt.set_request(
                method="POST",
                form={"description": "手动上传风景", "tags": "手动,风景"},
                files={"file": FakeUploadFile("manual_view.png", up_png)},
            )
            up_res = await api.upload_photo()
            self.assertFalse(up_res["json"]["deduplicated"])
            self.assertEqual(up_res["json"]["item"]["status"], "saved")

            # POST cleanup
            web_rt.set_request(method="POST")
            clean_res = await api.trigger_cleanup()
            self.assertIn("purged", clean_res["json"])

            # POST update
            web_rt.set_request(method="POST", body={"description": "夕阳晚霞", "context": "散步", "tags": "晚霞,散步"})
            upd_res = await api.update_photo("1")
            self.assertEqual(upd_res["json"]["item"]["description"], "夕阳晚霞")

            # POST reindex
            web_rt.set_request(method="POST", body={"photo_id": "p_1"})
            reidx_res = await api.reindex()
            self.assertTrue(reidx_res["json"]["ok"])

            # POST search_debug
            web_rt.set_request(method="POST", body={"query": "晚霞", "limit": 5})
            dbg_res = await api.search_debug()
            self.assertEqual(dbg_res["json"]["items"][0]["photo_id"], "p_1")

            # GET media/thumb (data_url + file_response) & media/original
            web_rt.set_request(method="GET", query={"encoding": "data_url"})
            thumb_b64 = await api.get_thumb_media("p_1")
            self.assertTrue(thumb_b64["json"]["data_url"].startswith("data:image/"))

            web_rt.set_request(method="GET", query={})
            orig_file = await api.get_original_media("p_1")
            self.assertTrue(Path(orig_file["file_path"]).is_file())

            # Soft delete -> Recycle Bin query -> Restore endpoint
            await db.soft_delete_photo(photo_id=2, reason="误删测试", deleted_at="2026-12-15T12:00:00Z")
            web_rt.set_request(method="GET", query={"status": "deleted"})
            del_list = await api.list_photos()
            self.assertEqual(del_list["json"]["total"], 1)
            self.assertEqual(del_list["json"]["items"][0]["delete_reason"], "误删测试")

            web_rt.set_request(method="POST")
            rest_res = await api.restore_photo("p_2")
            self.assertEqual(rest_res["json"]["item"]["status"], "saved")

            # POST batch_delete
            web_rt.set_request(method="POST", body={"ids": ["p_1", "p_2"]})
            del_res = await api.batch_delete()
            self.assertEqual(del_res["json"]["deleted_count"], 2)
            self.assertFalse(Path(orig_file["file_path"]).exists())

            await ret.cancel_all()
            await buf.stop()
            await db.close()

        _run_async(_run())

    def test_v110_hardening_timezone_reply_cutoff_and_mismatch(self) -> None:
        async def _run():
            # 1. Timezone conversion respects AstrBot config (Asia/Shanghai = +8h)
            ctx = FakeContext(
                emb_provider=FakeEmbeddingProvider(),
                rerank_provider=FakeRerankProvider(),
                timezone_name="Asia/Shanghai",
            )
            tz = resolve_timezone(ctx)
            self.assertEqual(_format_display_time("2026-12-12T06:05:00Z", tz=tz), "2026-12-12 14:05")

            # 2. Max image MB rejection (> 1MB rejected)
            oversized = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (1100 * 1024))
            with self.assertRaises(ImageRejectedError):
                await inspect_and_stage_image(oversized, self.tmp_dir, min_image_kb=1, max_image_mb=1)

            # 3. DB TOCTOU guard: mark_ignored does not overwrite saved photos
            db = AlbumDB(self.tmp_dir / "album.db")
            await db.initialize()
            await db.insert_buffered(
                session_id="s1",
                user_id="u1",
                slot_num=1,
                sha256="sha1",
                file_path="temp/1.png",
                thumb_path="thumbs/1.webp",
                width=800,
                height=600,
                file_size=20000,
                created_at="2026-12-10T10:00:00Z",
                expires_at="2026-12-10T10:30:00Z",
            )
            await db.mark_saved(
                photo_id=1,
                file_path="photos/2026-12/1.png",
                description="小狗在公园奔跑",
                context="散步",
                tags="狗,公园",
                source="auto",
                saved_at=to_iso(datetime.now(timezone.utc) - timedelta(days=1)),
            )
            self.assertFalse(await db.mark_ignored(1, "2026-12-20T00:00:00Z"))
            self.assertEqual((await db.get_photo(1))["status"], "saved")

            # 4. Embedding model mismatch count in stats
            await db.update_embedding(
                photo_id=1,
                embedding_blob=pack_embedding([0.1, 0.2, 0.3, 0.4]),
                embedding_model="old-embedding-model",
                embedding_status="ready",
            )
            stats = await db.get_stats(current_embedding_model="text-embedding-test")
            self.assertEqual(stats["embedding"]["mismatched"], 1)

            # 5. Quoted Reply image extraction into buffer
            cfg = {"min_image_kb": 10, "max_image_mb": 20, "temp_ttl_minutes": 30, "ignored_retention_days": 7}
            buf = SessionBufferManager(db=db, data_dir=self.tmp_dir, config_getter=lambda: cfg)
            q_png = self.tmp_dir / "quoted.png"
            q_png.write_bytes(_make_valid_png(900, 700))
            reply_comp = SimpleNamespace(type="Reply", chain=[FakeImageComponent(path=q_png)])
            ev_reply = FakeEvent(session_id="s1", message_id="msg_rep_1", chain=[reply_comp])
            slots = await buf.ensure_event_photos_buffered(ev_reply)
            self.assertEqual(slots, [2])

            # 6. Irrelevant query cutoff & relative time range ("昨天")
            engine = AlbumRetrievalEngine(
                db=db,
                context=ctx,
                config_getter=lambda: {"enable_embedding": False, "rerank_provider_id": ""},
            )
            empty_res = await engine.search_photos(session_id="s1", query="宇宙飞船火星探测", limit=5)
            self.assertEqual(len(empty_res["items"]), 0)
            self.assertGreaterEqual(empty_res["filtered_out_count"], 1)

            yest_res = await engine.search_photos(session_id="s1", query="昨天", limit=5)
            self.assertEqual(len(yest_res["items"]), 1)
            self.assertEqual(yest_res["items"][0]["photo_id"], "p_1")

            await engine.cancel_all()
            await buf.stop()
            await db.close()

        _run_async(_run())


if __name__ == "__main__":
    unittest.main()
