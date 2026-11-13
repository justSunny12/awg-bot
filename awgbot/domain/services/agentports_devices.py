"""
agentports_devices.py — порты модуля устройств агента над прежним слоем.

Пиры и ключи — прежним фасадом службы хоста `infra/awg`: у гостевого
экземпляра он идёт путём зоны, и подмены тестов на нём действуют (каждый вызов
— по имени модуля в момент вызова). Запись устройства со строкой счётчиков,
слоты шлюзов, переезд, доступ через шлюзы и отказ записи в следовании — методами
`Services` и его базы. Сосед переехал — его порт отсюда уходит.

Кто как назвался. Код передачи предъявляют из Telegram; имя аккаунта прежний
слой знает из сообщения раньше, чем идентичность заведёт привязку, — он
называет его модулю на время вызова (`naming`), как называет актора (`acting`).
"""
from __future__ import annotations

import contextlib
import contextvars
import sqlite3
from typing import Iterator

from awgbot.agent.devices.ops import Pool, Ports, Refused, Taken
from awgbot.common import config
from awgbot.domain.services import agentports_reserve
from awgbot.infra import awg

_naming: contextvars.ContextVar[str] = contextvars.ContextVar("awgbot_legacy_naming", default="")


@contextlib.contextmanager
def naming(label: str) -> Iterator[None]:
    """Вызовы модуля внутри — от человека, назвавшегося у поставщика `label`."""
    token = _naming.set(label or "")
    try:
        yield
    finally:
        _naming.reset(token)


def unknown_name(address: str) -> str:
    """Имя записи пира, которого сервер не заводил: его видит администратор в
    списке устройств без профиля."""
    return f"Неизвестный пир {address}"


def pool() -> Pool:
    """Пул адресов основного интерфейса — при каждом добавлении."""
    return Pool(prefix=config.SUBNET_PREFIX, start=int(config.IP_HOST_START), end=int(config.IP_HOST_END))


class _Host:
    def keypair(self):
        return awg.gen_keypair()

    def psk(self):
        return awg.read_server_params()["psk"]

    def occupied(self):
        return set(awg.read_occupied_ips())

    def iface(self, raw: str) -> str:
        return awg.iface_of(raw)

    def peer_add(self, public_key, preshared_key, address, iface=None) -> None:
        try:
            if iface is None:
                awg.add_peer(public_key, preshared_key, address)
            else:
                awg.add_peer(public_key, preshared_key, address, iface=iface)
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def peer_remove(self, public_key, iface) -> None:
        try:
            awg.remove_peer(public_key, iface=iface)
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def block(self, address) -> None:
        try:
            awg.block_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e

    def unblock(self, address) -> None:
        try:
            awg.unblock_ip(address)
        except awg.AwgError as e:
            raise Refused(str(e)) from e


class _Mutations:
    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        with awg.mutation_lock:
            yield


class _Rows:
    def __init__(self, services) -> None:
        self._s = services

    def new(self, profile, name, public_key, preshared_key, address, private_key, iface, blocked=0) -> int:
        try:
            return self._s.db.create_device(profile, name, public_key, preshared_key, address,
                                            private_key=private_key, iface=iface, block_reason=int(blocked))
        except sqlite3.IntegrityError as e:
            refused = agentports_reserve.of(self._s).refusal(str(e))
            raise Taken(str(e), agentports_reserve.refusal_error(refused)) from e

    def drop(self, device, reason) -> None:
        self._s.db.delete_device(device, archive_reason=reason)

    def rebase(self, device) -> None:
        self._s.db.set_samples([(int(device), 0, 0)])


class _Gateways:
    def __init__(self, services) -> None:
        self._s = services

    def devices(self) -> set[int]:
        return {int(g.device_id) for g in self._s.db.gateways()}

    def trusted(self) -> set[str]:
        f = getattr(self._s, "gateway_trusted_ips", None)
        return set(f()) if f is not None else set()


class _Migration:
    def __init__(self, services) -> None:
        self._s = services

    def running(self) -> bool:
        return bool(self._s.migration_running())

    def visible(self) -> bool:
        return bool(self._s.db.migration_visibility_running())

    def restart_pending(self) -> bool:
        f = getattr(self._s, "migration_restart_pending", None)
        return bool(f and f())

    def twin(self, device: int) -> int:
        return int(self._s.agent.migration.birth_twin(device))


class _Routing:
    def __init__(self, services) -> None:
        self._s = services

    def sync(self) -> None:
        self._s.reconcile_routing()


def ports(services) -> Ports:
    return Ports(host=_Host(), mutations=_Mutations(), rows=_Rows(services), gateways=_Gateways(services),
                 migration=_Migration(services), routing=_Routing(services), pool=pool, unknown=unknown_name,
                 naming=_naming.get, admin_added=lambda: services._admin_device_added())
