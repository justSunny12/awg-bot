"""model.py — типы договора модуля traffic.

Счётчики устройства ведутся за календарный месяц (по ним — пределы) и за
период подписки. Трафик через шлюзы («РФ») считается отдельно: по устройствам
и итогом сервера. Предел — сумма в обе стороны за месяц; 0 — предела нет.
Профилю, исчерпавшему предел, раз в месяц выдаётся добавка, если она включена.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.proto.types import Bytes, Max, Min, Moment

Ym = Annotated[str, Min(7), Max(7)]                      # месяц: «2026-11»
BonusText = Annotated[str, Max(32)]


@dataclass(frozen=True)
class Flow:
    rx: Bytes                                            # от устройства
    tx: Bytes                                            # к устройству


@dataclass(frozen=True)
class DeviceUsage:
    device: DeviceId
    limit: Bytes                                         # предел устройства за месяц; 0 — нет
    month: Flow
    period: Flow
    rf_month: Flow                                       # из месячного — через шлюзы
    last_handshake: Moment | None
    online: bool                                         # на связи: рукопожатие не старше порога на момент чтения


@dataclass(frozen=True)
class Usage:
    """Трафик профиля: сумма по его устройствам (устройства в слотах шлюзов не в счёт)."""
    profile: ProfileId
    limit: Bytes                                         # предел профиля за месяц; 0 — нет
    bonus: Bytes                                         # добавка этого месяца
    bonus_granted: bool                                  # добавку в этом месяце уже выдавали
    month: Flow
    period: Flow
    rf_month: Flow


@dataclass(frozen=True)
class Total:
    """Месяц по всему серверу. `rf_server` — итог счётчиков сервера: больше суммы
    по устройствам, если через шлюзы ходил кто-то вне профилей."""
    month: Flow
    rf_devices: Flow
    rf_server: Flow


@dataclass(frozen=True)
class RfOf:
    profile: ProfileId
    rf_month: Flow


@dataclass(frozen=True)
class ProfileMonth:
    """Месяц профиля-владельца для перечня администратора: сумма по его устройствам
    (устройства в слотах шлюзов не в счёт)."""
    profile: ProfileId
    month: Flow
    rf_month: Flow


@dataclass(frozen=True)
class Online:
    """Запись устройства на связи. Записи пары переезда и устройство в слоте шлюза —
    каждая своей записью, со своим рукопожатием. В перечень запись попадает по моменту
    опроса; `online` — на связи ли она и по часам на момент чтения (тем же правилом, что
    у устройства в `DeviceUsage`): между опросами рукопожатие могло выйти за порог."""
    device: DeviceId
    profile: ProfileId                                   # владелец
    last_handshake: Moment
    online: bool


@dataclass(frozen=True)
class RfShown:
    """Показывать ли трафик через шлюзы: `enabled` — доступ через шлюзы развёрнут и
    включён; `visible` — строка на главной (включён, либо в месяце такой трафик
    был); `error` — почему учёт не идёт (кодовое слово службы хоста; пусто — идёт)."""
    enabled: bool
    visible: bool
    error: Annotated[str, Max(200)]


BonusKind = Literal["off", "gb", "pct", "pct_cap"]


@dataclass(frozen=True)
class Bonus:
    """Добавка при исчерпании предела: `gb` — ровно столько ГБ; `pct` — процент
    предела вверх до целых ГБ, не больше половины предела; `pct_cap` — процент,
    не больше `cap` ГБ."""
    kind: BonusKind
    gb: Annotated[int, Min(0)] = 0
    pct: Annotated[int, Min(0), Max(100)] = 0
    cap: Annotated[int, Min(0)] = 0


Side = Literal["owner", "holder", "admin"]
What = Literal[
    "device_over",           # предел устройства исчерпан, устройство закрыто
    "device_warn",           # устройство дошло до порога предупреждения: `percent`
    "profile_over",          # предел профиля (с добавкой) исчерпан, профиль закрыт
    "profile_limit_off",     # то же, а добавка выключена
    "profile_warn",          # профиль дошёл до порога предупреждения: `percent`
    "bonus",                 # выдана добавка: `amount`
    "admin_device_over",     # администратору о своём устройстве: предел исчерпан (не закрывается)
    "admin_profile_over",    # администратору о своём профиле: предел исчерпан (не закрывается)
    "month_reset",           # месяц начался заново: `limit` профиля и `devices` с пределами
]


@dataclass(frozen=True)
class Tell:
    """Кому сказать и о чём. `profile` — о чьём трафике речь (владельцу — он и
    адресат); `device` — устройство, о котором речь; держателю — его устройство."""
    to: Side
    what: What
    profile: ProfileId
    device: DeviceId | None = None
    percent: int | None = None
    amount: Bytes | None = None
    limit: Bytes | None = None
    devices: tuple[DeviceId, ...] = ()


@dataclass(frozen=True)
class LimitSet:
    """Предел записан. `opened` — причина блокировки по трафику снята: расход
    ниже нового предела."""
    limit: Bytes
    opened: bool


@dataclass(frozen=True)
class PollReport:
    """Такт опроса. `online` — устройств на связи; `first_seen` — устройства,
    впервые вышедшие на связь в окне переезда на новый интерфейс."""
    online: Annotated[int, Min(0)]
    first_seen: list[DeviceId]


@dataclass(frozen=True)
class LimitsReport:
    tell: list[Tell]


@dataclass(frozen=True)
class ResetReport:
    month: Ym                                            # закрытый месяц
    tell: list[Tell]


def delta(prev_gen: str, gen: str, prev: int | None, cur: int) -> int:
    """Сколько прибавить к месяцу по одному счётчику таблицы учёта через шлюзы:
    поколения не было — только база; поколение другое — всё текущее; базы нет —
    всё текущее; показание упало — всё текущее; иначе разность.

    Одно правило на учёт сервера и на эпизоды учёта через резервный сервер:
    показания только читаются и обнуляются перезагрузкой или `flush ruleset`."""
    if not prev_gen:
        return 0
    if prev_gen != gen or prev is None or cur < prev:
        return max(0, int(cur))
    return int(cur) - int(prev)


# причины отказов `failed{why}`
NO_PROFILE: Final = "no_profile"
NO_DEVICE: Final = "no_device"
ADMIN_PROFILE: Final = "admin_profile"                   # профилю администратора предел не ставится
OVER_PROFILE: Final = "over_profile"                     # предел устройства выше предела профиля (`data.limit`)
BONUS: Final = "bonus"                                   # запись добавки не разобрана
