"""Слияние модулем копий агента (`agent/backups/merge`, `merge_return`): прежние пути
частей — те же объекты модулей; соседей прежнего слоя тело получает от прежнего
пути теми же объектами (подмена атрибута соседа видна телу); резерв зовёт
слияние операцией модуля копий и через неё доходит до того же тела, видя подмену на нём; операция
`merge_return` сливает на месте, кладёт отметку той же транзакцией и отвечает
типами договора, отказы тела — причинами договора; пересчёт после слияния идёт
портом прежнего слоя и DROP в ядре не ставит.

Цена ошибки: вторая копия модуля на прежнем пути — подмена в тесте или на стенде
мимо тела, слияние в бою идёт по одной копии, а проверено по другой; сосед не
поставлен — слияние возврата падает на первом же обращении, когда пользователи
возвращаются с резерва; отметка не той же транзакцией — крах между ними сливает
реплику дважды (счётчики и архивы удваиваются).
"""
from __future__ import annotations

import importlib
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED, LostRow, MergeMark, MergeReport
from awgbot.agent.kernel import state
from awgbot.domain.backup.merge import reserve as old_reserve
from awgbot.infra.db import Database
from awgbot.proto.errors import ApiError
from tests.backupsstand import Stand

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("data", "files", "policy", "recheck", "report", "reserve")
MARK = "rsv_merged_gen"                                  # ключ резерва: эпизод слит


# ── прежние пути ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("part", PARTS)
def test_the_previous_path_of_each_part_is_the_same_module(part):
    new = importlib.import_module(f"awgbot.agent.backups.merge.{part}")
    assert importlib.import_module(f"awgbot.domain.backup.merge.{part}") is new
    assert getattr(importlib.import_module("awgbot.domain.backup.merge"), part) is new


def test_the_previous_package_gives_the_same_names():
    import awgbot.agent.backups.merge as new
    from awgbot.agent.backups.merge.report import build_report
    from awgbot.domain.backup import merge
    assert merge.run is new.run and merge.MergeError is new.MergeError
    assert merge.REPORT_NAME == new.REPORT_NAME and merge._finalize is new._finalize
    assert merge.build_report is build_report


def test_the_previous_paths_give_the_bodies_their_neighbours_as_the_same_objects():
    from awgbot.agent.blocks import ClientBlock, DeviceBlock
    from awgbot.common import config
    from awgbot.domain.backup import meta
    from awgbot.domain.backup.merge import data, policy, recheck
    from awgbot.domain.services.gateway_link import slotkeys
    from awgbot.util import dbnames, timeutil
    from awgbot.util.rsvpkg import bot as pkgbot
    import awgbot.agent.backups.merge as pkg
    assert pkg.config is config and pkg._meta is meta
    assert data.config is config and data.slotkeys is slotkeys
    assert (policy.OWN_ID, policy.REFS, policy.UNIQUE) == (dbnames.OWN_ID, dbnames.REFS, dbnames.UNIQUE)
    assert policy.OWN_ID is dbnames.OWN_ID and policy.REFS is dbnames.REFS and policy.UNIQUE is dbnames.UNIQUE
    assert old_reserve.timeutil is timeutil and old_reserve.GUEST_STATE is pkgbot.GUEST_STATE
    assert old_reserve.refs_from is dbnames.refs_from and old_reserve.ref_holds is dbnames.ref_holds
    assert old_reserve.rows_sql is dbnames.rows_sql
    assert recheck.config is config and recheck.timeutil is timeutil
    assert recheck.ClientBlock is ClientBlock and recheck.DeviceBlock is DeviceBlock and recheck.PASS is not None


def test_a_neighbour_imported_inside_a_function_is_read_at_the_moment_of_the_call(monkeypatch):
    """Слой базы и разбор конфигов AWG прежде импортировались внутри функций —
    подмена атрибута источника видна телу и после импорта прежнего пути."""
    from awgbot.domain.backup.merge import data, files
    from awgbot.infra import db as infra_db
    from awgbot.infra.awg import parsers

    class Other:
        @staticmethod
        def client_tgs(con):
            return {}

    monkeypatch.setattr(infra_db, "Database", Other)
    assert data.Database.client_tgs is Other.client_tgs
    monkeypatch.setattr(parsers, "_split_conf", lambda text: ("DUMMY", []))
    assert files.parsers._split_conf("") == ("DUMMY", [])


def test_the_body_imported_without_its_previous_path_has_no_neighbours_until_the_assembly():
    """Без прежнего пути у тела соседей нет — их ставит сборка модуля копий."""
    code = ("import awgbot.agent.backups.merge.reserve as r\n"
            "assert r.GUEST_STATE is None and r.timeutil is None\n"
            "from awgbot.domain.services import agentports_backups as a\n"
            "a.merge_neighbours()\n"
            "from awgbot.agent.backups.merge import policy as p\n"
            "assert r.GUEST_STATE and r.timeutil is not None and p.OWN_ID\n")
    got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr


def test_the_reserve_reaches_the_body_through_the_operation_and_sees_a_patch_there(st, monkeypatch):
    """Резерв зовёт операцию договора; операция берёт тело по имени в момент вызова —
    подмена слияния на прежнем пути (так делают тесты резерва) до него доходит."""
    from awgbot.agent.backups.merge import reserve as body
    from awgbot.agent.reserve.package import merge_ops
    import awgbot.domain.services.reserve.merge_ops  # noqa: F401 — прежний путь ставит телу резерва соседей
    assert old_reserve is body and not hasattr(merge_ops, "merge_mod"), "резерв держит сырое тело слияния"
    seen = []
    monkeypatch.setattr(old_reserve, "merge", lambda *a, **k: seen.append(k) or body.Report())
    st.bk.merge_return("c", "b", "r", True, MergeMark(MARK, "7"))
    assert seen == [{"no_delete": True, "mark": (MARK, "7")}]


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
    monkeypatch.setattr(old_reserve, "_merge_state", lambda con, rpt: (_ for _ in ()).throw(RuntimeError("DUMMY")))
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
    monkeypatch.setattr(old_reserve, "_parent_present", lambda con, parent, pid: True)
    three.edit("cur", lambda db: db.delete_client(three.a))
    three.edit("rep", lambda db: _device(db, three.a, "A-tab", "10.8.1.9"))
    with pytest.raises(ApiError) as e:
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False, MergeMark(MARK, "7"))
    assert e.value.data["why"] == ORPHANS and "devices" in e.value.data["tables"]
    assert three.key(MARK) is None and three.sql("cur", "PRAGMA foreign_key_check") == []


def test_a_refusal_outside_the_contract_goes_as_it_is(st, three, monkeypatch):
    def bad(con):
        raise old_reserve.MergeError("DUMMY")
    monkeypatch.setattr(old_reserve, "_check_schema", bad)
    with pytest.raises(old_reserve.MergeError, match="DUMMY"):
        st.bk.merge_return(three.p["cur"], three.p["base"], three.p["rep"], False)


def test_the_body_keeps_its_words_and_carries_the_reason(three):
    """Текст отказа прежний (его ждут вызывающие прежнего слоя), причина — рядом."""
    three.sql("rep", "DROP TABLE st_ui")
    with pytest.raises(old_reserve.MergeError) as e:
        old_reserve.merge(three.p["cur"], three.p["base"], three.p["rep"])
    assert str(e.value) == state.PEER_FORMER and e.value.why == PEER_FORMER


# ── пересчёт после слияния — портом прежнего слоя ────────────────────────────

def test_the_recheck_goes_through_the_old_layer_and_puts_no_drop_into_the_kernel(three, monkeypatch):
    from awgbot.domain.backup.merge.recheck import recheck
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
