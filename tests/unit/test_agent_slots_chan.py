"""Модуль канала конфигурации слотов агента (`agent/slots/chan` и части) с
подставными соседями: хранилище `st_slots`, сессия и снимок, документ и ответ
шлюза, копия настроек шлюза, свои списки, «SMB в туннеле» и резолвер
администратора, операции договора по проводу, переходник прежнего слоя.

Цена ошибки: запись того же значения — коммит на каждом такте канала; снимок
без проверки нумерации — картинка из двух разных сессий; поколение документа,
растущее без изменения, — повторная доставка на каждый hello; ответ человека
по одному разделу, стирающий остальные, — вопрос заново; уведомление об отказе
аплинка на каждый повтор ответа — шум администратору; копия настроек без
отметки времени сервера — «сохранено» по часам шлюза; канон своих списков с
новым поколением — шлюз примет сервер за переустановленный; файл записей,
пробуемый каждый такт после отказа, — перезапуск резолвера каждую минуту.
"""
from __future__ import annotations

import json
from typing import Protocol

import pytest

from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.slots.chan import live
from awgbot.agent.slots.chan.ops import Chan
from awgbot.common.gwchan import gwcfg, gwkeep, gwownlists
from awgbot.proto import events as ev
from tests import eventkit
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Meta, Request
from tests.slotschanstand import PUB, PUB2, T0, Stand
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "chan.db")
    yield stand
    stand.close()


# ── хранилище ────────────────────────────────────────────────────────────────

def test_the_store_writes_a_counter_once_and_reads_json_as_before(st):
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    assert st.chan.store.put("gwlink_seen_1", "x") is True
    before = st.kernel.commits
    assert st.chan.store.put("gwlink_seen_1", "x") is False and st.kernel.commits == before, "то же значение не пишется"
    st.chan.store.put("gwlink_seen_1", "")
    assert st.raw("gwlink_seen_1") == "" and kinds == [COUNTERS, COUNTERS]
    st.chan.store.put("gwlink_snap_1", "[1]")
    assert st.chan.store.json("gwlink_snap_1", {}) == {}, "другой тип — умолчание"
    st.chan.store.put("gwlink_snap_1", "мусор")
    got = st.chan.store.json("gwlink_snap_1", {})
    got["x"] = 1
    assert st.chan.store.json("gwlink_snap_1", {}) == {}, "умолчание — своя копия на вызов"
    assert live.key(live.SNAP, 3) == "gwlink_snap_3"


# ── сессия ───────────────────────────────────────────────────────────────────

def test_a_session_is_recorded_parsed_and_its_caps_outlive_it(st):
    st.slot(1)
    st.chan.session_opened(1, "v4.9.0  next", 2, ["cfg1", "keep1", "bad cap", "a,b"])
    assert st.raw("gwlink_session_1") == f"since={T0.isoformat()} agent=v4.9.0 next proto=2 caps=cfg1,keep1"
    assert st.chan.session(1) == {"since": T0.isoformat(), "agent": "v4.9.0", "proto": "2", "caps": ["cfg1", "keep1"]}
    assert (st.raw("gwlink_caps_1"), st.raw("gwlink_seen_1"), st.raw("gwlink_error_1")) == \
        ("cfg1,keep1", T0.isoformat(), "")
    st.chan.store.put("gwlink_snap_rev_1", "7")
    st.tick(60)
    st.chan.session_closed(1)
    assert st.chan.session(1) == {} and st.raw("gwlink_snap_rev_1") == ""
    assert st.raw("gwlink_seen_1") == st.chan.now_iso()
    assert st.chan.agent_caps(1) == ["cfg1", "keep1"], "возможности — из последнего hello"
    assert st.chan.agent_outdated(1) is False
    st.chan.session_opened(2, "v3.2.0", 1, [])
    assert st.chan.agent_outdated(2) is True, "на связь выходил, а cfg1 не знает"
    assert st.chan.agent_outdated(3) is False, "ещё не выходил на связь — не устаревший"


def test_seen_is_touched_only_with_a_session_and_a_fresh_handshake(st):
    st.slot(1)
    st.slot(2)
    st.chan.session_opened(1, "v4.9.0", 2, [])
    st.tick(600)
    st.chan.seen_touch([1, 2, 3])
    assert st.raw("gwlink_seen_1") == st.chan.now_iso()
    assert st.raw("gwlink_seen_2") is None, "без сессии время не трогается"


def test_a_session_error_keeps_its_moment(st):
    st.chan.note_error(1, "окно времени" * 40)
    raw = st.raw("gwlink_error_1") or ""
    assert raw.startswith(T0.isoformat() + " ") and len(raw.partition(" ")[2]) == 200


# ── снимок ───────────────────────────────────────────────────────────────────

def test_snapshot_full_then_delta_and_a_gap_asks_for_full(st):
    st.w.has.add("reserve_quorum_snapshot_in")
    assert st.chan.snapshot_in(1, {"agent_version": "v4.9.0", "ts": "1700000000"}, 1, True) is True
    assert st.chan.snapshot(1)["agent_version"] == "v4.9.0"
    assert (st.raw("gwlink_snap_rev_1"), st.raw("gwlink_snap_at_1"), st.raw("gwlink_snap_ts_1")) == \
        ("1", T0.isoformat(), "sent:1700000000")
    assert st.chan.snapshot_in(1, {"agent_version": "v4.9.1"}, 2, False) is True
    assert st.chan.snapshot(1)["agent_version"] == "v4.9.1"
    assert st.chan.snapshot_in(1, {"agent_version": "v5"}, 5, False) is False, "разрыв нумерации"
    assert st.chan.snapshot(1)["agent_version"] == "v4.9.1"
    assert [c[0] for c in st.w.calls] == ["quo", "quo"], "взгляд кворума — с каждым принятым снимком"
    st.tick(90)
    assert st.chan.snapshot_age(1) == 90, "возраст — по часам сервера от приёма"


def test_snapshot_skips_the_quorum_when_the_installation_has_no_pair(st):
    st.chan.snapshot_in(1, {"agent_version": "v4.9.0"}, 1, True)
    assert st.w.calls == []
    assert st.chan.snapshot_in(2, {"agent_version": "v4.9.0"}, 2, False) is False, "дельта без полного — разрыв"


def test_forget_clears_the_device_keys_of_the_slot(st):
    for k in ("gwcfg_gen_2", "gwcfg_hash_2", "gwcfg_ack_2", "gwlink_session_2", "gwlink_snap_2", "gwupd_2",
              "gwkeep_2", "gwcfg_gen_1"):
        st.chan.store.put(k, "1")
    st.chan.forget(2)
    assert [st.raw(k) for k in ("gwcfg_gen_2", "gwcfg_ack_2", "gwlink_session_2", "gwlink_snap_2", "gwupd_2")] == \
        [""] * 5
    assert (st.raw("gwkeep_2"), st.raw("gwcfg_gen_1")) == ("1", "1"), "копия настроек и чужой слот — на месте"


# ── документ ─────────────────────────────────────────────────────────────────

def test_the_generation_grows_only_when_the_document_changes(st):
    gw = st.slot(1)
    first = st.chan.cfg.doc(gw)
    assert first["gen"] == 1 and first["sections"]["server"] == {"name": "awg-srv"}
    assert first["sections"]["link"] is None and st.chan.cfg.link_error(1).startswith("исходный файл не прочитан")
    assert first["prints"] == gwcfg_prints(first["sections"])
    assert st.chan.cfg.doc(gw)["gen"] == 1, "тот же документ — то же поколение"
    st.w.hostname = "awg-other"
    assert st.chan.cfg.doc(gw)["gen"] == 2


def gwcfg_prints(sections):
    from awgbot.agent.slots.cfg import _desired
    return _desired.prints(sections)


def test_an_env_the_gateway_would_refuse_gives_no_document(st):
    gw = st.slot(1, lan=True, subnets=("not-a-subnet",))
    sections = st.chan.cfg.desired(gw)
    assert all(v is None for v in sections.values()) and set(sections) == set(gwcfg.SECTIONS)
    assert st.raw("gwcfg_env_err_1"), "причина — в карточке"
    gw.lan_subnets = []
    st.chan.cfg.desired(gw)
    assert st.raw("gwcfg_env_err_1") == ""


def test_due_waits_for_the_snapshot_and_keeps_held_sections(st):
    gw = st.slot(1)
    assert st.chan.cfg.due(gw) is None, "снимка с cfg нет — молчим"
    st.chan.snapshot_in(1, {"cfg": {"gen": 0}}, 1, True)
    doc = st.chan.cfg.due(gw)
    assert doc is not None and doc["gen"] == 1
    prints = st.chan.cfg.doc(gw)["prints"]
    st.chan.cfg.ack_in(1, gwcfg.ack_build(1, doc["hash"], wait={"server": prints["server"]}))
    held = st.chan.cfg.diff(gw, st.chan.cfg.doc(gw), {"gen": 0})
    assert "server" not in held and "env" in held, "ждёт человека — повторно не шлётся"


def test_a_human_answer_on_one_section_adds_to_the_saved_answer(st):
    st.chan.cfg.ack_in(1, gwcfg.ack_build(3, "ab" * 8, applied=["env"], wait={"mail": "cd" * 8}))
    got = st.chan.cfg.ack_in(1, gwcfg.ack_build(3, "ab" * 8, applied=["mail"]))
    assert got["applied"] == [s for s in gwcfg.SECTIONS if s in ("env", "mail")] and got["wait"] == {}
    assert got["at"] == T0.isoformat() and json.loads(st.raw("gwcfg_ack_1") or "{}")["applied"] == got["applied"]


def test_a_declined_uplink_is_told_once_per_print(st):
    st.slot(1)
    body = gwcfg.ack_build(2, "ab" * 8, declined={"uplink": "ef" * 8})
    _ack, notes = st.chan.cfg.ack_take(1, body)
    assert notes == [] and eventkit.taken(st) == [(ev.evt_gateway_uplink_declined, "", "admin", 0)]
    assert st.chan.cfg.ack_take(1, body)[1] == [] and eventkit.queued(st) == [], "тот же отказ — молча"
    _ack, notes = st.chan.cfg.ack_take(1, gwcfg.ack_build(3, "12" * 8, failed={"token": "<нет>"}))
    [told] = eventkit.take(st)
    assert notes == [] and (told.kind, told.fields["slot"]["id"], told.fields["reason"]) == (
        ev.evt_gateway_token_apply_failed, 1, "<нет>")


def test_the_channel_port_change_keeps_the_old_one_for_a_week(st):
    st.w.has.add("backup_event_mark")
    st.chan.cfg.channel_port_tick(8787)
    assert st.chan.cfg.channel_ports(8787) == [8787] and st.w.calls == []
    st.chan.cfg.channel_port_tick(9797)
    assert st.raw("gw_chport_prev") == f"8787|{T0.isoformat()}" and st.w.calls == [("backup", "chport", None)]
    assert st.chan.cfg.channel_ports(9797) == [9797, 8787]
    st.tick(live.CHPORT_PREV_DAYS * 86400)
    assert st.chan.cfg.channel_ports(9797) == [9797] and st.raw("gw_chport_prev") == ""


# ── копия настроек шлюза ─────────────────────────────────────────────────────

ITEMS = {"conf": {"quiet_hours.quiet_hours_enabled": True}}


def test_keep_answers_hello_by_what_it_holds(st):
    st.slot(1)
    assert st.chan.keep_hello(1, "", True, True) == ("keep_none", {})
    assert st.chan.keep_hello(1, "", False, False) == ("keep_ok", {"hash": ""})
    st.chan.session_opened(1, "v4.9.0", 2, ["keep1"])
    st.w.has.add("gwlink_session")
    digest = st.chan.keep_in(1, {"items": ITEMS, "at": "2026-11-12T11:00:00+03:00"})
    block = st.chan.keep(1)
    assert (block["hash"], block["got"], block["agent"], block["dev"]) == (digest, T0.isoformat(), "v4.9.0", PUB)
    assert block["items"] == gwkeep.clean(ITEMS)
    assert st.chan.keep_hello(1, digest, True, False) == ("keep_ok", {"hash": digest})
    st.w.devs[101].public_key = PUB2                     # в слоте другое устройство
    kind, body = st.chan.keep_hello(1, digest, True, False)
    assert (kind, body["why"]) == ("keep_back", "device") and st.chan.keep(1)["asked"] == "device"
    assert st.chan.keep_card(1, ["keep1"], online=True)["state"] == "asked"
    assert st.chan.keep_card(1, [], online=True) == {"state": "outdated", "at": ""}


def test_the_first_block_of_a_new_device_marks_a_backup(st):
    st.slot(1)
    st.w.has.add("backup_event_mark")
    st.chan.keep_in(1, {"items": ITEMS})
    assert st.w.calls == [], "самый первый блок слота — не событие"
    st.w.devs[101].public_key = PUB2
    st.chan.keep_in(1, {"items": ITEMS})
    assert st.w.calls == [("backup", "keep", 1)]
    assert st.chan.keep_same_device(1, PUB2) and not st.chan.keep_same_device(1, PUB)


# ── свои списки ──────────────────────────────────────────────────────────────

def test_the_canon_generation_is_made_once_and_kept(st):
    first = st.chan.own_canon()
    assert first["gen"] and first["ver"] == 0 and first["items"] == {}
    assert st.chan.own_canon()["gen"] == first["gen"], "поколение постоянно"


def test_own_list_events_merge_into_the_canon_and_the_card_follows(st):
    gw = st.slot(1, lan=True, subnets=("192.168.10.0/24",))
    st.chan.own_hello_in(1, True)
    events = [[1, "example.org", "vpn"], [2, "example.net", "ru"]]
    assert st.chan.own_in(1, "run1", events) is True
    canon = st.chan.own_canon()
    assert gwownlists.canon_items(canon) == {"example.org": "vpn", "example.net": "ru"}
    assert st.chan.own_upto(1) == ["run1", 2] and canon["items"]["example.org"] == ["vpn", 1, T0.isoformat()]
    assert st.chan.own_in(1, "run1", events) is False, "повтор того же run — пропуск"
    digest, body = st.chan.own_for(gw)
    assert body["hash"] == digest and body["upto"] == ["run1", 2]
    assert body["items"] == [["example.net", "ru"], ["example.org", "vpn"]]
    assert st.chan.own_card(gw)["state"] == "offline"
    st.chan.session_opened(1, "v4.9.0", 2, [])
    assert st.chan.own_card(gw)["state"] == "pending"
    st.chan.own_ack_in(1, {"ok": True, "hash": digest, "n": 1})
    assert st.chan.own_card(gw) == {"vpn": 1, "ru": 1, "state": "applied", "error": ""}
    gw.lan_mode = False
    assert st.chan.own_card(gw)["state"] == "off"


def test_a_hello_print_matching_the_canon_is_an_answer(st):
    st.chan.own_hello_ack(1, "ab" * 8)
    assert st.chan.own_ack(1)["hash"] == "ab" * 8
    before = st.kernel.commits
    st.chan.own_hello_ack(1, "ab" * 8)
    assert st.kernel.commits == before, "тот же отпечаток — без записи"


# ── «SMB в туннеле» и резолвер администратора ───────────────────────────────

def test_a_refused_records_file_is_not_retried_every_tick(st):
    st.slot(1, subnets=("192.168.10.0/24",))
    st.w.smb = True
    st.chan.session_opened(1, "v4.9.0", 2, [])
    st.chan.services_in(1, [{"t": "_smb._tcp", "n": "NAS", "h": "nas", "p": 445, "a": "192.168.10.5"}])
    st.w.dns_refuse = "DUMMY: нет места"
    assert st.chan.smb.sync() is False and st.chan.smb.sync() is False
    assert [c[0] for c in st.w.calls].count("records") == 1, "тот же файл после отказа — пауза"
    st.w.dns_refuse = ""
    assert st.chan.smb.sync(force=True) is True and st.raw(live.SMB_APPLIED)
    before = st.kernel.commits
    assert st.chan.smb.sync() is True and st.kernel.commits == before, "тот же файл — не ставится снова"


def test_the_admin_resolver_alarm_waits_a_second_silent_tick_and_arms_on_delivery(st):
    """Тревога и отбой — событиями очереди; «сказано» ставит и снимает действие после
    доставки из таблицы сборки сервера, не выпуск."""
    from types import SimpleNamespace

    from awgbot.agent import acks
    agent = SimpleNamespace(backups=None, chan=st.chan, health=None, fleet=None, firewall=None, reserve=None)
    acks.wire(st.events, acks.server(agent))   # type: ignore[arg-type]
    st.w.dns_alive = False
    assert st.chan.smb.dns_health_tick() == [] and ("silence", "1") in st.w.calls
    assert eventkit.queued(st.events) == [], "первый тик молчания — ещё не тревога"
    assert st.chan.smb.dns_health_tick() == []
    [down] = eventkit.queued(st.events)
    assert (down.kind, down.role, down.urgency, down.fields) == (
        ev.evt_dns_admin_resolver_down, "admin", "normal", {"address": "10.8.1.1"})
    assert st.raw(live.DNS_ALERT) is None, "сказано — только по факту доставки"
    assert eventkit.ack(st.events, down)
    assert st.raw(live.DNS_ALERT) == "1" and st.chan.smb.dns_health_tick() == []
    assert eventkit.queued(st.events) == [], "сказанное повторилось"
    st.w.dns_alive = True
    assert st.chan.smb.dns_health_tick() == [] and ("silence", "0") in st.w.calls
    [back] = eventkit.queued(st.events)
    assert (back.kind, back.fields) == (ev.evt_dns_admin_resolver_restored, {})
    assert st.raw(live.DNS_ALERT) == "1", "отбой снят до доставки"
    assert eventkit.ack(st.events, back) and st.raw(live.DNS_ALERT) == "0"
    assert st.chan.smb.dns_health_tick() == [] and eventkit.queued(st.events) == []


def test_an_undelivered_admin_resolver_alarm_waits_once_in_the_queue(st):
    """Канал не донёс тревогу — следующий тик выпускает её снова (отметки «сказано» нет), а
    в очереди она одна: свежая вместо ждущей той же нити."""
    st.w.dns_alive = False
    st.chan.smb.dns_health_tick()
    st.chan.smb.dns_health_tick()
    [down] = eventkit.queued(st.events)
    assert eventkit.ack(st.events, down, "failed_network")
    st.chan.smb.dns_health_tick()
    assert [e.kind for e in eventkit.queued(st.events)] == [ev.evt_dns_admin_resolver_down]
    assert st.raw(live.DNS_ALERT) is None


def test_the_silence_mark_is_written_only_on_change(st):
    for _ in range(3):
        st.chan.smb.dns_health_tick()
    assert [c for c in st.w.calls if c[0] == "silence"] == [], "резолвер отвечает — отметка не пишется"


# ── договор ──────────────────────────────────────────────────────────────────

class _ChanApi(Protocol):
    channel = slots_api.Api.channel
    smb_tunnel_put = slots_api.Api.smb_tunnel_put


def _wire(st: Stand, chan: Chan):
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(st.kernel),
                   on_act=ActionLog(st.kernel).on_act, read_scope=st.kernel.snapshot)
    d.add("slots", _ChanApi, chan)
    seq = iter(range(1, 1000))

    def call(method: str, **params):
        n = next(seq)
        return d.handle(Session("bot"), Request(f"slots.{method}", params, Meta("telegram:1", idem=f"k{n}"), n))[0]
    return call


def test_the_channel_state_answers_over_the_wire(st):
    call = _wire(st, st.chan)
    missing = call("channel", slot=1)
    assert missing.error is not None and missing.error.data == {"why": m.NO_SLOT}, "слота нет — не пустой ответ"
    st.slot(1)
    empty = call("channel", slot=1)
    assert empty.error is None and empty.result["since"] is None and empty.result["ack"] is None
    st.chan.session_opened(1, "v4.9.0", 2, ["cfg1", "keep1"])
    st.chan.snapshot_in(1, {"agent_bot": {"username": "DUMMY_gw_bot", "name": "Шлюз"}}, 1, True)
    st.chan.cfg.ack_in(1, gwcfg.ack_build(4, "ab" * 8, applied=["env"], failed={"mail": "DUMMY"}))
    st.chan.note_error(1, "DUMMY")
    st.tick(30)
    got = call("channel", slot=1).result
    assert (got["since"], got["agent"], got["proto"], got["caps"], got["snapshot_age"]) == \
        (T0.isoformat(), "v4.9.0", 2, ["cfg1", "keep1"], 30)
    assert got["adapters"] == [{"p": "telegram", "handle": "DUMMY_gw_bot", "name": "Шлюз"}]
    assert (got["ack"]["gen"], got["ack"]["applied"], got["ack"]["failed"]) == \
        (4, ["env"], [{"section": "mail", "why": "DUMMY"}])
    assert got["error"] == f"{T0.isoformat()} DUMMY"


def test_the_smb_toggle_refuses_by_reason(st):
    call = _wire(st, st.chan)
    st.w.filter_on = False
    a = call("smb_tunnel_put", on=True)
    assert a.error is not None and (a.error.data["why"], a.error.data["smb"]) == (m.SMB, "filter")
    assert st.w.smb is False, "отказ — тумблер не тронут"
    st.w.filter_on = True
    assert call("smb_tunnel_put", on=True).result is True and st.w.smb is True


# ── переходник прежнего слоя ─────────────────────────────────────────────────

def test_the_previous_layer_answers_through_the_module(services):
    assert isinstance(services.agent.chan, Chan)
    services.gwlink_session_opened(1, "v4.9.0", 2, ["cfg1"])
    assert services.gwlink_session(1) == services.agent.chan.session(1) and services.gwlink_session(1)["caps"] == ["cfg1"]
    services.gwlink_own_hello_in(1, False)
    assert services.db.get_state("gwlink_own_cap_1") == "0"


def test_the_previous_layer_hooks_reach_the_module(services, monkeypatch):
    """Подмена прежнего метода на экземпляре доходит до тела модуля, прежний метод
    зовёт тело напрямую."""
    monkeypatch.setattr(services, "gwlink_session", lambda slot: {"agent": "DUMMY", "caps": ["keep1"]})
    assert services.gwlink_agent_caps(1) == ["keep1"]


def test_a_mixin_without_an_agent_runs_over_its_own_base(tmp_path):
    from awgbot.domain.services.gwchannel.own import OwnListsMixin

    class Db:
        def __init__(self):
            self.state: dict[str, str] = {}

        def get_state(self, key):
            return self.state.get(key)

        def set_state(self, key, value):
            self.state[key] = value

        def get_state_json(self, key, default):
            try:
                data = json.loads(self.state.get(key) or "null")
            except ValueError:
                data = None
            return data if isinstance(data, type(default)) else type(default)(default)

        def transaction(self):
            import contextlib
            return contextlib.nullcontext()

    obj = type("_On", (OwnListsMixin,), {"db": Db()})()
    obj.gwlink_own_hello_in(2, True)
    assert obj.db.state == {"gwlink_own_cap_2": "1"}
    assert chan(obj).own_canon()["gen"] == json.loads(obj.db.state["gwlink_own_lists"])["gen"]
