"""model.py — типы договора модуля devices.

Устройство — пир ядра и запись о нём: чьё, как названо, какой у него адрес.
Владелец — профиль, которому принадлежит место, подписка и трафик; держатель —
профиль, которому устройство передано в управление (кодом передачи). В окне
переезда на новый интерфейс у устройства есть двойник: вторая запись и второй
пир; человеку показывается одна.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.identity.model import BindingRef, Issued
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, WgKey

Name = Annotated[str, Min(1), Max(64)]


@dataclass(frozen=True)
class Device:
    id: DeviceId
    profile: ProfileId                                   # владелец
    holder: ProfileId | None                             # держатель; `None` — своё у владельца
    name: Name
    address: Addr4
    iface: IfName                                        # интерфейс, на котором стоит пир
    keyed: bool                                          # закрытый ключ у сервера есть: конфиг выдаётся
    gateway: bool                                        # стоит в слоте шлюза
    blocked: list[Reason]                                # причины блокировки, все
    routing: bool                                        # доступ через шлюзы включён на устройстве
    handover: bool                                       # выпущен код передачи и ещё не предъявлен
    twin_of: DeviceId | None                             # двойник переезда — чей
    created_at: Moment


@dataclass(frozen=True)
class Removed:
    """Снятое устройство — то, что о нём ещё можно сказать людям."""
    device: DeviceId
    name: Name
    profile: ProfileId
    holder: ProfileId | None


@dataclass(frozen=True)
class Seat:
    """Места профиля после операции: занято и предел (0 — без предела)."""
    profile: ProfileId
    used: Annotated[int, Min(0)]
    limit: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Moved:
    """Исход перевода устройства другому владельцу. `donor` — прежний владелец
    (`None` — служебный профиль); `slot_added` — получателю добавлено место;
    `rekeyed` — ключи перевыпущены (устройство было у держателя: прежний конфиг
    больше не работает); `holder` — прежний держатель, если он был и не стал
    владельцем."""
    device: Device
    donor: Seat | None
    recipient: Seat
    slot_added: bool
    rekeyed: bool
    holder: ProfileId | None


@dataclass(frozen=True)
class Lent:
    """Устройство, заведённое для передачи, и код, которым его примут."""
    device: Device
    issued: Issued


@dataclass(frozen=True)
class Owners:
    owner: ProfileId | None
    holder: ProfileId | None


@dataclass(frozen=True)
class Party:
    """Сторона устройства — как назвать её человеку: имя профиля и привязки его участника у
    поставщиков, по порядку появления (у профиля без участника — пусто). Какую привязку
    показать ссылкой, решает показывающая сторона."""
    profile: ProfileId
    name: Annotated[str, Max(64)]
    bindings: list[BindingRef]


@dataclass(frozen=True)
class Parties:
    """Владелец и держатель устройства (`None` — устройство у владельца)."""
    device: DeviceId
    owner: Party
    holder: Party | None


@dataclass(frozen=True)
class Wire:
    """Устройство, каким его знает ядро, — для сверки пиров."""
    device: DeviceId
    profile: ProfileId
    name: Name
    public_key: WgKey
    address: Addr4
    iface: IfName
    blocked: bool
    gateway: bool


@dataclass(frozen=True)
class Secret:
    """Ключи устройства — для сборки конфига. `private_key` — `None`, если его
    у сервера нет (пир заведён не сервером; гостевой экземпляр)."""
    device: DeviceId
    private_key: WgKey | None
    public_key: WgKey
    preshared_key: WgKey
    address: Addr4
    iface: IfName
    profile: ProfileId
    gateway: bool


# причины отказов `failed{why}`
NO_DEVICE: Final = "no_device"
NO_PROFILE: Final = "no_profile"
NO_SEAT: Final = "no_seat"                               # у профиля нет свободного места
GATEWAY: Final = "gateway"                               # устройство стоит в слоте шлюза
NO_KEY: Final = "no_key"                                 # закрытого ключа у сервера нет
HELD: Final = "held"                                     # устройство уже передано держателю
NO_HANDOVER: Final = "no_handover"                       # живого кода передачи нет: перевыпускать нечего
RESTART_PENDING: Final = "restart_pending"               # переезд на новый интерфейс ждёт перезапуска
CORE: Final = "core"                                     # ядро не приняло пир (`data.via` — что ответила служба хоста)
ADDRESS_BUSY: Final = "address_busy"                     # адрес занят записью, которая ещё не убрана
# достройщик кода передачи
OWN_DEVICE: Final = "own_device"                         # код на устройство своего же профиля
OTHER_DONOR: Final = "other_donor"                       # участник уже держит устройства другого владельца
ADMIN: Final = "admin"                                   # администратору устройства не передают

# перечни — именами: операция `list` договора заслоняет в теле его класса встроенный тип
Devices = list[Device]
Wires = list[Wire]
