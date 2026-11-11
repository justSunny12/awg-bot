"""server.py — сборка агента: модули получают ядро, часы и соседей.

Модуль соседей не ищет: исполнение чужого договора ему отдаёт сборка. Пока
часть областей живёт в прежнем слое, то, что модулям от них нужно, приходит
портами — их отдаёт прежний слой, когда собирает агента над своей базой.
Область переехала — порт здесь заменяется договором её модуля; прежний слой
этот порт отдавать перестаёт.

Собранный агент один на базу: у модулей общее ядро, а значит — одна
транзакция потока и один порядок записи.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Protocol

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import DeviceId
from awgbot.agent.access.ops import Access
from awgbot.agent.configs import build as configs_build
from awgbot.agent.configs import ops as configs_ops
from awgbot.agent.devices.model import Removed, Secret, Wires
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.mail import ops as mail_ops
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import ops as peers_ops
from awgbot.agent.subscription import ops as subscription_ops
from awgbot.agent.traffic import ops as traffic_ops
from awgbot.proto.types import Addr4, IfName, WgKey


class DevicesPort(Protocol):
    """Что от устройств нужно конфигам (`configs_ops.Devices`) и сверке пиров
    (`peers_ops.Devices`) — порт прежнего слоя, пока модуль устройств не собран
    здесь; методы — подмножество договора устройств."""

    def secret(self, device: DeviceId) -> Secret: ...

    def wire(self) -> Wires: ...

    def lost(self, device: DeviceId) -> Removed: ...

    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4,
                   iface: IfName) -> DeviceId | None: ...


class Agent:
    """Модули агента одной установки."""

    def __init__(self, kernel: Kernel, *, clock: Clock, owners: access_api.Owners,
                 profiled: Callable[[int], bool] | None = None,
                 completes: Mapping[str, identity_api.Completes] | None = None,
                 devices: DevicesPort, site: Callable[[], configs_build.Site], guest: bool,
                 params: configs_ops.Params, admin_dns: configs_ops.AdminDns, lan: configs_ops.Lan,
                 admin_profile: configs_ops.AdminProfile, misses: peers_api.Misses,
                 following: peers_api.Following, ifaces: peers_ops.Ifaces, gate: peers_ops.Gate,
                 missing_threshold: int,
                 subscription: subscription_ops.Ports | None = None,
                 mail: mail_ops.Ports | None = None,
                 traffic: traffic_ops.Ports | None = None) -> None:
        """`owners` — кто чем владеет (профили и устройства): порт прежнего
        слоя, пока модули профилей и устройств не собраны здесь. `profiled` —
        есть ли у участника профиль. `completes` — достройщики кодов с целью
        (`profile`, `holder`); без достройщика такой код через `identity.claim`
        не открывается.

        Конфигам и сверке пиров: `devices` — ключи и пиры устройств; `site` —
        настройки установки при каждой выдаче; `guest` — это гостевой экземпляр;
        `params`, `admin_dns`, `ifaces`, `gate` — служба хоста (параметры и
        конфиги интерфейсов, резолвер администратора, блокировки); `lan` —
        адреса локальных сетей шлюзов; `admin_profile` — чей профиль; `misses` —
        счёт пропаж; `following` — что решает второй сервер пары;
        `missing_threshold` — порог пропаж.

        `subscription`, `mail`, `traffic` — порты модулей подписок, почты и
        трафика (у почты — транспорт, настройки и тексты писем от сборки); порты
        не названы — модуля в сборке нет."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        self.identity: Final = Identity(kernel, clock=clock, completes=dict(completes or {}), profiled=profiled)
        self.access: Final = Access(identity=self.identity, owners=owners, snapshot=kernel.snapshot)
        self.configs: Final = configs_ops.Configs(devices=devices, params=params, site=site, admin_dns=admin_dns,
                                                  lan=lan, admin_profile=admin_profile, guest=guest)
        self.peers: Final = peers_ops.Peers(devices=devices, misses=misses, following=following, ifaces=ifaces,
                                            gate=gate, threshold=missing_threshold)
        # роли актора — его же ответом `whoami`: модулю подписок их спрашивать только у вызова с провода
        self.subscription: Final = (None if subscription is None else subscription_ops.Subscription(
            kernel, clock=clock, ports=subscription, who=lambda: self.access.whoami().roles))
        self.mail: Final = None if mail is None else mail_ops.Mail(kernel, clock=clock, ports=mail)
        self.traffic: Final = None if traffic is None else traffic_ops.Traffic(kernel, clock=clock, ports=traffic)
