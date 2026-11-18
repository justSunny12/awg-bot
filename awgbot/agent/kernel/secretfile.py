"""secretfile.py — файл секретов части агента (`agent/secrets.env`): одно место на секрет.

Читает и пишет файл только ядро; модуль-владелец секрета получает от сборки `SecretFile`
аргументом `build` (не через `Conf`) и обращается только к именам своих объявлений
(`Setting(..., secret=True, file="agent/secrets.env")` в своём `model.py`; имя записи —
`Setting.key`). Сейчас владелец один — `slots` (токены ботов слотов `GW_BOT_TOKEN_<N>`); прочие
секреты агента лежат в базе у своих модулей (пароль ящика — `st_mail`, фраза копий —
`st_backups`, токен провайдера DNS — `st_reserve`) и остаются там. Значения в журнал процесса,
данные отказа и хранилище идемпотентности не идут. Форма значений — одна строка печатных знаков
без кавычек и `=`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.proto.types import Max, Min

PATH_IN_PART: Final = "agent/secrets.env"            # путь в каталоге части агента; права 0600, владелец — агент
Name = Annotated[str, Min(1), Max(64)]               # имя записи: [A-Z][A-Z0-9_]*
Secret = Annotated[str, Min(1), Max(512)]


class SecretFile(Protocol):
    """Секреты одного модуля-владельца: имена — только из его объявлений (чужое имя —
    `KeyError`). Запись — атомарная (`fsatomic`), права 0600."""

    def get(self, name: Name) -> Secret | None:
        """Значение; записи нет — `None`. Файл не читается — `OSError`."""
        ...

    def put(self, name: Name, value: Secret) -> None:
        """Записать (заменить). Значение не по форме — `ValueError` без значения в тексте."""

    def drop(self, name: Name) -> bool:
        """Убрать запись; ответ — была ли."""
        ...


__all__ = ["Name", "PATH_IN_PART", "Secret", "SecretFile"]
