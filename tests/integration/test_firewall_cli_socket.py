"""Фильтр входа на сокете агента: исполнитель для терминала (`awgbot/runtime/fwterm.py`) и
сборка сокета (`awgbot/agent/serve.py`, `awgbot/runtime/agentsock.py`).

- без исполнителя для терминала действия модуля файервола с провода закрыты, как прочие
  действия, которые доводит прежний слой; с ним открыты ровно его действия, чтения — все;
- живой сокет, поднятый службой, несёт исполнителя: `awg-bot firewall …` над настоящим
  сокетом доходит до модуля, действие — в журнале действий от имени терминала;
- модуля файервола в сборке нет (шлюз, гостевой экземпляр) — нет и исполнителя.

Цена ошибки: действие файервола, открытое с провода без исполнителя, — проба без
сообщения в чате, человек без SSH не видит кнопки отката; сокет без исполнителя —
команда терминала отказывает там, где должна работать.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from awgbot.agent import serve
from awgbot.agent.firewall import api as firewall_api
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import kind_of, ops_of
from awgbot.runtime import agentsock, fwterm
from tests.protokit import sock_dir

pytestmark = pytest.mark.integration

ROOT = "cli:root"
FW_ACTS = serve.TERMINAL_ACTS["firewall"]
GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "firewall_cli_golden.json"


def _ask(d, method: str, params: dict | None = None, *, idem: str | None = None):
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return d.handle(s, Request(method, params or {}, Meta(ROOT, idem=idem), 1))[0]


def _open_acts(d, agent) -> set[str]:
    out = set()
    for name, api, _impl in serve.modules(agent):
        for op, fn in ops_of(api, name).items():
            full = f"{name}.{op}"
            if kind_of(fn) == "act" and "cli" in d.ops[full].clients:
                out.add(full)
    return out


def test_without_the_terminal_executor_the_firewall_acts_are_closed(services):
    services.ensure_admin_client()
    d = serve.dispatcher(services.agent)
    assert not _open_acts(d, services.agent) & FW_ACTS
    got = _ask(d, "firewall.rollback", {}, idem="k-rb")
    assert got.error is not None and got.error.name == "unknown_op", got


def test_with_the_terminal_executor_exactly_its_acts_open(services):
    d = serve.dispatcher(services.agent, terminal=fwterm.terminal(services))
    assert _open_acts(d, services.agent) == set(serve.ACTS) | FW_ACTS
    assert isinstance(d.ops["firewall.state"].fn.__self__, fwterm.TerminalFirewall)
    reads = [f"firewall.{op}" for op, fn in ops_of(firewall_api.Api, "firewall").items() if kind_of(fn) == "read"]
    assert all("cli" in d.ops[n].clients for n in reads)


def test_a_build_without_the_firewall_module_has_no_executor(services, monkeypatch):
    agent = services.agent
    monkeypatch.setattr(type(agent), "__setattr__", object.__setattr__, raising=False)
    object.__setattr__(agent, "firewall", None)                  # как у гостевого экземпляра и шлюза
    assert fwterm.terminal(services) == {}
    d = serve.dispatcher(agent, terminal=fwterm.terminal(services))
    assert not any(n.startswith("firewall.") for n in d.ops)


async def test_the_command_reaches_the_module_over_the_live_socket(services, monkeypatch, capsys):
    """Сокет, который поднимает служба, — с исполнителем: откат без пробы отвечает словами
    команды, действие записано в журнал действий от имени терминала."""
    from awgbot.common import config, settings
    from tools import agentcli
    from tools import firewall as fw
    services.ensure_admin_client()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if cred.uid == os.geteuid() else None)
    monkeypatch.setattr(config, "ROLE", "main")
    monkeypatch.setattr(settings, "init", lambda d: None)
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        try:
            assert await agentsock.ensure(services, path)
            caller = await asyncio.to_thread(agentcli.connect, path)
            rc = await asyncio.to_thread(fw.main, ["rollback"], caller=caller)
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)
    out = capsys.readouterr().out
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["rollback_none"][0]
    assert (rc, out) == (golden["rc"], golden["out"])
    with services.agent.kernel.tx() as cur:
        rows = [tuple(r) for r in cur.execute("SELECT actor, op FROM action_log ORDER BY rowid")]
    assert (ROOT, "firewall.rollback") in rows, rows
