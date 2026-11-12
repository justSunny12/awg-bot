"""screen.py — атомы оформления, общие у экранов бота и текстов событий:
шапка («🔔 <b>Уведомления</b>») и свёрнутый абзац «подробнее».

Форматтеры экранов (`render/textfmt`) отдают эти же объекты: текст события, который
бот показывает и экраном (предложение своего резолвера), собирается одной
логикой.
"""
from __future__ import annotations

from typing import Iterable


def head(title: str, status: str = "", meta: Iterable[object] = (), value: object = None) -> str:
    """Шапка экрана: «🔔 <b>Уведомления</b>», «⬆️ <b>Обновления</b> · v3.2.0 🟢 актуальна»,
    «💾 <b>Бэкапы</b> ✅ вкл · 🔐 фраза задана». title — значок и имя через пробел
    (имя уже экранировано вызывающим, если пришло с хоста); status — вплотную
    к имени через пробел; meta — через « · »; value — форма «ключ: значение»
    («💳 <b>Подписка:</b> годовая», «📶 <b>Онлайн:</b> 2»), двоеточие внутри жирного."""
    icon, _, name = title.partition(" ")
    bold = name or icon
    lead = icon if name else ""
    if value is not None:
        out = f"{lead} <b>{bold}:</b>".lstrip() + (f" {value}" if value != "" else "")
    else:
        out = f"{lead} <b>{bold}</b>".lstrip()
    if status:
        out += f" {status}"
    for m in meta:
        if m is None or m == "":            # ноль — значение, его показываем
            continue
        out += f" · {m}"
    return out


def details(text: str) -> str:
    """Свёрнутый абзац «подробнее»: раскрывается нажатием, экран остаётся
    коротким."""
    return f"<blockquote expandable>{text}</blockquote>"
