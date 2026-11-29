"""Хранилище бота: своя база `ui.db` в каталоге данных бота.

Пакет — единственное место бота, где есть `sqlite3` и SQL; в базу агента бот ходит только API агента.
Таблицы описаны в `schema`, функции над `Db` — в модулях по предмету; из цикла событий они зовутся
через `Db.run` — запись идёт в потоке. Модули: `nav` (живое меню и история меню), `content`
(служебные сообщения), `meta` (служебные отметки процесса).
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from . import content, meta, nav, schema
from .db import FILE, Db, Refused, open_db
from .schema import KIND

# каталог данных бота по реестру владения (`proto/owners.toml`, запись `ui.db`); в работе его называет
# systemd через `StateDirectory=` юнита бота
DEFAULT_DIR = Path("/var/lib/awg-bot-ui")


def where(env: Mapping[str, str]) -> Path:
    """Каталог данных бота: `$STATE_DIRECTORY` юнита (у systemd — список через «:», берётся первый),
    без него — каталог по реестру владения."""
    first = env.get("STATE_DIRECTORY", "").split(":")[0]
    return Path(first) if first else DEFAULT_DIR


def open_store(directory: Path) -> Db:
    """Открыть базу бота со всеми таблицами `schema`; чужой файл — `Refused`, файл не тронут."""
    return open_db(directory)


__all__ = ["DEFAULT_DIR", "FILE", "KIND", "Db", "Refused", "content", "meta", "nav", "open_store",
           "schema", "where"]
