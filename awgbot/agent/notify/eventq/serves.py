"""serves.py — исполнения своих портов, которые объявляет владелец порта: «у этой роли так всегда».

`Always` — порт `Presence` сервера: свой канал есть всегда, «интерфейса нет» не бывает (адаптера
Telegram может не быть — «настроить позже»: события ждут подписчика по своим срокам, срочное уходит
письмом по эскалации каталога; это не «без бота»). `NoMail` — порт `Mailer` роли без ящика: письма
нет, отметка письма не ставится.
"""
from __future__ import annotations


class Always:
    """`Presence` сервера."""

    def own(self) -> bool:
        return True

    def absent(self) -> bool:
        return False


class NoMail:
    """`Mailer` роли без ящика: письмо не уходит."""

    def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
        return False


__all__ = ["Always", "NoMail"]
