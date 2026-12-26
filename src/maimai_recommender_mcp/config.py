"""Application configuration loaded from environment variables / `.env`."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_DIVING_FISH_BASE_URL = "https://www.diving-fish.com/api/maimaidxprober"
DEFAULT_LXNS_BASE_URL = "https://maimai.lxns.net/api/v0/maimai"
DEFAULT_DXRATING_DATA_URL = "https://miruku.dxrating.net/api/v1/dxdata"


def _default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "maimai-recommender-mcp"


class Settings(BaseSettings):
    """Runtime settings for `maimai-recommender-mcp`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    default_provider: Literal["diving_fish", "lxns", "arcade_qr"] = "diving_fish"

    diving_fish_username: str | None = None
    diving_fish_import_token: str | None = None

    lxns_friend_code: str | None = None
    lxns_api_token: str | None = None
    lxns_token_type: Literal["developer", "personal"] = "developer"

    enable_lxns_aliases: bool = True

    radar_font_path: str | None = None
    qr_allow_local_file: bool | None = None
    qr_max_image_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)

    network_mode: Literal["auto", "direct", "proxy_all"] = "auto"
    overseas_proxy: str | None = None
    arcade_proxy: str | None = None
    custom_ca_bundle: str | None = None

    default_output_format: Literal["image", "text", "both"] = "both"
    output_dir: Path | None = None
    image_format: Literal["auto", "png", "webp"] = "auto"
    cover_base_urls: Annotated[list[str] | None, NoDecode] = None
    card_font_dir: Path | None = None
    auto_download_fonts: bool = True

    diving_fish_base_url: str = DEFAULT_DIVING_FISH_BASE_URL
    lxns_base_url: str = DEFAULT_LXNS_BASE_URL
    dxrating_data_url: str = DEFAULT_DXRATING_DATA_URL

    catalog_ttl_sec: int = Field(default=86400, ge=0)
    stats_ttl_sec: int = Field(default=43200, ge=0)
    tags_ttl_sec: int = Field(default=86400, ge=0)
    aliases_ttl_sec: int = Field(default=86400, ge=0)

    mcp_transport: Literal["stdio", "streamable-http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8765, ge=1, le=65535)
    mcp_auth_token: str | None = None

    data_dir: Path = Field(default_factory=_default_data_dir)

    @field_validator(
        "diving_fish_username",
        "diving_fish_import_token",
        "lxns_friend_code",
        "lxns_api_token",
        "radar_font_path",
        "overseas_proxy",
        "arcade_proxy",
        "custom_ca_bundle",
        "mcp_auth_token",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("qr_allow_local_file", mode="before")
    @classmethod
    def _empty_bool_to_none(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @field_validator("auto_download_fonts", mode="before")
    @classmethod
    def _empty_bool_to_default(cls, value: object, info: ValidationInfo) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return cls.model_fields[info.field_name or ""].default
        return value

    @field_validator(
        "default_provider",
        "lxns_token_type",
        "network_mode",
        "default_output_format",
        "image_format",
        mode="before",
    )
    @classmethod
    def _normalize_enum_or_default(cls, value: object, info: ValidationInfo) -> object:
        field_name = info.field_name or ""
        if value is None or (isinstance(value, str) and not value.strip()):
            return cls.model_fields[field_name].default
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("output_dir", "card_font_dir", mode="before")
    @classmethod
    def _parse_optional_path(cls, value: object) -> Path | None:
        if value is None:
            return None
        if isinstance(value, Path):
            return value.expanduser()
        text = str(value).strip()
        return Path(text).expanduser() if text else None

    @field_validator("cover_base_urls", mode="before")
    @classmethod
    def _parse_csv_urls(cls, value: object) -> list[str] | None:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = text.split(",")
                items = parsed if isinstance(parsed, list) else [text]
            else:
                items = text.split(",")
        elif isinstance(value, (list, tuple, set)):
            items = list(value)
        else:
            items = [value]
        cleaned = [str(item).strip().rstrip("/") for item in items if str(item).strip()]
        return cleaned or None

    @field_validator(
        "diving_fish_base_url",
        "lxns_base_url",
        "dxrating_data_url",
        mode="before",
    )
    @classmethod
    def _normalize_url_or_default(cls, value: object, info: ValidationInfo) -> object:
        field_name = info.field_name or ""
        default = cls.model_fields[field_name].default
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned.rstrip("/") if field_name != "dxrating_data_url" else cleaned
        return value

    @field_validator(
        "catalog_ttl_sec",
        "stats_ttl_sec",
        "tags_ttl_sec",
        "aliases_ttl_sec",
        "qr_max_image_bytes",
        mode="before",
    )
    @classmethod
    def _empty_ttl_to_default(cls, value: object, info: ValidationInfo) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return cls.model_fields[info.field_name or ""].default
        return value

    @field_validator("data_dir", mode="before")
    @classmethod
    def _parse_data_dir(cls, value: object) -> Path:
        if value is None or (isinstance(value, str) and not value.strip()):
            return _default_data_dir()
        return Path(str(value).strip()).expanduser()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "maimai_recommender.db"

    @property
    def peer_snapshots_dir(self) -> Path:
        return self.data_dir / "peer_snapshots"

    @property
    def effective_qr_allow_local_file(self) -> bool:
        """Allow local file paths for QR input by default in stdio, disable in streamable-http."""
        if self.qr_allow_local_file is not None:
            return self.qr_allow_local_file
        return self.mcp_transport != "streamable-http"

    @property
    def default_account_key(self) -> str:
        if self.default_provider == "diving_fish" and self.diving_fish_username:
            return f"diving_fish:{self.diving_fish_username}"
        if self.default_provider == "lxns" and self.lxns_friend_code:
            return f"lxns:{self.lxns_friend_code}"
        if self.diving_fish_username:
            return f"diving_fish:{self.diving_fish_username}"
        if self.lxns_friend_code:
            return f"lxns:{self.lxns_friend_code}"
        if self.default_provider == "arcade_qr":
            return "arcade_qr:default"
        return "default"

    def ensure_dirs(self) -> None:
        """Create local persistence and L3 snapshot directories if missing."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.peer_snapshots_dir.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """Instantiate fresh settings from the current environment."""
    return Settings()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings singleton for server runtime use."""
    return Settings()


__all__ = ["Settings", "get_settings", "load_settings"]
