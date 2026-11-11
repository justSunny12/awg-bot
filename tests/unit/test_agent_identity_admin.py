"""Модуль идентичности агента: код администратора, назначение без кода, один
администратор.

Цена ошибки: код «первый» при назначенном администраторе — любой, кто увидел
код в терминале, становится вторым администратором; «добавить» с аккаунта
пользователя — его профиль остаётся без владельца; «заменить», снявший
терминал или ключи API, — сервер без root-доступа к агенту; второй участник с
ролью `admin` — события, пара и экраны написаны на одного; срок кода, который
не проверяется, — код из истории терминала годен навсегда.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.identity.model import ADMIN_CODE_S, TELEGRAM_MAX, Binding, BindingRef, Claimed
from awgbot.agent.identity.store import AdminTaken, Store
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, sha, tg

pytestmark = pytest.mark.unit

CODE = "A" + "k" * 11


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def _subjects(p) -> list[tuple[str, str]]:
    return [(b.provider, b.subject) for b in p.bindings]


def _admins(stand: Stand) -> int:
    return int(stand.kernel.conn().execute("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'").fetchone()[0])


# ── выпуск кода администратора ───────────────────────────────────────────────

def test_the_admin_code_lives_ten_minutes_and_its_letter_is_a(stand):
    issued = stand.ident.admin_code("first")
    assert issued.code[0] == "A" and len(issued.code) == 12
    assert issued.expires_at == stand.moment(stand.at + timedelta(seconds=ADMIN_CODE_S))
    assert stand.rows("SELECT code_sha256, purpose, target_id, mode, expires_at FROM claims") == [
        (sha(issued.code), "admin", None, "first", issued.expires_at)]


def test_a_new_admin_code_kills_the_previous_one(stand):
    old = stand.ident.admin_code("first").code
    new = stand.ident.admin_code("first").code
    assert stand.count("claims") == 1
    with pytest.raises(ApiError) as e:
        stand.ident.claim(old)
    assert _why(e) == ("failed", "code_unknown")
    assert stand.ident.claim(new).purpose == "admin"


def test_issuing_the_first_code_is_refused_once_the_admin_is_appointed(stand):
    stand.ident.admin_put([])                                        # без Telegram — ещё не назначен
    assert stand.ident.admin_code("first").code
    stand.ident.admin_put([tg(1)])
    with pytest.raises(ApiError) as e:
        stand.ident.admin_code("first")
    assert _why(e) == ("failed", "admin_exists")


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_add_and_replace_codes_need_an_appointed_admin(stand, mode):
    with pytest.raises(ApiError) as e:
        stand.ident.admin_code(mode)
    assert _why(e) == ("failed", "no_admin")
    stand.ident.admin_put([])
    with pytest.raises(ApiError) as e:
        stand.ident.admin_code(mode)
    assert _why(e) == ("failed", "no_admin")
    assert stand.count("claims") == 0
    stand.ident.admin_put([tg(1)])
    assert stand.ident.admin_code(mode).expires_at is not None


@pytest.mark.parametrize("shift, ok", [(ADMIN_CODE_S - 1, True), (ADMIN_CODE_S + 1, False)])
def test_the_admin_code_works_a_second_before_its_term_and_not_a_second_after(stand, shift, ok):
    code = stand.ident.admin_code("first").code
    stand.tick(shift)
    stand.actor = "telegram:1"
    if ok:
        assert stand.ident.claim(code).purpose == "admin"
        return
    with pytest.raises(ApiError) as e:
        stand.ident.claim(code)
    assert _why(e) == ("failed", "code_expired")
    assert stand.count("claims") == 0 and stand.count("participants") == 0   # гашение закоммичено, остального нет
    with pytest.raises(ApiError) as e:
        stand.ident.claim(code)
    assert _why(e) == ("failed", "code_unknown")


# ── три вида кода по состоянию администратора и аккаунта ─────────────────────

STATES = ("none", "no_telegram", "appointed")
ACCOUNTS = ("free", "admin", "other")

# (вид, состояние, аккаунт) → отказ `why` или «ok»; аккаунт администратора есть только у назначенного
EXPECT = {
    ("first", "none", "free"): "ok", ("first", "none", "other"): "bound_elsewhere",
    ("first", "no_telegram", "free"): "ok", ("first", "no_telegram", "other"): "bound_elsewhere",
    ("first", "appointed", "free"): "admin_exists", ("first", "appointed", "admin"): "admin_exists",
    ("first", "appointed", "other"): "admin_exists",
    ("add", "none", "free"): "no_admin", ("add", "none", "other"): "no_admin",
    ("add", "no_telegram", "free"): "no_admin", ("add", "no_telegram", "other"): "no_admin",
    ("add", "appointed", "free"): "ok", ("add", "appointed", "admin"): "same",
    ("add", "appointed", "other"): "bound_elsewhere",
    ("replace", "none", "free"): "no_admin", ("replace", "none", "other"): "no_admin",
    ("replace", "no_telegram", "free"): "no_admin", ("replace", "no_telegram", "other"): "no_admin",
    ("replace", "appointed", "free"): "ok", ("replace", "appointed", "admin"): "same",
    ("replace", "appointed", "other"): "bound_elsewhere",
}


def _prepare(stand: Stand, mode: str, state: str, account: str) -> tuple[int | None, int | None]:
    other = stand.user(700) if account == "other" else None
    admin = None
    if state != "none":
        admin = stand.ident.admin_put([tg(1, "Анна")] if state == "appointed" else []).id
    stand.plant_admin_code(CODE, mode)
    stand.actor = {"free": "telegram:500", "admin": "telegram:1", "other": "telegram:700"}[account]
    return admin, other


@pytest.mark.parametrize("mode, state, account", sorted(EXPECT))
def test_admin_code_by_mode_admin_state_and_account(stand, mode, state, account):
    admin, other = _prepare(stand, mode, state, account)
    before = stand.dump()
    want = EXPECT[(mode, state, account)]
    if want not in ("ok", "same"):
        with pytest.raises(ApiError) as e:
            stand.ident.claim(CODE)
        assert _why(e) == ("failed", want)
        if want == "bound_elsewhere":
            assert e.value.data["participant"] == other
        assert stand.dump() == before                                  # ничего не изменилось, код живой
        return
    got = stand.ident.claim(CODE)
    assert stand.count("claims") == 0
    now = stand.ident.admin()
    assert now is not None and now.id == got.participant and now.roles == ["admin"]
    assert got.purpose == "admin" and got.target is None
    if want == "same":
        assert got == Claimed(purpose="admin", participant=admin, fresh=False, target=None, dropped=[])
        assert {k: v for k, v in stand.dump().items() if k != "claims"} == \
            {k: v for k, v in before.items() if k != "claims"}
        return
    assert got.fresh is (state == "none")
    if state != "none":
        assert got.participant == admin
    tele = [s for p, s in _subjects(now) if p == "telegram"]
    if mode == "replace":
        assert tele == ["500"] and [(b.subject, b.label) for b in got.dropped] == [("1", "Анна")]
    else:
        assert tele == (["1", "500"] if state == "appointed" else ["500"]) and got.dropped == []
    assert ("cli", "root") in _subjects(now)


def test_replace_from_an_account_the_admin_already_has_leaves_only_that_account(stand):
    """«Заменить» с уже привязанного аккаунта — «оставить только его»: прочие снимаются."""
    admin = stand.ident.admin_put([tg(1, "Анна"), tg(2, "Анна, второй")]).id
    stand.plant_admin_code(CODE, "replace")
    stand.actor = "telegram:2"
    got = stand.ident.claim(CODE)
    assert got.participant == admin and got.fresh is False
    assert [(b.subject, b.label) for b in got.dropped] == [("1", "Анна")]
    now = stand.ident.admin()
    assert [s for p, s in _subjects(now) if p == "telegram"] == ["2"] and ("cli", "root") in _subjects(now)


def test_add_from_an_account_the_admin_already_has_changes_nothing(stand):
    stand.ident.admin_put([tg(1), tg(2)])
    stand.plant_admin_code(CODE, "add")
    stand.actor = "telegram:2"
    before = {k: v for k, v in stand.dump().items() if k != "claims"}
    assert stand.ident.claim(CODE).dropped == []
    assert {k: v for k, v in stand.dump().items() if k != "claims"} == before


@pytest.mark.parametrize("provider, subject", [("cli", "root"), ("apikey", "k7f2aa01")])
def test_the_peer_admin_is_named_by_telegram_accounts_only(stand, provider, subject):
    """Названный `cli:root` отдал бы роль администратора второго сервера здешнему root."""
    from awgbot.agent.identity.model import BindingRef
    stand.ident.admin_put([tg(1)])
    before = stand.dump()
    with pytest.raises(ApiError) as e:
        stand.ident.peer_admin_put([BindingRef(provider=provider, subject=subject, label="", handle="")])
    assert e.value.name == "invalid" and stand.dump() == before


def test_the_first_admin_takes_the_terminal_only_if_it_is_nobodys(stand):
    stand.user(700)
    with stand.kernel.tx():                                            # терминал уже у кого-то (данные со стороны)
        stand.kernel.conn().execute("INSERT INTO identities (participant_id, provider, subject, created_at) "
                                    "SELECT id, 'cli', 'root', ? FROM participants", (stand.moment(),))
    stand.plant_admin_code(CODE, "first")
    stand.actor = "telegram:500"
    got = stand.ident.claim(CODE)
    assert _subjects(stand.ident.get(got.participant)) == [("telegram", "500")]


def test_add_is_refused_when_the_admin_has_the_limit_of_telegram_bindings(stand):
    stand.ident.admin_put([tg(i) for i in range(1, TELEGRAM_MAX + 1)])
    stand.plant_admin_code(CODE, "add")
    stand.actor = "telegram:500"
    before = stand.dump()
    with pytest.raises(ApiError) as e:
        stand.ident.claim(CODE)
    assert _why(e) == ("failed", "bindings_full")
    assert stand.dump() == before
    stand.plant_admin_code("A" + "r" * 11, "replace")
    got = stand.ident.claim("A" + "r" * 11)
    assert len(got.dropped) == TELEGRAM_MAX


def test_replace_leaves_the_terminal_and_api_keys_and_returns_what_it_dropped(stand):
    admin = stand.ident.admin_put([tg(1, "Один", "one"), tg(2)]).id
    key = stand.ident.apikey_issue(admin).id
    stand.plant_admin_code(CODE, "replace")
    stand.actor = "telegram:500"
    got = stand.ident.claim(CODE)
    assert [(b.provider, b.subject, b.label, b.handle) for b in got.dropped] == [
        ("telegram", "1", "Один", "one"), ("telegram", "2", "", "")]
    assert all(isinstance(b, Binding) for b in got.dropped)
    assert _subjects(stand.ident.get(admin)) == [("cli", "root"), ("apikey", key), ("telegram", "500")]
    assert stand.ident.of_binding("telegram", "1") is None


# ── назначение без кода ──────────────────────────────────────────────────────

def test_admin_put_makes_the_admin_with_the_terminal_and_the_named_bindings(stand):
    p = stand.ident.admin_put([tg(1, "Анна", "anna")])
    assert p.roles == ["admin"] and _subjects(p) == [("cli", "root"), ("telegram", "1")]
    b = p.bindings[1]
    assert (b.label, b.handle, b.seen_at) == ("Анна", "anna", None)
    assert stand.ident.admin() == p


def test_admin_put_again_drops_other_telegram_and_keeps_terminal_keys_and_named(stand):
    admin = stand.ident.admin_put([tg(1), tg(2)]).id
    key = stand.ident.apikey_issue(admin).id
    p = stand.ident.admin_put([tg(2, "Новое имя"), tg(3), tg(3)])
    assert p.id == admin
    assert _subjects(p) == [("cli", "root"), ("telegram", "2"), ("apikey", key), ("telegram", "3")]
    assert p.bindings[1].label == ""                                   # прежняя привязка не переписана
    assert _admins(stand) == 1


def test_admin_put_with_no_bindings_leaves_an_admin_without_telegram(stand):
    stand.ident.admin_put([tg(1)])
    p = stand.ident.admin_put([])
    assert p.roles == ["admin"] and _subjects(p) == [("cli", "root")]
    with pytest.raises(ApiError) as e:
        stand.ident.admin_code("add")
    assert _why(e) == ("failed", "no_admin")


def test_admin_put_with_a_binding_of_another_participant_changes_nothing(stand):
    stand.ident.admin_put([tg(1)])
    other = stand.user(700)
    before = stand.dump()
    with pytest.raises(ApiError) as e:
        stand.ident.admin_put([tg(1), tg(700)])
    assert _why(e) == ("failed", "bound_elsewhere") and e.value.data["participant"] == other
    assert stand.dump() == before


def test_admin_put_over_the_limit_and_with_an_api_key_binding_is_refused(stand):
    with pytest.raises(ApiError) as e:
        stand.ident.admin_put([tg(i) for i in range(TELEGRAM_MAX + 1)])
    assert _why(e) == ("failed", "bindings_full")
    with pytest.raises(ApiError) as e:
        stand.ident.admin_put([BindingRef(provider="apikey", subject="abcd1234", label="", handle="")])
    assert e.value.name == "invalid"
    assert stand.count("participants") == 0


# ── один администратор ───────────────────────────────────────────────────────

def test_a_second_admin_role_is_never_granted(stand):
    first = stand.ident.admin_put([tg(1)]).id
    other = stand.user(700)
    stand.ident.peer_admin_put([tg(700)])
    stand.ident.admin_put([tg(2)])
    stand.plant_admin_code(CODE, "add")
    stand.actor = "telegram:3"
    stand.ident.claim(CODE)
    assert _admins(stand) == 1 and stand.ident.admin().id == first
    with pytest.raises(AdminTaken):
        with stand.kernel.tx():
            Store(stand.kernel).grant(other, "admin")
    assert _admins(stand) == 1
    with stand.kernel.tx():
        Store(stand.kernel).grant(first, "admin")                       # своя роль ещё раз — не вторая
    assert _admins(stand) == 1


# ── администратор второго сервера ────────────────────────────────────────────

def test_peer_admin_put_makes_a_participant_for_unknown_bindings(stand):
    p = stand.ident.peer_admin_put([tg(900, "Пётр")])
    assert p is not None and p.roles == ["peer_admin"] and _subjects(p) == [("telegram", "900")]
    assert stand.ident.peer_admin() == p


def test_the_role_goes_to_the_participant_of_the_profile_or_to_the_admin(stand):
    user = stand.user(700)
    p = stand.ident.peer_admin_put([tg(700), tg(701)])
    assert p.id == user and _subjects(p) == [("telegram", "700"), ("telegram", "701")]
    admin = stand.ident.admin_put([tg(1)]).id
    p = stand.ident.peer_admin_put([tg(1)])
    assert p.id == admin and p.roles == ["admin", "peer_admin"]
    assert stand.ident.get(user).roles == []                            # прежний носитель роль потерял


@pytest.mark.parametrize("profiled, stays", [(None, True), (lambda pid: True, True), (lambda pid: False, False)])
def test_the_former_peer_admin_without_roles_is_removed_only_when_known_to_have_no_profile(tmp_path, profiled, stays):
    s = Stand(tmp_path / "k.db", profiled=profiled)
    try:
        prev = s.ident.peer_admin_put([tg(900)]).id
        s.ident.peer_admin_put([tg(901)])
        assert (s.ident.of_binding("telegram", "900") is not None) is stays
        assert (s.rows("SELECT id FROM participants WHERE id = ?", (prev,)) != []) is stays
    finally:
        s.close()


def test_the_former_peer_admin_who_is_the_admin_keeps_the_admin_role(tmp_path):
    s = Stand(tmp_path / "k.db", profiled=lambda pid: False)
    try:
        admin = s.ident.admin_put([tg(1)]).id
        s.ident.peer_admin_put([tg(1)])
        assert s.ident.peer_admin_put([]) is None
        assert s.ident.peer_admin() is None and s.ident.get(admin).roles == ["admin"]
    finally:
        s.close()


def test_peer_admin_put_with_bindings_of_two_participants_or_over_the_limit_is_refused(stand):
    a, b = stand.user(700), stand.user(701, target=51)
    before = stand.dump()
    with pytest.raises(ApiError) as e:
        stand.ident.peer_admin_put([tg(700), tg(701)])
    assert _why(e) == ("failed", "bound_elsewhere") and e.value.data["participant"] == b
    with pytest.raises(ApiError) as e:
        stand.ident.peer_admin_put([tg(700)] + [tg(800 + i) for i in range(TELEGRAM_MAX)])
    assert _why(e) == ("failed", "bindings_full")
    assert stand.dump() == before and a != b


# ── привязки и участники ─────────────────────────────────────────────────────

def test_label_put_writes_the_name_and_the_moment_of_the_check(stand):
    pid = stand.user(700)
    stand.tick(30)
    assert stand.ident.label_put("telegram", "700", "Вера", "vera") is True
    [b] = stand.ident.get(pid).bindings
    assert (b.label, b.handle, b.seen_at) == ("Вера", "vera", stand.moment())
    assert stand.ident.label_put("telegram", "701", "x", "x") is False


def test_of_binding_and_get_for_the_unknown(stand):
    assert stand.ident.of_binding("telegram", "1") is None
    assert stand.ident.admin() is None and stand.ident.peer_admin() is None
    with pytest.raises(ApiError) as e:
        stand.ident.get(99)
    assert _why(e) == ("failed", "no_participant")


def test_participant_drop_keeps_a_participant_with_a_role(stand):
    admin = stand.ident.admin_put([tg(1)]).id
    peer = stand.ident.peer_admin_put([tg(900)]).id
    before = stand.dump()
    assert stand.ident.participant_drop(admin) is False
    assert stand.ident.participant_drop(peer) is False
    assert stand.ident.participant_drop(12345) is False
    assert stand.dump() == before


def test_participant_drop_takes_bindings_and_api_keys_revoked_too(stand):
    pid = stand.user(700)
    keep = stand.user(701, target=51)
    gone = stand.ident.apikey_issue(pid).id
    stand.ident.apikey_revoke(stand.ident.apikey_issue(pid).id)
    mine = stand.ident.apikey_issue(keep).id
    assert stand.ident.participant_drop(pid) is True
    assert stand.ident.of_binding("telegram", "700") is None
    assert stand.rows("SELECT id FROM api_keys") == [(mine,)] and gone != mine
    assert [k.participant for k in stand.ident.apikey_list()] == [keep]
    assert stand.count("participants") == 1
