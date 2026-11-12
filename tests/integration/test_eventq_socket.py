"""Очередь событий на сокете агента (`notify.eventq` в `awgbot/agent/serve.py`) и команда
`awg-bot events` против живого сокета — на сервере AWG и на шлюзе.

- сборка: модуль очереди на сокете обеих сборок; из его действий терминалу открыто подтверждение
  показа, чтения — все; актор не терминала — отказ;
- подтверждение — в журнале действий от `cli:root`; повтор под тем же ключом второй раз не
  исполняется;
- `events --pending` в терминале: строка доставлена подписчиком `cli`, действие «после доставки»
  исполнено (отметка пропущенной копии месяца); без терминала — ни того, ни другого; событие
  пользователя ждущим администратора не считается;
- на шлюзе: `events --pending` и `events` поверх сокета агента шлюза.

Цена ошибки: показ в терминале без действия «после доставки» — уведомление о пропущенной копии
приходит снова каждый месяц; подтверждение мимо журнала действий — не найти, кто «прочитал»
уведомление; на шлюзе без бота нет команды — уведомления шлюза не прочесть вовсе.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import os
from typing import AsyncIterator

import pytest

from awgbot.agent import serve
from awgbot.agent.backups import _events
from awgbot.agent.kernel.events import To
from awgbot.agent.notify.eventq.model import Waiting
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import kind_of, ops_of
from awgbot.runtime import agentsock, gwrelay
from tests.protokit import sock_dir
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gw_id1_admin as _id1
from tools import agentcli, events

pytestmark = pytest.mark.integration

conf_dir, svc, host, env_file = _apply.conf_dir, _apply.svc, _apply.host, _id1.env_file
ROOT = "cli:root"
MISSED = {"month": "2026-10", "has_gateways": False}


def _session() -> Session:
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return s


def _call(d, method: str, params: dict | None = None, *, actor: str | None = ROOT, idem: str | None = None):
    return d.handle(_session(), Request(method, params or {}, Meta(actor, idem=idem), 1))[0]


def _journal(s) -> list[tuple[str, str, str]]:
    with s.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _row(s, seq: int) -> tuple[str, str]:
    with s.agent.kernel.tx() as cur:
        state, by = cur.execute("SELECT state, acked_by FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()
    return str(state), str(by)


def _missed(services) -> int:
    [seq] = services.agent.events.emit(ev.evt_backup_missed, "", MISSED)
    return seq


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
async def _live(s, monkeypatch, *, gateway: bool = False) -> AsyncIterator[str]:
    """Сокет агента; «root» — процесс теста (настоящий uid 0 здесь не нужен)."""
    me = os.geteuid()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if cred.uid == me else None)
    if gateway:
        gwrelay.bind(asyncio.get_running_loop())
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        assert await agentsock.ensure(s, path)
        try:
            yield path
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)
            if gateway:
                gwrelay.unbind()


def _link(path: str) -> agentcli.Keyed:
    c = _Clock()
    return agentcli.connect(path, sleep=c.sleep, clock=c.now)


async def _run(fn, *args, **kw) -> int:
    return await asyncio.to_thread(fn, *args, **kw)


# ── сборка ──────────────────────────────────────────────────────────────────

def _open(d, agent) -> tuple[set[str], set[str]]:
    acts, reads = set(), set()
    for name, api, _impl in serve.modules(agent):
        if name != "notify.eventq":
            continue
        for op, fn in ops_of(api, name).items():
            full = f"{name}.{op}"
            if "cli" in d.ops[full].clients:
                (acts if kind_of(fn) == "act" else reads).add(full)
    return acts, reads


def test_the_queue_is_served_on_the_server_with_the_ack_open(services):
    d = serve.dispatcher(services.agent)
    assert "notify.eventq" in {name for name, _api, _impl in serve.modules(services.agent)}
    assert _open(d, services.agent) == ({"notify.eventq.ack"},
                                        {"notify.eventq.recent", "notify.eventq.pending"})


def test_the_queue_is_served_on_the_gateway_with_the_ack_open(svc):
    d = serve.dispatcher(svc.agent)
    assert _open(d, svc.agent) == ({"notify.eventq.ack"}, {"notify.eventq.recent", "notify.eventq.pending"})


@pytest.mark.parametrize("actor", ["telegram:100", "apikey:k1", None])
def test_no_other_actor_reads_or_acknowledges(services, actor):
    services.ensure_admin_client()
    seq = _missed(services)
    d = serve.dispatcher(services.agent)
    for method, params in (("notify.eventq.pending", {}), ("notify.eventq.ack", {"seqs": [seq]})):
        got = _call(d, method, params, actor=actor, idem="k-other")
        assert got.error is not None and got.error.name == "denied", got
    assert _row(services, seq) == ("new", "")


def test_an_ack_is_journaled_and_a_repeat_under_the_key_is_not_a_second_one(services):
    services.ensure_admin_client()
    seq = _missed(services)
    d = serve.dispatcher(services.agent)
    assert _call(d, "notify.eventq.pending").error is None
    first = _call(d, "notify.eventq.ack", {"seqs": [seq]}, idem="k-ack")
    again = _call(serve.dispatcher(services.agent), "notify.eventq.ack", {"seqs": [seq]}, idem="k-ack")
    assert first.error is None and first.result == 1 and again.result == 1, (first, again)
    assert _journal(services) == [(ROOT, "notify.eventq.ack", "ok")]
    assert _row(services, seq) == ("acked", "cli")


# ── команда на сервере ──────────────────────────────────────────────────────

async def test_pending_in_a_terminal_delivers_by_the_terminal_and_runs_the_after_ack(services, monkeypatch):
    services.ensure_admin_client()
    seq = _missed(services)
    [user] = services.agent.events.emit(ev.evt_reserveSwitch_user_moved, "plain", {}, to=[To("user", 7)])
    out = _Tty()
    async with _live(services, monkeypatch) as path:
        rc = await _run(events.main, ["--pending"], caller=_link(path), out=out)
        again = _Tty()
        rc2 = await _run(events.main, ["--pending"], caller=_link(path), out=again)
    assert rc == agentcli.RC_OK and rc2 == agentcli.RC_OK
    assert ev.evt_backup_missed in out.getvalue() and ev.evt_reserveSwitch_user_moved not in out.getvalue()
    assert _row(services, seq) == ("acked", "cli") and _row(services, user) == ("new", "")
    assert services.db.get_state(_events.NOKEY_KEY) == MISSED["month"]
    assert again.getvalue().rstrip("\n") == events.pending_text(Waiting(items=(), more=0), "", shown=True)
    assert (ROOT, "notify.eventq.ack", "ok") in _journal(services)


async def test_pending_without_a_terminal_leaves_it_waiting(services, monkeypatch, capsys):
    services.ensure_admin_client()
    seq = _missed(services)
    out = io.StringIO()
    async with _live(services, monkeypatch) as path:
        rc = await _run(events.main, ["--pending"], caller=_link(path), out=out)
    assert rc == agentcli.RC_OK and ev.evt_backup_missed in out.getvalue()
    assert capsys.readouterr().err.strip() == events.NOT_SHOWN
    assert _row(services, seq) == ("new", "") and not services.db.get_state(_events.NOKEY_KEY)
    assert all(r[1] != "notify.eventq.ack" for r in _journal(services))


async def test_the_last_events_show_the_outcome_and_acknowledge_nothing(services, monkeypatch):
    services.ensure_admin_client()
    seq = _missed(services)
    out = _Tty()
    async with _live(services, monkeypatch) as path:
        rc = await _run(events.main, ["--last", "5", "--area", "backup"], caller=_link(path), out=out)
    assert rc == agentcli.RC_OK
    [entry] = services.agent.eventq.recent(5, "backup", 0)
    assert out.getvalue().rstrip("\n") == events.last_text([entry], "backup")
    assert _row(services, seq) == ("new", "") and _journal(services) == []


# ── команда на шлюзе ────────────────────────────────────────────────────────

async def test_events_on_the_gateway(svc, monkeypatch):
    _id1._name_admin(svc, "111")
    [seq] = svc.agent.events.emit(ev.evt_gateway_bot_token_switched)
    listed, shown = _Tty(), _Tty()
    async with _live(svc, monkeypatch, gateway=True) as path:
        rc_last = await _run(events.main, [], caller=_link(path), out=listed)
        rc = await _run(events.main, ["--pending"], caller=_link(path), out=shown)
    assert rc_last == agentcli.RC_OK and rc == agentcli.RC_OK
    assert ev.evt_gateway_bot_token_switched in listed.getvalue()
    assert ev.evt_gateway_bot_token_switched in shown.getvalue()
    assert _row(svc, seq) == ("acked", "cli")
    assert (ROOT, "notify.eventq.ack", "ok") in _journal(svc)
