"""_ports.py — что стороне резерва на шлюзе нужно от хоста и соседей.

Сторона хоста — скрипт линка к резерву, зонды кворума, обвязка шлюза (строки
юнита, аплинк), запись у авторитетного сервера зоны, разрешение имени, файлы
состояния: части ничего из этого не импортируют, сборка называет исполнителей.
Сосед — выход агента наружу через линк к резерву, когда аплинк молчит (его такт
идёт в такте наблюдателя).
События — очередь событий сборки.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

__all__ = ["Action", "Dns", "Events", "Files", "Guard", "Link", "Names", "Ports", "Probes", "Rec", "TgVia"]

Rec = dict[str, Any]
# действие для исполнителя гостевого канала: ("guest", вид, тело), ("link", вид, тело), ("push",),
# ("open", [подсети]), ("close",), ("probe", зонд, данные, (адрес, порт)), ("tg", …), ("reresolve", …)
Action = tuple[Any, ...]


class Link(Protocol):
    """Скрипт линка к резерву `awgrsv` и его файл состояния."""

    RsvError: type[Exception]

    def present(self) -> bool: ...
    def up(self, conf_text: str, admin_ips: list[str] | None = None) -> str:
        """Поднять линк по конфигу (до 120 с); отказ — `RsvError`."""
    def remove(self) -> str: ...
    def is_open(self) -> bool:
        """Открыта ли пересылка с линка — из файла состояния скрипта, без его вызова."""
    def counters(self) -> tuple[int, int] | None:
        """(rx, tx) линка; `None` — линка нет или не узнать."""


class Probes(Protocol):
    """Интерфейсы зондов кворума в своём сетевом пространстве."""

    QuoError: type[Exception]

    def standing(self) -> list[str]: ...
    def up(self, name: str, conf_text: str, port: int = 0) -> str:
        """Поднять зонд; ответ со словом `same` — стоял с тем же конфигом."""
    def raised(self, name: str, conf_text: str, port: int = 0) -> bool:
        """Поднять зонд; True — поднят заново, False — стоял с тем же конфигом."""
    def down(self, name: str) -> str: ...
    def wipe(self) -> str: ...
    def port(self) -> int: ...


class Guard(Protocol):
    """Обвязка шлюза: строки юнита и аплинк на живом интерфейсе."""

    def unit_env(self, key: str) -> str: ...
    def unit_env_known(self, key: str) -> str | None:
        """Значение строки юнита; `None` — служба хоста не ответила («не узнать» — не «пусто»)."""
    def uplink_interface(self) -> str: ...
    def handshake_state(self, iface: str) -> tuple[str, int | None]: ...
    def peer_pubkey(self, iface: str) -> str: ...
    def set_peer_endpoint(self, iface: str, pub: str, endpoint: str) -> bool: ...
    def _endpoint_host(self, iface: str) -> str:
        """Хост адреса второй стороны на живом интерфейсе."""
    def peer_state(self, iface: str) -> tuple[str, str, int | None] | None:
        """(ключ, адрес второй стороны «адрес:порт», момент последнего рукопожатия) единственного пира
        интерфейса одним чтением ядра; адреса ядро не знает — пусто, рукопожатия не было — нет.
        `None` — не узнать: интерфейса нет, служба хоста не ответила, пиров не один."""


class Dns(Protocol):
    """Запись у авторитетного сервера зоны — факт без кэшей."""

    DnsError: type[Exception]

    def read_authoritative(self, name: str) -> list[str]: ...
    def read_authoritative_ttl(self, name: str) -> tuple[list[str], int]: ...


class Names(Protocol):
    def resolve4(self, host: str, timeout: float) -> str:
        """Первый IPv4 имени; пусто — не разрешилось за потолок."""


class Files(Protocol):
    """Файл состояния JSON-объектом: чтение словаря и атомарная запись (0600)."""

    def read_dict(self, path: Path) -> Rec: ...
    def write(self, path: Path, obj: Rec) -> None: ...


class TgVia(Protocol):
    """Сосед: выход агента наружу через линк к резерву и повтор перерезолва аплинка."""

    def reserve_tgvia_tick(self, now: float | None = None) -> list[Action]: ...


class Events(Protocol):
    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> object: ...
    def withdraw(self, thread: str) -> int: ...


@dataclass(frozen=True)
class Ports:
    link: Link
    probes: Probes
    guard: Guard
    dns: Dns
    names: Names
    files: Files
    tg_nets: tuple[str, ...]           # сети, куда агент ходит сам: путь наружу, не источники пересылки
    tgvia: TgVia
