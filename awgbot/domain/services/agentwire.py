"""
agentwire.py — модули агента над базой прежнего слоя: сборка и порты.

Модули агента (идентичность, права и те, что переезжают следом) работают на
том же ядре базы, что и прежний слой, — одна транзакция потока на всех. Что
модулям нужно от областей, которые ещё не переехали, прежний слой отдаёт
портами отсюда; область переехала — её порт отсюда уходит.

Порты над службой хоста зовут `infra.awg` и `infra.admindns` по имени модуля
при каждом обращении: подмены тестов (`fake_awg`, служба хоста в процессе)
действуют и на модули агента. Отказ службы хоста порт сверки пиров отдаёт
исключением своего модуля с тем же текстом.
"""
from __future__ import annotations

from awgbot.agent.configs.model import NO_DEVICE
from awgbot.agent.devices.model import Removed, Secret, Wire
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.peers.ops import Refused
from awgbot.agent.server import Agent
from awgbot.domain.services import agentports_mail, agentports_subscription, agentports_traffic
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil


class _Owners:
    """Кто чем владеет — по базе прежнего слоя (порт модуля прав)."""

    def __init__(self, db) -> None:
        self._db = db

    def profile_of(self, participant: int) -> tuple[int | None, int | None, str]:
        return self._db.profiles_of_participant(participant)

    def held(self, holder: int) -> list[int]:
        return [d.id for d in self._db.list_held_devices(holder)]

    def device_owners(self, device: int) -> tuple[int | None, int | None]:
        dev = self._db.get_device(device)
        return (None, None) if dev is None else (dev.client_id, dev.holder_client_id)


# ── конфиги и сверка пиров ──────────────────────────────────────────────────

class _Devices:
    """Ключи и пиры устройств — по базе прежнего слоя (порт конфигов и сверки
    пиров). Интерфейс пира — разрешённым именем (`awg.iface_of`): пустое в базе
    значит основной интерфейс, а он может смениться."""

    def __init__(self, services) -> None:
        self._svc = services

    def secret(self, device: int) -> Secret:
        from awgbot.infra import awg
        dev = self._svc.db.get_device(device)
        if dev is None:
            raise ApiError("failed", {"why": NO_DEVICE})
        return Secret(device=dev.id, private_key=dev.private_key or None, public_key=dev.public_key,
                      preshared_key=dev.preshared_key, address=dev.address, iface=awg.iface_of(dev.iface),
                      profile=dev.client_id, gateway=bool(dev.is_gateway))

    def wire(self) -> list[Wire]:
        from awgbot.infra import awg
        return [Wire(device=d.id, profile=d.client_id, name=d.name, public_key=d.public_key, address=d.address,
                     iface=awg.iface_of(d.iface), blocked=int(d.block_reason) != 0, gateway=bool(d.is_gateway))
                for d in self._svc.db.list_all_devices()]

    def lost(self, device: int) -> Removed:
        db = self._svc.db
        dev = db.get_device(device)
        if dev is None:
            raise ApiError("failed", {"why": NO_DEVICE})
        db.delete_device(dev.id)
        return Removed(device=dev.id, name=dev.name, profile=dev.client_id, holder=dev.holder_client_id)

    def quarantine(self, public_key: str, preshared_key: str, address: str, iface: str) -> int | None:
        return self._svc._peer_quarantine(public_key, preshared_key, address, iface)


class _Misses:
    """Счёт пропаж пира — колонка счётчиков устройства прежнего слоя. Пир на
    месте и счёт уже нулевой — записи нет: сверка не пишет в базу без нужды."""

    def __init__(self, db) -> None:
        self._db = db

    def bump(self, device: int) -> int:
        dev = self._db.get_device(device)
        count = (dev.missing_count if dev is not None else 0) + 1
        self._db.update_device_fields(device, missing_count=count)
        return count

    def reset(self, device: int) -> None:
        dev = self._db.get_device(device)
        if dev is not None and dev.missing_count:
            self._db.update_device_fields(device, missing_count=0)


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
        from awgbot.infra import awg
        return [awg.iface_of(raw) for raw in self._svc._migration_ifaces()]

    def peers(self, iface: str) -> dict[str, str]:
        from awgbot.infra import awg
        try:
            addrs, peers = awg.conf_view(iface)
        except awg.AwgError as e:
            raise Refused(str(e)) from e
        return self._svc._peers_with_ip(addrs, peers)

    def psk(self) -> str:
        from awgbot.infra import awg
        try:
            return awg.read_server_params()["psk"]
        except awg.AwgError as e:
            raise Refused(str(e)) from e


class _Gate:
    """Блокировки адресов в ядре — служба хоста."""

    def blocked(self) -> set[str]:
        from awgbot.infra import awg
        try:
            return awg.blocked_ips()
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def counts(self) -> dict[str, int]:
        from awgbot.infra import awg
        try:
            return awg.blocked_ip_counts()
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def close(self, address: str) -> None:
        from awgbot.infra import awg
        try:
            awg.block_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def open(self, address: str) -> None:
        from awgbot.infra import awg
        try:
            awg.unblock_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e


class _Params:
    """Параметры интерфейса пира — служба хоста."""

    def of(self, iface: str):
        from awgbot.domain import configgen
        from awgbot.infra import awg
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
        from awgbot.common import config
        client = self._db.get_client(profile)
        tg = client.tg_id if client is not None else None
        return bool(tg) and int(tg) == int(config.ADMIN_ID or 0)


def build(services) -> Agent:
    """Агент над базой прежнего слоя `services`. Часы — те же, что у прежнего слоя
    (один «сейчас» у обеих половин перехода); помощник времени берётся при каждом
    обращении, а не при сборке: подмена `timeutil.now` действует и на модули агента.
    Настройки установки для конфигов читаются при каждой выдаче (`configgen.site`)."""
    from awgbot.common import config
    from awgbot.domain import configgen
    db = services.db
    clock = Clock(now=lambda: timeutil.now(),
                  add_period=lambda at, kind, extra: timeutil.add_period(at, kind, extra_seconds=extra))
    return Agent(db._kernel, clock=clock, owners=_Owners(db),
                 profiled=lambda participant: db.profiles_of_participant(participant)[:2] != (None, None),
                 subscription=agentports_subscription.ports(services),
                 mail=agentports_mail.ports(resumer=agentports_mail.resumer_for(services)),
                 traffic=agentports_traffic.ports(services),
                 devices=_Devices(services), site=lambda: configgen.site(), guest=bool(config.GUEST),
                 params=_Params(), admin_dns=_AdminDns(), lan=_Lan(services), admin_profile=_AdminProfile(db),
                 misses=_Misses(db), following=_Following(services), ifaces=_Ifaces(services), gate=_Gate(),
                 missing_threshold=int(config.MISSING_SWEEPS_THRESHOLD))
