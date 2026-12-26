"""Visual theme system for maimai-recommender-mcp SVG poster cards.

Focuses on the classic maimai DX ``circle`` light sky-blue fresh aesthetic
while keeping a structured ``CardTheme`` dataclass so additional themes can be
plugged in cleanly without rewriting card layouts.
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_FONT_STACK = (
    "'Noto Sans CJK SC', 'Noto Sans CJK JP', 'Source Han Sans SC', "
    "'WenQuanYi Micro Hei', 'WenQuanYi Zen Hei', 'Droid Sans Fallback', "
    "'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', "
    "ui-sans-serif, system-ui, sans-serif"
)


@dataclass(frozen=True, slots=True)
class DifficultyStyle:
    """Official maimai DX difficulty badge and card accent palette."""

    level_index: int
    name: str
    short_name: str
    accent: str
    bg: str
    border: str
    text: str
    header_bg: str
    placeholder_start: str
    placeholder_end: str
    is_remaster: bool = False


@dataclass(frozen=True, slots=True)
class RatingTierStyle:
    """Dynamic player Rating plate gradient style."""

    key: str
    label: str
    stops: tuple[tuple[str, str], ...]
    text_color: str
    shadow_color: str
    border_color: str
    label_bg: str
    label_fg: str
    is_rainbow: bool = False


@dataclass(frozen=True, slots=True)
class RankStyle:
    """Achievement rank badge palette (SSS+, SSS, SS+, SS, S+, S, etc.)."""

    label: str
    fg: str
    bg: str
    border: str
    accent: str


@dataclass(frozen=True, slots=True)
class ToneStyle:
    """Semantic status / notice bar palette."""

    bg: str
    border: str
    accent: str
    text: str
    badge_bg: str
    badge_fg: str


@dataclass(frozen=True, slots=True)
class CardTheme:
    """Structured design tokens for poster rendering."""

    name: str
    # Canvas backdrop gradient (sky-blue -> soft cloud white).
    canvas_top: str
    canvas_mid: str
    canvas_bot: str
    canvas_border: str
    decor_primary: str
    decor_secondary: str
    decor_accent: str
    # Frosted white card surfaces.
    panel_bg: str
    panel_opacity: float
    panel_border: str
    card_bg: str
    card_border: str
    card_divider: str
    shadow_color: str
    # Typography hierarchy.
    text_primary: str
    text_secondary: str
    text_muted: str
    text_faint: str
    # Brand / sky accents.
    brand_primary: str
    brand_secondary: str
    brand_soft_bg: str
    brand_soft_border: str
    # Semantic feedback (strength/easier green, weakness/harder rose).
    positive: str
    positive_bg: str
    positive_border: str
    positive_text: str
    negative: str
    negative_bg: str
    negative_border: str
    negative_text: str
    warning: str
    warning_bg: str
    warning_border: str
    warning_text: str
    info: str
    info_bg: str
    info_border: str
    info_text: str
    violet: str
    violet_bg: str
    violet_border: str
    violet_text: str
    # Chart type pills (DX rainbow-violet vs SD classic-blue).
    dx_grad_start: str
    dx_grad_mid: str
    dx_grad_end: str
    sd_bg: str
    sd_border: str
    sd_fg: str
    # Pool pills (B15 violet-indigo vs B35 sky-blue).
    b35_accent: str
    b35_bg: str
    b35_border: str
    b35_fg: str
    b15_accent: str
    b15_bg: str
    b15_border: str
    b15_fg: str
    # Radar light-surface accents.
    radar_ring: str
    radar_ring_outer: str
    radar_ring_alt: str
    radar_baseline: str
    radar_spoke: str
    radar_poly_start: str
    radar_poly_mid: str
    radar_poly_end: str
    radar_poly_stroke: str
    # Difficulty map (0..4).
    difficulties: dict[int, DifficultyStyle]
    # Tier recommendation roles.
    role_colors: dict[str, ToneStyle]
    # Notice / status tones.
    tones: dict[str, ToneStyle]


_CIRCLE_DIFFICULTIES: dict[int, DifficultyStyle] = {
    0: DifficultyStyle(
        level_index=0,
        name="BASIC",
        short_name="BSC",
        accent="#22bb5b",
        bg="#e8faf0",
        border="#86efac",
        text="#15803d",
        header_bg="#dcfce7",
        placeholder_start="#4ade80",
        placeholder_end="#16a34a",
    ),
    1: DifficultyStyle(
        level_index=1,
        name="ADVANCED",
        short_name="ADV",
        accent="#f59e0b",
        bg="#fff7e6",
        border="#fcd34d",
        text="#b45309",
        header_bg="#fef3c7",
        placeholder_start="#fbbf24",
        placeholder_end="#ea580c",
    ),
    2: DifficultyStyle(
        level_index=2,
        name="EXPERT",
        short_name="EXP",
        accent="#f43f5e",
        bg="#fff0f3",
        border="#fda4af",
        text="#be123c",
        header_bg="#ffe4e6",
        placeholder_start="#fb7185",
        placeholder_end="#e11d48",
    ),
    3: DifficultyStyle(
        level_index=3,
        name="MASTER",
        short_name="MST",
        accent="#9333ea",
        bg="#f6edff",
        border="#d8b4fe",
        text="#6b21a8",
        header_bg="#f3e8ff",
        placeholder_start="#c084fc",
        placeholder_end="#7e22ce",
    ),
    4: DifficultyStyle(
        level_index=4,
        name="Re:MASTER",
        short_name="Re:M",
        accent="#7e22ce",
        bg="#e9d5ff",
        border="#7e22ce",
        text="#581c87",
        header_bg="#f3e8ff",
        placeholder_start="#f3e8ff",
        placeholder_end="#a855f7",
        is_remaster=True,
    ),
}

_CIRCLE_TONES: dict[str, ToneStyle] = {
    "amber": ToneStyle(
        bg="#fffbeb",
        border="#fcd34d",
        accent="#f59e0b",
        text="#92400e",
        badge_bg="#fef3c7",
        badge_fg="#b45309",
    ),
    "blue": ToneStyle(
        bg="#f0f9ff",
        border="#7dd3fc",
        accent="#0ea5e9",
        text="#0c4a6e",
        badge_bg="#e0f2fe",
        badge_fg="#0369a1",
    ),
    "green": ToneStyle(
        bg="#ecfdf5",
        border="#6ee7b7",
        accent="#10b981",
        text="#065f46",
        badge_bg="#d1fae5",
        badge_fg="#047857",
    ),
    "rose": ToneStyle(
        bg="#fff1f2",
        border="#fda4af",
        accent="#f43f5e",
        text="#9f1239",
        badge_bg="#ffe4e6",
        badge_fg="#be123c",
    ),
    "violet": ToneStyle(
        bg="#f5f3ff",
        border="#c4b5fd",
        accent="#7c3aed",
        text="#5b21b6",
        badge_bg="#ede9fe",
        badge_fg="#6d28d9",
    ),
    "muted": ToneStyle(
        bg="#f8fafc",
        border="#cbd5e1",
        accent="#94a3b8",
        text="#475569",
        badge_bg="#f1f5f9",
        badge_fg="#64748b",
    ),
}

_CIRCLE_ROLES: dict[str, ToneStyle] = {
    "safe": ToneStyle(
        bg="#ecfdf5",
        border="#6ee7b7",
        accent="#10b981",
        text="#065f46",
        badge_bg="#10b981",
        badge_fg="#ffffff",
    ),
    "core": ToneStyle(
        bg="#f0f9ff",
        border="#7dd3fc",
        accent="#0ea5e9",
        text="#0c4a6e",
        badge_bg="#0284c7",
        badge_fg="#ffffff",
    ),
    "stretch": ToneStyle(
        bg="#fff7ed",
        border="#fdba74",
        accent="#f97316",
        text="#9a3412",
        badge_bg="#ea580c",
        badge_fg="#ffffff",
    ),
}

CIRCLE_THEME = CardTheme(
    name="circle",
    canvas_top="#dff3ff",
    canvas_mid="#eef8ff",
    canvas_bot="#f8fcff",
    canvas_border="#bae0fa",
    decor_primary="#7dd3fc",
    decor_secondary="#38bdf8",
    decor_accent="#c4b5fd",
    panel_bg="#ffffff",
    panel_opacity=0.94,
    panel_border="#cde4f7",
    card_bg="#ffffff",
    card_border="#cde4f7",
    card_divider="#e2effa",
    shadow_color="#0c4a6e",
    text_primary="#0f172a",
    text_secondary="#334155",
    text_muted="#64748b",
    text_faint="#94a3b8",
    brand_primary="#0284c7",
    brand_secondary="#38bdf8",
    brand_soft_bg="#e0f2fe",
    brand_soft_border="#7dd3fc",
    positive="#10b981",
    positive_bg="#ecfdf5",
    positive_border="#6ee7b7",
    positive_text="#047857",
    negative="#f43f5e",
    negative_bg="#fff1f2",
    negative_border="#fda4af",
    negative_text="#be123c",
    warning="#f59e0b",
    warning_bg="#fffbeb",
    warning_border="#fcd34d",
    warning_text="#b45309",
    info="#0ea5e9",
    info_bg="#f0f9ff",
    info_border="#7dd3fc",
    info_text="#0369a1",
    violet="#7c3aed",
    violet_bg="#f5f3ff",
    violet_border="#c4b5fd",
    violet_text="#6d28d9",
    dx_grad_start="#ff5f9e",
    dx_grad_mid="#8b5cf6",
    dx_grad_end="#0ea5e9",
    sd_bg="#e0f2fe",
    sd_border="#38bdf8",
    sd_fg="#0369a1",
    b35_accent="#0284c7",
    b35_bg="#e0f2fe",
    b35_border="#7dd3fc",
    b35_fg="#0369a1",
    b15_accent="#7c3aed",
    b15_bg="#ede9fe",
    b15_border="#c4b5fd",
    b15_fg="#5b21b6",
    radar_ring="#bae6fd",
    radar_ring_outer="#38bdf8",
    radar_ring_alt="#0ea5e9",
    radar_baseline="#0284c7",
    radar_spoke="#cbe4f8",
    radar_poly_start="#0ea5e9",
    radar_poly_mid="#38bdf8",
    radar_poly_end="#8b5cf6",
    radar_poly_stroke="#0284c7",
    difficulties=_CIRCLE_DIFFICULTIES,
    role_colors=_CIRCLE_ROLES,
    tones=_CIRCLE_TONES,
)

THEMES: dict[str, CardTheme] = {
    "circle": CIRCLE_THEME,
}


def get_theme(name: str = "circle") -> CardTheme:
    """Resolve a named card theme, defaulting to ``CIRCLE_THEME``."""
    return THEMES.get((name or "circle").strip().lower(), CIRCLE_THEME)


def difficulty_style(level_index: int, theme: CardTheme = CIRCLE_THEME) -> DifficultyStyle:
    """Look up official difficulty styling for level index ``0..4``."""
    idx = max(0, min(4, int(level_index)))
    return theme.difficulties.get(idx, theme.difficulties[3])


def tone_style(tone: str, theme: CardTheme = CIRCLE_THEME) -> ToneStyle:
    """Look up semantic tone styling safely."""
    return theme.tones.get(tone, theme.tones["blue"])


def role_style(role: str, theme: CardTheme = CIRCLE_THEME) -> ToneStyle:
    """Look up tier recommendation role styling safely."""
    return theme.role_colors.get(role, theme.role_colors["core"])


def rating_tier_style(rating: int) -> RatingTierStyle:
    """Return official maimai DX dynamic Rating plate palette for ``rating``."""
    r = max(0, int(rating))
    if r >= 15000:
        return RatingTierStyle(
            key="rainbow",
            label="RAINBOW",
            stops=(
                ("0%", "#ff6b9d"),
                ("22%", "#ffa94d"),
                ("44%", "#ffe066"),
                ("62%", "#4ade80"),
                ("80%", "#38bdf8"),
                ("100%", "#a855f7"),
            ),
            text_color="#ffffff",
            shadow_color="#312e81",
            border_color="#ffffff",
            label_bg="#1e1b4b",
            label_fg="#fef08a",
            is_rainbow=True,
        )
    if r >= 14500:
        return RatingTierStyle(
            key="platinum",
            label="PLATINUM",
            stops=(
                ("0%", "#fef9c3"),
                ("38%", "#facc15"),
                ("72%", "#eab308"),
                ("100%", "#93c5fd"),
            ),
            text_color="#422006",
            shadow_color="#fef9c3",
            border_color="#f59e0b",
            label_bg="#713f12",
            label_fg="#fef08a",
        )
    if r >= 14000:
        return RatingTierStyle(
            key="gold",
            label="GOLD",
            stops=(
                ("0%", "#fde047"),
                ("55%", "#f59e0b"),
                ("100%", "#d97706"),
            ),
            text_color="#ffffff",
            shadow_color="#78350f",
            border_color="#fef08a",
            label_bg="#78350f",
            label_fg="#fef3c7",
        )
    if r >= 13000:
        return RatingTierStyle(
            key="silver",
            label="SILVER",
            stops=(
                ("0%", "#e2e8f0"),
                ("50%", "#94a3b8"),
                ("100%", "#64748b"),
            ),
            text_color="#ffffff",
            shadow_color="#334155",
            border_color="#f1f5f9",
            label_bg="#334155",
            label_fg="#e2e8f0",
        )
    if r >= 12000:
        return RatingTierStyle(
            key="bronze",
            label="BRONZE",
            stops=(
                ("0%", "#e9a977"),
                ("55%", "#c4743f"),
                ("100%", "#92400e"),
            ),
            text_color="#ffffff",
            shadow_color="#451a03",
            border_color="#fed7aa",
            label_bg="#451a03",
            label_fg="#ffedd5",
        )
    if r >= 10000:
        return RatingTierStyle(
            key="purple",
            label="PURPLE",
            stops=(
                ("0%", "#c084fc"),
                ("55%", "#9333ea"),
                ("100%", "#6b21a8"),
            ),
            text_color="#ffffff",
            shadow_color="#3b0764",
            border_color="#e9d5ff",
            label_bg="#3b0764",
            label_fg="#f3e8ff",
        )
    if r >= 7000:
        return RatingTierStyle(
            key="red",
            label="RED",
            stops=(
                ("0%", "#fb7185"),
                ("55%", "#e11d48"),
                ("100%", "#be123c"),
            ),
            text_color="#ffffff",
            shadow_color="#881337",
            border_color="#fecdd3",
            label_bg="#881337",
            label_fg="#ffe4e6",
        )
    if r >= 4000:
        return RatingTierStyle(
            key="orange",
            label="ORANGE",
            stops=(
                ("0%", "#fbbf24"),
                ("55%", "#f97316"),
                ("100%", "#ea580c"),
            ),
            text_color="#ffffff",
            shadow_color="#7c2d12",
            border_color="#fed7aa",
            label_bg="#7c2d12",
            label_fg="#ffedd5",
        )
    if r >= 2000:
        return RatingTierStyle(
            key="green",
            label="GREEN",
            stops=(
                ("0%", "#4ade80"),
                ("55%", "#16a34a"),
                ("100%", "#15803d"),
            ),
            text_color="#ffffff",
            shadow_color="#14532d",
            border_color="#bbf7d0",
            label_bg="#14532d",
            label_fg="#dcfce7",
        )
    return RatingTierStyle(
        key="blue",
        label="BLUE",
        stops=(
            ("0%", "#60a5fa"),
            ("55%", "#2563eb"),
            ("100%", "#1d4ed8"),
        ),
        text_color="#ffffff",
        shadow_color="#1e3a8a",
        border_color="#bfdbfe",
        label_bg="#1e3a8a",
        label_fg="#dbeafe",
    )


def achievement_to_rank(achievement: float) -> str:
    """Map numeric achievement percentage to maimai DX rank label."""
    if achievement >= 100.5:
        return "SSS+"
    if achievement >= 100.0:
        return "SSS"
    if achievement >= 99.5:
        return "SS+"
    if achievement >= 99.0:
        return "SS"
    if achievement >= 98.0:
        return "S+"
    if achievement >= 97.0:
        return "S"
    if achievement >= 94.0:
        return "AAA"
    if achievement >= 90.0:
        return "AA"
    if achievement >= 80.0:
        return "A"
    return "B"


def rank_style(rank_or_acc: str | float) -> RankStyle:
    """Return crisp badge styling for a rank label (or achievement float)."""
    label = achievement_to_rank(rank_or_acc) if isinstance(rank_or_acc, (int, float)) else str(rank_or_acc).strip().upper()
    if label == "SSS+":
        return RankStyle(
            label="SSS+",
            fg="#c2410c",
            bg="#fff7ed",
            border="#fb923c",
            accent="#f97316",
        )
    if label == "SSS":
        return RankStyle(
            label="SSS",
            fg="#a16207",
            bg="#fefce8",
            border="#facc15",
            accent="#eab308",
        )
    if label in ("SS+", "SS"):
        return RankStyle(
            label=label,
            fg="#b45309",
            bg="#fffbeb",
            border="#fbbf24",
            accent="#f59e0b",
        )
    if label in ("S+", "S"):
        return RankStyle(
            label=label,
            fg="#0369a1",
            bg="#f0f9ff",
            border="#38bdf8",
            accent="#0ea5e9",
        )
    return RankStyle(
        label=label or "—",
        fg="#475569",
        bg="#f1f5f9",
        border="#cbd5e1",
        accent="#64748b",
    )


def resolve_font_stack(font_family: str | None = None) -> str:
    """Prepend caller-supplied font family ahead of standard CJK fallback stack."""
    if not font_family or not font_family.strip():
        return DEFAULT_FONT_STACK
    cleaned = font_family.strip().replace('"', "'")
    if not cleaned.startswith("'"):
        quoted = f"'{cleaned}'"
    else:
        quoted = cleaned
    return f"{quoted}, {DEFAULT_FONT_STACK}"


__all__ = [
    "CIRCLE_THEME",
    "CardTheme",
    "DEFAULT_FONT_STACK",
    "DifficultyStyle",
    "RankStyle",
    "RatingTierStyle",
    "THEMES",
    "ToneStyle",
    "achievement_to_rank",
    "difficulty_style",
    "get_theme",
    "rank_style",
    "rating_tier_style",
    "resolve_font_stack",
    "role_style",
    "tone_style",
]
