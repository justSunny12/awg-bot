"""
rebase.py — часть пакета rsvjrn (см. __init__): перенос хвоста старой эпохи
поверх базы держателя.

Хвост — события бывшего держателя после точки расхождения (`jrn_tail`). Журнала
новой эпохи для сравнения нет (подтверждённые события удаляются), поэтому
сравнение — по значениям: у события есть прежние значения колонок (`o`) — то,
что было на этом месте до правки хвоста. Для каждой изменённой колонки:

| в базе держателя сейчас | итог |
|---|---|
| прежнее значение хвоста | правка хвоста применяется |
| новое значение хвоста | уже так — ничего |
| другое | **спорное**: позднее решение главнее |

Спорное разрешается сразу, без разбора человеком: момент правки хвоста (`at`
его события) против момента последнего решения держателя по той же строке и
колонке (moments: его живые события до начала переноса и моменты
подтверждённых решений). Позже — строго: моменты равны, момент держателя
неизвестен или моменты не сравнить — остаётся держатель.

| вид спорного (`kind`) | итог |
|---|---|
| `column`: колонку меняли обе стороны | хвост позже — его значение поверх, иначе — значение держателя |
| `column` маски блокировок | биты без спора — побитно (бит, поставленный или снятый хвостом, ставится, если держатель этот бит не менял; менял так же — не спор); спорные биты — того, кто позже |
| `delete`: хвост удаляет строку, которую держатель менял | момент держателя — самый поздний по изменённым им колонкам; хвост позже — строка удаляется, иначе остаётся |
| `gone`: строки у держателя уже нет | правка хвоста заменена |
| `unique`, `failed`: занятое уникальное значение, отказ базы | правка хвоста заменена |
| зависит от не вставшей вставки (`orphan`) | правка хвоста заменена |
| служебные колонки (`QUIET`) | не спор: применяется, если держатель не трогал, иначе — его значение |

Цепочка правок хвоста по одной колонке идёт по порядку номеров: проигравшая
первая не мешает выиграть следующей, более поздней. Моменты держателя — только
по событиям, которые были до начала переноса: правки, которые пишет сам
перенос, решениями держателя не считаются.

- вставка — как есть; `id` занят — новый `id` и перенос ссылок в следующих
  событиях хвоста (номер участника — в его привязках, ролях и профиле; номер
  профиля и устройства — ещё и в цели кода): ключи, ссылки и прежние значения
  сравниваются и пишутся в номерах держателя; конфликт уникальности (адрес,
  ключ, аккаунт Telegram, код той же цели) — заменена; привязка не встала — не
  встаёт и участник, заведённый хвостом ради неё: профиль хвоста остаётся
  ждать, а не становится активным без аккаунта, и его приглашение не гасится;
- `month`, `period` — пропуск: сбросы по времени держатель делает сам;
- `tmerge` — обе строки на месте — сложить; иначе пропуск.

Применённое пишется обычным соединением держателя — захват превращает его в
события его эпохи, и они идут второй стороне обычным порядком; момент у них —
события хвоста, которое их породило (moments.stamp), а не переноса, но и не позже
переноса. Отчёт — полный
список спорного (`Report.disputed`), без обрезки: у каждой записи `won` — чьё
значение осталось (`holder` или `tail`); строки и снимок списка делает основа.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from awgbot.agent.kernel import state as _state

from . import admit as _admit, moments as _moments, qname as _q
from .apply import Event, _columns, _counter_op, _drop_null_secrets
from .apply import _table as _tb
from .classes import MASK_COLUMNS, NOT_TAIL, SECRET_COLUMNS

# Соседи прежнего слоя: имена ставит сборка прежнего пути (awgbot/util/rsvjrn) при импорте —
# модуль их не импортирует.
OWN_ID: Any = None                                  # awgbot.util.dbnames.OWN_ID
REFS: Any = None                                    # awgbot.util.dbnames.REFS
UNIQUE: Any = None                                  # awgbot.util.dbnames.UNIQUE
ref_holds: Any = None                               # awgbot.util.dbnames.ref_holds
refs_from: Any = None                               # awgbot.util.dbnames.refs_from
rows_sql: Any = None                                # awgbot.util.dbnames.rows_sql

# Уникальные значения, за которые спорят строки хвоста и держателя, ссылки на id (при
# вставке под новым id — перенос в следующих событиях хвоста) и таблицы со своим id —
# общие со слиянием при возврате (util/dbnames): UNIQUE, REFS, OWN_ID.
# Значение — тот же OWN_ID: ставит сборка прежнего пути вместе с ним.
REMAPPED: Any = None
# колонка истории, которой она называет строку родителя (ссылки истории — по имени колонки)
_PARENT_COL = {"clients": "client_id", "devices": "device_id", "participants": "participant_id"}
# строка, ради которой хвост завёл её родителя: не встала она — не встаёт и он
# (участник без единственной привязки — профиль без аккаунта)
SOLE_CHILD: dict[str, tuple[str, str]] = {"identities": ("participants", "participant_id")}
# служебные колонки: спор по ним — не спор (держатель прав, админу это шум); имя аккаунта
# у поставщика пишет тот, кто видел сообщение человека последним
QUIET: dict[str, tuple[str, ...]] = {
    "identities": ("label", "handle", "seen_at"), "client_subscription": ("notified_thresholds",),
    "client_quota": ("traffic_notified", "bonus_granted_month"), "client_grace": ("grace_pending_cut",),
}
# значения, которые в отчёт (и в уведомление, и в журнал) не идут — не путать с SECRET_COLUMNS реестра
# (пустой секрет основы — «не трогать»): здесь только то, что нельзя показывать. Хэш кода —
# тоже: код короткий, по хэшу его подбирают
HIDDEN_VALUE_COLS: dict[str, tuple[str, ...]] = {
    "devices": ("private_key", "preshared_key"), "claims": ("code_sha256",), "client_pause": ("resume_code",),
    _state.WIRE: ("value",),
}


HOLDER, TAIL = "holder", "tail"                               # чьё значение осталось (`won` записи спорного)


@dataclass
class Report:
    moved: int = 0                                            # применённые события, и выигравшие спор
    skipped: int = 0                                          # не хвост: данные хоста, сбросы по времени, таблицы нет
    # спорное: `won` — holder (правка хвоста заменена) или tail (заменено значение держателя:
    # оно в `kept`, вставшее значение хвоста — в `tail`)
    disputed: list[dict] = field(default_factory=list)


def _where(k: dict) -> tuple[str, list]:
    return " AND ".join(f"{_q(c)} IS ?" for c in k), list(k.values())


def _remap(table: str, values: dict, id_map: dict) -> dict:
    """Значения строки хвоста в номерах держателя. Ссылка с условием (цель кода) судится
    по той же строке — образ события несёт её целиком."""
    out = dict(values)
    refs = [(parent, col) for parent, col, cond in refs_from(table) if ref_holds(cond, out)]
    if table.endswith("_histories"):                          # история — ссылки по имени колонки
        refs += [(parent, col) for parent, col in _PARENT_COL.items() if parent in ("clients", "devices")]
    for parent, col in refs:
        if _int(out.get(col)) is not None:
            out[col] = id_map[parent].get(_int(out[col]), out[col])
    if table in REMAPPED and _int(out.get("id")) is not None:
        out["id"] = id_map[table].get(_int(out["id"]), out["id"])
    return out


def _row(conn, table: str, k: dict, *, any_row: bool = False):
    """Строка держателя по ключу. Правке и удалению хвоста видна только общая строка
    (dbnames.ROWS): до привязки `cli:root` и кода администратора хвост не дотягивается;
    `any_row` — кто занял уникальное значение, спрашивают у всех строк."""
    where, args = _where(k)
    shared = "" if any_row else rows_sql(table)
    prev, conn.row_factory = conn.row_factory, sqlite3.Row
    try:
        return conn.execute(f"SELECT * FROM main.{_q(table)} WHERE {where}" + (f" AND {shared}" if shared else ""),
                            args).fetchone()
    finally:
        conn.row_factory = prev                              # соединение держателя — дальше всему процессу


def _client_of(conn, table: str, k: dict, vals: dict) -> int | None:
    """Профиль, к которому относится строка (для строки отчёта)."""
    if table == "clients":
        return _int(k.get("id"))
    if vals.get("client_id") is not None:
        return _int(vals["client_id"])
    if k.get("client_id") is not None:
        return _int(k["client_id"])
    if table == "claims":                                     # код — профиля или устройства, смотря чей
        target = _int(vals.get("target_id"))
        if vals.get("purpose") == "profile" or target is None:
            return target
        return _one(conn, "SELECT client_id FROM main.devices WHERE id = ?", target)
    who = k.get("id") if table == "participants" else vals.get("participant_id", k.get("participant_id"))
    if who is not None and table in ("participants", "identities", "participant_roles"):
        return _one(conn, "SELECT id FROM main.clients WHERE participant_id = ?", who)
    dev = vals.get("device_id", k.get("device_id")) if table != "devices" else k.get("id")
    if dev is not None:
        return _one(conn, "SELECT client_id FROM main.devices WHERE id = ?", dev)
    return None


def _one(conn, sql: str, arg) -> int | None:
    row = conn.execute(sql, (arg,)).fetchone()
    return _int(row[0]) if row else None


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _taken_by(conn, table: str, vals: dict) -> dict | None:
    """Чья строка держателя заняла уникальное значение вставки хвоста: её имя и профиль.
    У привязки имени нет — называется профиль её участника; у кода — профиль или
    устройство, чей это код."""
    for cols in UNIQUE.get(table, ()):
        if any(vals.get(c) is None for c in cols):
            continue
        row = _row(conn, table, {c: vals[c] for c in cols}, any_row=True)
        if row is None:
            continue
        keys = row.keys()
        got = dict(row)
        client = row["client_id"] if "client_id" in keys else _client_of(conn, table, got, got)
        name = row["name"] if "name" in keys else ""
        if table == "claims" and row["purpose"] == "holder":
            dev = _row(conn, "devices", {"id": row["target_id"]})
            name = dev["name"] if dev is not None else ""
        elif "name" not in keys and client is not None:
            owner = _row(conn, "clients", {"id": client})
            name = owner["name"] if owner is not None else ""
        return {"col": cols[-1], "id": row["id"] if "id" in keys else None, "name": name, "client_id": client}
    return None


def _mask(base: int, mine: int, cur: int) -> tuple[int, bool]:
    """Побитно: биты, которые хвост менял (base → mine), — его, если держатель их не менял
    по-другому; (итог, был ли спор)."""
    base, mine, cur = int(base or 0), int(mine or 0), int(cur or 0)
    tail_bits = base ^ mine
    holder_bits = base ^ cur
    clash = tail_bits & holder_bits & (mine ^ cur)
    result = (cur & ~tail_bits) | (mine & tail_bits)
    result = (result & ~clash) | (cur & clash)
    return result, bool(clash)


def rebase(conn: sqlite3.Connection, events: list[Event], *, before_commit=None,
           sender: "_admit.Sender | None" = None, now: Any = None) -> Report:
    """Перенести хвост поверх базы держателя одной транзакцией (каждое событие — своей
    точкой сохранения: спорное и не вставшее не отменяют остального). before_commit(conn,
    report) — в той же транзакции (отметка «хвост перенесён»). `sender` — чей хвост
    (отправитель — гость): события проходят приём (`admit`), отвергнутые — в `skipped`.
    `now` — момент переноса (ISO с поясом, часы зовущего): момент перенесённого решения не
    позже него (moments.stamp); не назван — момент часов этого хоста сейчас."""
    rpt = Report()
    if now is None:
        now = datetime.now(timezone.utc).isoformat()
    if sender is not None:
        schema, kept = _admit.Schema(conn), []
        for ev in events:
            got, _why = _admit.admit(ev, _admit.of_sender(sender, ev), schema)
            if got is None:
                rpt.skipped += 1
            else:
                kept.append(got)
        events = kept
    id_map: dict[str, dict[int, int]] = {t: {} for t in REMAPPED}
    failed: dict[str, set] = {t: set() for t in REMAPPED}     # вставки, не вставшие по уникальности
    born: dict[str, dict[int, int]] = {t: {} for t in REMAPPED}   # вставленное этим хвостом: его id → id у держателя
    unbound: set[int] = set()                                 # профили хвоста, чей участник не встал: их приглашения живы
    tables = {r[0] for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
    conn.execute("BEGIN IMMEDIATE")
    try:
        mom = _moments.Holder.at_start(conn)                 # решения держателя — до первой правки переноса
        for ev in sorted(events, key=lambda x: x.i):
            if _code_kept(ev, unbound):
                rpt.skipped += 1                             # следствие уже названного спора — не отдельная строка
                continue
            if _orphan(ev, failed):
                if ev.t == "clients" and ev.op == "U" and _int(ev.k.get("id")) is not None:
                    unbound.add(int(ev.k["id"]))
                # строка хвоста не встала — её дальнейшие правки не должны лечь на чужую строку держателя
                rpt.disputed.append({"kind": "gone", "table": ev.t, "key": dict(ev.k), "op": ev.op,
                                     "client_id": None, "col": "", "tail": None, "kept": None, "taken_by": None,
                                     "i": ev.i, "name": str((ev.c or {}).get("name") or (ev.o or {}).get("name") or ""),
                                     "orphan": True, "won": HOLDER})
                continue
            n0 = len(rpt.disputed)
            top = _moments.top(conn) if "jrn_events" in tables else None
            conn.execute("SAVEPOINT jrn_rb")
            try:
                n = _event(conn, ev, id_map, tables, rpt, born, mom)
                if top is not None:
                    _moments.stamp(conn, top, ev.at, now)      # момент решения — хвоста, но не позже переноса
                conn.execute("RELEASE jrn_rb")
            except sqlite3.IntegrityError as e:
                conn.execute("ROLLBACK TO jrn_rb")
                conn.execute("RELEASE jrn_rb")
                for d in rpt.disputed[n0:]:                  # правка события не встала — осталось значение держателя
                    d["won"] = HOLDER
                vals = _remap(ev.t, dict(ev.c or {}), id_map)
                tb = _taken_by(conn, ev.t, vals) if ev.op in ("I", "U") else None
                kind = "unique" if "UNIQUE" in str(e).upper() else "failed"
                if ev.op == "I" and ev.t in REMAPPED and ev.k.get("id") is not None:
                    failed[ev.t].add(int(ev.k["id"]))
                    _fail_parent(conn, ev, failed, born)
                rpt.disputed.append({"kind": kind, "table": ev.t, "key": dict(ev.k), "op": ev.op,
                                     "client_id": _client_of(conn, ev.t, ev.k, vals), "col": tb["col"] if tb else "",
                                     "tail": {k: vals.get(k) for k in ("name", "address", "subject")
                                              if vals.get(k) is not None}, "kept": None,
                                     "taken_by": tb, "why": str(e)[:160], "i": ev.i, "won": HOLDER})
                continue
            if n:
                rpt.moved += 1
        for d in rpt.disputed:
            hidden = HIDDEN_VALUE_COLS.get(str(d.get("table")), ())
            if d.get("col") in hidden:
                d.update(tail=None, kept=None, secret=True)    # значения ключей и кодов — никуда
            if any(c in hidden for c in d.get("key") or {}):   # ключ строки кода — его хэш: тоже никуда
                d.update(key={c: None if c in hidden else v for c, v in d["key"].items()},
                         tail=None, kept=None, secret=True)
        if before_commit is not None:
            before_commit(conn, rpt)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return rpt


def _orphan(ev: Event, failed: dict) -> bool:
    """Событие про строку (или её детей), чья вставка из хвоста не встала."""
    vals = {**(ev.o or {}), **(ev.c or {}), **(ev.k or {})}
    for parent, ids in failed.items():
        if not ids:
            continue
        if ev.t == parent and _int(vals.get("id")) in ids:
            return True
        cols = [c for t, c, cond in REFS.get(parent, ()) if t == ev.t and ref_holds(cond, vals)]
        if parent in _PARENT_COL:
            cols.append(_PARENT_COL[parent])
        if any(_int(vals.get(c)) in ids for c in cols if vals.get(c) is not None):
            return True
    return False


def _code_kept(ev: Event, unbound: set) -> bool:
    """Гашение приглашения профиля, чья привязка не встала: принять его человек не смог —
    код остаётся, профиль ждёт (прежде активация была одной правкой и не вставала целиком)."""
    o = ev.o or {}
    return ev.t == "claims" and ev.op == "D" and o.get("purpose") == "profile" and _int(o.get("target_id")) in unbound


def _fail_parent(conn, ev: Event, failed: dict, born: dict) -> None:
    """Не встала строка, ради которой хвост завёл её родителя (SOLE_CHILD): родитель
    снимается и считается не вставшим — правки хвоста, которые на него ссылаются
    (профиль получает участника, становится активным), уйдут в спорное, а не лягут."""
    link = SOLE_CHILD.get(ev.t)
    old = _int((ev.c or {}).get(link[1])) if link else None
    if link is None or old is None or old not in born[link[0]]:
        return
    conn.execute(f"DELETE FROM main.{_q(link[0])} WHERE id = ?", (born[link[0]].pop(old),))
    failed[link[0]].add(old)


def _event(conn, ev: Event, id_map: dict, tables: set, rpt: Report, born: dict, mom: _moments.Holder) -> bool:
    """Одно событие хвоста; True — что-то применено."""
    if ev.t in NOT_TAIL:
        rpt.skipped += 1
        return False
    if ev.op in ("month", "period"):
        rpt.skipped += 1                                     # сбросы по времени держатель делает сам
        return False
    if ev.op == "tmerge":
        src = id_map["devices"].get(int(ev.k["src"]), int(ev.k["src"]))
        dst = id_map["devices"].get(int(ev.k["dst"]), int(ev.k["dst"]))
        have = {r[0] for r in conn.execute("SELECT device_id FROM main.device_traffic WHERE device_id IN (?, ?)",
                                            (src, dst))}
        if have != {src, dst}:
            rpt.skipped += 1
            return False
        _counter_op(conn, Event(i=ev.i, e=ev.e, t=ev.t, op="tmerge", k={"src": src, "dst": dst}))
        return True
    if _tb(ev) not in tables:
        rpt.skipped += 1
        return False
    k = _remap(ev.t, dict(ev.k), id_map)
    if ev.op == "I":
        return _insert(conn, ev, k, id_map, rpt, born, mom)
    if ev.op == "U":
        return _update(conn, ev, k, id_map, rpt, mom)
    if ev.op == "D":
        return _delete(conn, ev, k, id_map, rpt, mom)
    rpt.skipped += 1
    return False


def _insert(conn, ev: Event, k: dict, id_map: dict, rpt: Report, born: dict, mom: _moments.Holder) -> bool:
    cols = set(_columns(conn, _tb(ev)))
    vals = _drop_null_secrets(ev.t, {c: v for c, v in _remap(ev.t, {**(ev.c or {}), **k}, id_map).items() if c in cols})
    if ev.t in REMAPPED and vals.get("id") is not None:
        old = int(ev.k.get("id"))
        if conn.execute(f"SELECT 1 FROM main.{_q(ev.t)} WHERE id = ?", (vals["id"],)).fetchone():
            vals.pop("id")                                   # id занят строкой держателя — новый
            _ins(conn, ev.t, vals)
            id_map[ev.t][old] = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        else:
            _ins(conn, ev.t, vals)
        born[ev.t][old] = id_map[ev.t].get(old, old)
        return True
    if ev.t not in REMAPPED and k and _row(conn, _tb(ev), k) is not None:
        # строка с этим ключом у держателя уже есть (профиль один, подписка одна) — как правка
        return _update(conn, Event(i=ev.i, e=ev.e, t=ev.t, op="U", k=ev.k, c=ev.c, o={}, at=ev.at), k, id_map, rpt,
                       mom)
    if ev.t == _state.WIRE:
        # запись состояния — операцией шва (время записи ставит он); без ключа или значения — отказ, как у вставки
        if not isinstance(vals.get("key"), str):
            raise sqlite3.IntegrityError("событие состояния без ключа")
        _state.add(conn, vals["key"], vals.get("value"), schema="main")
        return True
    _ins(conn, _tb(ev), vals)
    return True


def _ins(conn, table: str, vals: dict) -> None:
    names = list(vals)
    conn.execute(f"INSERT INTO main.{_q(table)} ({', '.join(_q(c) for c in names)}) "
                 f"VALUES ({', '.join('?' for _ in names)})", [vals[c] for c in names])


def _update(conn, ev: Event, k: dict, id_map: dict, rpt: Report, mom: _moments.Holder) -> bool:
    row = _row(conn, _tb(ev), k)
    # секрет основы у бота на резерве пустой: не сравнивать; пустое — «не трогать» (apply)
    c = _drop_null_secrets(ev.t, _remap(ev.t, dict(ev.c or {}), id_map))
    o = _drop_null_secrets(ev.t, _remap(ev.t, dict(ev.o or {}), id_map))
    if row is None:
        rpt.disputed.append({"kind": "gone", "table": ev.t, "key": dict(ev.k), "op": "U",
                             "client_id": _client_of(conn, ev.t, k, c), "col": "", "tail": None, "kept": None,
                             "taken_by": None, "i": ev.i, "name": str(o.get("name") or c.get("name") or ""),
                             "won": HOLDER})
        return False
    have = set(row.keys())
    sets: dict = {}
    masks = MASK_COLUMNS.get(ev.t, ())
    for col, mine in c.items():
        if col in k or col not in have:
            continue
        if o and col in o and o[col] == mine:
            continue                                         # хвост эту колонку не менял
        cur = row[col]
        if cur == mine:
            continue
        if col in QUIET.get(ev.t, ()):
            if o and col in o and cur == o[col]:
                sets[col] = mine                              # служебное — применить, если держатель не трогал
            continue                                          # иначе — его значение, без спора
        base = o.get(col, cur) if o else None
        if col in masks and base is not None:
            res, clash = _mask(base, mine, cur)
            won = clash and mom.tail_later(ev.at, ev.t, k, (col,))
            if won:                                           # спорные биты — хвоста: все биты, которые он менял
                tail_bits = int(base or 0) ^ int(mine or 0)
                res = (int(cur or 0) & ~tail_bits) | (int(mine or 0) & tail_bits)
            if res != cur:
                sets[col] = res
            if clash:
                rpt.disputed.append(_dispute(conn, ev, k, c, col, res if won else mine, cur, won))
            continue
        if o and col in o and cur == base:
            sets[col] = mine
            continue
        won = mom.tail_later(ev.at, ev.t, k, (col,))
        if won:
            sets[col] = mine
        rpt.disputed.append(_dispute(conn, ev, k, c, col, mine, cur, won))
    if not sets:
        return False
    if ev.t == _state.WIRE:
        if "value" in sets:
            _state.change(conn, str(k["key"]), sets["value"], schema="main")
        return True
    where, args = _where(k)
    conn.execute(f"UPDATE main.{_q(_tb(ev))} SET {', '.join(f'{_q(x)} = ?' for x in sets)} WHERE {where}",
                 list(sets.values()) + args)
    return True


def _delete(conn, ev: Event, k: dict, id_map: dict, rpt: Report, mom: _moments.Holder) -> bool:
    row = _row(conn, _tb(ev), k)
    if row is None:
        return False
    secret = SECRET_COLUMNS.get(ev.t, ())
    # прежние значения — в номерах держателя: ссылка на строку, которую этот же хвост завёл
    # под новым id, иначе выглядела бы правкой держателя
    o = {x: v for x, v in _remap(ev.t, dict(ev.o or {}), id_map).items() if x not in secret}
    # служебную колонку держатель мог обновить сам (имя аккаунта у поставщика) — не повод не удалять
    changed = [col for col, v in o.items() if col in row.keys() and row[col] != v and col not in k
               and col not in QUIET.get(ev.t, ())]
    if changed:
        won = mom.tail_later(ev.at, ev.t, k, changed)     # момент держателя — самый поздний по его колонкам
        rpt.disputed.append({"kind": "delete", "table": ev.t, "key": dict(ev.k), "op": "D",
                             "client_id": _client_of(conn, ev.t, k, dict(row)), "col": changed[0],
                             "tail": None, "kept": row[changed[0]], "taken_by": None, "i": ev.i,
                             "name": row["name"] if "name" in row.keys() else "", "won": TAIL if won else HOLDER})
        if not won:
            return False
    where, args = _where(k)
    conn.execute(f"DELETE FROM main.{_q(_tb(ev))} WHERE {where}", args)
    return True


def _dispute(conn, ev: Event, k: dict, vals: dict, col: str, tail, kept, won: bool) -> dict:
    """Запись спорного по колонке: `kept` — значение держателя до переноса, `tail` — хвоста;
    имя строки — держателя до правки (спор по имени, выигранный хвостом, сменит его ниже)."""
    name = ""
    if ev.t in ("clients", "devices"):
        row = _row(conn, ev.t, k)
        name = row["name"] if row is not None and "name" in row.keys() else ""
    return {"kind": "column", "table": ev.t, "key": dict(ev.k), "op": ev.op, "client_id": _client_of(conn, ev.t, k, vals),
            "col": col, "tail": tail, "kept": kept, "taken_by": None, "i": ev.i, "name": name,
            "won": TAIL if won else HOLDER}
