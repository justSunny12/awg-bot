"""client.py — клиент агента в боте: договоры модулей атрибутами, отложенные вызовы, три входа к агенту.

Атрибут клиента статически — договор модуля агента (`Api` из `awgbot.agent.<модуль>.api`); вызов метода договора к
агенту НЕ ходит, а собирает отложенный вызов (`proto.client.Call`), который проверка типов видит значением ответа.
К агенту ходят только `read`, `do`, `batch` (внутри пачки — `soft`). Второго описания договора нет: правка
договора модуля сразу видна боту (`mypy --strict` на `bot/agent`, `bot/screens`, `bot/store`, `bot/events`;
сторож вызовов — ниже). Сгенерированных зеркал, перечня `BOT_ACTS` и `Any`-клиента (`__getattr__ -> Any`) нет.

Какие модули есть у сборки агента, называет привет (`proto.hello.Welcome.caps`: имена модулей роли на проводе и
слово роли — `server`, `gateway`, `guest`). Обращение к атрибуту модуля, которого нет у сборки, — ошибка кода
бота (`AttributeError`): экран, которому модуль нужен, в реестр роли не попадает (`screens/kit.py::Screen.needs`).
Какие операции модуля открыты роли, говорит сам договор (`SERVED[<роль>]` его `api.py`) — `Agent.serves`;
операция вне `SERVED` гостевого экземпляра всё равно отвечает `failed{why: guest}` до тела (слова — `GUEST`).

Сторожа (`tests/unit/test_arch_bot_client.py`): (1) выражение `agent.<модуль>.<операция>(…)` стоит только
аргументом `read` / `do` / `batch` / `soft` или значением поля датакласса фактов в `Screen.reads`; (2) в
обработчике не больше одного `agent.do`, кроме закрытого перечня `TWO_ACTS`; (3) `agent.batch` зовут только
`screens/kit.show`, охрана входа и адаптер событий; (4) импортов `awgbot.agent` вне `…api` / `…model` в боте — 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping, TypeVar

from awgbot.agent.access import api as access_api
from awgbot.agent.backups import api as backups_api
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw.ask import api as gw_ask_api
from awgbot.agent.gw.cfg import api as gw_cfg_api
from awgbot.agent.gw.channel import api as gw_channel_api
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.join import api as gw_join_api
from awgbot.agent.gw.keep import api as gw_keep_api
from awgbot.agent.gw.lan import api as gw_lan_api
from awgbot.agent.gw.mon import api as gw_mon_api
from awgbot.agent.gw.own import api as gw_own_api
from awgbot.agent.gw.rekey import api as gw_rekey_api
from awgbot.agent.gw.reserve import api as gw_reserve_api
from awgbot.agent.gw.sshaccess import api as gw_sshaccess_api
from awgbot.agent.gw.svc import api as gw_svc_api
from awgbot.agent.gw.upd import api as gw_upd_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.people import api as people_api
from awgbot.agent.reserve import api as reserve_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.users import api as users_api
from awgbot.bot.agent.who import WhoCache
from awgbot.proto.errors import ApiError

T = TypeVar("T")

# атрибут клиента → имя модуля на проводе (у кого имя без точки — то же слово)
WIRE: Final[Mapping[str, str]] = {
    "identity": "identity", "access": "access", "settings": "settings", "eventq": "notify.eventq",
    "mail": "notify.mail", "telegram": "channels.telegram", "health": "health", "users": "users",
    "devices": "devices", "peers": "peers", "resolver": "resolver", "configs": "configs", "blocks": "blocks",
    "traffic": "traffic", "subscription": "subscription", "people": "people", "slots": "slots",
    "routing": "routing", "firewall": "firewall", "sshaccess": "sshaccess", "migration": "migration",
    "updates": "updates", "backups": "backups", "reserve": "reserve",
    "gw_host": "gw.host", "gw_ask": "gw.ask", "gw_channel": "gw.channel", "gw_sshaccess": "gw.sshaccess",
    "gw_lan": "gw.lan", "gw_own": "gw.own", "gw_svc": "gw.svc", "gw_reserve": "gw.reserve", "gw_rekey": "gw.rekey",
    "gw_join": "gw.join", "gw_cfg": "gw.cfg", "gw_keep": "gw.keep", "gw_upd": "gw.upd", "gw_mon": "gw.mon",
}

# Обработчики, которым закрытым перечнем можно два действия на одно событие чата (сторож (2)); ключи действий —
# «<ключ события>.1», «.2» (`ids.py`):
# - ввод кода администратора «первый»: `identity.claim`, затем сразу `people.admin_bootstrap` — первое устройство
#   администратора выдаётся в том же ответе;
# - «🔄» главной администратора: `peers.alive_refresh`, затем `health.measure` — два независимых замера.
TWO_ACTS: Final = frozenset({"handlers.user.codes.code_entered", "handlers.home.panel.refresh"})


@dataclass(frozen=True)
class Refused:
    """Отказ одного чтения пачки, оставленный на месте ответа (`soft`). Текста для человека в нём нет:
    `name` — код отказа (`denied`, `failed`, `unavailable`, `busy`, …), `data` — его кодовые слова
    (`why`, `via`, `op`, `code`, `detail` — текст системы, `SysText`)."""
    op: str                                      # «модуль.операция» на проводе
    name: str
    data: Mapping[str, object]


class AgentDown(Exception):
    """Агент не ответил: соединения нет, оборвалось, вышел срок ответа. `cause` — отказ транспорта (для журнала);
    `screen` — экран реестра, который собирался (вид и номер цели): его повторит «🔄 Повторить»."""
    cause: ApiError
    screen: tuple[str, int] | None


def soft(call: T) -> T | Refused:
    """Пометить отложенное чтение внутри пачки: его отказ не роняет пачку и остаётся на месте ответа (правило
    «не узнать ≠ нет»: экран говорит «не прочитано», а не рисует отрицательный факт)."""
    ...


class Agent:
    """Модули сборки агента. Атрибут — договор модуля; вызов метода собирает отложенный вызов. Результат такого
    вызова законно передать только в `read`, `do`, `batch` (и `soft` внутри пачки). Актор и ключ повтора берутся
    из области обработки события (`ids.scope`); вне области — актор цикла интерфейса `adapter:telegram`."""

    role: str                                    # слово роли из привета: server | gateway | guest
    modules: frozenset[str]                      # имена модулей на проводе из привета
    who: WhoCache                                # память «кто это» этого клиента (`who.py`)

    identity: identity_api.Api
    access: access_api.Api
    settings: settings_api.Api
    eventq: eventq_api.Api
    mail: mail_api.Api
    telegram: telegram_api.Api
    health: health_api.Api
    users: users_api.Api
    devices: devices_api.Api
    peers: peers_api.Api
    resolver: resolver_api.Api
    configs: configs_api.Api
    blocks: blocks_api.Api
    traffic: traffic_api.Api
    subscription: subscription_api.Api
    people: people_api.Api
    slots: slots_api.Api
    routing: routing_api.Api
    firewall: firewall_api.Api
    sshaccess: sshaccess_api.Api
    migration: migration_api.Api
    updates: updates_api.Api
    backups: backups_api.Api
    reserve: reserve_api.Api
    gw_host: gw_host_api.Api
    gw_ask: gw_ask_api.Api
    gw_channel: gw_channel_api.Api
    gw_sshaccess: gw_sshaccess_api.Api
    gw_lan: gw_lan_api.Api
    gw_own: gw_own_api.Api
    gw_svc: gw_svc_api.Api
    gw_reserve: gw_reserve_api.Api
    gw_rekey: gw_rekey_api.Api
    gw_join: gw_join_api.Api
    gw_cfg: gw_cfg_api.Api
    gw_keep: gw_keep_api.Api
    gw_upd: gw_upd_api.Api
    gw_mon: gw_mon_api.Api

    def has(self, attribute: str) -> bool:
        """Есть ли модуль у сборки агента (по привету); `attribute` — имя атрибута клиента (`WIRE`)."""
        ...

    def serves(self, op: str) -> bool:
        """Открыта ли операция «<атрибут>.<операция>» роли сборки: модуль есть и операция в `SERVED[role]` его
        договора. Только знание договора — состояния агента не спрашивает."""
        ...

    async def read(self, call: T) -> T:
        """Одно чтение одним обходом. Действие сюда — `ValueError` (ошибка кода). Отказ — `ApiError`; агент не
        ответил — `AgentDown`."""
        ...

    async def do(self, call: T) -> T:
        """Одно действие под ключом повтора события (`ids.key`, номер действия в обработке). Чтение сюда —
        `ValueError`. Долгое действие (класс времени `script`) обработчик зовёт после ответа на нажатие."""
        ...

    async def batch(self, facts: T) -> T:
        """Пачка чтений одним обходом (`Transport.call_batch`, до `proto.frame.MAX_BATCH` = 64 вызовов) и одной
        читающей транзакцией агента: `facts` — замороженный датакласс (или кортеж) отложенных чтений, ответ — он
        же с ответами на местах. Отказ чтения без `soft` — `ApiError` первого по порядку; агент не ответил —
        `AgentDown`. Действие в пачке — `ValueError`."""
        ...


__all__ = ["Agent", "AgentDown", "Refused", "TWO_ACTS", "WIRE", "soft"]
