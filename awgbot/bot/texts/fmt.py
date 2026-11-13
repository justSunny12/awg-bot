"""Базовые форматтеры: экранирование, ссылки на экраны, дерево вложенных строк, объёмы, устройства, ссылки на людей, склонения.

Сами помощники — в render/textfmt (чистые, без слоя бота: ими пользуются и
тексты уведомлений домена); ссылка на профиль, строка доступа и значок устройства
читают настройки установки и модули агента — они на прежнем пути util/textfmt.
Здесь — ре-экспорт под прежними именами и то, что тянет тексты бота (rf_line — имя
функции из texts/routing)."""

from __future__ import annotations

from awgbot.render.textfmt.base import (  # noqa: F401
    deep_link, refreshed_link, admin_device_link, _SUB, tree, sub_line, _e,
    _num, gb, _BYTES_PER_TB, unit_for, amount, volume, used_of_limit, _updown,
    rf_value, updown_brief, _BYTES_PER_GB, _limit_devices_str, details,
    plain_ip, tg_link, client_link, owner_name, holder_name, owner_link, holder_link,
    _n_devices, num, more, unlimited, plural_ru, _days_word, _days, frac2)
from awgbot.util.textfmt.base import access_status_line, device_online, device_state, profile_link  # noqa: F401


DISK_INDENT = " " * 7           # строки носителей — под строкой «📈 …»: «диск» встаёт под «CPU» (подобрано по экрану)


def _gb_size(gb: float) -> str:
    """Объём: ГБ — целыми, ТБ — с двумя значащими знаками (1024 ГБ = 1 ТБ)."""
    if gb >= 1024:
        return frac2(round(gb / 1024, 2)) + " ТБ"
    return f"{round(gb)} ГБ"


def ram_pair(used_mb: int, total_mb: int) -> str:
    """«548/7 812 МБ» — занято/всего, всегда в МБ, единица только у последнего
    числа (решение 23.10.2026: смешение МБ и ГБ в одной паре читалось плохо)."""
    return f"{num(used_mb)}/{num(total_mb)} МБ"


def disk_pair(used_gb: float, total_gb: float) -> str:
    """«10/200 ГБ», «100 ГБ/1,68 ТБ», «1,2/1,68 ТБ» — занято/всего."""
    if total_gb < 1024:
        return f"{round(used_gb)}/{round(total_gb)} ГБ"
    if used_gb < 1024:
        return f"{round(used_gb)} ГБ/{_gb_size(total_gb)}"
    return frac2(round(used_gb / 1024, 2)) + f"/{_gb_size(total_gb)}"


def disk_lines(disks) -> list[str]:
    """Строки носителей для панели: один — «диск 10/200 ГБ»; несколько — по два в
    строку, с номерами: «диск 1 - 10/200 ГБ · диск 2 - 100 ГБ/1,68 ТБ». disks —
    [[занято ГБ, всего ГБ, точка], …] или [{used_gb, total_gb}, …]."""
    pairs = []
    for d in disks or []:
        used, total = (d.get("used_gb"), d.get("total_gb")) if isinstance(d, dict) else (d[0], d[1])
        if used is None or total is None:
            continue
        pairs.append(disk_pair(float(used), float(total)))
    if not pairs:
        return []
    if len(pairs) == 1:
        return [f"{DISK_INDENT}диск {pairs[0]}"]
    items = [f"диск {i} - {p}" for i, p in enumerate(pairs, 1)]
    return [DISK_INDENT + " · ".join(items[i:i + 2]) for i in range(0, len(items), 2)]


def gb_typed(num_bytes: int) -> str:
    """Лимит трафика в приглашении к вводу числа ГБ: «<code>1024</code> ГБ» — число
    в формате ввода (целые ГБ, без разрядов и без перевода в ТБ), касание его
    копирует. Не целое число ГБ ввод не примет — тогда объём, как на экранах."""
    n = int(num_bytes or 0)
    if n % _BYTES_PER_GB:
        return volume(n)
    return f"<code>{n // _BYTES_PER_GB}</code> ГБ"


def rf_line(rx: int, tx: int, label: str = "", *, arrows: bool = True) -> str:
    """Вложенная строка РФ-части под строкой трафика (карточки, главная):
    «└ 🇷🇺 РФ-доступ: 7.1 ГБ (↑0.7 ↓6.4)». label — готовая подпись вместо
    «🇷🇺 РФ-доступ» (ссылкой на экран трафика; флаг — часть ссылки)."""
    from .routing import ROUTING_NAME
    return sub_line(f"{label or f'🇷🇺 {ROUTING_NAME}'}: {rf_value(rx, tx, arrows=arrows)}")


__all__ = [
    "deep_link", "refreshed_link", "profile_link", "admin_device_link", "_SUB", "tree", "sub_line",
    "access_status_line", "_e", "_num", "gb", "_BYTES_PER_TB", "unit_for", "amount", "volume",
    "used_of_limit", "_updown", "rf_value", "updown_brief", "_BYTES_PER_GB",
    "_limit_devices_str", "device_online", "device_state", "details", "plain_ip", "tg_link",
    "client_link", "owner_name", "holder_name", "owner_link", "holder_link", "_n_devices", "num",
    "more", "unlimited", "plural_ru", "_days_word", "_days", "gb_typed", "rf_line"]
