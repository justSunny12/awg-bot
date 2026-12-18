"""roles.py — словарь роли установки: слово роли привета агента → переводчик данных кнопок.

Роль установки — слово роли из привета агента (`server`); это не роль человека в чате
(администратор, пользователь, держатель — по ответу агента), поэтому модуль и тип зовутся иначе:
`roles.py`, `BotRole`.

В каркасе у роли — имя (для журнала, не для ветвлений) и переводчик данных кнопок разделов.
Слова роли и её разделы настроек приходят с разделами.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from aiogram.filters.callback_data import CallbackData

from awgbot.bot.callbacks import Menu, SetCB

# (раздел, действие, ключ, значение) — внутренний язык разделов
Action = tuple[str, str, str, str]


class RoleCB(Protocol):
    """Переводчик между внутренним языком разделов — (раздел, действие, ключ, значение) — и данными
    кнопки роли. Классы данных кнопок не меняются: упакованные строки в чатах должны работать. У бота
    сервера перевод прямой (`SetCB`)."""

    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> CallbackData: ...

    def parse(self, data: str | None) -> Action | None: ...

    def menu(self) -> CallbackData:
        """Данные «в меню» из корня настроек — главная роли."""
        ...


class _MainCB:
    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> CallbackData:
        return SetCB(sec=sec, act=act, key=key, val=val)

    def parse(self, data: str | None) -> Action | None:
        if not str(data or "").startswith("set:"):
            return None
        try:
            cb = SetCB.unpack(str(data))
        except (ValueError, TypeError):
            return None
        return cb.sec, cb.act, cb.key, cb.val

    def menu(self) -> CallbackData:
        return Menu(action="main")


@dataclass(frozen=True)
class BotRole:
    name: str                           # "main" — для журнала, не для ветвлений
    cb: RoleCB = field(compare=False)   # переводчик данных кнопок роли


MAIN = BotRole(name="main", cb=_MainCB())

# слово роли привета агента → словарь роли
_BY_WORD = {"server": MAIN}


def of(word: str) -> BotRole | None:
    """Словарь роли установки по слову роли привета; незнакомое слово — None (бот этой роли не ведёт)."""
    return _BY_WORD.get(word)


__all__ = ["Action", "RoleCB", "BotRole", "MAIN", "of"]
