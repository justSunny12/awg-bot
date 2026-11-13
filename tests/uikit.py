"""Обвязка тестов хранилища бота: снимки и записи сообщений — в прежнем виде ключей.

Снимки списков и записи сообщений лежат в хранилище бота (`awgbot/bot/store`, файл рядом с
базой), а не в состоянии общей базы. Тесты, которые смотрели сырые строки состояния
(`list_snap:<ключ>`, `list_snap:m:<чат>:<номер>`), смотрят их здесь тем же видом: ключ —
прежний, значение — тело записи строкой. Аргумент — база (`Database`) или хранилище.
"""
from __future__ import annotations

from awgbot.bot import store as _store
from awgbot.bot.store import listsnap


def of(db) -> _store.Store:
    """Хранилище бота при базе (или само хранилище)."""
    return db if isinstance(db, _store.Store) else _store.for_base(db.path)


def _split(key: str) -> tuple[str, tuple]:
    if key.startswith(listsnap.MSG_PREFIX):
        chat, _, mid = key[len(listsnap.MSG_PREFIX):].partition(":")
        return "msg", (int(chat), int(mid))
    if key.startswith(listsnap.PREFIX):
        return "snap", (key[len(listsnap.PREFIX):],)
    raise ValueError(f"не ключ снимка или записи сообщения: {key}")


def items(db) -> dict[str, str]:
    """Все снимки, отметки и записи сообщений: прежний ключ → тело."""
    with of(db).files.read() as c:
        out = {listsnap.PREFIX + str(k): str(b) for k, b in c.execute("SELECT key, body FROM list_snap")}
        out.update({f"{listsnap.MSG_PREFIX}{ch}:{m}": str(b)
                    for ch, m, b in c.execute("SELECT chat, mid, body FROM list_msg")})
    return out


def keys(db, prefix: str = listsnap.PREFIX) -> list[str]:
    """Прежние ключи с таким началом, по алфавиту."""
    return sorted(k for k in items(db) if k.startswith(prefix))


def count(db, prefix: str = listsnap.PREFIX) -> int:
    return len(keys(db, prefix))


def row(db, key: str) -> tuple[str] | None:
    """(тело,) по прежнему ключу или None."""
    raw = items(db).get(key)
    return None if raw is None else (raw,)


def get(db, key: str) -> str | None:
    found = row(db, key)
    return None if found is None else found[0]


def put(db, key: str, body: str) -> None:
    """Записать тело по прежнему ключу как есть (в обход правил хранилища — для подложенных записей)."""
    kind, k = _split(key)
    with of(db).files.tx() as c:
        if kind == "msg":
            c.execute("INSERT OR REPLACE INTO list_msg (chat, mid, body) VALUES (?, ?, ?)", (*k, body))
        else:
            c.execute("INSERT OR REPLACE INTO list_snap (key, chat, body) VALUES (?, ?, ?)",
                      (*k, _chat(body), body))


def delete(db, key: str) -> None:
    kind, k = _split(key)
    with of(db).files.tx() as c:
        if kind == "msg":
            c.execute("DELETE FROM list_msg WHERE chat = ? AND mid = ?", k)
        else:
            c.execute("DELETE FROM list_snap WHERE key = ?", k)


def _chat(body: str) -> int:
    import json
    try:
        data = json.loads(body)
        return int(data.get("chat") or 0) if isinstance(data, dict) else 0
    except (ValueError, TypeError):
        return 0
