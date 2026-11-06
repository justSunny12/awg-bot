"""Транспорт (proto/transport): вызов в процессе и локальный сокет — один
набор проверок на обе реализации, затем то, что есть только у сокета, и то,
что вызов в процессе обязан делать как сокет.

Цена ошибки: вызов в процессе, пропускающий объекты Python мимо строки
провода, — тесты зелёные, а в поставке ответ не сериализуется; дескриптор,
оставшийся открытым у отправителя, — исчерпанный предел файлов агента через
неделю; ответы, перепутанные при параллельных вызовах, — карточка чужого
профиля на экране; сокет с правами 0o666 — любой пользователь хоста зовёт
агента; снятый чужой файл на пути сокета — удалённые данные; обрыв, после
которого ждущий вызов висит, — бот, застывший до перезапуска.
"""
import asyncio
import json
import os
import socket
import stat
import threading
import time

import pytest

from awgbot.proto import hello
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_FDS, MAX_LINE
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer, connect_unix
from awgbot.proto.transport.sync import SyncClient
from tests.protokit import (bye, BOT_ACTOR, CAPS, SHARES, make_greeter, UiApi, make_dispatcher, open_fds, open_side, read_all, settle_fds,
                            sock_dir)

pytestmark = pytest.mark.unit

KINDS = ["inproc", "socket"]


async def _greeted(side):
    w = await side.hello()
    assert w.part == "agent"
    return w


# ── общий набор ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", KINDS)
async def test_call_returns_the_result(kind):
    d, api = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        wire, fds = await side.call("items.add", {"name": "a", "tags": ["x"]}, actor=BOT_ACTOR)
        assert wire == {"id": 1, "name": "a", "color": "red", "tags": ["x"]} and fds == []
        assert api.runs["add"] == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_refusal_arrives_as_api_error_with_data(kind):
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        with pytest.raises(ApiError) as ei:
            await side.call("items.refuse", {"name": "failed", "data": {"n": 7}}, actor=BOT_ACTOR)
        assert ei.value.name == "failed" and ei.value.data == {"n": 7}


@pytest.mark.parametrize("kind", KINDS)
async def test_hello_is_required_and_answers_with_caps(kind):
    """До привета — `denied`, метод не исполняется. На сокете соединение после
    этого закрыто (до привета — только привет); в процессе соединения нет —
    привет проходит следом. Привет — возможности набора роли исполнителя."""
    d, api = make_dispatcher()
    async with open_side(kind, d) as side:
        with pytest.raises(ApiError) as ei:
            await side.call("items.add", {"name": "a"}, actor=BOT_ACTOR)
        assert ei.value.name == "denied" and ei.value.data.get("why") == "hello"
        assert api.runs.get("add") is None
        if kind == "socket":
            with pytest.raises(ApiError) as ei:
                await side.hello()
            assert ei.value.name == "unavailable", "после запроса до привета соединение живо"
            return
        w = await side.hello()
        assert w.caps == CAPS and w.v == hello.version()
        assert side.server_session.greeted and side.server_session.part == "bot"


@pytest.mark.parametrize("kind", KINDS)
async def test_hello_first_answers_with_caps(kind):
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        w = await side.hello()
        assert w.caps == CAPS and w.v == hello.version()
        assert side.server_session.greeted and side.server_session.part == "bot"


@pytest.mark.parametrize("kind", KINDS)
async def test_hello_version_mismatch_is_version(kind):
    d, _ = make_dispatcher(greeter=make_greeter(v="0.0.1"))
    async with open_side(kind, d) as side:
        with pytest.raises(ApiError) as ei:
            await side.hello()
        assert ei.value.name == "version" and ei.value.data["v"] == "0.0.1"
        with pytest.raises(ApiError) as ei:
            await side.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
        # сокет: части разных поставок — сессии нет, сервер закрыл соединение;
        # в процессе соединения нет — сессия просто не открыта
        want = "unavailable" if kind == "socket" else "denied"
        assert ei.value.name == want, f"{kind}: {ei.value.name} вместо {want}"
        if kind == "socket":
            await asyncio.wait_for(side.extra["task"], 3)
            assert side.extra["peer"].closed


@pytest.mark.parametrize("kind", KINDS)
async def test_actor_goes_through_and_is_checked(kind):
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        who, _ = await side.call("items.whoami", actor="telegram:77", idem="i:1")
        assert who["actor"] == "telegram:77" and who["client"] == "bot" and who["idem"] == "i:1"
        assert who["rid"].startswith("b"), who
        with pytest.raises(ApiError) as ei:
            await side.call("items.whoami", actor="cli:root")
        assert ei.value.name == "denied"


@pytest.mark.parametrize("kind", KINDS)
async def test_idempotency_through_the_wire(kind):
    d, api = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        a, _ = await side.call("items.add", {"name": "a"}, actor=BOT_ACTOR, idem="c:1:2:3")
        b, _ = await side.call("items.add", {"name": "a"}, actor=BOT_ACTOR, idem="c:1:2:3")
        assert a == b and api.runs["add"] == 1
        with pytest.raises(ApiError) as ei:
            await side.call("items.add", {"name": "b"}, actor=BOT_ACTOR, idem="c:1:2:3")
        assert ei.value.name == "conflict"


@pytest.mark.parametrize("kind", KINDS)
async def test_descriptor_as_argument(kind):
    """Дескриптор аргументом: исполнитель пишет в полученную копию, клиент читает
    своим концом; копия у исполнителя закрыта, свой экземпляр клиент закрывает сам."""
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        base = open_fds()
        r, w = os.pipe()
        n, got = await side.call("items.write_fd", {"fd": 0, "text": "привет"}, actor=BOT_ACTOR, fds=[w])
        assert n == len("привет".encode()) and got == []
        os.close(w)
        assert read_all(r) == "привет".encode(), "данные не дошли через дескриптор"
        os.close(r)
        assert await settle_fds(base) == base, "после вызова остался лишний открытый дескриптор"


@pytest.mark.parametrize("kind", KINDS)
async def test_descriptor_as_result(kind):
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        base = open_fds()
        wire, got = await side.call("items.open_fd", {"text": "данные"}, actor=BOT_ACTOR)
        assert wire == 0 and len(got) == 1
        assert read_all(got[0]) == "данные".encode()
        os.close(got[0])
        assert await settle_fds(base) == base, "исполнитель не закрыл свой экземпляр ответа"


@pytest.mark.parametrize("kind", KINDS)
async def test_refused_call_with_descriptor_leaks_nothing(kind):
    """Отказ разбора с приложенным дескриптором — копия у исполнителя закрыта."""
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        base = open_fds()
        r, w = os.pipe()
        with pytest.raises(ApiError) as ei:
            await side.call("items.write_fd", {"fd": 0, "text": 5}, actor=BOT_ACTOR, fds=[w])
        assert ei.value.name == "invalid"
        os.close(w)
        assert read_all(r) == b"", "у исполнителя остался пишущий конец"
        os.close(r)
        assert await settle_fds(base) == base


@pytest.mark.parametrize("kind", KINDS)
async def test_line_over_ceiling_is_limit(kind):
    """Строка больше потолка — `limit`: у отправителя запроса и у исполнителя ответа."""
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        with pytest.raises(ApiError) as ei:
            await side.call("items.echo", {"n": 1, "pad": "x" * MAX_LINE}, actor=BOT_ACTOR)
        assert ei.value.name == "limit"
        with pytest.raises(ApiError) as ei:
            await side.call("items.big", {"n": MAX_LINE}, actor=BOT_ACTOR)
        assert ei.value.name == "limit"
        n, _ = await side.call("items.echo", {"n": 5}, actor=BOT_ACTOR)
        assert n == 5, "после отказа по потолку соединение не живо"


@pytest.mark.parametrize("kind", KINDS)
async def test_result_not_matching_signature_is_refused(kind):
    """Агент не вернёт то, что не опишет: ответ не по сигнатуре — `internal` (ошибка
    исполнителя), не проход."""
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        with pytest.raises(ApiError) as ei:
            await side.call("items.bad_result", actor=BOT_ACTOR)
        assert ei.value.name == "internal" and ei.value.data.get("why") == "result_signature"


@pytest.mark.parametrize("kind", KINDS)
async def test_result_not_writable_as_utf8_is_internal(kind):
    """Строка, которую не записать в UTF-8, на обоих транспортах — `internal`."""
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        with pytest.raises(ApiError) as ei:
            await side.call("items.surrogate", actor=BOT_ACTOR)
        assert ei.value.name == "internal"


@pytest.mark.parametrize("kind", KINDS)
async def test_crash_is_internal_without_text(kind):
    d, _ = make_dispatcher()
    async with open_side(kind, d) as side:
        await _greeted(side)
        with pytest.raises(ApiError) as ei:
            await side.call("items.crash", actor=BOT_ACTOR)
        assert ei.value.name == "internal" and "hunter2" not in json.dumps(ei.value.data, ensure_ascii=False)


# ── только вызов в процессе ──────────────────────────────────────────────────
def test_inproc_params_go_through_json():
    """Вызов в процессе не пропускает объект Python, которого не пропустил бы сокет."""
    d, api = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    with pytest.raises(ApiError) as ei:
        ip.call("items.echo", {"n": {1, 2}}, actor=BOT_ACTOR)
    assert ei.value.name == "internal"
    tags = ["x"]
    wire, _ = ip.call("items.add", {"name": "a", "tags": tags}, actor=BOT_ACTOR)
    assert api.items[1].tags == ("x",) and wire["tags"] == ["x"] and wire["tags"] is not tags


def test_inproc_class_is_fixed_at_build_and_checked():
    d, _ = make_dispatcher()
    ip = InProc(d, client="cli", part="cli", via="agent")
    ip.hello()
    with pytest.raises(ApiError) as ei:
        ip.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
    assert ei.value.name == "denied"
    n, _ = ip.call("items.echo", {"n": 1}, actor="cli:root")
    assert n == 1


def test_inproc_refusal_after_dispatch_closes_descriptor_copies():
    """Отказ исполнителя — число открытых дескрипторов процесса не выросло."""
    d, _ = make_dispatcher()
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    base = open_fds()
    r, w = os.pipe()
    for params, actor in [({"fd": 0, "text": 1}, BOT_ACTOR), ({"fd": 0, "text": "x"}, "cli:root"),
                          ({"fd": 3, "text": "x"}, BOT_ACTOR)]:
        with pytest.raises(ApiError):
            ip.call("items.write_fd", params, actor=actor, fds=[w])
    with pytest.raises(ApiError):
        ip.call("items.echo", {"n": 1}, actor=BOT_ACTOR, fds=[w])
    os.close(r)
    os.close(w)
    assert open_fds() == base


# ── только сокет ─────────────────────────────────────────────────────────────
async def _server(path, d=None, *, classify=None, mode=None, part="agent", **kw):
    d = d if d is not None else make_dispatcher()[0]
    if mode is not None:
        kw["mode"] = mode
    kw.setdefault("shares", SHARES)
    s = UnixServer(path, d, part=part, classify=classify or (lambda cred: "bot"), **kw)
    await s.start()
    return s


async def _wait_peers(server, n=1):
    for _ in range(400):
        if len(server.peers) >= n:
            return
        await asyncio.sleep(0.005)
    raise AssertionError("сервер не принял соединение")


@pytest.mark.parametrize("mode", [None, 0o600, 0o640])
async def test_socket_file_mode(mode):
    """Файл сокета — 0o660 по умолчанию (владелец и группа части) или как задано."""
    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path, mode=mode)
        try:
            st = os.stat(path)
            assert stat.S_ISSOCK(st.st_mode)
            assert stat.S_IMODE(st.st_mode) == (0o660 if mode is None else mode)
        finally:
            await asyncio.wait_for(s.close(), 10)
        assert not os.path.exists(path), "закрытый сервер оставил сокет"


async def test_orphan_socket_is_replaced():
    """Сокет прежнего процесса (никто не слушает) снимается и занимается заново."""
    with sock_dir() as d:
        path = os.path.join(d, "s")
        old = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old.bind(path)
        old.close()
        assert stat.S_ISSOCK(os.lstat(path).st_mode)
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_live_socket_is_not_taken_over():
    """Сокет, на котором слушает живой процесс, не снимается: второй экземпляр
    части не отбирает соединения у первого."""
    with sock_dir() as d:
        path = os.path.join(d, "s")
        first = await _server(path)
        try:
            second = UnixServer(path, make_dispatcher()[0], part="agent", classify=lambda c: "bot", shares=SHARES)
            with pytest.raises(OSError):
                await second.start()
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await _wait_peers(first)
            await bye(peer, task)
        finally:
            await asyncio.wait_for(first.close(), 10)


@pytest.mark.parametrize("what", ["file", "dir", "symlink"])
async def test_non_socket_on_the_path_is_left_alone(what):
    """Не сокет на пути (файл, каталог, ссылка) — отказ старта, содержимое цело."""
    with sock_dir() as d:
        path = os.path.join(d, "s")
        target = os.path.join(d, "t")
        if what == "file":
            with open(path, "w") as f:
                f.write("data")
        elif what == "dir":
            os.mkdir(path)
        else:
            with open(target, "w") as f:
                f.write("data")
            os.symlink(target, path)
        s = UnixServer(path, make_dispatcher()[0], part="agent", classify=lambda c: "bot", shares=SHARES)
        with pytest.raises(OSError):
            await s.start()
        assert os.path.lexists(path)
        if what == "file":
            with open(path) as f:
                assert f.read() == "data"
        elif what == "symlink":
            assert os.path.islink(path)
            with open(target) as f:
                assert f.read() == "data"


async def test_class_comes_from_classify_with_kernel_credentials():
    seen = []

    def classify(cred):
        seen.append(cred)
        return "cli"

    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path, classify=classify)
        try:
            peer, task = await connect_unix(path, part="cli", via="agent")
            await peer.hello()
            who, _ = await peer.call("items.whoami", actor="cli:root")
            assert who["client"] == "cli" and who["part"] == "cli"
            # номер процесса ядро называет не везде: где называет — это наш же процесс
            assert [(c.uid, c.gid) for c in seen] == [(os.getuid(), seen[0].gid)], seen
            assert seen[0].pid in (0, os.getpid()), seen
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_no_class_closes_the_connection():
    """Подключившийся без класса — соединение закрыто, вызов — `unavailable`."""
    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path, classify=lambda cred: None)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            with pytest.raises(ApiError) as ei:
                await peer.hello()
            assert ei.value.name == "unavailable"
            await asyncio.wait_for(task, 2)
            assert peer.closed and s.peers == ()
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_fifty_parallel_calls_do_not_mix_answers():
    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path, shares={"bot": 50, "cli": 2, "guest": 2})
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            out = await asyncio.gather(*(peer.call("items.echo", {"n": i}, actor=BOT_ACTOR) for i in range(50)))
            assert [r for r, _ in out] == list(range(50))
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_server_calls_the_client_over_the_same_connection():
    """Обратное направление: агент зовёт операцию бота тем же соединением."""
    ui = UiApi()
    client_disp = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    client_disp.add("ui", ui)
    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent", dispatcher=client_disp, peer_class="agent",
                                             shares={"agent": 2})
            await peer.hello()
            await _wait_peers(s)
            got, _ = await s.peers[0].call("ui.ping", {"n": 21})
            assert got == 42 and ui.seen == [21]
            n, _ = await peer.call("items.echo", {"n": 3}, actor=BOT_ACTOR)
            assert n == 3, "встречный вызов сломал прямой"
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_server_call_to_client_without_dispatcher_is_unknown_op():
    with sock_dir() as d:
        path = os.path.join(d, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await _wait_peers(s)
            with pytest.raises(ApiError) as ei:
                await s.peers[0].call("ui.ping", {"n": 1})
            assert ei.value.name == "unknown_op"
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def _raw(path):
    return await asyncio.open_unix_connection(path)


async def _line(reader):
    return json.loads(await asyncio.wait_for(reader.readline(), 3))


async def test_notification_executes_and_gets_no_answer():
    """Извещение исполняется, ответа нет: следующая строка от сервера — ответ на запрос."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            reader, writer = await _raw(path)
            hello_req = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello.request_params("bot")}
            note = {"jsonrpc": "2.0", "method": "items.poke", "params": {"note": "n", "@": {"actor": BOT_ACTOR}}}
            echo = {"jsonrpc": "2.0", "id": 2, "method": "items.echo", "params": {"n": 9, "@": {"actor": BOT_ACTOR}}}
            writer.write((json.dumps(hello_req) + "\n").encode())
            assert (await _line(reader))["id"] == 1
            writer.write((json.dumps(note) + "\n" + json.dumps(echo) + "\n").encode())
            got = await _line(reader)
            assert got == {"jsonrpc": "2.0", "id": 2, "result": 9}, got
            assert await asyncio.to_thread(api.poked.wait, 3) and api.notes == ["n"]
            writer.close()
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_client_notify_reaches_the_server():
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await peer.notify("items.poke", {"note": "x", "@": {"actor": BOT_ACTOR}})
            assert await asyncio.to_thread(api.poked.wait, 3) and api.notes == ["x"]
            await bye(peer, task)
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_garbage_line_gets_parse_and_connection_lives():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            reader, writer = await _raw(path)
            req = {"jsonrpc": "2.0", "id": 3, "method": "hello", "params": hello.request_params("bot")}
            writer.write((json.dumps(req) + "\n").encode())
            assert "result" in await _line(reader)
            writer.write(b"not json\n")
            got = await _line(reader)
            assert got["id"] is None and got["error"]["code"] == -32700
            writer.write(b'{"jsonrpc":"2.0","id":"x","method":"a.b"}\n')
            assert (await _line(reader))["error"]["code"] == -32600
            ping = {"jsonrpc": "2.0", "id": 4, "method": "items.echo", "params": {"n": 4, "@": {"actor": BOT_ACTOR}}}
            writer.write((json.dumps(ping) + "\n").encode())
            got = await _line(reader)
            assert got.get("result") == 4, "после привета мусор закрыл соединение"
            writer.close()
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_line_without_newline_over_ceiling_closes_the_connection():
    """Строка без перевода длиннее потолка — соединение закрыто, буфер не растёт
    под чужие мегабайты."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)

        def scenario():
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(5)
            c.connect(path)
            try:
                c.sendall(b"x" * (MAX_LINE + 70000))
            except OSError:
                pass                                       # сервер закрыл, не дочитав, — тоже ответ
            got = b""
            try:
                while True:
                    chunk = c.recv(65536)
                    if not chunk:
                        break
                    got += chunk
            except OSError:
                pass
            c.close()
            return got

        try:
            got = await asyncio.to_thread(scenario)
            if got:
                assert json.loads(got.split(b"\n")[0])["error"]["code"] == -32018, got[:200]
            for _ in range(200):
                if not s.peers:
                    break
                await asyncio.sleep(0.005)
            assert s.peers == (), "соединение со строкой сверх потолка живо"
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_drop_mid_wait_gives_unavailable_to_waiters():
    """Сервер пропал, пока вызов ждёт, — ждущий получает `unavailable`, а не висит."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            pending = [asyncio.ensure_future(peer.call("items.wait", actor=BOT_ACTOR)) for _ in range(3)]
            assert await asyncio.to_thread(api.started.wait, 3)
            await asyncio.wait_for(s.close(), 10)
            for p in pending:
                with pytest.raises(ApiError) as ei:
                    await asyncio.wait_for(p, 3)
                assert ei.value.name == "unavailable"
            await asyncio.wait_for(task, 3)                    # чтение завершилось само
            with pytest.raises(ApiError) as ei:
                await peer.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
            assert ei.value.name == "unavailable"
        finally:
            api.release.set()
            await asyncio.wait_for(s.close(), 10)


async def test_client_close_finishes_its_reader_without_cancel():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            await asyncio.wait_for(peer.aclose(), 5)
            await asyncio.wait_for(task, 2)
            assert task.done() and not task.cancelled()
            for _ in range(200):
                if not s.peers:
                    break
                await asyncio.sleep(0.005)
            assert s.peers == (), "сервер не заметил закрытия соединения"
        finally:
            await asyncio.wait_for(s.close(), 10)


async def test_deadline_gives_timeout():
    """Метод дольше потолка — `timeout` у клиента, соединение продолжает служить."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            with pytest.raises(ApiError) as ei:
                await peer.call("items.wait", actor=BOT_ACTOR, dl=50)
            assert ei.value.name == "timeout" and ei.value.data["ms"] == 50
            api.release.set()
            n, _ = await peer.call("items.echo", {"n": 4}, actor=BOT_ACTOR)
            assert n == 4
            await bye(peer, task)
        finally:
            api.release.set()
            await asyncio.wait_for(s.close(), 10)


async def test_deadline_does_not_abort_the_action_and_repeat_gets_its_outcome():
    """Потолок — сколько клиент ждёт: `timeout` у клиента, а действие у исполнителя
    доводится до конца, и повтор с тем же ключом получает его исход, а не создаёт
    второе."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        try:
            peer, task = await connect_unix(path, part="bot", via="agent")
            await peer.hello()
            with pytest.raises(ApiError) as ei:
                await peer.call("items.hold", {"key": "x"}, actor=BOT_ACTOR, idem="c:9:9:9", dl=50)
            assert ei.value.name == "timeout"
            assert api.started.is_set(), "действие не началось"
            api.release.set()
            got = None
            for _ in range(300):
                try:
                    got, _ = await peer.call("items.hold", {"key": "x"}, actor=BOT_ACTOR, idem="c:9:9:9")
                    break
                except ApiError as e:
                    assert e.name == "busy", e                 # первое ещё доводится до конца
                    await asyncio.sleep(0.01)
            assert got == 1, f"повтор получил {got!r}"
            assert api.runs["hold"] == 1, "действие исполнено второй раз"
            await bye(peer, task)
        finally:
            api.release.set()
            await asyncio.wait_for(s.close(), 10)


async def test_connect_to_missing_socket_is_unavailable():
    with sock_dir() as dd:
        with pytest.raises(ApiError) as ei:
            await connect_unix(os.path.join(dd, "none"), part="bot", via="agent")
        assert ei.value.name == "unavailable"


def _drain(fd, timeout=2.0):
    """Всё из читающего конца до EOF; EOF не пришёл за `timeout` — где-то остался
    открытый пишущий конец: вернуть прочитанное с пометкой."""
    import select
    out = b""
    end = time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return out + b"<open>"
        chunk = os.read(fd, 65536)
        if not chunk:
            return out
        out += chunk


def _raw_send(sock, wire, fds=()):
    line = (json.dumps(wire) + "\n").encode()
    if fds:
        sent = socket.send_fds(sock, [line], list(fds))
        if sent < len(line):                             # пустая дозапись в уже закрытый сокет — EPIPE раньше чтения ответа
            sock.sendall(line[sent:])
    else:
        sock.sendall(line)


def _raw_recv(sock, buf):
    while b"\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            raise EOFError
        buf += chunk
    line, _, rest = bytes(buf).partition(b"\n")
    buf[:] = rest
    return json.loads(line)


async def test_descriptors_of_a_refused_batch_do_not_reach_the_next_call():
    """Дескриптор, приложенный к пачке (пачке их нельзя), не должен достаться
    следующему запросу: иначе метод пишет не в тот файл, который ему дали."""
    d, _ = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        ra, wa = os.pipe()
        rb, wb = os.pipe()

        def scenario():
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(5)
            c.connect(path)
            buf = bytearray()
            _raw_send(c, {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello.request_params("bot")})
            assert "result" in _raw_recv(c, buf)
            meta = {"actor": BOT_ACTOR, "fds": 1}
            batch = [{"jsonrpc": "2.0", "id": 2, "method": "items.write_fd",
                      "params": {"fd": 0, "text": "batch", "@": meta}}]
            _raw_send(c, batch, [wa])
            got = _raw_recv(c, buf)
            assert got[0]["error"]["message"] == "frame", got
            _raw_send(c, {"jsonrpc": "2.0", "id": 3, "method": "items.write_fd",
                          "params": {"fd": 0, "text": "mine", "@": meta}}, [wb])
            got = _raw_recv(c, buf)
            c.close()
            return got

        try:
            got = await asyncio.to_thread(scenario)
            assert got.get("result") == 4, got
            os.close(wa)
            os.close(wb)
            data_b = await asyncio.to_thread(_drain, rb)
            data_a = await asyncio.to_thread(_drain, ra)
            assert data_b == b"mine", f"запрос получил чужой дескриптор: в свой — {data_b!r}, в пачечный — {data_a!r}"
        finally:
            for fd in (ra, rb):
                os.close(fd)
            await asyncio.wait_for(s.close(), 10)


async def test_request_claiming_more_descriptors_than_sent_closes_the_connection():
    """Запрос заявил два дескриптора, пришёл один — отказ `frame{fds_short}` и
    закрытие: поток дескрипторов разошёлся со строками, чьи пришедшие — не узнать.
    Пришедший у исполнителя закрыт."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        ra, wa = os.pipe()

        def scenario():
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(5)
            c.connect(path)
            buf = bytearray()
            _raw_send(c, {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello.request_params("bot")})
            assert "result" in _raw_recv(c, buf)
            out = []
            try:
                _raw_send(c, {"jsonrpc": "2.0", "id": 2, "method": "items.pair_fd",
                              "params": {"a": 0, "b": 1, "@": {"actor": BOT_ACTOR, "fds": 2}}}, [wa])
                while True:
                    out.append(_raw_recv(c, buf))
            except TimeoutError:
                out.append("alive")                        # сервер молчит, но соединение не закрыл
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(scenario)
            assert out[-1] == "closed", out
            assert out[0]["id"] == 2 and out[0]["error"]["data"]["why"] == "fds_short", out
            os.close(wa)
            assert await asyncio.to_thread(_drain, ra) == b"", "пришедший дескриптор остался открыт"
        finally:
            os.close(ra)
            await asyncio.wait_for(s.close(), 10)


async def test_unclaimed_descriptors_flood_closes_the_connection():
    """Дескрипторы шлют, а сообщения их не заявляют: отказ `frame{why: fds_unclaimed}`
    и закрытие, а не очередь до предела файлов процесса."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        r, w = os.pipe()

        def scenario():
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(5)
            c.connect(path)
            buf = bytearray()
            hello_req = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello.request_params("bot")}
            _raw_send(c, hello_req)
            _raw_recv(c, buf)
            out = []
            try:
                for i in range(2, 10):
                    _raw_send(c, {"jsonrpc": "2.0", "id": i, "method": "items.echo",
                                  "params": {"n": i, "@": {"actor": BOT_ACTOR}}}, [w] * MAX_FDS)
                    out.append(_raw_recv(c, buf))
            except (EOFError, OSError):
                out.append("closed")
            c.close()
            return out

        try:
            out = await asyncio.to_thread(scenario)
            assert out[-1] == "closed", out
            assert any(isinstance(m, dict) and m.get("error", {}).get("data", {}).get("why") == "fds_unclaimed"
                       for m in out), out
        finally:
            os.close(r)
            os.close(w)
            await asyncio.wait_for(s.close(), 10)


# ── синхронный клиент ────────────────────────────────────────────────────────
async def test_sync_client_hello_welcome_and_calls():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        c = SyncClient(path, part="bot", via="agent")
        try:
            n, _ = await asyncio.to_thread(c.call, "items.echo", {"n": 5}, actor=BOT_ACTOR)
            assert n == 5
            assert c.welcome is not None and c.welcome.caps == CAPS and c.welcome.part == "agent"
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.refuse", {"name": "failed", "data": {"a": 1}}, actor=BOT_ACTOR)
            assert ei.value.name == "failed" and ei.value.data == {"a": 1}
            n, _ = await asyncio.to_thread(c.call, "items.echo", {"n": 6}, actor=BOT_ACTOR)
            assert n == 6
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_sync_client_reconnects_after_server_restart():
    """Сервер перезапустился — клиент поднимает соединение и привет заново; не
    больше одного вызова уходит в `unavailable`, ничто не висит."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        c = SyncClient(path, part="bot", via="agent")
        try:
            assert (await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR))[0] == 1
            first = c.welcome
            await asyncio.wait_for(s.close(), 10)
            s = await _server(path)
            try:
                await asyncio.to_thread(c.call, "items.echo", {"n": 2}, actor=BOT_ACTOR)
            except ApiError as e:
                assert e.name == "unavailable", e
            assert (await asyncio.to_thread(c.call, "items.echo", {"n": 3}, actor=BOT_ACTOR))[0] == 3
            assert c.welcome is not None and c.welcome is not first
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_sync_client_from_many_threads():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path)
        c = SyncClient(path, part="bot", via="agent")
        errors, results = [], {}

        def worker(t):
            try:
                for i in range(10):
                    results[(t, i)] = c.call("items.echo", {"n": t * 100 + i}, actor=BOT_ACTOR)[0]
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        try:
            threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]

            def run():
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(20)
            await asyncio.to_thread(run)
            assert errors == []
            assert results == {(t, i): t * 100 + i for t in range(8) for i in range(10)}
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_sync_client_version_refusal_and_missing_socket():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        c = SyncClient(path, part="bot", via="agent")
        with pytest.raises(ApiError) as ei:
            await asyncio.to_thread(c.call, "items.echo", {"n": 1})
        assert ei.value.name == "unavailable"
        s = await _server(path, make_dispatcher(greeter=make_greeter(v="0.0.1"))[0])
        try:
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR)
            assert ei.value.name == "version" and c.welcome is None
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_sync_client_deadline_and_descriptors():
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot", via="agent")
        try:
            await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR)
            base = open_fds()
            wire, got = await asyncio.to_thread(c.call, "items.open_fd", {"text": "abc"}, actor=BOT_ACTOR)
            assert read_all(got[0]) == b"abc"
            os.close(got[0])
            r, w = os.pipe()
            await asyncio.to_thread(c.call, "items.write_fd", {"fd": 0, "text": "zz"}, actor=BOT_ACTOR, fds=[w])
            os.close(w)
            assert read_all(r) == b"zz"
            os.close(r)
            assert await settle_fds(base) == base
            with pytest.raises(ApiError) as ei:
                await asyncio.to_thread(c.call, "items.wait", actor=BOT_ACTOR, dl=50)
            assert ei.value.name == "timeout"
            api.release.set()
            assert (await asyncio.to_thread(c.call, "items.echo", {"n": 2}, actor=BOT_ACTOR))[0] == 2
        finally:
            api.release.set()
            c.close()
            await asyncio.wait_for(s.close(), 10)

