"""_ports.py — что своей установке нужно от соседей, которые ещё в прежнем слое.

Выпуски GitHub и установка прежними именами (`GitHub`: клиент выпусков процесса
и установка через службу хоста — `next_release`, `download_asset`, `apply`,
`release_body`; подмены на них видны в момент вызова); служба хоста (`Core`); метки установки в каталоге данных
(`Marks`); поколение AmneziaWG (`Generation`); настройки (`Settings`);
установка и роль (`Conf`); резерв (`Reserve`); шаги, которые прежний слой даёт
подменить на своём экземпляре, и соседи по набору (`Hooks`); такт набора на
старте (`FleetStart`, разбор отката набора — его часть).

Каждая операция — ровно то, что зовёт тело. Отказы GitHub и установки —
`UpdateError` прежнего пакета как есть, отказ резерва — `ServiceError` как есть.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Protocol

from awgbot.agent.updates.github.release import Release
from awgbot.agent.updates.model import FleetOut
from awgbot.agent.updates.self._common import Live
from awgbot.core.unit import api as unit_api
from awgbot.core.update import api as update_api
from awgbot.core.update.model import PrevData


class SettingsWriteFailed(Exception):
    """Настройка не записана; текст — слова отказа настроек."""


class Db(Protocol):
    """Состояние «ключ → строка», которое метки установки читают и пишут (digest)."""

    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> object: ...


class GitHub(Protocol):
    """Клиент выпусков процесса и прежние имена установки: имя берётся в момент вызова."""

    def next_release(self, **kw: Any) -> Release | None: ...

    def download_asset(self, release: Any) -> bytes: ...

    def release_body(self, tag: str) -> str: ...

    def skipped(self, installed: tuple[int, ...], releases: list[Release]) -> list[Release]: ...

    def apply(self, blob: bytes, *, hold: object, sha256: str, sig: bytes | str | None) -> None:
        """Отдать поставку службе хоста (отказ — `UpdateError` словами)."""

    def restart_service(self) -> None: ...

    def prev_sweep(self) -> PrevData: ...


class Core(Protocol):
    """Служба хоста: установка и юниты. `guest` — это гостевой экземпляр (к
    службе хоста он не ходит)."""

    def guest(self) -> bool: ...

    def update(self) -> update_api.Api: ...

    def unit(self) -> unit_api.Api: ...


class Marks(Protocol):
    """Метки установки в каталоге данных; digest пишется в состояние, которое отдаёт
    модуль (`db`)."""

    def adopt_installed_digest(self, db: Db) -> bool: ...

    def adopt_release_digest(self, db: Db, version: str, sha256: str | None) -> bool: ...

    def mark_alive(self, reason: str) -> bool: ...

    def first_failed_take(self) -> str | None:
        """Метка отказа первой половины установщика до остановки службы — прочитать и
        убрать: версия, на которую шёл установщик (пусто — не узнана); метки нет — None."""


class Generation(Protocol):
    """Поколение AmneziaWG у хоста."""

    def target_generation(self) -> int: ...

    def blocks_update(self, release_generation: int, migration_running: bool) -> bool: ...


class Settings(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...

    def set_value(self, key: str, value: Any) -> None:
        """Записать; отказ — `SettingsWriteFailed` словами отказа."""


class Conf(Protocol):
    def installed(self) -> str:
        """Установленная версия."""

    def guest(self) -> bool: ...


class Reserve(Protocol):
    """Пара серверов: отказы действий над хостом и пауза кворума. Роль без пары
    (шлюз) — ничего не делает."""

    def refuse_if_away(self) -> None:
        """Мои пользователи у второго сервера или его у меня — `ServiceError`."""

    def refuse_if_waiting(self) -> None:
        """Жду правки гостевого экземпляра или мой хвост не перенесён — `ServiceError`."""

    def pause_sync(self) -> None: ...

    def away(self) -> bool: ...

    def tail_blocks(self) -> bool: ...

    def peer(self) -> str: ...


class Hooks(Protocol):
    """Шаги и соседи прежнего слоя по имени в момент вызова: тесты подменяют их на
    экземпляре, а набор (сервер AWG) и переезд профилей — соседи в прежнем слое.
    Соседа у роли нет — ответ «нет» (`fleet_*` — пусто, `fleet_pick` — не зовётся)."""

    def update_next(self) -> Release | None: ...

    def update_scan(self) -> Any: ...

    def updates_muted(self) -> bool: ...

    def generation_ceiling(self) -> int | None: ...

    def migration_running(self) -> bool:
        """Идёт ли переезд; роль без переезда — исключение (тело его гасит)."""

    def scan_failed(self) -> bool:
        """Признак сбоя сети последней проверки на экземпляре."""

    def scan_failed_set(self, failed: bool) -> None: ...

    def gated(self) -> bool:
        """Роль ведёт набор: выбор полным путём со списком, кэшем и замком."""

    def fleet_pick(self, installed: tuple[int, ...], releases: list[Release], ceiling: int | None) -> Any: ...

    def fleet_gateway_versions(self) -> Iterable[tuple[int, ...]]: ...

    def fleet_release(self) -> str: ...

    def fleet_run(self) -> dict[str, Any]: ...

    def fleet_target(self) -> Any: ...

    def applied_note(self, pending: str, ok: bool) -> object:
        """Итог роли после перезапуска; своего у роли нет — `DEFAULT_NOTE`."""


class FleetStart(Protocol):
    """Такт набора на старте: разбор отката сервера сторожем."""

    def on_start(self) -> FleetOut: ...


@dataclass(frozen=True)
class Ports:
    github: GitHub
    core: Core
    marks: Marks
    generation: Generation
    settings: Settings
    conf: Conf
    reserve: Reserve
    hooks: Hooks
    live: Live
    fleet: FleetStart | None = None


__all__ = ["Conf", "Core", "Db", "FleetStart", "Generation", "GitHub", "Hooks", "Marks", "Ports", "Reserve",
           "Settings", "SettingsWriteFailed"]
