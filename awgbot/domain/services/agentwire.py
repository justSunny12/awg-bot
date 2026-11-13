"""
agentwire.py — модули агента над базой прежнего слоя: сборка и порты.

Модули агента (идентичность, права, профили, блокировки и те, что переезжают
следом) работают на том же ядре базы, что и прежний слой, — одна транзакция
потока на всех. Что модулям нужно от областей, которые ещё не переехали,
прежний слой отдаёт портами отсюда; область переехала — её порт отсюда уходит.

Кто действует. Модули узнают актора из вызова диспетчера; прежний слой зовёт их
мимо диспетчера и называет актора сам (`acting`): человек, нажавший кнопку, —
`telegram:<id>`. Не назвал — действует сам прежний слой (такты, сверки, вызовы
без нажавшего): прав у него столько же, сколько было у его методов, то есть
полные, и о его действии никому не говорят «он сам».
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
from typing import Iterator

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import Tell
from awgbot.agent.enums import FriendStatus, PauseMode, SubStatus
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.peers.ops import Refused
from awgbot.agent.server import Agent
from awgbot.common import config
from awgbot.domain.services import (agentports_backups, agentports_devices, agentports_firewall, agentports_health,
                                    agentports_mail, agentports_resolver, agentports_routing, agentports_slots_chan,
                                    agentports_migration, agentports_slots_join, agentports_slots_link,
                                    agentports_sshaccess, agentports_subscription, agentports_traffic,
                                    agentports_updates_copy, agentports_updates_fleet,
                                    agentports_updates_self, agentports_updates_server)
from awgbot.infra import awg
from awgbot.proto.types import Actor
from awgbot.util import timeutil

log = logging.getLogger("awgbot.services")

# актор вызова, когда прежний слой зовёт модуль без нажавшего
LEGACY = "system:legacy"
_acting: contextvars.ContextVar[str | None] = contextvars.ContextVar("awgbot_legacy_actor", default=None)


@contextlib.contextmanager
def acting(actor: str | None) -> Iterator[None]:
    """Вызовы модулей внутри — от имени `actor` (`telegram:<id>`); `None` — от
    прежнего слоя."""
    token = _acting.set(actor)
    try:
        yield
    finally:
        _acting.reset(token)


def actor() -> str | None:
    """Актор для модулей: названный прежним слоем, иначе — вызова диспетчера."""
    named = _acting.get()
    return named if named is not None else call_actor()


class _Who:
    """Кто действует — для модуля блокировок. Администратор прежнего слоя — аккаунт
    из окружения установки: пока роль идёт за окружением только на старте службы,
    сравнение с ним — то же, что у прежних методов."""

    def __init__(self, services) -> None:
        self._services = services

    def __call__(self) -> Who:
        current = actor()
        if current is None:
            return Who(actor=Actor(LEGACY), participant=None, roles=["admin"], profile=None, holder=None, held=[],
                       name="")
        who = self._services.agent.access.whoami()
        if current == f"telegram:{config.ADMIN_ID}" and "admin" not in who.roles:
            who = dataclasses.replace(who, roles=["admin", *who.roles])
        return who


class _Profiles:
    """Строки подписки, квоты, списка адресов и истории вокруг строки профиля (порт
    модуля профилей)."""

    def __init__(self, db) -> None:
        self._db = db

    def new(self, name: str, device_limit: int) -> int:
        # прежние умолчания: подписка с «сейчас», без срока и вида периода, квота без предела
        return self._db.create_client(name, device_limit, timeutil.to_iso(timeutil.now()), None, None)

    def guest_new(self, name: str) -> int:
        return self._db.create_guest_profile(name)

    def drop(self, profile: int, reason: str) -> None:
        self._db.delete_client(profile, archive_reason=reason, keep_participant=True)

    def routing_move(self, source: int, target: int) -> None:
        self._db.move_routing_domains(source, target)


class _Gate:
    """Адрес в ядре — через фасад службы хоста прежнего слоя (`infra.awg`)."""

    def close(self, address: str) -> bool:
        try:
            awg.block_ip(address)                        # повтор — без изменений
            return True
        except awg.AwgError as e:
            # DROP не встал при записанной причине — доложит сверка в такте
            log.warning("block: DROP %s не наложен: %s", address, e)
            return False

    def open(self, address: str) -> bool:
        try:
            awg.unblock_ip(address)
            return True
        except awg.AwgError as e:
            log.warning("unblock: DROP %s не снят: %s", address, e)
            return False


class _Standing:
    """Срок и приостановка подписки — по базе прежнего слоя."""

    def __init__(self, db) -> None:
        self._db = db

    def expired(self, profile: int) -> bool:
        client = self._db.get_client(profile)
        return client is not None and client.status == SubStatus.EXPIRED

    def paused(self, profile: int) -> bool:
        client = self._db.get_client(profile)
        return client is not None and client.is_paused


class _Pauses:
    """Приостановка подписки администратором — методами прежнего слоя."""

    _ADMIN = (PauseMode.ADMIN_FIXED, PauseMode.ADMIN_OPEN)

    def __init__(self, services) -> None:
        self._services = services

    def enter(self, profile: int, days: int) -> None:
        self._services.enter_admin_pause(profile, days)

    def leave(self, profile: int) -> list[Tell]:
        db = self._services.db
        client = db.get_client(profile)
        if client is None or not (client.pause_active_since and client.pause_mode in self._ADMIN):
            return []
        lent = [(d.id, d.holder_client_id) for d in db.list_devices(profile)
                if d.friend_status == FriendStatus.ACTIVE and d.friend_tg_id]
        # слова снятия приостановки — молча: держателю скажет модуль блокировок своим
        # словом («разблокировано администратором»), иначе ему пришло бы два сообщения
        ok, *_ = self._services.exit_pause(profile, auto=False, tell=False)
        if not ok:
            return []
        out: list[Tell] = []
        for device, holder in lent:
            fresh = db.get_device(device)
            if fresh is not None and int(fresh.block_reason) == 0:     # доступ вернулся — есть о чём сказать
                out.append(Tell(to=holder, side="holder", what="device_unblocked", by="admin", device=device))
        return out


# ── конфиги и сверка пиров ──────────────────────────────────────────────────

class _Misses:
    """Счёт пропаж пира — колонка счётчиков устройства прежнего слоя. Сверка
    читает счёт одним запросом на проход (`sweeping`), а не запросом на
    устройство; вне прохода — по устройству. Пир на месте и счёт уже нулевой —
    записи нет: сверка не пишет в базу без нужды."""

    def __init__(self, db) -> None:
        self._db = db

    def _count(self, device: int) -> int:
        counts = _sweep_counts.get()
        if counts is not None:
            return counts.get(device, 0)
        dev = self._db.get_device(device)
        return dev.missing_count if dev is not None else 0

    def bump(self, device: int) -> int:
        count = self._count(device) + 1
        self._db.update_device_fields(device, missing_count=count)
        counts = _sweep_counts.get()
        if counts is not None:
            counts[device] = count
        return count

    def reset(self, device: int) -> None:
        if self._count(device):
            self._db.update_device_fields(device, missing_count=0)
            counts = _sweep_counts.get()
            if counts is not None:
                counts[device] = 0


_sweep_counts: contextvars.ContextVar[dict[int, int] | None] = contextvars.ContextVar("awgbot_sweep_counts",
                                                                                      default=None)


@contextlib.contextmanager
def sweeping(db) -> Iterator[None]:
    """Проход сверки пиров: счёт пропаж всех устройств — одним запросом на входе."""
    token = _sweep_counts.set(db.missing_counts())
    try:
        yield
    finally:
        _sweep_counts.reset(token)


class _Following:
    """Что решает второй сервер пары — по резерву прежнего слоя."""

    def __init__(self, services) -> None:
        self._svc = services

    def following(self) -> bool:
        f = getattr(self._svc, "reserve_following", None)
        return bool(f and f())

    def blocks(self) -> list[str] | None:
        f = getattr(self._svc, "reserve_holder_blocks", None)
        return f() if f is not None else None


class _Ifaces:
    """Конфиги интерфейсов — служба хоста; перечень интерфейсов и отбор
    пиров-устройств (без зондов кворума) — у прежнего слоя."""

    def __init__(self, services) -> None:
        self._svc = services

    def names(self) -> list[str]:
        return [awg.iface_of(raw) for raw in self._svc._migration_ifaces()]

    def peers(self, iface: str) -> dict[str, str]:
        try:
            addrs, peers = awg.conf_view(iface)
        except awg.AwgError as e:
            raise Refused(str(e)) from e
        return self._svc._peers_with_ip(addrs, peers)

    def psk(self) -> str:
        try:
            return awg.read_server_params()["psk"]
        except awg.AwgError as e:
            raise Refused(str(e)) from e


class _PeersGate:
    """Блокировки адресов в ядре для сверки — служба хоста; отказ — исключением сверки."""

    def blocked(self) -> set[str]:
        try:
            return awg.blocked_ips()
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def counts(self) -> dict[str, int]:
        try:
            return awg.blocked_ip_counts()
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def close(self, address: str) -> None:
        try:
            awg.block_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def open(self, address: str) -> None:
        try:
            awg.unblock_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e


class _Params:
    """Параметры интерфейса пира — служба хоста."""

    def of(self, iface: str):
        from awgbot.domain import configgen
        return configgen.iface_params(awg.read_server_params(iface=iface))


class _AdminDns:
    """Резолвер администратора — служба хоста."""

    def serving(self) -> bool:
        from awgbot.infra import admindns
        return admindns.serving()

    def addr(self) -> str:
        from awgbot.infra import admindns
        return admindns.addr()


class _Lan:
    """Пространство адресов в туннеле локальных сетей шлюзов (10.240.0.0/12):
    неисправно — адреса в туннеле выключены целиком, конфигу ничего."""

    def __init__(self, services) -> None:
        self._svc = services

    def nets(self) -> list[str]:
        problem, key = self._svc.lan_off()
        if problem and key == "routing.lan_space":
            return []
        from awgbot.util import lanspace
        return [str(lanspace.space())]


class _AdminProfile:
    """Профиль администратора установки — тот, чей аккаунт Telegram назван
    администратором (переходное число установки)."""

    def __init__(self, db) -> None:
        self._db = db

    def is_admin(self, profile: int) -> bool:
        client = self._db.get_client(profile)
        tg = client.tg_id if client is not None else None
        return bool(tg) and int(tg) == int(config.ADMIN_ID or 0)


def _admin_env(services) -> bool:
    from awgbot.domain import adminid
    return adminid.mirror(services)


def _reserve_exec():
    from awgbot.runtime import rsvport
    return rsvport.Port()


def build(services) -> Agent:
    """Агент над базой прежнего слоя `services`. Часы — те же, что у прежнего слоя
    (один «сейчас» у обеих половин перехода); помощник времени берётся при каждом
    обращении, а не при сборке: подмена `timeutil.now` действует и на модули агента.
    Настройки установки для конфигов читаются при каждой выдаче (`configgen.site`)."""
    from awgbot.domain import configgen
    db = services.db
    clock = Clock(now=lambda: timeutil.now(),
                  add_period=lambda at, kind, extra: timeutil.add_period(at, kind, extra_seconds=extra))
    return Agent(db._kernel, clock=clock,
                 profiles=_Profiles(db),
                 gate=_Gate(), pauses=_Pauses(services), standing=_Standing(db), who=_Who(services), actor=actor,
                 # администратор второго сервера, как его называет пара, — у тел резерва прежнего слоя
                 peer_named=lambda: services.reserve_peer_admin_refs(),
                 # принятый код администратора мог сменить основную привязку — файл окружения за ней
                 admin_env=lambda: _admin_env(services),
                 devices=agentports_devices.ports(services), site=lambda: configgen.site(), guest=bool(config.GUEST),
                 params=_Params(), admin_dns=_AdminDns(), lan=_Lan(services), admin_profile=_AdminProfile(db),
                 misses=_Misses(db), following=_Following(services), ifaces=_Ifaces(services), peers_gate=_PeersGate(),
                 missing_threshold=int(config.MISSING_SWEEPS_THRESHOLD),
                 subscription=agentports_subscription.ports(services),
                 mail=agentports_mail.ports(resumer=agentports_mail.resumer_for(services)),
                 traffic=agentports_traffic.ports(services),
                 # резолвер пользователей собирается и у гостевого экземпляра: его чтения зовёт экран
                 # сервера, а от управления гостя закрывает перечень отказов гостя, как прежде
                 resolver=agentports_resolver.ports(services),
                 # sshd хоста гостевой экземпляр не трогает — модуля порта входа у него нет
                 sshaccess=None if config.GUEST else agentports_sshaccess.ports(),
                 health=agentports_health.ports(services),
                 # файервол хоста — не дело гостевого экземпляра
                 firewall=None if config.GUEST else agentports_firewall.ports(services),
                 # сопряжение шлюза собирается и у гостевого экземпляра: прежние методы отвечали по его базе
                 join=agentports_slots_join.ports(services),
                 # канал конфигурации слотов — так же: прежние методы отвечали по базе гостя
                 chan=agentports_slots_chan.ports(services),
                 # маршрутизация собирается и у гостевого экземпляра: прежние методы отвечали по его базе
                 routing=agentports_routing.ports(services),
                 # слоты сервера — как сопряжение: прежние методы отвечали и у гостевого экземпляра по его базе
                 link=agentports_slots_link.ports(services),
                 # переезд профилей собирается и у гостевого экземпляра: прежние методы отвечали по его базе
                 migration=agentports_migration.ports(services),
                 # копии — так же: прежние методы отвечали и у гостевого экземпляра по его базе
                 backups=agentports_backups.ports(services),
                 # набор обновлений собирается и у гостевого экземпляра: прежние методы отвечали по его базе
                 # (ход гостю закрыт перечнем отказов гостя — модуль читает ход тем же прежним методом)
                 fleet=agentports_updates_fleet.ports(services),
                 # шаг сервера над собой — вместе с набором, и у гостевого экземпляра тоже: до шага
                 # гостя не пускает ход набора (отказ гостя у прежнего метода хода)
                 updates_server=agentports_updates_server.ports(services),
                 # своя установка собирается и у гостевого экземпляра: прежние методы отвечали по его
                 # базе, а от службы хоста его закрывают отказы гостя, как прежде
                 updates_self=agentports_updates_self.ports(services),
                 # переход на выпуск копии — над прежним путём; договор обновлений собирается над
                 # набором, своей установкой и им, у гостевого экземпляра тоже (гостю — отказы частей)
                 updates_copy=agentports_updates_copy.ports(services),
                 # договор резерва — над телами резерва этого же объекта, и у гостевого экземпляра тоже:
                 # прежние вызывающие звали тела на нём, у гостя — на его объекте
                 reserve=services,
                 # кортежи действий кнопок хода резерва — прежнему исполнителю на цикле процесса бота
                 reserve_exec=_reserve_exec())
