"""Модули шлюза агента — сопряжение, команда обновления, копия настроек, доклад —
на стенде, и их сборка у прежнего агента: модули одни на экземпляр сервисов,
порты читают прежние методы в момент вызова, память сессии сопряжения — общая у
потоков канала и экрана, замки и пауза повтора — те же объекты, что у прежних мест.
"""
from __future__ import annotations

import base64
import json
import threading

import pytest

from awgbot.agent.gw.cfg import _decide, _rekey
from awgbot.agent.kernel import joinsas
from tests.gwdocstand import Stand, join, keep, report, upd

pytestmark = pytest.mark.unit

JID = "0123456789abcdef"


def _server(hello: dict) -> tuple[dict, str]:
    g_pub = base64.urlsafe_b64decode(hello["eph"] + "==")
    s_priv, s_pub = joinsas.new_pair()
    k = joinsas.shared(s_priv, g_pub)
    body = {"eph": base64.urlsafe_b64encode(s_pub).decode().rstrip("="), "slot_name": "Шлюз 2", "slot": 2}
    return body, joinsas.code(JID, 2, g_pub, s_pub, k)


# ── сопряжение ───────────────────────────────────────────────────────────────

def test_both_sides_get_one_code_and_the_pair_lives_in_the_session_port():
    j, files, session, _svc = join(Stand())
    files.data = {"id": JID, "slot": 2, "state": "pairing"}
    hello = j.hello()
    assert hello["join"] == JID and hello["host"] == "gw-one"
    body, code = _server(hello)
    assert j.eph_in(body) == code and files.status["state"] == "code"
    assert set(session.mem) == {"eph", "kp"} and files.data["name"] == "Шлюз 2"
    assert j.hello()["eph"] == hello["eph"], "пара сменилась до join_ok"


def test_a_refusal_drops_the_pair_and_the_key():
    j, files, session, _svc = join(Stand())
    files.data = {"id": JID, "slot": 2, "state": "pairing"}
    j.eph_in(_server(j.hello())[0])
    j.refused_in({"why": "code; x"})
    assert session.mem == {} and "eph_priv" not in files.data and files.data["why"] == "codex"
    assert not j.active()


def test_a_full_agent_finishes_the_pairing_when_the_link_is_on_its_keys():
    j, files, _session, svc = join(Stand())
    files.data = {"id": JID, "slot": 2, "state": "accepted", "eph_priv": "00" * 32}
    files.bot_token = lambda: "123:DUMMY"                          # type: ignore[method-assign]
    j.linked()
    assert files.data["state"] == "done" and "eph_priv" not in files.data
    assert svc.first == [True, "installed", "note"] and j.done_pending() == {"id": JID}


# ── команда обновления ───────────────────────────────────────────────────────

def test_a_command_is_taken_once_and_a_second_one_is_refused_while_the_first_runs():
    st = Stand()
    u, _host, _svc = upd(st)
    assert u.take({"id": "a1b2c3d4", "target": "4.2.1"}) == "new"
    assert u.cmd()["target"] == "v4.2.1" and u.cmd()["prev"] == "v4.2.0" and u.cmd()["at"] == st.clock.moment()
    assert u.take({"id": "a1b2c3d4", "target": "4.2.1"}) == "same"
    assert u.take({"id": "a1b2c3d5", "target": "4.2.2"}) == "busy"
    assert u.ack_pending()["state"] == "refused" and u.ack_pending()["id"] == "a1b2c3d5"
    assert u.take({"id": "x", "target": "4.2.2"}) == "bad"


def test_the_same_process_waits_for_its_updater_and_the_new_one_finishes_on_target():
    st = Stand()
    u, host, _svc = upd(st)
    u.take({"id": "a1b2c3d4", "target": "4.2.1"})
    u.save({**u.cmd(), "state": "applying", "step": "v4.2.1", "proc": host.proc_id, "applied_at": st.clock.moment()})
    assert u.resume() == "", "тот же процесс решил за апдейтер"
    host.proc_id, host.version = "bbbb1111", "4.2.1"
    assert u.resume() == "done" and u.ack_pending() == {"id": "a1b2c3d4", "state": "done", "step": "v4.2.1",
                                                        "version": "4.2.1", "error": ""}


def test_a_rolled_back_agent_says_so_and_the_link_rekey_blocks_the_update():
    st = Stand()
    u, host, svc = upd(st)
    u.take({"id": "a1b2c3d4", "target": "4.2.1"})
    u.save({**u.cmd(), "state": "applying", "step": "v4.2.1", "proc": "other"})
    host.rolled = {"from": "4.2.1"}
    assert u.resume() == "rolled_back" and u.cmd()["error"] == "SILENT"
    svc.rk = {"state": "switched"}
    assert u.busy() != ""


def test_the_note_after_restart_is_the_default_unless_the_command_reached_its_target():
    st = Stand()
    u, _host, _svc = upd(st)
    assert u.applied_note("4.2.1", True) == "DEFAULT"
    u.take({"id": "a1b2c3d4", "target": "4.2.1"})
    u.save({**u.cmd(), "state": "applying"})
    assert u.applied_note("4.2.1", True) == ("UPDATED", "4.2.1") and u.applied_note("4.2.0", True) is None


# ── копия настроек ───────────────────────────────────────────────────────────

def test_the_same_block_from_the_server_sends_own_and_another_one_asks_once():
    st = Stand()
    k, svc = keep(st)
    assert k.back_in({"why": "device", "items": svc.items, "hash": "h1"}) == {"action": "send", "note": ""}
    other = {"conf": {"app.gateway.handshake_max_age": 600}, "fw": {}, "mail": None}
    assert k.back_in({"why": "restore", "items": other, "hash": "h2"})["action"] == "ask"
    assert k.section() == "keep" and k.back_in({"why": "restore", "items": other, "hash": "h2"})["action"] == "wait"
    ans = k.answer(False)
    assert ans["ok"] and st.db.state["gw_keep_answered"] == "h2" and k.ask() == {}
    assert k.back_in({"why": "restore", "items": other, "hash": "h2"}) == {"action": "send", "note": ""}


def test_settings_that_moved_from_the_confirmed_print_are_due():
    st = Stand()
    k, svc = keep(st)
    assert k.due() is True
    k.acked(k.print_()[:16])
    assert k.due() is False and st.db.state["gw_keep_synced"] == "1"


# ── доклад ───────────────────────────────────────────────────────────────────

def test_the_role_keeps_only_data_of_the_right_form():
    st = Stand()
    r = report(st)
    r.set_link_role(True, standby=False, name="Шлюз", caps=["rekey2", "x y"], server="4.2.0; rm",
                    lan_virtual=["10.240.1.0/24", "8.8.8.0/24"], bot="srv_bot")
    assert r.link_role() == "active" and r.link_standby_known() is False and r.server_version() == "old"
    assert r.lan_virtual() == [] and r.link_server_caps() == ["rekey2", "xy"]
    assert r.link_server_bot() == {"username": "srv_bot"} and r.link_slot_name() == "Шлюз"
    r.set_link_role(False, server="4.2.0", lan_virtual=["10.240.1.0/24"])
    assert r.server_version() == "4.2.0" and r.lan_virtual() == ["10.240.1.0/24"] and r.link_role() == "standby"


def test_installed_is_said_only_within_an_hour_of_the_first_start():
    from datetime import timedelta
    st = Stand()
    r = report(st)
    st.db.state["agent_first_start_at"] = st.clock.moment()
    assert r.installed_report_pending() is True
    st.now.at += timedelta(seconds=3601)
    assert r.installed_report_pending() is False
    st.db.state["agent_first_start_at"] = st.clock.moment()
    r.installed_report_done()
    assert r.installed_report_pending() is False


# ── сборка у прежнего агента ─────────────────────────────────────────────────

@pytest.fixture()
def gwsvc(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "gw.db"))
    db.init_schema()
    yield GatewayServices(db)
    db.close()


def test_the_modules_are_built_once_per_services_and_the_mixins_reach_them(gwsvc):
    from awgbot.domain.gateway.agentmods import gw
    agent = gwsvc.agent
    assert gw(gwsvc) is agent and gwsvc.agent is agent
    assert all(getattr(agent, name) is not None for name in ("cfg", "join", "keep", "upd", "report"))
    gwsvc.set_link_role(True, server="4.2.0")
    assert agent.report.server_version() == "4.2.0" == gwsvc.server_version()


def test_a_bare_mixin_gets_its_own_modules_once():
    from awgbot.domain.gateway.agentmods import gw
    from awgbot.domain.gateway.upd import GatewayUpdMixin
    from tests.gwdocstand import MemDb
    obj = type("_U", (GatewayUpdMixin,), {"db": MemDb()})()
    assert gw(obj) is gw(obj) and obj.upd_in({"id": "a1b2c3d4", "target": "4.2.1"}) == "new"
    assert json.loads(obj.db.state["gw_upd"])["id"] == "a1b2c3d4"


def test_a_method_replaced_after_the_build_is_what_the_module_calls(gwsvc, monkeypatch):
    gwsvc.agent
    monkeypatch.setattr(gwsvc, "cfg_link_text", lambda: "[Interface]\nAddress = 10.99.99.2/30\n")
    assert gwsvc.cfg_link_address() == "10.99.99.2/30" and gwsvc.cfg_link_cidr() == "10.99.99.0/30"


def test_the_channel_and_the_screen_see_one_pairing_session(gwsvc, tmp_path, monkeypatch):
    jf = tmp_path / "join.json"
    jf.write_text(json.dumps({"id": JID, "slot": 2, "state": "pairing"}), encoding="utf-8")
    monkeypatch.setattr(gwsvc, "_join_file", str(jf))
    monkeypatch.setattr(gwsvc, "_join_status_file", str(tmp_path / "join.status"))
    got: dict = {}
    t = threading.Thread(target=lambda: got.update(gwsvc.join_hello()))       # поток канала
    t.start()
    t.join()
    body, code = _server(got)
    assert gwsvc.join_eph_in(body) == code, "поток экрана не видит пару потока канала"
    assert "_join_kp" in gwsvc.__dict__, "ключ сопряжения не там, где его ищут прежние места"


def test_locks_and_the_retry_pause_are_the_objects_of_the_former_places(monkeypatch):
    from awgbot.agent.gw.cfg import _uplinktxn
    from awgbot.domain.gateway import agentports_cfg
    from awgbot.domain.gateway.cfg import decide, rekey, uplinktxn
    assert rekey._RK_LOCK is _rekey.RK_LOCK and decide.CfgDecideMixin._cfg_q_lock is _decide.Q_LOCK
    assert uplinktxn.COMMIT_RETRY_S == _uplinktxn.COMMIT_RETRY_S
    monkeypatch.setattr(uplinktxn, "COMMIT_RETRY_S", 0.0)
    assert agentports_cfg._Host().commit_retry_s() == 0.0


def test_the_former_keys_are_the_keys_of_the_modules():
    from awgbot.domain.gateway import GatewayServices as G
    assert (G._CFG_GEN_KEY, G._CFG_HASH_KEY, G._CFG_KEEP_KEY, G._CFG_PENDING_KEY, G._CFG_WAIT_KEY,
            G._CFG_ACK_PENDING_KEY) == ("gwcfg_gen", "gwcfg_hash", "gwcfg_keep", "gwcfg_pending", "gwcfg_wait",
                                        "gwcfg_ack_pending")
    assert (G._KEEP_ASK_KEY, G._KEEP_SYNCED_KEY, G._LINK_ROLE_KEY, G._FIRST_START_KEY) == (
        "gw_keep_ask", "gw_keep_synced", "gwlink_role", "agent_first_start_at")
