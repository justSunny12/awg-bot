"""Идентичность в журнале данных пары: участники, роли, привязки Telegram и коды
приглашений идут событиями держателя, как прежде шли поля профиля; привязки
`cli:root` и ключей API, ключи API и код администратора — этого хоста.

Мир — основа, резерв и гость на трёх базах (`_reserve_jrn_duo.Duo`): гость
держит эпоху, основа следует; и «хвост против новой эпохи» на двух базах
(`test_reserve_jrn_rebase.Fork`).

Цена ошибки: приглашение, выпущенное или принятое у гостя, не дошло до основы —
после возврата человек с рабочей ссылкой получает «код недействителен», а
принявший — «нет доступа»; событие второй стороны легло на `cli:root` или код
администратора — вторая сторона назначает администратора моего сервера; запрет
на строки этого хоста — сервер в отъезде не может выпустить ключ API; смена
администратора второго сервера, записанная следующим, — отказ записи роняет
приём `st`, а запись мимо журнала под номером, который гость отдаст новому
человеку, делает этого человека администратором второго сервера.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn.apply import Event
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_jrn_follow_pair as fp
from tests.integration import test_reserve_jrn_rebase as jr

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
duo = fp.duo
fork = jr.fork

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"
_AT = "2026-11-01T00:00:00+03:00"


def _one(db, sql: str, args=()):
    row = db._connection().execute(sql, args).fetchone()
    return row[0] if row else None


def _write(db, sql: str, args=()) -> None:
    with db._tx() as cur:
        cur.execute(sql, args)


def _host_rows(db, pid: int) -> None:
    """Идентичность этого хоста: привязки root и ключа API, ключ, код администратора."""
    _write(db, "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, 'cli', 'root', ?)",
           (pid, _AT))
    _write(db, "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, 'apikey', 'k7f2a9c1', ?)",
           (pid, _AT))
    _write(db, "INSERT INTO api_keys (id, participant_id, sha256, created_at) VALUES ('k7f2a9c1', ?, 'DUMMY', ?)", (pid, _AT))
    _write(db, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
               "VALUES ('DUMMY-admin-sha', 'admin', 'add', ?, 'cli:root', ?)", (_AT, _AT))


def _host_counts(db) -> tuple:
    return tuple(db._connection().execute(
        "SELECT (SELECT COUNT(*) FROM identities WHERE provider = 'cli'), "
        "(SELECT COUNT(*) FROM identities WHERE provider = 'apikey'), (SELECT COUNT(*) FROM api_keys), "
        "(SELECT COUNT(*) FROM claims WHERE purpose = 'admin')").fetchone())


# ── следование: гость держит эпоху ───────────────────────────────────────────

def test_an_invite_issued_at_the_guest_opens_the_profile_at_the_primary_after_the_return(duo):
    fp._ivan(duo)
    fp._away(duo)
    with duo.as_guest():
        made = duo.g.create_client("Вера", 1, "year", 0)
    fp._guest_round(duo)
    assert fp._diff(duo) == [], "база основы разошлась с базой гостя"
    got = duo.a.db.get_client_by_invite(made.invite_code)
    assert got is not None and (got.id, got.activation_status) == (made.client_id, "pending"), \
        "приглашение, выпущенное у гостя, до основы не дошло"
    duo.a.db.jrn_pass(holder="self", role="holder", why="тест: эпоха вернулась")
    res = duo.a.activate_client(made.invite_code, 7300)
    assert res.ok and duo.a.db.get_client_by_tg(7300).id == made.client_id


def test_an_invite_used_at_the_guest_is_spent_at_the_primary_and_the_account_is_bound(duo):
    """Приглашение выпущено основой до отъезда (уехало гостю репликой), принято у гостя: у
    основы оно погашено, профиль активен, аккаунт привязан — теми же событиями, без реплики."""
    fp._ivan(duo)
    made = duo.a.create_client("Вера", 1, "year", 0)
    duo.tick()
    duo.snapshot()
    fp._away(duo)
    with duo.as_guest():
        assert duo.g.activate_client(made.invite_code, 7300).ok, "гость не знает приглашения основы"
    msgs, _ = fp._guest_round(duo)
    assert [k for k, _ in msgs] == ["jev"], msgs
    vera = duo.a.db.get_client(made.client_id)
    assert (vera.activation_status, vera.tg_id) == ("active", 7300), "активация у гостя не дошла до основы"
    assert duo.a.db.get_client_by_invite(made.invite_code) is None
    assert _one(duo.a.db, "SELECT COUNT(*) FROM claims WHERE purpose = 'profile' AND target_id = ?",
                (made.client_id,)) == 0, "принятое у гостя приглашение у основы ещё открыто"
    assert fp._diff(duo) == []
    assert duo.a.rsv_get("rsv_out")["jrn_report"]["lost"] == [], "первая привязка принята за смену аккаунта"


def test_host_rows_written_while_away_do_not_block_the_holders_binding_and_stay(duo):
    """Основа в отъезде выпустила ключ API: его привязка заняла следующий номер. Гость под тем же
    номером привязал человека — привязка держателя ложится под своим номером (иначе её правки и
    удаление её не найдут), а местная уступает номер и остаётся."""
    cid, _did, _addr = fp._ivan(duo)
    made = duo.a.create_client("Вера", 1, "year", 0)
    duo.tick()
    duo.snapshot()
    fp._away(duo)
    pid = _one(duo.a.db, "SELECT participant_id FROM clients WHERE id = ?", (cid,))
    _host_rows(duo.a.db, pid)                                 # следующему не отказано: строки этого хоста
    taken = _one(duo.a.db, "SELECT id FROM identities WHERE provider = 'cli'")
    with duo.as_guest():
        assert duo.g.activate_client(made.invite_code, 7300).ok
        assert _one(duo.g.db, "SELECT id FROM identities WHERE subject = '7300'") == taken, "условие теста: один номер"
        assert _host_counts(duo.g.db) == (0, 0, 0, 0), "строки хоста основы уехали гостю"
    fp._guest_round(duo)
    assert _one(duo.a.db, "SELECT provider FROM identities WHERE id = ?", (taken,)) == "telegram"
    assert duo.a.db.get_client(made.client_id).tg_id == 7300
    assert _host_counts(duo.a.db) == (1, 1, 1, 1), "строка этого хоста пропала под событием держателя"
    with duo.as_guest():
        duo.g.db.set_tg_identity(made.client_id, "Вера К.", "vera_k")
    fp._guest_round(duo)
    assert duo.a.db.get_client(made.client_id).tg_name == "Вера К.", "правка привязки не нашла её под своим номером"


def test_a_changed_peer_admin_waits_for_the_epoch_and_then_rebinds_once(duo):
    """`st` второй стороны с новым администратором, пока решения этой базы пишет гость: роль —
    строки участника, решения; следующий их не пишет (и не падает). Эпоха вернулась — тот же
    `st` меняет роль, уведомление одно."""
    fp._ivan(duo)
    fp._away(duo)
    eventkit.take(duo.a)
    duo.st_b(admin_id=555)
    told = [e for e in eventkit.take(duo.a) if e.kind == ev.evt_reservePair_admin_changed]
    assert duo.a.reserve_peer_admin_id() == rc.PEER_ADMIN and not told
    duo.a.db.jrn_pass(holder="self", role="holder", why="тест: эпоха вернулась")
    duo.st_b(admin_id=555)
    assert duo.a.reserve_peer_admin_id() == 555 and duo.a.reserve_is_peer_admin(555)
    told = [e for e in eventkit.take(duo.a) if e.kind == ev.evt_reservePair_admin_changed]
    assert len(told) == 1, told
    assert _one(duo.a.db, "SELECT COUNT(*) FROM participant_roles WHERE role = 'peer_admin'") == 1


def test_removing_the_pair_while_following_drops_the_peer_admin_role(mv):
    """Пара снята словом второй стороны, пока мои пользователи у неё: роль её администратора —
    решение, но держателя у этой записи больше нет — она снимается, а не роняет удаление пары."""
    svc = mv.svc
    rm.go_away(svc)
    svc.reserve_epoch_sync()
    assert svc.reserve_following() and svc.reserve_peer_admin_id() == rc.PEER_ADMIN
    svc.reserve_unpair("peer")
    assert not svc.reserve_paired() and not svc.reserve_following()
    assert _one(svc.db, "SELECT COUNT(*) FROM participant_roles WHERE role = 'peer_admin'") == 0
    assert _one(svc.db, "SELECT COUNT(*) FROM identities WHERE subject = ?", (str(rc.PEER_ADMIN),)) == 0
    assert _one(svc.db, "SELECT applying FROM jrn_meta WHERE id = 1") == 0, "отметка применения осталась стоять"


# ── приём событий второй стороны ─────────────────────────────────────────────

def _ev(i: int, t: str, op: str, k: dict, c=None, o=None) -> Event:
    return Event(i, 1, t, op, k, c, o, _AT)


def test_an_event_of_the_peer_never_reaches_a_host_row(services, make_active_client):
    """Вторая сторона знает ключ журнала, но `cli:root` и код администратора — не её: событие,
    назвавшее такую строку образом, отвергается; назвавшее только её ключ — проходит мимо строки."""
    db = services.db
    ivan = make_active_client(name="Иван", tg_id=7100)
    pid = _one(db, "SELECT participant_id FROM clients WHERE id = ?", (ivan.id,))
    _host_rows(db, pid)
    cli = _one(db, "SELECT id FROM identities WHERE provider = 'cli'")
    row = {"participant_id": pid, "subject": "root", "label": "", "handle": "", "seen_at": None, "created_at": _AT}
    evs = [
        _ev(1, "identities", "I", {"id": 900}, {**row, "id": 900, "provider": "cli", "subject": "evil"}),
        _ev(2, "identities", "U", {"id": cli}, {**row, "provider": "telegram", "subject": "666"},
            {**row, "provider": "telegram"}),
        _ev(3, "identities", "D", {"id": cli}, None, {**row, "provider": "telegram"}),
        _ev(4, "identities", "U", {"id": cli}, {"label": "чужое"}, {"label": ""}),
        _ev(5, "claims", "D", {"code_sha256": "DUMMY-admin-sha"}, None,
            {"purpose": "profile", "target_id": ivan.id, "mode": "", "expires_at": None, "created_by": "", "created_at": _AT}),
        _ev(6, "claims", "I", {"code_sha256": "DUMMY-evil"},
            {"code_sha256": "DUMMY-evil", "purpose": "admin", "target_id": None, "mode": "replace", "expires_at": None,
             "created_by": "", "created_at": _AT}),
        _ev(7, "api_keys", "D", {"id": "k7f2a9c1"}, None, {"participant_id": pid}),
    ]
    res = db.jrn_apply(evs, sender=True)
    lost = {ev.i: why for ev, why in res.lost}
    assert set(lost) >= {1, 6, 7} and "не из общих" in lost[1] and "не из общих" in lost[6], lost
    assert _host_counts(db) == (1, 1, 1, 1), "событие второй стороны дотянулось до строки этого хоста"
    assert db._connection().execute("SELECT provider, subject, label FROM identities WHERE id = ?", (cli,)).fetchone()[:] \
        == ("cli", "root", "")
    assert _one(db, "SELECT COUNT(*) FROM identities WHERE subject IN ('evil', '666')") == 0
    assert _one(db, "SELECT COUNT(*) FROM claims WHERE purpose = 'admin'") == 1


# ── хвост против новой эпохи ─────────────────────────────────────────────────

def _waiting(db):
    seeded = jr._basic(db)
    seeded["w"] = db.create_client("Ждёт", 1, _START, _FUTURE, "INV-DUMMY-wait")
    return seeded


def test_an_activation_in_the_tail_arrives_with_its_participant_under_a_new_number(fork):
    """Хвост принял приглашение, а держатель тем временем завёл своего участника под тем же
    номером: участник хвоста переезжает, его привязка и профиль — за ним, код гаснет; строки
    хоста держателя нетронуты."""
    f = fork(_waiting)
    pid_a = _one(f.holder, "SELECT participant_id FROM clients WHERE id = ?", (f.seeded["a"],))
    _host_rows(f.holder, pid_a)
    hc = jr.mk_client(f.holder, "Резерв-новый", 2100)
    f.tail.activate_client(f.seeded["w"], 2500)
    same = _one(f.holder, "SELECT participant_id FROM clients WHERE id = ?", (hc,))
    assert same == _one(f.tail, "SELECT participant_id FROM clients WHERE id = ?", (f.seeded["w"],)), \
        "условие теста: участники получили один номер"
    rpt = f.rebase()
    assert rpt.disputed == [], rpt.disputed
    wait = f.holder.get_client(f.seeded["w"])
    assert (wait.activation_status, wait.tg_id) == ("active", 2500), "активация хвоста не перенесена"
    assert f.holder.get_client(hc).tg_id == 2100, "профиль держателя получил аккаунт хвоста"
    moved = _one(f.holder, "SELECT participant_id FROM clients WHERE id = ?", (f.seeded["w"],))
    assert moved != same and _one(f.holder, "SELECT participant_id FROM identities WHERE subject = '2500'") == moved
    assert f.holder.get_client_by_invite("INV-DUMMY-wait") is None
    assert _one(f.holder, "SELECT COUNT(*) FROM claims WHERE purpose = 'profile' AND target_id = ?", (f.seeded["w"],)) == 0
    assert _host_counts(f.holder) == (1, 1, 1, 1)
    born = [ev.t for ev in f.holder_events() if ev.op == "I"]
    assert "participants" in born and "identities" in born, "перенесённое не стало событиями новой эпохи"


def test_a_peer_admin_role_moved_in_the_tail_follows_the_participant(fork):
    """Роль в хвосте досталась участнику, которого хвост же и завёл: при переносе под новый номер
    роль идёт за ним, а не к участнику держателя с прежним номером."""
    def seed(db):
        seeded = _waiting(db)
        db.reserve_peer_set(name="Beta", host="203.0.113.7", pair_if="awgpair", pair_port=47101, peer_port=0,
                            pair_cidr="10.99.98.0/30", listener=True, peer_admin_id=rc.PEER_ADMIN)
        return seeded
    f = fork(seed)
    hc = jr.mk_client(f.holder, "Резерв-новый", 2100)
    f.tail.reserve_peer_update(peer_admin_id=5002)
    f.rebase()
    assert f.holder.reserve_peer_admin_id() == 5002
    holder_p = _one(f.holder, "SELECT participant_id FROM clients WHERE id = ?", (hc,))
    assert _one(f.holder, "SELECT participant_id FROM participant_roles WHERE role = 'peer_admin'") != holder_p, \
        "роль хвоста досталась участнику держателя с тем же номером"
    assert _one(f.holder, "SELECT COUNT(*) FROM participant_roles WHERE role = 'peer_admin'") == 1
