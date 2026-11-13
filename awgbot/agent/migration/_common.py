"""_common.py — журнал, ключи состояния, итоги включения и прогресса, факты для
уведомлений, тип отказа механики и замок рычага переезда."""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final, Iterator

from awgbot.agent.migration.model import BUSY

log = logging.getLogger("awgbot.migration")

# Состояние живёт в ключах состояния одним ключом. Значения намеренно строковые и
# читаемые: в базу заглядывают руками, и «running» понятнее единицы. Фильтру видимости
# устройств прежнего слоя базы то же состояние нужно прямо в запросе — у него свои
# константы тех же значений (их равенство стережёт тест модуля).
STATE_KEY: Final = "migration_state"
STATE_RUNNING: Final = "running"
STATE_OFF: Final = ""
READY_ANNOUNCED: Final = "migration_ready_announced"
PROMOTED_KEY: Final = "awg_promoted_iface"
RESTART_KEY: Final = "awg_restart_needed"

# Живым считается устройство, чей хендшейк не старше этого срока. Одно правило
# вместо пяти: неактивированные, бесустройственные и никогда не подключавшиеся
# отсекаются им же — у них хендшейка нет вовсе.
LIVE_DAYS: Final = 14

# имена второго интерфейса по порядку: первое, которого нет среди конфигов
IF_CANDIDATES: Final = tuple(f"awg{i}" for i in range(1, 10))


@dataclass
class MigrationStart:
    """Итог включения рычага."""
    born: int = 0                 # сколько двойников рождено этим заходом
    already: int = 0              # сколько уже было (повторное включение)
    cohort_devices: int = 0
    cohort_clients: int = 0
    failed: list[str] = field(default_factory=list)
    # те же, парами (профиль, устройство) — договору; прежнему слою не видны
    failed_names: list[tuple[str, str]] = field(default_factory=list, repr=False, compare=False)
    # Рычаг реально включился? False — ни одного двойника не существует и ни
    # один не родился: типично «awg1 ещё не поднят». Включаться в этом состоянии
    # значило бы молча фоллбэчить всю выдачу на старые конфиги при включённом
    # рычаге.
    started: bool = True


@dataclass
class MigrationProgress:
    """Готовность переезда. Считается по ЗАМОРОЖЕННОЙ когорте."""
    clients_done: int = 0
    clients_total: int = 0
    devices_done: int = 0
    devices_total: int = 0

    @property
    def complete(self) -> bool:
        # Пустая когорта — это завершённость, а не «ещё не начали»: живых пиров
        # не было вовсе, переезжать некому.
        return self.devices_done >= self.devices_total


@dataclass(frozen=True)
class Greeting:
    """Кому сказать «устройство переехало»: аккаунт Telegram, у кого конфиг на руках,
    и имя устройства."""
    to: int
    device: str


class ServiceErrorMigration(Exception):
    """Отказ механики переезда. Отдельный тип, чтобы не утонуть в общих
    except ServiceError у вызывающих: здесь отказ означает «не начали», и
    молча продолжать нельзя.

    `why` — причина договора модуля (`model.BUSY`, `RESOLVER`, …; пусто — у
    причины кода нет), `data` — её подробности; текст и аргументы — прежние, их
    показывает прежний слой."""

    def __init__(self, *args: object, why: str = "", data: dict[str, str] | None = None) -> None:
        super().__init__(*args)
        self.why = why
        self.data = dict(data or {})


class _Lever:
    """Рычаг переезда — одно действие за раз. Включение, завершение и отмена
    идут из пула потоков обработчиков: двойное нажатие или кнопка со старого
    экрана запускали второе включение параллельно первому, и каждое исходное
    устройство получало по два двойника. Захват неблокирующий: второму —
    отказ словами о том, что идёт, а не ожидание и повтор того же."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.busy = ""                                    # что идёт: «включается», «завершается», «отменяется»

    @contextmanager
    def __call__(self, verb: str) -> Iterator[None]:
        if not self._lock.acquire(blocking=False):
            doing = self.busy or "меняется"
            # что идёт — и в данных отказа: слова договору рисует тот, кто показывает
            raise ServiceErrorMigration(f"процесс переезда уже {doing} — дождись окончания операции",
                                        why=BUSY, data={"doing": doing})
        self.busy = verb
        try:
            yield
        finally:
            self.busy = ""
            self._lock.release()


# один на процесс, а не на сборку модуля: рычаг — один на хост, сколько бы раз
# модуль ни собрался над базой
LEVER: Final = _Lever()


__all__ = ["log", "STATE_KEY", "STATE_RUNNING", "STATE_OFF", "READY_ANNOUNCED", "PROMOTED_KEY", "RESTART_KEY",
           "LIVE_DAYS", "IF_CANDIDATES", "LEVER", "MigrationStart", "MigrationProgress", "Greeting",
           "ServiceErrorMigration"]
