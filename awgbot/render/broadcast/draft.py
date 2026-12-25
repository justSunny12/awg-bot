"""draft.py — слова черновика объявления: ответы таблицей, шаг текста, проверка перед отправкой, почему текст не годится."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from awgbot.render.broadcast.announcement import NAMES_SHOWN, Row, names, people
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step
from awgbot.render.words import days as days_word

NAME: Final = "Черновик"
CHANGE: Final = "изменить"
SEND: Final = "📢 Отправить"
EMPTY: Final = "Пустое объявление — пришли текст или картинку"
NO_TEXT: Final = "✍️ Текста нет — уйдут только картинки. Нужен текст — пришли его"
NAMES_CELL: Final = 5                      # имён в ячейке «Кому»


def step(n: int, total: int) -> str:
    """Хвост первой строки слоя."""
    return f" · шаг {n} из {total}"


def host(steps: Sequence[Step], rows: Sequence[Row], days: int, content: str, to_targets: str, to_days: str,
         to_text: str) -> str:
    """Черновик: только данные ответы (`days` — ноль, `content` — пусто: ещё не даны), у каждого — слово-кнопка."""
    facts = [("👥 Кому", f"{names(rows, NAMES_CELL)} · {to_targets}")]
    if days:
        facts.append(("⏱ Продление", f"на {days_word(days)} · {to_days}"))
    if content:
        facts.append(("✉️ Объявление", f"{content} · {to_text}"))
    return rich.path(*steps) + rich.facts(facts)


def content(text: bool, photos: int) -> str:
    """Что прислано — в ячейку «Объявление»."""
    return f"картинок {photos}" if photos else "текст" if text else ""


def ask(at: str, text_max: int, caption_max: int, album: int) -> tuple[str, ...]:
    return (rich.para(f"✉️ <b>Что объявить?</b>{at}"),
            rich.para(f"Пришли текст или картинки, до {album}. Форматирование Telegram сохранится"),
            rich.quote(f"Без картинок — до {text_max} знаков, с картинками — до {caption_max}", more=True))


def _audience(owners: int, n: int, ext: bool) -> str:
    """Кто получит: владельцы и — только когда они есть — те, с кем делятся."""
    friends = 0 if ext else n - owners
    if owners == 1:
        who = "владелец профиля" + ("" if friends <= 0 else " и тот, с кем он делится устройствами" if friends == 1
                                    else " и те, с кем он делится устройствами")
    else:
        who = "владельцы профилей" + (" и те, с кем они делятся устройствами" if friends > 0 else "")
    return f"{people(n)} — {who}"


def _new_end(clock: Clock, plan: Any) -> str:
    if plan.unlimited or plan.new_end is None:
        return "∞ не изменится"
    old = f"{clock.tg_d(plan.old_end)} → " if plan.old_end is not None else "до "
    return ("🔴 " if plan.from_now else "") + old + clock.tg_d(plan.new_end)


def _dates(clock: Clock, days: int, plan: Sequence[tuple[Row, Any]]) -> str:
    rows = [(_e(row[1]), _new_end(clock, p)) for row, p in plan[:NAMES_SHOWN]]
    if len(plan) > NAMES_SHOWN:
        rows.append((rich.MORE, f"ещё {len(plan) - NAMES_SHOWN}"))
    return rich.fold(f"⏱ Новые сроки · на {days_word(days)}", rich.facts(rows))


def check(clock: Clock, at: str, owners: int, n: int, shown: str, *, above: bool, empty: bool, dropped: int = 0,
          days: int = 0, plan: Sequence[tuple[Row, Any]] = ()) -> tuple[str, ...]:
    """Последний шаг. `shown` — объявление с маской шапки; `above` — оно уже стоит альбомом выше; `empty` — текста нет;
    `dropped` — картинок пришло больше `dropped`; `plan` — новые сроки, когда с продлением."""
    out = [rich.para(f"📢 <b>Проверь и отправь</b>{at}"), rich.para(_audience(owners, n, bool(days)))]
    if dropped:
        out.append(rich.para(f"⚠️ Картинок больше {dropped} — уйдут первые {dropped}"))
    if empty:
        out.append(rich.para(NO_TEXT))
    if above:
        out.append(rich.para("👆 Так увидят получатели — альбом выше"))
    else:
        out += [rich.para("👇 Так увидят получатели:"), rich.letter(shown)]
    if days:
        out.append(_dates(clock, days, plan))
    return tuple(out)


def too_long(actual: int, limit: int, photos: bool) -> str:
    """Отказ по длине: и длина, и предел — «слишком длинно» без цифр заставляет резать наугад."""
    why = " с картинками" if photos else ""
    return (f"Не подходит: {actual} знаков при пределе {limit}{why}, лишних {actual - limit}. "
            "Сократи и пришли заново")


def refused(long: bool) -> str:
    """Telegram не принял показ: по длине — своим именем, прочее — разметка: тот же текст провалил бы и рассылку."""
    if long:
        return "Telegram не принял: текст слишком длинный. Сократи и пришли заново"
    return "Telegram не принял разметку — проверь её и пришли текст заново"


__all__ = ["CHANGE", "EMPTY", "NAME", "NO_TEXT", "SEND", "ask", "check", "content", "host", "refused", "step", "too_long"]
