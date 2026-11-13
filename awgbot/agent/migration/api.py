"""api.py — договор модуля migration: переезд профилей на второй интерфейс.

Ведёт переезд администратор: поднять второй интерфейс, включить переезд,
следить за готовностью, завершить или отменить. Соседние модули своего процесса
спрашивают двойника при выдаче устройства и повод сказать человеку «устройство
переехало»; такт собирает факты для уведомлений — их слова строит тот, кто
показывает.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.migration.model import (DeviceName, DeviceRow, Finished, FinishPreview, MigrationState, Moved,
                                          Overview, Prepared, ProfileProgress, Progress, Started, StartPreview,
                                          WatchFacts)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Port


class Api(Protocol):
    # ── состояние и обзор ─────────────────────────────────────────────────────
    @read
    def state(self) -> MigrationState:
        """Идёт ли переезд, поднят ли второй интерфейс и почему переезд сейчас
        не затеять."""

    @read
    def progress(self) -> Progress:
        """Готовность по замороженному составу."""

    @read
    def pending(self) -> list[DeviceName]:
        """Кто ещё не переехал — профиль и устройство."""

    @read
    def overview(self) -> Overview:
        """Что меняет переезд и профили состава с числом переехавших."""

    @read
    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        """Устройства одного профиля в переезде."""

    @read
    def profile_progress(self, profile: ProfileId) -> ProfileProgress:
        """Готовность одного профиля: переехало, живых в составе, всего видимых."""

    @read
    def start_preview(self) -> StartPreview:
        """Что произойдёт при включении; ничего не меняет."""

    @read
    def finish_preview(self) -> FinishPreview:
        """Что произойдёт при завершении: называть тех, чьи устройства
        перестанут работать, положено до нажатия."""

    @read
    def moved_devices(self) -> list[DeviceId]:
        """Устройства, чьи двойники уже на связи."""

    @read
    def orphans(self) -> list[DeviceId]:
        """Двойники без исходного устройства — след прерванного переезда."""

    @read
    def orphan_names(self) -> list[DeviceName]:
        """Те же двойники по именам — профиль и устройство; профиля нет — «?»."""

    # ── действия администратора ───────────────────────────────────────────────
    @act(time="script")
    def prepare(self, port: Port | None, subnet_prefix: Annotated[str, Max(15)]) -> Prepared:
        """Поднять второй интерфейс под переезд и записать его в настройки. Порт
        и подсеть не названы (`None`, пусто) — случайный высокий порт и первая
        свободная подсеть. Отказы: `failed{why: guest}` (гостевой экземпляр),
        `reserve_away | reserve_hosting` (`data.peer`), `blocked` (`data.blocked`;
        при `generation` — `data.generation`), `port`,
        `no_name` (свободного имени интерфейса нет), `subnet`, `script`
        (`data.detail`), `settings` (ключи не записались в настройки, интерфейс
        откатан; `data.detail`)."""

    @act(time="script")
    def start(self) -> Started:
        """Включить переезд: заморозить состав и родить двойников живым
        устройствам. Повторное включение досоздаёт недостающих. Отказы:
        `failed{why: guest}` (гостевой экземпляр), `reserve_away |
        reserve_hosting` (`data.peer`), `not_prepared` (второго интерфейса нет),
        `busy` (другой процесс переезда уже идёт; `data.doing` — что идёт),
        `resolver` (резолвер на втором интерфейсе не запустился; `data.detail`)."""

    @act(time="script")
    def cancel(self) -> int:
        """Отменить переезд: двойники снимаются, старый интерфейс остаётся
        основным. Ответ — сколько двойников снято. Отказы: `failed{why: guest}`
        (гостевой экземпляр), `reserve_away | reserve_hosting` (`data.peer`),
        `blocked` (переезд затеян сменой ядра — не отменяется; `data.generation`),
        `busy` (другой процесс переезда уже идёт; `data.doing`)."""

    @act(time="script")
    def finish(self) -> Finished:
        """Завершить: пары закрываются, не переехавшие устройства перестают
        работать, второй интерфейс становится основным (службе нужен
        перезапуск). Не закрытое этим вызовом (`failed` ответа) доберёт повтор.
        Отказы: `failed{why: guest}` (гостевой экземпляр), `reserve_away |
        reserve_hosting` (`data.peer`), `not_running` (переезд не идёт), `busy`
        (другой процесс переезда уже идёт; `data.doing`)."""

    @act
    def dedup_twins(self) -> int:
        """Убрать лишних двойников одного устройства (след гонки включения).
        Ответ — сколько убрано."""

    # ── соседям и тактам своего процесса ──────────────────────────────────────
    @act
    def watch(self) -> WatchFacts:
        """Такт: кто переехал с прошлого такта и переехал ли состав целиком
        (об этом — один раз за переезд). Это и есть такт переезда: отметку
        «готовность доложена» он снимает ту же, что такт прежнего слоя, —
        звать что-то одно, иначе готовность получит только первый."""

    @read
    def greeting(self, device: DeviceId) -> Moved | None:
        """Повод сказать «устройство переехало»: `device` — двойник, впервые
        вышедший на связь. `None` — говорить не о чем."""

    @act(time="script")
    def birth_twin(self, device: DeviceId) -> DeviceId:
        """Двойник новому устройству, выданному в окне переезда; двойник уже
        есть — он же. Гостевому экземпляру не отказывает (двойник — в его зоне и
        базе). Отказы `failed{why}`: `no_device` (устройства нет), `conflict` (база
        не приняла строку двойника), `reserve_away | reserve_hosting` (запись
        решения отложена резервом; `data.peer`), `peer` (служба хоста не добавила пир;
        `data.detail`)."""

    @act
    def restart_done(self) -> None:
        """Служба перезапущена после завершения: отметка ожидания снята."""

    @act
    def promoted_pop(self) -> Annotated[str, Max(32)]:
        """Интерфейс, ставший основным при завершении, — один раз (для слова
        человеку после перезапуска); пусто — завершения не было."""
