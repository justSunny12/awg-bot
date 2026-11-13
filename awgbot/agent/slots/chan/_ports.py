"""_ports.py — что каналу конфигурации слотов нужно от соседей, которые ещё в прежнем слое.

Каждая операция — ровно то, что зовёт тело; переедут соседи (строки слотов и
линк, устройства, почта, резерв, резервные копии, хост) — порт заменится их
договором в сборке. Набор обновлений уже модуль агента: его порт исполняет он сам. Строки слотов и устройств — прежние объекты строк: тело
читает у них только названные здесь поля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol, Sequence

Rec = dict[str, Any]


class DnsError(Exception):
    """Служба хоста отказала резолверу администратора; текст — её слова."""


class Gw(Protocol):
    """Строка слота."""
    @property
    def id(self) -> int: ...
    @property
    def device_id(self) -> int: ...
    @property
    def link_if(self) -> str: ...
    @property
    def link_port(self) -> int: ...
    @property
    def link_cidr(self) -> str: ...
    @property
    def lan_mode(self) -> bool: ...
    @property
    def lan_subnets(self) -> Any: ...


class Dev(Protocol):
    """Строка устройства."""
    @property
    def id(self) -> int: ...
    @property
    def public_key(self) -> str: ...
    @property
    def twin_of(self) -> int | None: ...
    @property
    def last_handshake(self) -> Any: ...


class Account(Protocol):
    """Ящик почты установки."""
    @property
    def login(self) -> str: ...
    @property
    def password(self) -> str: ...
    @property
    def imap_host(self) -> str: ...
    @property
    def imap_port(self) -> int: ...
    @property
    def smtp_host(self) -> str: ...
    @property
    def smtp_port(self) -> int: ...


class Slots(Protocol):
    """Строки слотов, устройства и остальной модуль слотов, пока они в прежнем слое."""

    def gateway(self, slot: int) -> Gw | None: ...

    def gateways(self) -> Sequence[Gw]: ...

    def device(self, device: int) -> Dev | None: ...

    def twin(self, device: int) -> Dev | None:
        """Двойник устройства в окне переезда профилей; нет — `None`."""

    def lan_env(self, gw: Gw) -> Rec:
        """Ключи локальной сети слота для документа: LAN_MODE, LAN_SUBNETS, RESOLVER, PEER_LAN_NETS."""

    def ssh_allow(self) -> Sequence[str]:
        """Адреса устройств администратора."""

    def uplink_conf(self, dev: Dev) -> str:
        """Конфиг устройства-шлюза в форме для шлюза; не собран — исключение."""

    def bot_token(self, slot: int) -> str | None: ...

    def token_pushed(self, slot: int, token: str) -> bool:
        """Токен бота шлюза введён аварийной кнопкой и едет разделом документа."""

    def bot_off(self, slot: int) -> bool:
        """Администратор решил: шлюз слота — без бота."""

    def bot_identity(self, slot: int) -> Any: ...

    def display(self, gw: Gw) -> str:
        """Имя слота для текстов."""

    def link(self, gw: Gw) -> str:
        """Имя слота ссылкой на его карточку."""

    def peer_nets(self, slot: int) -> list[str]:
        """Подсети соседей, которые сервер выдаёт слоту."""

    def twinned(self, gw: Gw, items: list[Rec]) -> list[Rec]:
        """Записи сети слота — в адресах в туннеле его сети."""

    def claim(self, token: str) -> Any:
        """Пометка устройства по токену канала; отказ — `ValueError` или `ServiceError`."""

    def firewall_refresh(self) -> None: ...

    def slot_keys(self, slot: int, *, when: str | None = None, part: str | None = None) -> list[str]:
        """Ключи слота по реестру слотовых ключей с пометками `when` и частью `part`."""

    def channel_touch(self) -> None:
        """Доставка документов шлюзам сейчас, а не на ближайшей сверке."""


class Mail(Protocol):
    def account(self) -> Account | None: ...


class Identity(Protocol):
    """Кто администратор сервера — словами идентичности."""

    def admin_descriptor(self) -> list[Rec] | None:
        """Привязки администратора, которые называются между хостами, записями описателя `{"p", "s"[, "h"]}`,
        основная первой; `None` — администратора ещё нет."""


class Reserve(Protocol):
    """Пара серверов: разделы документа и взгляд шлюза в кворуме. Есть ли они у
    установки — `Hooks.has`."""

    def snapshot_in(self, slot: int, quo: Any) -> None: ...

    def address_seen(self, gateway: Rec, seen: str, own: str) -> None:
        """Шлюз `gateway` (`{id, name}`) дошёл до сервера по адресу `seen`, а собственный адрес
        сервера — `own`: слово администратору, один раз на адрес. Резерва у установки нет — ничего."""

    def section(self, gw: Gw) -> Rec | None: ...

    def quorum(self, gw: Gw) -> Rec | None: ...


class Backups(Protocol):
    def event(self, kind: str, slot: int | None = None) -> None:
        """Резервная копия по событию `kind` (у слота `slot`)."""


class Updates(Protocol):
    """Набор обновлений: его состояние шлюза слота ведёт модуль обновлений своим
    хранилищем — канал его ключ не трогает, а просит забыть."""

    def forget(self, slot: int) -> None:
        """Забыть состояние обновления шлюза слота (команда набора прежнего устройства)."""


class Host(Protocol):
    """Хост: файлы линка, адрес и имя сервера, проверки сторонней криптографией,
    линк, сеть наружу, файл фидов."""

    def link_source(self, link_if: str) -> str:
        """Текст шлюзовой стороны линка (`/root/gw-<линк>.conf`); не прочитан — `OSError`."""

    def live_port(self, gw: Gw) -> int:
        """Порт линка из живого конфига сервера; не прочитан — порт строки слота."""

    def own_host(self) -> str:
        """Собственный адрес сервера; не задан — пусто."""

    def own_ip(self) -> str:
        """Собственный адрес сервера адресом IPv4: записан адрес — он, имя — разрешённое; не задан
        или не разрешилось — пусто («не узнать», а не «адреса нет»)."""

    def hostname(self) -> str:
        """Имя хоста; не узнать — `OSError`."""

    def channel_port(self) -> int: ...

    def sent_at(self, ts: Any) -> str:
        """Время отправки сообщения по часам шлюза строкой хранения (unix-число
        конверта; не число — как пришло, до 40 знаков; не разобрать — пусто)."""

    def check_uplink(self, value: Rec) -> None:
        """Та же проверка раздела uplink, что делает шлюз; отказ — `CfgError`."""

    def handshake_age(self, link_if: str) -> int | None: ...

    def fetch(self, url: str) -> tuple[str | None, str, int]:
        """(тело, ошибка, код) запроса наружу; тело `None` — не получено."""

    def awg_generation(self) -> Any: ...

    def jitter(self, seconds: float) -> float: ...

    def feeds(self) -> Rec:
        """Фиды из файла; нет или без отпечатка — пусто."""

    def feeds_stamp(self) -> tuple[int, int, int] | None:
        """(время изменения, inode, размер) файла фидов; нет — `None`."""

    def feeds_write(self, text: str) -> None:
        """Записать файл фидов через временный; отказ — `OSError`."""


class Dns(Protocol):
    """Резолвер администратора, резолвер пользователей и фильтр снаружи — служба хоста.
    Отказ службы хоста резолверу администратора — `DnsError` с её словами."""

    def admin_installed(self) -> bool: ...

    def admin_serving(self) -> bool: ...

    def admin_ensure(self, addr: str) -> None: ...

    def admin_records(self, items: list[Rec], nets: list[str], feed: str) -> None: ...

    def intercept_refresh(self) -> bool: ...

    def admin_probe(self) -> bool: ...

    def admin_addr(self) -> str: ...

    def resolver_installed(self) -> bool: ...

    def resolver_addrs(self) -> Sequence[str]: ...

    def filter_on(self) -> bool:
        """Фильтр снаружи включён."""

    def tunnel_nets(self) -> Sequence[str]: ...


class Site(Protocol):
    """Настройки установки — при каждом обращении, как записаны (приводит тело)."""

    def subnet_cidr(self) -> Any: ...

    def keepalive(self) -> Any: ...

    def lists_refresh_hours(self) -> Any: ...

    def smb_on(self) -> Any: ...

    def smb_set(self, on: bool) -> None:
        """Записать тумблер; отказ записи — исключение `settings_error`, тумблер прежний."""

    @property
    def settings_error(self) -> type[Exception]:
        """Отказ записи настроек — тип исключения, как его бросает запись."""

    def server_host(self) -> str: ...

    def admin_id(self) -> int: ...

    def routing_enabled(self) -> bool: ...

    def smb_fail_pause(self) -> float:
        """Сколько секунд тот же файл записей не пробуется снова после отказа."""

    def guest(self) -> bool:
        """Это гостевой экземпляр второго сервера."""

    def on_host_change(self, changed: Callable[[], None]) -> None:
        """Звать `changed` после каждой правки адреса сервера в настройках (собственного адреса и
        адреса для пользователей) — и файлом, и операцией записи; то же значение — не правка."""


class Hooks(Protocol):
    """Шаги тела, которые прежний слой даёт подменить на своём экземпляре: тело зовёт
    их через этот порт, а прежний метод с тем же именем — тело модуля напрямую."""

    def has(self, name: str) -> bool:
        """У установки есть метод `name` (резерв, резервные копии, сессии канала)."""

    def session(self, slot: int) -> Rec: ...

    def snapshot(self, slot: int) -> Rec: ...

    def agent_caps(self, slot: int) -> list[str]: ...

    def env(self, gw: Gw) -> Rec: ...

    def link_conf(self, gw: Gw, env: Rec) -> str: ...

    def link_error(self, slot: int) -> str: ...

    def mail(self) -> Rec | None: ...

    def smb_items(self) -> list[Rec]: ...

    def smb_sync(self, force: bool = False) -> bool: ...

    def silence_put(self, value: str) -> None:
        """Отметка «резолвер администратора молчал прошлый тик» — запись."""


@dataclass(frozen=True)
class Ports:
    slots: Slots
    mail: Mail
    reserve: Reserve
    backups: Backups
    host: Host
    dns: Dns
    site: Site
    hooks: Hooks
    updates: Updates
    identity: Identity | None = None                    # сборка без агента (эталоны провода) его не называет
