"""announcement.py — слова самого объявления, общие у шагов раздела: имена адресатов, шапка продления, пределы длины.

Шапка объявления с продлением у каждого адресата своя (его даты); администратору в превью и в следе — маски вместо
чисел. Пределы длины — Telegram (4096 у текста, 1024 у подписи к картинкам) за вычетом шапки: длину шапки считаем по
самому длинному её виду, иначе объявление, принятое на превью, отверг бы Telegram у адресата.
"""
from __future__ import annotations

from typing import Any, Final, Sequence

from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import TEXT_MAX, _u16
from awgbot.render.textfmt.base import profile_link
from awgbot.render.textfmt.tail import more_count
from awgbot.render.words import days as days_word

CAPTION_MAX: Final = 1024                  # предел подписи к картинкам
NAMES_SHOWN: Final = 12                    # имён адресатов поимённо; дальше — хвост
HEADER_MASK: Final = "<b>Подписка продлена на {дней} 🙂\n{период подписки}</b>"
NOBODY: Final = "Некому отправлять — нет активных получателей."

Row = tuple[int, str]                      # (номер профиля, имя)


def link(row: Row, bot: str) -> str:
    """Имя профиля — ссылкой на его карточку."""
    return profile_link(row[1], row[0], bot, admin=False)


def names(rows: Sequence[Row], bot: str, more: str = "") -> str:
    """Имена ссылками, не больше `NAMES_SHOWN`; дальше — `more` (« и ещё <ссылка>») или « [+N]»."""
    out = ", ".join(link(r, bot) for r in rows[:NAMES_SHOWN])
    rest = len(rows) - NAMES_SHOWN
    return out + ((more or more_count(rest)) if rest > 0 else "")


def audience(rows: Sequence[Row], friends: bool, bot: str, more: str = "", *, dat: bool = False) -> str:
    """«владельцы профилей: Ксюша, Петя и те, с кем они делятся устройствами»; `dat` — дательный падеж отчёта
    («Разослано владельцам профилей: …»). Про тех, с кем делятся, — только когда они есть среди адресатов."""
    who = names(rows, bot, more)
    if len(rows) == 1:
        head = ("владельцу профиля" if dat else "владелец профиля") + f": {who}"
        tail = " и тому, с кем он делится устройствами" if dat else " и тот, с кем он делится устройствами"
    else:
        head = ("владельцам профилей" if dat else "владельцы профилей") + f": {who}"
        tail = " и тем, с кем они делятся устройствами" if dat else " и те, с кем они делятся устройствами"
    return head + (tail if friends else "")


def _header(days: int, period: str) -> str:
    return f"<b>Подписка продлена на {days_word(days)} 🙂\n{period}</b>"


def header(clock: Clock, days: int, plan: Any) -> str:
    """Шапка объявления адресату с продлением — его даты из плана; бессрочному — пусто; истёкшему — отсчёт от
    сегодня, и так и сказано."""
    if plan is None or plan.unlimited or plan.new_end is None:
        return ""
    new = clock.date(plan.new_end)
    if plan.from_now or plan.old_end is None:
        return _header(days, f"с сегодняшнего дня — до {new}")
    return _header(days, f"{clock.date(plan.old_end)} → {new}")


def body(head: str, text: str) -> str:
    """Шапка над текстом; без текста — одна шапка; без шапки — один текст."""
    if not head:
        return text
    return head + (f"\n\n{text}" if text else "")


def reserve() -> int:
    """Сколько видимых знаков шапка отнимает у предела — в единицах UTF-16, как считает Telegram: самый длинный её
    вид (трёхзначные дни, дата с годом — конец периода бывает в следующем году) плюс пустая строка. Теги в счёт
    Telegram не идут."""
    sample = "00.00.00"
    longest = max(_u16(f"Подписка продлена на {days_word(365)} 🙂\n{p}")
                  for p in (f"с сегодняшнего дня — до {sample}", f"{sample} → {sample}"))
    return longest + 2


def limit(photos: bool, ext: bool) -> int:
    """Предел длины текста объявления: с картинками текст едет подписью."""
    return (CAPTION_MAX if photos else TEXT_MAX) - (reserve() if ext else 0)


__all__ = ["CAPTION_MAX", "HEADER_MASK", "NAMES_SHOWN", "NOBODY", "Row", "audience", "body", "header", "limit",
           "link", "names", "reserve"]
