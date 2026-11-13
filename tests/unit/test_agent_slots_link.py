"""Модули слотов сервера агента (`agent/slots/{link,mark,rekey,lanmap,peers,token}`) на
стенде подставных соседей: список слотов, пометка устройства по claim, снятие слота,
предпочтительный слот и подпись, переключение трафика, смена ключей линка, токен бота
шлюза, запись ключей состояния; операции договора по проводу.

Цена ошибки: снятый активный слот без переключения — трафик в мёртвый линк; claim,
принятый второй раз, — повтор чужого сообщения назначает шлюз; две стадии смены ключей
сразу — скрипт линка двумя режимами; токен бота сервера или чужого шлюза у слота —
два агента перехватывают апдейты друг у друга; ключ, едущий в реплику, записанный как
счётчик, — гостевой экземпляр не узнаёт активный слот.
"""
from __future__ import annotations

from typing import Protocol

import pytest

from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS, DATA
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.routing._active import RT_ACTIVE_KEY
from awgbot.agent.slots.link.store import slot_key
from awgbot.agent.slots.mark._remove import REMOVED_KEY
from awgbot.agent.slots.rekey._state import REKEY_KEY
from awgbot.agent.slots.token.ops import TOKEN_PUSH_KEY
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests import eventkit
from tests.slotslinkstand import ADMIN, SERVER_BOT, Dev, Stand

pytestmark = pytest.mark.unit

TOKEN_A = "222222222:DUMMY-token-of-gateway-bot-a"
TOKEN_B = "333333333:DUMMY-token-of-gateway-bot-b"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "slots.db")
    yield stand
    stand.close()


def _modes(st: Stand) -> list[str]:
    return [c[1] for c in st.w.calls_of("link")]


# ── список ───────────────────────────────────────────────────────────────────

def test_the_list_is_the_slots_with_their_link_and_channel(st):
    st.slot(1)
    st.slot(2, label="дача", lan_subnets=["192.168.1.0/24"])
    st.w.sessions.add(2)
    st.w.joins[2] = {"id": "a" * 16, "kind": "replace", "state": "connected", "expires": "2026-11-12T13:00:00+03:00",
                     "attempts": 1}
    one, two = st.link.list()
    assert (one.id, one.preferred, one.online, one.join) == (1, True, False, None)
    assert (two.id, two.label, two.lan_subnets, two.online) == (2, "дача", ["192.168.1.0/24"], True)
    assert two.join is not None and (two.join.stage, two.join.kind, two.join.left) == ("connected", "replace", 2)
    assert one.handshake_age == 30 and one.link_ok is True


def test_get_names_a_missing_slot_by_reason(st):
    st.slot(1)
    assert st.link.get(1).id == 1
    with pytest.raises(ApiError) as e:
        st.link.get(2)
    assert e.value.data["why"] == m.NO_SLOT


# ── пометка ──────────────────────────────────────────────────────────────────

def test_a_claim_marks_the_admin_device_of_the_slot_once(st):
    gw = st.slot(1)
    st.w.claims["T1"] = {"slot": 1, "nonce": "n1", "pub": st.w.devs[gw.device_id].public_key}
    got = st.mark.claim("T1")
    assert got["status"] == "already" and got["gateway"].id == 1
    with pytest.raises(ServiceError):
        st.mark.claim("T1")                              # то же сообщение второй раз — повтор
    st.w.claims["T2"] = {"slot": 1, "nonce": "n2", "pub": "DUMMY-UNKNOWN"}
    with pytest.raises(ServiceError):
        st.mark.claim("T2")                              # ключа аплинка нет среди устройств


def test_a_claim_without_slots_starts_the_first_slot_and_a_foreign_device_is_refused(st):
    st.w.devs[50] = Dev(50, ADMIN, "Pi", public_key="DUMMY-PUB-PI")
    st.w.devs[51] = Dev(51, ADMIN + 1, "Чужое", public_key="DUMMY-PUB-OTHER")
    st.w.claims["F"] = {"slot": 0, "nonce": "f", "pub": "DUMMY-PUB-OTHER"}
    with pytest.raises(ServiceError):
        st.mark.claim("F")                               # не профиль администратора
    st.w.claims["T"] = {"slot": 0, "nonce": "t", "pub": "DUMMY-PUB-PI"}
    got = st.mark.claim("T")
    assert got["status"] == "marked" and (got["gateway"].id, got["gateway"].link_if) == (1, "awglink")


def test_a_used_nonce_is_kept_among_the_last_fifty(st):
    for n in range(55):
        assert st.mark.nonce_seen(f"n{n}") is False
    assert st.mark.nonce_seen("n54") is True and st.mark.nonce_seen("n0") is False


# ── снятие, предпочтение, подпись ────────────────────────────────────────────

def test_removing_the_active_slot_moves_traffic_to_a_live_one_and_journals_it(st):
    st.slot(1)
    st.slot(2)
    st.slot(3)
    st.w.dead.add(2)
    st.link.store.put(RT_ACTIVE_KEY, "1")
    prev = st.mark.remove(1)
    assert prev.device == st.w.devs[10].id and prev.name == "NASPi" and prev.active
    assert st.raw(RT_ACTIVE_KEY) == "3", "трафик — на живой резерв, не на лежащий"
    assert ("switch_active", "awglink3") in st.w.calls
    journal = st.link.store.get_json(REMOVED_KEY, [])
    assert [(r["slot"], r["link_gw_pub"]) for r in journal] == [(1, "DUMMY-GW-awglink")]
    assert _modes(st)[-1] == "--rekey", "линк первого слота остаётся с новыми ключами"
    assert ("slot_keys_forget", 1) in st.w.calls and 1 not in st.w.gws


def test_removing_another_slot_takes_its_link_down_and_the_last_turns_routing_off(st):
    st.slot(1)
    st.slot(2)
    st.mark.remove(2)
    assert _modes(st)[-1] == "--rollback" and ("drop_slot_policy", 2, "awglink2") in st.w.calls
    assert "app.routing.enabled" not in st.w.settings
    st.mark.remove(1)
    assert st.w.settings["app.routing.enabled"] is False
    with pytest.raises(ApiError) as e:
        st.mark.remove(1)
    assert e.value.data["why"] == m.NO_SLOT


def test_prefer_and_label_by_contract(st):
    st.slot(1)
    st.slot(2)
    st.mark.prefer(2)
    assert [g.id for g in st.ports.rows.gateways()][0] == 2
    st.mark.prefer(None)
    assert not any(g.preferred for g in st.w.gws.values())
    st.mark.label(2, "  дача   у  реки ")
    assert st.w.gws[2].label == "дача у реки"
    st.mark.label(2, "—")
    assert st.w.gws[2].label == ""
    for call in (lambda: st.mark.prefer(5), lambda: st.mark.label(5, "x")):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.data["why"] == m.NO_SLOT


# ── переключение ─────────────────────────────────────────────────────────────

def test_a_manual_switch_to_a_dead_slot_holds_it(st):
    st.slot(1)
    st.slot(2)
    st.w.dead.add(2)
    st.link.switch(2, manual=True)
    assert st.raw(RT_ACTIVE_KEY) == "2" and st.raw("routing_manual_hold") == "2"
    st.link.switch(1, manual=False)
    assert st.raw("routing_switched_at") == st.clock.moment()


def test_a_busy_switch_lock_refuses_the_button(st):
    st.slot(1)
    st.slot(2)
    st.w.switch_wait = 0.01                              # сколько кнопка ждёт — говорит прежний слой
    st.w.switch_lock.acquire()
    try:
        with pytest.raises(ServiceError):
            st.link.switch(2, manual=True)
    finally:
        st.w.switch_lock.release()
    assert st.raw(RT_ACTIVE_KEY) is None


# ── смена ключей ─────────────────────────────────────────────────────────────

def test_the_rekey_stages_once_and_its_state_follows(st):
    st.slot(1)
    assert st.rekey.rekey_state(1) == m.Rekey(stage="", since=None)
    got = st.rekey.rekey(1)
    assert got.rekey.stage == "staged" and got.rekey.since == st.clock.moment() and got.sent is False
    assert _modes(st) == ["--rekey-stage"]
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(1)
    assert e.value.data["why"] == m.REKEY_ACTIVE
    st.rekey.go(1)
    assert st.rekey.rekey_state(1).stage == "going"


def test_rekey_refusals_by_reason(st):
    st.slot(1)
    st.slot(2)
    st.w.outdated.add(1)
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(1)
    assert e.value.data["why"] == m.OLD_AGENT
    st.w.fleet_running = True
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(2)
    assert e.value.data["why"] == m.FLEET
    st.w.fleet_running = False
    st.w.fail["--rekey-stage"] = "DUMMY-FAIL"
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(2)
    assert e.value.data["why"] == m.LINK and "DUMMY-FAIL" in e.value.data["detail"]
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(3)
    assert e.value.data["why"] == m.NO_SLOT


def test_an_expired_ask_is_dropped_and_queued_for_cancel(st):
    st.slot(1)
    st.rekey.stage(1)
    rid = st.rekey.state(1)["id"]
    st.tick(24 * 3600 + 60)
    cancel, notes = st.rekey.tick()
    assert cancel == [(1, rid)] and st.rekey.state(1) == {} and st.rekey.cancel_peek(1) == rid
    assert notes == [] and eventkit.said(st) == [(ev.evt_gateway_rekey_expired, "", "admin", 0)]


# ── токен бота шлюза ─────────────────────────────────────────────────────────

def test_a_gateway_token_is_put_and_marked_for_the_document(st):
    st.slot(1)
    st.token.bot_put(1, TOKEN_A)
    assert st.w.tokens[1] == TOKEN_A and st.token.pushed(1, TOKEN_A) and not st.token.pushed(1, TOKEN_B)
    assert st.raw(slot_key(TOKEN_PUSH_KEY, 1))


def test_the_server_bot_and_a_bot_of_another_slot_do_not_fit(st):
    st.slot(1)
    st.slot(2)
    st.w.tokens[2] = TOKEN_B
    for token, why in ((f"{SERVER_BOT}:DUMMY-another-token-of-the-server", "server"), (TOKEN_B, "taken"),
                       ("DUMMY-not-a-token-at-all-xxxxxxxx", "refused")):
        with pytest.raises(ApiError) as e:
            st.token.bot_put(1, token)
        assert (e.value.data["why"], e.value.data["bot"]) == (m.BOT, why), token
    assert 1 not in st.w.tokens
    with pytest.raises(ApiError) as e:
        st.token.bot_put(4, TOKEN_A)
    assert e.value.data["why"] == m.NO_SLOT


def test_the_bot_identity_is_kept_by_the_token_print(st):
    st.slot(1)
    st.w.tokens[1] = TOKEN_A
    assert st.token.identity_missing() == [1]
    st.token.set_identity(1, "gw_bot", "Шлюз")
    assert st.token.identity(1) == {"username": "gw_bot", "name": "Шлюз"} and st.token.identity_missing() == []
    st.w.tokens[1] = TOKEN_B
    assert st.token.identity(1) == {}, "токен сменился — прежний ответ Telegram не о нём"


# ── запись ───────────────────────────────────────────────────────────────────

def test_the_same_value_is_not_written_and_replicated_keys_are_data(st):
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    st.link.store.put(slot_key(REKEY_KEY, 2), '{"state": "staged"}')
    before = st.kernel.commits
    assert st.link.store.put(slot_key(REKEY_KEY, 2), '{"state": "staged"}') is False
    assert st.kernel.commits == before, "то же значение не пишется"
    st.link.store.put(RT_ACTIVE_KEY, "2")                # едет в реплику гостевому экземпляру
    assert kinds == [COUNTERS, DATA]


def test_the_previous_layer_names_the_same_slot_keys(services):
    from awgbot.agent.slots.link._drift import DRIFT_NOTIFIED_KEY
    from awgbot.agent.slots.link._ping import PING_KEY
    from awgbot.agent.slots.rekey._i1 import I1_KEY
    from awgbot.agent.slots.rekey._state import REKEY_CANCEL_KEY
    from awgbot.agent.slots.token.ops import BOT_ME_KEY
    names = (REKEY_KEY, REKEY_CANCEL_KEY, I1_KEY, DRIFT_NOTIFIED_KEY, BOT_ME_KEY, TOKEN_PUSH_KEY,
             "gw_link_port_hand", PING_KEY)
    assert services._gwlink_slot_keys(3) == tuple(slot_key(n, 3) for n in names)
    assert services._RT_ACTIVE_KEY == RT_ACTIVE_KEY and services._REMOVED_KEY == REMOVED_KEY


# ── провод ───────────────────────────────────────────────────────────────────

class _LinkApi(Protocol):
    list = slots_api.Api.list
    get = slots_api.Api.get


class _MarkApi(Protocol):
    remove = slots_api.Api.remove
    prefer = slots_api.Api.prefer
    label = slots_api.Api.label


class _RekeyApi(Protocol):
    rekey_state = slots_api.Api.rekey_state
    rekey = slots_api.Api.rekey


class _TokenApi(Protocol):
    bot_put = slots_api.Api.bot_put


def _wire(st: Stand):
    """Операции слотов по проводу: у каждого исполнителя — свой диспетчер со своей частью договора."""
    impl = {"list": st.link, "get": st.link, "remove": st.mark, "prefer": st.mark, "label": st.mark,
            "rekey_state": st.rekey, "rekey": st.rekey, "bot_put": st.token}
    disp = {}
    for proto, obj in ((_LinkApi, st.link), (_MarkApi, st.mark), (_RekeyApi, st.rekey), (_TokenApi, st.token)):
        one = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                         actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(st.kernel),
                         on_act=ActionLog(st.kernel).on_act, read_scope=st.kernel.snapshot)
        one.add("slots", proto, obj)
        disp[obj] = one
    seq = iter(range(1, 1000))

    def call(method: str, **params):
        n = next(seq)
        req = Request(f"slots.{method}", params, Meta("telegram:1", idem=f"k{n}"), n)
        return disp[impl[method]].handle(Session("bot"), req)[0]
    return call


def test_the_contract_operations_answer_over_the_wire(st):
    st.slot(1)
    st.slot(2)
    call = _wire(st)
    listed = call("list")
    assert listed.error is None and [s["id"] for s in listed.result] == [1, 2]
    assert call("get", slot=3).error.data["why"] == m.NO_SLOT
    assert call("prefer", slot=2).error is None and st.w.gws[2].preferred == 1
    assert call("label", slot=2, label="дача").error is None and st.w.gws[2].label == "дача"
    staged = call("rekey", slot=1)
    assert staged.error is None and staged.result["rekey"]["stage"] == "staged"
    assert call("rekey_state", slot=1).result["stage"] == "staged"
    assert call("bot_put", slot=2, token=TOKEN_A).error is None and st.w.tokens[2] == TOKEN_A
    removed = call("remove", slot=2)
    assert removed.error is None and removed.result["device"] == st.w.devs[11].id
