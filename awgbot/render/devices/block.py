"""block.py — слова «🔒 Заблокировать устройство?» владельца и держателя и всплывашка исхода.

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


def _owned(name: str, owner: str) -> str:
    return f"«{escape(name)}»</b>" + (f" ({owner})" if owner else "")


def admin_ask(name: str, owner: str) -> str:
    """Экран блокировки администратором; `owner` — ссылка на профиль-владельца (своё и без профиля — пусто)."""
    return f"🔒 <b>Блокировка устройства {_owned(name, owner)}"


def admin_unblock_ask(name: str, owner: str) -> str:
    """Выбор, какую из ручных причин снять."""
    return f"🔓 <b>Разблокировка устройства {_owned(name, owner)}\nКакую блокировку снять?"


def _whose(name: str, owner: str) -> str:
    return f"Устройство «{name}»" + (f" ({owner})" if owner else "")


def blocked(name: str, owner: str, *, silent: bool) -> str:
    """Всплывашка блокировки администратором; `owner` — имя профиля-владельца, текстом."""
    return f"🔒 {_whose(name, owner)} заблокировано" + (" без уведомления" if silent else "")


def unblocked(name: str, owner: str) -> str:
    return f"🔓 {_whose(name, owner)} разблокировано"


__all__ = ["BLOCKED", "admin_ask", "admin_unblock_ask", "ask", "blocked", "unblocked"]
