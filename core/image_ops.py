"""Non-blocking image inspection, hashing, EXIF rotation, and WebP thumbnail generation."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import mimetypes
import shutil
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from astrbot.api import logger

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - fallback when Pillow is absent in minimal envs
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

DISALLOWED_EXTENSIONS = {
    ".gif",
    ".tgs",
    ".webm",
    ".mp4",
    ".mov",
    ".mkv",
    ".avi",
    ".apng",
}

ALLOWED_IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".heic",
    ".heif",
    ".tiff",
    ".tif",
}


class ImageRejectedError(ValueError):
    """Raised when an incoming media item is filtered out (non-static, sticker, or too small)."""


@dataclass(frozen=True)
class StagedImage:
    """Result of staging a validated photo into temp/ and thumbs/."""

    file_path: str
    thumb_path: str
    sha256: str
    width: int
    height: int
    file_size: int


def safe_resolve(data_dir: Path, rel_path: str) -> Path:
    """Resolve a relative path strictly inside data_dir, blocking traversal."""
    if not rel_path or rel_path.startswith(("/", "\\")):
        raise ValueError(f"Invalid relative path: {rel_path!r}")
    root = Path(data_dir).resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Path traversal blocked: {rel_path!r}")
    return target


def guess_image_mime(rel_path: str | Path) -> str:
    """Guess image MIME type with reliable defaults for modern formats."""
    ext = Path(rel_path).suffix.lower()
    if ext == ".webp":
        return "image/webp"
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    guessed, _ = mimetypes.guess_type(str(rel_path))
    return guessed or "application/octet-stream"


def _detect_format_from_bytes(head: bytes, orig_ext: str) -> str:
    """Detect container format from magic bytes, returning normalized suffix or rejection tag."""
    if len(head) >= 6 and head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(head) >= 2 and head[:2] == b"\x1f\x8b":
        return "tgs"
    if len(head) >= 4 and head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"):
            return ".heic"
        return "mp4"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(head) >= 3 and head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(head) >= 2 and head[:2] == b"BM":
        return ".bmp"
    if orig_ext in ALLOWED_IMAGE_EXTENSIONS:
        return orig_ext
    if orig_ext in DISALLOWED_EXTENSIONS:
        return orig_ext.lstrip(".")
    return ""


def _parse_png_size(data: bytes) -> tuple[int, int]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    return 0, 0


def _parse_jpeg_size(data: bytes) -> tuple[int, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return 0, 0
    idx = 2
    n = len(data)
    while idx + 4 < n:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < n and data[idx] == 0xFF:
            idx += 1
        if idx >= n:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if idx + 2 > n:
            break
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if idx + 7 <= n:
                h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                return int(w), int(h)
            break
        if seg_len < 2:
            break
        idx += seg_len
    return 0, 0


def _inspect_webp_bytes(data: bytes) -> tuple[bool, bool, int, int]:
    """Inspect RIFF WEBP chunks for animation, alpha, and dimensions.

    Returns:
        (is_animated, has_alpha, width, height)
    """
    is_animated = False
    has_alpha = False
    width = 0
    height = 0
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False, False, 0, 0

    pos = 12
    total = len(data)
    while pos + 8 <= total:
        chunk_id = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        payload_start = pos + 8
        payload_end = min(total, payload_start + chunk_size)

        if chunk_id in (b"ANIM", b"ANMF"):
            is_animated = True
        elif chunk_id == b"ALPH":
            has_alpha = True
        elif chunk_id == b"VP8X" and payload_end - payload_start >= 10:
            flags = data[payload_start]
            if flags & 0x02:
                is_animated = True
            if flags & 0x10:
                has_alpha = True
            w_minus_1 = int.from_bytes(data[payload_start + 4 : payload_start + 7], "little")
            h_minus_1 = int.from_bytes(data[payload_start + 7 : payload_start + 10], "little")
            width = w_minus_1 + 1
            height = h_minus_1 + 1
        elif chunk_id == b"VP8 " and width == 0 and payload_end - payload_start >= 10:
            if data[payload_start + 3 : payload_start + 6] == b"\x9d\x01\x2a":
                raw_w, raw_h = struct.unpack("<HH", data[payload_start + 6 : payload_start + 10])
                width = raw_w & 0x3FFF
                height = raw_h & 0x3FFF
        elif chunk_id == b"VP8L" and width == 0 and payload_end - payload_start >= 5:
            if data[payload_start] == 0x2F:
                bits = struct.unpack("<I", data[payload_start + 1 : payload_start + 5])[0]
                width = (bits & 0x3FFF) + 1
                height = ((bits >> 14) & 0x3FFF) + 1
                if (bits >> 28) & 0x01:
                    has_alpha = True

        pos = payload_start + chunk_size + (chunk_size % 2)
    return is_animated, has_alpha, width, height


def _inspect_and_stage_sync(
    source: Path | str | bytes,
    data_dir: Path,
    min_image_kb: int,
    orig_name: str = "",
    max_image_mb: int = 20,
) -> StagedImage:
    max_bytes = max(0, int(max_image_mb)) * 1024 * 1024
    if isinstance(source, (bytes, bytearray)):
        raw_bytes = bytes(source)
        if max_bytes > 0 and len(raw_bytes) > max_bytes:
            raise ImageRejectedError(f"Image exceeds max size threshold ({len(raw_bytes)} > {max_bytes} bytes)")
        orig_ext = Path(orig_name).suffix.lower() if orig_name else ""
    else:
        src_path = Path(source)
        if not src_path.is_file():
            raise ImageRejectedError(f"Source image file does not exist: {src_path}")
        orig_ext = src_path.suffix.lower() or (Path(orig_name).suffix.lower() if orig_name else "")
        if orig_ext in DISALLOWED_EXTENSIONS:
            raise ImageRejectedError(f"Disallowed media extension: {orig_ext}")
        stat_size = src_path.stat().st_size
        if max_bytes > 0 and stat_size > max_bytes:
            raise ImageRejectedError(f"Image exceeds max size threshold ({stat_size} > {max_bytes} bytes)")
        raw_bytes = src_path.read_bytes()

    file_size = len(raw_bytes)
    min_bytes = max(0, int(min_image_kb)) * 1024
    if file_size < min_bytes:
        raise ImageRejectedError(f"Image smaller than minimum threshold ({file_size} < {min_bytes} bytes)")

    detected_ext = _detect_format_from_bytes(raw_bytes[:64], orig_ext)
    if not detected_ext or not detected_ext.startswith("."):
        raise ImageRejectedError(f"Unsupported or animated media format: {detected_ext or orig_ext}")
    if detected_ext in DISALLOWED_EXTENSIONS:
        raise ImageRejectedError(f"Disallowed media format: {detected_ext}")

    width = 0
    height = 0

    if detected_ext == ".webp":
        is_anim, has_alpha, webp_w, webp_h = _inspect_webp_bytes(raw_bytes)
        if is_anim:
            raise ImageRejectedError("Animated WebP skipped")
        if has_alpha:
            raise ImageRejectedError("Transparent WebP sticker skipped")
        if webp_w > 0 and webp_h > 0 and max(webp_w, webp_h) <= 512:
            raise ImageRejectedError(f"Small WebP sticker skipped ({webp_w}x{webp_h})")
        width, height = webp_w, webp_h

    pil_img = None
    if Image is not None:
        try:
            pil_img = Image.open(io.BytesIO(raw_bytes))
            n_frames = getattr(pil_img, "n_frames", 1)
            if n_frames and n_frames > 1:
                raise ImageRejectedError(f"Multi-frame animated image skipped (frames={n_frames})")
            if pil_img.size[0] * pil_img.size[1] > 80_000_000:
                raise ImageRejectedError(f"Image resolution too large ({pil_img.size[0]}x{pil_img.size[1]})")
            if detected_ext == ".webp":
                if pil_img.mode in ("RGBA", "LA", "PA"):
                    raise ImageRejectedError(f"Transparent WebP mode skipped ({pil_img.mode})")
                if max(pil_img.size) <= 512:
                    raise ImageRejectedError(f"Small WebP sticker skipped ({pil_img.size})")
            if ImageOps is not None:
                pil_img = ImageOps.exif_transpose(pil_img)
            width, height = pil_img.size
        except ImageRejectedError:
            if pil_img is not None:
                pil_img.close()
            raise
        except getattr(Image, "DecompressionBombError", ValueError) as exc:
            if pil_img is not None:
                pil_img.close()
            raise ImageRejectedError(f"Decompression bomb image skipped: {exc}") from exc
        except Exception as exc:
            if pil_img is not None:
                pil_img.close()
                pil_img = None
            logger.debug("Pillow open fallback for %s: %s", detected_ext, exc)

    if width == 0 or height == 0:
        if detected_ext == ".png":
            width, height = _parse_png_size(raw_bytes)
        elif detected_ext in (".jpg", ".jpeg"):
            width, height = _parse_jpeg_size(raw_bytes)

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    stem = f"{ts_tag}_{sha256[:12]}"

    temp_rel = f"temp/{stem}{detected_ext}"
    thumb_rel = f"thumbs/{stem}.webp"

    temp_abs = safe_resolve(data_dir, temp_rel)
    thumb_abs = safe_resolve(data_dir, thumb_rel)
    temp_abs.parent.mkdir(parents=True, exist_ok=True)
    thumb_abs.parent.mkdir(parents=True, exist_ok=True)

    temp_abs.write_bytes(raw_bytes)

    thumb_written = False
    if pil_img is not None:
        try:
            thumb_copy = pil_img.copy()
            if thumb_copy.mode not in ("RGB", "RGBA"):
                thumb_copy = thumb_copy.convert("RGB")
            thumb_copy.thumbnail((400, 400))
            thumb_copy.save(thumb_abs, format="WEBP", quality=82, method=4)
            thumb_copy.close()
            thumb_written = True
        except Exception as exc:
            logger.warning("Failed to encode WebP thumbnail, falling back to raw copy: %s", exc)
        finally:
            pil_img.close()

    if not thumb_written:
        thumb_rel = f"thumbs/{stem}{detected_ext}"
        thumb_abs = safe_resolve(data_dir, thumb_rel)
        thumb_abs.write_bytes(raw_bytes)

    return StagedImage(
        file_path=temp_rel,
        thumb_path=thumb_rel,
        sha256=sha256,
        width=int(width),
        height=int(height),
        file_size=int(file_size),
    )


async def inspect_and_stage_image(
    source: Path | str | bytes,
    data_dir: Path,
    min_image_kb: int = 10,
    orig_name: str = "",
    max_image_mb: int = 20,
) -> StagedImage:
    """Validate, hash, stage original in temp/, and generate WebP thumbnail off the loop."""
    return await asyncio.to_thread(
        _inspect_and_stage_sync,
        source,
        data_dir,
        min_image_kb,
        orig_name,
        max_image_mb,
    )


def _move_temp_to_saved_sync(
    data_dir: Path,
    temp_rel_path: str,
    sha256: str,
    saved_dt: datetime | None = None,
) -> str:
    dt = saved_dt or datetime.now(timezone.utc)
    src_abs = safe_resolve(data_dir, temp_rel_path)
    if not src_abs.is_file():
        raise FileNotFoundError(f"Staged temp image missing: {temp_rel_path}")
    ext = src_abs.suffix.lower() or ".jpg"
    month_dir = dt.strftime("%Y-%m")
    fname = f"{dt.strftime('%Y%m%d_%H%M%S')}_{sha256[:10]}{ext}"
    dest_rel = f"photos/{month_dir}/{fname}"
    dest_abs = safe_resolve(data_dir, dest_rel)
    dest_abs.parent.mkdir(parents=True, exist_ok=True)
    if dest_abs.exists():
        fname = f"{dt.strftime('%Y%m%d_%H%M%S_%f')}_{sha256[:10]}{ext}"
        dest_rel = f"photos/{month_dir}/{fname}"
        dest_abs = safe_resolve(data_dir, dest_rel)
    shutil.move(str(src_abs), str(dest_abs))
    return dest_rel


async def move_temp_to_saved(
    data_dir: Path,
    temp_rel_path: str,
    sha256: str,
    saved_dt: datetime | None = None,
) -> str:
    """Move a staged temp file into permanent photos/YYYY-MM/ storage off the loop."""
    return await asyncio.to_thread(_move_temp_to_saved_sync, data_dir, temp_rel_path, sha256, saved_dt)


def _safe_unlink_sync(data_dir: Path, rel_path: str | None) -> bool:
    if not rel_path:
        return False
    try:
        target = safe_resolve(data_dir, rel_path)
    except ValueError:
        return False
    if target.is_file():
        try:
            target.unlink()
            return True
        except OSError as exc:
            logger.warning("Failed to unlink %s: %s", target, exc)
    return False


async def safe_unlink(data_dir: Path, rel_path: str | None) -> bool:
    """Safely delete a relative file under data_dir off the event loop."""
    return await asyncio.to_thread(_safe_unlink_sync, data_dir, rel_path)


def _file_exists_sync(data_dir: Path, rel_path: str | None) -> bool:
    if not rel_path:
        return False
    try:
        return safe_resolve(data_dir, rel_path).is_file()
    except ValueError:
        return False


async def file_exists(data_dir: Path, rel_path: str | None) -> bool:
    """Check file existence off the event loop."""
    return await asyncio.to_thread(_file_exists_sync, data_dir, rel_path)


def _read_file_data_url_sync(data_dir: Path, rel_path: str, default_mime: str = "image/webp") -> str | None:
    try:
        target = safe_resolve(data_dir, rel_path)
    except ValueError:
        return None
    if not target.is_file():
        return None
    raw = target.read_bytes()
    mime = guess_image_mime(rel_path) or default_mime
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


async def read_file_data_url(
    data_dir: Path,
    rel_path: str,
    default_mime: str = "image/webp",
) -> str | None:
    """Read a media file off the event loop and encode as a data URL for sandboxed iframe views."""
    return await asyncio.to_thread(_read_file_data_url_sync, data_dir, rel_path, default_mime)


def _compute_disk_usage_sync(data_dir: Path) -> dict[str, float]:
    buckets = {"photos": 0, "temp": 0, "thumbs": 0, "db": 0}
    root = Path(data_dir)
    if not root.exists():
        return {"total_mb": 0.0, "photos_mb": 0.0, "temp_mb": 0.0, "thumbs_mb": 0.0}

    for folder in ("photos", "temp", "thumbs"):
        sub = root / folder
        if sub.exists():
            for p in sub.rglob("*"):
                if p.is_file():
                    try:
                        buckets[folder] += p.stat().st_size
                    except OSError:
                        pass

    for db_name in ("album.db", "album.db-wal", "album.db-shm"):
        db_file = root / db_name
        if db_file.is_file():
            try:
                buckets["db"] += db_file.stat().st_size
            except OSError:
                pass

    total = sum(buckets.values())
    mb = 1024.0 * 1024.0
    return {
        "total_mb": round(total / mb, 2),
        "photos_mb": round(buckets["photos"] / mb, 2),
        "temp_mb": round(buckets["temp"] / mb, 2),
        "thumbs_mb": round(buckets["thumbs"] / mb, 2),
    }


async def compute_disk_usage_mb(data_dir: Path) -> dict[str, float]:
    """Compute disk usage across album subdirectories off the event loop."""
    return await asyncio.to_thread(_compute_disk_usage_sync, data_dir)
