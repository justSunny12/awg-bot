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
import os
import socket
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.proto import hello
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Dispatcher, read
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import MAX_LINE
from awgbot.proto.transport import base
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import SockLink, UnixServer, connect_unix
from awgbot.proto.transport.sync import SyncClient
from awgbot.proto.types import Fd
from tests.protokit import (BOT_ACTOR, SHARES, ItemsApi, RawServer, drain, make_dispatcher, open_fds, raw_recv,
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
async def test_client_that_sends_and_does_not_read_is_cut_off():
    """Клиент шлёт и не читает: задач у исполнителя не больше `MAX_PENDING`, затем
    соединение закрыто — память не растёт от чужой небрежности."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        peak = [0]
        stop = asyncio.Event()

        async def watch():
            while not stop.is_set():
                for p in s.peers:
                    peak[0] = max(peak[0], len(p._tasks))
                await asyncio.sleep(0.002)

        def flood():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            lines = b"".join((json.dumps(_req(i, "items.big", {"n": 8000})) + "\n").encode()
                             for i in range(2, 4000))
            try:
                c.sendall(lines)
            except OSError:
                pass                                       # сервер уже закрыл — это и ждём
            return c

        watcher = asyncio.ensure_future(watch())
        try:
            c = await asyncio.to_thread(flood)
            assert await _until(lambda: not s.peers, 20), "соединение клиента, который не читает, не закрыто"
            assert peak[0] <= base.MAX_PENDING, f"задач у соединения {peak[0]} > {base.MAX_PENDING}"
            c.close()
        finally:
            stop.set()
            await watcher
            await s.close()


# ── извещения ────────────────────────────────────────────────────────────────
async def test_notifications_run_one_by_one_in_order():
    """30 извещений исполняются по одному и в порядке прихода."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            for i in range(30):
                await peer.notify("items.poke", {"note": str(i), "@": {"actor": BOT_ACTOR}})
            assert await _until(lambda: len(api.notes) == 30), api.notes
            assert api.notes == [str(i) for i in range(30)]
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            await s.close()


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
            peer, task = await connect_unix(path, part="bot", dispatcher=cd, peer_class="agent",
                                            shares={"agent": 4})
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            for i in range(30):
                await s.peers[0].notify("ev.push", {"seq": i})
            assert await _until(lambda: len(seen) == 30), seen
            assert seen == list(range(30))
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            await s.close()


async def test_notification_without_op_goes_to_on_notify_and_its_failure_is_logged(caplog):
    got = []

    async def on_notify(req):
        got.append((req.method, req.params))
        if req.params.get("boom"):
            raise RuntimeError("обработчик упал")

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, on_notify=on_notify)
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            await peer.notify("events.push", {"boom": True})
            await peer.notify("events.push", {"seq": 2})
            assert await _until(lambda: len(got) == 2), got
            assert got[1] == ("events.push", {"seq": 2})
            n, _ = await peer.call("items.echo", {"n": 3}, actor=BOT_ACTOR)
            assert n == 3, "после сбоя обработчика соединение не живо"
            assert any("events.push" in r.getMessage() for r in caplog.records), "сбой обработчика не в журнале"
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            await s.close()


async def test_notice_queue_over_ceiling_is_limit_and_close():
    """Очередь извещений больше `MAX_NOTICES` — отказ `limit` и закрытие."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)

        def flood():
            c = _connect(path)
            buf = bytearray()
            raw_send(c, _hello_line())
            raw_recv(c, buf)
            lines = b"".join((json.dumps(_note("items.wait")) + "\n").encode() for _ in range(base.MAX_NOTICES + 50))
            c.sendall(lines)
            out = []
            try:
                while True:
                    out.append(raw_recv(c, buf))
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(flood)
            assert out[-1] == "closed", out
            assert any(isinstance(m, dict) and m.get("id") is None and m["error"]["code"] == -32018 for m in out), out
        finally:
            api.release.set()
            await s.close()


# ── отказ кадра ──────────────────────────────────────────────────────────────
async def test_frame_refusal_with_readable_id_answers_at_once():
    """Кадр запроса не прошёл, но номер читается — отказ приходит под номером
    сразу, а не таймаутом через потолок."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await peer.call("Bad.Name", {}, actor=BOT_ACTOR, dl=5000)
            assert ei.value.name == "frame" and time.monotonic() - started < 1.0
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            await s.close()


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
            await s.close()


# ── пачка клиента ────────────────────────────────────────────────────────────
CALLS = [("items.echo", {"n": 1}), ("items.get", {"id": 404}), ("items.echo", {"n": 3})]


def _check_batch(out):
    assert out[0] == 1 and out[2] == 3, out
    assert isinstance(out[1], ApiError) and out[1].name == "failed" and out[1].data["id"] == 404


async def test_call_batch_peer_sync_inproc():
    """Ответы пачки — в порядке запросов; на месте отказанного — его отказ, у всех
    трёх клиентов одинаково."""
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot")
    ip.hello()
    _check_batch(ip.call_batch(CALLS, actor=BOT_ACTOR))
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot")
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            _check_batch(await peer.call_batch(CALLS, actor=BOT_ACTOR))
            _check_batch(await asyncio.to_thread(c.call_batch, CALLS, actor=BOT_ACTOR))
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            c.close()
            await s.close()


def _scope_fails():
    raise RuntimeError("база занята")


async def test_batch_scope_failure_is_busy_for_each():
    d, _ = make_dispatcher(read_scope=_scope_fails)
    ip = InProc(d, client="bot", part="bot")
    ip.hello()
    out = ip.call_batch([("items.echo", {"n": 1}), ("items.echo", {"n": 2})], actor=BOT_ACTOR)
    assert [e.name for e in out] == ["busy", "busy"], out
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            out = await peer.call_batch([("items.echo", {"n": 1}), ("items.echo", {"n": 2})], actor=BOT_ACTOR)
            assert [getattr(e, "name", e) for e in out] == ["busy", "busy"], out
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            await s.close()


async def test_batch_answers_too_long_together_are_limit_for_each():
    """Каждый ответ помещается, а вместе — нет: `limit` каждому, а не молчание до таймаута."""
    n = int(MAX_LINE * 0.6)
    calls = [("items.big", {"n": n}), ("items.big", {"n": n})]
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot")
    ip.hello()
    assert [e.name for e in ip.call_batch(calls, actor=BOT_ACTOR)] == ["limit", "limit"]
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot")
        try:
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            started = time.monotonic()
            out = await peer.call_batch(calls, actor=BOT_ACTOR, dl=5000)
            assert [getattr(e, "name", e) for e in out] == ["limit", "limit"]
            assert time.monotonic() - started < 3, "отказ пришёл таймаутом"
            out = await asyncio.to_thread(c.call_batch, calls, actor=BOT_ACTOR, dl=5000)
            assert [getattr(e, "name", e) for e in out] == ["limit", "limit"]
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            c.close()
            await s.close()


# ── запись ───────────────────────────────────────────────────────────────────
def _deaf(conn):
    """Сосед, который принял соединение и ничего не читает."""
    time.sleep(6)


async def test_call_deadline_includes_the_write():
    """Сосед не читает — вызов с большой строкой получает `timeout` в срок, а не висит."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, _deaf)
        try:
            peer, task = await connect_unix(path, part="bot")
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=200)
            took = time.monotonic() - started
            assert ei.value.name == "timeout" and took < 3.0, (ei.value, took)
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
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
            await s.close()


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
            peer, task = await connect_unix(path, part="bot")
            call = asyncio.ensure_future(peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=10000))
            await asyncio.sleep(0.2)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 2}, dl=1000)
            assert ei.value.name == "unavailable"
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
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
            await s.close()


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
                peer, task = await connect_unix(path, part="bot")
                await peer.hello()
                if base_count is None:
                    await asyncio.sleep(0.05)
                    base_count = open_fds()
                call = asyncio.ensure_future(peer.call("slow.make", actor=BOT_ACTOR))
                assert await asyncio.to_thread(api.started.wait, 3)
                await peer.aclose()
                await asyncio.gather(task, call, return_exceptions=True)
                api.release.set()
                assert await _until(lambda: api.done == i + 1)
            assert await settle_fds(base_count - 1, 3) <= base_count, "дескрипторы копятся от обрывов"
        finally:
            api.release.set()
            await s.close()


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
            peer, task = await connect_unix(path, part="bot")
            await peer.hello()
            call = asyncio.ensure_future(peer.call("items.wait", actor=BOT_ACTOR))
            assert await asyncio.to_thread(api.started.wait, 3)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            api.release.set()
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
            del call
            gc.collect()
            await asyncio.sleep(0.05)
            assert not [e for e in errors if e and "never retrieved" in e], errors
        finally:
            api.release.set()
            loop.set_exception_handler(old)
            await s.close()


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
            peer, task = await connect_unix(path, part="bot")
            with pytest.raises(ApiError) as ei:
                await peer.call("items.open_fd", {"text": "x"}, dl=2000)
            assert ei.value.name == "frame"
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            srv.close()


async def test_answer_short_of_descriptors_is_remote_error_for_stub():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, _short_answerer)
        c = SyncClient(path, part="bot")
        try:
            stub = remote(ItemsApi, "items", c, via="agent")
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
    ip = InProc(d, client="bot", part="bot")
    ip.hello()
    with pytest.raises(ApiError) as ei:
        ip.call("items.add", {"name": "a"}, actor=BOT_ACTOR, idem="k" * 129)
    assert ei.value.name == "frame"
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, recorder)
        peer, task = await connect_unix(path, part="bot")
        try:
            with pytest.raises(ApiError) as ei:
                await peer.call("items.add", {"name": "a"}, idem="k" * 129)
            assert ei.value.name == "frame"
            await asyncio.sleep(0.1)
            assert got == [], got
        finally:
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
            srv.close()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        got.clear()
        srv = RawServer(path, recorder)
        c = SyncClient(path, part="bot")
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
        c = SyncClient(path, part="bot")
        try:
            started = time.monotonic()
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.wait", actor=BOT_ACTOR, dl=500)
            took = time.monotonic() - started
            assert ei.value.name == "timeout" and took < 3.0, (ei.value, took)
        finally:
            api.release.set()
            c.close()
            await s.close()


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
        c = SyncClient(path, part="bot")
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
        c = SyncClient(path, part="bot")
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
            peer, task = await connect_unix(path, part="bot")
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 1, "pad": "x" * (MAX_LINE - 200)}, dl=5000)
            assert ei.value.name == "unavailable"
            await peer.aclose()
            await asyncio.gather(task, return_exceptions=True)
            del peer, task
            gc.collect()
            await asyncio.sleep(0.05)
            assert not [e for e in errors if e and "never retrieved" in e], errors
        finally:
            loop.set_exception_handler(old)
            srv.close()
