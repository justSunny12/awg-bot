"""block.py — слова «🔒 Заблокировать устройство?» владельца, держателя и администратора, выбора причины снятия и
всплывашки исхода.

Держатель блокирует чужое устройство — владелец узнает об этом уведомлением, и экран это говорит."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render import person
from awgbot.render.devices.terms import CUT_OFF
from awgbot.render.person import Person
from awgbot.render.textfmt import rich

BLOCKED: Final = "Заблокировано"


def ask(name: str, owner: Person | None) -> str:
    """`owner` — владелец устройства от друга; своё — `None`."""
    told = f". Профиль {person.link(owner)} получит уведомление" if owner is not None else ""
    return rich.quote(f"🔒 <b>Заблокировать устройство «{escape(name)}»?</b>",
                      f"VPN на нём перестанет работать, пока не разблокируешь{told}",
                      f"{CUT_OFF}, и разблокировать будет нечем")


def admin_ask(name: str) -> str:
    """Вопрос администратору."""
    return rich.para(f"🔒 <b>Заблокировать устройство «{escape(name)}»?</b>", "VPN на нём перестанет работать, пока не разблокируешь")


UNBLOCK_ASK: Final = rich.para("🔓 <b>Разблокировка устройства</b> — какую блокировку снять?")
UNBLOCKED: Final = "🔓 Устройство разблокировано"
_LIFTED: Final = {"admin_silent": "без уведомления", "admin_notified": "с уведомлением", "user": "владельцем"}


def blocked(*, silent: bool) -> str:
    """Всплывашка блокировки администратором."""
    return "🔒 Устройство заблокировано" + (" без уведомления" if silent else "")


def unblocked(name: str, owner: str) -> str:
    """Всплывашка снятия с карточки; `owner` — имя профиля-владельца, у своего и без владельца — пусто."""
    return f"🔓 Устройство «{name}»" + (f" ({owner})" if owner else "") + " разблокировано"


def lifted(reason: str, left: int) -> str:
    """Снята одна ручная причина из нескольких, осталось `left`."""
    return f"Снята блокировка {_LIFTED[reason]} — {'другая осталась' if left < 2 else 'другие остались'}"


__all__ = ["BLOCKED", "UNBLOCKED", "UNBLOCK_ASK", "admin_ask", "ask", "blocked", "lifted", "unblocked"]
