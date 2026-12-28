"""Снимок шлюза в канале: целиком в новой сессии после приветствия, дальше — только дельта, пустая дельта не уходит
(кроме перевода часов),
два `push` не идут вперемешку; собственные байты канала.

Цена ошибки: тихий шлюз шлёт по снимку каждый такт монитора — канал говорит, когда сказать нечего (маячок, трафик
на линке); дельты двух потоков перемешиваются, и сервер собирает снимок, которого на шлюзе не было; монитор
принимает байты самого канала за выход наружу.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import timedelta

import pytest

from awgbot.agent.gw.channel.model import MSG_OVERHEAD
from awgbot.agent.gw.channel.push import CLOCK_S
from awgbot.agent.gw.host.model import LinkPeer
from awgbot.agent.wire.gwchan import snapshot
from awgbot.proto.errors import ApiError

from ._make import PEER_PUB, snap, wait


def _apply(base: dict, delta: dict) -> dict:
    """Дельта провода поверх снимка: `null` — поле исчезло."""
    out = dict(base)
    for k, v in delta.items():
        if k == "rev":
            continue
        if v is None:
            out.pop(k, None)
        else:
            out[k] = v
    return out


def _facts(body: dict) -> dict:
    return {k: v for k, v in snapshot.sanitize(dict(body)).items() if k not in ("rev", "ts")}


def test_without_a_session_the_snapshot_is_kept_and_nothing_goes(ch):
    ch.run()
    assert ch.api.snapshot_put(snap()) is False


def test_the_first_snapshot_of_a_session_goes_whole_after_the_role(ch):
    ch.run()
    ch.api.snapshot_put(snap(egress_ok=True))
    ch.open()
    got = ch.mark()
    kinds = [m.kind for m in got]
    assert "snap" in kinds and "delta" not in kinds, kinds
    body = dict(next(m for m in got if m.kind == "snap").body)
    assert _facts(body) == _facts(snapshot.pack(_as_wire(snap(egress_ok=True)))), body


def test_a_snapshot_put_in_a_session_without_a_previous_one_goes_whole(ch):
    ch.open()
    assert ch.api.snapshot_put(snap()) is True
    assert [m.kind for m in ch.mark()] == ["snap"]


def test_the_same_snapshot_again_sends_nothing(ch):
    ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    for _ in range(5):
        assert ch.api.snapshot_put(snap()) is False, "пустая дельта «ушла»"
    assert ch.mark() == [], "без изменений в канал ушли слова"


def test_an_hour_of_rest_sends_nothing(ch):
    ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    for _ in range(60):
        ch.advance(60)
        assert ch.api.snapshot_put(snap()) is False
    assert ch.mark() == []


@pytest.mark.parametrize("step", [-600, 600])
def test_a_turned_clock_goes_as_a_bare_delta_once(ch, step):
    """Перевод часов снимка не меняет, а расхождение сервер меряет по моменту конверта: уходит дельта без полей."""
    ch.open()
    ch.api.snapshot_put(snap())
    rev = ch.mark()[0].body["rev"]
    ch.clock.turn(step)
    assert ch.api.snapshot_put(snap()) is True, "о переводе часов сервер не узнает до перемен в снимке"
    assert [(m.kind, dict(m.body)) for m in ch.mark()] == [("delta", {"rev": rev + 1})]
    ch.advance(60)
    assert ch.api.snapshot_put(snap()) is False, "один перевод назван дважды"
    ch.clock.turn(-step)
    assert ch.api.snapshot_put(snap()) is True, "часы вернулись, а сервер об этом не узнает"


def test_a_nudge_of_the_clock_is_not_told_and_nudges_add_up(ch):
    ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    ch.clock.turn(CLOCK_S - 1)
    assert ch.api.snapshot_put(snap()) is False
    ch.clock.turn(CLOCK_S - 1)
    assert ch.api.snapshot_put(snap()) is True


def test_a_change_sends_only_the_changed_fields_with_the_next_rev(ch):
    ch.open()
    ch.api.snapshot_put(snap(egress_ok=True))
    full = dict(ch.mark()[0].body)
    assert ch.api.snapshot_put(snap(egress_ok=False)) is True
    (delta,) = ch.mark()
    assert delta.kind == "delta"
    changed = {k: v for k, v in delta.body.items() if k != "rev"}
    assert changed == {"egress_ok": False}, changed
    assert delta.body["rev"] == full.get("rev", 0) + 1, (full.get("rev"), delta.body["rev"])


def test_a_field_that_disappears_goes_as_null(ch):
    ch.open()
    ch.api.snapshot_put(snap(lan_addr="192.168.50.2"))
    ch.mark()
    s = snapshot.of({k: v for k, v in snapshot.sanitize(_as_wire(snap())).items() if k != "lan_addr"})
    assert ch.api.snapshot_put(s) is True
    (delta,) = ch.mark()
    assert delta.kind == "delta" and delta.body.get("lan_addr", "missing") is None, delta.body


def test_a_new_session_sends_the_whole_snapshot_again(ch):
    srv = ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    ch.redial()
    ch.open()
    assert [m.kind for m in ch.mark()] == ["snap"], "новая сессия не получила снимок целиком"


def test_the_server_asking_for_a_snapshot_gets_it_whole(ch):
    srv = ch.open()
    ch.api.snapshot_put(snap())
    ch.mark()
    srv.say("ask", {"what": "snap"})
    assert srv.take("snap").kind == "snap"


def test_two_pushes_from_two_threads_do_not_interleave(ch):
    """Монитор и правка настройки положили снимок одновременно: дельты по одной, `rev` подряд, сумма — последнее."""
    ch.open()
    ch.api.snapshot_put(snap(lan_addr="192.168.50.200"))
    base = dict(ch.mark()[0].body)
    states = [snap(lan_addr=f"192.168.50.{i}", egress_ok=bool(i % 2)) for i in range(1, 41)]
    put = [_facts(_as_wire(s)) for s in states]
    gate = threading.Barrier(2)

    def push(chunk):
        gate.wait(5)
        for s in chunk:
            ch.api.snapshot_put(s)
    ts = [threading.Thread(target=push, args=(states[i::2],)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    deltas = [m for m in ch.mark() if m.kind == "delta"]
    revs = [d.body["rev"] for d in deltas]
    assert revs == list(range(base.get("rev", 0) + 1, base.get("rev", 0) + 1 + len(deltas))), revs
    total = dict(base)
    for d in deltas:
        total = _apply(total, dict(d.body))
        assert _facts(total) in put, f"после дельты {d.body} у сервера снимок, которого шлюз не клал"
    assert ch.api.snapshot_put(states[-1]) in (True, False)
    tail = [m for m in ch.mark() if m.kind == "delta"]
    for d in tail:
        total = _apply(total, dict(d.body))
    assert _facts(total) == put[-1], "сумма дельт — не последний положенный снимок"


def test_a_new_boot_id_alone_sends_no_delta(ch):
    """Метка загрузки меняется только вместе с новой сессией (её снимок и так целый): в дельту она не идёт, и
    снимок, отличный только ею, не уходит."""
    ch.open()
    ch.api.snapshot_put(snap(boot_id="b0"))
    ch.mark()
    assert ch.api.snapshot_put(snap(boot_id="b1")) is False
    assert ch.api.snapshot_put(snap(boot_id="b2", egress_ok=False)) is True
    (delta,) = ch.mark()
    assert {k: v for k, v in delta.body.items() if k != "rev"} == {"egress_ok": False}, delta.body



def _peer(ch, addr: str, age: int = 0) -> LinkPeer:
    at = ch.scene.clock.now() - timedelta(seconds=age)
    return LinkPeer(pub=PEER_PUB, addr=addr, port=51821, handshake=at.isoformat(), alive=True)


def test_the_first_snapshot_reports_the_live_address_after_dns_recovery(ch):
    ch.run()
    cached = snap(srv_ep="192.0.2.21")
    ch.api.snapshot_put(cached)

    ch.scene.link_peer = _peer(ch, "192.0.2.25")
    srv = ch.open()
    assert srv.take("snap").body["srv_ep"] == "192.0.2.25"
    assert ch.api.snapshot_put(cached) is False
    assert ch.mark() == []


@pytest.mark.parametrize("peer_state", ["absent", "stale", "never", "unread"])
def test_a_full_snapshot_never_reuses_a_cached_address_without_a_fresh_handshake(ch, peer_state):
    ch.run()
    ch.api.snapshot_put(snap(srv_ep="192.0.2.21"))
    if peer_state == "stale":
        ch.scene.link_peer = _peer(ch, "192.0.2.25", age=181)
    elif peer_state == "never":
        ch.scene.link_peer = replace(_peer(ch, "192.0.2.25"), handshake=None)
    elif peer_state == "unread":
        ch.scene.host.reset("link_peer").raises("link_peer", ApiError("unavailable", {"via": "core", "why": "connect"}))
    srv = ch.open()
    assert "srv_ep" not in srv.take("snap").body


def test_a_snapshot_request_reads_the_current_address_and_leaves_the_delta_consistent(ch):
    srv = ch.open()
    ch.scene.link_peer = _peer(ch, "192.0.2.25", age=180)
    assert ch.api.snapshot_put(snap()) is True
    assert srv.take("snap").body["srv_ep"] == "192.0.2.25"
    ch.scene.link_peer = _peer(ch, "192.0.2.30")
    srv.say("ask", {"what": "snap"})
    assert srv.take("snap").body["srv_ep"] == "192.0.2.30"
    ch.scene.link_peer = None
    assert ch.api.snapshot_put(snap()) is True
    assert srv.take("delta").body["srv_ep"] is None


def test_a_snapshot_laid_while_the_session_opens_still_carries_the_live_address(ch):
    """Монитор положил первый снимок, пока открытие сессии ждало `snap_lock`: целиком он уходит с живым адресом."""
    ch.run()
    ch.scene.link_peer = _peer(ch, "192.0.2.25")
    live = ch.api._ctx.live
    real = live.snap_lock

    class Gate:
        armed = True

        def __enter__(self):
            if Gate.armed:                                # первым замок берёт открытие сессии
                Gate.armed = False
                t = threading.Thread(target=ch.api.snapshot_put, args=(snap(),))
                t.start()
                t.join(5)
            return real.__enter__()

        def __exit__(self, *exc):
            return real.__exit__(*exc)

        def locked(self):
            return real.locked()

    live.snap_lock = Gate()
    srv = ch.open()
    assert srv.take("snap").body["srv_ep"] == "192.0.2.25"


def test_a_session_replaced_while_the_monitor_waits_gets_its_own_address(ch):
    """Монитор прочёл адрес в прежней сессии, а пока ждал `snap_lock`, открылась новая: дельта новой сессии несёт
    адрес, прочитанный для неё, а не прежний."""
    old = ch.open()
    ch.api.snapshot_put(snap())
    old.take("snap")
    live = ch.api._ctx.live
    real = live.snap_lock
    reads = iter(["192.0.2.21", "192.0.2.25", "192.0.2.25", "192.0.2.25"])
    ch.scene.host.reset("link_peer").answer_with("link_peer", lambda: _peer(ch, next(reads)))

    class Gate:
        armed = False

        def __enter__(self):
            if Gate.armed and threading.current_thread() is putter:
                Gate.armed = False
                srv = ch.reopen()                     # сессия сменилась, пока монитор ждал замок
                got.append(srv)
                got.append(srv.take("snap"))
            return real.__enter__()

        def __exit__(self, *exc):
            return real.__exit__(*exc)

        def locked(self):
            return real.locked()

    got: list = []
    live.snap_lock = Gate()
    Gate.armed = True
    putter = threading.Thread(target=ch.api.snapshot_put, args=(snap(lan_addr="192.168.50.7"),))
    putter.start()
    putter.join(15)
    srv, first = got
    assert first.body.get("srv_ep") == "192.0.2.25"
    delta = srv.take("delta")
    assert delta.body.get("srv_ep", "192.0.2.25") == "192.0.2.25", delta.body


def test_the_host_is_never_asked_under_the_snapshot_lock(ch):
    """Адрес второй стороны спрашивается у службы хоста вне `snap_lock`: открытие сессии его не ждёт."""
    live = ch.api._ctx.live
    held: list[bool] = []

    def peer():
        held.append(live.snap_lock.locked())
        return _peer(ch, "192.0.2.25")

    ch.scene.host.reset("link_peer").answer_with("link_peer", peer)
    srv = ch.open()
    assert ch.api.snapshot_put(snap()) is True
    assert srv.take("snap").body["srv_ep"] == "192.0.2.25"
    srv.say("ask", {"what": "snap"})
    assert srv.take("snap").body["srv_ep"] == "192.0.2.25"
    assert len(held) >= 3 and not any(held), held


def test_the_channel_counts_its_own_bytes(ch):
    """Байты канала растут с каждым словом в обе стороны и не меньше того, что видел второй конец."""
    srv = ch.open()
    before = ch.api.traffic()
    ch.api.snapshot_put(snap())
    srv.take("snap")                              # снимок `snapshot_put`
    srv.say("ask", {"what": "snap"})
    srv.take("snap")                              # ответ на `ask`: слово сервера разобрано
    ch.mark()
    after = ch.api.traffic()
    assert after.tx > before.tx and after.rx > before.rx, (before, after)
    assert after.tx >= srv.peer.up and after.rx >= srv.peer.down, (after, srv.peer.up, srv.peer.down)


def test_each_word_adds_the_link_overhead_to_both_counters(ch):
    """Слово канала стоит на линке больше своей строки (заголовки, конверт AWG, встречный ACK): каждое слово в любую
    сторону прибавляет накладные к обоим счётчикам — иначе ответы канала сошли бы у монитора за трафик пользователей."""
    srv = ch.open()
    ch.api.snapshot_put(snap())
    srv.take("snap")
    srv.say("ask", {"what": "snap"})
    srv.take("snap")
    ch.mark()

    def settled() -> bool:
        t = ch.api.traffic()
        return t.tx - srv.peer.up == t.rx - srv.peer.down

    assert wait(settled), (ch.api.traffic(), srv.peer.up, srv.peer.down)
    t = ch.api.traffic()
    extra = t.tx - srv.peer.up
    words = extra // MSG_OVERHEAD
    assert extra == words * MSG_OVERHEAD and words >= 5, (extra, t, srv.peer.up, srv.peer.down)


def test_before_any_session_the_traffic_is_zero(ch):
    t = ch.api.traffic()
    assert (t.rx, t.tx) == (0, 0)


def _as_wire(s: snapshot.Snapshot) -> dict:
    """Снимок типом → поля провода (обратное `snapshot.of` для полей, которые даёт `_make.snap`)."""
    out: dict = {}
    for k in ("agent_version", "awg_generation", "egress_ok", "lan_addr", "boot_id"):
        v = getattr(s, k)
        if v is not None:
            out[k] = v
    return out
