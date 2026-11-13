"""Новая форма канала сквозь обе стороны: сопряжение, документ с разделами
бота и администратора, вопрос об администраторе на шлюзе, ответ root шлюза
операцией договора и сервер, который узнаёт ответ из очереди `cfg_ack`.

Сервер — настоящие Services поверх модели скрипта линка; шлюз — настоящий
GatewayServices (сцена теста подключения командой). Первое сообщение сервера
(`role`) — словами, которые он шлёт шлюзу, назвавшему новую форму; снимок и
документ — тела ровно те, что строит отправитель.

Цена ошибки: описатель из сопряжения не применён — у шлюза нет администратора,
и чат бота шлюза молчит; смена аккаунтов администратора сервера, применённая на
шлюзе молча, — защита шлюза от сервера обнулена; ответ человека, не дошедший до
сервера, — документ уходит шлюзу снова и снова, карточка вечно «ждёт решения».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw import api as gw_api
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.common import config, idwire
from awgbot.common.gwchan import id1
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Meta, Request
from awgbot.util import joinsas
from tests.integration import _join_common as jc
from tests.integration import test_join_end_to_end as e2e
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration
admin, vps = jc.admin, jc.vps
server, pi = e2e.server, e2e.pi


def _role(srv_caps: list[str]) -> dict:
    """Что сервер шлёт первым словом шлюзу, назвавшему новую форму."""
    return {"active": True, "caps": list(id1.server_caps(srv_caps)),
            "adapters": [{"p": "telegram", "handle": "DUMMY_srv_bot", "name": "DUMMY"}]}


def _snapshot(srv, gw) -> None:
    snap = srv.gwlink_snapshot(1) or {}
    assert srv.gwlink_snapshot_in(1, {**snap, "cfg": gw.cfg_fingerprints(), "agent_version": "5.0.0"},
                                  int(snap.get("rev") or 0) + 1, True)


def _root(gw):
    kernel = gw.db._kernel
    with kernel.tx(immediate=True):
        tables.ensure_services(kernel.conn())
    d = Dispatcher(classes=frozenset({"cli"}), primary=frozenset({"cli"}), greeter=None,
                   actor_rules={"cli": ("cli:root",)}, idem=DbIdem(kernel), authorize=gw.agent.access.authorize,
                   authorize_args=gw.agent.access.authorize_args, on_act=ActionLog(kernel).on_act,
                   read_scope=kernel.snapshot)
    d.add("gw", gw_api.Api, gw.agent.gw)
    seq = iter(range(1, 100))

    def call(method: str, **params):
        n = next(seq)
        return d.handle(Session("cli"), Request(f"gw.{method}", params, Meta("cli:root", idem=f"r{n}"), n))[0]
    return call


def _telegram(gw) -> list[str]:
    got = gw.agent.identity.admin()
    return [] if got is None else [b.subject for b in got.bindings if b.provider == "telegram"]


def test_a_new_form_session_reaches_an_applied_admin_section(server, vps, pi, monkeypatch):
    pi.join(server.agent.join.issue()["command"])
    code = e2e._pair(server, pi)
    assert server.agent.join.code(1, server.gwjoin(1)["id"], joinsas.show(code))["result"] == "ok"
    e2e._keys(server, pi)
    assert _telegram(pi.s) == [str(config.ADMIN_ID)], "описатель сопряжения не применён"
    # постоянные ключи: hello шлюза называет новую форму, сервер называет её в ответ
    server.gwlink_session_opened(1, "5.0.0", 2, list(id1.gateway_caps()))
    role = _role(list(id1.gateway_caps()))
    pi.s.set_link_role(True, caps=role["caps"], bot=role["adapters"][0]["handle"])
    assert pi.s.cfg_spoken() and pi.s.link_server_bot() == {"username": "DUMMY_srv_bot"}

    _snapshot(server, pi.s)
    doc = server.gwcfg_due(server.db.gateway(1))
    assert doc is not None and "token" not in doc and doc["bot"] == {"p": idwire.PROVIDER, "token": e2e.TOKEN}
    assert idwire.subjects(doc["admin"]) == [str(config.ADMIN_ID)]
    res = pi.s.apply_cfg(doc)
    assert {"admin", "bot"} <= set(res["ack"]["applied"]) and res["ask"] == [], res["ack"]
    chan(server).cfg.ack_in(1, res["ack"])
    monkeypatch.setattr(config, "BOT_TOKEN", e2e._env_token(pi))       # новый процесс агента прочёл env

    # на сервере у администратора второй аккаунт — шлюз спрашивает, ничего не меняя
    two = [{"p": idwire.PROVIDER, "s": str(config.ADMIN_ID)}, {"p": idwire.PROVIDER, "s": "222000"}]
    monkeypatch.setattr(server.agent.chan.p.identity, "admin_descriptor", lambda: two)
    _snapshot(server, pi.s)
    doc = server.gwcfg_due(server.db.gateway(1))
    assert doc is not None and doc["admin"] == two
    res = pi.s.apply_cfg(doc)
    assert res["ask"] == ["admin"] and _telegram(pi.s) == [str(config.ADMIN_ID)]
    chan(server).cfg.ack_in(1, res["ack"])
    _snapshot(server, pi.s)
    # (обвязка в сцене подставная: env шлюза не встаёт, и его раздел расходится всегда)
    card = chan(server).cfg.card(server.db.gateway(1), server.gwlink_snapshot(1))
    assert card["wait"] == ["admin"] and "admin" not in card["due"], "ждёт решения на шлюзе — раздел уходит снова"

    # root шлюза отвечает на вопрос с отпечатком; ответ серверу — из очереди
    call = _root(pi.s)
    asked = call("questions").result
    assert [q["section"] for q in asked] == ["admin"]
    assert asked[0]["adds"] == [{"subject": "222000", "handle": ""}]
    got = call("answer", section="admin", server_print=asked[0]["server_print"], accept=True)
    assert got.result["state"] == "ok" and _telegram(pi.s) == [str(config.ADMIN_ID), "222000"]
    ack = pi.s.cfg_ack_pending_get()
    chan(server).cfg.ack_in(1, {k: v for k, v in ack.items() if k != "at"})
    pi.s.cfg_ack_pending_clear()
    _snapshot(server, pi.s)
    card = chan(server).cfg.card(server.db.gateway(1), server.gwlink_snapshot(1))
    assert card["wait"] == [] and not {"admin", "bot"} & set(card["due"]) and "admin" not in card["failed"]
    assert server.gwlink_snapshot(1)["cfg"]["admin"] == id1.admin_print(two)
