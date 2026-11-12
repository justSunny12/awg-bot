"""model.py — типы договора модуля migration (роль сервера).

Переезд профилей — перевод устройств пользователей со старого интерфейса AWG на
второй (другой порт, другая подсеть, другое поколение протокола) без разрыва: у
каждого живого устройства рождается двойник на втором интерфейсе, человеку
приходит новый конфиг, и пока он им не воспользовался, работают оба. Состав
переезжающих замораживается при включении; завершение закрывает пары и снимает
старый интерфейс.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.proto.types import IfName, Max, Min, Port

Name = Annotated[str, Max(64)]
Count = Annotated[int, Min(0)]
DETAIL_MAX: Final = 500
Detail = Annotated[str, Max(DETAIL_MAX)]                 # причина отказа исполнителя как есть (`data.detail`)

# off — второго интерфейса нет; prepared — он поднят, переезд не включён; running — переезд идёт
Stage = Literal["off", "prepared", "running"]
# почему переезд по кнопке сейчас не затеять: generation — идёт переезд на новое поколение ядра, он
# начат сменой ядра и завершится первым; running — переезд уже идёт; prepared — второй интерфейс уже
# поднят (начать или отменить)
Blocked = Literal["generation", "running", "prepared"]


@dataclass(frozen=True)
class MigrationState:
    """`generation` — поколение ядра, на которое идёт переезд, затеянный сменой
    ядра (`None` — переезд затеян кнопкой или не идёт); `restart` — интерфейс,
    ставший основным при завершении и ждущий перезапуска службы (пусто — не ждёт)."""
    stage: Stage
    blocked: Blocked | None
    generation: Count | None = None
    restart: Annotated[str, Max(32)] = ""


@dataclass(frozen=True)
class Progress:
    """Готовность по замороженному составу. Пустой состав — завершённость: живых
    устройств не было, переезжать некому."""
    profiles_done: Count
    profiles_total: Count
    devices_done: Count
    devices_total: Count
    complete: bool


@dataclass(frozen=True)
class DeviceName:
    """Устройство по именам — как его называют человеку: имя профиля-владельца
    («?» — профиля нет) и имя устройства."""
    profile: Name
    device: Name


@dataclass(frozen=True)
class ProfileProgress:
    """Готовность одного профиля: устройств переехало, живых устройств профиля в
    составе и всего видимых устройств профиля (непарная строка, чей двойник не
    родился, тоже видна и в счёт входит)."""
    moved: Count
    live: Count
    visible: Count


@dataclass(frozen=True)
class Change:
    """Что меняет переезд: значение на старом интерфейсе и на втором, как их показывают."""
    was: Annotated[str, Max(64)]
    now: Annotated[str, Max(64)]


@dataclass(frozen=True)
class ProfileRow:
    profile: ProfileId
    moved: Count                                         # устройств профиля переехало
    live: Count                                          # живых устройств профиля в составе


@dataclass(frozen=True)
class Overview:
    """Обзор переезда: что меняется (`None` — неизвестно или не меняется) и
    профили состава."""
    port: Change | None
    subnet: Change | None
    generation: Change | None
    rows: list[ProfileRow]


@dataclass(frozen=True)
class DeviceRow:
    """Устройство профиля в переезде: переехало ли и когда выходило на связь
    (двойник, иначе старая строка; 0 — никогда)."""
    device: DeviceId
    moved: bool
    seen: Count


@dataclass(frozen=True)
class StartPreview:
    """Что произойдёт при включении; ничего не меняет. Считается ровно так же,
    как состав заморозит включение."""
    profiles: Count
    devices: Count
    create: Count                                        # двойников предстоит создать


@dataclass(frozen=True)
class FinishPreview:
    """Что произойдёт при завершении: пар закроется, чьи устройства перестанут
    работать (не переехали), кому двойник родится только на завершении."""
    pairs: Count
    dropped: list[DeviceName]
    twinless: list[DeviceName]


@dataclass(frozen=True)
class Prepared:
    """Второй интерфейс поднят и записан в настройки; настройки читаются на
    старте — службе нужен перезапуск."""
    interface: IfName
    port: Port
    subnet_prefix: Annotated[str, Max(15)]


@dataclass(frozen=True)
class Started:
    """Итог включения. `started` — `False`: ни одного двойника нет и ни один не
    родился (второй интерфейс не поднят) — переезд не включён."""
    started: bool
    born: Count
    already: Count
    devices: Count
    profiles: Count
    failed: list[DeviceName]                             # кому двойник не родился


@dataclass(frozen=True)
class Finished:
    """Итог завершения: пар закрыто, чьи устройства перестали работать (не
    переехали) и `failed` — не закрыты этим вызовом (пара не снялась или двойник
    не родился) — повтор завершения доберёт."""
    pairs: Count
    dropped: list[DeviceName]
    failed: list[DeviceName]


@dataclass(frozen=True)
class Moved:
    """Устройство переехало: кому об этом сказать — профилю, у кого конфиг на руках."""
    profile: ProfileId
    device: Name


@dataclass(frozen=True)
class WatchFacts:
    """Что такт увидел: кто переехал с прошлого такта и — один раз за переезд —
    что состав переехал целиком."""
    moved: list[Moved]
    ready: Progress | None


# Причины отказа `failed` (`data.why`)
GUEST: Final = "guest"                                   # гостевой экземпляр: действие над хостом недоступно
AWAY: Final = "reserve_away"                             # пользователи у второго сервера пары — действие отложено до возврата
HOSTING: Final = "reserve_hosting"                       # у сервера пользователи второго — сначала их возврат
BLOCKED: Final = "blocked"                               # переезд сейчас не затеять (`data.blocked`: generation, running, prepared)
NOT_PREPARED: Final = "not_prepared"                     # второго интерфейса нет: сначала `prepare`
NOT_RUNNING: Final = "not_running"                       # переезд не идёт
PORT: Final = "port"                                     # порт занят или не число 1…65535
SUBNET: Final = "subnet"                                 # подсеть не по форме, занята или свободной нет
SCRIPT: Final = "script"                                 # интерфейс не поднялся (`data.detail` — ответ службы хоста)
NO_DEVICE: Final = "no_device"                           # такого устройства нет
BUSY: Final = "busy"                                     # рычаг переезда занят: другой процесс переезда уже идёт
RESOLVER: Final = "resolver"                             # резолвер на втором интерфейсе не запустился (`data.detail`)
NO_NAME: Final = "no_name"                               # свободного имени второго интерфейса не нашлось
SETTINGS: Final = "settings"                             # ключи не записались в настройки, интерфейс откатан (`data.detail`)
CONFLICT: Final = "conflict"                             # база не приняла строку двойника
PEER: Final = "peer"                                     # служба хоста не добавила пир двойника (`data.detail`)
