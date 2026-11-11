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

from awgbot.agent.access.model import DeviceId, ProfileId, Who
from awgbot.agent.access.ops import Access
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks import ops as blocks_ops
from awgbot.agent.blocks.model import Reason
from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.configs import build as configs_build
from awgbot.agent.configs import ops as configs_ops
from awgbot.agent.devices.model import Removed, Secret, Wires
from awgbot.agent.health import ops as health_ops
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Claimed
from awgbot.agent.identity.ops import Identity, call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.mail import ops as mail_ops
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import ops as peers_ops
from awgbot.agent.resolver import ops as resolver_ops
from awgbot.agent.sshaccess import ops as sshaccess_ops
from awgbot.agent.subscription import ops as subscription_ops
from awgbot.agent.traffic import ops as traffic_ops
from awgbot.agent.users import ops as users_ops
from awgbot.agent.users.ops import Users
from awgbot.proto.types import Addr4, IfName, WgKey


class Holdings(Protocol):
    """Чьи устройства — порт прежнего слоя, пока модуль устройств не собран здесь."""

    def held(self, holder: ProfileId) -> list[DeviceId]:
        """Устройства, переданные профилю-держателю."""

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        """(профиль-владелец, профиль-держатель) устройства; устройства нет — (`None`, `None`)."""


class DevicesPort(Protocol):
    """Что от устройств нужно конфигам (`configs_ops.Devices`) и сверке пиров
    (`peers_ops.Devices`) — порт прежнего слоя, пока модуль устройств не собран
    здесь; методы — подмножество договора устройств."""

    def secret(self, device: DeviceId) -> Secret: ...

    def wire(self) -> Wires: ...

    def lost(self, device: DeviceId) -> Removed: ...

    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4,
                   iface: IfName) -> DeviceId | None: ...


class _Owners:
    """Владение для модуля прав: профили участника — у модуля профилей, устройства —
    у порта прежнего слоя, пока модуль устройств не собран здесь."""

    def __init__(self, users: Users, devices: Holdings) -> None:
        self._users: Final = users
        self._devices: Final = devices

    def profile_of(self, participant: int) -> tuple[ProfileId | None, ProfileId | None, str]:
        owned = self._users.of_participant(participant)
        return owned.own, owned.holder, owned.name

    def held(self, holder: ProfileId) -> list[DeviceId]:
        return self._devices.held(holder)

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        return self._devices.device_owners(device)


class Agent:
    """Модули агента одной установки."""

    def __init__(self, kernel: Kernel, *, clock: Clock, owners: Holdings,
                 profiles: users_ops.Profiles, user_devices: users_ops.Devices,
                 block_devices: blocks_ops.Devices, gate: blocks_ops.Gate, pauses: blocks_api.Pauses,
                 standing: blocks_ops.Standing, who: Callable[[], Who] | None = None,
                 actor: Callable[[], str | None] = call_actor,
                 completes: Mapping[str, identity_api.Completes] | None = None,
                 devices: DevicesPort, site: Callable[[], configs_build.Site], guest: bool,
                 params: configs_ops.Params, admin_dns: configs_ops.AdminDns, lan: configs_ops.Lan,
                 admin_profile: configs_ops.AdminProfile, misses: peers_api.Misses,
                 following: peers_api.Following, ifaces: peers_ops.Ifaces, peers_gate: peers_ops.Gate,
                 missing_threshold: int,
                 subscription: subscription_ops.Ports | None = None,
                 mail: mail_ops.Ports | None = None,
                 traffic: traffic_ops.Ports | None = None,
                 resolver: resolver_ops.Ports | None = None,
                 sshaccess: sshaccess_ops.Ports | None = None,
                 health: health_ops.Ports | None = None) -> None:
        """`owners` — устройства участника и их владельцы (`held`, `device_owners`):
        порт прежнего слоя, пока модуль устройств не собран здесь; профили
        участника отдаёт модуль профилей. `profiles`, `user_devices` —
        порты модуля профилей; `block_devices`, `gate`, `pauses`, `standing` —
        модуля блокировок. `who` — кто действует, для блокировок (не названо —
        `access.whoami`). `actor` — актор текущего вызова у всех модулей.
        `completes` — достройщики кодов с целью сверх кода профиля (его
        достраивает модуль профилей); без достройщика код через
        `identity.claim` не открывается.

        Конфигам и сверке пиров: `devices` — ключи и пиры устройств; `site` —
        настройки установки при каждой выдаче; `guest` — это гостевой экземпляр;
        `params`, `admin_dns`, `ifaces`, `peers_gate` — служба хоста (параметры и
        конфиги интерфейсов, резолвер администратора, блокировки для сверки);
        `lan` — адреса локальных сетей шлюзов; `admin_profile` — чей профиль;
        `misses` — счёт пропаж; `following` — что решает второй сервер пары;
        `missing_threshold` — порог пропаж.

        `subscription`, `mail`, `traffic` — порты модулей подписок, почты и
        трафика (у почты — транспорт, настройки и тексты писем от сборки);
        `resolver` — модуля резолвера пользователей (резолвер на хосте и
        настройки установки); `sshaccess` — модуля порта входа (sshd,
        настройка порта, фильтр входа); `health` — модуля здоровья хоста
        (служба AWG, замер ресурсов, настройки). Порты не названы — модуля
        в сборке нет: гостевой экземпляр резолвером и sshd хоста не управляет."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        done: dict[str, identity_api.Completes] = dict(completes or {})
        done["profile"] = lambda claimed: self._complete_profile(claimed)
        self.identity: Final = Identity(kernel, clock=clock, actor=actor, completes=done,
                                        profiled=lambda participant: self._profiled(participant))
        self.users: Final = Users(kernel, clock=clock, identity=self.identity, devices=user_devices,
                                  blocks=_Late(lambda: self.blocks), profiles=profiles, actor=actor)
        self.access: Final = Access(identity=self.identity, owners=_Owners(self.users, owners), actor=actor,
                                    snapshot=kernel.snapshot)
        self.blocks: Final = Blocks(kernel, clock=clock, users=self.users, devices=block_devices, gate=gate,
                                    pauses=pauses, standing=standing, who=who or self.access.whoami, actor=actor)
        self.configs: Final = configs_ops.Configs(devices=devices, params=params, site=site, admin_dns=admin_dns,
                                                  lan=lan, admin_profile=admin_profile, guest=guest)
        self.peers: Final = peers_ops.Peers(devices=devices, misses=misses, following=following, ifaces=ifaces,
                                            gate=peers_gate, threshold=missing_threshold)
        # роли актора — тем же ответом «кто действует», что у блокировок: вызов прежнего слоя от
        # имени нажавшего получает его роли, вызов с провода — ответ `whoami`
        self.subscription: Final = (None if subscription is None else subscription_ops.Subscription(
            kernel, clock=clock, ports=subscription, actor=actor, who=lambda: (who or self.access.whoami)().roles))
        self.mail: Final = None if mail is None else mail_ops.Mail(kernel, clock=clock, ports=mail)
        self.traffic: Final = None if traffic is None else traffic_ops.Traffic(kernel, clock=clock, ports=traffic)
        self.resolver: Final = None if resolver is None else resolver_ops.Resolver(kernel, ports=resolver)
        self.sshaccess: Final = None if sshaccess is None else sshaccess_ops.SshAccess(kernel, ports=sshaccess)
        self.health: Final = None if health is None else health_ops.Health(kernel, clock=clock, ports=health)

    def _complete_profile(self, claimed: Claimed) -> None:
        self.users.claimed(claimed)

    def _profiled(self, participant: int) -> bool:
        owned = self.users.of_participant(participant)
        return owned.own is not None or owned.holder is not None


class _Late:
    """Модуль блокировок для модуля профилей: они нужны друг другу, а собираются
    по очереди — обращение идёт к уже собранному."""

    def __init__(self, blocks: Callable[[], Blocks]) -> None:
        self._blocks: Final = blocks

    def device_inherit(self, device: DeviceId) -> list[Reason]:
        return self._blocks().device_inherit(device)
