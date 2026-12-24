"""Хранилище бота: своя база `ui.db` в каталоге данных бота.

Пакет — единственное место бота, где есть `sqlite3` и SQL; в базу агента бот ходит только API агента.
Таблицы описаны в `schema`, функции над `Db` — в модулях по предмету; из цикла событий они зовутся
через `Db.run` — запись идёт в потоке. Модули: `nav` (живое меню и история меню), `content`
(служебные сообщения), `meta` (служебные отметки процесса), `snaps` (снимки событий для экрана «весь
список» и отметки «больше не хранится»), `msgs` (записи сообщений: что в них править — мёртвые ссылки,
«Скрыть», итог), `sent` (журнал строк очереди событий, отправленных до подтверждения), `live` (живые
сообщения: ключ события в чате → сообщение), `report` (окна итогов обновления с живой «В меню»), `part` (часть
интерфейса в резервной копии: снимок и приём), `expiry` (сроки снимков и «Скрыть»; пояс показа и «сейчас» —
аргументами), `shown` (смена экрана: живое меню и служебные одним заходом).
"""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from pathlib import Path

from . import content, expiry, live, meta, msgs, nav, part, report, schema, sent, shown, snaps
from .db import FILE, Db, DbError, Refused, open_db
from .schema import KIND

# каталог данных бота по реестру владения (`proto/owners.toml`, запись `ui.db`); в работе его называет
# systemd через `StateDirectory=` юнита бота
DEFAULT_DIR = Path("/var/lib/awg-bot-ui")


def where(env: Mapping[str, str]) -> Path:
    """Каталог данных бота: `$STATE_DIRECTORY` юнита (у systemd — список через «:», берётся первый),
    без него — каталог по реестру владения."""
    first = env.get("STATE_DIRECTORY", "").split(":")[0]
    return Path(first) if first else DEFAULT_DIR


def open_store(directory: Path, *, now: Callable[[], float] = time.time) -> Db:
    """Открыть базу бота со всеми таблицами `schema`. База чужого вида — `Refused("foreign")`, файл не тронут;
    файл не база — отложен в сторону, база начата чистой; сбой диска или замок — `Refused("io")`."""
    return open_db(directory, now=now)


__all__ = ["DEFAULT_DIR", "FILE", "KIND", "Db", "DbError", "Refused", "content", "expiry", "live", "meta", "msgs", "nav",
           "open_store", "part", "report", "schema", "sent", "shown", "snaps", "where"]
