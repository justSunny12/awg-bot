"""model.py — типы договора модуля subscription.

Подписка профиля — срок: начало, конец, вид периода, жива она или истекла.
К сроку привязаны отсрочка (раз за годовой период владелец сам сдвигает конец,
долг вычитается из следующего периода) и приостановка (срок стоит, доступ
закрыт; дни приостановки — со счёта, который пополняется оплатой периода).

Открытая приостановка администратора — без срока: конец периода на её время
пуст, настоящий хранится в `Pause.saved_end`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.proto.types import Max, Min, Moment

Kind = Literal["day", "week", "month", "year", "never"]
# Наименьшая длина периода в днях (месяц — февраль). Продление даёт только виды длиннее
# долга отсрочки: долг вычитается из нового периода, и он не должен уйти в минус.
KIND_MIN_DAYS: Final[Mapping[str, int]] = {"day": 1, "week": 7, "month": 28, "year": 365}
Status = Literal["active", "expired"]
PauseMode = Literal["user", "admin_fixed", "admin_open"]
Days = Annotated[int, Min(1), Max(3650)]
AdminDays = Annotated[int, Min(0), Max(3650)]            # приостановка администратора: 0 — без срока
ResumeCode = Annotated[str, Min(4), Max(64)]             # код выхода из приостановки письмом
Profiles = Annotated[list[ProfileId], Max(1000)]


@dataclass(frozen=True)
class Pause:
    mode: PauseMode
    since: Moment
    reserved_days: Annotated[int, Min(0)]                # на сколько сдвинут конец; у открытой — 0
    saved_end: Moment | None                             # открытая: конец периода, каким он был


@dataclass(frozen=True)
class Sub:
    profile: ProfileId
    kind: Kind | None                                    # `None` — у служебного профиля подписки нет
    start: Moment | None
    end: Moment | None                                   # `None` — без срока либо открытая приостановка
    status: Status
    grace_used: bool                                     # отсрочку в этом периоде брали
    grace_debt_s: Annotated[int, Min(0)]                 # долг отсрочки, секунд: вычтется из следующего периода
    pause: Pause | None                                  # идущая приостановка
    pause_balance: Annotated[int, Min(0)]                # дней на счёте приостановки
    pause_used: Annotated[int, Min(0)]                   # дней приостановки, израсходованных за период


CreditReason = Literal["credited", "cap", "expired", "grace", "none"]


@dataclass(frozen=True)
class Credit:
    """Счёт приостановки после оплаты периода. `reason`: `credited` — начислено
    (меньше полного — упёрлись в потолок); `cap` — счёт уже на потолке;
    `expired`, `grace` — месячное начисление не положено: подписка истекала или
    в закрываемом периоде брали отсрочку; `none` — у этого вида периода счёта нет."""
    kind: Kind
    before: Annotated[int, Min(0)]
    after: Annotated[int, Min(0)]
    cap: Annotated[int, Min(0)]
    reason: CreditReason


Side = Literal["owner", "holder", "admin"]
By = Literal["owner", "admin"]                           # кто снял приостановку: вариант слова держателям
What = Literal[
    "extended",              # подписка продлена: `end` (`None` — без срока), `credit`
    "expired",               # подписка истекла
    "expiring",              # скоро истечёт: `minutes` — сколько осталось, `threshold` — достигнутый порог,
                             # `grace_offer` — предложить отсрочку
    "access_back",           # держателю: доступ устройства вернулся
    "access_stopped",        # держателю: доступ устройства закрыт — подписка владельца истекла
    "pause_started",         # держателю: владелец приостановил подписку
    "pause_ended",           # держателю: приостановка снята, доступ вернулся
    "pause_auto_ended",      # владельцу: приостановка кончилась по сроку — `days`, `end`
    "pause_ended_by_code",   # владельцу: приостановка снята кодом из письма — `days`
]


@dataclass(frozen=True)
class Tell:
    """Кому сказать и о чём. `profile` — о чьей подписке речь (владельцу —
    он и адресат); `device` — устройство держателя-адресата."""
    to: Side
    what: What
    profile: ProfileId
    device: DeviceId | None = None
    end: Moment | None = None
    days: int | None = None
    minutes: int | None = None
    threshold: int | None = None                         # самый строгий из достигнутых порогов, минут до конца
    grace_offer: bool = False
    credit: Credit | None = None


@dataclass(frozen=True)
class Extended:
    end: Moment | None                                   # новый конец; `None` — без срока
    credit: Credit
    tell: list[Tell]


@dataclass(frozen=True)
class DatesSet:
    start: Moment
    end: Moment | None
    status: Status
    tell: list[Tell]


@dataclass(frozen=True)
class DaysPlan:
    """Что даст профилю продление на N дней. Бессрочной — ничего (`unlimited`);
    истёкшей — от сегодня (`from_now`), а не от прежнего конца."""
    profile: ProfileId
    old_end: Moment | None
    new_end: Moment | None
    from_now: bool
    unlimited: bool


@dataclass(frozen=True)
class DaysAdded:
    plan: list[DaysPlan]
    tell: list[Tell]


@dataclass(frozen=True)
class Paused:
    """Приостановка пользователя началась. `code` — код выхода письмом:
    показывается один раз."""
    reserved_days: Annotated[int, Min(1)]
    code: ResumeCode
    tell: list[Tell]


@dataclass(frozen=True)
class Resumed:
    profile: ProfileId
    days: Annotated[int, Min(0)]                         # сколько дней приостановка шла по факту
    end: Moment | None                                   # конец периода после пересчёта
    tell: list[Tell]


@dataclass(frozen=True)
class Expiring:
    profile: ProfileId
    left_s: Annotated[int, Min(0)]


@dataclass(frozen=True)
class ExpiryReport:
    expired: list[ProfileId]                             # истекли этим тактом
    tell: list[Tell]


# причины отказов `failed{why}`
NO_PROFILE: Final = "no_profile"
KIND: Final = "kind"                                     # такого вида периода в настройках установки нет
# продление не даётся (до любых изменений):
UNLIMITED: Final = "unlimited"                           # подписка без срока — срок ей задаёт правка дат
OPEN_PAUSE: Final = "open_pause"                         # открытая приостановка администратора: сначала её снимают
FOREVER: Final = "forever"                               # вид `never`: бессрочной подписку делает правка дат
DEBT: Final = "debt"                                     # вид не длиннее долга отсрочки; `days` — долг в днях
NO_OFFER: Final = "no_offer"                             # отсрочка не положена: истекла, уже брали, не годовая
NO_PAUSE: Final = "no_pause"                             # приостановку не взять: уже идёт, счёт пуст, срока нет
NOT_PAUSED: Final = "not_paused"                         # приостановки нет
# причина отказа `denied{why}`
ADMIN_PAUSE: Final = "admin_pause"                       # приостановку администратора владелец не снимает
