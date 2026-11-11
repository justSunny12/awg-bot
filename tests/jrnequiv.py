"""Сторож эквивалентности журнала данных резерва (режим прогона AWG_JRN_EQUIV=1).

Гарантия журнала — «ни одна запись приложения не идёт мимо него»: следующий,
применивший события держателя к своей копии, получает те же решения, маски и
данные хоста основы, что у держателя. Сторож проверяет это на каждом
интеграционном тесте с базой: на начале — `capture = 1` и копия базы, после
теста копия догоняется тем, что база получила за тест, и таблицы этих классов
сравниваются с живыми. История — только в гостевом режиме (от основы она не
едет).

Что база получила за тест, сторож записывает сам, на каждом соединении базы
продукта (временные триггеры поверх триггеров журнала, в отдельный файл рядом с
копией): так он видит и события, которые продукт потом подтвердит и сотрёт,
перенесёт в хвост или снимет вместе с захватом. Запись бывает двух видов:

  событие    — захваченное триггерами журнала (держатель пишет решение); к
               копии применяется так же, как применитель следующего;
  своя запись — то, что журнал по своему устройству событием не шлёт: запись
               под отметкой применения (применённые события второй стороны,
               откат и перебазирование хвоста, запись хоста о самой паре),
               запись при выключенном захвате (пары с журналом нет), строки
               этого хоста (dbnames.ROWS), чистка истории по сроку; к копии
               применяется образом строки.

Расхождение значит: где-то запись прошла мимо триггеров (сырое соединение,
`INSERT OR REPLACE` по уникальному ключу, не первичному, и т. п.) —
следующий в отъезде решал бы по базе, которой у держателя нет. Законные
исключения — тесты, которые сами пишут сырым соединением, подменяют файл
базы восстановлением или сливают базы при возврате прежним путём; свои
такие тесты помечаются `pytest.mark.jrn_raw` с причиной.
"""
from __future__ import annotations

import json
import os
import sqlite3

ENV = "AWG_JRN_EQUIV"
SIDE = "jeq"                 # имя присоединённого файла записей сторожа на соединениях базы
LOG = "jeq_ev"               # его таблица: имя без схемы (в теле триггера схему не пишут) — своё
ROWID = "__rowid__"          # ключ строки таблицы без первичного ключа
FAIL_HEAD = "журнал: запись мимо событий"     # начало отказа сторожа (conftest) — по нему его узнаёт сторож режима
PROBE_NAME = "Мимо журнала"                   # имя, которое проба пишет сырым соединением

# живой файл базы → (файл записей, гостевой режим); ставит start, снимает stop
_WATCH: dict[str, tuple[str, bool]] = {}
_ORIG_INSTALL = None


def enabled() -> bool:
    return os.environ.get(ENV, "") == "1"


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def events_after(conn: sqlite3.Connection, after: int):
    """События базы с номером больше after — по порядку (для сверок и тестов; рабочий код
    берёт их через infra/db/jrn `jrn_events_after`, пачками и по эпохе)."""
    from awgbot.util.rsvjrn.apply import Event
    return [Event.from_row(r) for r in conn.execute(
        "SELECT i, e, t, op, k, c, o, at FROM main.jrn_events WHERE i > ? ORDER BY i", (int(after),))]


# ── запись того, что база получила за тест ───────────────────────────────────

def _main_file(conn: sqlite3.Connection) -> str:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return os.path.realpath(row[2]) if row[2] else ""
    return ""


# захват журнала стоит (пара с журналом, не применение): без строки эпохи — не стоит
_CAUGHT = ("COALESCE((SELECT capture = 1 AND applying = 0 FROM main.jrn_meta WHERE id = 1), 0)")


def _obj(cols, side: str) -> str:
    if not cols:
        return "'{}'"
    return "json_object(" + ", ".join(
        f"{_lit(c)}, {side}.{'rowid' if c == ROWID else _q(c)}" for c in cols) + ")"


def _record(table: str, op: str, keys, side_k: str, cols, side_c: str | None) -> str:
    c = _obj(cols, side_c) if side_c else "NULL"
    return (f"INSERT INTO {LOG} (src, t, op, k, c) VALUES ('raw', {_lit(table)}, {_lit(op)}, "
            f"{_obj(keys, side_k)}, {c});")


def _hook_statements(conn: sqlite3.Connection, guest: bool) -> list[str]:
    """Временные триггеры сторожа: каждое событие журнала (не применителя) и каждая запись
    сравниваемых таблиц, которую захват журнала событием не пишет, — в файл записей."""
    from awgbot.agent.kernel import state as _state
    from awgbot.util.dbnames import rows_sql
    from awgbot.util.rsvjrn import classes, triggers
    schema = triggers.schema_of(conn)
    if "jrn_meta" not in schema or "jrn_events" not in schema:
        return []
    out = [f"CREATE TEMP TRIGGER IF NOT EXISTS jeq_cap AFTER INSERT ON main.jrn_events "
           f"WHEN COALESCE((SELECT applying FROM main.jrn_meta WHERE id = 1), 0) = 0 BEGIN "
           f"INSERT INTO {LOG} (src, i, e, t, op, k, c, o, at) VALUES ('cap', NEW.i, NEW.e, NEW.t, NEW.op, "
           f"NEW.k, NEW.c, NEW.o, NEW.at); END"]

    def trig(name: str, event: str, table: str, when: str, body: str) -> str:
        return (f"CREATE TEMP TRIGGER IF NOT EXISTS {name} AFTER {event} ON main.{_q(table)} "
                f"WHEN {when} BEGIN {body} END")

    for table, (_keys, _cols) in _compared(conn, guest).items():
        spec = schema[table]
        cols = [c for c, _ in spec]
        pk = [c for c, n in sorted(spec, key=lambda x: x[1]) if n] or [ROWID]
        full = cols + ([ROWID] if pk == [ROWID] else [])
        shared_new, shared_old = rows_sql(table, "NEW"), rows_sql(table, "OLD")
        if classes.history_captured(table, guest):
            # история: событием идёт только вставка; правка и чистка по сроку — свои у каждой стороны
            ins = f"{_CAUGHT}" + (f" AND {shared_new}" if shared_new else "")
            dele = upd = "0"
        else:
            ins = f"{_CAUGHT}" + (f" AND {shared_new}" if shared_new else "")
            dele = f"{_CAUGHT}" + (f" AND {shared_old}" if shared_old else "")
            upd = f"{_CAUGHT}" + (f" AND (({shared_old}) OR ({shared_new}))" if shared_new else "")
        out.append(trig(f"jeq_{table}_i", "INSERT", table, f"NOT ({ins})",
                        _record(table, "I", pk, "NEW", full, "NEW")))
        out.append(trig(f"jeq_{table}_u", "UPDATE", table, f"NOT ({upd})",
                        _record(table, "U", pk, "OLD", full, "NEW")))
        out.append(trig(f"jeq_{table}_d", "DELETE", table, f"NOT ({dele})",
                        _record(table, "D", pk, "OLD", [], None)))
    for st in _state.tables():
        keys = st.keys_of(classes.STATE_DECISION)
        if st.name not in schema or not keys:
            continue
        inkeys = ", ".join(_lit(k) for k in keys)
        cols = [c for c, _ in schema[st.name]]
        out.append(trig(f"jeq_{st.tag}_i", "INSERT", st.name, f"NEW.key IN ({inkeys}) AND NOT ({_CAUGHT})",
                        _record(st.name, "I", ["key"], "NEW", cols, "NEW")))
        out.append(trig(f"jeq_{st.tag}_u", "UPDATE", st.name,
                        f"(NEW.key IN ({inkeys}) OR OLD.key IN ({inkeys})) AND NOT ({_CAUGHT})",
                        _record(st.name, "U", ["key"], "OLD", cols, "NEW")))
        out.append(trig(f"jeq_{st.tag}_d", "DELETE", st.name, f"OLD.key IN ({inkeys}) AND NOT ({_CAUGHT})",
                        _record(st.name, "D", ["key"], "OLD", [], None)))
    return out


def _hook(conn: sqlite3.Connection) -> None:
    """Соединение базы под сторожем: файл записей присоединён, триггеры сторожа стоят."""
    watch = _WATCH.get(_main_file(conn))
    if watch is None:
        return
    side, guest = watch
    if not any(row[1] == SIDE for row in conn.execute("PRAGMA database_list")):
        conn.execute(f"ATTACH DATABASE ? AS {SIDE}", (side,))
    for s in _hook_statements(conn, guest):
        conn.execute(s)


def _install(conn: sqlite3.Connection, guest: bool = False) -> bool:
    ok = _ORIG_INSTALL(conn, guest=guest)
    if ok:
        _hook(conn)
    return ok


def start(db, copy_path: str, guest: bool = False) -> None:
    """Включить захват на живой базе, снять её копию (до записей теста) и начать запись
    того, что база получит: на этом соединении — сразу, на новых — при их открытии."""
    global _ORIG_INSTALL
    from awgbot.util.rsvjrn import triggers
    conn = db._connection()
    conn.execute("UPDATE jrn_meta SET capture = 1 WHERE id = 1")
    conn.commit()
    dst = sqlite3.connect(copy_path)
    try:
        conn.backup(dst)
    finally:
        dst.close()
    side = os.path.join(os.path.dirname(copy_path), "records.db")
    with sqlite3.connect(side) as s:
        s.execute("PRAGMA journal_mode = WAL")
        s.execute(f"CREATE TABLE IF NOT EXISTS {LOG} (seq INTEGER PRIMARY KEY AUTOINCREMENT, src TEXT NOT NULL, "
                  "i INTEGER, e INTEGER, t TEXT, op TEXT, k TEXT, c TEXT, o TEXT, at TEXT)")
    s.close()
    _WATCH[_main_file(conn)] = (side, bool(guest))
    if _ORIG_INSTALL is None:
        _ORIG_INSTALL = triggers.install
        triggers.install = _install
    _hook(conn)


def stop() -> None:
    """Снять запись: новые соединения — без триггеров сторожа."""
    global _ORIG_INSTALL
    from awgbot.util.rsvjrn import triggers
    _WATCH.clear()
    if _ORIG_INSTALL is not None:
        triggers.install = _ORIG_INSTALL
        _ORIG_INSTALL = None


# ── догон копии и сравнение ──────────────────────────────────────────────────

def _compared(conn, guest: bool) -> dict[str, tuple[list[str], list[str]]]:
    """Таблица → (ключ, сравниваемые колонки) по реестру и живой схеме."""
    from awgbot.util.rsvjrn import classes, triggers
    from tests import statesql
    out: dict[str, tuple[list[str], list[str]]] = {}
    for table, spec in triggers.schema_of(conn).items():
        if table not in classes.TABLES or table in statesql.names():
            continue
        cols = [c for c, _ in spec]
        keys = [c for c, pk in sorted(spec, key=lambda x: x[1]) if pk]
        if classes.history_captured(table, guest):
            # история — дописка: номер строки у получателя свой, сравниваем содержимое
            out[table] = ([], [c for c in cols if c not in keys])
            continue
        cap = classes.captured_columns(table, cols, guest)
        if cap:
            out[table] = (keys, list(dict.fromkeys(keys + cap)))
    return out


def _cond(k: dict) -> tuple[str, list]:
    return " AND ".join(f"{'rowid' if c == ROWID else _q(c)} IS ?" for c in k), list(k.values())


def _own_record(conn, table: str, op: str, k: dict, c: dict | None) -> None:
    """Своя запись базы — образом строки, по первичному ключу (или номеру строки)."""
    have = {r[1] for r in conn.execute(f"PRAGMA main.table_info({_q(table)})")} | {ROWID}
    vals = {col: v for col, v in (c or {}).items() if col in have}
    where, args = _cond(k)
    t = _q(table)

    def cols_of(d):
        return ", ".join("rowid" if col == ROWID else _q(col) for col in d)

    if op == "D":
        conn.execute(f"DELETE FROM main.{t} WHERE {where}", args)
        return
    sets = ", ".join(f"{'rowid' if col == ROWID else _q(col)} = ?" for col in vals)
    if op == "U" or conn.execute(f"SELECT 1 FROM main.{t} WHERE {where}", args).fetchone():
        conn.execute(f"UPDATE main.{t} SET {sets} WHERE {where}", list(vals.values()) + args)
        return
    conn.execute(f"INSERT INTO main.{t} ({cols_of(vals)}) VALUES ({', '.join('?' for _ in vals)})",
                 list(vals.values()))


def replay(copy: sqlite3.Connection, side_path: str) -> list[str]:
    """Догнать копию записями сторожа по порядку; вернуть не вставшее."""
    from awgbot.util.rsvjrn import apply as japply
    lost: list[str] = []
    side = sqlite3.connect(side_path)
    try:
        rows = side.execute(f"SELECT src, i, e, t, op, k, c, o, at FROM {LOG} ORDER BY seq").fetchall()
    finally:
        side.close()
    tables = {r[0] for r in copy.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
    cols_cache: dict[str, list[str]] = {}
    copy.execute("BEGIN")
    try:
        for src, i, e, t, op, k, c, o, at in rows:
            copy.execute("SAVEPOINT jeq")
            try:
                if src == "raw":
                    _own_record(copy, t, op, json.loads(k or "{}"), json.loads(c) if c else None)
                else:
                    ev = japply.Event.from_row((i, e, t, op, k, c, o, at))
                    if ev.op in japply.COUNTER_OPS:
                        japply._counter_op(copy, ev)
                    elif japply._table(ev) not in tables:
                        lost.append(f"не встало: {ev.t} {ev.op} {ev.k}: таблицы нет")
                    else:
                        name = japply._table(ev)
                        if name not in cols_cache:
                            cols_cache[name] = japply._columns(copy, name)
                        japply._row(copy, ev, cols_cache[name])
                copy.execute("RELEASE jeq")
            except sqlite3.IntegrityError as err:
                copy.execute("ROLLBACK TO jeq")
                copy.execute("RELEASE jeq")
                what = "своя запись" if src == "raw" else "не встало"
                lost.append(f"{what}: {t} {op} {k}: {err}")
        copy.execute("COMMIT")
    except Exception:
        copy.execute("ROLLBACK")
        raise
    return lost


def _rows(conn, table: str, keys: list[str], cols: list[str]) -> list[tuple]:
    """Строки, общие для пары: строки этого хоста (привязка root, ключ API, код администратора)
    событием не идут и у следующего свои — в сравнение не входят."""
    from awgbot.util.dbnames import rows_sql
    sel = ", ".join(_q(c) for c in cols)
    order = ", ".join(_q(c) for c in (keys or cols))
    shared = rows_sql(table)
    return [tuple(r) for r in conn.execute(f"SELECT {sel} FROM main.{_q(table)}"
                                           + (f" WHERE {shared}" if shared else "") + f" ORDER BY {order}")]


def _state(conn) -> list[tuple]:
    from awgbot.util.rsvjrn import classes
    from tests import statesql
    return sorted((k, v) for k, v in statesql.items(conn, "main").items() if k in classes.STATE_DECISION)


def check(live_path: str, copy_path: str, guest: bool) -> list[str]:
    """Догнать копию тем, что живая база получила за тест, и вернуть расхождения (пусто — равны)."""
    watch = _WATCH.get(os.path.realpath(live_path))
    side = watch[0] if watch else os.path.join(os.path.dirname(copy_path), "records.db")
    live = sqlite3.connect(live_path)
    copy = sqlite3.connect(copy_path, isolation_level=None)
    try:
        copy.execute("PRAGMA foreign_keys = ON")              # как у следующего: соединение DatabaseCore
        return replay(copy, side) + diff(live, copy, guest)
    finally:
        live.close()
        copy.close()


def diff(live, copy, guest: bool = False) -> list[str]:
    """Расхождения решений, масок, данных хоста (и истории у гостя) двух баз."""
    problems: list[str] = []
    for table, (keys, cols) in _compared(live, guest).items():
        a, b = _rows(live, table, keys, cols), _rows(copy, table, keys, cols)
        if a != b:
            only_live = [r for r in a if r not in b][:3]
            only_copy = [r for r in b if r not in a][:3]
            problems.append(f"{table}: у держателя {len(a)} строк, у следующего {len(b)}; "
                            f"только у держателя {only_live}, только у следующего {only_copy} ({cols})")
    a, b = _state(live), _state(copy)
    if a != b:
        problems.append(f"состояние: у держателя {a}, у следующего {b}")
    return problems
