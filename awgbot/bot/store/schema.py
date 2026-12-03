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
    # служебные сообщения; `issued` — 1 у выданного ключа (ссылка, QR, файл конфигурации)
    "CREATE TABLE IF NOT EXISTS ui_content (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, "
    "issued INTEGER NOT NULL DEFAULT 0, UNIQUE (chat_id, message_id))",
    # снимки и отметки «больше не хранится» (`gone`: '' — живой, 'expired' | 'evicted'); моменты — ISO 8601 до
    # секунд со смещением, `rows` — JSON-список строк; `message_id` — показывающее сообщение, 0 — никакое
    "CREATE TABLE IF NOT EXISTS ui_snap (key TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, at TEXT NOT NULL, "
    "exp TEXT NOT NULL, seq INTEGER NOT NULL, title TEXT NOT NULL, n INTEGER NOT NULL, rows TEXT NOT NULL, "
    "back TEXT NOT NULL, message_id INTEGER NOT NULL DEFAULT 0, gone TEXT NOT NULL DEFAULT '')",
    # уборка на записи разбирает только свой чат: снимки чужих чатов на каждую запись не читаются
    "CREATE INDEX IF NOT EXISTS ui_snap_chat ON ui_snap (chat_id)",
    # записи сообщений: `kb` — JSON клавиатуры ('' — нет), `keys` — JSON-список ключей снимков, `cap` — текст
    # записи — подпись
    "CREATE TABLE IF NOT EXISTS ui_msg (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, "
    "sent TEXT NOT NULL, kb TEXT NOT NULL, keys TEXT NOT NULL, html TEXT NOT NULL, note TEXT NOT NULL, "
    "cap INTEGER NOT NULL, upd TEXT NOT NULL, PRIMARY KEY (chat_id, message_id))",
    # журнал «отправлено, исход не назван»: строки очереди событий агента, ушедшие в Telegram до подтверждения, —
    # по паре (строка, чат): у строки с несколькими адресами каждый чат получает её один раз; текстов нет — номер
    # строки, номер события, вид, момент события, чат и момент отправки
    "CREATE TABLE IF NOT EXISTS ui_sent (seq INTEGER NOT NULL, eid INTEGER NOT NULL, kind TEXT NOT NULL, "
    "at TEXT NOT NULL, chat INTEGER NOT NULL, sent_at TEXT NOT NULL, PRIMARY KEY (seq, chat))",
    # живые сообщения: ключ события в чате → сообщение, которое правят строки этого ключа; `at` — момент события,
    # которое завело запись; порядок вытеснения — по rowid (перепривязка заводит строку заново)
    "CREATE TABLE IF NOT EXISTS ui_live (key TEXT NOT NULL, chat INTEGER NOT NULL, message INTEGER NOT NULL, "
    "at TEXT NOT NULL, PRIMARY KEY (key, chat))",
    # окна итогов обновления с живой «⬅️ В меню»; `at` — момент события окна
    "CREATE TABLE IF NOT EXISTS ui_report (chat INTEGER NOT NULL, message INTEGER NOT NULL, at TEXT NOT NULL, "
    "PRIMARY KEY (chat, message))",
)
