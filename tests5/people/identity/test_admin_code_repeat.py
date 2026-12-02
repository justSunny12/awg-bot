"""Код администратора по проводу на повтор: тот же ключ действия получает `failed{shown_once}` и кода не выпускает.

Цена ошибки: повтор доставки команды терминала отдаёт показанный код снова (он лежал бы сутки в таблице исходов) или
выпускает новый и молча гасит показанный — администратор не назначается кодом, который человек видел.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests5.roles._make import Rig, assemble
from tools import agentcli

KEY = "cli-DUMMY.1"


def _link(rig: Rig, cls: str) -> InProc:
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client=cls, part=cls, via=serve.PART)
    client.hello()
    return client


def _kept(rig: Rig) -> str:
    """Всё, что агент хранит о действиях под ключом: исходы, отпечатки, журнал действий."""
    con = sqlite3.connect(rig.kernel.path)
    try:
        return repr([*con.execute("SELECT key, print, outcome FROM kernel_idem").fetchall(),
                     *con.execute("SELECT actor, op, target, outcome FROM action_log").fetchall()])
    finally:
        con.close()


def test_a_repeated_admin_code_is_refused_as_shown_and_the_shown_code_stays_alive(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, role="server", actor=call_actor)
    cli = _link(rig, "cli")
    got, _ = cli.call("identity.admin_code", {"mode": "first"}, actor=agentcli.ACTOR, idem=KEY)
    code = got["code"]
    with pytest.raises(RemoteError) as e:
        cli.call("identity.admin_code", {"mode": "first"}, actor=agentcli.ACTOR, idem=KEY)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "shown_once")
    assert code not in _kept(rig), "код администратора лежит в таблице исходов или журнале"
    _link(rig, "bot").call("identity.claim", {"code": code}, actor="telegram:5", idem="5:1")
    assert rig.assembled.of("identity").api.admin() is not None, "повтор выпустил новый код и погасил показанный"
