"""api.py — договор модуля migration: переезд профилей на второй интерфейс.

Ведёт переезд администратор: поднять второй интерфейс, включить переезд, следить за готовностью,
завершить или отменить. Первое рукопожатие двойника, «устройство переехало», готовность состава —
такт `migration.watch` (будится коммитом `traffic`, говорит событиями); перезапуск после
завершения — такт `migration.restart`; «интерфейс стал основным» и «ядро ждёт переезда» — шаги
старта. Нижним модулям модуль отвечает исполнением их портов (`migration/serves.py`):
`devices.Relocation` (окно переезда, двойник новому устройству), `peers.Window`
(`restart_pending`), `configs.Generation` (`protocol_id`).

Отказы — `failed{why}` кодами `model.py`; пара мешает — `away | reserve_hosting | reserve_busy` (`data.peer`).
Гостевому экземпляру открыты только чтения состояния (`SERVED`).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, DeviceId, ProfileId, rule
from awgbot.agent.migration.model import (DeviceName, DeviceRow, Finished, FinishPreview, Generation, Held,
                                          MigrationState, Orphan, Overview, Prepared, PreparePreview, ProfileProgress,
                                          Progress, Started, StartPreview)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Port


class Hold(Protocol):
    """Порт: мешает ли пара серверов действию над хостом — «пользователи не на своём сервере» и «ход резерва
    идёт прямо сейчас» (ожидания журнала переезд не проверяет). Исполняет `reserve` над
    `away_guard()`; роли без пары — `migration/serves.py::NoHold`."""

    def held(self) -> Held | None:
        """`None` — можно. Иначе — что мешает."""


class Restarts(Protocol):
    """Порт: плановая пауза пары перед перезапуском службы после завершения (тот же протокол из
    двух методов, что `updates.Restarts`: `updates` выше переезда, звать его нельзя).
    Исполняет `reserve` (`quorum_pause`); роли без пары —
    `migration/serves.py::NoRestarts`."""

    def ahead(self) -> None:
        """Служба сейчас будет перезапущена: поставить плановую паузу."""

    def cancelled(self) -> None:
        """Перезапуск не состоялся: паузу снять."""


class Api(Protocol):
    # ── состояние и обзор ────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def state(self) -> MigrationState:
        """Идёт ли переезд, поднят ли второй интерфейс, почему переезд сейчас не затеять и ждёт
        ли служба перезапуска. Мгновенная."""

    @read
    @rule(ADMINS)
    def progress(self) -> Progress:
        """Готовность по замороженному составу. Мгновенная."""

    @read
    @rule(ADMINS)
    def pending(self) -> list[DeviceName]:
        """Кто ещё не переехал — профиль и устройство. Мгновенная."""

    @read
    @rule(ADMINS)
    def overview(self) -> Overview:
        """Что меняет переезд и профили состава с числом переехавших. Мгновенная."""

    @read
    @rule(ADMINS)
    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        """Устройства одного профиля в переезде. Мгновенная."""

    @read
    @rule(ADMINS)
    def profile_progress(self, profile: ProfileId) -> ProfileProgress:
        """Готовность одного профиля: переехало, живых в составе, всего видимых. Мгновенная."""

    @read
    @rule(ADMINS)
    def start_preview(self) -> StartPreview:
        """Что произойдёт при включении; ничего не меняет. Мгновенная."""

    @read
    @rule(ADMINS)
    def finish_preview(self) -> FinishPreview:
        """Что произойдёт при завершении: называть тех, чьи устройства перестанут работать,
        положено до нажатия. Мгновенная."""

    @read
    @rule(ADMINS)
    def moved_devices(self) -> list[DeviceId]:
        """Переехавшие устройства — номера двойников, на которых уже было рукопожатие, без оглядки на
        состояние переезда (подтверждению отмены нужно их число). Мгновенная."""

    @read
    @rule(ADMINS)
    def orphans(self) -> list[Orphan]:
        """Двойники, пережившие отмену, на которых успели подключиться, — с именами: людям они
        скрыты, решать по каждому — администратору. Пока переезд идёт — пусто. Мгновенная."""

    @read
    @rule(ADMINS)
    def generation(self) -> Generation:
        """Поколение AmneziaWG хоста и поставки; не узнать — отказ службы хоста (чтение
        `health.awg_module`)."""

    @read(time="apply")
    @rule(ADMINS)
    def prepare_preview(self, port: Port | None = None) -> PreparePreview:
        """Что покажет экран подготовки со своим портом (`None` — случайный высокий, его выберет
        служба хоста при подготовке): свободен ли порт, какую подсеть получит второй интерфейс.
        Занятость порта — порты конфигов AWG (`peers.heads`) и слушатели хоста
        (`sshaccess.port_busy`)."""

    # ── действия администратора ──────────────────────────────────────────────
    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def prepare(self, port: Port | None, subnet_prefix: Annotated[str, Max(15)]) -> Prepared:
        """Поднять второй интерфейс под переезд (`peers.iface_define`: интерфейс записан строкой
        `peers`, настроек модуль не пишет). Порт и подсеть не названы (`None`, пусто) — случайный
        высокий порт и первая свободная подсеть. Включить переезд можно сразу, без перезапуска
        службы. Отказы: пары; `blocked` (`data.blocked`; при `generation` — `data.generation`),
        `port`, `no_name`, `subnet`, `script`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def start(self) -> Started:
        """Включить переезд: заморозить состав и родить двойников живым устройствам
        (`devices.twin_add`, `identity.code_retarget`, `resolver.moving_start`). Повторное
        включение досоздаёт недостающих и не задваивает. Отказы: пары; `not_prepared`, `busy`
        (`data.doing`), `resolver`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def cancel(self) -> int:
        """Отменить переезд: связь не роняется — двойники и их пиры остаются (людям они скрыты, выдача
        возвращается к старым записям, невыбранный код передачи — тоже), второй интерфейс остаётся
        поднятым, старый — основным; двойники с рукопожатием — `orphans`, повторное включение берёт
        живых двойников как есть. Ответ — сколько устройств уже переехало (двойники с рукопожатием).
        Отказы: пары; `blocked` (переезд затеян сменой ядра — не отменяется; `data.generation`),
        `busy` (`data.doing`)."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def finish(self) -> Finished:
        """Завершить: пары закрываются (`devices.twin_keep`), не переехавшие устройства
        перестают работать, второй интерфейс становится основным (`peers.iface_promote`), и,
        если он стал основным, назначается перезапуск службы через `RESTART_AFTER_S` (такт
        `migration.restart`: пауза пары портом `Restarts`, затем `unit.restart`). Не закрытое
        этим вызовом (`failed` ответа) доберёт повтор — переезд остаётся идущим. Закрыты все пары —
        переезд выключен; второй интерфейс основным не стал (отказ `peers`, `promoted` пусто) — он
        остаётся поднятым, и следующие включение и завершение повысят его. Событие
        `evt_migration_promoted` — после перезапуска, шагом старта. Отказы: пары; `not_running`,
        `busy` (`data.doing`)."""

    @act
    @rule(ADMINS, via=CHAT)
    def dedup_twins(self) -> int:
        """Убрать лишних двойников одного устройства (след гонки включения). Ответ — сколько
        убрано. Мгновенная."""


_ALL: Final = frozenset({"state", "progress", "pending", "overview", "profile_devices", "profile_progress",
                         "start_preview", "finish_preview", "moved_devices", "orphans", "generation", "prepare_preview",
                         "prepare", "start", "cancel", "finish", "dedup_twins"})
SERVED: Final = {"server": _ALL, "gateway": frozenset(),
                 "guest": frozenset({"state", "progress", "pending", "moved_devices"})}
