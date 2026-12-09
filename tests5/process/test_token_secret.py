"""Токен бота, прошедший диспетчер с ключом повтора, — секрет: его нет ни в журнале действий, ни в данных отказа, ни
в хранилище ключей повтора (ни значением, ни в отпечатке запроса) — у смены токена бота сервера
(`channels.telegram.adapter_put`) и у токена бота шлюза (`slots.bot_put`).

Цена ошибки: токен бота оседает в базе на сутки (хранилище повторов) или навсегда (журнал действий); отпечаток с
токеном внутри перебирается по известному номеру бота.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent import serve
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.slots import api as slots_api
from awgbot.proto import masks
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests5.roles._make import Rig

TOKEN = "123456789:" + "DUMMYsecretDUMMYsecret"
OTHER = "123456789:" + "DUMMYotherDUMMYotherXX"
OPS = {"channels.telegram.adapter_put": {}, "slots.bot_put": {"slot": 1}}
API = {"channels.telegram.adapter_put": telegram_api.Api.adapter_put, "slots.bot_put": slots_api.Api.bot_put}
REFUSAL = {"why": "token", "check": "refused"}


@pytest.mark.parametrize("op", sorted(OPS))
def test_the_token_is_masked_in_the_request_print_before_it_is_kept(op):
    """Отпечаток запроса строится из параметров, где секретные листья заменены пометкой: токен — секрет по типу
    договора, а не по имени параметра."""
    fn = API[op]
    codec = MethodCodec(fn, owner=fn.__module__)
    assert "token" in codec.secret_types, "токен бота — не секрет в договоре операции"
    shown = repr(masks.printable(codec.secret_types, {**OPS[op], "token": TOKEN}))
    assert TOKEN not in shown and TOKEN.split(":")[1] not in shown


def _client(rig: Rig, op: str) -> tuple[InProc, str]:
    rule = rig.assembled.rules[op]
    cls, actor = ("cli", "cli:root") if not rule.via or "cli" in rule.via else ("bot", "telegram:5")
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client=cls, part=cls, via=serve.PART)
    client.hello()
    return client, actor


def _cells(rig: Rig) -> list[str]:
    conn = rig.kernel.conn()
    out: list[str] = []
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in conn.execute(f'SELECT * FROM "{table}"').fetchall():
            out.extend(str(v) for v in tuple(row) if v is not None)
    return out


@pytest.mark.parametrize("rig", ["server"], indirect=True)
@pytest.mark.parametrize("op", sorted(OPS))
def test_the_token_reaches_neither_the_journal_nor_the_refusal_nor_the_repeat_store(rig, monkeypatch, op):
    module, name = op.rsplit(".", 1)
    calls: list[str] = []

    def refuse(*args: Any, **kw: Any) -> Any:
        calls.append(str(kw.get("token", args[-1] if args else "")))
        raise ApiError("failed", dict(REFUSAL))
    monkeypatch.setattr(rig.assembled.of(module).api, name, refuse)
    monkeypatch.setattr(rig.assembled.guard, "authorize", lambda session, actor, op: None)
    client, actor = _client(rig, op)
    with pytest.raises(RemoteError) as first:
        client.call(op, {**OPS[op], "token": TOKEN}, actor=actor, idem="k-secret")
    assert (first.value.name, first.value.data) == ("failed", REFUSAL)
    assert TOKEN not in repr(first.value.data)
    # другой токен под тем же ключом — тот же исход без исполнения: значения токена в отпечатке запроса нет
    with pytest.raises(RemoteError) as again:
        client.call(op, {**OPS[op], "token": OTHER}, actor=actor, idem="k-secret")
    assert (again.value.name, again.value.data) == ("failed", REFUSAL), "токен вошёл в отпечаток запроса"
    assert calls == [TOKEN]
    logged = rig.kernel.conn().execute("SELECT COUNT(*) FROM action_log WHERE op = ?", (op,)).fetchone()[0]
    assert logged, "журнал действий не записал отказ — искать токен не в чем"
    stored = _cells(rig)
    assert stored, "в базе нет ни строки — проверять нечего"
    for token in (TOKEN, OTHER):
        assert not [c for c in stored if token in c or token.split(":")[1] in c], "токен бота осел в базе"
