"""Meme usage history, deduplication, and licensing attribution store."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set

from .config import DEFAULT_WORK_ROOT


@dataclass
class MemeUsageRecord:
    asset_id: str
    source: str
    category: str
    title: str
    usage_count: int
    last_used_ts: float
    content_hash: str
    reuse_permission: str
    attribution: str


class MemeHistoryStore:
    """Tracks historical and per-project meme usage in .work/meme_history.json."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or (DEFAULT_WORK_ROOT / "meme_history.json")
        self._records: Dict[str, MemeUsageRecord] = {}
        self.project_used_ids: Set[str] = set()
        self.project_used_hashes: Set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for aid, item in (raw.get("records") or {}).items():
                self._records[aid] = MemeUsageRecord(**item)
        except Exception:
            self._records = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"records": {k: asdict(v) for k, v in self._records.items()}}
        self.path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def reset_project_session(self) -> None:
        self.project_used_ids.clear()
        self.project_used_hashes.clear()

    def is_used_in_project(self, asset_id: str, content_hash: str = "") -> bool:
        if asset_id in self.project_used_ids:
            return True
        if content_hash and content_hash in self.project_used_hashes:
            return True
        return False

    def get_usage(self, asset_id: str) -> Optional[MemeUsageRecord]:
        return self._records.get(asset_id)

    def record_use(
        self,
        asset_id: str,
        source: str,
        category: str,
        title: str,
        content_hash: str,
        reuse_permission: str,
        attribution: str,
    ) -> None:
        self.project_used_ids.add(asset_id)
        if content_hash:
            self.project_used_hashes.add(content_hash)

        prev = self._records.get(asset_id)
        now = time.time()
        if prev:
            prev.usage_count += 1
            prev.last_used_ts = now
            prev.category = category or prev.category
            prev.title = title or prev.title
        else:
            self._records[asset_id] = MemeUsageRecord(
                asset_id=asset_id,
                source=source,
                category=category,
                title=title,
                usage_count=1,
                last_used_ts=now,
                content_hash=content_hash,
                reuse_permission=reuse_permission,
                attribution=attribution,
            )
        self.save()

    def recent_attributions(self, limit: int = 12) -> List[Dict]:
        items = sorted(self._records.values(), key=lambda r: r.last_used_ts, reverse=True)
        return [asdict(r) for r in items[:limit]]


def compute_file_hash(path: Path) -> str:
    if not path.exists():
        return ""
    h = hashlib.sha1()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]
