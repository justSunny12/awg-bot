"""s002 — шаг 2: следы интерфейса бота — из базы в файл переноса хранилища бота.

Живое меню чатов, служебные сообщения, история меню, снимки списков и записи
сообщений базы 4.2 лежали в общей базе: строки таблицы `ui_state` и ключи состояния
`nav_history:<чат>`, `list_snap:…` (шаг 1 разложил их по таблице владельца как есть).
Теперь их держит хранилище бота — свой файл рядом с базой (awgbot/bot/store). Шаг
выписывает их файлом переноса рядом с базой (`uiport.paths_for_base`) ровно в том виде,
который хранилище забирает при первом открытии (bot/store/transfer: строки `ui_state` и
значения ключей дословно), и только потом удаляет из базы — той же транзакцией, что
поднимает номер схемы.

Обрыв посреди шага не теряет и не удваивает: файл пишется атомарно (свой временный файл
рядом, подмена имени) до удаления строк; упал коммит — строки на месте, повтор шага
выписывает тот же файл заново поверх; файл, уже забранный хранилищем, оно второй раз не
применяет (отметка переноса). Следов нет — файла нет. База без файла на диске (в
памяти) со следами — отказ шага: положить их некуда, а молча потерять нельзя.

Таблица `ui_state` остаётся в схеме пустой: её описание — часть схемы, которую шаг 1
сверяет с базой прежнего выпуска.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Final

from awgbot.common import uihand, uiport

from .. import state
from ..migrate import Counts, Ctx, Tally

TITLE: Final = "следы интерфейса бота — в файл переноса его хранилища"
TABLE: Final = "ui_state"
KEYS: Final = ("nav_history:", "list_snap:")            # формы ключей следов в таблице владельца (st_ui)
MOVED: Final = "в файл переноса"
STATE: Final = "состояние следов"                       # имя счёта ключей в итоге шага


def _base_file(con: sqlite3.Connection) -> str:
    for _seq, name, path in con.execute("PRAGMA database_list"):
        if name == "main":
            return str(path or "")
    return ""


def run(con: sqlite3.Connection, ctx: Ctx) -> Counts:
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    rows: list[dict[str, object]] = []
    if TABLE in have:
        rows = [{"chat_id": chat, "nav_message_id": nav, "content_msg_ids": ids}
                for chat, nav, ids in con.execute(
                    f"SELECT chat_id, nav_message_id, content_msg_ids FROM {TABLE} ORDER BY chat_id")]
    pairs: dict[str, str] = {}
    for prefix in KEYS:
        pairs.update(state.select(con, prefix=prefix))
    if rows or pairs:
        base = _base_file(con)
        if not base:
            raise RuntimeError("база без файла на диске — следам интерфейса нет места рядом с ней")
        moved = uiport.paths_for_base(base)[1]
        body = {"format": uihand.FORMAT, "ui_state": rows, "state": dict(sorted(pairs.items()))}
        uihand.write_file(moved, json.dumps(body, ensure_ascii=False))
        con.execute(f"DELETE FROM {TABLE}")
        for prefix in KEYS:
            state.delete_prefix(con, prefix)
        ctx.log.info("схема: шаг %d — следы интерфейса бота выписаны в %s: меню чатов %d, ключей %d",
                     ctx.number, moved, len(rows), len(pairs))
    return {TABLE: Tally(before=len(rows), accounted={MOVED: len(rows)}),
            STATE: Tally(before=len(pairs), accounted={MOVED: len(pairs)})}
