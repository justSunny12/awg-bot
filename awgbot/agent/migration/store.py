"""store.py — хранилище модуля migration: таблица `migration_cohort` и ключи состояния `st_migration`.

Когорта — живые устройства на момент включения переезда (строки старых записей пары): её замораживают
намеренно — считай по живому правилу постоянно, и знаменатель гуляет, а «переезд готов» становится
состоянием, которое умеет раззавершаться. Хранится строками, а не пересчитывается: пересчёт после
перезапуска собрал бы когорту заново по свежим рукопожатиям, и заморозка была бы фиктивной. Удалённое
устройство выпадает каскадом внешнего ключа — удаление устройства проходит всегда.

Та же таблица держит жребий первого рукопожатия двойника: «устройство переехало» говорится один раз на
пару, а рукопожатия пишет не этот модуль (`traffic`) — отметку «сказано» держит строка старой записи
пары (`greeted`). Старая запись вне когорты (устройство молчало при включении и ожило в окне, новое
устройство окна) получает строку с `frozen = 0` только ради отметки. Ключи состояния — через шов ядра:
`migration_state` («running» — переезд идёт, пусто — нет), `migration_ready_announced` («1» — готовность
доложена), `migration_driven` («1» — идущий переезд начат сменой ядра: отменить его нельзя; знание для показа,
решает файл поколения хоста), `awg_restart_needed` (отметка «ждёт перезапуска» — имя интерфейса, ставшего основным на финале; что
гасить после перезапуска — роль `old` у `peers`), `migration_restart_at` (когда перезапуск назначен),
`migration_prepare_iface` (имя, под которым начат подъём второго интерфейса, с отметкой «гасить» — `имя:retire`;
подсеть и порт не хранятся: их несёт сам конфиг), `migration_generation_due` (`<поколение>:<идентификатор протокола>`,
идентификатор может быть пуст — основной интерфейс после повышения сменой ядра уже этого поколения, а файл поколения
хоста и настройка протокола ещё нет: запись доводится до успеха). Занятое имя, нужда перезапуска и недописанное
поколение относятся к диску и службе AWG этого хоста — копия с другого хоста их не приносит.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Iterable

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.schema import Table
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.migration"
MODULE: Final = "migration"

STATE: Final = "migration_state"
READY: Final = "migration_ready_announced"
DRIVEN: Final = "migration_driven"
RESTART: Final = "awg_restart_needed"
RESTART_AT: Final = "migration_restart_at"
RUNNING: Final = "running"
PREP_IFACE: Final = "migration_prepare_iface"
_RETIRE: Final = ":retire"
GEN_DUE: Final = "migration_generation_due"

COHORT: Final = Table("migration_cohort", ("""
CREATE TABLE migration_cohort (
    device_id INTEGER PRIMARY KEY,                 -- номер СТАРОЙ записи пары
    frozen    INTEGER NOT NULL DEFAULT 1,          -- 1 — в замороженном составе; 0 — строка ради отметки
    greeted   INTEGER NOT NULL DEFAULT 0,          -- 1 — «устройство переехало» сказано
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
)""",))

TABLES: Final[tuple[Table, ...]] = (COHORT,)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        """`immediate` — замок записи с первой строки: сверка внутри транзакции не делит мига с чужой записью."""
        return self._kernel.tx(immediate=immediate, owner=MODULE)

    # ── ключи состояния ──────────────────────────────────────────────────────

    def running(self) -> bool:
        return (self._state.get(STATE) or "") == RUNNING

    def running_put(self, on: bool, *, driven: bool = False) -> None:
        self._state.put(STATE, RUNNING if on else "", skip_same=True)
        self._state.put(DRIVEN, "1" if on and driven else "", skip_same=True)

    def driven(self) -> bool:
        return self.running() and (self._state.get(DRIVEN) or "") == "1"

    def ready_told(self) -> bool:
        return (self._state.get(READY) or "") == "1"

    def ready_put(self, told: bool) -> None:
        self._state.put(READY, "1" if told else "", skip_same=True)

    def restart(self) -> str:
        return self._state.get(RESTART) or ""

    def restart_at(self) -> str:
        return self._state.get(RESTART_AT) or ""

    def restart_put(self, iface: str, at: str) -> None:
        self._state.put(RESTART, iface, skip_same=True)
        self._state.put(RESTART_AT, at, skip_same=True)

    def prep(self) -> tuple[str, bool]:
        """Занятое имя начатого подъёма (пусто — нет) и отметка «гасить»."""
        raw = self._state.get(PREP_IFACE) or ""
        if raw.endswith(_RETIRE):
            return raw[:-len(_RETIRE)], True
        return raw, False

    def prep_put(self, iface: str, *, retire: bool = False) -> None:
        self._state.put(PREP_IFACE, iface + (_RETIRE if retire and iface else ""), skip_same=True)

    def gen_due(self) -> tuple[int, str] | None:
        """Недописанное поколение основного интерфейса и идентификатор протокола (пусто — поставка его не задаёт);
        `None` — дописывать нечего."""
        raw = self._state.get(GEN_DUE) or ""
        if not raw:
            return None
        gen, _, protocol = raw.partition(":")
        return int(gen), protocol

    def gen_due_put(self, gen: int | None, protocol: str = "") -> None:
        self._state.put(GEN_DUE, "" if gen is None else f"{int(gen)}:{protocol}", skip_same=True)

    # ── когорта и отметки ────────────────────────────────────────────────────

    def cohort(self) -> set[int]:
        """Записи старых устройств замороженного состава (удалённые выпали каскадом)."""
        rows = self._kernel.conn().execute("SELECT device_id FROM migration_cohort WHERE frozen = 1").fetchall()
        return {int(r[0]) for r in rows}

    def cohort_put(self, device_ids: Iterable[int]) -> None:
        """Состав целиком — заново: прежние строки состава становятся строками отметок."""
        with self.tx() as cur:
            cur.execute("UPDATE migration_cohort SET frozen = 0 WHERE frozen = 1")
            cur.executemany("INSERT INTO migration_cohort (device_id, frozen) VALUES (?, 1) "
                            "ON CONFLICT(device_id) DO UPDATE SET frozen = 1", [(int(d),) for d in device_ids])

    def cohort_drop(self) -> None:
        """Переезд кончился: состав и отметки — прочь."""
        with self.tx() as cur:
            cur.execute("DELETE FROM migration_cohort")

    def greeted(self) -> set[int]:
        rows = self._kernel.conn().execute("SELECT device_id FROM migration_cohort WHERE greeted = 1").fetchall()
        return {int(r[0]) for r in rows}

    def greet_claim(self, origin: int) -> bool:
        """Жребий «устройство переехало»: `True` — отметку поставил этот вызов (говорить ему)."""
        with self.tx() as cur:
            cur.execute("INSERT INTO migration_cohort (device_id, frozen, greeted) VALUES (?, 0, 1) "
                        "ON CONFLICT(device_id) DO UPDATE SET greeted = 1 WHERE greeted = 0", (int(origin),))
            return int(cur.rowcount) > 0


__all__ = ["COHORT", "MODULE", "OWNER", "RUNNING", "Store", "TABLES"]
