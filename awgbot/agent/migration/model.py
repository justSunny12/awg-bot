"""model.py — типы договора модуля migration (роль сервера).

Переезд профилей — перевод устройств пользователей со старого интерфейса AWG на второй (другой
порт, другая подсеть, другое поколение протокола) без разрыва: у каждого живого устройства
рождается двойник на втором интерфейсе, человеку приходит новый конфиг, и пока он им не
воспользовался, работают оба. Состав переезжающих замораживается при включении; завершение
закрывает пары, делает второй интерфейс основным и назначает перезапуск службы (его исполняет
сам модуль своим тактом). Интерфейсы и пиры на хосте — операции `peers`; второй интерфейс записан
один раз — строкой `peers` (`iface_define`; модуль читает его `peers.ifaces()`, роль «окно
переезда»), своих настроек интерфейса у модуля нет. Строки устройств и двойников — `devices`
(правило «адреса не раньше .2» — у `devices` при чтении); счётчики и рукопожатия — `traffic`;
резолвер второго интерфейса — `resolver`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import IfName, Max, Min, Moment, Port

Name = Annotated[str, Max(64)]
Count = Annotated[int, Min(0)]

# off — второго интерфейса нет; preparing — этот процесс его как раз поднимает (кнопкой или сам, когда ядро ждёт
# переезда); prepared — он поднят, переезд не включён; running — переезд идёт
Stage = Literal["off", "preparing", "prepared", "running"]
# почему переезд по кнопке сейчас не затеять: generation — идёт переезд на новое поколение ядра, он
# начат сменой ядра и завершится первым; running — переезд уже идёт; prepared — второй интерфейс уже
# поднят (начать или отменить); preparing — второй интерфейс как раз поднимается
Blocked = Literal["generation", "running", "prepared", "preparing"]


@dataclass(frozen=True)
class MigrationState:
    """`interface` — второй интерфейс (пусто — не поднят); `generation` — поколение ядра, на
    которое идёт переезд, затеянный сменой ядра (`None` — затеян кнопкой или не идёт);
    `restart` — интерфейс, ставший основным при завершении и ждущий перезапуска службы (пусто —
    не ждёт); `restart_at` — когда агент перезапустит службу сам. Второй интерфейс читают
    `peers` и `traffic` (перечень интерфейсов обхода) — портом `peers.Window`, не этим чтением."""
    stage: Stage
    blocked: Blocked | None
    interface: Annotated[str, Max(15)] = ""
    generation: Count | None = None
    restart: Annotated[str, Max(15)] = ""
    restart_at: Moment | None = None


@dataclass(frozen=True)
class Progress:
    """Готовность по замороженному составу. `profiles_*`, `devices_*` — люди: устройство в слоте шлюза — не
    устройство человека, профиль «переехал» по своим личным устройствам; `gateways_*` — устройства шлюзов состава
    (двойник им рождается, слот переходит на него при завершении). `complete` — переехали и те, и другие: иначе
    «можно завершать» прозвучало бы, пока шлюз на прежнем аплинке, и завершение оборвало бы ему связь. Признак
    шлюза — на момент чтения. Пустой состав — завершённость: живых устройств не было, переезжать некому."""
    profiles_done: Count
    profiles_total: Count
    devices_done: Count
    devices_total: Count
    gateways_done: Count
    gateways_total: Count
    complete: bool


@dataclass(frozen=True)
class DeviceName:
    """Устройство по именам — как его называют человеку: имя профиля-владельца (пусто —
    профиля нет; слово для человека подставляет показ) и имя устройства. `gateway` — устройство стоит в слоте
    шлюза (признак на момент чтения): перечень помечает его, а не выдаёт за устройство профиля."""
    profile: Name
    device: Name
    gateway: bool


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
class DeviceRow:
    """Устройство в переезде — профиля (`profile_devices`) или шлюза (`Overview.gateways`): переехало ли и
    когда выходило на связь (двойник, иначе старая строка; 0 — никогда)."""
    device: DeviceId
    moved: bool
    seen: Count


@dataclass(frozen=True)
class Overview:
    """Обзор переезда: что меняется (`None` — неизвестно или не меняется), профили
    состава по личным устройствам и устройства шлюзов состава своими строками."""
    port: Change | None
    subnet: Change | None
    generation: Change | None
    rows: list[ProfileRow]
    gateways: list[DeviceRow]


@dataclass(frozen=True)
class StartPreview:
    """Что произойдёт при включении; ничего не меняет. Считается ровно так же,
    как состав заморозит включение. `profiles`, `devices` — люди и их устройства,
    `gateways` — устройств шлюзов в составе; `create` — записи двойников всем."""
    profiles: Count
    devices: Count
    gateways: Count
    create: Count                                        # двойников предстоит создать


@dataclass(frozen=True)
class FinishPreview:
    """Что произойдёт при завершении: пар закроется, чьи устройства перестанут
    работать (не переехали; только люди — о шлюзе на прежнем аплинке говорит `slots.old_uplink`),
    кому двойник родится только на завершении (шлюзы — с пометкой)."""
    pairs: Count
    dropped: list[DeviceName]
    twinless: list[DeviceName]


@dataclass(frozen=True)
class Prepared:
    """Второй интерфейс поднят (`peers.iface_define`: конфиг, юнит, строка интерфейса у `peers`).
    Модули узнают его чтением `peers.ifaces()` сразу — перезапуск службы для начала переезда не
    нужен."""
    interface: IfName
    port: Port
    subnet_prefix: Annotated[str, Max(15)]


@dataclass(frozen=True)
class Started:
    """Итог включения. `started` — `False`: ни одного двойника нет и ни один не
    родился (второй интерфейс не поднят) — переезд не включён. `devices`, `profiles` —
    люди состава, `gateways` — устройства шлюзов в нём; `born`, `already` — записи
    двойников всем."""
    started: bool
    born: Count
    already: Count
    devices: Count
    profiles: Count
    gateways: Count
    failed: list[DeviceName]                             # кому двойник не родился


@dataclass(frozen=True)
class Finished:
    """Итог завершения: пар закрыто, чьи устройства перестали работать (не переехали; только
    люди, как у `FinishPreview`) и `failed` — не закрыты этим вызовом (шлюзы — с пометкой) (пара не снялась или двойник не родился) — повтор
    завершения доберёт. `promoted` — интерфейс, ставший основным (пусто — завершение не дошло до
    смены); `restart_at` — когда агент перезапустит службу (кнопка «сейчас» — `updates.restart`);
    `generation_next` — ядро нового поколения ждёт следующего переезда."""
    pairs: Count
    dropped: list[DeviceName]
    failed: list[DeviceName]
    promoted: Annotated[str, Max(15)] = ""
    restart_at: Moment | None = None
    generation_next: bool = False


@dataclass(frozen=True)
class Generation:
    """Поколение AmneziaWG: `applied` — поколение основного интерфейса хоста (файл состояния
    хоста `/etc/awg-bot/awg.state`, операция службы хоста `host.awg_gen` — сторона хоста этого
    модуля); `target` — поколение, которое несёт поставка; `pending` — ядро нового поколения
    ждёт переезда (второй интерфейс заводит подготовка, она же пишет цель). Цель модуль пишет
    сам — при подготовке, `applied` — на финале (`host.awg_gen_put`)."""
    applied: Count
    target: Count
    pending: bool


@dataclass(frozen=True)
class PreparePreview:
    """Экран подготовки: как развёрнут основной интерфейс и что получит второй. `port` — названный порт;
    `None` — порт не назван: случайный высокий выберет служба хоста при подготовке (тогда `port_free` истинно).
    `port_free` — порт не занят ни конфигом AWG, ни другим слушателем хоста; занятость слушателями не узнать —
    судится только по конфигам AWG."""
    interface: Annotated[str, Max(15)]
    port: Port | None
    port_free: bool
    subnet_prefix: Annotated[str, Max(15)]
    now_port: Port | None
    now_subnet_prefix: Annotated[str, Max(15)]


@dataclass(frozen=True)
class Orphan:
    """Двойник, переживший отмену переезда, на котором успели подключиться (вместо пары `orphans` /
    `orphan_names`): номер и имена (`profile` пусто — профиля нет); `gateway` — двойник устройства шлюза
    (перечень помечает его)."""
    device: DeviceId
    profile: Name
    name: Name
    gateway: bool


RESTART_AFTER_S: Final = 60                              # перезапуск службы — через столько секунд после завершения

# Причины отказа `failed` (`data.why`)
BLOCKED: Final = "blocked"                               # переезд сейчас не затеять (`data.blocked` — `Blocked`)
PREPARING: Final = "preparing"                           # `data.blocked`: второй интерфейс как раз поднимается
# цель окна — поколение новее того, что несёт поставка (код откатился после подготовки): `data.generation` — цель
# окна, `data.supply` — поколение поставки (0 — манифест не прочитан)
SUPPLY: Final = "supply"
NOT_PREPARED: Final = "not_prepared"                     # второго интерфейса нет: сначала `prepare`
NOT_RUNNING: Final = "not_running"                       # переезд не идёт
PORT: Final = "port"                                     # порт занят или не число 1…65535
SUBNET: Final = "subnet"                                 # подсеть не по форме, занята или свободной нет
# интерфейс не поднялся: `data.op`, `data.code`, `data.cause`, `data.detail` — поля `proto.errors.HostRefusal` (`why`
# отказа — в `cause`: `data.why` — код этого отказа), либо `data.end`, `data.ran_why`, `data.detail` — исход
# исполнителя `Ran` (`core.model.Why`)
SCRIPT: Final = "script"
NO_DEVICE: Final = "no_device"                           # такого устройства нет
BUSY: Final = "busy"                                     # рычаг переезда занят: другой процесс переезда уже идёт (`data.doing`)
RESOLVER: Final = "resolver"                             # резолвер на втором интерфейсе не запустился (`data` — отказ `resolver`)
NO_NAME: Final = "no_name"                               # свободного имени второго интерфейса не нашлось
CONFLICT: Final = "conflict"                             # база не приняла строку двойника
PEER: Final = "peer"                                     # пир двойника не встал (`data` — отказ `devices.twin_add`)

# Почему второй интерфейс не поднялся (поле `why` у `evt_migration_needed.interface_pending`): `NO_NAME`, `SUBNET`,
# `SCRIPT` — как отказ `prepare`, и ещё два
TIMEOUT: Final = "timeout"                               # исполнитель снят по сроку
UNAVAILABLE: Final = "unavailable"                       # служба хоста не ответила

# Подготовка второго интерфейса без кнопки (ядро ждёт переезда): такт `migration.prepare` — через столько секунд после
# старта процесса; пока есть что досверить (идёт задание подъёма, служба хоста молчит, отказ оставил имя занятым) —
# снова через `PREPARE_AGAIN_S`
PREPARE_AFTER_S: Final = 30
PREPARE_AGAIN_S: Final = 60

# ── настройки ────────────────────────────────────────────────────────────────
# такт наблюдения переезда — 20 с, сдвиг 30 %; `app.awg.migration_dns` — у `resolver`. Второй интерфейс в настройках
# не записан: он — строка `peers`
WATCH_S: Final = Setting("app.scheduler.migration_watch_seconds", 20, Limits("int", 1, unit="s"),
                         "agent/schedule.yaml")
SETTINGS: Final = (WATCH_S,)
