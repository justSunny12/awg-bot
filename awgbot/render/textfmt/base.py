"""base.py — часть пакета textfmt (см. __init__): экранирование, ссылки на
экраны, объёмы, ссылка на человека, склонения.

Ссылка на профиль — от простых значений: чей профиль — администратора, решает
вызывающий по ответу агента. Строка состояния доступа — `render/profiles/card`,
значок устройства — `render/device_label`."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from awgbot.render.units import amount, plural_ru, unit_for, volume
from awgbot.render import links as _links


def deep_link(bot_username: str, payload: str, label: str) -> str:
    """Кликабельный текст в сообщении бота — только ссылка. Deep-link на самого
    себя: нажатие шлёт «/start <payload>», бот команду удаляет и открывает экран.
    Без username — просто текст."""
    if not bot_username:
        return _e(label)
    return f'<a href="https://t.me/{bot_username}?start={payload}">{_e(label)}</a>'


def profile_link(name: str, profile: int, bot_username: str, *, admin: bool) -> str:
    """Имя профиля — ссылка на его карточку у администратора (/start cl-<id>); у профиля самого администратора
    карточки нет — простым текстом."""
    if admin:
        return _e(name)
    return deep_link(bot_username, _links.param(_links.CL, int(profile)), name)


def _e(s: object) -> str:
    """Экранирование пользовательских строк (имён) для HTML parse_mode."""
    return html.escape(str(s))


# ─────────────────────────────────────────────────────────────────────────────
# Единицы
# ─────────────────────────────────────────────────────────────────────────────

# единица, объём и склонение — render/units (общие у агента и бота), здесь те же объекты


def used_of_limit(used: int, limit_bytes: int, note: str = "") -> str:
    """«8,99 из 50 ГБ» (единица одна, по большему, — не повторяем);
    без лимита — «8,99 ГБ». note — чей лимит, в скобках: «… (лимит
    устройства)»; лимит профиля — без пометки."""
    if not limit_bytes:
        return volume(used)
    unit, ub = unit_for(used, limit_bytes)
    return f"{amount(used, ub)} из {amount(limit_bytes, ub)} {unit}" + (f" ({note})" if note else "")


# ─────────────────────────────────────────────────────────────────────────────
# Трафик. Расход и лимит — volume (единица по величине: МБ, ГБ, от терабайта — ТБ).
# Пользователь/друг видят СУММУ (up+down) без разбивки; админ — тотал + разбивку ↑↓.
# ─────────────────────────────────────────────────────────────────────────────


def plain_ip(addr: str) -> str:
    """Адрес моноширинным: внутри <code> Telegram не делает автоссылку из
    IP, а тап по нему копирует адрес в буфер — ровно то, что с адресом и
    делают. Невидимые соединители были хуже: копировались вместе с адресом."""
    return f"<code>{_e(str(addr or ''))}</code>"


# ── Ссылки на людей ─────────────────────────────────────────────────────────

def tg_link(name: str, tg_id: Any, username: str = "") -> str:
    """Имя человека ссылкой на его Telegram-аккаунт. По username — t.me/…,
    её видят все; ссылка tg://user?id= у постороннего (не в контактах, нет
    общих чатов) молча превращается в текст, поэтому она — запасная. Без
    tg_id — просто имя."""
    label = _e(name or "профиль")
    if username:
        return f'<a href="https://t.me/{_e(username.lstrip("@"))}">{label}</a>'
    if tg_id:
        return f'<a href="tg://user?id={int(tg_id)}">{label}</a>'
    return label


def _n_devices(n: int) -> str:
    return f"{n} {plural_ru(n, 'устройство', 'устройства', 'устройств')}"


# ── Склонения, возраст данных, иконка устройства ──────────────────────────────

NBSP_THIN = "\u202f"            # узкий неразрывный пробел: разряды не разъезжаются и не переносятся


def num(n: Any) -> str:
    """«1 234 567» — разряды узким неразрывным пробелом (U+202F); одно место
    на все счётчики."""
    return f"{int(n or 0):,}".replace(",", NBSP_THIN)


MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
             "ноябрь", "декабрь")


def month_name(dt: datetime) -> str:
    """«октябрь» — название месяца для строк вида «за октябрь»."""
    return MONTHS_RU[dt.month - 1]
