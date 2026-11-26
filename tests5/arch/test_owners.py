"""Сторож реестра владения: таблицы базы и ключи состояния (`awgbot/proto/owners.toml`).

Что проверяется:
- у каждой таблицы свежей схемы (сервера и шлюза) есть запись `db` с владельцем,
  классом журнала и правилами копии и реплики (у таблицы состояния — запись `state`);
  записи без таблицы нет;
- перечни, выведенные из реестра (правила колонок слияния, таблицы истории), сходятся
  с реестром;
- каждый ключ состояния находит запись `state`: ключи резерва и каждый ключ, который
  разбор видит в коде (собранный из литерального начала и номера — по шаблону `имя_N`);
  место, где ключ приходит параметром, — в перечне `UNSEEN`;
- запись, которой нет в коде, — провал: реестр не копит мёртвое; снятый ключ никто не
  пишет.

Реестр описывает ключи 5.0.0: ключи прежних выпусков — предмет программы переноса и её
тестов, этот сторож съёмок прежних баз не читает.

Цена ошибки: ключ без владельца при раскладке состояния по таблицам — ключ в таблице
ядра мимо правил владельца (реплика, копия); ключ, лишний в реплике, — данные хоста
основы у гостя.
"""
from __future__ import annotations

import ast
import importlib
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.backups.merge import policy
from awgbot.agent.kernel import dbnames, schema
from awgbot.proto import owners
from tests5.kit.arch import ROOT, closed_list_problems, data_lines, module_name, statekeys


def _literal_keys(path: Path, name: str) -> tuple[str, ...]:
    """Перечень ключей литералом модуля — разбором текста: код резерва — подключаемая часть, сторож
    вне её среза его не импортирует."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and name in {
                t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)}:
            return tuple(ast.literal_eval(node.value)) if node.value is not None else ()
    return ()


# ключи состояния резерва
RESERVE_KEYS = _literal_keys(ROOT / "awgbot" / "agent" / "reserve" / "pair" / "state.py", "KEYS")
HERE = Path(__file__).resolve().parent

# таблицы состояния владельцев: класс таблицы — местное, правила — по ключам
STATE_TABLES: tuple[str, ...] = (
    "st_identity", "st_devices", "st_blocks", "st_traffic", "st_subscription", "st_kernel", "st_mail",
    "st_channel_telegram", "st_backups", "st_updates", "st_migration", "st_health", "st_peers", "st_resolver",
    "st_routing", "st_sshaccess", "st_firewall", "st_slots", "st_gw_host", "st_gw_channel", "st_gw_sshaccess",
    "st_gw_lan", "st_gw_own", "st_gw_svc", "st_gw_reserve", "st_gw_rekey", "st_gw_join", "st_gw_cfg", "st_gw_keep",
    "st_gw_upd", "st_gw_mon", "st_reserve")
# вне копии — только то, что о живом процессе
BACKUP_OUT: tuple[str, ...] = (
    "kernel_idem", "ev_outbox", "routing_slot", "routing_source", "rsv_machine", "rsv_effect", "rsv_trace",
    "jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments")

# Места, где ключ приходит параметром и разбор его не видит: «файл::функция». Новое такое место
# без строки здесь — провал; строка без места — тоже.
UNSEEN_LIST = HERE / "owners_unseen.txt"
UNSEEN_MAX = 51
# Ключи без записи реестра и записи без ключа на нынешнем дереве — «вид: ключ» (reserve, code — ключ
# без записи; dead — запись без ключа в коде). Закрыт по каждому виду в обе стороны и несёт потолок.
GAPS = HERE / "owners_gaps.txt"
GAPS_MAX = 21


class _Many:
    """Ключ записан у нескольких таблиц: запись есть, таблицу знает только шов модуля."""
    retired = False
    table = ""
    form = ""


def find(reg, key: str):
    try:
        return reg.find_state(key)
    except owners.OwnersError:
        return _Many()


def _gaps(kind: str) -> set[str]:
    return {ln.partition(": ")[2] for ln in data_lines(GAPS) if ln.partition(": ")[0] == kind}


def _same(kind: str, found) -> None:
    got, listed = set(found), _gaps(kind)
    assert got - listed == set(), f"{kind}: нет в {GAPS.name}: {sorted(got - listed)}"
    assert listed - got == set(), f"{kind}: в {GAPS.name} больше не находится — сними: {sorted(listed - got)}"


def test_the_gaps_list_only_shrinks():
    lines = data_lines(GAPS)
    assert len(lines) == len(set(lines)) == GAPS_MAX, "перечень пробелов реестра — только вниз, потолок равен длине"
    assert {ln.partition(": ")[0] for ln in lines} <= {"reserve", "code", "dead"}


@pytest.fixture(scope="module")
def reg():
    owners.load.cache_clear()
    return owners.load()


@pytest.fixture(scope="module")
def scan():
    return statekeys.Scan()


@pytest.fixture(scope="module")
def uses(scan):
    return list(scan.uses())


def _unseen() -> list[str]:
    return [ln for ln in UNSEEN_LIST.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


# ── таблицы базы ────────────────────────────────────────────────────────────

def module_tables() -> list[schema.Table]:
    """Описания таблиц всех модулей агента (`TABLES` модулей-владельцев), а не только объявленных ролью:
    реестр записывает таблицы и тех модулей, которых сборка роли пока не берёт."""
    out: list[schema.Table] = []
    for path in sorted((ROOT / "awgbot" / "agent").rglob("*.py")):
        if "__pycache__" in path.parts or "TABLES" not in path.read_text(encoding="utf-8"):
            continue
        mod = importlib.import_module(module_name(path))
        found = getattr(mod, "TABLES", ())
        if isinstance(found, tuple) and found and all(isinstance(t, schema.Table) for t in found):
            out += [t for t in found if t not in out]
    return out


def _schema_tables(tmp: Path) -> set[str]:
    con = sqlite3.connect(str(tmp / "owners.db"))
    try:
        schema.create(con, [*module_tables(), *schema.collect(())])
        return {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    finally:
        con.close()


def test_every_table_of_the_schema_has_an_owner_and_no_record_is_left_without_a_table(reg, tmp_path):
    tables = _schema_tables(tmp_path)
    assert len(tables) >= 30, "в свежей схеме меньше 30 таблиц — сторож смотрит не туда"
    state_tables = {r.name for r in reg.of_kind("state")}
    recorded = {r.name for r in reg.of_kind("db")}
    assert not recorded & state_tables, f"таблица записана и как db, и как state: {sorted(recorded & state_tables)}"
    assert state_tables == set(STATE_TABLES)
    recorded |= state_tables
    assert tables - recorded == set(), f"таблицы без записи [db.*] или [state.*] в owners.toml: {sorted(tables - recorded)}"
    assert recorded - tables == set(), f"записи [db.*] и [state.*] без таблицы в схеме: {sorted(recorded - tables)}"


def test_every_table_record_says_journal_class_backup_and_replica(reg):
    bad = []
    for rec in reg.of_kind("db"):
        replica = rec.data.get("replica")
        if "jrn" not in rec.data or rec.data.get("backup") not in ("in", "out") or not isinstance(replica, dict) \
                or replica.get("pkg") not in ("in", "out") \
                or replica.get("merge") not in ("rows", "cur", "rep", "append") or set(replica) != {"pkg", "merge"}:
            bad.append(rec.name)
    assert not bad, f"записи таблиц без jrn, backup или replica {{pkg, merge}}: {bad}"
    # вне копии — только то, что о живом процессе; такая таблица не едет и в реплику
    assert reg.tables("backup", "out") == BACKUP_OUT
    assert set(reg.tables("backup", "out")) <= set(reg.tables("replica", "out", "pkg"))


def test_tables_merged_by_columns_are_exactly_those_with_column_rules(reg):
    assert set(reg.tables("replica", "rows", "merge")) == set(policy.TABLES), \
        "replica.merge = \"rows\" и правила колонок policy.TABLES разошлись"


def test_history_tables_are_those_of_the_history_class(reg):
    assert tuple(reg.tables("jrn", "история")) == tuple(dbnames.HISTORY_TABLES)
    assert dbnames.HISTORY_TABLES, "таблиц истории нет — сторож пуст"


# ── ключи состояния: каждый находит запись ──────────────────────────────────

def test_every_reserve_key_is_recorded_in_the_reserve_table(reg):
    assert RESERVE_KEYS
    missing = [k for k in RESERVE_KEYS if find(reg, k) is None]
    _same("reserve", missing)
    for key in set(RESERVE_KEYS) - set(missing):
        rec = find(reg, key)
        assert rec.table == "st_reserve" and not rec.retired, key


def test_every_key_the_code_names_is_recorded(reg, uses, scan):
    assert sum(1 for u in uses if u.keys) >= 30, "разбор видит меньше 30 обращений с ключом — смотрит не туда"
    _same("code", {k for u in uses for k in u.keys if find(reg, k) is None}
          | {k for k in scan.sql_keys() if find(reg, k) is None})


def test_places_where_the_key_comes_as_a_parameter_are_listed(uses):
    places = {u.where for u in uses if not u.keys}
    listed = _unseen()
    assert places - set(listed) == set(), (
        "ключ состояния приходит параметром — разбор его не видит; впиши место в owners_unseen.txt:\n"
        + "\n".join(sorted(f"{u.where}:{u.line}  {u.expr}" for u in uses if not u.keys and u.where not in listed)))
    assert set(listed) - places == set(), f"в owners_unseen.txt места, которых в коде уже нет: {sorted(set(listed) - places)}"
    assert len(listed) == len(set(listed)) <= UNSEEN_MAX
    assert len(listed) == UNSEEN_MAX, "перечень стал короче — опусти потолок"


_PLANTED = '''
from awgbot.agent.kernel import state
from .model import NAME

KEY = "zz_const"


class Store:
    def a(self):
        self._state.get("zz_lit")
        self._state.put(KEY, "1")
        self._state.has(f"zz_slot_{n}")
        self._state.get(NAME)
        self._state.delete(self.x)

    def b(self, key):
        self._state.put(key, "1")

    def c(self, con):
        state.get(con, "zz_seam")
'''


def test_the_scan_sees_keys_and_blind_spots(tmp_path):
    """Сторож сторожа: разбор находит ключ в литерале, константе, f-строке, константе из модели,
    а ключ-параметр называет невидимым — иначе проверки выше проходят на пустом месте."""
    pkg = tmp_path / "awgbot" / "agent" / "zz"
    pkg.mkdir(parents=True)
    (pkg / "store.py").write_text(_PLANTED, encoding="utf-8")
    (pkg / "model.py").write_text('NAME = "zz_model"\n', encoding="utf-8")
    s = statekeys.Scan(tmp_path)
    got = list(s.uses())
    assert {k for u in got for k in u.keys} == {"zz_lit", "zz_const", "zz_slot_1", "zz_model"}
    assert sorted(u.where for u in got if not u.keys) == ["awgbot/agent/zz/store.py::a", "awgbot/agent/zz/store.py::b"]
    assert {u.write for u in got if u.keys == ("zz_const",)} == {True}
    assert s.sql_keys() == {"zz_seam"}


_PLANTED_WRAP = {
    "rec.py": 'from typing import Final\nKEY: Final = "zz_rec"\nERRS: Final = {"env": "zz_env_err", "up": "zz_up_err"}\n',
    "store.py": '''
from awgbot.agent.kernel.state import State as Seam
from awgbot.agent.zz import rec
from awgbot.agent.zz.rec import ERRS

ALIAS = rec.KEY


def helper(ctx, name, slot):
    return ctx.store.state.text(name, slot)


class State:
    def __init__(self, kernel):
        self._seam = Seam(kernel, "st_zz", owner="zz")

    def text(self, name, slot=None):
        return self._seam.get(name)

    def put(self, name, value, slot=None):
        return self._seam.put(name, value)

    def drop(self, name, slot=None):
        self.put(name, "", slot)

    def line(self, slot):
        return self.text("zz_line", slot)


class Store:
    def a(self, ctx, n, kind):
        self._state.get(rec.KEY)
        self._state.get(ALIAS)
        self._state.put("zz_err_" + str(n), "1")
        ctx.store.state.text("zz_slot", n)
        ctx.store.state.put("zz_common", "1")
        ctx.store.state.put("zz_kw", "1", slot=n)
        ctx.store.state.text(ERRS[kind], n)
        st = ctx.store.state
        st.drop("zz_hand", n)
        helper(ctx, "zz_help", n)

    def b(self, ctx, name):
        ctx.store.state.text(name, 1)
''',
}


def test_the_scan_sees_assembled_keys_wrapped_seams_and_module_constants(tmp_path):
    """Сторож сторожа: ключ из литерального начала и номера — образцом «имя_1» (шаблон `имя_N`
    реестра его находит); обёртка шва с именем и номером слота — у `….state`, у местной переменной
    и у `self` внутри неё, проход насквозь — не место; атрибут импортированного модуля и его
    константа под другим именем — значением этого модуля, а не одноимённой константой другого
    (`KEY = "key"` рядом — не ключ); помощник, передающий параметр ключом, — на один шаг: его вызов
    с литералом — обращение с ключом, место внутри помощника — невидимое."""
    for sub, files in (("zz", _PLANTED_WRAP), ("yy", {"model.py": 'KEY = "key"\n'})):
        pkg = tmp_path / "awgbot" / "agent" / sub
        pkg.mkdir(parents=True)
        for name, text in files.items():
            (pkg / name).write_text(text, encoding="utf-8")
    got = list(statekeys.Scan(tmp_path).uses())
    assert {k for u in got for k in u.keys} == {
        "zz_rec", "zz_err_1", "zz_slot_1", "zz_common", "zz_kw_1", "zz_env_err_1", "zz_up_err_1", "zz_hand_1",
        "zz_line_1", "zz_help_1"}
    assert sorted(u.where for u in got if not u.keys) == ["awgbot/agent/zz/store.py::b", "awgbot/agent/zz/store.py::helper"]
    assert [u.where for u in got if u.keys == ("zz_help_1",)] == ["awgbot/agent/zz/store.py::a"]
    assert {u.write for u in got if u.keys == ("zz_hand_1",)} == {True}
    assert {u.write for u in got if u.keys == ("zz_slot_1",)} == {False}


def test_a_slot_template_of_the_registry_finds_an_assembled_key(reg):
    """Шаблон `имя_N` реестра — то, чем разбор сверяет собранный ключ: образец с номером его находит,
    имя без номера — нет."""
    rec = find(reg, "gw_bot_off_" + statekeys.SLOT_SAMPLE)
    assert rec is not None and rec.form == "gw_bot_off_N"
    assert find(reg, "gw_bot_off") is None


# ── реестр не копит мёртвое ─────────────────────────────────────────────────

def _in_code(reg, uses, scan) -> set[str]:
    """Формы, которым в коде соответствует хоть что-то: вызов, функция шва, ключи резерва, литерал."""
    keys = {k for u in uses for k in u.keys} | scan.sql_keys() | set(RESERVE_KEYS)
    forms = {rec.form for rec in (find(reg, k) for k in keys) if rec is not None}
    literals = {v for consts in scan.local.values() for values in consts.values() for v in values}
    forms |= {f for f in reg.state_forms() if f in literals or f.rstrip("*") in literals}
    return forms


def test_no_record_without_a_key_in_code(reg, uses, scan):
    _same("dead", set(reg.state_forms(retired=False)) - _in_code(reg, uses, scan))


def test_nobody_writes_a_retired_key(reg, uses):
    written = sorted({f"{k} ({u.where}:{u.line})" for u in uses if u.write for k in u.keys
                      if (rec := find(reg, k)) is not None and rec.retired})
    assert not written, f"снятый ключ пишется — у него есть владелец, место ему в записи state: {written}"
