"""Запрос с адресатом (слот шлюза) на проводе агента сервера: сторож до отправки и отправка каналу слота.

Сторож: только класс `bot` (чат), администратор по `serve.RELAY_RULE`, только операции роли шлюза, открытые серверу по
каналу (`serve.gateway_ops`: те же, что диспетчер шлюза открывает классу «сервер по каналу»); прочие — `unknown_op`,
как незнакомые. Запрос или пачка уходит шлюзу одной строкой провода — одним вызовом `slots.relay` — без адресата, с
тем же актором, ключом и номером; срок — класс времени операций без запаса сервера. Действие — строка журнала
действий сервера с целью `slot:N` и исходом ответа шлюза; действие шлюза без последствий для данных (замер) —
строкой только отказ в праве. У шлюза адресата нет: `frame{why: to}`.

Канал слота здесь подставной (`slots.relay`); сам канал — `tests5/slots/channel/test_calls.py`.

Цена ошибки: не администратор или цикл бота доходит до агента шлюза; операция, закрытая чату на шлюзе (или только
сервера), уходит шлюзу; карточка шлюза — несколько слов вместо одного; «кто нажал Восстановить на шлюзе» в журнале
сервера не найти; сервер отвечает «ответа нет» позже, чем клиент перестаёт ждать.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.access.model import Rule
from awgbot.agent.gw.calls.model import CLASS
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.common import timeouts
from awgbot.proto import frame
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests5.roles._make import Rig, assemble

ADMIN = "telegram:5"
READ, ACT = "firewall.filter", "peers.restart"           # чтение есть и у сервера; действие открыто чату шлюза
QUIET = "health.measure"                                  # действие шлюза без строки журнала (`journal=False`)
SERVER_ONLY, CLOSED = "slots.list", "gw.join.begin"      # операция только сервера; операция шлюза только терминалу
SLOT = 3


@pytest.fixture
def srv(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="server")


class Channel:
    """Подставной канал слота: строки, ушедшие шлюзу, и ответ шлюза."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, Any, bool, int]] = []
        self.error: ApiError | None = None
        self.result: Any = {"answer": 1}

    def __call__(self, slot: int, line: str, act: bool, wait_ms: int) -> str:
        got = json.loads(line)
        self.sent.append((slot, got, act, wait_ms))
        if self.error is not None:
            raise self.error
        items = got if isinstance(got, list) else [got]
        out = [{"jsonrpc": "2.0", "id": i["id"], "result": self.result} for i in items]
        return json.dumps(out if isinstance(got, list) else out[0])


def _disp(rig: Rig, monkeypatch: pytest.MonkeyPatch, *, admin: bool = True) -> tuple[Dispatcher, Channel, list[Rule]]:
    chan = Channel()
    checked: list[Rule] = []
    monkeypatch.setattr(rig.assembled.of("slots").api, "relay", chan)
    if admin:
        # у стенда нет администратора: проверку правила подменяем, запоминая, каким правилом звали
        monkeypatch.setattr(rig.assembled.guard, "authorize_rule", lambda s, a, rule: checked.append(rule))
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    return found, chan, checked


def _session(cls: str = "bot") -> Session:
    s = Session(cls)
    s.part, s.greeted = cls, True
    return s


def _req(method: str, ident: int = 1, *, actor: str = ADMIN, idem: str | None = None, dl: int | None = None) -> Request:
    return Request(method, {}, Meta(actor=actor, idem=idem, dl=dl, to=SLOT), ident)


def _err(resp: Any) -> tuple[str, Any]:
    assert resp.error is not None, resp
    return resp.error.name, resp.error.data.get("why")


def _log(rig: Rig) -> list[tuple[str, str, str, str]]:
    return [tuple(r) for r in rig.kernel.conn().execute("SELECT actor, op, target, outcome FROM action_log")]


# ── сторож ───────────────────────────────────────────────────────────────────

def test_a_person_without_the_admin_role_does_not_reach_the_gateway(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch, admin=False)
    resp, _ = found.handle(_session(), _req(READ))
    assert _err(resp) == ("denied", "role")
    assert not chan.sent


def test_the_rule_is_an_admin_from_the_chat(srv, monkeypatch):
    found, _, checked = _disp(srv, monkeypatch)
    found.handle(_session(), _req(READ))
    assert checked == [serve.RELAY_RULE]
    assert set(serve.RELAY_RULE.roles) == {"admin"} and set(serve.RELAY_RULE.via) == {"telegram"}


def test_the_terminal_does_not_address_a_gateway(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    resp, _ = found.handle(_session("cli"), _req(READ, actor="cli:root"))
    assert _err(resp) == ("denied", "class")
    assert not chan.sent


@pytest.mark.parametrize("op", [SERVER_ONLY, CLOSED, "gw.nothing"])
def test_an_operation_the_gateway_does_not_open_to_the_server_is_unknown(srv, monkeypatch, op):
    found, chan, _ = _disp(srv, monkeypatch)
    resp, _ = found.handle(_session(), _req(op))
    assert _err(resp)[0] == "unknown_op"
    assert not chan.sent


def test_the_operations_sent_are_the_ones_the_gateway_dispatcher_opens_to_the_server(tmp_path, monkeypatch):
    gw = assemble(tmp_path, monkeypatch, role="gateway")
    found = serve.dispatcher(gw.assembled, idem=DbIdem(gw.kernel), log=ActionLog(gw.kernel))
    opened = {name for name, op in found.ops.items() if CLASS in op.clients}
    assert set(serve.gateway_ops()) == opened
    assert READ in opened and ACT in opened and QUIET in opened and CLOSED not in opened
    assert serve.gateway_ops()[ACT][2] and not serve.gateway_ops()[QUIET][2], "пометка журнала не дошла до сервера"


# ── отправка ─────────────────────────────────────────────────────────────────

def test_a_read_goes_to_the_slot_as_one_line_without_the_target(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    resp, _ = found.handle(_session(), _req(READ, 17))
    assert (resp.id, resp.result) == (17, {"answer": 1})
    (slot, sent, act, wait), = chan.sent
    assert (slot, act) == (SLOT, False)
    assert sent["method"] == READ and sent["id"] == 17
    meta = sent["params"]["@"]
    assert meta["actor"] == ADMIN and "to" not in meta, "адресат ушёл шлюзу"
    assert wait == meta["dl"] == timeouts.CLASS_MS["read"] - serve.RELAY_SPARE_MS
    assert not _log(srv), "чтение попало в журнал действий"


def test_the_wait_is_not_longer_than_the_client_asked(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    found.handle(_session(), _req(READ, dl=2000))
    assert chan.sent[0][3] == 2000 - serve.RELAY_SPARE_MS


def test_a_batch_goes_as_one_line_and_an_unknown_item_does_not_stop_the_rest(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    out = found.handle_batch(_session(), [_req(READ, 1), _req(SERVER_ONLY, 2), _req(READ, 3)])
    assert sorted((r.id, r.error.name if r.error else r.result["answer"]) for r in out) == \
        [(1, 1), (2, "unknown_op"), (3, 1)]
    (_, sent, _, _), = chan.sent
    assert isinstance(sent, list) and [i["id"] for i in sent] == [1, 3], "пачка ушла не одним словом"


def test_an_action_carries_its_key_and_is_logged_with_the_slot(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    resp, _ = found.handle(_session(), _req(ACT, idem="cb:1:1", dl=timeouts.CLASS_MS["apply"]))
    assert resp.error is None
    (_, sent, act, wait), = chan.sent
    assert act is True and sent["params"]["@"]["idem"] == "cb:1:1"
    assert wait == timeouts.CLASS_MS["apply"] - serve.RELAY_SPARE_MS
    assert _log(srv) == [(ADMIN, ACT, f"slot:{SLOT}", "ok")]


def test_a_channel_refusal_reaches_every_request_and_the_action_is_logged_with_it(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    chan.error = ApiError("unavailable", {"via": "gateway", "why": "offline"})
    out = found.handle_batch(_session(), [_req(READ, 1), _req(ACT, 2)])
    assert sorted((r.id, r.error.data.get("via"), r.error.data.get("why")) for r in out) == \
        [(1, "gateway", "offline"), (2, "gateway", "offline")]
    assert _log(srv) == [(ADMIN, ACT, f"slot:{SLOT}", "unavailable")]


@pytest.mark.parametrize(("why", "said"), [("role", ("unavailable", "denied")), ("actor", ("unavailable", "denied")),
                                           ("reason", ("denied", "reason"))])
def test_a_gateway_that_does_not_know_the_administrator_is_not_a_change_of_rights(srv, monkeypatch, why, said):
    """Права актора сервер проверил сам: `denied` бот прочёл бы как снятого администратора и не открыл бы карточку,
    с которой шлюз снимают. Прочие отказы шлюза — как есть; в журнале — исход шлюза."""
    found, chan, _ = _disp(srv, monkeypatch)

    def refuse(slot: int, line: str, act: bool, wait_ms: int) -> str:
        got = json.loads(line)
        return json.dumps({"jsonrpc": "2.0", "id": got["id"], "error": {"code": -32011, "message": "denied",
                                                                         "data": {"why": why}}})
    monkeypatch.setattr(srv.assembled.of("slots").api, "relay", refuse)
    found = serve.dispatcher(srv.assembled, idem=DbIdem(srv.kernel), log=ActionLog(srv.kernel))
    resp, _ = found.handle(_session(), _req(ACT))
    assert _err(resp) == said and (said[0] == "denied" or resp.error.data["via"] == "gateway")
    assert _log(srv) == [(ADMIN, ACT, f"slot:{SLOT}", "denied")]


def test_a_quiet_action_of_the_gateway_is_not_written_but_its_refusal_in_right_is(srv, monkeypatch):
    found, chan, _ = _disp(srv, monkeypatch)
    resp, _ = found.handle(_session(), _req(QUIET, idem="cb:1:2"))
    assert resp.error is None and chan.sent[0][2] is True, "замер ушёл шлюзу не действием"
    chan.error = ApiError("unavailable", {"via": "gateway", "why": "offline"})
    found.handle(_session(), _req(QUIET, 2))
    assert _log(srv) == [], "замер на шлюзе попал в журнал действий сервера"

    def refuse(slot: int, line: str, act: bool, wait_ms: int) -> str:
        got = json.loads(line)
        return json.dumps({"jsonrpc": "2.0", "id": got["id"], "error": {"code": -32011, "message": "denied",
                                                                         "data": {"why": "role"}}})
    monkeypatch.setattr(srv.assembled.of("slots").api, "relay", refuse)
    found = serve.dispatcher(srv.assembled, idem=DbIdem(srv.kernel), log=ActionLog(srv.kernel))
    resp, _ = found.handle(_session(), _req(QUIET, 3))
    assert _err(resp) == ("unavailable", "denied")
    assert _log(srv) == [(ADMIN, QUIET, f"slot:{SLOT}", "denied")]


def test_a_broken_answer_is_an_internal_refusal(srv, monkeypatch):
    monkeypatch.setattr(srv.assembled.of("slots").api, "relay", lambda *a: "not json")
    monkeypatch.setattr(srv.assembled.guard, "authorize_rule", lambda *a: None)
    found = serve.dispatcher(srv.assembled, idem=DbIdem(srv.kernel), log=ActionLog(srv.kernel))
    resp, _ = found.handle(_session(), _req(READ))
    assert resp.error.name == "internal"


def test_the_gateway_refuses_an_addressed_request(tmp_path, monkeypatch):
    gw = assemble(tmp_path, monkeypatch, role="gateway")
    found = serve.dispatcher(gw.assembled, idem=DbIdem(gw.kernel), log=ActionLog(gw.kernel))
    resp, _ = found.handle(_session(), _req(READ))
    assert _err(resp) == ("frame", "to")
    assert frame.MAX_TO >= SLOT
