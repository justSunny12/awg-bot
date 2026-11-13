"""Снятие ручных причин профиля — одно действие модуля блокировок: приостановка администратора,
причины профиля и причины устройств.

- идущую приостановку администратора (открытую и срочную) модуль снимает сам, операцией модуля
  подписок: один раз на всё действие, до первой снимаемой причины, словами администратора
  держателям и без слова владельцу; приостановку владельца и её отсутствие не трогает;
- снимается то из названного, что на профиле стоит, скрытая причина первой; ничего не стоит —
  ни записи, ни снятия приостановки, ни слов;
- о снятии скрытой причины не говорят, о снятии видимой — владельцу и держателям, у кого причин
  не осталось;
- записи — одной транзакцией, доступ в ядре открывается после её коммита: отказ посередине
  возвращает маску профиля и не открывает ни одного адреса;
- после отказа замка записи поток коммитит как прежде, а одиночное снятие причины открывает
  адрес сразу.

Цена ошибки: подписка, пошедшая у закрытого профиля (приостановка снята, а блокировка осталась);
открытый в ядре адрес при вернувшейся маске; держатель, которому о снятии приостановки сказали
дважды или не сказали вовсе; слово «разблокировано» тому, кто о блокировке не знал.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.proto.errors import ApiError
from tests.blocksstand import BlocksStand

pytestmark = pytest.mark.unit

BOTH = ["admin_silent", "admin_notified"]


@pytest.fixture
def st(tmp_path):
    stand = BlocksStand(tmp_path / "blocks.db")
    yield stand
    stand.close()


def _tells(blocked) -> list[tuple[int, str, str]]:
    return [(t.to, t.side, t.what) for t in blocked.tell]


def _drops(st) -> list[tuple[int, list[str]]]:
    """Снятия причин с устройств — по порядку записи."""
    return [(device, drop) for device, _add, drop in st.devices.writes if drop]


# ── приостановка администратора ──────────────────────────────────────────────

@pytest.mark.parametrize("days, mode", [(0, "admin_open"), (10, "admin_fixed")])
def test_the_admin_pause_is_lifted_once_by_the_subscription_before_the_first_reason(st, days, mode):
    st.blocks.profile_block(st.owner, "admin_silent", notify=False, pause=days)
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    assert st.pauses.running == {st.owner: mode}
    st.devices.writes.clear()
    at_resume: list[tuple[list[str], int]] = []
    resume = st.pauses.resume

    def watch(profile, by=None, owner=False, tell=True):
        at_resume.append((list(st.users.get(st.owner).blocked), len(_drops(st))))
        return resume(profile, by, owner, tell)
    st.pauses.resume = watch
    st.blocks.profile_unblock(st.owner, BOTH)
    # словами администратора держателям, владельцу — нет: ему скажет снятие блокировки
    assert st.pauses.resumed == [(st.owner, "admin", False, True)], "приостановка снята не один раз или не так"
    assert at_resume == [(["admin_silent", "admin_notified", "paused"], 0)], "приостановка снята не первой"
    assert st.pauses.running == {}


@pytest.mark.parametrize("mode", ["user", None])
def test_the_owners_pause_and_no_pause_are_left_alone(st, mode):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    if mode is not None:
        st.pauses.running[st.owner] = mode
    res = st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert st.pauses.resumed == [] and res.reasons == []
    assert st.pauses.running == ({} if mode is None else {st.owner: mode})


def test_a_pause_lifted_meanwhile_does_not_stop_the_unblock(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False, pause=0)
    st.pauses.refuse = ApiError("failed", {"why": "not_paused"})
    res = st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert "admin_notified" not in res.reasons and st.mask(40) == ["paused"]


def test_a_profile_without_a_subscription_is_unblocked_without_a_resume(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.pauses.get = lambda profile: (_ for _ in ()).throw(ApiError("failed", {"why": "no_profile"}))
    assert st.blocks.profile_unblock(st.owner, ["admin_notified"]).reasons == []
    assert st.pauses.resumed == []


# ── что снимается и кому говорят ─────────────────────────────────────────────

def test_both_reasons_go_in_one_action_hidden_first_and_the_words_are_of_the_visible_one(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.blocks.profile_block(st.owner, "admin_silent", notify=False)
    st.devices.writes.clear()
    res = st.blocks.profile_unblock(st.owner, ["admin_notified", "admin_silent"])      # порядок вызывающего не важен
    assert res.changed and res.reasons == []
    assert [drop for device, drop in _drops(st) if device == 40] == [["admin_silent"], ["admin_notified"]]
    assert _tells(res) == [(st.holder, "holder", "device_unblocked"), (st.owner, "owner", "profile_unblocked")]
    assert st.gate.closed == set()


def test_the_hidden_reason_alone_is_lifted_without_a_word(st):
    st.blocks.profile_block(st.owner, "admin_silent", notify=False)
    res = st.blocks.profile_unblock(st.owner, ["admin_silent"])
    assert res.changed and res.reasons == [] and res.tell == []
    assert st.gate.closed == set()


def test_a_reason_that_is_not_on_the_profile_changes_nothing_and_lifts_no_pause(st):
    st.blocks.profile_block(st.owner, "admin_silent", notify=False, pause=0)
    st.devices.writes.clear()
    st.gate.calls.clear()
    res = st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert not res.changed and res.tell == [] and res.reasons == ["admin_silent", "paused"]
    assert st.pauses.resumed == [] and st.devices.writes == [] and st.gate.calls == []
    assert st.blocks.profile_unblock(st.owner, []).changed is False


def test_a_missing_profile_is_refused(st):
    with pytest.raises(ApiError) as e:
        st.blocks.profile_unblock(10 ** 6, BOTH)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_profile")


# ── одна транзакция, ядро — после неё ────────────────────────────────────────

def test_the_core_is_opened_only_after_the_commit(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.gate.calls.clear()
    in_tx: list[bool] = []
    opened = st.gate.open

    def watch(address):
        in_tx.append(st.kernel.conn().in_transaction)
        return opened(address)
    st.gate.open = watch
    st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert in_tx == [False, False, False], "адрес открыт под замком записи"
    assert sorted(a for _op, a in st.gate.calls) == ["10.8.1.141", "10.8.1.40", "10.8.1.41"]


def test_a_refusal_in_the_middle_rolls_the_profile_back_and_opens_nothing(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False, pause=0)
    st.gate.calls.clear()
    put = st.devices.mask_put

    def flaky(device, add, drop):
        if device == 41 and "admin_notified" in drop:
            raise RuntimeError("DUMMY-refused")              # первое устройство уже снято, профиль — тоже
        return put(device, add, drop)
    st.devices.mask_put = flaky
    with pytest.raises(RuntimeError):
        st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert st.users.get(st.owner).blocked == ["admin_notified", "paused"], "маска профиля не вернулась"
    assert st.rows("SELECT COUNT(*) FROM client_block_histories") == [(0,)], "эпизод ушёл в историю"
    assert st.gate.calls == [], "ядро тронуто до коммита"
    # следующее действие того же потока — как обычно: откат не оставил его «внутри» составного
    st.devices.mask_put = put
    assert st.blocks.device_put(41, "user", True) and st.blocks.device_put(41, "user", False)


def test_a_refusal_of_the_resume_other_than_failed_stops_the_action_before_any_write(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False, pause=0)
    st.devices.writes.clear()
    st.pauses.refuse = ApiError("denied", {"why": "admin_pause"})
    with pytest.raises(ApiError) as e:
        st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert e.value.name == "denied"
    assert st.users.get(st.owner).blocked == ["admin_notified", "paused"] and st.devices.writes == []


def test_an_address_that_got_a_new_reason_meanwhile_stays_closed(st):
    """Пока шла транзакция, на устройство легла другая причина — после коммита адрес не открывается."""
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.gate.calls.clear()
    look = st.devices.look
    late: list[int] = []

    def relaid(device):
        if device == 40 and not st.kernel.conn().in_transaction and not late:
            late.append(device)
            st.devices.rows[40].mask |= 32                   # `user` — закрыл держатель
        return look(device)
    st.devices.look = relaid
    st.blocks.profile_unblock(st.owner, ["admin_notified"])
    assert ("open", "10.8.1.40") not in st.gate.calls
    assert ("open", "10.8.1.41") in st.gate.calls


def test_after_a_refused_write_lock_the_thread_commits_as_before(st):
    st.blocks.profile_block(st.owner, "admin_notified", notify=False)
    st.gate.calls.clear()
    other = sqlite3.connect(st.kernel.path)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            st.blocks.profile_unblock(st.owner, ["admin_notified"])
    finally:
        other.rollback()
        other.close()
    assert st.users.get(st.owner).blocked == ["admin_notified"] and st.gate.calls == []
    assert st.blocks.profile_unblock(st.owner, ["admin_notified"]).reasons == []
    assert st.users.get(st.owner).blocked == [], "запись после отказа замка не закоммичена"
    assert st.rows("SELECT COUNT(*) FROM client_block_histories") == [(1,)]
    # одиночное снятие причины после составного действия открывает адрес сразу, а не копит
    st.blocks.device_put(41, "user", True)
    st.gate.calls.clear()
    st.blocks.device_put(41, "user", False)
    assert ("open", "10.8.1.41") in st.gate.calls
