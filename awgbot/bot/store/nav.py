"""nav.py — часть хранилища бота: активное меню чата, история меню и служебные
(контент-) сообщения, которые убираются при возврате в меню.

Одно живое меню в чате держится указателем `nav`: показ нового гасит кнопки прежнего.
История меню знает все нав-сообщения чата, а не только последнее: /start обязан убрать
ВСЕ прошлые, включая те, с которых кнопки уже сняты, — иначе после нескольких сессий
чат превращается в стопку мёртвых панелей. Предел — NAV_HISTORY_CAP: старше Telegram
всё равно не даст удалить, а хранить бесконечно незачем.
"""
from __future__ import annotations

from awgbot.render import timeutil

from ._db import COUNTERS, Files

NAV_HISTORY_CAP = 30


def get(f: Files, chat: int) -> int | None:
    with f.read() as c:
        row = c.execute("SELECT message FROM nav WHERE chat = ?", (int(chat),)).fetchone()
    return row[0] if row else None


def _set(c, chat: int, message) -> None:
    c.execute("INSERT INTO nav (chat, message, at) VALUES (?, ?, ?) "
              "ON CONFLICT(chat) DO UPDATE SET message = excluded.message, at = excluded.at",
              (int(chat), message, timeutil.now_iso()))


def set_message(f: Files, chat: int, message) -> None:
    with f.tx() as c:
        _set(c, chat, message)


def touch(f: Files, chat: int, message: int) -> int | None:
    """Сделать message активным меню и дописать его в историю ОДНОЙ транзакцией;
    вернуть прежний активный (для гашения его кнопок)."""
    with f.tx() as c:                          # история читается до записи — под замком
        row = c.execute("SELECT message FROM nav WHERE chat = ?", (int(chat),)).fetchone()
        prev = row[0] if row else None
        if prev != message:
            _set(c, chat, message)
        ids = [r[0] for r in c.execute("SELECT message FROM nav_history WHERE chat = ? ORDER BY seq",
                                       (int(chat),))]
        if message not in ids:
            seq = c.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM nav_history WHERE chat = ?",
                            (int(chat),)).fetchone()[0]
            c.execute("INSERT INTO nav_history (chat, seq, message) VALUES (?, ?, ?)", (int(chat), seq, message))
            c.execute("DELETE FROM nav_history WHERE chat = ? AND seq NOT IN "
                      "(SELECT seq FROM nav_history WHERE chat = ? ORDER BY seq DESC LIMIT ?)",
                      (int(chat), int(chat), NAV_HISTORY_CAP))
    return prev


def pop_history(f: Files, chat: int) -> list:
    """Забрать и очистить историю меню чата."""
    with f.tx(COUNTERS) as c:                  # чтение и снятие — под одним замком
        ids = [r[0] for r in c.execute("SELECT message FROM nav_history WHERE chat = ? ORDER BY seq",
                                       (int(chat),))]
        c.execute("DELETE FROM nav_history WHERE chat = ?", (int(chat),))
    return ids


def _content_ids(c, chat: int) -> list[int]:
    return [r[0] for r in c.execute("SELECT message FROM content WHERE chat = ? ORDER BY rowid", (int(chat),))]


def add_content(f: Files, chat: int, message: int) -> None:
    """Запомнить выданное контент-сообщение (ссылка/QR/файл/инструкция), чтобы удалить
    его при возврате в меню; уже запомненное не повторяется."""
    with f.tx() as c:                          # чтение и запись списка — под одним замком
        if int(message) not in _content_ids(c, chat):
            c.execute("INSERT INTO content (chat, message) VALUES (?, ?)", (int(chat), int(message)))


def remove_content(f: Files, chat: int, message: int) -> None:
    """Убрать одно из служебных: приглашение к вводу снова стало живым экраном
    («✖️ Отмена»), и уборка при возврате в меню не должна его снести."""
    with f.tx() as c:
        c.execute("DELETE FROM content WHERE chat = ? AND message = ?", (int(chat), int(message)))


def pop_content(f: Files, chat: int) -> list:
    """Забрать и очистить список контент-сообщений чата (для удаления), в порядке выдачи."""
    with f.tx() as c:
        ids = _content_ids(c, chat)
        if ids:
            c.execute("DELETE FROM content WHERE chat = ?", (int(chat),))
    return ids
