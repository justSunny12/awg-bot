"""Модуль блокировок агента на его договоре: причина и доступ в ядре, пара
переезда, ручные блокировки с перечнем «кому сказать», следствия на устройстве
после смены владельца.

Цена ошибки: доступ, открытый при оставшейся причине, — работающее
заблокированное устройство; второй пир пары, оставшийся открытым, — подаренный
доступ; ручная причина администратора, снятая пользователем, — обход блокировки;
слово не тому или самому нажавшему — шум и путаница, кто закрыл.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import OWNER
from awgbot.agent.blocks.model import ADMIN_PROFILE, GATEWAY, NO_DEVICE, NO_PROFILE, REASON, Tell
from awgbot.agent.blocks.ops import UNBLOCKED
from awgbot.proto.errors import ApiError
from tests.blocksstand import BlocksStand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = BlocksStand(tmp_path / "blocks.db")
    yield stand
    stand.close()


def _err(excinfo) -> tuple[str, object]:
    return excinfo.value.name, excinfo.value.data.get("why")


def _tells(blocked) -> list[tuple[int, str, str, str, int | None]]:
    return [(t.to, t.side, t.what, t.by, t.device) for t in blocked.tell]


# ── причина и доступ в ядре ──────────────────────────────────────────────────

def test_a_reason_closes_both_peers_of_the_pair_and_repeats_change_nothing(st):
    assert st.blocks.device_put(41, "expiry", True)
    assert st.mask(41) == ["expiry"] and st.mask(141) == ["expiry"]
    assert st.gate.closed == {"10.8.1.41", "10.8.1.141"}
    writes = len(st.devices.writes)
    assert not st.blocks.device_put(41, "expiry", True)
    assert len(st.devices.writes) == writes


def test_access_opens_only_when_the_last_reason_is_gone(st):
    st.blocks.device_put(40, "expiry", True)
    st.blocks.device_put(40, "user", True)
    assert st.blocks.device_put(40, "expiry", False)
    assert "10.8.1.40" in st.gate.closed and st.mask(40) == ["user"]
    assert st.blocks.device_put(40, "user", False)
    assert "10.8.1.40" not in st.gate.closed and st.mask(40) == []
    assert not st.blocks.device_put(40, "user", False), "снимать нечего"


def test_a_gateway_device_takes_no_reason_and_a_missing_one_nothing(st):
    assert not st.blocks.device_put(50, "expiry", True)
    assert st.mask(50) == [] and st.devices.writes == []
    assert not st.blocks.device_put(999, "expiry", True)


def test_a_refused_core_leaves_the_reason_written(st):
    st.gate.refuse = True
    assert st.blocks.device_put(40, "admin_silent", True)
    assert st.mask(40) == ["admin_silent"] and st.gate.calls == [("close", "10.8.1.40")]


def test_the_last_reason_of_a_profile_closes_the_episode_in_the_history(st):
    assert st.blocks.profile_put(st.owner, "expiry", True)
    assert not st.blocks.profile_put(st.owner, "expiry", True)
    st.blocks.profile_put(st.owner, "admin_silent", True)
    assert st.blocks.profile_put(st.owner, "expiry", False)
    assert st.rows("SELECT COUNT(*) FROM client_block_histories") == [(0,)], "причина ещё осталась"
    st.blocks.profile_put(st.owner, "admin_silent", False)
    assert st.rows("SELECT client_id, block_reason, close_reason FROM client_block_histories") == [
        (st.owner, 8, UNBLOCKED)]
    assert st.users.get(st.owner).blocked == []
    assert not st.blocks.profile_put(10 ** 6, "expiry", True)


# ── ручные: устройство ───────────────────────────────────────────────────────

def test_device_block_refusals(st):
    with pytest.raises(ApiError) as e:
        st.blocks.device_block(999, "user")
    assert _err(e) == ("failed", NO_DEVICE)
    with pytest.raises(ApiError) as e:
        st.blocks.device_block(50, "admin_silent")
    assert _err(e) == ("failed", GATEWAY)
    with pytest.raises(ApiError) as e:
        st.as_("owner").blocks.device_block(40, "admin_notified")
    assert _err(e) == ("denied", REASON)
    with pytest.raises(ApiError) as e:
        st.as_("holder").blocks.device_unblock(40, "admin_silent")
    assert _err(e) == ("denied", REASON)
    with pytest.raises(ApiError) as e:
        st.as_("stranger").blocks.device_block(40, "user")
    assert _err(e) == ("denied", OWNER)
    assert st.mask(40) == [], "отказ ничего не записал"


# кто закрыл → кому сказать (сам действующий в перечень не входит)
@pytest.mark.parametrize("who, reason, want", [
    ("admin", "admin_notified", [("owner", "admin"), ("holder", "admin")]),
    ("owner", "user", [("holder", "owner")]),
    ("holder", "user", [("owner", "holder")]),
])
def test_who_closed_and_whom_to_tell(st, who, reason, want):
    profile = {"owner": st.owner, "holder": st.holder}
    res = st.as_(who).blocks.device_block(40, reason)
    assert res.changed and res.reasons == [reason]
    assert _tells(res) == [(profile[side], side, "device_blocked", by, 40) for side, by in want]
    res = st.as_(who).blocks.device_unblock(40, reason)
    assert not res.reasons and _tells(res) == [(profile[side], side, "device_unblocked", by, 40) for side, by in want]


def test_an_admin_on_an_own_device_acts_as_the_owner_and_hears_nothing(st):
    res = st.as_("admin").blocks.device_block(60, "admin_silent")
    assert res.tell == [] and res.reasons == ["admin_silent"]


def test_nothing_is_told_without_notify_or_while_a_reason_is_left(st):
    assert st.as_("admin").blocks.device_block(40, "admin_silent", notify=False).tell == []
    st.blocks.device_block(40, "admin_notified")
    res = st.blocks.device_unblock(40, "admin_notified")
    assert res.reasons == ["admin_silent"] and res.tell == []


# ── ручные: профиль ──────────────────────────────────────────────────────────

def test_profile_block_refuses_the_admin_and_service_profile_and_a_missing_one(st):
    for profile in (st.admin_profile, st.users.service()):
        with pytest.raises(ApiError) as e:
            st.blocks.profile_block(profile, "admin_silent")
        assert _err(e) == ("failed", ADMIN_PROFILE)
    with pytest.raises(ApiError) as e:
        st.blocks.profile_block(10 ** 6, "admin_silent")
    assert _err(e) == ("failed", NO_PROFILE)


def test_profile_block_lays_the_reason_on_the_profile_and_every_device(st):
    res = st.blocks.profile_block(st.owner, "admin_notified")
    assert res.changed and res.reasons == ["admin_notified"]
    assert st.mask(40) == st.mask(41) == st.mask(141) == ["admin_notified"]
    assert _tells(res) == [(st.holder, "holder", "device_blocked", "admin", 40),
                           (st.owner, "owner", "profile_blocked", "admin", None)]
    assert st.blocks.profile_unblock(st.owner, "admin_notified", notify=False).tell == []
    assert st.blocks.profile_block(st.owner, "admin_silent", notify=False).tell == []


def test_the_pause_goes_before_the_devices_and_paused_lands_everywhere(st):
    seen: list[int] = []
    enter = st.pauses.enter

    def watch(profile, days):
        seen.append(len(st.devices.writes))
        enter(profile, days)
    st.pauses.enter = watch
    st.blocks.profile_block(st.owner, "admin_silent", notify=False, pause=0)
    assert st.pauses.entered == [(st.owner, 0)] and seen == [0], "приостановка — до разноса по устройствам"
    assert st.users.get(st.owner).blocked == ["admin_silent", "paused"]
    assert st.mask(40) == st.mask(141) == ["admin_silent", "paused"]


def test_profile_unblock_tells_the_closed_pause_always_and_the_rest_when_free(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    paused = Tell(to=st.holder, side="holder", what="device_unblocked", by="admin", device=40)
    st.pauses.leaving = [paused]
    res = st.blocks.profile_unblock(st.owner, "admin_notified", notify=False)
    assert res.tell == [paused] and st.pauses.left == [st.owner]
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.blocks.profile_block(st.owner, "admin_silent", notify=False)
    res = st.blocks.profile_unblock(st.owner, "admin_notified")
    assert res.reasons == ["admin_silent"] and res.tell == [], "причина осталась — говорить не о чем"
    res = st.blocks.profile_unblock(st.owner, "admin_silent")
    assert _tells(res) == [(st.holder, "holder", "device_unblocked", "admin", 40),
                           (st.owner, "owner", "profile_unblocked", "admin", None)]
    assert "10.8.1.40" not in st.gate.closed


# ── следствия на устройстве после смены владельца ────────────────────────────

def test_a_new_device_inherits_the_reasons_of_its_profile_and_nothing_is_taken_off(st):
    dev = st.devices.rows[40]
    dev.mask = 2 | 32                         # свои: трафик устройства, user
    st.users.mask_put(st.owner, ["admin_silent"], [])
    assert st.blocks.device_inherit(40) == ["traffic_device", "admin_silent", "user"]
    st.standing.expired.add(st.owner)
    st.standing.paused.add(st.owner)
    st.users.mask_put(st.owner, ["traffic_profile"], [])
    assert st.blocks.device_inherit(40) == ["expiry", "traffic_device", "traffic_profile", "admin_silent", "user",
                                            "paused"]
    st.standing.expired.discard(st.owner)
    assert "expiry" in st.blocks.device_inherit(40), "наследование сняло причину: оно только ставит"


def test_a_device_that_changed_its_owner_follows_his_subscription_only(st):
    """Держатель стал владельцем: истечение и приостановка — по новому владельцу; причина трафика
    профиля прежнего владельца остаётся до такта пределов, ручные блокировки нового владельца на
    перешедшее устройство не ложатся — как было до модуля."""
    dev = st.devices.rows[40]
    dev.mask = 1 | 2 | 4 | 32 | 64            # прежний: срок, трафик профиля, пауза; свои: трафик устройства, user
    st.users.mask_put(st.owner, ["admin_silent", "traffic_profile"], [])
    assert st.blocks.device_follow(40) == ["traffic_device", "traffic_profile", "user"]
    st.standing.expired.add(st.owner)
    st.standing.paused.add(st.owner)
    assert st.blocks.device_follow(40) == ["expiry", "traffic_device", "traffic_profile", "user", "paused"]
    assert st.blocks.device_follow(999) == []


def test_inherit_leaves_a_service_owned_or_missing_device_alone(st):
    st.devices.rows[70] = type(st.devices.rows[40])(st.users.service(), mask=1)
    assert st.blocks.device_inherit(70) == ["expiry"]
    assert st.blocks.device_inherit(999) == []
