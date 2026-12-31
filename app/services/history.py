"""Persistent on-disk output history across Local File Studio restarts."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any
import uuid

from app.config import Settings
from app.models import HistoryItem
from app.services.storage import StorageManager

_MAX_HISTORY_ITEMS = 60


class HistoryManager:
    """Persists completed outputs in workspace_tmp/history across app restarts."""

    def __init__(self, settings: Settings) -> None:
        self.root = (settings.workspace_tmp.resolve() / "history")
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "history.json"
        self._lock = threading.Lock()
        self._items: list[HistoryItem] = []
        self._load_locked()

    def _load_locked(self) -> None:
        if not self.manifest_path.exists():
            self._items = []
            return
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            loaded: list[HistoryItem] = []
            for entry in raw:
                item = HistoryItem(**entry)
                if (self.root / item.stored_filename).exists():
                    loaded.append(item)
            self._items = loaded[:_MAX_HISTORY_ITEMS]
        except Exception:
            self._items = []

    def _save_locked(self) -> None:
        payload = [it.model_dump() for it in self._items]
        tmp_path = self.root / f"history.{uuid.uuid4().hex[:6]}.json.tmp"
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.manifest_path)

    def list_items(self) -> list[HistoryItem]:
        with self._lock:
            self._items = [it for it in self._items if (self.root / it.stored_filename).exists()]
            return list(self._items)

    def record_item(
        self,
        src_path: Path,
        filename: str,
        source_filename: str,
        mode: str,
        original_bytes: int,
        output_bytes: int,
        saved_percent: float | None,
        warnings: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> HistoryItem | None:
        if not src_path.exists():
            return None
        safe_name = StorageManager.sanitize_filename(filename.replace("/", "_"))
        hid = uuid.uuid4().hex[:12]
        stored_name = f"{hid}_{safe_name}"
        dst_path = self.root / stored_name
        shutil.copy2(src_path, dst_path)

        item = HistoryItem(
            history_id=hid,
            filename=safe_name,
            stored_filename=stored_name,
            source_filename=source_filename,
            mode=mode,
            original_bytes=original_bytes,
            output_bytes=output_bytes,
            saved_percent=saved_percent,
            warnings=list(warnings or []),
            details=dict(details or {}),
            created_at=time.time(),
        )
        with self._lock:
            self._items.insert(0, item)
            while len(self._items) > _MAX_HISTORY_ITEMS:
                old = self._items.pop()
                (self.root / old.stored_filename).unlink(missing_ok=True)
            self._save_locked()
        return item

    def get_file(self, history_id: str) -> tuple[Path, str]:
        clean_id = StorageManager.validate_id(history_id, "history_id")
        with self._lock:
            item = next((it for it in self._items if it.history_id == clean_id), None)
        if item is None:
            raise KeyError(f"Unknown history item: {clean_id}")
        path = (self.root / item.stored_filename).resolve()
        if not path.is_relative_to(self.root) or not path.exists():
            raise FileNotFoundError("Saved history file is no longer on disk.")
        return path, item.filename

    def delete_item(self, history_id: str) -> bool:
        clean_id = StorageManager.validate_id(history_id, "history_id")
        with self._lock:
            target = next((it for it in self._items if it.history_id == clean_id), None)
            if target is None:
                return False
            self._items = [it for it in self._items if it.history_id != clean_id]
            (self.root / target.stored_filename).unlink(missing_ok=True)
            self._save_locked()
            return True

    def clear_all(self) -> int:
        with self._lock:
            count = len(self._items)
            for it in self._items:
                (self.root / it.stored_filename).unlink(missing_ok=True)
            self._items = []
            self._save_locked()
            return count
