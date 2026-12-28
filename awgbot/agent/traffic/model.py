"""model.py — типы договора модуля traffic: счётчики, пределы, добавка, месячный сброс, «на связи».

«На связи» — одно правило на всё: запись устройства на связи, если её последнее рукопожатие не
старше порога `app.online_handshake_seconds` (включительно) на опорный момент. Опорный момент один —
момент последнего опроса трафика (`st_traffic.online_polled_at`); опрос старше порога — «сейчас».
Одним моментом считаются перечень «📶 Онлайн», счётчик главной и значок карточки устройства:
между опросами значок может держаться до периода опроса. «На связи» в счёте людей — только устройства людей:
устройство в слоте шлюза — не устройство человека (его связь — `of_gateways`), пара переезда — одно устройство.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Bytes, Max, Min, Moment, SysText

Ym = Annotated[str, Min(7), Max(7)]                      # месяц: «2026-11»


@dataclass(frozen=True)
class Flow:
    rx: Bytes                                            # от устройства
    tx: Bytes                                            # к устройству


@dataclass(frozen=True)
class DeviceUsage:
    """Трафик устройства; у пары переезда — суммой, «на связи» — по самому свежему рукопожатию."""
    device: DeviceId
    limit: Bytes                                         # предел устройства за месяц; 0 — нет
    profile_limit: Bytes                                 # предел профиля-владельца (0 — нет): «в пределах лимита профиля»
    month: Flow
    period: Flow
    rf_month: Flow                                       # из месячного — через шлюзы: rx — счётчик ↑ устройства, tx — ↓
    last_handshake: Moment | None
    online: bool                                         # на связи на опорный момент (момент последнего опроса)


@dataclass(frozen=True)
class Usage:
    """Трафик профиля: сумма по его устройствам, и снятым тоже (устройства в слотах шлюзов не в счёт)."""
    profile: ProfileId
    limit: Bytes
    bonus: Bytes                                         # добавка этого месяца
    bonus_granted: bool
    month: Flow
    period: Flow
    rf_month: Flow
    removed: Flow                                        # из `month` — снятые устройства профиля
    removed_gateways: Flow                               # снятые шлюзы профиля — не в `month`, как и живые
    resets_at: Moment                                    # ближайший назначенный сброс месячного счёта


@dataclass(frozen=True)
class Total:
    """Месяц по всему серверу. `rf_outside` — через шлюзы вне профилей: итог счётчиков сервера
    минус сумма по устройствам, снятые в ней (первые минуты новых), не меньше нуля."""
    month: Flow
    rf_devices: Flow
    rf_server: Flow
    rf_outside: Bytes


@dataclass(frozen=True)
class ProfileMonth:
    profile: ProfileId
    month: Flow
    rf_month: Flow


@dataclass(frozen=True)
class Online:
    """Устройство человека на связи на опорный момент. Устройства в слотах шлюзов здесь нет; пара переезда —
    одной строкой: видимая запись, рукопожатие — самое свежее из двух."""
    device: DeviceId
    profile: ProfileId | None                            # `None` — устройство без профиля (служебный — не профиль)
    last_handshake: Moment


@dataclass(frozen=True)
class Handshake:
    device: DeviceId
    at: Moment | None                                    # `None` — записи не было на связи ни разу


RfFaultCode = Literal["read", "apply"]                   # таблица учёта не прочитана / не поставлена


@dataclass(frozen=True)
class RfFault:
    code: RfFaultCode
    detail: SysText                                      # текст отказа службы хоста (обрезанный)


@dataclass(frozen=True)
class RfState:
    """Факты учёта РФ-доступа: `enabled` — доступ развёрнут и включён; `fault` — почему учёт не идёт. Был ли такой
    трафик в месяце — `Total.rf_server`; показывать ли — решает клиент."""
    enabled: bool
    fault: RfFault | None


BonusKind = Literal["off", "gb", "pct", "pct_cap"]


@dataclass(frozen=True)
class Bonus:
    kind: BonusKind
    gb: Annotated[int, Min(0)] = 0
    pct: Annotated[int, Min(0), Max(100)] = 0
    cap: Annotated[int, Min(0)] = 0


@dataclass(frozen=True)
class LimitSet:
    """Предел записан. `opened` — причина по трафику снята: расход ниже нового предела."""
    limit: Bytes
    opened: bool


def delta(prev_gen: str, gen: str, prev: int | None, cur: int) -> int:
    """Сколько прибавить к месяцу по счётчику таблицы учёта через шлюзы — правило учёта
    сервера: прежнего поколения нет (первое чтение таблицы)
    — 0, показание становится только базой; поколение другое, прежнего показания нет или
    показание упало при том же поколении (счётчик обнулён) — всё текущее (не меньше нуля); иначе
    — разница показаний."""
    # прежнего поколения нет вовсе (первое чтение таблицы) — только база: что накопилось до неё, в
    # месяц не идёт; показание упало при том же поколении — счётчик обнулён, и всё текущее — новое
    if not prev_gen:
        return 0
    if prev_gen != gen or prev is None or cur < prev:
        return max(0, int(cur))
    return int(cur) - int(prev)


Failed = Literal["no_profile", "no_device", "admin_profile", "over_profile", "bonus"]
NO_PROFILE: Final = "no_profile"
NO_DEVICE: Final = "no_device"
ADMIN_PROFILE: Final = "admin_profile"                   # профилю администратора предел не ставится
OVER_PROFILE: Final = "over_profile"                     # поля: `limit` — предел профиля-владельца
BONUS: Final = "bonus"                                   # запись добавки не разобрана


# ── настройки ────────────────────────────────────────────────────────────────
_LIMITS: Final = "agent/limits.yaml"
_SCH: Final = "agent/schedule.yaml"
# добавка при исчерпании: «N» ГБ, «N%», «N% M», 0 — без добавки; разбор и проверка — свои
# (`Built.setting_checks`); испорченная запись читается умолчанием
BONUS_SETTING: Final = Setting("limits.traffic_bonus_gb", 100, Limits("custom", unit="gb"), _LIMITS, settable=True)
WARN_PERCENT: Final = Setting("limits.traffic_warn_percent", 80, Limits("int", 1, 100, unit="pct"), _LIMITS)
# говорить ли администратору об исчерпании и о добавке (раздел «👥 События» экрана настроек). Ключи читает агент
# (кому выпускать событие): файл — каталога агента, строка исключения раскладки, как у `notifications.email_fallback`
TELL_OVER: Final = Setting("notifications.client_events.over_limit", True, Limits("bool"), "agent/notifications.yaml",
                           settable=True)
TELL_BONUS: Final = Setting("notifications.client_events.bonus", True, Limits("bool"), "agent/notifications.yaml",
                            settable=True)
ONLINE_AFTER: Final = Setting("app.online_handshake_seconds", 300, Limits("int", 1, unit="s"), "agent/network.yaml")
POLL_MINUTES: Final = Setting("app.scheduler.traffic_poll_minutes", 5, Limits("int", 1, 1440, unit="min"), _SCH)
RESET_DAY: Final = Setting("app.scheduler.monthly_reset_day", 1, Limits("int", 1, 28), _SCH)
RESET_HOUR: Final = Setting("app.scheduler.monthly_reset_hour", 0, Limits("int", 0, 23), _SCH)
SETTINGS: Final = (BONUS_SETTING, WARN_PERCENT, TELL_OVER, TELL_BONUS, ONLINE_AFTER, POLL_MINUTES, RESET_DAY,
                   RESET_HOUR)

__all__ = ["ADMIN_PROFILE", "BONUS", "BONUS_SETTING", "Bonus", "BonusKind",
           "DeviceUsage", "Failed", "Flow", "Handshake", "LimitSet", "NO_DEVICE", "NO_PROFILE",
           "ONLINE_AFTER", "OVER_PROFILE", "Online", "POLL_MINUTES", "ProfileMonth", "RESET_DAY",
           "RESET_HOUR", "RfFault", "RfFaultCode", "RfState", "SETTINGS", "TELL_BONUS", "TELL_OVER", "Total",
           "Usage", "WARN_PERCENT", "Ym", "delta"]
