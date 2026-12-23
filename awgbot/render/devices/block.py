"""block.py — слова «🔒 Заблокировать устройство?» владельца и держателя и всплывашка исхода.

Держатель блокирует чужое устройство — владелец узнает об этом уведомлением, и экран это говорит."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render import person
from awgbot.render.devices.terms import CUT_OFF
from awgbot.render.person import Person

BLOCKED: Final = "Заблокировано"


def ask(name: str, owner: Person | None) -> str:
    """`owner` — владелец устройства от друга; своё — `None`."""
    told = f". Профиль {person.link(owner)} получит уведомление" if owner is not None else ""
    return (f"🔒 Заблокировать устройство «{escape(name)}»?\n"
            f"VPN на нём перестанет работать, пока не разблокируешь{told}\n"
            f"{CUT_OFF}, и разблокировать будет нечем")


__all__ = ["BLOCKED", "ask"]
