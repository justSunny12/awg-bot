"""place.py — место показа: чат и вкладка (тема личного чата) в нём.

Место называет тот, кто шлёт новое сообщение или спрашивает о чате («какое меню живое», «что выдано», «на какой
странице список»). Правка, гашение и удаление обходятся номером чата: номер сообщения в чате один на все его вкладки.

Место нажатия и входящего берётся из самого сообщения (`Place.of`); номера вкладки обработчик раздела не называет.
Тип берёт и хранилище, а оно открывается раньше, чем процесс загружает aiogram: здесь aiogram — только для типов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aiogram.types import InaccessibleMessage, Message


@dataclass(frozen=True, slots=True)
class Place:
    """`thread` — номер вкладки; None — общая."""
    chat: int
    thread: int | None = None

    @classmethod
    def of(cls, message: Message | InaccessibleMessage) -> Place:
        """Место сообщения. Номер ветки ответов без признака темы — не вкладка: тем же правилом aiogram выбирает, куда
        уходит `message.answer`. У сообщения, содержимое которого Telegram уже не отдаёт, вкладка неизвестна — общая."""
        if not getattr(message, "is_topic_message", None):
            return cls(message.chat.id)
        return cls(message.chat.id, getattr(message, "message_thread_id", None))

    @classmethod
    def account(cls, subject: int) -> Place:
        """Личный чат аккаунта Telegram, которому пишут без его сообщения и нажатия (снятый аккаунт администратора):
        вкладки, где человек сейчас, взять неоткуда — общая."""
        return cls(subject)


__all__ = ["Place"]
