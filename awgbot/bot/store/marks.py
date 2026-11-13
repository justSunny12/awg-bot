"""marks.py — часть хранилища бота: отметки интерфейса «какое сообщение чата что показывает».

Номер чата и сообщения Telegram — состояние интерфейса, владелец — бот, а не агент: агент знает
факт своей области (вопрос висит, снят, переход ключей кончился), бот — каким сообщением он его
показал и что в нём поправить. Отметка одна на имя: новый показ того же вопроса её заменяет;
`take` снимает её (итог правит сообщение один раз). `tag` — чей это показ (отпечаток серверного
значения приглашения): отметка другого показа по чужому отпечатку не отдаётся и остаётся на месте.

Имена: `q:<раздел>` — вопрос с сервера AWG в чате бота шлюза (`link` — приглашение сменить ключи
линка: итог и отзыв поправят его; `keep` — копия настроек шлюза: снятый сервером вопрос свернётся
под кат), `restart_wait` — обещание «бот перезапускается» (его исполняет новый процесс). В перенос
и приём хранилища отметки не идут: они живут до следующего события своего сообщения.
"""
from __future__ import annotations

import json

from ._db import DATA, Files


def put(f: Files, name: str, chat: int, message: int, text: str = "", tag: str = "") -> None:
    body = json.dumps({"text": str(text), "tag": str(tag)}, ensure_ascii=False)
    with f.tx(DATA) as c:
        c.execute("INSERT INTO ui_mark (name, chat, message, body) VALUES (?, ?, ?, ?) "
                  "ON CONFLICT(name) DO UPDATE SET chat = excluded.chat, message = excluded.message, "
                  "body = excluded.body", (str(name), int(chat), int(message), body))


def take(f: Files, name: str, tag: str = "") -> tuple[int, int, str] | None:
    """(чат, сообщение, текст) отметки — она снимается; нет её или `tag` не её — None (чужая остаётся)."""
    with f.tx(DATA) as c:
        row = c.execute("SELECT chat, message, body FROM ui_mark WHERE name = ?", (str(name),)).fetchone()
        if row is None:
            return None
        try:
            body = json.loads(row[2])
        except ValueError:
            body = {}
        if tag and str(body.get("tag") or "") != str(tag):
            return None
        c.execute("DELETE FROM ui_mark WHERE name = ?", (str(name),))
    return int(row[0]), int(row[1]), str(body.get("text") or "")


def drop(f: Files, name: str) -> None:
    with f.tx(DATA) as c:
        c.execute("DELETE FROM ui_mark WHERE name = ?", (str(name),))
