"""Модули хоста шлюза агента (`agent/gw/{host,mon,lan,own,svc}`) с подставными портами и их сборка.

Цена ошибки: рестарт юнита обвязки мимо замка применения — dpkg посреди
применения документа; троттлинг, который не держит, — юнит дёргается каждый
тик; «не узнать» в кэше статики — пустой модуль в панели на 45 минут; снимок,
который не пишется, — панель из прошлого; фиды с чужим отпечатком — чужие
данные в dnsmasq; номера своих правок с единицы после канона — сервер
отбрасывает правку как повтор; подмена шага прежнего слоя, не дошедшая до
модуля, — тесты прежнего слоя проверяют не то, что работает; два модуля на
одни сервисы — две памяти процесса.
"""
from __future__ import annotations

import base64
import json
import zlib

import pytest

from awgbot.agent.gw import model as gwm
from awgbot.agent.gw.host import _reassert
from awgbot.common import gwlink
from awgbot.common.gwchan import gwchecks as gc
from awgbot.common.gwchan.gwchecks import WRITE_ERROR
from awgbot.proto import events as ev
from tests import eventkit
from tests.gwhoststand import T0, GuardError, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path)
    type(stand.services)._own_run = ""
    yield stand
    type(stand.services)._own_run = ""


# ── рестарт юнита обвязки ───────────────────────────────────────────────────

def test_the_restart_under_a_running_apply_is_refused_and_touches_nothing(st):
    assert _reassert._APPLY_LOCK.acquire(blocking=False)
    try:
        assert st.host.reassert_guarded("тест") == (False, _reassert.BUSY_APPLYING)
    finally:
        _reassert._APPLY_LOCK.release()
    assert st.guard.called("reassert") == [] and st.guard.called("unit_state") == []


def test_an_activating_unit_is_not_restarted_and_the_mark_stays(st):
    st.guard.answers["unit_state"] = {"ActiveState": "activating"}
    assert st.host.reassert_guarded("тест") == (False, _reassert.BUSY_ACTIVATING)
    assert st.guard.called("reassert") == [] and st.services._last_reassert == float("-inf")
    assert _reassert._APPLY_LOCK.acquire(blocking=False), "замок применения остался занят"
    _reassert._APPLY_LOCK.release()


def test_a_restart_marks_the_time_on_the_services_and_throttles_the_next_one(st):
    assert st.host.reassert_throttled("первый") is True
    assert st.services.__dict__["_last_reassert"] > float("-inf")
    assert st.host.reassert_throttled("второй") is False, "троттлинг не держит"
    assert len(st.guard.called("reassert")) == 1


def test_the_throttled_restart_goes_through_the_replaceable_step(st):
    seen = []
    st.services.reassert_guarded = lambda why: seen.append(why) or (True, "")
    assert st.host.reassert_throttled("причина") is True and seen == ["причина"]
    assert st.guard.called("reassert") == []


def test_repair_answers_in_the_contract_types(st):
    assert st.host.repair() == gwm.Repaired(ok=True, why="")
    st.services._last_reassert = float("-inf")
    st.guard.answers["reassert"] = (False, "x" * 900)
    got = st.host.repair()
    assert got.ok is False and got.why == "x" * 500


# ── обвязка, кэш включённости юнита, аплинк ─────────────────────────────────

def test_a_refused_table_read_is_not_known_and_the_tick_state_lands_on_the_services(st):
    st.guard.answers["table_info"] = GuardError("служба хоста занята")
    st.guard.answers["uplink_interface"] = "awgup"
    checks = {c.name: c for c in st.host.plumbing_checks()}
    assert checks[gc.CHECK_GUARD].ok is None and checks[gc.CHECK_GUARD].detail == "служба хоста занята"
    assert st.services.__dict__["_guard_info"] is None
    assert st.services.__dict__["_uplink_state"] == ("awgup", {"rule": True, "route": True})
    assert st.host.uplink_policy_heal() == [] and "_uplink_state" not in st.services.__dict__
    assert st.guard.called("uplink_policy_ensure") == [("uplink_policy_ensure", "awgup")], "аплинк снят второй раз"


def test_the_unit_state_is_cached_but_a_silent_service_is_not(st):
    st.guard.answers["unit_state"] = {}
    assert st.host.unit_enabled() is True and "_unit_enabled_cache" not in st.services.__dict__
    st.guard.answers["unit_state"] = {"UnitFileState": "disabled"}
    assert st.host.unit_enabled() is False
    st.guard.answers["unit_state"] = {"UnitFileState": "enabled"}
    assert st.host.unit_enabled() is False, "кэш на 45 минут не держит"
    st.mon.invalidate_static()
    assert st.host.unit_enabled() is True and "invalidate_ssh_static" in st.calls


def test_telegram_ranges_come_from_the_services_class(st):
    assert st.host.tg_mark_missing({"sets": {"tg_nets4": {"91.108.4.0/22"}}}) == ["149.154.160.0/20"]
    st.guard.answers["table_info"] = GuardError("nft")
    assert st.host.tg_mark_missing() == list(st.services.TG_RANGES)


def test_the_kernel_walk_sees_only_kernels_this_machine_can_boot(st, tmp_path):
    root = tmp_path / "modules"
    for name, has in (("6.1.0-v8", True), ("6.2.0-v8", False), ("6.2.0-2712", False), ("6.0.0-v8", False)):
        d = root / name / ("updates/dkms" if has else "kernel")
        d.mkdir(parents=True)
        if has:
            (d / "amneziawg.ko").write_text("", encoding="utf-8")
    assert st.host.kernel_coverage(str(root), "6.1.0-v8") == (["6.2.0-v8"], 2)


# ── метка выпуска и пометка ─────────────────────────────────────────────────

def test_the_issued_mark_is_the_older_of_the_base_and_the_file_and_only_grows(st):
    st.write(f"{st.guard.GW_ETC}/issued_at", "200\n")
    assert st.host.bundle_issued_applied() == 200
    st.host.bundle_issued_raise(150)
    assert st.db.state.get("gw_bundle_issued_at") is None, "метка выпуска пошла назад"
    st.host.bundle_issued_raise(300)
    assert st.db.state["gw_bundle_issued_at"] == "300"
    assert (st.root / "etc" / "issued_at").read_text(encoding="utf-8") == "300\n"


def test_the_claim_goes_only_for_an_unmarked_gateway_with_an_uplink_key(st):
    st.guard.answers["script_status"] = {"GW_STATUS": "confirmed"}
    assert st.host.gateway_claim_if_needed() is None and st.claims == []
    st.guard.answers["script_status"] = {"GW_STATUS": "unmarked"}
    assert st.host.gateway_claim_if_needed() is None, "без ключа аплинка — без токена"
    st.guard.answers["uplink_pubkey"] = ("awgup", "DUMMY-PUB")
    assert st.host.gateway_claim_if_needed() == "claim:DUMMY-PUB"
    st.guard.answers["script_status"] = {"GW_STATUS": "garbage"}
    assert st.host.gateway_mark_status() == "?"


# ── монитор ─────────────────────────────────────────────────────────────────

def test_a_static_probe_the_host_service_refused_is_not_cached(st):
    st.facts.refused = 0
    real = st.facts.refusals
    n = iter([0, 1])
    st.facts.refusals = lambda: next(n)
    assert st.mon.static()[2] == "OK" and "_static_cache" not in st.services.__dict__
    st.facts.refusals = real
    st.mon.static()
    assert "_static_cache" in st.services.__dict__


def test_the_snapshot_is_saved_and_read_back_until_it_grows_old(st):
    shot = st.mon.snapshot()
    raw = json.loads(st.db.state["gw_status"])
    assert raw["ts"] == shot.ts and raw["month_rx"] == 0 and st.db.state["gw_traffic"]
    assert st.mon.cached_status(10 ** 12).ts == shot.ts and st.mon.cached_status(-1) is None
    st.db.state["gw_status"] = "{не json"
    assert st.mon.cached_status(3600) is None


def test_the_warmup_reading_goes_to_the_services_and_spares_the_resources_once(st):
    st.facts.cpu = (99.0, True)
    snap = st.mon.status()
    assert snap.cpu == 99.0 and st.services.__dict__["_cpu_warmup"] is True
    st.mon.tick_alerts(snap, 5)
    assert not {"gwst_hi_cpu", "gwst_hi_ram", "gwst_hi_disk"} & set(st.db.state)
    assert "_cpu_warmup" not in st.services.__dict__
    st.mon.tick_alerts(snap, 5)
    assert st.db.state["gwst_hi_cpu"] == "1", "после прогрева замер CPU не пошёл в счёт"


def test_a_healed_uplink_policy_is_told_once_by_its_event(st):
    st.services.uplink_policy_heal = lambda: ["правило по метке"]
    assert st.mon.monitor_tick() == []
    assert eventkit.taken(st) == [(ev.evt_gateway_tg_route_healed, "", "admin", 0)]
    assert "keep_fw_finish" in st.calls


def test_health_answers_a_live_snapshot_in_the_contract_types(st):
    st.guard.answers["link_state"] = (True, 12.7, 0, 0)
    got = st.mon.health()
    assert isinstance(got, gwm.Health) and got.link_up is True and got.handshake_age_s == 12
    assert got.at == st.mon.clock.moment(T0) and "gw_status" not in st.db.state, "здоровье записало снимок"
    assert {c.name for c in got.checks} >= {gc.CHECK_LINK, gc.CHECK_MODULE, gc.CHECK_EGRESS}
    st.guard.answers["link_state"] = (False, None, 0, 0)
    assert st.mon.health().handshake_age_s is None


def test_the_channel_snapshot_names_the_gateway_bot_and_reads_no_reserve(st):
    st.guard.answers["lan_mode"] = True
    st.guard.answers["script_status"] = {"LAN_ADDR": "192.0.2.10"}
    snap = st.mon.gw_snapshot()
    assert snap["agent_bot"] == {"username": "gw_bot", "name": "Шлюз"} and snap["lan_addr"] == "192.0.2.10"
    assert snap["rsv"] is None and snap["quo"] is None and snap["cfg"] == {"gen": 1}


# ── VPN-транзит и фиды ──────────────────────────────────────────────────────

def _packed(domains: str, nets: str) -> str:
    return base64.b64encode(zlib.compress(json.dumps({"domains": domains, "nets": nets}).encode())).decode()


def test_feeds_with_a_foreign_digest_are_refused_and_written_nowhere(st):
    st.guard.answers["lan_mode"] = True
    st.write(st.guard.LAN_LISTS_SCRIPT, "#!/bin/sh\n")
    got = st.lan.apply_lan_feeds("ab" * 32, _packed("example.org\n", "198.51.100.0/24\n"))
    assert got["ok"] is False and st.guard.called("run_lan_lists") == [] and "gwlink_lists_hash" not in st.db.state


def test_fresh_feeds_are_applied_once_and_the_same_again_only_confirm(st):
    st.guard.answers["lan_mode"] = True
    st.write(st.guard.LAN_LISTS_SCRIPT, "#!/bin/sh\n")
    digest = gwlink.feeds_hash("example.org\n", "198.51.100.0/24\n")
    assert st.lan.apply_lan_feeds(digest, _packed("example.org\n", "198.51.100.0/24\n")) == {"ok": True, "error": ""}
    assert st.db.state["gwlink_lists_hash"] == digest and len(st.guard.called("run_lan_lists")) == 1
    assert st.lan.apply_lan_feeds(digest, _packed("example.org\n", "198.51.100.0/24\n"))["ok"] is True
    assert len(st.guard.called("run_lan_lists")) == 1 and st.db.state["gwlink_lists_confirmed"]


def test_the_second_failed_list_update_is_told_by_its_event(st):
    st.guard.answers["lan_mode"] = True
    st.guard.answers["run_lan_lists"] = (False, "нет сети")
    assert st.lan.lan_lists_update() == [] and eventkit.said(st) == []
    assert st.lan.lan_lists_update() == []
    assert eventkit.taken(st) == [(ev.evt_gateway_transit_lists_failed, "", "admin", 0)]
    assert st.lan.lan_lists_update() == [] and eventkit.said(st) == [], "замечание — один раз на два провала подряд"


def test_a_live_channel_with_its_feeds_keeps_the_own_download_quiet(st):
    st.guard.answers["lan_mode"] = True
    st.db.state["gwlink_lists_hash"] = "ab" * 32
    st.services.channel.online = True
    assert st.lan.lan_lists_update() == [] and st.guard.called("run_lan_lists") == []


# ── свои списки ─────────────────────────────────────────────────────────────

def test_own_edits_keep_growing_numbers_across_an_applied_canon(st):
    type(st.services)._own_run = "run-a"
    st.own.add_events([("example.org", "vpn")])
    st.own.pending_set({"run": "run-a", "n": 1, "ev": []})
    new = st.own.add_events([("example.net", "ru")])
    assert new == [[2, "example.net", "ru", False]], "номер правки начался заново"
    assert json.loads(st.db.state["gw_own_pending"])["run"] == "run-a"


def test_a_new_run_mark_is_set_on_the_services_class(st):
    run = st.own.run_id()
    assert run and type(st.services)._own_run == run and st.own.run_id() == run


def test_a_retry_is_asked_only_for_a_write_failure_after_the_interval(st):
    st.own.nudge_note("gw_own_nudge", "скрипт отказал")
    st.now = st.now.replace(hour=13)
    assert st.own.own_nudge_due() is False, "отказ по содержимому повтором не лечится"
    st.own.nudge_note("gw_own_nudge", f"{WRITE_ERROR}: нет места")
    assert st.own.own_nudge_due() is False, "просьба раньше интервала"
    st.now = st.now.replace(hour=14)
    assert st.own.own_nudge_due() is True and st.own.own_nudge_due() is False
    st.own.nudge_note("gw_own_nudge", "")
    assert st.db.state["gw_own_nudge"] == ""


def test_a_canon_with_own_edits_not_yet_in_it_is_not_applied(st):
    st.guard.answers["lan_mode"] = True
    for name in st.guard.OWN_LIST_FILES:
        st.write(f"{st.guard.DNSMASQ_D}/{name}", "")
    st.guard.answers["run_lan_domain"] = (True, "vpn example.org\n")
    st.db.state["gw_own_base"] = json.dumps({"gen": "g", "ver": 1, "hash": "", "items": {}})
    type(st.services)._own_run = "run-a"
    st.own.add_events([("example.org", "vpn")])
    got = st.own.apply_own_lists({"gen": "g", "ver": 2, "hash": "cd" * 32, "items": [], "upto": ["run-a", 0]})
    assert got["skipped"] == "pending" and not [c for c in st.guard.called("run_lan_domain") if c[1] == "sync"]


# ── сервисы соседних сетей ──────────────────────────────────────────────────

def test_a_vanished_smb_server_stays_until_the_third_missed_scan(st):
    st.guard.answers["unit_env"] = lambda key: "192.0.2.0/24" if key == "LAN_SUBNETS" else ""
    line = "=;eth0;IPv4;nas;_smb._tcp;local;nas.local;192.0.2.5;445;\n"
    st.guard.answers["avahi_browse"] = line
    assert st.svc.services_scan() is True and len(st.svc.services_local()) == 1
    st.guard.answers["avahi_browse"] = ""
    assert st.svc.services_scan() is False and st.svc.services_scan() is False
    assert st.svc.services_scan() is True and st.svc.services_local() == []
    st.guard.answers["avahi_browse"] = None
    assert st.svc.services_scan() is False, "неудавшийся обзор — не промах"


def test_peer_records_on_a_gateway_without_transit_are_refused_and_the_error_stays(st):
    st.guard.answers["unit_env_known"] = "0"
    got = st.svc.apply_peer_services("ab" * 32, [{"n": "nas"}])
    assert got["ok"] is False and got["n"] == 0 and got["error"]
    assert st.db.state["gw_peer_svc_err"] == got["error"] and "gw_peer_svc" not in st.db.state
    assert st.guard.called("run_lan_services") == []
