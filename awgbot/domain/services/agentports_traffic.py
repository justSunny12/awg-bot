"""
agentports_traffic.py — порты модуля трафика агента над прежним слоем.

Хост (дамп пиров, таблица учёта трафика через шлюзы) — прежними фасадами
`infra/awg`, `infra/rfacct`: у гостевого экземпляра они идут путём зоны, и
подмены тестов на них действуют. Устройства, профили, переезд, линки и
причины блокировки — методами `Services`: каждый вызов — через экземпляр, так
что подмена метода на экземпляре видна и модулю. Сосед переехал — его порт
отсюда уходит, сборка отдаёт модулю его договор.
"""
from __future__ import annotations

import logging

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.agent.enums import ActivationStatus, FriendStatus
from awgbot.agent.traffic.ops import Conf, Dev, Peer, Ports, Prof
from awgbot.common import config, settings
from awgbot.domain.services.traffic import bonus
from awgbot.infra import awg, rfacct
from awgbot.infra.db.traffic import DbJournal
from awgbot.util import probenet

log = logging.getLogger("awgbot.services")

# причина модуля → бит прежней маски (у профиля и устройства позиции совпадают)
_DEVICE_BITS = {"traffic_device": DeviceBlock.TRAFFIC_USER, "traffic_profile": DeviceBlock.TRAFFIC_CLIENT}
_PROFILE_BITS = {"traffic_profile": ClientBlock.TRAFFIC_CLIENT}


def admin_tg() -> int:
    """Администратор установки — пока числом окружения: профиль администратора
    по трафику не закрывается, и ему же идут уведомления о чужих пределах."""
    return config.ADMIN_ID


def conf() -> Conf:
    """Настройки модуля — при каждом вызове: правка из чата действует сразу."""
    return Conf(warn_percent=settings.get_int("limits.traffic_warn_percent", 80),
                bonus=settings.get(bonus.SETTING, bonus.DEFAULT),
                tell_bonus=settings.get_bool("notifications.client_events.bonus", True),
                tell_over=settings.get_bool("notifications.client_events.over_limit", True),
                online_seconds=settings.get_int("app.online_handshake_seconds", 300))


def _dev(d) -> Dev:
    # держатель, которому есть кому сказать: прежний «активный друг» с Telegram
    holder = d.holder_client_id if d.friend_status == FriendStatus.ACTIVE and d.friend_tg_id else None
    return Dev(device=d.id, profile=d.client_id, public_key=d.public_key, twin_of=d.twin_of,
               gateway=bool(d.is_gateway), holder=holder, last_handshake=d.last_handshake)


class _Host:
    def __init__(self, services) -> None:
        self._s = services

    def peers(self) -> list[Peer]:
        """Все интерфейсы устройств и переезда. Правило зондов кворума — по
        подсетям пользователей интерфейса (строки Address), один раз на
        интерфейс; конфиг не прочитан — правило действует (адрес блока без
        подсети в нём — не устройство)."""
        peers: dict[str, Peer] = {}
        for raw in self._s._migration_ifaces():
            name = awg.iface_of(raw)
            try:
                dump = awg.show_dump(name)
            except awg.AwgError as e:
                log.warning("poll_traffic: %s не опрошен: %s", name, e)
                continue
            try:
                rule = probenet.rule_on(probenet.user_nets(awg.iface_addrs(name)))
            except awg.AwgError:
                rule = True
            for p in dump:
                peers[p["public_key"]] = Peer(
                    public_key=p["public_key"], rx=p["rx"], tx=p["tx"], last_handshake=p["last_handshake"],
                    probe=rule and probenet.in_block(str(p.get("allowed_ips") or "")))
        return list(peers.values())

    def rf_read(self):
        try:
            return rfacct.read(), ""
        except rfacct.AcctError as e:
            return None, str(e)

    def rf_sync(self, state, links, devices, pair_peer4) -> str:
        try:
            rfacct.sync(state, links, [n for n, _i in config.routing_client_subnets()], devices, pair_peer4)
        except rfacct.AcctError as e:
            return str(e)
        return ""

    def rf_names(self, device: int) -> tuple[str, str]:
        return rfacct.counter_names(device)

    def boot_id(self) -> str:
        from awgbot.domain import gwsnapshot
        return gwsnapshot.boot_id()


class _Devices:
    def __init__(self, services) -> None:
        self._s = services

    def all(self) -> list[Dev]:
        return [_dev(d) for d in self._s.db.list_all_devices()]

    def of_profile(self, profile: int, all_rows: bool) -> list[Dev]:
        return [_dev(d) for d in self._s.db.list_devices(profile, all_rows=all_rows)]

    def pair(self, device: int) -> list[Dev]:
        dev = self._s.db.get_device(device)
        return [] if dev is None else [_dev(d) for d in self._s._device_pair(dev)]

    def rf_devices(self) -> list[tuple[int, str]]:
        return self._s.db.rf_acct_devices()

    def handshakes_put(self, rows: list[tuple[int, int]]) -> None:
        for device, value in rows:
            self._s.db.update_device_fields(device, last_handshake=value)


class _Migration:
    def __init__(self, services) -> None:
        self._s = services

    def running(self) -> bool:
        return self._s.migration_running()

    def first_handshake(self, device: int, value: int) -> bool:
        return self._s.db.claim_first_handshake(device, value)


class _Links:
    def __init__(self, services) -> None:
        self._s = services

    def rf_links(self) -> list[str]:
        return self._s.rf_links()

    def pair_peer4(self) -> str:
        return self._s._rf_pair_peer4()

    def rf_on(self) -> bool:
        """Условие показа строк трафика через шлюзы; самопроверка обвязки в него не
        входит: сломанная обвязка — ровно тот случай, когда видеть «0 ГБ» полезно."""
        return self._s.routing_provisioned() and settings.get_bool("app.routing.enabled", False)


class _Profiles:
    def __init__(self, services) -> None:
        self._s = services

    @staticmethod
    def _prof(c) -> Prof:
        return Prof(profile=c.id, active=c.activation_status == ActivationStatus.ACTIVE, admin=c.tg_id == admin_tg())

    def get(self, profile: int) -> Prof | None:
        c = self._s.db.get_client(profile)
        return None if c is None else self._prof(c)

    def owners(self) -> list[Prof]:
        return [self._prof(c) for c in self._s.db.list_clients(include_service=False)]


class _Blocks:
    """Причины — прежними битами, с двойником переезда; доступ в ядре — по итогу маски."""

    def __init__(self, services) -> None:
        self._s = services

    def device_put(self, device: int, reason: str, on: bool) -> bool:
        bit = _DEVICE_BITS[reason]
        dev = self._s.db.get_device(device)
        if dev is None or bool(int(dev.block_reason) & int(bit)) == on or (on and dev.is_gateway):
            return False
        (self._s._device_set_block if on else self._s._device_clear_block)(device, bit)
        return True

    def profile_put(self, profile: int, reason: str, on: bool) -> bool:
        bit = _PROFILE_BITS[reason]
        c = self._s.db.get_client(profile)
        if c is None or bool(int(c.block_reason) & int(bit)) == on:
            return False
        (self._s._client_set_block if on else self._s._client_clear_block)(profile, bit)
        return True


def ports(services) -> Ports:
    return Ports(host=_Host(services), devices=_Devices(services), migration=_Migration(services),
                 links=_Links(services), profiles=_Profiles(services), blocks=_Blocks(services),
                 journal=DbJournal(services.db), conf=conf)
