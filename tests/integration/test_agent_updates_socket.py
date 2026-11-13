"""Модуль обновлений на сокете агента: чтения отвечают администратору типами договора,
действия терминалу закрыты (перечень открытых действий прежний), ступень, такты, отметка
жизни и переход на выпуск копии с провода закрыты; на гостевом экземпляре чтения
отвечают так, как обещает договор: отказ `guest` или пусто.

Цена ошибки: проверка, ход набора или перезапуск, открытые терминалу мимо доводки
прежнего слоя (уведомления, живое сообщение хода), — обновление всех хостов без слова
администратору; ступень или такт набора с провода — установка мимо порядка набора;
чтение не типом договора — команда терминала падает на кодеке.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as um
from awgbot.common import config
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.integration

ROOT = "cli:root"
OPS = ops_of(updates_api.Api, "updates")
SHA = "ab" * 32
REF = {"tag": "v4.2.0", "asset_url": None, "sha256": SHA, "sig_url": None, "generation": 0}
PLAN = {"kind": "same", "tag": "v4.2.0", "version": "4.2.0", "installed": "4.2.0", "digest": "", "withdrawn": "",
        "release": None}
# действия администратора, ступень, такты, отметка жизни, переход на выпуск копии — с провода закрыты
CLOSED = {
    "check": {}, "mute": {"on": True}, "restart": {}, "fleet_start": {"tag": "v4.2.0"}, "fleet_retry": {},
    "fleet_gw_retry": {"slot": 1}, "apply": {"target": REF}, "tick_check": {}, "on_start": {}, "fleet_tick": {},
    "fleet_hello": {"slot": 1}, "fleet_ack": {"slot": 1, "msg": {"id": "DUMMY", "state": "done"}},
    "fleet_delivered": {"slot": 1, "what": "upd_commit", "body": {"id": "DUMMY"}}, "prev_sweep": {},
    "alive": {"reason": "DUMMY"}, "slot_drop": {"slot": 1}, "after_restore": {"version": "4.2.0"},
    "release_plan": {"version": "4.2.0", "digest": ""}, "release_fetch": {"plan": PLAN},
    "reports_put": {"chat": 1, "message": 2}, "reports_pop": {}, "restart_wait_put": {"chat": 1, "message": 2},
    "restart_wait_pop": {}, "fleet_message_put": {"chat": 1, "message": 2},
}


def _ask(d, method: str, params: dict | None = None, *, idem: str | None = None):
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return d.handle(s, Request(method, params or {}, Meta(ROOT, idem=idem), 1))[0]


def _decoded(op: str, wire):
    return MethodCodec(OPS[op], owner="updates").decode_result(wire)


def test_the_module_is_on_the_socket(services):
    assert "updates" in {name for name, _api, _impl in serve.modules(services.agent)}
    d = serve.dispatcher(services.agent)
    assert {n for n in d.ops if n.startswith("updates.")} == {f"updates.{n}" for n in OPS}


def test_the_open_acts_stay_as_they_were():
    assert not {a for a in serve.ACTS if a.startswith("updates.")}


def test_the_reads_answer_to_the_administrator_as_the_contract_types(services):
    services.ensure_admin_client()
    d = serve.dispatcher(services.agent)
    got = _ask(d, "updates.state")
    assert got.error is None, got
    assert isinstance(_decoded("state", got.result), um.UpdatesState)
    got = _ask(d, "updates.fleet_plan", {"target": ""})
    assert got.error is None, got
    plan = _decoded("fleet_plan", got.result)
    assert isinstance(plan, um.FleetPlan) and plan.run is None
    for op in ("available", "fleet_progress", "fleet_running", "fleet_release", "fleet_gw_target"):
        got = _ask(d, f"updates.{op}")
        assert got.error is None, (op, got)
        _decoded(op, got.result)


@pytest.mark.parametrize("op", sorted(CLOSED))
def test_the_actions_are_closed_on_the_wire(services, op):
    services.ensure_admin_client()
    assert set(CLOSED) == {n for n in OPS} - {"state", "available", "fleet_plan", "fleet_progress", "fleet_card",
                                               "fleet_running", "fleet_release", "fleet_gw_target"}
    got = _ask(serve.dispatcher(services.agent), f"updates.{op}", CLOSED[op], idem=f"k-{op}")
    assert got.error is not None and got.error.name in ("denied", "unknown_op"), got


def test_nothing_ran_behind_a_closed_action(services):
    services.ensure_admin_client()
    d = serve.dispatcher(services.agent)
    for op in ("fleet_start", "restart", "check"):
        _ask(d, f"updates.{op}", CLOSED[op], idem=f"k2-{op}")
    assert services.fleet_run() == {}, "ход набора начат с провода"


@pytest.mark.parametrize("op, params, why", [
    ("fleet_plan", {"target": ""}, um.GUEST),
    ("fleet_card", {"slot": 1}, um.GUEST),
    ("fleet_running", {}, um.GUEST),
    ("fleet_progress", {}, None),
    ("state", {}, None),
])
def test_the_guest_reads_as_the_contract_says(services, monkeypatch, op, params, why):
    services.ensure_admin_client()
    monkeypatch.setattr(config, "GUEST", True)
    got = _ask(serve.dispatcher(services.agent), f"updates.{op}", params)
    if why is None:
        assert got.error is None, got
        answer = _decoded(op, got.result)
        assert answer is None if op == "fleet_progress" else isinstance(answer, um.UpdatesState)
    else:
        assert got.error is not None and got.error.name == "failed" and got.error.data["why"] == why, got
