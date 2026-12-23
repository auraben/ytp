from __future__ import annotations

import threading
import time
import uuid
from typing import Any

CURSOR_TTL_SECONDS = 10 * 60


class CursorStore:
    def __init__(self, ttl: int = CURSOR_TTL_SECONDS) -> None:
        self.ttl = ttl
        self._items: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def put(self, payload: dict[str, Any]) -> str:
        token = uuid.uuid4().hex
        with self._lock:
            self._purge_locked()
            self._items[token] = (time.time() + self.ttl, payload)
        return token

    def get(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            self._purge_locked()
            stored = self._items.get(token)
            if not stored:
                return None
            return dict(stored[1])

    def _purge_locked(self) -> None:
        now = time.time()
        expired = [key for key, (expires, _) in self._items.items() if expires < now]
        for key in expired:
            self._items.pop(key, None)


cursors = CursorStore()
