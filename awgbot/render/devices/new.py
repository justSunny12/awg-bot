"""new.py — слова добавления устройства пользователем сверх общих (`creation`): приглашение к имени устройства для
друга и переключатель «для кого». Место друга — из мест владельца: счёт с припиской, что слот его."""
from __future__ import annotations

from typing import Final

from awgbot.render.screen import head

FOR_FRIEND: Final = "👤 Это для друга"
FOR_ME: Final = "📱 Это для меня"
FRIEND_HINT: Final = "Как назвать? Имя увидит друг"


def friend_prompt(used: int, limit: int) -> str:
    """«👤 Устройство для друга · 1 из 3 · займёт твой слот»; предела мест нет — без счёта."""
    meta = [f"{used} из {limit}", "займёт твой слот"] if limit else []
    return f"{head('👤 Устройство для друга', meta=meta)}\n\n{FRIEND_HINT}"


__all__ = ["FOR_FRIEND", "FOR_ME", "FRIEND_HINT", "friend_prompt"]
