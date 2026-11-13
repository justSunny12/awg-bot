"""Ответ серверу сразу после ответа с терминала шлюза (`agent/gw/ops.py` порт
`Relay`, `runtime/gwrelay.py`).

- договор шлюза зовёт порт ровно там, где экран бота шлюза отправляет ответ
  сам: ответ на документ встал в очередь — `cfg_ack`; ответ о ключах линка — с
  его телом; копия настроек принята без ошибки — свой блок; восстановление —
  снимок, и при неудаче тоже; «уже решено», «занято», ответ без тела — ничего;
- исполнение порта ставит отправку в цикл процесса и её не ждёт: сессия
  открыта — уходит (очередь `cfg_ack`, свой блок с `force`), нет — ничего (ответ
  ждёт в очереди); ответ о ключах линка — клиенту и без открытой сессии, как из
  чата; цикл не назван или закрыт — ничего, без неожиданной корутины; сбой
  отправки — строка в журнале, не исключение.

Цена ошибки: ответ с терминала ждёт новой сессии — сервер часами показывает
«ждёт решения на шлюзе», хотя решение принято; отправка, ждущая сессию в потоке
исполнителя, держит его до срока, а команда терминала висит.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from awgbot.agent.gw.model import Repaired
from awgbot.agent.gw.ops import Gw
from awgbot.agent.kernel.clock import Clock
from awgbot.runtime import gwrelay, linkclient

pytestmark = pytest.mark.unit

P = "f0" * 32


class _Relay:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def cfg_ack(self) -> None:
        self.calls.append(("cfg_ack",))

    def link_ack(self, reply: dict) -> None:
        self.calls.append(("link_ack", reply))

    def keep_push(self) -> None:
        self.calls.append(("keep_push",))

    def repaired(self) -> None:
        self.calls.append(("repaired",))


class _Rekey:
    def __init__(self, reply: dict | None) -> None:
        self.reply = reply

    def answer(self, accept: bool) -> dict | None:
        return self.reply


class _Cfg:
    """Документ шлюза ровно настолько, насколько его читает договор."""

    def __init__(self, section: str, *, got: dict | None = None, ack: dict | None = None,
                 reply: dict | None = None) -> None:
        self.section = section
        self.got = got or {}
        self.ack = ack
        self.rekey = _Rekey(reply)
        self.put: list[dict] = []

    def questions(self) -> list[str]:
        return [self.section]

    def question(self, section: str) -> dict | None:
        return {"fp": P} if section == "link" else ({"why": "same"} if section.startswith("keep") else {})

    def wait(self) -> dict:
        return {self.section: {"server": P}}

    def pending(self) -> dict:
        return {}

    def mail_parts(self, pending: dict) -> list[str]:
        return []

    def answer(self, section: str, accept: bool) -> dict:
        return self.got

    def answer_ack(self, got: dict) -> dict | None:
        return self.ack

    def ack_pending_put(self, ack: dict) -> None:
        self.put.append(ack)


class _Keep:
    def __init__(self, got: dict) -> None:
        self.got = got

    def ask(self) -> dict:
        return {"hash": P}

    def answer(self, accept: bool) -> dict:
        return self.got


class _Host:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def repair(self) -> Repaired:
        return Repaired(ok=self.ok, why="" if self.ok else "DUMMY")


def _gw(cfg: _Cfg, *, keep: _Keep | None = None, host: _Host | None = None) -> tuple[Gw, _Relay]:
    relay = _Relay()
    return Gw(clock=Clock(), cfg=cfg, keep=keep, host=host or _Host(True), mon=None,  # type: ignore[arg-type]
              relay=relay), relay


# ── договор шлюза зовёт порт ─────────────────────────────────────────────────

@pytest.mark.parametrize("section", ["admin", "uplink", "mail"])
def test_an_answer_queued_for_the_server_is_sent_now(section):
    cfg = _Cfg(section, got={"ok": True, "accepted": True}, ack={"gen": 7, "applied": [section]})
    gw, relay = _gw(cfg)
    assert gw.answer(section, P, True).state == "ok"  # type: ignore[arg-type]
    assert cfg.put == [{"gen": 7, "applied": [section]}] and relay.calls == [("cfg_ack",)]


def test_a_failed_acceptance_still_sends_its_refusal_to_the_server():
    cfg = _Cfg("admin", got={"ok": True, "failed": "DUMMY"}, ack={"gen": 7, "failed": {"admin": "DUMMY"}})
    gw, relay = _gw(cfg)
    assert gw.answer("admin", P, True).state == "failed"
    assert relay.calls == [("cfg_ack",)]


@pytest.mark.parametrize("got, ack", [({"ok": False}, None), ({"ok": True, "busy": True}, None),
                                      ({"ok": True}, None)])
def test_nothing_to_send_sends_nothing(got, ack):
    gw, relay = _gw(_Cfg("uplink", got=got, ack=ack))
    gw.answer("uplink", P, True)
    assert relay.calls == []


def test_another_print_is_stale_and_sends_nothing():
    gw, relay = _gw(_Cfg("admin", got={"ok": True}, ack={"gen": 7}))
    assert gw.answer("admin", "0" * 64, True).state == "stale" and relay.calls == []


def test_the_link_answer_goes_with_its_body():
    reply = {"id": "r1", "state": "ready", "error": ""}
    gw, relay = _gw(_Cfg("link", reply=reply))
    assert gw.answer("link", P, True).state == "ok"
    assert relay.calls == [("link_ack", reply)]
    gw2, relay2 = _gw(_Cfg("link", reply=None))
    assert gw2.answer("link", P, True).state == "stale" and relay2.calls == []


@pytest.mark.parametrize("got, sent", [({"ok": True, "accepted": True}, True), ({"ok": True, "error": "DUMMY"}, False),
                                       ({"ok": False}, False)])
def test_the_own_block_goes_only_after_a_clean_keep_answer(got, sent):
    gw, relay = _gw(_Cfg("keep_same"), keep=_Keep(got))
    gw.answer("keep_same", P, True)
    assert relay.calls == ([("keep_push",)] if sent else [])


@pytest.mark.parametrize("ok", [True, False])
def test_a_repair_sends_the_snapshot_even_when_it_failed(ok):
    gw, relay = _gw(_Cfg("admin"), host=_Host(ok))
    assert gw.repair().ok is ok and relay.calls == [("repaired",)]


def test_without_the_port_the_answer_is_as_before():
    cfg = _Cfg("admin", got={"ok": True}, ack={"gen": 7})
    gw = Gw(clock=Clock(), cfg=cfg, keep=None, host=_Host(True), mon=None)  # type: ignore[arg-type]
    assert gw.answer("admin", P, True).state == "ok" and cfg.put == [{"gen": 7}]


# ── исполнение порта ─────────────────────────────────────────────────────────

class _Client:
    """Клиент канала: что ушло — в `sent`, каждое — событие `done`."""

    def __init__(self, live: bool) -> None:
        self._writer = object() if live else None
        self._keep_ready = False
        self.sent: list[tuple[Any, ...]] = []
        self.done = asyncio.Event()
        self.fail = False

    def _mark(self, *what: Any) -> None:
        self.sent.append(what)
        self.done.set()
        if self.fail:
            raise OSError("DUMMY: broken pipe")

    async def flush_cfg_ack(self) -> bool:
        self._mark("cfg_ack")
        return True

    async def send_rekey_answer(self, reply: dict) -> bool:
        self._mark("link_ack", reply)
        return True

    async def keep_push(self, *, force: bool = False) -> bool:
        self._mark("keep", force, self._keep_ready)
        return True

    async def push(self, *, full: bool = False) -> bool:
        self._mark("snapshot", full)
        return True


@pytest.fixture()
async def bound():
    gwrelay.bind(asyncio.get_running_loop())
    yield
    gwrelay.unbind()


async def _drained(fut) -> None:
    if fut is not None:
        await asyncio.wait_for(asyncio.wrap_future(fut), 5)


async def test_an_open_session_sends_the_queue_and_the_own_block(monkeypatch, bound):
    client = _Client(live=True)
    monkeypatch.setattr(linkclient, "_client", client)
    await _drained(gwrelay._soon("t", gwrelay._cfg_ack))
    await _drained(gwrelay._soon("t", gwrelay._keep_push))
    assert client.sent == [("cfg_ack",), ("keep", True, True)]


async def test_no_session_sends_nothing_but_the_link_answer_still_goes_to_the_client(monkeypatch, bound):
    client = _Client(live=False)
    monkeypatch.setattr(linkclient, "_client", client)
    await _drained(gwrelay._soon("t", gwrelay._cfg_ack))
    await _drained(gwrelay._soon("t", gwrelay._keep_push))
    assert client.sent == []
    reply = {"id": "r1", "state": "declined", "error": ""}
    gwrelay.Relay(services=None).link_ack(reply)
    await asyncio.wait_for(client.done.wait(), 5)
    assert client.sent == [("link_ack", reply)]


async def test_the_relay_does_not_wait_for_the_send(monkeypatch, bound):
    """Порт зовётся из потока исполнителя: возвращается сразу, отправка идёт в цикле."""
    client = _Client(live=True)
    monkeypatch.setattr(linkclient, "_client", client)
    relay = gwrelay.Relay(services=None)
    await asyncio.to_thread(relay.cfg_ack)                # вернулся, не дожидаясь цикла: тот занят этим тестом
    await asyncio.wait_for(client.done.wait(), 5)
    assert client.sent == [("cfg_ack",)]


@pytest.mark.parametrize("live, sent", [(True, [("snapshot", False)]), (False, [])], ids=["session", "no-session"])
async def test_a_shown_pending_list_sends_the_snapshot_delta_only_in_an_open_session(monkeypatch, bound, live, sent):
    """После показа ждущих в терминале — дельта снимка; сессии нет — новая начнётся полным снимком."""
    client = _Client(live=live)
    monkeypatch.setattr(linkclient, "_client", client)
    gwrelay.Relay(services=None).snapshot()
    await _drained(gwrelay._soon("t", gwrelay._snapshot))
    assert client.sent == sent * 2


async def test_a_repair_pokes_the_channel_with_the_services(monkeypatch, bound):
    seen = asyncio.Event()
    got: list[Any] = []

    async def poke(services):
        got.append(services)
        seen.set()
    monkeypatch.setattr(linkclient, "poke", poke)
    marker = object()
    gwrelay.Relay(marker).repaired()
    await asyncio.wait_for(seen.wait(), 5)
    assert got == [marker]


async def test_a_failed_send_is_a_line_in_the_log(monkeypatch, bound, caplog):
    client = _Client(live=True)
    client.fail = True
    monkeypatch.setattr(linkclient, "_client", client)
    fut = gwrelay._soon("t", gwrelay._cfg_ack)
    with pytest.raises(OSError):
        await _drained(fut)
    await asyncio.sleep(0)                                # колбэк завершения — в цикле
    assert any(r.levelno == logging.WARNING and r.name == gwrelay.log.name for r in caplog.records)


def test_without_a_loop_nothing_is_scheduled(monkeypatch):
    gwrelay.unbind()
    made: list[int] = []

    async def coro() -> None:
        made.append(1)
    assert gwrelay._soon("t", coro) is None and made == []


def test_a_closed_loop_schedules_nothing_and_leaves_no_coroutine(recwarn):
    loop = asyncio.new_event_loop()
    loop.close()
    gwrelay.bind(loop)
    try:
        assert gwrelay._soon("t", gwrelay._cfg_ack) is None
        gwrelay.Relay(services=None).link_ack({"id": "r1"})
    finally:
        gwrelay.unbind()
    assert not [w for w in recwarn if "never awaited" in str(w.message)]
