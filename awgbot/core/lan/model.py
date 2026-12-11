"""model.py — типы договора модуля lan: помощники локальной сети шлюза.

Помощников три, их кладёт скрипт обвязки шлюза: списки VPN-транзита, свои списки
доменов, записи сервисов соседних сетей для резолвера шлюза. Пути помощников, каталог
фидов и файлы, которые помощник читает, — закрытое службы хоста. Привязка своего
резолвера шлюза к адресам — фактами (`ResolverBind`), без вердикта.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.dns.model import MAX_PEER, NETS, SmbService
from awgbot.proto.types import Addr4, Max, Min, Moment, Net4, Seconds

DOMAINS: Final = 500                     # доменов в одном вызове — как в каноне своих списков у агента
DOMAIN: Final = 253                      # знаков в домене
FEED_MAX: Final = 64 << 20               # байт одного фида
LISTS_S: Final = 600                     # с — задание `lanlists`
DOMAIN_S: Final = 150                    # с — задания `landomain`, `lansvc`
FILL_S: Final = 1800                     # с — задание `lanfill`
LISTENERS: Final = 64                    # слушателей порта 53 в ответе (своих и чужих — каждых)
PROC: Final = 32                         # знаков в имени процесса-слушателя
Domain = Annotated[str, Min(1), Max(DOMAIN)]     # форму (знаки домена, не с дефиса) проверяет служба хоста
DomainCmd = Literal["add", "ru", "del"]          # в туннель, напрямую, убрать
FeedName = Literal["domains.lst", "nets.lst"]    # фиды, которые привозит канал линка
ListsSource = Literal["channel", "net"]          # фиды взяты из каталога (привёз канал) или скачаны
OwnSet = Literal["vpn", "ru"]
# что помощник сделал с одним названным доменом
DomainOutcome = Literal["added", "removed", "present", "absent", "not_domain", "server"]
OwnPrint = Annotated[str, Min(64), Max(64)]      # sha256 обоих файлов своих списков, hex
ListsHow = Literal["done"]
DomainHow = Literal["done", "same"]              # same — списки (записи) не изменились


@dataclass(frozen=True)
class DomainItem:
    domain: Domain
    outcome: DomainOutcome


@dataclass(frozen=True)
class DomainFill:
    """Сколько адресов домена легло в набор сразу."""
    domain: Domain
    set: OwnSet
    addrs: Annotated[int, Min(0)]


@dataclass(frozen=True)
class DomainEdit:
    """Итог правки своих списков: что стало с каждым названным доменом, сколько теперь в
    списках и что легло в наборы."""
    items: Annotated[tuple[DomainItem, ...], Max(DOMAINS)]
    vpn: Annotated[int, Min(0)]
    ru: Annotated[int, Min(0)]
    filled: Annotated[tuple[DomainFill, ...], Max(DOMAINS)]
    changed: bool                                  # списки переписаны (нет — «без изменений»)


@dataclass(frozen=True)
class OwnLists:
    """Свои списки целиком."""
    vpn: Annotated[tuple[Domain, ...], Max(DOMAINS)]
    ru: Annotated[tuple[Domain, ...], Max(DOMAINS)]


@dataclass(frozen=True)
class OwnFiles:
    """Файлы своих списков: отпечаток обоих (sha256 hex; файла нет или он не прочитан — «-» на его месте) и есть ли
    каждый файл — «в туннель» (`vpn`) и «напрямую» (`ru`). Нет файла — `False`: отсутствие файла не значит «записи
    удалены» (обвязка VPN-транзита ещё не встала или выключена); файл есть, а не прочитан, — `True` при «-» в
    отпечатке."""
    digest: OwnPrint
    vpn: bool
    ru: bool


@dataclass(frozen=True)
class ListsState:
    """Списки локальной сети со слов хоста."""
    updated_at: Moment | None                      # когда помощник списков отработал в последний раз
    domains: Annotated[int, Min(0)]
    nets: Annotated[int, Min(0)]
    ok: bool                                       # последний прогон удался целиком
    source: ListsSource | None
    own_vpn: Annotated[int, Min(0)]                # записей в своих списках (по файлам резолвера)
    own_ru: Annotated[int, Min(0)]
    own_sync: bool                                 # помощник своих списков умеет полный список
    lists_helper: bool                             # помощник списков VPN-транзита есть на диске (нет — обновлять нечем)


@dataclass(frozen=True)
class Listener:
    """Чужой слушатель порта 53 (UDP): адрес (на всех адресах — `0.0.0.0`) и имя процесса (не видно или не по
    форме — `None`)."""
    addr: Addr4
    proc: Annotated[str, Min(1), Max(PROC)] | None


@dataclass(frozen=True)
class ResolverBind:
    """Привязка своего резолвера шлюза (юнит `awg-gw-dns.service`) со слов хоста, без вердикта.

    `active` — юнит запущен (`ActiveState=active`; слово systemd, которого выпуск не знает, — `None`); `own` — адреса IPv4, на которых порт 53 держит главный
    процесс юнита (среди всех держателей сокета); `foreign` — прочие слушатели порта 53 на адресах IPv4. Слушатель
    на `*` — все адреса обоих семейств, он назван `0.0.0.0`; адреса IPv6 (в том числе `[::]`) и системный резолвер
    на 127.0.0.53/54 адресам шлюза не мешают — их в ответе нет. `up_s` — сколько целых секунд юнит запущен
    (`ActiveEnterTimestampMonotonic` против монотонных часов хоста); отметки нет, 0 или она позже «сейчас» — `None`.
    Юнит не запущен или его состояние не узнать — слушатели не читаются, оба перечня пусты, `up_s` — `None`."""
    active: bool | None
    own: Annotated[tuple[Addr4, ...], Max(LISTENERS)]
    foreign: Annotated[tuple[Listener, ...], Max(LISTENERS)]
    up_s: Seconds | None


Services = Annotated[tuple[SmbService, ...], Max(MAX_PEER)]
ServiceNets = Annotated[tuple[Net4, ...], Max(NETS)]

__all__ = ["DOMAINS", "DOMAIN", "FEED_MAX", "LISTS_S", "DOMAIN_S", "FILL_S", "LISTENERS", "PROC", "Listener",
           "ResolverBind", "Domain", "DomainCmd", "FeedName",
           "ListsSource", "OwnSet", "DomainOutcome", "OwnPrint", "ListsHow", "DomainHow", "DomainItem", "DomainFill",
           "DomainEdit", "OwnLists", "OwnFiles", "ListsState", "Services", "ServiceNets", "SmbService"]
