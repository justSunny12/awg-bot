"""_ports.py — что SSH-доступу шлюза нужно от прежнего слоя.

Общие порты хоста (память процесса на объекте сервисов, база, фабрика проверок) —
из `agent/gw/host/_ports.py`. Здесь — фасады хоста, которые зовёт тело: sshd
(порты, владелец конфига, смена порта), разбор и резолв адресов, файл и таблица
обвязки (`infra/gwguard`); и шаг, который прежний слой даёт подменить на своём
экземпляре, — перевыставление обвязки под замком применения. Исключения фасадов
отдаются телу как есть (`Sshd.Error`, `Guard.Error`): тела ловят их там же, где
ловили, непойманное уходит вызывающему тем же классом.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol

from awgbot.agent.gw.host._ports import Check, Kinds, Memory, Rec, StateDb

__all__ = ["Check", "Fact", "Guard", "Hooks", "Kinds", "Memory", "Nft", "Owner", "Ports", "Rec", "Sshd", "StateDb"]


class Owner(Protocol):
    """Кто владеет sshd_config: `kind` пусто — никто (правит бот); ложен, когда владельца нет."""
    kind: str
    where: str
    port: int | None
    detail: str
    files: list[str]

    def __bool__(self) -> bool: ...


class Sshd(Protocol):
    """Фасад sshd (`infra/sshd`): чтения и правка — через службу хоста."""

    @property
    def Error(self) -> type[Exception]: ...

    def valid_port(self, port: int) -> bool: ...
    def listening_ports(self) -> list[int]: ...
    def effective_ports(self) -> list[int]: ...
    def owner(self) -> Owner: ...
    def no_owner(self) -> Owner:
        """«Владельца нет» — то, что экран показывает, когда владельца не узнать."""
    def omv_firewall_rules(self) -> int: ...
    def port_busy(self, port: int) -> str: ...
    def set_port(self, port: int) -> list[str]: ...


class Nft(Protocol):
    """Разбор и резолв адресов списка (`infra/nftguard`) и признак ufw."""

    def ufw_active(self) -> bool: ...
    def resolve_allow(self, entries: Iterable[str]) -> tuple[list[str], list[str], list[str]]: ...
    def classify(self, token: str) -> tuple[str, str]:
        """(вид: «4», «6», «host»; нормальная запись); не адрес и не имя — `ValueError`."""


class Guard(Protocol):
    """Файл `firewall.env` и таблица обвязки шлюза (`infra/gwguard`)."""

    @property
    def Error(self) -> type[Exception]: ...

    def read_env(self) -> dict[str, str]: ...
    def write_env(self, **fields: str) -> object: ...
    def read_extra(self) -> list[str]: ...
    def table_info(self) -> Rec | None: ...
    def set_sync(self, name: str, desired: set[str], info: Rec | None = None) -> bool: ...
    def server_host(self) -> str: ...
    def lan_nets(self) -> list[str]: ...
    def unit_admin_ips(self) -> list[str]: ...
    def collapse(self, entries: Iterable[str]) -> list[str]: ...
    def overlaps(self, entry: str, others: Iterable[str]) -> str: ...
    def plumbing_installed(self) -> bool: ...
    def is_timeout(self, got: tuple[bool, str]) -> bool:
        """Итог реассерта (как его отдал `reassert_guarded`) — срок: юнит ещё работает.
        Узнаётся по коду итога, не по его словам."""


class Hooks(Protocol):
    """Шаг, который прежний слой даёт подменить на своём экземпляре: перевыставить
    обвязку под замком применения без ожидания (не поверх юнита в activating)."""

    def reassert_guarded(self, why: str) -> tuple[bool, str]: ...


@dataclass(frozen=True)
class Ports:
    hooks: Hooks
    db: StateDb
    mem: Memory
    kinds: Kinds
    sshd: Sshd
    nft: Nft
    guard: Guard


Fact = tuple[int | None, list[int]]                   # (порт sshd | None — не запущен, все его порты)
