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

from typing import Callable, Final, Mapping

from awgbot.agent import acks
from awgbot.agent.access.model import DeviceId, ProfileId, Who
from awgbot.agent.access.ops import Access
from awgbot.agent.backups import ops as backups_ops
from awgbot.agent.blocks import ops as blocks_ops
from awgbot.agent.blocks.model import Reason, Reasons
from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.configs import build as configs_build
from awgbot.agent.configs import ops as configs_ops
from awgbot.agent.devices import ops as devices_ops
from awgbot.agent.devices.model import NO_DEVICE, Device, Removed
from awgbot.agent.devices.ops import Devices
from awgbot.agent.firewall import ops as firewall_ops
from awgbot.agent.health import ops as health_ops
from awgbot.agent.identity import admin as identity_admin
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Claimed
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.agent.migration import ops as migration_ops
from awgbot.agent.notify.eventq.ops import EventQ
from awgbot.agent.notify.mail import ops as mail_ops
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import ops as peers_ops
from awgbot.agent.reserve import ops as reserve_ops
from awgbot.agent.resolver import ops as resolver_ops
from awgbot.agent.settings import files as settings_files
from awgbot.agent.settings import ops as settings_ops
from awgbot.agent.slots.chan import ops as chan_ops
from awgbot.agent.routing import ops as routing_ops
from awgbot.agent.slots.join import ops as join_ops
from awgbot.agent.updates.self import ops as updates_self_ops
from awgbot.agent.updates.self import server as updates_server_ops
from awgbot.agent.slots.lanmap.ops import LanMap
from awgbot.agent.slots.link import ops as link_ops
from awgbot.agent.slots.mark.ops import Mark
from awgbot.agent.slots.peers.ops import Peers as GwPeers
from awgbot.agent.slots.rekey.ops import Rekey
from awgbot.agent.slots.token.ops import Token
from awgbot.agent.slots.wire import Wire as SlotsWire
from awgbot.agent.sshaccess import ops as sshaccess_ops
from awgbot.agent.subscription import ops as subscription_ops
from awgbot.agent.subscription.model import Kind as PeriodKind
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import ops as traffic_ops
from awgbot.agent.updates import ops as updates_ops
from awgbot.agent.updates.copyrel import ops as copyrel_ops
from awgbot.agent.updates.fleet import ops as fleet_ops
from awgbot.agent.users import ops as users_ops
from awgbot.agent.users.model import Profile
from awgbot.agent.users.ops import Users
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To
from awgbot.proto.types import Bytes


class _Owners:
    """Владение для модуля прав: профили участника — у модуля профилей, устройства —
    у модуля устройств."""

    def __init__(self, users: Users, devices: Callable[[], Devices]) -> None:
        self._users: Final = users
        self._devices: Final = devices

    def profile_of(self, participant: int) -> tuple[ProfileId | None, ProfileId | None, str]:
        owned = self._users.of_participant(participant)
        return owned.own, owned.holder, owned.name

    def held(self, holder: ProfileId) -> list[DeviceId]:
        return [d.id for d in self._devices().held(holder)]

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        found = self._devices().owners(device)
        return found.owner, found.holder


_PAGE: Final = 200


def _of_profile(devices: Devices, profile: ProfileId) -> list[DeviceId]:
    """Устройства владельца по одному на устройство — в порядке его списка:
    устройства в слотах шлюзов первыми, дальше по времени заведения."""
    out: list[Device] = []
    after = 0
    while True:
        page = devices.list(profile, after, _PAGE)
        out.extend(page.items)
        if page.next is None:
            break
        after = page.next
    return [d.id for d in sorted(out, key=lambda d: (not d.gateway, d.created_at))]


class _UserDevices:
    """Устройства глазами модуля профилей — модулем устройств."""

    def __init__(self, devices: Callable[[], Devices]) -> None:
        self._devices: Final = devices

    def of_profile(self, profile: ProfileId) -> list[DeviceId]:
        return _of_profile(self._devices(), profile)

    def held(self, holder: ProfileId) -> list[DeviceId]:
        return [d.id for d in self._devices().held(holder)]

    def remove(self, device: DeviceId) -> Removed:
        try:
            return self._devices().remove(device)
        except ApiError as e:
            if e.name != "failed" or e.data.get("why") != NO_DEVICE:
                raise
            # уже снято — удалению профиля оно не помеха
            return Removed(device=device, name="", profile=0, holder=None)

    def rehome(self, device: DeviceId, profile: ProfileId) -> None:
        self._devices().rehome(device, profile)


class _BlockDevices:
    """Устройства глазами модуля блокировок — модулем устройств."""

    def __init__(self, devices: Callable[[], Devices]) -> None:
        self._devices: Final = devices

    @staticmethod
    def _look(d: Device) -> blocks_ops.Look:
        return blocks_ops.Look(device=d.id, owner=d.profile, holder=d.holder, gateway=d.gateway,
                               reasons=tuple(d.blocked), address=d.address)

    def look(self, device: DeviceId) -> blocks_ops.Look | None:
        try:
            return self._look(self._devices().get(device))
        except ApiError as e:
            if e.name != "failed" or e.data.get("why") != NO_DEVICE:
                raise
            return None

    def pair(self, device: DeviceId) -> list[blocks_ops.Look]:
        return [self._look(d) for d in self._devices().pair(device)]

    def of_profile(self, profile: ProfileId) -> list[DeviceId]:
        return _of_profile(self._devices(), profile)

    def mask_put(self, device: DeviceId, add: Reasons, drop: Reasons) -> Reasons:
        return self._devices().mask_put(device, add, drop)


class _People:
    """Кому из людей сказать и как их назвать — модулями профилей, идентичности и
    устройств; профиль администратора — тем же портом, что у конфигов. Адресат —
    участник профиля, если у него есть привязка поставщика чата (основная — первая
    по порядку появления): у кого её нет, тому и прежде не писали."""

    def __init__(self, users: Callable[[], Users], identity: Identity, devices: Callable[[], Devices],
                 admin: configs_ops.AdminProfile) -> None:
        self._users: Final = users
        self._identity: Final = identity
        self._devices: Final = devices
        self._admin: Final = admin

    def _profile(self, profile: ProfileId) -> Profile | None:
        try:
            return self._users().get(profile)
        except ApiError as e:
            if e.name != "failed":                       # профиля уже нет — да; прочий отказ — наверх
                raise
            return None

    def _chat(self, profile: ProfileId) -> tuple[int, str] | None:
        """(участник, подпись основной привязки чата) профиля; нет её — `None`."""
        found = self._profile(profile)
        if found is None or not found.participant:
            return None
        try:
            bindings = self._identity.get(found.participant).bindings
        except ApiError as e:
            if e.name != "failed":
                raise
            return None
        main = next((b for b in bindings if b.provider == "telegram"), None)
        return None if main is None else (int(found.participant), str(main.label or ""))

    def ref(self, profile: ProfileId) -> dict[str, object]:
        found = self._profile(profile)
        return {"id": int(profile), "name": str(found.name or "") if found is not None else ""}

    def to(self, profile: ProfileId, role: str) -> To | None:
        chat = self._chat(profile)
        return None if chat is None else To(role, chat[0])

    def label(self, profile: ProfileId) -> str:
        chat = self._chat(profile)
        return "" if chat is None else chat[1]

    def admin(self, profile: ProfileId) -> bool:
        return self._admin.is_admin(profile)

    def device(self, device: DeviceId) -> Device | None:
        try:
            return self._devices().get(device)
        except ApiError as e:
            if e.name != "failed" or e.data.get("why") != NO_DEVICE:
                raise
            return None


class _Terms:
    """Срок и предел нового профиля глазами модуля профилей — модулями подписок и трафика: они
    собираются после него, обращение идёт к уже собранным."""

    def __init__(self, subscription: Callable[[], subscription_ops.Subscription | None],
                 traffic: Callable[[], traffic_ops.Traffic | None]) -> None:
        self._subscription: Final = subscription
        self._traffic: Final = traffic

    def start(self, profile: ProfileId, kind: PeriodKind) -> None:
        found = self._subscription()
        if found is None:
            raise RuntimeError("модуля подписок в сборке нет — срок нового профиля не задать")
        found.start(profile, kind)

    def limit(self, profile: ProfileId, limit: Bytes) -> None:
        found = self._traffic()
        if found is None:
            raise RuntimeError("модуля трафика в сборке нет — предел нового профиля не задать")
        found.limit_profile_put(profile, limit)


class Agent:
    """Модули агента одной установки."""

    def __init__(self, kernel: Kernel, *, clock: Clock,
                 profiles: users_ops.Profiles,
                 gate: blocks_ops.Gate,
                 standing: blocks_ops.Standing, who: Callable[[], Who] | None = None,
                 actor: Callable[[], str | None] = call_actor,
                 completes: Mapping[str, identity_api.Completes] | None = None,
                 peer_named: identity_admin.PeerNamed | None = None,
                 admin_env: Callable[[], object] | None = None,
                 devices: devices_ops.Ports, site: Callable[[], configs_build.Site], guest: bool,
                 params: configs_ops.Params, admin_dns: configs_ops.AdminDns, lan: configs_ops.Lan,
                 admin_profile: configs_ops.AdminProfile, misses: peers_api.Misses,
                 following: peers_api.Following, ifaces: peers_ops.Ifaces, peers_gate: peers_ops.Gate,
                 missing_threshold: int,
                 subscription: subscription_ops.Ports | None = None,
                 mail: mail_ops.Ports | None = None,
                 traffic: traffic_ops.Ports | None = None,
                 resolver: resolver_ops.Ports | None = None,
                 sshaccess: sshaccess_ops.Ports | None = None,
                 health: health_ops.Ports | None = None,
                 firewall: firewall_ops.Ports | None = None,
                 join: join_ops.Ports | None = None,
                 chan: chan_ops.Ports | None = None,
                 routing: routing_ops.Ports | None = None,
                 link: link_ops.Ports | None = None,
                 migration: migration_ops.Ports | None = None,
                 backups: backups_ops.Ports | None = None,
                 fleet: fleet_ops.Ports | None = None,
                 updates_self: updates_self_ops.Ports | None = None,
                 updates_server: updates_server_ops.StepPorts | None = None,
                 updates_copy: copyrel_ops.Ports | None = None,
                 reserve: object | None = None,
                 reserve_exec: reserve_ops.Exec | None = None) -> None:
        """`profiles` — порт модуля профилей; `gate`, `standing` — модуля блокировок
        (приостановку ему отдаёт модуль подписок); устройства им, модулю прав, конфигам и сверке пиров
        отдаёт модуль устройств (`devices` — его порты: служба хоста и соседи,
        которые ещё не переехали). `who` — кто действует, для блокировок и снятия устройств
        (не названо — `access.whoami`). `actor` — актор текущего вызова у всех модулей.
        `completes` — достройщики кодов с целью сверх кодов профиля и передачи
        устройства (их достраивают модули профилей и устройств); без
        достройщика код через `identity.claim` не открывается. `peer_named` — чем пара
        называет администратора второго сервера сейчас (модуль пары): идентичность
        применяет это заново после замены аккаунтов администратора этого сервера.
        `admin_env` — свести окружение установки с основной привязкой администратора
        (файл окружения читают терминал, установщик и копии): после принятого кода
        администратора, когда он записан; отказ — строка журнала, сведёт такт.
        Предъявление кода, пока решения базы пишет второй сервер пары, идентичность
        узнаёт по договору резерва (`reserve`) и отвечает кодом отказа.

        Конфигам и сверке пиров: `site` —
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
        (служба AWG, замер ресурсов, настройки); `firewall` — модуля фильтра входа
        (служба хоста, факты сборки таблицы, настройки); `join` — сопряжения шлюза
        (строки слотов, устройства, скрипт линка, набор обновлений — соседи в
        прежнем слое); `chan` — канала конфигурации слотов (строки слотов, почта,
        резерв, хост, настройки — соседи в прежнем слое); `routing` — маршрутизации
        (фасады хоста, слоты, резерв, устройства — соседи в прежнем слое); `link` —
        общие порты слотов сервера: линк, пометка, смена ключей, адреса в туннеле,
        VPN-транзит, бот шлюза; `migration` — переезда профилей (устройства и когорта,
        пиры, резолвер, SSH-доступ, слоты, резерв, поколение ядра, служба хоста,
        настройки — соседи в прежнем слое); `backups` — резервных копий (слоты, резерв,
        почта, метка копии, выпуск копии, шифрование, файлы и служба хоста, настройки —
        соседи в прежнем слое); `fleet` — набора обновлений (слоты и сессии канала, своя
        установка, резерв, ход и его начало — соседи в прежнем слое; память процесса набора,
        одна на процесс, — тоже портом; шаг сервера ему отдаёт сборка); `updates_self` — своей установки (пакет выпусков и установка прежнего
        пути, служба хоста, метки, поколение, настройки, резерв, набор и шаги прежнего слоя;
        состояние — на ядре); `updates_server` — шага сервера над собой (метки, фиксация и
        откат у службы хоста, ступень своей установки, резерв, слова причин, отметка
        процесса — прежним слоем): он собирается вместе с набором, ход и откат берёт у
        модуля набора, а набор зовёт его; без набора шага нет; `updates_copy` — перехода
        на выпуск резервной копии (план, скачивание и набор после восстановления — прежним
        слоем). Договор обновлений (`updates`) собирается над набором, своей установкой и
        переходом на выпуск копии — без любой из частей его в сборке нет. `reserve` —
        пространство имён тел резерва (объект прежнего слоя): договор резерва для соседей
        исполняется над ним; `reserve_exec` — исполнитель кортежей действий тел и локальный канал к
        гостевому экземпляру в процессе бота (кнопки хода переезда и возврата). Порты не названы — модуля в сборке нет: гостевой экземпляр
        sshd хоста не трогает."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        # очередь событий этой установки: модули выпускают в неё, интерфейсы забирают и подтверждают
        self.events: Final = Events(kernel, clock=clock)
        # она же глазами терминала: последние события, ждущие администратора, подтверждение показа
        self.eventq: Final = EventQ(self.events, clock=clock)
        done: dict[str, identity_api.Completes] = dict(completes or {})
        done["profile"] = lambda claimed: self._complete_profile(claimed)
        done["holder"] = lambda claimed: self._complete_holder(claimed)
        if admin_env is not None:
            done["admin"] = lambda claimed: admin_env
        self.identity: Final = Identity(kernel, clock=clock, actor=actor, completes=done,
                                        profiled=lambda participant: self._profiled(participant),
                                        peer_named=peer_named, refused=lambda error: self._away(error))
        late_devices: Callable[[], Devices] = lambda: self.devices
        # кому из людей сказать: модули, что говорят людям сами, получают его вместе с очередью
        people = _People(lambda: self.users, self.identity, late_devices, admin_profile)
        self.users: Final = Users(kernel, clock=clock, identity=self.identity, devices=_UserDevices(late_devices),
                                  blocks=_Late(lambda: self.blocks), profiles=profiles, actor=actor,
                                  events=self.events, people=people,
                                  terms=_Terms(lambda: self.subscription, lambda: self.traffic))
        # лишён ли сервер кворума, права спрашивают у пары серверов; без неё в сборке ограждения не бывает
        self.access: Final = Access(identity=self.identity, owners=_Owners(self.users, late_devices), actor=actor,
                                    snapshot=kernel.snapshot, fenced=None if reserve is None else self._fenced)
        self.blocks: Final = Blocks(kernel, clock=clock, users=self.users, devices=_BlockDevices(late_devices),
                                    gate=gate, pauses=self._pauses, standing=standing,
                                    who=who or self.access.whoami, actor=actor, events=self.events, people=people)
        self.devices: Final = Devices(kernel, clock=clock, identity=self.identity, users=self.users,
                                      blocks=self.blocks, ports=devices, actor=actor, events=self.events,
                                      people=people, who=who or self.access.whoami, subscription=self._sub_of,
                                      limit=self._limit_of)
        self.configs: Final = configs_ops.Configs(devices=self.devices, params=params, site=site,
                                                  admin_dns=admin_dns, lan=lan, admin_profile=admin_profile,
                                                  guest=guest)
        self.peers: Final = peers_ops.Peers(devices=self.devices, misses=misses, following=following,
                                            ifaces=ifaces, gate=peers_gate, threshold=missing_threshold)
        # роли актора — тем же ответом «кто действует», что у блокировок: вызов прежнего слоя от
        # имени нажавшего получает его роли, вызов с провода — ответ `whoami`
        self.subscription: Final = (None if subscription is None else subscription_ops.Subscription(
            kernel, clock=clock, ports=subscription, actor=actor, who=lambda: (who or self.access.whoami)().roles,
            events=self.events, people=people))
        self.mail: Final = None if mail is None else mail_ops.Mail(kernel, clock=clock, ports=mail)
        self.traffic: Final = None if traffic is None else traffic_ops.Traffic(kernel, clock=clock, ports=traffic,
                                                                                   events=self.events, people=people)
        self.resolver: Final = None if resolver is None else resolver_ops.Resolver(kernel, ports=resolver,
                                                                                   events=self.events)
        self.sshaccess: Final = None if sshaccess is None else sshaccess_ops.SshAccess(kernel, ports=sshaccess,
                                                                                       events=self.events)
        self.health: Final = None if health is None else health_ops.Health(kernel, clock=clock, ports=health,
                                                                           events=self.events)
        self.firewall: Final = None if firewall is None else firewall_ops.Firewall(
            kernel, clock=clock, ports=firewall, actor=actor)
        self.join: Final = None if join is None else join_ops.Join(kernel, clock=clock, ports=join, events=self.events)
        self.chan: Final = None if chan is None else chan_ops.Chan(kernel, clock=clock, ports=chan,
                                                                       events=self.events)
        self.routing: Final = None if routing is None else routing_ops.Routing(kernel, clock=clock, ports=routing,
                                                                                   events=self.events)
        self.link: Final = None if link is None else link_ops.Link(kernel, clock=clock, ports=link,
                                                                          events=self.events)
        self.mark: Final = None if link is None else Mark(kernel, clock=clock, ports=link, events=self.events)
        self.rekey: Final = None if link is None else Rekey(kernel, clock=clock, ports=link, events=self.events)
        self.lanmap: Final = None if link is None else LanMap(kernel, clock=clock, ports=link)
        self.gwpeers: Final = None if link is None else GwPeers(kernel, clock=clock, ports=link)
        self.token: Final = None if link is None else Token(kernel, clock=clock, ports=link)
        # договор слотов одним исполнителем — для провода (части модуля исполняют свои операции)
        self.slots: Final = (None if self.link is None or self.mark is None or self.rekey is None or self.token is None
                             or self.gwpeers is None or self.chan is None or self.join is None
                             else SlotsWire(link=self.link, mark=self.mark, rekey_ops=self.rekey, token=self.token,
                                            peers=self.gwpeers, chan=self.chan, join=self.join))
        self.migration: Final = None if migration is None else migration_ops.Migration(kernel, clock=clock,
                                                                                      ports=migration,
                                                                                      events=self.events)
        self.backups: Final = None if backups is None else backups_ops.Backups(kernel, clock=clock, ports=backups,
                                                                               events=self.events)
        # набор и шаг сервера нужны друг другу, а собираются по очереди: набор зовёт уже собранный шаг
        if fleet is not None and updates_server is not None:
            fleet = updates_server_ops.fleet_ports(fleet, self._server_step)
        self.fleet: Final = None if fleet is None else fleet_ops.Fleet(kernel, clock=clock, ports=fleet)
        self.updates_server: Final = (
            None if self.fleet is None or updates_server is None else updates_server_ops.ServerStep(
                clock=clock,
                ports=updates_server_ops.ServerPorts.of(updates_server, updates_server_ops.FleetOfStep(self.fleet))))
        self.updates_self: Final = (None if updates_self is None else
                                    updates_self_ops.SelfUpdate(kernel, clock=clock, ports=updates_self,
                                                                events=self.events))
        self.updates: Final = (None if self.fleet is None or self.updates_self is None or updates_copy is None
                               else updates_ops.Updates(own=self.updates_self, fleet=self.fleet,
                                                        copy=copyrel_ops.CopyRelease(ports=updates_copy)))
        self.reserve: Final = (None if reserve is None
                               else reserve_ops.Reserve(reserve, clock=clock, executor=reserve_exec))
        # настройки установки: файлы conf; добавку при исчерпании разбирает модуль трафика, подключён
        # ли ящик для аварий на e-mail — модуль почты; выключатель доступа через шлюзы сводит наборы
        # маршрутизации сразу после записи
        letters = self.mail
        routing_on = self.routing
        self.settings: Final = settings_ops.Settings(
            conf=settings_files.Files(), bonus=self.traffic,
            mailbox=None if letters is None else (lambda: letters.draft() is not None),
            reactions=None if routing_on is None else {"app.routing.enabled": routing_on.on_enabled})
        acks.wire(self.events, acks.server(self))

    def _server_step(self) -> updates_server_ops.ServerStep:
        step = self.updates_server
        if step is None:                    # набор получает шаг сервера только вместе с его портами
            raise RuntimeError("updates_server is not assembled")
        return step

    def _sub_of(self, profile: ProfileId) -> Sub:
        """Подписка профиля для модуля устройств — модулем подписок: он собирается позже."""
        found = self.subscription
        if found is None:
            raise RuntimeError("модуля подписок в сборке нет — подписку владельца не прочитать")
        return found.get(profile)

    def _pauses(self) -> subscription_ops.Subscription:
        """Приостановка для модуля блокировок — модулем подписок: он собирается позже."""
        if self.subscription is None:               # блокировка с приостановкой — только в сборке с подписками
            raise RuntimeError("subscription is not assembled")
        return self.subscription

    def _limit_of(self, device: DeviceId, limit: Bytes) -> None:
        """Предел трафика устройства для модуля устройств — модулем трафика: он собирается позже."""
        if self.traffic is None:                    # предел устройству — только в сборке с трафиком
            raise RuntimeError("traffic is not assembled")
        self.traffic.limit_device_put(device, limit)

    def _complete_profile(self, claimed: Claimed) -> Callable[[], None] | None:
        # держатель становится владельцем: переданные ему устройства переезжают в его профиль, и
        # хоть одно переехало — наборы доступа через шлюзы сводятся после коммита
        owned = self.users.of_participant(claimed.participant)
        moved = owned.own is None and owned.holder is not None and bool(self.devices.held(owned.holder))
        self.users.claimed(claimed)
        return self.devices.resync if moved else None

    def _complete_holder(self, claimed: Claimed) -> Callable[[], None] | None:
        self.devices.claimed(claimed)
        return self.devices.claim_after(claimed)

    def _fenced(self) -> bool:
        """Сервер лишён кворума — чтением договора резерва: модуль прав собирается раньше него."""
        found = self.reserve
        return found is not None and found.fenced()

    def _away(self, error: BaseException) -> str | None:
        """Отказ записи «решения этой базы пишет второй сервер пары» — имя второго сервера."""
        found = self.reserve.refusal(str(error)) if self.reserve is not None else None
        return None if found is None else found.peer

    def _profiled(self, participant: int) -> bool:
        owned = self.users.of_participant(participant)
        return owned.own is not None or owned.holder is not None


class _Late:
    """Модуль блокировок для модуля профилей: они нужны друг другу, а собираются
    по очереди — обращение идёт к уже собранному."""

    def __init__(self, blocks: Callable[[], Blocks]) -> None:
        self._blocks: Final = blocks

    def device_follow(self, device: DeviceId) -> list[Reason]:
        return self._blocks().device_follow(device)
