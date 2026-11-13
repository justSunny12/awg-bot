"""Слияние модулем копий агента (`agent/backups/merge`, `merge_return`): соседей тело
не импортирует и ниоткуда молча не получает — их отдаёт вызывающий портами, и тело
спрашивает именно порт; собранные над прежним слоем порты читают соседа в момент
вызова (подмена атрибута соседа видна телу); резерв зовёт слияние операцией модуля
копий и через неё доходит до того же тела, видя подмену на нём; операция
`merge_return` сливает на месте, кладёт отметку той же транзакцией и отвечает
типами договора, отказы тела — причинами договора; пересчёт после слияния идёт
портом прежнего слоя и DROP в ядре не ставит.

Цена ошибки: имя, вписанное в модуль снаружи, — модуль «переехал», а без прежнего
слоя падает на первом вызове, когда пользователи возвращаются с резерва; тело,
берущее соседа мимо порта, — подмена в тесте или замена соседа идут мимо слияния;
отметка не той же транзакцией — крах между ними сливает реплику дважды (счётчики
и архивы удваиваются).
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.agent.backups.merge import reserve as body
from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED, LostRow, MergeMark, MergeReport
from awgbot.agent.kernel import state
from awgbot.infra.db import Database
from awgbot.proto.errors import ApiError
from awgbot.util import dbnames
from tests.backupsstand import Stand

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("data", "files", "policy", "recheck", "report", "reserve", "ui")
MARK = "rsv_merged_gen"                                  # ключ резерва: эпизод слит


# ── соседи — портами ─────────────────────────────────────────────────────────

def test_the_bodies_are_imported_without_the_previous_layer():
    """Пакет слияния собирается сам: импорт не тянет ни одного модуля прежнего слоя
    и не оставляет имён, которые кто-то обязан вписать."""
    code = ("import sys\n"
            "import awgbot.agent.backups.merge as m\n"
            f"parts = {PARTS!r}\n"
            "mods = [m] + [getattr(m, p, None) or __import__(m.__name__ + '.' + p, fromlist=['x']) for p in parts]\n"
            "empty = [f'{x.__name__}.{k}' for x in mods for k, v in vars(x).items()\n"
            "         if v is None and not k.startswith('__')]\n"
            "assert not empty, empty\n"
            "old = sorted(n for n in sys.modules if n.startswith(('awgbot.domain', 'awgbot.infra', 'awgbot.util',\n"
            "                                                     'awgbot.runtime')))\n"
            "assert not old, old\n")
    got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr


class _Rows:
    """Общие имена строк пары — прежние, с записью того, что спросило тело."""

    OWN_ID, REFS, UNIQUE = dbnames.OWN_ID, dbnames.REFS, dbnames.UNIQUE

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def refs_from(self, table):
        self.asked.append(("refs_from", table))
        return dbnames.refs_from(table)

    def ref_holds(self, cond, values):
        self.asked.append(("ref_holds", cond[0]))
        return dbnames.ref_holds(cond, values)

    def rows_sql(self, table):
        self.asked.append(("rows_sql", table))
        return dbnames.rows_sql(table)


def test_the_return_merge_asks_the_port_for_the_pair_rows(three):
    """Какие строки общие, кто на кого ссылается и что уникально — тело берёт у порта."""
    cid = three.edit("rep", lambda db: _client(db, "B", 2002))
    three.edit("rep", lambda db: _device(db, cid, "B-dev", "10.8.1.3"))
    rows = _Rows()
    rpt = body.merge(rows, three.p["cur"], three.p["base"], three.p["rep"])
    assert rpt.inserted["clients"] == 1 and rpt.inserted["devices"] == 1
    asked = set(rows.asked)
    assert {("rows_sql", "clients"), ("rows_sql", "identities"), ("refs_from", "devices"),
            ("refs_from", "clients")} <= asked, sorted(asked)


def test_a_port_that_calls_no_row_shared_makes_the_merge_see_no_rows(three):
    """Порт — не украшение: условие общих строк из порта решает, что тело читает."""
    three.edit("rep", lambda db: _client(db, "B", 2002))

    class Nothing(_Rows):
        def rows_sql(self, table):
            return "0"

    rpt = body.merge(Nothing(), three.p["cur"], three.p["base"], three.p["rep"])
    assert not rpt.inserted and not rpt.deleted and not rpt.updated.get("clients")
    assert three.sql("cur", "SELECT COUNT(*) FROM clients WHERE name = 'B'") == [(0,)]


def test_the_order_of_tables_follows_the_own_id_of_the_port():
    from awgbot.agent.backups.merge import policy
    got = policy.order(("devices", "clients", "zz_dummy"))
    assert got[:2] == ["devices", "clients"] and "zz_dummy" not in got and set(got) == set(policy.TABLES)
    assert policy.order(dbnames.OWN_ID)[:4] == list(dbnames.OWN_ID)


def test_the_state_keys_of_the_merge_are_the_keys_of_the_package():
    """Белый список состояния — из реестра владения: тот же, что у пакета переезда."""
    from awgbot.agent.backups.merge import policy
    from awgbot.util.rsvpkg import bot as pkgbot
    assert policy.STATE_KEYS == tuple(pkgbot.GUEST_STATE) and policy.STATE_KEYS


def test_the_assembly_gives_the_neighbours_of_the_previous_layer_as_the_same_objects():
    from awgbot.agent.backups import plan
    from awgbot.domain.backup import mergeports, meta
    from awgbot.domain.services import agentports_backups
    from awgbot.domain.services.gateway_link import slotkeys
    assert mergeports.rows() is dbnames and agentports_backups.merge_rows() is dbnames
    nb = mergeports.ports()
    assert nb.label is meta and nb.slotkeys is slotkeys and nb.site is plan.SITE and nb.site is not None


def test_a_neighbour_of_the_assembly_is_read_at_the_moment_of_the_call(monkeypatch):
    """Слой базы и разбор конфигов AWG порты берут в момент вызова — подмена
    атрибута источника видна телу и после сборки портов."""
    from awgbot.domain.backup import mergeports
    from awgbot.infra import db as infra_db
    from awgbot.infra.awg import parsers
    nb = mergeports.ports()

    class Other:
        @staticmethod
        def client_tgs(con):
            return {7: (None, "DUMMY")}

    monkeypatch.setattr(infra_db, "Database", Other)
    assert nb.profiles.tgs(None) == {7: (None, "DUMMY")}
    monkeypatch.setattr(parsers, "_split_conf", lambda text: ("DUMMY", []))
    monkeypatch.setattr(parsers, "_build_conf", lambda header, peers: f"{header}!")
    assert nb.confs.split("") == ("DUMMY", []) and nb.confs.build("h", []) == "h!"


def test_the_reserve_reaches_the_body_through_the_operation_and_sees_a_patch_there(st, monkeypatch):
    """Резерв зовёт операцию договора; операция берёт тело по имени в момент вызова —
    подмена слияния (так делают тесты резерва) до него доходит, а первым аргументом
    тело получает общие имена строк, отданные сборкой модуля."""
    from awgbot.agent.reserve.package import merge_ops
    import awgbot.domain.services.reserve.merge_ops  # noqa: F401 — прежний путь ставит телу резерва соседей
    assert not hasattr(merge_ops, "merge_mod"), "резерв держит сырое тело слияния"
    seen = []
    monkeypatch.setattr(body, "merge", lambda *a, **k: seen.append((a, k)) or body.Report())
    st.bk.merge_return("c", "b", "r", True, MergeMark(MARK, "7"))
    assert seen == [((st.ports.rows, "c", "b", "r"), {"no_delete": True, "mark": (MARK, "7")})]
    assert st.ports.rows is dbnames


# ── merge_return ─────────────────────────────────────────────────────────────

def _client(db, name, tg) -> int:
    cid = db.create_client(name, 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", f"INV-{name}")
    db.activate_client(cid, tg)
    return cid


def _device(db, cid, name, addr) -> int:
    return db.create_device(cid, name, f"DUMMY-pub-{name}", "DUMMY-psk", addr)


class Three:
    """Снимок, живая база и реплика из одного снимка; правки — слоем базы."""

    def __init__(self, root: Path) -> None:
        self.p = {k: str(root / f"{k}.db") for k in ("base", "cur", "rep")}
        db = Database(self.p["base"])
        db.init_schema()
        self.a = _client(db, "A", 2001)
        self.da = _device(db, self.a, "A-dev", "10.8.1.2")
        db.close()
        for k in ("cur", "rep"):
            src, dst = sqlite3.connect(self.p["base"]), sqlite3.connect(self.p[k])
            src.backup(dst)
            dst.close()
            src.close()

    def edit(self, which, fn):
        db = Database(self.p[which])
        try:
            return fn(db)
        finally:
            db.close()

    def sql(self, which, query, args=()):
        con = sqlite3.connect(self.p[which])
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def key(self, key):
        con = sqlite3.connect(self.p["cur"])
        try:
            return state.get(con, key)
        finally:
            con.close()


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "stand")
    yield s
    s.close()


@pytest.fixture()
def three(tmp_path):
    return Three(tmp_path)


def test_merge_return_merges_in_place_and_answers_in_contract_types(st, three):
    cid = three.edit("rep", lambda db: _client(db, "B", 2002))
    three.edit("rep", lambda db: _device(db, cid, "B-dev", "10.8.1.3"))
    got = st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False, MergeMark(MARK, "7"))
    assert isinstance(got, MergeReport) and got.lost == []
    assert got.inserted["clients"] == 1 and got.inserted["devices"] == 1 and not got.deleted
    assert all(type(n) is int for d in (got.inserted, got.updated, got.appended) for n in d.values())
    assert three.sql("cur", "SELECT COUNT(*) FROM devices WHERE address = '10.8.1.3'") == [(1,)]
    assert three.key(MARK) == "7", "отметка эпизода не легла"


def test_merge_return_without_a_mark_writes_no_mark(st, three):
    st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)
    assert three.key(MARK) is None


def test_no_delete_keeps_what_the_reserve_removed(st, three):
    three.edit("rep", lambda db: db.delete_client(three.a))
    got = st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], True)
    assert not got.deleted
    assert three.sql("cur", "SELECT COUNT(*) FROM clients WHERE id = ?", (three.a,)) == [(1,)]
    plain = st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)
    assert plain.deleted.get("clients") == 1


def test_the_mark_rolls_back_with_the_merge(st, three, monkeypatch):
    """Отказ посреди слияния: ни правок, ни отметки — и отказ уходит как есть."""
    three.edit("rep", lambda db: _client(db, "B", 2002))
    monkeypatch.setattr(body, "_merge_state", lambda con, rpt: (_ for _ in ()).throw(RuntimeError("DUMMY")))
    with pytest.raises(RuntimeError, match="DUMMY"):
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False, MergeMark(MARK, "7"))
    assert three.key(MARK) is None
    assert three.sql("cur", "SELECT COUNT(*) FROM clients WHERE name = 'B'") == [(0,)]


def test_lost_rows_come_in_contract_types(st, three):
    """Уступившая строка основы — `conflict` с колонкой и значением; строка резерва
    без родителя в основе — `orphan` с именем профиля."""
    three.edit("cur", lambda db: db.delete_client(three.a))
    orphan = three.edit("rep", lambda db: _device(db, three.a, "A-tab", "10.8.1.9"))
    b = three.edit("rep", lambda db: _client(db, "B", 2002))
    three.edit("rep", lambda db: _device(db, b, "B-dev", "10.8.1.7"))
    c = three.edit("cur", lambda db: _client(db, "C", 2003))
    taken = three.edit("cur", lambda db: _device(db, c, "C-dev", "10.8.1.7"))
    got = st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)
    assert LostRow(kind="orphan", table="devices", id=orphan, name="A-tab", owner="A") in got.lost
    assert LostRow(kind="conflict", table="devices", id=taken, name="C-dev", column="address",
                   value="10.8.1.7", owner="C") in got.lost


def test_a_profile_that_gave_way_by_its_account_comes_as_a_profile_row(st, three):
    """Профиль основы, заведённый после снимка под аккаунт, который на резерве занял
    свой профиль, — `conflict` таблицы профилей с его именем, без владельца."""
    d = three.edit("cur", lambda db: _client(db, "D", 2002))
    three.edit("rep", lambda db: _client(db, "B", 2002))
    got = st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)
    rows = [x for x in got.lost if x.table == "clients"]
    assert [(x.kind, x.id, x.name, x.owner) for x in rows] == [("conflict", d, "D", "")], got.lost


def test_a_peer_file_of_the_former_layout_is_refused_by_reason(st, three):
    three.sql("rep", "DROP TABLE st_ui")
    with pytest.raises(ApiError) as e:
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)
    assert e.value.name == "failed" and e.value.data == {"why": PEER_FORMER}


def test_a_column_without_a_rule_is_refused_by_reason_with_its_table(st, three):
    three.sql("cur", "ALTER TABLE clients ADD COLUMN zz_dummy TEXT")
    with pytest.raises(ApiError) as e:
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False, MergeMark(MARK, "7"))
    assert e.value.data == {"why": UNRULED, "table": "clients"}
    assert three.key(MARK) is None


def test_orphans_left_by_the_merge_roll_it_back_and_are_refused_by_reason(st, three, monkeypatch):
    monkeypatch.setattr(body, "_parent_present", lambda con, parent, pid: True)
    three.edit("cur", lambda db: db.delete_client(three.a))
    three.edit("rep", lambda db: _device(db, three.a, "A-tab", "10.8.1.9"))
    with pytest.raises(ApiError) as e:
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False, MergeMark(MARK, "7"))
    assert e.value.data["why"] == ORPHANS and "devices" in e.value.data["tables"]
    assert three.key(MARK) is None and three.sql("cur", "PRAGMA foreign_key_check") == []


def test_a_refusal_outside_the_contract_goes_as_it_is(st, three, monkeypatch):
    def bad(con):
        raise body.MergeError("DUMMY")
    monkeypatch.setattr(body, "_check_schema", bad)
    with pytest.raises(body.MergeError, match="DUMMY"):
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)


def test_the_body_keeps_its_words_and_carries_the_reason(three):
    """Текст отказа прежний (его ждут вызывающие прежнего слоя), причина — рядом."""
    three.sql("rep", "DROP TABLE st_ui")
    with pytest.raises(body.MergeError) as e:
        body.merge(dbnames, three.p["cur"], three.p["base"], three.p["rep"])
    assert str(e.value) == state.PEER_FORMER and e.value.why == PEER_FORMER


# ── пересчёт после слияния — портом прежнего слоя ────────────────────────────

def test_the_recheck_goes_through_the_old_layer_and_puts_no_drop_into_the_kernel(three, monkeypatch):
    from awgbot.domain.backup.mergeports import recheck
    from awgbot.infra import awg
    three.sql("cur", "UPDATE client_subscription SET period_end = '2020-01-01T00:00:00+03:00'")
    dropped = []
    real = awg.block_ip
    monkeypatch.setattr(awg, "block_ip", lambda ip: dropped.append(ip))
    mine = awg.block_ip
    out = recheck(three.p["cur"])
    assert out["expired"] == 1 and dropped == [], "пересчёт поставил DROP мимо restore"
    assert awg.block_ip is mine and mine is not real, "подмена DROP на время пересчёта не снята"
    assert three.sql("cur", "SELECT status FROM client_subscription WHERE client_id = ?", (three.a,)) == [("expired",)]
