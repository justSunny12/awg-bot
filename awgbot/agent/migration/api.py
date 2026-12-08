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

Отказы — кодами `model.py`: `failed{why}` — предметный отказ; `busy{why}` — рычаг или подъём заняты, повтор тем же
ключом исполнится после освобождения. Отказ службы хоста внутри отказа модуля — вложенным `host: {op, code, why,
detail}`, исход исполнителя — `ran: {end, why, detail}`, отказ соседа — `refused: {name, why, detail}`. Устройство в
ответах — номер записи, которую видит человек: двойника, а нет его — прежней записи (`orphans`, `Member.device`,
`dropped` — двойники; `twinless`, `Started.failed` — прежние записи). Имя, профиль, признак слота — у `devices`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, DeviceId, ProfileId, rule
from awgbot.agent.migration.model import (Finished, FinishPlan, Generation, Member, MigrationState, Prepared,
                                          PreparePlan, Progress, Started, StartPlan)
from awgbot.agent.peers.model import SubnetPrefix
from awgbot.proto.ops import act, read
from awgbot.proto.types import Port


class Api(Protocol):
    # ── состояние и состав ───────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def state(self) -> MigrationState:
        """Стадия переезда, имя второго интерфейса и ждёт ли служба перезапуска — только своё знание агента:
        службу хоста не спрашивает ни в одной стадии. Мгновенная."""

    @read
    @rule(ADMINS)
    def generation(self) -> Generation:
        """Поколение AmneziaWG хоста и поставки и цель окна (`aim`); файл поколения читается у службы хоста
        на каждый вызов, не узнать — её отказ."""

    @read
    @rule(ADMINS)
    def progress(self, profile: ProfileId | None = None) -> Progress:
        """Готовность по замороженному составу: люди и шлюзы раздельно, и сколько устройств людей уже переехало.
        С профилем — по его устройствам. Переезд не идёт — нули. Мгновенная."""

    @read
    @rule(ADMINS)
    def members(self, profile: ProfileId | None = None) -> list[Member]:
        """Замороженный состав по порядку прежних записей: переехало ли устройство и когда выходило на связь;
        устройства шлюзов — с пометкой. С профилем — только его записи. Переезд не идёт — пусто. Мгновенная."""

    @read
    @rule(ADMINS)
    def orphans(self) -> list[DeviceId]:
        """Двойники, пережившие отмену, на которых успели подключиться: людям они скрыты, решать по каждому —
        администратору. Пока переезд идёт — пусто. Мгновенная."""

    @read(time="apply")
    @rule(ADMINS)
    def prepare_plan(self, port: Port | None = None, subnet_prefix: SubnetPrefix | None = None) -> PreparePlan:
        """Что возьмёт подготовка с теми же аргументами: имя второго интерфейса, подсеть и свободен ли порт.
        Занятость порта — порты конфигов AWG (`peers.heads`) и слушатели хоста (`sshaccess.port_busy`). `subnet_free` ложно — подготовка откажет `subnet`."""

    @read
    @rule(ADMINS)
    def start_plan(self) -> StartPlan:
        """Что сделает включение, вызванное сейчас; ничего не меняет. Мгновенная."""

    @read
    @rule(ADMINS)
    def finish_plan(self) -> FinishPlan:
        """Что сделает завершение, вызванное сейчас: называть тех, чьи устройства перестанут работать,
        положено до нажатия (люди; шлюз на прежнем аплинке — `slots.old_uplink`). Мгновенная."""

    # ── действия администратора ──────────────────────────────────────────────
    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def prepare(self, port: Port | None = None, subnet_prefix: SubnetPrefix | None = None) -> Prepared:
        """Поднять второй интерфейс под переезд (`peers.iface_define`: интерфейс записан строкой
        `peers`, настроек модуль не пишет). Порт и подсеть не названы — случайный
        высокий порт и первая свободная подсеть. Включить переезд можно сразу, без перезапуска
        службы. Поставка несёт поколение AmneziaWG новее основного интерфейса — цель переезда
        записывается в файл поколения хоста (`host.awg_gen_put`) до подъёма; иначе цель снимается.
        Цель назначает только подготовка: включение и обновления окно не перенацеливают.
        Первым делом — сверка подъёма, начатого раньше (тот же вызов, такт `migration.prepare`, прежний
        процесс): готовый конфиг с поднятым юнитом доводится до окна с его портом и подсетью (аргументы
        вызова не применяются, цель поколения не трогается), полподъёма гасится. Отказ подъёма имя
        начатого оставляет занятым — исход досверит такт; цель поколения отказ не возвращает.
        Отказы: `busy{why: preparing}` — подъём уже идёт; `blocked` (`data.blocked`; при `generation` —
        `data.generation`), `port`, `no_name`, `subnet`, `script` (отказ подъёма — одной формой, начат ли он
        этим вызовом или досверяется: `data.ran` — исход исполнителя либо `data.host` — отказ службы хоста);
        служба хоста не ответила на чтение (интерфейсы, конфиги, задания) или файл поколения не прочитан —
        `unavailable`, интерфейс не заводится, начатое не меняется."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def start(self) -> Started:
        """Включить переезд: заморозить состав и родить двойников живым устройствам
        (`devices.twin_add`, `identity.code_retarget`, `resolver.moving_start`). Повторное
        включение досоздаёт недостающих и не задваивает. Отказы: `busy` (`data.why` — что идёт), `not_prepared`,
        `resolver` (`data.host` либо `data.refused`); `supply` — цель окна новее поколения поставки
        (`data.generation`, `data.supply`; поставка не прочитана — 0); файл поколения не прочитан — `unavailable`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def cancel(self) -> int:
        """Отменить переезд: связь не роняется — двойники и их пиры остаются (людям они скрыты, выдача
        возвращается к старым записям, невыбранный код передачи — тоже), второй интерфейс остаётся
        поднятым, старый — основным; двойники с рукопожатием — `orphans`, повторное включение берёт
        живых двойников как есть. Ответ — сколько устройств людей уже переехало (двойники с
        рукопожатием; как `progress().moved`).
        Отказы: `blocked` (переезд затеян сменой ядра — окно подготовлено под новое поколение, не
        отменяется; `data.generation`), `busy` (`data.why` — что идёт)."""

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
        `busy` (`data.why` — что идёт)."""


_ALL: Final = frozenset({"state", "generation", "progress", "members", "orphans", "prepare_plan", "start_plan",
                         "finish_plan", "prepare", "start", "cancel", "finish"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}
