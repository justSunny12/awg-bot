"""roles — сборка ролей агента: сервер AWG и шлюз.

Одна функция на роль, по файлу на функцию (`server.py`, `gateway.py`). Порядок строк в теле — порядок
слоёв: модуль получает договоры только тех, кто создан выше по тексту. Порт нижнего исполняет класс
`serves.py` верхнего; привязка — в конце функции, одной группой строк `put`. Правил здесь нет: ни
переходников, ни лямбд с логикой, ни литералов поставщиков, ни перевода отказов, ни чтения настроек.

Аргументы `build` модуля — только: `base`; `host` (исполнение протокола `Host` своего `_host`
над `HostClient` — одно на все роли); договоры нижних (`<сосед>.api.Api`); `Bind[<свой порт>]`
и `Plug[<свой порт>]`; своя «сеть наружу» (`net`), если модуль ходит в сеть сам (почта, GitHub),
`SecretFile` владельцу секрета и то, что есть только у процесса, — полями `Site` (очередь событий
целиком, файлы настроек, каталоги, побудка планировщика, признак свежей установки). Ни прежнего
объекта, ни `Any`, ни вписываемых имён.
Исполнение «соседа в роли нет» (`NoUi`, `NoOwners`) лежит у владельца порта, а не
в сборке.

Здесь договорная часть пакета: порядок модулей ролей (его читают сторожа и ядро), статические
объявления модулей, форма собранной роли. Сборки модулей здесь не импортируются: договорную часть
берут провод и ядро, и ей незачем тянуть исполнение всех модулей.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.access import api as access_api, events as access_events, model as access_model
from awgbot.agent.access.model import Rule
from awgbot.agent.backups import api as backups_api, events as backups_events, model as backups_model
from awgbot.agent.blocks import api as blocks_api, events as blocks_events, model as blocks_model
from awgbot.agent.blocks.store import schema as blocks_schema
from awgbot.agent.channels.telegram import api as telegram_api, model as telegram_model
from awgbot.agent.configs import api as configs_api, model as configs_model
from awgbot.agent.devices import api as devices_api, events as devices_events, model as devices_model
from awgbot.agent.devices.store import schema as devices_schema
from awgbot.agent.firewall import api as firewall_api, events as firewall_events, model as firewall_model
from awgbot.agent.gw.ask import api as ask_api, events as ask_events, model as ask_model
from awgbot.agent.gw.cfg import api as cfg_api, events as cfg_events, model as cfg_model
from awgbot.agent.gw.channel import api as channel_api, events as channel_events, model as channel_model
from awgbot.agent.gw.host import api as gwhost_api, model as gwhost_model
from awgbot.agent.gw.join import api as join_api, events as join_events, model as join_model
from awgbot.agent.gw.keep import api as keep_api, events as keep_events, model as keep_model
from awgbot.agent.gw.lan import api as lan_api, events as lan_events, model as lan_model
from awgbot.agent.gw.mon import api as mon_api, events as mon_events, model as mon_model
from awgbot.agent.gw.own import api as own_api, events as own_events, model as own_model
from awgbot.agent.gw.rekey import api as rekey_api, events as rekey_events, model as rekey_model
from awgbot.agent.gw.sshaccess import api as gwssh_api, events as gwssh_events, model as gwssh_model
from awgbot.agent.gw.svc import api as svc_api, events as svc_events, model as svc_model
from awgbot.agent.gw.upd import api as upd_api, events as upd_events, model as upd_model
from awgbot.agent.health import api as health_api, events as health_events, model as health_model
from awgbot.agent.identity import api as identity_api, events as identity_events, model as identity_model
from awgbot.agent.identity.store import schema as identity_schema
from awgbot.agent.kernel.events.queue import Queue
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built, ModuleDef, Plug, Role, Writes
from awgbot.proto.dispatch import Dispatcher
from awgbot.agent.migration import api as migration_api, events as migration_events, model as migration_model
from awgbot.agent.migration import store as migration_store
from awgbot.agent.notify.eventq import api as eventq_api, model as eventq_model
from awgbot.agent.notify.mail import api as mail_api, model as mail_model
from awgbot.agent.peers import api as peers_api, events as peers_events, model as peers_model
from awgbot.agent.peers.store import schema as peers_schema
from awgbot.agent.people import api as people_api, events as people_events, model as people_model
from awgbot.agent.resolver import api as resolver_api, events as resolver_events, model as resolver_model
from awgbot.agent.routing import api as routing_api, events as routing_events, model as routing_model
from awgbot.agent.routing.store import schema as routing_schema
from awgbot.agent.settings import api as settings_api, events as settings_events, model as settings_model
from awgbot.agent.settings._files import Files as SettingFiles
from awgbot.agent.slots import api as slots_api, events as slots_events, model as slots_model
from awgbot.agent.slots.store import schema as slots_schema
from awgbot.agent.sshaccess import api as sshaccess_api, events as sshaccess_events, model as sshaccess_model
from awgbot.agent.subscription import api as subscription_api, events as subscription_events
from awgbot.agent.subscription import model as subscription_model
from awgbot.agent.subscription.store import schema as subscription_schema
from awgbot.agent.traffic import api as traffic_api, events as traffic_events, model as traffic_model
from awgbot.agent.traffic.store import schema as traffic_schema
from awgbot.agent.updates import api as updates_api, events as updates_events, model as updates_model
from awgbot.agent.users import api as users_api, events as users_events, model as users_model
from awgbot.agent.users.store import schema as users_schema

# Порядок слоёв ролей: имена модулей на проводе. `wire`, `kernel` — не модули диспетчера
# (операций провода у них нет) и в перечень не входят. Модули шлюза: общие договоры сервера на шлюзе
# исполняют модули шлюза и отдают сборке по `Built` на договор — `peers` (служба AWG) стоит сразу
# за `gw.host`, `sshaccess` и `firewall` (половина «вход») — за `gw.sshaccess`; `health` в сборке
# шлюза ведёт и ресурсы хоста.
SERVER_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "users", "devices", "peers", "resolver", "configs", "blocks", "traffic", "subscription",
    "people", "slots", "routing", "firewall", "sshaccess", "migration", "updates", "backups",
)
GATEWAY_ORDER: Final = (
    "access", "identity", "settings", "notify.eventq", "notify.mail", "channels.telegram",
    "health", "updates",
    "gw.host", "peers", "gw.ask", "gw.channel", "gw.sshaccess", "sshaccess", "firewall", "gw.lan", "gw.own",
    "gw.svc", "gw.rekey", "gw.join", "gw.cfg", "gw.keep", "gw.upd", "gw.mon",
)
ORDER: Final[Mapping[Role, tuple[str, ...]]] = {"server": SERVER_ORDER, "gateway": GATEWAY_ORDER}

# ── статические объявления модулей ───────────────────────────────────────────
# `_SHARED` — модули, объявленные одинаково в обеих ролях; у прочих имён вид свой на каждую роль.
# На шлюзе общие договоры сервера (`peers`, `sshaccess`, `firewall`) объявлены без таблиц и событий —
# те у исполнителя (`gw.host`, `gw.sshaccess`); на сервере у тех же имён полная форма модуля.
_SHARED: Final[Mapping[str, ModuleDef]] = {d.name: d for d in (
    ModuleDef("access", access_model, access_api, None, access_events),
    ModuleDef("identity", identity_model, identity_api, identity_schema, identity_events),
    ModuleDef("settings", settings_model, settings_api, None, settings_events),
    ModuleDef("notify.eventq", eventq_model, eventq_api),
    ModuleDef("notify.mail", mail_model, mail_api),
    ModuleDef("channels.telegram", telegram_model, telegram_api),
    ModuleDef("health", health_model, health_api, None, health_events),
    ModuleDef("updates", updates_model, updates_api, None, updates_events),
)}
_SERVER: Final[Mapping[str, ModuleDef]] = {d.name: d for d in (
    ModuleDef("users", users_model, users_api, users_schema, users_events),
    ModuleDef("devices", devices_model, devices_api, devices_schema, devices_events),
    ModuleDef("peers", peers_model, peers_api, peers_schema, peers_events),
    ModuleDef("resolver", resolver_model, resolver_api, None, resolver_events),
    ModuleDef("configs", configs_model, configs_api),
    ModuleDef("blocks", blocks_model, blocks_api, blocks_schema, blocks_events),
    ModuleDef("traffic", traffic_model, traffic_api, traffic_schema, traffic_events),
    ModuleDef("subscription", subscription_model, subscription_api, subscription_schema, subscription_events),
    ModuleDef("people", people_model, people_api, None, people_events),
    ModuleDef("slots", slots_model, slots_api, slots_schema, slots_events),
    ModuleDef("routing", routing_model, routing_api, routing_schema, routing_events),
    ModuleDef("firewall", firewall_model, firewall_api, None, firewall_events),
    ModuleDef("sshaccess", sshaccess_model, sshaccess_api, None, sshaccess_events),
    ModuleDef("migration", migration_model, migration_api, migration_store, migration_events),
    ModuleDef("backups", backups_model, backups_api, None, backups_events),
)}
_GATEWAY: Final[Mapping[str, ModuleDef]] = {d.name: d for d in (
    ModuleDef("gw.host", gwhost_model, gwhost_api),
    ModuleDef("peers", peers_model, peers_api),
    ModuleDef("gw.ask", ask_model, ask_api, None, ask_events),
    ModuleDef("gw.channel", channel_model, channel_api, None, channel_events),
    ModuleDef("gw.sshaccess", gwssh_model, gwssh_api, None, gwssh_events),
    ModuleDef("sshaccess", sshaccess_model, sshaccess_api),
    ModuleDef("firewall", firewall_model, firewall_api),
    ModuleDef("gw.lan", lan_model, lan_api, None, lan_events),
    ModuleDef("gw.own", own_model, own_api, None, own_events),
    ModuleDef("gw.svc", svc_model, svc_api, None, svc_events),

    ModuleDef("gw.rekey", rekey_model, rekey_api, None, rekey_events),
    ModuleDef("gw.join", join_model, join_api, None, join_events),
    ModuleDef("gw.cfg", cfg_model, cfg_api, None, cfg_events),
    ModuleDef("gw.keep", keep_model, keep_api, None, keep_events),
    ModuleDef("gw.upd", upd_model, upd_api, None, upd_events),
    ModuleDef("gw.mon", mon_model, mon_api, None, mon_events),
)}
_DEFS: Final[Mapping[Role, Mapping[str, ModuleDef]]] = {
    "gateway": {**_SHARED, **_GATEWAY}, "server": {**_SHARED, **_SERVER}}


def _apis(found: Sequence[ModuleDef]) -> dict[str, type]:
    return {d.name: d.api.Api for d in found}


def _models(found: Sequence[ModuleDef]) -> tuple[ModuleType, ...]:
    return tuple(d.model for d in found)


def _served(found: Sequence[ModuleDef], role: Role) -> dict[str, frozenset[str]]:
    return {d.name: frozenset(d.api.SERVED[role]) for d in found}


def _based(base: Base, queue: Queue) -> Callable[[str], Base]:
    """Основание модуля по имени на проводе: то же `base`, выпуск событий — вид очереди с этим владельцем
    (`Queue.emitter_of`): чужую запись каталога очередь сверяет на месте выпуска. Сборка, отдающая несколько
    `Built` (`gw.host`, `gw.sshaccess`), получает основание по первому — события выпускает только он."""
    def of(name: str) -> Base:
        return replace(base, events=queue.emitter_of(name))
    return of


def _not_fresh() -> bool:
    return False


@dataclass(frozen=True)
class Site:
    """Что есть только у процесса и нужно сборке роли сверх `Base` — составляет вход процесса агента.

    `queue` — очередь событий ядра целиком: её читают `notify.eventq` и вопросы шлюза (модулям — только выпуск
    своих событий через `Base.events`); `files` — принятые значения настроек (тот же объект, что `base.conf`, с
    объявлениями роли) — только модулю `settings`; `setting_changed` — планировщику: настройки сменились
    (пересчёт расписаний и побудка тактов владельцев); `data_dir` — каталог данных агента; `conf_dir` — каталог
    частей (файлы настроек, файл секретов агента). Что стоит на каталогах, решает функция роли (её докстрока):
    сервер без любого из двух не собирается (`AssemblyError`); у шлюза каталог данных — метки установщика,
    каталог частей — наблюдатель правок руками, не назван — того, что на нём стоит, нет. `fresh` — база создана
    этим стартом после установщика (шаг `gw.join.first_start`; метку установщика снимает вход процесса после
    шагов старта). `read_only` — сборка каталог частей только читает (вход восстановления из копии): файл
    секретов агента — без записи."""

    queue: Queue
    files: SettingFiles
    setting_changed: Callable[[tuple[str, ...]], None]
    data_dir: Path | None = None
    conf_dir: Path | None = None
    fresh: Callable[[], bool] = _not_fresh
    read_only: bool = False


@dataclass(frozen=True)
class Assembled:
    """Собранная роль. `modules` — в порядке слоёв; `rules` — «модуль.операция» → правило
    (`access.model.table` по пометкам `Api` модулей роли); `served` — модуль → операции, которые
    роль исполняет (`api.SERVED[role]`; операция вне перечня не регистрируется); `writes` — порт ядра к положению
    сервера (пара либо `wiring.Solo`); `ui` — место порта интерфейса модуля канала, который исполняет бот:
    провод агента ставит исполнение, когда бот подключился, и снимает его с соединением, без бота модуль канала
    видит исполнение «бота нет» владельца порта; `guard` — проверки прав и цель журнала действий для диспетчера
    провода (`access_build.guard` над модулем `access` этой же сборки): провод не сборка и исполнения `access`
    сам не берёт. `calls` — место диспетчера провода для вызовов сервера по каналу (у шлюза — `gw.calls`): провод
    ставит туда собранный им диспетчер; у сервера места нет (`None`)."""
    role: Role
    base: Base
    modules: tuple[Built[object], ...]
    rules: Mapping[str, Rule]
    served: Mapping[str, frozenset[str]]
    writes: Bind[Writes]
    ui: Plug[telegram_api.Ui]
    guard: access_api.Guard
    calls: Plug[Dispatcher | None] | None = None

    def of(self, name: str) -> Built[object]:
        """Собранный модуль по имени на проводе; нет — `AssemblyError`."""
        for built in self.modules:
            if built.name == name:
                return built
        raise AssemblyError(f"в роли {self.role} нет модуля {name}")


def defs(role: Role) -> tuple[ModuleDef, ...]:
    """Статические объявления модулей роли в порядке `ORDER[role]`: из них до создания модулей читаются
    `SETTINGS`, пометки правил, `SERVED`, `TABLES`, `EMITS`. На сервере у каждого имени — полная форма его
    модуля; на шлюзе `peers`, `sshaccess`, `firewall` — объявления общих договоров сервера (их `Built`
    отдают `gw.host` и `gw.sshaccess`)."""
    known = _DEFS[role]
    return tuple(known[name] for name in ORDER[role])


__all__ = ["Assembled", "GATEWAY_ORDER", "ORDER", "SERVER_ORDER", "Site", "defs"]
