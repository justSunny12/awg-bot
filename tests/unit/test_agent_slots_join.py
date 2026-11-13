"""Модуль сопряжения шлюза агента (`agent/slots/join`) с подставными соседями:
выпуск команды и его отказы, сессия и код, повтор после верного кода, предел
сессий, срок, вытеснение новой командой, отмена, такт, запись `gw_join_*`,
операции договора по проводу.

Цена ошибки: команда без карантина или без записи — шлюз на ключах токена без
возврата; чужое устройство в слоте — пир пользователя становится шлюзом
администратора; код, принятый после третьей ошибки или после срока, — перебор
кода; секреты повторному hello чужой машины с тем же токеном — постоянные ключи
слота у держателя токена; такт, не закрывающий застрявшее, — штамп карантина и
`.join-prev` навсегда; запись сопряжения как данные установки — лишний пакет
резерва на каждое касание.
"""
from __future__ import annotations

import json
from typing import Protocol

import pytest

from awgbot.agent.kernel import joinsas
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.slots.join import live
from awgbot.agent.slots.join._issue import JOIN_FLEET_BUSY
from awgbot.agent.slots.join.ops import Join, Ports
from awgbot.agent.slots.join.store import key as join_key
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Meta, Request
from awgbot.render.slots import gateways_full
from tests.slotsjoinstand import ADMIN, LINKS, T0, Dev, GwSide, Profile, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    live._LIVE.clear()
    stand = Stand(tmp_path / "join.db")
    yield stand
    stand.close()
    live._LIVE.clear()


def _why(e: pytest.ExceptionInfo) -> object:
    return getattr(e.value, "why", None)


def _modes(st: Stand) -> list[str]:
    return [c[1] for c in st.w.calls_of("link")]


def _accepted(st: Stand, slot: int = 1) -> GwSide:
    """Команда (если её ещё нет), сессия и верный код."""
    if not st.join.get(slot):
        st.join.issue()
    side, _ = st.connect(slot)
    res = st.join.code(slot, st.join.get(slot)["id"], joinsas.show(side.code))
    assert res["result"] == "ok", res
    return side


# ── выпуск ───────────────────────────────────────────────────────────────────

def test_a_new_slot_command_stages_the_link_under_quarantine_and_writes_the_record(st):
    res = st.join.issue()
    rec = res["state"]
    link_if, port, cidr = LINKS[1]
    assert {k: rec[k] for k in ("kind", "slot", "link_if", "port", "cidr", "device", "prev_device", "name",
                                "version", "kit", "sessions", "attempts", "endpoints", "hosts", "msg", "state")} == {
        "kind": "new", "slot": 1, "link_if": link_if, "port": port, "cidr": cidr, "device": "new", "prev_device": 0,
        "name": live.new_device_name(1), "version": "4.9.0", "kit": False, "sessions": 0, "attempts": 0,
        "endpoints": [], "hosts": {}, "msg": [], "state": "waiting"}
    assert rec["issued"] == st.clock.moment(T0) and len(rec["id"]) == 16
    assert rec["expires"] == st.clock.after(live.JOIN_TTL), "срок — час от выпуска"
    stage = st.w.calls_of("link")[0]
    assert stage[1] == "--join-stage" and stage[2]["JOIN_ID"] == rec["id"] and "JOIN_PREV" not in stage[2]
    assert ("firewall", True) in st.w.calls, "карантин линка — строгой перерисовкой сразу"
    assert not st.w.calls_of("channel_touch") and res["stale"] is None
    assert res["command"].endswith(f"--join {res['token']}") and res["token"].startswith("AWGJ1.")
    assert json.loads(st.raw(1) or "") == rec, "запись — та же, что в ответе"


def test_a_replacement_keeps_the_slot_and_saves_the_previous_keys(st):
    gw = st.slot(1)
    rec = st.join.issue(slot_id=1)["state"]
    assert (rec["kind"], rec["device"], rec["prev_device"], rec["name"]) == ("replace", "new", gw.device_id, "slot-1")
    assert st.w.calls_of("link")[0][2]["JOIN_PREV"] == "1"
    assert ("rekey_abort", 1) in st.w.calls and ("drop_policy", 1, "awglink") in st.w.calls
    assert st.w.calls_of("channel_touch"), "подсети слота уходят из документа соседей"


def test_again_takes_the_device_of_the_slot_and_names_the_previous_message(st):
    gw = st.slot(1)
    st.join.issue(slot_id=1)
    st.join.set_message(1, 7, 70)
    res = st.join.issue(slot_id=1, same=True)
    assert (res["state"]["kind"], res["state"]["device"]) == ("same", gw.device_id)
    assert res["stale"] == [7, 70], "сообщение прежней команды — «не актуально»"


def test_refusals_of_the_command(st):
    st.w.admin = None
    with pytest.raises(ServiceError) as e:
        st.join.issue()
    assert _why(e) == m.NO_ADMIN
    st.w.admin = Profile(ADMIN)
    st.w.fleet_running = True
    with pytest.raises(ServiceError) as e:
        st.join.issue()
    assert (str(e.value), _why(e)) == (JOIN_FLEET_BUSY, m.FLEET)
    with pytest.raises(ServiceError):
        st.join.peek_slot()
    st.w.fleet_running = False
    with pytest.raises(ServiceError) as e:
        st.join.issue(slot_id=2)
    assert _why(e) == m.NO_SLOT
    assert st.join.all() == [] and st.w.calls == [], "отказ до замка — ни записи, ни скрипта"


def test_slots_run_out(st):
    st.slot(1)
    st.conf = type(st.conf)(**{**st.conf.__dict__, "gateways_max": 1})
    with pytest.raises(ServiceError) as e:
        st.join.issue()
    assert (str(e.value), _why(e)) == (gateways_full(1, 1), m.LIMIT)


@pytest.mark.parametrize("dev, sub", [
    (Dev(90, ADMIN + 1, "чужое"), "foreign"),
    (Dev(91, ADMIN, "без ключа", private_key=None), "no_key"),
])
def test_a_device_that_cannot_be_a_gateway_is_refused(st, dev, sub):
    st.w.devs[dev.id] = dev
    with pytest.raises(ServiceError) as e:
        st.join.issue(device_id=dev.id)
    assert _why(e) == m.DEVICE and e.value.data["device"] == sub
    assert st.raw(1) is None


def test_a_device_of_another_slot_is_refused(st):
    gw = st.slot(1)
    with pytest.raises(ServiceError) as e:
        st.join.issue(device_id=gw.device_id)
    assert _why(e) == m.DEVICE and e.value.data["device"] == "busy"


def test_a_failed_stage_puts_the_link_back_and_writes_nothing(st):
    st.w.fail["--join-stage"] = "DUMMY: занято"
    with pytest.raises(ServiceError) as e:
        st.join.issue()
    assert _modes(st) == ["--join-stage", "--rekey"], "новый первый слот — новые случайные ключи"
    assert _why(e) == m.LINK and st.raw(1) is None


def test_no_quarantine_no_command(st):
    st.w.fw_refuse = "DUMMY: таблица"
    with pytest.raises(ServiceError) as e:
        st.join.issue()
    assert _why(e) == m.LINK and st.join.get(1) == {}
    assert _modes(st) == ["--join-stage", "--rekey"], "интерфейс под токен — прочь"


# ── сессия и код ─────────────────────────────────────────────────────────────

def test_a_code_before_the_gateway_connects_waits(st):
    jid = st.join.issue()["state"]["id"]
    assert st.join.wait(1, jid) == "wait"
    assert st.join.code(1, jid, "K7F-2QX")["result"] == "wait"
    assert st.join.code(1, jid, "?")["result"] == "format"


def test_the_session_and_the_right_code(st):
    jid = st.join.issue()["state"]["id"]
    side, res = st.connect(1)
    assert (res["event"], res["body"]["slot"], res["body"]["until"]) == ("connected", 1, st.join.get(1)["expires"])
    assert st.join.get(1)["state"] == "connected" and st.join.get(1)["endpoints"] == [st.w.peer]
    assert st.join.wait(1, jid) == "ask"
    assert st.join.code(1, jid, "not a code at all")["result"] == "format"
    assert st.join.get(1)["attempts"] == 0, "формат не тот — попытка не сгорает"
    got = st.join.code(1, jid, joinsas.show(side.code))
    rec = st.join.get(1)
    assert got["result"] == "ok" and rec["state"] == "accepted" and rec["accepted_at"] == st.clock.moment()
    made = rec["made"]
    assert rec["device"] == made and st.w.devs[made].name == live.new_device_name(1)
    assert ("slot_add", made, 1) in st.w.calls and ("rekey_stage", 1, "join") in st.w.calls


def test_three_wrong_codes_close_the_request(st):
    jid = st.join.issue()["state"]["id"]
    side, _ = st.connect(1)
    wrong = "000-000" if side.code != "000000" else "111-111"
    lefts = [st.join.code(1, jid, wrong) for _ in range(3)]
    assert [(r["result"], r["left"]) for r in lefts] == [("wrong", 2), ("wrong", 1), ("refused", 0)]
    rec = st.join.get(1)
    assert (rec["state"], rec["why"]) == ("closing", "code")
    assert st.join.code(1, jid, joinsas.show(side.code))["result"] == "gone", "после третьей ошибки код не принят"


def test_after_the_right_code_only_the_same_gateway_gets_a_session(st):
    side = _accepted(st)
    again = st.join.hello(1, side.hello())
    assert again["ok"] and again["accepted"] and again["body"]["accepted"] is True
    other = GwSide(side.join_id, 1)
    assert st.join.hello(1, other.hello()) == {"ok": False, "why": "gone"}


def test_sessions_per_token_have_a_ceiling(st):
    st.join.issue()
    for _ in range(live.MAX_SESSIONS):
        st.connect(1)
    assert st.join.hello(1, GwSide(st.join.get(1)["id"], 1).hello())["why"] == "sessions"


def test_the_term_runs_out(st):
    jid = st.join.issue()["state"]["id"]
    st.tick(live.JOIN_TTL)
    assert st.join.hello(1, GwSide(jid, 1).hello())["why"] == "expired"
    assert (st.join.get(1)["state"], st.join.get(1)["why"]) == ("closing", "expired")
    assert st.join.code(1, jid, "K7F-2QX")["result"] == "gone"


def test_a_new_command_displaces_the_session_of_the_old_one(st):
    st.slot(1)
    old = st.join.issue(slot_id=1)["state"]["id"]
    side, _ = st.connect(1)
    new = st.join.issue(slot_id=1)["state"]["id"]
    assert new != old and live.live(1) == {}, "сессия прежней команды больше ничего не значит"
    assert st.join.hello(1, side.hello())["why"] == "gone"
    assert st.join.code(1, new, joinsas.show(side.code))["result"] == "wait"


def test_cancel_before_and_after_the_code(st):
    jid = st.join.issue()["state"]["id"]
    got = st.join.cancel(1, jid)
    assert (got["state"], got["why"]) == ("closing", "cancel")
    st.join.save(1, {})
    st.join.issue()
    _accepted(st)
    assert st.join.cancel(1, st.join.get(1)["id"]) == {}, "код принят — не отменить"


# ── фиксация и итог ──────────────────────────────────────────────────────────

def test_the_committed_rekey_lifts_the_quarantine_and_the_agent_ends_the_pairing(st):
    _accepted(st)
    assert st.join.session_barred(1), "до фиксации обычная сессия слота закрыта"
    st.join.linked(1)
    rec = st.join.get(1)
    assert (rec["state"], rec["linked_at"]) == ("linked", st.clock.moment()) and live.live(1) == {}
    assert ("firewall", False) in st.w.calls and ("self_check",) in st.w.calls
    assert st.join.installed(1, "0" * 16) == {}, "чужой id — не тот итог"
    assert st.join.installed(1, rec["id"])["id"] == rec["id"] and st.raw(1) == ""


# ── такт ─────────────────────────────────────────────────────────────────────

def test_the_tick_closes_by_term_repeats_closing_and_drops_the_stuck(st):
    st.join.issue()
    st.tick(live.JOIN_TTL)
    assert [r["event"] for r in st.join.tick()] == ["expired"]
    assert [r["event"] for r in st.join.tick()] == ["expired"], "возврат не сделан — такт повторяет"


def test_the_tick_takes_an_accepted_pairing_back_after_an_hour(st):
    _accepted(st)
    st.tick(live.JOIN_TTL - 1)
    assert st.join.tick() == []
    st.tick(2)
    assert [r["event"] for r in st.join.tick()] == ["stuck"]
    assert (st.join.get(1)["state"], st.join.get(1)["why"]) == ("closing", "stuck")


def test_the_tick_drops_a_linked_pairing_without_an_end_after_a_day(st):
    _accepted(st)
    st.join.linked(1)
    st.tick(24 * 3600 + 1)
    assert [r["event"] for r in st.join.tick()] == ["stale"] and st.raw(1) == ""


def test_the_tick_goes_through_the_hook_of_the_previous_layer(st):
    st.join.issue()
    planted = {**st.join.get(1), "state": "closing", "why": "cancel"}

    class Hooks:
        def all(self):
            return [planted]

        def next_slot(self):
            return st.join.next_slot()

        def kit(self):
            return True

        def new_id(self):
            return "f" * 16
    hooked = Join(st.kernel, clock=st.clock, ports=Ports(**{**st.ports.__dict__, "hooks": Hooks()}))
    assert [r["event"] for r in hooked.tick()] == ["cancel"]
    assert hooked.issue(slot_id=None)["state"]["id"] == "f" * 16


# ── запись ───────────────────────────────────────────────────────────────────

def test_the_record_is_a_counter_written_once_and_emptied_to_a_blank(st):
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    st.join.save(2, {"id": "a" * 16, "slot": 2, "state": "waiting"})
    before = st.kernel.commits
    st.join.save(2, {"id": "a" * 16, "slot": 2, "state": "waiting"})
    assert st.kernel.commits == before, "то же значение не пишется"
    st.join.save(2, {})
    assert st.raw(2) == "" and st.join.get(2) == {} and kinds == [COUNTERS, COUNTERS]
    st.join.save(3, None)
    assert st.raw(3) == "", "пустая запись — пустая строка"
    assert join_key(5) == "gw_join_5"


def test_the_previous_layer_names_the_same_key(services):
    assert services._gwjoin_key(4) == join_key(4)


# ── провод ───────────────────────────────────────────────────────────────────

class _JoinApi(Protocol):
    join_issue = slots_api.Api.join_issue
    join_code = slots_api.Api.join_code
    join_cancel = slots_api.Api.join_cancel


def _wire(st: Stand):
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(st.kernel),
                   on_act=ActionLog(st.kernel).on_act, read_scope=st.kernel.snapshot)
    d.add("slots", _JoinApi, Join(st.kernel, clock=st.clock, ports=st.ports))
    seq = iter(range(1, 1000))

    def call(method: str, **params):
        n = next(seq)
        return d.handle(Session("bot"), Request(f"slots.{method}", params, Meta("telegram:1", idem=f"k{n}"), n))[0]
    return call


def test_the_contract_operations_answer_over_the_wire(st):
    call = _wire(st)
    a = call("join_issue", kind="new", slot=None, device=None, bot={"token": None})
    assert a.error is None and (a.result["slot"], a.result["kit"]) == (1, False)
    assert a.result["expires_at"] == st.join.get(1)["expires"] and a.result["join"] == st.join.get(1)["id"]
    jid = a.result["join"]
    got = call("join_code", slot=1, join=jid, code="K7F-2QX").result
    assert (got["result"], got["left"], got["revert"]) == ("wait", 3, "")
    side, _ = st.connect(1)
    assert call("join_code", slot=1, join=jid, code=joinsas.show(side.code)).result["result"] == "ok"
    refused = call("join_cancel", slot=1, join=jid)
    assert refused.error is not None and refused.error.data["why"] == m.JOINED


def test_the_contract_refuses_by_reason(st):
    call = _wire(st)
    st.w.fleet_running = True
    a = call("join_issue", kind="new", slot=None, device=None, bot={"token": None})
    assert a.error is not None and a.error.data["why"] == m.FLEET
    st.w.fleet_running = False
    a = call("join_issue", kind="replace", slot=None, device=None, bot={"token": None})
    assert a.error is not None and a.error.data["why"] == m.NO_SLOT
    st.w.fail["--join-stage"] = "DUMMY"
    a = call("join_issue", kind="new", slot=None, device=None, bot={"token": None})
    assert a.error is not None and (a.error.data["why"], a.error.data["detail"]) == (m.LINK, "DUMMY")
    st.w.fail.clear()
    jid = call("join_issue", kind="new", slot=None, device=None, bot={"token": None}).result["join"]
    assert call("join_cancel", slot=1, join=jid).error is None
    assert st.join.get(1) == {}, "закрывает сама операция: слушателя у стенда нет — возврат линка сразу"
