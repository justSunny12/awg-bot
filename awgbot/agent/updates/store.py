"""store.py — хранилище модуля updates: ключи состояния `st_updates` через шов ядра.

- своя установка: `update_available_tag` (последняя найденная цель), `update_notified_tag` (о какой версии уже
  сказано), `update_checked_at` (JSON `{version, at}` — последний поход на GitHub), `update_releases` (JSON
  `{installed, releases}` — сохранённый список для ответов без сети), `update_meta` (кэш метаданных
  `{тег: {digest, meta}}`), `update_pending` (на какой тег ушёл установщик — итог скажет следующий старт),
  `updates_muted` («1» — уведомления заглушены), `update_installed_digest` («<версия> <sha256>» установленного
  выпуска) и `update_installed_digest_prev` (до трёх прежних строк, свежая первой);
- набор: `fleet_target` (JSON хода), `fleet_release` (выпуск набора поверх версии сервера — пишет только
  фиксация хода), `gwupd_<слот>` (JSON состояния шлюза в наборе).

То же значение второй раз не пишется; пустое — пустая строка; JSON, который не читается или не того вида, —
пустой того же вида.
"""
from __future__ import annotations

import json
from typing import Any, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.updates"
MODULE: Final = "updates"

AVAILABLE: Final = "update_available_tag"
NOTIFIED: Final = "update_notified_tag"
CHECKED: Final = "update_checked_at"
RELEASES: Final = "update_releases"
META: Final = "update_meta"
PENDING: Final = "update_pending"
MUTED: Final = "updates_muted"
DIGEST: Final = "update_installed_digest"
DIGEST_PREV: Final = "update_installed_digest_prev"
RUN: Final = "fleet_target"
RELEASE: Final = "fleet_release"
GW_PREFIX: Final = "gwupd_"

# состояния записи хода (`RUN`, поле `state`): по ним судит и набор, и своя установка (итог шага сервера внутри
# хода говорит ход), поэтому словарь — у записи, а не у одной из частей
RUNNING, ROLLING_BACK, DONE, ROLLED_BACK, ROLLBACK_FAILED = (
    "running", "rolling_back", "done", "rolled_back", "rollback_failed")
ACTIVE_RUN: Final = (RUNNING, ROLLING_BACK)             # ход идёт: команды шлёт только он


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> Any:
        return self._kernel.tx(owner=MODULE, immediate=True)

    def get(self, key: str) -> str:
        return self._state.get(key) or ""

    def put(self, key: str, value: str) -> bool:
        return self._state.put(key, value, skip_same=True)

    def get_dict(self, key: str) -> dict[str, Any]:
        try:
            data = json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def put_dict(self, key: str, data: dict[str, Any]) -> None:
        self.put(key, json.dumps(data, ensure_ascii=False) if data else "")

    # ── набор: шлюзы ─────────────────────────────────────────────────────────
    def gw(self, slot: int) -> dict[str, Any]:
        return self.get_dict(f"{GW_PREFIX}{int(slot)}")

    def gw_put(self, slot: int, data: dict[str, Any]) -> None:
        self.put_dict(f"{GW_PREFIX}{int(slot)}", data)

    def gw_slots(self) -> list[int]:
        out: list[int] = []
        for key in self._state.select(GW_PREFIX):
            tail = key[len(GW_PREFIX):]
            if tail.isdigit():
                out.append(int(tail))
        return sorted(out)

    def gw_drop(self, slot: int) -> None:
        self._state.delete(f"{GW_PREFIX}{int(slot)}")


__all__ = ["ACTIVE_RUN", "AVAILABLE", "CHECKED", "DIGEST", "DIGEST_PREV", "DONE", "GW_PREFIX", "META", "MODULE",
           "MUTED", "NOTIFIED", "OWNER", "PENDING", "RELEASE", "RELEASES", "ROLLBACK_FAILED", "ROLLED_BACK",
           "ROLLING_BACK", "RUN", "RUNNING", "Store"]
