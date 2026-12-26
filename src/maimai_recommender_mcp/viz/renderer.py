"""Rust `resvg-py` SVG rasterizer with PNG/WebP auto-switching and CJK SVG fallback."""

from __future__ import annotations

import asyncio
import io
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import resvg_py
from PIL import Image

ImageFormatMode = Literal["auto", "png", "webp"]

DEFAULT_MAX_PNG_BYTES = 1_200_000
DEFAULT_WEBP_QUALITY = 90

# Hiragana, Katakana, CJK Extension A, CJK Unified Ideographs, Compatibility Ideographs, Hangul, CJK/Fullwidth punct.
_CJK_RE = re.compile(
    r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]"
)
_SVG_OPEN_TAG_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_WIDTH_ATTR_RE = re.compile(r"""\bwidth\s*=\s*["']?([0-9]+(?:\.[0-9]+)?)""", re.IGNORECASE)
_HEIGHT_ATTR_RE = re.compile(r"""\bheight\s*=\s*["']?([0-9]+(?:\.[0-9]+)?)""", re.IGNORECASE)
_VIEWBOX_ATTR_RE = re.compile(
    r"""\bviewBox\s*=\s*["']\s*[-+0-9.]+\s+[-+0-9.]+\s+([0-9]+(?:\.[0-9]+)?)\s+([0-9]+(?:\.[0-9]+)?)""",
    re.IGNORECASE,
)
_UNSAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")

_MIME_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}


@dataclass(frozen=True)
class RenderResult:
    """Output artifact produced by `SvgRasterizer`."""

    data: bytes
    mime_type: str
    width: int
    height: int
    saved_path: Path | None = None


def contains_cjk(text: str) -> bool:
    """Return True if `text` contains Chinese, Japanese, or Korean characters."""
    return bool(_CJK_RE.search(text))


def _parse_svg_dimensions(
    svg_string: str,
    width: int | None,
    height: int | None,
) -> tuple[int, int]:
    parsed_w = width
    parsed_h = height
    match = _SVG_OPEN_TAG_RE.search(svg_string)
    tag = match.group(0) if match else ""
    if parsed_w is None:
        wm = _WIDTH_ATTR_RE.search(tag)
        if wm:
            parsed_w = int(round(float(wm.group(1))))
    if parsed_h is None:
        hm = _HEIGHT_ATTR_RE.search(tag)
        if hm:
            parsed_h = int(round(float(hm.group(1))))
    if parsed_w is None or parsed_h is None:
        vb = _VIEWBOX_ATTR_RE.search(tag)
        if vb:
            if parsed_w is None:
                parsed_w = int(round(float(vb.group(1))))
            if parsed_h is None:
                parsed_h = int(round(float(vb.group(2))))
    return int(parsed_w or 0), int(parsed_h or 0)


def _sanitize_stem(stem: str | None) -> str:
    if not stem:
        return "card"
    cleaned = _UNSAFE_STEM_RE.sub("_", stem.strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        return "card"
    return cleaned[:100]


def _encode_webp(png_bytes: bytes, *, quality: int = DEFAULT_WEBP_QUALITY) -> tuple[bytes, int, int]:
    with Image.open(io.BytesIO(png_bytes)) as img:
        w, h = img.size
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=quality, method=4)
        return buf.getvalue(), w, h


def _write_output_file(save_to_dir: Path, stem: str, mime_type: str, data: bytes) -> Path:
    save_to_dir.mkdir(parents=True, exist_ok=True)
    ext = _MIME_TO_EXT.get(mime_type, ".bin")
    safe_stem = _sanitize_stem(stem)
    dest = (save_to_dir / f"{safe_stem}{ext}").resolve()
    if dest.parent != save_to_dir.resolve():
        raise ValueError(f"Unsafe output filename stem: {stem!r}")
    tmp_path = save_to_dir / f".{dest.name}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    try:
        tmp_path.write_bytes(data)
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


class SvgRasterizer:
    """Renders SVG posters to PNG/WebP via Rust `resvg-py`, with safe SVG fallback."""

    def rasterize_sync(
        self,
        svg_string: str,
        *,
        width: int | None = None,
        height: int | None = None,
        font_files: Sequence[str] = (),
        resources_dir: Path | None = None,
        image_format: ImageFormatMode = "auto",
        max_png_bytes: int = DEFAULT_MAX_PNG_BYTES,
        skip_system_fonts: bool = False,
        sans_serif_family: str | None = None,
        webp_quality: int = DEFAULT_WEBP_QUALITY,
    ) -> RenderResult:
        """Rasterize an SVG string synchronously to PNG, WebP, or UTF-8 SVG fallback."""
        fonts = [str(f) for f in font_files if f]
        if not fonts and contains_cjk(svg_string):
            out_w, out_h = _parse_svg_dimensions(svg_string, width, height)
            return RenderResult(
                data=svg_string.encode("utf-8"),
                mime_type="image/svg+xml",
                width=out_w,
                height=out_h,
            )

        png_bytes = resvg_py.svg_to_bytes(
            svg_string=svg_string,
            width=width,
            height=height,
            font_files=fonts or None,
            resources_dir=str(resources_dir) if resources_dir is not None else None,
            skip_system_fonts=skip_system_fonts,
            sans_serif_family=sans_serif_family,
        )

        if image_format == "webp" or (image_format == "auto" and len(png_bytes) > max_png_bytes):
            webp_bytes, actual_w, actual_h = _encode_webp(png_bytes, quality=webp_quality)
            return RenderResult(
                data=webp_bytes,
                mime_type="image/webp",
                width=actual_w,
                height=actual_h,
            )

        with Image.open(io.BytesIO(png_bytes)) as img:
            actual_w, actual_h = img.size
        return RenderResult(
            data=png_bytes,
            mime_type="image/png",
            width=actual_w,
            height=actual_h,
        )

    async def render(
        self,
        svg_string: str,
        *,
        width: int | None = None,
        height: int | None = None,
        font_files: Sequence[str] = (),
        resources_dir: Path | None = None,
        image_format: ImageFormatMode = "auto",
        max_png_bytes: int = DEFAULT_MAX_PNG_BYTES,
        save_to_dir: Path | None = None,
        filename_stem: str | None = None,
        skip_system_fonts: bool = False,
        sans_serif_family: str | None = None,
        webp_quality: int = DEFAULT_WEBP_QUALITY,
    ) -> RenderResult:
        """Rasterize in a worker thread and optionally persist to `save_to_dir` (`0o600`)."""
        result = await asyncio.to_thread(
            self.rasterize_sync,
            svg_string,
            width=width,
            height=height,
            font_files=font_files,
            resources_dir=resources_dir,
            image_format=image_format,
            max_png_bytes=max_png_bytes,
            skip_system_fonts=skip_system_fonts,
            sans_serif_family=sans_serif_family,
            webp_quality=webp_quality,
        )
        if save_to_dir is None:
            return result

        saved_path = await asyncio.to_thread(
            _write_output_file,
            Path(save_to_dir),
            filename_stem or "card",
            result.mime_type,
            result.data,
        )
        return RenderResult(
            data=result.data,
            mime_type=result.mime_type,
            width=result.width,
            height=result.height,
            saved_path=saved_path,
        )


__all__ = [
    "DEFAULT_MAX_PNG_BYTES",
    "DEFAULT_WEBP_QUALITY",
    "ImageFormatMode",
    "RenderResult",
    "SvgRasterizer",
    "contains_cjk",
]
