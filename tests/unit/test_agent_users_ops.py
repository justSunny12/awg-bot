"""Модуль профилей агента на его договоре: чтения, приглашение кодом
идентичности, удаление вместе с устройствами, профиль администратора и
держателя, маска причин, достройщик кода профиля.

Цена ошибки: профиль, активированный вторым приглашением, — два профиля у
одного человека; удалённый профиль при неснятом пире — доступ без записи, по
которой его найти; держатель, ставший владельцем, без своих устройств или с
чужим участником — человек без доступа; код, переживший отказ, — повтор
активации чужим аккаунтом.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import CODE_UNKNOWN, NO_ADMIN, TARGET_GONE
from awgbot.agent.users.model import ACTIVE, HAS_ACCESS, NO_PROFILE, SERVICE
from awgbot.agent.users.ops import ADMIN_NAME, DELETED, UPGRADED
from awgbot.proto.errors import ApiError
from tests.identstand import tg
from tests.usersstand import UsersStand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = UsersStand(tmp_path / "users.db")
    yield stand
    stand.close()


def _why(excinfo) -> object:
    return excinfo.value.data.get("why")


# ── чтение ───────────────────────────────────────────────────────────────────

def test_get_gives_the_profile_and_a_missing_one_is_refused(st):
    profile, _code = st.pending("Вера", 3)
    got = st.users.get(profile)
    assert (got.id, got.name, got.kind, got.state, got.device_limit) == (profile, "Вера", "owner", "pending", 3)
    assert got.participant is None and not got.admin and not got.service and got.blocked == []
    with pytest.raises(ApiError) as e:
        st.users.get(10 ** 6)
    assert e.value.name == "failed" and _why(e) == NO_PROFILE


def test_list_goes_by_number_without_the_service_profile_and_pages(st):
    ids = [st.pending(f"п{i}")[0] for i in range(3)]
    service = st.users.service()
    first = st.users.list(limit=2)
    assert [p.id for p in first.items] == ids[:2] and first.next == ids[1]
    rest = st.users.list(after=first.next, limit=2)
    assert [p.id for p in rest.items] == ids[2:] and rest.next is None
    assert service not in [p.id for p in st.users.list().items]


def test_the_service_profile_is_always_there(st):
    assert st.rows("SELECT is_service FROM clients WHERE id = ?", (st.users.service(),)) == [(1,)]


def test_of_participant_tells_own_and_held(st):
    assert st.users.of_participant(999) .own is None
    profile = st.user(500)
    pid = st.users.get(profile).participant
    assert (st.users.of_participant(pid).own, st.users.of_participant(pid).holder) == (profile, None)
    st.devices.add(40, owner=77, holder=profile)
    owned = st.users.of_participant(pid)
    assert (owned.own, owned.holder, owned.name) == (profile, profile, "Вера")
    hp, guest = st.holder(600)
    assert (st.users.of_participant(hp).own, st.users.of_participant(hp).holder) == (None, guest)


# ── приглашение ──────────────────────────────────────────────────────────────

def test_create_makes_a_pending_profile_with_one_live_code(st):
    profile, code = st.pending()
    assert code.startswith("C")
    assert st.rows("SELECT purpose, target_id FROM claims") == [("profile", profile)]


def test_invite_replaces_the_code_and_the_old_one_stops_working(st):
    profile, old = st.pending()
    new = st.users.invite(profile).code
    assert new != old and st.rows("SELECT COUNT(*) FROM claims") == [(1,)]
    with pytest.raises(ApiError) as e:
        st.claim(old, 500)
    assert _why(e) == CODE_UNKNOWN
    st.claim(new, 500)
    assert st.users.get(profile).state == "active"


def test_invite_of_an_active_or_missing_profile_is_refused(st):
    profile = st.user(500)
    with pytest.raises(ApiError) as e:
        st.users.invite(profile)
    assert _why(e) == ACTIVE
    with pytest.raises(ApiError) as e:
        st.users.invite(10 ** 6)
    assert _why(e) == NO_PROFILE


def test_limit_put_may_go_below_the_used_seats(st):
    profile = st.user(500, limit=3)
    st.devices.add(40, owner=profile)
    st.devices.add(41, owner=profile)
    assert st.users.limit_put(profile, 1).device_limit == 1
    assert st.devices.of_profile(profile) == [40, 41], "лишние устройства остаются"
    with pytest.raises(ApiError) as e:
        st.users.limit_put(10 ** 6, 1)
    assert _why(e) == NO_PROFILE


# ── достройщик кода профиля ──────────────────────────────────────────────────

def test_claiming_the_invite_activates_the_profile_for_the_participant(st):
    profile, code = st.pending()
    claimed = st.claim(code, 500)
    got = st.users.get(profile)
    assert got.state == "active" and got.participant == claimed.participant
    assert st.rows("SELECT COUNT(*) FROM claims") == [(0,)]


def test_a_participant_with_an_own_profile_cannot_take_a_second_one(st):
    st.user(500)
    second, code = st.pending("Ещё")
    with pytest.raises(ApiError) as e:
        st.claim(code, 500)
    assert _why(e) == HAS_ACCESS
    assert st.users.get(second).state == "pending"
    assert st.rows("SELECT COUNT(*) FROM claims WHERE target_id = ?", (second,)) == [(1,)], "код жив после отказа"


def test_a_code_of_a_gone_or_already_active_profile_opens_nothing(st):
    profile, code = st.pending()
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET activation_status = 'active' WHERE id = ?", (profile,))
    with pytest.raises(ApiError) as e:
        st.claim(code, 500)
    assert _why(e) == TARGET_GONE
    assert st.rows("SELECT COUNT(*) FROM participants") == [(0,)], "участник отказа не остаётся"
    gone, code2 = st.pending("Удалён")
    with st.kernel.tx():
        st.kernel.conn().execute("DELETE FROM clients WHERE id = ?", (gone,))
    with pytest.raises(ApiError) as e:
        st.claim(code2, 501)
    assert _why(e) == TARGET_GONE


def test_a_holder_becomes_the_owner_with_all_held_devices(st):
    hp, guest = st.holder(600)
    for d in (40, 41, 42):
        st.devices.add(d, owner=77, holder=guest)
    profile, code = st.pending("Пётр", 2)
    claimed = st.claim(code, 600)
    assert claimed.participant == hp, "участник держателя — тот же человек"
    assert st.devices.of_profile(profile) == [40, 41, 42], "все — его, сколько бы мест ни было"
    assert st.devices.held(guest) == [] and st.devices.of_profile(77) == []
    assert st.blocks.calls == [(40, profile), (41, profile), (42, profile)], "причины — по новому владельцу"
    assert st.profiles.routing == [(guest, profile)]
    assert st.profiles.dropped == [(guest, UPGRADED)]
    assert st.rows("SELECT who, close_reason FROM clients_histories WHERE client_id = ?", (guest,)) == [
        ("telegram:600", UPGRADED)]
    got = st.users.get(profile)
    assert got.participant == hp and got.state == "active"


def test_a_refused_upgrade_leaves_the_holder_and_the_code(st):
    _hp, guest = st.holder(600)
    st.devices.add(40, owner=77, holder=guest)
    profile, code = st.pending()

    def fail(device, target):
        raise ApiError("failed", {"why": "core"})
    st.devices.rehome = fail
    with pytest.raises(ApiError):
        st.claim(code, 600)
    assert st.users.get(guest).kind == "guest" and st.users.get(profile).state == "pending"
    assert st.rows("SELECT COUNT(*) FROM claims WHERE target_id = ?", (profile,)) == [(1,)]


# ── удаление ─────────────────────────────────────────────────────────────────

def test_remove_takes_devices_profile_code_and_participant(st):
    profile = st.user(500)
    pid = st.users.get(profile).participant
    st.devices.add(40, owner=profile, holder=70, name="Телефон")
    st.devices.add(41, owner=profile)
    res = st.users.remove(profile)
    assert res.done and res.kept == [] and [(g.device, g.holder) for g in res.gone] == [(40, 70), (41, None)]
    assert st.profiles.dropped == [(profile, DELETED)]
    assert st.rows("SELECT COUNT(*) FROM participants WHERE id = ?", (pid,)) == [(0,)]
    assert st.ident.of_binding("telegram", "500") is None


def test_remove_keeps_the_profile_while_a_device_is_still_in_the_core(st):
    profile = st.user(500)
    st.devices.add(40, owner=profile)
    st.devices.add(41, owner=profile)
    st.devices.stuck.add(40)
    res = st.users.remove(profile)
    assert not res.done and res.kept == [40] and [g.device for g in res.gone] == [41]
    assert st.users.get(profile).state == "active" and st.profiles.dropped == []


def test_remove_of_a_pending_profile_drops_its_live_code(st):
    profile, _code = st.pending()
    assert st.users.remove(profile).done
    assert st.rows("SELECT COUNT(*) FROM claims") == [(0,)]


def test_a_participant_with_a_role_outlives_the_profile(st):
    profile = st.user(900)
    pid = st.users.get(profile).participant
    st.ident.peer_admin_put([tg(900)])
    assert st.users.remove(profile).done
    assert st.ident.get(pid).roles == ["peer_admin"]


def test_the_service_and_the_admin_profile_are_not_removed(st):
    with pytest.raises(ApiError) as e:
        st.users.remove(st.users.service())
    assert _why(e) == SERVICE
    st.admin()
    admin = st.users.admin_ensure()
    with pytest.raises(ApiError) as e:
        st.users.remove(admin.id)
    assert _why(e) == SERVICE
    with pytest.raises(ApiError) as e:
        st.users.remove(10 ** 6)
    assert _why(e) == NO_PROFILE


# ── для модулей агента ───────────────────────────────────────────────────────

def test_admin_ensure_needs_an_admin_and_is_idempotent(st):
    with pytest.raises(ApiError) as e:
        st.users.admin_ensure()
    assert _why(e) == NO_ADMIN
    assert st.users.admin() is None
    pid = st.admin()
    first = st.users.admin_ensure()
    assert (first.name, first.device_limit, first.state, first.participant, first.admin) == (
        ADMIN_NAME, 0, "active", pid, True)
    assert st.users.admin_ensure().id == first.id and st.users.admin().id == first.id
    assert st.rows("SELECT COUNT(*) FROM claims") == [(0,)], "профилю администратора приглашение не выпускается"


def test_holder_ensure_makes_one_holder_and_a_user_holds_with_own_profile(st):
    hp, guest = st.holder(600, name="Пётр")
    again = st.users.holder_ensure(hp, "Другое имя")
    assert again.id == guest and again.kind == "guest" and again.state == "active" and again.name == "Пётр"
    profile = st.user(500)
    pid = st.users.get(profile).participant
    assert st.users.holder_ensure(pid, "x").id == profile


def test_mask_put_adds_and_drops_in_one_write(st):
    profile, _code = st.pending()
    assert st.users.mask_put(profile, ["admin_silent", "expiry"], []) == ["expiry", "admin_silent"]
    assert st.users.mask_put(profile, ["paused"], ["expiry"]) == ["admin_silent", "paused"]
    assert st.users.get(profile).blocked == ["admin_silent", "paused"]
    assert st.users.mask_put(10 ** 6, ["user"], []) == []
