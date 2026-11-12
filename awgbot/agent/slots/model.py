"""model.py — типы договора модуля slots (роль сервера).

Слот — место шлюза на сервере: устройство администратора на машине-шлюзе, её
линк к серверу и канал конфигурации по этому линку. Какой слот несёт трафик
доступа через шлюзы, решает модуль маршрутизации: строка слота этого не знает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Net4, Port

SlotId = Annotated[int, Min(1), Max(64)]
Label = Annotated[str, Max(32)]
JoinId = Annotated[str, Min(16), Max(16)]                # номер заявки сопряжения: 8 случайных байт, hex
Section = Annotated[str, Min(1), Max(32)]                # раздел документа конфигурации
BotToken = Annotated[str, Min(20), Max(128)]


@dataclass(frozen=True)
class Slot:
    """`preferred` — берёт трафик при холодном старте (не больше одного слота);
    `lan_subnets` — локальные подсети за шлюзом; `lan_mode` — «за шлюзом — без
    VPN»; `online` — канал конфигурации на связи; `link_ok` — линк отвечает
    (`None` — ещё не мерили); `handshake_age` — секунд с последнего рукопожатия
    линка (`None` — не было); `join` — идёт сопряжение или замена устройства."""
    id: SlotId
    device: DeviceId
    link_if: IfName
    link_port: Port
    link_cidr: Net4
    preferred: bool
    label: Label
    lan_subnets: list[Net4]
    lan_mode: bool
    created_at: Moment
    online: bool
    link_ok: bool | None
    handshake_age: Annotated[int, Min(0)] | None
    join: "Join | None"


Slots = list[Slot]

JoinKind = Literal["new", "replace", "same"]             # новый слот / другое устройство в слоте / то же заново
JoinStage = Literal["issued", "connected", "accepted", "closing"]


@dataclass(frozen=True)
class Join:
    """Сопряжение слота: заявка выдана, шлюз подключился (можно вводить код),
    код принят, заявка закрывается."""
    id: JoinId
    kind: JoinKind
    stage: JoinStage
    expires_at: Moment
    left: Annotated[int, Min(0), Max(3)]                 # попыток кода осталось


@dataclass(frozen=True)
class Adapter:
    """Адаптер шлюза — через что он говорит с администратором: `p` — протокол
    («telegram»), `handle` — имя для ссылки, `name` — подпись."""
    p: Annotated[str, Min(1), Max(16)]
    handle: Annotated[str, Max(64)]
    name: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Failed:
    section: Section
    why: Annotated[str, Max(200)]


@dataclass(frozen=True)
class CfgAck:
    """Ответ шлюза на документ конфигурации: `gen` и `digest` — на какой
    документ; `applied` — применено; `wait` — ждёт ответа человека на шлюзе;
    `declined` — человек отклонил; `failed` — не применилось и почему; `retry`
    — отказ временный, шлюз попробует сам."""
    gen: Annotated[int, Min(0)]
    digest: Annotated[str, Max(64)]
    applied: list[Section]
    wait: list[Section]
    declined: list[Section]
    failed: list[Failed]
    retry: bool


@dataclass(frozen=True)
class ChannelState:
    """Канал конфигурации слота. `since` — с какого момента на связи (`None` —
    не на связи); `agent` — версия шлюза, `caps` — его возможности (без сессии
    — из последнего приветствия); `snapshot_age` — секунд с последнего снимка
    шлюза по часам сервера (`None` — снимка не было); `adapters` — через что
    шлюз говорит с администратором (пусто — шлюз без бота); `ack` — ответ на
    последний документ (`None` — ответа не было); `error` — последняя причина
    отказа сессии и когда (`None` — отказов не было)."""
    since: Moment | None
    agent: Annotated[str, Max(24)]
    proto: Annotated[int, Min(0)]
    caps: list[Annotated[str, Max(16)]]
    snapshot_age: Annotated[int, Min(0)] | None
    adapters: list[Adapter]
    ack: CfgAck | None
    error: Annotated[str, Max(240)] | None


LanEntries = Annotated[list[Annotated[str, Min(1), Max(64)]], Max(64)]   # подсети, как их ввёл человек

LanWhy = Literal[
    "format",                # не IPv4-подсеть
    "public",                # не частная
    "size",                  # длина префикса вне /16…/30
    "reserved",              # внутри служебного пространства адресов в туннеле
    "overlap",               # пересекается с другой подсетью списка — сама или адресами в туннеле
    "users",                 # подсеть пользователей
    "link",                  # подсеть линка
]


@dataclass(frozen=True)
class LanRefused:
    entry: Annotated[str, Max(64)]
    why: LanWhy
    other: Annotated[str, Max(64)] = ""                  # с чем пересеклась


@dataclass(frozen=True)
class LanPut:
    """Итог правки локальных подсетей: `kept` — что записано (весь список
    слота после правки); `refused` — что не взято и почему; `resolver` — адрес
    резолвера, который получит шлюз (`None` — возьмёт запасной через аплинк)."""
    kept: list[Net4]
    refused: list[LanRefused]
    resolver: Addr4 | None


RekeyStage = Literal[
    "",                      # смены нет
    "staged",                # новые ключи выпущены, шлюзу ещё не предложены (не на связи)
    "asked",                 # шлюз спросил человека
    "going",                 # согласие получено, сервер переключается
    "declined",              # шлюз отказал — строка карточки на сутки
]


@dataclass(frozen=True)
class Rekey:
    stage: RekeyStage
    since: Moment | None


@dataclass(frozen=True)
class BotChoice:
    """Бот шлюза при сопряжении: токен или «без бота» (`token` — `None`):
    шлюз без бота пишет администратору письмом, вопросы решаются с терминала."""
    token: BotToken | None


@dataclass(frozen=True)
class JoinCommand:
    """Команда для машины-шлюза. `kit` — выпуска на GitHub для этой версии нет
    (сервер на своей сборке): шлюз ставится только из набора."""
    slot: SlotId
    join: JoinId
    command: Annotated[str, Max(4096)]
    expires_at: Moment
    kit: bool


JoinResult = Literal[
    "ok",                    # код верный: слот записан
    "format",                # не похоже на код — попытка не тратится
    "wait",                  # шлюз ещё не подключился
    "wrong",                 # код не тот — попытка потрачена
    "refused",               # попытки кончились: заявка закрыта
    "gone",                  # заявки нет
    "expired",               # срок заявки вышел
]


@dataclass(frozen=True)
class JoinVerdict:
    result: JoinResult
    left: Annotated[int, Min(0), Max(3)]


# причины отказов `failed{why}`
NO_SLOT: Final = "no_slot"                               # такого слота нет
NO_ADMIN: Final = "no_admin"                             # профиля администратора ещё нет
LIMIT: Final = "limit"                                   # слотов больше не завести (потолок или настройки не знают порта и подсети)
DEVICE: Final = "device"                                 # устройство не годится слоту (`data.device`: foreign, busy, twin, no_key)
FLEET: Final = "fleet"                                   # идёт набор обновлений: устройство слота сейчас не меняется
LINK: Final = "link"                                     # скрипт линка отказал (`data.detail` — его ответ)
BUSY: Final = "busy"                                     # идёт переключение трафика — повторить через несколько секунд
REKEY_ACTIVE: Final = "rekey_active"                     # смена ключей линка уже идёт
OLD_AGENT: Final = "old_agent"                           # шлюз этого не умеет (нет возможности канала)
LAN_NEEDED: Final = "lan_needed"                         # «за шлюзом — без VPN» требует локальной подсети
JOINED: Final = "joined"                                 # код уже принят: сопряжение не отменить
JOINING: Final = "joining"                               # идёт подключение шлюза командой (до часа) — дождаться итога или отменить его
BOT: Final = "bot"                                       # токен не годится слоту (`data.bot`: server, taken, refused)
SMB: Final = "smb"                                       # «SMB в туннеле» не включить (`data.smb`: resolver, admin_dns, filter)
                                                         # или тумблер не записан в настройки (без `data.smb`, слова — `data.detail`)
GUEST: Final = "guest"                                   # гостевой экземпляр: слотами на хосте сервера не управляет
