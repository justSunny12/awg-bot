"""transfer.py — слова передачи устройства: другу (подтверждение и его кнопка) и, у администратора, в другой профиль — выбор,
вопрос про слот и итог. Имена экранируются здесь."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from html import escape
from typing import Final

from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

DO: Final = "🔀 Передать"
# друг уже принял приглашение (или его нет): перевыдавать нечего
CLAIMED: Final = "Перевыдать код можно только для неактивированного приглашения"
# своя блокировка живёт до принятого кода: дальше устройством управляет друг
UNBLOCKS: Final = "🔓 Сейчас устройство заблокировано тобой — разблокируется, когда друг примет приглашение"


def ask(name: str, *, blocked: bool = False) -> str:
    """Подтверждение; `blocked` — на устройстве своя блокировка."""
    return rich.quote(*filter(None, (
        f"🔀 <b>Передать устройство «{escape(name)}» другу?</b>",
        "Друг получит приглашение и подключит это устройство у себя; у тебя VPN по нему работать перестанет — заведи "
        "себе новое",
        "Устройство останется в твоём лимите", UNBLOCKS if blocked else "")))


# ── администратор: в другой профиль ──────────────────────────────────────────────────────────────────────────────────
STEP: Final = "Передача"                 # шаг пути выбора
SLOT_MOVE: Final = "➕ Слот и передать"
FROM_MINE: Final = "мои"
FROM_NOBODY: Final = "без владельца"
# перенос в профиль, которому устройство уже принадлежит: экран устарел
ALREADY_THERE: Final = "Устройство уже в этом профиле"


def room(*, free: bool) -> str:
    return "есть место" if free else "лимит исчерпан"


def move(steps: Sequence[Step], now: str, rows: Iterable[tuple[str, str]], turns: str, *, at: tuple[int, int]) -> str:
    """Выбор профиля; `now` — чьё устройство сейчас."""
    return "".join([rich.path(*steps, page=page_label(*at)), rich.para(f"🔀 <b>В какой профиль передать?</b> · сейчас {escape(now)}"),
                    rich.facts(rows), turns])


def slot(name: str, used: int, limit: int) -> str:
    """Мест у профиля нет — добавить слот?"""
    return rich.para(f"📱 <b>У профиля {escape(name)} исчерпан лимит устройств</b> · {used} из {limit}",
                     "Добавить слот? Лимит вырастет на 1, пользователь получит уведомление")


def moved(was: str, now: str) -> str:
    """Всплывашкой: «Передано: Ксюша → Боря»."""
    return f"Передано: {was} → {now}"


__all__ = ["ALREADY_THERE", "CLAIMED", "DO", "FROM_MINE", "FROM_NOBODY", "SLOT_MOVE", "STEP", "UNBLOCKS", "ask", "move", "moved",
           "room", "slot"]
