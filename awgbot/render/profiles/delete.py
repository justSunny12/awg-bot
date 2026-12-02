"""delete.py — слова удаления профиля у администратора: подтверждение с последствиями, след удаления, частичное
удаление; подписи кнопок.

Перечни держателей переданного и оставшихся устройств предела числом не имеют: показываются все, сколько влезает
в сообщение (`TEXT_MAX` видимых знаков), остальное — «и ещё N». Иначе у профиля с сотнями устройств экран не
дошёл бы вовсе.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.render.events import plain
from awgbot.render.textfmt import TEXT_MAX
from awgbot.render.textfmt.base import _e, tg_link
from awgbot.render.units import plural_ru

DELETE_DO: Final = "🗑 Удалить"
RETRY: Final = "🔁 Повторить"
ADMIN_UNDELETABLE: Final = "Профиль администратора нельзя удалить"
DELETE_PARTIAL_TOAST: Final = "AWG не ответил — профиль не удалён"

# переданное устройство: (имя держателя, номер его аккаунта Telegram — 0, если нет, короткое имя, имя устройства)
Lent = tuple[str, int, str, str]


def _more(n: int) -> str:
    return f"и ещё {n}"


def _size(lines: Sequence[str]) -> int:
    return len(plain("\n".join(lines)))


def delete_ask(name: str, n_devices: int, lent: Sequence[Lent], *, limit: int = TEXT_MAX) -> str:
    """«🗑 Удалить профиль Ксюша?» и последствия: ссылки устройств и держатели переданных."""
    lines = [f"🗑 Удалить профиль {_e(name)}?"]
    if n_devices:
        word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
        them = "его ссылка перестанет" if n_devices == 1 else "их ссылки перестанут"
        lines.append(f"Вместе с {n_devices} {word} — {them} работать" + (";" if lent else ""))
    for i, (holder, tg_id, handle, device) in enumerate(lent):
        line = f"профиль {tg_link(holder, tg_id, handle)} потеряет доступ к переданному устройству «{_e(device)}»"
        rest = len(lent) - i - 1
        if _size(lines + [line] + ([_more(rest)] if rest else [])) <= limit:
            lines.append(line)
            continue
        lines.append(_more(len(lent) - i))
        break
    return "\n".join(lines)


def deleted_note(name: str, n_devices: int) -> str:
    if not n_devices:
        return f"🗑 Профиль {_e(name)} удалён"
    word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
    return f"🗑 Профиль {_e(name)} удалён вместе с {n_devices} {word}"


def delete_partial(name: str, kept: Sequence[str], *, limit: int = TEXT_MAX) -> str:
    """Профиль не удалён: AWG не снял часть устройств — без этого доступ по ним остался бы."""
    word = "устройство" if len(kept) == 1 else "устройства"
    them = "нему" if len(kept) == 1 else "ним"

    def text(k: int) -> str:
        names = ", ".join(f"«{_e(x)}»" for x in kept[:k])
        rest = len(kept) - k
        if rest:
            names = f"{names} {_more(rest)}" if names else _more(rest)
        return (f"⚠️ Профиль {_e(name)} не удалён: AWG не снял {word} {names} — без этого доступ "
                f"по {them} остался бы. Проверь, отвечает ли AWG («🔁 Перезапуск AWG» в «🔧 Сервис»), и повтори")

    k = len(kept)
    while k > 0 and len(plain(text(k))) > limit:
        k -= 1
    return text(k)


__all__ = ["ADMIN_UNDELETABLE", "DELETE_DO", "DELETE_PARTIAL_TOAST", "Lent", "RETRY", "delete_ask", "delete_partial",
           "deleted_note"]
