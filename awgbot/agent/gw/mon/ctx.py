"""ctx.py — общее исполнителя модуля gw.mon, его тактов и исполнений портов: соседи по договору, швы мира и память
процесса.

Память процесса (не переживает перезапуск): улики выхода наружу (`egress.Egress`), кэш статики железа — модуль AWG,
ядра, SMART (`hw.Static`), последний замер этого процесса целиком — проверки с моментом замера и пояснением выхода
наружу, железо (`Mem.last`, `Mem.hw`: на диск железо не пишется вовсе, а запись проверок переписывается только при
изменении — её момент не момент замера), последние удачно прочитанные поля снимка серверу (`Mem`: служба хоста не
ответила — поле прежнее, а не «поле исчезло»; так же и штамп контракта линка из обхода `gw.host`), замок замера —
такт и «обновить сейчас» не идут одновременно (улики и шаги соседей — по одному); срок ожидания первого такта — в
замыкании `jobs`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.keep import api as keep_api
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.mon._host import Host
from awgbot.agent.gw.mon.egress import Egress
from awgbot.agent.gw.mon.hw import Static
from awgbot.agent.gw.mon.model import Hardware, Health
from awgbot.agent.gw.mon.store import Store
from awgbot.agent.gw.own import api as own_api

from awgbot.agent.gw.sshaccess import api as sshaccess_api
from awgbot.agent.gw.svc import api as svc_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan.snapshot import CfgPrints


@dataclass(frozen=True)
class Near:
    """Соседи по договору: модули области ниже монитора и модули сервера в сборке шлюза."""
    gwhost: gwhost_api.Api
    channel: channel_api.Api
    sshaccess: sshaccess_api.Api
    lan: lan_api.Api
    own: own_api.Api
    svc: svc_api.Api
    cfg: cfg_api.Api
    keep: keep_api.Api
    health: health_api.Api
    updates: updates_api.Api
    eventq: eventq_api.Api
    telegram: telegram_api.Api
    identity: identity_api.Api


@dataclass
class Mem:
    """Замок замера, последний замер процесса и последние удачно прочитанные поля снимка (`None` — ещё ни разу).
    `last` и `hw` ставятся только после того, как запись замера прошла в базу (или не понадобилась): откаченный
    замер не становится «свежим»."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    last: Health | None = None
    hw: Hardware | None = None
    bundle: dict[str, str] | None = None
    lan_mode: bool | None = None
    contract: str | None = None
    cfg: CfgPrints | None = None
    boot: str | None = None


@dataclass(frozen=True)
class Ctx:
    near: Near
    host: Host
    store: Store
    conf: Conf
    clock: Clock
    events: Emitter
    timer: Timer
    egress: Egress
    static: Static
    hostname: Callable[[], str]
    mem: Mem = field(default_factory=Mem)


__all__ = ["Ctx", "Mem", "Near"]
