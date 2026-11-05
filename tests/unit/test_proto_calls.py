"""Вызов соседа: отказ транспорта — `RemoteError` с именем звена, проверка до
отправки, классы времени операций, пачка, дескриптор-ответ, идентификатор
запроса (proto/dispatch.py, proto/client.py, proto/transport/*).

Цена ошибки: отказ соседа, ушедший клиенту как собственный, — бот, который
пишет «нет прав» вместо «core не отвечает»; негодное имя метода, ушедшее в
провод, — разорванное соединение у всех вызовов сразу; закрытый дескриптор,
отданный ядру, — EBADF, роняющий соединение; заглушка без потолка класса —
вызов скрипта, оборванный через 5 секунд; пачка с одним негодным элементом,
исполненная наполовину, — экран с половиной данных; дескриптор-ответ `-1`,
отправленный ядру, — повисшее соединение.
"""
import asyncio
import logging
import os
import threading
import time

import pytest

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame
from awgbot.proto.client import options, remote
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.ops import act, read, time_ms
from awgbot.proto.errors import RemoteError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer, connect_unix
from awgbot.proto.transport.sync import SyncClient
from awgbot.proto.types import Fd
from tests.protokit import (BOT_ACTOR, SHARES, RawServer, bye, make_dispatcher, open_fds, raw_recv,
                            raw_send, sock_dir, welcome_wire)

pytestmark = pytest.mark.unit


async def _server(path, d=None, **kw):
    d = d if d is not None else make_dispatcher()[0]
    kw.setdefault("shares", SHARES)
    s = UnixServer(path, d, part="agent", classify=lambda c: "bot", **kw)
    await s.start()
    return s


def _inproc(d=None):
    d = d if d is not None else make_dispatcher()[0]
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    return ip


# ── RemoteError от транспорта ────────────────────────────────────────────────
def test_inproc_any_refusal_is_remote_error_with_via():
    ip = _inproc()
    for args, kw, name in [(("items.get", {"id": 404}), {"actor": BOT_ACTOR}, "failed"),
                           (("items.echo", {"n": 1}), {"actor": "cli:root"}, "denied"),
                           (("Bad.Name", {}), {}, "frame"),
                           (("items.echo", {"n": 1}), {"idem": "k" * 129}, "frame")]:
        with pytest.raises(RemoteError) as ei:
            ip.call(*args, **kw)
        assert ei.value.name == name and ei.value.via == "agent", (args, ei.value)


async def test_peer_refusal_timeout_and_drop_are_remote_errors():
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            with pytest.raises(RemoteError) as ei:
                await peer.call("items.get", {"id": 404}, actor=BOT_ACTOR)
            assert (ei.value.name, ei.value.via) == ("failed", "agent")
            with pytest.raises(RemoteError) as ei:
                await peer.call("items.wait", actor=BOT_ACTOR, dl=50)
            assert (ei.value.name, ei.value.via) == ("timeout", "agent")
            api.release.set()
            await bye(peer, task)
            with pytest.raises(RemoteError) as ei:
                await peer.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
            assert (ei.value.name, ei.value.via, ei.value.data.get("why")) == ("unavailable", "agent", "closed")
        finally:
            api.release.set()
            await asyncio.wait_for(s.close(), 10)


async def test_connect_failure_is_remote_unavailable_connect():
    """Неудача соединения — `unavailable{why: connect}`, текст ОС — только в `os`."""
    with sock_dir() as dd:
        path = os.path.join(dd, "нет")
        with pytest.raises(RemoteError) as ei:
            await connect_unix(path, part="bot", via="agent")
        assert (ei.value.name, ei.value.via, ei.value.data.get("why")) == ("unavailable", "agent", "connect")
        assert isinstance(ei.value.data.get("os"), str) and len(ei.value.data["os"]) <= 120
        c = SyncClient(path, part="bot", via="core")
        with pytest.raises(RemoteError) as ei:
            await asyncio.to_thread(c.call, "items.echo", {"n": 1})
        assert (ei.value.name, ei.value.via, ei.value.data.get("why")) == ("unavailable", "core", "connect")


async def test_sync_refusals_are_remote_errors():
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot", via="agent")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.get", {"id": 404}, actor=BOT_ACTOR)
            assert (ei.value.name, ei.value.via) == ("failed", "agent")
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.wait", actor=BOT_ACTOR, dl=50)
            assert (ei.value.name, ei.value.via) == ("timeout", "agent")
        finally:
            api.release.set()
            c.close()
            await asyncio.wait_for(s.close(), 10)


def test_method_calling_neighbour_directly_gives_unavailable_and_keeps_nothing():
    """Метод позвал соседа транспортом напрямую (без заглушки), сосед отказал —
    клиенту `unavailable{via, code}`, а не чужой код; под ключом не хранится."""
    inner, inner_api = make_dispatcher()
    neighbour = _inproc(inner)
    runs = []

    class Outer:
        @act
        def go(self) -> None:
            runs.append(1)
            neighbour.call("items.get", {"id": 404}, actor=BOT_ACTOR)

    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("o", Outer())
    s = Session("bot")
    for i in (1, 2):
        resp, _ = d.handle(s, Request("o.go", {}, Meta(idem="k"), i))
        assert (resp.error.name, resp.error.data) == ("unavailable", {"via": "agent", "code": "failed"})
    assert len(runs) == 2, "отказ соседа запомнен под ключом"


# ── проверка до отправки ─────────────────────────────────────────────────────
def _recorder(got):
    def run(conn):
        buf = bytearray()
        conn.settimeout(1.5)
        try:
            while True:
                msg = raw_recv(conn, buf)
                got.append(msg)
                items = msg if isinstance(msg, list) else [msg]
                for m in items:
                    if m.get("method") == "hello":
                        raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": welcome_wire()})
                    elif m.get("id") is not None:
                        raw_send(conn, {"jsonrpc": "2.0", "id": m["id"], "result": 1})
        except (EOFError, OSError):
            pass
    return run


async def test_bad_method_name_is_refused_before_sending():
    """Имя метода не по форме кадра — `frame{why: method}` сразу, и в пачке; сосед
    ничего не получает."""
    got = []
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        srv = RawServer(path, _recorder(got))
        peer, task = await connect_unix(path, part="bot", via="agent")
        try:
            for call in (peer.call("Bad.Name"), peer.call_batch([("items.echo", {"n": 1}), ("Bad", {})])):
                started = time.monotonic()
                with pytest.raises(RemoteError) as ei:
                    await call
                assert (ei.value.name, ei.value.data.get("why")) == ("frame", "method")
                assert time.monotonic() - started < 0.5
            await asyncio.sleep(0.1)
            assert got == [], got
        finally:
            await bye(peer, task)
            srv.close()


async def test_closed_descriptor_argument_is_refused_and_connection_lives():
    """Закрытый дескриптор среди аргументов — `invalid{why: fd}` до отправки:
    соединение живо, параллельный вызов не страдает."""
    d, api = make_dispatcher()
    w = 999_999                                            # заведомо не открыт: номер закрытого pipe ядро отдаст снова
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            parallel = asyncio.ensure_future(peer.call("items.slow_echo", {"n": 7, "ms": 100}, actor=BOT_ACTOR))
            with pytest.raises(RemoteError) as ei:
                await peer.call("items.write_fd", {"fd": 0, "text": "x"}, actor=BOT_ACTOR, fds=[w])
            assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "fd")
            assert (await parallel)[0] == 7
            assert (await peer.call("items.echo", {"n": 8}, actor=BOT_ACTOR))[0] == 8
            assert not peer.closed
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)
    ip = _inproc(d)
    with pytest.raises(RemoteError) as ei:
        ip.call("items.write_fd", {"fd": 0, "text": "x"}, actor=BOT_ACTOR, fds=[w])
    assert ei.value.data.get("why") == "fd"


# ── классы времени ───────────────────────────────────────────────────────────
class Timed:
    @read
    def r(self) -> int:
        return 1

    @act
    def a(self) -> int:
        return 1

    @act(time="script")
    def s(self) -> int:
        return 1

    @read(time="apply")
    def ra(self) -> int:
        return 1


def test_time_classes_of_ops():
    assert [time_ms(f) for f in (Timed.r, Timed.a, Timed.s, Timed.ra)] == [5000, 60000, 120000, 60000]
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("t", Timed())
    assert {n: op.limit_ms for n, op in d.ops.items()} == {"t.r": 5000, "t.a": 60000, "t.s": 120000, "t.ra": 60000}
    assert d.ops["t.ra"].kind == "read" and d.ops["t.s"].kind == "act"


@pytest.mark.parametrize("deco", [lambda: read(time="slow"), lambda: act(time="")])
def test_unknown_time_class_is_type_error(deco):
    with pytest.raises(TypeError):
        deco()


class Rec:
    via = "agent"

    def __init__(self):
        self.seen = []

    def call(self, method, params=None, **kw):
        self.seen.append((method, kw["dl"]))
        return 1, []


def test_stub_sends_deadline_by_op_class_unless_caller_names_one():
    """Заглушка шлёт потолок класса операции: скрипт не обрывается через 5 секунд."""
    rec = Rec()
    stub = remote(Timed, "t", rec)
    stub.r(), stub.a(), stub.s(), stub.ra()
    with options(dl=777):
        stub.s()
    assert rec.seen == [("t.r", 5000), ("t.a", 60000), ("t.s", 120000), ("t.ra", 60000), ("t.s", 777)]


async def test_overrun_of_time_class_is_a_rare_line_per_operation(monkeypatch, caplog):
    """Превышение класса времени — редкая строка на операцию у исполнителя: два
    соединения по три превышения — одна строка, а не строка на соединение."""
    monkeypatch.setitem(timeouts.CLASS_MS, "read", 5)
    d, _ = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
                for _ in range(2):
                    peer, task = await connect_unix(path, part="bot", via="agent")
                    await peer.hello()
                    for _ in range(3):
                        await peer.call("items.slow_echo", {"n": 1, "ms": 30}, actor=BOT_ACTOR)
                    await bye(peer, task)
            lines = [r for r in caplog.records if "items.slow_echo" in r.getMessage() and "потолке" in r.getMessage()]
            assert len(lines) == 1, [r.getMessage() for r in lines]
        finally:
            await asyncio.wait_for(s.close(), 10)


# ── пачка ────────────────────────────────────────────────────────────────────
async def test_batch_with_a_broken_element_executes_nothing_and_answers_every_id():
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)

        def scenario():
            import socket as _s
            c = _s.socket(_s.AF_UNIX, _s.SOCK_STREAM)
            c.settimeout(5)
            c.connect(path)
            buf = bytearray()
            raw_send(c, {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": __import__(
                "awgbot.proto.hello", fromlist=["x"]).request_params("bot")})
            raw_recv(c, buf)
            meta = {"actor": BOT_ACTOR}
            started = time.monotonic()
            raw_send(c, [{"jsonrpc": "2.0", "id": 2, "method": "items.add", "params": {"name": "a", "@": meta}},
                         {"jsonrpc": "2.0", "id": 3, "method": "Bad"},
                         {"jsonrpc": "2.0", "id": 4, "method": "items.add", "params": {"name": "b", "@": meta}}])
            out = raw_recv(c, buf)
            took = time.monotonic() - started
            c.close()
            return out, took

        try:
            out, took = await asyncio.to_thread(scenario)
            by_id = {m["id"]: m["error"]["data"]["why"] for m in out}
            assert by_id == {2: "batch", 3: "method", 4: "batch"}, out
            assert took < 1.0 and api.runs.get("add") is None, "половина пачки исполнена"
        finally:
            await asyncio.wait_for(s.close(), 10)


@pytest.mark.parametrize("kind", ["inproc", "socket"])
async def test_descriptor_ops_in_batch_are_refused_and_leak_nothing(kind):
    d, api = make_dispatcher()
    calls = [("items.open_fd", {"text": "x"}), ("items.write_fd", {"fd": 0, "text": "x"}), ("items.echo", {"n": 3})]

    def check(out):
        assert [getattr(o, "data", {}).get("why") for o in out[:2]] == ["fd_in_batch", "fd_in_batch"], out
        assert out[2] == 3

    if kind == "inproc":
        ip = _inproc(d)
        base = open_fds()
        for _ in range(20):
            check(ip.call_batch(calls, actor=BOT_ACTOR))
        assert open_fds() == base
        return
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            check(await peer.call_batch(calls, actor=BOT_ACTOR))
            base = open_fds()
            for _ in range(20):
                check(await peer.call_batch(calls, actor=BOT_ACTOR))
            await asyncio.sleep(0.1)
            assert open_fds() <= base, "дескрипторы текут от пачек"
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


def test_batch_deadline_is_the_largest_dl_and_late_ones_are_not_executed():
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    slow = Request("items.slow_echo", {"n": 1, "ms": 250}, Meta(BOT_ACTOR, dl=100), 1)
    late = Request("items.add", {"name": "a"}, Meta(BOT_ACTOR, dl=100), 2)
    out = d.handle_batch(s, [slow, late])
    assert out[0].result == 1 and out[1].error.name == "timeout"
    assert api.runs.get("add") is None, "опоздавший запрос пачки исполнен"
    roomy = Request("items.add", {"name": "a"}, Meta(BOT_ACTOR, dl=5000), 3)
    out = d.handle_batch(s, [slow, roomy])
    assert out[1].error is None and api.runs["add"] == 1, "наибольший dl пачки не учтён"


# ── дескриптор-ответ ─────────────────────────────────────────────────────────
class BadFd:
    def __init__(self, value):
        self.value = value
        self.runs = 0

    @act
    def make(self) -> Fd:
        self.runs += 1
        return self.value


def _closed_fd():
    return 999_999                                         # не открыт; номер закрытого pipe ядро отдало бы снова


@pytest.mark.parametrize("value", [None, -1, True, "closed"], ids=repr)
async def test_bad_descriptor_result_is_internal_kept_and_connection_lives(value):
    api = BadFd(_closed_fd() if value == "closed" else value)
    d, _ = make_dispatcher()
    d.add("bad", api)
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            for _ in range(2):
                started = time.monotonic()
                with pytest.raises(RemoteError) as ei:
                    await peer.call("bad.make", actor=BOT_ACTOR, idem="k")
                assert (ei.value.name, ei.value.data.get("why")) == ("internal", "result_signature")
                assert time.monotonic() - started < 1.0
            assert api.runs == 1, "повтор с тем же ключом исполнил действие второй раз"
            assert (await peer.call("items.echo", {"n": 2}, actor=BOT_ACTOR))[0] == 2
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


# ── идентификатор запроса ────────────────────────────────────────────────────
class _Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.addFilter(reqlog.RequestFilter())
        self.reqs = []

    def emit(self, record):
        if record.name == "awgbot.test.calls":
            self.reqs.append(record.req)


class Noisy:
    @read
    def note(self) -> None:
        logging.getLogger("awgbot.test.calls").warning("извещение")


def test_notices_get_their_own_session_counter():
    d, _ = make_dispatcher(greeter=None)
    d.add("n", Noisy())
    s = Session("bot")
    catch = _Catch()
    logging.getLogger("awgbot.test.calls").addHandler(catch)
    try:
        for _ in range(3):
            d.handle(s, Request("n.note", {}, Meta(BOT_ACTOR, rid="x5>c99"), None))
    finally:
        logging.getLogger("awgbot.test.calls").removeHandler(catch)
    assert catch.reqs == [" req=x5>b1", " req=x5>b2", " req=x5>b3"], catch.reqs


def test_id_over_twelve_digits_is_frame_and_twelve_digits_work_nested():
    with pytest.raises(Exception) as ei:
        frame.parse(b'{"jsonrpc":"2.0","id":1000000000000,"method":"a.b"}')
    assert ei.value.data["why"] == "id"
    inner, _ = make_dispatcher()
    nested = _inproc(inner)

    class Outer:
        @read
        def chain(self) -> str:
            return nested.call("items.whoami", actor=BOT_ACTOR)[0]["rid"]

    d, _ = make_dispatcher()
    d.add("o", Outer())
    s = Session("bot")
    s.greeted = True
    s.part = "bot"
    big = frame.MAX_ID
    assert big == 10 ** 12 - 1
    req = frame.parse(frame.dump(Request("o.chain", {}, Meta(BOT_ACTOR, rid="x1>a1"), big).to_wire()).rstrip(b"\n"))
    resp, _ = d.handle(s, req)
    assert resp.error is None and resp.result.startswith(f"x1>b{big}>b"), resp


# ── привет под замком ────────────────────────────────────────────────────────
def test_two_hellos_at_once_accept_exactly_one():
    from awgbot.proto import hello
    from tests.protokit import make_greeter
    g = make_greeter()
    for _ in range(50):
        s = Session("bot")
        barrier = threading.Barrier(2)
        ok = []

        def go():
            barrier.wait()
            try:
                g.greet(s, hello.request_params("bot"))
                ok.append(1)
            except Exception:  # noqa: BLE001
                pass
        ts = [threading.Thread(target=go) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert len(ok) == 1, "два привета приняты на одной сессии"


def test_apikey_actor_rule_is_type_error():
    for rules in ({"cli": ("apikey:",)}, {"bot": ("telegram:", "apikey:abc")}):
        with pytest.raises(TypeError):
            Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot"}), actor_rules=rules)


def test_items_api_registered_ops_have_limits():
    d, _ = make_dispatcher()
    assert all(op.limit_ms in timeouts.CLASS_MS.values() for op in d.ops.values())
