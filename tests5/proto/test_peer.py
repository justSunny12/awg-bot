"""Соединение (proto/transport/base.py, SockLink и SyncClient из local.py):
поведение при неисправном или недобросовестном соседе — очереди, извещения,
пачки, запись, обрывы, дескрипторы.

Цена ошибки: клиент, который шлёт и не читает, раздувает память исполнителя
задачами; извещения, исполненные вперемешку, — события «удалено» раньше
«создано»; запись без срока — бот, повисший на соседе, который не читает;
отменённая посреди строки запись — полстроки у сервера и следующий запрос,
склеенный с мусором; дескриптор-ответ, потерянный при обрыве, — утечка файла
на каждом переподключении.
"""
import asyncio
import gc
import json
import logging
import os
import socket
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.proto import hello
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.ops import read
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import MAX_LINE
from awgbot.proto.transport import peer as peermod
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import SockLink, UnixServer, connect_unix
from awgbot.proto.transport.sync import SyncClient
from awgbot.proto.types import Fd
from tests5.proto._kit import (bye, BOT_ACTOR, SHARES, ItemsApi, RawServer, drain, make_dispatcher, open_fds, raw_recv,
                            raw_send, settle_fds, sock_dir, welcome_wire)

pytestmark = pytest.mark.unit


async def _server(path, d=None, **kw):
    d = d if d is not None else make_dispatcher()[0]
    kw.setdefault("shares", SHARES)
    kw.setdefault("classify", lambda cred: "bot")
    s = UnixServer(path, d, part="agent", **kw)
    await s.start()
    return s


async def _until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.01)
    return True


def _hello_line(ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": "hello", "params": hello.request_params("bot")}


def _req(ident, method, params=None, **meta):
    meta.setdefault("actor", BOT_ACTOR)
    return {"jsonrpc": "2.0", "id": ident, "method": method, "params": {**(params or {}), "@": meta}}


def _note(method, params=None, **meta):
    meta.setdefault("actor", BOT_ACTOR)
    return {"jsonrpc": "2.0", "method": method, "params": {**(params or {}), "@": meta}}


def _connect(path):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(10)
    c.connect(path)
    return c


# ── неотвеченные запросы ─────────────────────────────────────────────────────
@pytest.mark.parametrize("cap", ["pending", "bytes"])
async def test_backpressure_pauses_reading_and_answers_everything(monkeypatch, cap):
    """Клиент шлёт быстрее, чем исполнитель отвечает: при потолке запросов в работе
    (или байт необработанных строк) чтение приостанавливается, соединение живо,
    задач у соединения не больше потолка, и в итоге отвечены все запросы."""
    if cap == "pending":
        monkeypatch.setattr(peermod, "MAX_PENDING", 3)
    else:
        monkeypatch.setattr(peermod, "MAX_BYTES", 400)
    d, api = make_dispatcher()
    total = 60
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d, shares={"bot": 2, "cli": 1, "guest": 1})
        peak = [0]
        stop = asyncio.Event()

        async def watch():
            while not stop.is_set():
                for p in s.peers:
                    peak[0] = max(peak[0], len(p.tasks()))
                await asyncio.sleep(0.001)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            lines = b"".join((json.dumps(_req(i, "items.slow_echo", {"n": i, "ms": 20})) + "\n").encode()
                             for i in range(2, 2 + total))
            c.sendall(lines)
            got = {}
            while len(got) < total:
                m = raw_recv(c, buf)
                got[m["id"]] = m
            c.close()
            return got

        watcher = asyncio.ensure_future(watch())
        try:
            got = await asyncio.wait_for(asyncio.to_thread(scenario), 60)
            busy = [m for m in got.values() if "error" in m]
            assert not busy, f"противодавление отдало отказы вместо ожидания: {busy[:3]}"
            assert sorted(got) == list(range(2, 2 + total))
            if cap == "pending":
                assert peak[0] <= 3, f"задач у соединения {peak[0]} при потолке 3"
        finally:
            stop.set()
            await watcher
            await asyncio.wait_for(s.close(), 10)


# ── извещения ────────────────────────────────────────────────────────────────
async def test_notifications_run_one_by_one_in_order():
    """30 извещений исполняются по одному и в порядке прихода."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            for i in range(30):
                await peer.notify("items.poke", {"note": str(i), "@": {"actor": BOT_ACTOR}})
            assert await _until(lambda: len(api.notes) == 30), api.notes
            assert api.notes == [str(i) for i in range(30)]
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_notifications_to_a_client_with_dispatcher_keep_order():
    """И у соединения клиента со своими операциями — тот же порядок."""
    seen = []

    class Ev:
        @read
        def push(self, seq: int) -> None:
            time.sleep(0.001 * (seq % 3))
            seen.append(seq)

    cd = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    cd.add("ev", Ev())
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent", dispatcher=cd, peer_class="agent",
                                            shares={"agent": 4})
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            for i in range(30):
                await s.peers[0].notify("ev.push", {"seq": i})
            assert await _until(lambda: len(seen) == 30), seen
            assert seen == list(range(30))
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_client_on_notify_gets_server_notices_and_its_failure_is_logged(caplog):
    """Извещения сервера клиенту — в `on_notify`; его сбой — в журнал, соединение живо."""
    got = []

    async def on_notify(req):
        got.append((req.method, req.params))
        if req.params.get("boom"):
            raise RuntimeError("обработчик упал")

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent", on_notify=on_notify)
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            await s.peers[0].notify("events.push", {"boom": True})
            await s.peers[0].notify("events.push", {"seq": 2})
            assert await _until(lambda: len(got) == 2), got
            assert got[1] == ("events.push", {"seq": 2})
            n, _ = await peer.call("items.echo", {"n": 3}, actor=BOT_ACTOR)
            assert n == 3, "после сбоя обработчика соединение не живо"
            assert any("events.push" in r.getMessage() for r in caplog.records), "сбой обработчика не в журнале"
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_server_drops_notice_without_op_and_lives():
    """Сервер принимает извещения только как вызовы своих операций: чужое имя
    отбрасывается молча, соединение живо."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await peer.notify("events.push", {"seq": 1})
            await peer.notify("items.poke", {"note": "after", "@": {"actor": BOT_ACTOR}})
            assert await _until(lambda: api.notes == ["after"]), api.notes
            n, _ = await peer.call("items.echo", {"n": 4}, actor=BOT_ACTOR)
            assert n == 4
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_notice_flood_drops_the_overflow_and_keeps_reading():
    """Извещений больше очереди: чтение не останавливается, лишние отброшены со
    счётом (`notice_overflow`), исполненные — по порядку, соединение живо и
    вызовы по нему проходят, пока извещения стоят."""
    seen = []

    class Slow:
        def __init__(self):
            self.release = threading.Event()

        @read
        def push(self, seq: int) -> None:
            self.release.wait(10)
            seen.append(seq)

    d, _ = make_dispatcher()
    slow = Slow()
    d.add("slow", slow)
    n = peermod.MAX_NOTICES + 40
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            for i in range(n):
                await peer.notify("slow.push", {"seq": i, "@": {"actor": BOT_ACTOR}})
            got, _ = await asyncio.wait_for(peer.call("items.echo", {"n": 5}, actor=BOT_ACTOR), 5)
            assert got == 5, "вызов не прошёл, пока очередь извещений полна"
            server_side = s.peers[0]
            assert not server_side.closed
            slow.release.set()
            dropped = lambda: server_side.session.noted().get("notice_overflow", 0)  # noqa: E731
            assert await _until(lambda: len(seen) + dropped() == n, 20), (len(seen), dropped())
            assert dropped() >= 1, "переполнение не посчитано"
            assert seen == sorted(seen) and len(set(seen)) == len(seen), "порядок исполненных нарушен"
            assert seen[:peermod.MAX_NOTICES] == list(range(peermod.MAX_NOTICES)), "отброшены не лишние, а первые"
            await bye(peer, task)
        finally:
            slow.release.set()
            await asyncio.wait_for(s.close(), 10)


# ── отказ кадра ──────────────────────────────────────────────────────────────
async def test_frame_refusal_with_readable_id_answers_at_once():
    """Кадр запроса не прошёл, но номер читается — отказ приходит под номером
    сразу, а не таймаутом через потолок."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await peer.call("Bad.Name", {}, actor=BOT_ACTOR, dl=5000)
            assert ei.value.name == "frame" and time.monotonic() - started < 1.0
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_frame_refusal_with_pending_descriptors_closes_the_connection():
    """Отказ кадра, при котором в очереди остались дескрипторы, — закрытие: чей это
    дескриптор, уже не узнать, следующему запросу он не достанется."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        r, w = os.pipe()

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            out = []
            try:
                raw_send(c, b'{"jsonrpc":"2.0","id":5,"method":"Bad"}\n', [w])
                while True:
                    out.append(raw_recv(c, buf))
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(scenario)
            assert out[-1] == "closed", out
            if len(out) > 1:                               # отказ мог не успеть до закрытия — главное закрытие
                assert out[0]["id"] == 5 and out[0]["error"]["code"] == -32600, out
            os.close(w)
            assert await asyncio.to_thread(drain, r) == b"", "дескриптор у исполнителя не закрыт"
        finally:
            os.close(r)
            await asyncio.wait_for(s.close(), 10)


# ── пачка клиента ────────────────────────────────────────────────────────────
CALLS = [("items.echo", {"n": 1}), ("items.get", {"id": 404}), ("items.echo", {"n": 3})]


def _check_batch(out):
    assert out[0] == 1 and out[2] == 3, out
    assert isinstance(out[1], ApiError) and out[1].name == "failed" and out[1].data["id"] == 404


async def test_call_batch_peer_sync_inproc():
    """Ответы пачки — в порядке запросов; на месте отказанного — его отказ, у всех
    трёх клиентов одинаково."""
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    _check_batch(ip.call_batch(CALLS, actor=BOT_ACTOR))
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot", via="agent")
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            _check_batch(await peer.call_batch(CALLS, actor=BOT_ACTOR))
            _check_batch(await asyncio.to_thread(c.call_batch, CALLS, actor=BOT_ACTOR))
            await bye(peer, task)
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


def _scope_fails():
    raise RuntimeError("база занята")


async def test_batch_scope_failure_is_busy_for_each():
    d, _ = make_dispatcher(read_scope=_scope_fails)
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    out = ip.call_batch([("items.echo", {"n": 1}), ("items.echo", {"n": 2})], actor=BOT_ACTOR)
    assert [e.name for e in out] == ["busy", "busy"], out
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            out = await peer.call_batch([("items.echo", {"n": 1}), ("items.echo", {"n": 2})], actor=BOT_ACTOR)
            assert [getattr(e, "name", e) for e in out] == ["busy", "busy"], out
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_batch_answers_too_long_together_are_limit_for_each():
    """Каждый ответ помещается, а вместе — нет: `limit` каждому, а не молчание до таймаута."""
    n = int(MAX_LINE * 0.6)
    calls = [("items.big", {"n": n}), ("items.big", {"n": n})]
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    assert [e.name for e in ip.call_batch(calls, actor=BOT_ACTOR)] == ["limit", "limit"]
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot", via="agent")
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            started = time.monotonic()
            out = await peer.call_batch(calls, actor=BOT_ACTOR, dl=5000)
            assert [getattr(e, "name", e) for e in out] == ["limit", "limit"]
            assert time.monotonic() - started < 3, "отказ пришёл таймаутом"
            out = await asyncio.to_thread(c.call_batch, calls, actor=BOT_ACTOR, dl=5000)
            assert [getattr(e, "name", e) for e in out] == ["limit", "limit"]
            await bye(peer, task)
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


# ── запись ───────────────────────────────────────────────────────────────────
async def test_call_deadline_includes_the_write():
    """Сосед не читает — вызов с большой строкой получает `timeout` в срок, а не висит."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        over = threading.Event()
        srv = RawServer(path, lambda conn: over.wait(10))     # принял соединение и не читает, пока идёт тест
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=200)
            took = time.monotonic() - started
            assert ei.value.name == "timeout" and took < 3.0, (ei.value, took)
            await bye(peer, task)
        finally:
            over.set()
            srv.close()


async def test_write_deadline_closes_connection_to_a_deaf_client(monkeypatch):
    """Срок записи одного сообщения: клиент не читает ответ — соединение закрыто."""
    monkeypatch.setattr(timeouts, "LOCAL_WRITE", 0.3)
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            raw_send(c, _req(2, "items.big", {"n": MAX_LINE - 200}))
            return c

        try:
            c = await asyncio.to_thread(scenario)
            assert await _until(lambda: not s.peers, 5), "соединение с клиентом, который не читает, живо"
            c.close()
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_cancel_mid_write_closes_the_channel():
    """Вызывающую задачу отменили посреди записи большой строки — канал закрыт:
    следующий вызов — `unavailable`, а не продолжение строки у сервера."""
    received = []

    def slow_reader(conn):
        time.sleep(0.5)
        buf = b""
        conn.settimeout(3)
        try:
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
        except OSError:
            pass
        received.append(buf)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, slow_reader)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            call = asyncio.ensure_future(peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=10000))
            await asyncio.sleep(0.2)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 2}, dl=1000)
            assert ei.value.name == "unavailable"
            await bye(peer, task)
        finally:
            srv.close()
        assert received and b'"n":2' not in received[0], "после оборванной строки ушёл следующий запрос"


async def test_closed_link_does_not_serve_its_buffer():
    """После закрытия канал не отдаёт строк из буфера: закрытая сессия ничего не исполнит."""
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        link = SockLink(a)
        b.sendall(b'{"a":1}\n{"a":2}\n{"a":3}\n')
        assert await link.read() == b'{"a":1}'
        link.close()
        assert await link.read() is None
    finally:
        b.close()


async def test_close_after_first_line_executes_no_more(monkeypatch):
    """Три запроса одной пачкой байт, соединение закрывается на втором (отказ кадра
    при неснятом дескрипторе) — третий не исполнен."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        r, w = os.pipe()

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            first = (json.dumps(_req(2, "items.add", {"name": "a"})) + "\n").encode()
            third = (json.dumps(_req(4, "items.add", {"name": "c"})) + "\n").encode()
            try:
                raw_send(c, first + b'{"jsonrpc":"2.0","id":3,"method":"Bad"}\n' + third, [w])
                while True:
                    raw_recv(c, buf)
            except (EOFError, OSError):
                pass
            c.close()

        try:
            await asyncio.to_thread(scenario)
            await asyncio.sleep(0.2)
            assert api.runs.get("add", 0) <= 1, f"после закрытия исполнено {api.runs.get('add')}"
        finally:
            os.close(r)
            os.close(w)
            await asyncio.wait_for(s.close(), 10)


# ── закрытие во время вызова ─────────────────────────────────────────────────
class SlowFd:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.done = 0

    @read
    def make(self) -> Fd:
        self.started.set()
        self.release.wait(5)
        r, w = os.pipe()
        os.close(w)
        self.done += 1
        return Fd(r)


async def test_drop_during_call_finishes_the_call_and_closes_its_descriptor():
    """Обрыв, пока запрос в потоке: метод доводится до конца, его дескриптор-ответ
    закрыт — пять обрывов подряд не прибавляют открытых дескрипторов."""
    d, _ = make_dispatcher()
    api = SlowFd()
    d.add("slow", api)
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            base_count = None
            for i in range(5):
                api.started.clear()
                api.release.clear()
                peer, task = await connect_unix(path, part="bot", via="agent")
                await peer.hello()
                if base_count is None:
                    await asyncio.sleep(0.05)
                    base_count = open_fds()
                call = asyncio.ensure_future(peer.call("slow.make", actor=BOT_ACTOR))
                assert await asyncio.to_thread(api.started.wait, 3)
                await asyncio.wait_for(peer.aclose(), 5)
                await asyncio.gather(task, call, return_exceptions=True)
                api.release.set()
                assert await _until(lambda: api.done == i + 1)
            assert await settle_fds(base_count - 1, 3) <= base_count, "дескрипторы копятся от обрывов"
        finally:
            api.release.set()
            await asyncio.wait_for(s.close(), 10)


async def test_cancelled_call_leaves_no_unretrieved_future():
    d, api = make_dispatcher()
    loop = asyncio.get_running_loop()
    errors = []
    old = loop.get_exception_handler()
    loop.set_exception_handler(lambda lp, ctx: errors.append(ctx.get("message")))
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            call = asyncio.ensure_future(peer.call("items.wait", actor=BOT_ACTOR))
            assert await asyncio.to_thread(api.started.wait, 3)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            api.release.set()
            await bye(peer, task)
            del call
            gc.collect()
            await asyncio.sleep(0.05)
            assert not [e for e in errors if e and "never retrieved" in e], errors
        finally:
            api.release.set()
            loop.set_exception_handler(old)
            await asyncio.wait_for(s.close(), 10)


# ── ответ без обещанных дескрипторов ─────────────────────────────────────────
def _short_answerer(conn):
    buf = bytearray()
    while True:
        msg = raw_recv(conn, buf)
        if msg["method"] == "hello":
            raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": welcome_wire()})
        else:
            raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": 0, "@": {"fds": 1}})


async def test_answer_short_of_descriptors_is_frame_for_peer():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, _short_answerer)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            with pytest.raises(ApiError) as ei:
                await peer.call("items.open_fd", {"text": "x"}, dl=2000)
            assert ei.value.name == "frame"
            await bye(peer, task)
        finally:
            srv.close()


async def test_answer_short_of_descriptors_is_remote_error_for_stub():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, _short_answerer)
        c = SyncClient(path, part="bot", via="agent")
        try:
            stub = remote(ItemsApi, "items", c)
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(stub.open_fd, "x")
            assert ei.value.name == "frame" and ei.value.via == "agent"
        finally:
            c.close()
            srv.close()


# ── проверка служебного у отправителя ────────────────────────────────────────
async def test_bad_meta_is_refused_before_anything_is_sent():
    """Ключ длиннее 128 — отказ `frame` у отправителя; сосед ничего не получает."""
    got = []

    def recorder(conn):
        buf = bytearray()
        conn.settimeout(1.5)
        try:
            while True:
                msg = raw_recv(conn, buf)
                got.append(msg)
                if msg.get("method") == "hello":
                    raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": welcome_wire()})
        except (EOFError, OSError):
            pass

    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    with pytest.raises(ApiError) as ei:
        ip.call("items.add", {"name": "a"}, actor=BOT_ACTOR, idem="k" * 129)
    assert ei.value.name == "frame"
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, recorder)
        peer, task = await connect_unix(path, part="bot", via="agent")
        try:
            with pytest.raises(ApiError) as ei:
                await peer.call("items.add", {"name": "a"}, idem="k" * 129)
            assert ei.value.name == "frame"
            await asyncio.sleep(0.1)
            assert got == [], got
        finally:
            await bye(peer, task)
            srv.close()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        got.clear()
        srv = RawServer(path, recorder)
        c = SyncClient(path, part="bot", via="agent")
        try:
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.add", {"name": "a"}, idem="k" * 129)
            assert ei.value.name == "frame"
        finally:
            c.close()
            srv.close()
        assert [m.get("method") for m in got] == ["hello"], got


# ── синхронный клиент ────────────────────────────────────────────────────────
async def test_sync_deadline_is_for_the_whole_call():
    """Сервер шлёт извещение каждые 0,2 с — вызов с `dl=500` всё равно получает
    `timeout` в срок: срок — на вызов целиком, а не на каждое чтение."""
    d, api = make_dispatcher()

    async def chatter(peer):
        while not peer.closed:
            await peer.notify("events.tick", {"t": 1})
            await asyncio.sleep(0.2)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d, on_peer=chatter)
        c = SyncClient(path, part="bot", via="agent")
        try:
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.wait", actor=BOT_ACTOR, dl=500)
            took = time.monotonic() - started
            assert ei.value.name == "timeout" and took < 3.0, (ei.value, took)
        finally:
            api.release.set()
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_sync_skipped_message_descriptors_are_closed_and_not_handed_on():
    """Дескриптор при чужом сообщении закрывается и не достаётся следующему ответу."""
    ra, wa = os.pipe()
    rb, wb = os.pipe()

    def server(conn):
        buf = bytearray()
        msg = raw_recv(conn, buf)
        raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": welcome_wire()})
        msg = raw_recv(conn, buf)
        raw_send(conn, {"jsonrpc": "2.0", "method": "events.push", "params": {"@": {"fds": 1}}}, [wa])
        raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": 0, "@": {"fds": 1}}, [wb])
        time.sleep(0.5)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, server)
        c = SyncClient(path, part="bot", via="agent")
        try:
            wire, got = await asyncio.to_thread(c.call, "items.open_fd", {"text": "x"}, dl=3000)
            assert wire == 0 and len(got) == 1
            os.write(got[0], b"B")
            os.close(got[0])
        finally:
            c.close()
            srv.close()
        os.close(wa)
        os.close(wb)
        assert drain(rb) == b"B", "ответ получил дескриптор извещения"
        assert drain(ra) == b"", "дескриптор пропущенного извещения не закрыт"
        os.close(ra)
        os.close(rb)


async def test_sync_descriptor_queue_is_bounded():
    r, w = os.pipe()

    def server(conn):
        buf = bytearray()
        msg = raw_recv(conn, buf)
        raw_send(conn, {"jsonrpc": "2.0", "id": msg["id"], "result": welcome_wire()})
        raw_recv(conn, buf)
        for _ in range(4):
            raw_send(conn, b" ", [w] * 16)                     # дескрипторы без сообщений
        time.sleep(0.5)

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, server)
        c = SyncClient(path, part="bot", via="agent")
        try:
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.echo", {"n": 1}, dl=2000)
            assert ei.value.name == "limit"
        finally:
            c.close()
            srv.close()
            os.close(r)
            os.close(w)


async def test_drop_during_write_leaves_no_unretrieved_future():
    """Сосед пропал, пока вызов ещё пишет строку: вызов получает `unavailable`, а
    отказ ждущему, которого уже никто не ждёт, не всплывает в журнале цикла
    «Future exception was never retrieved»."""
    loop = asyncio.get_running_loop()
    errors = []
    old = loop.get_exception_handler()
    loop.set_exception_handler(lambda lp, ctx: errors.append(ctx.get("message")))

    def hang_up(conn):
        time.sleep(0.4)                                    # не читает, потом бросает трубку

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, hang_up)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=5000)
            assert ei.value.name == "unavailable"
            await bye(peer, task)
            del peer, task
            gc.collect()
            await asyncio.sleep(0.05)
            assert not [e for e in errors if e and "never retrieved" in e], errors
        finally:
            loop.set_exception_handler(old)
            srv.close()


# ── до привета ───────────────────────────────────────────────────────────────
def _raw_session(path, before, after=None):
    """Сырой клиент: шлёт `before` до привета, затем привет и `after`; отдаёт всё
    прочитанное до закрытия или паузы."""
    c = _connect(path)
    c.settimeout(1.5)
    buf = bytearray()
    out = []
    for item, fds in before:
        raw_send(c, item, fds)
    try:
        while True:
            out.append(raw_recv(c, buf))
    except (EOFError, ConnectionResetError):
        out.append("closed")
    except OSError:
        pass                                                   # пауза без закрытия
    c.close()
    return out


BEFORE_HELLO = {
    "request": (_req(1, "items.add", {"name": "a"}), [(1, "denied")]),
    "notice": (_note("items.poke", {"note": "x"}), []),
    "notice_hello": ({"jsonrpc": "2.0", "method": "hello", "params": hello.request_params("bot")}, []),
    "batch": ([_req(2, "items.echo", {"n": 1}), _req(3, "items.echo", {"n": 2})], [(2, "denied"), (3, "denied")]),
    "answer": ({"jsonrpc": "2.0", "id": 5, "result": 1}, []),
    "answers": ([{"jsonrpc": "2.0", "id": 5, "result": 1}, {"jsonrpc": "2.0", "id": 6, "result": 2}], []),
    "garbage": (b"not json\n", [(None, "parse")]),
    "bad_frame": (b'{"jsonrpc":"2.0","id":7,"method":"Bad"}\n', [(7, "frame")]),
}


@pytest.mark.parametrize("case", list(BEFORE_HELLO))
async def test_before_hello_only_hello_is_accepted(monkeypatch, case):
    """До привета принимается только запрос привета. Запрос — `denied{hello}`,
    пачка — `denied` каждому номеру, извещение (и с методом `hello`), ответ, пачка
    ответов — молча, неразборчивое и негодный кадр — свой отказ; во всех случаях
    соединение закрыто, в потоки ничего не ушло."""
    d, api = make_dispatcher()
    runs = []
    real = peermod.Workers.run

    async def counting(self, cls, fn, *args, **kw):
        runs.append(fn)
        return await real(self, cls, fn, *args, **kw)

    monkeypatch.setattr(peermod.Workers, "run", counting)
    first, want = BEFORE_HELLO[case]
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            out = await asyncio.to_thread(_raw_session, path, [(first, ())])
            assert out and out[-1] == "closed", f"после «{case}» до привета соединение живо: {out}"
            flat = [m for msg in out[:-1] for m in (msg if isinstance(msg, list) else [msg])]
            assert [(m["id"], m["error"]["message"]) for m in flat] == want, flat
            assert api.notes == [] and api.runs.get("add") is None
            assert runs == [], f"до привета запросы ушли в потоки: {runs}"
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_notice_with_descriptors_is_refused_and_descriptors_closed():
    d, api = make_dispatcher()
    r, w = os.pipe()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)

        def scenario():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            raw_send(c, _note("items.poke", {"note": "x"}, fds=1), [w])
            got = raw_recv(c, buf)
            raw_send(c, _req(5, "items.echo", {"n": 5}))
            got2 = raw_recv(c, buf)
            c.close()
            return got, got2

        try:
            got, got2 = await asyncio.to_thread(scenario)
            assert got["id"] is None and got["error"]["data"]["why"] == "fd_in_notice", got
            assert got2.get("result") == 5, "соединение не живо после отказа извещению"
            assert api.notes == []
            os.close(w)
            assert await asyncio.to_thread(drain, r) == b"", "дескриптор извещения остался открыт"
        finally:
            os.close(r)
            await asyncio.wait_for(s.close(), 10)


async def test_unclaimed_descriptors_on_a_stray_answer_close_the_connection():
    """Ответ на несуществующий вызов с 16 незаявленными дескрипторами — соединение
    закрыто с `frame{why: fds_unclaimed}`, дескрипторы не висят."""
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
            out = []
            try:
                raw_send(c, {"jsonrpc": "2.0", "id": 777, "result": 1}, [w] * 16)
                while True:
                    out.append(raw_recv(c, buf))
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(scenario)
            assert out[-1] == "closed", out
            if len(out) > 1:                               # отказ мог не дойти, если запись оборвалась раньше
                assert any(isinstance(m, dict) and m["error"]["data"].get("why") == "fds_unclaimed" for m in out), out
            os.close(w)
            assert await asyncio.to_thread(drain, r) == b""
        finally:
            os.close(r)
            await asyncio.wait_for(s.close(), 10)


async def test_slow_on_notify_with_300_notices_keeps_order_and_calls_flow():
    """Медленный обработчик извещений у клиента: 300 извещений подряд — соединение
    живо, обработанные — по порядку, отброшенные посчитаны, встречный вызов
    получает ответ."""
    seen = []

    async def on_notify(req):
        await asyncio.sleep(0.002)
        seen.append(req.params["seq"])

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent", on_notify=on_notify)
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            server_side = s.peers[0]

            async def push():
                for i in range(300):
                    await server_side.notify("events.push", {"seq": i})
            pushing = asyncio.ensure_future(push())
            n, _ = await asyncio.wait_for(peer.call("items.echo", {"n": 9}, actor=BOT_ACTOR), 5)
            assert n == 9
            await asyncio.wait_for(pushing, 20)
            dropped = lambda: peer.session.noted().get("notice_overflow", 0)  # noqa: E731
            assert await _until(lambda: len(seen) + dropped() == 300, 20), (len(seen), dropped())
            assert seen == sorted(seen) and not peer.closed
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_closed_before_reading_starts_still_closes(caplog):
    """Соединение закрылось до того, как задача чтения начала работу (сервер сразу
    отказал), — `aclose()` возвращается, задача чтения завершается."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, classify=lambda cred: None)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            with pytest.raises(RemoteError):
                await peer.hello()
            await bye(peer, task, timeout=3)
            assert task.done()
        finally:
            await asyncio.wait_for(s.close(), 10)


# ── журнал: раз на соединение ────────────────────────────────────────────────
async def test_client_caused_events_are_logged_once_per_connection(caplog):
    """Операция чужому классу трижды — одна строка; при закрытии — одна строка со
    счётчиком повторов."""
    d, _ = make_dispatcher(clients={"items.echo": frozenset({"cli"})})
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
                peer, task = await connect_unix(path, part="bot", via="agent")
                await peer.hello()
                for _ in range(3):
                    with pytest.raises(RemoteError):
                        await peer.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
                await bye(peer, task)
                await _until(lambda: not s.peers)
            msgs = [r.getMessage() for r in caplog.records]
            assert len([m for m in msgs if "items.echo" in m and "не допущен" in m]) == 1, msgs
            assert len([m for m in msgs if "повторялось" in m and "class ×3" in m]) == 1, msgs
        finally:
            await asyncio.wait_for(s.close(), 10)


# ── синхронный клиент: сброс после отказа кадра ──────────────────────────────
class TwoConnServer:
    """Сырой сервер на два соединения подряд: первое ведёт `first`, второе —
    честно отвечает на привет и `items.echo`."""

    def __init__(self, path, first):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(4)
        self.first = first
        self.conns = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        for handler in (self.first, self._honest):
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.conns += 1
            conn.settimeout(5)
            try:
                handler(conn)
            except (EOFError, OSError):
                pass
            finally:
                conn.close()

    @staticmethod
    def _honest(conn):
        buf = bytearray()
        while True:
            m = raw_recv(conn, buf)
            if m["method"] == "hello":
                raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": welcome_wire()})
            else:
                raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": m["params"]["n"]})

    def close(self):
        self.sock.close()
        self.thread.join(5)


def _garbage_after_hello(reply):
    def run(conn):
        buf = bytearray()
        m = raw_recv(conn, buf)
        raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": welcome_wire()})
        raw_recv(conn, buf)
        raw_send(conn, reply)
        time.sleep(0.5)
    return run


@pytest.mark.parametrize("reply,name", [
    (b"not json\n", "parse"),
    (b'{"jsonrpc":"2.0","id":2,"result":1,"error":{}}\n', "frame"),
    ({"jsonrpc": "2.0", "id": 2, "error": {"code": -32600, "message": "frame", "data": {"why": "id"}}}, "frame"),
], ids=["own-parse", "own-frame", "neighbour-frame"])
async def test_sync_client_resets_socket_after_frame_refusal(reply, name):
    """После отказа кадра — своего или пришедшего от соседа — сокет сброшен:
    следующий вызов переподключается и проходит."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = TwoConnServer(path, _garbage_after_hello(reply))
        c = SyncClient(path, part="bot", via="agent")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.echo", {"n": 1}, dl=2000)
            assert ei.value.name == name, ei.value
            n, _ = await asyncio.to_thread(c.call, "items.echo", {"n": 6}, dl=2000)
            assert n == 6 and srv.conns == 2
        finally:
            c.close()
            srv.close()
