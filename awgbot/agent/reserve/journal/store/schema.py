"""schema.py — таблицы хранилища журнала: имена и операторы создания.

Единственное место, где имена `jrn_meta`, `jrn_events`, `jrn_tail`, `jrn_counts`, `jrn_seen`, `jrn_moments` стоят
литералом: остальные файлы хранилища берут их константами отсюда. Таблицы собирает схема роли ядра (`TABLES`,
форма `kernel.schema.Table`); в копию и реплику они не идут — о живом процессе (реестр владения).

Строка эпохи (`jrn_meta`, одна, `id = 1`) несёт и строку автомата `jrn_meta` движка: роль, эпоху, держателя и
ограждение пишут только операции смены роли, подшаг, срок, счётчик, код срыва и тело — `save` движка.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import Table

META: Final = "jrn_meta"
EVENTS: Final = "jrn_events"
TAIL: Final = "jrn_tail"
COUNTS: Final = "jrn_counts"
SEEN: Final = "jrn_seen"
MOMENTS: Final = "jrn_moments"

# Роль `following` и `fenced` запрещают решения временными триггерами соединения; `applying` — 1 только внутри
# транзакции применения чужих решений (и записи о самой паре в следовании): другие соединения её не видят.
_META: Final = Table(META, ("""
CREATE TABLE jrn_meta (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    epoch      INTEGER NOT NULL DEFAULT 0,            -- номер права записи; растёт на каждой передаче
    holder     TEXT    NOT NULL DEFAULT 'self' CHECK (holder IN ('self', 'peer')),
    role       TEXT    NOT NULL DEFAULT 'holder' CHECK (role IN ('holder', 'following', 'fenced')),
    fence      TEXT    NOT NULL DEFAULT '',           -- причины ограждения держателя-себя через запятую
    capture    INTEGER NOT NULL DEFAULT 0,            -- 1 — пара с журналом: решения пишутся событиями
    applying   INTEGER NOT NULL DEFAULT 0,
    applied    INTEGER NOT NULL DEFAULT 0,            -- последний применённый номер чужого события
    acked      INTEGER NOT NULL DEFAULT 0,            -- последний свой номер, подтверждённый второй стороной
    fork_i     INTEGER NOT NULL DEFAULT 0,            -- точка расхождения последней передачи
    cnt_bn     INTEGER NOT NULL DEFAULT 0,            -- пачки счётчиков этого хоста: последний выданный номер,
    cnt_ack    INTEGER NOT NULL DEFAULT 0,            --   последний подтверждённый,
    cnt_s0     INTEGER NOT NULL DEFAULT 0,            --   строки последней пачки (s0, s1]
    cnt_s1     INTEGER NOT NULL DEFAULT 0,
    changed_at TEXT    NOT NULL DEFAULT '',           -- момент последней смены роли (диагностика)
    why        TEXT    NOT NULL DEFAULT '',           -- код факта смены роли (диагностика)
    cut        TEXT,                                  -- граница решений бывшей основы (база гостя, открытого кодом)
    dropped_e  INTEGER NOT NULL DEFAULT 0,            -- бывшая основа: под эпохой гостя отброшено …
    dropped_n  INTEGER NOT NULL DEFAULT 0,            -- … столько её решений хвоста
    step       TEXT    NOT NULL DEFAULT '',           -- строка автомата: подшаг,
    episode    TEXT    NOT NULL DEFAULT '',           --   эпизод,
    rev        INTEGER NOT NULL DEFAULT 0,            --   номер перехода,
    entered_at TEXT    NOT NULL DEFAULT '',           --   момент входа в состояние,
    due_at     TEXT,                                  --   срок моментом,
    due_mono   REAL,                                  --   по монотонным часам загрузки due_boot,
    due_boot   TEXT,
    tries      INTEGER NOT NULL DEFAULT 0,
    fail       TEXT    NOT NULL DEFAULT '',           --   код последнего срыва автомата,
    data       TEXT    NOT NULL DEFAULT ''            --   тело; пусто — строки автомата ещё нет
)""",))

# События решений: образ строки (ключ, новые и прежние значения колонок решений) или операция держателя над
# счётчиками (month | period | tmerge). Номер — сквозной номер линии: не переиспользуется и после удаления.
_EVENTS: Final = Table(EVENTS, ("""
CREATE TABLE jrn_events (
    i          INTEGER PRIMARY KEY AUTOINCREMENT,
    e          INTEGER NOT NULL,                      -- эпоха
    t          TEXT    NOT NULL,                      -- таблица (у ключа состояния — имя состояния на проводе)
    op         TEXT    NOT NULL,                      -- I | U | D | month | period | tmerge
    k          TEXT    NOT NULL,                      -- JSON ключа строки (или аргументов операции)
    c          TEXT,                                  -- JSON: колонки решений → новые значения
    o          TEXT,                                  -- JSON: прежние значения тех же колонок
    at         TEXT    NOT NULL                       -- момент решения с поясом
)""",))

# Хвост старой эпохи: hold — отложен до точки расхождения; wait — откачен, к отправке; open — хвост из открытия
# по журналу (лежит под своими ключами строк: номер записи плюс сдвиг).
_TAIL: Final = Table(TAIL, ("""
CREATE TABLE jrn_tail (
    i          INTEGER PRIMARY KEY,
    e          INTEGER NOT NULL,
    t          TEXT    NOT NULL,
    op         TEXT    NOT NULL,
    k          TEXT    NOT NULL,
    c          TEXT,
    o          TEXT,
    at         TEXT    NOT NULL,
    state      TEXT    NOT NULL DEFAULT 'wait' CHECK (state IN ('hold', 'wait', 'open'))
)""",))

# Исходящие дельты счётчиков этого хоста (трафик, РФ, последнее рукопожатие).
_COUNTS: Final = Table(COUNTS, ("""
CREATE TABLE jrn_counts (
    s          INTEGER PRIMARY KEY AUTOINCREMENT,     -- номер строки — только растёт
    month      TEXT    NOT NULL,                      -- 'YYYY-MM' последнего сброса
    device_id  INTEGER NOT NULL,
    rx         INTEGER NOT NULL DEFAULT 0,
    tx         INTEGER NOT NULL DEFAULT 0,
    rf_rx      INTEGER NOT NULL DEFAULT 0,
    rf_tx      INTEGER NOT NULL DEFAULT 0,
    hs         INTEGER                                -- последнее рукопожатие (секунды эпохи), максимум
)""",))

# Принятые пачки счётчиков чужих хостов: повтор по номеру отбрасывается.
_SEEN: Final = Table(SEEN, ("""
CREATE TABLE jrn_seen (
    host       TEXT    PRIMARY KEY,
    s          INTEGER NOT NULL
)""",))

# Моменты подтверждённых решений держателя по строке и колонке: правило «позднее решение главнее» при переносе
# хвоста второй стороны. Второй стороне не едут никогда.
_MOMENTS: Final = Table(MOMENTS, ("""
CREATE TABLE jrn_moments (
    t          TEXT    NOT NULL,
    k          TEXT    NOT NULL,                      -- канонический JSON ключа строки
    col        TEXT    NOT NULL,
    at         TEXT    NOT NULL,
    PRIMARY KEY (t, k, col)
) WITHOUT ROWID""",))

TABLES: Final[tuple[Table, ...]] = (_META, _EVENTS, _TAIL, _COUNTS, _SEEN, _MOMENTS)

__all__ = ["COUNTS", "EVENTS", "META", "MOMENTS", "SEEN", "TABLES", "TAIL"]
