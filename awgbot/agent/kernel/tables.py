"""tables.py — DDL таблиц, которые приходят с ядром: состояние владельцев,
идентичность и службы ядра.

Одни и те же описания исполняют оба пути к схеме: создание свежей базы и шаг
перехода живой — им остаётся позвать `ensure_*` на соединении своей транзакции.
Создание идёт по одному оператору и без `executescript`: тот коммитит перед
собой, а шаг обязан остаться в одной транзакции с подъёмом номера схемы.

Группы:
- состояние (`state_statements`) — таблицы «ключ → строка» владельцев, по
  записям `state` реестра владения: таблица на запись, столбцы у всех одни;
- идентичность (`IDENTITY`) — участники, роли без профиля, привязки, ключи
  API, коды приглашений и привязок; владелец — модуль идентичности;
- службы ядра (`SERVICES`) — журнал действий, исходы действий под ключом
  идемпотентности и очередь событий; владелец — ядро;
- журнал данных резерва (`JOURNAL`) — моменты подтверждённых решений держателя;
  владелец — журнал резерва.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Final, Sequence

from awgbot.proto import owners

# ── идентичность ─────────────────────────────────────────────────────────────

PARTICIPANTS: Final = """
CREATE TABLE participants (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL DEFAULT '',     -- подпись в текстах, если у профиля имени нет
    created_at  TEXT    NOT NULL
)"""

PARTICIPANT_ROLES: Final = """
CREATE TABLE participant_roles (
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    role           TEXT    NOT NULL CHECK (role IN ('admin', 'peer_admin')),
    PRIMARY KEY (participant_id, role)
)"""

IDENTITIES: Final = """
CREATE TABLE identities (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    provider       TEXT    NOT NULL,             -- перечень — реестр поставщиков в коде, без CHECK
    subject        TEXT    NOT NULL,             -- '123456789' | 'root' | id ключа
    label          TEXT    NOT NULL DEFAULT '',  -- имя у поставщика
    handle         TEXT    NOT NULL DEFAULT '',  -- короткое имя у поставщика
    seen_at        TEXT,                         -- когда имя сверяли в последний раз
    created_at     TEXT    NOT NULL,
    UNIQUE (provider, subject)
)"""

# основная привязка участника и все его привязки ищутся по участнику — на каждой строке профиля
IDENTITIES_PARTICIPANT: Final = """
CREATE INDEX identities_participant ON identities(participant_id, provider)"""

API_KEYS: Final = """
CREATE TABLE api_keys (
    id             TEXT PRIMARY KEY,             -- = identities.subject, 8 знаков
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
                                                 -- чей ключ: привязка отозванного ключа снимается, а запись остаётся
    sha256         TEXT NOT NULL,                -- хэш секрета (32 случайных байта)
    created_at     TEXT NOT NULL,
    last_used_at   TEXT,
    revoked_at     TEXT
)"""

CLAIMS: Final = """
CREATE TABLE claims (                            -- коды: приглашения и привязки
    code_sha256    TEXT PRIMARY KEY,
    purpose        TEXT NOT NULL CHECK (purpose IN ('profile', 'holder', 'admin')),
    target_id      INTEGER,                      -- профиль | устройство | NULL
    mode           TEXT NOT NULL DEFAULT '' CHECK (mode IN ('', 'first', 'add', 'replace')),
                                                 -- вид кода администратора; у кодов с целью пусто
    expires_at     TEXT,                         -- NULL — до использования (приглашения)
    created_by     TEXT NOT NULL,                -- актор
    created_at     TEXT NOT NULL
)"""

# один живой код на профиль или устройство: перевыпуск заменяет
CLAIMS_TARGET: Final = """
CREATE UNIQUE INDEX claims_target ON claims(purpose, target_id) WHERE target_id IS NOT NULL"""

IDENTITY: Final[tuple[str, ...]] = (PARTICIPANTS, PARTICIPANT_ROLES, IDENTITIES, IDENTITIES_PARTICIPANT, API_KEYS,
                                    CLAIMS, CLAIMS_TARGET)

# ── службы ядра ──────────────────────────────────────────────────────────────

ACTION_LOG: Final = """
CREATE TABLE action_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,                    -- telegram:123 | cli:root | apikey:k7f2; system:* не пишется
    op         TEXT NOT NULL,                    -- devices.add
    target     TEXT NOT NULL DEFAULT '',         -- profile:12 | device:40
    outcome    TEXT NOT NULL,                    -- ok | <код ошибки>
    req        TEXT NOT NULL DEFAULT ''          -- id запроса кадра
)"""

ACTION_LOG_AT: Final = """
CREATE INDEX action_log_at    ON action_log(at)"""

ACTION_LOG_ACTOR: Final = """
CREATE INDEX action_log_actor ON action_log(actor, at)"""

# Ключ — пара «область, ключ»: область — класс вызывающего (один класс не вытесняет
# исходы другого), ключ — «актор|ключ вызывающего». Запись «исполняется» исхода не
# имеет, завершённая — имеет: одно без другого не бывает (CHECK). `boot` —
# метка процесса, занявшего ключ: по ней «исполняется» своего процесса
# отличается от оставшейся после прежнего. Время — секунды эпохи по часам хоста:
# срок обязан пережить перезапуск, а сравнивать его приходится в каждом вызове.
KERNEL_IDEM: Final = """
CREATE TABLE kernel_idem (
    scope      TEXT    NOT NULL,                 -- класс вызывающего: bot | cli
    key        TEXT    NOT NULL,                 -- актор|ключ вызывающего
    print      TEXT    NOT NULL,                 -- отпечаток запроса: sha256 метода и аргументов
    state      TEXT    NOT NULL CHECK (state IN ('run', 'done')),
    boot       TEXT    NOT NULL,                 -- метка процесса, занявшего ключ
    outcome    TEXT,                             -- JSON исхода: {"result": …} | {"error": [код, данные]}
    at         INTEGER NOT NULL,                 -- когда ключ занят
    expires    INTEGER NOT NULL,                 -- с этого момента записи нет
    PRIMARY KEY (scope, key),
    CHECK ((state = 'run') = (outcome IS NULL))
) WITHOUT ROWID"""

KERNEL_IDEM_EXPIRES: Final = """
CREATE INDEX kernel_idem_expires ON kernel_idem(expires)"""

# Очередь событий: строка на адресата, ждёт подтверждения подписчика или срока жизни. Моменты — в
# поясе хранения, сравниваются строками. Подтверждённые и снятые строки живут срок хранения: по ним
# команда терминала показывает последние события и работает правило «один раз» (dedup).
EV_OUTBOX: Final = """
CREATE TABLE ev_outbox (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    eid        INTEGER NOT NULL,                 -- событие: seq его первой строки (строка — на адресата)
    at         TEXT    NOT NULL,                 -- момент выпуска
    kind       TEXT    NOT NULL,
    variant    TEXT    NOT NULL DEFAULT '',
    role       TEXT    NOT NULL,                 -- роль адресата
    pid        INTEGER NOT NULL DEFAULT 0,       -- участник; 0 — держатели роли на момент доставки
    urgency    TEXT    NOT NULL,                 -- critical | normal | silent — как решено при выпуске
    fields     TEXT    NOT NULL,                 -- JSON по схеме каталога, без секретов
    actions    TEXT    NOT NULL DEFAULT '[]',    -- JSON: кнопки, которые место выпуска оставило из допустимых
    thread     TEXT    NOT NULL DEFAULT '',      -- ключ нити замещения
    dedup      TEXT    NOT NULL DEFAULT '',      -- ключ «один раз»
    until      TEXT    NOT NULL DEFAULT '',      -- срок жизни; пусто — не протухает
    state      TEXT    NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'acked', 'failed', 'expired', 'replaced')),
    acked_by   TEXT    NOT NULL DEFAULT '',      -- канал, чей исход записан
    acked_at   TEXT    NOT NULL DEFAULT '',
    mailed     TEXT    NOT NULL DEFAULT '',      -- момент письма по событию
    flaw       TEXT    NOT NULL DEFAULT ''       -- чем событие не сошлось с каталогом
)"""

EV_OUTBOX_STATE: Final = """
CREATE INDEX ev_outbox_state ON ev_outbox(state, seq)"""

EV_OUTBOX_DEDUP: Final = """
CREATE INDEX ev_outbox_dedup ON ev_outbox(kind, dedup) WHERE dedup != ''"""

SERVICES: Final[tuple[str, ...]] = (ACTION_LOG, ACTION_LOG_AT, ACTION_LOG_ACTOR, KERNEL_IDEM, KERNEL_IDEM_EXPIRES,
                                    EV_OUTBOX, EV_OUTBOX_STATE, EV_OUTBOX_DEDUP)

# ── журнал данных резерва ────────────────────────────────────────────────────

# Момент последнего решения держателя по строке и колонке: подтверждённые события
# удаляются, а правило «позднее решение главнее» при переносе хвоста второй стороны
# сравнивает с их моментами. Ключ строки — канонический JSON (ключи по порядку).
JRN_MOMENTS: Final = """
CREATE TABLE jrn_moments (
    t          TEXT NOT NULL,                    -- таблица
    k          TEXT NOT NULL,                    -- JSON ключа строки
    col        TEXT NOT NULL,                    -- колонка
    at         TEXT NOT NULL,                    -- момент решения, ISO с поясом
    PRIMARY KEY (t, k, col)
) WITHOUT ROWID"""

JOURNAL: Final[tuple[str, ...]] = (JRN_MOMENTS,)

# ── состояние владельцев ─────────────────────────────────────────────────────

# Значение — строка, как её пишет владелец (пустая — тоже значение); `updated_at`
# ставит шов состояния при каждой записи.
_STATE: Final = """
CREATE TABLE {name} (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""


def state_statements() -> tuple[str, ...]:
    """DDL таблиц состояния — по записям реестра, в порядке записи."""
    return tuple(_STATE.format(name=rec.name) for rec in owners.load().of_kind("state"))


# ── создание ─────────────────────────────────────────────────────────────────

_NAME: Final = re.compile(r"\s*CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\s+([a-z][a-z0-9_]*)")


def name_of(statement: str) -> str:
    """Имя таблицы или индекса, которые создаёт оператор."""
    found = _NAME.match(statement)
    if found is None:
        raise ValueError(f"не оператор создания таблицы или индекса: {statement[:40]!r}")
    return found.group(1)


def _ensure(con: sqlite3.Connection, statements: Sequence[str]) -> tuple[str, ...]:
    # По одному оператору и по имени, а не `IF NOT EXISTS` в тексте: текст DDL остаётся
    # тем, что попадёт в sqlite_master и в снимок схемы, без служебных слов.
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    made = []
    for statement in statements:
        name = name_of(statement)
        if name not in have:
            con.execute(statement.strip())
            made.append(name)
    return tuple(made)


def ensure_state(con: sqlite3.Connection) -> tuple[str, ...]:
    """Таблицы состояния владельцев, которых в базе ещё нет; возвращает созданное.
    Транзакция — у вызывающего."""
    return _ensure(con, state_statements())


def ensure_identity(con: sqlite3.Connection) -> tuple[str, ...]:
    """Таблицы идентичности, которых в базе ещё нет; возвращает созданное.
    Транзакцию не открывает и не закрывает — она у вызывающего."""
    return _ensure(con, IDENTITY)


def ensure_services(con: sqlite3.Connection) -> tuple[str, ...]:
    """Таблицы служб ядра (журнал действий, исходы действий), которых в базе
    ещё нет; возвращает созданное. Транзакция — у вызывающего."""
    return _ensure(con, SERVICES)


def ensure_journal(con: sqlite3.Connection) -> tuple[str, ...]:
    """Таблицы журнала данных резерва, которых в базе ещё нет; возвращает созданное.
    Транзакция — у вызывающего."""
    return _ensure(con, JOURNAL)
