"""Сторож реестра владения: таблицы базы и ключи состояния (`awgbot/proto/owners.toml`).

Что проверяется:
- у каждой таблицы свежей схемы (сервера и шлюза) есть запись `db` с владельцем и
  правилом копии (у таблицы состояния — запись `state`); записи без таблицы нет;
- таблицы истории (`HISTORIES` схем модулей — их чистит такт `kernel.history_purge`) — те, что названы
  историями, и только они, а колонка момента есть в их DDL;
- каждый ключ состояния находит запись `state`: каждый ключ, который
  разбор видит в коде (собранный из литерального начала и номера — по шаблону `имя_N`);
  место, где ключ приходит параметром, — в перечне `UNSEEN`;
- запись, которой нет в коде, — провал: реестр не копит мёртвое; снятый ключ никто не
  пишет.

Реестр описывает ключи 5.0.0: ключи прежних выпусков — предмет программы переноса и её
тестов, этот сторож съёмок прежних баз не читает.

Цена ошибки: ключ без владельца при раскладке состояния по таблицам — ключ в таблице
ядра мимо правил владельца (копия, вид транзакции записи).
"""
from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from awgbot.agent.kernel import schema
from awgbot.proto import owners
from tests5.kit.arch import ROOT, module_name, statekeys


HERE = Path(__file__).resolve().parent

# таблицы состояния владельцев: класс таблицы — местное, правила — по ключам
STATE_TABLES: tuple[str, ...] = (
    "st_identity", "st_devices", "st_blocks", "st_traffic", "st_subscription", "st_kernel", "st_mail",
    "st_channel_telegram", "st_backups", "st_updates", "st_migration", "st_health", "st_peers", "st_resolver",
    "st_routing", "st_sshaccess", "st_firewall", "st_slots", "st_gw_host", "st_gw_channel", "st_gw_sshaccess",
    "st_gw_lan", "st_gw_own", "st_gw_svc", "st_gw_rekey", "st_gw_join", "st_gw_cfg", "st_gw_keep",
    "st_gw_upd", "st_gw_mon")
# вне копии — только то, что о живом процессе
BACKUP_OUT: tuple[str, ...] = (
    "kernel_idem", "ev_outbox", "routing_slot", "routing_source")

# Места, где ключ приходит параметром и разбор его не видит: «файл::функция». Новое такое место
# без строки здесь — провал; строка без места — тоже.
UNSEEN_LIST = HERE / "owners_unseen.txt"
UNSEEN_MAX = 41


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


# что сказать о найденном: code — ключ в коде без записи реестра; dead — запись без ключа в коде
_GAP = {"code": "ключ в коде без записи в awgbot/proto/owners.toml — впиши запись",
        "dead": "запись в awgbot/proto/owners.toml без ключа в коде — сними запись"}


def _none_found(kind: str, found) -> None:
    assert not set(found), f"{_GAP[kind]}: {sorted(set(found))}"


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


def test_every_table_record_says_backup(reg):
    bad = [rec.name for rec in reg.of_kind("db") if rec.backup not in ("in", "out")]
    assert not bad, f"записи таблиц без backup: {bad}"
    # вне копии — только то, что о живом процессе
    assert reg.tables(backup="out") == BACKUP_OUT


def module_histories() -> tuple[schema.History, ...]:
    """Таблицы истории всех модулей агента так, как их собирает для такта уборки `kernel.schema.histories`."""
    defs = []
    for path in sorted((ROOT / "awgbot" / "agent").rglob("*.py")):
        if "__pycache__" in path.parts or "HISTORIES" not in path.read_text(encoding="utf-8"):
            continue
        mod = importlib.import_module(module_name(path))
        if isinstance(getattr(mod, "HISTORIES", None), tuple):
            defs.append(SimpleNamespace(name=module_name(path), schema=mod))
    return schema.histories(defs)                   # type: ignore[arg-type]


def test_history_tables_are_those_named_histories(reg, tmp_path):
    """Таблица истории объявлена ровно у таблиц, названных историями: без объявления суточная уборка истории
    таблицу не видит; колонка момента есть в DDL — иначе уборка падает на каждом такте."""
    found = module_histories()
    tables = [h.table for h in found]
    named = [r.name for r in reg.of_kind("db") if r.name.endswith(("_histories", "_monthly"))]
    assert tables and len(tables) == len(set(tables))
    assert sorted(tables) == sorted(named), "HISTORIES схем модулей не совпадают с таблицами истории реестра"
    con = sqlite3.connect(str(tmp_path / "histories.db"))
    try:
        schema.create(con, module_tables())
        missing = [f"{h.table}.{h.at}" for h in found
                   if h.at not in {r[1] for r in con.execute(f"PRAGMA table_info({h.table})")}]
    finally:
        con.close()
    assert missing == [], f"колонки момента нет в DDL таблицы истории: {missing}"


# ── ключи состояния: каждый находит запись ──────────────────────────────────

def test_every_key_the_code_names_is_recorded(reg, uses, scan):
    assert sum(1 for u in uses if u.keys) >= 30, "разбор видит меньше 30 обращений с ключом — смотрит не туда"
    _none_found("code", {k for u in uses for k in u.keys if find(reg, k) is None}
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
    """Формы, которым в коде соответствует хоть что-то: вызов, функция шва, литерал."""
    keys = {k for u in uses for k in u.keys} | scan.sql_keys()
    forms = {rec.form for rec in (find(reg, k) for k in keys) if rec is not None}
    literals = {v for consts in scan.local.values() for values in consts.values() for v in values}
    forms |= {f for f in reg.state_forms() if f in literals or f.rstrip("*") in literals}
    return forms


def test_no_record_without_a_key_in_code(reg, uses, scan):
    _none_found("dead", set(reg.state_forms(retired=False)) - _in_code(reg, uses, scan))


def test_nobody_writes_a_retired_key(reg, uses):
    written = sorted({f"{k} ({u.where}:{u.line})" for u in uses if u.write for k in u.keys
                      if (rec := find(reg, k)) is not None and rec.retired})
    assert not written, f"снятый ключ пишется — у него есть владелец, место ему в записи state: {written}"


def test_the_data_keys_of_the_state_are_exactly_these():
    """Ключи-данные (поле `data` записей `state`): их запись шов отмечает видом «данные», в чьей бы транзакции
    она ни шла. Перечень закреплён: новый ключ-данные или снятый — правка реестра вместе с этим тестом."""
    assert set(owners.load().state_forms(data=True)) == {
        "admin_bootstrap_device", "email_check", "email_login", "email_password", "migration_state",
        "migration_ready_announced", "private_dns_decision", "routing_active_gateway", "routing_manual_hold",
        "gw_removed", "gw_chport_cur", "gw_chport_prev", "gwcfg_gen_N", "gwcfg_hash_N", "gwcfg_ack_N",
        "gwcfg_link_err_N", "gwcfg_uplink_err_N", "gwcfg_env_err_N", "gwlink_srv_ep_N", "gwlink_session_N",
        "gwlink_snap_N", "gwlink_snap_rev_N", "gwlink_snap_at_N", "gwlink_snap_ts_N",
        "gwlink_error_N", "gwlink_line_N", "gwlink_lists_N", "gwlink_svc_N", "gwlink_peer_svc_N",
        "gwlink_own_upto_N", "gwlink_own_ack_N", "gwlink_own_rej_N", "gwlink_rekey_N", "gw_token_push_N",
        "gw_bot_off_N", "gwkeep_N", "gwlink_own_lists", "gwlink_lan_feeds_checked", "smb_tunnel_applied", "gw_join_N",
        "bot_identity", "bot_link", "seen", "server", "queue", "retry", "next", "prev", "doc", "declined", "pending", "wait",
        "token_note", "base", "synced", "acked", "ask", "answered", "sent", "fw_pending", "join"}
