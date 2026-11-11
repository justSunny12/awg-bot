"""store.py — хранилище модуля firewall: запись о пробе и отметка прежних ворот.

Идущая проба и итог последней — JSON в ключах состояния модуля (`st_firewall`)
через шов состояния ядра. Запись читают и закрывают разные процессы (команда
терминала начала, такт бота узнал исход), поэтому «прочитал — решил — записал»
идёт одной транзакцией с замком записи (`tx(immediate=True)`).

Форма записи — та же, что у прежних сборок: `until` — секунды эпохи, `by` —
канал прежними словами. Сверх неё два поля: `phase: "confirming"` у идущей —
подтверждение начато, настройки уже пишутся; `told: true` у закрытой — итог
сообщён человеку. Прежняя запись без полей — «не подтверждается» и
«сообщено»: повторного итога после обновления нет.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

TRIAL: Final = "fw_trial"                                # идущая проба
LAST: Final = "fw_trial_last"                            # чем кончилась последняя
GATE: Final = "legacy_ssh_gate_removed"                  # прежние ворота входа из туннеля сняты

Rec = dict[str, Any]


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _load(self, key: str) -> Rec | None:
        raw = state.get(self._db.conn(), key) or ""
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            return None
        return got if isinstance(got, dict) and got.get("id") else None

    def _save(self, key: str, rec: Rec | None) -> None:
        text = json.dumps(rec, ensure_ascii=False) if rec is not None else ""
        if state.put(self._db.conn(), key, text, skip_same=True):
            self._kernel.note(COUNTERS)                  # запись о пробе — не данные установки

    def trial(self) -> Rec | None:
        return self._load(TRIAL)

    def trial_put(self, rec: Rec | None) -> None:
        self._save(TRIAL, rec)

    def last(self) -> Rec | None:
        return self._load(LAST)

    def last_put(self, rec: Rec) -> None:
        self._save(LAST, rec)

    def gate_retired(self) -> bool:
        return bool(state.get(self._db.conn(), GATE))

    def gate_retired_put(self) -> None:
        if state.put(self._db.conn(), GATE, "1", skip_same=True):
            self._kernel.note(COUNTERS)
