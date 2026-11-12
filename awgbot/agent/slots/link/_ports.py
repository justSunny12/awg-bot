"""_ports.py — что слотам сервера (линк, пометка, смена ключей, адреса в туннеле,
VPN-транзит, бот шлюза) нужно от соседей, которые ещё в прежнем слое.

Порты общие у шести пакетов модуля (`link`, `mark`, `rekey`, `lanmap`, `peers`,
`token`): строки слотов и устройств (`Rows`), хост — фасады службы хоста и
файлы линка (`Host`), пространство адресов в туннеле (`Lan`), настройки
установки (`Setup`), соседние области (`Neighbors`) и шаги самих слотов,
которые прежний слой даёт подменить на своём экземпляре (`Hooks`).

Каждая операция — ровно то, что зовёт тело; настройки и подмены читаются в
момент вызова. Переедут соседи — порт заменится их договором в сборке. Строки
слотов и устройств — прежние объекты строк.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, ContextManager, Protocol, Sequence

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.link._neighbors import Hooks, Neighbors
from awgbot.agent.slots.link.live import Live

log = logging.getLogger("awgbot.services")             # журнал прежних миксинов линка — тот же

Rec = dict[str, Any]


class HostError(Exception):
    """Обвязка маршрута слота на хосте отказала (политика, таблица, самопроверка):
    тело пишет это в журнал и идёт дальше. Текст — слова отказа обвязки."""


class HostUnavailable(HostError):
    """Обвязки маршрута на хосте нет вовсе (нет nft): таблицы нет — не ошибка."""


class ScriptError(Exception):
    """Скрипт линка слота отказал или служба хоста не исполнила его. Текст — прежние слова."""


def refuse(text: str, why: str, **data: object) -> ServiceError:
    """Отказ словами для прежних мест и причиной договора (`why`, `data`) для операций
    модуля: класс — тот же, что бросало прежнее тело."""
    e = ServiceError(text)
    setattr(e, "why", why)
    setattr(e, "data", dict(data))
    return e


class Lock(Protocol):
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool: ...

    def release(self) -> None: ...


class Rows(Protocol):
    """Строки слотов (`gateways`) и устройств — прежние объекты строк."""

    def gateways(self) -> Sequence[Any]: ...

    def gateway(self, slot: int) -> Any: ...

    def gateway_by_device(self, device: int) -> Any: ...

    def gateway_add(self, device: int, link_if: str, port: int, cidr: str, *, slot_id: int) -> Any: ...

    def gateway_update(self, slot: int, **fields: Any) -> None: ...

    def gateway_set_preferred(self, slot: int | None) -> None: ...

    def gateway_delete(self, slot: int) -> None: ...

    def get_device(self, device: int) -> Any: ...

    def get_device_by_pubkey(self, pub: str) -> Any: ...

    def list_devices(self, profile: int) -> Sequence[Any]: ...

    def admin_device_addresses(self, admin: int) -> Sequence[str]: ...

    def device_names_by_address(self, addrs: list[str]) -> dict[str, str]: ...

    def archived_device_names_by_address(self, addrs: list[str]) -> dict[str, str]: ...


class Host(Protocol):
    """Фасады службы хоста и файлы линка. Отказы, которые тело ловит, — `HostError`
    и `ScriptError`; отказы, которые уходят вызывающему, — исключением фасада как есть."""

    def link_script(self, mode: str, env: Rec | None) -> None:
        """Режим скрипта линка слота; отказ — `ScriptError` со словами."""

    def read_server_params(self) -> Rec:
        """Параметры интерфейса AWG сервера; не прочитан — любое исключение."""

    def switch_lock(self) -> Lock: ...

    def mutation_lock(self) -> ContextManager[Any]: ...

    def switch_active(self, link_if: str) -> None: ...

    def peer_endpoint(self, link_if: str) -> str | None:
        """Внешний адрес пира линка; отказ — `HostError`."""

    def ping_peer(self, link_if: str) -> float | None: ...

    def handshake_age(self, link_if: str) -> int | None: ...

    def ensure_policy(self, *args: Any) -> None: ...

    def drop_slot_policy(self, slot: int, link_if: str) -> None:
        """Отказ — `HostError`."""

    def invalidate_self_check(self) -> None:
        """Отказ — `HostError`."""

    def ensure_slot_policy(self, slot: int, link_if: str, via: Any) -> None:
        """Отказ — `HostError`."""

    def ensure_mss_clamp(self, link_if: str) -> None:
        """Отказ — `HostError`."""

    def lanmap_entry(self, slot: int, link_if: str, real: str, twin: str) -> Any: ...

    def lanmap_render(self, entries: list[Any], space: str, prefixes: dict[int, str]) -> str: ...

    def lanmap_put(self, entries: list[Any], space: str, prefixes: dict[int, str]) -> bool:
        """Отказ — `HostError`; обвязки нет — `HostUnavailable`."""

    def lanmap_present(self) -> bool:
        """Отказ — `HostError`."""

    def lanmap_table(self) -> str: ...

    def lanmap_log_prefix(self) -> str: ...

    def slot_mark(self, slot: int) -> int: ...

    def dns_intercept_addr(self) -> str: ...

    def admin_dns_addr(self) -> str: ...

    def resolver_private(self, addr: str) -> bool: ...

    def resolver_installed(self) -> bool: ...

    def nft_enabled(self) -> bool: ...

    def link_conf_exists(self, link_if: str) -> bool:
        """Конфиг линка на стороне сервера есть."""

    def link_up(self, link_if: str) -> bool:
        """Интерфейс линка поднят."""

    def link_conf_params(self, link_if: str) -> tuple[int, str]:
        """(порт, подсеть) живого конфига линка."""

    def link_pubs(self, link_if: str) -> tuple[str, str]:
        """(открытый ключ шлюзовой стороны, открытый ключ сервера) линка."""

    def dns_for(self, iface: str) -> tuple[str, str]: ...

    def uplink_conf(self, conf: str) -> str:
        """Конфиг устройства — в форме аплинка машины-шлюза."""

    def sign_verify(self, privkey: str, token: str) -> Rec:
        """Проверка подписи claim ключом линка; не та — `ValueError`."""

    def channel_key(self, privkey: str) -> bytes: ...

    def jitter(self, base: float, frac: float) -> float: ...


class Lan(Protocol):
    """Пространство адресов в туннеле локальных сетей шлюзов — прежние функции как есть."""

    def max_slots(self) -> int: ...

    def space(self) -> Any: ...

    def too_wide(self, net: Any) -> bool: ...

    def in_space(self, net: Any, *space: Any) -> bool: ...

    def twin_clash(self, slot: int, net: Any, kept: list[str], *space: Any) -> str: ...

    def twin_net(self, slot: int, net: Any, *space: Any) -> Any: ...

    def twin_addr(self, slot: int, addr: Any) -> Any: ...

    def slot_prefix(self, slot: int, *space: Any) -> Any: ...

    def space_problem(self, space: Any, clients: list[str], links: list[str], admin_dns: str,
                      intercept: str) -> str: ...


class Setup(Protocol):
    """Настройки установки — читаются при каждом обращении."""

    def admin_id(self) -> int: ...

    def gw_interface(self) -> str: ...

    def gateways_max(self) -> int: ...

    def link_ports(self) -> Sequence[int]: ...

    def link_cidrs(self) -> Sequence[str]: ...

    def routing_enabled(self) -> bool: ...

    def fwmark(self) -> int: ...

    def client_subnets(self) -> Sequence[tuple[str, str]]: ...

    def keepalive(self) -> str:
        """Keepalive линка строкой — тем же значением, что у пиров устройств."""

    def own_host(self) -> str: ...

    def server_token(self) -> str: ...

    def smb_tunnel(self) -> bool: ...

    def smb_tunnel_off(self) -> None: ...

    def routing_off(self) -> None: ...


@dataclass(frozen=True)
class Ports:
    rows: Rows
    host: Host
    lan: Lan
    setup: Setup
    nb: Neighbors
    h: Hooks
    live: Live | None = None                             # память процесса — одна на экземпляр прежнего слоя
