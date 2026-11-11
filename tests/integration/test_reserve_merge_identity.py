"""Слияние при возврате с резерва (domain/backup/merge/reserve.py) для
идентичности: участники, их роли, привязки Telegram и коды приглашений и
передачи устройств — на трёх настоящих базах (снимок, основа, реплика гостя).

Цена ошибки: приглашение, выпущенное на резерве, не дошло до основы — человек
с ссылкой в руках получает «код недействителен»; принятое на резерве
приглашение после возврата снова открыто — вторым его примет чужой; код,
перевыпущенный основой, пережил принятие на резерве — устройство, уже
переданное человеку, уходит третьему; участник резерва, переехавший под новый
номер, оставил привязку у чужого участника — профиль получает чужой Telegram;
`cli:root`, ключ API или код администратора основы приняты за «удалённые на
резерве» — основа после возврата без терминального администратора и без ключей.
"""
from __future__ import annotations

import hashlib

import pytest

from awgbot.infra.db import Database
from tests.integration import test_reserve_merge as tm
from tests.integration._identfile import code_alive, profile_of_tg, tg_of

pytestmark = pytest.mark.integration
trio = tm.trio
mk_client, mk_dev = tm.mk_client, tm.mk_dev

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"
PEER_ADMIN = 5001


def _sha(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _seed(db):
    """Снимок: «Аня» с устройством; «Ждёт» — с приглашением; устройство Ани ждёт передачи;
    пара с администратором второго сервера (не пользователь этого)."""
    a = mk_client(db, "Аня", 2001)
    da = mk_dev(db, a, "Телефон", "10.8.1.2")
    w = db.create_client("Ждёт", 1, _START, _FUTURE, "INV-DUMMY-wait")
    db.set_device_friend(da, friend_code="DUMMY-handover", friend_status="pending")
    db.reserve_peer_set(name="Beta", host="203.0.113.7", pair_if="awgpair", pair_port=47101, peer_port=0,
                        pair_cidr="10.99.98.0/30", listener=True, peer_admin_id=PEER_ADMIN)
    return {"a": a, "da": da, "w": w, "pa": db._connection().execute(
        "SELECT participant_id FROM clients WHERE id = ?", (a,)).fetchone()[0]}


def _host_rows(t, pid: int, where=("base", "cur")) -> None:
    """Идентичность этого хоста у участника: привязки root и ключа API, ключ, код администратора."""
    at = "2026-11-01T00:00:00+03:00"
    for which in where:
        t.sql(which, "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, 'cli', 'root', ?)",
              (pid, at))
        t.sql(which, "INSERT INTO identities (participant_id, provider, subject, created_at) "
                     "VALUES (?, 'apikey', 'k7f2a9c1', ?)", (pid, at))
        t.sql(which, "INSERT INTO api_keys (id, participant_id, sha256, created_at) VALUES ('k7f2a9c1', ?, 'DUMMY', ?)",
              (pid, at))
        t.sql(which, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                     "VALUES ('DUMMY-admin-sha', 'admin', 'add', ?, 'cli:root', ?)", (at, at))


def _host_counts(t) -> list[tuple]:
    return t.result("SELECT (SELECT COUNT(*) FROM identities WHERE provider = 'cli'), "
                    "(SELECT COUNT(*) FROM identities WHERE provider = 'apikey'), (SELECT COUNT(*) FROM api_keys), "
                    "(SELECT COUNT(*) FROM claims WHERE purpose = 'admin')")


# ── строки этого хоста ───────────────────────────────────────────────────────

@pytest.mark.parametrize("base_has", [True, False], ids=["base-is-a-copy-of-the-live-base", "base-is-the-replica"])
def test_host_identities_keys_and_the_admin_code_survive_the_merge(trio, base_has):
    """В реплике их нет никогда; в базе слияния — только когда снимка не было и её заменила
    копия живой базы. «Нет в реплике» для них не значит «удалено на резерве»."""
    t = trio(_seed)
    _host_rows(t, t.seeded["pa"], where=("base", "cur") if base_has else ("cur",))
    t.rep().update_client_fields(t.seeded["a"], name="Аня (резерв)")
    rpt = t.merge()
    assert _host_counts(t) == [(1, 1, 1, 1)], "строки этого хоста стёрты как «удалённые на резерве»"
    assert t.result("SELECT name FROM clients WHERE id = ?", (t.seeded["a"],)) == [("Аня (резерв)",)]
    assert not rpt.deleted.get("identities") and not rpt.deleted.get("claims") and not rpt.lost


def test_a_binding_of_the_reserve_that_took_the_number_of_a_host_binding_gets_its_own(trio):
    """Основа после снимка выпустила ключ API (привязка заняла следующий номер), резерв под тем же
    номером привязал человека: обе привязки живут, аккаунт человека — у его профиля."""
    t = trio(_seed)
    t.sql("cur", "INSERT INTO identities (participant_id, provider, subject, created_at) "
                 "VALUES (?, 'apikey', 'k7f2a9c1', '2026-11-01')", (t.seeded["pa"],))
    t.rep().activate_client(t.seeded["w"], 2500)
    taken = t.sql("cur", "SELECT id FROM identities WHERE provider = 'apikey'")
    assert taken == t.sql("rep", "SELECT id FROM identities WHERE subject = '2500'"), "условие теста: один номер"
    t.merge()
    assert tg_of(t.paths["cur"], t.seeded["w"]) == 2500
    assert t.result("SELECT provider FROM identities WHERE id = ?", taken[0]) == [("apikey",)], "привязка ключа затёрта"


def test_a_participant_removed_on_the_reserve_goes_with_its_host_bindings_and_keys(trio):
    """Профиль удалён на резерве — участник ушёл; его ключ API и привязки на основе уходят с ним
    (как при удалении профиля на самой основе), а не остаются строками без участника."""
    t = trio(_seed)
    _host_rows(t, t.seeded["pa"])
    t.rep().delete_client(t.seeded["a"])
    rpt = t.merge()
    assert t.result("SELECT COUNT(*) FROM participants WHERE id = ?", (t.seeded["pa"],)) == [(0,)]
    assert t.result("SELECT COUNT(*) FROM identities WHERE participant_id = ?", (t.seeded["pa"],)) == [(0,)]
    assert t.result("SELECT COUNT(*) FROM api_keys") == [(0,)]
    assert t.result("SELECT COUNT(*) FROM claims WHERE purpose = 'admin'") == [(1,)], "код администратора — не участника"
    assert not code_alive(t.paths["cur"], "holder", t.seeded["da"]), "код передачи пережил своё устройство"
    assert rpt.deleted["clients"] == 1


# ── приглашения и передача ──────────────────────────────────────────────────

def test_an_invite_issued_on_the_reserve_opens_the_profile_at_the_main(trio):
    t = trio(_seed)
    cid = t.rep().create_client("Вера", 1, _START, _FUTURE, "INV-DUMMY-vera")
    t.merge()
    main = Database(t.paths["cur"])
    try:
        got = main.get_client_by_invite("INV-DUMMY-vera")
        assert got is not None and (got.name, got.activation_status) == ("Вера", "pending"), \
            "приглашение, выпущенное на резерве, на основе недействительно"
        main.activate_client(got.id, 2600)
        assert main.get_client_by_tg(2600).id == got.id == cid
    finally:
        main.close()


def test_an_invite_used_on_the_reserve_is_spent_at_the_main_and_the_account_is_bound(trio):
    t = trio(_seed)
    t.rep().activate_client(t.seeded["w"], 2500)
    t.merge()
    assert t.result("SELECT activation_status FROM clients WHERE id = ?", (t.seeded["w"],)) == [("active",)]
    assert tg_of(t.paths["cur"], t.seeded["w"]) == 2500, "аккаунт, привязанный на резерве, не доехал"
    assert not code_alive(t.paths["cur"], "profile", t.seeded["w"]), "принятое приглашение на основе снова открыто"
    assert t.result("SELECT COUNT(*) FROM claims WHERE code_sha256 = ?", (_sha("INV-DUMMY-wait"),)) == [(0,)]


def test_a_code_reissued_by_the_main_does_not_outlive_its_acceptance_on_the_reserve(trio):
    """Основа после снимка перевыпустила приглашение и код передачи; на резерве прежние приняты.
    Решение резерва позже: коды основы гаснут — иначе принятое устройство уйдёт третьему."""
    t = trio(_seed)
    cur, rep = t.cur(), t.rep()
    cur.update_client_fields(t.seeded["w"], invite_code="INV-DUMMY-again")
    cur.set_device_friend(t.seeded["da"], friend_code="DUMMY-handover-again", friend_status="pending")
    rep.activate_client(t.seeded["w"], 2500)
    guest = rep.create_guest_client(2700, "Гость")
    rep.update_device_fields(t.seeded["da"], holder_client_id=guest)
    rep.set_device_friend(t.seeded["da"])
    t.merge()
    assert not code_alive(t.paths["cur"], "profile", t.seeded["w"]), "код основы пережил активацию на резерве"
    assert not code_alive(t.paths["cur"], "holder", t.seeded["da"]), "код основы пережил передачу на резерве"
    assert t.result("SELECT holder_client_id FROM devices WHERE id = ?", (t.seeded["da"],)) == \
        [(profile_of_tg(t.paths["cur"], 2700),)]


def test_a_code_reissued_on_both_sides_is_the_reserves_and_reissued_only_by_the_main_is_the_mains(trio):
    t = trio(_seed)
    cur, rep = t.cur(), t.rep()
    cur.update_client_fields(t.seeded["w"], invite_code="INV-DUMMY-main")
    rep.update_client_fields(t.seeded["w"], invite_code="INV-DUMMY-reserve")
    cur.set_device_friend(t.seeded["da"], friend_code="DUMMY-handover-main", friend_status="pending")
    rpt = t.merge()
    assert t.result("SELECT code_sha256 FROM claims WHERE purpose = 'profile' AND target_id = ?", (t.seeded["w"],)) == \
        [(_sha("INV-DUMMY-reserve"),)], "ею пользовались — действует код резерва"
    assert t.result("SELECT code_sha256 FROM claims WHERE purpose = 'holder' AND target_id = ?", (t.seeded["da"],)) == \
        [(_sha("DUMMY-handover-main"),)], "резерв код не трогал — перевыпуск основы остаётся"
    assert not rpt.lost, "погасший код основы — не потеря профиля или устройства"


def test_a_code_for_a_profile_the_main_removed_is_not_brought_back(trio):
    t = trio(_seed)
    t.cur().delete_client(t.seeded["w"])
    t.rep().update_client_fields(t.seeded["w"], invite_code="INV-DUMMY-reserve")
    t.merge()
    assert t.result("SELECT COUNT(*) FROM claims WHERE purpose = 'profile'") == [(0,)], "код профиля, которого нет"


# ── участники: новый номер, роли, администратор второго сервера ─────────────

def test_a_participant_moved_to_a_new_number_takes_its_binding_role_and_profile_along(trio):
    """Основа и резерв завели участников под одним номером. Участник резерва переезжает —
    вместе с привязкой Telegram, ролью и профилем; участник основы остаётся при своих."""
    t = trio(_seed)
    cur, rep = t.cur(), t.rep()
    cc = mk_client(cur, "Основа-новый", 2100)
    rc_ = mk_client(rep, "Резерв-новый", 2200)
    rep.reserve_peer_update(peer_admin_id=2200)               # роль — участнику, заведённому на резерве
    pid = lambda db, cid: db._connection().execute("SELECT participant_id FROM clients WHERE id = ?", (cid,)).fetchone()[0]
    assert pid(cur, cc) == pid(rep, rc_), "условие теста: участники получили один номер"
    shared = pid(cur, cc)
    rpt = t.merge()
    new_c = t.result("SELECT id FROM clients WHERE name = 'Резерв-новый'")[0][0]
    moved = t.result("SELECT participant_id FROM clients WHERE id = ?", (new_c,))[0][0]
    assert moved != shared and rpt.remapped["participants"] == 1
    assert t.result("SELECT participant_id FROM clients WHERE id = ?", (cc,)) == [(shared,)]
    assert t.result("SELECT participant_id, subject FROM identities WHERE provider = 'telegram' AND subject IN ('2100', '2200') "
                    "ORDER BY subject") == [(shared, "2100"), (moved, "2200")], "привязка осталась у чужого участника"
    assert t.result("SELECT participant_id FROM participant_roles WHERE role = 'peer_admin'") == [(moved,)], \
        "роль участника резерва досталась участнику основы с тем же номером"
    assert (tg_of(t.paths["cur"], cc), tg_of(t.paths["cur"], new_c)) == (2100, 2200)


def test_a_peer_admin_changed_at_the_main_while_away_stays_changed(trio):
    """Администратор второго сервера сменился, пока пользователи были у резерва: реплика несёт
    прежнего (с ним гость уехал). Слияние прежнего не возвращает и нового не снимает."""
    t = trio(_seed)
    t.cur().reserve_peer_update(peer_admin_id=5002)
    t.rep().update_client_fields(t.seeded["a"], name="Аня (резерв)")
    t.merge()
    main = Database(t.paths["cur"])
    try:
        assert main.reserve_peer_admin_id() == 5002
    finally:
        main.close()
    assert t.result("SELECT COUNT(*) FROM participant_roles WHERE role = 'peer_admin'") == [(1,)]
    assert t.result("SELECT COUNT(*) FROM identities WHERE subject = ?", (str(PEER_ADMIN),)) == [(0,)], \
        "прежний администратор второго сервера вернулся из реплики"


def test_the_same_account_bound_to_the_same_waiting_profile_on_both_sides_is_one_binding(trio):
    """Человек принял приглашение на основе в последние секунды, а потом ещё раз — у гостя,
    который этого не видел: профиль один, аккаунт один, никто не «потерян»."""
    t = trio(_seed)
    t.cur().activate_client(t.seeded["w"], 2500)
    t.rep().activate_client(t.seeded["w"], 2500)
    rpt = t.merge()
    assert tg_of(t.paths["cur"], t.seeded["w"]) == 2500 and not rpt.lost, rpt.lost
    assert t.result("SELECT COUNT(*) FROM identities WHERE subject = '2500'") == [(1,)]
    assert t.result("SELECT COUNT(*) FROM participants WHERE id NOT IN (SELECT participant_id FROM identities)") == \
        [(0,)], "участник основы без привязки и без профиля остался в базе"
    assert t.result("PRAGMA foreign_key_check") == []
