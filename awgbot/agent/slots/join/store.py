"""store.py — хранилище сопряжения шлюза: запись `gw_join_<слот>` (ключ модуля слотов).

{"id": 16 hex, "kind": new | replace | same, "slot", "link_if", "port", "cidr",
 "device": id | "new", "prev_device": id, "name": имя слота для текстов,
 "version": выпуск для шлюза, "issued", "expires": ISO,
 "sessions", "attempts", "endpoints": [адрес], "hosts": {адрес: hostname},
 "msg": [чат, сообщение], "state": waiting | connected | accepted | linked | closing}

closing — возврат линка начат (срок, отмена, код, `why`) и не удался или ещё
не сделан: такт сопряжений повторяет его.

Запись — та же, что писали прежние сборки: снятая — пустая строка (ключ
остаётся), то же значение второй раз не пишется и не коммитится, запись —
счётчик, а не данные установки.
"""
from __future__ import annotations

import json
from typing import Any, ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

KEY: Final = "gw_join"

Rec = dict[str, Any]


def key(slot: int) -> str:
    return f"{KEY}_{int(slot)}"


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self) -> ContextManager[object]:
        """Транзакция записи: факт сопряжения и событие о нём — вместе (транзакции ядра вложенные)."""
        return self._db.tx()

    def get(self, slot: int) -> Rec:
        raw = state.get(self._db.conn(), key(slot)) or ""
        try:
            data = json.loads(raw) if raw.startswith("{") else {}
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    def put(self, slot: int, rec: Rec | None) -> None:
        k = key(slot)
        text = json.dumps(rec, ensure_ascii=False) if rec else ""
        was = state.get(self._db.conn(), k)
        if was is not None and was == text:
            return
        with self._db.tx() as cur:
            state.put(cur, k, text)
            self._kernel.note(COUNTERS)                  # отметка — после записи

    def all(self, max_slots: int) -> list[Rec]:
        """Живые записи по всем номерам, которые могут быть: строки слотов и номера
        сверх них (новый слот строки ещё не имеет)."""
        out = []
        for n in range(1, int(max_slots) + 1):
            rec = self.get(n)
            if rec.get("id"):
                out.append(rec)
        return out
