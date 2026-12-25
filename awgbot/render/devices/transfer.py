"""transfer.py — слова передачи своего устройства другу: подтверждение и его кнопка. Имена экранируются здесь."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.textfmt import rich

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


MOVED: Final = "Перенесено"
SLOT_MOVE: Final = "➕ Слот и перенести"
# перенос в профиль, которому устройство уже принадлежит: экран устарел
ALREADY_THERE: Final = "Устройство уже в этом профиле"


def move_ask(name: str, owner: str) -> str:
    """«В какой профиль?»; `owner` — ссылка на профиль-владельца (своё и без профиля — пусто)."""
    whose = f" ({owner})" if owner else ""
    return f"🔀 <b>Перенос устройства «{escape(name)}»</b>{whose} — в какой профиль?"


def moved(name: str, was: str, now: str) -> str:
    """Итог переноса; `was`, `now` — HTML: ссылки на профили или «без профиля»."""
    return f"✅ Устройство «{escape(name)}» перенесено: {was} → {now}"


__all__ = ["ALREADY_THERE", "CLAIMED", "DO", "MOVED", "SLOT_MOVE", "UNBLOCKS", "ask", "move_ask", "moved"]
