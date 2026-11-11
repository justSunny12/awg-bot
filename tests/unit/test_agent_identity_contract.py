"""Модуль идентичности агента: исполнитель по договору, ответы через кодек,
секреты вне журнала и отказов, актор из вызова диспетчера.

Цена ошибки: исполнитель не по договору — диспетчер не соберёт модуль на
старте агента у людей; ответ, который кодек не передаёт, — вызов ломается на
первом настоящем запросе; код или секрет ключа в журнале или в данных отказа —
журнал и провод раздают доступ; актор не из вызова — код предъявляется «за
другого».
"""
from __future__ import annotations

import json
import logging

import pytest

from awgbot.agent.identity.api import Api
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.proto import hello
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import ops_of, same_signature
from tests.identstand import Stand, tg
from tests.protokit import make_greeter

pytestmark = pytest.mark.unit

OPS = sorted(ops_of(Api, "identity"))


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


@pytest.mark.parametrize("name", OPS)
def test_the_executor_has_every_operation_of_the_contract_with_its_signature(name):
    same_signature(f"identity.{name}", getattr(Api, name), getattr(Identity, name))


def _answers(stand: Stand) -> dict[str, object]:
    """Ответ каждой операции на настоящем пути — для круга через кодек."""
    out: dict[str, object] = {}
    i = stand.ident
    out["admin_code"] = i.admin_code("first")
    stand.actor = "telegram:1"
    out["claim"] = i.claim(out["admin_code"].code)
    stand.actor = "cli:root"
    out["admin_put"] = i.admin_put([tg(1, "Анна", "anna"), tg(2)])
    out["admin"] = i.admin()
    out["code_issue"] = i.code_issue("profile", 7)
    out["code_live"] = i.code_live("profile", 7)
    out["code_retarget"] = i.code_retarget("profile", 7, 8)
    out["code_drop"] = i.code_drop("profile", 8)
    pid = stand.user(500)
    out["label_put"] = i.label_put("telegram", "500", "Вера", "vera")
    out["peer_admin_put"] = i.peer_admin_put([tg(900)])
    out["peer_admin"] = i.peer_admin()
    out["get"] = i.get(pid)
    out["of_binding"] = i.of_binding("telegram", "1")
    out["apikey_issue"] = i.apikey_issue(pid)
    out["apikey_verify"] = i.apikey_verify(out["apikey_issue"].key)
    out["apikey_revoke"] = i.apikey_revoke(out["apikey_issue"].id)
    out["apikey_list"] = i.apikey_list()
    out["participant_drop"] = i.participant_drop(pid)
    return out


def test_every_answer_goes_through_the_codec_and_comes_back_equal(stand):
    answers = _answers(stand)
    assert sorted(answers) == OPS
    for name, value in answers.items():
        codec = MethodCodec(getattr(Api, name), owner="identity")
        wire = json.loads(json.dumps(codec.encode_result(value)))
        assert codec.decode_result(wire) == value, name
    assert answers["claim"].dropped == [] and answers["apikey_list"][0].revoked_at is not None


def test_codes_and_secrets_stay_out_of_the_journal_and_the_refusals(stand, caplog):
    caplog.set_level(logging.DEBUG)
    secrets: list[str] = []
    refusals: list[ApiError] = []

    def refused(fn, *a):
        with pytest.raises(ApiError) as e:
            fn(*a)
        refusals.append(e.value)

    i = stand.ident
    first = i.admin_code("first").code
    secrets.append(first)
    stand.actor = "telegram:1"
    i.claim(first)
    refused(i.claim, first)
    stand.actor = "cli:root"
    add = i.admin_code("add").code
    secrets.append(add)
    stand.tick(601)
    stand.actor = "telegram:2"
    refused(i.claim, add)                                               # срок вышел
    invite = i.code_issue("profile", 7).code
    secrets.append(invite)
    stand.refuse["profile"] = ApiError("failed", {"why": "has_access"})
    refused(i.claim, invite)
    refused(i.claim, invite[:-1])
    del stand.refuse["profile"]
    pid = i.claim(invite).participant
    key = i.apikey_issue(pid)
    secret = key.key[len(f"awg_{key.id}_"):]
    secrets += [key.key, secret]
    i.apikey_verify(key.key)
    refused(i.apikey_verify, key.key[:-1] + ("A" if key.key[-1] != "A" else "B"))
    refused(i.apikey_verify, key.key + "x")
    i.apikey_revoke(key.id)
    refused(i.apikey_verify, key.key)
    assert caplog.records, "журнал молчит — проверять нечего"
    text = caplog.text + "".join(str(r.args) for r in caplog.records)
    shown = [repr(e) + str(e) + json.dumps(e.data, ensure_ascii=False) for e in refusals]
    for s in secrets:
        assert s not in text
        assert all(s not in x and s[1:] not in x for x in shown)
    assert len(refusals) == 7


def test_the_default_actor_is_the_actor_of_the_dispatcher_call(stand):
    assert call_actor() is None                                        # вне вызова — никого
    code = stand.ident.code_issue("profile", 7).code
    ident = Identity(stand.kernel, clock=Clock(now=lambda: stand.at), completes={"profile": lambda c: None})
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}),
                   greeter=make_greeter(), actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)})
    d.add("identity", Api, ident)
    sessions = {}
    for client in ("bot", "cli"):
        sessions[client] = Session(client)
        resp, _ = d.handle(sessions[client], Request("hello", hello.request_params(client), Meta(), 0))
        assert resp.error is None, resp.error
    resp, _ = d.handle(sessions["cli"], Request("identity.claim", {"code": code}, Meta("cli:root"), 1))
    assert (resp.error.name, resp.error.data) == ("denied", {"why": "not_telegram"})
    resp, _ = d.handle(sessions["bot"], Request("identity.claim", {"code": code}, Meta("telegram:321"), 2))
    assert resp.error is None, resp.error
    assert resp.result["purpose"] == "profile" and resp.result["fresh"] is True
    assert stand.ident.of_binding("telegram", "321").id == resp.result["participant"]
    resp, _ = d.handle(sessions["cli"], Request("identity.admin_code", {"mode": "first"}, Meta("cli:root"), 3))
    assert resp.error is None
    assert stand.rows("SELECT created_by FROM claims WHERE purpose = 'admin'") == [("cli:root",)]
