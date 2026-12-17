"""Адресат запроса (`frame.Meta.to` — слот шлюза): поле конверта и диспетчер.

Поле — номер слота 1…`frame.MAX_TO`; иное — отказ `frame{why: to}` разбора. Запрос с адресатом диспетчер не
исполняет сам, даже если такая операция у него есть: после проверки актора отдаёт его крюку `forward`, пачку —
целиком одним вызовом крюка. Крюка нет, адресаты в пачке разные, в пачке есть запрос без адресата, извещение с
адресатом или дескрипторы — отказ `frame{why: to}`, ничего не исполнив.

Цена ошибки: нажатие во вкладке шлюза исполняется на сервере (та же операция есть у обоих — `health`, `firewall`,
`sshaccess`), и администратор видит состояние сервера под видом шлюза или меняет не тот хост; шлюз, получивший
адресованный запрос, пытается переслать его дальше; карточка шлюза уходит несколькими словами вместо одного.
"""
from __future__ import annotations

from typing import Any, Sequence

import pytest

from awgbot.proto import frame
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request, Response
from awgbot.proto.ops import act, read

ACTOR = "telegram:5"


class T:
    def __init__(self) -> None:
        self.runs = 0

    @read
    def look(self) -> int:
        self.runs += 1
        return 7

    @act
    def bump(self) -> int:
        self.runs += 1
        return self.runs


class Hook:
    def __init__(self, answer: Any = 42, drop: bool = False) -> None:
        self.calls: list[tuple[str | None, list[Request], str]] = []
        self.answer, self.drop = answer, drop

    def __call__(self, session: Session, actor: str | None, reqs: Sequence[Request], rid: str) -> list[Response]:
        self.calls.append((actor, list(reqs), rid))
        return [] if self.drop else [Response(r.id, result=self.answer) for r in reqs]


def _disp(forward: Hook | None) -> tuple[Dispatcher, T]:
    impl = T()
    disp = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}),
                      actor_rules={"bot": ("telegram:",)}, forward=forward)
    disp.add("t", impl)
    return disp, impl


def _req(method: str = "t.look", ident: int | None = 1, to: int | None = 3, actor: str = ACTOR, fds: int = 0) -> Request:
    return Request(method, {}, Meta(actor=actor, to=to, fds=fds), ident)


# ── поле конверта ────────────────────────────────────────────────────────────

def test_the_target_goes_over_the_wire_and_back():
    req = _req(to=frame.MAX_TO)
    got = frame.parse(frame.dump(req.to_wire()))
    assert isinstance(got, Request) and got.meta.to == frame.MAX_TO
    assert "to" not in Meta(actor=ACTOR).to_wire(), "запрос без адресата несёт адресат"


@pytest.mark.parametrize("bad", [0, -1, frame.MAX_TO + 1, "3", True, 2.0])
def test_a_target_out_of_form_is_a_frame_refusal(bad):
    wire = {"jsonrpc": "2.0", "id": 1, "method": "t.look", "params": {"@": {"actor": ACTOR, "to": bad}}}
    with pytest.raises(ApiError) as e:
        frame.parse(frame.dump(wire))
    assert (e.value.name, e.value.data.get("why")) == ("frame", "to")


# ── один запрос ──────────────────────────────────────────────────────────────

def test_an_addressed_request_goes_to_the_hook_and_not_to_the_local_operation():
    hook = Hook()
    disp, impl = _disp(hook)
    resp, fds = disp.handle(Session("bot"), _req())
    assert (resp.result, resp.error, fds) == (42, None, [])
    assert impl.runs == 0, "запрос с адресатом исполнен на месте"
    (actor, reqs, rid), = hook.calls
    assert actor == ACTOR and [r.meta.to for r in reqs] == [3] and rid


def test_without_a_hook_an_addressed_request_is_refused_and_not_run():
    disp, impl = _disp(None)
    resp, _ = disp.handle(Session("bot"), _req())
    assert (resp.error.name, resp.error.data.get("why")) == ("frame", "to")
    assert impl.runs == 0


def test_the_actor_rules_of_the_class_apply_before_the_hook():
    hook = Hook()
    disp, _ = _disp(hook)
    resp, _ = disp.handle(Session("bot"), _req(actor="cli:root"))
    assert (resp.error.name, resp.error.data.get("why")) == ("denied", "actor")
    assert not hook.calls


@pytest.mark.parametrize("req", [_req(ident=None), _req(fds=1)], ids=["notice", "fds"])
def test_an_addressed_notice_or_descriptor_is_refused(req):
    hook = Hook()
    disp, impl = _disp(hook)
    resp, _ = disp.handle(Session("bot"), req, ())
    if req.id is not None:
        assert (resp.error.name, resp.error.data.get("why")) == ("frame", "to")
    else:
        assert resp is None
    assert not hook.calls and impl.runs == 0


def test_an_answer_the_hook_did_not_give_is_an_internal_refusal():
    disp, _ = _disp(Hook(drop=True))
    resp, _ = disp.handle(Session("bot"), _req())
    assert resp.error.name == "internal"


def test_a_refusal_of_the_hook_reaches_the_client_as_is():
    class Refusing(Hook):
        def __call__(self, *a: Any) -> list[Response]:
            raise ApiError("unavailable", {"via": "gateway", "why": "offline"})
    disp, _ = _disp(Refusing())
    resp, _ = disp.handle(Session("bot"), _req())
    assert (resp.error.name, resp.error.data) == ("unavailable", {"via": "gateway", "why": "offline"})


# ── пачка ────────────────────────────────────────────────────────────────────

def test_an_addressed_batch_goes_to_the_hook_in_one_call():
    hook = Hook()
    disp, impl = _disp(hook)
    out = disp.handle_batch(Session("bot"), [_req(ident=1), _req("t.bump", ident=2)])
    assert [(r.id, r.result) for r in out] == [(1, 42), (2, 42)]
    assert len(hook.calls) == 1 and [r.id for r in hook.calls[0][1]] == [1, 2]
    assert impl.runs == 0


@pytest.mark.parametrize("second", [_req(ident=2, to=4), _req(ident=2, to=None)], ids=["two_targets", "mixed"])
def test_a_batch_with_more_than_one_target_is_refused_whole(second):
    hook = Hook()
    disp, impl = _disp(hook)
    out = disp.handle_batch(Session("bot"), [_req(ident=1), second])
    assert [(r.id, r.error.name, r.error.data.get("why")) for r in out] == [(1, "frame", "to"), (2, "frame", "to")]
    assert not hook.calls and impl.runs == 0


def test_a_batch_without_targets_runs_here_as_before():
    hook = Hook()
    disp, impl = _disp(hook)
    out = disp.handle_batch(Session("bot"), [_req(ident=1, to=None)])
    assert [(r.id, r.result) for r in out] == [(1, 7)] and impl.runs == 1 and not hook.calls
