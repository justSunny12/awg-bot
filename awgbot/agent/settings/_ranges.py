"""_ranges.py — таблица допустимого: что можно записать под каждым ключом.

Пределы и ряды — те же, что у ввода в чате: границы разделов настроек, ряды
кнопок-циклов и выбора, проверки слов (адрес, имя, адрес почты). Число,
которое человек вводит в одних единицах, а файл хранит в других (молчание линка:
ввод в минутах, файл — в секундах), здесь — в единицах файла.

Ключа нет в таблице — пишется только тумблер и только поверх тумблера или
пустого места: так кнопка-тумблер прежних выпусков, которой уже нет на экранах,
по-прежнему переворачивает своё значение, но не перепишет строку, число или
целый раздел файла.
"""
from __future__ import annotations

import ipaddress
import re
import typing
from dataclasses import dataclass, field
from typing import Callable, Final, Literal, Mapping

from awgbot.agent.backups.model import Channel
from awgbot.agent.settings.model import (ADDRESS, CHOICE, EMPTY, FORMAT, HOST, IP_TYPO, KEY, LONG, NOT_TOGGLE,
                                         RANGE)

RuleKind = Literal["bool", "int", "str", "bonus"]
Check = Callable[[str], "Bad | None"]

_KEY: Final = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")
_BOOL: Final = {"true": True, "false": False}
# так тумблер пишут в файле руками: поверх этого (и поверх пустого места) тумблер пишется
_TOGGLE_WORDS: Final = frozenset({"1", "0", "true", "false", "yes", "no", "on", "off", ""})
_HOSTNAME: Final = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+")
SERVER_NAME_MAX: Final = 64
MAIL_MAX: Final = 254


class Bad(Exception):
    """Значение не прошло таблицу: причина словом договора и её аргументы."""

    def __init__(self, why: str, **data: object) -> None:
        super().__init__(why)
        self.why: Final = why
        self.data: Final[dict[str, object]] = dict(data)


@dataclass(frozen=True)
class Rule:
    """Что допустимо под ключом: вид значения в файле, пределы числа, ряд значений,
    проверка слова. `bonus` — запись добавки при исчерпании («N», «N%», «N% M», «0»):
    разбирает её модуль трафика."""
    kind: RuleKind
    lo: int | None = None
    hi: int | None = None
    choices: tuple[object, ...] = ()
    check: Check | None = field(default=None, compare=False)


def key_ok(key: str) -> bool:
    """Ключ вида «<файл>.<путь>»."""
    return bool(_KEY.fullmatch(key))


# ── проверки слов ────────────────────────────────────────────────────────────

def _server_host(text: str) -> Bad | None:
    """Домен в ссылках пользователей: IP или доменное имя. «10.8.1.300» — опечатка в
    адресе, а не имя: цифры и точки проходят проверку имени, и ссылка ушла бы в никуда."""
    if not text:
        return Bad(EMPTY)
    try:
        ipaddress.ip_address(text)
        return None
    except ValueError:
        pass
    if re.fullmatch(r"[0-9.]+", text):
        return Bad(IP_TYPO)
    if _HOSTNAME.fullmatch(text):
        return None
    return Bad(HOST)


def _server_name(text: str) -> Bad | None:
    if not text:
        return Bad(EMPTY)
    return None if len(text) <= SERVER_NAME_MAX else Bad(LONG, max=SERVER_NAME_MAX)


def _ip(text: str) -> Bad | None:
    """Один IP-адрес без зоны IPv6: в зоне любые знаки, а значение идёт в конфиги."""
    try:
        if "%" in text:
            raise ValueError(text)
        ipaddress.ip_address(text)
    except ValueError:
        return Bad(ADDRESS)
    return None


def _dns_first(text: str) -> Bad | None:
    return Bad(EMPTY) if not text else _ip(text)


def _dns_second(text: str) -> Bad | None:
    """Второй адрес резолвера: пусто — его нет (так он и возвращается, если запись
    первого не прошла, а второго до правки не было)."""
    return None if not text else _ip(text)


def _mail(text: str) -> Bad | None:
    """Адрес почты для кода; пусто — код идёт на сам ящик."""
    t = text.strip()
    if not t:
        return None
    ok = "@" in t and "." in t.rsplit("@", 1)[-1] and " " not in t and len(t) <= MAIL_MAX
    return None if ok else Bad(ADDRESS)


# ── таблица ──────────────────────────────────────────────────────────────────

_TOGGLE: Final = Rule("bool")
_HOUR: Final = Rule("int", 0, 23)
_PERCENT: Final = Rule("int", 1, 100)
_MINUTES: Final = Rule("int", 1, 1440)

RULES: Final[Mapping[str, Rule]] = {
    # «🔔 Уведомления»
    "quiet_hours.quiet_hours_enabled": _TOGGLE,
    "quiet_hours.quiet_hours_start": _HOUR,
    "quiet_hours.quiet_hours_end": _HOUR,
    "resource_alerts.enabled": _TOGGLE,
    "resource_alerts.thresholds_percent.cpu": _PERCENT,
    "resource_alerts.thresholds_percent.ram": _PERCENT,
    "resource_alerts.thresholds_percent.disk": _PERCENT,
    "notifications.email_fallback": _TOGGLE,
    "app.gateway.temp_alert_c": Rule("int", 40, 100),
    # «👥 События»
    "notifications.client_events.activation": _TOGGLE,
    "notifications.client_events.grace": _TOGGLE,
    "notifications.client_events.over_limit": _TOGGLE,
    "notifications.client_events.bonus": _TOGGLE,
    # «🩺 Мониторинг»; молчание линка — в секундах (ввод — от 1 до 1440 минут)
    "app.scheduler.monitor_minutes": _MINUTES,
    "app.monitoring.alert_streak": Rule("int", 1, 100),
    "app.monitoring.service_failure_alert_minutes": _MINUTES,
    "app.monitoring.service_failure_alert_loud": _TOGGLE,
    "app.gateway.monitor_minutes": _MINUTES,
    "app.gateway.handshake_max_age": Rule("int", 60, 86400),
    "app.gateway.link_alert_loud": _TOGGLE,
    # «✉️ E-mail»: опрос и длина кода — кнопками-циклами внутри пределов раздела
    "email.resume_enabled": _TOGGLE,
    "email.resume_address": Rule("str", check=_mail),
    "email.poll_interval_sec": Rule("int", 60, 3600),
    "email.resume_code_len": Rule("int", 6, 16),
    # «💾 Бэкапы»
    "app.scheduler.backup_enabled": _TOGGLE,
    "app.scheduler.backup_channel": Rule("str", choices=typing.get_args(Channel)),      # куда шлёт модуль копий
    "app.scheduler.backup_day": Rule("int", 1, 28),
    "app.scheduler.backup_hour": _HOUR,
    # «⬆️ Обновления»
    "updates.poll_schedule": Rule("str", choices=("day", "week", "month")),
    # «💳 Подписки»
    "limits.traffic_bonus_gb": Rule("bonus"),
    "grace.grace_days": Rule("int", 1, 365),
    "pause.pause_max_total_days": Rule("int", 1, 365),
    "pause.monthly_pause_days": Rule("int", 0, 31),
    # «🖥 Сервер AWG»: MTU — 1280 (минимум IPv6) … 1500 (Ethernet без запаса на заголовки туннеля)
    "app.network.server_host": Rule("str", check=_server_host),
    "app.client_config.server_name": Rule("str", check=_server_name),
    "app.client_config.dns1": Rule("str", check=_dns_first),
    "app.client_config.dns2": Rule("str", check=_dns_second),
    "app.client_config.mtu": Rule("int", 1280, 1500),
    # «🔀 VPN-транзит»: такт зонда, окно, порог доступности, обновление списков — кнопками из рядов
    "app.routing.enabled": _TOGGLE,
    "app.routing.failover.enabled": _TOGGLE,
    "app.routing.probe_seconds": Rule("int", choices=(30, 45, 60)),
    "app.routing.failover.window_samples": Rule("int", choices=(5, 10, 20)),
    "app.routing.failover.min_availability": Rule("int", choices=(25, 50, 75)),
    "app.routing.lists_refresh_hours": Rule("int", choices=(3, 6, 12, 24)),
    # «🛟 Резерв»
    "reserve.ready": _TOGGLE,
    "reserve.rf_via_mine": _TOGGLE,
    "reserve.return": Rule("str", choices=("immediate", "button")),
}


# ── разбор ───────────────────────────────────────────────────────────────────

def toggle_over(found: bool, held: object) -> bool:
    """Поверх `held` можно записать тумблер: ключа нет, значение пустое, тумблер или
    слово тумблера, вписанное руками."""
    if not found or held is None or isinstance(held, bool):
        return True
    return str(held).strip().lower() in _TOGGLE_WORDS


def parse_bool(text: str) -> bool:
    if text not in _BOOL:
        raise Bad(FORMAT)
    return _BOOL[text]


def parse(key: str, rule: Rule, text: str) -> object:
    """Слово `text` → значение файла под ключом по правилу; не прошло — `Bad`.
    Добавку (`bonus`) разбирает вызывающий: правило у модуля трафика."""
    if rule.kind == "bool":
        return parse_bool(text)
    if rule.kind == "int":
        try:
            number = int(text)
        except ValueError:
            raise Bad(FORMAT) from None
        if rule.lo is not None and rule.hi is not None and not rule.lo <= number <= rule.hi:
            raise Bad(RANGE, lo=rule.lo, hi=rule.hi)
        if rule.choices and number not in rule.choices:
            raise Bad(CHOICE, choices=list(rule.choices))
        return number
    if rule.kind == "str":
        if rule.choices and text not in rule.choices:
            raise Bad(CHOICE, choices=list(rule.choices))
        bad = rule.check(text) if rule.check is not None else None
        if bad is not None:
            raise bad
        return text
    raise Bad(KEY, key=key)


def unlisted(key: str, text: str, found: bool, held: object) -> bool:
    """Ключ вне таблицы: только тумблер и только поверх тумблера или пустого места."""
    value = parse_bool(text)
    if not toggle_over(found, held):
        raise Bad(NOT_TOGGLE, key=key)
    return value
