"""Договор резерва исполняется над прежними телами: что тело вернуло — то договор
ответил своим типом; подмена тела на экземпляре доходит; где резерва нет (шлюз,
сервер без пары, гостевой экземпляр), договор отвечает тем же по смыслу, что
получал прежний вызывающий; с провода ни одна операция не зовётся.

Цена ошибки: договор ответил «можно» там, где тело отказывало, — обновление или
восстановление идут, пока пользователи у второго сервера, и расходятся с тем, что
он вернёт; ответ «пары нет» вместо отказа записи — правка уходит мимо эпохи
второго сервера; пауза кворума, не дошедшая до тела, — голосующие считают плановую
остановку смертью сервера; раздел документа шлюза не тем текстом — шлюз снимает
линк к зоне второго сервера; операция, открытая с провода, — смена поколения
ключа переезда по чужому слову.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.transit import ServiceError, ServiceErrorHtml
from awgbot.agent.reserve import api as reserve_api
from awgbot.agent.reserve import model as rm
from awgbot.agent.reserve import ops as reserve_ops
from awgbot.agent.reserve.rfpeer import slot as rfpeer_slot
from awgbot.agent.reserve.zone import rfzone
from awgbot.common import config
from awgbot.domain.services import agentports_reserve
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit

OPS = ops_of(reserve_api.Api, "reserve")
VIEW = rm.GwView(view="sus", since="2026-11-12T10:00:00+03:00", generation=3, epoch=4, polynomial=5, print="DUMMYqf",
                 given_polynomial=6, given_at="2026-11-12T10:05:00+03:00", given_print="DUMMYpg")
WIRE = {"away_guard": {}, "refusal": {"error": "DUMMY"}, "hosting": {}, "pair_alive": {}, "fenced": {}, "pult": {},
        "after_version": {"version": "5.0.0", "floor": "5.0.0"}, "quorum_pause": {"seconds": 0}, "main_status": {},
        "guest_state": {},
        "gw_sections": {"slot": 1}, "gw_snapshot_in": {"slot": 1, "view": MethodCodec(
            OPS["gw_snapshot_in"], owner="reserve").encode_params({"slot": 1, "view": VIEW})["view"]},
        "after_gateway_change": {"why": "removed"}, "spare": {"slot": 1, "active": False},
        # экраны бота: с терминала закрыты (только из чата)
        "unpaired": {}, "card": {}, "emergency": {}, "pairing": {}, "self_admin": {}, "peer_admin": {},
        "code_prompt": {}, "peer_admin_opened": {}, "dns": {}, "toggles": {},
        # действия раздела «🛟 Резерв»: с терминала закрыты (только из чата)
        "ready_put": {"on": True}, "rf_mine_put": {"on": True}, "return_put": {"immediate": True}, "code_show": {},
        "code_shown": {}, "code_renew": {}, "code_mail": {}, "dns_provider_next": {}, "dns_token_put": {"token": "DUMMY"},
        "dns_check": {}, "invite": {}, "invite_message_put": {"chat": 1, "message": 2}, "pair_code": {"text": "DUMMY"},
        "invite_cancel": {}, "accept_check": {"token": "DUMMY"}, "accept_go": {"token": "DUMMY", "rf_via_mine": True},
        "unpair": {},
        # кнопки хода и гостевой экземпляр: с терминала закрыты (только из чата)
        "move_ask": {}, "move": {"chat": 1, "message": 1}, "return_ask": {}, "return_start": {}, "force_ask": {},
        "force": {"seen": None}, "evict_ask": {}, "evict": {}, "pult_give": {}, "c9_wait": {}, "c9_drop": {},
        "rearm_ask": {}, "rearm": {}, "guest_card": {}, "guest_back": {}}
# прежние имена тел, которые зовёт исполнитель
BODIES = ("reserve_refuse_if_away", "reserve_refusal", "reserve_hosting", "_peer_alive", "reserve_after_version",
          "reserve_quorum_pause_sync", "reserve_quorum_pause_cancel_sync", "reserve_main_status", "gwcfg_reserve",
          "gwcfg_quorum", "reserve_quorum_snapshot_in", "_reserve_after_gateway_change", "_spare_verdict",
          "reserve_rf_no_backup_code", "reserve_quorum_fenced", "reserve_pult_on", "reserve_section_data",
          "reserve_card_view", "reserve_keys", "reserve_pair_wait", "reserve_self_peer_admin",
          "reserve_peer_admin_summary", "reserve_code_prompt_data", "reserve_peer_admin_opened",
          "reserve_move_check", "reserve_move_start", "reserve_move_live", "reserve_return_check",
          "reserve_return_start", "reserve_force_check", "reserve_force_webhook_check", "reserve_force_home",
          "reserve_evict_check", "reserve_pult_give", "reserve_c9_wait_view", "reserve_c9_drop",
          "reserve_guest_rearm_check", "reserve_guest_rearm_take", "guest_state", "guest_can_return",
          "reserve_dns_screen_data", "reserve_rfpeer_view", "reserve_unpair_check", "reserve_tools_ensure",
          "reserve_st_body", "reserve_rfpeer_offer_now", "reserve_code", "reserve_code_shown", "reserve_new_generation",
          "email_send_reserve_code", "reserve_dns_set_provider", "reserve_dns_set_token", "reserve_dns_check",
          "reserve_invite_issue", "reserve_invite_set_message", "reserve_pair_code", "reserve_invite_cancel",
          "reserve_accept_parse", "reserve_accept_go", "reserve_unpair")


def _r(ns) -> reserve_ops.Reserve:
    return agentports_reserve.of(ns)


def _round(op: str, value):
    c = MethodCodec(OPS[op], owner="reserve")
    return c.decode_result(json.loads(json.dumps(c.encode_result(value))))


def _gw_slot(services, make_active_client) -> int:
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    dev = services.add_device(admin.id, "DUMMY-gw")
    return int(services.db.gateway_add(dev.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1).id)


# ── прежний метод вернул → договор ответил (подмена тела на экземпляре доходит) ──

def test_a_refusal_of_the_body_is_its_code_and_the_refusal_itself_stays_as_it_was(services, monkeypatch):
    said = ServiceErrorHtml("DUMMY")
    away = {"v": True}

    def refuse():
        raise said
    monkeypatch.setattr(services, "reserve_refuse_if_away", refuse)
    monkeypatch.setattr(services, "reserve_away", lambda: away["v"])
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    r = _r(services)
    assert r.away_guard() == rm.AwayVerdict(why="away", peer="DUMMY-peer")
    verdict, error = r.away_refused()
    assert verdict == rm.AwayVerdict(why="away", peer="DUMMY-peer") and error is said, "отказ тела подменён"
    away["v"] = False
    assert r.away_guard() == rm.AwayVerdict(why="hosting", peer="DUMMY-peer")


def test_no_refusal_is_a_free_verdict_with_the_peer_named_only_when_there_is_a_pair(services, monkeypatch):
    calls = []
    monkeypatch.setattr(services, "reserve_refuse_if_away", lambda: calls.append("refuse"))
    r = _r(services)
    assert r.away_guard() == rm.AwayVerdict(why=None, peer="")
    assert r.away_refused() == (rm.AwayVerdict(why=None, peer=""), None)
    monkeypatch.setattr(services, "reserve_paired", lambda: True)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    assert r.away_guard() == rm.AwayVerdict(why=None, peer="DUMMY-peer")
    assert calls == ["refuse"] * 3, "без тела отказа договор не судит"


def test_a_refusal_of_the_base_is_the_contract_refusal_with_the_peer_and_the_body_sees_the_text(services, monkeypatch):
    seen = []

    def body(exc):
        seen.append(str(exc))
        return ServiceError("DUMMY") if str(exc).startswith("jrn:") else None
    monkeypatch.setattr(services, "reserve_refusal", body)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    r = _r(services)
    assert r.refusal("jrn:DUMMY") == rm.Refusal(why="away", peer="DUMMY-peer")
    assert r.refusal("UNIQUE constraint failed: DUMMY") is None
    assert seen == ["jrn:DUMMY", "UNIQUE constraint failed: DUMMY"]


def test_the_words_of_a_refusal_at_the_edge_are_the_words_of_the_body(services, monkeypatch):
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    body = services.reserve_refusal(Exception("jrn:DUMMY"))
    edge = agentports_reserve.refusal_error(_r(services).refusal("jrn:DUMMY"))
    assert type(edge) is type(body) and str(edge) == str(body)
    assert agentports_reserve.refusal_error(None) is None


@pytest.mark.parametrize("value", [True, False])
def test_hosting_and_a_live_pair_are_the_answers_of_the_bodies(services, monkeypatch, value):
    seen = []
    monkeypatch.setattr(services, "reserve_hosting", lambda: value)
    monkeypatch.setattr(services, "reserve_peer_state", lambda: {"DUMMY": 1})
    monkeypatch.setattr(services, "_peer_alive", lambda peer: seen.append(peer) or value)
    r = _r(services)
    assert r.hosting() is value and r.pair_alive() is value
    assert seen == [{"DUMMY": 1}], "живость — по последнему st, как у пульта"


def test_what_stops_working_after_the_version_is_the_body_shift_in_the_contract_type(services, monkeypatch):
    shift = {"out": True, "in": False, "line": True, "back": True, "name": "DUMMY-peer", "version": "5.0.0",
             "floor": "5.0.0", "peer_version": "4.2.0", "peer_floor": "4.0.0"}
    asked = []
    monkeypatch.setattr(services, "reserve_after_version", lambda v, f: asked.append((v, f)) or dict(shift))
    got = _r(services).after_version("v5.0.0", "5.0.0")
    assert got == rm.AfterVersion(out=True, inn=False, line=True, back=True, peer="DUMMY-peer", version="5.0.0",
                                  floor="5.0.0", peer_version="4.2.0", peer_floor="4.0.0")
    assert asked == [("v5.0.0", "5.0.0")] and _round("after_version", got) == got
    monkeypatch.setattr(services, "reserve_after_version", lambda v, f: {})
    assert _r(services).after_version("v5.0.0", "5.0.0") is None


def test_the_quorum_pause_reaches_the_body_of_the_pause_and_zero_the_body_of_its_cancel(services, monkeypatch):
    calls = []
    monkeypatch.setattr(services, "reserve_quorum_pause_sync", lambda *a: calls.append(("pause", a)))
    monkeypatch.setattr(services, "reserve_quorum_pause_cancel_sync", lambda: calls.append(("cancel", ())))
    r = _r(services)
    r.quorum_pause(None)
    r.quorum_pause(120)
    r.quorum_pause(0)
    assert calls == [("pause", ()), ("pause", (120,)), ("cancel", ())], "срок по настройке — без срока у тела"


def test_the_sections_of_a_slot_are_the_bodies_sections_as_json_text(services, monkeypatch, make_active_client):
    slot = _gw_slot(services, make_active_client)
    seen = []
    monkeypatch.setattr(services, "gwcfg_reserve", lambda gw: seen.append(gw.id) or {"slot": gw.id, "DUMMY": [1]})
    monkeypatch.setattr(services, "gwcfg_quorum", lambda gw: None)
    got = _r(services).gw_sections(slot)
    assert got.quorum is None and json.loads(got.reserve) == {"slot": slot, "DUMMY": [1]} and seen == [slot]
    assert _round("gw_sections", got) == got
    with pytest.raises(ApiError) as e:
        _r(services).gw_sections(slot + 7)
    assert (e.value.name, e.value.data) == ("failed", {"why": rm.NO_SLOT})


def test_the_previous_layer_gets_the_sections_one_by_one_from_the_bodies_as_they_are(services, monkeypatch):
    marker = {"DUMMY": object()}
    monkeypatch.setattr(services, "gwcfg_reserve", lambda gw: marker)

    def boom(gw):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(services, "gwcfg_quorum", boom)
    r = _r(services)
    assert r.section(object()) is marker, "раздел прежнему слою — тот же словарь тела"
    with pytest.raises(RuntimeError):
        r.quorum(object())


def test_a_view_of_a_gateway_reaches_the_body_in_the_form_of_the_snapshot_field(services, monkeypatch):
    seen = []
    monkeypatch.setattr(services, "reserve_quorum_snapshot_in", lambda slot, quo: seen.append((slot, quo)))
    r = _r(services)
    r.gw_snapshot_in(2, VIEW)
    r.gw_snapshot_in(3, rm.GwView(view="see", since="", generation=0, epoch=0, polynomial=0))
    r.snapshot_in(4, {"w": "", "pg": {"q": 1}})
    assert seen == [
        (2, {"w": "sus", "since": VIEW.since, "g": 3, "e": 4, "q": 5, "qf": "DUMMYqf",
             "pg": {"q": 6, "at": VIEW.given_at, "qf": "DUMMYpg"}}),
        (3, {"w": "see", "since": "", "g": 0, "e": 0, "q": 0}),
        (4, {"w": "", "pg": {"q": 1}}),
    ]


@pytest.mark.parametrize("why", ["removed", "replaced"])
def test_a_gateway_change_reaches_the_body_with_the_words_its_callers_wrote(services, monkeypatch, why):
    seen = []
    monkeypatch.setattr(services, "_reserve_after_gateway_change", seen.append)
    _r(services).after_gateway_change(why)
    assert seen == [reserve_ops.GATEWAY_CHANGE_WORDS[why]]
    assert agentports_reserve.gateway_change(seen[0]) == why


def test_words_of_a_gateway_change_outside_the_contract_are_refused():
    with pytest.raises(ValueError):
        agentports_reserve.gateway_change("DUMMY")


@pytest.mark.parametrize("slot,kind,link_if", [
    (rfzone.RF_SPARE_ID, "guest", lambda: rfzone.RF_SPARE_IF),
    (rfpeer_slot.RF_PEER_ID, "peer", lambda: rfpeer_slot.RF_PEER_IF),
])
@pytest.mark.parametrize("active", [True, False])
def test_a_spare_slot_is_probed_by_the_body_through_its_own_interface_and_mark(services, monkeypatch, slot, kind,
                                                                               link_if, active):
    seen = []
    monkeypatch.setattr(services, "_spare_verdict",
                        lambda g, a: seen.append((g.id, g.link_if, g.mark, a)) or "path")
    monkeypatch.setattr(services, "reserve_rf_no_backup_code", lambda: pytest.fail("причина у запасного слота"))
    got = _r(services).spare(slot, active)
    assert got == rm.Spare(kind=kind, verdict="path", no_backup=None)
    assert seen == [(slot, link_if(), 1 << slot, active)] and link_if()
    assert _round("spare", got) == got


@pytest.mark.parametrize("code,want", [("", None), ("off", "off"), ("no_gw", "no_gw"), ("wait", "wait"),
                                       ("DUMMY", "wait")])
def test_an_ordinary_slot_is_not_probed_and_carries_the_reason_without_backup(services, monkeypatch, code, want):
    monkeypatch.setattr(services, "_spare_verdict", lambda g, a: pytest.fail("зонд обычного слота"))
    monkeypatch.setattr(services, "reserve_rf_no_backup_code", lambda: code)
    got = _r(services).spare(1, True)
    assert got == rm.Spare(kind="none", verdict=None, no_backup=want)


# ── резерва нет: шлюз, сервер без пары, гостевой экземпляр ────────────────────

@pytest.fixture()
def gwsvc(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "gw.db"))
    db.init_schema()
    yield GatewayServices(db)
    db.close()


@pytest.fixture(params=["gateway", "unpaired", "guest"])
def where(request, monkeypatch):
    """Объект, на котором договор резерва собран, где пары нет, и слот шлюза на нём
    (у шлюза слотов нет — `None`; у гостевого экземпляра строка слота пришла с базой)."""
    if request.param == "gateway":
        return request.getfixturevalue("gwsvc"), None
    services = request.getfixturevalue("services")
    slot = _gw_slot(services, request.getfixturevalue("make_active_client"))
    if request.param == "guest":
        monkeypatch.setattr(config, "GUEST", True)
        assert services.guest_install_refusals() == []
    return services, slot


@pytest.fixture()
def nowhere(where):
    return where[0]


def _prior(ns, name, *args, default=None):
    """Как прежний вызывающий: тела нет — его «ничего»."""
    return getattr(ns, name)(*args) if hasattr(ns, name) else default


def test_without_a_pair_every_read_answers_what_the_previous_caller_got(nowhere):
    r = _r(nowhere)
    assert _prior(nowhere, "reserve_refuse_if_away") is None
    assert r.away_guard() == rm.AwayVerdict(why=None, peer="") and r.away_refused()[1] is None
    assert _prior(nowhere, "reserve_refusal", Exception("DUMMY")) is None and r.refusal("DUMMY") is None
    assert _prior(nowhere, "reserve_hosting", default=False) is False and r.hosting() is False
    assert r.pair_alive() is False
    assert (_prior(nowhere, "reserve_after_version", "5.0.0", "5.0.0") or {}) == {}
    assert r.after_version("5.0.0", "5.0.0") is None
    assert (_prior(nowhere, "reserve_main_status") or {}) == {} and r.main_status() is None
    assert (_prior(nowhere, "reserve_rf_no_backup_why") or "") == ""
    assert r.spare(1, True) == rm.Spare(kind="none", verdict=None, no_backup=None)


def test_without_a_pair_the_sections_of_a_slot_are_empty_as_the_bodies_answered(where):
    nowhere, slot = where
    r = _r(nowhere)
    if slot is None:
        assert r.gw_sections(1) == rm.GwSections(reserve=None, quorum=None), "у шлюза разделов от пары нет"
        assert r.section(object()) is None and r.quorum(object()) is None
        return
    gw = nowhere.db.gateway(slot)
    assert (nowhere.gwcfg_reserve(gw), nowhere.gwcfg_quorum(gw)) == (None, None)
    assert r.gw_sections(slot) == rm.GwSections(reserve=None, quorum=None)


def test_without_a_pair_the_actions_do_nothing(nowhere, monkeypatch):
    from awgbot.runtime import rsvactions
    sent = []
    monkeypatch.setattr(rsvactions, "run_threadsafe", lambda actions: sent.append(actions))
    keys = nowhere.rsv_get("rsv_keys") if hasattr(nowhere, "rsv_get") else None
    r = _r(nowhere)
    for seconds in (None, 0, 120):
        r.quorum_pause(seconds)
    r.gw_snapshot_in(1, VIEW)
    r.snapshot_in(1, {"w": "see"})
    for why in ("removed", "replaced"):
        r.after_gateway_change(why)
    assert sent == [], "слово паузы без пары"
    if keys is not None:
        assert nowhere.rsv_get("rsv_keys") == keys, "поколение ключа переезда без пары"


# ── типы ответов и провод ─────────────────────────────────────────────────────

def test_every_answer_of_the_executor_goes_over_the_wire(services, monkeypatch):
    monkeypatch.setattr(services, "reserve_paired", lambda: True)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "DUMMY-peer")
    r = _r(services)
    for op, value in (("away_guard", r.away_guard()), ("refusal", rm.Refusal(why="away", peer="DUMMY-peer")),
                      ("hosting", r.hosting()), ("pair_alive", r.pair_alive()), ("main_status", r.main_status()),
                      ("spare", r.spare(1, False)), ("after_version", r.after_version("5.0.0", "5.0.0"))):
        assert _round(op, value) == value, op


def test_the_module_is_on_the_socket_of_the_agent(services):
    assert isinstance(services.agent.reserve, reserve_ops.Reserve) and services.agent.reserve.ns is services
    assert "reserve" in {name for name, _api, _impl in serve.modules(services.agent)}
    assert {n for n in serve.dispatcher(services.agent).ops if n.startswith("reserve.")} == {
        f"reserve.{n}" for n in OPS}


def test_the_guest_instance_assembles_the_module_over_its_own_object(services, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    assert services.agent.reserve is not None and services.agent.reserve.ns is services


@pytest.mark.parametrize("op", sorted(OPS))
def test_every_operation_is_closed_on_the_wire_and_reaches_no_body(services, monkeypatch, op):
    called = []
    for name in BODIES:
        monkeypatch.setattr(services, name, lambda *a, _n=name, **k: called.append(_n))
    services.ensure_admin_client()
    assert set(WIRE) == set(OPS)
    s = Session("cli")
    s.part, s.greeted = "cli", True
    got = serve.dispatcher(services.agent).handle(s, Request(f"reserve.{op}", WIRE[op],
                                                             Meta("cli:root", idem=f"k-{op}"), 1))[0]
    assert got.error is not None and got.error.name in ("denied", "unknown_op"), got
    assert called == [], "операция с провода дошла до тела"
