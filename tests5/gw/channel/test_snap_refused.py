"""Снимок, который не собирается по словарю, не рвёт сессию: положенный монитором — отвергнут до того, как канал его
запомнит (ответ «не ушло», прежний хороший остаётся, строка журнала раз на причину подряд); сбой сборки снимка на
просьбу сервера — сессия живёт без снимка.

Цена ошибки: плохой снимок, запомненный каналом, рвёт каждую следующую сессию — шлюз «мигает» раз в минуту, сервер
держит устаревшие факты, ни одна сторона об этом не говорит; либо журнал шлюза забит одной строкой каждым тактом.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.gw.channel import push
from awgbot.agent.wire.gwchan import kinds

from ._make import WAIT_S, snap, wait

LOGGER = "awgbot.agent.gw.channel"


@pytest.fixture
def refuse_bad(monkeypatch):
    """Словарь отвергает снимок с меткой загрузки `bad*` (причина — сама метка): сборка типом договора такого поля
    не даёт, а отказ словаря — то самое, что проверяется."""
    real = kinds.build

    def build(kind, body):
        boot = body.get("boot_id")
        if kind in ("snap", "delta") and isinstance(boot, str) and boot.startswith("bad"):
            raise kinds.WordError("form", boot)
        return real(kind, body)
    monkeypatch.setattr(kinds, "build", build)


def _warnings(caplog) -> int:
    return sum(1 for r in caplog.records if r.name.startswith(LOGGER) and r.levelno == logging.WARNING)


def test_a_refused_snapshot_without_a_session_is_not_kept(ch, refuse_bad):
    ch.run()
    ch.api.snapshot_put(snap(egress_ok=True))
    assert ch.api.snapshot_put(snap(boot_id="bad", egress_ok=False)) is False
    ch.open()
    got = ch.mark()
    assert [m.kind for m in got] == ["snap"], [m.kind for m in got]
    assert got[0].body["egress_ok"] is True and got[0].body["boot_id"] == "b0", got[0].body


def test_a_refused_snapshot_in_a_session_keeps_it_and_the_next_good_one_goes_as_a_delta(ch, refuse_bad):
    srv = ch.open()
    ch.api.snapshot_put(snap(egress_ok=True))
    assert [m.kind for m in ch.mark()] == ["snap"]
    assert ch.api.snapshot_put(snap(boot_id="bad", egress_ok=False)) is False
    assert ch.mark() == [], "отвергнутый снимок ушёл"
    assert ch.api.state().online is True and ch.runner.error is None
    assert ch.api.snapshot_put(snap(lan_addr="192.168.50.7")) is True
    (delta,) = ch.mark()
    assert delta.kind == "delta", delta.kind
    assert {k: v for k, v in delta.body.items() if k != "rev"} == {"lan_addr": "192.168.50.7"}, delta.body
    assert delta.body["rev"] == 2, delta.body
    srv.say("ask", {"what": "snap"})
    whole = srv.take("snap")
    assert whole.body["lan_addr"] == "192.168.50.7" and whole.body["boot_id"] == "b0", whole.body


def test_a_refusal_goes_to_the_journal_once_per_reason_in_a_row(ch, refuse_bad, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    ch.run()
    before = _warnings(caplog)
    for _ in range(3):
        assert ch.api.snapshot_put(snap(boot_id="bad1")) is False
    assert _warnings(caplog) == before + 1, "одна причина подряд записана не один раз"
    ch.api.snapshot_put(snap(boot_id="bad2"))
    assert _warnings(caplog) == before + 2, "новая причина не записана"
    ch.api.snapshot_put(snap())
    ch.api.snapshot_put(snap(boot_id="bad2"))
    assert _warnings(caplog) == before + 3, "причина после годного снимка не записана снова"


def test_a_snapshot_failure_on_the_server_asking_keeps_the_session(ch, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    ch.scene.part("p", ["lists_ok"])
    srv = ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    real = push.snapshot
    hit = threading.Event()

    def broken_once(ctx, sess, *, full: bool, endpoint: str) -> bool:
        if not hit.is_set():
            hit.set()
            raise RuntimeError("DUMMY")
        return real(ctx, sess, full=full, endpoint=endpoint)
    monkeypatch.setattr(push, "snapshot", broken_once)
    before = _warnings(caplog)
    srv.say("ask", {"what": "snap"})
    assert hit.wait(WAIT_S), "просьба о снимке не дошла до сборки"
    assert ch.mark() == [], "снимок ушёл, хотя не собрался"
    assert ch.api.state().online is True and ch.runner.error is None
    # строку пишет поток чтения после того, как сборка упала, — позже, чем тест узнаёт о самом вызове
    assert wait(lambda: _warnings(caplog) == before + 1, WAIT_S), "сбой снимка на просьбу сервера не записан"
    srv.say("lists_ok", {"hash": "a" * 64})
    assert wait(lambda: ch.scene.words("p")), "сессия перестала разбирать слова сервера"
    srv.say("ask", {"what": "snap"})
    assert srv.take("snap").kind == "snap"
