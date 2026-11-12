"""Сессия сопряжения у стоящего агента шлюза: наружу — только слова сопряжения.

Стоящий агент (монитор тикает, у канала исходящие наготове) подключается в слот
командой подключения. Сервер в сессии сопряжения разбирает только ответы смены
ключей и рвёт сессию на любом другом слове — вместе с ней пропадает код на экране
шлюза, и первый набранный человеком код «мёртвый». Признак сессии сопряжения — у
клиента канала; отправка (`_send`) его проверяет; не ушедшее сейчас уходит в
обычной сессии после сопряжения.

Сети нет: сервер на том конце — `_Vps` из `_linkclient_session_common`.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from awgbot.runtime import guestlink, linkclient
from awgbot.util import gwlink
from tests.unit import _linkclient_session_common as _c
from tests.unit._linkclient_session_common import KEY, SN, _Agent, _Conn, _reply

pytestmark = pytest.mark.unit

conf, vps, gateway_role = _c.conf, _c.vps, _c.gateway_role

JOIN_ID = "0123456789abcdef"
GUARD_S = 10            # предохранитель ожиданий: сами ожидания — событий, не сроков


class _Standing(_Agent):
    """Стоящий агент: всё, что канал умеет отправить, наготове; join_eph_in ждёт
    разрешения теста — окно между писателем и разбором первого слова."""

    def __init__(self):
        super().__init__()
        self.pairing = True
        self.cfg_pending = {"gen": 3, "hash": "ab" * 8, "applied": ["env"], "wait": {}, "declined": {},
                            "failed": {}}
        self.upd_pending = {"id": "u1", "state": "done"}
        self.in_eph = threading.Event()
        self.go = threading.Event()
        self.kept = 0

    # сопряжение
    def join_hello(self):
        return {"join": JOIN_ID, "eph": "DUMMY"} if self.pairing else {}

    def join_active(self):
        return self.pairing

    def join_state(self):
        return {"state": "pairing" if self.pairing else "done"}

    def join_eph_in(self, msg):
        self.in_eph.set()
        self.go.wait(GUARD_S)

    def join_done_pending(self):
        return {"id": JOIN_ID}

    # исходящие всех видов
    def gateway_claim_if_needed(self):
        return "DUMMY-CLAIM"

    def services_local(self):
        return [{"name": "nas", "kind": "smb"}]

    def services_nudge_due(self):
        return True

    def own_pending_events(self):
        return "r1", [{"op": "add", "list": "tunnel", "value": "example.org"}]

    def own_unsent(self):
        return True

    def own_nudge_due(self):
        return True

    def cfg_ack_pending_get(self):
        return dict(self.cfg_pending)

    def cfg_ack_pending_clear(self):
        self.cfg_pending = {}

    def upd_ack_pending(self):
        return dict(self.upd_pending)

    def upd_ack_clear(self):
        self.upd_pending = {}

    def keep_hello(self):
        return {}

    def keep_section(self):
        return ""

    def keep_due(self):
        return True

    def keep_block(self):
        return {"hash": "0" * 16}

    def keep_sent(self, block):
        self.kept += 1


class _Waiting(_Conn):
    """Сервер сказал свои слова и молчит; `reading` — клиент сделал всё, что делает
    после них, и читает следующее (в сессии сопряжения — уже в её цикле)."""

    def __init__(self, lines):
        super().__init__(lines, hang=True)
        self.reading = asyncio.Event()

    async def readline(self) -> bytes:
        if not self.lines:
            self.reading.set()
        return await super().readline()


def _kinds(conn: _Conn) -> list[str]:
    return [gwlink.unpack(KEY, line, nonce=SN).get("t") for line in conn.written[1:]]


async def _everything(client: linkclient.LinkClient, agent: _Standing) -> None:
    """Все пути исходящего: такт монитора, операция из чата, снимок, сервисы, свои
    списки, ответы на документ и набор, копия настроек, итог сопряжения, пометка,
    слово кворума серверу."""
    await linkclient.on_tick(agent)
    await linkclient.poke(agent)
    await client.push(full=True)
    await client.push_services()
    await client.push_own()
    await client.flush_cfg_ack()
    await client.flush_upd_ack()
    client._keep_ready = True
    await client.keep_push(force=True)
    await client._maybe_join_done()
    await client._maybe_claim()
    await guestlink.run_actions(agent, [("link", "qview", {"epoch": 1})])


async def test_a_standing_agent_sends_only_pairing_words_and_the_rest_after(vps, gateway_role):
    agent = _Standing()
    client = linkclient.LinkClient(agent)
    linkclient._client = client
    conn = _Waiting([_reply(KEY, "join_eph", {"eph": "DUMMY", "slot": 1})])
    vps.sessions.append(conn)
    task = asyncio.create_task(client._connect_once())
    client._task = task                                   # ensure() из такта не заводит второго
    try:
        # окно: писатель уже выставлен, первое слово сервера ещё разбирается
        assert await asyncio.to_thread(agent.in_eph.wait, GUARD_S)
        assert client._writer is not None and client._pairing
        await _everything(client, agent)
        agent.go.set()
        # цикл сопряжения: такт пришёл, пока сессия ждёт кода
        await asyncio.wait_for(conn.reading.wait(), GUARD_S)
        await _everything(client, agent)
        assert _kinds(conn) == [], f"в сессию сопряжения ушло не своё: {_kinds(conn)}"
        assert agent.cfg_pending and agent.upd_pending and not agent.kept, "отложенное пропало"
        # ответ смены ключей — слово сопряжения: уходит
        assert await client.send_rekey_answer({"id": "a1b2c3d4e5f6", "state": "ready"})
        assert _kinds(conn) == ["link_ack"]
    finally:
        agent.go.set()
        conn.close()
        await asyncio.wait_for(task, GUARD_S)
    assert client._writer is None and not client._pairing
    # после сопряжения — обычная сессия: снимок и всё отложенное уходят
    agent.pairing = False
    plain = vps.answers()
    await client._connect_once()
    kinds = _kinds(plain)
    for kind in ("cfg_ack", "upd_ack", "snap", "svc", "own_ev", "join_done", "claim"):
        assert kind in kinds, (kind, kinds)
    assert kinds.index("snap") < kinds.index("svc"), kinds
    assert not agent.cfg_pending and not agent.upd_pending


async def test_a_join_hello_answered_by_a_plain_session_is_not_a_pairing_session(vps, gateway_role):
    """hello с join, а сервер уже на постоянных ключах и ответил ролью — сессия
    обычная: снимок такта уходит."""
    agent = _Standing()
    agent.go.set()
    client = linkclient.LinkClient(agent)
    conn = _Waiting([_reply(KEY, "role", {"active": True})])
    vps.sessions.append(conn)
    task = asyncio.create_task(client._connect_once())
    client._task = task
    linkclient._client = client
    try:
        await asyncio.wait_for(conn.reading.wait(), GUARD_S)
        assert not client._pairing and "snap" in _kinds(conn), _kinds(conn)
        before = len(conn.written)
        agent.snap = {**agent.snap, "egress_ok": False}
        await linkclient.on_tick(agent)
        assert "delta" in _kinds(conn)[before - 1:], _kinds(conn)
    finally:
        conn.close()
        await asyncio.wait_for(task, GUARD_S)
