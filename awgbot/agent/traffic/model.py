"""model.py — типы договора модуля traffic: счётчики, пределы, добавка, месячный сброс, «на связи».

«На связи» — одно правило на всё: запись устройства на связи, если её последнее рукопожатие не
старше порога `app.online_handshake_seconds` (включительно) на опорный момент. Опорный момент один —
момент последнего опроса трафика (`st_traffic.online_polled_at`); опрос старше порога — «сейчас».
Одним моментом считаются перечень «📶 Онлайн», счётчик главной и значок карточки устройства:
между опросами значок может держаться до периода опроса.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Bytes, Max, Min, Moment, SysText

Ym = Annotated[str, Min(7), Max(7)]                      # месяц: «2026-11»
BonusText = Annotated[str, Max(32)]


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
    """Трафик профиля: сумма по его устройствам (устройства в слотах шлюзов не в счёт)."""
    profile: ProfileId
    limit: Bytes
    bonus: Bytes                                         # добавка этого месяца
    bonus_granted: bool
    month: Flow
    period: Flow
    rf_month: Flow


@dataclass(frozen=True)
class Total:
    """Месяц по всему серверу. `rf_outside` — через шлюзы вне профилей: итог счётчиков сервера
    минус сумма по устройствам (снятые устройства, первые минуты новых), не меньше нуля."""
    month: Flow
    rf_devices: Flow
    rf_server: Flow
    rf_outside: Bytes


@dataclass(frozen=True)
class RfOf:
    profile: ProfileId
    rf_month: Flow


@dataclass(frozen=True)
class ProfileMonth:
    profile: ProfileId
    month: Flow
    rf_month: Flow


@dataclass(frozen=True)
class Online:
    """Запись на связи на опорный момент (записи пары и устройство в слоте — каждая своей)."""
    device: DeviceId
    profile: ProfileId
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
class RfShown:
    """Показывать ли трафик через шлюзы: `enabled` — доступ развёрнут и включён; `visible` —
    включён либо в месяце такой трафик был; `fault` — почему учёт не идёт."""
    enabled: bool
    visible: bool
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


@dataclass(frozen=True)
class Delta:
    """Прирост счётчиков записи за опрос и её отметка связи — что едет второму серверу пары."""
    device: DeviceId
    rx: Bytes
    tx: Bytes
    rf_rx: Bytes
    rf_tx: Bytes
    handshake: Moment | None


Deltas = Annotated[list[Delta], Max(8192)]


@dataclass(frozen=True)
class DeltasApplied:
    rows: Annotated[int, Min(0)]                         # записей, к которым прирост приложен (остальных уже нет)


@dataclass(frozen=True)
class Live:
    """Свежая справка «на связи» — пробе кворума: по опросу интерфейсов сейчас, без записи."""
    online: Annotated[int, Min(0)]                       # записей устройств на связи
    flowing: bool                                        # приём растёт с прошлой справки


@dataclass(frozen=True)
class Polled:
    online: Annotated[int, Min(0)]                       # записей устройств на связи на момент опроса


def delta(prev_gen: str, gen: str, prev: int | None, cur: int) -> int:
    """Сколько прибавить к месяцу по счётчику таблицы учёта через шлюзы — одно правило на учёт
    сервера и эпизоды учёта через резервный сервер: прежнего поколения нет (первое чтение таблицы)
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
OVER_PROFILE: Final = "over_profile"                     # данные — `Over`
BONUS: Final = "bonus"                                   # запись добавки не разобрана


@dataclass(frozen=True)
class Over:
    """Данные отказа `over_profile`: предел профиля-владельца."""
    limit: Bytes


# ── настройки ────────────────────────────────────────────────────────────────
_LIMITS: Final = "agent/limits.yaml"
_SCH: Final = "agent/schedule.yaml"
# добавка при исчерпании: «N» ГБ, «N%», «N% M», 0 — без добавки; разбор и проверка — свои (`bonus_parse`,
# `Built.setting_checks`); испорченная запись читается умолчанием
BONUS_SETTING: Final = Setting("limits.traffic_bonus_gb", 100, Limits("custom", unit="gb"), _LIMITS, screen=True)
WARN_PERCENT: Final = Setting("limits.traffic_warn_percent", 80, Limits("int", 1, 100, unit="pct"), _LIMITS)
# говорить ли администратору об исчерпании и о добавке (раздел «👥 События» экрана настроек). Ключи читает агент
# (кому выпускать событие): файл — каталога агента, строка исключения раскладки, как у `notifications.email_fallback`
TELL_OVER: Final = Setting("notifications.client_events.over_limit", True, Limits("bool"), "agent/notifications.yaml",
                           screen=True)
TELL_BONUS: Final = Setting("notifications.client_events.bonus", True, Limits("bool"), "agent/notifications.yaml",
                            screen=True)
ONLINE_AFTER: Final = Setting("app.online_handshake_seconds", 300, Limits("int", 1, unit="s"), "agent/network.yaml")
POLL_MINUTES: Final = Setting("app.scheduler.traffic_poll_minutes", 5, Limits("int", 1, 1440, unit="min"), _SCH)
RESET_DAY: Final = Setting("app.scheduler.monthly_reset_day", 1, Limits("int", 1, 28), _SCH)
RESET_HOUR: Final = Setting("app.scheduler.monthly_reset_hour", 0, Limits("int", 0, 23), _SCH)
SETTINGS: Final = (BONUS_SETTING, WARN_PERCENT, TELL_OVER, TELL_BONUS, ONLINE_AFTER, POLL_MINUTES, RESET_DAY,
                   RESET_HOUR)

__all__ = ["ADMIN_PROFILE", "BONUS", "BONUS_SETTING", "Bonus", "BonusKind", "BonusText", "Delta", "Deltas",
           "DeltasApplied", "DeviceUsage", "Failed", "Flow", "Handshake", "LimitSet", "Live", "NO_DEVICE", "NO_PROFILE",
           "ONLINE_AFTER", "OVER_PROFILE", "Online", "Over", "POLL_MINUTES", "Polled", "ProfileMonth", "RESET_DAY",
           "RESET_HOUR", "RfFault", "RfFaultCode", "RfOf", "RfShown", "SETTINGS", "TELL_BONUS", "TELL_OVER", "Total",
           "Usage", "WARN_PERCENT", "Ym", "delta"]
