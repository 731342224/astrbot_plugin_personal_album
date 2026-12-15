"""Async SQLite (WAL mode) persistence layer for astrbot_plugin_personal_album."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from astrbot.api import logger

_PHOTO_ID_RE = re.compile(r"^\s*(?:p_|P_|#)?(\d+)\s*$")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS album_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'buffered',
    slot_num INTEGER,
    sha256 TEXT NOT NULL,
    file_path TEXT,
    thumb_path TEXT,
    width INTEGER DEFAULT 0,
    height INTEGER DEFAULT 0,
    file_size INTEGER DEFAULT 0,
    description TEXT DEFAULT '',
    context TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    source TEXT DEFAULT 'auto',
    embedding BLOB,
    embedding_model TEXT DEFAULT '',
    embedding_status TEXT DEFAULT 'none',
    created_at TEXT NOT NULL,
    saved_at TEXT,
    expires_at TEXT,
    deleted_at TEXT,
    delete_reason TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_album_session_status
    ON album_photos(session_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_album_session_sha256
    ON album_photos(session_id, sha256);

CREATE INDEX IF NOT EXISTS idx_album_expires
    ON album_photos(status, expires_at);
"""

_FTS_SCHEMA_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS album_photos_fts USING fts5(
    description,
    context,
    tags,
    content='album_photos',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS album_photos_ai AFTER INSERT ON album_photos BEGIN
    INSERT INTO album_photos_fts(rowid, description, context, tags)
    VALUES (new.id, COALESCE(new.description, ''), COALESCE(new.context, ''), COALESCE(new.tags, ''));
END;

CREATE TRIGGER IF NOT EXISTS album_photos_ad AFTER DELETE ON album_photos BEGIN
    INSERT INTO album_photos_fts(album_photos_fts, rowid, description, context, tags)
    VALUES ('delete', old.id, COALESCE(old.description, ''), COALESCE(old.context, ''), COALESCE(old.tags, ''));
END;

CREATE TRIGGER IF NOT EXISTS album_photos_au AFTER UPDATE ON album_photos BEGIN
    INSERT INTO album_photos_fts(album_photos_fts, rowid, description, context, tags)
    VALUES ('delete', old.id, COALESCE(old.description, ''), COALESCE(old.context, ''), COALESCE(old.tags, ''));
    INSERT INTO album_photos_fts(rowid, description, context, tags)
    VALUES (new.id, COALESCE(new.description, ''), COALESCE(new.context, ''), COALESCE(new.tags, ''));
END;
"""


def format_photo_id(photo_id: int) -> str:
    """Format an integer primary key as a short external photo ID."""
    return f"p_{int(photo_id)}"


def parse_photo_id(raw: str | int | None) -> int | None:
    """Parse short IDs such as 'p_12', 'P_12', '#12', '12', or 12 into an int."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    match = _PHOTO_ID_RE.match(text)
    if not match:
        return None
    val = int(match.group(1))
    return val if val > 0 else None


def normalize_tags(tags: str | None) -> str:
    """Normalize comma-separated tags into clean deduplicated comma-joined text."""
    if not tags:
        return ""
    raw_parts = re.split(r"[,，;；\s]+", str(tags).strip())
    seen: set[str] = set()
    cleaned: list[str] = []
    for part in raw_parts:
        item = part.strip().lstrip("#")
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return ",".join(cleaned)


def _row_to_dict(row: sqlite3.Row | None, include_embedding: bool = False) -> dict[str, Any] | None:
    """Convert a sqlite3.Row to a plain dict with external short photo_id."""
    if row is None:
        return None
    data = dict(row)
    data["photo_id"] = format_photo_id(data["id"])
    if not include_embedding:
        data.pop("embedding", None)
    return data


class AlbumDB:
    """Thread-safe async wrapper around a WAL-mode SQLite database."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._fts_enabled: bool = False
        self._initialized: bool = False

    def _connect_sync(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                timeout=10.0,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._conn = conn
        return self._conn

    def _run_sync(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            conn = self._connect_sync()
            return fn(conn, *args, **kwargs)

    async def initialize(self) -> None:
        """Create schema, indexes, and optional FTS5 index."""
        if self._initialized:
            return
        await asyncio.to_thread(self._initialize_sync)
        self._initialized = True

    def _initialize_sync(self) -> None:
        def _init(conn: sqlite3.Connection) -> None:
            conn.executescript(_SCHEMA_SQL)
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(album_photos)").fetchall()
            }
            if "deleted_at" not in existing_cols:
                conn.execute("ALTER TABLE album_photos ADD COLUMN deleted_at TEXT")
            if "delete_reason" not in existing_cols:
                conn.execute("ALTER TABLE album_photos ADD COLUMN delete_reason TEXT DEFAULT ''")
            try:
                conn.executescript(_FTS_SCHEMA_SQL)
                self._fts_enabled = True
            except sqlite3.OperationalError as exc:
                self._fts_enabled = False
                logger.warning("SQLite FTS5 unavailable, falling back to LIKE search: %s", exc)
            conn.commit()

        self._run_sync(_init)

    async def close(self) -> None:
        """Close the underlying SQLite connection safely."""
        await asyncio.to_thread(self._close_sync)
        self._initialized = False

    def _close_sync(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    async def insert_buffered(
        self,
        *,
        session_id: str,
        user_id: str,
        slot_num: int,
        sha256: str,
        file_path: str,
        thumb_path: str,
        width: int,
        height: int,
        file_size: int,
        created_at: str,
        expires_at: str,
    ) -> dict[str, Any]:
        """Insert a newly received photo in 'buffered' state."""
        return await asyncio.to_thread(
            self._insert_buffered_sync,
            session_id,
            user_id,
            slot_num,
            sha256,
            file_path,
            thumb_path,
            width,
            height,
            file_size,
            created_at,
            expires_at,
        )

    def _insert_buffered_sync(
        self,
        session_id: str,
        user_id: str,
        slot_num: int,
        sha256: str,
        file_path: str,
        thumb_path: str,
        width: int,
        height: int,
        file_size: int,
        created_at: str,
        expires_at: str,
    ) -> dict[str, Any]:
        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            cur = conn.execute(
                """
                INSERT INTO album_photos (
                    session_id, user_id, status, slot_num, sha256,
                    file_path, thumb_path, width, height, file_size,
                    description, context, tags, source, embedding_status,
                    created_at, expires_at
                ) VALUES (?, ?, 'buffered', ?, ?, ?, ?, ?, ?, ?, '', '', '', 'auto', 'none', ?, ?)
                """,
                (
                    session_id,
                    user_id,
                    slot_num,
                    sha256,
                    file_path,
                    thumb_path,
                    width,
                    height,
                    file_size,
                    created_at,
                    expires_at,
                ),
            )
            row_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (row_id,)).fetchone()
            return _row_to_dict(row)  # type: ignore[return-value]

        return self._run_sync(_op)

    async def insert_manual_saved(
        self,
        *,
        session_id: str,
        user_id: str,
        sha256: str,
        file_path: str,
        thumb_path: str,
        width: int,
        height: int,
        file_size: int,
        description: str,
        context: str,
        tags: str,
        created_at: str,
        embedding_status: str = "pending",
    ) -> dict[str, Any]:
        """Insert a manually uploaded photo directly in 'saved' state."""
        return await asyncio.to_thread(
            self._insert_manual_saved_sync,
            session_id,
            user_id,
            sha256,
            file_path,
            thumb_path,
            width,
            height,
            file_size,
            description,
            context,
            normalize_tags(tags),
            created_at,
            embedding_status,
        )

    def _insert_manual_saved_sync(
        self,
        session_id: str,
        user_id: str,
        sha256: str,
        file_path: str,
        thumb_path: str,
        width: int,
        height: int,
        file_size: int,
        description: str,
        context: str,
        tags: str,
        created_at: str,
        embedding_status: str,
    ) -> dict[str, Any]:
        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            cur = conn.execute(
                """
                INSERT INTO album_photos (
                    session_id, user_id, status, slot_num, sha256,
                    file_path, thumb_path, width, height, file_size,
                    description, context, tags, source, embedding_status,
                    created_at, saved_at, expires_at
                ) VALUES (?, ?, 'saved', NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?, NULL)
                """,
                (
                    session_id,
                    user_id,
                    sha256,
                    file_path,
                    thumb_path,
                    width,
                    height,
                    file_size,
                    description,
                    context,
                    tags,
                    embedding_status,
                    created_at,
                    created_at,
                ),
            )
            row_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (row_id,)).fetchone()
            return _row_to_dict(row)  # type: ignore[return-value]

        return self._run_sync(_op)

    async def get_photo(self, photo_id: int, include_embedding: bool = False) -> dict[str, Any] | None:
        """Fetch a single photo record by primary key."""
        return await asyncio.to_thread(self._get_photo_sync, photo_id, include_embedding)

    def _get_photo_sync(self, photo_id: int, include_embedding: bool = False) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (photo_id,)).fetchone()
            return _row_to_dict(row, include_embedding=include_embedding)

        return self._run_sync(_op)

    async def get_latest_buffered(self, session_id: str) -> dict[str, Any] | None:
        """Return the most recent buffered photo in the given session."""
        return await asyncio.to_thread(self._get_latest_buffered_sync, session_id)

    def _get_latest_buffered_sync(self, session_id: str) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT * FROM album_photos
                WHERE session_id = ? AND status = 'buffered'
                ORDER BY id DESC LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def get_buffered_by_slot(self, session_id: str, slot_num: int) -> dict[str, Any] | None:
        """Return the newest buffered photo matching a session's slot number."""
        return await asyncio.to_thread(self._get_buffered_by_slot_sync, session_id, slot_num)

    def _get_buffered_by_slot_sync(self, session_id: str, slot_num: int) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT * FROM album_photos
                WHERE session_id = ? AND status = 'buffered' AND slot_num = ?
                ORDER BY id DESC LIMIT 1
                """,
                (session_id, slot_num),
            ).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def get_max_slot(self, session_id: str) -> int:
        """Get the maximum previously used slot_num for a session (0 if none)."""
        return await asyncio.to_thread(self._get_max_slot_sync, session_id)

    def _get_max_slot_sync(self, session_id: str) -> int:
        def _op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COALESCE(MAX(slot_num), 0) AS max_slot FROM album_photos WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return int(row["max_slot"]) if row and row["max_slot"] else 0

        return self._run_sync(_op)

    async def find_saved_by_sha256(self, session_id: str, sha256: str) -> dict[str, Any] | None:
        """Check whether an identical photo is already saved in the same session."""
        return await asyncio.to_thread(self._find_saved_by_sha256_sync, session_id, sha256)

    def _find_saved_by_sha256_sync(self, session_id: str, sha256: str) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT * FROM album_photos
                WHERE session_id = ? AND sha256 = ? AND status = 'saved'
                ORDER BY id ASC LIMIT 1
                """,
                (session_id, sha256),
            ).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def mark_saved(
        self,
        *,
        photo_id: int,
        file_path: str,
        description: str,
        context: str,
        tags: str,
        source: str,
        saved_at: str,
        embedding_status: str = "pending",
    ) -> dict[str, Any] | None:
        """Promote a buffered/ignored record to 'saved'."""
        return await asyncio.to_thread(
            self._mark_saved_sync,
            photo_id,
            file_path,
            description,
            context,
            normalize_tags(tags),
            source,
            saved_at,
            embedding_status,
        )

    def _mark_saved_sync(
        self,
        photo_id: int,
        file_path: str,
        description: str,
        context: str,
        tags: str,
        source: str,
        saved_at: str,
        embedding_status: str,
    ) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            conn.execute(
                """
                UPDATE album_photos
                SET status = 'saved',
                    file_path = ?,
                    description = ?,
                    context = ?,
                    tags = ?,
                    source = ?,
                    saved_at = ?,
                    expires_at = NULL,
                    embedding_status = ?
                WHERE id = ?
                """,
                (
                    file_path,
                    description,
                    context,
                    tags,
                    source,
                    saved_at,
                    embedding_status,
                    photo_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (photo_id,)).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def update_photo_metadata(
        self,
        *,
        photo_id: int,
        description: str,
        context: str,
        tags: str,
        embedding_status: str = "pending",
    ) -> dict[str, Any] | None:
        """Update editable memory fields and mark embedding for refresh."""
        return await asyncio.to_thread(
            self._update_photo_metadata_sync,
            photo_id,
            description,
            context,
            normalize_tags(tags),
            embedding_status,
        )

    def _update_photo_metadata_sync(
        self,
        photo_id: int,
        description: str,
        context: str,
        tags: str,
        embedding_status: str,
    ) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            conn.execute(
                """
                UPDATE album_photos
                SET description = ?,
                    context = ?,
                    tags = ?,
                    embedding_status = ?
                WHERE id = ?
                """,
                (description, context, tags, embedding_status, photo_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (photo_id,)).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def update_embedding(
        self,
        *,
        photo_id: int,
        embedding_blob: bytes | None,
        embedding_model: str,
        embedding_status: str,
    ) -> None:
        """Persist serialized float32 vector and indexing status."""
        await asyncio.to_thread(
            self._update_embedding_sync,
            photo_id,
            embedding_blob,
            embedding_model,
            embedding_status,
        )

    def _update_embedding_sync(
        self,
        photo_id: int,
        embedding_blob: bytes | None,
        embedding_model: str,
        embedding_status: str,
    ) -> None:
        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                UPDATE album_photos
                SET embedding = ?,
                    embedding_model = ?,
                    embedding_status = ?
                WHERE id = ?
                """,
                (embedding_blob, embedding_model, embedding_status, photo_id),
            )
            conn.commit()

        self._run_sync(_op)

    async def mark_ignored(self, photo_id: int, expires_at: str) -> bool:
        """Transition a buffered photo to 'ignored' if still buffered."""
        return await asyncio.to_thread(self._mark_ignored_sync, photo_id, expires_at)

    def _mark_ignored_sync(self, photo_id: int, expires_at: str) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            cur = conn.execute(
                """
                UPDATE album_photos
                SET status = 'ignored',
                    file_path = NULL,
                    expires_at = ?
                WHERE id = ? AND status = 'buffered'
                """,
                (expires_at, photo_id),
            )
            conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)

        return self._run_sync(_op)

    async def soft_delete_photo(
        self,
        *,
        photo_id: int,
        reason: str = "",
        deleted_at: str,
    ) -> dict[str, Any] | None:
        """Soft-delete a saved photo into Recycle Bin ('deleted')."""
        return await asyncio.to_thread(
            self._soft_delete_photo_sync,
            photo_id,
            reason,
            deleted_at,
        )

    def _soft_delete_photo_sync(
        self,
        photo_id: int,
        reason: str,
        deleted_at: str,
    ) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            cur = conn.execute(
                """
                UPDATE album_photos
                SET status = 'deleted',
                    deleted_at = ?,
                    delete_reason = ?
                WHERE id = ? AND status = 'saved'
                """,
                (deleted_at, reason, photo_id),
            )
            conn.commit()
            if not cur.rowcount or cur.rowcount <= 0:
                return None
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (photo_id,)).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def restore_photo(
        self,
        *,
        photo_id: int,
        embedding_status: str = "pending",
    ) -> dict[str, Any] | None:
        """Restore a soft-deleted photo back to 'saved'."""
        return await asyncio.to_thread(
            self._restore_photo_sync,
            photo_id,
            embedding_status,
        )

    def _restore_photo_sync(self, photo_id: int, embedding_status: str) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            cur = conn.execute(
                """
                UPDATE album_photos
                SET status = 'saved',
                    deleted_at = NULL,
                    delete_reason = '',
                    embedding_status = CASE
                        WHEN embedding IS NOT NULL AND embedding_status = 'ready' THEN 'ready'
                        ELSE ?
                    END
                WHERE id = ? AND status = 'deleted'
                """,
                (embedding_status, photo_id),
            )
            conn.commit()
            if not cur.rowcount or cur.rowcount <= 0:
                return None
            row = conn.execute("SELECT * FROM album_photos WHERE id = ?", (photo_id,)).fetchone()
            return _row_to_dict(row)

        return self._run_sync(_op)

    async def count_saved_in_session(self, session_id: str) -> int:
        """Count total saved photos in a given session."""
        return await asyncio.to_thread(self._count_saved_in_session_sync, session_id)

    def _count_saved_in_session_sync(self, session_id: str) -> int:
        def _op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM album_photos WHERE session_id = ? AND status = 'saved'",
                (session_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

        return self._run_sync(_op)

    async def delete_photos(self, photo_ids: list[int]) -> list[dict[str, Any]]:
        """Delete photo rows by ID in chunks and return deleted rows."""
        if not photo_ids:
            return []
        return await asyncio.to_thread(self._delete_photos_sync, photo_ids)

    def _delete_photos_sync(self, photo_ids: list[int]) -> list[dict[str, Any]]:
        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            deleted: list[dict[str, Any]] = []
            chunk_size = 400
            for idx in range(0, len(photo_ids), chunk_size):
                chunk = photo_ids[idx : idx + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM album_photos WHERE id IN ({placeholders})",
                    tuple(chunk),
                ).fetchall()
                if rows:
                    conn.execute(
                        f"DELETE FROM album_photos WHERE id IN ({placeholders})",
                        tuple(chunk),
                    )
                    deleted.extend(_row_to_dict(r) for r in rows if r is not None)  # type: ignore[misc]
            conn.commit()
            return deleted

        return self._run_sync(_op)

    async def get_expired_buffered(self, now_iso: str) -> list[dict[str, Any]]:
        """List buffered rows whose expires_at <= now_iso."""
        return await asyncio.to_thread(self._get_expired_sync, "buffered", now_iso)

    async def get_expired_ignored(self, now_iso: str) -> list[dict[str, Any]]:
        """List ignored rows whose expires_at <= now_iso."""
        return await asyncio.to_thread(self._get_expired_sync, "ignored", now_iso)

    def _get_expired_sync(self, status: str, now_iso: str) -> list[dict[str, Any]]:
        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            rows = conn.execute(
                """
                SELECT * FROM album_photos
                WHERE status = ? AND expires_at IS NOT NULL AND expires_at <= ?
                ORDER BY id ASC
                """,
                (status, now_iso),
            ).fetchall()
            return [_row_to_dict(r) for r in rows if r is not None]  # type: ignore[misc]

        return self._run_sync(_op)

    async def query_photos(
        self,
        *,
        status: str = "saved",
        session_id: str | None = None,
        tag: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        q: str | None = None,
        page: int = 1,
        page_size: int = 60,
    ) -> tuple[list[dict[str, Any]], int]:
        """Paginated query for the control panel gallery."""
        return await asyncio.to_thread(
            self._query_photos_sync,
            status,
            session_id,
            tag,
            date_from,
            date_to,
            q,
            page,
            page_size,
        )

    def _query_photos_sync(
        self,
        status: str,
        session_id: str | None,
        tag: str | None,
        date_from: str | None,
        date_to: str | None,
        q: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[dict[str, Any]], int]:
        def _op(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], int]:
            clauses: list[str] = []
            params: list[Any] = []

            if status and status != "all":
                clauses.append("status = ?")
                params.append(status)
            if session_id:
                clauses.append("session_id = ?")
                params.append(session_id)
            if tag:
                clauses.append("(',' || tags || ',') LIKE ?")
                params.append(f"%,{tag.strip()},%")
            if date_from:
                clauses.append("COALESCE(saved_at, created_at) >= ?")
                params.append(date_from.strip())
            if date_to:
                dt_end = date_to.strip()
                if len(dt_end) == 10:
                    dt_end = f"{dt_end}T23:59:59Z"
                clauses.append("COALESCE(saved_at, created_at) <= ?")
                params.append(dt_end)

            if q and q.strip():
                query_text = q.strip()
                parsed_id = parse_photo_id(query_text)
                if parsed_id is not None:
                    clauses.append("(id = ? OR description LIKE ? OR context LIKE ? OR tags LIKE ?)")
                    like_pat = f"%{query_text}%"
                    params.extend([parsed_id, like_pat, like_pat, like_pat])
                else:
                    fts_ids: list[int] = []
                    if self._fts_enabled:
                        tokens = [tok for tok in re.findall(r"[\w\u4e00-\u9fff]+", query_text) if tok]
                        if tokens:
                            fts_expr = " OR ".join(f'"{tok}"*' for tok in tokens[:6])
                            try:
                                fts_rows = conn.execute(
                                    "SELECT rowid FROM album_photos_fts WHERE album_photos_fts MATCH ?",
                                    (fts_expr,),
                                ).fetchall()
                                fts_ids = [int(r["rowid"]) for r in fts_rows]
                            except sqlite3.OperationalError:
                                fts_ids = []
                    like_pat = f"%{query_text}%"
                    if fts_ids:
                        id_list = ",".join(str(i) for i in fts_ids[:500])
                        clauses.append(
                            f"(id IN ({id_list}) OR description LIKE ? OR context LIKE ? OR tags LIKE ?)"
                        )
                        params.extend([like_pat, like_pat, like_pat])
                    else:
                        clauses.append("(description LIKE ? OR context LIKE ? OR tags LIKE ?)")
                        params.extend([like_pat, like_pat, like_pat])

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM album_photos {where_sql}",
                tuple(params),
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            safe_page = max(1, int(page))
            safe_size = max(1, min(200, int(page_size)))
            offset = (safe_page - 1) * safe_size

            if status == "saved":
                order_sql = "ORDER BY COALESCE(saved_at, created_at) DESC, id DESC"
            elif status == "deleted":
                order_sql = "ORDER BY COALESCE(deleted_at, created_at) DESC, id DESC"
            else:
                order_sql = "ORDER BY created_at DESC, id DESC"
            rows = conn.execute(
                f"""
                SELECT * FROM album_photos
                {where_sql}
                {order_sql}
                LIMIT ? OFFSET ?
                """,
                tuple(params + [safe_size, offset]),
            ).fetchall()
            items = [_row_to_dict(r) for r in rows if r is not None]
            return items, total  # type: ignore[return-value]

        return self._run_sync(_op)

    async def list_saved_for_search(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """Return all saved photos (including embedding blobs) for hybrid search."""
        return await asyncio.to_thread(self._list_saved_for_search_sync, session_id)

    def _list_saved_for_search_sync(self, session_id: str | None) -> list[dict[str, Any]]:
        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            if session_id:
                rows = conn.execute(
                    """
                    SELECT * FROM album_photos
                    WHERE status = 'saved' AND session_id = ?
                    ORDER BY COALESCE(saved_at, created_at) DESC, id DESC
                    """,
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM album_photos
                    WHERE status = 'saved'
                    ORDER BY COALESCE(saved_at, created_at) DESC, id DESC
                    """
                ).fetchall()
            return [_row_to_dict(r, include_embedding=True) for r in rows if r is not None]  # type: ignore[misc]

        return self._run_sync(_op)

    async def list_pending_embeddings(self, force: bool = False) -> list[dict[str, Any]]:
        """List saved photos needing vector indexing."""
        return await asyncio.to_thread(self._list_pending_embeddings_sync, force)

    def _list_pending_embeddings_sync(self, force: bool) -> list[dict[str, Any]]:
        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            if force:
                rows = conn.execute(
                    "SELECT * FROM album_photos WHERE status = 'saved' ORDER BY id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM album_photos
                    WHERE status = 'saved'
                      AND (embedding IS NULL OR embedding_status IN ('none', 'pending', 'failed'))
                    ORDER BY id ASC
                    """
                ).fetchall()
            return [_row_to_dict(r) for r in rows if r is not None]  # type: ignore[misc]

        return self._run_sync(_op)

    async def get_stats(self, current_embedding_model: str = "") -> dict[str, Any]:
        """Compute counts per status, embedding coverage, model mismatch, and session breakdown."""
        return await asyncio.to_thread(self._get_stats_sync, current_embedding_model)

    def _get_stats_sync(self, current_embedding_model: str = "") -> dict[str, Any]:
        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM album_photos GROUP BY status"
            ).fetchall()
            counts = {"saved": 0, "buffered": 0, "ignored": 0, "deleted": 0}
            for row in status_rows:
                key = str(row["status"])
                counts[key] = int(row["cnt"])

            emb_rows = conn.execute(
                """
                SELECT embedding_status, COUNT(*) AS cnt
                FROM album_photos
                WHERE status = 'saved'
                GROUP BY embedding_status
                """
            ).fetchall()
            emb_counts: dict[str, int] = {"ready": 0, "pending": 0, "failed": 0, "none": 0}
            for row in emb_rows:
                emb_counts[str(row["embedding_status"] or "none")] = int(row["cnt"])

            sess_rows = conn.execute(
                """
                SELECT
                    session_id,
                    SUM(CASE WHEN status = 'saved' THEN 1 ELSE 0 END) AS saved_count,
                    SUM(CASE WHEN status = 'buffered' THEN 1 ELSE 0 END) AS buffered_count,
                    SUM(CASE WHEN status = 'ignored' THEN 1 ELSE 0 END) AS ignored_count,
                    SUM(CASE WHEN status = 'deleted' THEN 1 ELSE 0 END) AS deleted_count,
                    MAX(created_at) AS last_active_at
                FROM album_photos
                GROUP BY session_id
                ORDER BY last_active_at DESC
                """
            ).fetchall()
            sessions = [dict(r) for r in sess_rows]

            tag_rows = conn.execute(
                "SELECT tags FROM album_photos WHERE status = 'saved' AND tags != ''"
            ).fetchall()
            tag_freq: dict[str, int] = {}
            for r in tag_rows:
                for t in str(r["tags"]).split(","):
                    t_clean = t.strip()
                    if t_clean:
                        tag_freq[t_clean] = tag_freq.get(t_clean, 0) + 1
            top_tags = [
                {"tag": k, "count": v}
                for k, v in sorted(tag_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:30]
            ]

            saved_total = counts.get("saved", 0)
            ready_total = emb_counts.get("ready", 0)
            coverage = round((ready_total / saved_total) * 100, 1) if saved_total > 0 else 100.0

            mismatched = 0
            clean_model = (current_embedding_model or "").strip()
            if clean_model and ready_total > 0:
                mm_row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM album_photos
                    WHERE status = 'saved'
                      AND embedding_status = 'ready'
                      AND embedding_model != ''
                      AND embedding_model != ?
                    """,
                    (clean_model,),
                ).fetchone()
                mismatched = int(mm_row["cnt"]) if mm_row else 0

            return {
                "counts": counts,
                "embedding": {
                    "ready": ready_total,
                    "pending": emb_counts.get("pending", 0) + emb_counts.get("none", 0),
                    "failed": emb_counts.get("failed", 0),
                    "total_saved": saved_total,
                    "coverage_pct": coverage,
                    "current_model": clean_model,
                    "mismatched": mismatched,
                },
                "sessions": sessions,
                "top_tags": top_tags,
            }

        return self._run_sync(_op)
