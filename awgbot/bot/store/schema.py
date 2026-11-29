"""Таблицы базы бота `ui.db` — все в одном месте, как описание таблиц модуля агента.

Схема досоздаётся на каждом открытии (`CREATE TABLE IF NOT EXISTS`): новая таблица появляется в уже
размеченной базе без смены вида. Смена формы уже существующей таблицы — это новый вид базы (`KIND`):
шагов схемы у базы бота нет, она держит только показ.
"""
from __future__ import annotations

# тот же вид, что у части интерфейса в резервной копии: формат следов интерфейса один
KIND = "awg-bot-ui/2"
# отметка вида живёт в таблице служебных отметок рядом с поясом и отпечатком показа: отдельная таблица
# ради одной строки — лишняя сущность
KIND_KEY = "kind"

# порядок истории меню и служебных сообщений — по rowid: новая строка получает rowid больше наибольшего
# в таблице, а снимаются всегда самые старые строки чата или все его строки — порядок внутри чата держится
DDL: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS ui_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ui_nav (chat_id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ui_nav_history (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, "
    "UNIQUE (chat_id, message_id))",
    "CREATE TABLE IF NOT EXISTS ui_content (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, "
    "UNIQUE (chat_id, message_id))",
)
