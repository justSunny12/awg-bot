"""Сторож шва состояния (`awgbot/agent/kernel/state.py`).

Что проверяется:
- имя таблицы состояния строкой кода стоит только в закрытом перечне файлов:
  имя состояния на проводе журнала — в шве; таблиц владельцев — в шве и в тех,
  кто называет их по праву; перечень закрыт в обе стороны — новый файл с именем
  таблицы и файл перечня, переставший его называть, одинаково провал; константу
  имени таблицы ядра из шва никто наружу не берёт;
- ключ лежит в таблице своего владельца по реестру; ключ без формы и снятый — в
  таблице ядра; время записи ставит шов;
- функции шва по соединению: один ключ, перечень, начало ключа (по всем таблицам,
  где такие ключи могут лежать), присоединённая база.

Цена ошибки: SQL по таблице состояния мимо шва переживёт смену хранилища и
начнёт читать пустую (или отсутствующую) таблицу — молча там, где ошибку
глотает `except`.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import schema, state
from awgbot.proto import owners
from tests5.kit.arch import ROOT, data_lines

SEAM = "awgbot/agent/kernel/state.py"
FORMER = state.WIRE                     # имя состояния на проводе журнала: в базе такой таблицы нет
# файл → почему имя таблицы состояния стоит в нём строкой
NAMED_IN: dict[str, str] = {
    SEAM: "шов: имя состояния на проводе журнала и таблица ключей без своей",
    **{f: "перечень state_seam.txt" for f in data_lines(Path(__file__).resolve().parent / "state_seam.txt")},
}
_OWNER_TABLE = re.compile(r"\b(" + "|".join(sorted(state.table_names())) + r")\b")


def _code_strings(src: str) -> list[tuple[int, str]]:
    """Строки кода (без строк документации): (номер строки, значение)."""
    tree = ast.parse(src)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def names_the_table(src: str) -> list[int]:
    return [line for line, value in _code_strings(src) if FORMER in value or _OWNER_TABLE.search(value)]


def takes_the_table_name(src: str) -> list[int]:
    """Строки, где из шва берут константу имени таблицы (`state.FALLBACK`, `from … import FALLBACK`)."""
    tree = ast.parse(src)
    aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
               and n.module == "awgbot.agent.kernel" for a in n.names if a.name == "state"}
    out = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
           and n.module == "awgbot.agent.kernel.state" and any(a.name == "FALLBACK" for a in n.names)]
    out += [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "FALLBACK"
            and (ast.unparse(n.value) in aliases or ast.unparse(n.value).endswith("kernel.state"))]
    return sorted(out)


def _product() -> dict[str, str]:
    files = list((ROOT / "awgbot").rglob("*.py")) + list((ROOT / "tools").rglob("*.py"))
    return {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(files) if "__pycache__" not in p.parts}


def test_the_table_name_stands_only_in_the_named_files():
    product = _product()
    assert len(product) >= 500, f"обход видит {len(product)} файлов — сторож смотрит не туда"
    found = {f: lines for f, src in product.items() if (lines := names_the_table(src))}
    new = [f"{f}:{lines[0]}" for f, lines in found.items() if f not in NAMED_IN]
    assert not new, ("имя таблицы состояния вне перечня — SQL по состоянию идёт через awgbot/agent/kernel/state.py:\n"
                     + "\n".join(new))
    stale = sorted(set(NAMED_IN) - set(found))
    assert not stale, f"файл больше не называет таблицу состояния — сними строку перечня: {stale}"
    assert all(len(why) >= 10 for why in NAMED_IN.values())


def test_nobody_takes_the_table_name_out_of_the_seam():
    """Константа имени таблицы наружу — тот же SQL мимо шва, только без литерала."""
    taken = [f"{f}:{lines[0]}" for f, src in _product().items() if f != SEAM and (lines := takes_the_table_name(src))]
    assert not taken, "имя таблицы состояния берут из шва:\n" + "\n".join(taken)


@pytest.mark.parametrize("code, named, taken", [
    ('con.execute("SELECT value FROM server_state WHERE key = ?")\n', True, False),
    ('sql = f"DELETE FROM {schema}.server_state"\n', True, False),
    ('"""В server_state лежит отметка."""\nx = 1  # server_state\n', False, False),
    ('def f():\n    """server_state."""\n    return "state"\n', False, False),
    ('con.execute("SELECT value FROM st_resolver WHERE key = ?")\n', True, False),
    ('sql = f"DELETE FROM {schema}.st_mail"\n', True, False),
    ('x = "st_reserved"; y = "first_kernel"  # st_kernel\n', False, False),
    ('from awgbot.agent.kernel import state as _s\ncon.execute(f"SELECT 1 FROM {_s.FALLBACK}")\n', False, True),
    ('from awgbot.agent.kernel.state import FALLBACK\n', False, True),
    ('import awgbot.agent.kernel.state\nawgbot.agent.kernel.state.FALLBACK\n', False, True),
    ('from awgbot.agent.kernel import state as _s\n_s.get(con, "db_line")\nev.t == _s.WIRE\n', False, False),
])
def test_the_scan_sees_the_name_in_code_and_not_in_prose(code, named, taken):
    assert (bool(names_the_table(code)), bool(takes_the_table_name(code))) == (named, taken), code


def test_the_wire_name_of_state_is_not_a_table():
    """Имя на проводе — формат пары: его читает вторая сторона, со сменой хранилища оно не меняется."""
    assert state.WIRE == "server_state" and state.WIRE not in state.table_names()
    key = owners.load().state_forms(replica="in", retired=False)[0]
    table = owners.load().find_state(key).table
    assert state.event_table(state.WIRE, {"key": key}) == table
    assert state.event_table("devices", {"id": 1}) == "devices"


# ── функции шва по соединению ────────────────────────────────────────────────

@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    schema.ensure(c, schema.collect(()))
    yield c
    c.close()


def _raw(c, key: str, value: str) -> None:
    """Строка мимо шва — в таблицу, куда шов кладёт такой ключ."""
    table = state.event_table(state.WIRE, {"key": key})
    c.execute(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, '')", (key, value))


def _where(c, key: str) -> list[str]:
    return [st.name for st in state.tables()
            if c.execute(f"SELECT 1 FROM {st.name} WHERE key = ?", (key,)).fetchone()]


def _unique_forms() -> list[owners.StateKey]:
    """Живые формы, чей образец записан у одной таблицы: функции по соединению разбирают только такие."""
    reg = owners.load()
    out = []
    for rec in reg.state:
        if rec.retired:
            continue
        try:
            reg.find_state(rec.sample())
        except owners.OwnersError:
            continue
        out.append(rec)
    return out


def test_every_form_of_the_registry_is_kept_in_the_table_of_its_owner(con):
    forms = _unique_forms()
    assert len(forms) >= 50, "форм реестра меньше 50 — сторож смотрит не туда"
    for rec in forms:
        key = rec.sample()
        state.put(con, key, "v")
        assert _where(con, key) == [rec.table], f"{key}: лежит в {_where(con, key)}, владелец — {rec.table}"
        assert state.get(con, key) == "v" and state.has(con, key)
    assert sorted(state.all_keys(con)) == sorted(k.sample() for k in forms)
    assert {st.name for st in state.tables()} == {r.name for r in owners.load().of_kind("state")}


def test_keys_without_a_table_of_their_own_are_kept_in_the_kernel_table(con):
    retired = owners.load().state_forms(retired=True)
    keys = ["zz_nobody"] + ([retired[0].replace("N", "4").replace("*", "x")] if retired else [])
    for key in keys:
        state.put(con, key, "1")
        assert _where(con, key) == [state.FALLBACK], key
    assert state.FALLBACK in state.table_names()


def test_the_seam_stamps_the_time_of_every_write(con, monkeypatch):
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+03:00", state._now()), "момент — не в поясе хранения"
    stamps = iter(f"2026-11-11T10:00:0{n}+03:00" for n in range(9))
    monkeypatch.setattr(state, "_now", lambda: next(stamps))

    def at(key):
        return con.execute(f"SELECT updated_at FROM {_where(con, key)[0]} WHERE key = ?", (key,)).fetchone()[0]
    state.put(con, "db_line", "a")
    assert at("db_line") == "2026-11-11T10:00:00+03:00"
    state.put(con, "db_line", "b")
    assert at("db_line") == "2026-11-11T10:00:01+03:00"
    state.change(con, "db_line", "c")
    assert at("db_line") == "2026-11-11T10:00:02+03:00"
    state.add(con, "zz_one", "1")
    assert at("zz_one") == "2026-11-11T10:00:03+03:00"
    state.change_many(con, [("db_line", "d"), ("zz_one", "2")])
    assert at("db_line") == at("zz_one") == "2026-11-11T10:00:04+03:00"
    assert state.put(con, "db_line", "d", skip_same=True) is False            # то же значение — и время прежнее
    assert at("db_line") == "2026-11-11T10:00:04+03:00"
    assert sorted(state.select(con)) == [("db_line", "d"), ("zz_one", "2")]   # наружу — ключ и значение


def test_one_key_is_read_written_changed_and_deleted(con):
    assert state.get(con, "db_line") is None and not state.has(con, "db_line")
    assert state.put(con, "db_line", "a") is True
    assert state.get(con, "db_line") == "a" and state.has(con, "db_line")
    assert state.put(con, "db_line", "b") is True and state.get(con, "db_line") == "b"
    assert state.change(con, "db_line", "c") is True and state.get(con, "db_line") == "c"
    assert state.change(con, "zz_none", "x") is False and state.get(con, "zz_none") is None
    state.delete(con, "db_line")
    assert state.get(con, "db_line") is None
    state.put(con, "db_line", "")
    assert state.get(con, "db_line") == ""                      # пустая строка — значение, а не «ключа нет»


def test_the_same_value_is_not_written_when_the_caller_asks(con):
    state.put(con, "db_line", "a")
    con.commit()
    before = con.total_changes
    assert state.put(con, "db_line", "a", skip_same=True) is False
    assert con.total_changes == before
    assert state.put(con, "db_line", "b", skip_same=True) is True
    assert state.put(con, "zz_none", "", skip_same=True) is True     # ключа не было — пишется и пустое


def test_a_new_key_does_not_overwrite_a_taken_one(con):
    state.add(con, "zz_one", "1")
    with pytest.raises(sqlite3.IntegrityError):
        state.add(con, "zz_one", "2")
    assert state.get(con, "zz_one") == "1"


def test_many_keys_by_list_and_by_prefix(con):
    for key, value in (("zz_join_1", "a"), ("zz_join_22", "b"), ("zzXjoin_3", "c"), ("db_line", "d")):
        _raw(con, key, value)
    assert sorted(state.select(con, keys=["db_line", "zz_join_1", "zz_none"])) == [("db_line", "d"), ("zz_join_1", "a")]
    # начало — дословно: «_» не подстановка (LIKE взял бы и zzXjoin_3)
    assert sorted(state.select(con, prefix="zz_join_")) == [("zz_join_1", "a"), ("zz_join_22", "b")]
    assert len(state.select(con)) == 4 and sorted(state.all_keys(con))[0] == "db_line"
    state.change_many(con, [("zz_join_1", "A"), ("zz_join_9", "нет такого")])
    assert state.get(con, "zz_join_1") == "A" and state.get(con, "zz_join_9") is None
    state.delete_many(con, ["zz_join_1", "zz_join_9"])
    assert sorted(state.all_keys(con)) == ["db_line", "zzXjoin_3", "zz_join_22"]
    state.delete_prefix(con, "zz_join_")
    state.keep_only(con, ["db_line", "zz_none"])
    assert state.all_keys(con) == ["db_line"]


def test_an_attached_base_is_named_by_its_schema(con, tmp_path):
    con.execute("ATTACH DATABASE ? AS rep", (str(tmp_path / "rep.db"),))
    for table in schema.collect(()):
        if table.name in state.table_names():
            for statement in table.statements:
                con.execute(statement.strip().replace("CREATE TABLE ", "CREATE TABLE rep.", 1))
    state.put(con, "db_line", "main")
    state.put(con, "db_line", "rep", schema="rep")
    assert (state.get(con, "db_line"), state.get(con, "db_line", schema="main"),
            state.get(con, "db_line", schema="rep")) == ("main", "main", "rep")
    state.delete(con, "db_line", schema="rep")
    assert state.select(con, schema="rep") == [] and state.get(con, "db_line") == "main"
    state.probe(con, schema="rep")


def test_a_key_value_as_a_subquery(con):
    state.put(con, "db_line", "2026-10")
    assert con.execute(f"SELECT COALESCE({state.value_sql('db_line')}, 'нет')").fetchone()[0] == "2026-10"
    assert con.execute(f"SELECT COALESCE({state.value_sql('zz_none')}, 'нет')").fetchone()[0] == "нет"


def test_a_base_without_state_tables_is_told_apart():
    bare = sqlite3.connect(":memory:")
    bare.execute("CREATE TABLE clients (id INTEGER)")
    assert not state.present(["clients"]) and state.present(["clients", *state.table_names()])
    with pytest.raises(sqlite3.OperationalError):
        state.probe(bare)
    with pytest.raises(sqlite3.OperationalError):
        state.get(bare, "db_line")
