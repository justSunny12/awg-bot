"""Поток соединения (proto/transport/peer.py, outgoing.py): дескрипторы ровно в
заявленном числе, расхождение потока дескрипторов, шаг цикла на строку,
извещения без остановки чтения, ответы в записи в счёте, лишние дескрипторы
до потока, ответ в миг отмены, имена с провода в отказах.

Цена ошибки: на Linux ядро отдаёт дескрипторы следующего сообщения вместе со
строкой прежнего — закрыв «все пришедшие», соединение закрывает чужой файл, и
запрос пишет в никуда; соединение, залитое строками, отнимает цикл у всех
остальных; полная очередь извещений, останавливающая чтение, — встречный вызов
обработчика в каскаде `timeout`; сосед, не читающий ответы, раздувает память
ответами в записи; 64 запроса по 16 дескрипторов в очереди потоков — 1024
открытых файла у агента.
"""
import asyncio
import json
import logging
import os
import socket
import sys
import time
from typing import Annotated

import pytest

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Session
from awgbot.proto.ops import read
from awgbot.proto.errors import ApiError, RemoteError, clip
from awgbot.proto.frame import Response
from awgbot.proto.transport import inproc as inprocmod
from awgbot.proto.transport import peer as peermod
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import SockLink, UnixServer, connect_unix
from awgbot.proto.transport.peer import Peer
from awgbot.proto.transport.sync import SyncClient
from awgbot.proto.types import Max
from awgbot.proto.workers import Workers
from tests5.proto._kit import (BOT_ACTOR, CAPS, PARTS, SHARES, FakeLink, RawServer, bye, drain, greeted_session,
                            make_dispatcher, open_fds, settle_fds, raw_recv, raw_send, sock_dir, welcome_wire)

pytestmark = pytest.mark.unit

A = {"actor": BOT_ACTOR}


async def _serve(link, d, session=None, **kw):
    peer = Peer(link, part="agent", dispatcher=d, workers=Workers(SHARES), session=session or greeted_session(),
                **kw)
    await asyncio.wait_for(peer.serve(), 10)
    await asyncio.wait_for(peer.aclose(), 5)
    return peer


def _write_req(ident, text="hi"):
    return {"jsonrpc": "2.0", "id": ident, "method": "items.write_fd",
            "params": {"fd": 0, "text": text, "@": {**A, "fds": 1}}}


async def _until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.01)
    return True


async def _server(path, d=None, **kw):
    d = d if d is not None else make_dispatcher()[0]
    kw.setdefault("shares", SHARES)
    s = UnixServer(path, d, part="agent", classify=kw.pop("classify", lambda c: "bot"), **kw)
    await s.start()
    return s


def _connect(path):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(10)
    c.connect(path)
    return c


def _hello_line(ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": "hello", "params": hello.request_params("bot")}


# ── 1. дескрипторы ровно в заявленном числе ──────────────────────────────────
async def test_batch_does_not_close_the_next_requests_descriptor():
    """Пачка, за ней запрос с дескриптором; дескриптор уже в канале, когда
    разбирается пачка, — запрос исполняется со своим дескриптором."""
    d, _ = make_dispatcher()
    r, w = os.pipe()
    batch = [{"jsonrpc": "2.0", "id": 1, "method": "items.echo", "params": {"n": 1, "@": A}}]
    link = FakeLink([batch, _write_req(2)], [w])
    await _serve(link, d)
    by_id = {m["id"]: m for msg in link.out for m in (msg if isinstance(msg, list) else [msg])}
    assert by_id[1].get("result") == 1 and by_id[2].get("result") == 2, link.out
    assert drain(r) == b"hi", "запрос не получил свой дескриптор"
    os.close(r)


async def test_refused_notice_with_descriptor_closes_only_its_own():
    """Извещение с дескриптором отвергнуто — закрыт ровно его дескриптор; следующий
    запрос со своим дескриптором исполняется."""
    d, api = make_dispatcher()
    r1, w1 = os.pipe()
    r2, w2 = os.pipe()
    note = {"jsonrpc": "2.0", "method": "items.poke", "params": {"note": "x", "@": {**A, "fds": 1}}}
    link = FakeLink([note, _write_req(2, "mine")], [w1, w2])
    await _serve(link, d)
    assert any(m.get("error", {}).get("data", {}).get("why") == "fd_in_notice" for m in link.out), link.out
    assert any(m.get("id") == 2 and m.get("result") == 4 for m in link.out), link.out
    assert drain(r1) == b"", "дескриптор извещения не закрыт"
    assert drain(r2) == b"mine", "запрос получил не свой дескриптор"
    os.close(r1)
    os.close(r2)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="склейка строки без дескрипторов со следующей "
                    "строкой и её дескрипторами в одном recvmsg — поведение ядра Linux")
async def test_linux_glues_descriptors_of_the_next_line():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    r, w = os.pipe()
    try:
        link = SockLink(a)
        b.sendall(b'{"first":1}\n')
        socket.send_fds(b, [b'{"second":2}\n'], [w])
        await asyncio.sleep(0.05)
        assert await link.read() == b'{"first":1}'
        assert link.pending_fds() == 1, "дескриптор второй строки пришёл вместе с первой"
        link.close()
    finally:
        b.close()
        for fd in (r, w):
            os.close(fd)


# ── 2. заявлено больше, чем пришло ───────────────────────────────────────────
async def test_answer_short_of_descriptors_closes_the_connection():
    """Ответ заявил дескриптор, а его нет — ждущий получает `frame{fds_short}`,
    соединение закрыто: поток дескрипторов разошёлся со строками."""
    link = FakeLink(then_close=False)
    peer = Peer(link, part="bot", via="agent")
    reader = asyncio.ensure_future(peer.serve())
    call = asyncio.ensure_future(peer.call("items.open_fd", {"text": "x"}, dl=5000))
    await asyncio.sleep(0.05)
    link.feed({"jsonrpc": "2.0", "id": 1, "result": 0, "@": {"fds": 1}})
    with pytest.raises(RemoteError) as ei:
        await asyncio.wait_for(call, 3)
    assert ei.value.data.get("why") == "fds_short"
    assert await _until(lambda: peer.closed), "соединение живо после расхождения дескрипторов"
    await asyncio.wait_for(reader, 3)


async def test_batch_short_of_descriptors_closes_the_connection():
    d, api = make_dispatcher()
    batch = [{"jsonrpc": "2.0", "id": 1, "method": "items.add", "params": {"name": "a", "@": {**A, "fds": 1}}}]
    link = FakeLink([batch, {"jsonrpc": "2.0", "id": 2, "method": "items.add", "params": {"name": "b", "@": A}}])
    peer = await _serve(link, d)
    assert link.out[0] == [{"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "frame",
                                                                 "data": {"why": "fds_short"}}}], link.out
    assert peer.closed and api.runs.get("add") is None, "после расхождения исполнен следующий запрос"


# ── 4. строка — шаг цикла ────────────────────────────────────────────────────
async def test_flooded_connection_does_not_starve_the_loop():
    """Пока одно соединение заливают строками (ответы на несуществующие вызовы —
    в потоки они не идут), тикер цикла и вызов по второму соединению проходят без
    задержки в секунды."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        stop = asyncio.Event()
        gaps = []

        async def ticker():
            last = time.monotonic()
            while not stop.is_set():
                await asyncio.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        def flood():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            line = b"".join(b'{"jsonrpc":"2.0","id":%d,"result":1}\n' % (i + 100) for i in range(2000))
            end = time.monotonic() + 1.5
            try:
                while time.monotonic() < end:
                    c.sendall(line)
            except OSError:
                pass
            c.close()

        try:
            other, task = await connect_unix(path, part="bot", via="agent")
            await other.hello()
            tick = asyncio.ensure_future(ticker())
            flooding = asyncio.ensure_future(asyncio.to_thread(flood))
            await asyncio.sleep(0.3)
            started = time.monotonic()
            n, _ = await asyncio.wait_for(other.call("items.echo", {"n": 3}, actor=BOT_ACTOR), 5)
            took = time.monotonic() - started
            await flooding
            stop.set()
            await tick
            assert n == 3 and took < 1.0, f"вызов по второму соединению ждал {took:.2f} с"
            assert max(gaps) < 0.5, f"цикл стоял {max(gaps):.2f} с"
            await bye(other, task)
        finally:
            stop.set()
            await asyncio.wait_for(s.close(), 10)


async def test_line_stream_without_waits_still_yields_the_loop():
    """Канал отдаёт строки, не уступая цикл (как сокет, в котором данные есть
    всегда): соединение всё равно уступает цикл на каждой строке."""
    lines = [b'{"jsonrpc":"2.0","id":%d,"result":1}' % (i + 100) for i in range(30000)]
    link = FakeLink(lines)
    peer = Peer(link, part="bot", via="agent")
    ticks = []

    async def ticker():
        for _ in range(20):
            await asyncio.sleep(0)
            ticks.append(len(link.lines))

    tick = asyncio.ensure_future(ticker())
    await asyncio.wait_for(peer.serve(), 20)
    await tick
    assert len(ticks) == 20 and ticks[0] > 20000, f"цикл не получил управления, пока шли строки: {ticks[:3]}"


# ── 5. извещения не останавливают чтение ─────────────────────────────────────
async def test_on_notify_calling_the_neighbour_gets_no_timeout_cascade(monkeypatch):
    """Обработчик извещений зовёт соседа по тому же соединению: при всплеске сверх
    очереди лишние отброшены, а вызовы обработчиков получают ответы, а не `timeout`."""
    monkeypatch.setattr(peermod, "MAX_NOTICES", 4)
    results = []
    box = []

    async def on_notify(req):
        try:
            await box[0].call("items.echo", {"n": req.params["seq"]}, actor=BOT_ACTOR, dl=300)
            results.append("ok")
        except ApiError as e:
            results.append(e.name)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent", on_notify=on_notify)
            box.append(peer)
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            for i in range(12):
                await s.peers[0].notify("events.push", {"seq": i})
            dropped = lambda: peer.session.noted().get("notice_overflow", 0)  # noqa: E731
            assert await _until(lambda: len(results) + dropped() == 12, 10), (results, dropped())
            assert "timeout" not in results, results
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_notice_overflow_line_is_rare(monkeypatch, caplog):
    monkeypatch.setattr(peermod, "MAX_NOTICES", 2)
    d, _ = make_dispatcher()

    class Slow:
        @read
        def push(self, seq: int) -> None:
            time.sleep(0.05)

    d.add("slow", Slow())
    notes = [{"jsonrpc": "2.0", "method": "slow.push", "params": {"seq": i, "@": A}} for i in range(20)]
    link = FakeLink(notes)
    with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
        peer = await _serve(link, d)
    assert peer.session.noted().get("notice_overflow", 0) >= 10
    assert len([r for r in caplog.records if "очередь извещений полна" in r.getMessage()]) == 1


# ── 6. ответы, ждущие записи ─────────────────────────────────────────────────
async def test_responses_waiting_for_write_stop_new_work(monkeypatch):
    """Сосед шлёт запросы с большими ответами и не читает: пока ответов в записи
    больше потолка, новая работа не начинается."""
    monkeypatch.setattr(peermod, "MAX_BYTES", 300_000)
    started = []

    class Big:
        @read
        def blob(self, n: int) -> Annotated[str, Max(200_000)]:     # большой ответ — предел объявлен
            started.append(n)
            return "x" * 200_000

    d, _ = make_dispatcher()
    d.add("big", Big())
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            c.sendall(b"".join((json.dumps({"jsonrpc": "2.0", "id": i, "method": "big.blob",
                                            "params": {"n": i, "@": A}}) + "\n").encode() for i in range(2, 42)))
            return c

        try:
            c = await asyncio.to_thread(scenario)
            await asyncio.sleep(1.0)
            assert len(started) <= 12, f"начато {len(started)} работ при соседе, который не читает ответы"
            c.close()
        finally:
            await asyncio.wait_for(s.close(), 15)


# ── 8. лишние дескрипторы — до потока ────────────────────────────────────────
async def test_extra_descriptors_are_closed_before_waiting_for_a_thread():
    """Потоки класса заняты, 64 запроса по 16 дескрипторов к операции, которая их
    не берёт: открытых дескрипторов не прибавляется, пока запросы ждут потока."""
    d, api = make_dispatcher()
    shares = {"bot": 1, "cli": 1, "guest": 1}
    r, w = os.pipe()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d, shares=shares)
        try:
            def greet():
                c = _connect(path)
                buf = bytearray()
                raw_send(c, _hello_line())
                raw_recv(c, buf)
                return c

            c = await asyncio.to_thread(greet)                # привет — до того, как доля класса занята
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            hold = asyncio.ensure_future(peer.call("items.wait", actor=BOT_ACTOR, dl=20000))
            assert await asyncio.to_thread(api.started.wait, 3)
            base = open_fds()

            def flood():
                for i in range(2, 66):
                    raw_send(c, {"jsonrpc": "2.0", "id": i, "method": "items.echo",
                                 "params": {"n": i, "@": {**A, "fds": 16}}}, [w] * 16)
                return c

            c = await asyncio.to_thread(flood)
            peak = base
            for _ in range(30):
                peak = max(peak, open_fds())
                await asyncio.sleep(0.01)
            # одна порция дескрипторов (16) может быть ещё в канале, пока строка разбирается
            assert peak - base <= 16, f"дескрипторов прибавилось {peak - base}, пока запросы ждут потока"
            c.close()
            api.release.set()
            await asyncio.gather(hold, return_exceptions=True)
            await bye(peer, task)
        finally:
            api.release.set()
            os.close(r)
            os.close(w)
            await asyncio.wait_for(s.close(), 10)


def test_fd_arity_and_refusal_order():
    """`fd_arity` — сколько дескрипторов берёт операция у класса (чужой и
    несуществующей — ноль); при расхождении отказ — `invalid{fd_signature}`,
    раньше разбора аргументов."""
    d, _ = make_dispatcher(greeter=None, clients={"items.write_fd": frozenset({"cli"})})
    bot, cli = greeted_session("bot"), greeted_session("cli")
    assert d.fd_arity(cli, "items.write_fd") == 1
    assert d.fd_arity(bot, "items.write_fd") == 0, "чужой класс видит число дескрипторов операции"
    assert d.fd_arity(bot, "items.nope") == 0 and d.fd_arity(bot, "items.pair_fd") == 2
    resp, _ = d.handle(bot, frame.Request("items.echo", {"n": "не число"}, frame.Meta(BOT_ACTOR, fds=1), 1), [])
    assert resp.error.data.get("why") == "fd_signature", resp.error


# ── 9. пачка не выдаёт операцию чужому классу ───────────────────────────────
def test_batch_hides_closed_descriptor_op_as_unknown():
    d, _ = make_dispatcher(greeter=None, clients={"items.write_fd": frozenset({"cli"})})
    out = d.handle_batch(greeted_session("bot"), [
        frame.Request("items.write_fd", {"fd": 0, "text": "x"}, frame.Meta(BOT_ACTOR), 1),
        frame.Request("items.nope_fd", {"fd": 0}, frame.Meta(BOT_ACTOR), 2)])
    assert [(r.error.name, r.error.data) for r in out] == [("unknown_op", {"op": "items.write_fd"}),
                                                          ("unknown_op", {"op": "items.nope_fd"})], out


# ── 10. редкие строки журнала ────────────────────────────────────────────────
def test_sparse_says_once_per_period_and_counts_the_rest(monkeypatch, caplog):
    now = [1000.0]
    monkeypatch.setattr(reqlog.time, "monotonic", lambda: now[0])
    sp = reqlog.Sparse(logging.getLogger("awgbot.test.sparse"), every=60.0)
    with caplog.at_level(logging.WARNING, logger="awgbot.test.sparse"):
        assert sp.say("a", logging.WARNING, "строка %s", 1) is True
        assert sp.say("a", logging.WARNING, "строка %s", 2) is False
        assert sp.say("a", logging.WARNING, "строка %s", 3) is False
        assert sp.say("b", logging.WARNING, "другая") is True, "вид «b» молчит из-за вида «a»"
        now[0] += 59.9
        assert sp.say("a", logging.WARNING, "строка %s", 4) is False
        now[0] += 0.2
        assert sp.say("a", logging.WARNING, "строка %s", 5) is True
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == ["строка 1", "другая", "строка 5 (с прошлой такой строки ещё 3)"], msgs


async def test_many_connections_with_the_same_refusal_give_one_line_each_kind(caplog):
    """Три соединения одного класса, каждое дважды зовёт закрытую операцию: одна
    строка «не допущен» и одна итоговая «повторялось», а не по строке на соединение."""
    d, _ = make_dispatcher(clients={"items.echo": frozenset({"cli"})})
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
                for _ in range(3):
                    peer, task = await connect_unix(path, part="bot", via="agent")
                    await peer.hello()
                    for _ in range(2):
                        with pytest.raises(RemoteError):
                            await peer.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
                    await bye(peer, task)
                    await _until(lambda: not s.peers)
            msgs = [r.getMessage() for r in caplog.records]
            assert len([m for m in msgs if "не допущен" in m]) == 1, msgs
            assert len([m for m in msgs if "повторялось" in m]) == 1, msgs
        finally:
            await asyncio.wait_for(s.close(), 10)


# ── 11. ответ в миг отмены ───────────────────────────────────────────────────
async def test_answer_in_the_same_step_as_cancel_closes_its_descriptor():
    """Ответ с дескриптором пришёл в том же шаге цикла, что отмена вызова: вызывающий
    его не получит — дескриптор закрыт, а не потерян открытым."""
    r, w = os.pipe()
    link = FakeLink(fds=[w], then_close=False)
    peer = Peer(link, part="bot", via="agent")
    call = asyncio.ensure_future(peer.call("items.open_fd", {"text": "x"}, dl=5000))
    await asyncio.sleep(0.05)
    peer._calls.answer(Response(1, result=0, fds=1))
    call.cancel()
    await asyncio.gather(call, return_exceptions=True)
    assert drain(r, 1.0) == b"", "дескриптор ответа, который некому отдать, остался открыт"
    os.close(r)
    peer.shut()


# ── 12. очередь потоков ──────────────────────────────────────────────────────
async def test_new_call_queues_behind_waiters():
    """Место освободилось, а в очереди класса есть ждущий: новый вызов встаёт за
    ним, а не проходит мимо."""
    import threading
    gate = threading.Event()
    order = []
    w = Workers({"bot": 1})
    try:
        held = asyncio.ensure_future(w.run("bot", gate.wait, 5))
        for _ in range(100):
            if w.busy("bot") == 1:
                break
            await asyncio.sleep(0.005)
        first = asyncio.ensure_future(w.run("bot", order.append, "ждавший", wait=5))
        await asyncio.sleep(0.05)
        gate.set()
        time.sleep(0.2)                                    # цикл стоит: держатель закончил, передача — в очереди цикла
        # новый вызов допускается сразу, до того как цикл отдаст место ждавшему: первый шаг задачи —
        # синхронно, без очереди цикла
        loop = asyncio.get_running_loop()
        loop.set_task_factory(asyncio.eager_task_factory)
        try:
            late = asyncio.ensure_future(w.run("bot", order.append, "новый", wait=5))
        finally:
            loop.set_task_factory(None)
        await asyncio.gather(held, first, late)
        assert order == ["ждавший", "новый"], order
    finally:
        gate.set()
        w.close()


# ── 13. имена с провода в отказах ────────────────────────────────────────────
def test_clip_cuts_and_makes_it_writable():
    assert clip("x" * 100) == "x" * 64
    assert clip("ab\ud800cd").encode("utf-8") == b"ab?cd"
    assert clip(12345, 3) == "123"


async def test_surrogate_key_in_a_batch_element_is_refused_and_connection_lives():
    d, _ = make_dispatcher()
    bad = b'{"jsonrpc":"2.0","id":1,"method":"items.echo","\\ud800":1}'
    link = FakeLink([b"[" + bad + b"]", {"jsonrpc": "2.0", "id": 2, "method": "items.echo",
                                         "params": {"n": 2, "@": A}}])
    await _serve(link, d)
    flat = [m for msg in link.out for m in (msg if isinstance(msg, list) else [msg])]
    assert any(m.get("id") == 1 and m["error"]["data"]["why"] == "request_extra" for m in flat), flat
    assert any(m.get("id") == 2 and m.get("result") == 2 for m in flat), "соединение не живо после отказа"


# ── 14. мелкое ───────────────────────────────────────────────────────────────
async def test_notify_refuses_bad_name_and_oversize_before_sending():
    link = FakeLink(then_close=False)
    peer = Peer(link, part="bot", via="agent")
    with pytest.raises(RemoteError) as ei:
        await peer.notify("Bad.Name")
    assert ei.value.data["why"] == "method" and ei.value.via == "agent"
    with pytest.raises(RemoteError) as ei:
        await peer.notify("events.push", {"pad": "x" * frame.MAX_LINE})
    assert ei.value.name == "limit"
    assert link.out == [], "негодное извещение ушло в канал"
    peer.shut()


async def test_hello_answer_not_of_form_is_remote_error():
    def bad_hello(conn):
        buf = bytearray()
        m = raw_recv(conn, buf)
        raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": {"x": 1}})
        time.sleep(0.5)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, bad_hello)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            with pytest.raises(RemoteError) as ei:
                await peer.hello()
            assert ei.value.name == "invalid" and ei.value.via == "agent"
            await bye(peer, task)
        finally:
            srv.close()


async def test_cancelled_connect_leaves_no_socket_or_threads():
    import threading
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, lambda conn: time.sleep(0.5))
        try:
            await asyncio.sleep(0.05)
            base_fds = open_fds()
            own = lambda: sorted(t.name for t in threading.enumerate() if t.name.startswith("awgbot-"))  # noqa: E731
            base_own = own()
            for _ in range(5):
                t = asyncio.ensure_future(connect_unix(path, part="bot", via="agent"))
                await asyncio.sleep(0)
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
            # отпечаток поставки считается в потоке и после отмены дочитывает файлы пакета — ждём его
            assert await settle_fds(base_fds, 5) <= base_fds, "отменённое соединение оставило сокет"
            # потоки общего исполнителя asyncio (в нём считается отпечаток) живут в пуле и переиспользуются —
            # это не утечка; своих потоков исполнителя операций отменённое соединение оставить не вправе
            assert not set(own()) - set(base_own), "отменённое соединение оставило свой поток"   # прежние вправе завершиться
        finally:
            srv.close()


def test_inproc_descriptor_copy_failure_is_remote_unavailable(monkeypatch):
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()

    def boom(fds):
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(inprocmod, "dup_all", boom)
    r, w = os.pipe()
    try:
        with pytest.raises(RemoteError) as ei:
            ip.call("items.write_fd", {"fd": 0, "text": "x"}, actor=BOT_ACTOR, fds=[w])
        assert (ei.value.name, ei.value.data.get("why"), ei.value.via) == ("unavailable", "fds", "agent")
        assert "Too many" in ei.value.data.get("os", "")
    finally:
        os.close(r)
        os.close(w)


def test_server_max_peers_with_unknown_class_is_type_error():
    d, _ = make_dispatcher()
    with pytest.raises(TypeError):
        UnixServer("/tmp/never", d, part="agent", classify=lambda c: "bot", shares=SHARES, max_peers={"server": 2})


class Counting:
    """Сырой сервер, считающий соединения; честно отвечает на привет и на всё прочее."""

    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(4)
        self.conns = 0
        import threading
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.conns += 1
            conn.settimeout(5)
            buf = bytearray()
            try:
                while True:
                    m = raw_recv(conn, buf)
                    items = m if isinstance(m, list) else [m]
                    out = [{"jsonrpc": "2.0", "id": x["id"],
                            "result": welcome_wire() if x["method"] == "hello" else 1} for x in items]
                    raw_send(conn, out if isinstance(m, list) else out[0])
            except (EOFError, OSError):
                pass
            finally:
                conn.close()

    def close(self):
        self.sock.close()
        self.thread.join(5)


async def test_sync_own_refusal_keeps_the_connection():
    """Свой отказ до отправки (размер пачки, длина строки, негодный ключ) соединение
    не сбрасывает: после него — то же соединение."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = Counting(path)
        c = SyncClient(path, part="bot", via="agent")
        try:
            assert (await asyncio.to_thread(c.call, "items.echo", {"n": 1}))[0] == 1
            cases = [lambda: c.call_batch([("items.echo", {"n": 1})] * (frame.MAX_BATCH + 1)),
                     lambda: c.call("items.echo", {"pad": "x" * frame.MAX_LINE}),
                     lambda: c.call("items.echo", {"n": 1}, idem="k" * 129)]
            for case in cases:
                with pytest.raises(RemoteError):
                    await asyncio.to_thread(case)
                assert (await asyncio.to_thread(c.call, "items.echo", {"n": 2}))[0] == 1
            assert srv.conns == 1, f"свой отказ сбросил соединение: соединений {srv.conns}"
        finally:
            c.close()
            srv.close()


# ── 7. бюджет соединения — по весу строки ────────────────────────────────────
async def test_budget_counts_weight_not_length(monkeypatch):
    """Короткая строка из множества объектов весит больше своей длины: при потолке
    веса вторая такая строка не читается, пока первая в работе."""
    import threading
    gate = threading.Event()
    started = []

    class Heavy:
        @read
        def take(self, x: list[dict[str, int]]) -> int:
            started.append(len(x))
            gate.wait(5)
            return len(x)

    d, _ = make_dispatcher()
    d.add("heavy", Heavy())
    req = lambda i: {"jsonrpc": "2.0", "id": i, "method": "heavy.take",  # noqa: E731
                     "params": {"x": [{} for _ in range(30)], "@": A}}
    line = json.dumps(req(1)).encode()
    assert len(line) < 400 < frame.weight(line)
    monkeypatch.setattr(peermod, "MAX_BYTES", frame.weight(line) - 1)
    link = FakeLink([req(1), req(2)], then_close=False)
    peer = Peer(link, part="agent", dispatcher=d, workers=Workers(SHARES), session=greeted_session())
    reader = asyncio.ensure_future(peer.serve())
    try:
        await asyncio.sleep(0.3)
        assert len(started) == 1, f"начато {len(started)}: бюджет считает длину, а не вес"
        gate.set()
        assert await _until(lambda: len(started) == 2), "чтение не возобновилось"
    finally:
        gate.set()
        peer.shut()
        await asyncio.wait_for(asyncio.gather(reader, return_exceptions=True), 5)


# ── B. срок на неполную строку ───────────────────────────────────────────────
async def _link_pair():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    b.setblocking(True)
    return SockLink(a), b


async def test_incomplete_line_times_out(monkeypatch):
    """Строка начата и не закончена за срок — `timeout{why: line}`."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.2)
    link, b = await _link_pair()
    try:
        b.sendall(b'{"jsonrpc":"2.0"')
        started = time.monotonic()
        with pytest.raises(ApiError) as ei:
            await asyncio.wait_for(link.read(), 3)
        assert (ei.value.name, ei.value.data) == ("timeout", {"why": "line"})
        assert 0.15 < time.monotonic() - started < 1.0
    finally:
        link.close()
        b.close()


async def test_dripping_bytes_do_not_extend_the_deadline(monkeypatch):
    """Срок считается от начала неполной строки: байт раз в 50 мс его не продлевает."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.3)
    link, b = await _link_pair()
    stop = asyncio.Event()

    async def drip():
        while not stop.is_set():
            try:
                b.send(b"x")
            except OSError:
                return
            await asyncio.sleep(0.05)

    dripping = asyncio.ensure_future(drip())
    try:
        started = time.monotonic()
        with pytest.raises(ApiError) as ei:
            await asyncio.wait_for(link.read(), 3)
        assert ei.value.name == "timeout" and time.monotonic() - started < 1.0, "капание продлило срок"
    finally:
        stop.set()
        await dripping
        link.close()
        b.close()


async def test_deadline_resets_after_a_whole_line_and_idle_waits_forever(monkeypatch):
    """После целой строки срок сброшен; пустой буфер без дескрипторов ждёт без срока."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.2)
    link, b = await _link_pair()
    try:
        b.sendall(b'{"a":1}\n{"b"')
        assert await link.read() == b'{"a":1}'
        b.sendall(b':2}\n')
        assert await asyncio.wait_for(link.read(), 1) == b'{"b":2}'
        reading = asyncio.ensure_future(link.read())
        await asyncio.sleep(0.5)
        assert not reading.done(), "пустой буфер получил срок"
        b.sendall(b'{"c":3}\n')
        assert await asyncio.wait_for(reading, 1) == b'{"c":3}'
    finally:
        link.close()
        b.close()


async def test_stalled_line_with_descriptor_closes_connection_and_descriptor(monkeypatch):
    """Неполная строка с дескриптором на сокете сервера: по сроку соединение
    закрыто, дескриптор у исполнителя закрыт."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.3)
    d, _ = make_dispatcher()
    r, w = os.pipe()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            socket.send_fds(c, [b'{"jsonrpc":"2.0","id":2'], [w])
            out = []
            try:
                while True:
                    out.append(raw_recv(c, buf))
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(scenario)
            assert out[-1] == "closed", out
            os.close(w)
            assert drain(r) == b"", "дескриптор неполной строки остался открыт"
        finally:
            os.close(r)
            await asyncio.wait_for(s.close(), 10)


# ── D. отказ соседа вне метода ───────────────────────────────────────────────
class _LeakyIdem:
    def begin(self, scope, key, print_):
        raise RemoteError("failed", {"tail": "секрет соседа"}, via="core")

    def finish(self, scope, key, outcome):
        pass

    def drop(self, scope, key):
        pass


@pytest.mark.parametrize("where", ["authorize", "idem"])
def test_remote_error_outside_method_is_unavailable_without_its_data(where):
    def authorize(session, actor, op):
        raise RemoteError("denied", {"tail": "root: /etc/shadow", "os": "[Errno 13]"}, via="core")

    kw = {"authorize": authorize} if where == "authorize" else {"idem": _LeakyIdem()}
    d, api = make_dispatcher(greeter=None, **kw)
    resp, _ = d.handle(greeted_session(), frame.Request("items.add", {"name": "a"}, frame.Meta(BOT_ACTOR, idem="k"), 1))
    assert resp.error.name == "unavailable" and resp.error.data == {
        "via": "core", "code": "denied" if where == "authorize" else "failed"}, resp.error
    assert api.runs.get("add") is None
    assert "/etc" not in frame.dump(resp.to_wire()).decode() and "секрет" not in frame.dump(resp.to_wire()).decode()


# ── E. ключ идемпотентности ──────────────────────────────────────────────────
@pytest.mark.parametrize("idem", ["a b", "a\nb", "a\x00b", "ключ", "a\ud800", "", "k" * 129, "\t"])
def test_idem_is_printable_ascii_without_space(idem):
    """Ключ ляжет в базу и в журнал: только печатные знаки ASCII без пробела, 1–128 —
    иначе `frame{idem}` и у получателя, и у отправителя."""
    with pytest.raises(ApiError) as ei:
        frame.Meta.from_wire({"idem": idem})
    assert ei.value.data["why"] == "idem"
    with pytest.raises(ApiError):
        frame.Meta(idem=idem).checked()


def test_idem_good_forms():
    for idem in ["c:88:412:7", "x" * 128, "!~#", "a-b_c.d"]:
        assert frame.Meta.from_wire({"idem": idem}).idem == idem


# ── F. операция — обычная функция ────────────────────────────────────────────
class AsyncOp:
    @read
    async def a(self) -> int:
        return 1


class GenOp:
    @read
    def g(self) -> int:
        yield 1


class AsyncGenOp:
    @read
    async def ag(self) -> int:
        yield 1


@pytest.mark.parametrize("api", [AsyncOp, GenOp, AsyncGenOp], ids=lambda a: a.__name__)
def test_coroutine_and_generator_ops_are_type_errors(api):
    """Операция исполняется в потоке и отвечает значением: `async def` и генератор
    вернули бы корутину или генератор вместо ответа."""
    from awgbot.proto.client import remote
    from awgbot.proto.dispatch import Dispatcher
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"})).add("m", api())
    with pytest.raises(TypeError):
        remote(api, "m", FakeLink())


# ── G. имена с провода в пути отказа ─────────────────────────────────────────
def test_surrogate_names_in_refusal_path_are_writable():
    """Аргумент или поле с ключом-суррогатом — `invalid` с путём, который ложится в
    строку провода, а не `internal{not_json}`."""
    from awgbot.proto.codec import MethodCodec, decode
    from tests5.proto._kit import Item

    class S:
        def f(self, a: int) -> None: ...

    for run in (lambda: MethodCodec(S.f).decode_params({"a": 1, "\ud800x": 2}),
                lambda: decode(Item, {"id": 1, "name": "a", "\udfffz": 1})):
        with pytest.raises(ApiError) as ei:
            run()
        assert ei.value.name == "invalid"
        frame.dump(Response(1, error=ei.value).to_wire())          # записывается — иначе ApiError internal


async def test_surrogate_argument_over_the_socket_gets_invalid_and_lives():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            raw_send(c, b'{"jsonrpc":"2.0","id":2,"method":"items.echo","params":{"n":1,"\\ud800":1,'
                        b'"@":{"actor":"telegram:123"}}}\n')
            got = raw_recv(c, buf)
            raw_send(c, {"jsonrpc": "2.0", "id": 3, "method": "items.echo", "params": {"n": 3, "@": A}})
            got2 = raw_recv(c, buf)
            c.close()
            return got, got2

        try:
            got, got2 = await asyncio.to_thread(scenario)
            assert got["error"]["message"] == "invalid" and got["error"]["data"]["why"] == "extra_arg", got
            assert got2.get("result") == 3
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_deadline_restarts_for_each_incomplete_line(monkeypatch):
    """Две неполные строки подряд, каждая дописана за 0,2 с при сроке 0,3 с: срок
    второй считается от её начала, а не от начала первой."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.3)
    link, b = await _link_pair()

    async def sender():
        b.sendall(b'{"a"')
        await asyncio.sleep(0.2)
        b.sendall(b':1}\n{"b"')
        await asyncio.sleep(0.2)
        b.sendall(b':2}\n')

    sending = asyncio.ensure_future(sender())
    try:
        assert await asyncio.wait_for(link.read(), 2) == b'{"a":1}'
        assert await asyncio.wait_for(link.read(), 2) == b'{"b":2}', "срок второй строки унаследован от первой"
    finally:
        await sending
        link.close()
        b.close()


def test_invalid_clips_the_path_itself():
    """`errors.invalid` сам делает путь записываемым: непарный суррогат заменён."""
    from awgbot.proto.errors import invalid
    e = invalid("$.\ud800x", "type")
    assert "\ud800" not in e.data["path"]
    frame.dump(Response(1, error=e).to_wire())


# ── H. привет — на месте, без потока и доли класса ───────────────────────────
# Цена ошибки: привет, отданный пулу, ещё не записан в сессию, когда читается
# следующая строка той же записи, — запрос клиента, отправленный сразу за
# приветом, получает `denied{hello}`, и соединение закрывается; занятая доля
# класса (бот исполняет долгие действия) оставляет новое соединение того же
# класса без привета — `busy` или ожидание очереди, а за ним — обрыв по сроку
# привета и переподключения по кругу.
def _echo_line(ident, n):
    return {"jsonrpc": "2.0", "id": ident, "method": "items.echo", "params": {"n": n, "@": A}}


async def _greet_on_link(link, d, workers, n):
    """Соединение без привета на подставном канале: дождаться `n` ответов, не
    закрывая канал (закрытие по концу строк не маскирует закрытие по отказу)."""
    peer = Peer(link, part="agent", dispatcher=d, workers=workers, session=Session("bot"))
    reader = asyncio.ensure_future(peer.serve())
    got = await _until(lambda: len(link.out) >= n or peer.closed)
    return peer, reader, got


async def _drop(peer, reader):
    peer.shut()
    await asyncio.wait_for(asyncio.gather(reader, return_exceptions=True), 5)
    await asyncio.wait_for(peer.aclose(wait=0), 5)


async def test_hello_and_next_request_in_one_read_are_both_served_on_link():
    """Привет и запрос лежат в канале разом: привет принят, запрос исполнен
    обычным ответом, соединение живо и отвечает дальше — каждый из 50 раз."""
    d, _ = make_dispatcher()
    w = Workers(SHARES)
    try:
        for i in range(50):
            link = FakeLink([_hello_line(1), _echo_line(2, i)], then_close=False)
            peer, reader, _ = await _greet_on_link(link, d, w, 2)
            try:
                assert not peer.closed, f"заход {i}: соединение закрыто после привета и запроса: {link.out}"
                assert [m.get("id") for m in link.out] == [1, 2], f"заход {i}: {link.out}"
                assert link.out[0].get("result", {}).get("part") == "agent", f"заход {i}: привет не принят: {link.out}"
                assert link.out[1].get("result") == i, f"заход {i}: запрос за приветом не исполнен: {link.out}"
                link.feed(_echo_line(3, -i))
                assert await _until(lambda: len(link.out) >= 3), f"заход {i}: соединение не отвечает дальше"
                assert link.out[2] == {"jsonrpc": "2.0", "id": 3, "result": -i}, link.out
            finally:
                await _drop(peer, reader)
    finally:
        w.close()


async def test_hello_and_next_request_in_one_sendall_are_both_served_on_socket():
    """То же на настоящем сокете: одна `sendall` с двумя строками, 30 соединений
    подряд — привет первым ответом, запрос — обычным, третий запрос по тому же
    соединению тоже исполнен."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, max_peers={"bot": 64})

        def scenario(i):
            c = _connect(path)
            buf = bytearray()
            try:
                c.sendall(b"".join((json.dumps(x) + "\n").encode() for x in (_hello_line(1), _echo_line(2, i))))
                first, second = raw_recv(c, buf), raw_recv(c, buf)
                raw_send(c, _echo_line(3, i + 1000))
                third = raw_recv(c, buf)
                return first, second, third
            except (EOFError, OSError) as e:
                return ("closed", repr(e))
            finally:
                c.close()

        try:
            for i in range(30):
                out = await asyncio.to_thread(scenario, i)
                assert out[0] != "closed", f"заход {i}: соединение закрыто после привета и запроса одной записью: {out}"
                first, second, third = out
                assert first.get("id") == 1 and first.get("result", {}).get("part") == "agent", \
                    f"заход {i}: первым пришёл не принятый привет: {first}"
                assert second == {"jsonrpc": "2.0", "id": 2, "result": i}, f"заход {i}: {second}"
                assert third == {"jsonrpc": "2.0", "id": 3, "result": i + 1000}, f"заход {i}: {third}"
        finally:
            await asyncio.wait_for(s.close(), 10)


@pytest.mark.parametrize("queue", ["full", "room"])
async def test_hello_is_accepted_at_once_while_the_class_share_is_taken(monkeypatch, queue):
    """Доля класса `bot` (один поток) занята долгой операцией другого соединения
    того же класса; очередь ожидания полна (`full`: следующий вызов сразу `busy`)
    или в ней есть место (`room`). Новое соединение того же класса получает
    привет сразу — не `busy` и без ожидания места: срок ожидания очереди поднят
    до 30 с, а привет обязан уложиться в доли секунды."""
    monkeypatch.setattr(timeouts, "LOCAL_QUEUE", 30.0)
    d, api = make_dispatcher()
    shares = {"bot": 1, "cli": 1, "guest": 1}
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d, shares=shares)
        busy_peer, busy_task = await connect_unix(path, part="bot", via="agent")
        calls = []
        try:
            await busy_peer.hello()
            calls.append(asyncio.ensure_future(busy_peer.call("items.wait", actor=BOT_ACTOR, dl=20000)))
            assert await asyncio.to_thread(api.started.wait, 3), "долгая операция не началась"
            if queue == "full":
                for n in range(2):                       # очередь — вдвое больше доли
                    calls.append(asyncio.ensure_future(
                        busy_peer.call("items.echo", {"n": n}, actor=BOT_ACTOR, dl=20000)))
                await asyncio.sleep(0.1)
                with pytest.raises(RemoteError) as ei:
                    await asyncio.wait_for(busy_peer.call("items.echo", {"n": 9}, actor=BOT_ACTOR, dl=20000), 3)
                assert ei.value.name == "busy", f"очередь класса не полна: {ei.value.name}"
            new, new_task = await connect_unix(path, part="bot", via="agent")
            try:
                started = time.monotonic()
                w = await asyncio.wait_for(new.hello(), 0.5)
                assert w.part == "agent", w
                assert time.monotonic() - started < 0.5
                assert all(p.session.greeted for p in s.peers), "привет не записан в сессию сервера"
                assert not api.release.is_set(), "долгая операция отпущена раньше проверки"
            finally:
                await bye(new, new_task)
        finally:
            api.release.set()
            await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 5)
            await bye(busy_peer, busy_task)
            await asyncio.wait_for(s.close(), 10)


async def test_hello_takes_no_place_in_the_class_share():
    """Во время сверки привета занятых мест доли класса столько же, сколько до
    него, — ноль: привет не занимает поток, иначе он стоял бы в очереди за
    долгими вызовами своего класса."""
    w = Workers({"bot": 1, "cli": 1, "guest": 1})
    seen = []

    class Watching(hello.Greeter):
        def greet(self, session, params):
            seen.append(w.busy("bot"))
            return super().greet(session, params)

    d, _ = make_dispatcher(greeter=Watching("agent", parts=PARTS, caps=CAPS))
    try:
        link = FakeLink([_hello_line(1)], then_close=False)
        peer, reader, _ = await _greet_on_link(link, d, w, 1)
        try:
            assert link.out and "result" in link.out[0], f"привет не принят: {link.out}"
            assert seen == [0], f"во время привета занято мест доли класса: {seen}"
        finally:
            await _drop(peer, reader)
    finally:
        w.close()


async def test_hello_does_not_depend_on_workers():
    """Потоки исполнителя неисправны — любой `run` поднимает исключение. Привет
    всё равно принят и записан в сессию: на сверку версии потоки не нужны."""
    class Broken(Workers):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.runs = 0

        async def run(self, *a, **kw):
            self.runs += 1
            raise RuntimeError("потоки неисправны")

    d, _ = make_dispatcher()
    w = Broken(SHARES)
    try:
        link = FakeLink([_hello_line(1)], then_close=False)
        peer, reader, _ = await _greet_on_link(link, d, w, 1)
        try:
            assert link.out and link.out[0].get("result", {}).get("part") == "agent", \
                f"привет не принят при неисправных потоках: {link.out}"
            assert peer.session.greeted and peer.session.part == "bot"
            assert w.runs == 0, f"привет обратился к потокам {w.runs} раз"
        finally:
            await _drop(peer, reader)
    finally:
        w.close()


async def test_second_hello_is_denied_and_the_connection_lives():
    """Второй привет за принятым — `denied{why: hello}`, сессия прежняя, соединение
    живо: следующий запрос исполнен."""
    d, _ = make_dispatcher()
    w = Workers(SHARES)
    try:
        link = FakeLink([_hello_line(1), _hello_line(2), _echo_line(3, 7)], then_close=False)
        peer, reader, _ = await _greet_on_link(link, d, w, 3)
        try:
            assert not peer.closed, f"второй привет закрыл соединение: {link.out}"
            assert [m.get("id") for m in link.out] == [1, 2, 3], link.out
            assert "result" in link.out[0], link.out
            assert link.out[1].get("error", {}).get("message") == "denied" \
                and link.out[1]["error"].get("data") == {"why": "hello"}, link.out
            assert link.out[2].get("result") == 7, link.out
            assert peer.session.part == "bot"
        finally:
            await _drop(peer, reader)
    finally:
        w.close()


async def test_hello_with_descriptors_closes_them_without_leak():
    """Привет заявил и приложил дескриптор: привету он не положен — закрыт до
    сверки (пишущий конец канала закрыт, читающий видит конец), привет получает
    отказ `invalid{fd_signature}`, как любая операция без дескрипторов. Сосед
    так и не представился: следующий запрос получает `denied`, его дескриптор
    закрыт, соединение закрыто, в канале ничего не осталось."""
    d, _ = make_dispatcher()
    w = Workers(SHARES)
    r1, w1 = os.pipe()
    r2, w2 = os.pipe()
    try:
        greet = _hello_line(1)
        greet["params"] = {**greet["params"], "@": {"fds": 1}}
        link = FakeLink([greet, _write_req(2, "mine")], [w1, w2], then_close=False)
        peer, reader, _ = await _greet_on_link(link, d, w, 2)
        try:
            assert [m.get("id") for m in link.out] == [1, 2], link.out
            assert link.out[0].get("error", {}).get("data") == {"path": "$", "why": "fd_signature"}, link.out
            assert link.out[1].get("error", {}).get("data") == {"why": "hello"}, link.out
            assert link.fds == [] and peer.closed and not peer.session.greeted
            assert drain(r1) == b"", "дескриптор привета не закрыт"
            assert drain(r2) == b"", "дескриптор запроса до привета не закрыт"
        finally:
            await _drop(peer, reader)
    finally:
        w.close()
        os.close(r1)
        os.close(r2)


async def test_hello_with_descriptors_on_socket_leaves_no_open_fds():
    """То же на сокете: привет с дескриптором отвергнут, следующий запрос —
    `denied` и закрытие; открытых дескрипторов процесса не прибавилось."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            base = open_fds()                            # до соединения: сервер закроет свой конец сам
            c = await asyncio.to_thread(_connect, path)
            r, wfd = os.pipe()
            greet = _hello_line(1)
            greet["params"] = {**greet["params"], "@": {"fds": 1}}

            def scenario():
                buf = bytearray()
                raw_send(c, greet, [wfd])
                os.close(wfd)
                got = raw_recv(c, buf)
                raw_send(c, _echo_line(2, 5))
                return got, raw_recv(c, buf)

            got, after = await asyncio.to_thread(scenario)
            assert got.get("error", {}).get("data") == {"path": "$", "why": "fd_signature"}, got
            assert after.get("error", {}).get("data") == {"why": "hello"}, after
            assert drain(r) == b"", "дескриптор привета остался открытым у исполнителя"
            os.close(r)
            c.close()
            assert await settle_fds(base) == base, "дескрипторы утекли"
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_hello_version_refusal_closes_the_connection_after_the_answer():
    """Отказ `version` — ответ записан, соединение закрыто, следующий запрос
    той же записи не исполнен."""
    d, api = make_dispatcher()
    w = Workers(SHARES)
    try:
        greet = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello.request_params("bot", v="0.0.1")}
        add = {"jsonrpc": "2.0", "id": 2, "method": "items.add", "params": {"name": "a", "@": A}}
        link = FakeLink([greet, add], then_close=False)
        peer, reader, _ = await _greet_on_link(link, d, w, 1)
        try:
            assert await _until(lambda: peer.closed), "соединение живо после отказа version"
            assert [(m.get("id"), m.get("error", {}).get("message")) for m in link.out] == [(1, "version")], link.out
            await asyncio.sleep(0.1)
            assert api.runs.get("add") is None, "запрос за отказанным приветом исполнен"
        finally:
            await _drop(peer, reader)
    finally:
        w.close()


# ── I. вес извещений не останавливает чтение ─────────────────────────────────
async def test_queued_notices_do_not_pause_reading_of_requests(monkeypatch):
    """Обработчик извещений стоит, очередь извещений полна (и по числу, и по
    весу), долгий запрос занимает поток. Следующий запрос того же соединения
    всё равно читается и исполняется: вес извещений — свой счёт, в бюджет
    паузы чтения он не входит."""
    pad = "x" * 4000
    note = lambda i: {"jsonrpc": "2.0", "method": "events.push", "params": {"seq": i, "pad": pad}}  # noqa: E731
    nw = frame.weight(json.dumps(note(0)).encode())
    hold = {"jsonrpc": "2.0", "id": 100, "method": "items.wait", "params": {"@": A}}
    assert frame.weight(json.dumps(hold).encode()) + frame.weight(json.dumps(_echo_line(101, 1)).encode()) < nw
    monkeypatch.setattr(peermod, "MAX_NOTICES", 4)
    monkeypatch.setattr(peermod, "MAX_BYTES", 4 * nw + 1)
    gate = asyncio.Event()
    got = []

    async def on_notify(req):
        got.append(req.params["seq"])
        await gate.wait()

    d, api = make_dispatcher()
    w = Workers(SHARES)
    link = FakeLink([*(note(i) for i in range(10)), hold, _echo_line(101, 1)], then_close=False)
    peer = Peer(link, part="agent", dispatcher=d, workers=w, session=greeted_session(), on_notify=on_notify)
    reader = asyncio.ensure_future(peer.serve())
    try:
        assert await asyncio.to_thread(api.started.wait, 3), "долгий запрос не начался"
        assert await _until(lambda: any(m.get("id") == 101 for m in link.out)), \
            f"запрос за полной очередью извещений не исполнен: {link.out}, в счёте извещений {peer._notice_bytes}"
        assert not gate.is_set() and got == [0], f"обработчик извещений уже не стоит: {got}"
        assert peer._notice_bytes >= 4 * nw, f"очередь извещений не полна по весу: {peer._notice_bytes}"
        assert peer.session.noted().get("notice_overflow", 0) >= 1, "лишние извещения не отброшены"
        assert not any(m.get("id") == 100 for m in link.out), "долгий запрос закончился раньше проверки"
    finally:
        gate.set()
        api.release.set()
        peer.shut()
        await asyncio.wait_for(asyncio.gather(reader, return_exceptions=True), 5)
        await asyncio.wait_for(peer.aclose(wait=2), 5)
        w.close()
