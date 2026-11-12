"""
reserve.py — трёхстороннее слияние при возврате пользователей с резерва.

Три базы: `base` — снимок, с которого резерв начал (`reserve/out/base-<gen>.db`
у основы), `cur` — живая база основы (всё, что основа записала после снимка:
последние секунды перед смертью, трафик оставшихся сессий при переезде
кнопкой), `rep` — реплика гостя на момент передачи.
Итог строится **на базе основы**: всё про хост (слоты, пара, базы счётчиков
ядра) остаётся её, а в неё переносится всё, что гость изменил
относительно снимка — произошедшее на резерве позже по времени и потому
главнее. Правила по колонкам — `policy.py`.

Строки: есть в реплике, нет в снимке — создана на резерве: вставить (id занят
строкой, созданной основой после снимка, — новый id с переносом ссылок);
есть в снимке, нет в реплике — удалена на резерве: удалить с каскадом; есть в
обеих — поля по правилам. Конфликт уникальности (адрес, ключ устройства,
аккаунт Telegram, код той же цели) между строкой резерва и строкой, созданной
основой после снимка, — строка резерва остаётся (ею пользовались), строка
основы уступает: устройство и профиль — в отчёт `lost`; привязка аккаунта уходит
вместе с профилем основы, заведённым после снимка под этот аккаунт; код основы
гаснет молча. Счётчик на резерве меньше снимка (сброс месяца на резерве) —
значение реплики, а дельта основы за прошлый месяц — в `traffic_monthly`.

Участники, их роли, привязки Telegram и коды приглашений и передачи сливаются
теми же правилами строк; привязки `cli:root` и ключей API, ключи API и код
администратора — этого хоста: их нет ни в снимке, ни в реплике, слияние их не
читает и трогает только вместе с удалённым участником.

Вход — пути трёх файлов SQLite, выход — итог в `cur` (на месте; решения в это
время никто не пишет: служба остановлена или вызывающий придержал задания
решений) и отчёт. Вызывающий (возврат, этап 4) затем сверяет пиры
с конфигом, блокировки и делает `recheck`.

Соседей прежнего слоя (часы показа, общие имена строк пары, белый список
состояния пакета) модуль не импортирует — значения ставит прежний путь
(`awgbot/domain/backup/merge/reserve.py`) при импорте, как прежде их давал
импорт уровня модуля. Отказ слияния несёт причину договора (`why`, `data`).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED
from awgbot.agent.kernel import state as _state

from . import policy as P
from .data import _cols

# Соседи прежнего слоя: имена ставит прежний путь модуля при импорте.
timeutil: Any = None                # часы показа, awgbot/util/timeutil.py
ref_holds: Any = None               # awgbot/util/dbnames.py — ссылка с условием выполнена
refs_from: Any = None               # awgbot/util/dbnames.py — ссылки таблицы на родителей
rows_sql: Any = None                # awgbot/util/dbnames.py — условие общих для пары строк
GUEST_STATE: Any = None             # awgbot/util/rsvpkg/bot.py — ключи состояния, что едут гостю


@dataclass
class Report:
    inserted: dict[str, int] = field(default_factory=dict)      # таблица → вставлено строк
    deleted: dict[str, int] = field(default_factory=dict)
    updated: dict[str, int] = field(default_factory=dict)
    remapped: dict[str, int] = field(default_factory=dict)      # строк с новым id
    lost: list[dict] = field(default_factory=list)              # строки основы, не вставшие из-за конфликта
    month_archived: int = 0                                     # устройств с архивом прошлого месяца
    appended: dict[str, int] = field(default_factory=dict)


class MergeError(RuntimeError):
    """Слияние не прошло, транзакция откачена. `why` — причина договора
    (`model.PEER_FORMER | UNRULED | ORPHANS`; пусто — вне договора), `data` — её
    подробности; текст — прежний."""

    def __init__(self, text: str, why: str = "", data: dict | None = None) -> None:
        super().__init__(text)
        self.why = why
        self.data = dict(data or {})


def _row_key(row: sqlite3.Row, key: tuple[str, ...]) -> tuple:
    return tuple(row[k] for k in key)


def _rows(con: sqlite3.Connection, schema: str, table: str, cols: list[str], key: tuple[str, ...]) -> dict[tuple, sqlite3.Row]:
    """Общие строки таблицы в одной из трёх баз. Строки этого хоста (dbnames.ROWS) не
    читаются нигде: снимок без снимка — копия живой базы — их несёт, реплика нет."""
    shared = rows_sql(table)
    try:
        rows = con.execute(f"SELECT {','.join(cols)} FROM {schema}.{table}" + (f" WHERE {shared}" if shared else "")).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {_row_key(r, key): r for r in rows}


def _merge_value(rule: str, base, cur, rep):
    if rule == P.CHANGED:
        return rep if rep != base else cur
    if rule == P.MASK:
        b, c, r = int(base or 0), int(cur or 0), int(rep or 0)
        set_bits, cleared = r & ~b, b & ~r
        return (c | set_bits) & ~cleared
    if rule == P.MAX:
        return max(int(cur or 0), int(rep or 0)) or None if (cur is None and rep is None) else max(int(cur or 0), int(rep or 0))
    if rule == P.CUR or rule == P.KEY:
        return cur
    if rule == P.REP:
        return rep
    raise MergeError(f"неизвестное правило {rule!r}")


def _counter(base, cur, rep) -> tuple[int, int | None]:
    """(итог, дельта основы в архив прошлого месяца или None)."""
    b, c, r = int(base or 0), int(cur or 0), int(rep or 0)
    if r < b:                                  # сброс месяца на резерве
        return r, max(0, c - b)
    return c + (r - b), None


def merge(cur_db: str, base_db: str, rep_db: str, *, no_delete: bool = False,
          mark: tuple[str, str] | None = None) -> Report:
    """Слить реплику в живую базу основы на месте. Решения в это время никто не
    пишет: служба остановлена или вызывающий придержал задания решений.
    `no_delete` — база не настоящий снимок (его нет: основа восстановлена из
    копии), удалённое на резерве не выводится, строки только добавляются и
    обновляются. `mark` — (ключ, значение) состояния, которые ложатся той же
    транзакцией, что и слияние: отметка «эпизод слит» не может отстать от COMMIT
    (крах между ними сливал бы реплику дважды — счётчики и архивы удваивались)."""
    rpt = Report()
    con = sqlite3.connect(cur_db)
    con.row_factory = sqlite3.Row
    try:
        con.execute("ATTACH DATABASE ? AS base", (base_db,))
        con.execute("ATTACH DATABASE ? AS rep", (rep_db,))
        con.execute("PRAGMA foreign_keys = OFF")
        _check_schema(con)
        fk_before = _fk_violations(con)                    # что было до слияния — не на его счёт
        con.execute("BEGIN")
        try:
            id_map: dict[str, dict[int, int]] = {t: {} for t in P.OWN_ID}
            for table in P.order():
                _merge_table(con, table, rpt, id_map, no_delete)
            _merge_state(con, rpt)
            for table in P.TABLE_REP:
                _replace_table(con, table, rpt)
            for table in P.TABLE_APPEND:
                _append_table(con, table, rpt, id_map)
            if mark is not None:
                _state.put(con, str(mark[0]), str(mark[1]))
            # страховка: под foreign_keys = OFF сирота (строка без родителя) прошла бы молча — откат
            orphans = _fk_violations(con) - fk_before
            if orphans:
                lone = sorted({t for t, _ in orphans})
                raise MergeError("слияние оставило строки без родителя: " + ", ".join(lone), ORPHANS, {"tables": lone})
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    return rpt


def _fk_violations(con) -> set[tuple[str, int]]:
    """Нарушения связей в живой базе: (таблица, rowid)."""
    return {(str(r[0]), int(r[1] or 0)) for r in con.execute("PRAGMA main.foreign_key_check").fetchall()}


def _check_schema(con) -> None:
    """У таблиц данных пользователей в живой базе нет колонок без правила;
    снимок и реплика — той же раскладки состояния, что живая база."""
    if not (_state.laid_out(con, schema="base") and _state.laid_out(con, schema="rep")):
        raise MergeError(_state.PEER_FORMER, PEER_FORMER)
    for table, rules in P.TABLES.items():
        have = set(_cols(con, table))
        missing = have - set(P.columns(table))
        if missing:
            raise MergeError(f"в {table} колонки без правила слияния: {sorted(missing)}", UNRULED, {"table": table})


def _common_cols(con, table: str, schema_a: str, schema_b: str) -> list[str]:
    a, b = set(_cols(con, table, schema_a)), set(_cols(con, table, schema_b))
    return [c for c in _cols(con, table, "main") if c in a and c in b]


def _merge_table(con, table: str, rpt: Report, id_map: dict, no_delete: bool = False) -> None:
    rules = P.columns(table)
    key = P.key_of(table)
    cols = [c for c in _common_cols(con, table, "base", "rep") if c in rules]
    if not cols:
        return
    base_rows = _rows(con, "base", table, cols, key)
    rep_rows = _rows(con, "rep", table, cols, key)
    cur_rows = _rows(con, "main", table, cols, key)
    parent = P.TABLES[table].get("_parent")
    place = P.TABLES[table].get("_place")
    # сначала удалённое на резерве: освобождённые им уникальные значения
    # (адрес, аккаунт) могли занять новые строки резерва — они вставляются ниже
    for k, brow in base_rows.items():
        if no_delete:
            break                                         # база — не снимок: «удалено на резерве» не выводится
        if k in rep_rows:
            continue
        if k in cur_rows:
            _delete_row(con, table, key, k, rpt)
            cur_rows.pop(k, None)
        elif place and not any(all(r[c] == brow[c] for c in place) for r in rep_rows.values()):
            # резерв место освободил (код принят или отозван), а основа после снимка положила
            # туда свою строку (перевыпустила код): решение резерва позже — место пусто и здесь
            for ck in [ck for ck, crow in cur_rows.items()
                       if ck not in base_rows and all(crow[c] == brow[c] for c in place)]:
                _delete_row(con, table, key, ck, rpt)
                cur_rows.pop(ck, None)
    for k, rrow in rep_rows.items():
        rk = _remap_key(table, k, rrow, id_map)
        if k in base_rows:
            brow = base_rows[k]
            crow = cur_rows.get(rk)
            if crow is None:
                continue                                  # основа удалила строку после снимка — её решение
            _update_row(con, table, rules, cols, key, rk, brow, crow, rrow, rpt, id_map)
        elif rk in cur_rows and table not in P.OWN_ID:
            # ленивая строка 1:1 (отсрочка, пауза), заведённая с обеих сторон после
            # снимка: снимка нет — значение резерва главнее, счётчики складываются
            # (у таблиц со своим id совпадение ключа — две разные строки, см. _insert_row)
            _update_row(con, table, rules, cols, key, rk, None, cur_rows[rk], rrow, rpt, id_map)
        else:
            _insert_row(con, table, rules, cols, key, rk, rrow, rpt, id_map, parent)


def _remap_key(table: str, k: tuple, rrow, id_map: dict) -> tuple:
    """Ключ строки реплики в координатах основы: id, на который ключ ссылается, мог переехать."""
    return tuple(_ref_value(table, name, k[i], id_map, rrow) for i, name in enumerate(P.key_of(table)))


def _ref_value(table: str, col: str, value, id_map: dict, row):
    """Значение ссылочной колонки реплики — через карту id. Ссылка с условием (цель
    кода — профиль или устройство) судится по той же строке реплики."""
    if value is None:
        return value
    for parent, c, cond in refs_from(table):
        if c == col and (cond is None or row[cond[0]] == cond[1]) and int(value) in id_map.get(parent, {}):
            return id_map[parent][int(value)]
    return value


def _update_row(con, table, rules, cols, key, rk, brow, crow, rrow, rpt, id_map) -> None:
    sets, vals, archive = [], [], {}
    for c in cols:
        rule = rules[c]
        if rule == P.KEY:
            continue
        b = brow[c] if brow is not None else None
        if rule == P.COUNTER:
            v, delta = _counter(b, crow[c], rrow[c])
            if delta is not None:
                archive[c] = delta
        else:
            r = _ref_value(table, c, rrow[c], id_map, rrow)
            v = _merge_value(rule, b, crow[c], r)
        if v != crow[c]:
            sets.append(f"{c} = ?")
            vals.append(v)
    if archive and table == "device_traffic":
        _archive_prev_month(con, int(rk[0]), archive, rpt)
    if sets:
        where = " AND ".join(f"{k} = ?" for k in key)
        con.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {where}", vals + list(rk))
        rpt.updated[table] = rpt.updated.get(table, 0) + 1


def _insert_row(con, table, rules, cols, key, rk, rrow, rpt, id_map, parent) -> None:
    values = {c: _ref_value(table, c, rrow[c], id_map, rrow) for c in cols}
    for i, name in enumerate(key):
        values[name] = rk[i]
    if not _parents_present(con, table, parent, values):
        # родителя в основе нет (профиль удалён здесь после снимка — её решение): дочерняя строка
        # не вставляется — под foreign_keys = OFF она встала бы сиротой; устройство — в отчёт
        if table == "devices":
            owner = con.execute("SELECT name FROM rep.clients WHERE id = ?", (rrow["client_id"],)).fetchone()
            rpt.lost.append({"table": table, "kind": "orphan", "id": int(rrow["id"]), "name": rrow["name"],
                             "owner": str(owner["name"]) if owner is not None else ""})
        return
    own = table in P.OWN_ID
    _resolve_unique(con, table, values, rpt)
    if own:
        old_id = int(values["id"])
        taken = con.execute(f"SELECT 1 FROM {table} WHERE id = ?", (old_id,)).fetchone()
        if taken is not None:
            values.pop("id")                              # id занят строкой основы после снимка — новый
    names = list(values)
    con.execute(f"INSERT OR IGNORE INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                [values[n] for n in names])
    if own:
        new_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0]) if "id" not in values else int(values["id"])
        if "id" not in values:
            id_map[table][int(rrow["id"])] = new_id
            rpt.remapped[table] = rpt.remapped.get(table, 0) + 1
    rpt.inserted[table] = rpt.inserted.get(table, 0) + 1


def _parents_present(con, table: str, parent: tuple[str, str] | None, values: dict) -> bool:
    """Строки, на которые новая строка обязана ссылаться, есть в основе: родитель
    таблицы и цель по ссылке с условием (у кода — его профиль или устройство)."""
    needs = ([parent] if parent is not None else []) + \
        [(p, col) for p, col, cond in refs_from(table) if cond is not None and ref_holds(cond, values)]
    return all(_parent_present(con, n, values.get(n[1])) for n in needs)


def _parent_present(con, parent: tuple[str, str], pid) -> bool:
    if pid is None:
        return False
    return con.execute(f"SELECT 1 FROM main.{parent[0]} WHERE id = ?", (int(pid),)).fetchone() is not None


def _resolve_unique(con, table: str, values: dict, rpt: Report) -> None:
    """Строка основы, созданная после снимка и занявшая уникальное значение
    строки резерва (колонку или несколько вместе), уступает."""
    key = P.key_of(table)
    for cols in P.UNIQUE.get(table, ()):
        if any(values.get(c) is None for c in cols):
            continue
        row = con.execute(f"SELECT * FROM {table} WHERE " + " AND ".join(f"{c} = ?" for c in cols),
                          [values[c] for c in cols]).fetchone()
        if row is None:
            continue
        k = tuple(row[c] for c in key)
        if _in_base(con, table, key, k):
            continue                                      # строка была в снимке — реплика про неё знает (обновление)
        _give_way(con, table, key, k, row, cols[-1], rpt)


def _in_base(con, table: str, key: tuple[str, ...], k: tuple) -> bool:
    where = " AND ".join(f"{c} = ?" for c in key)
    return con.execute(f"SELECT 1 FROM base.{table} WHERE {where}", list(k)).fetchone() is not None


def _give_way(con, table: str, key: tuple[str, ...], k: tuple, row, col: str, rpt: Report) -> None:
    """Строка основы уступает строке резерва. Устройство и профиль — в отчёт и прочь с
    каскадом. Привязка аккаунта: прочь, а с ней — профиль основы, заведённый после
    снимка под этот аккаунт (в отчёт, как прежде профиль с занятым аккаунтом), и его
    участник, если он остался ни с чем. Код: прочь молча — действует код резерва."""
    if "name" in row.keys():
        lost = {"table": table, "id": int(row["id"]), "name": row["name"], "column": col, "value": row[col]}
        if table == "devices":
            # чьё устройство уступило — строкой отчёта, пока профиль основы на месте
            owner = con.execute("SELECT name FROM main.clients WHERE id = ?", (row["client_id"],)).fetchone()
            lost["owner"] = str(owner["name"]) if owner is not None else ""
        rpt.lost.append(lost)
        _delete_row(con, table, key, k, rpt, count=False)
        return
    _delete_row(con, table, key, k, rpt, count=False)
    if table != "identities":
        return
    pid = row["participant_id"]
    for c in con.execute("SELECT id, name FROM clients WHERE participant_id = ?", (pid,)).fetchall():
        if not _in_base(con, "clients", ("id",), (c["id"],)):
            rpt.lost.append({"table": "clients", "id": int(c["id"]), "name": c["name"], "column": col,
                             "value": row[col]})
            _delete_row(con, "clients", ("id",), (int(c["id"]),), rpt, count=False)
    idle = not _in_base(con, "participants", ("id",), (pid,)) and all(
        con.execute(f"SELECT 1 FROM {t} WHERE participant_id = ?", (pid,)).fetchone() is None
        for t in ("clients", "participant_roles"))
    if idle:
        _delete_row(con, "participants", ("id",), (pid,), rpt, count=False)


def _delete_row(con, table: str, key: tuple[str, ...], k: tuple, rpt: Report, count: bool = True) -> None:
    where = " AND ".join(f"{c} = ?" for c in key)
    cascade = P.TABLES.get(table, {}).get("_cascade")
    if cascade == "device":
        for t, c, cond in P.REFS["devices"]:
            if t == "devices":
                con.execute("UPDATE devices SET twin_of = NULL WHERE twin_of = ?", (k[0],))
            else:
                _delete_refs(con, t, c, cond, k[0])
    elif cascade == "client":
        for d in con.execute("SELECT id FROM devices WHERE client_id = ?", (k[0],)).fetchall():
            _delete_row(con, "devices", ("id",), (int(d[0]),), rpt, count=False)
        for t, c, cond in P.REFS["clients"]:
            if t != "devices":
                _delete_refs(con, t, c, cond, k[0])
        con.execute("UPDATE devices SET holder_client_id = NULL WHERE holder_client_id = ?", (k[0],))
    elif cascade == "participant":
        # то же, что сделали бы внешние ключи (здесь они выключены): профиль остаётся без
        # участника, привязки (и местные), роли и ключи API участника уходят с ним
        con.execute("UPDATE clients SET participant_id = NULL WHERE participant_id = ?", (k[0],))
        for t in ("identities", "participant_roles", "api_keys"):
            con.execute(f"DELETE FROM {t} WHERE participant_id = ?", (k[0],))
    con.execute(f"DELETE FROM {table} WHERE {where}", list(k))
    if count:
        rpt.deleted[table] = rpt.deleted.get(table, 0) + 1


def _delete_refs(con, table: str, col: str, cond, value) -> None:
    """Строки, ссылающиеся на удаляемую; у ссылки с условием — только те, где оно выполнено."""
    extra, args = (f" AND {cond[0]} = ?", [cond[1]]) if cond is not None else ("", [])
    con.execute(f"DELETE FROM {table} WHERE {col} = ?{extra}", [value] + args)


def _archive_prev_month(con, device_id: int, deltas: dict, rpt: Report) -> None:
    """Сброс месяца случился на резерве: дельты основы за прошлый месяц — в архив."""
    if not any(deltas.values()):
        return
    prev = timeutil.shift(timeutil.now().replace(day=1), -1)
    month = prev.strftime("%Y-%m")
    client = con.execute("SELECT client_id FROM devices WHERE id = ?", (device_id,)).fetchone()
    vals = {P.MONTH_ARCHIVE[c]: int(v) for c, v in deltas.items() if c in P.MONTH_ARCHIVE}
    row = con.execute("SELECT id, rx, tx, rf_rx, rf_tx FROM traffic_monthly WHERE device_id = ? AND month = ?",
                      (device_id, month)).fetchone()
    if row is not None:
        con.execute("UPDATE traffic_monthly SET rx = rx + ?, tx = tx + ?, rf_rx = rf_rx + ?, rf_tx = rf_tx + ? WHERE id = ?",
                    (vals.get("rx", 0), vals.get("tx", 0), vals.get("rf_rx", 0), vals.get("rf_tx", 0), row["id"]))
    else:
        con.execute("INSERT INTO traffic_monthly (device_id, client_id, month, rx, tx, rf_rx, rf_tx, archived_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (device_id, client[0] if client else None, month, vals.get("rx", 0), vals.get("tx", 0),
                     vals.get("rf_rx", 0), vals.get("rf_tx", 0), timeutil.now_iso()))
    rpt.month_archived += 1


def _merge_state(con, rpt: Report) -> None:
    """Состояние: только ключи белого списка пакета — значение реплики, если
    оно отличается от снимка."""
    for key in GUEST_STATE:
        bv, rv = _state.get(con, key, schema="base"), _state.get(con, key, schema="rep")
        if rv == bv:
            continue
        if rv is None:
            _state.delete(con, key)
        else:
            _state.put(con, key, rv)
        rpt.updated[_state.WIRE] = rpt.updated.get(_state.WIRE, 0) + 1   # строка отчёта — прежним именем


def _replace_table(con, table: str, rpt: Report) -> None:
    cols = _common_cols(con, table, "rep", "main")
    if not cols:
        return
    con.execute(f"DELETE FROM {table}")
    con.execute(f"INSERT INTO {table} ({','.join(cols)}) SELECT {','.join(cols)} FROM rep.{table}")
    rpt.updated[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _append_table(con, table: str, rpt: Report, id_map: dict) -> None:
    """История: строки реплики дописываются (в снимке истории не было — всё
    новое); ссылки на переехавшие id переводятся."""
    cols = [c for c in _common_cols(con, table, "rep", "main") if c != "id"]
    if not cols:
        return
    rows = con.execute(f"SELECT {','.join(cols)} FROM rep.{table}").fetchall()
    # архив месяца обе стороны могли закрыть сами (граница месяца в away): строка за тот же
    # месяц прибавляется к существующей, а не дописывается второй
    monthly_key = {"traffic_monthly": ("device_id", "month"), "server_traffic_monthly": ("month",)}.get(table)
    counters = ("rx", "tx", "rf_rx", "rf_tx")
    n = 0
    for r in rows:
        vals = []
        for c in cols:
            v = r[c]
            if c in ("client_id",) and v is not None and int(v) in id_map.get("clients", {}):
                v = id_map["clients"][int(v)]
            if c in ("device_id",) and v is not None and int(v) in id_map.get("devices", {}):
                v = id_map["devices"][int(v)]
            vals.append(v)
        if monthly_key and all(k in cols for k in monthly_key):
            row = dict(zip(cols, vals))
            where = " AND ".join(f"{k} = ?" for k in monthly_key)
            hit = con.execute(f"SELECT id FROM {table} WHERE {where}", [row[k] for k in monthly_key]).fetchone()
            if hit is not None:
                add = [c for c in counters if c in cols]
                if add:
                    con.execute(f"UPDATE {table} SET " + ", ".join(f"{c} = {c} + ?" for c in add) + " WHERE id = ?",
                                [int(row.get(c) or 0) for c in add] + [hit[0]])
                n += 1
                continue
        con.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        n += 1
    if n:
        rpt.appended[table] = n
