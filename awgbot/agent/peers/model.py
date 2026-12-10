"""model.py — типы договора модуля peers: интерфейсы AWG сервера, пиры в них, служба AWG.

Интерфейсы сервера — основной (настройки `app.awg.interface`, `app.network.*`), интерфейс окна переезда (строка
таблицы `peer_iface`, его заводит и снимает `migration` операциями этого модуля; второго места записи этого факта
нет) и после финала переезда, до гашения, — прежний основной (строка с ролью `old`). Конфиг интерфейса сервера — производное: файл целиком пишет служба хоста из параметров интерфейса и пиров,
поставленных этим модулем; ручная правка файла живёт до ближайшей пересборки (`api.py`, шапка). Линки слотов —
не интерфейсы сервера: их конфиги ведут скрипты линков (`slots`), а их живые факты (рукопожатие, счётчики,
открытое конфигов) этот модуль отдаёт как владелец стороны хоста `iface`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Max, Moment, Net4, Port, WgKey, WgPriv

IfaceRole = Literal["main", "moving", "old"]             # основной / окно переезда / прежний основной до гашения
SubnetPrefix = Annotated[str, Max(11)]                   # первые три октета подсети: «10.8.2»
DeviceName = Annotated[str, Max(64)]
Endpoint = Annotated[str, Max(64)]                       # «адрес:порт» второй стороны, как его видит ядро
OptKey = Annotated[str, Max(32)]
OptValue = Annotated[str, Max(8192)]


@dataclass(frozen=True)
class Iface:
    """Интерфейс AWG сервера. `subnet` — подсеть пользователей на нём (адрес блока зондов — остаток прежней
    установки — подсетью не считается); `port` — порт приёма из конфига (`None` — не задан или конфиг не
    прочитан); `declared` — порт из настройки установки `app.network.server_port` у основного интерфейса
    (`None` — не задан): таблица файервола держит открытыми оба, когда они расходятся."""
    name: IfName
    role: IfaceRole
    subnet: Net4
    port: Port | None
    declared: Port | None


@dataclass(frozen=True)
class Opt:
    """Параметр протокола интерфейса (`Jc`, `H1`, `I1`…) как в его конфиге; пустое значение — тоже."""
    key: OptKey
    value: OptValue


@dataclass(frozen=True)
class Params:
    """Что конфигу устройства нужно от интерфейса его пира: открытый ключ сервера, общий ключ (секрет: ответ не
    пишется в журнал и не хранится), порт приёма (`None` — не задан ни в конфиге, ни в настройке), параметры
    протокола."""
    iface: IfName
    pub: WgKey
    psk: WgPriv
    port: Port | None
    opts: tuple[Opt, ...]


@dataclass(frozen=True)
class Head:
    """Открытое конфига из каталога AWG — без ключей и пиров: интерфейсы сервера, линки слотов.
    `table_off` — так выглядит линк; `joining` — штамп сопряжения; `addrs` — строки `Address` (не по форме —
    пропущены, строкой журнала)."""
    name: IfName
    port: Port | None
    table_off: bool
    joining: bool
    addrs: tuple[IfAddr4, ...]


@dataclass(frozen=True)
class Live:
    """Пир интерфейса со слов ядра."""
    pub: WgKey
    endpoint: Endpoint | None
    allowed: tuple[Net4, ...]
    handshake: Moment | None
    rx: Bytes
    tx: Bytes


@dataclass(frozen=True)
class LinkLive:
    """Линк с одним пиром со слов ядра: рукопожатие, счётчики, адрес второй стороны.
    Пира нет — всё пусто и нули."""
    handshake: Moment | None
    rx: Bytes
    tx: Bytes
    endpoint: Endpoint | None


@dataclass(frozen=True)
class Defined:
    """Интерфейс окна переезда заведён: `created` — конфиг создан этим вызовом (нет — он уже был и не тронут);
    `port` — порт приёма итогом задания подъёма (скрипт без него задание не кончает; чтение параметров интерфейса
    может не удаться, и `iface.port` тогда пуст)."""
    iface: Iface
    created: bool
    port: Port


@dataclass(frozen=True)
class Alive:
    """Живость службы AWG по последнему замеру: `ok` — основной интерфейс поднят в ядре (`None` — ещё не мерили);
    `at` — когда мерили; `down_since` — с какого момента лежит."""
    ok: bool | None
    at: Moment | None
    down_since: Moment | None


@dataclass(frozen=True)
class Back:
    """Устройство, чей пир стёрли из конфига мимо сервера: пир возвращён (в модель службы хоста, файл и ядро),
    запись устройства не тронута."""
    device: DeviceId
    name: DeviceName
    iface: IfName


@dataclass(frozen=True)
class Unknown:
    """Пир, которого сервер не заводил: записан на профиль «Устройства без пользователя» (карантин) и в модель
    службы хоста."""
    device: DeviceId
    address: Addr4
    iface: IfName


@dataclass(frozen=True)
class Taken:
    """Пир, которого сервер не заводил, с адресом устройства базы (`device` — чей адрес): в карантин не встаёт —
    снят из конфига и ядра."""
    address: Addr4
    iface: IfName
    device: DeviceId


@dataclass(frozen=True)
class Removed:
    """Пир, которого сервер не заводил, без единственного `/32` из подсети пользователей интерфейса (адреса шире,
    вне подсети, только IPv6): модель службы хоста его не примет — снят из конфига и ядра. Адреса у такого пира не
    одни, поэтому он назван ключом."""
    pub: WgKey
    iface: IfName


@dataclass(frozen=True)
class Swept:
    """Исход сверки. `back` — пиры устройств, возвращённые этой сверкой; `unknown` — чужие пиры, поставленные в
    карантин; `taken` — чужие пиры с адресом устройства, снятые; `removed` — чужие пиры без единственного адреса
    подсети, снятые (тревога вариантом `removed`); `unread` — интерфейсы, конфиг которых не прочитан (о них сверка
    ничего не решала)."""
    back: list[Back]
    unknown: list[Unknown]
    taken: list[Taken]
    removed: list[Removed]
    unread: list[IfName]


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`) ──
# autostart_off: юнит интерфейса не в автозагрузке (данные: `iface`); silent: основной интерфейс не поднят в ядре
# (`iface`); conf_unreadable: конфиг основного интерфейса не читается (`iface`, `why` — код службы хоста)
RemarkCode = Literal["autostart_off", "silent", "conf_unreadable"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_IFACE: Final = "no_iface"                             # такого интерфейса сервера нет (`data.iface`)
ADDRESS: Final = "address"                               # адрес пира не из подсети интерфейса (`data.address`)
MAIN: Final = "main"                                     # основной интерфейс так не трогается (`data.iface`)
DOWN: Final = "down"                                     # конфиг уже был, а юнит не включён или не активен (`data.active` — слово systemd)
SCRIPT: Final = "script"                               # заведение интерфейса не удалось: `data.end`, `data.ran_why`
                                                         # (`core.model.Why`), `data.detail` (SysText)
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`; «занято тем же заданием» —
# её `busy{why: job, kind}` как есть

# ── настройки ────────────────────────────────────────────────────────────────
# имя интерфейса,
# подсеть и порт без `hot`: правка руками ждёт перезапуска, запись финала переезда (`iface_promote`) действует сразу
_NET: Final = "agent/network.yaml"
_MON: Final = "agent/monitoring.yaml"
AWG_INTERFACE: Final = Setting("app.awg.interface", "awg0", Limits("str", max=15), _NET, hot=False, restore="current")
SUBNET_PREFIX: Final = Setting("app.network.subnet_prefix", "10.8.1", Limits("str", max=11), _NET, hot=False, restore="line")
SUBNET_CIDR: Final = Setting("app.network.subnet_cidr", "", Limits("str", form="net4"), _NET, hot=False, restore="line")
SERVER_PORT: Final = Setting("app.network.server_port", 0, Limits("int", 0, 65535), _NET, hot=False, restore="line")
DOWN_ALERT_MINUTES: Final = Setting("app.monitoring.service_failure_alert_minutes", 5,
                                    Limits("int", 1, 1440, unit="min"), _MON, settable=True)
DOWN_ALERT_LOUD: Final = Setting("app.monitoring.service_failure_alert_loud", True, Limits("bool"), _MON, settable=True)
SETTINGS: Final = (AWG_INTERFACE, SUBNET_PREFIX, SUBNET_CIDR, SERVER_PORT, DOWN_ALERT_MINUTES, DOWN_ALERT_LOUD)
