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
from awgbot.agent.migration.model import (DeviceRow, Finished, FinishPreview, MigrationState, Moved, Overview,
                                          Pending, Prepared, Progress, Started, StartPreview, WatchFacts)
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
    def pending(self) -> list[Pending]:
        """Кто ещё не переехал — профиль и устройство."""

    @read
    def overview(self) -> Overview:
        """Что меняет переезд и профили состава с числом переехавших."""

    @read
    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        """Устройства одного профиля в переезде."""

    @read
    def profile_progress(self, profile: ProfileId) -> Progress:
        """Готовность одного профиля (счёт профилей в ответе — 0 или 1)."""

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

    # ── действия администратора ───────────────────────────────────────────────
    @act(time="script")
    def prepare(self, port: Port | None, subnet_prefix: Annotated[str, Max(15)]) -> Prepared:
        """Поднять второй интерфейс под переезд и записать его в настройки. Порт
        и подсеть не названы (`None`, пусто) — случайный высокий порт и первая
        свободная подсеть. Отказы: `failed{why: reserve_away | reserve_hosting}`,
        `blocked` (`data.blocked`), `port`, `subnet`, `script` (`data.detail`)."""

    @act(time="script")
    def start(self) -> Started:
        """Включить переезд: заморозить состав и родить двойников живым
        устройствам. Повторное включение досоздаёт недостающих. Второго
        интерфейса нет — `failed{why: not_prepared}`."""

    @act(time="script")
    def cancel(self) -> int:
        """Отменить переезд: двойники снимаются, старый интерфейс остаётся
        основным. Ответ — сколько двойников снято. Переезд, затеянный сменой
        ядра, не отменяется — `failed{why: blocked}`."""

    @act(time="script")
    def finish(self) -> Finished:
        """Завершить: пары закрываются, не переехавшие устройства перестают
        работать, второй интерфейс становится основным (службе нужен
        перезапуск). Переезд не идёт — `failed{why: not_running}`."""

    @act
    def dedup_twins(self) -> int:
        """Убрать лишних двойников одного устройства (след гонки включения).
        Ответ — сколько убрано."""

    # ── соседям и тактам своего процесса ──────────────────────────────────────
    @act
    def watch(self) -> WatchFacts:
        """Такт: кто переехал с прошлого такта и переехал ли состав целиком
        (об этом — один раз за переезд)."""

    @read
    def greeting(self, device: DeviceId) -> Moved | None:
        """Повод сказать «устройство переехало»: `device` — двойник, впервые
        вышедший на связь. `None` — говорить не о чем."""

    @act(time="script")
    def birth_twin(self, device: DeviceId) -> DeviceId:
        """Двойник новому устройству, выданному в окне переезда. Устройства
        нет — `failed{why: no_device}`."""

    @act
    def restart_done(self) -> None:
        """Служба перезапущена после завершения: отметка ожидания снята."""

    @act
    def promoted_pop(self) -> Annotated[str, Max(32)]:
        """Интерфейс, ставший основным при завершении, — один раз (для слова
        человеку после перезапуска); пусто — завершения не было."""
