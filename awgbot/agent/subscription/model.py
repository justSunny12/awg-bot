"""model.py — типы договора модуля subscription: срок, отсрочка, приостановка."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Hidden, Max, Min, Moment

Kind = Literal["day", "week", "month", "year", "never"]
KIND_MIN_DAYS: Final[dict[Kind, int]] = {"day": 1, "week": 7, "month": 28, "year": 365}
Status = Literal["active", "expired"]
PauseMode = Literal["user", "admin_fixed", "admin_open"]
Days = Annotated[int, Min(1), Max(3650)]
AdminDays = Annotated[int, Min(0), Max(3650)]            # приостановка администратора: 0 — без срока
ResumeCode = Annotated[str, Min(4), Max(64), Hidden()]   # секрет: показывается один раз
KindText = Annotated[str, Max(64)]                       # подпись вида периода из настроек; пусто — назовёт показ


@dataclass(frozen=True)
class Pause:
    """Идущая приостановка. Срок на ней заморожен: замороженный конец — конец срока без учёта
    приостановки (у приостановки владельца и срочной — записанный конец минус взятые дни, у
    открытой — сохранённый конец); снятие даёт замороженный конец плюс её дни по факту. Продление
    сдвигает замороженный конец, приостановку не снимая (`Api.extend`)."""
    mode: PauseMode
    since: Moment
    reserved_days: Annotated[int, Min(0)]                # на сколько сдвинут конец; у открытой — 0
    until: Moment | None                                 # когда кончится сама; `None` — открытая
    frozen_s: Annotated[int, Min(0)]                     # замороженный остаток: от `since` до замороженного конца,
                                                         # секунд (на приостановке не убывает); без срока — 0


@dataclass(frozen=True)
class GraceState:
    used: bool                                           # отсрочку в этом периоде брали
    debt_s: Annotated[int, Min(0)]                       # долг отсрочки, секунд (все взятые дни):
                                                         # вычтется из следующего периода
    offer_days: Annotated[int, Min(0)]                   # на сколько дней её можно взять сейчас; 0 — не положена


@dataclass(frozen=True)
class Sub:
    """Подписка профиля. У профиля без строки срока (служебный, держатель, заведённый без
    срока) — без срока: `kind`, `start`, `end` пусты, `status` — `active`."""
    profile: ProfileId
    kind: Kind | None
    start: Moment | None
    end: Moment | None                                   # как записан: `None` — без срока либо открытая приостановка
    end_shown: Moment | None                             # настоящий конец: у открытой приостановки — сохранённый
    status: Status                                       # `expired` — записано тактом сроков либо конец уже прошёл по часам агента
    left_s: Annotated[int, Min(0)]                       # секунд до `end_shown`; без срока и истёкшей — 0
    warned: bool                                         # о скором конце этого периода владельцу уже говорили
    grace: GraceState
    pause: Pause | None                                  # не администратору скрытой приостановки нет
    pause_balance: Annotated[int, Min(0)]                # дней на счёте приостановки
    pause_used: Annotated[int, Min(0)]
    can_pause: bool                                      # владелец может приостановить сейчас
    can_resume: bool                                     # идёт приостановка владельца: он может её снять


@dataclass(frozen=True)
class OwnerTerms:
    """Подписка владельца переданного устройства глазами держателя: статус, конец периода
    (истёкшую подписку экран узнаёт и до такта сроков) и вид идущей приостановки. Счёта
    приостановки, отсрочки и вида периода держатель не видит."""
    profile: ProfileId
    status: Status
    # конец периода; `None` — без срока или открытая приостановка; скрытой приостановки — настоящий конец
    end: Moment | None
    pause: PauseMode | None                              # вид идущей приостановки; `None` — её нет или скрыта


@dataclass(frozen=True)
class Rules:
    """Правила приостановки и отсрочки установки — словам экранов."""
    pause_month_days: int
    pause_total_days: int
    grace_days: int


@dataclass(frozen=True)
class KindLabel:
    """Вид периода установки и его подпись из настроек (`subscription.period_labels`)."""
    kind: Kind
    label: KindText


CreditReason = Literal["credited", "cap", "expired", "grace", "none"]


@dataclass(frozen=True)
class Credit:
    kind: Kind
    before: Annotated[int, Min(0)]
    after: Annotated[int, Min(0)]
    cap: Annotated[int, Min(0)]
    reason: CreditReason


@dataclass(frozen=True)
class Extended:
    end: Moment | None
    credit: Credit


@dataclass(frozen=True)
class DatesSet:
    start: Moment
    end: Moment | None
    status: Status


@dataclass(frozen=True)
class DaysPlan:
    profile: ProfileId
    old_end: Moment | None
    new_end: Moment | None
    from_now: bool
    unlimited: bool


@dataclass(frozen=True)
class DaysAdded:
    """`plan` — что начислено этим вызовом (повтор под тем же ключом идемпотентности — тот же исход)."""
    plan: list[DaysPlan]


@dataclass(frozen=True)
class GraceTaken:
    until: Moment
    days: Annotated[int, Min(1)]


@dataclass(frozen=True)
class Paused:
    """Приостановка владельца началась. Кода выхода письмом в ответе нет: его выпускает
    `subscription.resume_code` — повтор заведения тем же ключом отдаёт этот ответ целиком."""
    reserved_days: Annotated[int, Min(1)]
    until: Moment


@dataclass(frozen=True)
class Resumed:
    profile: ProfileId
    days: Annotated[int, Min(0)]                         # сколько дней приостановка шла по факту
    end: Moment | None


@dataclass(frozen=True)
class Expiring:
    profile: ProfileId
    left_s: Annotated[int, Min(0)]
    end: Moment                                          # сам срок: из остатка его не собрать — секунды усечены


Failed = Literal["no_profile", "kind", "unlimited", "forever", "debt", "no_offer", "no_pause", "not_paused"]
NO_PROFILE: Final = "no_profile"
KIND: Final = "kind"                                     # данные — `KindData`
UNLIMITED: Final = "unlimited"                           # подписка без срока: продлевать нечего
FOREVER: Final = "forever"
DEBT: Final = "debt"                                     # вид не длиннее долга отсрочки; данные — `Debt`
NO_OFFER: Final = "no_offer"
NO_PAUSE: Final = "no_pause"
NOT_PAUSED: Final = "not_paused"
# `denied{why}`
Denied = Literal["admin_pause"]
ADMIN_PAUSE: Final = "admin_pause"                       # приостановку администратора владелец не снимает


@dataclass(frozen=True)
class KindData:
    kind: Kind


@dataclass(frozen=True)
class Debt:
    days: Annotated[int, Min(0)]


# ── настройки ────────────────────────────────────────────────────────────────
# Подписи периодов и порогов — значения настроек, какими их записал человек (в коде умолчаний-слов нет: пусто —
# слова подставляет показ). Пороги — исключение: их умолчание равно шаблону поставки, чтобы убранный из файла ключ
# не оставлял пользователей без предупреждений о конце подписки.
_SUB: Final = "agent/subscription.yaml"
KINDS: Final = Setting("subscription.period_choices", ["day", "week", "month", "year", "never"], Limits("list"), _SUB,
                       hot=False)
KIND_LABELS: Final[Setting[dict[str, str]]] = Setting("subscription.period_labels", {}, Limits("map"), _SUB, hot=False)
# пороги предупреждения о скором конце: пары [минуты, подпись]; шлются только пороги короче периода. В файле настроек —
# список пар (списки YAML `[минуты, подпись]`); к `list[tuple[int, str]]` их приводит разбор настройки (`settings`, вид
# `list`): модуль получает уже кортежи
THRESHOLDS: Final[Setting[list[tuple[int, str]]]] = Setting(
    "subscription.notify_thresholds_minutes",
    [(43200, "30 дней"), (20160, "14 дней"), (10080, "7 дней"), (1440, "1 день"), (120, "2 часа")],
    Limits("list"), _SUB, hot=False)
GRACE_DAYS: Final = Setting("grace.grace_days", 14, Limits("int", 1, 365, unit="d"), "agent/grace.yaml", settable=True)
PAUSE_YEAR: Final = Setting("pause.pause_max_total_days", 28, Limits("int", 1, 365, unit="d"), "agent/pause.yaml",
                            settable=True)
PAUSE_MONTH: Final = Setting("pause.monthly_pause_days", 2, Limits("int", 0, 31, unit="d"), "agent/pause.yaml",
                             settable=True)
# потолок счёта дней приостановки — столько начислений: годовых и ежемесячных
YEARS_HELD: Final = 2
MONTHS_HELD: Final = 12
CODE_LEN: Final = Setting("email.resume_code_len", 8, Limits("int", 6, 16), "agent/mail.yaml", settable=True)
# период такта писем с кодом выхода (`subscription.mail_codes`): свойство такта, а не ящика — ключ объявлен здесь, файл
# — почты (`agent/mail.yaml`); ящик (`notify.mail`) его не читает
MAIL_POLL_S: Final = Setting("email.poll_interval_sec", 60, Limits("int", 60, 3600, unit="s"), "agent/mail.yaml",
                             settable=True)
# говорить ли администратору о взятой отсрочке (раздел «👥 События»): ключ читает агент — файл каталога агента,
# строка исключения раскладки, как у `notifications.email_fallback`
TELL_GRACE: Final = Setting("notifications.client_events.grace", True, Limits("bool"), "agent/notifications.yaml",
                            settable=True)
EXPIRY_MINUTES: Final = Setting("app.scheduler.expiry_check_minutes", 60, Limits("int", 1, 1440, unit="min"),
                                "agent/schedule.yaml")
SETTINGS: Final = (KINDS, KIND_LABELS, THRESHOLDS, GRACE_DAYS, PAUSE_YEAR, PAUSE_MONTH, CODE_LEN, MAIL_POLL_S,
                   TELL_GRACE, EXPIRY_MINUTES)

__all__ = ["ADMIN_PAUSE", "AdminDays", "CODE_LEN", "Credit", "CreditReason", "DEBT", "DatesSet", "Days", "DaysAdded",
           "DaysPlan", "Debt", "Denied", "EXPIRY_MINUTES", "Expiring", "Extended", "FOREVER", "Failed", "GRACE_DAYS",
           "GraceState", "GraceTaken", "KIND", "KINDS", "KIND_LABELS", "KIND_MIN_DAYS", "Kind", "KindData", "KindLabel",
           "KindText", "MAIL_POLL_S", "MONTHS_HELD", "NOT_PAUSED", "NO_OFFER", "NO_PAUSE", "NO_PROFILE", "OwnerTerms", "PAUSE_MONTH",
           "PAUSE_YEAR", "Pause", "PauseMode", "Paused", "ResumeCode", "Resumed", "Rules", "Sub", "Status", "TELL_GRACE",
           "THRESHOLDS", "UNLIMITED", "YEARS_HELD"]
