"""roles.py — сборка ролей агента: сервер AWG, шлюз, гостевой экземпляр, сборка без служб.

Одна функция на роль. Порядок строк в теле — порядок слоёв: модуль получает договоры только
тех, кто создан выше по тексту. Порт нижнего исполняет класс `serves.py` верхнего; привязка —
в конце функции, одной группой строк `put`. Правил здесь нет: ни переходников, ни лямбд с
логикой, ни литералов поставщиков, ни перевода отказов, ни чтения настроек.

Аргументы `build` модуля — только: `base`; `host` (исполнение протокола `Host` своего `_host`
над `HostClient` — одно на все роли); договоры нижних (`<сосед>.api.Api`); `Bind[<свой порт>]`
и `Plug[<свой порт>]`; своя «сеть наружу» (`net`), если модуль ходит в сеть сам (почта, GitHub,
RIPEstat), `SecretFile` владельцу секрета и то, что есть только у процесса, — полями `Site` (очередь событий
целиком, файлы настроек, каталоги, побудка планировщика, признак свежей установки). Ни прежнего
объекта, ни `Any`, ни вписываемых имён.
Исполнение «соседа в роли нет» (`NoPair`, `NoRestarts`, `NoHold`) лежит у владельца порта, а не
в сборке.

Здесь договорная часть файла: порядок модулей ролей (его читают сторожа и ядро), форма собранной
роли, подписи функций и блок переходного пакета 5.0.0 (`upgrade42()` ниже). Тела функций в договорную часть
не входят.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.access import api as access_api, build as access_build, events as access_events
from awgbot.agent.access import model as access_model, serves as access_serves
from awgbot.agent.access.model import Rule
from awgbot.agent.channels.telegram import api as telegram_api, build as telegram_build
from awgbot.agent.channels.telegram import events as telegram_events, model as telegram_model
from awgbot.agent.channels.telegram import serves as telegram_serves
from awgbot.agent.channels.telegram._host import core as telegram_core
from awgbot.agent.channels.telegram._net import Ripe
from awgbot.agent.firewall import api as firewall_api, model as firewall_model
from awgbot.agent.gw.ask import api as ask_api, build as ask_build, events as ask_events, model as ask_model
from awgbot.agent.gw.cfg import api as cfg_api, build as cfg_build, events as cfg_events, model as cfg_model
from awgbot.agent.gw.cfg import serves as cfg_serves
from awgbot.agent.gw.channel import api as channel_api, build as channel_build, model as channel_model
from awgbot.agent.gw.host import api as gwhost_api, build as gwhost_build, model as gwhost_model
from awgbot.agent.gw.host._host import core as gwhost_core
from awgbot.agent.gw.join import api as join_api, build as join_build, events as join_events, model as join_model
from awgbot.agent.gw.join import serves as join_serves
from awgbot.agent.gw.keep import api as keep_api, build as keep_build, events as keep_events, model as keep_model
from awgbot.agent.gw.keep import serves as keep_serves
from awgbot.agent.gw.lan import api as lan_api, build as lan_build, events as lan_events, model as lan_model
from awgbot.agent.gw.lan import serves as lan_serves
from awgbot.agent.gw.lan._host import core as lan_core
from awgbot.agent.gw.mon import api as mon_api, build as mon_build, events as mon_events, model as mon_model
from awgbot.agent.gw.mon import serves as mon_serves
from awgbot.agent.gw.mon._host import core as mon_core
from awgbot.agent.gw.own import api as own_api, build as own_build, events as own_events, model as own_model
from awgbot.agent.gw.own import serves as own_serves
from awgbot.agent.gw.own._host import core as own_core
from awgbot.agent.gw.rekey import api as rekey_api, build as rekey_build, events as rekey_events
from awgbot.agent.gw.rekey import model as rekey_model, serves as rekey_serves
from awgbot.agent.gw.reserve import api as gwrsv_api, build as gwrsv_build, events as gwrsv_events
from awgbot.agent.gw.reserve import model as gwrsv_model, serves as gwrsv_serves
from awgbot.agent.gw.reserve import _host as gwrsv_host
from awgbot.agent.gw.sshaccess import api as gwssh_api, build as gwssh_build, events as gwssh_events
from awgbot.agent.gw.sshaccess import model as gwssh_model, names as gwssh_names
from awgbot.agent.gw.sshaccess._host import core as gwssh_core
from awgbot.agent.gw.svc import api as svc_api, build as svc_build, events as svc_events, model as svc_model
from awgbot.agent.gw.svc import serves as svc_serves
from awgbot.agent.gw.svc._host import core as svc_core
from awgbot.agent.gw.upd import api as upd_api, build as upd_build, events as upd_events, model as upd_model
from awgbot.agent.gw.upd import serves as upd_serves
from awgbot.agent.health import api as health_api, build as health_build, events as health_events
from awgbot.agent.health import model as health_model
from awgbot.agent.health._host import core as health_core
from awgbot.agent.identity import api as identity_api, build as identity_build, events as identity_events
from awgbot.agent.identity import model as identity_model, serves as identity_serves
from awgbot.agent.identity.store import schema as identity_schema
from awgbot.agent.kernel.events.queue import Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built, ModuleDef, Plug, Role, Solo, Writes
from awgbot.agent.notify.eventq import api as eventq_api, build as eventq_build, model as eventq_model
from awgbot.agent.notify.mail import api as mail_api, build as mail_build, model as mail_model
from awgbot.agent.notify.mail import serves as mail_serves
from awgbot.agent.notify.mail._net import Smtp
from awgbot.agent.peers import api as peers_api, model as peers_model
from awgbot.agent.settings import api as settings_api, build as settings_build, events as settings_events
from awgbot.agent.settings import model as settings_model, serves as settings_serves
from awgbot.agent.settings._files import Files as SettingFiles
from awgbot.agent.sshaccess import api as sshaccess_api, model as sshaccess_model
from awgbot.agent.updates import api as updates_api, build as updates_build, events as updates_events
from awgbot.agent.updates import model as updates_model, serves as updates_serves
from awgbot.agent.updates._host import core as updates_core
from awgbot.common import dnsauth

# Порядок слоёв ролей: имена модулей на проводе. `quorum`, `wire`, `kernel` — не модули диспетчера
# (операций провода у них нет) и в перечень не входят. Модули шлюза: общие договоры сервера на шлюзе
# исполняют модули шлюза и отдают сборке по `Built` на договор — `peers` (служба AWG) стоит сразу
# за `gw.host`, `sshaccess` и `firewall` (половина «вход») — за `gw.sshaccess`; `health` в сборке
# шлюза ведёт и ресурсы хоста. Порядок гостевого экземпляра — у договора резерва.
SERVER_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "users", "devices", "peers", "resolver", "configs", "blocks", "traffic", "subscription",
    "people", "slots", "routing", "firewall", "sshaccess", "migration", "updates", "backups", "reserve",
)
GATEWAY_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "updates",
    "gw.host", "peers", "gw.ask", "gw.channel", "gw.sshaccess", "sshaccess", "firewall", "gw.lan", "gw.own",
    "gw.svc", "gw.reserve", "gw.rekey", "gw.join", "gw.cfg", "gw.keep", "gw.upd", "gw.mon",
)
# Гостевой экземпляр: модули области «сервис» в нём — settings, notify.eventq, notify.mail,
# channels.telegram, updates (только чтения), backups (только чтение `state`), migration (чтения);
# полный перечень и порядок даёт договор резерва.
ORDER: Final[Mapping[Role, tuple[str, ...]]] = {"server": SERVER_ORDER, "gateway": GATEWAY_ORDER}

# ── переходный пакет 5.0.0 ───────────────────────────────────────────────────
# Имя части переходного пакета (`awgbot/upgrade42/`): под ним пакет собран в
# роли (`Built.name`, `ModuleDef.name`), им же — владелец его записей реестра (`proto/owners.toml`) и каталога
# событий (`proto/events.toml`). В `ORDER` не входит: постоянный порядок ролей пакета не знает. Следующий выпуск
# снимает пакет, эту константу, `upgrade42()` и блок в `server`/`gateway` целиком (сторож
# `tests/unit/test_arch_upgrade42.py`: имя — только в закрытом перечне мест).
UPGRADE42: Final = "upgrade42"
_U42_PACKAGE: Final = "awgbot.upgrade42"

# ── статические объявления модулей ───────────────────────────────────────────
# Модули, объявленные одинаково во всех ролях, где они есть, — и роль, в которой у имени свой вид: на
# шлюзе общие договоры сервера (`peers`, `sshaccess`, `firewall`) объявлены без таблиц и событий — те у
# исполнителя (`gw.host`, `gw.sshaccess`). Роль, которой здесь нет, `defs` не собирает.
_SHARED: Final[Mapping[str, ModuleDef]] = {d.name: d for d in (
    ModuleDef("access", access_model, access_api, None, access_events),
    ModuleDef("identity", identity_model, identity_api, identity_schema, identity_events),
    ModuleDef("settings", settings_model, settings_api, None, settings_events),
    ModuleDef("notify.eventq", eventq_model, eventq_api),
    ModuleDef("notify.mail", mail_model, mail_api),
    ModuleDef("channels.telegram", telegram_model, telegram_api, None, telegram_events),
    ModuleDef("health", health_model, health_api, None, health_events),
    ModuleDef("updates", updates_model, updates_api, None, updates_events),
)}
_GATEWAY: Final[Mapping[str, ModuleDef]] = {d.name: d for d in (
    ModuleDef("gw.host", gwhost_model, gwhost_api),
    ModuleDef("peers", peers_model, peers_api),
    ModuleDef("gw.ask", ask_model, ask_api, None, ask_events),
    ModuleDef("gw.channel", channel_model, channel_api),
    ModuleDef("gw.sshaccess", gwssh_model, gwssh_api, None, gwssh_events),
    ModuleDef("sshaccess", sshaccess_model, sshaccess_api),
    ModuleDef("firewall", firewall_model, firewall_api),
    ModuleDef("gw.lan", lan_model, lan_api, None, lan_events),
    ModuleDef("gw.own", own_model, own_api, None, own_events),
    ModuleDef("gw.svc", svc_model, svc_api, None, svc_events),
    ModuleDef("gw.reserve", gwrsv_model, gwrsv_api, None, gwrsv_events),
    ModuleDef("gw.rekey", rekey_model, rekey_api, None, rekey_events),
    ModuleDef("gw.join", join_model, join_api, None, join_events),
    ModuleDef("gw.cfg", cfg_model, cfg_api, None, cfg_events),
    ModuleDef("gw.keep", keep_model, keep_api, None, keep_events),
    ModuleDef("gw.upd", upd_model, upd_api, None, upd_events),
    ModuleDef("gw.mon", mon_model, mon_api, None, mon_events),
)}
_DEFS: Final[Mapping[Role, Mapping[str, ModuleDef]]] = {"gateway": {**_SHARED, **_GATEWAY}}


def _apis(found: Sequence[ModuleDef]) -> dict[str, type]:
    return {d.name: d.api.Api for d in found}


def _models(found: Sequence[ModuleDef]) -> tuple[ModuleType, ...]:
    return tuple(d.model for d in found)


def _served(found: Sequence[ModuleDef], role: Role) -> dict[str, frozenset[str]]:
    return {d.name: frozenset(d.api.SERVED[role]) for d in found}


def _not_fresh() -> bool:
    return False


@dataclass(frozen=True)
class Site:
    """Что есть только у процесса и нужно сборке роли сверх `Base` — составляет вход процесса агента.

    `queue` — очередь событий ядра целиком: её читают `notify.eventq` и вопросы шлюза (модулям — только выпуск
    своих событий через `Base.events`); `files` — принятые значения настроек (тот же объект, что `base.conf`, с
    объявлениями роли) — только модулю `settings`; `setting_changed` — планировщику: настройки сменились
    (пересчёт расписаний и побудка тактов владельцев); `data_dir` — каталог данных агента (метки установщика);
    `conf_dir` — корень файлов настроек (наблюдатель правок руками); `ui_dir` — где ждёт часть интерфейса бота;
    каталог не назван — того, что на нём стоит, нет (инструменты, тесты). `fresh` — база создана этим стартом
    после установщика (шаг `gw.join.first_start`; метку установщика снимает вход процесса после шагов старта)."""

    queue: Queue
    files: SettingFiles
    setting_changed: Callable[[tuple[str, ...]], None]
    data_dir: Path | None = None
    conf_dir: Path | None = None
    ui_dir: Path | None = None
    fresh: Callable[[], bool] = _not_fresh


@dataclass(frozen=True)
class Assembled:
    """Собранная роль. `modules` — в порядке слоёв; `rules` — «модуль.операция» → правило
    (`access.model.table` по пометкам `Api` модулей роли); `served` — модуль → операции, которые
    роль исполняет (`api.SERVED[role]`; операция гостевого экземпляра вне перечня — `failed{why:
    guest}` диспетчером до тела; у шлюза — не регистрируется); `writes` — порт ядра к положению
    сервера (пара либо `wiring.Solo`)."""
    role: Role
    base: Base
    modules: tuple[Built[object], ...]
    rules: Mapping[str, Rule]
    served: Mapping[str, frozenset[str]]
    writes: Bind[Writes]

    def of(self, name: str) -> Built[object]:
        """Собранный модуль по имени на проводе; нет — `AssemblyError`."""
        for built in self.modules:
            if built.name == name:
                return built
        raise AssemblyError(f"в роли {self.role} нет модуля {name}")


def defs(role: Role) -> tuple[ModuleDef, ...]:
    """Статические объявления модулей роли в порядке `ORDER[role]` (гостевой экземпляр — по
    договору резерва): из них до создания модулей читаются `SETTINGS`, пометки правил, `SERVED`,
    `TABLES`, `EMITS`. На шлюзе `peers`, `sshaccess`, `firewall` — объявления общих договоров
    сервера (их `Built` отдают `gw.host` и `gw.sshaccess`). Переходный пакет есть в поставке
    (`upgrade42()`) — его объявление (`ModuleDef` с именем `UPGRADE42`, у сервера и у шлюза) идёт
    последним: пакет выше всех модулей роли."""
    known = _DEFS[role]
    found = tuple(known[name] for name in ORDER[role])
    u42 = upgrade42()
    if u42 is None:
        return found
    return found + (ModuleDef(UPGRADE42, u42.model, u42.api, None, u42.events),)


def upgrade42() -> ModuleType | None:
    """Переходный пакет `awgbot.upgrade42`, если он есть в поставке: обычный импорт без механики
    загрузки кода; пакета нет — `None` (выпуск после 5.0.0); ошибка внутри пакета — не «пакета нет»,
    а отказ сборки (`AssemblyError`). Части пакета — одним блоком в конце `server` и `gateway`, до
    строки `owners.put`: на сервере — ход (`Built` части `UPGRADE42`:
    такты, шаги старта, события с владельцем `upgrade42`), исполнение `slots.Rider` семейства `u42`,
    поставщики портов `slots.ForeignHello` и `slots.ForeignUpdate`; на шлюзе — часть канала
    `gw.channel.Part` семейства `u42` и поставщик `gw.channel.ForeignServer`. Формы частей и аргументы их
    сборки (`upgrade42/build.py`) — договор пакета; порты, в которые они ставятся, — договоры
    `slots` и `gw`. Гостевой экземпляр и `offline` пакета не собирают. Вид блока:

        сервер: up = u42.build.server(base, slots=slots.api, updates=updates.api, telegram=telegram.api)
                foreign_hello.put(up.hello); foreign_update.put(up.update)
                riders — `(…) + (up.rider,)`; built — `(…) + (up.built,)`
        шлюз:   gp = u42.build.gateway(base, channel=channel.api)
                parts — `(…) + (gp.part,)` (последней); foreign_server.put(gp.foreign); built — `(…) + (gp.built,)`
    """
    try:
        import awgbot.upgrade42 as package
        from awgbot.upgrade42 import api, build, events, model  # noqa: F401 — части пакета зовутся через package
    except ModuleNotFoundError as e:
        if e.name == _U42_PACKAGE:
            return None
        raise AssemblyError(f"переходный пакет не собрался: {e}") from e
    except Exception as e:                       # noqa: BLE001 — сломанный пакет не равен «пакета нет»
        raise AssemblyError(f"переходный пакет не собрался: {type(e).__name__}: {e}") from e
    return package


def server(base: Base, host: HostClient, site: Site) -> Assembled:
    """Сервер AWG. Первая строка — `access.model.table(apis_of(defs("server")))`; последняя —
    `settings` получает порт `Owners` над проверками и реакциями настроек всех `Built`; `site.files` —
    принятые значения настроек, только модулю `settings` (то же ядро настроек, что `base.conf`). Адаптера
    Telegram может не быть (установка «настроить позже»): сборка от этого не зависит — разница
    только в факте `channels.telegram.adapter().on`."""
    ...


def gateway(base: Base, host: HostClient, site: Site) -> Assembled:
    """Шлюз: те же конструкторы модулей области «сервис», пары нет — `writes.put(Solo())`,
    порты пары — исполнения «пары нет» их владельцев; порт `notify.mail.Egress` — исполнение
    `gw/mon/serves.py::Egress` (живая проба выхода наружу). Адаптер Telegram выключен — шлюз «без
    бота»: разница только в факте `channels.telegram.adapter().on`, отдельной сборки нет.
    Перезапуска агента после сопряжения и нового токена нет."""
    found = defs("gateway")
    rules = access_model.table(_apis(found))
    writes: Bind[Writes] = Bind("kernel.writes")
    actors: Bind[access_api.Actors] = Bind("access.actors")
    access_owners: Bind[access_api.Owners] = Bind("access.owners")
    fence: Bind[access_api.Fence] = Bind("access.fence")
    access = access_build.build(base, rules=rules, actors=actors, owners=access_owners, fence=fence)
    invites: Bind[identity_api.Completes] = Bind("identity.completes.profile")
    handovers: Bind[identity_api.Completes] = Bind("identity.completes.holder")
    profiled: Bind[identity_api.Profiled] = Bind("identity.profiled")
    peer_named: Bind[identity_api.PeerNamed] = Bind("identity.peer_named")
    identity = identity_build.build(base, access=access.api, completes={"profile": invites, "holder": handovers},
                                    profiled=profiled, peer_named=peer_named)
    owners: Bind[settings_api.Owners] = Bind("settings.owners")
    settings = settings_build.build(base, declared=settings_model.collect(_models(found)), owners=owners,
                                    table=site.files, root=site.conf_dir, changed=site.setting_changed)
    mailer: Bind[eventq_api.Mailer] = Bind("notify.eventq.mailer")
    presence: Bind[eventq_api.Presence] = Bind("notify.eventq.presence")
    dialog: Bind[eventq_api.Dialog] = Bind("notify.eventq.dialog")
    eventq = eventq_build.build(base, queue=site.queue, mailer=mailer, presence=presence, dialog=dialog,
                                identity=identity.api)
    egress: Bind[mail_api.Egress] = Bind("notify.mail.egress")
    mail = mail_build.build(base, net=Smtp(), egress=egress, words=None)
    tg: Plug[telegram_api.TgExec] = Plug(telegram_serves.NoExec())
    ui: Plug[telegram_api.Ui] = Plug(telegram_serves.NoUi())
    tg_pair: Bind[telegram_api.Pair] = Bind("channels.telegram.pair")
    telegram = telegram_build.build(base, host=telegram_core.Core(host), tg=tg, ui=ui, pair=tg_pair, net=Ripe(),
                                    ui_dir=site.ui_dir)
    health = health_build.build(base, host=health_core.Core(host))
    upd_hold: Bind[updates_api.Hold] = Bind("updates.hold")
    restarts: Bind[updates_api.Restarts] = Bind("updates.restarts")
    updates = updates_build.build(base, host=updates_core.Core(host, site.data_dir), hold=upd_hold, restarts=restarts,
                                  telegram=telegram.api)
    gw_host, peers = gwhost_build.build(base, host=gwhost_core.Core(host), net=dnsauth.Names())
    askers: Bind[tuple[ask_api.Asker, ...]] = Bind("gw.ask.askers")
    ask = ask_build.build(base, askers=askers, queue=site.queue)
    parts: Bind[tuple[channel_api.Part, ...]] = Bind("gw.channel.parts")
    foreign: Bind[channel_api.ForeignServer] = Bind("gw.channel.foreign")
    channel = channel_build.build(base, host=gw_host.api, updates=updates.api, parts=parts, foreign=foreign)
    gw_ssh, sshaccess, firewall = gwssh_build.build(base, host=gwssh_core.Core(host), gwhost=gw_host.api,
                                                    names=gwssh_names.Dns())
    lan = lan_build.build(base, host=lan_core.Core(host), gwhost=gw_host.api, channel=channel.api)
    own = own_build.build(base, host=own_core.Core(host), gwhost=gw_host.api, channel=channel.api)
    svc = svc_build.build(base, host=svc_core.Core(host), gwhost=gw_host.api, channel=channel.api)
    gw_rsv = gwrsv_build.build(base, host=gwrsv_host.Core(host), gwhost=gw_host.api, channel=channel.api,
                               telegram=telegram.api)
    rekey_join: Bind[rekey_api.JoinSide] = Bind("gw.rekey.join")
    rekey = rekey_build.build(base, host=gw_host.api, ask=ask.api, channel=channel.api, join=rekey_join)
    join = join_build.build(base, host=gw_host.api, rekey=rekey.api, channel=channel.api, identity=identity.api,
                            fresh=site.fresh)
    cfg = cfg_build.build(base, host=gw_host.api, reserve=gw_rsv.api, join=join.api, ask=ask.api,
                          channel=channel.api, identity=identity.api, mail=mail.api, telegram=telegram.api)
    keep = keep_build.build(base, host=gw_host.api, kept=settings.api, ssh=gw_ssh.api, mail=mail.api, cfg=cfg.api,
                            join=join.api, ask=ask.api, channel=channel.api)
    upd = upd_build.build(base, updates=updates.api, rekey=rekey.api, channel=channel.api)
    mon = mon_build.build(base, host=mon_core.Core(host), gwhost=gw_host.api, channel=channel.api,
                          sshaccess=gw_ssh.api, lan=lan.api, own=own.api, svc=svc.api, reserve=gw_rsv.api, cfg=cfg.api,
                          keep=keep.api, health=health.api, updates=updates.api, eventq=eventq.api,
                          telegram=telegram.api, identity=identity.api)

    # ── привязка портов нижних: исполнения — классы serves.py верхних; пары нет — исполнения владельцев ──
    writes.put(Solo())
    actors.put(identity_serves.Actors(identity.api))
    access_owners.put(access_serves.NoOwners())
    fence.put(access_serves.NoFence())
    invites.put(identity_serves.NoCompletes())
    handovers.put(identity_serves.NoCompletes())
    profiled.put(identity_serves.NoProfiles())
    peer_named.put(identity_serves.NoPeer())
    mailer.put(mail_serves.Mailer(mail.api, egress, None))
    presence.put(mon_serves.Presence(mon.api))
    dialog.put(telegram_serves.Dialog(telegram.api))
    egress.put(mon_serves.Egress(mon.api))
    tg_pair.put(telegram_serves.NoPair())
    upd_hold.put(updates_serves.NoHold())
    restarts.put(updates_serves.NoRestarts())
    askers.put((rekey_serves.Asker(rekey.api), cfg_serves.Asker(cfg.api), keep_serves.Asker(keep.api)))
    parts.put((lan_serves.Part(lan.api), own_serves.Part(own.api), svc_serves.Part(svc.api),
               gwrsv_serves.Part(gw_rsv.api), rekey_serves.Part(rekey.api), join_serves.Part(join.api),
               cfg_serves.Part(cfg.api), keep_serves.Part(keep.api), upd_serves.Part(upd.api)))
    rekey_join.put(join_serves.JoinSide(join.api))
    built: tuple[Built[object], ...] = (
        access, identity, settings, eventq, mail, telegram, health, updates,
        gw_host, peers, ask, channel, gw_ssh, sshaccess, firewall, lan, own, svc, gw_rsv, rekey, join, cfg, keep, upd,
        mon)
    owners.put(settings_serves.Owners.of(built))
    return Assembled("gateway", base, built, rules, _served(found, "gateway"), writes)


def guest(base: Base, host: HostClient, site: Site) -> Assembled:
    """Гостевой экземпляр: `host` — `HostClient.local(core.guest.build(runner, …))`; стороны
    хоста модулей — те же, что у сервера; `config.GUEST` модули не читают."""
    ...


def offline(base: Base, site: Site) -> Assembled:
    """Для `tools/`: база остановленной службы, без клиента службы хоста, без тактов и
    слушателей; модули — `access`, `identity`, `settings`, `backups` (слияние копий) и те, кого
    зовёт слияние (`blocks`, `traffic`, `subscription`). Второго агента инструмент не собирает:
    всё, что меняет хост, `tools/agentcli` зовёт у агента по сокету."""
    ...


__all__ = ["Assembled", "GATEWAY_ORDER", "ORDER", "SERVER_ORDER", "Site", "UPGRADE42", "defs", "gateway", "guest",
           "offline", "server", "upgrade42"]
