"""delete.py — слова «🗑 Удалить устройство?» владельца и держателя и итог удаления.

Какое устройство (`Whose`): своё; своё единственное — бот за этим VPN станет недоступен; своё, переданное другу, —
доступ пропадёт у держателя; от друга — вернуть его можно только новым приглашением; у гостя единственное — и
следующее он получит только так. Итог говорит, сколько ещё можно добавить, только при конечном пределе и свободном
месте."""
from __future__ import annotations

from html import escape
from typing import Final, Literal

from awgbot.render import person
from awgbot.render.devices.terms import CUT_OFF
from awgbot.render.person import Person
from awgbot.render.textfmt import rich

Whose = Literal["own", "only", "lent", "held", "held_only"]


def ask(name: str, whose: Whose, other: Person | None) -> str:
    """`other` — держатель своего переданного или владелец устройства от друга."""
    who = person.link(other) if other is not None else ""
    warn = ""
    if whose == "only":
        said, warn = "Оно у тебя единственное: VPN перестанет работать", f"{CUT_OFF}, и добавить новое будет нечем"
    elif whose == "held_only":
        said = f"Оно у тебя единственное — следующее получишь только по новому приглашению от профиля {who}"
        warn = CUT_OFF
    elif whose == "lent":
        said = f"У профиля {who} пропадёт доступ; новое устройство он получит только с новым приглашением от тебя"
    elif whose == "held":
        said = f"Вернуть его можно будет только по новому приглашению от профиля {who}"
    else:
        said = "VPN на нём перестанет работать. Добавишь снова — понадобится новая ссылка"
    return rich.quote(*filter(None, (f"🗑 <b>Удалить устройство «{escape(name)}»?</b>", said, warn)))


def removed_toast(name: str, free: int | None) -> str:
    """Всплывашкой: «Устройство «iPhone» удалено · можно добавить ещё 2»; без места или предела — без хвоста."""
    return f"Устройство «{name}» удалено" + (f" · можно добавить ещё {free}" if free else "")


def removed(name: str, free: int | None) -> str:
    """«🗑 Устройство «iPhone» удалено · можно добавить ещё 2»; места нет или предела нет — без хвоста."""
    return f"🗑 {escape(removed_toast(name, free), quote=False)}"


ONLY_ADMIN: Final = ("⚠️ Это единственное устройство профиля. VPN выключится сразу; если владелец использует Telegram "
                     "только через этот VPN, до бота он не достучится")
MORE_ADMIN: Final = "VPN на устройстве перестанет работать; добавишь его снова — ссылка будет новой"


def admin_ask(name: str, owner: str, *, only: bool) -> str:
    """Подтверждение удаления администратором; `owner` — ссылка на профиль-владельца (своё и без профиля — пусто)."""
    whose = f" ({owner})" if owner else ""
    return f"🗑 Удалить устройство «{escape(name)}»{whose}?\n{ONLY_ADMIN if only else MORE_ADMIN}"


def admin_removed(name: str) -> str:
    return f"✅ Устройство «{escape(name)}» удалено"


__all__ = ["MORE_ADMIN", "ONLY_ADMIN", "Whose", "admin_ask", "admin_removed", "ask", "removed", "removed_toast"]
