"""model.py — типы договора модуля devices: запись устройства, выдача адреса, передача, пара переезда.

Пир, которого сервер не заводил (карантин сверки пиров), лежит на служебном профиле («Устройства без
пользователя») с признаком `foreign` и пустым именем; первое устройство администратора (выдаётся один
раз — в терминале установщиком или в боте после кода администратора) — тоже с пустым именем. Слова по умолчанию («Неизвестный пир <адрес>», имя первого устройства) подставляет
показ (`render`): русских имён в данных агента нет. Показ судит по ключу (`keyed`), а не по `foreign`: пир из карантина
ключа не имеет никогда, в том числе после переноса в профиль пользователя, первое устройство администратора заводится
с ключом.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.users.model import Title
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, WgKey, WgPriv

Name = Annotated[str, Min(1), Max(64)]                   # имя, которое даёт человек (ввод)
Addresses = Annotated[list[Addr4], Max(1024)]
PageLimit = Annotated[int, Min(1), Max(200)]


@dataclass(frozen=True)
class Device:
    id: DeviceId
    profile: ProfileId                                   # владелец: его место, подписка, трафик
    holder: ProfileId | None                             # кому передано в управление; `None` — у владельца
    name: Title                                          # пусто — назовёт показ (карантин, первое устройство администратора)
    address: Addr4
    iface: IfName                                        # интерфейс, на котором стоит пир
    keyed: bool                                          # закрытый ключ у сервера есть: конфиг выдаётся
    gateway: bool                                        # стоит в слоте шлюза (вторая запись пары — тоже)
    foreign: bool                                        # пир, которого сервер не заводил (карантин сверки)
    handover: bool                                       # код передачи выпущен и не предъявлен
    pair: DeviceId | None                                # вторая запись пары переезда; `None` — пары нет
    twin_of: DeviceId | None                             # эта запись — двойник (новая запись пары): чей
    visible: bool                                        # эта запись пары видна человеку (вне окна — всегда)
    created_at: Moment


@dataclass(frozen=True)
class Removed:
    device: DeviceId
    name: Title
    profile: ProfileId
    holder: ProfileId | None


@dataclass(frozen=True)
class Seat:
    """Места профиля: занято (пара переезда — одно место; устройство в слоте — тоже место),
    предел (0 — без предела), можно ли добавить ещё одно."""
    profile: ProfileId
    used: Annotated[int, Min(0)]
    limit: Annotated[int, Min(0)]
    free: bool


@dataclass(frozen=True)
class Moved:
    """Исход перевода. `donor` — места прежнего владельца (`None` — служебный профиль);
    `rekeyed` — ключи перевыпущены (было у держателя); `holder` — прежний держатель, если он
    был и не стал владельцем."""
    device: Device
    donor: Seat | None
    recipient: Seat
    slot_added: bool
    rekeyed: bool
    holder: ProfileId | None


@dataclass(frozen=True)
class Owners:
    owner: ProfileId | None
    holder: ProfileId | None


@dataclass(frozen=True)
class Party:
    profile: ProfileId
    name: Title
    bindings: list[BindingRef]


@dataclass(frozen=True)
class Parties:
    device: DeviceId
    owner: Party
    holder: Party | None


@dataclass(frozen=True)
class Held:
    """Переданное устройство и его владелец — главной держателя одним чтением."""
    device: Device
    owner: Party


@dataclass(frozen=True)
class Lent:
    """Устройство профиля, переданное держателю, и сам держатель."""
    device: Device
    holder: Party


@dataclass(frozen=True)
class Target:
    """Куда устройство можно перевести."""
    profile: ProfileId
    name: Title
    free: bool                                           # место есть без добавления


@dataclass(frozen=True)
class Wire:
    """Запись, какой её знает ядро, — сверке пиров и опросу трафика. `iface` — живое имя интерфейса (для ядра);
    `main` — запись хранится на основном (пустое имя в базе): слиянию копии, где имя основного копии может
    совпасть с именем другого интерфейса живого хоста."""
    device: DeviceId
    profile: ProfileId
    holder: ProfileId | None
    name: Title
    public_key: WgKey
    address: Addr4
    iface: IfName
    gateway: bool
    twin_of: DeviceId | None
    main: bool


@dataclass(frozen=True)
class Secret:
    """Ключи записи — сборке конфига (ответ-секрет). `holder` — держатель переданного устройства: такое
    устройство профиля администратора уже не его устройство."""
    device: DeviceId
    private_key: WgPriv | None
    public_key: WgKey
    preshared_key: WgPriv
    address: Addr4
    iface: IfName
    profile: ProfileId
    gateway: bool
    holder: ProfileId | None


@dataclass(frozen=True)
class Named:
    address: Addr4
    name: Title
    archived: bool                                       # имя из истории: записи уже нет


@dataclass(frozen=True)
class Lane:
    """Интерфейс AWG глазами устройств — имя. Подсеть нужна только выдаче адреса: её спрашивают отдельно
    (`Peering.prefix`), чтения устройств службу хоста не ждут."""
    name: IfName


@dataclass(frozen=True)
class Relocating:
    """Окно переезда на новый интерфейс глазами устройств."""
    open: bool                                           # новое устройство заводится парой
    show_new: bool                                       # спискам жить новой записью пары
    restart_pending: bool                                # переезд завершён и ждёт перезапуска


Moving = Literal["moved", "rehomed"]                     # перевод администратором / держатель стал владельцем

ByAdmin = Literal["shown", "hidden"]                     # блокировка администратора: с уведомлением / тихая

Failed = Literal["no_device", "no_profile", "no_seat", "gateway", "no_key", "held", "no_handover",
                 "address_busy", "pool_full", "holder", "own_device", "other_donor", "admin", "target_gone", "issued",
                 "blocked", "withheld"]
NO_DEVICE: Final = "no_device"
NO_PROFILE: Final = "no_profile"
NO_SEAT: Final = "no_seat"
GATEWAY: Final = "gateway"                               # устройство стоит в слоте шлюза
NO_KEY: Final = "no_key"
HELD: Final = "held"
NO_HANDOVER: Final = "no_handover"
ADDRESS_BUSY: Final = "address_busy"
POOL_FULL: Final = "pool_full"                           # свободных адресов нет
HOLDER: Final = "holder"                                 # цель перевода — профиль-держатель
OWN_DEVICE: Final = "own_device"                         # устройство и так его: код на своё же, перевод нынешнему владельцу
OTHER_DONOR: Final = "other_donor"                       # данные — `Donor`
ADMIN: Final = "admin"
TARGET_GONE: Final = "target_gone"                       # код `identity` (достройка кода передачи: устройства нет)
BLOCKED: Final = "blocked"                               # закрыто администратором: передавать нельзя
WITHHELD: Final = "withheld"                             # то же, но блокировка тихая: причину спросившему не называют
ISSUED: Final = "issued"                                 # первое устройство администратора уже выдано
# `busy{why}`: переезд завершён, служба ждёт перезапуска — пройдёт само (то же слово, что у переезда); до него
# настройки — от уходящего интерфейса, и устройство родилось бы на нём
RESTART: Final = "restart"
# место под устройство добавляет только администратор: владельцу — `denied{why: role}` (код модуля прав)
# пир не встал или не снялся — отказ службы хоста общей формы `unavailable{via: "core", op, code, why, detail}`
# (`proto.errors.HostRefusal`): его поднимает порт `Peering`, модуль откатывает своё и пропускает отказ как есть


@dataclass(frozen=True)
class Donor:
    """Данные отказа `other_donor`: чьи устройства участник уже держит."""
    profile: ProfileId


# ── настройки ────────────────────────────────────────────────────────────────
# пул адресов основного интерфейса (читается один раз на процесс; с экрана не пишется).
# Адреса выдаются не раньше `.2` (`.1` — у сервера): начало пула — `max(IP_HOST_START, 2)` при чтении; записанное
# человеком в файле не правится, ключ пишет только человек
_NET: Final = "agent/network.yaml"
IP_HOST_START: Final = Setting("app.network.ip_host_start", 2, Limits("int", 1, 254), _NET, hot=False, restore="line")
IP_HOST_END: Final = Setting("app.network.ip_host_end", 254, Limits("int", 1, 254), _NET, hot=False, restore="line")
SETTINGS: Final = (IP_HOST_START, IP_HOST_END)

__all__ = ["ADDRESS_BUSY", "ADMIN", "Addresses", "BLOCKED", "ByAdmin", "Device", "Donor", "Failed", "GATEWAY", "HELD",
           "HOLDER", "Held", "IP_HOST_END", "IP_HOST_START", "ISSUED", "Lane", "Lent", "Moved", "Moving", "NO_DEVICE",
           "NO_HANDOVER", "NO_KEY", "NO_PROFILE", "NO_SEAT", "Name", "Named", "OTHER_DONOR", "OWN_DEVICE", "Owners",
           "POOL_FULL", "PageLimit", "Parties", "Party", "RESTART", "Relocating", "Removed", "SETTINGS", "Seat",
           "Secret", "TARGET_GONE", "Target", "WITHHELD", "Wire"]
