"""Сторож шва состояния (`awgbot/agent/kernel/state.py`).

Что проверяется:
- имя таблицы состояния строкой кода стоит только в закрытом перечне файлов:
  прежней общей таблицы — в шве (оно же имя на проводе журнала) и в шаге схемы,
  который её раскладывает; таблиц владельцев — в шве и в реестре; перечень
  закрыт в обе стороны — новый файл с именем таблицы и файл перечня,
  переставший его называть, одинаково провал; константу имени таблицы из шва
  никто наружу не берёт;
- текст триггеров журнала, построенный по описанию таблиц состояния, равен
  эталону (`tests/fixtures/jrn_triggers_*.sql`): тройка запрета и тройка захвата
  на каждой таблице, где лежат ключи-решения;
- ключ лежит в таблице своего владельца по реестру; ключ без формы, снятый и
  допущенный прогону — в таблице ядра; время записи ставит шов;
- операции шва: один ключ, перечень, начало ключа (по всем таблицам, где такие
  ключи могут лежать), присоединённая база;
- владелец ключа: строгий режим отказывает на ключе без записи реестра, вне
  его — одно предупреждение на ключ; строгий режим и допуск ключей тестов
  задаёт только `tests/conftest.py`, и допуск не накрывает ключи продукта.

Цена ошибки: SQL по таблице состояния мимо шва переживёт смену хранилища и
начнёт читать пустую (или отсутствующую) таблицу — молча там, где ошибку
глотает `except`; сменившийся текст триггера — запрет записи решений у
следующего в паре пропадает или встаёт не на те ключи.
"""
from __future__ import annotations

import ast
import logging
import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import state, tables
from awgbot.proto import owners
from awgbot.util.rsvjrn import admit, classes, triggers
from awgbot.util.rsvjrn.apply import Event
from tests import conftest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
SEAM = "awgbot/agent/kernel/state.py"

FORMER = "server_state"                 # общая таблица состояния прежней раскладки; оно же имя на проводе
# файл → почему имя таблицы состояния стоит в нём строкой
NAMED_IN: dict[str, str] = {
    SEAM: "шов: имя состояния на проводе журнала и таблица ключей без своей",
    "awgbot/agent/kernel/steps/s001/state.py": "шаг схемы: раскладывает прежнюю общую таблицу и удаляет её",
    "awgbot/proto/owners.py": "реестр: пример имени таблицы в тексте отказа загрузчика",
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


def test_the_table_name_stands_only_in_the_seam_and_the_schema():
    found = {f: lines for f, src in _product().items() if (lines := names_the_table(src))}
    new = [f"{f}:{lines[0]}" for f, lines in found.items() if f not in NAMED_IN]
    assert not new, ("имя таблицы состояния вне шва — SQL по состоянию идёт через awgbot/agent/kernel/state.py:\n"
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
    ('con.execute("SELECT value FROM st_reserve WHERE key = ?")\n', True, False),
    ('sql = f"DELETE FROM {schema}.st_ui"\n', True, False),
    ('x = "st_reserved"; y = "first_kernel"  # st_kernel\n', False, False),
    ('from awgbot.agent.kernel import state as _s\ncon.execute(f"SELECT 1 FROM {_s.FALLBACK}")\n', False, True),
    ('from awgbot.agent.kernel.state import FALLBACK\n', False, True),
    ('import awgbot.agent.kernel.state\nawgbot.agent.kernel.state.FALLBACK\n', False, True),
    ('from awgbot.agent.kernel import state as _s\n_s.get(con, "db_line")\nev.t == _s.WIRE\n', False, False),
])
def test_the_scan_sees_the_name_in_code_and_not_in_prose(code, named, taken):
    assert (bool(names_the_table(code)), bool(takes_the_table_name(code))) == (named, taken), code


# ── триггеры журнала: текст равен эталону ───────────────────────────────────

def _schema(tmp_path) -> dict:
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "seam.db"))
    try:
        db.init_schema()
        return triggers.schema_of(db._connection())
    finally:
        db.close()


@pytest.mark.parametrize("name, guest", [("main", False), ("guest", True)])
def test_the_journal_triggers_are_the_same_text_as_the_reference(tmp_path, name, guest):
    was = (FIXTURES / f"jrn_triggers_{name}.sql").read_text(encoding="utf-8")
    got = "\n".join(triggers.statements(_schema(tmp_path), guest)) + "\n"
    assert got == was, "текст триггеров журнала изменился — запрет и захват решений стоят иначе"


def test_state_triggers_stand_on_every_state_table_with_decisions(tmp_path):
    """По описанию таблиц: тройка запрета и тройка захвата на таблицу, событие — именем провода."""
    text = triggers.statements(_schema(tmp_path), guest=False)
    with_decisions = [st for st in state.tables() if st.keys_of(classes.STATE_DECISION)]
    assert len(with_decisions) >= 2, "решения лежат меньше чем в двух таблицах состояния — сторож пуст"
    covered: list[str] = []
    for st in state.tables():
        mine = [s for s in text if f" ON main.{st.name} " in s]
        keys = st.keys_of(classes.STATE_DECISION)
        if not keys:
            assert mine == [], f"{st.name}: решений в таблице нет, а триггеры стоят"
            continue
        assert len(mine) == 6, mine
        assert sorted(s.split()[6] for s in mine) == sorted(
            f"jrn_{kind}_{st.tag}_{op}" for kind in ("deny", "cap") for op in "iud")
        assert all(f"'{state.WIRE}'" in s for s in mine if "jrn_cap_" in s)
        # в условии триггера — ровно решения этой таблицы: чужой ключ в неё не ляжет, свой не пропущен
        for s in mine:
            assert set(re.findall(r"'([a-z_]+)'", s.split(" BEGIN ")[0])) == set(keys), s
        covered += keys
    assert sorted(covered) == sorted(classes.STATE_DECISION), "ключ-решение остался без триггеров"


def test_the_wire_name_of_state_events_is_the_former_one():
    """Имя на проводе — формат пары: его читает вторая сторона, со сменой хранилища оно не меняется."""
    assert state.WIRE == "server_state"
    key = classes.STATE_DECISION[0]
    ev = Event(i=1, e=1, t=state.WIRE, op="U", k={"key": key}, c={"value": "1", "x": "2"}, o={"value": "0"})
    got, why = admit.admit(ev, False, admit.Schema(sqlite3.connect(":memory:")))
    assert why == "" and got is not None and got.c == {"value": "1"}
    assert admit.admit(Event(i=1, e=1, t=state.WIRE, op="U", k={"key": "db_line"}, c={"value": "1"}), False,
                       admit.Schema(sqlite3.connect(":memory:")))[0] is None
    table = owners.load().find_state(key).table
    assert state.event_table(state.WIRE, {"key": key}) == table
    assert state.event_table("devices", {"id": 1}) == "devices"
    # таблица состояния базы на провод не выходит: событие с её именем — чужое
    con = sqlite3.connect(":memory:")
    tables.ensure_state(con)
    got, why = admit.admit(Event(i=1, e=1, t=table, op="U", k={"key": key}, c={"value": "1"}), False, admit.Schema(con))
    assert got is None and why == "таблица не из журнала"


# ── операции шва ────────────────────────────────────────────────────────────

@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    tables.ensure_state(c)
    yield c
    c.close()


def _raw(c, key: str, value: str) -> None:
    """Строка мимо шва — в таблицу, куда шов кладёт такой ключ."""
    table = state.event_table(state.WIRE, {"key": key})
    c.execute(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, '')", (key, value))


def _where(c, key: str) -> list[str]:
    return [st.name for st in state.tables()
            if c.execute(f"SELECT 1 FROM {st.name} WHERE key = ?", (key,)).fetchone()]


# ── раскладка: ключ лежит у владельца ────────────────────────────────────────

def test_every_form_of_the_registry_is_kept_in_the_table_of_its_owner(con):
    reg = owners.load()
    for rec in reg.state:
        if rec.retired:
            continue
        key = rec.sample()
        state.put(con, key, "v")
        assert _where(con, key) == [rec.table], f"{key}: лежит в {_where(con, key)}, владелец — {rec.table}"
        assert state.get(con, key) == "v" and state.has(con, key)
    assert sorted(state.all_keys(con)) == sorted(k.sample() for k in reg.state if not k.retired)
    assert {st.name for st in state.tables()} == {r.name for r in reg.of_kind("state")}


def test_keys_without_a_table_of_their_own_are_kept_in_the_kernel_table(con, loose):
    retired = owners.load().state_forms(retired=True)[0].replace("N", "4").replace("*", "x")
    for key in (retired, "zz_nobody", conftest.TEST_STATE_KEYS[0]):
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
    state.add(con, "list_snap:abc", "1")
    assert at("list_snap:abc") == "2026-11-11T10:00:03+03:00"
    state.change_many(con, [("db_line", "d"), ("list_snap:abc", "2")])
    assert at("db_line") == at("list_snap:abc") == "2026-11-11T10:00:04+03:00"
    assert state.put(con, "db_line", "d", skip_same=True) is False            # то же значение — и время прежнее
    assert at("db_line") == "2026-11-11T10:00:04+03:00"
    assert sorted(state.select(con)) == [("db_line", "d"), ("list_snap:abc", "2")]   # наружу — ключ и значение


def test_a_key_prefix_spans_every_table_that_may_hold_such_keys(con):
    rows = {"gw_join_1": "st_slots", "gw_keep_ask": "st_gw", "gwupd_3": "st_updates", "gwcfg_gen": "st_gw",
            "gwcfg_gen_2": "st_slots", "routing_gw_ping_1": "st_slots", "routing_link_ok": "st_routing"}
    for key in rows:
        state.put(con, key, key)
    assert {k: _where(con, k)[0] for k in rows} == rows
    assert sorted(k for k, _v in state.select(con, prefix="gw")) == sorted(k for k in rows if k.startswith("gw"))
    assert sorted(k for k, _v in state.select(con, prefix="gwcfg_gen")) == ["gwcfg_gen", "gwcfg_gen_2"]
    assert sorted(k for k, _v in state.select(con, prefix="routing_")) == ["routing_gw_ping_1", "routing_link_ok"]
    state.delete_prefix(con, "gw")
    assert sorted(state.all_keys(con)) == ["routing_gw_ping_1", "routing_link_ok"]
    state.keep_only(con, ["routing_link_ok", "db_line"])
    assert state.all_keys(con) == ["routing_link_ok"]


def test_one_key_is_read_written_changed_and_deleted(con):
    assert state.get(con, "db_line") is None and not state.has(con, "db_line")
    assert state.put(con, "db_line", "a") is True
    assert state.get(con, "db_line") == "a" and state.has(con, "db_line")
    assert state.put(con, "db_line", "b") is True and state.get(con, "db_line") == "b"
    assert state.change(con, "db_line", "c") is True and state.get(con, "db_line") == "c"
    assert state.change(con, "last_backup", "x") is False and state.get(con, "last_backup") is None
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
    assert state.put(con, "last_backup", "", skip_same=True) is True     # ключа не было — пишется и пустое


def test_a_new_key_does_not_overwrite_a_taken_one(con):
    state.add(con, "list_snap:abc", "1")
    with pytest.raises(sqlite3.IntegrityError):
        state.add(con, "list_snap:abc", "2")
    assert state.get(con, "list_snap:abc") == "1"


def test_many_keys_by_list_and_by_prefix(con):
    for key, value in (("gw_join_1", "a"), ("gw_join_22", "b"), ("gwXjoin_3", "c"), ("db_line", "d"),
                       ("list_snap:k1", '{"chat": 5, "x": 1}'), ("list_snap:m:5:7", "{}")):
        _raw(con, key, value)
    con.execute("INSERT INTO st_slots (key, value, updated_at) VALUES ('gwXjoin_4', 'c', '')")   # рядом с gw_join_*
    assert sorted(state.select(con, keys=["db_line", "gw_join_1", "last_backup"])) == [("db_line", "d"), ("gw_join_1", "a")]
    # начало — дословно: «_» не подстановка (LIKE взял бы и gwXjoin_3)
    assert sorted(state.select(con, prefix="gw_join_")) == [("gw_join_1", "a"), ("gw_join_22", "b")]
    assert state.select(con, prefix="list_snap:", where="instr(substr(key, 11), ':') = 0 AND instr(value, ?) > 0",
                        args=('"chat": 5,',)) == [("list_snap:k1", '{"chat": 5, "x": 1}')]
    assert len(state.select(con)) == 7 and sorted(state.all_keys(con))[0] == "db_line"
    state.change_many(con, [("gw_join_1", "A"), ("gw_join_9", "нет такого")])
    assert state.get(con, "gw_join_1") == "A" and state.get(con, "gw_join_9") is None
    state.delete_many(con, ["gw_join_1", "gw_join_9"])
    state.delete_prefix(con, "list_snap:")
    assert sorted(state.all_keys(con)) == ["db_line", "gwXjoin_3", "gwXjoin_4", "gw_join_22"]
    state.keep_only(con, ["db_line", "last_backup"])
    assert state.all_keys(con) == ["db_line"]


def test_an_attached_base_is_named_by_its_schema(con, tmp_path):
    con.execute("ATTACH DATABASE ? AS rep", (str(tmp_path / "rep.db"),))
    for statement in tables.state_statements():
        con.execute(statement.replace("CREATE TABLE ", "CREATE TABLE rep.", 1))
    state.put(con, "db_line", "main")
    state.put(con, "db_line", "rep", schema="rep")
    assert (state.get(con, "db_line"), state.get(con, "db_line", schema="main"),
            state.get(con, "db_line", schema="rep")) == ("main", "main", "rep")
    state.delete(con, "db_line", schema="rep")
    assert state.select(con, schema="rep") == [] and state.get(con, "db_line") == "main"
    state.probe(con, schema="rep")


def test_a_key_value_as_a_subquery(con):
    state.put(con, "last_monthly_reset", "2026-10")
    assert con.execute(f"SELECT COALESCE({state.value_sql('last_monthly_reset')}, 'нет')").fetchone()[0] == "2026-10"
    assert con.execute(f"SELECT COALESCE({state.value_sql('db_line')}, 'нет')").fetchone()[0] == "нет"


def test_a_base_without_state_tables_is_told_apart():
    bare = sqlite3.connect(":memory:")
    bare.execute("CREATE TABLE clients (id INTEGER)")
    assert not state.present(["clients"]) and state.present(["clients", *state.table_names()])
    with pytest.raises(sqlite3.OperationalError):
        state.probe(bare)
    with pytest.raises(sqlite3.OperationalError):
        state.get(bare, "db_line")


# ── владелец ключа ──────────────────────────────────────────────────────────

@pytest.fixture
def loose():
    """Как на хосте: строгого режима нет. После теста — строгий режим прогона обратно."""
    state.set_strict(False)
    yield
    state.set_strict(True, conftest.TEST_STATE_KEYS)


def test_the_run_is_strict():
    assert state.is_strict()


def test_strict_mode_refuses_a_key_without_an_owner_and_names_it(con):
    try:
        for op in (lambda: state.get(con, "zz_nobody"), lambda: state.put(con, "zz_nobody", "1"),
                   lambda: state.delete(con, "zz_nobody"), lambda: state.select(con, keys=["db_line", "zz_nobody"]),
                   lambda: state.value_sql("zz_nobody")):
            with pytest.raises(state.UnownedKeyError) as e:
                op()
            assert e.value.key == "zz_nobody" and "zz_nobody" in str(e.value) and e.value.why == "state_unowned"
        with pytest.raises(state.UnownedKeyError):
            state.delete_prefix(con, "zz_nobody_")
        assert state.refused == ["zz_nobody"] * 5 + ["zz_nobody_*"]
        assert state.all_keys(con) == []
    finally:
        state.refused.clear()                           # отказы здесь — предмет теста, не находка прогона


def test_a_retired_key_and_a_form_with_a_number_have_a_record(con):
    retired = owners.load().state_forms(retired=True)[0].replace("N", "4").replace("*", "x")
    assert state.get(con, retired) is None
    assert state.get(con, "gw_join_17") is None
    assert state.select(con, prefix="gw_join_") == [] and state.select(con, prefix="list_snap:m:5:") == []


def test_outside_strict_mode_an_unknown_key_works_and_is_logged_once(con, loose, caplog):
    with caplog.at_level(logging.WARNING, logger="awgbot.db"):
        state.put(con, "zz_nobody", "1")
        assert state.get(con, "zz_nobody") == "1"
        state.put(con, "zz_other", "2")
        state.delete(con, "zz_nobody")
    said = [r for r in caplog.records if "без владельца" in r.getMessage()]
    lines = [r.getMessage() for r in said]
    assert len(lines) == 2 and "zz_nobody" in lines[0] and "zz_other" in lines[1]
    assert all(r.levelno == logging.ERROR for r in said), "пропущенная форма ключа — ошибка в журнале, а не замечание"
    assert state.refused == [] and state.all_keys(con) == ["zz_other"]


def test_the_test_allowance_admits_only_its_forms(con, loose):
    state.set_strict(True, ("zz_probe", "zz_fam_*", "ZZ_N"))
    try:
        for key in ("zz_probe", "zz_fam_a", "ZZ_N"):
            state.put(con, key, "1")
        assert state.select(con, prefix="zz_fam_") == [("zz_fam_a", "1")]
        for key in ("zz_probe2", "zz_fam_", "ZZ_1", "zz_prob"):       # имя — точно: «N» в допуске не маска номера
            with pytest.raises(state.UnownedKeyError):
                state.get(con, key)
    finally:
        state.refused.clear()


def test_the_allowance_of_the_run_does_not_cover_product_keys():
    """Допуск — только для ключей самих тестов: форма допуска не совпадает ни с одной формой реестра."""
    reg = owners.load()
    for form in conftest.TEST_STATE_KEYS:
        assert reg.find_state(form.replace("*", "x")) is None, f"{form}: это ключ продукта — допуск ему не нужен"
        if form.endswith("*"):
            assert not any(k.sample().startswith(form[:-1]) for k in reg.state), f"{form}: накрывает ключи реестра"
    assert len(set(conftest.TEST_STATE_KEYS)) == len(conftest.TEST_STATE_KEYS)


def test_only_the_conftest_sets_strict_mode_and_the_allowance():
    """Строгий режим и допуск задаёт прогон; продукт их не трогает, тесты — только этот файл (свои проверки)."""
    callers = []
    files = [*(ROOT / "awgbot").rglob("*.py"), *(ROOT / "tools").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    for path in sorted(p for p in files if "__pycache__" not in p.parts):
        rel = path.relative_to(ROOT).as_posix()
        if rel in (SEAM, "tests/conftest.py", "tests/unit/test_arch_state_seam.py"):
            continue
        if "set_strict" in path.read_text(encoding="utf-8"):
            callers.append(rel)
    assert not callers, f"строгий режим шва состояния переключают вне tests/conftest.py: {callers}"
