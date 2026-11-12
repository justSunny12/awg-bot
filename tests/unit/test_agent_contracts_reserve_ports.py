"""Соседи зовут резерв договором: порты обновлений, копий, переезда профилей, слотов,
маршрутизации и устройств доходят до тех же тел резерва, что звали прежде, и отдают
модулям прежние ответы; строка резерва для статуса кодом называет то же, что тело
словами.

Цена ошибки: порт, переставший доходить до тела, — подмена в тестах и отказы гостевого
экземпляра его не видят, а договор отвечает «можно»; зонд запасного слота не через его
интерфейс и метку — маршрутизация мерит не тот путь и переключает трафик в никуда;
слова причины смены шлюза не из договора — снятие шлюза падает; строка статуса кодом не
та, что словами, — экран, переведённый на договор, скажет «готов», когда тело говорит
«не готов».
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.devices.ops import Taken
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve import _main
from awgbot.agent.reserve import ops as reserve_ops
from awgbot.agent.reserve.zone import rfzone
from awgbot.agent.updates.fleet.ops import ReserveRefused
from awgbot.agent.updates.model import AWAY
from awgbot.domain.services import (agentports_devices, agentports_reserve, agentports_routing,
                                    agentports_slots_chan, agentports_slots_link_nb, agentports_updates_fleet,
                                    agentports_updates_self, agentports_updates_server)
from awgbot.util import timeutil
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rmv

pytestmark = pytest.mark.unit
rsv = rc.rsv
mv = rmv.mv

ROOT = Path(__file__).resolve().parents[2]
DOTS = {"🟢": "ready", "🟡": "wait", "🔴": "down"}


# ── строка резерва для статуса: код договора и слова тела об одном ────────────

def _iso(seconds: int) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), seconds))


AT = "2026-11-12T10:00:00+03:00"
CASES = {
    "no data": (lambda s, mp: None, "not_ready", None),
    "ready": (lambda s, mp: rmv.confirm_package(s), "ready", "pkg"),
    "leaving": (lambda s, mp: s.rsv_put("rsv_out", {"state": "leaving"}), "leaving", None),
    "away": (lambda s, mp: s.rsv_put("rsv_out", {"state": "away", "taken_at": AT}), "away", AT),
    "away since": (lambda s, mp: s.rsv_put("rsv_out", {"state": "away", "since": AT}), "away", AT),
    "returning": (lambda s, mp: s.rsv_put("rsv_out", {"state": "returning"}), "returning", None),
    "relay home": (lambda s, mp: s.rsv_put("rsv_out", {"state": "home", "relay_until": _iso(3600)}), "relay_home",
                   "relay"),
    "relay over": (lambda s, mp: s.rsv_put("rsv_out", {"state": "home", "relay_until": _iso(-60)}), "not_ready",
                   None),
    "relay unreadable": (lambda s, mp: s.rsv_put("rsv_out", {"state": "home", "relay_until": "DUMMY"}),
                         "not_ready", None),
    "hosting": (lambda s, mp: s.rsv_put("rsv_in", {"state": "serving", "taken_at": AT}), "hosting", AT),
    "relay guest": (lambda s, mp: s.rsv_put("rsv_in", {"state": "relay", "relay_until": AT}), "relay_guest", AT),
    "down": (lambda s, mp: (mp.setattr(s, "reserve_peer_seen", lambda: "down"),
                            mp.setattr(s, "reserve_down_since", lambda: AT)), "down", AT),
    "offline": (lambda s, mp: s.rsv_update("rsv_peer_state", session=False, session_at=AT), "offline", None),
    "never": (lambda s, mp: s.rsv_update("rsv_peer_state", session=False, session_at=""), "never", None),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_status_line_in_code_names_what_the_body_says_in_words(mv, monkeypatch, case):
    arrange, variant, at = CASES[case]
    svc = mv.svc
    arrange(svc, monkeypatch)
    body = svc.reserve_main_status()
    got = svc.agent.reserve.main_status()
    assert got is not None and (got.peer, got.dot) == (body["name"], DOTS[body["dot"]]), (got, body)
    assert got.variant == variant
    want = {"pkg": svc.rsv_get("rsv_pkg_sent").get("at"), "relay": svc.rsv_get("rsv_out").get("relay_until")}.get(
        at, at)
    assert got.at == want
    if variant == "not_ready":
        ok, why = svc.reserve_directions()["out"]
        assert got.why == (_main.NO_DATA if ok else why) and got.why


def test_without_a_pair_there_is_no_status_line(services):
    assert services.reserve_main_status() == {} and services.agent.reserve.main_status() is None


# ── порты соседей идут договором до тех же тел ────────────────────────────────

def test_the_refusal_of_the_fleet_is_the_contract_code_with_the_body_refusal(services, monkeypatch):
    said = ServiceErrorOf("DUMMY")
    monkeypatch.setattr(services, "reserve_refuse_if_away", _raise(said))
    monkeypatch.setattr(services, "reserve_away", lambda: True)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    with pytest.raises(ReserveRefused) as e:
        agentports_updates_fleet.ports(services).reserve.refuse_if_away()
    assert e.value.data == {"why": AWAY, "peer": "DUMMY-peer"} and e.value.error is said


@pytest.mark.parametrize("build", [agentports_updates_self.ports, lambda s: _migration(s), lambda s: _backups(s)])
def test_the_host_refusal_of_a_neighbour_is_the_body_refusal_itself(services, monkeypatch, build):
    said = ServiceErrorOf("DUMMY")
    monkeypatch.setattr(services, "reserve_refuse_if_away", _raise(said))
    monkeypatch.setattr(services, "reserve_away", lambda: False)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    with pytest.raises(ServiceErrorOf) as e:
        build(services).reserve.refuse_if_away()
    assert e.value is said


def test_the_quorum_pause_of_the_own_update_and_its_cancel_reach_their_bodies(services, monkeypatch):
    calls = []
    monkeypatch.setattr(services, "reserve_quorum_pause_sync", lambda *a: calls.append(("pause", a)))
    monkeypatch.setattr(services, "reserve_quorum_pause_cancel_sync", lambda: calls.append(("cancel", ())))
    monkeypatch.setattr(services, "reserve_hosting", lambda: True)
    agentports_updates_self.ports(services).reserve.pause_sync()
    step = agentports_updates_server.ports(services).reserve
    step.pause_cancel()
    assert step.hosting() is True and calls == [("pause", ()), ("cancel", ())]


def test_the_ports_of_the_own_update_on_a_gateway_do_nothing(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "gw.db"))
    db.init_schema()
    try:
        r = agentports_updates_self.ports(GatewayServices(db)).reserve
        assert r.refuse_if_away() is None and r.pause_sync() is None
        assert (r.away(), r.tail_blocks(), r.peer()) == (False, False, "")
    finally:
        db.close()


def test_the_fleet_reads_what_stops_working_after_the_version_through_the_contract(services, monkeypatch):
    shift = {"out": False, "in": True, "line": False, "back": False, "name": "DUMMY-peer", "version": "5.0.0",
             "floor": "5.0.0", "peer_version": "4.2.0", "peer_floor": "4.0.0"}
    monkeypatch.setattr(services, "reserve_after_version", lambda v, f: dict(shift))
    r = agentports_updates_fleet.ports(services).reserve
    assert r.after("v5.0.0", "5.0.0") == shift
    monkeypatch.setattr(services, "reserve_after_version", lambda v, f: None)
    assert r.after("v5.0.0", "5.0.0") == {}


def test_the_backups_get_the_refusal_code_from_the_contract(services, monkeypatch):
    monkeypatch.setattr(services, "reserve_paired", lambda: True)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    monkeypatch.setattr(services, "reserve_away", lambda: False)
    monkeypatch.setattr(services, "reserve_in", lambda: "taking")
    from awgbot.agent.backups import model as bm
    assert _backups(services).reserve.refusal() == {"why": bm.HOSTING, "peer": "DUMMY-peer"}
    monkeypatch.setattr(services, "reserve_in", lambda: "idle")
    assert _backups(services).reserve.refusal() is None


def test_a_refused_row_of_a_device_carries_the_words_of_the_body(services, monkeypatch):
    def refused(*a, **k):
        raise sqlite3.IntegrityError("jrn:DUMMY")
    monkeypatch.setattr(services.db, "create_device", refused)
    with pytest.raises(Taken) as e:
        agentports_devices.ports(services).rows.new(1, "DUMMY", "DUMMY-pub", "DUMMY-psk", "10.8.0.9", None, "")
    body = services.reserve_refusal(sqlite3.IntegrityError("jrn:DUMMY"))
    assert str(e.value.refused) == str(body) and type(e.value.refused) is type(body)
    monkeypatch.setattr(services.db, "create_device", _raise(sqlite3.IntegrityError("UNIQUE DUMMY")))
    with pytest.raises(Taken) as e:
        agentports_devices.ports(services).rows.new(1, "DUMMY", "DUMMY-pub", "DUMMY-psk", "10.8.0.9", None, "")
    assert e.value.refused is None


def test_the_migration_refusal_of_a_row_is_the_words_of_the_body(services):
    r = _migration(services).reserve
    assert str(r.refusal(Exception("jrn:DUMMY"))) == str(services.reserve_refusal(Exception("jrn:DUMMY")))
    assert r.refusal(Exception("DUMMY")) is None


def test_the_channel_of_the_slots_reaches_the_bodies_as_they_are(services, monkeypatch):
    seen = []
    marker = {"DUMMY": 1}
    monkeypatch.setattr(services, "gwcfg_reserve", lambda gw: seen.append(("reserve", gw)) or marker)
    monkeypatch.setattr(services, "gwcfg_quorum", lambda gw: seen.append(("quorum", gw)))
    monkeypatch.setattr(services, "reserve_quorum_snapshot_in", lambda slot, quo: seen.append(("snap", slot, quo)))
    r = agentports_slots_chan.ports(services).reserve
    gw = object()
    assert r.section(gw) is marker and r.quorum(gw) is None
    r.snapshot_in(3, {"w": ""})
    assert seen == [("reserve", gw), ("quorum", gw), ("snap", 3, {"w": ""})]


def test_the_spare_verdict_of_the_routing_is_the_contract_probe_of_the_slot(services, monkeypatch):
    seen = []
    monkeypatch.setattr(services, "_spare_verdict", lambda g, a: seen.append((g.id, g.link_if, g.mark, a)) or "ok")
    gw = type("Gw", (), {"id": rfzone.RF_SPARE_ID})()
    assert agentports_routing.ports(services).reserve.spare_verdict(gw, True) == "ok"
    assert seen == [(rfzone.RF_SPARE_ID, rfzone.RF_SPARE_IF, 1 << rfzone.RF_SPARE_ID, True)]


@pytest.mark.parametrize("why", ["removed", "replaced"])
def test_a_gateway_change_of_the_slots_reaches_the_body_with_its_words(services, monkeypatch, why):
    seen = []
    monkeypatch.setattr(services, "_reserve_after_gateway_change", seen.append)
    words = reserve_ops.GATEWAY_CHANGE_WORDS[why]
    agentports_slots_link_nb.Neighbors(services).reserve_after_gateway_change(words)
    assert seen == [words]


def test_every_gateway_change_the_slots_tell_is_a_reason_of_the_contract():
    """Тела слотов называют причину словами: каждая — из договора (иначе снятие шлюза
    упало бы на переводе в код)."""
    said = []
    for path in (ROOT / "awgbot" / "agent" / "slots").rglob("*.py"):
        said += re.findall(r'reserve_after_gateway_change\("([^"]*)"\)', path.read_text(encoding="utf-8"))
    assert len(said) == 2 and set(said) == set(reserve_ops.GATEWAY_CHANGE_WORDS.values()), said


# ── помощники ────────────────────────────────────────────────────────────────

class ServiceErrorOf(ServiceError):
    """Отказ тела подменой — свой класс: порт обязан отдать именно его."""


def _raise(e):
    def boom(*a, **k):
        raise e
    return boom


def _migration(services):
    from awgbot.domain.services import agentports_migration
    return agentports_migration.ports(services)


def _backups(services):
    from awgbot.domain.services import agentports_backups
    return agentports_backups.ports(services)


def test_the_executor_of_a_port_is_over_the_same_object():
    marker = object()
    assert agentports_reserve.of(marker).ns is marker
