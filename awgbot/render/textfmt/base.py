"""base.py — часть пакета textfmt (см. __init__): экранирование, ссылки на
экраны, дерево вложенных строк, объёмы, ссылка на человека, склонения.

Ссылка на профиль — от простых значений: чей профиль — администратора, решает
вызывающий по ответу агента. Строка состояния доступа — `render/profiles/card`,
значок устройства — `render/device_label`."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Iterable

from awgbot.render.units import _BYTES_PER_GB, _num, amount, plural_ru, unit_for, volume
from awgbot.render import links as _links
from awgbot.render import screen as _screen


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


def admin_device_link(dev: Any, bot_username: str) -> str:
    """Имя устройства — ссылка на его карточку у админа (/start dev-<id>)."""
    return deep_link(bot_username, _links.param(_links.DEV, int(dev.id)), dev.name)


# ── вложенные строки ─────────────────────────────────────────────────────────
# Экраны-списки — плоские: записи через пустую строку, вложенная строка под
# записью — со знаком включения «└ » (то же в карточках и на главной).
_SUB = "└ "


def tree(rows: Iterable[tuple[str, Iterable[str]]]) -> str:
    """rows — [(строка, [вложенные строки])]: записи через пустую строку,
    вложенные — с «└ » сразу под своей записью."""
    return "\n\n".join("\n".join([line] + [_SUB + x for x in subs]) for line, subs in rows)


def sub_line(text: str) -> str:
    """Одна вложенная строка под записью («└ 🇷🇺 РФ-доступ: …»)."""
    return _SUB + text


def _e(s: object) -> str:
    """Экранирование пользовательских строк (имён) для HTML parse_mode."""
    return html.escape(str(s))


# ─────────────────────────────────────────────────────────────────────────────
# Единицы
# ─────────────────────────────────────────────────────────────────────────────

def gb(num_bytes: int) -> str:
    """Гигабайты числом, без единицы. Одна шкала на все экраны: ноль — «0»,
    любая ненулевая мелочь — «0,01», дальше — до сотых."""
    n = int(num_bytes or 0)
    if 0 < n < _BYTES_PER_GB // 100:
        return "0,01"
    return _num(n, _BYTES_PER_GB)


# единица, объём и склонение — render/units (общие у агента и бота), здесь те же объекты


def used_of_limit(used: int, limit_bytes: int, note: str = "") -> str:
    """«8,99 из 50 ГБ» (единица одна — не повторяем, от терабайта — «ТБ»);
    без лимита — «8,99 ГБ». note — чей лимит, в скобках: «… (лимит
    устройства)»; лимит профиля — без пометки."""
    if not limit_bytes:
        return volume(used)
    unit, ub = unit_for(used, limit_bytes)
    return f"{amount(used, ub)} из {amount(limit_bytes, ub)} {unit}" + (f" ({note})" if note else "")


def rf_value(rx: int, tx: int, *, arrows: bool = True) -> str:
    """«7.1 ГБ (↑0.7 ↓6.4)» — объём РФ-части; без стрелок — только сумма."""
    total = volume(int(rx) + int(tx))
    return f"{total} {updown_brief(rx, tx)}" if arrows else total


def updown_brief(rx: int, tx: int) -> str:
    """«(↑1.2 ↓11.1)» — разбивка без единиц: единица уже стоит у суммы."""
    return f"(↑{gb(rx)} ↓{gb(tx)})"


# ─────────────────────────────────────────────────────────────────────────────
# Трафик. Расход и лимит — volume (единица по величине: ГБ, от терабайта — ТБ).
# Пользователь/друг видят СУММУ (up+down) без разбивки; админ — тотал + разбивку ↑↓.
# ─────────────────────────────────────────────────────────────────────────────

def _limit_devices_str(limit: int) -> str:
    return "∞" if not limit else str(limit)


details = _screen.details           # «подробнее» — общий с текстами событий (render/screen)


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


def more(items: Iterable[Any], shown: int = 12, code: bool = True, link: tuple[str, str] | None = None) -> str:
    """Список через запятую, не длиннее shown — «и ещё N»: адреса и домены
    моноширинным (code), имена — текстом. Кнопки — до 8, текст — до 12:
    лимит 4096 при длинных именах. link — (имя бота, параметр /start) экрана
    со всем списком: хвост — ссылкой на него."""
    items = list(items)
    out = ", ".join((f"<code>{_e(x)}</code>" if code else _e(x)) for x in items[:shown])
    if len(items) > shown:
        if link is not None:
            from .tail import more_link
            out += more_link(len(items) - shown, *link)
        else:
            out += f" и ещё {len(items) - shown}"
    return out


def unlimited(used: int) -> str:
    """«3.2 ГБ (безлимит)» — и ноль тоже: «0 ГБ (безлимит)»."""
    return f"{volume(used)} (безлимит)"


MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
             "ноябрь", "декабрь")


def month_name(dt: datetime) -> str:
    """«октябрь» — название месяца для строк вида «за октябрь»."""
    return MONTHS_RU[dt.month - 1]
