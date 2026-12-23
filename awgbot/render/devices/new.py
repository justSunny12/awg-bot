"""new.py — слова добавления устройства пользователем сверх общих (`creation`): приглашение к имени устройства для
друга и переключатель «для кого». Место друга — из мест владельца: счёт с припиской, что слот его."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.screen import head

FOR_FRIEND: Final = "👤 Это для друга"
FOR_ME: Final = "📱 Это для меня"
FRIEND_HINT: Final = "Как назвать? Имя увидит друг"


def friend_prompt(used: int, limit: int) -> str:
    """«👤 Устройство для друга · 1 из 3 · займёт твой слот»; предела мест нет — без счёта."""
    meta = [f"{used} из {limit}", "займёт твой слот"] if limit else []
    return f"{head('👤 Устройство для друга', meta=meta)}\n\n{FRIEND_HINT}"


SLOT_ADD: Final = "➕ Слот и добавить"
# место заняли, пока администратор вводил имя: «✏️ Изменить» — кнопка карточки профиля
SEAT_TAKEN: Final = "Достигнут лимит устройств, пока ты вводил имя: подними лимит в «✏️ Изменить» или удали лишнее"


def profile_prompt(name: str, used: int, limit: int) -> str:
    """«➕ Устройство профилю Ксюша · 2 из 3» и вопрос имени; предела мест нет — без счёта."""
    seats = f" · {used} из {limit}" if limit else ""
    return f"➕ <b>Устройство профилю {escape(name)}</b>{seats}\nКак назвать?"


def created_for(name: str, who: str) -> str:
    """Итог заведения профилю; `who` — ссылка на профиль."""
    return f"✅ Устройство «{escape(name)}» создано для профиля {who}"


__all__ = ["FOR_FRIEND", "FOR_ME", "FRIEND_HINT", "SEAT_TAKEN", "SLOT_ADD", "created_for", "friend_prompt",
           "profile_prompt"]
