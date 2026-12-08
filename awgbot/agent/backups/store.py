"""store.py — хранилище модуля backups: ключи своей таблицы состояния (`st_backups`).

Таблиц базы у модуля нет. Ключи: фраза копий (секрет), отметка «нужна копия», копии такта, отданные на
доставку (что закроет доставка каждой), месяц последней доставленной месячной копии и месяц сказанного «копия не снята без фразы», ожидание
шлюзов после восстановления, просьба развернуть обвязку доступа через шлюзы после восстановления, отпечатки
того, что лежит в последней полной копии, последний слитый эпизод возврата пользователей.

Запись того же значения не пишется вовсе: запись того же — всё равно страница на диск и коммит. JSON читается с терпением к мусору: не объект — пусто.
"""
from __future__ import annotations

import json
from typing import Any, ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.backups"
MODULE: Final = "backups"

PHRASE: Final = "backup_passphrase"
EVENT: Final = "backup_event_due"          # {"at", "why": [{kind, slot?, name?, label?}]}
# {"full"|"partial": {"at": момент снятия, "month"?: «ГГГГ-ММ», "mark"?: момент отметки}} — копии такта, отданные на
# доставку (не больше одной каждого вида): зеркало ждущих строк нитей их событий; пишется одной транзакцией с
# выпуском, снимается действием «после доставки»
WAITING: Final = "backup_waiting"
MONTH: Final = "last_backup"               # «ГГГГ-ММ» последней доставленной (или отвергнутой) месячной копии
NOKEY: Final = "backup_nokey_noticed"      # «ГГГГ-ММ» пропущенной копии, о которой сказано
WAIT: Final = "restore_wait"               # {"at", "empty", "slots": {номер: {name, label, link_if}}}
PRINTS: Final = "backup_prints"            # {"copy": отпечатки последней полной копии, "seen": последние увиденные}
# «1» — итог восстановления из копии просил развернуть обвязку доступа через шлюзы, а такт развёртывания ещё не
# снял просьбу: ключ, а не память процесса — перезапуск агента до такта развёртывание не теряет
PROVISION: Final = "restore_provision"
# {имя маркера итога восстановления: его отпечаток} — маркер сказан, а убрать его ещё не удалось (обрыв между фиксацией
# и снятием): следующее чтение не скажет его второй раз
TOLD: Final = "restore_told"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    @property
    def table(self) -> str:
        """Таблица состояния модуля — оператору всей базы."""
        return table_of(OWNER)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        """Транзакция под именем модуля: «прочитал — решил — записал»."""
        return self._kernel.tx(immediate=immediate, owner=MODULE)

    def get(self, key: str) -> str:
        return self._state.get(key) or ""

    def put(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)

    def drop(self, key: str) -> None:
        if self._state.has(key):
            self._state.delete(key)

    def get_json(self, key: str) -> dict[str, Any]:
        """Ключ как JSON-объект; пусто, мусор или не объект — пустой словарь."""
        try:
            data = json.loads(self.get(key) or "null")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def put_json(self, key: str, value: dict[str, Any] | None) -> None:
        """Пустое — ключ прочь."""
        if not value:
            self.drop(key)
        else:
            self.put(key, json.dumps(value, ensure_ascii=False, sort_keys=True))


__all__ = ["EVENT", "MODULE", "MONTH", "NOKEY", "OWNER", "PHRASE", "PRINTS", "PROVISION", "Store", "WAIT", "WAITING",
           "table_of"]
