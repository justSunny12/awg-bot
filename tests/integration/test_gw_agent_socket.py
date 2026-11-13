"""Сокет агента на шлюзе (awgbot/agent/serve.py над агентом шлюза,
awgbot/runtime/agentsock.py) и команды терминала шлюза поверх него.

- сборка: на сокете шлюза — идентичность, права, договор шлюза и очередь событий;
  класс клиента один — `cli`; открыты все чтения и из действий только перечень
  шлюза (ответ на вопрос, восстановление, код администратора и то, что открыто
  серверу), остальные действия закрыты;
- кто вправе: класс — только uid 0 и не процессу юнита гостевой зоны; актор —
  только `cli:root`; посторонний закрыт до привета;
- хуки ядра: ответ на вопрос — в журнале действий от `cli:root`; повтор под тем
  же ключом отдаёт прежний исход и новой сборкой над той же базой, второй раз не
  исполняется (иначе второй ответ был бы «уже решено»);
- команды против живого сокета над настоящим агентом шлюза: `ask` — список,
  `accept` с набранным именем шлюза, второму — «уже решено»; `repair`;
  `call gw.health`;
- ответ серверу сразу: открыта сессия канала — очередь `cfg_ack` уходит после
  ответа с терминала, не дожидаясь новой сессии; нет сессии — ответ остаётся в
  очереди.

Цена ошибки: сокет шлюза, открытый не root, — любой пользователь шлюза решает,
кому верит шлюз; ответ мимо журнала — смену администраторов шлюза из терминала
потом не найти; повтор после обрыва, исполненный вторым ответом, — команда
говорит «уже решено» о своём же ответе.

Хост шлюза — `_Host` теста документа конфигурации; база и идентичность —
настоящие; файл окружения — во временном каталоге.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
from typing import Any, AsyncIterator

import pytest

from awgbot.agent import serve
from awgbot.agent.gw.model import Check, Health, Repaired
from awgbot.common.gwchan import id1
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.fds import Cred
from awgbot.runtime import agentsock, gwrelay, linkclient
from tests.protokit import sock_dir
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gw_id1_admin as _id1
from tools import agentcli, ask, call, repair
from awgbot.domain.gateway.agentmods import gw

pytestmark = pytest.mark.integration

conf_dir, svc, host, env_file = _apply.conf_dir, _apply.svc, _apply.host, _id1.env_file
ROOT = "cli:root"
HOST = "gw-test"


def _session() -> Session:
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return s


def _call(d, method: str, params: dict | None = None, *, actor: str | None = ROOT, idem: str | None = None):
    return d.handle(_session(), Request(method, params or {}, Meta(actor, idem=idem), 1))[0]


def _journal(s) -> list[tuple[str, str, str]]:
    with s.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _asked(s) -> str:
    """Вопрос об администраторах шлюза: стоит 111, сервер прислал 222."""
    return _id1._asked(s, [_id1.tg("222")])


# ── сборка ──────────────────────────────────────────────────────────────────

def test_the_gateway_socket_serves_identity_access_and_the_gateway_contract(svc):
    d = serve.dispatcher(svc.agent)
    served = {name.rpartition(".")[0] for name in d.ops}
    assert served == {name for name, _api, _impl in serve.modules(svc.agent)} == {"identity", "access", "gw",
                                                                                   "notify.eventq", "settings"}
    assert d.classes == serve.CLASSES == frozenset({"cli", "bot"})


def test_only_the_gateway_acts_are_open_and_every_read_is(svc):
    d = serve.dispatcher(svc.agent)
    open_acts, closed_acts, reads = set(), [], 0
    for name, api, _impl in serve.modules(svc.agent):
        for op, fn in ops_of(api, name).items():
            full = f"{name}.{op}"
            allowed = "cli" in d.ops[full].clients
            if kind_of(fn) == "act":
                (open_acts.add(full) if allowed else closed_acts.append(full))
            else:
                assert allowed, f"чтение {full} закрыто терминалу шлюза"
                reads += 1
    assert open_acts == {a for a in serve.GW_ACTS if a in d.ops}
    assert {"gw.answer", "gw.repair", "identity.admin_code"} <= open_acts and reads >= 3
    assert serve.ACTS < serve.GW_ACTS, "терминалу шлюза закрыто то, что открыто терминалу сервера"
    got = _call(d, closed_acts[0], {}, idem="k0")
    assert got.error is not None and got.error.name == "unknown_op", f"{closed_acts[0]} дошло до модуля"


@pytest.mark.parametrize("uid, unit, cls", [(0, "session-3.scope", "cli"), (1000, "session-3.scope", None),
                                            (0, "awg-bot-guest.service", None)])
def test_the_class_on_the_gateway_is_root_outside_the_zone_units(uid, unit, cls, monkeypatch):
    monkeypatch.setattr(serve, "unit_of", lambda pid: unit)
    assert serve.classify(Cred(uid=uid, gid=uid, pid=4242)) == cls


@pytest.mark.parametrize("actor", ["telegram:111", "apikey:k1", None])
def test_the_terminal_of_the_gateway_names_no_other_actor(svc, host, actor):
    want = _asked(svc)
    got = _call(serve.dispatcher(svc.agent), "gw.answer",
                {"section": "admin", "server_print": want, "accept": True}, actor=actor, idem="k1")
    assert got.error is not None and got.error.name == "denied", got
    assert _id1._telegram(svc) == ["111"] and svc.cfg_questions() == ["admin"]


# ── хуки ядра ───────────────────────────────────────────────────────────────

def test_an_answer_is_journaled_and_a_read_is_not(svc, host, env_file):
    want = _asked(svc)
    d = serve.dispatcher(svc.agent)
    assert _call(d, "gw.questions").error is None
    got = _call(d, "gw.answer", {"section": "admin", "server_print": want, "accept": True}, idem="k-log")
    assert got.error is None and got.result["state"] == "ok", got
    assert _journal(svc) == [(ROOT, "gw.answer", "ok")]
    assert _id1._telegram(svc) == ["222"] and _id1._root_is_admin(svc)


def test_a_repeat_under_the_same_key_gives_the_same_outcome_even_after_a_restart(svc, host, env_file):
    want = _asked(svc)
    params = {"section": "admin", "server_print": want, "accept": False}
    first = _call(serve.dispatcher(svc.agent), "gw.answer", params, idem="k-same")
    again = _call(serve.dispatcher(svc.agent), "gw.answer", params, idem="k-same")   # новая сборка, та же база
    assert first.error is None and again.error is None and first.result == again.result
    assert first.result["state"] == "ok", "повтор исполнен вторым ответом"
    assert [r for r in _journal(svc) if r[1] == "gw.answer"] == [(ROOT, "gw.answer", "ok")]
    other = _call(serve.dispatcher(svc.agent), "gw.answer", params, idem="k-other")
    assert other.result["state"] == "stale"


# ── живой сокет и команды ───────────────────────────────────────────────────

class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


@contextlib.asynccontextmanager
async def _live(s, monkeypatch, *, root: bool = True) -> AsyncIterator[str]:
    """Сокет агента шлюза; «root» — процесс теста (настоящий uid 0 здесь не нужен)."""
    me = os.geteuid()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if root and cred.uid == me else None)
    monkeypatch.setattr(agentcli, "hostname", lambda: HOST)
    gwrelay.bind(asyncio.get_running_loop())
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        assert await agentsock.ensure(s, path)
        try:
            yield path
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)
            gwrelay.unbind()


def _link(path: str) -> agentcli.Keyed:
    c = _Clock()
    return agentcli.connect(path, sleep=c.sleep, clock=c.now)


async def _run(fn, *args, **kw) -> int:
    return await asyncio.to_thread(fn, *args, **kw)


async def test_ask_lists_accepts_and_the_list_is_empty_after(svc, host, env_file, monkeypatch, capsys):
    _asked(svc)
    async with _live(svc, monkeypatch) as path:
        listed = await _run(ask.main, [], caller=_link(path))
        shown = capsys.readouterr().out
        accepted = await _run(ask.main, ["accept", "admin"], caller=_link(path), stdin=_Tty(f"{HOST}\n"))
        out = capsys.readouterr()
        empty = await _run(ask.main, [], caller=_link(path))
        after = capsys.readouterr().out
    assert listed == agentcli.RC_OK and "sudo awg-bot ask accept admin" in shown and "222" in shown
    assert accepted == agentcli.RC_OK, out.err
    assert _id1._telegram(svc) == ["222"] and _id1._root_is_admin(svc)
    assert empty == agentcli.RC_OK and after.strip() == ask.listing([])
    assert (ROOT, "gw.answer", "ok") in _journal(svc)


class _AnsweredMeanwhile(_Tty):
    """Пока человек набирает имя шлюза, администратор отвечает в чате бота шлюза."""

    def __init__(self, s, text: str) -> None:
        super().__init__(text)
        self.s = s

    def readline(self, *a: Any) -> str:
        assert gw(self.s).cfg.answer("admin", False)["ok"]
        return super().readline(*a)


async def test_the_second_to_answer_is_told_it_is_already_decided(svc, host, env_file, monkeypatch, capsys):
    _asked(svc)
    async with _live(svc, monkeypatch) as path:
        rc = await _run(ask.main, ["accept", "admin"], caller=_link(path), stdin=_AnsweredMeanwhile(svc, f"{HOST}\n"))
        late = await _run(ask.main, ["keep", "admin"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == ask.RC_STALE and late == ask.RC_STALE, out.err
    assert _id1._telegram(svc) == ["111"], "второй ответ применён поверх первого"
    assert [r for r in _journal(svc) if r[1] == "gw.answer"] == [(ROOT, "gw.answer", "ok")], \
        "«уже решено» — исход операции, а не отказ: в журнале одна строка ok"


async def test_accept_without_a_terminal_changes_nothing(svc, host, env_file, monkeypatch, capsys):
    _asked(svc)
    async with _live(svc, monkeypatch) as path:
        rc = await _run(ask.main, ["accept", "admin"], caller=_link(path), stdin=io.StringIO(f"{HOST}\n"))
    assert rc == agentcli.RC_REFUSED and capsys.readouterr().out == ""
    assert _id1._telegram(svc) == ["111"] and svc.cfg_questions() == ["admin"] and _journal(svc) == []


async def test_repair_over_the_socket(svc, monkeypatch, capsys):
    done: list[int] = []

    def fixed() -> Repaired:
        done.append(1)
        return Repaired(ok=True)
    monkeypatch.setattr(svc.agent.host, "repair", fixed)
    _id1._name_admin(svc, "111")
    async with _live(svc, monkeypatch) as path:
        rc = await _run(repair.main, [], caller=_link(path))
    assert rc == agentcli.RC_OK and done == [1], capsys.readouterr().err
    assert _journal(svc) == [(ROOT, "gw.repair", "ok")]


async def test_call_gw_health_answers_json_over_the_socket(svc, monkeypatch, capsys):
    health = Health(link_up=True, handshake_age_s=7, egress_ok=None,
                    checks=[Check(name="DUMMY-check", ok=None, detail="", group="link")],
                    at="2026-11-12T12:00:00+03:00")  # type: ignore[arg-type]
    monkeypatch.setattr(svc.agent.mon, "health", lambda: health)
    _id1._name_admin(svc, "111")
    async with _live(svc, monkeypatch) as path:
        rc = await _run(call.main, ["gw.health"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK, out.err
    got = json.loads(out.out)
    assert got["link_up"] is True and got["egress_ok"] is None and got["checks"][0]["ok"] is None


async def test_a_stranger_gets_no_commands(svc, host, monkeypatch, capsys):
    _asked(svc)
    async with _live(svc, monkeypatch, root=False) as path:
        rc = await _run(ask.main, [], caller=_link(path))
    assert rc == agentcli.RC_ABSENT and path in capsys.readouterr().err


# ── ответ серверу сразу ─────────────────────────────────────────────────────

class _Channel:
    """Клиент канала процесса: открыта ли сессия и что ушло из очереди."""

    def __init__(self, s, live: bool) -> None:
        self.s = s
        self._writer = object() if live else None
        self.flushed: list[dict] = []
        self.done = asyncio.Event()

    async def flush_cfg_ack(self) -> bool:
        self.flushed.append(await asyncio.to_thread(self.s.cfg_ack_pending_get))
        await asyncio.to_thread(self.s.cfg_ack_pending_clear)
        self.done.set()
        return True


async def test_an_answer_from_the_terminal_reaches_the_server_now(svc, host, env_file, monkeypatch, capsys):
    want = _asked(svc)
    channel = _Channel(svc, live=True)
    monkeypatch.setattr(linkclient, "_client", channel)
    async with _live(svc, monkeypatch) as path:
        rc = await _run(ask.main, ["keep", "admin"], caller=_link(path))
        await asyncio.wait_for(channel.done.wait(), 10)
    assert rc == agentcli.RC_OK, capsys.readouterr().err
    assert channel.flushed[0]["declined"] == {"admin": want} and svc.cfg_ack_pending_get() == {}
    assert want == id1.admin_print([_id1.tg("222")])


async def test_without_a_session_the_answer_waits_in_the_queue(svc, host, env_file, monkeypatch, capsys):
    want = _asked(svc)
    channel = _Channel(svc, live=False)
    monkeypatch.setattr(linkclient, "_client", channel)
    async with _live(svc, monkeypatch) as path:
        rc = await _run(ask.main, ["keep", "admin"], caller=_link(path))
    assert rc == agentcli.RC_OK, capsys.readouterr().err
    assert channel.flushed == [] and svc.cfg_ack_pending_get()["declined"] == {"admin": want}
