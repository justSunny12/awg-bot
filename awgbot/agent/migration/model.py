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
from typing import Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.peers.model import SubnetPrefix
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import IfName, Moment, Port
from awgbot.proto.types import Count


# off — второго интерфейса нет; preparing — этот процесс его как раз поднимает (кнопкой или сам, когда ядро ждёт
# переезда); prepared — он поднят, переезд не включён; running — переезд идёт
Stage = Literal["off", "preparing", "prepared", "running"]
# почему переезд по кнопке сейчас не затеять: generation — идёт переезд на новое поколение ядра, он
# начат сменой ядра и завершится первым; running — переезд уже идёт; prepared — второй интерфейс уже
# поднят (начать или отменить); preparing — второй интерфейс как раз поднимается; restart — переезд завершён, служба
# ждёт перезапуска (отказ — `busy{why: restart}`: пройдёт само)
# Blocker — только данные отказа `failed{why: blocked}` (`data.blocked`) и `busy{why}`; в состоянии его нет: без
# службы хоста он повторял бы `stage`, ожидание перезапуска видно полем `MigrationState.restart`
Blocker = Literal["generation", "running", "prepared", "preparing", "restart"]


@dataclass(frozen=True)
class MigrationState:
    """Что агент знает о переезде сам, без службы хоста. `stage` — стадия; `window` — имя второго интерфейса
    (`None` — не заведён); `restart` — интерфейс, ставший основным при завершении и ждущий перезапуска службы
    (`None` — не ждёт); `restart_at` — когда агент перезапустит службу сам. Фактов хоста здесь нет: поколение ядра
    и цель окна — `generation`, порт и подсеть интерфейсов — `peers.ifaces_strict`. Затеять переезд кнопкой можно
    при `stage == "off"`; почему нельзя — называет отказ `prepare` (`data.blocked`). `driven` — идущий переезд начат
    сменой ядра: его только завершают (`cancel` откажет)."""
    stage: Stage
    window: IfName | None = None
    restart: IfName | None = None
    restart_at: Moment | None = None
    driven: bool = False


@dataclass(frozen=True)
class Progress:
    """Готовность по замороженному составу. `profiles_*`, `devices_*` — люди: устройство в слоте шлюза — не
    устройство человека, профиль «переехал» по своим личным устройствам; `gateways_*` — устройства шлюзов состава
    (двойник им рождается, слот переходит на него при завершении). `complete` — переехали и те, и другие: иначе
    «можно завершать» прозвучало бы, пока шлюз на прежнем аплинке, и завершение оборвало бы ему связь. Признак
    шлюза — на момент чтения. Пустой состав — завершённость: живых устройств не было, переезжать некому.
    `moved` — двойники устройств людей, на которых уже было рукопожатие, среди всех пар, а не только состава
    (подтверждение отмены и её ответ — одним правилом). Переезд не идёт — нули. С профилем — те же поля по его
    устройствам (`profiles_total` — 0 или 1)."""
    profiles_done: Count
    profiles_total: Count
    devices_done: Count
    devices_total: Count
    gateways_done: Count
    gateways_total: Count
    moved: Count
    complete: bool


@dataclass(frozen=True)
class Member:
    """Запись замороженного состава (удалённые выбыли). `device` — запись, которую видит человек: двойник, а нет
    его — прежняя; `gateway` — устройство стоит в слоте шлюза (на момент чтения); `seen` — последний выход на связь:
    двойника, если устройство переехало, иначе прежней записи (`None` — ни разу)."""
    device: DeviceId
    profile: ProfileId
    gateway: bool
    moved: bool
    seen: Moment | None


@dataclass(frozen=True)
class StartPlan:
    """Что сделает включение, вызванное сейчас; ничего не меняет. Считается ровно так же, как состав заморозит
    включение. `profiles`, `devices` — люди и их устройства, `gateways` — устройств шлюзов в составе; `create` —
    записи двойников всем."""
    profiles: Count
    devices: Count
    gateways: Count
    create: Count                                        # двойников предстоит создать


@dataclass(frozen=True)
class FinishPlan:
    """Что сделает завершение, вызванное сейчас: пар закроется; `dropped` — чьи устройства перестанут работать
    (не переехали; только люди — о шлюзе на прежнем аплинке говорит `slots.old_uplink`), номерами двойников;
    `twinless` — кому двойник родится только на завершении (прежние записи); `stay` — записи, которые останутся
    на прежнем основном и уйдут с ним после перезапуска службы (карантин, служебный профиль, записи без закрытого
    ключа у сервера: двойник им не положен)."""
    pairs: Count
    dropped: list[DeviceId]
    twinless: list[DeviceId]
    stay: list[DeviceId]


@dataclass(frozen=True)
class Prepared:
    """Второй интерфейс поднят (`peers.iface_define`: конфиг, юнит, строка интерфейса у `peers`).
    Модули узнают его чтением `peers.ifaces()` сразу — перезапуск службы для начала переезда не
    нужен."""
    interface: IfName
    port: Port
    subnet_prefix: SubnetPrefix


@dataclass(frozen=True)
class Started:
    """Итог включения. `started` — `False`: ни одного двойника нет и ни один не
    родился (второй интерфейс не поднят) — переезд не включён. `devices`, `profiles` —
    люди состава, `gateways` — устройства шлюзов в нём; `born`, `already` — записи
    двойников всем; `failed` — прежние записи, кому двойник не родился; `driven` — как у `MigrationState`."""
    started: bool
    born: Count
    already: Count
    devices: Count
    profiles: Count
    gateways: Count
    failed: list[DeviceId]
    driven: bool = False


@dataclass(frozen=True)
class Finished:
    """Итог завершения: пар закрыто; `dropped` — чьи устройства перестали работать (не переехали; только люди, как
    у `FinishPlan`), номерами двойников; `failed` — не закрыты этим вызовом (двойник незакрытой пары либо прежняя
    запись, чей двойник не родился) — повтор завершения доберёт. `promoted` — интерфейс, ставший основным (`None` —
    завершение не дошло до смены); `restart_at` — когда агент перезапустит службу (кнопка «сейчас» —
    `updates.restart`); `generation_next` — поставка несёт поколение новее того, которым стал основной интерфейс:
    ядро нового поколения ждёт следующего переезда."""
    pairs: Count
    dropped: list[DeviceId]
    failed: list[DeviceId]
    promoted: IfName | None = None
    restart_at: Moment | None = None
    generation_next: bool = False


@dataclass(frozen=True)
class Generation:
    """Поколение AmneziaWG: `applied` — поколение основного интерфейса хоста (файл состояния
    хоста `/etc/awg-bot/awg.state`, операция службы хоста `host.awg_gen` — сторона хоста этого
    модуля); `target` — поколение, которое несёт поставка; `pending` — ядро нового поколения
    ждёт переезда (второй интерфейс заводит подготовка, она же пишет цель). Цель модуль пишет
    сам — при подготовке, `applied` — на финале (`host.awg_gen_put`); не записалось — запись доводится до успеха, а
    `applied` до тех пор — поколение, которым основной интерфейс уже стал. `aim` — поколение, под которое заведено окно: цель
    в файле поколения хоста, пока второй интерфейс заведён и цель новее `applied`; `None` — окна нет или оно затеяно
    кнопкой. Переезд с `aim` затеян сменой ядра: его нельзя отменить (`cancel` → `blocked: generation`)."""
    applied: Count
    target: Count
    pending: bool
    aim: Count | None = None


RESTART_AFTER_S: Final = 60                              # перезапуск службы — через столько секунд после завершения

# Причины отказа `failed` (`data.why`). Рычаг или подъём заняты, служба ждёт перезапуска после завершения — не
# `failed`, а `busy{why: starting | finishing | cancelling | preparing | restart}`: подождать и повторить тем же ключом
BLOCKED: Final = "blocked"                               # переезд сейчас не затеять (`data.blocked` — `Blocker`)
# цель окна — поколение новее того, что несёт поставка (код откатился после подготовки): `data.generation` — цель
# окна, `data.supply` — поколение поставки (0 — манифест не прочитан)
SUPPLY: Final = "supply"
NOT_PREPARED: Final = "not_prepared"                     # второго интерфейса нет: сначала `prepare`
NOT_RUNNING: Final = "not_running"                       # переезд не идёт
PORT: Final = "port"                                     # порт занят или не число 1…65535
SUBNET: Final = "subnet"                                 # подсеть не годна, занята или свободной нет
# Названная подсеть не годна — `failed{why: subnet}` с `data.subnet` (`SubnetWhy`); при `taken` ещё `data.by`
# (`TakenBy`), `data.name` и `data.slot` (`None`, где их нет). Своя подсеть агента не нашлась — `failed{why: subnet}`
# без этих полей. Образец: {"why": "subnet", "subnet": "taken", "by": "lan", "name": "Phone", "slot": 2}
SubnetWhy = Literal["private", "taken"]
PRIVATE: Final = "private"                               # не частная /24 (10/8, 172.16/12, 192.168/16) или не по форме
TAKEN: Final = "taken"                                   # пересекается с занятым (сети любых масок)
# чем занята: iface — подсеть интерфейса AWG или строка `Address` конфига каталога (`name` — имя интерфейса); link —
# линк шлюза (`slot`, `name` — имя устройства слота; заявка сопряжения — `slot` `None`, `name` — имя линка); lan —
# локальная сеть за шлюзом — подсеть слота или названная шлюзом в снимке, с его адресом в ней (`slot`, `name` — имя
# устройства слота); host — адрес другого интерфейса самого хоста с его маской: внешнего, моста контейнеров и
# прочих (`name` — имя интерфейса); resolver — адрес резолвера администратора; space — пространство адресов в
# туннеле, куда переводятся локальные сети шлюзов (`slots.lan_space`)
TakenBy = Literal["iface", "link", "host", "lan", "resolver", "space"]
# интерфейс не поднялся: `data.host` — отказ службы хоста `{op, code, why, detail}` (`kernel.host.host_part`) либо
# `data.ran` — исход исполнителя `{end, why, detail}` (`core.model.Ran`)
SCRIPT: Final = "script"
# резолвер на втором интерфейсе не запустился: `data.host` — отказ службы хоста либо `data.refused` — отказ
# `resolver` `{name, why, detail}`
RESOLVER: Final = "resolver"
NO_NAME: Final = "no_name"                               # свободного имени второго интерфейса не нашлось
# отказ порта `devices.Relocation.twin`: пир двойника не встал (`data.host` либо `data.refused` — отказ
# `devices.twin_add`)
PEER: Final = "peer"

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
