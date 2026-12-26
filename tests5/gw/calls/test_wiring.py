"""Вызовы сервера по каналу на собранной роли шлюза: класс клиента провода агента, его акторы и операции.

Цена ошибки: класс «сервер по каналу» с правилом акторов шире человека пустил бы цикл интерфейса или терминал с
чужой машины; операции, открытые классу не по входу «из чата», отдали бы серверу внутренние операции шлюза
(отправку слов канала, ключи) или операции терминала; провод, не поставивший свой диспетчер в место вызовов,
оставил бы вкладку шлюза без ответа навсегда; повтор тем же ключом через хранилище ключей шлюза исполнил бы
действие второй раз.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent import roles, serve
from awgbot.agent.gw.calls.model import CLASS, NAME
from awgbot.agent.gw.calls.part import Part
from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.wiring import Halt
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from tests5.roles._make import assemble, place

from ._kit import ADMIN, ADMIN_ID, Wire, req


def _rig(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, actor=call_actor)
    rig.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject=ADMIN_ID, label="", handle="")])
    rig.disp = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                                log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    return rig


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _rig(tmp_path, monkeypatch)


def _part(rig) -> tuple[Part, Wire]:
    wire = Wire()
    part = Part(channel=wire, identity=rig.assembled.of("identity").api, seat=rig.assembled.calls, halt=Halt())  # type: ignore[arg-type]
    part.opened(None)                                                                             # type: ignore[arg-type]
    return part, wire


def _ask(rig, body: dict) -> dict:
    import json
    part, wire = _part(rig)
    part.words()["call"]({"id": "0123456789abcdef", "req": json.dumps(body)})
    assert wire.wait(1)
    return json.loads(wire.sent[0][2]["resp"])


def _session() -> Session:
    s = Session(CLASS)
    s.greeted = True
    return s


def test_the_wire_puts_its_dispatcher_into_the_calls_seat(rig):
    assert rig.assembled.calls is not None and rig.assembled.calls.get() is rig.disp


def test_the_channel_of_the_gateway_has_the_calls_part(rig):
    names = [p.name() for p in place(rig, "gw.channel.parts").get()]
    assert NAME in names


def test_the_server_role_has_no_calls_seat(tmp_path, monkeypatch):
    assert assemble(tmp_path, monkeypatch, role="server").assembled.calls is None


def test_the_class_takes_only_a_person_from_the_chat(rig):
    assert serve.ACTORS[CLASS] == ("telegram:",)
    for actor in (None, "adapter:telegram", "cli:root"):
        resp, _ = rig.disp.handle(_session(), Request("gw.channel.state", {}, Meta(actor=actor), 1))
        assert resp is not None and resp.error is not None and (resp.error.name, resp.error.data.get("why")) == \
            ("denied", "actor"), actor


def test_the_administrator_reads_through_the_channel(rig):
    resp = _ask(rig, req("gw.channel.state"))
    assert resp["result"]["online"] is False


def test_internal_operations_are_unknown_to_the_class(rig):
    for op in ("gw.channel.send", "gw.channel.queue", "gw.channel.queue_drop", "identity.admin_put"):
        assert _ask(rig, req(op))["error"]["message"] == "unknown_op", op


def test_terminal_operations_are_unknown_to_the_class(rig):
    assert _ask(rig, req("identity.admin_code"))["error"]["message"] == "unknown_op"


def test_operations_of_the_server_role_are_unknown_to_the_class(rig):
    served = {f"{m}.{op}" for m, ops in rig.assembled.served.items() for op in ops}
    server_only = sorted({f"{d.name}.{op}" for d in roles.defs("server") for op in d.api.SERVED.get("server", ())}
                         - served)
    assert server_only
    assert _ask(rig, req(server_only[0]))["error"]["message"] == "unknown_op"


def test_a_person_who_is_not_the_administrator_is_refused_where_the_rule_lets_anyone(rig):
    resp = _ask(rig, req("access.whoami", actor="telegram:77"))
    assert (resp["error"]["message"], resp["error"]["data"]["why"]) == ("denied", "role")


def test_a_repeat_with_the_same_key_is_kept_by_the_store_of_the_gateway(tmp_path, monkeypatch):
    from awgbot.agent.gw.mon.ops import Mon

    ran = []

    def repair(self) -> Reasserted:
        ran.append(1)
        return Reasserted("done")

    monkeypatch.setattr(Mon, "repair", repair)
    rig = _rig(tmp_path, monkeypatch)
    body = req("gw.mon.repair", idem="rep-1")
    first = _ask(rig, body)
    second = _ask(rig, {**body, "id": 2})
    assert "error" not in first, first
    assert second.get("result") == first["result"]
    con = sqlite3.connect(rig.kernel.path)
    try:
        done = con.execute("SELECT COUNT(*) FROM action_log WHERE op = 'gw.mon.repair'").fetchone()[0]
    finally:
        con.close()
    assert done == 1 and ran == [1], "повтор тем же ключом исполнил действие второй раз"
