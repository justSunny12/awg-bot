"""serves.py — исполнения своих портов, которые объявляет владелец порта: «у этой роли так всегда».

`Always` — порт `Presence` сервера: свой канал есть всегда, «интерфейса нет» не бывает (адаптера
Telegram может не быть — «настроить позже»: события ждут подписчика по своим срокам, срочное уходит
письмом по эскалации каталога; это не «без бота»).
"""
from __future__ import annotations


class Always:
    """`Presence` сервера."""

    def own(self) -> bool:
        return True

    def absent(self) -> bool:
        return False


__all__ = ["Always"]
