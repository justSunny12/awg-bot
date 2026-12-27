"""atoms.py — часть пакета textfmt (см. __init__): атомы текста —
отказ, всплывашка, обрезка с «…». Правила оформления — в шапке bot/ui.py;
клавиатуры живут там же."""
from __future__ import annotations

import html as _html
import re as _re

TOAST_MAX = 200                  # предел всплывашки Telegram
TOAST_BRIEF = 64                 # две строки всплывашки без окна
TEXT_MAX = 4096                  # предел текста сообщения

_TAG = _re.compile(r"<[^>]+>")


def fail(what: str, why: str = "") -> str:
    """«⚠️ Порт не изменён: причина» — действие не выполнено (⚠️, не 🔴: 🔴 —
    состояние объекта); причина экранируется (текст исключения с «<» или «&»
    Telegram иначе не примет)."""
    return f"⚠️ {what}: {_html.escape(str(why), quote=False)}" if why else f"⚠️ {what}"


class Toast:
    """Всплывашки, повторяющиеся у обработчиков, — одной строкой
    на событие; одиночные остаются у своего обработчика."""
    stale = "Кнопка устарела — открой раздел заново"       # раздел есть, действия в нём больше нет
    list_changed = "Список изменился — открой раздел заново"
    checking = "Проверяю…"
    no_device = "Устройство не найдено"
    no_profile = "Профиль не найден"
    no_slot_device = "Устройство шлюза не найдено"
    no_slot = "Такого шлюза нет — его сняли"
    add_device_first = "Сначала добавь устройство"
    no_devices_yet = "Устройств пока нет"
    held_by_other = "Этим устройством управляет тот, кому оно передано"
    not_paused = "Подписка не на паузе"
    pause_lifted = "Пауза снята"


def _u16(text: str) -> int:
    """Длина, как её считает Telegram — в единицах UTF-16 (эмодзи — две)."""
    return len(text.encode("utf-16-le")) // 2


def is_long(text: str) -> bool:
    """Всплывашка длиннее двух строк: сама она погаснет раньше, чем её прочтут, — её место в окне."""
    return _u16(text) > TOAST_BRIEF


def toast_cap(text: object, limit: int = TOAST_MAX, *, html: bool = False) -> str:
    """toast с заглавной первой буквой: причины отказа сервисы отдают со строчной
    (они же идут в строки карточки после двоеточия), а всплывашка — целое предложение."""
    plain = str(text or "")
    return toast(plain[:1].upper() + plain[1:], limit, html=html)


def toast(text: object, limit: int = TOAST_MAX, *, html: bool = False) -> str:
    """Текст всплывашки: не длиннее limit единиц UTF-16 — с «…». Всплывашку
    Telegram не разбирает как разметку, поэтому текст идёт как есть (имена с
    «<» целы); html=True — текст собран из HTML-строки экрана: теги снять,
    сущности раскрыть."""
    plain = str(text or "")
    if html:
        plain = _html.unescape(_TAG.sub("", plain))
    return clip(plain, limit)


def clip(text: object, limit: int) -> str:
    """Простой текст (без разметки) не длиннее limit единиц UTF-16 — с «…» в конце;
    короче — как есть. Им режет toast; им же — причины и ошибки в строках экранов."""
    plain = str(text or "")
    if _u16(plain) <= limit:
        return plain
    cut = plain[:limit - 1]
    while _u16(cut) > limit - 1:
        cut = cut[:-1]
    return cut + "…"
