"""model.py — типы ответов действий над слотом шлюза: локальные подсети и VPN-транзит, снятие
слота, смена ключей линка, бот шлюза (причины их отказов — с прочими в model.py слотов).

Слова отказов рисует бот по коду и полям; прежний слой строит те же слова из тех же полей
(`agent/slots/mark/_lan.py`), чтобы его экраны и ответы не изменились.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots.model import Name, Rekey, Twin
from awgbot.proto.types import Max, Min, Net4

LAN_SUBNETS_MAX: Final = 64              # подсетей на слот — тот же предел, что проверка документа на шлюзе

# подсети, как их прислал человек одним сообщением: через пробел, запятую или «;»; пусто или «—» — убрать все
LanText = Annotated[str, Max(4096)]

LanWhy = Literal[
    "many",                  # сверх LAN_SUBNETS_MAX подсетей
    "format",                # не похоже на подсеть
    "ipv6",                  # не IPv4
    "public",                # не частная
    "wide",                  # шире /16: в туннеле на шлюз приходится /16
    "host",                  # один адрес, а не подсеть (длиннее /30)
    "reserved",              # внутри служебного пространства адресов в туннеле (`other` — само пространство)
    "overlap",               # пересекается с другой подсетью списка
    "twin",                  # адреса в туннеле пересеклись бы с `other` (`twin` — её, `other_twin` — той)
    "users",                 # подсеть профилей VPN
    "link",                  # подсеть линка
]


@dataclass(frozen=True)
class LanRefused:
    """Подсеть, которую правка не взяла: как её прислали (не длиннее поля) и почему."""
    entry: Annotated[str, Max(64)]
    why: LanWhy
    other: Annotated[str, Max(64)] = ""
    twin: Annotated[str, Max(64)] = ""
    other_twin: Annotated[str, Max(64)] = ""


@dataclass(frozen=True)
class LanPut:
    """Итог правки локальных подсетей: `kept` — весь список слота после правки (пусто — подсети
    убраны), `refused` — что не взято и почему, `twins` — подсети и их адреса в туннеле."""
    kept: list[Net4]
    refused: list[LanRefused]
    twins: list[Twin]


@dataclass(frozen=True)
class Removed:
    """Слот снят: бывшее устройство слота и его имя (`device` — `None`, если устройства уже не было:
    тогда прочие поля пусты), несёт ли теперь трафик другой слот (`active`), и строка токена бота
    снятого шлюза, которую не удалось убрать из файла окружения (`token_var`, `token_path`; пусто —
    убрана или её не было)."""
    device: DeviceId | None
    name: Name
    active: bool
    token_var: Annotated[str, Max(64)]
    token_path: Annotated[str, Max(256)]


@dataclass(frozen=True)
class RekeyStarted:
    """Смена ключей линка начата: стадия и ушло ли предложение шлюзу этим вызовом (`sent`; `False` —
    шлюз не на связи или не принял: уйдёт при подключении)."""
    rekey: Rekey
    sent: bool


@dataclass(frozen=True)
class BotState:
    """Бот шлюза слота: токен на сервере есть (`token`), администратор решил «без бота» (`off`), своего
    бота у шлюза нет (`no_bot` — решение или снимок новой формы канала без бота), убрать бота можно
    (`removable` — шлюз новой формы канала, и бот у него есть)."""
    token: bool
    off: bool
    no_bot: bool
    removable: bool


@dataclass(frozen=True)
class BotMe:
    """Кто бот нового токена по ответу мессенджера на `getMe` (его спрашивает бот сервера): номер бота,
    короткое имя и имя профиля (пусто — мессенджер его не назвал)."""
    id: Annotated[int, Min(1)]
    username: Annotated[str, Max(64)]
    name: Annotated[str, Max(64)]


@dataclass(frozen=True)
class BotPut:
    """Токен записан: бот сменился (`new_bot` — у нового бота нажать «Запустить»), шлюз на связи
    (`online` — документ с токеном уходит сейчас, иначе при подключении)."""
    new_bot: bool
    online: bool

