"""_ctx.py — что частям модуля slots отдаёт основа: хранилище, память процесса, часы, настройки, секреты, выпуск
событий, сторона хоста, договоры нижних, места портов верхних и сами части.

Части — закрытые части одного модуля: соседнюю часть зовут через `parts` по её протоколу (`_ports.py`), основу —
её функциями (`_slot`, `_numbers`, `_bare`, `_tails`, `_awaited`, `_keylink`); модулей другой части не импортируют.
Места портов берутся при вызове, а не при сборке: порты
верхних ставит сборка роли после того, как собраны верхние; в сборке сервера все места поставлены.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.kernel.secretfile import SecretFile
from awgbot.agent.kernel.wiring import Bind, Role
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots._host import Host
from awgbot.agent.slots._net import Names
from awgbot.agent.slots._ports import BotPart, CfgPart, ChannelPart, GwPart, LanPart, LinkPart, RekeyPart, Words
from awgbot.agent.slots._ports_join import JoinPart
from awgbot.agent.slots.needs import Policy, Releases, Rider, Traffic
from awgbot.agent.slots.needs import Filter as FilterPort
from awgbot.agent.slots.live import Live
from awgbot.agent.slots.store import Store
from awgbot.agent.users import api as users_api


class Parts:
    """Части модуля по протоколам. Сборка ставит каждую один раз, до первого вызова (`build.py`); не
    поставленная — `AttributeError` у того, кто позвал."""
    link: LinkPart
    lan: LanPart
    cfg: CfgPart
    gw: GwPart
    join: JoinPart
    rekey: RekeyPart
    bot: BotPart
    channel: ChannelPart
    notes: Words


@dataclass(frozen=True)
class Ctx:
    role: Role
    store: Store
    live: Live
    clock: Clock
    conf: Conf
    events: Emitter
    secrets: SecretFile
    host: Host
    identity: identity_api.Api
    mail: mail_api.Api
    eventq: eventq_api.Api
    settings: settings_api.Api
    telegram: telegram_api.Api
    health: health_api.Api
    users: users_api.Api
    devices: devices_api.Api
    peers: peers_api.Ifaces
    resolver: resolver_api.Api
    configs: configs_api.Api
    traffic: Bind[Traffic]
    policy: Bind[Policy]
    filter: Bind[FilterPort]
    releases: Bind[Releases]
    riders: Bind[tuple[Rider, ...]]
    monotonic: Callable[[], float]
    timer: Timer        # просьбы планировщику о своих тактах (`Base.timer`): отложенный шаг — тактом, не потоком
    feeds_path: Path | None
    names: Names
    parts: Parts


def main_subnet(ctx: Ctx) -> str | None:
    """Подсеть пользователей — основного интерфейса (`peers`); его нет — `None`."""
    return next((str(i.subnet) for i in ctx.peers.ifaces() if i.role == "main"), None)


__all__ = ["Ctx", "Parts", "main_subnet"]
