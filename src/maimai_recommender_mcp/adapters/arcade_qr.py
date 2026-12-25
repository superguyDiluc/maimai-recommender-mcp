"""CN Arcade QR (`SGWCMAID...`) score adapter backed by optional `maimai-py`.

Important notes:
- `maimai-py==1.7.0` pins `httpx>=0.28.0,<0.29.0`, whereas this project's lockfile
  may resolve `httpx>=0.29`. Therefore `maimai_py` is imported dynamically at
  runtime only when this adapter is invoked.
- Supports either a raw `SGWCMAID...` code string or a QR code image (file path
  or base64 data URI / raw base64 string) decoded via optional `cv2` or `pyzbar`.
- Persists/reuses `maimai_py`'s AES-encrypted credentials in SQLite (`arcade_credentials`
  table) or a local JSON file (`0o600` permissions) so users do not need to rescan.
"""

from __future__ import annotations

import base64
import importlib
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from maimai_recommender_mcp.adapters.base import ScoreAdapter
from maimai_recommender_mcp.data.rating import B15_SIZE, B35_SIZE, calc_chart_rating
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartType,
    PlayerSnapshot,
    make_chart_uid,
)

SGWCMAID_RE = re.compile(r"SGWCMAID[A-Za-z0-9]+")
_DATA_URI_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.+)$", re.DOTALL)
_CREDENTIALS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS arcade_credentials (
    account_key TEXT PRIMARY KEY,
    credentials_b64 TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


class ArcadeQrError(RuntimeError):
    """Base error for CN Arcade QR score synchronization."""


class ArcadeDependencyError(ArcadeQrError):
    """Raised when optional `maimai-py` or QR decoding libraries are unavailable."""


def _import_maimai_py() -> tuple[Any, Any]:
    """Dynamically import `maimai_py` and `ArcadeProvider` with actionable error guidance."""
    try:
        maimai_mod = importlib.import_module("maimai_py")
        providers_mod = importlib.import_module("maimai_py.providers")
        arcade_provider_cls = getattr(providers_mod, "ArcadeProvider")
        return maimai_mod, arcade_provider_cls
    except (ImportError, AttributeError) as exc:
        raise ArcadeDependencyError(
            "Optional dependency 'maimai-py' is not installed or incompatible in this environment. "
            "Install it in a compatible environment (`httpx>=0.28,<0.29`, e.g. "
            "`uv pip install \"maimai-py==1.7.0\"`), or use the 'diving_fish' / 'lxns' adapter instead."
        ) from exc


def _decode_qr_image_bytes(image_bytes: bytes) -> str:
    """Decode QR text from raw image bytes using optional `cv2` or `pyzbar` + `PIL`."""
    # Strategy 1: OpenCV QRCodeDetector
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is not None:
            detector = cv2.QRCodeDetector()
            decoded, _points, _ = detector.detectAndDecode(img)
            if decoded:
                return str(decoded)
    except ImportError:
        pass

    # Strategy 2: pyzbar + Pillow
    try:
        from io import BytesIO

        pyzbar = importlib.import_module("pyzbar.pyzbar")
        pil_image = importlib.import_module("PIL.Image")
        with pil_image.open(BytesIO(image_bytes)) as img:
            results = pyzbar.decode(img)
            if results:
                return results[0].data.decode("utf-8", errors="ignore")
    except ImportError as exc:
        raise ArcadeDependencyError(
            "QR image decoding requires either 'opencv-python-headless' or 'pyzbar' + 'pillow'. "
            "Alternatively, decode the QR externally and pass the raw 'SGWCMAID...' string directly."
        ) from exc

    raise ArcadeQrError("Could not detect a valid QR code in the provided image.")


def extract_sgwcmaid_code(qr_payload: str) -> str:
    """Extract a `SGWCMAID...` login code from a raw string, image path, or base64 image."""
    payload = qr_payload.strip()
    if not payload:
        raise ArcadeQrError("QR payload must not be empty.")

    # 1. Direct raw SGWCMAID string (or text containing one).
    match = SGWCMAID_RE.search(payload)
    if match:
        return match.group(0)

    # 2. Local image file path.
    candidate_path = Path(payload).expanduser()
    if len(payload) < 512 and "\n" not in payload and candidate_path.is_file():
        decoded = _decode_qr_image_bytes(candidate_path.read_bytes())
        match = SGWCMAID_RE.search(decoded)
        if not match:
            raise ArcadeQrError(
                f"Decoded QR content from {candidate_path} does not contain a SGWCMAID code."
            )
        return match.group(0)

    # 3. Base64 image data URI or raw base64 payload.
    data_uri_match = _DATA_URI_RE.match(payload)
    b64_text = data_uri_match.group(1) if data_uri_match else payload
    try:
        image_bytes = base64.b64decode(re.sub(r"\s+", "", b64_text), validate=True)
    except Exception as exc:
        raise ArcadeQrError(
            "Input is neither a valid 'SGWCMAID...' code, an existing image file path, "
            "nor a valid base64-encoded QR image."
        ) from exc

    decoded = _decode_qr_image_bytes(image_bytes)
    match = SGWCMAID_RE.search(decoded)
    if not match:
        raise ArcadeQrError("Decoded QR image does not contain a SGWCMAID code.")
    return match.group(0)


def _normalize_arcade_type(raw_type: Any) -> ChartType | None:
    text = str(getattr(raw_type, "value", raw_type) or "").strip().lower()
    if "dx" in text:
        return "dx"
    if "standard" in text or text in ("sd", "std"):
        return "sd"
    return None


def _normalize_level_index(raw_level: Any) -> int | None:
    val = getattr(raw_level, "value", raw_level)
    if isinstance(val, int) and 0 <= val <= 4:
        return val
    text = str(val or "").strip().lower()
    mapping = {"basic": 0, "advanced": 1, "expert": 2, "master": 3, "remaster": 4}
    return mapping.get(text)


def _resolve_chart(
    song_id: str,
    chart_type: ChartType,
    level_index: int,
    charts_by_source_id: dict[str, list[CanonicalChart]] | None,
) -> CanonicalChart | None:
    if not charts_by_source_id:
        return None
    for chart in charts_by_source_id.get(song_id) or []:
        if chart.chart_type == chart_type and chart.level_index == level_index:
            return chart
    try:
        numeric_id = int(song_id)
        alt_id = str(numeric_id + 10000) if (chart_type == "dx" and numeric_id < 10000) else None
        if alt_id:
            for chart in charts_by_source_id.get(alt_id) or []:
                if chart.chart_type == chart_type and chart.level_index == level_index:
                    return chart
    except (TypeError, ValueError):
        pass
    return None


def _enum_name_or_none(value: Any) -> str | None:
    if value is None:
        return None
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name.lower()
    text = str(value).strip()
    return text or None


class ArcadeQrAdapter(ScoreAdapter):
    """Adapter for syncing CN arcade scores via `SGWCMAID` QR code and `maimai-py`."""

    name = "arcade_qr"

    def __init__(
        self,
        *,
        store: SQLiteStore | None = None,
        credentials_path: Path | str | None = None,
        default_account_key: str = "arcade_qr:default",
    ) -> None:
        self.store = store
        self.credentials_path = Path(credentials_path) if credentials_path is not None else None
        self.default_account_key = default_account_key
        if self.store is not None:
            self._ensure_sqlite_table()

    def _sqlite_conn(self) -> sqlite3.Connection | None:
        if self.store is None:
            return None
        return self.store._conn  # noqa: SLF001

    def _ensure_sqlite_table(self) -> None:
        conn = self._sqlite_conn()
        if conn is not None:
            with conn:
                conn.executescript(_CREDENTIALS_TABLE_SQL)

    def _normalize_account_key(self, account: str | None) -> str:
        raw = (account or self.default_account_key).strip()
        if not raw:
            return "arcade_qr:default"
        return raw if raw.startswith("arcade_qr:") else f"arcade_qr:{raw}"

    def save_credentials(self, account_key: str, credentials: bytes | str) -> None:
        """Persist encrypted `maimai_py` credentials to SQLite and/or local JSON file."""
        key = self._normalize_account_key(account_key)
        raw_bytes = credentials if isinstance(credentials, bytes) else credentials.encode("utf-8")
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        now = time.time()

        conn = self._sqlite_conn()
        if conn is not None:
            self._ensure_sqlite_table()
            with conn:
                conn.execute(
                    """
                    INSERT INTO arcade_credentials (account_key, credentials_b64, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(account_key) DO UPDATE SET
                        credentials_b64 = excluded.credentials_b64,
                        updated_at = excluded.updated_at
                    """,
                    (key, encoded, now),
                )

        if self.credentials_path is not None:
            self.credentials_path.parent.mkdir(parents=True, exist_ok=True)
            existing: dict[str, Any] = {}
            if self.credentials_path.is_file():
                try:
                    existing = json.loads(self.credentials_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    existing = {}
            existing[key] = {"credentials_b64": encoded, "updated_at": now}
            self.credentials_path.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if os.name == "posix":
                os.chmod(self.credentials_path, 0o600)

    def load_credentials(self, account_key: str) -> bytes | None:
        """Load persisted `maimai_py` credentials bytes for `account_key`, or `None`."""
        key = self._normalize_account_key(account_key)

        conn = self._sqlite_conn()
        if conn is not None:
            self._ensure_sqlite_table()
            row = conn.execute(
                "SELECT credentials_b64 FROM arcade_credentials WHERE account_key = ?",
                (key,),
            ).fetchone()
            if row is not None and row[0]:
                return base64.b64decode(row[0])

        if self.credentials_path is not None and self.credentials_path.is_file():
            try:
                data = json.loads(self.credentials_path.read_text(encoding="utf-8"))
                entry = data.get(key)
                if isinstance(entry, dict) and entry.get("credentials_b64"):
                    return base64.b64decode(entry["credentials_b64"])
            except (OSError, ValueError):
                return None

        return None

    def clear_credentials(self, account_key: str) -> bool:
        """Remove persisted credentials for `account_key`."""
        key = self._normalize_account_key(account_key)
        removed = False

        conn = self._sqlite_conn()
        if conn is not None:
            self._ensure_sqlite_table()
            with conn:
                cursor = conn.execute(
                    "DELETE FROM arcade_credentials WHERE account_key = ?",
                    (key,),
                )
                removed = removed or cursor.rowcount > 0

        if self.credentials_path is not None and self.credentials_path.is_file():
            try:
                data = json.loads(self.credentials_path.read_text(encoding="utf-8"))
                if key in data:
                    del data[key]
                    self.credentials_path.write_text(
                        json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    removed = True
            except (OSError, ValueError):
                pass

        return removed

    async def fetch_peer_bests(
        self,
        account: str,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        raise NotImplementedError(
            "ArcadeQrAdapter only supports authenticated personal score synchronization."
        )

    async def fetch_player_snapshot(
        self,
        account: str | None = None,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        qr_payload: str | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch latest CN arcade scores using a `SGWCMAID` QR payload or saved credentials."""
        account_key = self._normalize_account_key(account)
        maimai_mod, arcade_provider_cls = _import_maimai_py()

        client = maimai_mod.MaimaiClient()
        provider = arcade_provider_cls()
        player_identifier_cls = getattr(maimai_mod, "PlayerIdentifier", None)

        if qr_payload is not None:
            code = extract_sgwcmaid_code(qr_payload)
            identifier = await client.identifiers(code, provider=provider)
            creds = getattr(identifier, "credentials", None)
            if creds:
                self.save_credentials(account_key, creds)
        else:
            saved_creds = self.load_credentials(account_key)
            if saved_creds is None:
                raise ArcadeQrError(
                    f"No saved arcade credentials found for {account_key!r}. "
                    "Provide a 'SGWCMAID...' QR code string or QR image path to authenticate."
                )
            if player_identifier_cls is None:
                raise ArcadeDependencyError("Installed 'maimai_py' module lacks PlayerIdentifier.")
            identifier = player_identifier_cls(credentials=saved_creds)

        raw_scores_obj = await client.scores(identifier, provider=provider)
        raw_scores = (
            raw_scores_obj.scores
            if hasattr(raw_scores_obj, "scores")
            else list(raw_scores_obj or [])
        )

        now = datetime.now(timezone.utc)
        best_by_uid: dict[str, CanonicalScore] = {}
        for item in raw_scores:
            raw_id = getattr(item, "id", None)
            if raw_id is None:
                continue
            try:
                if int(raw_id) >= 100000:
                    continue
            except (TypeError, ValueError):
                pass

            chart_type = _normalize_arcade_type(getattr(item, "type", None))
            level_index = _normalize_level_index(getattr(item, "level_index", None))
            if chart_type is None or level_index is None:
                continue

            song_id = str(raw_id)
            matched = _resolve_chart(song_id, chart_type, level_index, charts_by_source_id)
            chart_uid = (
                matched.chart_uid
                if matched is not None
                else make_chart_uid(song_id, chart_type, level_index)
            )
            achievement = float(getattr(item, "achievements", 0.0) or 0.0)
            ds = matched.ds if matched is not None else float(getattr(item, "level_value", 0.0) or 0.0)
            official_rating = calc_chart_rating(ds, achievement) if ds > 0 else 0

            score = CanonicalScore(
                chart_uid=chart_uid,
                achievement=achievement,
                dx_score=int(getattr(item, "dx_score", 0) or 0),
                fc=_enum_name_or_none(getattr(item, "fc", None)),
                fs=_enum_name_or_none(getattr(item, "fs", None)),
                official_rating=official_rating,
                source=self.name,
                synced_at=now,
                is_b15=matched.is_new if matched is not None else False,
                in_b50=False,
            )
            existing = best_by_uid.get(chart_uid)
            if existing is None or (score.achievement, score.dx_score) > (
                existing.achievement,
                existing.dx_score,
            ):
                best_by_uid[chart_uid] = score

        all_scores = list(best_by_uid.values())
        b35_sorted = sorted(
            (s for s in all_scores if not s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B35_SIZE]
        b15_sorted = sorted(
            (s for s in all_scores if s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B15_SIZE]
        b35_uids = [s.chart_uid for s in b35_sorted]
        b15_uids = [s.chart_uid for s in b15_sorted]
        b50_set = set(b35_uids) | set(b15_uids)
        final_scores = [s.model_copy(update={"in_b50": s.chart_uid in b50_set}) for s in all_scores]

        b35_rating = sum(s.official_rating for s in b35_sorted)
        b15_rating = sum(s.official_rating for s in b15_sorted)
        return PlayerSnapshot(
            account_key=account_key,
            source=self.name,
            display_name=account_key,
            total_rating=b35_rating + b15_rating,
            b35_rating=b35_rating,
            b15_rating=b15_rating,
            b35_floor=b35_sorted[-1].official_rating if b35_sorted else 0,
            b15_floor=b15_sorted[-1].official_rating if b15_sorted else 0,
            scores=final_scores,
            b35_uids=b35_uids,
            b15_uids=b15_uids,
            is_full_records=True,
            synced_at=now,
        )


__all__ = [
    "ArcadeDependencyError",
    "ArcadeQrAdapter",
    "ArcadeQrError",
    "extract_sgwcmaid_code",
]
