"""Reusable SVG 1.1/2.0 building blocks for ``circle`` theme poster cards.

Compatibility notes for ``resvg-py``:
- Uses explicit SVG attributes (``fill-opacity``, ``stroke-opacity``, ``stop-opacity``)
  instead of CSS ``rgba()`` strings.
- Avoids ``<foreignObject>`` and CSS-only layout features.
- Renders crisp geometric vector icons instead of Unicode emoji to prevent tofu
  boxes on headless Linux servers with CJK-only font packs.
"""

from __future__ import annotations

import hashlib
import html
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    CardTheme,
    difficulty_style,
    rating_tier_style,
    resolve_font_stack,
    tone_style,
)

_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]")


@dataclass(frozen=True, slots=True)
class PillItem:
    """Compact pill descriptor for row/wrap pill walls."""

    text: str
    bg: str
    border: str
    fg: str
    dot: str | None = None


@dataclass(frozen=True, slots=True)
class MetricChip:
    """Compact labeled metric chip rendered inside a ``SongCard`` focal band."""

    label: str
    value: str
    bg: str
    border: str
    label_fg: str
    value_fg: str


def clean_text(value: object) -> str:
    """Convert any value to string and strip XML 1.0 illegal control characters."""
    return _XML_INVALID_RE.sub("", str(value))


def esc(value: object) -> str:
    """Escape dynamic text safely for XML/SVG text nodes and attributes."""
    return html.escape(clean_text(value), quote=True)


def safe_svg_id(raw: str, prefix: str = "id") -> str:
    """Produce a deterministic, XML-valid SVG element ID."""
    cleaned = _SAFE_ID_RE.sub("_", clean_text(raw)).strip("_")
    digest = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:8]
    head = cleaned[:18] if cleaned else "x"
    return f"{prefix}-{head}-{digest}"


def clamp_finite(value: object, lo: float, hi: float, default: float = 0.0) -> float:
    """Clamp numeric value to ``[lo, hi]``, substituting ``default`` for NaN/inf."""
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def safe_finite(value: object) -> float | None:
    """Return finite float or ``None``."""
    if value is None:
        return None
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def visual_units(text: str) -> float:
    """Estimate rendered width in em-units with CJK wide-character handling."""
    units = 0.0
    for ch in text:
        ea = unicodedata.east_asian_width(ch)
        if ea in ("W", "F"):
            units += 1.04
        elif ch.isupper():
            units += 0.68
        elif ch.isdigit() or ch in "+-":
            units += 0.58
        elif ch.isspace():
            units += 0.30
        elif ch in "ilI.,:;'|!":
            units += 0.34
        elif ch in "MWmw":
            units += 0.84
        else:
            units += 0.55
    return units


def truncate_visual(text: str, max_units: float) -> str:
    """Truncate text so its estimated visual width fits within ``max_units`` ems."""
    cleaned = clean_text(text).strip()
    if max_units <= 0:
        return ""
    if visual_units(cleaned) <= max_units:
        return cleaned
    ellipsis = "…"
    budget = max(0.0, max_units - visual_units(ellipsis))
    out: list[str] = []
    acc = 0.0
    for ch in cleaned:
        w = visual_units(ch)
        if acc + w > budget:
            break
        out.append(ch)
        acc += w
    return ("".join(out).rstrip() + ellipsis) if out else ellipsis


def wrap_visual_lines(text: str, max_units: float, max_lines: int = 2) -> list[str]:
    """Wrap text greedily by CJK visual units into at most ``max_lines`` lines."""
    cleaned = re.sub(r"\s+", " ", clean_text(text).strip())
    if not cleaned:
        return []
    if max_lines <= 1 or visual_units(cleaned) <= max_units:
        return [truncate_visual(cleaned, max_units)]

    lines: list[str] = []
    cur: list[str] = []
    acc = 0.0
    idx = 0
    n = len(cleaned)
    while idx < n:
        ch = cleaned[idx]
        w = visual_units(ch)
        if cur and acc + w > max_units:
            lines.append("".join(cur).rstrip())
            if len(lines) >= max_lines - 1:
                rest = cleaned[idx:].lstrip()
                lines.append(truncate_visual(rest, max_units))
                return lines
            cur = []
            acc = 0.0
            if ch.isspace():
                idx += 1
                continue
        cur.append(ch)
        acc += w
        idx += 1
    if cur:
        lines.append("".join(cur).rstrip())
    return lines[:max_lines]


def _safe_href(href: str | None) -> str | None:
    """Allow safe image hrefs (data URIs, https/http, or relative paths)."""
    if not href:
        return None
    cleaned = clean_text(href).strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower.startswith("javascript:") or lower.startswith("vbscript:"):
        return None
    return cleaned


def _song_monogram(title: str) -> str:
    """Extract a crisp 1-2 character monogram for missing cover placeholders."""
    cleaned = clean_text(title).strip()
    if not cleaned:
        return "DX"
    first = cleaned[0]
    ea = unicodedata.east_asian_width(first)
    if ea in ("W", "F"):
        return first
    alnum = "".join(ch for ch in cleaned[:6] if ch.isalnum())
    return (alnum[:2] or first).upper()


def svg_open(
    width: int,
    height: int,
    *,
    aria_label: str,
    font_family: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Return opening ``<svg>`` root tag with explicit font stack."""
    stack = resolve_font_stack(font_family)
    safe_stack = html.escape(stack, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'font-family="{safe_stack}" role="img" aria-label="{esc(aria_label)}">'
    )


def svg_close() -> str:
    return "</svg>"


def _render_vector_icon(icon: str, cx: float, cy: float, size: float, color: str) -> str:
    """Render minimal geometric vector icons (zero emoji dependency)."""
    r = size / 2.0
    if icon == "warn":
        top_y = cy - r * 0.92
        bot_y = cy + r * 0.85
        return (
            f'<path d="M {cx:.1f} {top_y:.1f} L {cx + r:.1f} {bot_y:.1f} '
            f'L {cx - r:.1f} {bot_y:.1f} Z" fill="{color}" fill-opacity="0.16" '
            f'stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>'
            f'<line x1="{cx:.1f}" y1="{cy - r * 0.28:.1f}" x2="{cx:.1f}" y2="{cy + r * 0.26:.1f}" '
            f'stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>'
            f'<circle cx="{cx:.1f}" cy="{cy + r * 0.56:.1f}" r="1.15" fill="{color}"/>'
        )
    if icon == "check":
        return (
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.92:.1f}" '
            f'fill="{color}" fill-opacity="0.16" stroke="{color}" stroke-width="1.8"/>'
            f'<path d="M {cx - r * 0.42:.1f} {cy + r * 0.02:.1f} '
            f'L {cx - r * 0.12:.1f} {cy + r * 0.34:.1f} '
            f'L {cx + r * 0.46:.1f} {cy - r * 0.30:.1f}" fill="none" '
            f'stroke="{color}" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    if icon == "target":
        return (
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.9:.1f}" fill="none" stroke="{color}" stroke-width="1.6"/>'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.48:.1f}" fill="none" stroke="{color}" stroke-width="1.5"/>'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.18:.1f}" fill="{color}"/>'
        )
    if icon == "bolt":
        return (
            f'<path d="M {cx + r * 0.15:.1f} {cy - r * 0.95:.1f} '
            f'L {cx - r * 0.55:.1f} {cy + r * 0.08:.1f} '
            f'L {cx + r * 0.05:.1f} {cy + r * 0.08:.1f} '
            f'L {cx - r * 0.18:.1f} {cy + r * 0.95:.1f} '
            f'L {cx + r * 0.58:.1f} {cy - r * 0.12:.1f} '
            f'L {cx - r * 0.02:.1f} {cy - r * 0.12:.1f} Z" fill="{color}"/>'
        )
    # Default "info" circle icon.
    return (
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.92:.1f}" '
        f'fill="{color}" fill-opacity="0.14" stroke="{color}" stroke-width="1.7"/>'
        f'<circle cx="{cx:.1f}" cy="{cy - r * 0.36:.1f}" r="1.2" fill="{color}"/>'
        f'<line x1="{cx:.1f}" y1="{cy - r * 0.06:.1f}" x2="{cx:.1f}" y2="{cy + r * 0.48:.1f}" '
        f'stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>'
    )


def render_canvas_shell(
    width: int,
    height: int,
    theme: CardTheme = CIRCLE_THEME,
    *,
    font_family: str | None = None,
    rating_for_plate: int | None = None,
    accent_glow: str | None = None,
    extra_defs: str = "",
) -> str:
    """Render shared ``<defs>`` plus maimai DX ``circle`` sky-blue backdrop."""
    stack = resolve_font_stack(font_family)
    glow_color = accent_glow or theme.decor_secondary
    tier = rating_tier_style(rating_for_plate if rating_for_plate is not None else 0)
    tier_stops = "".join(
        f'<stop offset="{off}" stop-color="{col}"/>' for off, col in tier.stops
    )

    parts: list[str] = [
        "<defs>",
        f'  <clipPath id="canvas-clip"><rect x="0" y="0" width="{width}" height="{height}" rx="24"/></clipPath>',
        '  <linearGradient id="canvas-bg" x1="0%" y1="0%" x2="100%" y2="100%">',
        f'    <stop offset="0%" stop-color="{theme.canvas_top}"/>',
        f'    <stop offset="48%" stop-color="{theme.canvas_mid}"/>',
        f'    <stop offset="100%" stop-color="{theme.canvas_bot}"/>',
        "  </linearGradient>",
        '  <radialGradient id="glow-tl" cx="50%" cy="50%" r="50%">',
        f'    <stop offset="0%" stop-color="{theme.decor_secondary}" stop-opacity="0.22"/>',
        f'    <stop offset="100%" stop-color="{theme.canvas_mid}" stop-opacity="0"/>',
        "  </radialGradient>",
        '  <radialGradient id="glow-br" cx="50%" cy="50%" r="50%">',
        f'    <stop offset="0%" stop-color="{glow_color}" stop-opacity="0.16"/>',
        f'    <stop offset="60%" stop-color="{theme.decor_accent}" stop-opacity="0.09"/>',
        f'    <stop offset="100%" stop-color="{theme.canvas_bot}" stop-opacity="0"/>',
        "  </radialGradient>",
        '  <linearGradient id="dx-pill-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        f'    <stop offset="0%" stop-color="{theme.dx_grad_start}"/>',
        f'    <stop offset="50%" stop-color="{theme.dx_grad_mid}"/>',
        f'    <stop offset="100%" stop-color="{theme.dx_grad_end}"/>',
        "  </linearGradient>",
        '  <linearGradient id="rating-plate-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        f"    {tier_stops}",
        "  </linearGradient>",
        '  <linearGradient id="brand-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        f'    <stop offset="0%" stop-color="{theme.brand_primary}"/>',
        f'    <stop offset="100%" stop-color="{theme.brand_secondary}"/>',
        "  </linearGradient>",
        '  <linearGradient id="b15-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        f'    <stop offset="0%" stop-color="{theme.violet}"/>',
        '    <stop offset="100%" stop-color="#a855f7"/>',
        "  </linearGradient>",
        '  <linearGradient id="gloss-overlay" x1="0%" y1="0%" x2="0%" y2="100%">',
        '    <stop offset="0%" stop-color="#ffffff" stop-opacity="0.46"/>',
        '    <stop offset="55%" stop-color="#ffffff" stop-opacity="0.10"/>',
        '    <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>',
        "  </linearGradient>",
        '  <linearGradient id="band-grad" x1="0%" y1="0%" x2="100%" y2="100%">',
        '    <stop offset="0%" stop-color="#ffffff" stop-opacity="0.42"/>',
        '    <stop offset="100%" stop-color="#bae6fd" stop-opacity="0.16"/>',
        "  </linearGradient>",
        '  <filter id="shadow-panel" x="-4%" y="-6%" width="108%" height="118%">',
        f'    <feDropShadow dx="0" dy="6" stdDeviation="10" flood-color="{theme.shadow_color}" flood-opacity="0.08"/>',
        "  </filter>",
        '  <pattern id="circle-dots" width="32" height="32" patternUnits="userSpaceOnUse">',
        f'    <circle cx="8" cy="8" r="1.5" fill="{theme.decor_secondary}" fill-opacity="0.18"/>',
        f'    <circle cx="24" cy="24" r="1.0" fill="{theme.decor_primary}" fill-opacity="0.14"/>',
        "  </pattern>",
        f"  {extra_defs}" if extra_defs else "",
        f"  <style>text {{ font-family: {stack}; }}</style>",
        "</defs>",
        # Clipped sky-blue backdrop and iconic circle-theme bubbles / ribbons.
        '<g clip-path="url(#canvas-clip)">',
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="url(#canvas-bg)"/>',
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="url(#circle-dots)"/>',
        f'  <circle cx="120" cy="70" r="340" fill="url(#glow-tl)"/>',
        f'  <circle cx="{width - 140}" cy="{height - 120}" r="420" fill="url(#glow-br)"/>',
        # Subtle diagonal arcade accent bands.
        f'  <polygon points="{width * 0.62:.0f},0 {width * 0.80:.0f},0 {width * 0.42:.0f},{height} {width * 0.24:.0f},{height}" fill="url(#band-grad)"/>',
        f'  <polygon points="{width * 0.84:.0f},0 {width * 0.90:.0f},0 {width * 0.52:.0f},{height} {width * 0.46:.0f},{height}" fill="#ffffff" fill-opacity="0.22"/>',
        # Iconic maimai DX translucent concentric rings & bubbles.
        f'  <circle cx="{width - 80}" cy="84" r="170" fill="none" stroke="#ffffff" stroke-width="22" stroke-opacity="0.45"/>',
        f'  <circle cx="{width - 80}" cy="84" r="118" fill="none" stroke="{theme.decor_primary}" stroke-width="2.5" stroke-opacity="0.32" stroke-dasharray="12 10"/>',
        f'  <circle cx="54" cy="{height - 46}" r="142" fill="none" stroke="#ffffff" stroke-width="18" stroke-opacity="0.42"/>',
        f'  <circle cx="54" cy="{height - 46}" r="96" fill="none" stroke="{theme.decor_secondary}" stroke-width="2" stroke-opacity="0.25"/>',
        f'  <circle cx="195" cy="186" r="16" fill="#ffffff" fill-opacity="0.52"/>',
        f'  <circle cx="{width - 250}" cy="220" r="12" fill="{theme.decor_primary}" fill-opacity="0.22"/>',
        f'  <circle cx="{width - 190}" cy="{height - 210}" r="22" fill="#ffffff" fill-opacity="0.48"/>',
        f'  <circle cx="160" cy="{height - 170}" r="10" fill="{theme.decor_accent}" fill-opacity="0.24"/>',
        "</g>",
        # Subtle crisp outer frame.
        f'<rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="23" '
        f'fill="none" stroke="{theme.canvas_border}" stroke-width="2"/>',
    ]
    return "\n".join(p for p in parts if p)


def shadow_rect(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    rx: float = 14.0,
    fill: str = "#ffffff",
    fill_opacity: float = 1.0,
    stroke: str | None = None,
    stroke_width: float = 1.2,
    shadow_color: str = "#0c4a6e",
    shadow_opacity: float = 0.06,
    shadow_dy: float = 3.0,
) -> str:
    """Fast layered drop-shadow rounded rectangle (zero Gaussian blur cost)."""
    s1 = (
        f'<rect x="{x:.1f}" y="{y + shadow_dy + 1.5:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="{rx:.1f}" fill="{shadow_color}" fill-opacity="{shadow_opacity * 0.55:.3f}"/>'
    )
    s2 = (
        f'<rect x="{x:.1f}" y="{y + shadow_dy * 0.65:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="{rx:.1f}" fill="{shadow_color}" fill-opacity="{shadow_opacity:.3f}"/>'
    )
    stroke_attr = (
        f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke else ""
    )
    op_attr = f' fill-opacity="{fill_opacity:.2f}"' if fill_opacity < 0.999 else ""
    body = (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="{rx:.1f}" fill="{fill}"{op_attr}{stroke_attr}/>'
    )
    return f"{s1}\n{s2}\n{body}"


def render_panel(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    rx: float = 18.0,
    fill: str | None = None,
    stroke: str | None = None,
    shadow: bool = True,
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Render a frosted white poster panel."""
    bg = fill or theme.panel_bg
    bd = stroke or theme.panel_border
    if shadow:
        return shadow_rect(
            x,
            y,
            width,
            height,
            rx=rx,
            fill=bg,
            fill_opacity=theme.panel_opacity,
            stroke=bd,
            stroke_width=1.4,
            shadow_color=theme.shadow_color,
            shadow_opacity=0.065,
            shadow_dy=4.0,
        )
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="{rx:.1f}" fill="{bg}" fill-opacity="{theme.panel_opacity:.2f}" '
        f'stroke="{bd}" stroke-width="1.3"/>'
    )


def render_pill(
    x: float,
    y: float,
    text: str,
    *,
    bg: str,
    border: str,
    fg: str,
    height: float = 24.0,
    font_size: float = 11.5,
    dot: str | None = None,
    bold: bool = True,
    pad_x: float = 10.0,
    min_width: float = 0.0,
    max_width: float | None = None,
) -> tuple[str, float]:
    """Render a single rounded pill and return ``(svg_fragment, width)``."""
    raw = clean_text(text)
    dot_pad = 12.0 if dot else 0.0
    if max_width is not None:
        max_units = max(1.5, (max_width - dot_pad - pad_x * 2.0) / font_size)
        raw = truncate_visual(raw, max_units)
    tw = visual_units(raw) * font_size
    pw = max(min_width, tw + dot_pad + pad_x * 2.0)
    if max_width is not None:
        pw = min(pw, max_width)
    weight = "700" if bold else "600"
    parts = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{height:.1f}" '
        f'rx="{height / 2.0:.1f}" fill="{bg}" stroke="{border}" stroke-width="1.1"/>'
    ]
    tx = x + pad_x
    if dot:
        parts.append(
            f'<circle cx="{x + pad_x + 2.5:.1f}" cy="{y + height / 2.0:.1f}" r="3.2" fill="{dot}"/>'
        )
        tx = x + pad_x + dot_pad
    parts.append(
        f'<text x="{tx:.1f}" y="{y + height / 2.0 + font_size * 0.35:.1f}" '
        f'fill="{fg}" font-size="{font_size:.1f}" font-weight="{weight}">{esc(raw)}</text>'
    )
    return "\n".join(parts), pw


def render_pill_wrap(
    x: float,
    y: float,
    max_width: float,
    pills: Sequence[PillItem],
    *,
    height: float = 24.0,
    font_size: float = 11.0,
    gap_x: float = 7.0,
    gap_y: float = 7.0,
    max_rows: int = 2,
    overflow_bg: str = "#f1f5f9",
    overflow_border: str = "#cbd5e1",
    overflow_fg: str = "#475569",
) -> tuple[str, float]:
    """Render pills wrapping across at most ``max_rows``; returns ``(svg, used_height)``."""
    if not pills:
        return "", 0.0
    elems: list[str] = []
    cx = x
    cy = y
    row = 0
    total = len(pills)
    for idx, pill in enumerate(pills):
        dot_pad = 12.0 if pill.dot else 0.0
        est_w = max(36.0, visual_units(pill.text) * font_size + dot_pad + 18.0)
        est_w = min(est_w, max_width)
        if cx > x and cx + est_w > x + max_width:
            row += 1
            if row >= max_rows:
                rem = total - idx
                if rem > 0:
                    more_svg, _ = render_pill(
                        max(x, min(cx, x + max_width - 42.0)),
                        cy,
                        f"+{rem}",
                        bg=overflow_bg,
                        border=overflow_border,
                        fg=overflow_fg,
                        height=height,
                        font_size=font_size - 0.5,
                        pad_x=7.0,
                    )
                    if cx + 42.0 <= x + max_width:
                        elems.append(more_svg)
                break
            cx = x
            cy += height + gap_y
        frag, pw = render_pill(
            cx,
            cy,
            pill.text,
            bg=pill.bg,
            border=pill.border,
            fg=pill.fg,
            height=height,
            font_size=font_size,
            dot=pill.dot,
            pad_x=9.0,
            max_width=max_width,
        )
        elems.append(frag)
        cx += pw + gap_x
    used_h = (row + 1) * height + row * gap_y if elems else 0.0
    return "\n".join(elems), used_h


def render_player_banner(
    x: float,
    y: float,
    width: float,
    *,
    account_key: str,
    total_rating: int,
    b35_rating: int,
    b35_floor: int,
    b15_rating: int,
    b15_floor: int,
    b35_empty_slots: int = 0,
    b15_empty_slots: int = 0,
    subtitle: str = "",
    right_badge_title: str = "",
    right_badge_value: str = "",
    right_badge_sub: str = "",
    mode_pill: str = "",
    mode_tone: str = "blue",
    eyebrow: str = "maimai DX · CIRCLE ANALYTICS",
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Render sleek arcade-style top player banner with dynamic Rating plate."""
    h = 104.0
    safe_rating = max(0, int(total_rating))
    tier = rating_tier_style(safe_rating)

    parts: list[str] = [
        render_panel(x, y, width, h, rx=20.0, shadow=True, theme=theme),
        # Left vertical sky accent strip inside banner.
        f'<rect x="{x + 1.5:.1f}" y="{y + 18:.1f}" width="5.5" height="{h - 36:.1f}" '
        f'rx="2.75" fill="url(#brand-grad)"/>',
        # Decorative maimai circle emblem.
        f'<circle cx="{x + 48:.1f}" cy="{y + h / 2:.1f}" r="25" fill="{theme.brand_soft_bg}" '
        f'stroke="{theme.brand_soft_border}" stroke-width="2"/>',
        f'<circle cx="{x + 48:.1f}" cy="{y + h / 2:.1f}" r="18" fill="none" '
        f'stroke="{theme.brand_primary}" stroke-width="2" stroke-dasharray="6 4"/>',
        f'<text x="{x + 48:.1f}" y="{y + h / 2 + 5:.1f}" text-anchor="middle" '
        f'fill="{theme.brand_primary}" font-size="13.5" font-weight="800">DX</text>',
    ]

    # Allocate right-side B35/B15 + optional featured badge cleanly.
    pool_w = 132.0
    pool_gap = 10.0
    right_cursor = x + width - 18.0
    b15_x = right_cursor - pool_w
    b35_x = b15_x - pool_gap - pool_w
    right_cursor = b35_x - 14.0

    # B35 and B15 sub-cards.
    for bx, label, rating_val, floor_val, empty_cnt, accent, bg, border, fg in (
        (
            b35_x,
            "B35",
            b35_rating,
            b35_floor,
            b35_empty_slots,
            theme.b35_accent,
            theme.b35_bg,
            theme.b35_border,
            theme.b35_fg,
        ),
        (
            b15_x,
            "B15",
            b15_rating,
            b15_floor,
            b15_empty_slots,
            theme.b15_accent,
            theme.b15_bg,
            theme.b15_border,
            theme.b15_fg,
        ),
    ):
        sub_line = f"地板 {max(0, int(floor_val))}"
        if empty_cnt > 0:
            sub_line = f"地板 {max(0, int(floor_val))} · 空{empty_cnt}槽"
        parts.extend(
            [
                f'<rect x="{bx:.1f}" y="{y + 16:.1f}" width="{pool_w:.1f}" height="72" '
                f'rx="13" fill="{bg}" fill-opacity="0.58" stroke="{border}" stroke-width="1.2"/>',
                f'<rect x="{bx:.1f}" y="{y + 27:.1f}" width="4" height="50" rx="2" fill="{accent}"/>',
                f'<text x="{bx + 14:.1f}" y="{y + 38:.1f}" fill="{fg}" font-size="11.5" font-weight="800">{label}</text>',
                f'<text x="{bx + pool_w - 11:.1f}" y="{y + 42:.1f}" text-anchor="end" '
                f'fill="{theme.text_primary}" font-size="20" font-weight="800">{max(0, int(rating_val))}</text>',
                f'<text x="{bx + 14:.1f}" y="{y + 69:.1f}" fill="{theme.text_secondary}" font-size="11" font-weight="600">'
                f"{esc(truncate_visual(sub_line, 11.5))}</text>",
            ]
        )

    # Optional featured right badge (target bucket / goal / sample count).
    if right_badge_title or right_badge_value:
        badge_w = 216.0 if width >= 1400 else 174.0
        fb_x = right_cursor - badge_w
        right_cursor = fb_x - 16.0
        parts.extend(
            [
                f'<rect x="{fb_x:.1f}" y="{y + 16:.1f}" width="{badge_w:.1f}" height="72" '
                f'rx="13" fill="#f8fcff" stroke="{theme.brand_soft_border}" stroke-width="1.3"/>',
                f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 35:.1f}" text-anchor="middle" '
                f'fill="{theme.brand_primary}" font-size="10.5" font-weight="700">'
                f"{esc(truncate_visual(right_badge_title, 16.0))}</text>",
                f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 61:.1f}" text-anchor="middle" '
                f'fill="{theme.text_primary}" font-size="20" font-weight="800">'
                f"{esc(truncate_visual(right_badge_value, 13.0))}</text>",
            ]
        )
        if right_badge_sub:
            parts.append(
                f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 79:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="10.5" font-weight="600">'
                f"{esc(truncate_visual(right_badge_sub, 18.0))}</text>"
            )

    # Dynamic Rating Gradient Plate placed before right sub-cards.
    plate_w = 186.0
    plate_h = 68.0
    plate_x = right_cursor - plate_w
    plate_y = y + (h - plate_h) / 2.0
    parts.extend(
        [
            f'<rect x="{plate_x:.1f}" y="{plate_y + 3:.1f}" width="{plate_w:.1f}" height="{plate_h:.1f}" '
            f'rx="15" fill="{tier.shadow_color}" fill-opacity="0.18"/>',
            f'<rect x="{plate_x:.1f}" y="{plate_y:.1f}" width="{plate_w:.1f}" height="{plate_h:.1f}" '
            f'rx="15" fill="url(#rating-plate-grad)" stroke="{tier.border_color}" stroke-width="2"/>',
            f'<rect x="{plate_x + 2:.1f}" y="{plate_y + 2:.1f}" width="{plate_w - 4:.1f}" height="{plate_h * 0.48:.1f}" '
            f'rx="13" fill="url(#gloss-overlay)"/>',
            # Tier label pill inside top of plate.
            f'<rect x="{plate_x + 12:.1f}" y="{plate_y + 8:.1f}" width="76" height="17" rx="8.5" '
            f'fill="{tier.label_bg}" fill-opacity="0.88"/>',
            f'<text x="{plate_x + 50:.1f}" y="{plate_y + 20.5:.1f}" text-anchor="middle" '
            f'fill="{tier.label_fg}" font-size="9.5" font-weight="800" letter-spacing="0.6">{tier.label}</text>',
            f'<text x="{plate_x + plate_w - 13:.1f}" y="{plate_y + 20.5:.1f}" text-anchor="end" '
            f'fill="{tier.text_color}" fill-opacity="0.9" font-size="9.5" font-weight="700">RATING</text>',
        ]
    )
    # Offset crisp drop text copy for high contrast across Rainbow / Gold / Silver plates.
    rating_str = str(safe_rating)
    parts.extend(
        [
            f'<text x="{plate_x + plate_w / 2:.1f}" y="{plate_y + 56.5:.1f}" text-anchor="middle" '
            f'fill="{tier.shadow_color}" fill-opacity="0.55" font-size="31" font-weight="900">{rating_str}</text>',
            f'<text x="{plate_x + plate_w / 2:.1f}" y="{plate_y + 55.0:.1f}" text-anchor="middle" '
            f'fill="{tier.text_color}" font-size="31" font-weight="900">{rating_str}</text>',
        ]
    )

    # Left player text column constrained strictly before Rating plate.
    text_x = x + 88.0
    max_text_w = max(140.0, plate_x - text_x - 16.0)
    parts.append(
        f'<text x="{text_x:.1f}" y="{y + 28:.1f}" fill="{theme.brand_primary}" '
        f'font-size="11" font-weight="800" letter-spacing="0.7">{esc(truncate_visual(eyebrow, max_text_w / 10.0))}</text>'
    )

    name_max_units = max(4.0, (max_text_w - (112.0 if mode_pill else 0.0)) / 24.0)
    display_name = truncate_visual(account_key or "Player", name_max_units)
    parts.append(
        f'<text x="{text_x:.1f}" y="{y + 62:.1f}" fill="{theme.text_primary}" '
        f'font-size="25" font-weight="800">{esc(display_name)}</text>'
    )
    if mode_pill:
        ts = tone_style(mode_tone, theme)
        pill_x = text_x + visual_units(display_name) * 25.0 + 12.0
        avail = max(40.0, plate_x - pill_x - 14.0)
        if avail >= 58.0:
            p_svg, _ = render_pill(
                pill_x,
                y + 42.0,
                mode_pill,
                bg=ts.badge_bg,
                border=ts.border,
                fg=ts.badge_fg,
                height=24.0,
                font_size=11.0,
                dot=ts.accent,
                max_width=avail,
            )
            parts.append(p_svg)

    if subtitle:
        parts.append(
            f'<text x="{text_x:.1f}" y="{y + 85:.1f}" fill="{theme.text_muted}" '
            f'font-size="12" font-weight="600">{esc(truncate_visual(subtitle, max_text_w / 12.0))}</text>'
        )

    return "\n".join(parts)


def render_notice_bar(
    x: float,
    y: float,
    width: float,
    text: str,
    *,
    tone: str = "amber",
    badge: str = "",
    height: float = 38.0,
    icon: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Render prominent rounded notice strip (F-07 top-pinned disclaimer, slot notices, etc.)."""
    ts = tone_style(tone, theme)
    resolved_icon = icon or ("warn" if tone == "amber" else ("check" if tone == "green" else "info"))
    parts: list[str] = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="11" fill="{ts.bg}" stroke="{ts.border}" stroke-width="1.4"/>',
        f'<rect x="{x:.1f}" y="{y + 6:.1f}" width="4.5" height="{height - 12:.1f}" '
        f'rx="2.25" fill="{ts.accent}"/>',
        _render_vector_icon(resolved_icon, x + 23.0, y + height / 2.0, 17.0, ts.accent),
    ]
    tx = x + 39.0
    if badge:
        b_svg, bw = render_pill(
            tx,
            y + (height - 22.0) / 2.0,
            badge,
            bg=ts.badge_bg,
            border=ts.border,
            fg=ts.badge_fg,
            height=22.0,
            font_size=10.5,
            pad_x=9.0,
        )
        parts.append(b_svg)
        tx += bw + 10.0
    max_units = max(8.0, (x + width - tx - 14.0) / 12.5)
    parts.append(
        f'<text x="{tx:.1f}" y="{y + height / 2.0 + 4.4:.1f}" fill="{ts.text}" '
        f'font-size="12.5" font-weight="600">{esc(truncate_visual(text, max_units))}</text>'
    )
    return "\n".join(parts)


def render_progress_bar(
    x: float,
    y: float,
    width: float,
    height: float,
    progress: float,
    *,
    fill_start: str = "#0284c7",
    fill_end: str = "#38bdf8",
    track_color: str = "#e2effb",
    grad_id: str = "prog-grad",
    label_left: str = "",
    label_right: str = "",
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Render sleek horizontal progress track with optional top labels."""
    pct = clamp_finite(progress, 0.0, 1.0, default=0.0)
    fill_w = max(0.0, width * pct)
    parts: list[str] = []
    label_offset = 0.0
    if label_left or label_right:
        if label_left:
            parts.append(
                f'<text x="{x:.1f}" y="{y + 12:.1f}" fill="{theme.text_primary}" '
                f'font-size="12.5" font-weight="700">{esc(label_left)}</text>'
            )
        if label_right:
            parts.append(
                f'<text x="{x + width:.1f}" y="{y + 12:.1f}" text-anchor="end" '
                f'fill="{theme.text_secondary}" font-size="12" font-weight="700">{esc(label_right)}</text>'
            )
        label_offset = 20.0
    ty = y + label_offset
    parts.extend(
        [
            "<defs>",
            f'  <linearGradient id="{esc(grad_id)}" x1="0%" y1="0%" x2="100%" y2="0%">',
            f'    <stop offset="0%" stop-color="{fill_start}"/>',
            f'    <stop offset="100%" stop-color="{fill_end}"/>',
            "  </linearGradient>",
            "</defs>",
            f'<rect x="{x:.1f}" y="{ty:.1f}" width="{width:.1f}" height="{height:.1f}" '
            f'rx="{height / 2.0:.1f}" fill="{track_color}"/>',
        ]
    )
    if fill_w > 1.0:
        parts.append(
            f'<rect x="{x:.1f}" y="{ty:.1f}" width="{max(height, fill_w):.1f}" height="{height:.1f}" '
            f'rx="{height / 2.0:.1f}" fill="url(#{esc(grad_id)})"/>'
        )
    return "\n".join(parts)


def render_jacket_art(
    x: float,
    y: float,
    size: float,
    *,
    title: str,
    chart_type: str,
    level_index: int,
    pool: str | None = None,
    ds: float | None = None,
    cover_href: str | None = None,
    corner_bottom_left: str = "",
    corner_bottom_right: str = "",
    rx: float = 12.0,
    clip_id: str = "jacket-clip",
    show_type_badges: bool = True,
    theme: CardTheme = CIRCLE_THEME,
) -> str:
    """Render rounded jacket art with ``cover_href`` or difficulty-colored vector placeholder."""
    dstyle = difficulty_style(level_index, theme)
    safe_url = _safe_href(cover_href)
    cid = safe_svg_id(clip_id, prefix="jkt")
    gid = f"{cid}-bg"

    parts: list[str] = [
        "<defs>",
        f'  <clipPath id="{cid}"><rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" rx="{rx:.1f}"/></clipPath>',
    ]
    if not safe_url:
        parts.extend(
            [
                f'  <linearGradient id="{gid}" x1="0%" y1="0%" x2="100%" y2="100%">',
                f'    <stop offset="0%" stop-color="{dstyle.placeholder_start}"/>',
                f'    <stop offset="100%" stop-color="{dstyle.placeholder_end}"/>',
                "  </linearGradient>",
            ]
        )
    parts.append("</defs>")

    # Subtle jacket base.
    if safe_url:
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" '
            f'rx="{rx:.1f}" fill="{dstyle.bg}"/>'
        )
        parts.append(
            f'<image href="{esc(safe_url)}" x="{x:.1f}" y="{y:.1f}" '
            f'width="{size:.1f}" height="{size:.1f}" '
            f'preserveAspectRatio="xMidYMid slice" clip-path="url(#{cid})"/>'
        )
    else:
        # Attractive geometric vector placeholder jacket.
        cx = x + size / 2.0
        cy = y + size / 2.0
        fg_main = "#581c87" if dstyle.is_remaster else "#ffffff"
        parts.append(f'<g clip-path="url(#{cid})">')
        parts.append(
            f'  <rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" fill="url(#{gid})"/>'
        )
        parts.append(
            f'  <circle cx="{x + size * 0.85:.1f}" cy="{y + size * 0.18:.1f}" r="{size * 0.42:.1f}" '
            f'fill="#ffffff" fill-opacity="0.16"/>'
        )
        parts.append(
            f'  <circle cx="{x + size * 0.16:.1f}" cy="{y + size * 0.84:.1f}" r="{size * 0.34:.1f}" '
            f'fill="#ffffff" fill-opacity="0.12"/>'
        )
        parts.append(
            f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{size * 0.33:.1f}" fill="none" '
            f'stroke="{fg_main}" stroke-opacity="0.26" stroke-width="2" stroke-dasharray="6 4"/>'
        )
        # Clean vector eighth-note icon in top-right quadrant + monogram in center.
        mono = _song_monogram(title)
        mono_fs = max(20.0, size * 0.29)
        parts.append(
            f'  <text x="{cx:.1f}" y="{cy + mono_fs * 0.28:.1f}" text-anchor="middle" '
            f'fill="{fg_main}" fill-opacity="0.94" font-size="{mono_fs:.1f}" font-weight="900">{esc(mono)}</text>'
        )
        if ds is not None:
            ds_fs = max(9.0, size * 0.10)
            parts.append(
                f'  <text x="{cx:.1f}" y="{cy + size * 0.21:.1f}" text-anchor="middle" '
                f'fill="{fg_main}" fill-opacity="0.86" font-size="{ds_fs:.1f}" font-weight="700">'
                f"{esc(dstyle.short_name)} {ds:.1f}</text>"
            )
        # Vector musical note ornament.
        nx, ny = x + size * 0.78, y + size * 0.76
        ns = max(0.7, size / 110.0)
        parts.append(
            f'  <g transform="translate({nx:.1f},{ny:.1f}) scale({ns:.2f})" opacity="0.32">'
            f'    <ellipse cx="-6" cy="8" rx="5.5" ry="4" transform="rotate(-18 -6 8)" fill="{fg_main}"/>'
            f'    <ellipse cx="6" cy="5" rx="5.5" ry="4" transform="rotate(-18 6 5)" fill="{fg_main}"/>'
            f'    <rect x="-2" y="-12" width="2.6" height="19" fill="{fg_main}"/>'
            f'    <rect x="10" y="-15" width="2.6" height="19" fill="{fg_main}"/>'
            f'    <polygon points="-2,-12 12.6,-15 12.6,-10.5 -2,-7.5" fill="{fg_main}"/>'
            f"  </g>"
        )
        parts.append("</g>")

    # Crisp difficulty border (Re:MASTER gets iconic double white-purple ring!).
    if dstyle.is_remaster:
        parts.append(
            f'<rect x="{x + 1.5:.1f}" y="{y + 1.5:.1f}" width="{size - 3:.1f}" height="{size - 3:.1f}" '
            f'rx="{max(2.0, rx - 1):.1f}" fill="none" stroke="#f3e8ff" stroke-width="3.0"/>'
        )
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" '
            f'rx="{rx:.1f}" fill="none" stroke="{dstyle.accent}" stroke-width="2.2"/>'
        )
    else:
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" '
            f'rx="{rx:.1f}" fill="none" stroke="{dstyle.accent}" stroke-width="2.0"/>'
        )

    if show_type_badges:
        badge_h = max(16.0, min(22.0, size * 0.165))
        badge_fs = max(9.0, min(11.5, size * 0.095))
        pad = max(4.0, size * 0.045)
        is_dx = str(chart_type).lower() == "dx"
        type_w = badge_fs * (2.6 if is_dx else 2.5) + 6.0
        if is_dx:
            parts.append(
                f'<rect x="{x + pad:.1f}" y="{y + pad:.1f}" width="{type_w:.1f}" height="{badge_h:.1f}" '
                f'rx="{badge_h / 2.0:.1f}" fill="url(#dx-pill-grad)" stroke="#ffffff" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="{x + pad + type_w / 2.0:.1f}" y="{y + pad + badge_h / 2.0 + badge_fs * 0.34:.1f}" '
                f'text-anchor="middle" fill="#ffffff" font-size="{badge_fs:.1f}" font-weight="800">DX</text>'
            )
        else:
            parts.append(
                f'<rect x="{x + pad:.1f}" y="{y + pad:.1f}" width="{type_w:.1f}" height="{badge_h:.1f}" '
                f'rx="{badge_h / 2.0:.1f}" fill="{theme.brand_primary}" stroke="#ffffff" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="{x + pad + type_w / 2.0:.1f}" y="{y + pad + badge_h / 2.0 + badge_fs * 0.34:.1f}" '
                f'text-anchor="middle" fill="#ffffff" font-size="{badge_fs:.1f}" font-weight="800">SD</text>'
            )

        if pool:
            pl = pool.upper()
            pw = badge_fs * 2.9 + 6.0
            pfill = "url(#b15-grad)" if pl == "B15" else theme.b35_accent
            parts.append(
                f'<rect x="{x + size - pad - pw:.1f}" y="{y + pad:.1f}" width="{pw:.1f}" height="{badge_h:.1f}" '
                f'rx="{badge_h / 2.0:.1f}" fill="{pfill}" stroke="#ffffff" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="{x + size - pad - pw / 2.0:.1f}" y="{y + pad + badge_h / 2.0 + badge_fs * 0.34:.1f}" '
                f'text-anchor="middle" fill="#ffffff" font-size="{badge_fs - 0.5:.1f}" font-weight="800">{esc(pl)}</text>'
            )

        if corner_bottom_left:
            bl_w = max(28.0, visual_units(corner_bottom_left) * badge_fs + 10.0)
            parts.append(
                f'<rect x="{x + pad:.1f}" y="{y + size - pad - badge_h:.1f}" width="{bl_w:.1f}" height="{badge_h:.1f}" '
                f'rx="{badge_h / 2.0:.1f}" fill="#0f172a" fill-opacity="0.78"/>'
            )
            parts.append(
                f'<text x="{x + pad + bl_w / 2.0:.1f}" y="{y + size - pad - badge_h / 2.0 + badge_fs * 0.34:.1f}" '
                f'text-anchor="middle" fill="#ffffff" font-size="{badge_fs - 0.5:.1f}" font-weight="700">'
                f"{esc(corner_bottom_left)}</text>"
            )

        if corner_bottom_right:
            br_w = max(34.0, visual_units(corner_bottom_right) * badge_fs + 12.0)
            parts.append(
                f'<rect x="{x + size - pad - br_w:.1f}" y="{y + size - pad - badge_h:.1f}" width="{br_w:.1f}" height="{badge_h:.1f}" '
                f'rx="{badge_h / 2.0:.1f}" fill="#059669" stroke="#ffffff" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="{x + size - pad - br_w / 2.0:.1f}" y="{y + size - pad - badge_h / 2.0 + badge_fs * 0.34:.1f}" '
                f'text-anchor="middle" fill="#ffffff" font-size="{badge_fs - 0.5:.1f}" font-weight="800">'
                f"{esc(corner_bottom_right)}</text>"
            )

    return "\n".join(parts)


def render_song_card(
    x: float,
    y: float,
    *,
    width: float = 296.0,
    height: float = 132.0,
    chart_uid: str,
    title: str,
    chart_type: str,
    level_index: int,
    pool: str,
    ds: float,
    fit_diff: float | None = None,
    personal_diff: float | None = None,
    personal_dividend: float | None = None,
    cover_href: str | None = None,
    rank_label: str = "",
    status_badge: str = "",
    status_tone: str = "amber",
    card_state: str = "default",
    subline: str = "",
    focal_chips: Sequence[MetricChip] = (),
    footer_tag: str = "",
    footer_tag_tone: str = "muted",
    theme: CardTheme = CIRCLE_THEME,
    clip_id: str = "",
) -> str:
    """Render flagship ``296 × 132`` song card for 5-column poster grids."""
    dstyle = difficulty_style(level_index, theme)
    cid = clip_id or safe_svg_id(f"{chart_uid}-{int(x)}-{int(y)}", prefix="sc")

    # Card surface treatment keyed by state.
    if card_state == "in_b50":
        card_bg = "#f8fcf9"
        card_border = "#86efac"
        card_bw = 1.5
        content_opacity = 0.78
    elif card_state == "played_patchable":
        card_bg = "#fffdf5"
        card_border = "#f59e0b"
        card_bw = 2.0
        content_opacity = 1.0
    elif card_state == "unplayed":
        card_bg = "#f5fbff"
        card_border = "#0ea5e9"
        card_bw = 2.0
        content_opacity = 1.0
    elif card_state == "played_low":
        card_bg = "#f8fafc"
        card_border = "#94a3b8"
        card_bw = 1.4
        content_opacity = 0.94
    else:
        card_bg = theme.card_bg
        card_border = dstyle.border if dstyle.is_remaster else theme.card_border
        card_bw = 1.7 if dstyle.is_remaster else 1.25
        content_opacity = 1.0

    parts: list[str] = [
        shadow_rect(
            x,
            y,
            width,
            height,
            rx=14.0,
            fill=card_bg,
            stroke=card_border,
            stroke_width=card_bw,
            shadow_color=theme.shadow_color,
            shadow_opacity=0.055 if card_state == "in_b50" else 0.075,
            shadow_dy=2.5,
        ),
        # Crisp difficulty top edge bar (Re:MASTER gets double purple-white look).
        f'<rect x="{x + 12:.1f}" y="{y + 0.5:.1f}" width="{width - 24:.1f}" height="3.5" '
        f'rx="1.75" fill="{dstyle.accent}"/>',
    ]
    if dstyle.is_remaster:
        parts.append(
            f'<rect x="{x + 2.5:.1f}" y="{y + 2.5:.1f}" width="{width - 5:.1f}" height="{height - 5:.1f}" '
            f'rx="12.0" fill="none" stroke="{dstyle.bg}" stroke-width="2.0"/>'
        )

    inner_open = f'<g opacity="{content_opacity:.2f}">' if content_opacity < 0.99 else "<g>"
    parts.append(inner_open)

    # Left 104×104 jacket.
    j_size = 104.0
    j_x = x + 12.0
    j_y = y + (height - j_size) / 2.0
    parts.append(
        render_jacket_art(
            j_x,
            j_y,
            j_size,
            title=title,
            chart_type=chart_type,
            level_index=level_index,
            pool=pool,
            ds=ds,
            cover_href=cover_href,
            corner_bottom_left=rank_label,
            corner_bottom_right="B50" if card_state == "in_b50" else "",
            rx=11.0,
            clip_id=cid,
            theme=theme,
        )
    )

    # Right body area.
    rx = j_x + j_size + 11.0
    rw = x + width - rx - 11.0  # ~158 px for 296 px card

    # Line 1: Title + top-right status badge.
    badge_reserve = 0.0
    if status_badge:
        ts = tone_style(status_tone, theme)
        b_fs = 9.5
        b_w = max(34.0, visual_units(status_badge) * b_fs + 12.0)
        b_w = min(b_w, 56.0)
        bx = rx + rw - b_w
        parts.append(
            f'<rect x="{bx:.1f}" y="{y + 12:.1f}" width="{b_w:.1f}" height="18" rx="9" '
            f'fill="{ts.badge_bg}" stroke="{ts.border}" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{bx + b_w / 2.0:.1f}" y="{y + 24.3:.1f}" text-anchor="middle" '
            f'fill="{ts.badge_fg}" font-size="{b_fs:.1f}" font-weight="800">'
            f"{esc(truncate_visual(status_badge, (b_w - 8.0) / b_fs))}</text>"
        )
        badge_reserve = b_w + 5.0

    title_fs = 12.6
    title_max_units = max(4.0, (rw - badge_reserve) / title_fs)
    parts.append(
        f'<text x="{rx:.1f}" y="{y + 25.5:.1f}" fill="{theme.text_primary}" '
        f'font-size="{title_fs:.1f}" font-weight="800">{esc(truncate_visual(title, title_max_units))}</text>'
    )

    # Sub-line: difficulty pill + compact uid/acc/rate text.
    diff_pill_w = 34.0 if not dstyle.is_remaster else 38.0
    parts.append(
        f'<rect x="{rx:.1f}" y="{y + 33:.1f}" width="{diff_pill_w:.1f}" height="15" rx="4.5" '
        f'fill="{dstyle.bg}" stroke="{dstyle.border}" stroke-width="0.9"/>'
    )
    parts.append(
        f'<text x="{rx + diff_pill_w / 2.0:.1f}" y="{y + 43.8:.1f}" text-anchor="middle" '
        f'fill="{dstyle.text}" font-size="8.8" font-weight="800">{esc(dstyle.short_name)}</text>'
    )
    sub_text = subline or chart_uid
    sub_x = rx + diff_pill_w + 5.0
    sub_units = max(4.0, (rw - diff_pill_w - 5.0) / 9.4)
    parts.append(
        f'<text x="{sub_x:.1f}" y="{y + 44.0:.1f}" fill="{theme.text_muted}" '
        f'font-size="9.4" font-weight="600">{esc(truncate_visual(sub_text, sub_units))}</text>'
    )

    # Line 2: Focal Metric Band (height 30px).
    fy = y + 54.0
    fh = 30.0
    chips = list(focal_chips)[:2]
    if len(chips) == 2:
        gap = 6.0
        cw = (rw - gap) / 2.0
        for idx, chip in enumerate(chips):
            cx = rx + idx * (cw + gap)
            parts.extend(
                [
                    f'<rect x="{cx:.1f}" y="{fy:.1f}" width="{cw:.1f}" height="{fh:.1f}" '
                    f'rx="7" fill="{chip.bg}" stroke="{chip.border}" stroke-width="1"/>',
                    f'<text x="{cx + 6.5:.1f}" y="{fy + 11.5:.1f}" fill="{chip.label_fg}" '
                    f'font-size="8.4" font-weight="700">{esc(truncate_visual(chip.label, (cw - 12) / 8.4))}</text>',
                    f'<text x="{cx + cw - 6.5:.1f}" y="{fy + 24.5:.1f}" text-anchor="end" fill="{chip.value_fg}" '
                    f'font-size="12.5" font-weight="900">{esc(truncate_visual(chip.value, (cw - 12) / 11.5))}</text>',
                ]
            )
    elif len(chips) == 1:
        chip = chips[0]
        parts.extend(
            [
                f'<rect x="{rx:.1f}" y="{fy:.1f}" width="{rw:.1f}" height="{fh:.1f}" '
                f'rx="7" fill="{chip.bg}" stroke="{chip.border}" stroke-width="1"/>',
                f'<text x="{rx + 8:.1f}" y="{fy + 19.5:.1f}" fill="{chip.label_fg}" '
                f'font-size="10.0" font-weight="700">{esc(chip.label)}</text>',
                f'<text x="{rx + rw - 8:.1f}" y="{fy + 20.5:.1f}" text-anchor="end" fill="{chip.value_fg}" '
                f'font-size="14.0" font-weight="900">{esc(chip.value)}</text>',
            ]
        )
    else:
        parts.append(
            f'<rect x="{rx:.1f}" y="{fy:.1f}" width="{rw:.1f}" height="{fh:.1f}" '
            f'rx="7" fill="#f1f5f9" stroke="#e2e8f0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{rx + rw / 2:.1f}" y="{fy + 19:.1f}" text-anchor="middle" '
            f'fill="{theme.text_muted}" font-size="10" font-weight="600">暂无收益明细</text>'
        )

    # Line 3: DS / 拟合 / 体感 compact strip.
    meta_y = y + 100.5
    fit_v = safe_finite(fit_diff)
    pers_v = safe_finite(personal_diff)
    div_v = safe_finite(personal_dividend)
    if div_v is None and pers_v is not None:
        div_v = ds - pers_v
    if fit_v is not None and pers_v is not None:
        cmp_delta = fit_v - pers_v
        if cmp_delta > 0.03 or (div_v is not None and div_v >= 0.08):
            pers_color = theme.positive_text
        elif cmp_delta < -0.03 or (div_v is not None and div_v <= -0.08):
            pers_color = theme.negative_text
        else:
            pers_color = theme.text_secondary
        parts.append(
            f'<text x="{rx:.1f}" y="{meta_y:.1f}" font-size="9.4" font-weight="700">'
            f'<tspan fill="{theme.text_secondary}">DS {ds:.1f}</tspan>'
            f'<tspan fill="{theme.text_faint}"> · </tspan>'
            f'<tspan fill="{theme.brand_primary}">拟 {fit_v:.2f}</tspan>'
            f'<tspan fill="{theme.text_faint}"> · </tspan>'
            f'<tspan fill="{pers_color}">体 {pers_v:.2f}</tspan>'
            f"</text>"
        )
    elif fit_v is not None:
        fit_col = theme.positive_text if (ds - fit_v) >= 0.08 else (theme.negative_text if (ds - fit_v) <= -0.08 else theme.brand_primary)
        parts.append(
            f'<text x="{rx:.1f}" y="{meta_y:.1f}" font-size="9.6" font-weight="700">'
            f'<tspan fill="{theme.text_secondary}">DS {ds:.1f}</tspan>'
            f'<tspan fill="{theme.text_faint}">  ·  </tspan>'
            f'<tspan fill="{fit_col}">拟合 {fit_v:.2f}</tspan>'
            f"</text>"
        )
    else:
        parts.append(
            f'<text x="{rx:.1f}" y="{meta_y:.1f}" font-size="9.6" font-weight="700" fill="{theme.text_secondary}">'
            f"官方定数 DS {ds:.1f}</text>"
        )

    # Bottom micro chip (dividend / strength tag / peer median / layer).
    if footer_tag:
        fts = tone_style(footer_tag_tone, theme)
        parts.append(
            f'<rect x="{rx:.1f}" y="{y + 106.5:.1f}" width="{rw:.1f}" height="15.5" '
            f'rx="5" fill="{fts.bg}" stroke="{fts.border}" stroke-width="0.8"/>'
        )
        parts.append(
            f'<text x="{rx + 6:.1f}" y="{y + 117.4:.1f}" fill="{fts.text}" '
            f'font-size="8.9" font-weight="700">{esc(truncate_visual(footer_tag, (rw - 10) / 8.9))}</text>'
        )

    parts.append("</g>")
    return "\n".join(parts)


def render_diverging_tag_bars(
    x: float,
    y: float,
    width: float,
    tag_biases: Mapping[str, float],
    *,
    tag_samples: Mapping[str, int] | None = None,
    max_items: int = 7,
    row_height: float = 30.0,
    theme: CardTheme = CIRCLE_THEME,
) -> tuple[str, float]:
    """Render centered ``0.00`` diverging bar chart for DXRating tag biases.

    Sign convention (matching ``radar.py``):
    - ``personal_diff = fit_diff - bias``
    - ``bias > 0`` -> easier (negative offset, green bar extending LEFT)
    - ``bias < 0`` -> harder (positive offset, rose bar extending RIGHT)
    """
    valid_items: list[tuple[str, float, int]] = []
    for k, raw_v in tag_biases.items():
        val = safe_finite(raw_v)
        if val is None:
            continue
        clamped = max(-0.8, min(0.8, val))
        cnt = int(tag_samples.get(k, 0)) if tag_samples else 0
        valid_items.append((str(k), clamped, cnt))

    if not valid_items:
        empty_svg = (
            f'<rect x="{x:.1f}" y="{y + 10:.1f}" width="{width:.1f}" height="100" rx="12" '
            f'fill="#f8fcff" stroke="{theme.card_divider}" stroke-width="1.2" stroke-dasharray="5 4"/>'
            f'<text x="{x + width / 2:.1f}" y="{y + 54:.1f}" text-anchor="middle" '
            f'fill="{theme.text_secondary}" font-size="13" font-weight="700">暂无足够的社区 Tag 偏移样本</text>'
            f'<text x="{x + width / 2:.1f}" y="{y + 76:.1f}" text-anchor="middle" '
            f'fill="{theme.text_muted}" font-size="11">同步更多带有 DXRating 标签的成绩后自动生成双向条形图</text>'
        )
        return empty_svg, 120.0

    # Prioritize largest absolute bias so strongest tendencies stand out.
    valid_items.sort(key=lambda item: (-abs(item[1]), item[0]))
    shown = valid_items[:max_items]
    max_abs = max(0.30, max(abs(v) for _, v, _ in shown) * 1.12)

    label_w = 112.0
    value_w = 54.0
    chart_x = x + label_w
    chart_w = max(120.0, width - label_w - value_w)
    zero_x = chart_x + chart_w / 2.0
    half_w = chart_w / 2.0 - 10.0

    # Legend header (generous spacing around center 0.00).
    parts: list[str] = [
        f'<text x="{zero_x - 24:.1f}" y="{y + 12:.1f}" text-anchor="end" '
        f'fill="{theme.positive_text}" font-size="10.5" font-weight="700">← 体感偏易 (绿 · 吃分)</text>',
        f'<text x="{zero_x:.1f}" y="{y + 12:.1f}" text-anchor="middle" '
        f'fill="{theme.text_muted}" font-size="10.5" font-weight="700">0.00</text>',
        f'<text x="{zero_x + 24:.1f}" y="{y + 12:.1f}" text-anchor="start" '
        f'fill="{theme.negative_text}" font-size="10.5" font-weight="700">(红 · 避坑) 体感偏难 →</text>',
    ]

    top_y = y + 22.0
    body_h = len(shown) * row_height

    # Subtle gridlines & center 0.00 axis.
    for frac in (-1.0, -0.5, 0.5, 1.0):
        gx = zero_x + frac * half_w
        parts.append(
            f'<line x1="{gx:.1f}" y1="{top_y:.1f}" x2="{gx:.1f}" y2="{top_y + body_h:.1f}" '
            f'stroke="{theme.card_divider}" stroke-width="1" stroke-dasharray="3 3"/>'
        )
    parts.append(
        f'<line x1="{zero_x:.1f}" y1="{top_y - 2:.1f}" x2="{zero_x:.1f}" y2="{top_y + body_h + 2:.1f}" '
        f'stroke="{theme.brand_primary}" stroke-width="1.6" stroke-opacity="0.7"/>'
    )

    for idx, (tag_name, bias, cnt) in enumerate(shown):
        ry = top_y + idx * row_height
        mid_y = ry + row_height / 2.0
        if idx % 2 == 0:
            parts.append(
                f'<rect x="{x:.1f}" y="{ry + 2:.1f}" width="{width:.1f}" height="{row_height - 4:.1f}" '
                f'rx="6" fill="#f0f9ff" fill-opacity="0.58"/>'
            )

        diff_offset = -bias
        short_tag = truncate_visual(tag_name, 7.8)
        parts.append(
            f'<text x="{chart_x - 8:.1f}" y="{mid_y + 4.0:.1f}" text-anchor="end" '
            f'fill="{theme.text_primary}" font-size="11.5" font-weight="700">{esc(short_tag)}</text>'
        )

        bar_h = min(16.0, row_height - 12.0)
        bar_y = mid_y - bar_h / 2.0
        bar_len = (abs(diff_offset) / max_abs) * half_w
        if abs(diff_offset) < 0.005:
            val_text = "0.00"
            val_col = theme.text_muted
            parts.append(
                f'<circle cx="{zero_x:.1f}" cy="{mid_y:.1f}" r="3.5" fill="{theme.text_faint}"/>'
            )
        elif diff_offset < 0:
            # Easier -> green bar extending LEFT from zero_x.
            bx = zero_x - max(4.0, bar_len)
            parts.append(
                f'<rect x="{bx:.1f}" y="{bar_y:.1f}" width="{max(4.0, bar_len):.1f}" height="{bar_h:.1f}" '
                f'rx="5" fill="{theme.positive}" fill-opacity="0.86"/>'
            )
            val_text = f"{diff_offset:.2f}"
            val_col = theme.positive_text
        else:
            # Harder -> rose bar extending RIGHT from zero_x.
            parts.append(
                f'<rect x="{zero_x:.1f}" y="{bar_y:.1f}" width="{max(4.0, bar_len):.1f}" height="{bar_h:.1f}" '
                f'rx="5" fill="{theme.negative}" fill-opacity="0.86"/>'
            )
            val_text = f"+{diff_offset:.2f}"
            val_col = theme.negative_text

        label_str = f"{val_text}"
        parts.append(
            f'<text x="{x + width - 6:.1f}" y="{mid_y + 4.0:.1f}" text-anchor="end" '
            f'fill="{val_col}" font-size="11.0" font-weight="800">{esc(label_str)}</text>'
        )
        if cnt > 0:
            # Subtle sample dot-label right beside bar tip when space allows.
            if diff_offset < -0.005 and bar_len > 26:
                parts.append(
                    f'<text x="{zero_x - bar_len + 6:.1f}" y="{mid_y + 3.4:.1f}" '
                    f'fill="#ffffff" font-size="8.6" font-weight="700">n={cnt}</text>'
                )
            elif diff_offset > 0.005 and bar_len > 26:
                parts.append(
                    f'<text x="{zero_x + bar_len - 6:.1f}" y="{mid_y + 3.4:.1f}" text-anchor="end" '
                    f'fill="#ffffff" font-size="8.6" font-weight="700">n={cnt}</text>'
                )

    # Bottom scale ticks.
    tick_y = top_y + body_h + 14.0
    for frac in (-1.0, -0.5, 0.0, 0.5, 1.0):
        tx = zero_x + frac * half_w
        tv = frac * max_abs
        tstr = "0.00" if abs(tv) < 0.005 else f"{tv:+.2f}"
        parts.append(
            f'<text x="{tx:.1f}" y="{tick_y:.1f}" text-anchor="middle" '
            f'fill="{theme.text_faint}" font-size="9.5" font-weight="600">{tstr}</text>'
        )

    return "\n".join(parts), (tick_y - y + 6.0)


def render_footer(
    width: int,
    height: int,
    *,
    theme: CardTheme = CIRCLE_THEME,
    extra_text: str = "",
) -> str:
    """Render clean subtle poster footer."""
    y_line = height - 36.0
    y_text = height - 15.0
    left = "maimai-recommender-mcp · circle theme"
    mid = "官方定数 DS 仅用于 Rating 核算 · 拟合与体感仅用于排序"
    right = extra_text or "SVG + resvg"
    return "\n".join(
        [
            f'<line x1="32" y1="{y_line:.1f}" x2="{width - 32}" y2="{y_line:.1f}" '
            f'stroke="{theme.card_border}" stroke-width="1"/>',
            f'<circle cx="40" cy="{y_text - 3.5:.1f}" r="3" fill="{theme.brand_secondary}"/>',
            f'<text x="49" y="{y_text:.1f}" fill="{theme.text_muted}" font-size="11" font-weight="700">'
            f"{esc(left)}</text>",
            f'<text x="{width / 2:.1f}" y="{y_text:.1f}" text-anchor="middle" '
            f'fill="{theme.text_faint}" font-size="10.5" font-weight="600">{esc(mid)}</text>',
            f'<text x="{width - 32}" y="{y_text:.1f}" text-anchor="end" '
            f'fill="{theme.text_muted}" font-size="10.5" font-weight="600">{esc(right)}</text>',
        ]
    )


__all__ = [
    "MetricChip",
    "PillItem",
    "clean_text",
    "clamp_finite",
    "esc",
    "render_canvas_shell",
    "render_diverging_tag_bars",
    "render_footer",
    "render_jacket_art",
    "render_notice_bar",
    "render_panel",
    "render_pill",
    "render_pill_wrap",
    "render_player_banner",
    "render_progress_bar",
    "render_song_card",
    "safe_finite",
    "safe_svg_id",
    "shadow_rect",
    "svg_close",
    "svg_open",
    "truncate_visual",
    "visual_units",
    "wrap_visual_lines",
]
