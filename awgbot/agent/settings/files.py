"""files.py — хранилище модуля settings: файлы conf установки.

Читает и пишет тот же модуль файлов настроек, что все места установки
(`common.settings`): общий кэш, его обновляет и наблюдатель каталога, — правка
руками видна чтению; запись сохраняет комментарии, заменяет файл атомарно и
запускает реакции на изменившиеся ключи. Функции модуля файлов берутся по имени
в момент вызова.
"""
from __future__ import annotations

from typing import Final

from awgbot.common import settings

_ABSENT: Final = object()


class Unwritable(Exception):
    """Файл настроек не разбирается на запись (правили руками и сломали); текст —
    слова хранилища, прежние значения целы."""


class Files:
    """Ключи «<файл>.<путь>» в файлах conf установки."""

    def read(self, key: str) -> tuple[bool, object]:
        """(есть ли ключ в файле, значение)."""
        got: object = settings.get(key, _ABSENT)
        return (False, None) if got is _ABSENT else (True, got)

    def write(self, key: str, value: object) -> None:
        """Записать значение; файл не разбирается — `Unwritable` с текстом хранилища."""
        try:
            settings.set_value(key, value)
        except settings.SettingsWriteError as e:
            raise Unwritable(str(e)) from e
