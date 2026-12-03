"""api.py — договор модуля migration: переезд профилей на второй интерфейс.

Ведёт переезд администратор: поднять второй интерфейс, включить переезд, следить за готовностью,
завершить или отменить. Первое рукопожатие двойника, «устройство переехало», готовность состава —
такт `migration.watch` (будится коммитом `traffic`, говорит событиями); перезапуск после
завершения — такт `migration.restart`; «интерфейс стал основным» — шаг старта; второй интерфейс
при ждущем поколении ядра поднимает такт `migration.prepare` (тем же телом, что `prepare`) и
говорит исход — «ядро ждёт переезда» (`ready` или `interface_pending` с причиной); `ready` при уже
поднятом окне повторяет шаг старта. Нижним модулям модуль отвечает исполнением их портов (`migration/serves.py`):
`devices.Relocation` (окно переезда, двойник новому устройству; окно узнаётся по именам интерфейсов, без службы
хоста: его читают каждое чтение устройств и каждая проверка прав человека с профилем), `peers.Window`
(`restart_pending`), `configs.Generation` (`protocol_id`).

Отказы — `failed{why}` кодами `model.py`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, DeviceId, ProfileId, rule
from awgbot.agent.migration.model import (DeviceName, DeviceRow, Finished, FinishPreview, Generation,
                                          MigrationState, Orphan, Overview, Prepared, PreparePreview, ProfileProgress,
                                          Progress, Started, StartPreview)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Port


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
        """Готовность по замороженному составу: люди и шлюзы раздельно. Мгновенная."""

    @read
    @rule(ADMINS)
    def pending(self) -> list[DeviceName]:
        """Кто ещё не переехал — профиль и устройство; устройства шлюзов — с пометкой. Мгновенная."""

    @read
    @rule(ADMINS)
    def overview(self) -> Overview:
        """Что меняет переезд, профили состава с числом переехавших и строки устройств шлюзов.
        Мгновенная."""

    @read
    @rule(ADMINS)
    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        """Личные устройства одного профиля в переезде (без устройств шлюзов). Мгновенная."""

    @read
    @rule(ADMINS)
    def profile_progress(self, profile: ProfileId) -> ProfileProgress:
        """Готовность одного профиля по личным устройствам: переехало, живых в составе, всего
        видимых. Мгновенная."""

    @read
    @rule(ADMINS)
    def start_preview(self) -> StartPreview:
        """Что произойдёт при включении; ничего не меняет. Мгновенная."""

    @read
    @rule(ADMINS)
    def finish_preview(self) -> FinishPreview:
        """Что произойдёт при завершении: называть тех, чьи устройства перестанут работать,
        положено до нажатия (люди; шлюз на прежнем аплинке — `slots.old_uplink`). Мгновенная."""

    @read
    @rule(ADMINS)
    def moved_devices(self) -> list[DeviceId]:
        """Переехавшие устройства людей — номера двойников, на которых уже было рукопожатие, без оглядки
        на состояние переезда (подтверждению отмены нужно их число); двойники шлюзов не в счёт.
        Мгновенная."""

    @read
    @rule(ADMINS)
    def orphans(self) -> list[Orphan]:
        """Двойники, пережившие отмену, на которых успели подключиться, — с именами (шлюзы — с
        пометкой): людям они скрыты, решать по каждому — администратору. Пока переезд идёт — пусто.
        Мгновенная."""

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
        службы. Поставка несёт поколение AmneziaWG новее основного интерфейса — цель переезда
        записывается в файл поколения хоста (`host.awg_gen_put`) до подъёма; иначе цель снимается.
        Цель назначает только подготовка: включение и обновления окно не перенацеливают.
        Первым делом — сверка подъёма, начатого раньше (тот же вызов, такт `migration.prepare`, прежний
        процесс): готовый конфиг с поднятым юнитом доводится до окна с его портом и подсетью (аргументы
        вызова не применяются, цель поколения не трогается), полподъёма гасится. Отказ подъёма имя
        начатого оставляет занятым — исход досверит такт; цель поколения отказ не возвращает.
        Отказы: `blocked` (`data.blocked`; при `generation` — `data.generation`; `preparing` — подъём
        уже идёт), `port`, `no_name`, `subnet`, `script` (отказ подъёма — одной формой, начат ли он
        этим вызовом или досверяется: `data` — исход скрипта либо `op`, `code`, `cause` отказа службы
        хоста); служба хоста не ответила на чтение (интерфейсы, конфиги, задания) или файл поколения
        не прочитан — `unavailable`, интерфейс не заводится, начатое не меняется."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def start(self) -> Started:
        """Включить переезд: заморозить состав и родить двойников живым устройствам
        (`devices.twin_add`, `identity.code_retarget`, `resolver.moving_start`). Повторное
        включение досоздаёт недостающих и не задваивает. Отказы: `not_prepared`, `busy`
        (`data.doing`), `resolver`; `supply` — цель окна новее поколения поставки (`data.generation`,
        `data.supply`; поставка не прочитана — 0); файл поколения не прочитан — `unavailable`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def cancel(self) -> int:
        """Отменить переезд: связь не роняется — двойники и их пиры остаются (людям они скрыты, выдача
        возвращается к старым записям, невыбранный код передачи — тоже), второй интерфейс остаётся
        поднятым, старый — основным; двойники с рукопожатием — `orphans`, повторное включение берёт
        живых двойников как есть. Ответ — сколько устройств людей уже переехало (двойники с
        рукопожатием; как `moved_devices`).
        Отказы: `blocked` (переезд затеян сменой ядра — окно подготовлено под новое поколение, не
        отменяется; `data.generation`),
        `busy` (`data.doing`)."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def finish(self) -> Finished:
        """Завершить: пары закрываются (`devices.twin_keep`), не переехавшие устройства
        перестают работать, второй интерфейс становится основным (`peers.iface_promote`), и,
        если он стал основным, назначается перезапуск службы через `RESTART_AFTER_S` (такт
        `migration.restart`: `unit.restart`). Не закрытое
        этим вызовом (`failed` ответа) доберёт повтор — переезд остаётся идущим. Закрыты все пары —
        переезд выключен; второй интерфейс основным не стал (отказ `peers`, `promoted` пусто) — он
        остаётся поднятым, и следующие включение и завершение повысят его. Событие
        `evt_migration_promoted` — после перезапуска, шагом старта. Отказы: `not_running`,
        `busy` (`data.doing`)."""

    @act
    @rule(ADMINS, via=CHAT)
    def dedup_twins(self) -> int:
        """Убрать лишних двойников одного устройства (след гонки включения). Ответ — сколько
        убрано. Мгновенная."""


_ALL: Final = frozenset({"state", "progress", "pending", "overview", "profile_devices", "profile_progress",
                         "start_preview", "finish_preview", "moved_devices", "orphans", "generation", "prepare_preview",
                         "prepare", "start", "cancel", "finish", "dedup_twins"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}
