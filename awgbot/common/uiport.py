"""uiport — шов между хранилищем бота (awgbot/bot/store) и прежними слоями процесса.

Нижние слои бота не импортируют: база прежнего слоя и прежний слой резерва зовут
следы интерфейса по прежним именам, а хранилище бота ставит себя сюда при своём импорте
(`provide`). Процесс без бота (шлюз без бота) его не собирает — и следов интерфейса
у него нет. База подписывается на коммиты хранилища своего файла (`listen`): пока следы
лежали в общей базе, их запись была её коммитом, и подписчики базы видели её.

Здесь же — где лежат файлы хранилища, переноса и приёма при базе (`paths_for_base`,
`intake_for_base`) и параметр /start снимка (`snap_param`): их берут и бот, и прежний слой.
"""
from __future__ import annotations

import os
import threading
from typing import Any, Callable

from awgbot.common import listlink

TRANSFER_TAG = "ui-4.2.json"
INTAKE_TAG = "ui-in.json"
_ON_BASE = "bot.db"

_provider: Callable[[str], Any] | None = None
_listeners: dict[str, list[Callable[[str], None]]] = {}
_lock = threading.Lock()


def paths_for_base(db_path: str | os.PathLike[str]) -> tuple[str, str]:
    """(файл хранилища, файл переноса) для базы по её пути: у `bot.db` — `ui.db` и файл
    переноса TRANSFER_TAG в том же каталоге, у базы с другим именем — `<имя>.ui.db` и
    `<имя>.<TRANSFER_TAG>` (две базы в одном каталоге — два хранилища)."""
    folder, name = os.path.split(os.path.abspath(str(db_path)))
    if name == _ON_BASE:
        return os.path.join(folder, "ui.db"), os.path.join(folder, TRANSFER_TAG)
    stem = name[:-3] if name.endswith(".db") else name
    return os.path.join(folder, f"{stem}.ui.db"), os.path.join(folder, f"{stem}.{TRANSFER_TAG}")


def intake_for_base(db_path: str | os.PathLike[str]) -> str:
    """Файл приёма хранилища при базе (common/uihand): у `bot.db` — INTAKE_TAG в том же
    каталоге, у базы с другим именем — `<имя>.<INTAKE_TAG>`; правило имён — то же, что у
    файлов хранилища и переноса."""
    folder, name = os.path.split(os.path.abspath(str(db_path)))
    if name == _ON_BASE:
        return os.path.join(folder, INTAKE_TAG)
    stem = name[:-3] if name.endswith(".db") else name
    return os.path.join(folder, f"{stem}.{INTAKE_TAG}")


def provide(fn: Callable[[str], Any]) -> None:
    """Хранилище бота по пути базы — ставит пакет хранилища при импорте."""
    global _provider
    _provider = fn


def store_at(db_path: str) -> Any:
    """Хранилище бота при базе; бота в процессе нет — LookupError."""
    if _provider is None:
        raise LookupError("bot store is not assembled in this process")
    return _provider(db_path)


def listen(store_path: str, fn: Callable[[str], None]) -> None:
    """fn(вид транзакции) — после каждого коммита хранилища в этом файле."""
    with _lock:
        _listeners.setdefault(str(store_path), []).append(fn)


def unlisten(store_path: str, fn: Callable[[str], None]) -> None:
    with _lock:
        left = [f for f in _listeners.get(str(store_path), []) if f is not fn]
        if left:
            _listeners[str(store_path)] = left
        else:
            _listeners.pop(str(store_path), None)


def listeners(store_path: str) -> tuple[Callable[[str], None], ...]:
    with _lock:
        return tuple(_listeners.get(str(store_path), ()))


def committed(store_path: str, kind: str) -> None:
    """Коммит хранилища: подписчикам файла; сбой подписчика запись не роняет."""
    for fn in listeners(store_path):
        try:
            fn(kind)
        except Exception:                                     # noqa: BLE001 — подписчик не роняет запись
            pass


def snap_param(st: Any, bot_username: str, chat: int, role: str, title: str, rows: Any, back: str = "",
               new: bool = False, n: int | None = None, missing: int = 0, tail_note: str = "") -> str:
    """Параметр /start снимка (`list-snap-<ключ>`) или пусто; st — хранилище бота или
    прежняя база с тем же `list_snap_keep` (прежний слой резерва пишет снимок хвоста журнала
    по базе). Синхронный: обработчики зовут его в потоке (bot/lists/snapshot.snap_param).
    Без имени бота снимок не пишется: ссылки в тексте всё равно не будет, а запись
    занимала бы место среди снимков чата. tail_note — чем кончить строку
    «… и ещё N — …», когда остаток лежит не в журнале этого бота."""
    if not bot_username:
        return ""
    key = st.list_snap_keep(int(chat), role, title, list(rows), back, new, n, missing, tail_note)
    return listlink.build("snap", key=key) if key else ""
